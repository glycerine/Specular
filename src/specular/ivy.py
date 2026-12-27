"""Bounded Ivy 1.7 component tests for Pont."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

Actions = dict[str, list[list[int]]]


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


def inventory(root: Path) -> dict[str, Actions]:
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
        if not (folder / "model.ivy").read_text().startswith("#lang ivy1.7\n"):
            raise ValueError(f"{name}: expected #lang ivy1.7")
        if not (folder / "adapter.go").read_text().strip():
            raise ValueError(f"{name}: missing implementation adapter")
    missing = {p.parent.name for p in root.glob("*/model.ivy")} - items.keys()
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


def run_component(folder: Path, actions: Actions, options) -> None:
    size = sum(math.prod(map(len, ds)) for ds in actions.values())
    random = options.mode == "random"
    count = options.runs if random else size**options.depth
    if count > options.max_cases:
        raise ValueError(f"{count} traces exceed --max-cases={options.max_cases}")
    suite = {"seed": options.seed, "depth": options.depth}
    if random:
        suite.update(mode="random", domains=actions, cases=[[] for _ in range(count)])
    else:
        calls = solve(actions, options.g3)
        suite["cases"] = [
            [{"Method": name, "Args": args} for name, *args in path]
            for path in itertools.product(calls, repeat=options.depth)
        ]
    print(
        f"{folder.name}: {options.mode}, {size} calls, {count} traces, depth {options.depth}, seed {options.seed}",
        flush=True,
    )
    env = dict(os.environ, GO_DSIM_SEED=str(options.seed), GOWORK="off", XTRACE_OFF="1")
    with tempfile.TemporaryDirectory(prefix="specular-ivy-") as temp:
        work = Path(temp).resolve()

        def run(*args):
            p = subprocess.run(args, cwd=work, env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if p.returncode:
                raise ValueError(f"{folder.name}: {args[0]} failed\n{p.stdout[-4000:]}")
            return p.stdout

        module = json.loads(run(options.go, "mod", "edit", "-json", str(options.target / "go.mod")))["Module"]["Path"]
        check = module + "/specularivy"
        run(options.go, "mod", "init", check)
        modules = [".", str(options.target)]
        if random and options.goivy != options.target:
            modules.append(str(options.goivy))
        run(options.go, "work", "init", *modules)
        env["GOWORK"] = str(work / "go.work")
        run(
            options.ivy2go,
            "target=gen" if random else "target=class",
            "package=oracle",
            f"outdir={work}",
            str(folder / "model.ivy"),
        )
        model = work / "model"
        template = Path(__file__).with_name("ivy_driver.go.tmpl").read_text()
        (model / "specular_test.go").write_text(template.replace("MODULE/model", check + "/model"))
        data = model / "suite.json"
        data.write_text(json.dumps(suite))
        if random:
            sampler = Path(__file__).with_name("ivy_random.go.tmpl").read_text()
            (model / "random_test.go").write_text(sampler.replace("MODULE/model", check + "/model"))
        adapter = model / "adapter_test.go"
        adapter.write_text(
            'package oracle_test\nimport "testing"\n'
            'func newComponent(*testing.T) func(string, []int) []any {panic("model pass")}\n'
        )

        def test(stage):
            env["IVY_PASS"] = stage
            run(
                options.go,
                "test",
                "-onethread",
                "-tags",
                "synctest",
                "-ldflags=-s -w",
                "-timeout=7s",
                "-count=1",
                "-run=^TestSpecular$",
                "./model",
            )
            print(f"  {stage} passed", flush=True)

        test("model")
        if random:
            recorded = json.loads(data.read_text())
            lengths = [len(trace) for trace in recorded["cases"]]
            if not all(lengths):
                raise ValueError("randomized model pass produced an empty trace")
            print(
                f"  {sum(lengths)} steps, {sum(n < options.depth for n in lengths)} early stops, "
                f"{recorded.get('relaxations', 0)} relaxed preferences",
                flush=True,
            )
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as output:
            output.write(data.read_bytes())
        Path(output.name).replace(folder / "cases.json")
        if not options.model_only:
            shutil.copyfile(folder / "adapter.go", adapter)
            test("implementation")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, prog="specular ivy-test")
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
    compiler = parser.add_mutually_exclusive_group()
    compiler.add_argument("--ivy2go", help="use an existing generator executable")
    compiler.add_argument("--goivy", type=Path, help="build ivy2go from this local checkout")
    parser.add_argument("--g3", help="g3 executable for exhaustive mode")
    args = parser.parse_args(argv)
    if not (0 <= args.seed < 2**64 and 1 <= args.depth <= 64 and args.max_cases > 0):
        parser.error("expected uint64 seed, depth 1..64 and positive case limit")
    if args.mode == "random":
        if args.g3:
            parser.error("random mode uses the g3 library linked into Go Ivy")
        args.runs = 32 if args.runs is None else args.runs
        if not 1 <= args.runs <= args.max_cases:
            parser.error("--runs must be between 1 and --max-cases")
        if args.ivy2go:
            parser.error("random mode builds its generator from --goivy PATH")
        args.goivy = (args.goivy or Path.home() / "ivy/goivy").resolve()
        if not (args.goivy / "go.mod").is_file():
            parser.error("random mode needs --goivy PATH to the Go Ivy module")
    elif args.runs is not None:
        parser.error("--runs requires --mode random")
    args.g3 = args.g3 or "g3"
    args.ivy2go = args.ivy2go or "ivy2go"
    args.target = args.target.resolve()
    for tool in ("go", "ivy2go", "g3"):
        value = getattr(args, tool)
        if os.sep in value:
            setattr(args, tool, str(Path(value).absolute()))
    try:
        root = args.specs.resolve()
        items = inventory(root)
        if args.component and args.component not in items:
            parser.error(f"unknown component {args.component}")
        with tempfile.TemporaryDirectory(prefix="specular-compiler-") as tools:
            if args.goivy:
                args.ivy2go = str(Path(tools).resolve() / "ivy2go")
                subprocess.run(
                    [args.go, "build", "-onethread", "-ldflags=-s -w", "-o", args.ivy2go, "./cmd/ivy2go"],
                    cwd=args.goivy,
                    env=dict(os.environ, GOWORK="off"),
                    check=True,
                )
            for name, actions in items.items():
                if not args.component or name == args.component:
                    run_component(root / name, actions, args)
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
