"""Deterministic verification engine.

The LLM does not participate in calculations: only this module decides which
arithmetic errors exist, what is merely different, and what needs clarification. Every flag
contains the formula, the source line and a ready-to-send message.
"""
import difflib
import re
from statistics import median

from ontology import (PACKAGES, POSSIBLE_OVERLAPS, TAGS, WORK_SYNONYMS,
                      canonical_unit, geometry, is_area, normalize_text,
                      package_for_text, work_tokens, tag_label, units_compatible)

FLAG_LIMIT = 16
_CURRENCIES = ("RUB", "USD", "EUR")
_NOT_COMPARABLE = ("These estimates are incorrectly prepared or not suitable for comparison. "
                   "Comparison was stopped.")
_STOP_WORDS = {"work", "works", "the", "and", "for", "with", "under", "key", "turnkey",
               "под", "ключ", "работ", "работы", "работа", "монтаж", "установк", "выполн"}
_STOP = {normalize_text(w) for w in _STOP_WORDS} | {
    "from", "with", "this", "that", "dlya", "po", "i", "v", "na", "za",
}


def num(x):
    if x is None:
        return "—"
    try:
        f = float(x)
        return str(int(f)) if abs(f - round(f)) < 0.01 else f"{f:,.2f}"
    except (TypeError, ValueError):
        return str(x)


def _currency(est):
    code = str((est or {}).get("currency") or "RUB").upper()
    return code if code in _CURRENCIES else "RUB"


def rub(x, currency="RUB"):
    if x is None:
        return "—"
    code = currency if currency in _CURRENCIES else "RUB"
    val = float(x)
    sign = "-" if val < 0 else ""
    aval = abs(val)
    if abs(aval - round(aval)) < 0.01:
        formatted = f"{round(aval):,}".replace(",", " ")
    else:
        formatted = f"{aval:,.2f}".replace(",", " ")
    return f"{sign}{formatted} {code}"


def pct(x):
    return f"{x:+.1f} %".replace("-", "−")


def change_label(x):
    direction = "higher" if x >= 0 else "lower"
    return f"{abs(x):.1f} % {direction}"


def _flag(category, code, title, estimate, line, raw, calc, amount=0.0,
          math="", question="", message="", extra=None):
    return {
        "category": category,
        "code": code,
        "title": title,
        "estimate": estimate,
        "line": line,
        "raw": raw or "",
        "calc": calc,
        "amount": round(float(amount or 0), 2),
        "math": math,
        "question": question,
        "message": message,
        "extra": extra or {},
    }


def _greeting():
    return "Hello! Could you please help me clarify one item in the estimate?"


def _item_name(it):
    """User-facing label, even when the source name cell was empty."""
    return str(it.get("display_name") or it.get("name") or "unnamed item")


def _arithmetic(est, items, label):
    flags = []
    cur = _currency(est)
    for it in items:
        q, p, a = it.get("qty"), it.get("unit_price"), it.get("amount")
        if None in (q, p, a):
            continue
        expected = round(q * p, 2)
        diff = round(a - expected, 2)
        if abs(diff) <= max(1.0, abs(expected) * 0.001):
            continue
        line = num(it.get("line"))
        unit = it.get("unit") or "unit"
        direction = "overstated" if diff > 0 else "understated"
        math = (f"{num(q)} {unit} x {num(p)} {cur}/{unit} = {rub(expected, cur)}; "
                f"the estimate shows {rub(a, cur)}; {rub(a, cur)} - {rub(expected, cur)} = "
                f"{rub(abs(diff), cur)} {direction}.")
        flags.append(_flag(
            "red", "arithmetic",
            f"Line {line}: arithmetic error - {rub(abs(diff), cur)}",
            label, line, it.get("raw"), math,
            amount=max(diff, 0), math=math,
            question=(f"In line {line} ('{_item_name(it)}'): {math} "
                      f"Where does the {rub(abs(diff), cur)} difference come from?"),
            message=(f"{_greeting()} In line {line} '{_item_name(it)}': {math} "
                     f"Could you please check the calculation and send a corrected estimate?"),
        ))
    return flags


def _totals(est, items, label):
    declared = est.get("declared_total")
    cur = _currency(est)
    if declared is None:
        return []
    if any(i.get("amount") is None for i in items):
        # A partial sum cannot establish that the declared total is wrong. The
        # incomplete lines are reported separately as table deficiencies.
        return []
    summed = sum(float(i["amount"]) for i in items)
    diff = round(float(declared) - summed, 2)
    if abs(diff) <= 1:
        return []
    parts = " + ".join(rub(i["amount"], cur) for i in items)
    math = (f"{parts} = {rub(summed, cur)}; declared total is {rub(declared, cur)}; "
            f"{rub(declared, cur)} - {rub(summed, cur)} = {rub(diff, cur)}.")
    return [_flag(
        "red", "total", f"Estimate total does not add up - {rub(abs(diff), cur)}",
        label, "TOTAL", f"Total: {rub(declared, cur)}", math,
        amount=max(diff, 0), math=math,
        question=(f"{math} What else is included in the {rub(abs(diff), cur)} difference?"),
        message=(f"{_greeting()} {math} Please clarify the total before we sign the contract."),
    )]


