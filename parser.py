"""Загрузка смет: таблицы (.csv/.xlsx) и фото через AI Vision.

AI (ARK Cloud / Qwen3.6) здесь только переводит строки в структуру.
Никаких выводов о деньгах — это делает engine.py.
"""
import base64
import csv
import io
import json
import time
from pathlib import Path

import openpyxl
from openai import (APIConnectionError, APIError, AuthenticationError, BadRequestError,
                    NotFoundError, OpenAI, RateLimitError)

from config import AI_API_KEY, AI_BASE_URL, REQUEST_TIMEOUT, TEXT_MODELS, VISION_MODELS
from ontology import TAGS, guess_tag

_client_cache = None
_status_cache = {"time": 0.0, "value": None}

NAME_KW = ["наименован", "работ", "описани", "материал", "услуг", "вид"]
QTY_KW = ["кол", "объем", "объём", "колич"]
UNIT_KW = ["ед", "изм", "единиц"]
PRICE_KW = ["цена", "тариф", "стоимость за", "цена за", "расценк"]
AMOUNT_KW = ["сумм", "стоимост", "итог"]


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
         .replace("р.", ""))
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
    """→ (rows, meta). row = {"line": int, "cells": [str, ...]}"""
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
            raise NotAnEstimate("Не удалось определить кодировку текста")
        delim = _detect_delimiter(text)
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        for i, cells in enumerate(reader, start=1):
            cells = [str(c).strip().strip('"') for c in cells]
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
            raise NotAnEstimate(f"Не удалось прочитать XLSX: {exc}")
        meta = {"format": "xlsx"}
    else:
        raise NotAnEstimate(f"Неподдерживаемый формат файла: {ext}")
    if not rows:
        raise NotAnEstimate("Таблица пустая — похоже, это не смета")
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
    for idx, row in enumerate(rows[:10]):
        mapping = {}
        for ci, cell in enumerate(row["cells"]):
            for role in _role_hits(cell):
                mapping.setdefault(role, ci)
        score = len(mapping)
        if score >= 3 and {"qty", "amount"}.issubset(mapping) and (best is None or score > best[1]):
            best = (idx, score, mapping)
    return best


def _is_total_row(cells):
    joined = " ".join(cells).lower()
    return ("итого" in joined or "всего по" in joined or "сумма по смете" in joined) \
        and "наименован" not in joined


def _norm_unit_cell(cell):
    s = str(cell).lower().strip()
    units = ["м2", "м²", "кв.м", "м3", "м³", "шт", "кг", "т", "п.м", "пог.м", "м", "компл", "усл", "л"]
    for u in units:
        if u in s:
            return u
    return s[:12] if s else ""


def tag_label_safe(tag):
    from ontology import tag_label
    return tag_label(tag)


def fallback_parse(rows, meta):
    """Детерминированный парсер: работает, если API недоступен."""
    header = _find_header(rows)
    mapping = header[2] if header else {}
    items = []
    declared_total = None
    start = (header[0] + 1) if header else 0

    for row in rows[start:]:
        cells = row["cells"]
        text = " ".join(cells)
        if not text.strip():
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

        if not name and not qty:
            continue
        tag = guess_tag(name or text)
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

    if len([i for i in items if i["qty"] is not None and i["unit_price"] is not None]) < 2:
        raise NotAnEstimate("В таблице не найдены строки с количеством и ценой — это не похоже на смету")

    return {
        "items": items,
        "declared_total": declared_total,
        "parse_confidence": 0.72 if header else 0.55,
        "source": "fallback",
        "raw_rows": rows,
        "format": meta.get("format", ""),
    }


