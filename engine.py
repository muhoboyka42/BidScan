"""Детерминированный движок верификации.

LLM НЕ участвует в расчётах: только этот модуль решает, где ошибка и сколько она стоит.
Каждый флаг содержит формулу, исходную строку и готовое сообщение подрядчику.
"""
from ontology import PACKAGES, TAGS, geometry, is_area, tag_label, norm_unit


def num(x):
    if x is None:
        return "—"
    try:
        f = float(x)
        return str(int(f)) if abs(f - round(f)) < 0.01 else f"{f:,.2f}".replace(",", " ")
    except (TypeError, ValueError):
        return str(x)


def rub(x):
    if x is None:
        return "—"
    sign = "-" if x < 0 else ""
    return sign + f"{abs(round(float(x))):,}".replace(",", " ") + " ₽"


def pct(x):
    return f"{x:+.1f} %".replace("-", "−")


def _flag(category, code, title, estimate, line, raw, calc, amount=0.0,
          confidence=95, question="", message="", extra=None):
    return {
        "category": category,
        "code": code,
        "title": title,
        "estimate": estimate,
        "line": line,
        "raw": raw or "",
        "calc": calc,
        "amount": round(float(amount or 0), 2),
        "confidence": int(confidence),
        "question": question,
        "message": message,
        "extra": extra or {},
    }


def _greeting():
    return "Здравствуйте! Помогите, пожалуйста, разобраться с одной позицией в смете."


def _arithmetic(est, items, label):
    flags = []
    for it in items:
        q, p, a = it.get("qty"), it.get("unit_price"), it.get("amount")
        if None in (q, p, a):
            continue
        expected = round(q * p, 2)
        diff = round(a - expected, 2)
        if abs(diff) <= max(1.0, abs(expected) * 0.001):
            continue
        line = num(it.get("line"))
        unit = it.get("unit") or "ед."
        direction = "завышена" if diff > 0 else "занижена"
        calc = (f"{num(q)} {unit} × {num(p)} ₽ = {rub(expected)}. "
                f"В строке указано {rub(a)} → сумма {direction} на {rub(abs(diff))}.")
        flags.append(_flag(
            "red", "arithmetic",
            f"Строка {line}: арифметика — {rub(abs(diff))}",
            label, line, it.get("raw"), calc,
            amount=max(diff, 0), confidence=99,
            question=(f"В строке {line} («{it.get('name')}») получилось {rub(expected)}, "
                      f"а в смете {rub(a)}. Подскажите, пожалуйста, откуда разница в {rub(abs(diff))}?"),
            message=(f"{_greeting()} В строке {line} «{it.get('name')}»: {num(q)} {unit} × {num(p)} ₽ = "
                     f"{rub(expected)}, а указано {rub(a)}. Похоже на опечатку на {rub(abs(diff))}. "
                     f"Можете, пожалуйста, проверить и прислать поправленную смету?"),
        ))
    return flags


def _totals(est, items, label):
    declared = est.get("declared_total")
    if declared is None:
        return []
    summed = sum(float(i["amount"]) for i in items if i.get("amount") is not None)
    diff = round(float(declared) - summed, 2)
    if abs(diff) <= 1:
        return []
    calc = (f"Сумма строк: {rub(summed)}. Итого в смете: {rub(declared)}. "
            f"Расхождение: {rub(diff)}.")
    return [_flag(
        "red", "total", f"Итог сметы не сходится — {rub(abs(diff))}",
        label, "ИТОГО", f"Итого: {rub(declared)}", calc,
        amount=max(diff, 0), confidence=99,
        question=(f"В итоге сметы указано {rub(declared)}, а сумма всех позиций — {rub(summed)}. "
                  f"Подскажите, пожалуйста, что ещё учтено в {rub(abs(diff))}?"),
        message=(f"{_greeting()} Сумма позиций по смете — {rub(summed)}, а в графе «Итого» — {rub(declared)}. "
                 f"Разница {rub(abs(diff))}. Прошу уточнить итог до подписания договора."),
    )]


