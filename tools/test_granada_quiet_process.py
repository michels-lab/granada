"""Regression tests for Windows console suppression and safe monitor containment."""
import http.client
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import granada_dashboard as dashboard
from granada_engine import quiet_process as q


class QuietProcessTests(unittest.TestCase):
    def test_windows_flags_preserve_group_and_remove_new_console(self):
        with patch.object(q.os, "name", "nt"), patch.multiple(q.subprocess, CREATE_NEW_CONSOLE=16, DETACHED_PROCESS=8, CREATE_NO_WINDOW=134217728, create=True):
            self.assertEqual(q.options({"creationflags": 16 | 512})["creationflags"], 134217728 | 512)
            self.assertEqual(q.options({"creationflags": 8 | 512})["creationflags"], 8 | 512)
            self.assertEqual(q.options({})["creationflags"], 134217728)

    def test_non_windows_unchanged(self):
        with patch.object(q.os, "name", "posix"):
            self.assertEqual(q.options({"timeout": 3}), {"timeout": 3})

    def test_wrappers_forward(self):
        for name in ("run", "check_output", "Popen"):
            with patch.object(q.subprocess, name) as method, patch.object(q.os, "name", "posix"):
                getattr(q, name)(["git", "--version"], cwd="example")
                method.assert_called_once_with(["git", "--version"], cwd="example")


class SafeDashboardTests(unittest.TestCase):
    def test_duplicate_lock_rejected_and_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with dashboard.dashboard_lock(root):
                with self.assertRaises(RuntimeError):
                    with dashboard.dashboard_lock(root):
                        self.fail("duplicate dashboard acquired lock")
            with dashboard.dashboard_lock(root):
                pass

    def test_no_command_on_refresh_or_changes_and_rate_limit(self):
        # In-process loopback HTTP test; never launches a child or contacts Ollama.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with dashboard.BoundedHTTPServer(("127.0.0.1", 0), dashboard.BaseHTTPRequestHandler) as server:
                port = server.server_port
                server.RequestHandlerClass = dashboard.handler_factory(root, "test-token", port)
                server.timeout = 2
                def request(path):
                    thread = threading.Thread(target=server.handle_request, daemon=True)
                    thread.start()
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                    try:
                        conn.request("GET", path)
                        response = conn.getresponse()
                        response.read()
                        return response.status
                    finally:
                        conn.close()
                        thread.join(4)
                with patch.object(dashboard.quiet_process, "run", side_effect=AssertionError("unexpected subprocess")) as launch:
                    with patch.object(dashboard, "snapshot", return_value={"campaigns": []}) as snap:
                        self.assertEqual(request("/test-token/api/snapshot"), 200)
                        self.assertEqual(request("/test-token/api/snapshot"), 429)
                        self.assertEqual(request("/test-token/api/changes"), 403)
                        self.assertEqual(request("/wrong/api/snapshot"), 404)
                        snap.assert_called_once()
                        launch.assert_not_called()

    def test_safe_page_no_immediate_retry_loop(self):
        html = dashboard.HTML.read_text(encoding="utf-8")
        self.assertIn("failures>=3", html)
        self.assertIn("if(!document.hidden)refresh()", html)
        self.assertNotIn("if(current!==epoch)refresh(true)", html)
        self.assertNotIn("btn.addEventListener('click',()=>inspectChanges", html)


if __name__ == "__main__":
    unittest.main()
