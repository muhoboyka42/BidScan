"""Estimate ingestion: tables (.csv/.xlsx) and photos via AI Vision.

The AI is a translator, never a calculator. For tables every numeric value is
reconciled against the original cells using the header mapping, so blank
separator columns and completely different layouts cannot shift the data.
Python in engine.py remains the single source of all figures.
"""
import ast
import base64
import csv
import difflib
import io
import json
import re
import statistics
import time
from pathlib import Path

import openpyxl
from openai import (APIConnectionError, APIError, AuthenticationError, BadRequestError,
                    NotFoundError, OpenAI, RateLimitError)

from config import AI_API_KEY, AI_BASE_URL, ALLOWED_IMAGE, ALLOWED_TABLE, REQUEST_TIMEOUT, TEXT_MODELS, VISION_MODELS
from ontology import TAGS, canonical_unit, guess_tag, normalize_text

_client_cache = None
_status_cache = {"time": 0.0, "value": None}
_model_cache = {"time": 0.0, "ids": [], "usable": [], "types": {}}

NAME_KW = ["наименован", "работ", "описани", "материал", "услуг", "вид",
           "name", "description", "work", "item", "material", "service", "title"]
QTY_KW = ["кол", "объем", "объём", "колич", "qty", "quantity", "volume"]
UNIT_KW = ["ед", "изм", "единиц", "unit", "uom", "measure"]
PRICE_KW = ["цена", "тариф", "стоимость за", "цена за", "расценк", "стоим",
            "price", "unit price", "rate", "tariff", "cost per", "cost/unit"]
AMOUNT_KW = ["сумм", "стоимост", "итог", "total", "sum", "line total", "amount",
             "grand total", "subtotal"]
PARAM_KEYS = ("floor_area", "ceiling_height", "rooms", "bathrooms", "perimeter", "wall_area")

# A cell gets one role. "Unit price" must map to price, not to unit.
ROLE_ORDER = (("price", PRICE_KW), ("amount", AMOUNT_KW), ("qty", QTY_KW),
              ("unit", UNIT_KW), ("name", NAME_KW))
FIELD_ROLE = {"qty": "qty", "unit": "unit", "unit_price": "price", "amount": "amount"}
_ROLE_SEQUENCE = ("name", "unit", "qty", "price", "amount")


class AIUnavailable(Exception):
    def __init__(self, reason, detail=""):
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


class NotAnEstimate(Exception):
    pass


class UnsupportedFileFormat(Exception):
    pass


def get_client():
    global _client_cache
    if _client_cache is None:
        _client_cache = OpenAI(api_key=AI_API_KEY, base_url=AI_BASE_URL,
                               timeout=REQUEST_TIMEOUT, max_retries=1)
    return _client_cache


def to_num(value):
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    s = str(value).strip().replace("\u00a0", " ").replace(" ", "")
    if not s or s in ("-", "—", "–"):
        return None
    s = re.sub(r"(?i)(rub|руб\.?|р\.|₽|usd|eur|€|£|\$)", "", s)
    match = re.match(r"^([-+]?\d+(?:[.,]\d+)?)", s)
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", "."))
    except ValueError:
        return None


_CURRENCY_PATTERNS = {
    "USD": re.compile(r"(?i)(\bUSD\b|\$)"),
    "EUR": re.compile(r"(?i)(\bEUR\b|€\s*\d|\d\s*€)"),
    "RUB": re.compile(r"(?i)(\bRUB\b|\bрубл[а-я]*\b|\bруб\.?\b|₽\s*\d|\d\s*₽)"),
}


def detect_currency(text):
    """Read the currency shown in the source; never convert values."""
    s = str(text or "")
    hits = []
    for code, pattern in _CURRENCY_PATTERNS.items():
        for match in pattern.finditer(s):
            context = s[max(0, match.start() - 8):match.end() + 8]
            # Excel references such as $D$2 are layout, not a currency sign.
            if re.search(r"\$[A-Z]{1,3}\$", context):
                continue
            hits.append((match.start(), code))
    if hits:
        return min(hits)[1]
    return "RUB"


_CELL_REF_RE = re.compile(r"\$?([A-Z]{1,3})\$?([1-9]\d*)")


def _column_number(letters):
    number = 0
    for char in letters.upper():
        number = number * 26 + (ord(char) - 64)
    return number - 1


def _column_letters(number):
    text = ""
    value = number + 1
    while value:
        value, rest = divmod(value - 1, 26)
        text = chr(65 + rest) + text
    return text


def _ref_value(grid, letters, row_text):
    row = int(row_text)
    col = _column_number(letters)
    if 1 <= row <= len(grid) and 0 <= col < len(grid[row - 1]):
        return to_num(grid[row - 1][col])
    return None


