from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.exceptions import (
    AssetLibraryAuthError,
    AssetLibraryInvalidContentError,
    AssetLibraryNotConfiguredError,
    AssetLibraryNotFoundError,
    AssetLibraryTimeoutError,
    AssetLibraryTooLargeError,
    AssetLibraryUnavailableError,
)

logger = logging.getLogger(__name__)

# Monotonic wall-clock deadline for one logical import. The agent tool sets it
# around ``AssetImporter.import_asset``; a single art-text template can fan out
# into several font downloads, and per-socket httpx timeouts do not bound the
# total. ``None`` means no deadline (UI-driven imports keep their old behaviour).
IMPORT_DEADLINE_MONOTONIC: ContextVar[float | None] = ContextVar(
    "asset_import_deadline_monotonic", default=None
)

_CONTENT_HEADERS = {
    "content-type",
    "content-length",
    "content-range",
    "accept-ranges",
    "last-modified",
    "etag",
}


class AssetLibraryClient:
    """Thin authenticated adapter over the upstream read-only Agent API.

    ``asset_library_base_url`` must be the full API root (for example
    ``https://host/storyforge/api/v1``). The client only ever calls fixed
    paths under that root, so the proxy cannot be pointed at arbitrary URLs.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.base_url = settings.asset_library_base_url.rstrip("/")
        self._key = settings.asset_library_agent_key.strip()
        self._transport = transport

    @property
    def configured(self) -> bool:
        return bool(self.base_url and self._key)

    def _ensure_configured(self) -> None:
        if not self.configured:
            raise AssetLibraryNotConfiguredError()

    @staticmethod
    def _ensure_time_left() -> None:
        deadline = IMPORT_DEADLINE_MONOTONIC.get()
        if deadline is not None and time.monotonic() >= deadline:
            raise AssetLibraryTimeoutError()

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _headers(self, *, range_header: str | None = None) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self._key}",
            "Accept": "application/json, */*",
            # Keep Content-Length equal to the bytes we forward. Without this
            # httpx transparently decodes gzip, but the upstream
            # Content-Length still describes the compressed body.
            "Accept-Encoding": "identity",
        }
        if self.settings.asset_library_host_header:
            headers["Host"] = self.settings.asset_library_host_header
        if range_header:
            headers["Range"] = range_header
        return headers

    def _new_client(self) -> httpx.Client:
        options = {}
        if self._transport is not None:
            options["transport"] = self._transport
        return httpx.Client(
            timeout=self.settings.asset_library_timeout_seconds,
            verify=self.settings.asset_library_verify_tls,
            follow_redirects=True,
            **options,
        )

    @staticmethod
    def _raise_status(status_code: int, asset_id: str | None = None) -> None:
        if status_code == 401:
            raise AssetLibraryAuthError()
        if status_code == 404:
            raise AssetLibraryNotFoundError(asset_id or "unknown")
        if status_code == 413:
            raise AssetLibraryTooLargeError("在线素材超过大小限制")
        if status_code == 415:
            raise AssetLibraryInvalidContentError("在线素材格式不受支持")
        raise AssetLibraryUnavailableError(
            f"在线素材库返回 HTTP {status_code}"
        )

    def _get_json(self, path: str) -> dict[str, Any]:
        self._ensure_configured()
        self._ensure_time_left()
        try:
            with self._new_client() as client:
                response = client.get(
                    self._url(path), headers=self._headers()
                )
        except httpx.HTTPError as exc:
            logger.warning("Asset library request failed: %s", exc)
            raise AssetLibraryUnavailableError() from exc
        if response.status_code != 200:
            self._raise_status(response.status_code)
        try:
            payload = response.json()
        except ValueError as exc:
            raise AssetLibraryUnavailableError(
                "在线素材库返回了非 JSON 响应"
            ) from exc
        return payload if isinstance(payload, dict) else {}

    def fetch_types(self) -> dict[str, Any]:
        payload = self._get_json("/asset-types")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise AssetLibraryUnavailableError("在线素材库类型响应格式错误")
        return data

    def fetch_index(self, asset_type: str | None = None) -> dict[str, Any]:
        path = "/index" if not asset_type else f"/index/{quote(asset_type)}"
        payload = self._get_json(path)
        if not isinstance(payload, dict) or "assets" not in payload:
            raise AssetLibraryUnavailableError("在线素材库索引格式错误")
        return payload

    def get_asset(self, asset_id: str) -> dict[str, Any]:
        payload = self._get_json(f"/assets/{quote(asset_id)}")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise AssetLibraryNotFoundError(asset_id)
        return data

    def open_content(
        self, asset_id: str, range_header: str | None = None
    ) -> tuple[int, dict[str, str], Iterator[bytes]]:
        """Open an upstream content stream for proxying.

        The returned iterator owns the HTTP client and closes it when finished
        or when the caller stops iterating.
        """

        self._ensure_configured()
        self._ensure_time_left()
        url = self._url(f"/assets/{quote(asset_id)}/content")
        client = self._new_client()
        try:
            request = client.build_request(
                "GET", url, headers=self._headers(range_header=range_header)
            )
            response = client.send(request, stream=True)
        except httpx.HTTPError as exc:
            client.close()
            logger.warning("Asset library content request failed: %s", exc)
            raise AssetLibraryUnavailableError() from exc

        if response.status_code not in (200, 206):
            status_code = response.status_code
            response.close()
            client.close()
            self._raise_status(status_code, asset_id)

        headers = {
            key.lower(): value
            for key, value in response.headers.items()
            if key.lower() in _CONTENT_HEADERS
        }

        def iterator() -> Iterator[bytes]:
            try:
                yield from response.iter_bytes()
            finally:
                response.close()
                client.close()

        return response.status_code, headers, iterator()

    def download_content(
        self, asset_id: str, *, max_bytes: int
    ) -> tuple[bytes, dict[str, str]]:
        self._ensure_configured()
        self._ensure_time_left()
        url = self._url(f"/assets/{quote(asset_id)}/content")
        chunks: list[bytes] = []
        total = 0
        try:
            with self._new_client() as client:
                with client.stream(
                    "GET", url, headers=self._headers()
                ) as response:
                    if response.status_code != 200:
                        self._raise_status(response.status_code, asset_id)
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise AssetLibraryTooLargeError(
                            "在线素材超过工作台允许的大小"
                        )
                    for chunk in response.iter_bytes():
                        self._ensure_time_left()
                        total += len(chunk)
                        if total > max_bytes:
                            raise AssetLibraryTooLargeError(
                                "在线素材超过工作台允许的大小"
                            )
                        chunks.append(chunk)
                    headers = dict(response.headers)
        except httpx.HTTPError as exc:
            logger.warning("Asset library download failed: %s", exc)
            raise AssetLibraryUnavailableError() from exc
        if total == 0:
            raise AssetLibraryInvalidContentError("在线素材内容为空")
        return b"".join(chunks), headers

    def download_bytes(self, path: str, *, max_bytes: int) -> bytes:
        self._ensure_configured()
        self._ensure_time_left()
        url = self._url(path)
        chunks: list[bytes] = []
        total = 0
        try:
            with self._new_client() as client:
                with client.stream(
                    "GET", url, headers=self._headers()
                ) as response:
                    if response.status_code != 200:
                        self._raise_status(response.status_code)
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise AssetLibraryTooLargeError(
                            "在线素材组件超过工作台允许的大小"
                        )
                    for chunk in response.iter_bytes():
                        self._ensure_time_left()
                        total += len(chunk)
                        if total > max_bytes:
                            raise AssetLibraryTooLargeError(
                                "在线素材组件超过工作台允许的大小"
                            )
                        chunks.append(chunk)
        except httpx.HTTPError as exc:
            logger.warning("Asset library download failed: %s", exc)
            raise AssetLibraryUnavailableError() from exc
        if total == 0:
            raise AssetLibraryInvalidContentError("在线素材组件为空")
        return b"".join(chunks)