"""Command line entry points. JSON is the automation interface."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import z3

from .audit import diff, lock, read, scan
from .emit import export
from .language import execute, load_program, parse_program, source
from .model import Model, digest, need
from .native import compile_app, is_app
from .rattle import replace_body
from .report import report


def save(path, data):
    if path:
        with path.open("x", encoding="utf8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data, indent=2) + "\n")


def program_output(path, data):
    need(not path or path.suffix != ".rt", "Use .rbx or JSON for models, or emit a crate")
    if path and path.suffix == ".rbx":
        text = source(data)
        need(
            parse_program(text) == dict({"bits": 8}, **data),
            "Cannot losslessly serialize as .rbx. Use JSON",
        )
        return text
    return data


def checked(m, engine, root):
    """Build fresh outputs, never use a verdict left by an earlier invocation."""
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "crate"
        export(m, target, root)
        if engine == "antt":
            argv = ["antt", "check", "--no-cache", "src"]
            cwd = target / "math"
        else:
            need(
                platform.system() == "Linux" and platform.machine() == "x86_64",
                "Rattle requires x86-64 Linux",
            )
            argv = ["bazel", "build", "//:generated"]
            cwd = target
        exe = shutil.which(argv[0])
        need(exe, f"{argv[0]} is not installed")
        argv[0] = str(Path(exe).absolute())
        run = subprocess.run(
            argv,
            cwd=cwd,
            timeout=1800,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf8",
            errors="replace",
        )
        return dict(
            engine=engine,
            model_sha256=digest(m.data),
            scope="arithmetic lemmas" if engine == "antt" else "Rattle library build",
            contract=m.lock,
            exit=run.returncode,
            log=run.stdout[-6000:],
        )


def parser():
    p = argparse.ArgumentParser(prog="rattlebench")
    commands = p.add_subparsers(dest="cmd", required=True)
    for name, helptext in [
        ("infer", "Draft a contract from examples"),
        ("critique", "Find weak or impossible contracts"),
        ("run", "Run a trusted application or interpret a scalar function"),
        ("build", "Compile a native application with Go 1.22+"),
        ("check", "Find errors in a contract and body"),
        ("repair", "Synthesize a checked replacement body"),
        ("emit", "Export a checked model to Rattle, AnTT, C and WAT"),
        ("verify", "Run upstream tools in a fresh directory"),
        ("review", "Compare source trees and inspect assumptions"),
        ("lock", "Snapshot or compare local package closures"),
    ]:
        sub = commands.add_parser(name, help=helptext)
        sub.add_argument("input", type=Path)
        if name == "run":
            sub.add_argument("values", nargs=argparse.REMAINDER)
        if name == "build":
            sub.add_argument("-o", "--out", required=True, type=Path)
            sub.add_argument("--target", help="GOOS/GOARCH, e.g. linux/amd64")
        if name in ("infer", "repair", "emit"):
            sub.add_argument("-o", "--out", type=Path, required=name == "emit")
        if name in ("review", "lock"):
            sub.add_argument("--baseline", type=Path)
            sub.add_argument("--save", type=Path)
        if name == "review":
            sub.add_argument("--html", type=Path)
        if name in ("emit", "verify", "repair", "lock"):
            sub.add_argument("--upstream", type=Path, required=name == "verify")
        if name in ("verify", "repair", "lock"):
            sub.add_argument("--engine", choices=["antt", "bazel"], required=name == "verify")
    commands.add_parser("catalog", help="List pinned public scalar modules")
    fetch = commands.add_parser("fetch", help="Install one version after digest and model checks")
    fetch.add_argument("key")
    fetch.add_argument("--into", type=Path, default=Path("."))
    fetch.add_argument("--offline", type=Path)
    commands.add_parser("lsp", help="Serve editor diagnostics over standard I/O")
    return p


def run(a):
    if a.cmd in ("catalog", "fetch"):
        from .catalog import entries, fetch

        return (entries() if a.cmd == "catalog" else fetch(a.key, a.into, a.offline)), False
    if a.cmd in ("repair", "lock"):
        need(
            bool(a.upstream) == bool(a.engine),
            "Set both --upstream and --engine for external checks",
        )
    if a.cmd == "review":
        for out in (a.save, a.html):
            need(
                not out or not out.resolve().is_relative_to(a.input.resolve()),
                "Save outside the scanned tree",
            )
        tree = scan(a.input)
        changes = diff(read(a.baseline), tree) if a.baseline else []
        save(a.save, tree)
        if a.html:
            save(a.html, report(tree, changes))
        return dict(proof="unknown", changes=changes, **tree), bool(changes)
    if a.cmd == "lock":

        def validate(path):
            m = Model(load_program(path))
            need(
                m.body is not None and not m.critique() and not m.failure(m.body),
                f"Model rejected: {path}",
            )
            if a.engine:
                result = checked(m, a.engine, a.upstream)
                need(result["exit"] == 0, result["log"])
            return dict(model=digest(m.data), contract=m.lock, engine=a.engine or "z3")

        current = lock(a.input, validate)
        if a.engine:
            need(
                all(entry.get("models") for entry in current["packages"].values()),
                "List models for each package when requiring an external checker",
            )
        changed = a.baseline is not None and current != read(a.baseline)
        if not current["violations"]:
            save(a.save, current)
        return dict(changed=changed, **current), bool(changed or current["violations"])
    if a.cmd == "build":
        return compile_app(a.input, a.out, a.target), False
    if (
        a.cmd in ("check", "run")
        and a.input.suffix == ".rbx"
        and is_app(a.input.read_text(encoding="utf8"))
    ):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / ("app.exe" if sys.platform == "win32" else "app")
            info = compile_app(a.input, out)
            del info["binary"]
            if a.cmd == "run":
                return None, subprocess.run([str(out), *a.values]).returncode
            return dict(info, scope="native type and build check"), False
    m = Model(load_program(a.input))
    if a.cmd == "run":
        return {"result": execute(m, [int(v) for v in a.values])}, False
    if a.cmd == "infer":
        proposal = m.infer()
        save(a.out, program_output(a.out, proposal))
        return dict(draft=proposal, approval_required=True), False
    if a.cmd == "repair":
        result = m.repair()
        if a.engine:
            result["evidence"] = checked(Model(result["program"]), a.engine, a.upstream)
            if result["evidence"]["exit"] != 0:
                return result, True
        if a.out and a.out.suffix == ".rt":
            need(a.input.suffix == ".rt", "Use emit to translate to Rattle")
            text = replace_body(a.input.read_bytes().decode("utf8"), result["program"])
            with a.out.open("xb") as f:
                f.write(text.encode("utf8"))
        else:
            save(a.out, program_output(a.out, result["program"]))
        return result, False
    if a.cmd == "emit":
        export(m, a.out, a.upstream)
        return dict(out=str(a.out), proof="not run"), False
    if a.cmd == "verify":
        result = checked(m, a.engine, a.upstream)
        return result, result["exit"] != 0
    findings = m.critique()
    if a.cmd == "check":
        need(m.body is not None, "Missing body")
        findings.update(m.failure(m.body))
    return dict(
        scope="integer model", solver=z3.get_version_string(), contract=m.lock, findings=findings
    ), bool(findings)


def main(argv=None):
    a = parser().parse_args(argv)
    if a.cmd == "lsp":
        from .editor import serve

        return serve(sys.stdin.buffer, sys.stdout.buffer)
    try:
        result, fail = run(a)
        if result is None:
            return fail
        print(json.dumps(result, indent=2))
        return 2 if fail else 0
    except (
        ValueError,
        TypeError,
        SyntaxError,
        KeyError,
        OSError,
        RecursionError,
        z3.Z3Exception,
        subprocess.TimeoutExpired,
    ) as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        return 1
