"""Public scalar registry client. Each published index is pinned by this release."""

import hashlib
from pathlib import Path
from urllib.request import urlopen

from .audit import read
from .language import parse_program
from .model import Model, need

BASE = "https://raw.githubusercontent.com/mohamedshembesh0-star/rattlebench/"
INDEX = Path(__file__).with_name("catalog.json")


def entries():
    return read(INDEX)


def validate(key, raw):
    index = entries()
    need(key in index, "Unknown package or version. Run rattlebench catalog")
    meta = index[key]
    need(
        hashlib.sha256(raw).hexdigest() == meta["sha256"],
        "Package content differs from published digest",
    )
    m = Model(parse_program(raw.decode("utf8")))
    need(m.data["name"] == key.split("@")[0] and m.lock == meta["contract"], "Contract mismatch")
    need(m.body is not None and not m.critique() and not m.failure(m.body), "Model check failed")
    return m


def fetch(key, directory, offline=None):
    index = entries()
    need(key in index, "Unknown package or version. Run rattlebench catalog")
    name, version = key.split("@")
    meta = index[key]
    path = f"{name}/{version}.rbx"
    if offline:
        data = (offline / path).read_bytes()
    else:
        with urlopen(BASE + meta["revision"] + "/registry/" + path, timeout=20) as response:
            data = response.read(32769)
    m = validate(key, data)
    need(directory.is_dir(), "Choose an existing application directory")
    dest = directory / (name + ".rbx")
    with dest.open("xb") as f:
        f.write(data)
    return dict(package=key, path=str(dest), sha256=meta["sha256"], checked_contract=m.lock)
