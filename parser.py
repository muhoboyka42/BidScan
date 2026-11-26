"""Estimate ingestion: tables (.csv/.txt/.xlsx) and photos via AI Vision.

The AI only converts source text into structured JSON. It never calculates
money. Python in engine.py is the single source of all figures.
"""
import base64
import csv
import io
import json
import re
import statistics
import time
from pathlib import Path

import openpyxl
from openai import (APIConnectionError, APIError, AuthenticationError, BadRequestError,
                    NotFoundError, OpenAI, RateLimitError)

from config import AI_API_KEY, AI_BASE_URL, REQUEST_TIMEOUT, TEXT_MODELS, VISION_MODELS
from ontology import TAGS, canonical_unit, guess_tag

_client_cache = None
_status_cache = {"time": 0.0, "value": None}

NAME_KW = ["наименован", "работ", "описани", "материал", "услуг", "вид",
           "name", "description", "work", "item", "material", "service", "title"]
QTY_KW = ["кол", "объем", "объём", "колич", "qty", "quantity", "volume"]
UNIT_KW = ["ед", "изм", "единиц", "unit", "uom", "measure"]
PRICE_KW = ["цена", "тариф", "стоимость за", "цена за", "расценк",
            "price", "unit price", "rate", "tariff"]
AMOUNT_KW = ["сумм", "стоимост", "итог", "total", "sum", "line total", "amount"]
PARAM_KEYS = ("floor_area", "ceiling_height", "rooms", "bathrooms", "perimeter", "wall_area")


class AIUnavailable(Exception):
    def __init__(self, reason, detail=""):
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


class NotAnEstimate(Exception):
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
    s = str(value).strip()
    if not s:
        return None
    s = (s.replace("\u00a0", " ").replace(" ", "")
         .replace("₽", "").replace("руб.", "").replace("руб", "")
         .replace("р.", "").replace("RUB", "").replace(" rub", ""))
    s = s.replace(",", ".")
    if s.count(".") > 1:
        parts = s.split(".")
        s = "".join(parts[:-1]) + "." + parts[-1]
    s = s.replace("-", "").replace("—", "")
    try:
        return float(s)
    except ValueError:
        return None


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
    if ext in (".csv", ".txt"):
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
            if any(cells):
                rows.append({"line": i, "cells": cells})
        meta = {"format": "csv", "delimiter": delim}
    elif ext == ".xlsx":
        try:
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb.active
            for i, row in enumerate(ws.iter_rows(values_only=True), start=1):
                cells = ["" if c is None else str(c).strip() for c in row]
                while cells and cells[-1] == "":
                    cells.pop()
                if any(cells):
                    rows.append({"line": i, "cells": cells})
            wb.close()
        except Exception as exc:
            raise NotAnEstimate(f"Could not read the XLSX file: {exc}")
        meta = {"format": "xlsx"}
    else:
        raise NotAnEstimate(f"Unsupported file type: {ext}")
    if not rows:
        raise NotAnEstimate("The table is empty, so it does not look like an estimate.")
    return rows, meta


def _role_hits(cell):
    s = cell.lower()
    roles = set()
    if any(k in s for k in PRICE_KW):
        roles.add("price")
    elif any(k in s for k in AMOUNT_KW):
        roles.add("amount")
    if any(k in s for k in QTY_KW):
        roles.add("qty")
    if any(k in s for k in UNIT_KW):
        roles.add("unit")
    if any(k in s for k in NAME_KW):
        roles.add("name")
    return roles


def _find_header(rows):
    best = None
    for idx, row in enumerate(rows[:12]):
        mapping = {}
        for ci, cell in enumerate(row["cells"]):
            for role in _role_hits(cell):
                mapping.setdefault(role, ci)
        roles = set(mapping)
        score = len(roles)
        if score >= 3 and "qty" in roles and ("price" in roles or "amount" in roles) \
                and ("name" in roles or score >= 4):
            if best is None or score > best[1]:
                best = (idx, score, mapping)
    return best


def _is_total_row(cells):
    joined = " ".join(cells).lower()
    keywords = ("итого", "всего по", "сумма по смете", "grand total", "total amount",
                "line total", "subtotal", "total")
    return any(k in joined for k in keywords) and "наименован" not in joined and "name" not in joined[:20]


