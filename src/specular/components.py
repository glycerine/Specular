"""Shared finite inventories and isolated Pont component replay."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

Actions = dict[str, list[list[int]]]


def add_test_options(parser):
    parser.add_argument("specs", type=Path, help="directory containing components.json")
    parser.add_argument("--target", type=Path, required=True, help="Go module root")
    parser.add_argument("--mode", choices=("exhaustive", "random"), default="exhaustive")
    parser.add_argument("--runs", type=int, help="traces per component in random mode (default 32)")
    parser.add_argument("--seed", default=1, type=int)
    parser.add_argument("--depth", default=2, type=int)
    parser.add_argument("--max-cases", default=4096, type=int)
    parser.add_argument("--model-only", action="store_true")
    parser.add_argument("--component", help="test only this inventory entry")
    parser.add_argument("--go", default="/usr/local/dev-go/go/bin/go")


def validate_options(parser, args):
    if not (0 <= args.seed < 2**64 and 1 <= args.depth <= 64 and args.max_cases > 0):
        parser.error("expected uint64 seed, depth 1..64 and positive case limit")
    if args.mode == "random":
        args.runs = 32 if args.runs is None else args.runs
        if not 1 <= args.runs <= args.max_cases:
            parser.error("--runs must be between 1 and --max-cases")
    elif args.runs is not None:
        parser.error("--runs requires --mode random")
    args.target = args.target.resolve()


def validate_actions(actions: Actions) -> None:
    if not isinstance(actions, dict) or not actions:
        raise ValueError("expected a nonempty action inventory")
    for name, domains in actions.items():
        if not re.fullmatch(r"Ext[A-Z][a-zA-Z0-9_]*", name) or not isinstance(domains, list):
            raise ValueError(f"invalid action {name}")
        for values in domains:
            if (
                not isinstance(values, list)
                or not values
                or any(type(v) is not int for v in values)
                or len(set(values)) != len(values)
            ):
                raise ValueError(f"{name} requires nonempty domains of distinct integers")


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate entry: {key}")
        result[key] = value
    return result


def inventory(root: Path, filename: str, validate_model) -> dict[str, Actions]:
    manifest = root / "components.json"
    if not manifest.is_file():
        raise ValueError(f"missing {manifest}")
    items = json.loads(manifest.read_text(), object_pairs_hook=unique)
    if not isinstance(items, dict) or not items:
        raise ValueError("expected a nonempty component inventory")
    for name, actions in items.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", name) or (root / name).is_symlink():
            raise ValueError(f"invalid component: {name}")
        validate_actions(actions)
        folder = root / name
        validate_model(folder / filename)
        if not (folder / "adapter.go").read_text().strip():
            raise ValueError(f"{name}: missing implementation adapter")
    missing = {p.parent.name for p in root.glob(f"*/{filename}")} - items.keys()
    if missing:
        raise ValueError(f"unregistered components: {sorted(missing)}")
    return items


def tuples(domains: list[list[int]], g3: str) -> list[list[int]]:
    """Enumerate finite projections. Block the entire tuple, never a single field."""
    if not domains:
        return [[]]
    found = set()
    with subprocess.Popen([g3, "-in"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
        assert p.stdin and p.stdout
        watchdog = threading.Timer(7, p.kill)
        watchdog.start()
        try:

            def send(line):
                print(line, file=p.stdin, flush=True)

            names = [f"x{i}" for i in range(len(domains))]
            for name, values in zip(names, domains, strict=True):
                send(f"(declare-const {name} Int)")
                send(f"(assert (and (>= {name} 0) (< {name} {len(values)})))")
            while True:
                send("(check-sat)")
                status = p.stdout.readline().strip()
                if status == "unsat":
                    break
                if status != "sat":
                    raise ValueError(f"g3 failed or timed out: {status!r}")
                row = []
                for name, values in zip(names, domains, strict=True):
                    send(f"(get-value ({name}))")
                    answer = p.stdout.readline().strip()
                    match = re.fullmatch(rf"\(\({name} (\d+)\)\)", answer)
                    if not match or int(match[1]) >= len(values):
                        raise ValueError(f"invalid g3 output: {answer}")
                    row.append(int(match[1]))
                if tuple(row) in found:
                    raise ValueError("g3 repeated a blocked tuple")
                found.add(tuple(row))
                binding = " ".join(f"(= {n} {i})" for n, i in zip(names, row, strict=True))
                send(f"(assert (not (and {binding})))")
            send("(exit)")
            if p.wait() or len(found) != math.prod(map(len, domains)):
                raise ValueError("incomplete g3 enumeration")
        finally:
            watchdog.cancel()
            if p.poll() is None:
                p.kill()
    return [[d[i] for d, i in zip(domains, row, strict=True)] for row in sorted(found)]


def solve(actions: Actions, g3: str) -> list[list]:
    validate_actions(actions)
    return [[name, *args] for name in sorted(actions) for args in tuples(actions[name], g3)]


class Workspace:
    """Build outside the target, with a temporary go.work for its imports."""

    def __init__(self, work, folder, options, *extra_modules):
        self.work = work.resolve()
        self.folder = folder
        self.options = options
        self.env = dict(os.environ, GO_DSIM_SEED=str(options.seed), GOWORK="off", XTRACE_OFF="1")
        module = json.loads(self.run(options.go, "mod", "edit", "-json", str(options.target / "go.mod")))["Module"][
            "Path"
        ]
        self.module = module + "/specularcheck"
        self.run(options.go, "mod", "init", self.module)
        modules = dict.fromkeys([options.target, *extra_modules])
        self.run(options.go, "work", "init", ".", *map(str, modules))
        self.env["GOWORK"] = str(self.work / "go.work")

    def run(self, *args):
        p = subprocess.run(
            args, cwd=self.work, env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        if p.returncode:
            raise ValueError(f"{self.folder.name}: {args[0]} failed\n{p.stdout[-4000:]}")
        return p.stdout

    def test(self, stage, package):
        shutil.copyfile(Path(__file__).with_name("component_driver.go.tmpl"), self.work / package / "component_test.go")
        self.run(
            self.options.go,
            "test",
            "-onethread",
            "-tags",
            "synctest",
            "-ldflags=-s -w",
            "-timeout=7s",
            "-count=1",
            "-run=^TestSpecular$",
            f"./{package}",
        )
        print(f"  {stage} passed", flush=True)

    def publish(self, data: bytes):
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False) as output:
            output.write(data)
        Path(output.name).replace(self.folder / "cases.json")
        if not self.options.model_only:
            replay = self.work / "replay"
            replay.mkdir()
            (replay / "suite.json").write_bytes(data)
            shutil.copyfile(self.folder / "adapter.go", replay / "adapter_test.go")
            shutil.copyfile(Path(__file__).with_name("replay_driver.go.tmpl"), replay / "replay_test.go")
            self.test("implementation", "replay")
