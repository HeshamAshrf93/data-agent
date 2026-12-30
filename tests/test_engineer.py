"""v2 pipeline: limits, approval rule, original untouched, masking, dev eval gate. No DB or LLM needed."""
import copy
import io
import json
import zipfile

import pytest

from engineer import load as L
from engineer import values as V
from engineer.__main__ import main
from engineer.checks import check
from engineer.evals.run import score
from engineer.fixes import apply
from engineer.load import LoadError, load_bytes

MESSY = b"id,city,price,phone,note\n1,Cairo,\"1,200\",01012345678,=1+1\n2,cairo,300,01198765432,ok\n2,cairo,300,01198765432,ok\n3,,EGP 50,01234567890,\n"


def table():
    return load_bytes(MESSY, "m.csv")


def test_dev_eval_passes_the_gate():
    s = score("dev")
    assert s["recall"] >= 0.9 and s["false_rate"] <= 0.1 and s["clean"][0] == s["clean"][1], s["details"]


def test_original_is_never_modified_and_every_change_is_logged():
    t = table()
    before = copy.deepcopy(t)
    issues = check(t)
    clean, log = apply(t, issues, {i.id for i in issues if i.fix})
    assert t == before and clean.rows != t.rows
    assert sum(s["rows_removed"] for s in log) == len(t.rows) - len(clean.rows) == 1
    assert {s["check"] for s in log} == {i.check for i in issues if i.fix}


def test_nothing_runs_without_approval():
    t = table()
    clean, log = apply(t, check(t), set())
    assert clean.rows == t.rows and log == []


def test_only_the_approved_fix_runs():
    t = table()
    issues = check(t)
    price = next(i for i in issues if i.key == "number_as_text:price")
    clean, _ = apply(t, issues, {price.id})
    assert clean.col("price") == ["1200", "300", "300", "50"] and clean.col("city") == t.col("city")


def test_risky_or_unknown_choices_are_refused():
    t = table()
    issues = check(t)
    missing = next(i for i in issues if i.check == "missing")
    with pytest.raises(ValueError, match="person has to decide"):
        apply(t, issues, {missing.id})
    with pytest.raises(ValueError, match="unknown"):
        apply(t, issues, {999})


def test_personal_values_are_masked_in_every_example():
    shown = " ".join(i.example for i in check(table()))
    assert "01012345678" not in shown and "****678" in shown


@pytest.mark.parametrize("name,raw", [
    ("a.exe", b"x"), ("a.csv", b"only,a,header\n"), ("a.csv", b""), ("a.xlsx", b"not a zip"), ("a.csv", b"a,b\n\x00,1\n"),
    ("a.csv", ",".join(f"c{i}" for i in range(101)).encode() + b"\n" + b",".join([b"1"] * 101)),
])
def test_unreadable_files_get_a_clear_error(name, raw):
    with pytest.raises(LoadError):
        load_bytes(raw, name)


def test_size_and_row_limits(monkeypatch):
    with pytest.raises(LoadError, match="too large"):
        load_bytes(b"a,b\n" + b"1" * L.MAX_BYTES, "a.csv")
    monkeypatch.setattr(L, "MAX_ROWS", 5)
    with pytest.raises(LoadError, match="Too many rows"):
        load_bytes(b"a,b\n" + b"1,2\n" * 6, "a.csv")


def test_zip_bomb_is_refused_before_parsing(monkeypatch):
    monkeypatch.setattr(L, "MAX_UNZIPPED", 1000)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/worksheets/sheet1.xml", "0" * 5000)
    with pytest.raises(LoadError, match="unpacked"):
        load_bytes(buf.getvalue(), "a.xlsx")


@pytest.mark.parametrize("text,value", [("١٬٢٥٠٫٥", 1250.5), ("(500)", -500), ("$5.00", 5), ("12 جنيه", 12), ("-3", -3),
                                        ("1.2.3", None), ("12,34", None), ("5%", None), ("A12", None)])
def test_numbers(text, value):
    assert V.to_number(text) == value


def test_long_numbers_keep_every_digit():
    assert V.num_text("EGP 12345678901234567.10") == "12345678901234567.1"


@pytest.mark.parametrize("cell,bad", [("=1+1", True), ("@x", True), ("+cmd|x", True), ("-cmd", True), ("-3.5", False),
                                      ("+20 100 123 4567", False), ("a=b", False)])
def test_formula_detection(cell, bad):
    assert V.is_formula(cell) is bad


def test_date_order_is_never_guessed():
    t = load_bytes(b"k,d\nA1,03/04/2026\nA2,2026-05-01\n", "d.csv")
    issues = {i.check: i for i in check(t)}
    assert "ambiguous_dates" in issues and issues["mixed_dates"].fix is None