def _geometry(est, items, label, geo):
    flags = []
    for it in items:
        meta = TAGS.get(it.get("tag"), {})
        surface = meta.get("surface")
        q, price, unit = it.get("qty"), it.get("unit_price"), it.get("unit") or ""
        if not surface or q is None or not is_area(unit):
            continue
        if surface == "walls":
            cap, expected, cap_name = geo["wall_max"], geo["wall_net"], "3,5 × площадь пола"
        elif surface == "floor":
            cap, expected, cap_name = geo["floor_max"], geo["floor_expected"], "площадь пола + 25 %"
        else:
            cap, expected, cap_name = geo["ceiling_max"], geo["ceiling_expected"], "площадь пола + 20 %"

        if q > cap:
            over = q - cap
            savings = over * (price or 0)
            calc = (f"Верхний коридор ({cap_name}) = {num(cap)} {unit}. В строке {num(q)} {unit}. "
                    f"Превышение {num(over)} {unit} × {num(price)} ₽ = {rub(savings)}. "
                    f"Площадь пола {num(geo['floor_area'])} м², высота {num(geo['height'])} м, "
                    f"стены: {geo['wall_source']} ({num(geo['wall_gross'])} м²).")
            flags.append(_flag(
                "red", "geometry", f"Строка {num(it.get('line'))}: объём не возможен геометрически",
                label, num(it.get("line")), it.get("raw"), calc,
                amount=max(savings, 0), confidence=90,
                question=(f"В строке «{it.get('name')}» указано {num(q)} {unit}. Это больше верхнего коридора "
                          f"{num(cap)} {unit} для помещения {num(geo['floor_area'])} м². "
                          f"Пожалуйста, поясните, из чего сложился объём?"),
                message=(f"{_greeting()} В строке {num(it.get('line'))} «{it.get('name')}» стоит {num(q)} {unit}. "
                         f"При площади пола {num(geo['floor_area'])} м² и высоте {num(geo['height'])} м "
                         f"ориентировочная площадь поверхностей — {num(expected)} {unit}, "
                         f"жёсткий верхний предел — {num(cap)} {unit}. Прошу перепроверить замеры."),
                extra={"max_allowed": cap, "expected": expected},
            ))
        elif q > expected * 1.4:
            calc = (f"Ожидаемый объём ≈ {num(expected)} {unit} (с учётом проёмов), "
                    f"в смете {num(q)} {unit} — больше на {pct((q / expected - 1) * 100)}. "
                    f"Жёсткий предел {num(cap)} {unit} не превышен, поэтому переплата не доказана.")
            flags.append(_flag(
                "yellow", "volume", f"Строка {num(it.get('line'))}: объём выше ориентира",
                label, num(it.get("line")), it.get("raw"), calc,
                confidence=72,
                question=(f"Подскажите, пожалуйста, как считался объём {num(q)} {unit} в строке "
                          f"«{it.get('name')}»? Ориентир по вашим размерам — около {num(expected)} {unit}."),
                message=(f"{_greeting()} По указанным размерам ориентир для «{it.get('name')}» — "
                         f"около {num(expected)} {unit}, а в смете {num(q)} {unit}. "
                         f"Пожалуйста, уточните расчёт, чтобы я понимал замеры."),
                extra={"expected": expected},
            ))
    return flags


def _consumption(est, items, label, geo):
    flags = []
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
        rate = float(cons["rate"])
        required = round(area * rate * 1.1, 1)
        ratio = q / required if required else 0
        if ratio < 1.5:
            continue
        calc = (f"Норма: {num(rate)} {cons['unit']} × {num(area)} м² × 1,1 запас = {num(required)} {it.get('unit') or cons['unit']}. "
                f"В смете {num(q)} {it.get('unit') or cons['unit']} — в {ratio:.1f} раза больше. "
                f"Норма укрупнённая ({cons['note']}), поэтому это риск, а не доказанная переплата.")
        flags.append(_flag(
            "yellow", "consumption", f"Строка {num(it.get('line'))}: расход материала выше нормы",
            label, num(it.get("line")), it.get("raw"), calc,
            confidence=68,
            question=(f"В смете {num(q)} {it.get('unit') or cons['unit']} материала «{it.get('name')}». "
                      f"По укрупнённой норме выходит около {num(required)}. Уточните, пожалуйста, "
                      f"сколько слоёв и какой расход вы закладывали?"),
            message=(f"{_greeting()} В строке {num(it.get('line'))} «{it.get('name')}» указано {num(q)} "
                     f"{it.get('unit') or cons['unit']}. По укрупнённой норме ({cons['note']}) "
                     f"для ваших размеров нужно около {num(required)}. Подскажите, из чего сложился расход?"),
            extra={"required": required, "ratio": round(ratio, 2)},
        ))
    return flags


