"""Offline recovery policy checks, with no subprocesses or inference."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from granada_engine import recovery, quiet_process


class RecoveryTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name).resolve(strict=True)
        self.root = base / "checkout"
        (self.root / ".michelslab").mkdir(parents=True)
        (self.root / ".michelslab" / "standalone-granada.json").write_text("{}")
        self.campaign = base / "campaign"
        self.campaign.mkdir()
        self.cfg = {
            "state_dir": str(self.campaign / "state"),
            "worktree_root": str(self.campaign / "jobs"),
            "github": {"publish": "off"},
            "engine": {"max_developers": 1, "attempt_limit": 1, "tick_seconds": 3,
                       "session_timeout_seconds": 240},
            "providers": [{"name": "ollama-native", "enabled": True, "local": False,
                           "base_url": "http://100.69.41.77:11434", "timeout_seconds": 240,
                           "models": [{"id": "qwen3.5:4b", "local": False}]}],
            "repositories": {"michels-lab/granada": str(self.campaign / "source")}
        }
        self.args = SimpleNamespace(detach=False, exit_when_idle=True, max_ticks=90)
        self.item = {"state": "pending", "attempts": 0, "max_attempts": 1,
                     "repository": "michels-lab/granada",
                     "native_target": "tools/granada_dashboard_filters.js",
                     "verify_command": ["node", "--check", "tools/granada_dashboard_filters.js"]}

    def validate(self, history=None):
        with patch.object(recovery.sessions, "load_all", return_value=history or []), patch.object(
                recovery.queue, "load", return_value={"items": [self.item]}):
            recovery.validate_candidate(self.root, self.cfg, self.campaign, self.args)

    def test_valid_candidate(self):
        self.validate()

    def test_extra_provider_refused(self):
        self.cfg["providers"].append({"name": "opencode"})
        with self.assertRaises(ValueError):
            self.validate()

    def test_history_refused(self):
        with self.assertRaises(ValueError):
            self.validate([{"id": "previous"}])

    def test_unsafe_verification_refused(self):
        self.item["verify_command"] = ["node", "generated.js"]
        with self.assertRaises(ValueError):
            self.validate()

    def test_process_budget_refuses_spawn(self):
        log = self.campaign / "processes.jsonl"
        with patch.dict(os.environ, {"GRANADA_RECOVERY_PROCESS_LOG": str(log)}), patch.object(
                quiet_process, "_count", 100), patch.object(quiet_process.subprocess, "Popen") as launch:
            with self.assertRaises(RuntimeError):
                quiet_process.Popen(["git", "--version"])
            launch.assert_not_called()

    def test_ollama_probe_bypasses_system_proxy(self):
        from io import BytesIO
        from granada_engine import providers
        with patch.object(providers.urllib.request, "build_opener") as build:
            build.return_value.open.return_value = BytesIO(b'{"models":[{"name":"qwen3.5:4b"}]}')
            ready, detail = providers.probe_ollama("http://100.69.41.77:11434", "qwen3.5:4b")
            self.assertTrue(ready, detail)
            self.assertEqual(build.call_args.args[0].proxies, {})
            build.return_value.open.assert_called_once_with("http://100.69.41.77:11434/api/tags", timeout=8)

    def test_native_generation_budget_and_truncation(self):
        from io import BytesIO
        import json
        import granada_native_worker as worker
        with patch.object(worker.urllib.request, "build_opener") as build:
            response = {"done": True, "done_reason": "length", "eval_count": 1536,
                        "message": {"content": "partial private code"}}
            build.return_value.open.return_value = BytesIO(json.dumps(response).encode())
            with self.assertRaisesRegex(ValueError, r"reason=length, tokens=1536, limit=1536"):
                worker.generate("http://100.69.41.77:11434", "qwen3.5:4b", "Create module", target="tools/a.js")
            request = build.return_value.open.call_args.args[0]
            body = json.loads(request.data)
            self.assertEqual(body["options"]["num_predict"], 1536)
            self.assertEqual(body["options"]["num_ctx"], 4096)
            self.assertFalse(body["think"])
            self.assertEqual(build.return_value.open.call_args.kwargs["timeout"], 210)

    def test_native_generation_accepts_complete_source(self):
        from io import BytesIO
        import json
        import granada_native_worker as worker
        with patch.object(worker.urllib.request, "build_opener") as build:
            response = {"done": True, "done_reason": "stop", "eval_count": 20,
                        "message": {"content": "def f(): return 1"}}
            build.return_value.open.return_value = BytesIO(json.dumps(response).encode())
            self.assertEqual(worker.generate("http://100.69.41.77:11434", "qwen3.5:4b",
                                             "Create function", target="source.py"),
                             "def f(): return 1\n")

    def test_three_independent_tasks_allowed(self):
        items = []
        for name in ("granada_dashboard_session_metrics.js",
                     "granada_dashboard_incident_summary.js",
                     "granada_dashboard_queue_order.js"):
            target = "tools/" + name
            items.append(dict(self.item, native_target=target,
                              verify_command=["node", "--check", target]))
        with patch.object(recovery.sessions, "load_all", return_value=[]), patch.object(
                recovery.queue, "load", return_value={"items": items}):
            self.args.max_ticks = 360
            recovery.validate_candidate(self.root, self.cfg, self.campaign, self.args)
            with self.assertRaises(ValueError):
                self.args.max_ticks = 361
                recovery.validate_candidate(self.root, self.cfg, self.campaign, self.args)

    def test_duplicate_target_rejected(self):
        with patch.object(recovery.sessions, "load_all", return_value=[]), patch.object(
                recovery.queue, "load", return_value={"items": [self.item, dict(self.item)]}):
            with self.assertRaises(ValueError):
                recovery.validate_candidate(self.root, self.cfg, self.campaign, self.args)

    def test_isolation_refuses_orca(self):
        with patch.object(recovery, "windows_process_names", return_value={"orca.exe"}):
            with self.assertRaisesRegex(RuntimeError, "Orca is open"):
                recovery.assert_isolated()
        with patch.object(recovery, "windows_process_names", return_value={"python.exe"}):
            recovery.assert_isolated()

    def test_isolated_tick_never_dispatches_with_orca(self):
        from unittest.mock import Mock
        with patch.object(recovery, "windows_process_names", return_value={"orca.exe"}), patch.object(
                recovery.engine.Engine, "tick") as tick:
            obj = object.__new__(recovery.IsolatedEngine)
            with self.assertRaises(RuntimeError):
                obj.tick()
            tick.assert_not_called()

    def test_foamlens_only_approved_photo_target(self):
        repository = "michels-lab/FoamLens"
        target = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
        self.cfg["repositories"] = {repository: str(self.campaign / "source")}
        self.item.update(repository=repository, native_target=target,
                         verify_command=["node", "--check", target])
        self.validate()
        self.item["source"] = str(self.root)
        with self.assertRaises(ValueError):
            self.validate()
        self.item["source"] = None
        self.item["tracked_task_id"] = "unreserved-task"
        with self.assertRaises(ValueError):
            self.validate()
        self.item["tracked_task_id"] = None
        self.item["native_target"] = "desktop/src/FoamLensDesktop/frontend/v14-field-view.js"
        self.item["verify_command"] = ["node", "--check", self.item["native_target"]]
        with self.assertRaises(ValueError):
            self.validate()

    def test_foamlens_generation_budget(self):
        import json
        from io import BytesIO
        import granada_native_worker as worker
        target = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
        with patch.object(worker.urllib.request, "build_opener") as build:
            payload = {"done": True, "done_reason": "stop", "eval_count": 1600,
                       "message": {"content": "function drawPhotoAnnotations() {}"}}
            build.return_value.open.return_value = BytesIO(json.dumps(payload).encode())
            worker.generate("http://100.69.41.77:11434", "qwen3.5:4b", "Photo helper", target=target)
            call = build.return_value.open.call_args
            options = json.loads(call.args[0].data)["options"]
            self.assertEqual(options["num_predict"], 3072)
            self.assertEqual(options["num_ctx"], 8192)
            self.assertEqual(call.kwargs["timeout"], 420)

    def test_long_timeout_only_for_approved_foamlens_candidate(self):
        self.cfg["engine"]["session_timeout_seconds"] = 480
        self.cfg["providers"][0]["timeout_seconds"] = 480
        with self.assertRaises(ValueError):
            self.validate()
        repository = "michels-lab/FoamLens"
        target = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
        self.cfg["repositories"] = {repository: str(self.campaign / "source")}
        self.item.update(repository=repository, native_target=target,
                         verify_command=["node", "--check", target])
        self.validate()
        self.cfg["engine"]["session_timeout_seconds"] = 901
        with self.assertRaises(ValueError):
            self.validate()

    def test_photo_repair_is_bounded_and_requires_pass(self):
        from unittest.mock import Mock
        import granada_photo_validation as photo
        generate = Mock(side_effect=["first", "second"])
        with patch.object(photo, "check", side_effect=[["default-off"], []]):
            self.assertEqual(photo.build(generate, "url", "model", "brief"), "second")
        self.assertEqual(generate.call_count, 2)
        self.assertEqual(generate.call_args.kwargs["source"], b"first")
        self.assertIn("default-off", generate.call_args.kwargs["feedback"])
        generate = Mock(return_value="bad")
        with patch.object(photo, "check", return_value=["default-off"]):
            with self.assertRaisesRegex(ValueError, "after one repair"):
                photo.build(generate, "url", "model", "brief")
        self.assertEqual(generate.call_count, 2)

    def test_photo_infrastructure_failure_never_retries(self):
        from unittest.mock import Mock
        import granada_photo_validation as photo
        generate = Mock(return_value="candidate")
        with patch.object(photo, "check", side_effect=ValueError("verifier unavailable")):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                photo.build(generate, "url", "model", "brief")
        self.assertEqual(generate.call_count, 1)

    def test_deepseek_allowed_only_for_photo(self):
        self.cfg["providers"][0]["models"][0]["id"] = "deepseek-coder:6.7b"
        with self.assertRaises(ValueError):
            self.validate()
        repo = "michels-lab/FoamLens"
        target = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
        self.cfg["repositories"] = {repo: str(self.campaign / "source")}
        self.item.update(repository=repo, native_target=target,
                         verify_command=["node", "--check", target])
        self.validate()

    def test_deepseek_reference_fallback_is_bounded(self):
        from unittest.mock import Mock
        import granada_photo_validation as photo
        ref = Path(photo.__file__).with_name("granada_photo_positive_fixture.js").read_text(encoding="utf-8")
        generate = Mock(return_value="bad")
        with patch.object(photo, "check", side_effect=[[], ["default-off"]]):
            self.assertEqual(photo.build(generate, "url", "deepseek-coder:6.7b", "brief"), ref)
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.kwargs["source"], ref.encode("utf-8"))
        generate = Mock(return_value="good")
        with patch.object(photo, "check", side_effect=[[], []]):
            self.assertEqual(photo.build(generate, "url", "deepseek-coder:6.7b", "brief"), "good")
        self.assertEqual(generate.call_count, 1)

    def test_deepseek_reference_failure_stops_before_generation(self):
        from unittest.mock import Mock
        import granada_photo_validation as photo
        generate = Mock()
        with patch.object(photo, "check", return_value=["default-off"]):
            with self.assertRaisesRegex(ValueError, "reference failed"):
                photo.build(generate, "url", "deepseek-coder:6.7b", "brief")
        generate.assert_not_called()

    def test_lab_local_requires_host_identity_and_memory(self):
        repository = "michels-lab/FoamLens"
        target = "desktop/src/FoamLensDesktop/frontend/v34-hd-photo-annotations.js"
        self.cfg["repositories"] = {repository: str(self.campaign / "source")}
        self.cfg["engine"]["max_local_models"] = 1
        self.cfg["engine"]["ram"] = {"reserved_mb": 1536, "max_committed_mb": 8192}
        p = self.cfg["providers"][0]
        p.update(local=True, base_url="http://127.0.0.1:11434")
        p["models"][0].update(id="deepseek-coder:6.7b", local=True, ram_mb=6144)
        self.item.update(repository=repository, native_target=target,
                         verify_command=["node", "--check", target])
        with patch.object(recovery, "lab_address_is_local", return_value=False):
            with self.assertRaises(ValueError):
                self.validate()
        with patch.object(recovery, "lab_address_is_local", return_value=True):
            self.validate()
            p["models"][0]["ram_mb"] = 256
            with self.assertRaises(ValueError):
                self.validate()
            p["models"][0]["ram_mb"] = 6144
            p["base_url"] = "http://192.168.1.2:11434"
            with self.assertRaises(ValueError):
                self.validate()

    def test_state_and_job_paths_outside_campaign_refused(self):
        state = self.cfg["state_dir"]
        self.cfg["state_dir"] = str(self.root / "outside")
        with self.assertRaisesRegex(ValueError, "unexpected state path"):
            self.validate()
        self.cfg["state_dir"] = state
        self.cfg["worktree_root"] = str(self.root / "outside")
        with self.assertRaisesRegex(ValueError, "unexpected worktree path"):
            self.validate()

    def test_lab_ram_config_survives_real_config_loader(self):
        import json
        from granada_engine import config
        raw = dict(self.cfg)
        raw["engine"] = dict(raw["engine"], ram={"reserved_mb": 1536, "max_committed_mb": 8192})
        raw["providers"][0].update(command=["python"], cost_model="free", cooldown_seconds=60)
        raw["providers"][0]["models"][0]["ram_mb"] = 6144
        path = self.campaign / "config.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        cfg = config.load(self.root, path)
        self.assertEqual(cfg["engine"]["ram"]["reserved_mb"], 1536)
        self.assertEqual(cfg["engine"]["ram"]["max_committed_mb"], 8192)
