from __future__ import annotations

import http.client
import os
import threading
import unittest
from unittest.mock import patch

from dealspec.vertical.server import DealSpecHTTPServer, PublicDemoWorkspaceRouter, handler


class PublicDemoSessionTests(unittest.TestCase):
    def setUp(self):
        self.router = PublicDemoWorkspaceRouter(max_sessions=1, idle_seconds=300)
        self.server = DealSpecHTTPServer(("127.0.0.1", 0), handler(self.router, public_demo=True))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.router.close()

    def request(self, path, *, cookie=None, host=None, origin=None):
        connection = http.client.HTTPConnection(self.host, self.port, timeout=5)
        headers = {}
        if cookie:
            headers["Cookie"] = cookie
        if host:
            headers["Host"] = host
        if origin:
            headers["Origin"] = origin
        connection.request("GET", path, headers=headers)
        response = connection.getresponse()
        result = (response.status, response.getheader("Set-Cookie"), response.read())
        connection.close()
        return result

    def test_static_page_loads_do_not_allocate_a_session(self):
        for path in ("/", "/app.js", "/style.css"):
            with self.subTest(path=path):
                status, cookie, _ = self.request(path)
                self.assertEqual(status, 200)
                self.assertIsNone(cookie)
                self.assertEqual(len(self.router._sessions), 0)

    def test_first_snapshot_allocates_and_active_requests_refresh_cookie(self):
        status, cookie, body = self.request("/api/snapshot")
        self.assertEqual(status, 200)
        self.assertIn(b"Larkspur Robotics", body)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Max-Age=300", cookie)
        token = cookie.split(";", 1)[0]
        self.assertEqual(len(self.router._sessions), 1)

        status, refreshed, _ = self.request("/api/snapshot", cookie=token)
        self.assertEqual(status, 200)
        self.assertEqual(refreshed.split(";", 1)[0], token)
        self.assertIn("Max-Age=300", refreshed)

    def test_custom_render_host_is_exactly_configurable(self):
        with patch.dict(os.environ, {"DEALSPEC_PUBLIC_HOSTNAME": "demo.example.com, app.example.com"}, clear=False):
            status, _, _ = self.request("/health", host="demo.example.com", origin="https://demo.example.com")
            self.assertEqual(status, 200)
            status, _, _ = self.request("/health", host="untrusted.example.com", origin="https://untrusted.example.com")
            self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
