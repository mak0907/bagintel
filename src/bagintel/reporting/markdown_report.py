"""Markdown rendering of a ``ReportView`` (GitHub-flavoured tables)."""

from __future__ import annotations

from bagintel.reporting.report_models import ReportView, Table


def _cell(v: str) -> str:
    return v.replace("|", "\\|").replace("\n", " ")


def _table(t: Table) -> list[str]:
    align = t.align or ["l"] * len(t.headers)
    out = ["| " + " | ".join(_cell(h) for h in t.headers) + " |",
           "|" + "|".join("---:" if a == "r" else "---" for a in align) + "|"]
    out += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in t.rows]
    return out


def render_markdown(v: ReportView) -> str:
    lines = [f"# {v.title}", "", f"{v.subtitle}. {v.generated}.", "", "## Contents", ""]
    lines += [f"- [{s.title}](#{s.anchor})" for s in v.sections]
    for s in v.sections:
        lines += ["", f"<a id=\"{s.anchor}\"></a>", f"## {s.title}", ""]
        if s.anchor == "limitations":
            lines += [f"- {x}" for x in s.intro]
        else:
            for x in s.intro:
                lines += [x, ""]
        if s.anchor == "issues":
            if not v.issues:
                lines.append("No issues found.")
            for i in v.issues:
                where = f" `{i.topic}`" if i.topic else ""
                lines.append(f"- **{i.severity.value}** `{i.code}`{where}: {_cell(i.message)}")
        if s.table:
            lines += _table(s.table)
        for b in s.blocks:
            lines += ["", f"### {b.title}", ""]
            lines += [f"- {_cell(x)}" for x in b.lines]
            if b.table:
                lines += [""] + _table(b.table)
            for f in b.figures:
                lines += ["", f"![{f.caption}]({f.path})"]
    return "\n".join(lines).rstrip() + "\n"
