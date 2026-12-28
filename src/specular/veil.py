"""Bounded Veil component tests for Pont."""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import subprocess
import sys
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from specular import components


def inventory(root: Path) -> dict[str, components.Actions]:
    def validate_model(path):
        text = path.read_text()
        for item in (
            "import Veil",
            "veil module Component",
            "#gen_state",
            "#gen_spec",
            "#gen_executable",
            "def input",
            "def observe",
            "end Component",
        ):
            if not re.search(r"(?m)^\s*" + re.escape(item) + r"\b", text):
                raise ValueError(f"{path}: missing {item}")

    return components.inventory(root, "model.lean", validate_model)


def check_labels(actions, labels):
    """Check the model's finite label projection bijectively without expanding a product."""
    expected = sum(math.prod(map(len, domains)) for domains in actions.values())
    if not isinstance(labels, list) or len(labels) != expected:
        raise ValueError(f"expected {expected} Veil labels")
    index = {}
    for i, (name, args) in enumerate(labels):
        if name not in actions or not isinstance(args, list) or len(args) != len(actions[name]):
            raise ValueError(f"unexpected Veil input {name} {args}")
        if any(type(n) is not int or n not in domain for n, domain in zip(args, actions[name], strict=True)):
            raise ValueError(f"out-of-domain Veil input {name} {args}")
        key = (name, *args)
        if key in index:
            raise ValueError(f"ambiguous Veil input {key}")
        index[key] = i
    return index


@contextmanager
def session(cmd, **kwargs):
    """Bound both the Lean interpreter and the incremental g3 session."""
    with subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, **kwargs
    ) as child:
        watchdog = threading.Timer(9, child.kill)
        watchdog.start()
        try:
            yield child
            child.stdin.close()
            tail = child.stdout.read()
            if child.wait():
                raise ValueError(f"{cmd[0]} failed or timed out: {tail[-2500:]}")
        finally:
            watchdog.cancel()
            if child.poll() is None:
                child.kill()


def read_veil(child):
    messages = []
    for line in child.stdout:
        if line.startswith("SPECULAR "):
            return json.loads(line.removeprefix("SPECULAR "))
        messages.append(line)
    raise ValueError("Veil execution failed or timed out\n" + "".join(messages)[-3000:])


def lean_model(folder, work, options):
    # Use the existing build directly. Lake can update dependency checkouts
    # during environment setup, even for an otherwise read-only run.
    root = options.veil
    lib = root / ".lake/build/lib/lean"
    if not (lib / "Veil.olean").is_file():
        raise ValueError(f"missing {lib}/Veil.olean. Run lake build Veil in {root}")
    paths = [lib, *sorted((root / ".lake/packages").glob("*/.lake/build/lib/lean"))]
    env = dict(os.environ, LEAN_PATH=os.pathsep.join(map(str, paths)))
    source = work / "Specular.lean"
    driver = Path(__file__).with_name("veil_driver.lean.tmpl").read_text()
    source.write_text((folder / "model.lean").read_text() + "\n" + driver)
    # Veil may check assertions during elaboration. Lean's interpreter
    # needs the native cvc5 binding even when the action later fails.
    native = root / ".lake/packages/cvc5/.lake/build/lib"
    libraries = [native / f"libcvc5_cvc5.{suffix}" for suffix in ("so", "dylib")]
    flags = [f"--load-dynlib={lib}" for lib in libraries if lib.is_file()]
    return session([options.lean, *flags, "--run", str(source)], cwd=root, env=env)


class Sampler:
    """SECDEV 2019 Figure 1 with the enabled finite labels as the hard relation."""

    def __init__(self, child, actions, labels):
        self.child = child
        self.actions = actions
        self.labels = labels
        self.relaxations = 0
        self.send("(set-option :produce-unsat-cores true)")
        self.send("(declare-const choice Int)")
        for n in range(max(map(len, actions.values()))):
            self.send(f"(declare-const p{n} Bool)")

    def send(self, text):
        print(text, file=self.child.stdin)

    def ask(self, text):
        self.send(text)
        self.child.stdin.flush()
        result = self.child.stdout.readline().strip()
        if not result or result.startswith("(error"):
            raise ValueError(f"g3 failure or timeout: {result}")
        return result

    def choose(self, enabled, rng):
        name = rng.choice(sorted({self.labels[i][0] for i in enabled}))
        ids = sorted(i for i in enabled if self.labels[i][0] == name)
        prefs = [rng.choice(domain) for domain in self.actions[name]]
        for i in ids:
            if self.labels[i][1] == prefs:
                return i  # The random sample itself witnesses satisfiability.

        def one_of(indices):
            terms = " ".join(f"(= choice {i})" for i in indices)
            return f"(or {terms})" if terms else "false"

        self.send("(push)")
        self.send(f"(assert {one_of(ids)})")
        soft = []
        for n, value in enumerate(prefs):
            symbol = f"p{n}"
            soft.append(symbol)
            matches = one_of(i for i in ids if self.labels[i][1][n] == value)
            self.send(f"(assert (=> {symbol} {matches}))")
        while True:
            status = self.ask(f"(check-sat-assuming ({' '.join(soft)}))")
            if status == "sat":
                break
            if status != "unsat":
                raise ValueError(f"unexpected g3 result {status}")
            core = self.ask("(get-unsat-core)").strip("()").split()
            if not core or not set(core) <= set(soft):
                raise ValueError("invalid g3 unsatisfiable core")
            soft.remove(rng.choice(sorted(core)))
            self.relaxations += 1
        result = self.ask("(get-value (choice))")
        self.send("(pop)")
        match = re.fullmatch(r"\(\(choice (\d+)\)\)", result)
        if not match or int(match[1]) not in ids:
            raise ValueError(f"invalid g3 projection {result}")
        return int(match[1])


