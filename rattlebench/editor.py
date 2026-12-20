"""Minimal LSP server for full-document .rt, .rs and BUILD file diagnostics."""

import ast
import json
import re

import z3

from .audit import build_notes, source_notes
from .contracts import Contract
from .language import parse_program
from .model import Model
from .native import is_app, parse_app
from .rattle import SIG, import_source, replace_body


def program_notes(text):
    if not text.strip():
        return
    try:
        if is_app(text):
            tree = parse_app(text)
            for fn in tree.body:
                if isinstance(fn, ast.FunctionDef) and fn.decorator_list:
                    try:
                        Contract(fn).check()
                    except (ValueError, TypeError, KeyError, z3.Z3Exception) as e:
                        match = re.search(r"line (\d+)", str(e))
                        yield int(match[1]) if match else fn.lineno, "contract-error", str(e)
            return
        m = Model(parse_program(text))
        issues = m.critique()
        if m.body is not None:
            issues.update(m.failure(m.body))
        for kind, info in issues.items():
            anchor = "return " if kind in {"postcondition", "overflow_or_underflow"} else "ensures "
            line = next(
                (i for i, s in enumerate(text.splitlines(), 1) if s.strip().startswith(anchor)), 1
            )
            yield line, kind, kind.replace("_", " ") + " " + json.dumps(info)
    except (SyntaxError, ValueError, TypeError, KeyError, RecursionError, z3.Z3Exception) as e:
        yield getattr(e, "lineno", 1) or 1, "invalid", str(e)


def rattle_notes(text):
    yield from source_notes(text)
    try:
        m = Model(import_source(text))
    except (ValueError, SyntaxError, KeyError, TypeError):
        return
    try:
        for kind, info in {**m.critique(), **m.failure(m.body)}.items():
            line = text[: SIG.match(text).end()].count("\n") + 1
            yield line, kind, kind.replace("_", " ") + " " + json.dumps(info)
    except (ValueError, z3.Z3Exception) as e:
        yield 1, "inconclusive", str(e)


def quickfix(uri, text):
    if not uri.endswith((".rbx", ".rt")):
        return []
    try:
        rt = uri.endswith(".rt")
        m = Model(import_source(text) if rt else parse_program(text))
        if m.body is None or not m.failure(m.body):
            return []
        fixed = m.repair()["program"]
        if rt:
            replacement = replace_body(text, fixed)
        else:
            lines = text.splitlines(keepends=True)
            index = next(i for i, s in enumerate(lines) if s.strip().startswith("return "))
            old = lines[index]
            comment = old[old.index("#") :] if "#" in old else old[len(old.rstrip()) :]
            lines[index] = (
                old[: old.index("return ")]
                + "return "
                + fixed["body"]
                + (" " if "#" in old else "")
                + comment
            )
            replacement = "".join(lines)
            if parse_program(replacement) != fixed:
                return []
        last = text.split("\n")[-1]
        end = dict(line=text.count("\n"), character=len(last.encode("utf-16-le")) // 2)
        edit = {"range": {"start": {"line": 0, "character": 0}, "end": end}, "newText": replacement}
        return [
            {
                "title": "Preview solver-checked body repair",
                "kind": "quickfix",
                "edit": {"changes": {uri: [edit]}},
            }
        ]
    except (
        StopIteration,
        ValueError,
        SyntaxError,
        KeyError,
        TypeError,
        RecursionError,
        z3.Z3Exception,
    ):
        return []


def diagnostics(uri, text):
    read = source_notes if uri.endswith((".rt", ".rs")) else build_notes
    if uri.endswith(".rt"):
        read = rattle_notes
    if uri.endswith(".rbx"):
        read = program_notes
    for line, kind, msg in read(text):
        if kind in ("dependency", "contract"):
            continue
        point = dict(line=line - 1, character=0)
        yield dict(
            range=dict(start=point, end={**point, "character": 1}),
            severity=2,
            source="rattlebench",
            code=kind,
            message=msg,
        )


def serve(reader, writer):
    documents = {}

    def send(**fields):
        buf = json.dumps(dict(jsonrpc="2.0", **fields)).encode()
        writer.write(f"Content-Length: {len(buf)}\r\n\r\n".encode() + buf)
        writer.flush()

    while True:
        headers = {}
        while True:
            raw = reader.readline()
            if not raw:
                return 0
            if not raw.strip():
                break
            key, _, value = raw.partition(b":")
            headers[key.lower()] = value.strip()
        size = int(headers.get(b"content-length", 0))
        if not 0 < size <= 8_000_000:
            return 1
        req = json.loads(reader.read(size))
        method = req.get("method")
        if method == "exit":
            return 0
        if method == "initialize":
            send(
                id=req["id"],
                result={"capabilities": {"textDocumentSync": 1, "codeActionProvider": True}},
            )
        elif method == "textDocument/codeAction":
            uri = req["params"]["textDocument"]["uri"]
            send(id=req["id"], result=quickfix(uri, documents.get(uri, "")))
        elif method == "shutdown":
            send(id=req["id"], result=None)
        elif method in ("textDocument/didOpen", "textDocument/didChange", "textDocument/didClose"):
            params = req["params"]
            doc = params["textDocument"]
            uri = doc["uri"]
            text = (
                params["contentChanges"][-1]["text"]
                if method.endswith("Change")
                else doc.get("text", "")
            )
            if method.endswith("Close"):
                documents.pop(uri, None)
            else:
                documents[uri] = text
            send(
                method="textDocument/publishDiagnostics",
                params=dict(uri=uri, diagnostics=list(diagnostics(uri, text))),
            )
        elif "id" in req:
            send(id=req["id"], error={"code": -32601, "message": "Unsupported method"})
