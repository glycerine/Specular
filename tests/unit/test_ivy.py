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
    def test_random_limits(self):
        from contextlib import redirect_stderr
        from io import StringIO

        for flags in (
            ["--runs", "1"],
            ["--mode", "random", "--runs", "0"],
            ["--mode", "random", "--runs", "4", "--max-cases", "3"],
            ["--mode", "random", "--g3", "g3"],
        ):
            with self.subTest(flags=flags), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as cm:
                ivy.main([str(EXAMPLE / "specs"), "--target", str(EXAMPLE / "target"), *flags])
            self.assertEqual(cm.exception.code, 2)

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

    @unittest.skipUnless(os.getenv("SPECULAR_IVY_INTEGRATION"), "requires Pont and Go Ivy")
    def test_random_replay(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copytree(EXAMPLE, root, dirs_exist_ok=True)
            cmd = [
                sys.executable,
                str(ROOT / "src/specular/ivy.py"),
                "specs",
                "--target",
                "target",
                "--mode",
                "random",
                "--runs",
                "5",
                "--depth",
                "12",
                "--component",
                "slot",
                "--max-cases",
                "5",
                "--seed",
            ]

            def sample(seed):
                result = subprocess.run(
                    [*cmd, str(seed)], cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                return json.loads((root / "specs/slot/cases.json").read_bytes())

            first = sample(42)
            self.assertEqual(first["mode"], "random")
            self.assertEqual([len(trace) for trace in first["cases"]], [12] * 5)
            self.assertEqual(first["seed"], 42)
            self.assertEqual(first["domains"], {"ExtPut": [[0, 1, 2]], "ExtClear": []})
            self.assertGreater(len({json.dumps(t) for t in first["cases"]}), 1)

    @unittest.skipUnless(os.getenv("SPECULAR_IVY_INTEGRATION"), "requires Pont and Go Ivy")
    def test_random_guard_repair(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copytree(EXAMPLE, root, dirs_exist_ok=True)
            specs = root / "specs"
            (specs / "slot/model.ivy").write_text("""#lang ivy1.7
individual full : bool
after init { full := false }
action put(x:bool,y:bool,z:bool) returns (ok:bool) = {
    require ~full;
    require x ~= y;
    require z;
    full := true;
    ok := true;
    assert full
}
export put
""")
            items = json.loads((specs / "components.json").read_text())
            items["slot"] = {"ExtPut": [[0, 1], [0, 1], [0, 1]]}
            (specs / "components.json").write_text(json.dumps(items))
            cmd = [
                sys.executable,
                str(ROOT / "src/specular/ivy.py"),
                "specs",
                "--target",
                "target",
                "--mode",
                "random",
                "--runs",
                "12",
                "--depth",
                "3",
                "--component",
                "slot",
                "--model-only",
                "--seed",
                "7",
            ]
            p = subprocess.run(cmd, cwd=root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(p.returncode, 0, p.stdout)
            data = json.loads((specs / "slot/cases.json").read_text())
            self.assertEqual(len(data["cases"]), 12)
            for trace in data["cases"]:
                self.assertEqual(len(trace), 1)
                x, y, z = trace[0]["Args"]
                self.assertNotEqual(x, y)
                self.assertEqual(z, 1)
            self.assertGreater(data["relaxations"], 0)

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
