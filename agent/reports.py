"""Turn an agent answer into a shareable report: PDF or Word (.docx), with an auto chart.

A report = title, question, answer, (policy sources), the SQL, a chart and the result table.
Arabic is supported: RTL paragraphs in Word; shaped + bidi text with an Arabic-capable font in PDF and charts.
Every text and cell goes through the PII redactor again.
"""
from __future__ import annotations

import io
import re
from datetime import datetime, timezone
from pathlib import Path

from .guards import redact, redact_value

MAX_TABLE_ROWS = 50
_AR = re.compile(r"[\u0600-\u06FF]")
_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]
MIMES = {"pdf": "application/pdf",
         "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}


def _font_path() -> str | None:
    return next((p for p in _FONT_CANDIDATES if Path(p).exists()), None)


def _shape(text: str) -> str:
    """Arabic letters joined + right-to-left order, for renderers without bidi (reportlab, matplotlib)."""
    text = str(text)
    if not _AR.search(text):
        return text
    try:
        import arabic_reshaper
        from bidi.algorithm import get_display
        return get_display(arabic_reshaper.reshape(text))
    except ImportError:
        return text


def _mpl_text(text: str) -> str:
    """matplotlib >= 3.11 shapes Arabic itself (shaping it twice reverses it); older versions need _shape."""
    import matplotlib
    major, minor = (int(x) for x in matplotlib.__version__.split(".")[:2])
    return str(text) if (major, minor) >= (3, 11) else _shape(text)


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def chart_spec(result: dict) -> dict | None:
    """Pick a simple chart: 1 label column + 1 numeric column, 2..30 rows. Dates → line, else bar."""
    cols, rows = result.get("columns", []), result.get("rows", [])
    if not (2 <= len(rows) <= 30) or len(cols) < 2:
        return None
    num = [i for i in range(len(cols)) if all(_is_num(r[i]) or r[i] is None for r in rows)]
    lab = [i for i in range(len(cols)) if i not in num]
    if not num:
        return None
    x = lab[0] if lab else 0
    y = next(i for i in num if i != x) if any(i != x for i in num) else None
    if y is None:
        return None
    first = str(rows[0][x])
    kind = "line" if re.match(r"^\d{4}-\d{2}", first) else "bar"
    return {"kind": kind, "x": cols[x], "y": cols[y],
            "labels": [str(r[x]) for r in rows], "values": [float(r[y] or 0) for r in rows]}


def chart_png(result: dict) -> bytes | None:
    spec = chart_spec(result)
    if not spec:
        return None
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    fp = _font_path()
    prop = font_manager.FontProperties(fname=fp) if fp else None
    fig, ax = plt.subplots(figsize=(7, 3.2), dpi=150)
    labels = [_mpl_text(l) for l in spec["labels"]]
    if spec["kind"] == "line":
        ax.plot(labels, spec["values"], color="#1F4E79", linewidth=2, marker="o", markersize=3)
    else:
        ax.bar(labels, spec["values"], color="#1F4E79")
    ax.set_xlabel(_mpl_text(spec["x"]), fontproperties=prop)
    ax.set_ylabel(_mpl_text(spec["y"]), fontproperties=prop)
    ax.spines[["top", "right"]].set_visible(False)
    ax.grid(axis="y", alpha=0.25)
    for t in ax.get_xticklabels():
        if prop:
            t.set_fontproperties(prop)
        t.set_rotation(35 if len(labels) > 6 else 0)
        t.set_ha("right" if len(labels) > 6 else "center")
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _clean(r: dict) -> dict:
    res = r.get("result") or {}
    return {
        "question": redact(r.get("question", "")),
        "answer": redact(r.get("answer", "")),
        "sql": r.get("sql") or "",
        "sources": r.get("sources") or [],
        "columns": [str(c) for c in res.get("columns", [])],
        "rows": [[redact_value(v) for v in row] for row in res.get("rows", [])],
        "row_count": res.get("row_count", 0),
        "truncated": bool(res.get("truncated")),
        "result": res,
    }


def _footer(domain_name: str, trace_id: str | None) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"{domain_name} · generated {ts}" + (f" · trace {trace_id[:8]}" if trace_id else "") + \
        " · synthetic data · read-only query"


def to_docx(r: dict, title: str = "Data Agent report", domain_name: str = "") -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt

    c = _clean(r)
    doc = Document()
    doc.styles["Normal"].font.name = "Arial"
    doc.styles["Normal"].font.size = Pt(11)

    def para(text: str, style: str | None = None):
        p = doc.add_paragraph(text, style=style)
        if _AR.search(text):
            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            pPr = p._p.get_or_add_pPr()
            pPr.append(pPr.makeelement(qn("w:bidi"), {}))
            for run in p.runs:
                run._r.get_or_add_rPr().append(run._r.makeelement(qn("w:rtl"), {}))
        return p

    doc.add_heading(title, level=1)
    doc.add_heading("Question", level=2)
    para(c["question"])
    doc.add_heading("Answer", level=2)
    for line in c["answer"].split("\n"):
        if line.strip():
            para(line)
    if c["sources"]:
        para("Sources: " + "; ".join(c["sources"]))
    png = chart_png(c["result"]) if c["rows"] else None
    if png:
        doc.add_heading("Chart", level=2)
        doc.add_picture(io.BytesIO(png), width=Inches(6.2))
    if c["rows"]:
        doc.add_heading(f"Data ({c['row_count']} rows{', truncated' if c['truncated'] else ''})", level=2)
        shown = c["rows"][:MAX_TABLE_ROWS]
        t = doc.add_table(rows=1 + len(shown), cols=len(c["columns"]))
        t.style = "Light Grid Accent 1"
        for j, name in enumerate(c["columns"]):
            t.cell(0, j).text = name
        for i, row in enumerate(shown, 1):
            for j, v in enumerate(row):
                t.cell(i, j).text = "" if v is None else str(v)
        if len(c["rows"]) > MAX_TABLE_ROWS:
            para(f"… first {MAX_TABLE_ROWS} rows shown — download Excel/CSV for the full result.")
    if c["sql"]:
        doc.add_heading("SQL", level=2)
        p = doc.add_paragraph()
        run = p.add_run(c["sql"])
        run.font.name = "Consolas"
        run.font.size = Pt(9)
    f = doc.add_paragraph(_footer(domain_name, r.get("trace_id")))
    f.runs[0].font.size = Pt(8)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def to_pdf(r: dict, title: str = "Data Agent report", domain_name: str = "") -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Image, Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle
    from xml.sax.saxutils import escape

    c = _clean(r)
    font = "Helvetica"
    fp = _font_path()
    if fp:
        try:
            pdfmetrics.registerFont(TTFont("AgentSans", fp))
            font = "AgentSans"
        except Exception:
            pass
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["Normal"], fontName=font, fontSize=10.5, leading=15)
    body_rtl = ParagraphStyle("br", parent=body, alignment=TA_RIGHT)
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName=font, textColor=colors.HexColor("#1F4E79"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName=font, fontSize=12.5, alignment=TA_LEFT)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, textColor=colors.grey)

    def P(text: str, style=None):
        rtl = bool(_AR.search(text))
        return Paragraph(escape(_shape(text)), style or (body_rtl if rtl else body))

    story = [P(title, h1), P("Question", h2), P(c["question"]), P("Answer", h2)]
    story += [P(line) for line in c["answer"].split("\n") if line.strip()]
    if c["sources"]:
        story.append(P("Sources: " + "; ".join(c["sources"])))
    png = chart_png(c["result"]) if c["rows"] else None
    if png:
        story += [P("Chart", h2), Image(io.BytesIO(png), width=16.5 * cm, height=7.5 * cm)]
    if c["rows"]:
        story.append(P(f"Data ({c['row_count']} rows{', truncated' if c['truncated'] else ''})", h2))
        shown = c["rows"][:MAX_TABLE_ROWS]
        data = [[_shape(x) for x in c["columns"]]] + [["" if v is None else _shape(v) for v in row] for row in shown]
        t = Table(data, repeatRows=1)
        t.setStyle(TableStyle([
            ("FONTNAME", (0, 0), (-1, -1), font), ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E79")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F2F6FA")]),
            ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#C9D3DD")),
        ]))
        story.append(t)
        if len(c["rows"]) > MAX_TABLE_ROWS:
            story.append(P(f"First {MAX_TABLE_ROWS} rows shown — download Excel/CSV for the full result.", small))
    if c["sql"]:
        story += [P("SQL", h2), Preformatted(c["sql"], ParagraphStyle("code", fontName="Courier", fontSize=8, leading=10))]
    story += [Spacer(1, 12), P(_footer(domain_name, r.get("trace_id")), small)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=1.8 * cm, rightMargin=1.8 * cm, topMargin=1.6 * cm,
                      bottomMargin=1.6 * cm, title=title).build(story)
    return buf.getvalue()


def build(r: dict, fmt: str, title: str = "Data Agent report", domain_name: str = "") -> tuple[bytes, str, str]:
    """→ (data, mime, filename)."""
    from .exports import safe_filename
    fmt = fmt.lower()
    if fmt not in MIMES:
        raise ValueError(f"unsupported report format {fmt!r}; choose pdf or docx")
    data = (to_pdf if fmt == "pdf" else to_docx)(r, title=title, domain_name=domain_name)
    return data, MIMES[fmt], safe_filename("report", fmt)
