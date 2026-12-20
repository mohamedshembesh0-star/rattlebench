"""Path-sensitive checking of opt-in signed integer functions with no loops or calls."""

import ast
import operator

import z3 as z

from .model import digest, need, solve

LO, HI = -(1 << 63), (1 << 63) - 1
COMPARISONS = {
    ast.Lt: operator.lt,
    ast.Gt: operator.gt,
    ast.LtE: operator.le,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


def bounded(x):
    return z.And(LO <= x, x <= HI)


class Contract:
    def __init__(self, node):
        self.fn = node
        self.clauses = {}
        for d in node.decorator_list:
            need(
                isinstance(d, ast.Call)
                and isinstance(d.func, ast.Name)
                and d.func.id in ("requires", "ensures")
                and len(d.args) == 1
                and not d.keywords,
                "Expected @requires(...) or @ensures(...)",
            )
            need(d.func.id not in self.clauses, "Duplicate contract")
            self.clauses[d.func.id] = d.args[0]
        need("ensures" in self.clauses, "Expected @ensures")
        self.original = {a.arg: z.Int(a.arg) for a in node.args.args}
        need("result" not in self.original, "Reserved result name")
        self.paths = 0
        self.obligations = 0

    def prove(self, path, claim, line, detail):
        self.obligations += 1
        need(self.obligations <= 512, "Contract exceeded the verification budget")
        witness = solve(z.And(path, z.Not(claim)), self.original)
        if witness is not None:
            raise ValueError(f"{self.fn.name} line {line}: {detail} for {witness}")

    def expr(self, n, env, path):
        if isinstance(n, ast.Constant):
            if type(n.value) is bool:
                return z.BoolVal(n.value)
            need(type(n.value) is int and LO <= n.value <= HI, "Expected a signed integer literal")
            return z.IntVal(n.value)
        if isinstance(n, ast.Name):
            return env[n.id]
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in COMPARISONS:
            return COMPARISONS[type(n.ops[0])](
                self.expr(n.left, env, path), self.expr(n.comparators[0], env, path)
            )
        if isinstance(n, ast.BoolOp):
            conjunction = isinstance(n.op, ast.And)
            result = z.BoolVal(conjunction)
            for x in n.values:
                when = z.And(path, result if conjunction else z.Not(result))
                value = self.expr(x, env, when)
                result = z.And(result, value) if conjunction else z.Or(result, value)
            return result
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            return z.Not(self.expr(n.operand, env, path))
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id in ("min", "max")
            and len(n.args) == 2
            and not n.keywords
        ):
            a, b = [self.expr(arg, env, path) for arg in n.args]
            return z.If(a < b, a, b) if n.func.id == "min" else z.If(a > b, a, b)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            value = OPS[type(n.op)](self.expr(n.left, env, path), self.expr(n.right, env, path))
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub):
            value = -self.expr(n.operand, env, path)
        else:
            raise ValueError("Unsupported checked expression on line " + str(n.lineno))
        self.prove(path, bounded(value), n.lineno, "integer overflow")
        return value

    def walk(self, stmts, env, path):
        self.paths += 1
        need(self.paths <= 256, "Too many contract branches")
        if solve(path, self.original) is None:
            return
        for i, n in enumerate(stmts):
            if isinstance(n, ast.If):
                pred = self.expr(n.test, env, path)
                self.walk(n.body + stmts[i + 1 :], dict(env), z.And(path, pred))
                self.walk(n.orelse + stmts[i + 1 :], dict(env), z.And(path, z.Not(pred)))
                return
            if isinstance(n, ast.Return):
                value = self.expr(n.value, env, path)
                result = self.expr(
                    self.clauses["ensures"], {**self.original, "result": value}, path
                )
                self.prove(path, result, n.lineno, "postcondition fails")
                return
            if isinstance(n, ast.Assert):
                need(
                    n.msg is None or (isinstance(n.msg, ast.Constant) and type(n.msg.value) is str),
                    "Use a literal assertion message",
                )
                self.prove(path, self.expr(n.test, env, path), n.lineno, "assertion fails")
                continue
            if isinstance(n, ast.AnnAssign):
                target = n.target
            elif isinstance(n, ast.Assign) and len(n.targets) == 1:
                target = n.targets[0]
            else:
                raise ValueError("Unsupported checked statement on line " + str(n.lineno))
            need(
                isinstance(target, ast.Name) and target.id != "result", "Expected a local variable"
            )
            env[target.id] = self.expr(n.value, env, path)
        raise ValueError("A reachable branch has no return")

    def check(self):
        domain = z.And(*[bounded(v) for v in self.original.values()])
        pre = self.clauses.get("requires")
        if pre is not None:
            domain = z.And(domain, self.expr(pre, self.original, domain))
            need(solve(domain, self.original) is not None, "Empty precondition")
        self.walk(self.fn.body, dict(self.original), domain)
        return dict(
            contract=digest({k: ast.dump(v) for k, v in self.clauses.items()}),
            obligations=self.obligations,
            scope="signed integer paths",
        )