def _duplicates(est, items, label):
    tags = {it.get("tag") for it in items if it.get("tag")}
    flags = []
    for package, contents in PACKAGES.items():
        if package not in tags:
            continue
        overlap = tags.intersection(contents)
        if not overlap:
            continue
        names = ", ".join(f"«{tag_label(t)}»" for t in sorted(overlap))
        calc = (f"В смете одновременно есть пакет «{tag_label(package)}» и отдельные работы: {names}. "
                f"В разных бригадах состав пакета отличается — это вопрос, а не доказанный дубль.")
        flags.append(_flag(
            "yellow", "duplicate", f"Возможное дублирование: «{tag_label(package)}»",
            label, "—", "", calc, confidence=64,
            question=(f"Уточните, пожалуйста, входит ли {names} в состав «{tag_label(package)}»? "
                      f"Чтобы не оплатить одну и ту же работу дважды."),
            message=(f"{_greeting()} В смете есть «{tag_label(package)}» и отдельные строки {names}. "
                     f"Подскажите, пожалуйста, эти работы уже включены в пакет или оплачиваются отдельно?"),
            extra={"package": package, "overlap": sorted(overlap)},
        ))
    return flags


def _coefficients(est, items, label):
    flags = []
    for it in items:
        coef = it.get("coefficient")
        if not coef:
            continue
        calc = (f"В строке найден коэффициент ×{num(coef)}. Если запас уже включён в объём "
                f"{num(it.get('qty'))} {it.get('unit') or ''}, может получиться двойной учёт.")
        flags.append(_flag(
            "yellow", "coefficient", f"Строка {num(it.get('line'))}: скрытый коэффициент ×{num(coef)}",
            label, num(it.get("line")), it.get("raw"), calc, confidence=60,
            question=f"Поясните, пожалуйста, коэффициент ×{num(coef)} в строке «{it.get('name')}» — он уже учтён в объёме?",
            message=(f"{_greeting()} В строке {num(it.get('line'))} указан коэффициент ×{num(coef)}. "
                     f"Подскажите, пожалуйста, он применяется к объёму или к цене и не дублируется ли запас?"),
        ))
    return flags


