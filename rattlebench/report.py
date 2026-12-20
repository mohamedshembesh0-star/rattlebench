from html import escape
from pathlib import Path


def report(snapshot, changes):
    rows = []

    def add(file, line, kind, message):
        fields = [kind, file + (f" · {line}" if line else ""), message]
        rows.append(
            f'<tr class="{kind}">'
            + "".join("<td>" + escape(str(v)) + "</td>" for v in fields)
            + "</tr>"
        )

    for path, status in changes:
        add(path, None, "changed", status)
    for note in snapshot["notes"]:
        add(*note)
    for path, h in snapshot["files"].items():
        add(path, None, "file", h)
    page = Path(__file__).with_name("report.html").read_text(encoding="utf8")
    return (
        page.replace("@count", str(len(snapshot["files"])))
        .replace("@changes", str(len(changes)))
        .replace("@id", snapshot["sha256"][:12])
        .replace("@rows", "".join(rows))
    )