def _geometry(est, items, label, geo):
    flags = []
    cur = _currency(est)
    if not geo.get("available") or not geo.get("floor_area"):
        return flags
    for it in items:
        meta = TAGS.get(it.get("tag"), {})
        surface = meta.get("surface")
        q, price, unit = it.get("qty"), it.get("unit_price"), it.get("unit") or ""
        if not surface or q is None or not is_area(unit):
            continue
        if surface == "walls":
            cap, expected, cap_name = geo["wall_max"], geo["wall_net"], "3.5 x floor area"
        elif surface == "floor":
            cap, expected, cap_name = geo["floor_max"], geo["floor_expected"], "floor area + 25 %"
        else:
            cap, expected, cap_name = geo["ceiling_max"], geo["ceiling_expected"], "floor area + 20 %"
        if not cap or not expected:
            continue

        if q > cap:
            over = q - cap
            savings = over * (price or 0)
            calc = (f"Upper corridor ({cap_name}) = {num(cap)} {unit}. The line says {num(q)} {unit}. "
                    f"Excess {num(over)} {unit} x {num(price)} {cur} = {rub(savings, cur)}. "
                    f"Floor area {num(geo['floor_area'])} m2, height {num(geo['height'])} m, "
                    f"walls: {geo['wall_source']} ({num(geo['wall_gross'])} m2).")
            flags.append(_flag(
                "red", "geometry", f"Line {num(it.get('line'))}: quantity is geometrically impossible",
                label, num(it.get("line")), it.get("raw"), calc,
                amount=max(savings, 0), math=calc,
                question=(f"Line '{_item_name(it)}' shows {num(q)} {unit}. That is above the upper "
                          f"corridor of {num(cap)} {unit} for {num(geo['floor_area'])} m2. "
                          f"How was this quantity measured?"),
                message=(f"{_greeting()} Line {num(it.get('line'))} '{_item_name(it)}' shows "
                         f"{num(q)} {unit}. For {num(geo['floor_area'])} m2 and {num(geo['height'])} m "
                         f"ceiling height, the expected surface is about {num(expected)} {unit} and the "
                         f"hard upper limit is {num(cap)} {unit}. {calc} Please re-check the measurements."),
                extra={"max_allowed": cap, "expected": expected},
            ))
        elif q > expected * 1.4:
            calc = (f"Expected quantity about {num(expected)} {unit} (openings deducted); "
                    f"the estimate has {num(q)} {unit} - {pct((q / expected - 1) * 100)} more. "
                    f"The hard limit of {num(cap)} {unit} is not exceeded, so this alone does not justify an overpayment claim.")
            flags.append(_flag(
                "yellow", "volume", f"Line {num(it.get('line'))}: quantity above the guideline",
                label, num(it.get("line")), it.get("raw"), calc,
                question=(f"How was the quantity of {num(q)} {unit} in '{_item_name(it)}' calculated? "
                          f"The guideline for your dimensions is about {num(expected)} {unit}."),
                message=(f"{_greeting()} For '{_item_name(it)}' the guideline is about {num(expected)} {unit}, "
                         f"while the estimate says {num(q)} {unit}. Please explain the calculation "
                         f"so I can understand the measurements."),
                extra={"expected": expected},
            ))
    return flags


def _consumption(est, items, label, geo):
    flags = []
    if not geo.get("available") or not geo.get("floor_area"):
        return flags
    for it in items:
        meta = TAGS.get(it.get("tag"), {})
        cons = meta.get("consumption")
        q = it.get("qty")
        if not cons or q is None:
            continue
        surface = cons.get("surface", meta.get("surface"))
        if surface == "floor":
            area = geo["floor_expected"]
        elif surface == "ceiling":
            area = geo["ceiling_expected"]
        else:
            area = geo["wall_net"]
        if not area:
            continue
        rate = float(cons["rate"])
        required = round(area * rate * 1.1, 1)
        ratio = q / required if required else 0
        if ratio < 1.5:
            continue
        unit = it.get("unit") or cons["unit"]
        calc = (f"Rate: {num(rate)} {cons['unit']} x {num(area)} m2 x 1.1 allowance = "
                f"{num(required)} {unit}. The estimate has {num(q)} {unit} - {ratio:.1f}x more. "
                f"The rate is broad, so this is a question, not an overpayment claim.")
        flags.append(_flag(
            "yellow", "consumption", f"Line {num(it.get('line'))}: material use above the guideline",
            label, num(it.get("line")), it.get("raw"), calc,
            question=(f"The estimate lists {num(q)} {unit} of '{_item_name(it)}'. A broad guideline gives "
                      f"about {num(required)} {unit}. How many coats and what rate did you use?"),
            message=(f"{_greeting()} Line {num(it.get('line'))} '{_item_name(it)}' shows {num(q)} {unit}. "
                     f"A broad guideline ({cons['note']}) gives about {num(required)} {unit} for these "
                     f"dimensions. Please explain how the quantity was calculated."),
            extra={"required": required, "ratio": round(ratio, 2)},
        ))
    return flags


def _duplicates(est, items, label):
    tags = {it.get("tag") for it in items if it.get("tag")}
    flags = []
    for source, contents in POSSIBLE_OVERLAPS.items():
        if source not in tags:
            continue
        overlap = tags.intersection(contents)
        if not overlap:
            continue
        names = ", ".join(f"'{tag_label(t)}'" for t in sorted(overlap))
        calc = (f"The estimate contains both '{tag_label(source)}' and separate items: "
                f"{names}. Scope may overlap between contractors, so this is a question, "
                f"not a duplicate claim.")
        flags.append(_flag(
            "yellow", "duplicate", f"Possible overlap: '{tag_label(source)}'",
            label, "—", "", calc,
            question=(f"Please confirm whether {names} are included in '{tag_label(source)}' "
                      f"so that the same work is not paid twice."),
            message=(f"{_greeting()} The estimate has '{tag_label(source)}' and separate lines {names}. "
                     f"Are those works already included, or are they charged separately?"),
            extra={"package": source, "overlap": sorted(overlap)},
        ))
    return flags