def test_cli_writes_clean_file_and_log(tmp_path, capsys):
    src = tmp_path / "m.csv"
    src.write_bytes(MESSY)
    assert main(["clean", str(src), "--approve", "all", "--out", str(tmp_path / "o")]) == 0
    log = json.loads((tmp_path / "o/m_changes.json").read_text(encoding="utf-8"))
    assert src.read_bytes() == MESSY and log["rows_before"] == 4 and log["rows_after"] == 3
    assert "01012345678" not in json.dumps(log) + capsys.readouterr().out
    assert "'=1+1" in (tmp_path / "o/m_clean.csv").read_text(encoding="utf-8-sig")
    assert main(["clean", str(src), "--approve", "99", "--out", str(tmp_path / "x")]) == 2 and not (tmp_path / "x").exists()


# ── gaps found on real files, 2026-12-30 ─────────────────────────────────────────────────────
def issues_of(text):
    t = load_bytes(text.encode(), "r.csv")
    return t, {i.key: i for i in check(t)}


AGES = "id,Age\n1,30\n2,-1\n3,41\n4,200\n5,30\n6,25\n"


def test_a_decision_is_never_part_of_all():
    t, found = issues_of(AGES)
    i = found["impossible_value:Age"]
    assert i.fix is None and i.choice
    clean, log = apply(t, list(found.values()), {i.id})
    assert clean.col("Age") == ["30", "", "41", "", "30", "25"] and log[0]["cells_changed"] == 2


def test_cli_all_leaves_decisions_and_all_plus_number_applies_them(tmp_path, capsys):
    f = tmp_path / "a.csv"
    f.write_text(AGES, encoding="utf-8")
    assert main(["clean", str(f), "--approve", "all", "--out", str(tmp_path)]) == 0
    assert "-1" in (tmp_path / "a_clean.csv").read_text(encoding="utf-8-sig")
    n = next(line.split(".")[0].strip() for line in capsys.readouterr().out.splitlines() if "impossible_value" in line)
    assert main(["clean", str(f), "--approve", f"all,{n}", "--out", str(tmp_path)]) == 0
    assert "-1" not in (tmp_path / "a_clean.csv").read_text(encoding="utf-8-sig")


def _book(**sheets):
    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for r in rows:
            ws.append(r)
    return wb


def _bytes(wb):
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_sheet_with_the_data_is_read_and_the_rest_are_named():
    raw = _bytes(_book(Cover=[["My model"], ["v1"]], Data=[["a", "b"], [1, 2], [3, 4]], Tiny=[["x", "y"], [1, 2]]))
    t = load_bytes(raw, "b.xlsx")
    assert t.sheet == "Data" and "Cover" in t.notes[0] and "Tiny" in t.notes[0]
    assert load_bytes(raw, "b.xlsx", "Tiny").columns == ["x", "y"]
    with pytest.raises(LoadError, match="no sheet"):
        load_bytes(raw, "b.xlsx", "Nope")


def test_hidden_sheet_is_not_chosen():
    wb = _book(Data=[["a", "b"], [1, 2], [3, 4]], Old=[["a", "b"]] + [[i, i] for i in range(50)])
    wb["Old"].sheet_state = "hidden"
    assert load_bytes(_bytes(wb), "b.xlsx").sheet == "Data"


def test_loaded_table_warns_about_impossible_values_left_in():
    from engineer.loader import plan

    t, _ = issues_of(AGES)
    age = plan(t)[1][1]
    assert age.type == "bigint" and "2 of 6" in age.warn["en"]


@pytest.mark.parametrize("phone, fake", [("0123456789", True), ("0987654321", True), ("01111111111", True), ("00000000", True),
                                         ("01012345678", False), ("01000000001", False), ("0227654318", False)])
def test_fake_phones(phone, fake):
    from engineer.checks import fake_phone

    assert fake_phone(phone) is fake


@pytest.mark.parametrize("text, col, want", [
    ("id,d\n1,2026-01-02\n2,32/13/2020\n3,2026-02-03\n4,2026-03-04\n5,2026-04-05\n", "d", ["2026-01-02", "", "2026-02-03", "2026-03-04", "2026-04-05"]),
    ("id,n\n1,5\n2,abc\n3,6\n4,7\n5,8\n", "n", ["5", "", "6", "7", "8"])])
def test_invalid_values_can_be_emptied_only_by_decision(text, col, want):
    from engineer.loader import plan

    t, found = issues_of(text)
    i = found[f"invalid_value:{col}"]
    assert i.fix is None
    clean, _ = apply(t, list(found.values()), {i.id})
    assert clean.col(col) == want and plan(clean)[1][1].type in ("date", "bigint")
