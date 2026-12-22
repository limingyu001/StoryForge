"""RequestsTransport tests: thread-local session reuse and error mapping.

No network access: requests.Session is replaced with fake sessions.
"""

import json
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT.parent
for _path in (str(ROOT), str(BACKEND)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import requests  # noqa: E402

from model_gateway.transport import (  # noqa: E402
    RequestsTransport,
    TransportError,
    TransportTimeout,
)

URL = "https://provider.example/v1/chat/completions"


def make_response(
    status_code: int = 200,
    text: str = '{"ok": true}',
    headers: dict | None = None,
) -> mock.MagicMock:
    response = mock.MagicMock()
    response.status_code = status_code
    response.text = text
    response.headers = headers if headers is not None else {"Content-Type": "application/json"}
    return response


def make_session(response: mock.MagicMock | None = None) -> mock.MagicMock:
    session = mock.MagicMock()
    session.post.return_value = response if response is not None else make_response()
    return session


class RequestsTransportSessionTests(unittest.TestCase):
    def setUp(self):
        self.transport = RequestsTransport()

    def test_consecutive_calls_reuse_one_session(self):
        session = make_session()
        with patch("requests.Session", return_value=session) as session_cls:
            self.transport.post_json(
                URL, headers={"Authorization": "Bearer k"}, payload={"a": 1}, timeout=5.0
            )
            self.transport.post_json(
                URL, headers={"Authorization": "Bearer k"}, payload={"a": 2}, timeout=5.0
            )

        session_cls.assert_called_once_with()
        self.assertEqual(session.post.call_count, 2)
        # Pool adapters are mounted exactly once when the session is created.
        self.assertEqual(session.mount.call_count, 2)
        mounted_prefixes = [call.args[0] for call in session.mount.call_args_list]
        self.assertEqual(mounted_prefixes, ["http://", "https://"])
        for call in session.mount.call_args_list:
            self.assertEqual(call.args[1].max_retries.total, 0)

    def test_different_threads_use_different_sessions(self):
        created = []
        created_lock = threading.Lock()

        def session_factory():
            session = make_session()
            with created_lock:
                created.append(session)
            return session

        errors = []
        barrier = threading.Barrier(2)

        def worker():
            try:
                barrier.wait(timeout=5)
                for index in range(2):
                    self.transport.post_json(
                        URL,
                        headers={"X-Thread": threading.current_thread().name},
                        payload={"index": index},
                        timeout=5.0,
                    )
            except BaseException as error:  # noqa: BLE001
                errors.append(error)

        with patch("requests.Session", side_effect=session_factory) as session_cls:
            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)

        self.assertEqual(errors, [])
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(session_cls.call_count, 2)
        self.assertEqual(len(created), 2)
        self.assertEqual(len({id(session) for session in created}), 2)
        for session in created:
            self.assertEqual(session.post.call_count, 2)


class RequestsTransportRequestTests(unittest.TestCase):
    def setUp(self):
        self.transport = RequestsTransport()

    def test_post_uses_timeout_tuple_encoded_body_and_close(self):
        response = make_response(
            status_code=201,
            text='{"reply": "你好"}',
            headers={"Content-Type": "application/json", "X-Trace": "t1"},
        )
        session = make_session(response)
        payload = {"messages": [{"content": "中文"}], "n": 1}

        with patch("requests.Session", return_value=session):
            result = self.transport.post_json(
                URL,
                headers={"Authorization": "Bearer k"},
                payload=payload,
                timeout=30.0,
                connect_timeout=3.5,
            )

        session.post.assert_called_once_with(
            URL,
            headers={
                "Authorization": "Bearer k",
                "Content-Type": "application/json",
            },
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            timeout=(3.5, 30.0),
        )
        self.assertEqual(result.status_code, 201)
        self.assertEqual(result.text, '{"reply": "你好"}')
        self.assertEqual(
            result.headers, {"Content-Type": "application/json", "X-Trace": "t1"}
        )
        self.assertEqual(result.json(), {"reply": "你好"})
        response.close.assert_called_once_with()

    def test_timeout_maps_to_transport_timeout(self):
        session = make_session()
        session.post.side_effect = requests.Timeout("read timed out")

        with patch("requests.Session", return_value=session):
            with self.assertRaises(TransportTimeout) as raised:
                self.transport.post_json(URL, headers={}, payload={}, timeout=5.0)

        self.assertIsInstance(raised.exception.__cause__, requests.Timeout)

    def test_request_exception_maps_to_transport_error(self):
        session = make_session()
        session.post.side_effect = requests.ConnectionError("connection refused")

        with patch("requests.Session", return_value=session):
            with self.assertRaises(TransportError) as raised:
                self.transport.post_json(URL, headers={}, payload={}, timeout=5.0)

        self.assertNotIsInstance(raised.exception, TransportTimeout)
        self.assertIsInstance(raised.exception.__cause__, requests.ConnectionError)


if __name__ == "__main__":
    unittest.main()