def _coefficients(est, items, label):
    flags = []
    for it in items:
        coef = it.get("coefficient")
        if not coef:
            continue
        calc = (f"A coefficient x{num(coef)} was found. If the allowance is already included in the "
                f"quantity {num(it.get('qty'))} {it.get('unit') or ''}, the same reserve may be counted twice.")
        flags.append(_flag(
            "yellow", "coefficient", f"Line {num(it.get('line'))}: hidden coefficient x{num(coef)}",
            label, num(it.get("line")), it.get("raw"), calc,
            question=f"Please explain the coefficient x{num(coef)} in '{_item_name(it)}' - is it already in the quantity?",
            message=(f"{_greeting()} Line {num(it.get('line'))} shows a coefficient x{num(coef)}. "
                     f"Does it apply to the quantity or the price, and is the reserve counted twice?"),
        ))
    return flags


_MISSING_LABELS = [
    ("name", "name", "identify the work"),
    ("unit", "unit of measure", "compare prices per unit"),
    ("qty", "quantity", "verify quantities and totals"),
    ("unit_price", "unit price", "compare prices between estimates"),
    ("amount", "line amount", "verify the arithmetic and total"),
]
_MISSING_CODES = {"unit_price": "price"}


def _data_quality(est, label):
    """Observable gaps in the source table. Reported explicitly, never invented."""
    flags = []
    cur = _currency(est)
    for it in est.get("items", []):
        missing_keys = [key for key, _, _ in _MISSING_LABELS
                        if it.get(key) is None or it.get(key) == ""]
        missing = [human for key, human, _ in _MISSING_LABELS if key in missing_keys]
        if not missing:
            continue
        first = missing_keys[0]
        impacts = [impact for key, _, impact in _MISSING_LABELS if key in missing_keys]
        line = num(it.get("line"))
        calc = (f"Line {line} has no {', '.join(missing)}. This is a gap in the source document, "
                f"not an overpayment claim. Without it we cannot {', '.join(impacts)}.")
        if it.get("qty") is not None and it.get("unit_price") is not None and it.get("amount") is None:
            expected = round(it["qty"] * it["unit_price"], 2)
            calc += (f" From the given quantity and price the amount would be "
                     f"{rub(expected, cur)}, but the cell is empty.")
        flags.append(_flag(
            "yellow", f"missing_{_MISSING_CODES.get(first, first)}",
            f"Line {line}: missing {', '.join(missing)}",
            label, line, it.get("raw"), calc,
            question=(f"Line {line} ('{_item_name(it) or 'unnamed item'}') has no "
                      f"{', '.join(missing)}. Could you please send the completed line?"),
            message=(f"{_greeting()} Line {line} '{_item_name(it) or 'unnamed item'}' has no "
                     f"{', '.join(missing)} in the estimate. Without this value the line cannot be "
                     f"checked or compared. Please send a completed version."),
            extra={"fields": missing, "line": it.get("line")},
        ))
        # Blank separator columns are a layout feature, never a finding. The
        # parser already tries every separator alignment before marking a row.
        if it.get("parse_uncertain") and not est.get("has_separator_columns"):
            flags.append(_flag(
                "yellow", "missing_mapping", f"Line {line}: column meaning is unclear",
                label, line, it.get("raw"),
                "The cells in this row do not line up with the table header even after "
                "checking the quantity x price = amount relationship. The figures from "
                "this row are not used to report an error.",
                question=(f"Line {line} ('{_item_name(it)}') has an unclear column layout. "
                          "Could you send this row in the same column order as the header?"),
                message=(f"{_greeting()} Line {line} '{_item_name(it)}' does not line up with "
                         "the table columns. Please resend it so the figures can be checked."),
                extra={"fields": ["clear column mapping"], "line": it.get("line")},
            ))

    column_labels = {"name": "work-item name", "qty": "quantity", "unit": "unit of measure",
                     "price": "unit price", "amount": "line amount"}
    for role in est.get("missing_columns", []):
        label_text = column_labels.get(role, role)
        calc = (f"The source table has no {label_text} column. Values could not be read for "
                f"this field, so the affected lines cannot be checked.")
        flags.append(_flag(
            "yellow", f"missing_column_{role}", f"Table has no {label_text} column",
            label, "TABLE", "", calc,
            question=f"The estimate has no {label_text} column. Could you send a table with that column?",
            message=(f"{_greeting()} The estimate table has no {label_text} column. "
                     f"Please send a completed version so the figures can be checked."),
            extra={"fields": [label_text], "column": role},
        ))
    return flags


def _slug(text):
    s = normalize_text(text)
    return " ".join(w for w in s.split() if len(w) > 2 and w not in _STOP)


def _group_tokens(group):
    tokens = set()
    for text in [group.get("label", "")] + list(group.get("names", [])):
        tokens |= work_tokens(text)
    for tag in group.get("tags", []):
        tokens |= work_tokens(tag_label(tag))
        for synonym in WORK_SYNONYMS.get(tag, []):
            tokens |= work_tokens(synonym)
    return {t for t in tokens if t not in _STOP}


