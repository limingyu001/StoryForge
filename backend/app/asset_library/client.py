from __future__ import annotations

import logging
import os
import time
from collections.abc import Iterator
from contextvars import ContextVar
from typing import Any
from urllib.parse import quote

import httpx

from app.asset_library.settings import (
    AssetLibraryRuntimeConfig,
    current_asset_library_config,
)
from app.core.config import Settings
from app.core.exceptions import (
    AssetLibraryAgentKeyNotConfiguredError,
    AssetLibraryAuthError,
    AssetLibraryBaseUrlNotConfiguredError,
    AssetLibraryInvalidContentError,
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

    The base URL and AI Agent read-only key are read from the shared settings
    store on every call, so settings changes take effect without a restart.
    Deployment options (TLS verification, Host header, timeout) still come from
    app Settings / .env. The client only ever calls fixed paths under that
    root, so the proxy cannot be pointed at arbitrary URLs.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self._transport = transport

    @property
    def config(self) -> AssetLibraryRuntimeConfig:
        return current_asset_library_config()

    @property
    def base_url(self) -> str:
        return self.config.base_url

    @property
    def configured(self) -> bool:
        return self.config.configured

    def _require_config(self) -> AssetLibraryRuntimeConfig:
        config = self.config
        if not config.base_url:
            raise AssetLibraryBaseUrlNotConfiguredError()
        if not config.agent_key:
            raise AssetLibraryAgentKeyNotConfiguredError()
        return config

    def _ensure_configured(self) -> AssetLibraryRuntimeConfig:
        return self._require_config()

    @staticmethod
    def _ensure_time_left() -> None:
        deadline = IMPORT_DEADLINE_MONOTONIC.get()
        if deadline is not None and time.monotonic() >= deadline:
            raise AssetLibraryTimeoutError()

    @staticmethod
    def _url(path: str, base_url: str) -> str:
        return f"{base_url}/{path.lstrip('/')}"

    def _headers(
        self,
        config: AssetLibraryRuntimeConfig,
        *,
        range_header: str | None = None,
    ) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {config.agent_key}",
            "Accept": "application/json, */*",
            # Keep Content-Length equal to the bytes we forward. Without this
            # httpx transparently decodes gzip, but the upstream
            # Content-Length still describes the compressed body.
            "Accept-Encoding": "identity",
        }
        host_header = self._host_header(config)
        if host_header:
            headers["Host"] = host_header
        if range_header:
            headers["Range"] = range_header
        return headers

    def _host_header(self, config: AssetLibraryRuntimeConfig) -> str:
        """Explicit ASSET_LIBRARY_HOST_HEADER env wins; otherwise stored settings."""

        if os.environ.get("ASSET_LIBRARY_HOST_HEADER", "").strip():
            return self.settings.asset_library_host_header
        return config.host_header or self.settings.asset_library_host_header

    def _verify_tls(self, config: AssetLibraryRuntimeConfig) -> bool:
        """Explicit ASSET_LIBRARY_VERIFY_TLS env wins; otherwise stored settings."""

        raw = os.environ.get("ASSET_LIBRARY_VERIFY_TLS", "").strip()
        if raw:
            return bool(self.settings.asset_library_verify_tls)
        return config.verify_tls

    def _new_client(
        self, config: AssetLibraryRuntimeConfig | None = None
    ) -> httpx.Client:
        resolved = config or self.config
        options = {}
        if self._transport is not None:
            options["transport"] = self._transport
        return httpx.Client(
            timeout=self.settings.asset_library_timeout_seconds,
            verify=self._verify_tls(resolved),
            follow_redirects=True,
            **options,
        )

    @staticmethod
    def _raise_status(status_code: int, asset_id: str | None = None) -> None:
        if status_code in (401, 403):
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

    def test_connection(self) -> dict[str, Any]:
        """Probe the saved config with GET {base_url}/asset-types.

        Bypasses the catalog and its memory/disk caches, and never writes a
        cache file. Missing settings return explicit codes without any network
        request. The returned payload never contains the raw key.
        """

        started = time.monotonic()

        def result(ok: bool, code: str | None, message: str) -> dict[str, Any]:
            return {
                "ok": ok,
                "code": code,
                "message": message,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }

        config = self.config
        if not config.base_url:
            return result(
                False,
                "ASSET_LIBRARY_BASE_URL_NOT_CONFIGURED",
                "尚未配置在线素材库地址，请先保存素材库地址",
            )
        if not config.agent_key:
            return result(
                False,
                "ASSET_LIBRARY_AGENT_KEY_NOT_CONFIGURED",
                "尚未配置在线素材库 AI Agent Key，请先保存 Agent Key",
            )
        try:
            with self._new_client(config) as client:
                response = client.get(
                    self._url("/asset-types", config.base_url),
                    headers=self._headers(config),
                )
        except httpx.TimeoutException:
            return result(
                False,
                "ASSET_LIBRARY_TIMEOUT",
                "连接在线素材库超时，请检查网络或稍后重试",
            )
        except httpx.HTTPError:
            return result(
                False,
                "ASSET_LIBRARY_UNREACHABLE",
                "无法连接在线素材库，请检查素材库地址和网络",
            )
        if response.status_code in (401, 403):
            return result(
                False,
                "ASSET_LIBRARY_AUTH_FAILED",
                "在线素材库 AI Agent Key 认证失败，请检查 Agent Key 是否正确或已失效",
            )
        if response.status_code == 404:
            return result(
                False,
                "ASSET_LIBRARY_ENDPOINT_NOT_FOUND",
                "在线素材库接口不存在（HTTP 404），请检查素材库地址是否为正确的 API 根地址",
            )
        if response.status_code >= 500:
            return result(
                False,
                "ASSET_LIBRARY_UPSTREAM_ERROR",
                f"在线素材库服务异常（HTTP {response.status_code}），请稍后重试",
            )
        if response.status_code != 200:
            return result(
                False,
                "ASSET_LIBRARY_HTTP_ERROR",
                f"在线素材库返回异常状态（HTTP {response.status_code}）",
            )
        try:
            response.json()
        except ValueError:
            return result(
                False,
                "ASSET_LIBRARY_INVALID_RESPONSE",
                "在线素材库返回了非 JSON 响应，请检查素材库地址",
            )
        return result(True, None, "连接成功，AI Agent Key 有效")

    def _get_json(self, path: str) -> dict[str, Any]:
        config = self._ensure_configured()
        self._ensure_time_left()
        try:
            with self._new_client(config) as client:
                response = client.get(
                    self._url(path, config.base_url),
                    headers=self._headers(config),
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

        config = self._ensure_configured()
        self._ensure_time_left()
        url = self._url(f"/assets/{quote(asset_id)}/content", config.base_url)
        client = self._new_client(config)
        try:
            request = client.build_request(
                "GET",
                url,
                headers=self._headers(config, range_header=range_header),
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
        config = self._ensure_configured()
        self._ensure_time_left()
        url = self._url(f"/assets/{quote(asset_id)}/content", config.base_url)
        chunks: list[bytes] = []
        total = 0
        try:
            with self._new_client(config) as client:
                with client.stream(
                    "GET", url, headers=self._headers(config)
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
        config = self._ensure_configured()
        self._ensure_time_left()
        url = self._url(path, config.base_url)
        chunks: list[bytes] = []
        total = 0
        try:
            with self._new_client(config) as client:
                with client.stream(
                    "GET", url, headers=self._headers(config)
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