def _norm_unit_cell(cell):
    s = str(cell).lower().strip()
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
    "floor_area": r"(?:floor\s*area|area\s*of\s*(?:the\s*)?floor|net\s*area|gross\s*area|total\s*area|living\s*area|площад\w*\s*(?:пола|помещени|квартир|комнат)|общ\w*\s*площад\w*|s\s*п\s*=)",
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
            # "bathrooms" must not be counted as "rooms".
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
    for row in rows:
        joined = " | ".join(str(c) for c in row["cells"])
        for key, value in _extract_from_text(joined).items():
            info.setdefault(key, {"value": value, "evidence": joined[:180]})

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
        notes.append("No reliable header row was found; columns were inferred from row values.")
        return notes
    idx = header[0]
    used = sorted(mapping.values())
    gaps = [ci for ci in range(min(used), max(used) + 1) if ci not in used]
    if gaps:
        notes.append(f"Ignored {len(gaps)} empty/unnamed column(s) between header columns; "
                     "values were mapped by header names, not by position.")
    if idx > 0:
        notes.append(f"Skipped {idx} introductory row(s) above the table header.")
    return notes


def fallback_parse(rows, meta):
    """Deterministic parser used when the AI API is unavailable."""
    header = _find_header(rows)
    mapping = header[2] if header else {}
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

        if mapping:
            def cell_for(role):
                ci = mapping.get(role)
                return cells[ci] if ci is not None and ci < len(cells) else ""

            name = cell_for("name")
            qty = to_num(cell_for("qty"))
            unit = _norm_unit_cell(cell_for("unit"))
            price = to_num(cell_for("price"))
            amount = to_num(cell_for("amount"))
            # A header found by role may still miss one role in a differently
            # shaped table: fall back to the last numeric cells for that field.
            if price is None and amount is None:
                numeric = [to_num(c) for c in cells]
                numeric = [n for n in numeric if n is not None]
                if len(numeric) >= 2:
                    price, amount = numeric[-2], numeric[-1]
        else:
            numeric_idx = [i for i, c in enumerate(cells) if to_num(c) is not None]
            if len(numeric_idx) < 2:
                continue
            qty = to_num(cells[numeric_idx[-3]]) if len(numeric_idx) >= 3 else None
            price = to_num(cells[numeric_idx[-2]])
            amount = to_num(cells[numeric_idx[-1]])
            name = ""
            for c in cells[:numeric_idx[0]]:
                if len(c) > len(name) and not _role_hits(c):
                    name = c
            unit_candidates = [c for c in cells[:numeric_idx[0]] if c and c != name]
            unit = _norm_unit_cell(unit_candidates[0]) if unit_candidates else ""

        if not name and qty is None and price is None and amount is None:
            continue
        tag = guess_tag(name or " ".join(cells))
        items.append({
            "line": row["line"],
            "raw": " | ".join(cells)[:400],
            "name": name or tag_label_safe(tag),
            "tag": tag,
            "qty": qty,
            "unit": unit,
            "unit_price": price,
            "amount": amount,
            "coefficient": None,
            "note": "",
        })

    substantial = [i for i in items if any(i.get(k) is not None
                                           for k in ("qty", "unit_price", "amount"))]
    if len(substantial) < 2:
        raise NotAnEstimate("Fewer than two work lines with numbers were found; this does not look like an estimate.")

    return {
        "items": items,
        "declared_total": declared_total,
        "parse_confidence": 0.72 if header else 0.55,
        "source": "fallback",
        "raw_rows": rows,
        "format": meta.get("format", ""),
        "object_info": extract_object_info(rows, items),
        "layout_notes": _layout_notes(rows, header, mapping),
        "column_mapping": mapping,
    }


def check_ai_status():
    """Validate the key and list usable models. Cache for 5 minutes."""
    if not AI_API_KEY:
        return {"available": False, "reason": "no_key",
                "message": "No AI key configured in .env. Local arithmetic check is active."}
    now = time.time()
    if _status_cache["value"] and now - _status_cache["time"] < 300:
        return _status_cache["value"]
    result = {"available": False, "reason": "", "message": "", "models": []}
    try:
        models = get_client().models.list(timeout=8)
        ids = [m.id for m in models.data]
        usable = [m.id for m in models.data
                  if getattr(m, "ark_type", "") in ("causal_lm", "multimodal")]
        result["models"] = ids
        if usable:
            chosen = next((m for m in TEXT_MODELS if m in ids), usable[0])
            result = {"available": True, "reason": "ok", "models": ids,
                      "message": f"AI check is active ({chosen})"}
        else:
            result.update(reason="no_models", message="AI is reachable but no compatible model is listed.")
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
    if not AI_API_KEY:
        raise AIUnavailable("no_key")
    models = VISION_MODELS if vision else TEXT_MODELS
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
                return content
            except BadRequestError as exc:
                if use_format and "response_format" in str(exc).lower():
                    continue
                raise AIUnavailable("bad_request", str(exc)[:200])
            except NotFoundError:
                last = f"model_not_found: {model}"
                break
            except AuthenticationError:
                raise AIUnavailable("invalid_key")
            except RateLimitError:
                raise AIUnavailable("rate_limit")
            except APIError as exc:
                raise AIUnavailable("api_error", str(exc)[:200])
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
        "Write 'name' as a short English work label; keep 'raw' as the original line text. "
        "Choose 'tag' only from this list: " + tags + ". "
        "Also extract object data if the source mentions floor area, ceiling height, number of "
        "rooms, bathrooms, perimeter or wall area. Use the English keys floor_area, "
        "ceiling_height, rooms, bathrooms, perimeter, wall_area; add a short 'evidence' string "
        "for each found value. Return ONLY one JSON object, without markdown, in this schema: "
        '{"is_estimate": true, "declared_total": 123456, "parse_confidence": 0.9, '
        '"object_info": {"floor_area": {"value": 50, "evidence": "..."}}, '
        '"column_mapping": {"name": 1, "qty": 3, "unit": 2, "price": 4, "amount": 5}, '
        '"layout_notes": ["blank column ignored"], '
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