def _similarity(a, b):
    ta, tb = _group_tokens(a), _group_tokens(b)
    if not ta or not tb:
        return 0.0
    overlap = len(ta & tb) / len(ta | tb)
    sequence = difflib.SequenceMatcher(None, " ".join(sorted(ta)),
                                       " ".join(sorted(tb))).ratio()
    return max(overlap, sequence)


def _groups(est):
    """Group lines by work meaning and comparable unit, not by row position.

    Several lines for the same work in one estimate become one group, so a
    turnkey package can be compared with a split table of the same works.
    """
    groups = []
    for it in est.get("items", []):
        tag = it.get("tag") or "other"
        unit = it.get("unit") or ""
        label = tag_label(tag) if tag != "other" else _item_name(it)
        names = [_item_name(it) if _item_name(it) != "unnamed item" else label]
        candidate = None
        for group in groups:
            same_tag = group["tags"] == {tag} and tag != "other"
            same_name = tag == "other" and group["names"] and \
                difflib.SequenceMatcher(None, _slug(names[0]), _slug(group["names"][0])).ratio() >= 0.7
            if (same_tag or same_name) and units_compatible(group["unit"], unit):
                candidate = group
                break
        if candidate is None:
            candidate = {"tags": set(), "names": [], "items": [], "unit": unit,
                         "label": label, "qty": None, "amount": 0.0, "price": None}
            groups.append(candidate)
        candidate["tags"].add(tag)
        candidate["names"].extend(names)
        candidate["items"].append(it)
        if not candidate["unit"] and unit:
            candidate["unit"] = unit
        if it.get("amount") is not None:
            candidate["amount"] += float(it["amount"])

    for group in groups:
        qtys = [float(i["qty"]) for i in group["items"] if i.get("qty") is not None
                and units_compatible(i.get("unit"), group["unit"])]
        group["qty"] = round(sum(qtys), 2) if qtys else None
        priced = [(float(i["qty"]), float(i["unit_price"])) for i in group["items"]
                  if i.get("qty") and i.get("unit_price")]
        if priced:
            weight = sum(q for q, _ in priced)
            group["price"] = round(sum(q * p for q, p in priced) / weight, 2) if weight else None
        else:
            single = [float(i["unit_price"]) for i in group["items"] if i.get("unit_price")]
            group["price"] = round(median(single), 2) if single else None
        group["tags"] = sorted(group["tags"])
        group["lines"] = [num(i.get("line")) for i in group["items"]]
    return groups


def _score_groups(a, b):
    ta, tb = set(a["tags"]), set(b["tags"])
    common = (ta & tb) - {"other"}
    compatible = units_compatible(a["unit"], b["unit"])
    text_score = _similarity(a, b)
    if not compatible:
        text_score *= 0.7
    if common:
        return 1.0 if compatible else max(0.68, text_score)
    # A package/component match still needs textual evidence, otherwise an
    # unrelated line with a package tag would swallow a different work item.
    for x, y in ((ta, tb), (tb, ta)):
        for tag in x:
            if tag in PACKAGES and any(other in PACKAGES[tag] for other in y) \
                    and text_score >= 0.45:
                return max(0.82, text_score) if compatible else max(0.66, text_score)
    texts_a = " ".join([a["label"]] + a["names"])
    texts_b = " ".join([b["label"]] + b["names"])
    pkg_a, pkg_b = package_for_text(texts_a), package_for_text(texts_b)
    if ((pkg_a and pkg_a in tb) or (pkg_b and pkg_b in ta)) and text_score >= 0.42:
        return max(0.82, text_score) if compatible else max(0.66, text_score)
    return text_score


def _package_tag(group):
    known = next((t for t in group["tags"] if t in PACKAGES), None)
    if known:
        return known
    return package_for_text(" ".join([group["label"]] + group["names"]))


def _combine_groups(groups, label, tags):
    """Build one synthetic group from several split lines."""
    combined = {"tags": sorted(set(tags)), "names": [label], "items": [],
                "unit": None, "label": label, "qty": None, "amount": 0.0, "price": None}
    for group in groups:
        combined["items"].extend(group["items"])
        combined["names"].extend(group["names"])
        combined["amount"] += group["amount"]
        if not combined["unit"] and group["unit"]:
            combined["unit"] = group["unit"]
    qtys = [float(i["qty"]) for i in combined["items"]
            if i.get("qty") is not None and units_compatible(i.get("unit"), combined["unit"])]
    combined["qty"] = round(sum(qtys), 2) if qtys else None
    priced = [(float(i["qty"]), float(i["unit_price"])) for i in combined["items"]
              if i.get("qty") and i.get("unit_price")]
    if priced:
        weight = sum(q for q, _ in priced)
        combined["price"] = round(sum(q * p for q, p in priced) / weight, 2) if weight else None
    combined["lines"] = [num(i.get("line")) for i in combined["items"]]
    return combined


