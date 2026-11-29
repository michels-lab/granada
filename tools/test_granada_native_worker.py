import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from granada_native_worker import (create_file, extract_code, validate_target,
                                   digest, edit_preimage, replace_file,
                                   validate_context, load_context, context_digests,
                                   add_reference_imports, safe_path, assert_worktree_scope)
import subprocess

class NativeWorkerTests(unittest.TestCase):
    def test_worktree_scope_rejects_unrelated_and_staged_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def run(*args):
                return subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True)
            run("init")
            (root / "stats.py").write_text("def f(): return 1\n", encoding="utf-8")
            (root / "rules.py").write_text("VALUE = 1\n", encoding="utf-8")
            run("add", "stats.py", "rules.py")
            run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "base")
            base = run("rev-parse", "HEAD").stdout.decode().strip()
            assert_worktree_scope(root, "stats.py", base, allow_target=False)
            (root / "stats.py").write_text("def f(): return 2\n", encoding="utf-8")
            assert_worktree_scope(root, "stats.py", base)
            with self.assertRaises(ValueError):
                assert_worktree_scope(root, "stats.py", base, allow_target=False)
            (root / "rules.py").write_text("VALUE = 2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                assert_worktree_scope(root, "stats.py", base)
            run("restore", "rules.py")
            (root / "unexpected.js").write_text("const a = 1;", encoding="utf-8")
            with self.assertRaises(ValueError):
                assert_worktree_scope(root, "stats.py", base)
            (root / "unexpected.js").unlink()
            run("add", "stats.py")
            with self.assertRaises(ValueError):
                assert_worktree_scope(root, "stats.py", base)
            with self.assertRaises(ValueError):
                assert_worktree_scope(root, "stats.py", "0" * 40)

    def test_nested_paths_and_languages(self):
        for name in ("src/math.js", "src/ui/Card.tsx", "app/main.kt", "native/solver.cpp", "config/settings.json"):
            self.assertEqual(validate_target(name), name)
        for name in ("/a.py", "C:/a.py", "src/../x.py", "src\\x.py", "src/.git/x.py",
                     "src/NUL.py", "node_modules/x.js", "src//x.py", "secrets.json", "src/a.exe"):
            with self.assertRaises(ValueError):
                validate_target(name)

    def test_nested_path_guard_and_atomic_edit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            path = create_file(root, "src/math.js", "export function f() { return 2; }")
            before = path.read_bytes()
            replace_file(root, "src/math.js", before, "export function f() { return 3; }")
            self.assertIn("return 3", path.read_text())
            with self.assertRaises(ValueError):
                create_file(root, "missing/math.js", "export const x = 1;")
            with tempfile.TemporaryDirectory() as outside:
                try:
                    (root / "escape").symlink_to(outside, target_is_directory=True)
                except (OSError, NotImplementedError):
                    return  # Windows may require developer mode for symlinks.
                with self.assertRaises(ValueError):
                    safe_path(root, "escape/a.js")

    def test_language_specific_extraction(self):
        self.assertEqual(extract_code("```typescript\nexport const x: number = 2;\n```", "src/x.ts"), "export const x: number = 2;\n")
        self.assertEqual(extract_code('{"limit": 2}', "config.json"), '{"limit": 2}\n')
        for value in ('{"x":1,"x":2}', '{"x": NaN}', 'not json'):
            with self.assertRaises(ValueError):
                extract_code(value, "config.json")
        with self.assertRaises(ValueError):
            extract_code("```python\ndef f(): pass\n```", "x.js")

    def test_batch_manifest_rejects_missing_extra_duplicate_and_invalid_files(self):
        import json
        from granada_native_worker import parse_batch
        names = ["a.py", "b.py"]
        valid = {"a.py": "def f(): return 1", "b.py": "def g(): return 2"}
        self.assertEqual(set(parse_batch(json.dumps(valid), names)), set(names))
        for proposal in ({"a.py": valid["a.py"]}, dict(valid, **{"c.py": "def h(): pass"}),
                         dict(valid, **{"b.py": "invalid syntax!"})):
            with self.assertRaises((ValueError, SyntaxError)):
                parse_batch(json.dumps(proposal), names)
        with self.assertRaises(ValueError):
            parse_batch('{"a.py":"x","a.py":"y","b.py":"z"}', names)

    def test_batch_rolls_back_when_second_write_fails(self):
        from unittest.mock import patch
        import granada_native_worker as worker
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = {"a.py": b"def f(): return 1\r\n", "b.py": b"def g(): return 2\n"}
            for name, data in before.items():
                (root / name).write_bytes(data)
            proposal = {"a.py": "def f(): return 3", "b.py": "def g(): return 4"}
            original = worker.replace_file
            def fail_second(root, name, data, code):
                if name == "b.py":
                    raise OSError("simulated failure")
                return original(root, name, data, code)
            with patch.object(worker, "replace_file", side_effect=fail_second):
                with self.assertRaises(OSError):
                    worker.apply_batch(root, before, proposal)
            self.assertEqual({name: (root / name).read_bytes() for name in before}, before)
            manifest = worker.apply_batch(root, before, proposal)
            self.assertEqual(manifest, worker.target_digests(root, list(before)))

    def test_batch_preimage_validation_prevents_partial_write(self):
        from granada_native_worker import apply_batch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            before = {"a.py": b"def f(): return 1\n", "b.py": b"def g(): return 2\n"}
            for name, data in before.items():
                (root / name).write_bytes(data)
            (root / "b.py").write_text("def g(): return 9\n")
            with self.assertRaises(ValueError):
                apply_batch(root, before, {"a.py": "def f(): return 3", "b.py": "def g(): return 4"})
            self.assertEqual((root / "a.py").read_bytes(), before["a.py"])

    def test_batch_target_and_reference_overlap_rejected(self):
        from granada_native_worker import validate_targets, validate_context
        with self.assertRaises(ValueError):
            validate_targets(["a.py", "A.py"])
        with self.assertRaises(ValueError):
            validate_targets(["a.py", "b.py", "c.py", "d.py"])
        with self.assertRaises(ValueError):
            validate_context(["b.py"], ["a.py", "b.py"])

    def test_fenced_python(self):
        self.assertEqual(extract_code("```python\ndef f():\n    return 2\n```"), "def f():\n    return 2\n")

    def test_single_fenced_code_with_explanation(self):
        source = "Here is the corrected file:\n```python\ndef f():\n    return 2\n```\nExplanation."
        self.assertEqual(extract_code(source), "def f():\n    return 2\n")
        with self.assertRaises(ValueError):
            extract_code(source + "\n```python\ndef g():\n    return 3\n```")
        with self.assertRaises(ValueError):
            extract_code("```python\ndef f():\n    return 2")

    def test_reference_import_repair_generalizes(self):
        source = '"""Module."""\nfrom __future__ import annotations\n\ndef f(x):\n    return config.VALUE + x\n'
        fixed, names = add_reference_imports(source, {"config.py": b"VALUE = 2"})
        self.assertEqual(names, ["config"])
        self.assertIn("from __future__ import annotations\nimport config\n", fixed)
        self.assertEqual(add_reference_imports(fixed, {"config.py": b""}), (fixed, []))

    def test_reference_repair_avoids_unknown_and_bound_names(self):
        for source, context in (
            ("def f(config):\n    return config.VALUE\n", {"config.py": b""}),
            ("def f():\n    return unknown.VALUE\n", {"config.py": b""}),
            ("def f():\n    return test_stats.VALUE\n", {"test_stats.py": b""}),
            ("import config\ndef f():\n    return config.VALUE\n", {"config.py": b""}),
        ):
            self.assertEqual(add_reference_imports(source, context), (source, []))

    def test_reject_invalid_or_empty(self):
        for source in ("", "not valid python!", "print(1)"):
            with self.assertRaises((ValueError, SyntaxError)):
                extract_code(source)

    def test_no_overwrite_or_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = create_file(tmp, "stats.py", "def f():\n    return 2")
            self.assertTrue(p.exists())
            with self.assertRaises(ValueError):
                create_file(tmp, "stats.py", "def f():\n    return 3")
            for name in ("../out.py", "C:/x.py", "NUL.py", ".git/config", "test.txt"):
                with self.assertRaises(ValueError):
                    validate_target(name)

    def test_edit_and_compare_preimage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = create_file(tmp, "stats.py", "def f():\n    return 2")
            before = path.read_bytes()
            replace_file(tmp, "stats.py", before, "def f():\n    return 3")
            self.assertIn("return 3", path.read_text())
            with self.assertRaises(ValueError):
                replace_file(tmp, "stats.py", before, "def f():\n    return 4")
            with self.assertRaises(ValueError):
                edit_preimage(tmp, "stats.py", digest(before))
            self.assertEqual(edit_preimage(tmp, "stats.py", digest(path.read_bytes())), path.read_bytes())

    def test_initial_edit_requires_clean_tracked_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(*args):
                subprocess.run(["git", "-C", tmp, *args], check=True,
                               capture_output=True)
            run("init")
            path = create_file(tmp, "stats.py", "def f():\n    return 2")
            with self.assertRaises(ValueError):
                edit_preimage(tmp, "stats.py")
            run("add", "stats.py")
            run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "base")
            self.assertEqual(edit_preimage(tmp, "stats.py"), path.read_bytes())
            path.write_text("def f():\n    return 3\n")
            with self.assertRaises(ValueError):
                edit_preimage(tmp, "stats.py")

    def test_context_limits_and_target_exclusion(self):
        for names in (["stats.py"], ["STATS.py"], ["../x.py"], ["a.py", "A.py"],
                      ["a.py", "b.py", "c.py", "d.py"]):
            with self.assertRaises(ValueError):
                validate_context(names, "stats.py")
        self.assertEqual(validate_context(["rules.py"], "stats.py"), ["rules.py"])

    def test_context_only_clean_tracked_files_and_total_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            def run(*args):
                subprocess.run(["git", "-C", tmp, *args], check=True, capture_output=True)
            run("init")
            root = Path(tmp)
            a = root / "rules.py"
            b = root / "extra.py"
            a.write_text("RULE = 2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_context(tmp, ["rules.py"], "stats.py")
            b.write_text("#" + "x" * 5998, encoding="utf-8")
            run("add", "rules.py", "extra.py")
            run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "refs")
            self.assertEqual(load_context(tmp, ["rules.py"], "stats.py")["rules.py"], a.read_bytes())
            self.assertEqual(context_digests(tmp, ["rules.py"], "stats.py")["rules.py"], digest(a.read_bytes()))
            with self.assertRaises(ValueError):
                load_context(tmp, ["rules.py", "extra.py"], "stats.py")
            a.write_text("RULE = 3\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_context(tmp, ["rules.py"], "stats.py")

if __name__ == "__main__":
    unittest.main()
