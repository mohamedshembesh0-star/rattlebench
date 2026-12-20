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


def test_text_workflow(tmp_path):
    draft = tmp_path / "draft.rbx"
    fixed = tmp_path / "fixed.rbx"
    assert main(["infer", "examples/draft.rbx", "-o", str(draft)]) == 0
    assert main(["repair", str(draft), "-o", str(fixed)]) == 0
    assert main(["check", str(fixed)]) == 0
    assert main(["run", str(fixed), "3", "10"]) == 0
    assert main(["run", str(fixed), "-1", "0"]) == 1


def test_concrete():
    from rattlebench.language import execute, load_program

    m = Model(load_program(Path("examples/debit.rbx")))
    for x in range(256):
        for y in range(256):
            assert execute(m, [x, y]) == max(0, x - y)
    with pytest.raises(ValueError):
        execute(Model(example("subtract")), [0, 1])
    with pytest.raises(ValueError):
        execute(Model(example("add")), [2**32 - 1, 1])


def test_refuse_external_failure(tmp_path, monkeypatch):
    from rattlebench import cli

    monkeypatch.setattr(cli, "checked", lambda *args: {"exit": 1, "log": "rejected"})
    target = tmp_path / "bad.json"
    assert (
        main(
            [
                "repair",
                "examples/difference.json",
                "-o",
                str(target),
                "--upstream",
                "here",
                "--engine",
                "antt",
            ]
        )
        == 2
    )
    assert not target.exists()
    assert (
        main(
            [
                "lock",
                "packages.json",
                "--save",
                str(target),
                "--upstream",
                "here",
                "--engine",
                "antt",
            ]
        )
        == 1
    )
    assert not target.exists()


def test_model_lock(tmp_path):
    baseline = tmp_path / "base"
    assert main(["lock", "packages.json", "--save", str(baseline)]) == 0
    assert main(["lock", "packages.json", "--baseline", str(baseline)]) == 0
    assert len(read(baseline)["packages"]["arithmetic"]["models"]) == 2


def test_lsp_failure():
    from rattlebench.editor import diagnostics

    d = list(
        diagnostics(
            "file:///example.rbx", "fn debit(a,b) -> u8\n ensures result == a - b\n return a - b"
        )
    )
    assert d[0]["range"]["start"]["line"] == 2
    assert d[0]["code"] == "overflow_or_underflow"
