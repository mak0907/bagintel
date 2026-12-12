"""Self-contained HTML rendering of a ``ReportView`` (plots embedded as data URIs)."""

from __future__ import annotations

import base64
from pathlib import Path

from bagintel.core.errors import InvalidInputError
from bagintel.reporting.report_models import ReportView

TEMPLATE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{{ v.title }}</title>
<style>
:root { --fg:#1d2329; --muted:#5d6872; --line:#d9dee3; --bg:#ffffff; --side:#f4f6f8;
        --info:#1f6fb2; --warning:#a15c00; --error:#b3261e; }
* { box-sizing: border-box; }
body { margin:0; font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;
       color:var(--fg); background:var(--bg); }
nav { position:fixed; top:0; left:0; bottom:0; width:220px; overflow-y:auto; overflow-x:hidden;
      padding:20px 16px;
      background:var(--side); border-right:1px solid var(--line); }
nav h2 { font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--muted); }
nav a { display:block; padding:3px 0; color:var(--fg); text-decoration:none;
        white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
nav a:hover { text-decoration:underline; }
nav .sub { padding-left:12px; font-size:12px; color:var(--muted); }
main { margin-left:220px; padding:24px 40px 60px; max-width:1300px; }
h1 { margin:0 0 4px; font-size:24px; }
.subtitle { color:var(--muted); margin:0 0 20px; }
h2 { margin-top:36px; padding-bottom:4px; border-bottom:1px solid var(--line); font-size:19px; }
h3 { margin:24px 0 6px; font-size:15px; }
table { border-collapse:collapse; margin:8px 0 12px; font-size:13px; }
th, td { border-bottom:1px solid var(--line); padding:4px 10px; vertical-align:top; }
th { text-align:left; background:var(--side); position:sticky; top:0; }
td.r, th.r { text-align:right; font-variant-numeric:tabular-nums; }
.wrap { overflow-x:auto; }
ul.lines { margin:4px 0; padding-left:18px; }
ul.lines li { font-family:ui-monospace,SFMono-Regular,Menlo,monospace; font-size:12.5px; }
figure { margin:10px 0 18px; }
figure img { max-width:100%; border:1px solid var(--line); }
figcaption { color:var(--muted); font-size:12px; }
.badge { display:inline-block; min-width:62px; padding:0 6px; border-radius:3px; color:#fff;
         font-size:11px; text-align:center; text-transform:uppercase; }
.b-info { background:var(--info); } .b-warning { background:var(--warning); }
.b-error { background:var(--error); }
.counts span { margin-right:14px; }
.issue { padding:3px 0; border-bottom:1px solid var(--line); }
.issue code { font-size:12px; }
@media print { nav { display:none; } main { margin-left:0; } }
</style>
</head>
<body>
<nav>
  <h2>Contents</h2>
  {% for s in v.sections %}
  <a href="#{{ s.anchor }}">{{ s.title }}</a>
  {% for b in s.blocks %}<a class="sub" href="#{{ b.anchor }}" title="{{ b.title }}">{{ b.title }}</a>{% endfor %}
  {% endfor %}
</nav>
<main>
<h1>{{ v.title }}</h1>
<p class="subtitle">{{ v.subtitle }}. {{ v.generated }}.</p>
<p class="counts">{% for k, n in v.issue_counts.items() %}
  <span><span class="badge b-{{ k }}">{{ k }}</span> {{ n }}</span>{% endfor %}</p>
{% macro table(t) %}
<div class="wrap"><table>
<thead><tr>{% for h in t.headers %}<th class="{{ t.align[loop.index0] if t.align else 'l' }}">{{ h }}</th>{% endfor %}</tr></thead>
<tbody>{% for row in t.rows %}<tr>{% for c in row %}<td class="{{ t.align[loop.index0] if t.align else 'l' }}">{{ c }}</td>{% endfor %}</tr>{% endfor %}</tbody>
</table></div>
{% endmacro %}
{% for s in v.sections %}
<section id="{{ s.anchor }}">
<h2>{{ s.title }}</h2>
{% if s.anchor == 'limitations' %}<ul>{% for x in s.intro %}<li>{{ x }}</li>{% endfor %}</ul>
{% else %}{% for x in s.intro %}<p>{{ x }}</p>{% endfor %}{% endif %}
{% if s.anchor == 'issues' %}
  {% if not v.issues %}<p>No issues found.</p>{% endif %}
  {% for i in v.issues %}<div class="issue"><span class="badge b-{{ i.severity.value }}">{{ i.severity.value }}</span>
  <code>{{ i.code }}</code>{% if i.topic %} <code>{{ i.topic }}</code>{% endif %}: {{ i.message }}</div>{% endfor %}
{% endif %}
{% if s.table %}{{ table(s.table) }}{% endif %}
{% for b in s.blocks %}
<h3 id="{{ b.anchor }}">{{ b.title }}</h3>
{% if b.lines %}<ul class="lines">{% for x in b.lines %}<li>{{ x }}</li>{% endfor %}</ul>{% endif %}
{% if b.table %}{{ table(b.table) }}{% endif %}
{% for f in b.figures %}<figure><img alt="{{ f.caption }}" src="{{ images[f.path] }}">
<figcaption>{{ f.caption }}</figcaption></figure>{% endfor %}
{% endfor %}
</section>
{% endfor %}
</main>
</body>
</html>
"""


def render_html(v: ReportView, base_dir: Path) -> str:
    """HTML with every figure embedded, so the single file can be shared on its own."""
    try:
        import jinja2
    except ImportError as exc:
        raise InvalidInputError("The HTML report needs jinja2.",
                                hint='Install the report extra: pip install "bagintel[report]" '
                                     '(or "bagintel[all]"), or use --format markdown/json.') from exc
    images = {}
    for s in v.sections:
        for b in s.blocks:
            for f in b.figures:
                data = (base_dir / f.path).read_bytes()
                images[f.path] = "data:image/png;base64," + base64.b64encode(data).decode()
    env = jinja2.Environment(autoescape=True, trim_blocks=True, lstrip_blocks=True,
                             undefined=jinja2.StrictUndefined)
    return env.from_string(TEMPLATE).render(v=v, images=images)
