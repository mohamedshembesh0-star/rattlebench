"""Small typed language. Never evaluate user text as Python."""

import ast
import hashlib
import json
import re
from itertools import permutations

import z3 as z

OPS = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
    ast.Eq: "==",
}
RESERVED = set(
    [
        "min",
        "max",
        "result",
        "fn",
        "pub",
        "self",
        "mod",
        "use",
        "crate",
        "unsafe",
        "impl",
        "if",
        "else",
        "match",
        "struct",
        "let",
        "for",
        "loop",
        "in",
        "as",
        "return",
        "mut",
        "true",
        "false",
        "static",
        "type",
        "async",
        "await",
        "move",
        "trait",
        "enum",
        "const",
        "where",
        "while",
        "break",
        "ref",
        "super",
        "dyn",
        "extern",
        "continue",
        "box",
        "abstract",
        "become",
        "do",
        "final",
        "macro",
        "override",
        "priv",
        "try",
        "typeof",
        "unsized",
        "virtual",
        "yield",
        "union",
        "raw",
        "gen",
        "requires",
        "ensures",
        "ghost",
        "specs",
        "types",
        "prove",
        "auto",
    ]
)


RESERVED.update(
    "char double float int long short signed unsigned void volatile restrict inline typedef default switch case goto sizeof do register auto union struct const static return while bool assert alignas alignof thread_local constexpr nullptr uint8_t uint16_t uint32_t uint64_t expected allowed first second actual mathematical_output".split()
)


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def parse(text, names, limit, prop=False):
    need(
        type(text) is str and text.isascii() and 0 < len(text) <= 1024 and "#" not in text,
        "Expected a short expression",
    )
    tree = ast.parse(text, mode="eval").body
    need(sum(1 for _ in ast.walk(tree)) <= 120, "Expression too large")

    def visit(n, p=False):
        if p:
            if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.And):
                return ("and", *(visit(v, True) for v in n.values))
            if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in OPS:
                return OPS[type(n.ops[0])], visit(n.left), visit(n.comparators[0])
        elif isinstance(n, ast.Name) and n.id in names:
            return n.id
        elif isinstance(n, ast.Constant) and type(n.value) is int and 0 <= n.value <= limit:
            return n.value
        elif isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)], visit(n.left), visit(n.right)
        elif (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("min", "max")
            and len(n.args) == 2
            and not n.keywords
        ):
            return n.func.id, *map(visit, n.args)
        raise ValueError(f"Unsupported term at column {n.col_offset + 1} in {text}")

    return visit(tree, prop)


