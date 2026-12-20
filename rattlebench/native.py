"""RBX application frontend. Translate an allowlisted AST to a single Go compilation unit."""

import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .contracts import Contract
from .language import parse_program
from .model import Model, need

TYPES = {"int": "int64", "float": "float64", "str": "string", "bool": "bool", "void": ""}
BUILTINS = {
    "print": ("echo", ""),
    "text": ("asText", "string"),
    "parse_int": ("number", "int64"),
    "read": ("readText", "string"),
    "try_read": ("attemptRead", "outcome[string]"),
    "try_int": ("attemptInt", "outcome[int64]"),
    "save": ("saveText", ""),
    "lines": ("stdinLines", "[]string"),
    "words": ("words", "[]string"),
    "trim": ("trim", "string"),
    "contains": ("has", "bool"),
    "lower": ("lower", "string"),
    "upper": ("upper", "string"),
    "split": ("split", "[]string"),
    "join": ("join", "string"),
    "chars": ("chars", "[]string"),
    "json": ("toJSON", "string"),
    "sqrt": ("math.Sqrt", "float64"),
    "float": ("float64", "float64"),
}
ARITH = {
    ast.Add: ("checkedAdd", "+"),
    ast.Sub: ("checkedSub", "-"),
    ast.Mult: ("checkedMul", "*"),
    ast.Div: ("checkedDiv", "/"),
    ast.Mod: ("checkedMod", "%"),
}
CMP = {ast.Eq: "==", ast.NotEq: "!=", ast.Gt: ">", ast.Lt: "<", ast.GtE: ">=", ast.LtE: "<="}


def ident(s):
    need(re.fullmatch("[A-Za-z][A-Za-z0-9_]*", s), "Invalid identifier")
    return s


def quoted(s):
    need(not any(0xD800 <= ord(c) <= 0xDFFF for c in s), "Invalid Unicode scalar")
    return json.dumps(s, ensure_ascii=False)


def parse_app(text):
    # Reuse indentation and expression parsing only. No Python execution or imports.
    need('"""' not in text and "'''" not in text, "Multiline literals are unsupported")
    return ast.parse(
        re.sub(r"^(fn|struct) +", lambda m: "def " if m[1] == "fn" else "class ", text, flags=re.M)
    )


def scalar(m, prefix):
    need(
        m.body is not None and not m.critique() and not m.failure(m.body),
        "Imported scalar failed model checks",
    )

    def term(t, pre=False):
        if isinstance(t, int):
            return f"nat({t})" if pre else f"int64({t})"
        if isinstance(t, str):
            return f"nat(v_{t})" if pre else "v_" + t
        op, *xs = t
        args = [term(x, pre) for x in xs]
        if op == "and":
            return "(" + " && ".join(args) + ")"
        a, b = args
        if op in ("<", "<=", "==", ">", ">="):
            return f"({a}.Cmp({b}) {op} 0)"
        fn = {"+": "Add", "-": "Sub", "*": "Mul", "min": "Min", "max": "Max"}[op]
        fn = "nat" + fn if pre else op if op in ("min", "max") else "checked" + fn
        return f"{fn}({a},{b})"

    args = ",".join("v_" + a + " int64" for a in m.args)
    lines = [f"func {prefix}{m.data['name']}({args}) int64 {{"]
    for a in m.args:
        lines.append(f'require(v_{a} >= 0 && v_{a} <= {m.limit}, "scalar input out of range")')
    if m.pre:
        lines.append(f'require({term(m.pre, True)}, "scalar precondition failed")')
    return "\n".join(lines + ["return " + term(m.body), "}"])


