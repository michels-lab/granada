"""Windows disabled task definition: exact command and non-execution contract."""
import os
import tempfile
import unittest
from pathlib import Path
import xml.etree.ElementTree as ET
from unittest.mock import patch

from granada_engine import windows_checkpoint_task as w, checkpoint_schedule as s
from granada_engine import config, recovery_profile as profile
from granada_engine.store import save_json

SID="S-1-5-21-123-456-789-1001"
ID="a"*32
NS={"t":w.NAMESPACE}
NOW=1_800_000_000


class WindowsDefinitionTests(unittest.TestCase):
    def render(self, root=r"C:\\Fixture Repo", config_path=r"D:\\Private Profile\\config.json",
               pythonw=r"C:\\Python Env\\pythonw.exe", sid=SID, ident=ID, interval=30):
        return w.render(root,config_path,pythonw,sid,ident,interval,NOW)

    def test_disabled_single_instance_no_shell_no_retry_definition(self):
        xml=self.render()
        doc=ET.fromstring(xml)
        def field(path):
            return doc.findtext(path,namespaces=NS)
        self.assertEqual(field("t:Settings/t:Enabled"),"false")
        self.assertEqual(field("t:Triggers/t:TimeTrigger/t:Enabled"),"false")
        self.assertEqual(field("t:Settings/t:MultipleInstancesPolicy"),"IgnoreNew")
        self.assertEqual(field("t:Settings/t:StartWhenAvailable"),"false")
        self.assertEqual(field("t:Settings/t:AllowStartOnDemand"),"false")
        self.assertEqual(field("t:Settings/t:ExecutionTimeLimit"),"PT10M")
        self.assertEqual(field("t:Principals/t:Principal/t:LogonType"),"InteractiveToken")
        self.assertEqual(field("t:Principals/t:Principal/t:RunLevel"),"LeastPrivilege")
        self.assertEqual(field("t:Actions/t:Exec/t:Command"),r"C:\Python Env\pythonw.exe")
        args=field("t:Actions/t:Exec/t:Arguments")
        self.assertIn('"C:\\Fixture Repo\\tools\\granada.py"',args)
        self.assertIn('"D:\\Private Profile\\config.json"',args)
        self.assertIn("state-recovery schedule-tick --schedule-id "+ID,args)
        self.assertIsNone(doc.find("t:Settings/t:RestartOnFailure",NS))
        self.assertEqual(len(doc.findall("t:Actions/*",NS)),1)
        self.assertEqual(xml,self.render())

    def test_refuses_unc_env_alias_shell_and_system_sid(self):
        for kwargs in ({"root":r"\\server\\share"}, {"root":r"C:\\..\\fixture"},
                       {"config_path":r"C:\\%TEMP%\\config.json"},
                       {"pythonw":r"C:\\Windows\\cmd.exe"},
                       {"pythonw":r"C:\\python.exe"}, {"sid":"S-1-5-18"},
                       {"sid":"S-1-5-21-1-2-3-500"}, {"ident":"wrong"},
                       {"interval":1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.render(**kwargs)

    def test_export_is_platform_restricted_and_does_not_run_subprocess(self):
        if os.name=="nt":
            return
        with patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                w.plan(Path("/fixture"),{},ID,Path("/pythonw.exe"),SID,Path("/task.xml"))
            run.assert_not_called()

    @unittest.skipUnless(os.name=="nt","Windows filesystem definition fixture")
    def test_actual_windows_private_definition_export_and_tamper_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            base=Path(temp).resolve()
            root=base/"fixture repo"
            (root/"tools").mkdir(parents=True)
            (root/"tools"/"granada.py").write_text("# fixture, never executed")
            pythonw=base/"pythonw.exe"
            pythonw.write_bytes(b"fixture, never executed")
            legacy=config.default_config()
            legacy["worktree_root"]=str(base/"jobs")
            made=profile.create(root,legacy,base/"profile",base/"vault")
            cfg=config.load(root,Path(made["config"]))
            ident=s.create(root,cfg,30,now=NOW)["schedule_id"]
            dest=base/"task.xml"
            with patch("subprocess.run") as run:
                result=w.plan(root,cfg,ident,pythonw,SID,dest)
                self.assertFalse(result["scheduler_installed"])
                self.assertEqual(w.plan(root,cfg,ident,pythonw,SID,dest,verify=True)["status"],"schedule_windows_definition_verified")
                with self.assertRaises(ValueError):
                    w.plan(root,cfg,ident,pythonw,SID,dest)
                dest.write_bytes(b"tampered")
                with self.assertRaises(ValueError):
                    w.plan(root,cfg,ident,pythonw,SID,dest,verify=True)
                run.assert_not_called()


if __name__=="__main__":
    unittest.main()