def _expand_sum_ranges(expr):
    """Turn SUM(A1:B2) into a plain addition before safe evaluation."""
    def replace(match):
        refs = []
        for part in match.group(1).split(","):
            part = part.strip()
            if ":" in part:
                start, end = part.split(":", 1)
                m1 = _CELL_REF_RE.fullmatch(start.replace("$", ""))
                m2 = _CELL_REF_RE.fullmatch(end.replace("$", ""))
                if not m1 or not m2:
                    return "0"
                c1, r1 = _column_number(m1.group(1)), int(m1.group(2))
                c2, r2 = _column_number(m2.group(1)), int(m2.group(2))
                for row in range(min(r1, r2), max(r1, r2) + 1):
                    for col in range(min(c1, c2), max(c1, c2) + 1):
                        refs.append(f"{_column_letters(col)}{row}")
            else:
                ref = _CELL_REF_RE.fullmatch(part.replace("$", ""))
                if ref:
                    refs.append(f"{_column_letters(_column_number(ref.group(1)))}{int(ref.group(2))}")
        return "(" + "+".join(refs) + ")" if refs else "0"

    return re.sub(r"(?i)\bSUM\(([^()]*)\)", replace, expr)


def _eval_excel_formula(formula, grid):
    """Read a formula cell deterministically; never guess from thin air."""
    expr = str(formula or "").strip()
    if not expr.startswith("="):
        return None
    expr = _expand_sum_ranges(expr[1:].replace(" ", ""))

    def replace_ref(match):
        value = _ref_value(grid, match.group(1), match.group(2))
        return repr(value) if value is not None else "0"

    expr = _CELL_REF_RE.sub(replace_ref, expr)
    expr = re.sub(r"(?i)\bROUND\(", "round(", expr)
    expr = re.sub(r"(?i)\bABS\(", "abs(", expr)
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Call,
               ast.Name, ast.Load, ast.Add, ast.Sub, ast.Mult, ast.Div,
               ast.USub, ast.UAdd)
    for node in ast.walk(tree):
        if not isinstance(node, allowed):
            return None
        if isinstance(node, ast.Call) and not (
                isinstance(node.func, ast.Name) and node.func.id in ("round", "abs")):
            return None
    try:
        value = eval(compile(tree, "<excel-formula>", "eval"),
                     {"__builtins__": {}}, {"round": round, "abs": abs})
    except Exception:
        return None
    return to_num(value)


def _detect_delimiter(text):
    sample = "\n".join(text.splitlines()[:12])
    counts = {d: sample.count(d) for d in (";", ",", "\t", "|")}
    best = max(counts, key=counts.get)
    return best if counts[best] > 0 else ";"


