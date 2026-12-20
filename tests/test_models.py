import json
from pathlib import Path

import pytest

from rattlebench.audit import read
from rattlebench.cli import main
from rattlebench.emit import generate
from rattlebench.model import Model


def example(key):
    return read(Path(__file__).parents[1] / "examples" / f"{key}.json")


@pytest.mark.parametrize(
    "bad",
    [
        "x.__class__",
        "open('x')",
        "[x]",
        "(lambda: 7)()",
        "x / y",
        "x ** 2",
        "x if y else 2",
        "unknown",
        "-1",
        "256",
        "True",
        "min(x,y,z)",
        "x < y",
        "1 # note",
    ],
)
def test_invalid(bad):
    with pytest.raises(ValueError):
        Model({**example("difference"), "body": bad})


def test_no_duplicate(tmp_path):
    p = tmp_path / "a"
    p.write_text('{"name":1,"name":2}')
    with pytest.raises(ValueError):
        read(p)


def test_critic():
    m = Model(example("weak"))
    c = m.critique()
    assert c["ambiguous"]["first"] != c["ambiguous"]["second"]
    assert c["wrong_allowed"]["expected"] != c["wrong_allowed"]["allowed"]
    assert not m.failure(m.body)
    with pytest.raises(ValueError):
        m.repair()
    with pytest.raises(ValueError):
        generate(m)


def test_draft():
    m = Model(example("infer"))
    assert m.infer()["ensures"] == "result == max(x, y)"
    assert m.post is None


def test_contradiction():
    d = example("infer")
    d["examples"].append([4, 9, 2])
    with pytest.raises(ValueError):
        Model(d).infer()


def test_domain():
    d = example("add")
    assert not Model(d).critique()
    assert Model({**d, "requires": "x < 0"}).critique() == {"empty_domain": True}
    del d["requires"]
    assert "impossible" in Model(d).critique()


def test_bad_intermediate():
    m = Model({**example("add"), "body": "(x + 1) - 1", "ensures": "result == x"})
    assert m.failure(m.body)["overflow_or_underflow"]["x"] == 2**32 - 1


@pytest.mark.parametrize("key", ["difference", "subtract"])
def test_repair(key):
    m = Model(example(key))
    assert m.failure(m.body)
    fixed = Model(m.repair()["program"])
    assert m.lock == fixed.lock and not fixed.failure(fixed.body)
    assert "ensures" in generate(fixed)["src/lib.rt"]


def test_criteria():
    m = Model(
        {"name": "small", "args": ["x"], "ensures": "result <= x and result >= x", "body": "x"}
    )
    assert not m.critique() and not m.failure(m.body)
    assert "×" in generate(m)["src/lib.rt"]


def test_cli(tmp_path, capsys):
    path = "examples/difference.json"
    new = tmp_path / "new.json"
    assert main(["check", path]) == 2
    assert main(["repair", path, "-o", str(new)]) == 0
    assert main(["repair", path, "-o", str(new)]) == 1
    assert main(["check", str(new)]) == 0
    assert main(["emit", str(new), "-o", str(tmp_path / "crate")]) == 0
    assert json.loads((tmp_path / "crate/program.json").read_text()) == read(new)
    assert main(["check", str(tmp_path / "missing")]) == 1