def explore(folder, actions, work, options):
    sampled = options.mode == "random"
    cases = []
    suite = {"seed": options.seed, "depth": options.depth, "cases": cases}
    with ExitStack() as stack:
        model = stack.enter_context(lean_model(folder, work, options))
        labels = read_veil(model)
        index = check_labels(actions, labels)
        if sampled:
            child = stack.enter_context(
                session([options.g3, "-in"], env=dict(os.environ, GO_DSIM_SEED=str(options.seed)))
            )
            sampler = Sampler(child, actions, labels)
        else:
            order = [index[tuple(c)] for c in components.solve(actions, options.g3)]

        # A query expands one prefix. Lean retains the ancestors so sibling
        # branches can reuse their common prefix without re-running the model.
        def visit(path, last, rng):
            if len(path) == options.depth:
                cases.append(path)
                return
            print(json.dumps([len(path), last]), file=model.stdin, flush=True)
            try:
                enabled = dict(read_veil(model))
            except ValueError as exc:
                raise ValueError(f"{folder.name} after {path}: {exc}") from exc
            if not enabled:
                if not path:
                    raise ValueError(f"{folder.name}: no enabled initial action")
                cases.append(path)
                return
            selected = [sampler.choose(enabled, rng)] if sampled else order
            for i in selected:
                if i in enabled:
                    name, args = labels[i]
                    call = {"Method": name, "Args": args, "Want": enabled[i]}
                    visit([*path, call], i, rng)

        if sampled:
            for i in range(options.runs):
                visit([], 0, random.Random(options.seed + i))
            suite.update(mode="random", domains=actions, relaxations=sampler.relaxations)
            sampler.send("(exit)")
        else:
            visit([], 0, None)
    return suite


def run_component(folder, actions, options):
    if options.mode == "exhaustive":
        size = sum(math.prod(map(len, ds)) for ds in actions.values())
        if size**options.depth > options.max_cases:
            raise ValueError(f"{size**options.depth} traces exceed --max-cases={options.max_cases}")
    with tempfile.TemporaryDirectory(prefix="specular-veil-") as temp:
        work = Path(temp).resolve()
        suite = explore(folder, actions, work, options)
        traces = suite["cases"]
        print(
            f"{folder.name}: {options.mode}, {len(traces)} traces, {sum(map(len, traces))} steps, seed {options.seed}",
            flush=True,
        )
        if options.mode == "random":
            print(
                f"  {sum(len(t) < options.depth for t in traces)} early stops, {suite['relaxations']} relaxed preferences"
            )
        print("  Veil model passed", flush=True)
        ws = components.Workspace(work, folder, options)
        ws.publish(json.dumps(suite, separators=(",", ":"), ensure_ascii=False).encode())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, prog="specular veil-test")
    components.add_test_options(parser)
    parser.add_argument("--g3", default="g3")
    parser.add_argument("--lean", default="lean")
    parser.add_argument(
        "--veil", type=Path, default=Path.home() / "go/src/github.com/verse-lab/veil", help="built Veil checkout"
    )
    args = parser.parse_args(argv)
    components.validate_options(parser, args)
    for tool in ("go", "lean", "g3"):
        path = getattr(args, tool)
        if os.sep in path:
            setattr(args, tool, str(Path(path).absolute()))
    args.veil = args.veil.resolve()
    root = args.specs.resolve()
    try:
        items = inventory(root)
        if args.component and args.component not in items:
            parser.error(f"unknown component {args.component}")
        for name, actions in items.items():
            if not args.component or args.component == name:
                run_component(root / name, actions, args)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
