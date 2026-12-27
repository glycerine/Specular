"""Ivy component generation and bounded differential replay."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from specular import ivy

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples" / "ivy"


class IvyTests(unittest.TestCase):
    def test_bad_domains(self):
        for domains in ([[0, 0]], [[]], [[True]], [["x"]], "bad"):
            with self.subTest(domains=domains), self.assertRaises(ValueError):
                ivy.validate_actions({"ExtPut": domains})

    def test_empty_inventory(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            ivy.inventory(Path(d))

    @unittest.skipUnless(shutil.which("g3"), "needs g3")
    def test_solver_exhaustion(self):
        calls = ivy.solve({"ExtPut": [[-1, 3], [0, 1]], "ExtClear": []}, "g3")
        self.assertEqual(
            calls, [["ExtClear"], ["ExtPut", -1, 0], ["ExtPut", -1, 1], ["ExtPut", 3, 0], ["ExtPut", 3, 1]]
        )

    @unittest.skipUnless(os.getenv("SPECULAR_IVY_INTEGRATION"), "requires Pont, Go Ivy and g3")
    def test_real_components_and_mutant(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copytree(EXAMPLE, root, dirs_exist_ok=True)
            cmd = [
                sys.executable,
                str(ROOT / "src/specular/ivy.py"),
                "specs",
                "--target",
                "target",
                "--depth",
                "2",
                "--seed",
                "42",
            ]

            def run(success):
                p = subprocess.run(cmd, cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual(p.returncode == 0, success, p.stdout)
                return p.stdout

            run(True)
            trace = root / "specs/slot/cases.json"
            saved = trace.read_bytes()
            self.assertEqual(len(json.loads(saved)["cases"]), 16)
            self.assertTrue((root / "specs/switcher/cases.json").is_file())
            run(True)
            self.assertEqual(saved, trace.read_bytes())
            sut = root / "target/component.go"
            sut.write_text(sut.read_text().replace("color != 0", "color != 1"))
            self.assertIn("mismatch", run(False))

    @unittest.skipUnless(os.getenv("SPECULAR_IVY_INTEGRATION"), "requires Pont, Go Ivy and g3")
    def test_failing_model_stops_before_adapter(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copytree(EXAMPLE, root, dirs_exist_ok=True)
            model = root / "specs/slot/model.ivy"
            model.write_text(model.read_text().replace("assert ok -> held", "assert false"))
            cmd = [
                sys.executable,
                str(ROOT / "src/specular/ivy.py"),
                "specs",
                "--target",
                "target",
                "--depth",
                "1",
                "--seed",
                "42",
            ]
            result = subprocess.run(cmd, cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("ivy assert failed", result.stdout)
            self.assertNotIn("implementation passed", result.stdout)

    def test_generation_contract(self):
        from specular.phaselib import PHASES, Workspace

        with tempfile.TemporaryDirectory() as d:
            ws = Workspace(["demo"], artifact=str(EXAMPLE / "target"), cwd=Path(d))
            phase = PHASES["ivy"]
            self.assertTrue(phase.check(ws, ["demo"]))
            prompt = phase.build_prompt(ws, "demo")
            self.assertIn("#lang ivy1.7", prompt)
            self.assertIn(str(EXAMPLE / "target"), prompt)
            self.assertIn("newComponent", prompt)
            root = ws.work_dir("demo") / "ivy"
            shutil.copytree(EXAMPLE / "specs", root)
            self.assertFalse(phase.finalize_outputs(ws, ["demo"], adapter=Path(d), dry_run=False))
            (root / "slot/model.ivy").write_text("#lang ivy1.6")
            self.assertTrue(phase.finalize_outputs(ws, ["demo"], adapter=Path(d), dry_run=False))


if __name__ == "__main__":
    unittest.main()
