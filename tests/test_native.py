import json
import subprocess
import sys

import pytest

from rattlebench.cli import main
from rattlebench.native import compile_app, translate


def compile_run(tmp_path, source, *args):
    path = tmp_path / "app.rbx"
    path.write_text(source, encoding="utf8")
    exe = tmp_path / ("app.exe" if sys.platform == "win32" else "app")
    compile_app(path, exe)
    return subprocess.run(
        [str(exe), *args], capture_output=True, encoding="utf8", timeout=10, cwd=tmp_path
    )


@pytest.mark.parametrize(
    "app,argv,want",
    [
        ("inventory", [], [{"name": "tea", "remaining": 6}, {"name": "coffee", "remaining": 0}]),
        ("count", ["Hi", "HELLO Hello", "你好"], {"hi": 1, "hello": 2, "你好": 1}),
        ("ledger", ["examples/data.json"], {"tea": 12, "coffee": 0}),
    ],
)
def test_examples(app, argv, want, capfd):
    assert main(["run", f"examples/{app}.rbx", *argv]) == 0
    assert json.loads(capfd.readouterr().out) == want


def test_prime(capfd):
    assert main(["run", "examples/primes.rbx", "19"]) == 0
    assert capfd.readouterr().out.split() == ["2", "3", "5", "7", "11", "13", "17"]


def test_modules(tmp_path):
    (tmp_path / "maths.rbx").write_text(
        "fn fact(n: int) -> int:\n    if n == 0:\n        return 1\n    return n * fact(n - 1)\n"
    )
    p = compile_run(tmp_path, "import maths\nfn main():\n    print(maths.fact(6), sqrt(9.0))")
    assert p.stdout.strip() == "720 3"


def test_file(tmp_path):
    p = compile_run(
        tmp_path,
        'fn main():\n    save("note", "hello")\n    print(read("note"))\n    save("note","changed")',
    )
    assert p.stdout.strip() == "hello"
    assert p.returncode != 0 and (tmp_path / "note").read_text() == "hello"


def test_parallel_failure(tmp_path):
    p = compile_run(
        tmp_path,
        "fn bad(n: int) -> int:\n    return 2 / n\nfn main():\n    print(parallel_map([1, 0, 3], bad))",
    )
    assert p.returncode and "division by zero" in p.stderr


def test_overflow(tmp_path):
    p = compile_run(tmp_path, "fn main():\n    print(9223372036854775807 + 1)")
    assert p.returncode and "overflow" in p.stderr


def test_guards(tmp_path):
    (tmp_path / "inc.rbx").write_text(
        "fn inc(n) -> u8\n  requires n < 255\n  ensures result == n + 1\n  return n + 1"
    )
    p = compile_run(tmp_path, "import inc\nfn main():\n    print(inc.inc(255))")
    assert p.returncode and "precondition" in p.stderr


def test_native_type_error(tmp_path):
    with pytest.raises(ValueError, match="int64"):
        compile_run(tmp_path, 'fn main():\n    n: int = "wrong"')


def test_duplicate(tmp_path):
    out = tmp_path / "old"
    out.write_text("safe")
    assert main(["build", "examples/count.rbx", "-o", str(out)]) == 1
    assert out.read_text() == "safe"


def test_decline_broken_import(tmp_path):
    (tmp_path / "sub.rbx").write_text(
        "fn sub(x,y) -> u8\n  ensures result == x - y\n  return x - y"
    )
    p = tmp_path / "app.rbx"
    p.write_text("import sub\nfn main():\n    print(sub.sub(0,1))")
    with pytest.raises(ValueError, match="model checks"):
        translate(p)


def test_cycle(tmp_path):
    p = tmp_path / "app.rbx"
    p.write_text("import app\nfn main():\n    print(1)")
    with pytest.raises(ValueError, match="Circular"):
        translate(p)


def test_recover(tmp_path):
    p = compile_run(
        tmp_path,
        """fn main():
    for s in args():
        n: Result[int] = try_int(s)
        if ok(n):
            print(value(n))
        else:
            print(len(error(n)) > 0)
    file: Result[str] = try_read("absent.txt")
    print(ok(file))
""",
        "0042",
        "bad",
    )
    assert p.stdout.split() == ["42", "true", "false"]