def _expand_packages(groups, other_groups):
    """Combine split lines when the other estimate uses one package/turnkey line."""
    remaining = list(other_groups)
    replacements = []
    for group in groups:
        package = _package_tag(group)
        if not package:
            continue
        sub_tags = set(PACKAGES.get(package, []))
        # If both estimates already contain the package line and component lines,
        # keep them separate so each line's price/quantity difference is visible.
        if any(set(g["tags"]) & sub_tags for g in groups) and \
                any(package in g["tags"] or _package_tag(g) == package for g in remaining):
            continue
        target_tags = sub_tags | {package}
        pseudo = {"label": tag_label(package), "names": [tag_label(package)],
                  "tags": [package]}
        components = [g for g in remaining
                      if (set(g["tags"]) & target_tags) or _similarity(g, pseudo) >= 0.62]
        # One line versus one line needs no expansion. Only a split
        # representation (several related lines) is combined.
        if len(components) <= 1:
            continue
        combined = _combine_groups(components, group["label"],
                                   [package] + group["tags"] +
                                   [t for g in components for t in g["tags"]])
        for component in components:
            remaining.remove(component)
        replacements.append(combined)
    return remaining + replacements


def _match_groups(a_groups, b_groups):
    pairs = []
    for ia, ga in enumerate(a_groups):
        for ib, gb in enumerate(b_groups):
            score = _score_groups(ga, gb)
            if score >= 0.58:
                pairs.append((score, ia, ib, ga, gb))
    pairs.sort(key=lambda p: -p[0])
    used_a, used_b, matched = set(), set(), []
    for score, ia, ib, ga, gb in pairs:
        if ia in used_a or ib in used_b:
            continue
        used_a.add(ia)
        used_b.add(ib)
        matched.append((ga, gb, score))
    return matched, [g for i, g in enumerate(a_groups) if i not in used_a], \
        [g for i, g in enumerate(b_groups) if i not in used_b]


def _related_estimates(a, b):
    """Only compare tables that share recognisable work meaning.

    A safe stop prevents two unrelated estimates from producing a total
    difference and a list of invented line changes. Matching uses the same
    meaning-based grouping as the comparison itself, then requires one strong
    link: a shared work tag, a package/components link, or very similar names.
    """
    a_groups, b_groups = _groups(a), _groups(b)
    if not a_groups or not b_groups:
        return False
    b_for_match = _expand_packages(a_groups, b_groups)
    a_for_match = _expand_packages(b_groups, a_groups)
    matched, _, _ = _match_groups(a_for_match, b_for_match)
    for ga, gb, score in matched:
        if not units_compatible(ga["unit"], gb["unit"]):
            continue
        common = (set(ga["tags"]) & set(gb["tags"])) - {"other"}
        if common:
            return True
        if (_package_tag(ga) or _package_tag(gb)) and score >= 0.66:
            return True
        if _similarity(ga, gb) >= 0.72:
            return True
    return False


def _group_line(ga, gb):
    if len(ga["items"]) > 1 or len(gb["items"]) > 1:
        return ("Work matched by meaning across different table structures: "
                f"estimate A lines {', '.join(ga['lines'])} -> estimate B lines {', '.join(gb['lines'])}. "
                "Lines were grouped by work type and unit before comparing.")
    return f"Matched work: '{ga['label']}' (A line {', '.join(ga['lines'])}) and '{gb['label']}' (B line {', '.join(gb['lines'])})"