class Frontend:
    def __init__(self, root):
        self.root = root.resolve()
        self.modules = {}
        self.functions = {}
        self.records = {}
        self.code = []
        self.models = {}
        self.loading = set()

    def module(self, path):
        need(
            not path.is_symlink() and path.resolve().parent == self.root,
            "Modules must be adjacent regular files",
        )
        path = path.resolve()
        need(path not in self.loading, "Circular import")
        if path in self.modules:
            return self.modules[path]
        self.loading.add(path)
        key = "entry_" if not self.modules else f"m{len(self.modules)}_"
        self.modules[path] = key
        text = path.read_text(encoding="utf8")
        if key != "entry_" and not is_app(text):
            m = Model(parse_program(text))
            self.code.append(scalar(m, key))
            self.functions[key + m.data["name"]] = "int64"
            self.models[path.name] = m.lock
        else:
            Unit(self, path, key).lower(parse_app(text))
        self.loading.remove(path)
        return key


class Unit:
    def __init__(self, app, path, key):
        self.app, self.path, self.key = app, path, key
        self.imports = {}
        self.lines = []
        self.vars = {}

    def ref(self, n):
        if isinstance(n, ast.Name):
            return self.key + ident(n.id)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            return self.imports[n.value.id] + ident(n.attr)
        raise ValueError("Expected function, module member or type")

    def type(self, n):
        if isinstance(n, ast.Name) and n.id in TYPES:
            return TYPES[n.id]
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name):
            if n.value.id == "Result":
                return "outcome[" + self.type(n.slice) + "]"
            if n.value.id == "list":
                return "[]" + self.type(n.slice)
            if n.value.id == "dict" and isinstance(n.slice, ast.Tuple):
                a, b = n.slice.elts
                k = self.type(a)
                need(k in ("string", "int64"), "Dictionary keys must be int or str")
                return f"map[{k}]" + self.type(b)
        key = self.ref(n)
        need(key in self.app.records, "Unknown type " + key)
        return key

    def lower(self, tree):
        try:
            self.declarations(tree)
            for n in tree.body:
                if isinstance(n, ast.FunctionDef):
                    self.line = n.lineno
                    self.function(n)
        except (ValueError, TypeError, KeyError, AttributeError, IndexError) as e:
            raise ValueError(f"{self.path.name}:{getattr(self, 'line', 1)}: {e}") from e
        self.app.code.append("\n".join(self.lines))

    def declarations(self, tree):
        seen = set()
        for n in tree.body:
            self.line = n.lineno
            if isinstance(n, ast.Import):
                for alias in n.names:
                    name = ident(alias.name)
                    need(not alias.asname and name not in seen, "Duplicate or aliased module")
                    seen.add(name)
                    self.imports[name] = self.app.module(self.path.with_name(name + ".rbx"))
                continue
            need(
                isinstance(n, (ast.ClassDef, ast.FunctionDef))
                and (isinstance(n, ast.FunctionDef) or not n.decorator_list)
                and not getattr(n, "type_params", []),
                "Expected import, struct or fn",
            )
            need(
                n.name not in seen
                and n.name not in BUILTINS
                and n.name not in TYPES
                and n.name
                not in (
                    "args",
                    "ok",
                    "value",
                    "error",
                    "Result",
                    "invariant",
                    "decreases",
                    "len",
                    "get",
                    "keys",
                    "append",
                    "sorted",
                    "parallel_map",
                    "decode",
                    "min",
                    "max",
                    "range",
                ),
                "Duplicate or reserved name",
            )
            seen.add(n.name)
            if isinstance(n, ast.ClassDef):
                self.app.records[self.key + ident(n.name)] = {}
        for n in tree.body:
            self.line = n.lineno
            if isinstance(n, ast.Import):
                continue
            key = self.key + ident(n.name)
            if isinstance(n, ast.FunctionDef):
                self.app.functions[key] = self.type(n.returns) if n.returns else ""
            else:
                need(not n.bases and not n.keywords, "No inheritance")
                fields = self.app.records[key]
                self.lines.append("type " + key + " struct {")
                for f in n.body:
                    need(
                        isinstance(f, ast.AnnAssign)
                        and isinstance(f.target, ast.Name)
                        and f.value is None,
                        "Expected field: Type",
                    )
                    field = ident(f.target.id)
                    need(field not in fields, "Duplicate field")
                    fields[field] = self.type(f.annotation)
                    self.lines.append(f'F_{field} {fields[field]} `json:"{field}"`')
                self.lines.append("}")

    def function(self, n):
        args = n.args
        need(
            not (args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults),
            "Only typed positional parameters",
        )
        self.vars = {ident(a.arg): self.type(a.annotation) for a in args.args}
        need(len(self.vars) == len(args.args), "Duplicate parameters")
        key = self.key + n.name
        ret = self.app.functions[key]
        if key == "entry_main":
            need(not self.vars and not ret, "main takes no arguments and returns void")
        params = ",".join("v_" + k + " " + v for k, v in self.vars.items())
        self.lines.append(f"func {key}({params}) {ret} {{")
        self.checked = bool(n.decorator_list)
        if n.decorator_list:
            need(
                ret == "int64" and all(t == "int64" for t in self.vars.values()),
                "Checked functions take and return int",
            )
            contract = Contract(n)
            self.app.models[self.path.name + "::" + n.name] = contract.check()
            pre = contract.clauses.get("requires")
            if pre is not None:
                self.lines.append(
                    "require("
                    + self.expr(pre)[0]
                    + ", "
                    + quoted(n.name + " precondition failed")
                    + ")"
                )
        self.block(n.body)
        self.lines.append("}")

    def block(self, items):
        prev = self.vars.copy()
        for n in items:
            self.line = n.lineno
            self.lines.append(f"//line {self.path.name}:{n.lineno}")
            self.statement(n)
        self.vars = prev

    def statement(self, n):
        emit = self.lines.append
        if isinstance(n, ast.AnnAssign):
            need(
                isinstance(n.target, ast.Name) and n.value is not None, "Expected initialized local"
            )
            k = ident(n.target.id)
            need(k not in self.vars and k not in self.imports, "Shadowing not supported")
            t = self.type(n.annotation)
            expr, _ = self.expr(n.value, t)
            self.vars[k] = t
            emit(f"var v_{k} {t} = {expr}; _ = v_{k}")
        elif isinstance(n, ast.Assign):
            need(len(n.targets) == 1, "Expected single assignment")
            target, typ = self.target(n.targets[0])
            emit(target + " = " + self.expr(n.value, typ)[0])
        elif isinstance(n, ast.AugAssign):
            need(isinstance(n.target, ast.Name), "Use a local for compound assignment")
            target, _ = self.target(n.target)
            emit(target + " = " + self.expr(ast.BinOp(n.target, n.op, n.value))[0])
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            emit(self.expr(n.value)[0])
        elif isinstance(n, ast.Return):
            emit("return " + (self.expr(n.value)[0] if n.value else ""))
        elif isinstance(n, ast.Assert):
            msg = (
                self.expr(n.msg)[0]
                if n.msg
                else quoted(f"assertion failed at {self.path.name}:{self.line}")
            )
            emit("if !(" + self.expr(n.test)[0] + ") { require(false," + msg + ") }")
        elif isinstance(n, (ast.If, ast.While)):
            loop = isinstance(n, ast.While)
            need(not loop or not n.orelse, "Loop else unsupported")
            emit(("for " if loop else "if ") + self.expr(n.test)[0] + " {")
            if loop and self.checked:
                need(
                    len(n.body) >= 3
                    and all(
                        isinstance(a, ast.Expr)
                        and isinstance(a.value, ast.Call)
                        and isinstance(a.value.func, ast.Name)
                        and a.value.func.id == key
                        for a, key in zip(n.body, ("invariant", "decreases"))
                    ),
                    "Checked loops need invariant and decreases",
                )
                self.block(n.body[2:])
            else:
                self.block(n.body)
            if n.orelse:
                emit("} else {")
                self.block(n.orelse)
            emit("}")
        elif isinstance(n, ast.For):
            need(isinstance(n.target, ast.Name) and not n.orelse, "Expected simple for")
            k = ident(n.target.id)
            need(k not in self.vars and k not in self.imports, "Loop variable already bound")
            it = n.iter
            if isinstance(it, ast.Call) and isinstance(it.func, ast.Name) and it.func.id == "range":
                need(
                    1 <= len(it.args) <= 2 and not it.keywords,
                    "Expected range(stop) or range(start,stop)",
                )
                vals = [self.expr(a)[0] for a in it.args]
                start = "int64(0)" if len(vals) == 1 else vals[0]
                emit(
                    f"for v_{k}, end{self.line} := {start}, {vals[-1]}; v_{k}<end{self.line}; v_{k}++ {{"
                )
                self.vars[k] = "int64"
            else:
                seq, typ = self.expr(it)
                need(typ.startswith("[]"), "Loop expects list or range")
                self.vars[k] = typ[2:]
                emit(f"for _, v_{k} := range {seq} {{")
            emit("_ = v_" + k)
            self.block(n.body)
            del self.vars[k]
            emit("}")
        elif isinstance(n, ast.Break):
            emit("break")
        elif isinstance(n, ast.Continue):
            emit("continue")
        else:
            raise ValueError("Unsupported statement " + type(n).__name__)

    def target(self, n):
        need(isinstance(n, (ast.Name, ast.Attribute, ast.Subscript)), "Invalid target")
        if isinstance(n, ast.Subscript):
            seq, t = self.expr(n.value)
            need(t.startswith(("[]", "map[")), "Cannot assign through index")
            return f"{seq}[{self.expr(n.slice)[0]}]", t.split("]", 1)[1]
        return self.expr(n)

    def expr(self, n, hint=None):
        if isinstance(n, ast.Name):
            return "v_" + ident(n.id), self.vars[n.id]
        if isinstance(n, ast.Constant):
            v = n.value
            if type(v) is str:
                return quoted(v), "string"
            if type(v) is bool:
                return str(v).lower(), "bool"
            if type(v) is int:
                return f"int64({v})", "int64"
            if type(v) is float:
                return f"float64({v!r})", "float64"
        if isinstance(n, ast.List):
            items = [self.expr(x, hint[2:] if hint else None) for x in n.elts]
            need(hint or items, "Empty list needs a type annotation")
            t = hint or "[]" + items[0][1]
            need(t.startswith("[]"), "Expected a list")
            return t + "{" + ",".join(x for x, _ in items) + "}", t
        if isinstance(n, ast.Dict):
            need(hint and hint.startswith("map["), "Dictionary literal needs a declared map type")
            return hint + "{" + ",".join(
                self.expr(k)[0] + ":" + self.expr(v, hint.split("]", 1)[1])[0]
                for k, v in zip(n.keys, n.values)
            ) + "}", hint
        if isinstance(n, ast.Attribute):
            obj, t = self.expr(n.value)
            return obj + ".F_" + ident(n.attr), self.app.records[t][n.attr]
        if isinstance(n, ast.Subscript):
            seq, t = self.expr(n.value)
            idx = self.expr(n.slice)[0]
            if t.startswith("map["):
                return f"lookup({seq},{idx})", t.split("]", 1)[1]
            need(t.startswith("[]"), "Only lists and dictionaries are indexable")
            return f"{seq}[{idx}]", t[2:]
        if isinstance(n, ast.Call):
            return self.call(n)
        if isinstance(n, ast.UnaryOp):
            if (
                isinstance(n.op, ast.USub)
                and isinstance(n.operand, ast.Constant)
                and n.operand.value == 2**63
                and type(n.operand.value) is int
            ):
                return "int64(-9223372036854775808)", "int64"
            x, t = self.expr(n.operand)
            if isinstance(n.op, ast.Not):
                return "(!" + x + ")", "bool"
            if isinstance(n.op, ast.USub):
                if t == "float64":
                    return "(-" + x + ")", t
                return f"checkedSub(0,{x})", "int64"
        if isinstance(n, ast.BoolOp):
            op = " && " if isinstance(n.op, ast.And) else " || "
            return "(" + op.join(self.expr(v)[0] for v in n.values) + ")", "bool"
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in CMP:
            return "(" + self.expr(n.left)[0] + CMP[type(n.ops[0])] + self.expr(n.comparators[0])[
                0
            ] + ")", "bool"
        if isinstance(n, ast.BinOp) and type(n.op) in ARITH:
            a, t = self.expr(n.left)
            b, _ = self.expr(n.right)
            fn, op = ARITH[type(n.op)]
            if t in ("float64", "string"):
                return f"({a} {op} {b})", t
            return f"{fn}({a},{b})", "int64"
        raise ValueError("Unsupported expression " + type(n).__name__)

    def call(self, n):
        need(not n.keywords, "Only positional arguments")
        name = n.func.id if isinstance(n.func, ast.Name) else ""
        if name in ("ok", "value", "error"):
            (obj,) = n.args
            expr, t = self.expr(obj)
            need(t.startswith("outcome["), "Expected a Result")
            if name == "ok":
                return "(" + expr + ".err == nil)", "bool"
            if name == "error":
                return expr + ".message()", "string"
            return expr + ".get()", t[8:-1]
        if name == "decode":
            typ, text = n.args
            t = self.type(typ)
            return f"fromJSON[{t}]({self.expr(text)[0]})", t
        if name == "parallel_map":
            seq, fun = n.args
            fn = self.ref(fun)
            return "parallel(" + self.expr(seq)[0] + "," + fn + ")", "[]" + self.app.functions[fn]
        parts = [self.expr(arg) for arg in n.args]
        args = ",".join(x for x, _ in parts)
        if name == "args":
            need(not args, "args takes no parameters")
            return "slices.Clone(os.Args[1:])", "[]string"
        if name == "len":
            need(len(parts) == 1, "len expects one argument")
            return f"int64(len({args}))", "int64"
        if name in BUILTINS:
            fn, t = BUILTINS[name]
        elif name in ("min", "max", "append", "sorted", "keys", "get"):
            need(parts, "Missing collection or argument")
            fn = {"sorted": "sortedCopy", "get": "valueOr"}.get(name, name)
            t = parts[0][1]
            if name in ("keys", "get"):
                need(t.startswith("map["), "Expected a dictionary")
                t = "[]" + t[4 : t.index("]")] if name == "keys" else t.split("]", 1)[1]
        else:
            fn = self.ref(n.func)
            if fn in self.app.records:
                need(len(parts) == len(self.app.records[fn]), "Record constructor needs all fields")
                return fn + "{" + args + "}", fn
            t = self.app.functions[fn]
        return fn + "(" + args + ")", t


