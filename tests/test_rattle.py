from pathlib import Path

import pytest

from rattlebench.audit import read
from rattlebench.cli import main
from rattlebench.emit import generate
from rattlebench.model import Model
from rattlebench.rattle import SIG, import_source, replace_body


def test_adapter(tmp_path):
    p = Path("examples/debit.rt")
    dest = tmp_path / "new.rt"
    assert main(["check", str(p)]) == 2
    assert main(["repair", str(p), "-o", str(dest)]) == 0
    assert main(["check", str(dest)]) == 0
    assert SIG.match(p.read_text()).group() == SIG.match(dest.read_text()).group()


@pytest.mark.parametrize(
    "bad",
    [
        "unsafe { 42 }",
        "amount; 9",
        "let _rb0: u8 = balance - amount; 0",
        "amount } fn new() { balance",
    ],
)
def test_reject(bad):
    src = Path("examples/debit.rt").read_text().replace("    balance - amount", bad)
    with pytest.raises(ValueError):
        import_source(src)


def test_reject_weaken():
    src = Path("examples/debit.rt").read_text()
    with pytest.raises(ValueError):
        replace_body(src, {**import_source(src), "ensures": "result == result"})


@pytest.mark.parametrize("name", ["add", "difference", "subtract"])
def test_round_trip(name):
    m = Model(Model(read(f"examples/{name}.json")).repair()["program"])
    rt = generate(m)["src/lib.rt"]
    again = Model(import_source(rt))
    assert again.pre == m.pre and again.post == m.post and again.body == m.body


def test_quickfix():
    from rattlebench.editor import diagnostics, quickfix

    p = Path("examples/debit.rt")
    text = p.read_text()
    uri = p.resolve().as_uri()
    assert any(d["code"] == "overflow_or_underflow" for d in diagnostics(uri, text))
    repaired = quickfix(uri, text)[0]["edit"]["changes"][uri][0]["newText"]
    assert not list(diagnostics(uri, repaired))
    assert quickfix(uri, repaired) == []


def test_quickfix_comment():
    from rattlebench.editor import quickfix

    uri = "file:///function.rbx"
    src = "fn debit(a,b) -> u8\n  ensures result == a - b\n  return a - b  # before\n"
    repaired = quickfix(uri, src)[0]["edit"]["changes"][uri][0]["newText"]
    assert repaired.endswith("# before\n")
    assert quickfix(uri, repaired) == []
