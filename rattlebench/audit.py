"""Static review and explicit local package locks. Never load or execute build rules."""

import ast
import hashlib
import json
import os
import re
from pathlib import Path

from .model import digest, need


def read(path):
    def pairs(items):
        d = {}
        for k, v in items:
            need(k not in d, f"Duplicate field {k}")
            d[k] = v
        return d

    return json.loads(Path(path).read_text(encoding="utf8"), object_pairs_hook=pairs)


def source_notes(text):
    # Hide comments and strings while preserving offsets for line reporting.
    clean = re.sub(
        r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"',
        lambda m: (
            ' "' + m[0][1:-1] + '" ' if m[0] in ('"C"', '"Rust"') else re.sub("[^\n]", " ", m[0])
        ),
        text,
        flags=re.DOTALL,
    )
    for m in re.finditer(
        r'\b(?:requires|ensures)(?:\s+\w+)?\s*\{|\bextern\s+"(?:C|Rust)"|#\s*!?\s*\[\s*(?:unconfined|partial)\b',
        clean,
    ):
        line = clean.count("\n", 0, m.start()) + 1
        if m[0].startswith("extern"):
            yield line, "foreign", "Review imported contracts and MIR scope"
        elif m[0].startswith("#"):
            yield line, "scope", "Review termination and IO assumptions"
        else:
            depth = 1
            end = m.end()
            while end < len(clean) and depth:
                depth += (clean[end] == "{") - (clean[end] == "}")
                end += 1
            body = " ".join(clean[m.start() : end].split())
            if depth:
                yield line, "unknown", "Unclosed clause"
            elif re.search(r"\bresult\s*≡\s*result\s*}", body):
                yield line, "vacuous", body
            else:
                yield line, "contract", body


def build_notes(text):
    try:
        tree = ast.parse(text)
    except SyntaxError:
        yield 1, "unknown", "Build file requires manual review"
        return
    for node in ast.walk(tree):
        if not isinstance(node, ast.keyword):
            continue
        k = node.arg
        if k not in (
            "axioms",
            "proved",
            "unproved",
            "unproved_modules",
            "deps",
            "cc_deps",
            "rust_deps",
            None,
        ):
            continue
        try:
            v = ast.literal_eval(node.value)
        except (ValueError, TypeError):
            v = None
        category = "dependency"
        if k is None or v is None:
            category = "unknown"
        elif k == "proved" and v is not True or k in ("unproved", "unproved_modules") and v:
            category = "skipped"
        elif k == "axioms" and v:
            category = "axiom"
        elif k in ("cc_deps", "rust_deps") and v:
            category = "foreign"
        yield node.lineno, category, ast.unparse(node)


def scan(root):
    root = Path(root)
    need(root.is_dir() and not root.is_symlink(), "Select a real directory")
    files = {}
    notes = []

    def onerror(e):
        raise e

    for folder, dirs, names in os.walk(root, onerror=onerror):
        if ".git" in dirs:
            dirs.remove(".git")
        for d in dirs:
            need(not (Path(folder) / d).is_symlink(), f"Symlink directory {d}")
        for name in names:
            p = Path(folder) / name
            path = p.relative_to(root).as_posix()
            need(not p.is_symlink() and p.is_file(), f"Unsupported file {path}")
            with p.open("rb") as f:
                files[path] = hashlib.file_digest(f, "sha256").hexdigest()
            if name.endswith(".axioms"):
                notes.append([path, 1, "axiom", "Check resolved assumptions and freshness"])
            if name.endswith((".rt", ".rs")):
                reader = source_notes
            elif name in ("BUILD", "BUILD.bazel") or name.endswith(".bzl"):
                reader = build_notes
            else:
                continue
            for line, kind, msg in reader(p.read_text(encoding="utf8")):
                notes.append([path, line, kind, msg])
    need(files, "Empty tree")
    return dict(files=dict(sorted(files.items())), notes=sorted(notes), sha256=digest(files))


def diff(old, new):
    a, b = old["files"], new["files"]
    return [
        [k, "added" if k not in a else "removed" if k not in b else "modified"]
        for k in sorted(a.keys() | b.keys())
        if a.get(k) != b.get(k)
    ]


def lock(manifest, validate=None):
    manifest = Path(manifest)
    config = read(manifest)
    need(
        set(config) == {"packages", "deny"}
        and type(config["packages"]) is dict
        and config["packages"],
        "Expected packages and deny",
    )
    deny = config["deny"]
    need(
        type(deny) is list
        and set(deny) <= {"foreign", "unknown", "skipped", "scope", "vacuous", "axiom"},
        "Unknown deny category",
    )
    entries = {}
    active = set()
    violations = []

    def visit(name):
        need(name not in active, f"Dependency cycle at {name}")
        if name in entries:
            return entries[name]["closure"]
        active.add(name)
        entry = config["packages"][name]
        need(
            set(entry) in ({"path", "deps"}, {"path", "deps", "models"})
            and type(entry.get("models", [])) is list
            and type(entry["deps"]) is list
            and isinstance(entry["path"], str),
            "Bad package entry",
        )
        root = manifest.parent / entry["path"]
        need(root.resolve().is_relative_to(manifest.parent.resolve()), "Package outside workspace")
        deps = {n: visit(n) for n in sorted(entry["deps"])}
        snapshot = scan(root)
        violations.extend([[name, *item] for item in snapshot["notes"] if item[2] in deny])
        record = {"path": entry["path"], "dependencies": deps, "sha256": snapshot["sha256"]}
        models = {}
        for path in entry.get("models", []):
            need(path in snapshot["files"] and validate is not None, f"Invalid model path {path}")
            models[path] = validate(root / path)
        if models:
            need(snapshot["sha256"] == scan(root)["sha256"], "Package changed during validation")
            record["models"] = models
        entries[name] = {**record, "closure": digest(record)}
        active.remove(name)
        return entries[name]["closure"]

    for name in sorted(config["packages"]):
        visit(name)
    return dict(format=1, policy=digest(config), packages=entries, violations=violations)
