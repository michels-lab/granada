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
        from granada_engine.product_policy import blocked_reason
        for repo in ("michels-lab/granada", "MICHELS-LAB/GRANADA",
                     "realmichelduarte/LouderMe", "michels-lab/LouderMe-Releases"):
            item = {"id": "held", "repository": repo, "state": "pending"}
            outcome, reason = Engine.dispatch(object(), item, {"items": [item]})
            self.assertEqual(outcome, "blocked")
            self.assertEqual(item["state"], "blocked")
            self.assertEqual(reason, blocked_reason(repo))
        self.assertIsNone(blocked_reason("michels-lab/FoamLens"))
        self.assertIsNone(blocked_reason("michels-lab/MichelsLife"))