def _compare(a, b):
    flags = []
    cur = _currency(a)
    comparison = {"matched": [], "only_a": [], "only_b": []}
    a_groups, b_groups = _groups(a), _groups(b)
    # A row "wall finishing package" versus three separate wall works is the
    # classic "different table" case: combine the split side first.
    b_for_match = _expand_packages(a_groups, b_groups)
    a_for_match = _expand_packages(b_groups, a_groups)
    matched, only_a, only_b = _match_groups(a_for_match, b_for_match)

    for ga, gb, score in matched:
        intro = _group_line(ga, gb)
        comparison["matched"].append({
            "a": ga["label"], "b": gb["label"], "score": round(score, 2),
            "a_lines": ga["lines"], "b_lines": gb["lines"],
            "a_amount": ga["amount"], "b_amount": gb["amount"],
        })
        unit = ga["unit"] or gb["unit"] or "unit"
        comparable = units_compatible(ga["unit"], gb["unit"])
        price_flag = qty_flag = False
        # A turnkey package price is not comparable with the sum of separate
        # work rates: the scope is different, so only grouped totals are used.
        package_match = bool(_package_tag(ga) or _package_tag(gb)) and \
            (len(ga["items"]) > 1 or len(gb["items"]) > 1)

        if package_match:
            pass
        elif not comparable:
            detail = ("The unit is not stated in one of the estimates"
                      if not ga["unit"] or not gb["unit"] else "The units differ")
            calc = (f"{intro} {detail}: A uses '{ga['unit'] or 'not stated'}', "
                    f"B uses '{gb['unit'] or 'not stated'}'. Prices cannot be compared directly.")
            flags.append(_flag(
                "yellow", "unit_mismatch", f"'{ga['label']}': units are not comparable",
                "A vs B", ", ".join(ga["lines"]), ga["items"][0].get("raw"), calc,
                question=(f"Please confirm the unit for '{ga['label']}': "
                          f"A shows '{ga['unit'] or 'not stated'}' and B shows "
                          f"'{gb['unit'] or 'not stated'}'."),
                message=(f"{_greeting()} For '{ga['label']}' one estimate uses "
                         f"'{ga['unit'] or 'not stated'}' and the other "
                         f"'{gb['unit'] or 'not stated'}'. Please confirm the unit so I can "
                         "compare the prices correctly."),
                extra={"unit_a": ga["unit"], "unit_b": gb["unit"]},
            ))
        else:
            pa, pb = ga["price"], gb["price"]
            if pa and pb and pa > 0:
                change = (pb - pa) / pa * 100
                if abs(pb - pa) >= 0.01 and abs(change) >= 0.1:
                    qa = ga["qty"] if ga["qty"] is not None else (gb["qty"] or 0)
                    delta = (pb - pa) * qa
                    calc = (f"{intro} Unit price: A {num(pa)} {cur}/{unit}, B {num(pb)} {cur}/{unit} "
                            f"({pct(change)}, {rub(pb - pa, cur)} per unit) x {num(qa)} {unit} = {rub(delta, cur)}. "
                            f"This is a price difference, not an overpayment claim.")
                    flags.append(_flag(
                        "fact", "price_diff",
                        f"Price '{ga['label']}': {num(pa)} {cur}/{unit} -> "
                        f"{num(pb)} {cur}/{unit} ({change_label(change)})",
                        "A vs B", ", ".join(ga["lines"]), ga["items"][0].get("raw"), calc,
                        amount=abs(delta),
                        question=(f"For '{ga['label']}' one estimate says {num(pa)} {cur}/{unit} and the "
                                  f"other {num(pb)} {cur}/{unit}. What changed in the scope?"),
                        message=(f"{_greeting()} For '{ga['label']}' the unit price is {num(pa)} {cur}/{unit} "
                                 f"in the first estimate and {num(pb)} {cur}/{unit} in the second ({pct(change)}). "
                                 f"Please explain what changed in the work or materials."),
                        extra={"tag": ga["tags"][0] if ga["tags"] else "", "delta": round(delta, 2)},
                    ))
                    price_flag = True

            qa, qb = ga["qty"], gb["qty"]
            if qa and qb and qa > 0:
                change = (qb - qa) / qa * 100
                if abs(change) >= 30:
                    delta = (qb - qa) * (pb or pa or 0)
                    calc = (f"{intro} Quantity: A {num(qa)} {unit}, B {num(qb)} {unit} ({pct(change)}). "
                            f"At {num(pb or pa)} {cur}/{unit} the difference is {rub(delta, cur)}. "
                            f"Dimensions were not changed by us, so the reason needs confirmation.")
                    flags.append(_flag(
                        "fact", "qty_diff",
                        f"Quantity '{ga['label']}': {num(qa)} {unit} -> "
                        f"{num(qb)} {unit} ({change_label(change)})",
                        "A vs B", ", ".join(ga["lines"]), ga["items"][0].get("raw"), calc,
                        amount=abs(delta),
                        question=(f"Quantity for '{ga['label']}' changed from {num(qa)} to {num(qb)} {unit}. Why?"),
                        message=(f"{_greeting()} Quantity for '{ga['label']}' is {num(qa)} {unit} in one "
                                 f"estimate and {num(qb)} {unit} in the other. I did not change the room "
                                 f"dimensions - please explain the recalculation."),
                        extra={"tag": ga["tags"][0] if ga["tags"] else "", "delta": round(delta, 2)},
                    ))
                    qty_flag = True

        ta, tb = ga["amount"], gb["amount"]
        if ta and tb:
            regrouped = package_match or len(ga["items"]) != len(gb["items"])
            min_ratio = 0.05 if regrouped else 0.01
            if abs(tb - ta) >= 0.01 and abs(tb - ta) >= min_ratio * max(ta, tb) and \
                    (regrouped or not (price_flag or qty_flag)):
                delta = tb - ta
                calc = (f"{intro} Line total: A {rub(ta, cur)}, B {rub(tb, cur)} - {rub(delta, cur)} "
                        f"({pct(delta / ta * 100)}). The layout of the two estimates differs, so the "
                        f"grouped totals are compared instead of identical row numbers.")
                flags.append(_flag(
                    "fact", "group_total_diff",
                    f"Line total '{ga['label']}': {rub(ta, cur)} -> {rub(tb, cur)} "
                    f"({change_label(delta / ta * 100)})",
                    "A vs B", ", ".join(ga["lines"]), ga["items"][0].get("raw"), calc,
                    amount=abs(delta),
                    question=f"For '{ga['label']}' the grouped total changed by {rub(abs(delta), cur)}. What was recalculated?",
                    message=(f"{_greeting()} For '{ga['label']}' the first estimate totals {rub(ta, cur)} and the "
                             f"second {rub(tb, cur)}. The tables are structured differently, so please explain "
                             f"how the {rub(abs(delta), cur)} difference was calculated."),
                    extra={"delta": round(delta, 2)},
                ))

    for group in only_b:
        it = group["items"][0]
        calc = (f"'{group['label']}' appears only in estimate B (lines {', '.join(group['lines'])}): "
                f"{num(group['qty'])} {group['unit']} x {num(group['price'])} {cur} = "
                f"{rub(group['amount'], cur)}. It may be a renamed or regrouped line, so please clarify.")
        flags.append(_flag(
            "yellow", "new_item", f"New line: '{group['label']}'",
            "B", ", ".join(group["lines"]), it.get("raw"), calc,
            question=f"Estimate B has '{group['label']}'. Is this new work or a different name for an existing line?",
            message=(f"{_greeting()} The second estimate has '{group['label']}'. Please confirm whether "
                     f"this is new work or a renamed line from the first estimate."),
        ))

    for group in only_a:
        it = group["items"][0]
        calc = (f"'{group['label']}' was in estimate A (lines {', '.join(group['lines'])}, "
                f"{rub(group['amount'], cur)}) but no matching line was found in B. It may have been "
                f"renamed or included in another item.")
        flags.append(_flag(
            "yellow", "missing_item", f"Line disappeared: '{group['label']}'",
            "A", ", ".join(group["lines"]), it.get("raw"), calc,
            question=f"'{group['label']}' is missing from the second estimate. Is it included elsewhere?",
            message=(f"{_greeting()} The first estimate had '{group['label']}', but I could not find a "
                     f"matching line in the second one. Is it included in another item?"),
        ))

    ta, tb = a.get("declared_total"), b.get("declared_total")
    if ta and tb:
        delta = float(tb) - float(ta)
        if abs(delta) >= 0.01:
            change = delta / float(ta) * 100
            calc = (f"Declared totals: A {rub(ta, cur)}, B {rub(tb, cur)}. "
                    f"Difference {rub(delta, cur)} ({pct(change)}). "
                    f"This is a fact of difference, not a savings claim.")
            flags.append(_flag(
                "fact", "total_diff",
                f"Estimate total: {rub(ta, cur)} -> {rub(tb, cur)} ({change_label(change)})",
                "A vs B", "TOTAL", "", calc, amount=abs(delta),
                question=f"The declared totals differ by {rub(abs(delta), cur)}. What was recalculated?",
                message=(f"{_greeting()} The first total is {rub(ta, cur)} and the second is {rub(tb, cur)}. "
                         f"Please attach an explanation of the {rub(abs(delta), cur)} recalculation."),
            ))
    comparison["only_a"] = [{"label": g["label"], "lines": g["lines"],
                             "amount": g["amount"]} for g in only_a]
    comparison["only_b"] = [{"label": g["label"], "lines": g["lines"],
                             "amount": g["amount"]} for g in only_b]
    return flags, comparison


