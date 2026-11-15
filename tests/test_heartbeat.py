import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from urllib.error import URLError

import heartbeat

PING = "https://hc-ping.com/11111111-1111-4111-8111-111111111111"


class HeartbeatTests(unittest.TestCase):
    def test_success_requires_notifications_scan_and_durable_history(self):
        self.assertEqual(heartbeat.result("success", "true", "true", "success", "success"), "success")
        for values in [("failure", "true", "true", "success", "success"),
                       ("success", "true", "false", "success", "skipped"),
                       ("success", "true", "true", "failure", "success"),
                       ("success", "true", "true", "success", "failure")]:
            self.assertEqual(heartbeat.result(*values), "fail")

    def test_normal_expiry_is_not_an_outage(self):
        self.assertEqual(heartbeat.result("success", "false", "", "skipped", "skipped"), "success")

    def test_valid_endpoints_and_rejects_other_hosts(self):
        self.assertEqual(heartbeat.endpoint(PING, "success"), PING)
        self.assertEqual(heartbeat.endpoint(PING, "fail"), PING+"/fail")
        for value in [PING.replace("https:", "http:"), PING.replace("hc-ping.com", "example.com"), PING+"?token=x", PING+"/fail"]:
            with self.assertRaises(heartbeat.MonitorError):
                heartbeat.endpoint(value, "success")

    def test_ping_requires_acknowledgement(self):
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read(self, _): return b"OK"
        calls = []
        def opener(request, timeout):
            calls.append((request.full_url, request.method, request.data, timeout))
            return Response()
        heartbeat.ping(PING, "fail", opener)
        self.assertEqual(calls, [(PING+"/fail", "POST", b"", 10)])

    def test_network_error_does_not_expose_secret_url(self):
        def opener(*_, **__): raise URLError(PING)
        with self.assertRaises(heartbeat.MonitorError) as error:
            heartbeat.ping(PING, "success", opener)
        self.assertNotIn(PING, str(error.exception))

    def test_unconfigured_monitor_sends_nothing(self):
        with patch.dict("os.environ", {"WATCH_HEARTBEAT_URL": ""}), patch.object(heartbeat, "ping") as ping, redirect_stdout(io.StringIO()):
            self.assertEqual(heartbeat.main(), 0)
            ping.assert_not_called()
