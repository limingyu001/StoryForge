"""HTTP transports used by the gateway adapters.

The gateway never creates its own HTTP client. The FastAPI process injects the
shared httpx client; the analysis engine injects a requests-based transport
(its venv has requests). Tests inject an in-memory transport.
"""

from __future__ import annotations

import json
import socket
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol


class TransportError(RuntimeError):
    """Network-level failure (connection refused, TLS, DNS...)."""


class TransportTimeout(TransportError):
    """The upstream did not answer within the read timeout."""


@dataclass
class TransportResponse:
    status_code: int
    text: str = ""
    headers: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        return json.loads(self.text)


class Transport(Protocol):
    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        connect_timeout: float = 10.0,
    ) -> TransportResponse: ...


class StdlibTransport:
    """urllib-based fallback with no third-party dependency."""

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        connect_timeout: float = 10.0,
    ) -> TransportResponse:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                text = response.read().decode("utf-8", errors="replace")
                return TransportResponse(
                    status_code=int(getattr(response, "status", 200)),
                    text=text,
                    headers=dict(response.headers.items()),
                )
        except urllib.error.HTTPError as error:
            text = ""
            try:
                text = error.read().decode("utf-8", errors="replace")
            except Exception:  # noqa: BLE001
                pass
            return TransportResponse(
                status_code=int(error.code),
                text=text,
                headers=dict(error.headers.items()) if error.headers else {},
            )
        except (TimeoutError, socket.timeout) as error:
            raise TransportTimeout(f"请求超时：{error}") from error
        except urllib.error.URLError as error:
            reason = getattr(error, "reason", None)
            if isinstance(reason, (TimeoutError, socket.timeout)):
                raise TransportTimeout(f"请求超时：{reason}") from error
            raise TransportError(f"网络错误：{reason or error}") from error


class HttpxTransport:
    """Adapter over an existing httpx.Client (the FastAPI shared client)."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        connect_timeout: float = 10.0,
    ) -> TransportResponse:
        import httpx

        try:
            response = self._client.post(
                url,
                headers={**headers, "Content-Type": "application/json"},
                json=payload,
                timeout=httpx.Timeout(timeout, connect=connect_timeout),
            )
        except httpx.TimeoutException as error:
            raise TransportTimeout(f"请求超时：{type(error).__name__}") from error
        except httpx.TransportError as error:
            raise TransportError(f"网络错误：{type(error).__name__}") from error
        return TransportResponse(
            status_code=int(response.status_code),
            text=response.text,
            headers=dict(response.headers),
        )


class RequestsTransport:
    """Adapter over requests (used inside the analysis engine venv).

    Each thread lazily creates and reuses its own ``requests.Session`` so
    consecutive calls keep the HTTP connection alive. Sessions are never
    shared across threads. Retries stay disabled: the gateway owns retries.
    """

    def __init__(
        self, *, pool_connections: int = 10, pool_maxsize: int = 10
    ) -> None:
        self._pool_connections = pool_connections
        self._pool_maxsize = pool_maxsize
        self._local = threading.local()

    def _session_for_current_thread(self):
        session = getattr(self._local, "session", None)
        if session is None:
            import requests
            from requests.adapters import HTTPAdapter

            session = requests.Session()
            adapter = HTTPAdapter(
                pool_connections=self._pool_connections,
                pool_maxsize=self._pool_maxsize,
                max_retries=0,
            )
            session.mount("http://", adapter)
            session.mount("https://", adapter)
            self._local.session = session
        return session

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        connect_timeout: float = 10.0,
    ) -> TransportResponse:
        import requests

        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        session = self._session_for_current_thread()
        try:
            response = session.post(
                url,
                headers={**headers, "Content-Type": "application/json"},
                data=body,
                timeout=(connect_timeout, timeout),
            )
        except requests.Timeout as error:
            raise TransportTimeout(f"请求超时：{error}") from error
        except requests.RequestException as error:
            raise TransportError(f"网络错误：{error}") from error
        try:
            return TransportResponse(
                status_code=int(response.status_code),
                text=response.text,
                headers=dict(response.headers),
            )
        finally:
            response.close()


class MockTransport:
    """In-memory transport for tests: a callable (url, headers, payload) -> response."""

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        connect_timeout: float = 10.0,
    ) -> TransportResponse:
        self.calls.append(
            {"url": url, "headers": dict(headers), "payload": payload, "timeout": timeout}
        )
        result = self._handler(url, headers, payload)
        if isinstance(result, TransportResponse):
            return result
        if isinstance(result, dict):
            return TransportResponse(status_code=200, text=json.dumps(result))
        raise TransportError("MockTransport handler returned an unsupported value")


__all__ = [
    "HttpxTransport",
    "MockTransport",
    "RequestsTransport",
    "StdlibTransport",
    "Transport",
    "TransportError",
    "TransportResponse",
    "TransportTimeout",
]
