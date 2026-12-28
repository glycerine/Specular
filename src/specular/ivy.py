"""Bounded Ivy 1.7 component tests for Pont."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from specular import components
from specular.components import Actions, solve
from specular.components import validate_actions as validate_actions


def inventory(root: Path) -> dict[str, Actions]:
    def validate_model(path: Path):
        if not path.read_text().startswith("#lang ivy1.7\n"):
            raise ValueError(f"{path.parent.name}: expected #lang ivy1.7")

    return components.inventory(root, "model.ivy", validate_model)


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
    with tempfile.TemporaryDirectory(prefix="specular-ivy-") as temp:
        work = Path(temp).resolve()
        extra = [options.goivy] if random else []
        ws = components.Workspace(work, folder, options, *extra)
        check = ws.module
        ws.run(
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
        ws.test("model", "model")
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
        ws.publish(data.read_bytes())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, prog="specular ivy-test")
    components.add_test_options(parser)
    compiler = parser.add_mutually_exclusive_group()
    compiler.add_argument("--ivy2go", help="use an existing generator executable")
    compiler.add_argument("--goivy", type=Path, help="build ivy2go from this local checkout")
    parser.add_argument("--g3", help="g3 executable for exhaustive mode")
    args = parser.parse_args(argv)
    components.validate_options(parser, args)
    if args.mode == "random":
        if args.g3:
            parser.error("random mode uses the g3 library linked into Go Ivy")
        if args.ivy2go:
            parser.error("random mode builds its generator from --goivy PATH")
        args.goivy = (args.goivy or Path.home() / "ivy/goivy").resolve()
        if not (args.goivy / "go.mod").is_file():
            parser.error("random mode needs --goivy PATH to the Go Ivy module")
    args.g3 = args.g3 or "g3"
    args.ivy2go = args.ivy2go or "ivy2go"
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
