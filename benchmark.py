"""Synthetic benchmark for BidScan.

Break a clean estimate with one typical defect at a time and check whether the
deterministic engine finds exactly that defect (and does not invent others).
"""
from copy import deepcopy
from pathlib import Path

from engine import analyze

PARAMS = {"floor_area": 50, "ceiling_height": 2.7, "rooms": 2,
          "bathrooms": 1, "perimeter": 28, "wall_area": None}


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
            "source": "benchmark", "parse_confidence": 1.0, "raw_rows": []}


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
            "source": "benchmark", "parse_confidence": 1.0, "raw_rows": []}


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


def run():
    rows = []
    tp = fp = fn = 0
    for name, est, other, expected in cases():
        report = analyze(est, PARAMS, other)
        got = sorted({f["code"] for f in report["flags"]})
        good = set(got) == set(expected)
        hit = set(got) & set(expected)
        tp += len(hit)
        fp += len(set(got) - set(expected))
        fn += len(set(expected) - hit)
        rows.append((name, ", ".join(expected) or "—", ", ".join(got) or "—",
                     "OK" if good else "FAIL"))
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    lines = [
        "# BidScan benchmark report", "",
        "| Case | Expected flag | Received flag | Result |",
        "|---|---|---|---|",
    ]
    lines += [f"| {n} | {e} | {g} | {s} |" for n, e, g, s in rows]
    lines += ["", f"TP={tp}  FP={fp}  FN={fn}",
              f"**Precision = {precision:.0%}**  ",
              f"**Recall = {recall:.0%}**  ",
              f"**F1 = {f1:.0%}**", "",
              "Flags `arithmetic`, `total`, `geometry` are proven errors; "
              "`duplicate`, `consumption`, `coefficient`, `missing_price` are clarifications. "
              "`different_layout` verifies that same works in another table layout match cleanly."]
    text = "\n".join(lines)
    Path(__file__).with_name("benchmark_report.md").write_text(text, encoding="utf-8")
    print(text)
    return precision, recall


if __name__ == "__main__":
    run()
