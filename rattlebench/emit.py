"""One checked syntax tree, three code emitters and a separate mathematical claim."""

import json
from pathlib import Path

from .model import need


def clause(t, result="result"):
    if not isinstance(t, tuple):
        return result if t == "result" else str(t)
    op, *xs = t
    args = [clause(x, result) for x in xs]
    if op == "and":
        return "(" + " × ".join(args) + ")"
    a, b = args
    if op in ("min", "max"):
        return f"({op} {a} {b})"
    if op in (">", ">="):
        a, b, op = b, a, op.replace(">", "<")
    sym = {"==": "≡", "<=": "≤"}.get(op, op)
    return f"({a} {sym} {b})"


def generate(m):
    need(m.body is not None, "Missing body")
    need(not m.critique() and not m.failure(m.body), "Run check and resolve findings before export")
    name = m.data["name"]
    width = f"u{m.bits}"
    ctype = f"uint{m.bits}_t"
    rt = []
    c = []
    wat = []
    safety = []
    count = 0

    def emit(t):
        nonlocal count
        if not isinstance(t, tuple):
            w = f"(local.get ${t})" if isinstance(t, str) else f"(i32.const {t})"
            return str(t), w
        op, x, y = t
        a, wa = emit(x)
        b, wb = emit(y)
        dest = f"_rb{count}"
        count += 1
        if op in ("min", "max"):
            yes, no = (a, b) if op == "min" else (b, a)
            r = f"if {a} < {b} {{ {yes} }} else {{ {no} }}"
            expr = f"({a} < {b}) ? {yes} : {no}"
            left, right = (wa, wb) if op == "min" else (wb, wa)
            w = f"(select {left} {right} (i32.lt_u {wa} {wb}))"
        else:
            r = f"{a} {op} {b}"
            expr = f"(uint32_t){a} {op} (uint32_t){b}"
            code = {"+": "add", "-": "sub", "*": "mul"}[op]
            w = f"(i32.{code} {wa} {wb})"
            safety.append(f"{clause(y)} ≤ {clause(x)}" if op == "-" else f"{clause(t)} ≤ {m.limit}")
        rt.append(f"    let {dest}: {width} = {r};")
        c.append(f"    {ctype} {dest} = ({ctype})({expr});")
        wat.append(f"    (local.set ${dest} {w})")
        return dest, f"(local.get ${dest})"

    val, wval = emit(m.body)
    params = ", ".join(f"{a}: {width}" for a in m.args)
    pre = "    requires { " + clause(m.pre) + " }\n" if m.pre else ""
    src = (
        f"#[total]\npub fn {name}({params}) -> {width}\n"
        + pre
        + "    ensures { "
        + clause(m.post)
        + " }\n{\n"
        + "\n".join(rt + [f"    {val}", "}", ""])
    )
    params = ", ".join(f"{ctype} {a}" for a in m.args)
    native = f"#include <stdint.h>\n{ctype} {name}({params}) {{\n" + "\n".join(
        c + [f"    return {val};", "}", ""]
    )
    params = " ".join(f"(param ${a} i32)" for a in m.args)
    locals_ = " ".join(f"(local $_rb{i} i32)" for i in range(count))
    wasm = f'(module\n  (func (export "{name}") {params} (result i32)\n    {locals_}\n' + "\n".join(
        wat + [f"    {wval}", "  )", ")", ""]
    )
    hypotheses = [f"({a} : ℕ)" for a in m.args]
    premises = [f"{a} ≤ {m.limit}" for a in m.args]
    if m.pre:
        premises.append(clause(m.pre))
    claim = " ".join(hypotheses) + " → " + " → ".join(premises) + " → "
    goals = safety + [clause(m.post, clause(m.body))]
    theorem = (
        "from Prim.Native.Nat use min, max, ℕ, ◌+◌, ◌-◌, ◌*◌, ◌≤◌, ◌<◌\nfrom std.Path use ◌≡◌\n"
    )
    binders = " ".join(m.args + ["h-" + str(i) for i in range(len(premises))])
    for i, goal in enumerate(goals):
        theorem += (
            f"\npub check-{i} : {claim}{goal}\ncheck-{i} {binders} = first_of (omega, grind)\n"
        )
    return {
        "src/lib.rt": src,
        "proofs/Lib.antt": "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n",
        "BUILD.bazel": 'load("@rattle//bazel:rules.bzl", "rattle_library")\n\nrattle_library(name = "generated", deps = ["@rattle//library/std"])\n',
        "portable.c": native,
        "portable.wat": wasm,
        "math/src/Lib.antt": theorem,
        "program.json": json.dumps(m.data, indent=2) + "\n",
    }


def export(m, out, upstream=None):
    files = generate(m)
    if upstream:
        base = Path(upstream).resolve()
        need(
            (base / "antt/lib/native").is_dir() and (base / "rattle/MODULE.bazel").is_file(),
            "Expected upstream checkout",
        )
        files["math/antt-project.json"] = json.dumps(
            {
                "name": "rbmath",
                "mounts": {"std": str(base / "antt/lib"), "native": str(base / "antt/lib/native")},
                "native-extensions": ["nat"],
            },
            indent=2,
        )
        files["MODULE.bazel"] = (
            'bazel_dep(name = "rattle")\nlocal_path_override(module_name = "rattle", path = '
            + json.dumps(str(base / "rattle"))
            + ")\n"
        )
        files[".bazelversion"] = (base / "rattle/.bazelversion").read_text()
        files[".bazelrc"] = "try-import " + str(base / "rattle/user.bazelrc") + "\n"
    out.mkdir()
    for path, text in files.items():
        dest = out / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf8")