def _compare(a, b):
    flags = []
    items_a = {it.get("tag"): it for it in a.get("items", []) if it.get("tag") and it.get("tag") != "other"}
    items_b = {it.get("tag"): it for it in b.get("items", []) if it.get("tag") and it.get("tag") != "other"}

    for tag in sorted(set(items_a) & set(items_b)):
        ia, ib = items_a[tag], items_b[tag]
        pa, pb = ia.get("unit_price"), ib.get("unit_price")
        qa, qb = ia.get("qty"), ib.get("qty")
        unit = ia.get("unit") or ib.get("unit") or "ед."

        if pa and pb and pa > 0 and norm_unit(ia.get("unit")) == norm_unit(ib.get("unit")):
            change = (pb - pa) / pa * 100
            if abs(change) >= 25:
                delta = (pb - pa) * (qa or 0)
                calc = (f"Смета А: {num(pa)} ₽/{unit}, смета Б: {num(pb)} ₽/{unit}. "
                        f"Разница {pct(change)} ({rub(pb - pa)} за единицу) × {num(qa)} {unit} = {rub(delta)}. "
                        f"Это факт различия, причина не установлена.")
                flags.append(_flag(
                    "fact", "price_diff", f"Цена «{tag_label(tag)}»: {pct(change)}",
                    "A vs Б", ia.get("line"), ia.get("raw"), calc,
                    amount=abs(delta), confidence=96,
                    question=(f"В одной смете «{tag_label(tag)}» — {num(pa)} ₽/{unit}, в другой — {num(pb)} ₽/{unit}. "
                              f"Поясните, пожалуйста, чем обусловлена разница?"),
                    message=(f"{_greeting()} По «{tag_label(tag)}» в первой смете {num(pa)} ₽/{unit}, "
                             f"в пересчитанной {num(pb)} ₽/{unit} ({pct(change)}). "
                             f"Пожалуйста, уточните, что изменилось в составе работ?"),
                    extra={"tag": tag, "delta": round(delta, 2)},
                ))

        if qa and qb and qa > 0 and norm_unit(ia.get("unit")) == norm_unit(ib.get("unit")):
            change = (qb - qa) / qa * 100
            if abs(change) >= 30:
                delta = (qb - qa) * (pb or pa or 0)
                calc = (f"Объём «{tag_label(tag)}»: А — {num(qa)} {unit}, Б — {num(qb)} {unit} "
                        f"({pct(change)}). При цене {num(pb or pa)} ₽/{unit} разница {rub(delta)}. "
                        f"Параметры объекта одинаковые — причина изменения объёма требует подтверждения.")
                flags.append(_flag(
                    "fact", "qty_diff", f"Объём «{tag_label(tag)}» изменился на {pct(change)}",
                    "A vs Б", ia.get("line"), ia.get("raw"), calc,
                    amount=abs(delta), confidence=93,
                    question=f"Объём «{tag_label(tag)}» вырос/уменьшился с {num(qa)} до {num(qb)} {unit}. Почему?",
                    message=(f"{_greeting()} По «{tag_label(tag)}» объём в двух сметах отличается: "
                             f"{num(qa)} и {num(qb)} {unit}. Параметры комнаты я не менял — "
                             f"пожалуйста, поясните пересчёт."),
                    extra={"tag": tag, "delta": round(delta, 2)},
                ))

    only_b = sorted(set(items_b) - set(items_a))
    only_a = sorted(set(items_a) - set(items_b))
    for tag in only_b:
        it = items_b[tag]
        calc = (f"Позиция «{tag_label(tag)}» есть только во второй смете: {num(it.get('qty'))} "
                f"{it.get('unit') or ''} × {num(it.get('unit_price'))} ₽ = {rub(it.get('amount') or 0)}.")
        flags.append(_flag(
            "yellow", "new_item", f"Новая позиция: «{tag_label(tag)}»",
            "Б", it.get("line"), it.get("raw"), calc, confidence=70,
            question=f"В новой смете появилась позиция «{tag_label(tag)}». Что именно она включает?",
            message=(f"{_greeting()} Во второй смете появилась строка «{tag_label(tag)}». "
                     f"Пожалуйста, уточните, это новая работа или переформулировка старой?"),
        ))
    for tag in only_a:
        it = items_a[tag]
        calc = (f"Позиция «{tag_label(tag)}» была в первой смете, но исчезла во второй "
                f"({rub(it.get('amount') or 0)}). Проверьте, не перенесена ли она в другую строку.")
        flags.append(_flag(
            "yellow", "missing_item", f"Позиция исчезла: «{tag_label(tag)}»",
            "А", it.get("line"), it.get("raw"), calc, confidence=66,
            question=f"Строка «{tag_label(tag)}» пропала из новой сметы. Она включена в другую работу?",
            message=(f"{_greeting()} В первой смете была позиция «{tag_label(tag)}», во второй я её не вижу. "
                     f"Подскажите, она включена в состав другой работы?"),
        ))

    ta, tb = a.get("declared_total"), b.get("declared_total")
    if ta and tb:
        delta = float(tb) - float(ta)
        if abs(delta) >= 1000:
            change = delta / float(ta) * 100
            calc = (f"Итого: смета А — {rub(ta)}, смета Б — {rub(tb)}. "
                    f"Разница {rub(delta)} ({pct(change)}). Факт различия, а не доказанная экономия.")
            flags.append(_flag(
                "fact", "total_diff", f"Итого отличается на {rub(abs(delta))}",
                "A vs Б", "ИТОГО", "", calc, amount=abs(delta), confidence=97,
                question=f"Итог двух смет отличается на {rub(abs(delta))}. Что именно пересчитано?",
                message=(f"{_greeting()} Итог первой сметы — {rub(ta)}, второй — {rub(tb)}. "
                         f"Пожалуйста, приложите пояснение к пересчёту на {rub(abs(delta))}."),
            ))
    return flags