def term(t, env, checks=None, limit=None):
    if isinstance(t, int):
        return z.IntVal(t)
    if isinstance(t, str):
        return env[t]
    op, *args = t
    vals = [term(v, env, checks, limit) for v in args]
    if op == "and":
        return z.And(*vals)
    a, b = vals
    if op in ("min", "max"):
        return z.If(a < b, a, b) if op == "min" else z.If(a < b, b, a)
    if op in ("+", "-", "*"):
        x = {"+": a + b, "-": a - b, "*": a * b}[op]
        if checks is not None:
            checks.append(z.And(x >= 0, x <= limit))
        elif op == "-":
            return z.If(a < b, 0, x)
        return x
    return {"==": a == b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def show(t):
    if not isinstance(t, tuple):
        return str(t)
    op, a, b = t
    if op in ("min", "max"):
        return f"{op}({show(a)}, {show(b)})"
    return f"({show(a)} {op} {show(b)})"


def solve(formula, values):
    s = z.Solver()
    s.set(timeout=4000)
    s.add(formula)
    status = s.check()
    if status == z.unknown:
        raise ValueError("Inconclusive solver result • " + s.reason_unknown())
    if status == z.unsat:
        return None
    m = s.model()
    return {k: m.eval(v, model_completion=True).as_long() for k, v in values.items()}


class Model:
    def __init__(self, data):
        need(
            type(data) is dict
            and set(data)
            <= set(["name", "bits", "args", "requires", "ensures", "body", "examples", "oracle"]),
            "Unexpected field",
        )
        self.data = data
        self.bits = data.get("bits", 8)
        need(type(self.bits) is int and self.bits in (8, 16, 32), "Choose 8, 16 or 32 bits")
        self.limit = 2**self.bits - 1
        self.args = data["args"]
        need(type(self.args) is list and 1 <= len(self.args) <= 4, "Use 1–4 parameters")
        for n in [data["name"], *self.args]:
            need(
                type(n) is str and re.fullmatch("[a-z][a-z0-9_]{0,39}", n) and n not in RESERVED,
                "Invalid name",
            )
        need(len(set(self.args)) == len(self.args), "Repeated parameter")
        self.env = {n: z.Int(n) for n in self.args}
        self.r = z.Int("__output")
        self.bounds = lambda x: z.And(x >= 0, x <= self.limit)
        self.pre = self.parse(data["requires"], True) if "requires" in data else None
        self.domain = z.And(
            *[self.bounds(x) for x in self.env.values()],
            term(self.pre, self.env) if self.pre else True,
        )
        self.post = (
            parse(data["ensures"], self.args + ["result"], self.limit, True)
            if "ensures" in data
            else None
        )
        self.body = self.parse(data["body"]) if "body" in data else None
        self.oracle = self.parse(data["oracle"]) if "oracle" in data else None
        self.lock = digest({k: v for k, v in data.items() if k != "body"})
        samples = data.get("examples", [])
        need(type(samples) is list and len(samples) <= 128, "Use at most 128 examples")
        self.samples = []
        for row in samples:
            need(
                type(row) is list
                and len(row) == len(self.args) + 1
                and all(type(v) is int and 0 <= v <= self.limit for v in row),
                "Invalid example",
            )
            env = dict(zip(self.args, map(z.IntVal, row)))
            need(
                not self.pre or z.is_true(z.simplify(term(self.pre, env))),
                "Example violates precondition",
            )
            self.samples.append((env, row[-1]))

    def parse(self, text, p=False):
        return parse(text, self.args, self.limit, p)

    def accept(self, x):
        need(self.post is not None, "Missing ensures")
        return term(self.post, {**self.env, "result": x})

    def critique(self):
        if solve(self.domain, self.env) is None:
            return {"empty_domain": True}
        alt = z.Int("__other")
        a = z.And(self.bounds(self.r), self.accept(self.r))
        out = {}

        def flag(k, condition, **extra):
            witness = solve(z.And(self.domain, condition), {**self.env, **extra})
            if witness is not None:
                out[k] = witness

        flag(
            "ambiguous",
            z.And(a, self.bounds(alt), self.accept(alt), alt != self.r),
            first=self.r,
            second=alt,
        )
        # Existence must be separate from uniqueness, including partly impossible contracts.
        flag("impossible", z.Not(z.Exists([self.r], a)))
        if self.oracle is not None:
            v = term(self.oracle, self.env)
            flag("oracle_rejected", z.Not(z.And(self.bounds(v), self.accept(v))), expected=v)
            flag("wrong_allowed", z.And(a, self.r != v), expected=v, allowed=self.r)
        for i, (env, y) in enumerate(self.samples):
            if not z.is_true(z.simplify(term(self.post, {**env, "result": z.IntVal(y)}))):
                out[f"example_{i}_rejected"] = self.data["examples"][i]
        return out

    def failure(self, t):
        checks = []
        v = term(t, self.env, checks, self.limit)
        safe = z.And(*checks)
        bug = solve(z.And(self.domain, z.Not(safe)), {**self.env, "mathematical_output": v})
        if bug is not None:
            return {"overflow_or_underflow": bug}
        bad = solve(z.And(self.domain, z.Not(self.accept(v))), {**self.env, "actual": v})
        return {} if bad is None else {"postcondition": bad}

    def candidates(self):
        if (
            self.post
            and self.post[0] == "=="
            and self.post[1] == "result"
            and "result" not in repr(self.post[2])
        ):
            yield self.post[2]
        atoms = [*self.args, 0, 1, self.limit]
        yield from atoms
        for op in ("min", "max", "+", "-", "*"):
            for a, b in permutations(atoms, 2):
                yield (op, a, b)
        for a, b in permutations(self.args, 2):
            yield ("-", ("max", a, b), b)
            yield ("+", ("min", a, ("-", self.limit, b)), b)
            yield ("-", ("max", a, b), ("min", a, b))
        for a, b, c in permutations(self.args, 3):
            yield ("min", ("max", a, b), c)

    def infer(self):
        need(self.samples and self.post is None, "Supply examples without ensures")
        for t in self.candidates():
            if all(z.is_true(z.simplify(term(t, e) == v)) for e, v in self.samples):
                draft = {**self.data, "ensures": "result == " + show(t)}
                if not Model(draft).critique():
                    return draft
        raise ValueError("No matching template. Check examples or specify ensures")

    def repair(self):
        need(not self.critique(), "Resolve contract issues before repair")
        for i, t in enumerate(self.candidates(), 1):
            if not self.failure(t):
                fixed = {**self.data, "body": show(t)}
                again = Model(fixed)
                need(
                    again.lock == self.lock and not again.failure(again.body),
                    "Repair failed recheck",
                )
                return dict(contract_sha256=self.lock, attempts=i, program=fixed)
        raise ValueError("No safe implementation in this grammar")