def is_app(text):
    return bool(re.search(r"^(?:fn|def)\s+\w+\s*\(.*\).*:", text, re.M))


def translate(path):
    need(re.fullmatch("[A-Za-z0-9_.-]+", path.name), "Use a simple filename")
    app = Frontend(path.parent)
    app.module(path)
    need("entry_main" in app.functions, "Expected fn main()")
    runtime = Path(__file__).with_name("runtime.go").read_text(encoding="utf8")
    return runtime + "\n" + "\n".join(app.code) + "\n", app.models


def compile_app(path, out, target=None):
    text, models = translate(path)
    go = shutil.which("go")
    need(go, "Install Go 1.22 or later to build applications")
    need(not out.exists(), "Output already exists")
    env = dict(os.environ, CGO_ENABLED="0", GOWORK="off", GOTOOLCHAIN="local", GOFLAGS="")
    if target:
        need(re.fullmatch("(darwin|windows|linux)/(arm64|amd64)", target), "Invalid native target")
        env["GOOS"], env["GOARCH"] = target.split("/")
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        (folder / "app.go").write_text(text, encoding="utf8")
        run = subprocess.run(
            [go, "build", "-trimpath", "-o", "program", "app.go"],
            capture_output=True,
            encoding="utf8",
            env=env,
            cwd=folder,
            timeout=240,
        )
        need(run.returncode == 0, run.stderr.strip())
        with (folder / "program").open("rb") as src, out.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        out.chmod(out.stat().st_mode | 0o100)
    return dict(binary=str(out), checked_scalar_contracts=models, application_proof="none")
