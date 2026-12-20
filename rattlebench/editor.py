"""Minimal LSP server for full-document .rt, .rs and BUILD file diagnostics."""

import json

import z3

from .audit import build_notes, source_notes
from .language import parse_program
from .model import Model


def program_notes(text):
    if not text.strip():
        return
    try:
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
        yield 1, "invalid", str(e)


def diagnostics(uri, text):
    read = source_notes if uri.endswith((".rt", ".rs")) else build_notes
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
            send(id=req["id"], result={"capabilities": {"textDocumentSync": 1}})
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
            send(
                method="textDocument/publishDiagnostics",
                params=dict(uri=uri, diagnostics=list(diagnostics(uri, text))),
            )
        elif "id" in req:
            send(id=req["id"], error={"code": -32601, "message": "Unsupported method"})
