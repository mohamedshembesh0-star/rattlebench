from pathlib import Path

import pytest

from rattlebench.catalog import entries, fetch, validate


@pytest.mark.parametrize("key", list(entries()))
def test_packages(key, tmp_path):
    result = fetch(key, tmp_path, Path("registry"))
    src = Path(result["path"]).read_bytes()
    assert result["checked_contract"] == entries()[key]["contract"]
    with pytest.raises(ValueError):
        validate(key, src + b" ")
    with pytest.raises(FileExistsError):
        fetch(key, tmp_path, Path("registry"))


def test_bad_version(tmp_path):
    with pytest.raises(ValueError):
        fetch("../bad@2", tmp_path)