def _looks_like_estimate(items, declared_total):
    numeric = sum(1 for i in items if any(i.get(k) is not None
                                          for k in ("qty", "unit_price", "amount")))
    return len(items) >= 2 and numeric >= 2 or bool(items) and declared_total is not None


def llm_parse(rows=None, image_data=None, vision=False):
    if vision:
        user = ("This is a photo/screenshot of an estimate. Read every row and return JSON using the schema. "
                "'line' is the row number from top to bottom, 'raw' is the recognised text of that row. "
                "Do not calculate anything. Mark missing cells as null instead of guessing. "
                "If you see object dimensions above the table, put them into object_info.")
    else:
        user = ("Estimate rows as JSON (each cell keeps its original index; empty cells are intentional):\n"
                + json.dumps([{"line": r["line"], "cells": r["cells"]} for r in rows[:150]],
                             ensure_ascii=False))

    content = call_ai([
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": user},
    ], image_data=image_data, vision=vision)
    data = _extract_json(content)

    if not data.get("is_estimate", False):
        raise NotAnEstimate(data.get("reason") or "The AI did not recognise an estimate in this file.")

    items = []
    for raw_item in data.get("items", []) or []:
        tag = raw_item.get("tag") or guess_tag(raw_item.get("name"))
        if tag not in TAGS:
            tag = "other"
        items.append({
            "line": to_num(raw_item.get("line")) or len(items) + 1,
            "raw": str(raw_item.get("raw") or raw_item.get("name") or "")[:400],
            "name": str(raw_item.get("name") or tag_label_safe(tag)),
            "tag": tag,
            "qty": to_num(raw_item.get("qty")),
            "unit": str(raw_item.get("unit") or ""),
            "unit_price": to_num(raw_item.get("unit_price")),
            "amount": to_num(raw_item.get("amount")),
            "coefficient": to_num(raw_item.get("coefficient")),
            "note": str(raw_item.get("note") or ""),
        })
    for it in items:
        it["line"] = int(it["line"])

    declared_total = to_num(data.get("declared_total"))
    if not _looks_like_estimate(items, declared_total):
        raise NotAnEstimate("Not enough work lines with numbers were recognised.")

    object_info = _clean_object_info(data.get("object_info"))
    if rows:
        for key, found in extract_object_info(rows, items).items():
            object_info.setdefault(key, found)

    notes = [str(n) for n in (data.get("layout_notes") or []) if str(n).strip()][:5]
    mapping = {str(k): v for k, v in (data.get("column_mapping") or {}).items()
               if str(k) in ("name", "qty", "unit", "price", "amount") and isinstance(v, int)}

    return {
        "items": items,
        "declared_total": declared_total,
        "parse_confidence": min(0.98, max(0.4, float(data.get("parse_confidence") or 0.85))),
        "source": "vision" if vision else "llm",
        "raw_rows": rows or [],
        "format": "image" if vision else "unknown",
        "object_info": object_info,
        "layout_notes": notes,
        "column_mapping": mapping,
    }


def parse_estimate(data, filename, use_ai=True):
    """Return (structured, warnings). Tables still work locally if AI fails."""
    ext = Path(filename).suffix.lower()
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
    if use_ai and AI_API_KEY:
        try:
            parsed = llm_parse(rows=rows)
            parsed["format"] = meta.get("format", "csv")
            return parsed, warnings
        except NotAnEstimate:
            raise
        except AIUnavailable as exc:
            warnings.append(f"AI unavailable ({exc.reason}). Local arithmetic check is active.")
    elif not AI_API_KEY:
        warnings.append("No AI key configured. Local arithmetic check is active.")

    return fallback_parse(rows, meta), warnings
