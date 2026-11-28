"""Synthetic benchmark for BidScan.

Break a clean estimate with one typical defect at a time and check whether the
deterministic engine finds that defect (and does not invent others).
"""
from copy import deepcopy
from pathlib import Path
import io

import openpyxl

from engine import analyze
from parser import UnsupportedFileFormat, extract_object_info, parse_estimate, to_num

PARAMS = {"floor_area": 50, "ceiling_height": 2.7, "rooms": 2,
          "bathrooms": 1, "perimeter": 28, "wall_area": None}


def csv_est(text, filename):
    """Parse a CSV the same way as the web app, without AI."""
    est, _ = parse_estimate(text.encode("utf-8"), filename, use_ai=False)
    return est


def xlsx_formula_est():
    """An XLSX whose Amount cells are formulas with no cached result."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["No", "Work", "Unit", "Qty", "Price", "Amount"])
    sheet.append([1, "Wall putty", "m2", 48, 380, "=D2*E2"])
    sheet.append([2, "Wall painting", "m2", 48, 320, "=ROUND(D3*E3,2)"])
    sheet.append(["Total", "", "", "", "", "=SUM(F2:F3)"])
    stream = io.BytesIO()
    book.save(stream)
    est, _ = parse_estimate(stream.getvalue(), "formula.xlsx", use_ai=False)
    return est


def usd_estimate(changed=False):
    """A dollar estimate: the symbol and suffix must survive into the report."""
    first_amount = 19240 if changed else 18240
    est = csv_est(
        "No;Work item;Unit;Qty;Price USD;Amount USD\n"
        f"1;Wall putty;m2;48;$380;${first_amount}\n"
        "2;Wall painting;m2;48;$320;$15360\n"
        "Total;;;;;$33600\n", "usd.csv")
    return est


def unrelated_pair():
    """Two valid tables with no shared work meaning."""
    a = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;380;18240\n"
        "2;Wall painting;m2;48;320;15360\n"
        "Total;;;;;33600\n", "unrelated_a.csv")
    b = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Roof shingles;pcs;10;5000;50000\n"
        "2;Roof insulation;pcs;10;3000;30000\n"
        "Total;;;;;80000\n", "unrelated_b.csv")
    return a, b


def base_estimate():
    items = [
        {"line": 1, "name": "Wall putty", "tag": "finishing.putty.walls",
         "qty": 48, "unit": "m2", "unit_price": 380, "amount": 18240,
         "raw": "Wall putty;m2;48;380;18240"},
        {"line": 2, "name": "Wall painting", "tag": "finishing.paint.walls",
         "qty": 48, "unit": "m2", "unit_price": 320, "amount": 15360,
         "raw": "Wall painting;m2;48;320;15360"},
        {"line": 3, "name": "Floor tiling", "tag": "floor.tile",
         "qty": 52, "unit": "m2", "unit_price": 950, "amount": 49400,
         "raw": "Floor tiling;m2;52;950;49400"},
        {"line": 4, "name": "Gypsum putty 25 kg", "tag": "material.putty",
         "qty": 130, "unit": "kg", "unit_price": 28, "amount": 3640,
         "raw": "Gypsum putty 25 kg;kg;130;28;3640"},
    ]
    return {"items": items, "declared_total": sum(i["amount"] for i in items),
            "source": "benchmark", "raw_rows": []}


def _retotal(est):
    est["declared_total"] = sum(i["amount"] for i in est["items"] if i.get("amount"))
    return est


def _alternative_layout():
    """Same works, different names, units and column order."""
    items = [
        {"line": 1, "name": "Wall plastering, two coats", "tag": "finishing.putty.walls",
         "qty": 48, "unit": "sqm", "unit_price": 380, "amount": 18240,
         "raw": "Wall plastering | sqm | 48 | 380 | 18240"},
        {"line": 2, "name": "Painting walls", "tag": "finishing.paint.walls",
         "qty": 48, "unit": "m²", "unit_price": 320, "amount": 15360,
         "raw": "Painting walls | m² | 48 | 320 | 15360"},
        {"line": 3, "name": "Tiling floor", "tag": "floor.tile",
         "qty": 52, "unit": "m²", "unit_price": 950, "amount": 49400,
         "raw": "Tiling floor | m² | 52 | 950 | 49400"},
        {"line": 4, "name": "Putty 25 kg", "tag": "material.putty",
         "qty": 130, "unit": "kg", "unit_price": 28, "amount": 3640,
         "raw": "Putty 25 kg | kg | 130 | 28 | 3640"},
    ]
    return {"items": items, "declared_total": sum(i["amount"] for i in items),
            "source": "benchmark", "raw_rows": []}


def cases():
    clean = base_estimate()
    yield "clean", deepcopy(clean), None, []

    e = deepcopy(clean)
    e["items"][0]["amount"] += 1500
    yield "arithmetic", _retotal(e), None, ["arithmetic"]

    e = deepcopy(clean)
    e["declared_total"] += 3000
    yield "total", e, None, ["total"]

    e = deepcopy(clean)
    q = 190  # above 3.5 x 50 m2 = 175 m2
    e["items"][0]["qty"] = q
    e["items"][0]["amount"] = q * e["items"][0]["unit_price"]
    yield "geometry", _retotal(e), None, ["geometry"]

    e = deepcopy(clean)
    e["items"].append({"line": 5, "name": "Wall priming", "tag": "prep.priming",
                       "qty": 48, "unit": "m2", "unit_price": 85, "amount": 4080,
                       "raw": "Wall priming;m2;48;85;4080"})
    yield "duplicate", _retotal(e), None, ["duplicate"]

    e = deepcopy(clean)
    q = 500  # about three times the broad material guideline
    e["items"][3]["qty"] = q
    e["items"][3]["amount"] = q * e["items"][3]["unit_price"]
    yield "consumption", _retotal(e), None, ["consumption"]

    e = deepcopy(clean)
    e["items"][0]["coefficient"] = 1.15
    yield "coefficient", _retotal(e), None, ["coefficient"]

    e = deepcopy(clean)
    e["items"][0]["unit_price"] = None
    yield "missing_price", e, None, ["missing_price"]

    yield "different_layout", deepcopy(clean), _alternative_layout(), []

    # Parser-level regressions: the same facts in completely different tables.
    shifted = csv_est(
        "No;Work item;Unit;;Quantity;Price;Amount\n"
        "1;Wall putty;m2;48;380;18240\n"
        "2;Wall painting;m2;48;320;15360\n"
        "3;Floor tiling;m2;52;950;49400\n"
        "Total;;;;;83000\n", "shifted.csv")
    yield "extra_blank_header_column", shifted, None, []

    standard = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;380;18240\n"
        "2;Wall painting;m2;48;320;15360\n"
        "3;Floor tiling;m2;52;950;49400\n"
        "Total;;;;;83000\n", "standard.csv")
    separated = csv_est(
        "Description;;Qty;;Unit;;Rate;;Amount\n"
        "Wall putty;;48;;sqm;;380;;18240\n"
        "Painting walls;;48;;m²;;320;;15360\n"
        "Tiling floor;;52;;sqm;;950;;49400\n"
        "Total;;;;;;;;83000\n", "separated.csv")
    yield "two_different_tables", standard, separated, []

    russian = csv_est(
        "No;Наименование;Ед.;Кол.;Цена;Сумма\n"
        "1;Шпаклевка стен;м2;48;380;18240\n"
        "2;Покраска стен;м2;48;320;15360\n"
        "3;Укладка плитки пола;м2;52;950;49400\n"
        "Итого;;;;;83000\n", "russian.csv")
    yield "translated_layout", standard, russian, []
    yield "usd_arithmetic", usd_estimate(True), None, ["arithmetic", "total"]

    unrelated_a, unrelated_b = unrelated_pair()
    yield "unrelated_estimates", unrelated_a, unrelated_b, []

    missing_a = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;380;18240\n"
        "2;Wall priming;m2;48;85;4080\n"
        "Total;;;;;22320\n", "missing_a.csv")
    blank_price = csv_est(
        "Description;;Qty;;Unit;;Rate;;Amount\n"
        "Wall putty;;48;;sqm;;380;;18240\n"
        "Wall priming;;48;;sqm;;;;4080\n"
        "Total;;;;;;;;22320\n", "blank_price.csv")
    yield "missing_price_in_table", missing_a, blank_price, ["duplicate", "missing_price"]


def run():
    rows = []
    tp = fp = fn = 0
    passed_cases = 0
    issue_count = None
    for name, est, other, expected in cases():
        report = analyze(est, PARAMS, other)
        if name == "missing_price_in_table":
            issue_count = len(report["table_issues"])
        got = sorted({f["code"] for f in report["flags"]})
        good = set(got) == set(expected)
        passed_cases += good
        hit = set(got) & set(expected)
        tp += len(hit)
        fp += len(set(got) - set(expected))
        fn += len(set(expected) - hit)
        rows.append((name, ", ".join(expected) or "—", ", ".join(got) or "—",
                     "OK" if good else "FAIL"))

    info = extract_object_info([
        {"line": 1, "cells": ["S = 50 m2"]},
        {"line": 2, "cells": ["Floor area"]},
        {"line": 3, "cells": ["65 m2"]},
    ])

    broken = base_estimate()
    broken["items"][0]["amount"] += 1500
    broken["declared_total"] = sum(i["amount"] for i in broken["items"])
    arithmetic_flags = [f for f in analyze(broken, PARAMS)["flags"]
                        if f["code"] == "arithmetic"]
    math_ok = bool(arithmetic_flags) and all(
        " x " in f["math"] and " - " in f["math"] and
        f["math"] in f["calc"] and f["math"] in f["question"] and
        f["math"] in f["message"] for f in arithmetic_flags)

    full_est = csv_est(
        "Object;Floor area;50 m2\n"
        "No;Work item;Unit;;Qty;Price;Amount\n"
        "1;Wall putty;m2;;48;380;18240\n"
        "2;Wall painting;m2;;48;320;15360\n"
        "Total;;;;;34600\n", "full.csv")
    full_report = analyze(full_est, PARAMS)
    full_rows = full_report["estimates"]["A"]["rows"]
    separator_notes = [n for n in full_est.get("layout_notes", [])
                       if any(w in n.lower() for w in ("separator", "blank column", "unnamed"))]
    full_rows_ok = (
        len(full_rows) == len(full_est["raw_rows"]) >= 5 and
        str(full_rows[0]["line"]) == "1" and
        any("Total" in " ".join(r["cells"]) for r in full_rows) and
        not separator_notes and
        "missing_mapping" not in [f["code"] for f in full_report["flags"]]
    )

    shifted_amount = csv_est(
        "No;Work item;Unit;Qty;Price;;Amount\n"
        "1;Wall putty;m2;48;380;;;19240\n"
        "2;Wall painting;m2;48;320;;;15360\n", "shifted.csv")
    missing_amount = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;380;\n"
        "2;Wall painting;m2;48;320;\n", "missing_amount.csv")
    totals_a = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;380;18240\n"
        "2;Wall painting;m2;48;320;15360\n"
        "Total;;;;;33600\n", "totals_a.csv")
    totals_b = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;48;500;24000\n"
        "2;Wall painting;m2;48;320;15360\n"
        "Total;;;;;39360\n", "totals_b.csv")
    totals_report = analyze(totals_a, PARAMS, totals_b)
    totals_ok = (totals_report["summary"]["total_difference"] == 5760.0 and
                 totals_report["summary"]["declared_totals"] == {"A": 33600.0, "B": 39360.0} and
                 sum(f["amount"] for f in totals_report["flags"]
                     if f["category"] == "fact") > 5760.0)
    usd_report = analyze(usd_estimate(True), PARAMS)
    usd_ok = (
        usd_report["summary"]["currency"] == "USD" and
        usd_report["summary"]["declared_totals"]["A"] == 33600.0 and
        all("USD" in f["math"] and "RUB" not in f["math"]
            for f in usd_report["flags"] if f["math"]) and
        all("USD" in f["message"] and "RUB" not in f["message"]
            for f in usd_report["flags"] if f["message"])
    )
    mixed_report = analyze(totals_a, PARAMS, usd_estimate())
    mixed_ok = (
        mixed_report["summary"]["comparison_stopped"] and
        mixed_report["comparison"]["reason_code"] == "currency_mismatch" and
        "different currencies" in mixed_report["summary"]["comparison_reason"] and
        not [f for f in mixed_report["flags"] if f["code"] == "total_diff"]
    )
    price_a = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;10;10;100\n"
        "2;Wall painting;m2;10;10;100\n"
        "Total;;;;;200\n", "price_a.csv")
    price_b = csv_est(
        "No;Work item;Unit;Qty;Price;Amount\n"
        "1;Wall putty;m2;10;20;200\n"
        "2;Wall painting;m2;10;10;100\n"
        "Total;;;;;300\n", "price_b.csv")
    price_report = analyze(price_a, PARAMS, price_b)
    blue_titles = [f["title"] for f in price_report["flags"] if f["category"] == "fact"]
    blue_rows_ok = (
        any("10 RUB/m2 -> 20 RUB/m2" in t and "100.0 % higher" in t
            for t in blue_titles) and
        all("->" in t and ("higher" in t or "lower" in t) for t in blue_titles)
    )
    modest_a = csv_est(
        "No;Work item;Unit;Qty;Price USD;Amount USD\n"
        "1;Wall painting;l;10;$34;$340\n"
        "2;Electrical work turnkey;set;10;$21;$210\n"
        "3;LED recessed lights;pcs;8;$20;$160\n"
        "Total;;;;;$710\n", "modest_a.csv")
    modest_b = csv_est(
        "No;Work item;Unit;Qty;Price USD;Amount USD\n"
        "1;Wall painting;l;10;$37.5;$375\n"
        "2;Electrical work turnkey;set;10;$23;$230\n"
        "3;LED recessed lights;pcs;8;$22;$176\n"
        "Total;;;;;$781\n", "modest_b.csv")
    modest_report = analyze(modest_a, PARAMS, modest_b)
    modest_fact = [f for f in modest_report["flags"] if f["category"] == "fact"]
    modest_price_codes = [f for f in modest_fact if f["code"] == "price_diff"]
    modest_price_ok = (
        len(modest_price_codes) == 3 and
        any(f["code"] == "total_diff" for f in modest_fact) and
        modest_report["summary"]["total_difference"] == 71.0
    )
    unrelated_a, unrelated_b = unrelated_pair()
    unrelated_report = analyze(unrelated_a, PARAMS, unrelated_b)
    unrelated_codes = {f["code"] for f in unrelated_report["flags"]}
    unrelated_ok = (
        unrelated_report["summary"]["comparison_stopped"] and
        unrelated_report["comparison"]["status"] == "not_comparable" and
        unrelated_report["comparison"]["reason_code"] == "unrelated_tables" and
        not (unrelated_codes & {"total_diff", "price_diff", "qty_diff",
                                "group_total_diff", "new_item", "missing_item"}) and
        not totals_report["summary"]["comparison_stopped"]
    )
    identical_clean = base_estimate()
    identical_report = analyze(identical_clean, PARAMS, deepcopy(identical_clean))
    identical_ok = (
        identical_report["summary"]["files_identical"] and
        identical_report["comparison"]["identical"] and
        identical_report["summary"]["total_difference"] == 0.0 and
        identical_report["summary"]["counts"]["fact"] == 0 and
        not modest_report["summary"]["files_identical"]
    )
    rejected_formats = []
    for bad_name in ("estimate.pdf", "notes.txt", "archive.docx"):
        try:
            parse_estimate(b"dummy content", bad_name, use_ai=False)
        except UnsupportedFileFormat:
            rejected_formats.append(bad_name)
    reject_formats_ok = len(rejected_formats) == 3

    checks = [
        ("blank separator columns keep values aligned",
         csv_est("No;Work item;Unit;;Qty;Price;Amount\n"
                 "1;Wall putty;m2;48;380;18240\n"
                 "2;Wall painting;m2;48;320;15360\n", "check.csv")
         ["items"][0]["qty"] == 48.0),
        ("amount cell is read even when a blank column is inserted before it",
         [i["amount"] for i in shifted_amount["items"]] == [19240.0, 15360.0]),
        ("a genuinely empty amount cell is still reported",
         all(i["amount"] is None for i in missing_amount["items"]) and
         any(f["code"] == "missing_amount"
             for f in analyze(missing_amount, PARAMS)["flags"])),
        ("Excel amount formulas are read without cached values",
         [i["amount"] for i in xlsx_formula_est()["items"]] == [18240.0, 15360.0]),
        ("top difference uses only the declared total difference", totals_ok),
        ("unrelated estimates stop before comparison", unrelated_ok),
        ("dollar estimates are reported in USD", usd_ok),
        ("mixed currencies stop before comparison", mixed_ok),
        ("blue rows show both prices and the percentage change", blue_rows_ok),
        ("moderate price increases appear in blue rows across currencies", modest_price_ok),
        ("unsupported formats like PDF and TXT are rejected", reject_formats_ok),
        ("identical files report zero discrepancies", identical_ok),
        ("currency and unit suffixes do not hide prices", to_num("380 RUB/m2") == 380.0),
        ("table deficiency is listed explicitly", issue_count == 1),
        ("object data recovered when form fields are empty",
         info.get("floor_area", {}).get("value") == 50.0),
        ("arithmetic finding carries the formula everywhere", math_ok),
        ("full source rows are shown without separator-column findings", full_rows_ok),
    ]

    lines = [
        "# BidScan benchmark report", "",
        "| Case | Expected flag | Received flag | Result |",
        "|---|---|---|---|",
    ]
    lines += [f"| {n} | {e} | {g} | {s} |" for n, e, g, s in rows]
    lines += ["", f"Cases: {passed_cases}/{len(rows)} passed  ·  "
                  f"matched={tp}  unexpected={fp}  missed={fn}", "",
              "Flags `arithmetic`, `total`, `geometry` are calculation errors; "
              "`duplicate`, `consumption`, `coefficient`, `missing_price` are clarifications. "
              "The layout cases verify that blank separator columns, translated work names "
              "and completely different table structures still compare by meaning.", "",
              "Extra checks:", ""]
    lines += [f"- {'PASS' if passed else 'FAIL'} — {label}" for label, passed in checks]
    text = "\n".join(lines)
    Path(__file__).with_name("benchmark_report.md").write_text(text, encoding="utf-8")
    print(text)
    return passed_cases == len(rows) and all(passed for _, passed in checks)


if __name__ == "__main__":
    run()
