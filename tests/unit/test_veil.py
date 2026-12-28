"""Veil generation contract, traversal, and replay on Pont."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from specular import veil
from specular.phaselib import PHASES, Workspace

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "examples/veil/specs"
TARGET = ROOT / "examples/ivy/target"


class VeilTests(unittest.TestCase):
    def test_generation_contract(self):
        with tempfile.TemporaryDirectory() as d:
            ws = Workspace(["demo"], artifact=str(TARGET), cwd=Path(d))
            phase = PHASES["veil"]
            self.assertTrue(phase.check(ws, ["demo"]))
            prompt = phase.build_prompt(ws, "demo")
            for text in ("#gen_executable", "newComponent", str(TARGET), str(ws.work_dir("demo") / "veil")):
                self.assertIn(text, prompt)
            root = ws.work_dir("demo") / "veil"
            shutil.copytree(EXAMPLE, root)
            self.assertFalse(phase.finalize_outputs(ws, ["demo"], adapter=Path(d), dry_run=False))
            (root / "slot/model.lean").write_text("import Veil")
            self.assertTrue(phase.finalize_outputs(ws, ["demo"], adapter=Path(d), dry_run=False))

    def test_label_mapping(self):
        actions = {"ExtPut": [[1, 2]]}
        for labels in ([["ExtPut", [1]]], [["ExtPut", [1]], ["ExtPut", [1]]], [["ExtPut", [1]], ["ExtPut", [3]]]):
            with self.subTest(labels=labels), self.assertRaises(ValueError):
                veil.check_labels(actions, labels)


@unittest.skipUnless(os.getenv("SPECULAR_VEIL_INTEGRATION"), "requires built Veil, Pont and g3")
class VeilIntegration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        shutil.copytree(EXAMPLE, self.root / "specs")
        shutil.copytree(TARGET, self.root / "target")
        self.slot = self.root / "specs/slot"

    def run_cases(self, *args, success=True):
        cmd = [str(ROOT / "specular"), "veil-test", "specs", "--target", "target", "--seed", "42", *args]
        p = subprocess.run(cmd, cwd=self.root, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(p.returncode == 0, success, p.stdout)
        return p.stdout

    def test_exhaustive(self):
        self.run_cases("--depth", "3")
        for name, size in [("slot", 64), ("switcher", 8)]:
            cases = json.loads((self.root / "specs" / name / "cases.json").read_text())["cases"]
            self.assertEqual(len(cases), size)
            self.assertEqual(len({json.dumps(c) for c in cases}), size)

    def test_invariant_failure(self):
        model = self.slot / "model.lean"
        model.write_text(model.read_text().replace("accepted → held", "¬ held"))
        output = self.run_cases("--component", "slot", "--model-only", success=False)
        self.assertIn("invariant violation", output)
        self.assertFalse((self.slot / "cases.json").exists())

    def test_assertion_failure(self):
        model = self.root / "specs/switcher/model.lean"
        model.write_text(model.read_text().replace("assert enabled = v", "assert false"))
        output = self.run_cases("--component", "switcher", "--model-only", success=False)
        self.assertIn("Veil assertion failed", output)
        self.assertIn("ExtChange", output)

    def test_mismatch(self):
        source = self.root / "target/component.go"
        source.write_text(source.read_text().replace("color != 0", "color != 1"))
        output = self.run_cases("--component", "slot", success=False)
        self.assertIn("mismatch seed=42", output)
        self.assertIn("ExtPut", output)

    def test_random_guards(self):
        model = self.slot / "model.lean"
        model.write_text(
            model.read_text()
            .replace("  accepted := !held", "  require ¬ held\n  require c ≠ 0\n  accepted := !held")
            .replace("action clear {", "action clear {\n  require held")
        )
        self.run_cases("--component", "slot", "--mode", "random", "--depth", "6", "--runs", "8")
        data = json.loads((self.slot / "cases.json").read_text())
        self.assertEqual(len(data["cases"]), 8)
        self.assertGreater(data["relaxations"], 0)
        for trace in data["cases"]:
            self.assertEqual([c["Method"] for c in trace], ["ExtPut", "ExtClear"] * 3)
            for c in trace[::2]:
                self.assertIn(c["Args"], [[1], [2]])


if __name__ == "__main__":
    unittest.main()
