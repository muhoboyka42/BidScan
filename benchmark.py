"""Синтетический бенчмарк для A3/R2.

Берём чистую смету, программно ломаем её одним типовым дефектом и проверяем,
нашёл ли детерминированный движок именно его (и не наврал ли лишнего).
"""
from copy import deepcopy
from pathlib import Path

from engine import analyze
from ontology import tag_label

PARAMS = {"floor_area": 50, "ceiling_height": 2.7, "rooms": 2,
          "bathrooms": 1, "perimeter": 28, "wall_area": None}


def base_estimate():
    items = [
        {"line": 1, "name": "Шпаклевание стен", "tag": "finishing.putty.walls",
         "qty": 48, "unit": "м2", "unit_price": 380, "amount": 18240, "raw": "Шпаклевание стен;м2;48;380;18240"},
        {"line": 2, "name": "Покраска стен", "tag": "finishing.paint.walls",
         "qty": 48, "unit": "м2", "unit_price": 320, "amount": 15360, "raw": "Покраска стен;м2;48;320;15360"},
        {"line": 3, "name": "Укладка плитки пол", "tag": "floor.tile",
         "qty": 52, "unit": "м2", "unit_price": 950, "amount": 49400, "raw": "Укладка плитки пол;м2;52;950;49400"},
        {"line": 4, "name": "Шпаклевка гипсовая", "tag": "material.putty",
         "qty": 130, "unit": "кг", "unit_price": 28, "amount": 3640, "raw": "Шпаклевка гипсовая;кг;130;28;3640"},
    ]
    return {"items": items, "declared_total": sum(i["amount"] for i in items),
            "source": "benchmark", "parse_confidence": 1.0, "raw_rows": []}


def _retotal(est):
    est["declared_total"] = sum(i["amount"] for i in est["items"] if i.get("amount"))
    return est


def cases():
    clean = base_estimate()
    yield "clean", deepcopy(clean), []

    e = deepcopy(clean)
    e["items"][0]["amount"] += 1500
    yield "arithmetic", _retotal(e), ["arithmetic"]

    e = deepcopy(clean)
    e["declared_total"] += 3000
    yield "total", e, ["total"]

    e = deepcopy(clean)
    q = 190  # > 3.5 × 50 м² = 175 м²
    e["items"][0]["qty"] = q
    e["items"][0]["amount"] = q * e["items"][0]["unit_price"]
    yield "geometry", _retotal(e), ["geometry"]

    e = deepcopy(clean)
    e["items"].append({"line": 5, "name": "Грунтовка стен", "tag": "prep.priming",
                       "qty": 48, "unit": "м2", "unit_price": 85, "amount": 4080,
                       "raw": "Грунтовка стен;м2;48;85;4080"})
    yield "duplicate", _retotal(e), ["duplicate"]

    e = deepcopy(clean)
    q = 500  # почти в 3 раза больше укрупнённой нормы
    e["items"][3]["qty"] = q
    e["items"][3]["amount"] = q * e["items"][3]["unit_price"]
    yield "consumption", _retotal(e), ["consumption"]

    e = deepcopy(clean)
    e["items"][0]["coefficient"] = 1.15
    yield "coefficient", _retotal(e), ["coefficient"]


def run():
    rows = []
    tp = fp = fn = 0
    for name, est, expected in cases():
        report = analyze(est, PARAMS)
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
        "# Отчёт бенчмарка «Смета под лупой»", "",
        "| Кейс | Ожидаемый флаг | Полученный флаг | Результат |",
        "|---|---|---|---|",
    ]
    lines += [f"| {n} | {e} | {g} | {s} |" for n, e, g, s in rows]
    lines += ["", f"TP={tp}  FP={fp}  FN={fn}",
              f"**Precision = {precision:.0%}**  ",
              f"**Recall = {recall:.0%}**  ",
              f"**F1 = {f1:.0%}**", "",
              "Флаги `arithmetic`, `total`, `geometry` — доказанные ошибки; "
              "`duplicate`, `consumption`, `coefficient` — серые зоны."]
    text = "\n".join(lines)
    Path(__file__).with_name("benchmark_report.md").write_text(text, encoding="utf-8")
    print(text)
    return precision, recall


if __name__ == "__main__":
    run()
