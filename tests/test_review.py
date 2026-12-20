import io
import json

import pytest

from rattlebench.audit import build_notes, diff, lock, scan, source_notes
from rattlebench.cli import main
from rattlebench.editor import serve
from rattlebench.report import report


def test_lock(tmp_path):
    for d in ["a", "b"]:
        (tmp_path / d).mkdir()
        (tmp_path / d / "src.rt").write_text("fn main() {}")
    manifest = tmp_path / "packages.json"
    data = {
        "packages": {"a": {"path": "a", "deps": ["b"]}, "b": {"path": "b", "deps": []}},
        "deny": ["skipped", "foreign"],
    }
    manifest.write_text(json.dumps(data))
    old = lock(manifest)
    out = tmp_path / "baseline"
    assert main(["lock", str(manifest), "--save", str(out)]) == 0
    assert main(["lock", str(manifest), "--baseline", str(out)]) == 0
    (tmp_path / "b/BUILD").write_text("rule(proved=False)")
    new = lock(manifest)
    assert old["packages"]["a"]["closure"] != new["packages"]["a"]["closure"]
    assert new["violations"]
    assert main(["lock", str(manifest), "--baseline", str(out)]) == 2
    data["packages"]["b"]["deps"] = ["a"]
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        lock(manifest)


def test_diff(tmp_path):
    src = tmp_path / "pkg"
    src.mkdir()
    p = src / "main.rt"
    p.write_text("ensures { result ≡\n 4 }")
    first = scan(src)
    assert "4" in first["notes"][0][3]
    assert main(["review", str(src), "--save", str(tmp_path / "base")]) == 0
    p.write_text("ensures { result ≡ result }")
    assert diff(first, scan(src)) == [["main.rt", "modified"]]
    assert main(["review", str(src), "--baseline", str(tmp_path / "base")]) == 2
    p.rename(src / "two.rt")
    assert len(diff(first, scan(src))) == 2


def test_rules():
    assert not list(source_notes("// ensures {x}\n/* requires {y} */"))
    assert list(source_notes('extern "C" {'))[0][1] == "foreign"
    assert list(build_notes("rule(**options)"))[0][1] == "unknown"
    assert list(build_notes("rule("))[0][1] == "unknown"
    assert list(build_notes('rule(axioms=["foo::*"])'))[0][1] == "axiom"


def test_html(tmp_path):
    (tmp_path / "x.rt").write_text("ensures { <script>alert() }")
    assert "<script>alert" not in report(scan(tmp_path), [])


def test_editor():
    params = {"textDocument": {"uri": "file:///x.rt", "text": "ensures { result ≡ result }"}}
    buf = json.dumps({"method": "textDocument/didOpen", "params": params}).encode()
    writer = io.BytesIO()
    serve(io.BytesIO(f"Content-Length: {len(buf)}\r\n\r\n".encode() + buf), writer)
    assert b"vacuous" in writer.getvalue()