def read_table(data, filename):
    """Return (rows, meta). Row = {"line": int, "cells": [str, ...]}.

    Internal empty cells are deliberately preserved: a blank column between
    data columns is a layout feature, not a reason to shift every value.
    """
    ext = Path(filename).suffix.lower()
    rows = []
    if ext == ".csv":
        text = None
        for enc in ("utf-8-sig", "cp1251", "utf-8"):
            try:
                text = data.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise NotAnEstimate("Could not detect the text encoding.")
        delim = _detect_delimiter(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for i, cells in enumerate(reader, start=1):
            cells = [str(c).strip().strip('"') for c in cells]
            while cells and cells[-1] == "":
                cells.pop()
            rows.append({"line": i, "cells": cells})
        meta = {"format": "csv", "delimiter": delim}
    elif ext == ".xlsx":
        try:
            wb_values = openpyxl.load_workbook(io.BytesIO(data), read_only=True,
                                               data_only=True)
            wb_formulas = openpyxl.load_workbook(io.BytesIO(data), read_only=True,
                                                 data_only=False)
            ws_values = wb_values.active
            ws_formulas = wb_formulas.active
            grid = [["" if c is None else c for c in row]
                    for row in ws_values.iter_rows(values_only=True)]
            for i, row in enumerate(ws_formulas.iter_rows(values_only=True), start=1):
                source = grid[i - 1] if i <= len(grid) else []
                cells = []
                for ci, raw in enumerate(row):
                    value = source[ci] if ci < len(source) else None
                    if (value is None or value == "") and isinstance(raw, str) \
                            and raw.startswith("="):
                        value = _eval_excel_formula(raw, grid)
                        if value is not None and ci < len(source):
                            source[ci] = value
                    cells.append("" if value is None else str(value).strip())
                while cells and cells[-1] == "":
                    cells.pop()
                rows.append({"line": i, "cells": cells})
            wb_values.close()
            wb_formulas.close()
        except Exception as exc:
            raise NotAnEstimate(f"Could not read the XLSX file: {exc}")
        meta = {"format": "xlsx"}
    else:
        raise UnsupportedFileFormat(
            f"Unsupported file format ({ext or 'no extension'}). "
            "Supported formats: .xlsx, .csv, .png, .jpg, .jpeg, .webp."
        )
    if not rows:
        raise NotAnEstimate("The table is empty, so it does not look like an estimate.")
    return rows, meta


def _cell_role(cell):
    s = str(cell or "").lower()
    for role, keywords in ROLE_ORDER:
        if any(k in s for k in keywords):
            return role
    return None


def _find_header(rows):
    best = None
    for idx, row in enumerate(rows[:15]):
        mapping = {}
        for ci, cell in enumerate(row["cells"]):
            role = _cell_role(cell)
            if role:
                mapping.setdefault(role, ci)
        roles = set(mapping)
        score = len(roles)
        usable = ("qty" in roles and ("price" in roles or "amount" in roles)
                  and ("name" in roles or "unit" in roles or score >= 4))
        if usable and score >= 3:
            if best is None or (score, -idx) > (best[1], -best[0]):
                best = (idx, score, mapping)
    return best


def _is_total_row(cells):
    nonempty = [str(c).strip() for c in cells if str(c).strip()]
    if not nonempty:
        return False
    first = nonempty[0].lower()
    starts = ("итог", "всего", "сумма по", "grand total", "subtotal",
              "total amount", "total", "итого")
    if any(first == k or first.startswith(k) for k in starts):
        return True
    joined = " ".join(nonempty).lower()
    has_number = any(to_num(c) is not None for c in nonempty)
    return has_number and any(k in joined for k in ("grand total", "subtotal",
                                                    "всего по", "сумма по смете"))


def _norm_unit_cell(cell):
    s = str(cell or "").lower().strip()
    units = ["м2", "м²", "кв.м", "м3", "м³", "шт", "кг", "т", "п.м", "пог.м", "м",
             "компл", "усл", "л", "m2", "sqm", "pcs", "kg", "set", "l"]
    for u in units:
        if u in s:
            return u
    return s[:12] if s else ""


def tag_label_safe(tag):
    from ontology import tag_label
    return tag_label(tag)


_PARAM_PATTERNS = {
    "floor_area": r"(?:floor\s*area|area\s*of\s*(?:the\s*)?floor|net\s*area|gross\s*area|total\s*area|living\s*area|площад\w*\s*(?:пола|помещени|квартир|комнат)|общ\w*\s*площад\w*|area\s*=|s\s*=|s\s*п\s*=)",
    "ceiling_height": r"(?:ceiling\s*(?:height)?|room\s*height|height\s*of\s*(?:the\s*)?room|высота\s*(?:потолк|помещ)|h\s*=\s*)",
    "rooms": r"(?:number\s*of\s*rooms|rooms|жилых\s*комнат|комнат\w*)",
    "bathrooms": r"(?:bathrooms?|restrooms?|wc|toilets?|санузл\w*|ванн\w*|туалет\w*)",
    "perimeter": r"(?:perimeter|периметр|p\s*=\s*)",
    "wall_area": r"(?:wall\s*area|area\s*of\s*(?:the\s*)?walls|площад\w*\s*стен)",
}
_PARAM_RANGE = {
    "floor_area": (1, 100000), "ceiling_height": (1.5, 6), "rooms": (0, 100),
    "bathrooms": (0, 50), "perimeter": (1, 10000), "wall_area": (1, 100000),
}
_UNIT_IN_TEXT = r"(?:(?:m2|м2|sqm|sq\.m|m²|м²|кв\.м|m|м|kg|кг|l|л)[^\d]{0,6})?"


def _extract_from_text(text):
    found = {}
    for key, pattern in _PARAM_PATTERNS.items():
        haystack = text
        if key == "rooms":
            haystack = re.sub(r"bathrooms?|restrooms?|санузл\w*|ванн\w*|туалет\w*", " ",
                              haystack, flags=re.IGNORECASE)
        match = re.search(pattern + r"[^0-9]{0,24}" + _UNIT_IN_TEXT + r"([0-9]+(?:[.,][0-9]+)?)",
                          haystack, flags=re.IGNORECASE)
        if not match:
            continue
        number = to_num(match.group(1))
        low, high = _PARAM_RANGE[key]
        if number is not None and low <= number <= high:
            found[key] = round(number, 2)
    return found


def extract_object_info(rows, items=None):
    """Recover object dimensions from the estimate itself when the form is empty."""
    info = {}
    for index, row in enumerate(rows):
        cells = [str(c) for c in row["cells"]]
        joined = " | ".join(cells)
        for key, value in _extract_from_text(joined).items():
            info.setdefault(key, {"value": value, "evidence": joined[:180]})
        # Also handle a label in one cell and its value in the next cell.
        for i, cell in enumerate(cells[:-1]):
            for key, value in _extract_from_text(cell + " " + cells[i + 1]).items():
                info.setdefault(key, {"value": value, "evidence": joined[:180]})
        # Object cards often put the label and the number on separate rows.
        for ahead in rows[index + 1:index + 3]:
            combined = joined + " | " + " | ".join(str(c) for c in ahead["cells"])
            for key, value in _extract_from_text(combined).items():
                info.setdefault(key, {"value": value, "evidence": combined[:180]})

    if not info.get("floor_area") and items:
        candidates = []
        for item in items:
            if item.get("tag") in ("floor.screed", "floor.tile", "floor.laminate") \
                    and canonical_unit(item.get("unit")) == "m2" and item.get("qty"):
                candidates.append(float(item["qty"]))
        if candidates:
            value = round(statistics.median(candidates), 1)
            info["floor_area"] = {
                "value": value,
                "evidence": "Estimated from the quantity of floor work in the estimate.",
            }
    return info


def _layout_notes(rows, header, mapping):
    notes = []
    if not header:
        notes.append("No header row was found; column positions were read from the row values.")
        return notes
    idx = header[0]
    if idx > 0:
        notes.append(f"Skipped {idx} introductory row(s) above the table header.")
    return notes


def _fits(q, p, a):
    return a is not None and q is not None and p is not None and \
        abs(a - q * p) <= max(1.0, abs(a) * 0.02)


def _mapping_variants(mapping, compact_mapping, separators):
    """Candidate column maps for tables with blank separator columns.

    A separator column may be present in the header but omitted in a data
    row (or the other way round). Trying every kept/removed combination lets
    the row be read without turning a layout feature into a finding.
    """
    variants = []
    seen = set()

    def add(candidate):
        positions = list(candidate.values())
        if len(positions) != len(set(positions)):
            return
        key = tuple(sorted((role, ci) for role, ci in candidate.items()))
        if key not in seen:
            seen.add(key)
            variants.append(dict(candidate))

    add(mapping)
    if compact_mapping:
        add(compact_mapping)
    if separators and len(separators) <= 6 and mapping:
        for mask in range(1 << len(separators)):
            dropped = [s for i, s in enumerate(separators) if mask & (1 << i)]
            shifted = {}
            for role, ci in mapping.items():
                shifted[role] = ci - sum(1 for s in dropped if s < ci)
            add(shifted)
    return variants


def _expand_variants(base_variants, max_shift=3):
    """Allow a blank column to appear before any later column in a data row.

    A single extra empty cell before, for example, the Amount column moves
    Amount one position right while Quantity and Price stay where they were.
    Shifting the matching suffix of the header roles covers that case (and
    the reverse one) without deriving any value that is not in the source.
    """
    variants = []
    seen = set()

    def add(candidate):
        positions = list(candidate.values())
        if len(positions) != len(set(positions)):
            return
        key = tuple(sorted((role, ci) for role, ci in candidate.items()))
        if key not in seen:
            seen.add(key)
            variants.append(dict(candidate))

    for base in base_variants:
        add(base)
        active = [role for role in _ROLE_SEQUENCE if role in base]
        for start in range(len(active)):
            for delta in range(1, max_shift + 1):
                for sign in (1, -1):
                    candidate = dict(base)
                    for role in active[start:]:
                        ci = candidate[role] + sign * delta
                        if ci < 0 or ci > 40:
                            break
                        candidate[role] = ci
                    else:
                        add(candidate)
    return variants[:2000]


def _fields_for_mapping(cells, active):
    def mapped(role):
        ci = active.get(role)
        return cells[ci] if ci is not None and 0 <= ci < len(cells) else ""

    qty = to_num(mapped("qty")) if "qty" in active else None
    unit = _norm_unit_cell(mapped("unit")) if "unit" in active else ""
    price = to_num(mapped("price")) if "price" in active else None
    amount = to_num(mapped("amount")) if "amount" in active else None
    name = str(mapped("name")).strip() if "name" in active else ""

    if not name and "name" not in active:
        numeric_idx = {i for i, c in enumerate(cells) if to_num(c) is not None}
        candidates = [str(c).strip() for i, c in enumerate(cells)
                      if i not in numeric_idx and not _cell_role(c) and str(c).strip()]
        if candidates:
            name = max(candidates, key=len)
    return {"qty": qty, "unit": unit, "unit_price": price, "amount": amount,
            "name": name}


def _field_score(fields):
    """Prefer the mapping that makes semantic sense, not just any numbers."""
    score = 0
    if fields["name"]:
        score += 1 if to_num(fields["name"]) is None else -1
    if fields["unit"]:
        score += 1 if to_num(fields["unit"]) is None else -1
    for key in ("qty", "unit_price", "amount"):
        if fields[key] is not None:
            score += 1
    if fields["qty"] is not None and fields["unit_price"] is not None and \
            fields["amount"] is not None:
        score += 2
        score += 5 if _fits(fields["qty"], fields["unit_price"], fields["amount"]) else -1
    return score


def _mapping_distance(active, reference):
    """Small penalty for moving columns away from the header positions."""
    return sum(abs(active[role] - ci) for role, ci in reference.items()
               if role in active)


def _fields_from_row(cells, mapping, header_width=0, compact_mapping=None,
                     compact_width=0, candidate_mappings=None):
    """Read fields by semantic column role. Empty mapped cells stay empty.

    Blank separator columns are a layout feature. Every plausible mapping is
    scored, so a row does not become a finding only because a separator was
    present in the header but omitted in the data (or vice versa).
    """
    if not mapping:
        uncertain = False
        fields = _fields_for_mapping(cells, {})

        # Rows without a header often start with a line number. Drop only a
        # numeric FIRST cell; a numeric later in the row is a real value.
        pairs = [(i, to_num(c)) for i, c in enumerate(cells) if to_num(c) is not None]
        if pairs and pairs[0][0] == 0 and pairs[0][1] == int(pairs[0][1]) \
                and pairs[0][1] < 1000 and len(cells) > 1:
            pairs = pairs[1:]
        values = [v for _, v in pairs]
        if len(values) >= 3:
            fields.update(qty=values[-3], unit_price=values[-2], amount=values[-1])
            uncertain = not _fits(values[-3], values[-2], values[-1])
        elif len(values) == 2:
            fields.update(qty=values[0], unit_price=values[1], amount=None)
            uncertain = True
        if _fits(fields["qty"], fields["unit_price"], fields["amount"]):
            uncertain = False
        fields["uncertain"] = uncertain
        return fields

    candidates = candidate_mappings or [mapping]
    best, best_score = None, None
    for active in candidates:
        fields = _fields_for_mapping(cells, active)
        score = _field_score(fields) - 0.12 * _mapping_distance(active, mapping)
        if best is None or score > best_score:
            best, best_score = fields, score
    # A recovered amount still has to come from an original cell; no value is
    # calculated here. The lowest score only means the row needs a question.
    best["uncertain"] = best_score < 2
    return best


def fallback_parse(rows, meta):
    """Deterministic parser: also the authority for numbers in AI parsing."""
    header = _find_header(rows)
    mapping = header[2] if header else {}
    header_cells = rows[header[0]]["cells"] if header else []
    header_width = len(header_cells) if header else 0
    compact_mapping, compact_width = {}, 0
    separators = []
    if header:
        active = [i for i, c in enumerate(header_cells) if str(c).strip()]
        separators = [i for i, c in enumerate(header_cells) if not str(c).strip()]
        compact_width = len(active)
        positions = {original: pos for pos, original in enumerate(active)}
        compact_mapping = {role: positions[ci] for role, ci in mapping.items() if ci in positions}
    candidates = _expand_variants(_mapping_variants(mapping, compact_mapping, separators))
    items = []
    declared_total = None
    start = (header[0] + 1) if header else 0

    for row in rows[start:]:
        cells = row["cells"]
        if not " ".join(cells).strip():
            continue
        if _is_total_row(cells):
            numbers = [to_num(c) for c in cells]
            numbers = [n for n in numbers if n is not None]
            if numbers:
                declared_total = max(numbers)
            continue
        fields = _fields_from_row(cells, mapping, header_width,
                                  compact_mapping, compact_width, candidates)
        if not fields["name"] and all(fields[k] is None for k in ("qty", "unit_price", "amount")):
            continue
        tag = guess_tag(fields["name"] or " ".join(cells))
        items.append({
            "line": row["line"],
            "raw": " | ".join(cells)[:400],
            "name": fields["name"],
            "display_name": fields["name"] or tag_label_safe(tag),
            "tag": tag,
            "qty": fields["qty"],
            "unit": fields["unit"],
            "unit_price": fields["unit_price"],
            "amount": fields["amount"],
            "coefficient": None,
            "note": "",
            "parse_uncertain": fields["uncertain"],
        })

    substantial = [i for i in items if any(i.get(k) is not None
                                           for k in ("qty", "unit_price", "amount"))]
    if len(substantial) < 2:
        raise NotAnEstimate("Fewer than two work lines with numbers were found; this does not look like an estimate.")

    field_by_role = {"name": "name", "qty": "qty", "unit": "unit",
                     "price": "unit_price", "amount": "amount"}
    missing_columns = [role for role, field in field_by_role.items()
                       if role not in mapping and all(not it.get(field) for it in items)]

    return {
        "items": items,
        "declared_total": declared_total,
        "currency": detect_currency(" ".join(c for row in rows for c in row["cells"])),
        "source": "fallback",
        "raw_rows": rows,
        "format": meta.get("format", ""),
        "object_info": extract_object_info(rows, items),
        "layout_notes": _layout_notes(rows, header, mapping),
        "column_mapping": mapping,
        "compact_mapping": compact_mapping,
        "compact_width": compact_width,
        "header_width": header_width,
        "has_separator_columns": bool(separators),
        "missing_columns": missing_columns,
        "model": "",
    }


def _model_catalog():
    """List models available on the configured key, refreshed every 5 minutes."""
    now = time.time()
    if _model_cache["ids"] and now - _model_cache["time"] < 300:
        return _model_cache["ids"], _model_cache["usable"], _model_cache["types"]
    models = get_client().models.list(timeout=8)
    ids = [m.id for m in models.data]
    types = {m.id: str(getattr(m, "ark_type", "") or "").lower() for m in models.data}
    usable = [m.id for m in models.data
              if types.get(m.id) in ("causal_lm", "multimodal", "chat", "image_text")]
    _model_cache.update({"time": now, "ids": ids, "usable": usable, "types": types})
    return ids, usable, types


def _model_weight(model_id, vision, types):
    name = str(model_id).lower()
    weight = 0
    if "claude" in name:
        weight += 1000
        if "4.6" in name or "sonnet-4" in name or "sonnet4" in name:
            weight += 300
    elif "qwen3.6" in name:
        weight += 700
    elif "qwen3.5-122b" in name:
        weight += 680
    elif "qwen3.8" in name:
        weight += 650
    elif "qwen3.5" in name:
        weight += 450
    elif "bielik" in name:
        weight += 200
    if vision:
        if "vision" in name or "multimodal" in types.get(model_id, ""):
            weight += 120
        if "bge" in name or "whisper" in name or "embedding" in name:
            weight -= 1000
    return weight


def preferred_models(vision=False):
    """Rank configured and discovered models; Claude wins whenever available."""
    try:
        ids, usable, types = _model_catalog()
    except Exception:
        configured = VISION_MODELS if vision else TEXT_MODELS
        return list(configured)
    pool = set(usable or ids)
    configured = VISION_MODELS if vision else TEXT_MODELS
    candidates = set(configured) | pool
    ranked = sorted((m for m in candidates if m in pool),
                    key=lambda m: (-_model_weight(m, vision, types), configured.index(m)
                                   if m in configured else 999, m))
    return ranked or list(configured)


def check_ai_status():
    """Validate the key and list usable models. Cache for 5 minutes."""
    if not AI_API_KEY:
        return {"available": False, "reason": "no_key",
                "message": "No AI key configured in .env. Local arithmetic check is active."}
    now = time.time()
    if _status_cache["value"] and now - _status_cache["time"] < 300:
        return _status_cache["value"]
    result = {"available": False, "reason": "", "message": "", "models": [], "model": ""}
    try:
        ids, usable, types = _model_catalog()
        ranked = preferred_models()
        result["models"] = ids
        if usable:
            chosen = ranked[0] if ranked else usable[0]
            result = {"available": True, "reason": "ok", "models": ids,
                      "model": chosen,
                      "message": f"AI check is active ({chosen})"}
        else:
            result.update(reason="no_models", message="AI is reachable but no chat model is listed.")
    except AuthenticationError:
        result.update(reason="invalid_key", message="The AI key was rejected. Local arithmetic check is active.")
    except (APIConnectionError, APIError):
        result.update(reason="network", message="AI is unreachable. Local arithmetic check is active.")
    except Exception as exc:
        result.update(reason=exc.__class__.__name__, message="AI is unavailable. Local arithmetic check is active.")
    _status_cache.update({"time": now, "value": result})
    return result


def _prepare_messages(messages, image_data):
    if not image_data:
        return messages
    b64 = base64.b64encode(image_data).decode("ascii")
    mime = "image/jpeg"
    if image_data[:8].startswith(b"\x89PNG"):
        mime = "image/png"
    elif image_data[:4] == b"RIFF":
        mime = "image/webp"
    prepared = []
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], str):
            prepared.append({"role": "user", "content": [
                {"type": "text", "text": m["content"]},
                {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
            ]})
        else:
            prepared.append(m)
    return prepared


def call_ai(messages, image_data=None, vision=False):
    """Return (response_text, model_id), trying the best available models."""
    if not AI_API_KEY:
        raise AIUnavailable("no_key")
    models = preferred_models(vision=vision)
    prepared = _prepare_messages(messages, image_data)
    last = "model_not_found"
    for model in models:
        for use_format in (True, False):
            kwargs = {"model": model, "messages": prepared, "temperature": 0, "max_tokens": 4096}
            if use_format:
                kwargs["response_format"] = {"type": "json_object"}
            try:
                response = get_client().chat.completions.create(**kwargs)
                content = response.choices[0].message.content
                if not content:
                    raise AIUnavailable("empty_response")
                return content, model
            except BadRequestError as exc:
                if use_format and "response_format" in str(exc).lower():
                    continue
                last = f"bad_request: {str(exc)[:160]}"
                break
            except NotFoundError:
                last = f"model_not_found: {model}"
                break
            except AuthenticationError:
                raise AIUnavailable("invalid_key")
            except RateLimitError:
                last = "rate_limit"
                break
            except APIError as exc:
                last = f"api_error: {str(exc)[:160]}"
                break
    raise AIUnavailable(last)


def _system_prompt():
    tags = ", ".join(TAGS.keys())
    return (
        "You are a parser of construction estimates. Convert the source into strict JSON only. "
        "NEVER calculate amounts, never judge overpayment, never invent numbers. "
        "If a value is absent in the source, output null. Include every work/material line, "
        "even when one or more cells are empty. Identify columns by their header meaning and "
        "cell index, never by a fixed position: columns may be shifted, renamed, or separated "
        "by blank columns, and the two estimates may use completely different layouts. "
        "Do NOT put summary rows such as Total/Subtotal/Itogo into 'items'; return their value "
        "as 'declared_total'. Do NOT derive a missing price from quantity and amount - leave it null. "
        "Blank columns between value columns are a normal layout feature: never describe them "
        "as missing data, an error or a problem, and do not add a note about them. "
        "Read the currency symbol or code from the source and put it in 'currency' as RUB, USD or "
        "EUR; if none is shown, use RUB. Never convert values between currencies. "
        "Use the original source row number for 'line'. Write 'name' as a short English work label; "
        "keep 'raw' as the original line text. Choose 'tag' only from this list: " + tags + ". "
        "Also extract object data if the source mentions floor area, ceiling height, number of "
        "rooms, bathrooms, perimeter or wall area. Use the English keys floor_area, "
        "ceiling_height, rooms, bathrooms, perimeter, wall_area; add a short 'evidence' string "
        "for each found value. Return ONLY one JSON object, without markdown, in this schema: "
        '{"is_estimate": true, "declared_total": 123456, "currency": "USD", '
        '"object_info": {"floor_area": {"value": 50, "evidence": "..."}}, '
        '"column_mapping": {"name": 1, "qty": 3, "unit": 2, "price": 4, "amount": 5}, '
        '"layout_notes": ["Header row at line 3 defines column meaning"], '
        '"items": [{"line": 1, "raw": "original row", "name": "Wall putty", '
        '"tag": "finishing.putty.walls", "qty": 48, "unit": "m2", "unit_price": 380, '
        '"amount": 18240, "coefficient": null, "note": ""}]}. '
        'If the document is not an estimate, return {"is_estimate": false, "reason": "why"}.'
    )


def _extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AIUnavailable("bad_response", "No JSON object in the AI response.")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AIUnavailable("bad_response", str(exc)[:160])


def _clean_object_info(raw):
    result = {}
    if not isinstance(raw, dict):
        return result
    for key in PARAM_KEYS:
        entry = raw.get(key)
        value = None
        evidence = ""
        if isinstance(entry, dict):
            value = to_num(entry.get("value"))
            evidence = str(entry.get("evidence") or "")[:180]
        else:
            value = to_num(entry)
        low, high = _PARAM_RANGE[key]
        if value is not None and low <= value <= high:
            result[key] = {"value": round(value, 2), "evidence": evidence}
    return result


def _clean_ai_items(data):
    items = []
    for raw_item in data.get("items", []) or []:
        if not isinstance(raw_item, dict):
            continue
        raw = str(raw_item.get("raw") or raw_item.get("name") or "")[:400]
        name = str(raw_item.get("name") or "").strip()
        if _is_total_row(raw.replace("|", " ").split()) or \
                re.search(r"\b(total|subtotal|итого|всего)\b", name, re.IGNORECASE):
            continue
        tag = raw_item.get("tag") or guess_tag(name)
        if tag not in TAGS:
            tag = "other"
        line = to_num(raw_item.get("line"))
        items.append({
            "line": int(line) if line else len(items) + 1,
            "raw": raw,
            "name": name,
            "display_name": name or tag_label_safe(tag),
            "tag": tag,
            "qty": to_num(raw_item.get("qty")),
            "unit": str(raw_item.get("unit") or ""),
            "unit_price": to_num(raw_item.get("unit_price")),
            "amount": to_num(raw_item.get("amount")),
            "coefficient": to_num(raw_item.get("coefficient")),
            "note": str(raw_item.get("note") or ""),
        })
    return items


def _raw_similarity(a, b):
    return difflib.SequenceMatcher(None, normalize_text(a), normalize_text(b)).ratio()


def _reconcile_items(det, ai_items):
    """AI supplies names/tags; source cells supply every table number."""
    if not det:
        return ai_items
    items, used = [], set()
    for ai in ai_items:
        best, best_score = None, 0.0
        for candidate in det["items"]:
            line = int(candidate["line"])
            if line in used:
                continue
            raw_score = _raw_similarity(candidate["raw"], ai["raw"])
            label = candidate.get("name") or candidate.get("display_name") or ""
            name_score = _raw_similarity(label, ai["name"]) if ai["name"] else 0.0
            score = max(raw_score, name_score * 0.9)
            # A matching source line number is only a hint, not a deciding factor: some
            # models number items 1..N instead of using the source row number.
            if line == int(ai["line"]):
                score += 0.02
            if score > best_score:
                best, best_score = candidate, score
        if best is None or best_score < 0.78:
            # An AI line that cannot be tied to an original cell is discarded:
            # it would otherwise invent figures that are not in the estimate.
            continue
        line = int(best["line"])
        used.add(line)
        merged = dict(best)
        # The source name cell stays authoritative too. An empty name is a
        # table deficiency and must remain visible to the user.
        merged["display_name"] = ai["name"] or best.get("display_name") or \
            best.get("name") or tag_label_safe(best.get("tag", "other"))
        if ai["tag"] in TAGS:
            merged["tag"] = ai["tag"]
        if ai["note"]:
            merged["note"] = ai["note"]
        if ai["coefficient"] is not None:
            merged["coefficient"] = ai["coefficient"]
        # All numbers come from the original cells, including empty cells.
        for field in FIELD_ROLE:
            merged[field] = best[field]
        merged["raw"] = best["raw"] or ai["raw"]
        items.append(merged)

    for source in det["items"]:
        if int(source["line"]) not in used:
            items.append(source)
    items.sort(key=lambda x: int(x["line"]))
    return items


def _looks_like_estimate(items, declared_total):
    numeric = sum(1 for i in items if any(i.get(k) is not None
                                          for k in ("qty", "unit_price", "amount")))
    return (len(items) >= 2 and numeric >= 2) or bool(items) and declared_total is not None


_BLANK_COLUMN_NOTE = re.compile(r"blank|empty|unnamed|separator", re.IGNORECASE)


def _keep_layout_note(note):
    text = str(note or "").strip()
    return bool(text) and not _BLANK_COLUMN_NOTE.search(text)


def llm_parse(rows=None, image_data=None, vision=False, fallback=None):
    if vision:
        user = ("This is a photo/screenshot of an estimate. Read every row and return JSON using the schema. "
                "'line' is the row number from top to bottom, 'raw' is the recognised text of that row. "
                "Do not calculate anything. Mark missing cells as null instead of guessing. "
                "Do not include the Total row in items. If you see object dimensions above the table, "
                "put them into object_info.")
    else:
        user = ("Estimate rows as JSON (each cell keeps its original index; empty cells are intentional):\n"
                + json.dumps([{"line": r["line"], "cells": r["cells"]} for r in rows[:150]],
                             ensure_ascii=False))

    content, model = call_ai([
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": user},
    ], image_data=image_data, vision=vision)
    data = _extract_json(content)

    if not data.get("is_estimate", False):
        raise NotAnEstimate(data.get("reason") or "The AI did not recognise an estimate in this file.")

    ai_items = _clean_ai_items(data)
    items = _reconcile_items(fallback, ai_items) if rows else ai_items
    declared_total = to_num(data.get("declared_total"))
    if fallback and fallback.get("declared_total") is not None:
        declared_total = fallback["declared_total"]
    source_currency = detect_currency(" ".join(str(i.get("raw") or "")
                                               for i in ai_items))
    currency = (fallback or {}).get("currency") or source_currency
    if vision and str(data.get("currency") or "").upper() in _CURRENCY_PATTERNS:
        currency = str(data["currency"]).upper()
    if not _looks_like_estimate(items, declared_total):
        raise NotAnEstimate("Not enough work lines with numbers were recognised.")

    ai_info = _clean_object_info(data.get("object_info"))
    if fallback and rows:
        object_info = dict(fallback.get("object_info") or {})
        for key, found in ai_info.items():
            object_info.setdefault(key, found)
    else:
        object_info = ai_info

    notes = [str(n) for n in (data.get("layout_notes") or []) if _keep_layout_note(n)][:5]
    if fallback:
        for note in fallback.get("layout_notes") or []:
            if _keep_layout_note(note) and note not in notes:
                notes.append(note)
    mapping = {str(k): int(v) for k, v in (data.get("column_mapping") or {}).items()
               if str(k) in ("name", "qty", "unit", "price", "amount") and isinstance(v, int)}
    if fallback and fallback.get("column_mapping"):
        mapping = fallback["column_mapping"]

    return {
        "items": items,
        "declared_total": declared_total,
        "currency": currency,
        "source": "vision" if vision else "llm",
        "raw_rows": rows or [],
        "format": "image" if vision else (fallback or {}).get("format", "unknown"),
        "object_info": object_info,
        "layout_notes": notes,
        "column_mapping": mapping,
        "missing_columns": (fallback or {}).get("missing_columns", []),
        "has_separator_columns": bool((fallback or {}).get("has_separator_columns")),
        "model": model,
    }


def parse_estimate(data, filename, use_ai=True):
    """Return (structured, warnings). Tables still work locally if AI fails."""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_TABLE | ALLOWED_IMAGE:
        shown = ext or "no extension"
        raise UnsupportedFileFormat(
            f"File format '{shown}' is not supported. "
            "Supported formats: .xlsx, .csv, .png, .jpg, .jpeg, .webp."
        )
    warnings = []
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        if not use_ai or not AI_API_KEY:
            raise AIUnavailable("vision_required",
                                "Photos need a working AI Vision key. Please upload .xlsx or .csv.")
        try:
            return llm_parse(image_data=data, vision=True), warnings
        except NotAnEstimate:
            raise
        except AIUnavailable as exc:
            raise AIUnavailable("vision_required",
                                f"Vision is unavailable ({exc.reason}). Upload an .xlsx or .csv file.")

    rows, meta = read_table(data, filename)
    fallback = None
    fallback_error = None
    try:
        fallback = fallback_parse(rows, meta)
    except NotAnEstimate as exc:
        fallback_error = exc

    if use_ai and AI_API_KEY:
        try:
            parsed = llm_parse(rows=rows, fallback=fallback)
            parsed["format"] = meta.get("format", "csv")
            return parsed, warnings
        except NotAnEstimate:
            raise
        except AIUnavailable as exc:
            warnings.append(f"AI unavailable ({exc.reason}). Local arithmetic check is active.")
    elif not AI_API_KEY:
        warnings.append("No AI key configured. Local arithmetic check is active.")

    if fallback is None:
        raise fallback_error or NotAnEstimate("The table could not be read.")
    return fallback, warnings
