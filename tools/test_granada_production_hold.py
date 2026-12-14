"""Public CLI development hold: no real agent, network or queue mutation."""
import contextlib
import io
import unittest
from unittest.mock import patch

from granada_engine import cli, recovery


class ProductionHoldTests(unittest.TestCase):
    def test_all_live_paths_are_held_before_dispatch(self):
        commands = [
            ["start"], ["start", "--detach"],
            ["start", "--recovery-once", "--foreground", "--exit-when-idle", "--max-ticks", "1"],
            ["resume"], ["resume", "--no-launch"], ["probe"], ["enqueue"],
            ["enqueue", "--dry-run"], ["pause"], ["stop"], ["report", "--post"],
        ]
        with patch.object(cli, "_load") as load, patch.object(recovery, "run_once") as run:
            for command in commands:
                with self.subTest(command=command), contextlib.redirect_stderr(io.StringIO()) as err:
                    self.assertEqual(cli.main(command), 1)
                    self.assertIn("GRANADA DEVELOPMENT HOLD", err.getvalue())
            load.assert_not_called()
            run.assert_not_called()

    def test_read_only_commands_remain_available(self):
        for command in ("status", "queue", "report"):
            with self.subTest(command=command), patch.object(cli, "cmd_" + command, return_value=0) as read:
                self.assertEqual(cli.main([command]), 0)
                read.assert_called_once()

    def test_held_repositories_never_reach_provider(self):
        from granada_engine.engine import Engine
        from granada_engine import config, queue
        from granada_engine.product_policy import blocked_reason
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            instance = Engine(Path(tmp), config.default_config(), adapters=[])
            doc=queue.load(instance.root,instance.config)
            repos=("michels-lab/granada", "MICHELS-LAB/GRANADA",
                   "realmichelduarte/LouderMe", "michels-lab/LouderMe-Releases")
            for index,repo in enumerate(repos):
                ident=f"held-{index}"
                queue.add(doc,queue.make_item(item_id=ident,title=ident,
                          repository=repo,brief="held policy fixture"))
            queue.save(instance.root,instance.config,doc)
            with patch.object(instance,"_prepare_worktree") as prepare:
                for index,repo in enumerate(repos):
                    item=queue.get(doc,f"held-{index}")
                    outcome,reason=instance.dispatch(item,doc)
                    self.assertEqual(outcome,"blocked")
                    self.assertEqual(item["state"],"blocked")
                    self.assertEqual(reason,blocked_reason(repo))
                    queue.save(instance.root,instance.config,doc)
                prepare.assert_not_called()
            self.assertTrue(all(row["state"]=="blocked" for row in
                                queue.load(instance.root,instance.config)["items"]))
        self.assertIsNone(blocked_reason("michels-lab/FoamLens"))
        self.assertIsNone(blocked_reason("michels-lab/MichelsLife"))


    def test_direct_engine_api_holds_standalone_checkout_before_effects(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock
        from granada_engine import config,engine
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/".michelslab").mkdir()
            (root/".michelslab"/"standalone-granada.json").write_text("{}")
            instance=engine.Engine(root,config.default_config(),adapters=[])
            item={"repository":"michels-lab/FoamLens","state":"pending"}
            for method,args in ((instance.run,()),(instance.tick,()),(instance.poll,()),
                                (instance.recover_interrupted,()),(instance.dispatch,(item,{})),
                                (instance.request,("running",)),(instance._suspend_running,("stop",))):
                with self.assertRaisesRegex(engine.EngineError,"GRANADA DEVELOPMENT HOLD"):
                    method(*args)
            self.assertEqual(item["state"],"pending")
            for repo in ("michels-lab/granada", "michels-lab/LouderMe-Releases", None):
                held={"repository":repo,"state":"pending"}
                before=held.copy()
                with self.assertRaisesRegex(engine.EngineError,"GRANADA DEVELOPMENT HOLD"):
                    instance.dispatch(held,{"items":[held]})
                self.assertEqual(held,before)
            self.assertFalse(instance.state_dir.exists())

    def test_direct_legacy_recovery_never_loads_configuration(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        with patch.dict("os.environ", {"GRANADA_RECOVERY_AUTHORIZED":"1"}), \
                patch.object(recovery.config,"load") as load, \
                patch.object(recovery,"exclusive") as lock, \
                patch.object(recovery,"IsolatedEngine") as engine:
            with self.assertRaisesRegex(RuntimeError,"GRANADA DEVELOPMENT HOLD"):
                recovery.run_once(SimpleNamespace(config="private-config",root="private-root"))
            load.assert_not_called()
            lock.assert_not_called()
            engine.assert_not_called()

    def test_legacy_preparation_rejects_before_any_files_or_provider(self):
        import prepare_granada_recovery as prepare
        with patch("pathlib.Path.open") as opened, patch("socket.socket") as socket, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(prepare.main(),1)
        opened.assert_not_called()
        socket.assert_not_called()
        self.assertIn("GRANADA DEVELOPMENT HOLD",err.getvalue())

    def test_retired_powershell_launcher_has_no_effectful_commands(self):
        from pathlib import Path
        script=(Path(__file__).parent/"run_granada_recovery.ps1").read_text(encoding="utf-8")
        self.assertIn('throw "GRANADA DEVELOPMENT HOLD:',script)
        for token in ("Get-CimInstance","Get-Process","New-Item","Invoke-RestMethod",
                      "git clone","Register-WmiEvent","python -B","SetEnvironmentVariable"):
            self.assertNotIn(token,script)