def check_ai_status():
    """Проверка ключа и доступных моделей. Кэш 5 минут."""
    if not AI_API_KEY:
        return {"available": False, "reason": "no_key", "message": "Ключ AI не задан в .env"}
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
                      "message": f"Проверка сметы включена ({chosen})"}
        else:
            result.update(reason="no_models", message="AI доступен, но нет подходящих моделей")
    except AuthenticationError:
        result.update(reason="invalid_key", message="Ключ AI отклонён. Включена локальная проверка.")
    except (APIConnectionError, APIError):
        result.update(reason="network", message="Нет связи с AI. Включена локальная проверка.")
    except Exception as exc:
        result.update(reason=exc.__class__.__name__, message="AI недоступен. Включена локальная проверка.")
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
        "Ты — парсер строительных смет. Твоя задача: перевести исходный текст в строгий JSON. "
        "НИКОГДА не вычисляй суммы, не делай выводов о переплате, не придумывай числа. "
        "Если значение отсутствует в исходнике — ставь null. "
        "Выбери tag только из списка: " + tags + ". "
        "Ответь ТОЛЬКО JSON-объектом, без markdown и пояснений, по схеме: "
        '{"is_estimate": true, "declared_total": 123456, "parse_confidence": 0.9, '
        '"items": [{"line": 1, "raw": "оригинальная строка", "name": "нормализованное название", '
        '"tag": "finishing.putty.walls", "qty": 48, "unit": "м2", "unit_price": 380, '
        '"amount": 18240, "coefficient": null, "note": ""}]}. '
        'Если файл не смета — верни {"is_estimate": false, "reason": "почему"}.'
    )


def _extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = text.split("```", 2)[1]
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise AIUnavailable("bad_response", "нет JSON в ответе")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        raise AIUnavailable("bad_response", str(exc)[:160])


def llm_parse(rows=None, image_data=None, vision=False):
    if vision:
        user = ("Это фото/скриншот сметы. Распознай все строки таблицы и верни JSON по схеме. "
                "line — номер строки сверху, raw — распознанный текст строки. Ничего не вычисляй.")
    else:
        user = "Строки сметы (JSON):\n" + json.dumps(
            [{"line": r["line"], "cells": r["cells"]} for r in rows[:150]],
            ensure_ascii=False)

    content = call_ai([
        {"role": "system", "content": _system_prompt()},
        {"role": "user", "content": user},
    ], image_data=image_data, vision=vision)
    data = _extract_json(content)

    if not data.get("is_estimate", False):
        raise NotAnEstimate(data.get("reason") or "Модель не распознала в файле смету")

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

    if len([i for i in items if i["qty"] is not None and i["unit_price"] is not None]) < 2:
        raise NotAnEstimate("В распознанной смете меньше двух строк с количеством и ценой")

    return {
        "items": items,
        "declared_total": to_num(data.get("declared_total")),
        "parse_confidence": min(0.98, max(0.4, float(data.get("parse_confidence") or 0.85))),
        "source": "vision" if vision else "llm",
        "raw_rows": rows or [],
        "format": "image" if vision else "unknown",
    }


def parse_estimate(data, filename, use_ai=True):
    """→ (structured, warnings). При сбое AI таблица всё равно проверяется локально."""
    ext = Path(filename).suffix.lower()
    warnings = []
    if ext in (".png", ".jpg", ".jpeg", ".webp"):
        if not use_ai or not AI_API_KEY:
            raise AIUnavailable("vision_required", "Для фото нужен доступный AI Vision")
        try:
            return llm_parse(image_data=data, vision=True), warnings
        except NotAnEstimate:
            raise
        except AIUnavailable as exc:
            raise AIUnavailable("vision_required", f"Vision недоступен ({exc.reason}). Загрузите .xlsx или .csv")

    rows, meta = read_table(data, filename)
    if use_ai and AI_API_KEY:
        try:
            parsed = llm_parse(rows=rows)
            parsed["format"] = meta.get("format", "csv")
            return parsed, warnings
        except NotAnEstimate:
            raise
        except AIUnavailable as exc:
            warnings.append(f"AI недоступен ({exc.reason}). Включена локальная проверка арифметики.")
    elif not AI_API_KEY:
        warnings.append("Ключ AI не задан. Включена локальная проверка арифметики.")

    return fallback_parse(rows, meta), warnings
