import ctypes
import os
import shutil
import subprocess
import sys

import pytest
import wasmtime

from rattlebench.audit import read
from rattlebench.emit import export
from rattlebench.model import Model


def test_wasm_native(tmp_path):
    model = Model(Model(read("examples/difference.json")).repair()["program"])
    out = tmp_path / "crate"
    export(model, out)
    store = wasmtime.Store()
    module = wasmtime.Module(store.engine, (out / "portable.wat").read_text())
    wasm = wasmtime.Instance(store, module, []).exports(store)["distance"]
    native = None
    if shutil.which("cc") and os.name == "posix":
        lib = out / "native.so"
        subprocess.run(
            [
                "cc",
                "-dynamiclib" if sys.platform == "darwin" else "-shared",
                "-fPIC",
                "-O2",
                str(out / "portable.c"),
                "-o",
                str(lib),
            ],
            check=True,
        )
        native = ctypes.CDLL(str(lib)).distance
        native.restype = ctypes.c_uint8
        native.argtypes = [ctypes.c_uint8] * 2
    for a in range(256):
        for b in range(256):
            assert wasm(store, a, b) == abs(a - b)
            if native:
                assert native(a, b) == abs(a - b)


@pytest.mark.parametrize("bits", [8, 16, 32])
def test_wasm_limit(tmp_path, bits):
    m = Model(
        dict(
            name="product",
            args=["x", "y"],
            bits=bits,
            requires=f"x * y <= {2**bits - 1}",
            ensures="result == x * y",
            body="x * y",
        )
    )
    out = tmp_path / "crate"
    export(m, out)
    store = wasmtime.Store()
    module = wasmtime.Module(store.engine, (out / "portable.wat").read_text())
    f = wasmtime.Instance(store, module, []).exports(store)["product"]
    assert f(store, m.limit, 1) & 0xFFFFFFFF == m.limit