def _merge_duplicates(flags):
    """Один и тот же вопрос по пакету в двух сметах — одна карточка, а не две."""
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


def _confidence(a, b, params, warnings, geo):
    score = 62
    factors = []
    if a.get("source") in ("llm", "vision"):
        score += 14
        factors.append("+14 — смета A распознана нейросетью")
    else:
        score -= 6
        factors.append("−6 — смета A распознана локальным парсером")
    if b:
        if b.get("source") in ("llm", "vision"):
            score += 10
            factors.append("+10 — смета B распознана нейросетью")
        else:
            score -= 5
            factors.append("−5 — смета B распознана локальным парсером")
    else:
        score += 2
        factors.append("+2 — сравнивать было не с чем, меньше источников ошибки")
    if params.get("wall_area") or params.get("perimeter"):
        score += 10
        factors.append("+10 — заданы точные размеры стен")
    else:
        score -= 5
        factors.append("−5 — площадь стен оценена по площади пола")
    if warnings:
        score -= 12
        factors.append("−12 — были сбои при загрузке/парсинге")
    score = max(35, min(98, score))
    return {"score": score, "factors": factors, "geometry": geo}


def analyze(a, params, b=None, warnings=None):
    """Основная точка входа. Возвращает готовый отчёт."""
    warnings = warnings or []
    geo = geometry(params)
    flags = []

    for label, est in (("A", a), ("Б", b)):
        if not est:
            continue
        items = est.get("items", [])
        flags += _arithmetic(est, items, label)
        flags += _totals(est, items, label)
        flags += _geometry(est, items, label, geo)
        flags += _consumption(est, items, label, geo)
        flags += _coefficients(est, items, label)
        flags += _duplicates(est, items, label)

    if b:
        flags += _compare(a, b)

    flags = _merge_duplicates(flags)

    order = {"red": 0, "fact": 1, "yellow": 2}
    flags.sort(key=lambda f: (order[f["category"]], -f["amount"], f["title"]))
    hidden = max(0, len(flags) - 12)
    flags = flags[:12]
    for i, f in enumerate(flags, 1):
        f["id"] = f"f{i}"

    proven = round(sum(f["amount"] for f in flags if f["category"] == "red"), 2)
    discussion = round(sum(f["amount"] for f in flags if f["category"] == "fact"), 2)
    counts = {
        "red": sum(1 for f in flags if f["category"] == "red"),
        "fact": sum(1 for f in flags if f["category"] == "fact"),
        "yellow": sum(1 for f in flags if f["category"] == "yellow"),
    }

    return {
        "summary": {
            "proven_overpay": proven,
            "discussion_delta": discussion,
            "counts": counts,
            "hidden": hidden,
            "has_comparison": bool(b),
        },
        "confidence": _confidence(a, b, params, warnings, geo),
        "flags": flags,
        "estimates": {
            "A": _public_est(a),
            **({"Б": _public_est(b)} if b else {}),
        },
        "warnings": warnings,
    }


def _public_est(est):
    if not est:
        return None
    return {
        "source": est.get("source"),
        "parse_confidence": est.get("parse_confidence"),
        "declared_total": est.get("declared_total"),
        "items": [{
            "line": it.get("line"), "raw": it.get("raw"), "name": it.get("name"),
            "tag": it.get("tag"), "qty": it.get("qty"), "unit": it.get("unit"),
            "unit_price": it.get("unit_price"), "amount": it.get("amount"),
        } for it in est.get("items", [])],
    }
