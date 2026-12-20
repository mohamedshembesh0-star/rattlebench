from pathlib import Path

import pytest

from rattlebench.cli import main
from rattlebench.native import translate


def check(tmp_path, source):
    p = tmp_path / "app.rbx"
    p.write_text(source + "\nfn main():\n    print(1)\n")
    return translate(p)


def test_signed(capfd):
    assert main(["run", "examples/checked.rbx", "-77", "0", "12"]) == 0
    assert capfd.readouterr().out.split() == ["77", "0", "12"]
    _, models = translate(Path("examples/checked.rbx"))
    assert models["checked.rbx::magnitude"]["obligations"] >= 2


def test_mutation(tmp_path):
    check(
        tmp_path,
        "@requires(x < 100)\n@ensures(result == x + 1)\nfn inc(x: int) -> int:\n    x = x + 1\n    return x",
    )


@pytest.mark.parametrize(
    "claim,body,reason",
    [
        ("@ensures(result == x)", "return x + 1", "overflow"),
        ("@ensures(result == x)", "return 1", "postcondition"),
        ("@ensures(result == x)", "assert x != 1\n    return x", "assertion"),
        ("@requires(x < x)\n@ensures(result == x)", "return x", "Empty precondition"),
        ("@ensures(result >= 0)", "if x > 0:\n        return x", "no return"),
        (
            "@ensures(result >= 0)",
            "while x > 0:\n        x = x - 1\n    return 0",
            "Unsupported checked",
        ),
    ],
)
def test_bad(tmp_path, claim, body, reason):
    with pytest.raises(ValueError, match=reason):
        check(tmp_path, claim + "\nfn f(x: int) -> int:\n    " + body)


def test_triangle(capfd):
    assert main(["run", "examples/triangle.rbx", "0", "7", "1000000"]) == 0
    assert capfd.readouterr().out.split() == ["0", "28", "500000500000"]


@pytest.mark.parametrize(
    "bad,reason",
    [
        ("i = i", "measure does not decrease"),
        ("i = i + 2", "invariant not preserved"),
    ],
)
def test_bad_loops(tmp_path, bad, reason):
    p = tmp_path / "loop.rbx"
    text = Path("examples/triangle.rbx").read_text().replace("i = i + 1", bad)
    if bad == "i = i":
        text = text.replace("acc = acc + i", "acc = acc")
    p.write_text(text)
    with pytest.raises(ValueError, match=reason):
        translate(p)


def test_editor():
    from rattlebench.editor import diagnostics

    broken = Path("examples/checked.rbx").read_text().replace("return -x", "return x")
    rows = list(diagnostics("file:///test.rbx", broken))
    assert rows[0]["code"] == "contract-error"
    assert rows[0]["range"]["start"]["line"] == 4
