"""v1: exports (CSV/Excel/JSON), reports (PDF/Word), dashboard config."""
import io
import json
import os

import pytest
import yaml

from agent import exports, reports
from agent.config import load_domain
from agent.validator import validate

RESULT = {"columns": ["branch", "dormant"], "rows": [["دبي المركز", 12], ["Kuwait City", 9], ["Doha", 7]],
          "row_count": 3, "truncated": False}
EVIL = {"columns": ["description"], "rows": [["=HYPERLINK(\"http://x\")"], ["+cmd"], ["-1+2"], ["@SUM(A1)"],
                                             ["pay AE070331234567890123456 now"], ["call 4111 1111 1111 1111"]],
        "row_count": 6, "truncated": False}
ANSWER = {"question": "كام حساب dormant في كل فرع؟", "answer": "عندنا 28 حساب dormant، أكتر فرع دبي المركز.",
          "sql": "SELECT ...", "result": RESULT, "sources": [], "trace_id": "abcdef1234"}


@pytest.mark.parametrize("fmt", ["csv", "xlsx", "json"])
def test_export_formats(fmt):
    data, mime, name = exports.export(RESULT, fmt, {"name": "dormant by branch"})
    assert data and mime == exports.FORMATS[fmt] and name.endswith("." + fmt)
    assert name.startswith("dormant_by_branch_")


def test_export_unknown_format():
    with pytest.raises(ValueError):
        exports.export(RESULT, "exe")


def test_filename_has_no_user_text_path():
    assert "/" not in exports.safe_filename("../../etc/passwd", "csv")
    assert exports.safe_filename("", "csv").startswith("result_")


def test_csv_formula_injection_and_pii():
    text = exports.to_csv(EVIL).decode("utf-8-sig")
    for bad in ['\n=HYPERLINK', '\n+cmd', '\n-1+2', '\n@SUM']:
        assert bad not in text
    assert "'=HYPERLINK" in text
    assert "AE070331234567890123456" not in text and "4111 1111 1111 1111" not in text


def test_xlsx_formula_injection_and_pii():
    from openpyxl import load_workbook
    ws = load_workbook(io.BytesIO(exports.to_xlsx(EVIL))).active
    vals = [ws.cell(r, 1).value for r in range(2, ws.max_row + 1)]
    assert all(not str(v).startswith(("=", "+", "-", "@")) for v in vals)
    assert not any("4111" in str(v) or "AE0703" in str(v) for v in vals)


def test_json_shape():
    p = json.loads(exports.to_json(RESULT, {"q": "x"}))
    assert p["rows"][0] == {"branch": "دبي المركز", "dormant": 12} and p["truncated"] is False


def test_chart_spec():
    s = reports.chart_spec(RESULT)
    assert s["kind"] == "bar" and s["x"] == "branch" and s["values"] == [12.0, 9.0, 7.0]
    line = reports.chart_spec({"columns": ["month", "v"], "rows": [["2026-01", 1], ["2026-02", 2]]})
    assert line["kind"] == "line"
    assert reports.chart_spec({"columns": ["n"], "rows": [[1]]}) is None


@pytest.mark.parametrize("fmt,magic", [("pdf", b"%PDF"), ("docx", b"PK")])
def test_reports_build(fmt, magic):
    data, mime, name = reports.build(ANSWER, fmt, domain_name="Test bank")
    assert data.startswith(magic) and name.endswith("." + fmt) and len(data) > 2000


def test_report_redacts_pii():
    from docx import Document
    leaky = dict(ANSWER, answer="IBAN AE070331234567890123456", result=EVIL)
    doc = Document(io.BytesIO(reports.to_docx(leaky)))
    text = "\n".join(p.text for p in doc.paragraphs) + "".join(c.text for t in doc.tables for r in t.rows for c in r.cells)
    assert "AE070331234567890123456" not in text and "4111 1111" not in text


def test_policy_report_without_data():
    data = reports.to_pdf({"question": "q", "answer": "a", "sources": ["POL-KYC-03 §2.1"], "result": None})
    assert data.startswith(b"%PDF")


def test_dashboard_sql_passes_validator():
    """Human-written dashboard SQL must obey the same rules as LLM SQL."""
    d = load_domain("bank")
    cfg = yaml.safe_load((d.dir / "domain.yaml").read_text(encoding="utf-8"))["dashboard"]
    allowed = set(d.tables)
    for item in cfg["kpis"] + cfg["charts"]:
        v = validate(item["sql"].replace("{as_of}", d.as_of_date), allowed_tables=allowed,
                     schema=d.readable_schema, sensitive=set(d.sensitive_columns), max_rows=d.max_rows)
        assert v.ok, (item["id"], v.errors)


@pytest.mark.skipif(not os.getenv("AGENT_DSN"), reason="set AGENT_DSN to run DB tests")
def test_dashboard_build_live():
    from agent import dashboard
    d = load_domain("bank")
    title, tiles, charts = dashboard.build(d, set(d.tables))
    assert all(not t.error for t in tiles) and all(not c.error for c in charts)
    assert next(t for t in tiles if t.id == "customers").value == 500


def test_template_domain_loads():
    d = load_domain("_template")
    assert d.readable_schema == "agent" and "email" in d.sensitive_columns and d.tables


def test_skill_file_has_frontmatter_and_safety_rules():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "skill/data-agent/SKILL.md").read_text(encoding="utf-8")
    assert text.startswith("---\nname: data-agent\ndescription:")
    assert "Never ask for, store or use an admin" in text and "Never run SQL against the database yourself" in text


def test_cli_save_writes_files(tmp_path):
    from types import SimpleNamespace
    from agent.__main__ import save
    r = dict(ANSWER, route="sql")
    save(r, SimpleNamespace(export="xlsx", report="pdf", out=str(tmp_path)), "Test")
    names = sorted(p.suffix for p in tmp_path.iterdir())
    assert names == [".pdf", ".xlsx"]