def _merge_duplicates(flags):
    merged = []
    seen = {}
    for f in flags:
        if f["code"] == "duplicate":
            key = (f["extra"].get("package"), tuple(f["extra"].get("overlap", [])))
            if key in seen:
                prev = seen[key]
                if f["estimate"] not in prev["estimate"].split(", "):
                    prev["estimate"] += ", " + f["estimate"]
                continue
            seen[key] = f
        merged.append(f)
    return merged


def _parameters(params, sources, geo):
    result = {}
    for key, value in params.items():
        source = sources.get(key) or {"source": "not supplied", "evidence": ""}
        result[key] = {"value": value, "source": source.get("source"),
                       "evidence": source.get("evidence") or ""}
    result["geometry"] = geo
    return result


def _norm_cmp_item(it):
    return (
        normalize_text(it.get("display_name") or it.get("name") or ""),
        it.get("tag") or "other",
        canonical_unit(it.get("unit")),
        round(float(it["qty"]), 4) if it.get("qty") is not None else None,
        round(float(it["unit_price"]), 4) if it.get("unit_price") is not None else None,
        round(float(it["amount"]), 4) if it.get("amount") is not None else None,
        round(float(it["coefficient"]), 4) if it.get("coefficient") is not None else None,
    )


def _estimates_identical(a, b):
    """True when two parsed estimates have identical currency, total, and items."""
    if not a or not b:
        return False
    if _currency(a) != _currency(b):
        return False
    ta, tb = a.get("declared_total"), b.get("declared_total")
    if (ta is None) != (tb is None):
        return False
    if ta is not None and abs(float(ta) - float(tb)) >= 0.01:
        return False
    items_a, items_b = a.get("items") or [], b.get("items") or []
    if not items_a or len(items_a) != len(items_b):
        return False
    return all(_norm_cmp_item(ia) == _norm_cmp_item(ib)
               for ia, ib in zip(items_a, items_b))


