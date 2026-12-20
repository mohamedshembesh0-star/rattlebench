"""Strict adapter for a single total Rattle function. Reject unfamiliar syntax."""

import re

from .emit import generate
from .model import Model, need

NAME = r"[a-z][a-z0-9_]*"
NUMBER = r"(?:0|[1-9][0-9]*)"
ATOM = rf"(?:{NUMBER}|{NAME}|_rb[0-9]+)"
SIG = re.compile(
    rf"""\s*\#\[total\]\s+(?:pub\s+)?fn\s+({NAME})\s*
    \(([^()]*)\)\s*->\s*u(8|16|32)\s*
    (?:requires\s*\{{([^{{}}]*)\}}\s*)?
    ensures\s*\{{([^{{}}]+)\}}\s*\{{""",
    re.X,
)


def translate_clause(text):
    """AnTT uses prefix min/max, mathematical comparison signs and spaced operators."""
    tokens = re.findall(r"\w+|[^\s]", text)
    need(
        len(tokens) < 160 and not re.search(r"(?<!\s)[+*\-≡≤≥<>×]|[+*\-≡≤≥<>×](?!\s)", text),
        "Use spaced AnTT operators",
    )
    out = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in ("min", "max"):
            need(
                i + 2 < len(tokens) and all(re.fullmatch(ATOM, x) for x in tokens[i + 1 : i + 3]),
                "Only min/max with two atomic arguments are supported",
            )
            out.append(f"{t}({tokens[i + 1]}, {tokens[i + 2]})")
            i += 3
        else:
            need(
                t in "()+*-≡≤≥<>×" or (re.fullmatch(ATOM, t) and t != "and"),
                "Unsupported AnTT token",
            )
            out.append({"≡": "==", "≤": "<=", "≥": ">=", "×": "and"}.get(t, t))
            i += 1
    return " ".join(out)


def translate_body(body, bits, args):
    names = {n: n for n in args}

    def atom(t):
        if re.fullmatch(NUMBER, t):
            return t
        need(t in names, "Unknown local name")
        return names[t]

    def expr(t):
        t = t.strip()
        if re.fullmatch(ATOM, t):
            return atom(t)
        pair = re.fullmatch(rf"({ATOM})\s*([+*-])\s*({ATOM})", t)
        if pair:
            a, op, b = pair.groups()
            return f"({atom(a)} {op} {atom(b)})"
        branch = re.fullmatch(
            rf"if\s+({ATOM})\s*<\s*({ATOM})\s*\{{\s*({ATOM})\s*\}}\s*else\s*\{{\s*({ATOM})\s*\}}", t
        )
        need(branch, "Expected one scalar operation or a minimum/maximum branch")
        a, b, left, right = branch.groups()
        need((left, right) in [(a, b), (b, a)], "Branch must select the compared arguments")
        op = "min" if left == a else "max"
        return f"{op}({atom(a)}, {atom(b)})"

    *bindings, tail = body.split(";")
    for line in bindings:
        match = re.fullmatch(rf"\s*let\s+(_rb[0-9]+)\s*:\s*u{bits}\s*=\s*(.+)", line, re.S)
        need(match and match[1] not in names, "Expected a fresh typed _rb temporary")
        names[match[1]] = expr(match[2])
        need(len(names[match[1]]) < 1024, "Expression too large")
    # Never discard safety obligations hidden in an unused binding.
    for i, line in enumerate(bindings):
        key = line.strip().split()[1].split(":")[0]
        need(re.search(rf"\b{key}\b", ";".join([*bindings[i + 1 :], tail])), "Unused binding")
    return expr(tail)


def import_source(text):
    sig = SIG.match(text)
    need(sig and text.rstrip().endswith("}"), "Expected a single #[total] function with ensures")
    name, params, bits, pre, post = sig.groups()
    args = []
    for p in params.split(","):
        decl = re.fullmatch(rf"\s*({NAME})\s*:\s*u{bits}\s*", p)
        need(decl, "Parameters must have the return type")
        args.append(decl[1])
    body = text[sig.end() :].rstrip()[:-1]
    data = dict(
        name=name,
        args=args,
        bits=int(bits),
        ensures=translate_clause(post),
        body=translate_body(body, bits, args),
    )
    if pre is not None:
        data["requires"] = translate_clause(pre)
    return data


def replace_body(original, fixed):
    before = Model(import_source(original))
    after = Model(fixed)
    need(before.lock == after.lock, "Contract change refused")
    emitted = generate(after)["src/lib.rt"]
    result = original[: SIG.match(original).end()] + emitted[SIG.match(emitted).end() :]
    again = Model(import_source(result))
    need(again.lock == before.lock and again.body == after.body, "Translation did not round trip")
    return result
