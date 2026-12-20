"""Line-based syntax and a concrete interpreter independent of Z3."""

import operator
import re

from .audit import read
from .model import need


def parse_program(text):
    rows = [(i, line.partition("#")[0].strip()) for i, line in enumerate(text.splitlines(), 1)]
    rows = [(i, line) for i, line in rows if line]
    need(rows, "Empty program")
    header = re.fullmatch(r"fn\s+(\w+)\s*\(([^()]*)\)\s*->\s*u(8|16|32)", rows[0][1])
    need(header, f"Line {rows[0][0]} • expected fn name(arg, ...) -> u8, u16 or u32")
    name, params, bits = header.groups()
    d = dict(name=name, args=[a.strip() for a in params.split(",")], bits=int(bits))
    for n, line in rows[1:]:
        key, _, rest = line.partition(" ")
        if key == "example":
            parts = rest.split("=>")
            need(len(parts) == 2, f"Line {n} • expected example inputs => output")
            d.setdefault("examples", []).append(list(map(int, [*parts[0].split(","), parts[1]])))
            continue
        if key == "return":
            key = "body"
        need(
            key in {"body", "requires", "ensures", "oracle"} and key not in d and rest.strip(),
            f"Line {n} • unknown, duplicate or empty clause",
        )
        d[key] = rest.strip()
    return d


def load_program(path):
    if path.suffix == ".rt":
        from .rattle import import_source

        return import_source(path.read_bytes().decode("utf8"))
    if path.suffix == ".rbx":
        return parse_program(path.read_text(encoding="utf8"))
    return read(path)


def source(data):
    lines = [f"fn {data['name']}({', '.join(data['args'])}) -> u{data.get('bits', 8)}"]
    for k in ("requires", "ensures", "oracle"):
        if k in data:
            lines.append(f"  {k} {data[k]}")
    for row in data.get("examples", []):
        lines.append("  example " + ", ".join(map(str, row[:-1])) + " => " + str(row[-1]))
    if "body" in data:
        lines.append("  return " + data["body"])
    return "\n".join(lines) + "\n"


OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "min": min,
    "max": max,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
    "==": operator.eq,
}


def evaluate(t, env, limit=None):
    if type(t) is int:
        return t
    if isinstance(t, str):
        return env[t]
    op, *args = t
    vals = [evaluate(x, env, limit) for x in args]
    if op == "and":
        return all(vals)
    value = OPS[op](*vals)
    if limit is not None:
        need(0 <= value <= limit, f"Arithmetic out of range at {vals[0]} {op} {vals[1]}")
    elif op == "-":
        return max(value, 0)
    return value


def execute(m, inputs):
    need(m.body is not None and m.post is not None, "Missing body or contract")
    need(
        len(inputs) == len(m.args) and all(0 <= v <= m.limit for v in inputs),
        "Invalid input arity or range",
    )
    env = dict(zip(m.args, inputs))
    need(m.pre is None or evaluate(m.pre, env), "Precondition failed")
    result = evaluate(m.body, env, m.limit)
    need(evaluate(m.post, {**env, "result": result}), "Postcondition failed")
    if m.oracle is not None:
        need(result == evaluate(m.oracle, env), "Oracle disagrees")
    return result