def analyze(a, params, b=None, warnings=None, param_sources=None, identical_files=False):
    """Main entry point. Returns the complete report."""
    warnings = list(warnings or [])
    sources = param_sources or {}
    geo = geometry(params)
    cur_a, cur_b = _currency(a), _currency(b)
    for note in geo.get("notes", []):
        if note not in warnings:
            warnings.append(note)
    flags = []

    for label, est in (("A", a), ("B", b)):
        if not est:
            continue
        items = est.get("items", [])
        flags += _data_quality(est, label)
        flags += _arithmetic(est, items, label)
        flags += _totals(est, items, label)
        flags += _geometry(est, items, label, geo)
        flags += _consumption(est, items, label, geo)
        flags += _coefficients(est, items, label)
        flags += _duplicates(est, items, label)

    comparison = {"status": "not_run"}
    comparison_stopped = False
    stop_reason = ""
    if b and cur_a != cur_b:
        comparison_stopped = True
        stop_reason = (f"The estimates use different currencies (A: {cur_a}, B: {cur_b}); "
                       "comparison was stopped.")
        warnings.append(stop_reason)
        comparison = {
            "status": "not_comparable", "reason": stop_reason,
            "reason_code": "currency_mismatch",
            "matched": [], "only_a": [], "only_b": [],
        }
    elif b:
        if _related_estimates(a, b):
            comparison_flags, comparison = _compare(a, b)
            flags += comparison_flags
            comparison["status"] = "compared"
        else:
            comparison_stopped = True
            stop_reason = _NOT_COMPARABLE
            warnings.append(stop_reason)
            comparison = {
                "status": "not_comparable", "reason": stop_reason,
                "reason_code": "unrelated_tables",
                "matched": [], "only_a": [], "only_b": [],
            }

    flags = _merge_duplicates(flags)
    order = {"red": 0, "fact": 1, "yellow": 2}
    flags.sort(key=lambda f: (order[f["category"]],
                              0 if f["code"].startswith("missing_") else 1,
                              -f["amount"], f["title"]))
    # Table deficiencies are never truncated: the user asked to see every one.
    quality_flags = [f for f in flags if f["code"].startswith("missing_")]
    other_flags = [f for f in flags if not f["code"].startswith("missing_")]
    other_visible = []
    for cat in ("red", "fact", "yellow"):
        cat_flags = [f for f in other_flags if f["category"] == cat]
        other_visible.extend(cat_flags[:FLAG_LIMIT])
    hidden = len(other_flags) - len(other_visible)
    visible = quality_flags + other_visible
    for i, f in enumerate(visible, 1):
        f["id"] = f"f{i}"

    missing_count = len(quality_flags)
    calculation_errors = round(sum(f["amount"] for f in flags if f["category"] == "red"), 2)
    # The top card comes from the declared totals themselves, not from the
    # visible flag list. A long report can hide flags, but the totals remain.
    total_a = float(a.get("declared_total") or 0) if a else 0.0
    total_b = float(b.get("declared_total") or 0) if b else 0.0
    total_difference = round(abs(total_b - total_a), 2) if b else 0.0
    counts = {
        "red": sum(1 for f in flags if f["category"] == "red"),
        "fact": sum(1 for f in flags if f["category"] == "fact"),
        "yellow": sum(1 for f in flags if f["category"] == "yellow"),
        "data_quality": missing_count,
    }
    files_identical = bool(
        b and not comparison_stopped and counts["fact"] == 0 and
        not comparison.get("only_a") and not comparison.get("only_b") and
        (identical_files or _estimates_identical(a, b))
    )
    if b and not comparison_stopped:
        comparison["identical"] = files_identical
    table_issues = [{
        "estimate": f["estimate"],
        "line": f["line"],
        "title": f["title"],
        "fields": (f.get("extra") or {}).get("fields", []),
        "calc": f["calc"],
        "question": f["question"],
    } for f in quality_flags]

    return {
        "summary": {
            "calculation_errors": calculation_errors,
            "total_difference": total_difference,
            "declared_totals": {"A": total_a, "B": total_b if b else None},
            "currency": cur_a,
            "currency_a": cur_a,
            "currency_b": cur_b if b else "",
            "counts": counts,
            "hidden": hidden,
            "has_comparison": bool(b),
            "files_identical": files_identical,
            "comparison_stopped": comparison_stopped,
            "comparison_reason": stop_reason,
            "comparison_reason_code": comparison.get("reason_code", ""),
            "table_issues": missing_count,
        },
        "parameters": _parameters(params, sources, geo),
        "flags": visible,
        "table_issues": table_issues,
        "comparison": comparison,
        "estimates": {
            "A": _public_est(a),
            **({"B": _public_est(b)} if b else {}),
        },
        "warnings": warnings,
    }


def _line_key(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return str(value)


def _public_item(it):
    return {
        "line": it.get("line"), "raw": it.get("raw"), "name": it.get("name"),
        "display_name": _item_name(it),
        "tag": it.get("tag"), "qty": it.get("qty"), "unit": it.get("unit"),
        "unit_price": it.get("unit_price"), "amount": it.get("amount"),
        "coefficient": it.get("coefficient"), "note": it.get("note", ""),
    }


def _table_rows(est):
    """Every original row paired with its recognised values, with no truncation."""
    items = list(est.get("items") or [])
    by_line = {}
    for it in items:
        key = _line_key(it.get("line"))
        if key is not None:
            by_line.setdefault(key, it)

    rows = []
    for row in est.get("raw_rows") or []:
        line = row.get("line")
        item = by_line.get(_line_key(line))
        rows.append({
            "line": line,
            "cells": [str(c) for c in (row.get("cells") or [])],
            "kind": "work" if item else "context",
            "parsed": _public_item(item) if item else None,
        })

    if not rows:
        # A photo has no original cell grid; its recognised lines are the
        # closest possible source representation and are shown in full.
        for it in items:
            raw = str(it.get("raw") or _item_name(it))
            cells = [c.strip() for c in raw.split("|")] if "|" in raw else [raw]
            rows.append({"line": it.get("line"), "cells": cells,
                         "kind": "work", "parsed": _public_item(it)})

    seen = {_line_key(r["line"]) for r in rows}
    for it in items:
        key = _line_key(it.get("line"))
        if key in seen:
            continue
        raw = str(it.get("raw") or _item_name(it))
        cells = [c.strip() for c in raw.split("|")] if "|" in raw else [raw]
        rows.append({"line": it.get("line"), "cells": cells,
                     "kind": "work", "parsed": _public_item(it)})
        seen.add(key)
    return rows


def _public_est(est):
    if not est:
        return None
    return {
        "source": est.get("source"),
        "declared_total": est.get("declared_total"),
        "currency": _currency(est),
        "object_info": est.get("object_info", {}),
        "layout_notes": est.get("layout_notes", []),
        "column_mapping": est.get("column_mapping", {}),
        "missing_columns": est.get("missing_columns", []),
        "has_separator_columns": bool(est.get("has_separator_columns")),
        "model": est.get("model", ""),
        "raw_rows": est.get("raw_rows", []),
        "rows": _table_rows(est),
        "items": [_public_item(it) for it in est.get("items", [])],
    }
