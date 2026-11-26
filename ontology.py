"""Work ontology, geometry corridors and unit helpers.

All values shown to the user are English. Russian keywords remain in the
recognition lists only, because real contractor estimates may still be Russian.
There is no invented market-price database: only maths and explicit geometry.
"""
import math
import re

# Matching works across differently named tables, including Russian source rows.
_CYR2LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "sch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}


def normalize_text(text):
    """Lowercase, transliterate Cyrillic and strip punctuation for comparisons."""
    s = str(text or "").lower().replace("ё", "е")
    s = "".join(_CYR2LAT.get(ch, ch) for ch in s)
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def work_tokens(text):
    tokens = set(normalize_text(text).split())
    return {t for t in tokens if len(t) > 2}

AREA_UNITS = {"m2", "м2", "м²", "м кв", "кв.м", "кв м", "m²", "sqm", "sq.m", "ft2"}
LINEAR_UNITS = {"m", "м", "п.м", "пог.м", "м.п.", "пм", "linear m"}
MASS_UNITS = {"kg", "кг", "kg.", "t", "т"}

# surface: walls / floor / ceiling / None
# consumption: approximate material use per 1 m2 of the matching surface
TAGS = {
    "demolition": {
        "label": "Demolition",
        "keywords": ["demolition", "dismantl", "removal of old", "демонтаж", "снятие", "разборка", "удаление старой"],
        "surface": None, "unit": "m2",
    },
    "prep.priming": {
        "label": "Surface priming",
        "keywords": ["primer", "priming", "грунтовк", "грунт "],
        "surface": "walls", "unit": "m2",
    },
    "finishing.putty.walls": {
        "label": "Wall plastering / putty",
        "keywords": ["putty wall", "wall putty", "plaster wall", "spackle wall", "шпаклевк", "шпакляк", "шпатлевк", "шпаклюв"],
        "surface": "walls", "unit": "m2",
    },
    "finishing.putty.ceiling": {
        "label": "Ceiling plastering / putty",
        "keywords": ["putty ceiling", "plaster ceiling", "шпаклевк потол", "шпакляк потол"],
        "surface": "ceiling", "unit": "m2",
    },
    "finishing.paint.walls": {
        "label": "Wall painting",
        "keywords": ["paint wall", "painting wall", "wall painting", "painting walls",
                     "painted walls", "покраск", "окраск", "малярк", "покрасить"],
        "surface": "walls", "unit": "m2",
    },
    "finishing.paint.ceiling": {
        "label": "Ceiling painting",
        "keywords": ["paint ceiling", "ceiling painting", "whitewashing", "покраск потол", "белёвк", "беление"],
        "surface": "ceiling", "unit": "m2",
    },
    "finishing.wallpaper": {
        "label": "Wallpaper hanging",
        "keywords": ["wallpaper", "обой", "обои", "оклейк"],
        "surface": "walls", "unit": "m2",
    },
    "floor.screed": {
        "label": "Floor screed",
        "keywords": ["screed", "self-levelling", "self leveling", "стяжк", "наливн пол", "самовыравнив"],
        "surface": "floor", "unit": "m2",
    },
    "floor.tile": {
        "label": "Floor tiling",
        "keywords": ["floor tile", "tiling floor", "floor tiling", "floor tiles",
                     "плитк пол", "напольн плитк", "укладк плитк пол"],
        "surface": "floor", "unit": "m2",
    },
    "floor.laminate": {
        "label": "Laminate / vinyl flooring",
        "keywords": ["laminate", "parquet", "linoleum", "vinyl floor", "ламинат", " паркет", "линолеум"],
        "surface": "floor", "unit": "m2",
    },
    "wall.tile": {
        "label": "Wall tiling",
        "keywords": ["wall tile", "tiling wall", "wall tiles", "плитк стен", "стенов плитк", "облицовк плитк"],
        "surface": "walls", "unit": "m2",
    },
    "ceiling.drywall": {
        "label": "Drywall / suspended ceiling",
        "keywords": ["drywall", "plasterboard", "suspended ceiling", "stretch ceiling",
                     "гкл", "гипсокартон", "подвесн потол", "натяжн потол"],
        "surface": "ceiling", "unit": "m2",
    },
    "electrical.turnkey": {
        "label": "Electrical work, turnkey",
        "keywords": ["electrical work", "electrical turnkey", "electrical work turnkey",
                     "electrical works turnkey", "electrician turnkey", "electrics turnkey",
                     "turnkey electrical",
                     "электромонтаж под ключ", "электрика под ключ", "электро под ключ"],
        "surface": None, "unit": "set",
    },
    "electrical.wiring": {
        "label": "Cable installation",
        "keywords": ["cable", "wiring", "conduit", "прокладк кабел", "кабел", "электропроводк", "проводк"],
        "surface": None, "unit": "m",
    },
    "electrical.sockets": {
        "label": "Sockets / switches installation",
        "keywords": ["socket", "switch", "outlet", "розетк", "выключател", "установк розет"],
        "surface": None, "unit": "pcs",
    },
    "electrical.lighting": {
        "label": "Light fixtures installation",
        "keywords": ["light fixture", "lighting fixture", "lamp", "chandelier",
                     "светильник", "люстр", "подсветк"],
        "surface": None, "unit": "pcs",
    },
    "plumbing.turnkey": {
        "label": "Plumbing, turnkey",
        "keywords": ["plumbing turnkey", "plumber turnkey", "water supply turnkey",
                     "сантехник под ключ", "сантехника под ключ", "трубы под ключ", "водоснабжение под ключ"],
        "surface": None, "unit": "set",
    },
    "plumbing.pipe": {
        "label": "Pipe routing",
        "keywords": ["pipe routing", "pipework", "water pipe", "polypropylene pipe",
                     "разводк труб", "трубопровод", "замена труб", "полипропилен"],
        "surface": None, "unit": "m",
    },
    "plumbing.fixtures": {
        "label": "Sanitary fixtures installation",
        "keywords": ["basin installation", "toilet installation", "shower installation", "bath installation",
                     "установк раковин", "унитаз", "душев", "ванн", "смесител", "сантехприбор"],
        "surface": None, "unit": "pcs",
    },
    "finish.walls.turnkey": {
        "label": "Wall finishing package",
        "keywords": ["walls turnkey", "wall finishing package", "walls package",
                     "стены под ключ", "отделка стен под ключ"],
        "surface": "walls", "unit": "m2",
    },
    "material.putty": {
        "label": "Putty (material)",
        "keywords": ["putty 25", "gypsum putty", "putty bag", "spackle 25",
                     "шпаклевк 25", "шпаклевк гипс", "мешок шпаклев", "шпатлевк 25", "шпаклевка 25 кг"],
        "surface": "walls", "unit": "kg",
        "consumption": {"rate": 2.4, "unit": "kg/m2",
                        "note": "broad rate: 2 coats x 1.2 kg/m2"},
    },
    "material.primer": {
        "label": "Primer (material)",
        "keywords": ["primer deep", "primer kg", "primer l", "грунтовк глуб", "грунтовка кг",
                     "грунтовка л", "грунт-концентрат"],
        "surface": "walls", "unit": "l",
        "consumption": {"rate": 0.1, "unit": "l/m2",
                        "note": "broad rate: 0.1 l/m2 per coat"},
    },
    "material.tile_glue": {
        "label": "Tile adhesive",
        "keywords": ["tile adhesive", "tile glue", "adhesive for tiles",
                     "клей для плитк", "плиточный клей", "клей плиточн"],
        "surface": "floor", "unit": "kg",
        "consumption": {"rate": 5.0, "unit": "kg/m2",
                        "note": "broad rate: 5 kg/m2"},
    },
    "material.paint": {
        "label": "Paint (material)",
        "keywords": ["paint l", "paint kg", "latex paint", "acrylic paint",
                     "краска л", "краска кг", "лаятекс", "акриловая краска"],
        "surface": "walls", "unit": "l",
        "consumption": {"rate": 0.24, "unit": "l/m2",
                        "note": "broad rate: 2 coats x 0.12 l/m2"},
    },
    "other": {
        "label": "Other / unclassified", "keywords": [], "surface": None, "unit": "",
    },
}

# Meaning synonyms used only for matching lines, never for calculations.
WORK_SYNONYMS = {
    "finish.walls.turnkey": ["steny pod klyuch", "otdelka sten pod klyuch",
                             "otdelka sten", "chistovaya otdelka sten",
                             "wall finishing", "wall finish package", "walls package"],
    "finishing.putty.walls": ["shpaklevka sten", "shtukaturka sten", "putty walls",
                              "plaster walls", "spackling walls", "wall plastering"],
    "finishing.paint.walls": ["pokraska sten", "painting walls", "wall painting",
                              "malyarnye raboty sten"],
    "prep.priming": ["gruntovka sten", "wall primer", "priming walls", "surface priming"],
    "floor.tile": ["ukladka plitki pol", "plitka pola", "floor tiling", "tiling floor"],
    "electrical.turnkey": ["electromontazh pod klyuch", "elektrika pod klyuch",
                           "electrical turnkey", "electrical package", "electrics turnkey"],
    "electrical.sockets": ["ustanovka rozetok", "rozetki i vyklyuchateli",
                           "socket installation", "switches installation"],
    "plumbing.turnkey": ["santekhnika pod klyuch", "plumbing package", "water supply turnkey"],
    "material.putty": ["shpaklevka 25 kg", "gipsovaya shpaklevka", "putty 25 kg", "putty bag"],
}

PACKAGE_HINTS = {
    "finish.walls.turnkey": ["pod klyuch", "turnkey", "package", "komplekt",
                             "wall finishing", "otdelka sten"],
    "electrical.turnkey": ["electrical pod klyuch", "electromontazh pod klyuch",
                           "electrical turnkey", "electrical package"],
    "plumbing.turnkey": ["santekhnika pod klyuch", "plumbing turnkey", "plumbing package"],
}

# Package work that usually includes the listed sub-items.
PACKAGES = {
    "electrical.turnkey": ["electrical.wiring", "electrical.sockets", "electrical.lighting"],
    "plumbing.turnkey": ["plumbing.pipe", "plumbing.fixtures"],
    "finish.walls.turnkey": ["prep.priming", "finishing.putty.walls", "finishing.paint.walls"],
}

# Scope overlaps worth asking about. These are NOT used to skip price/qty
# comparisons: putty and priming are separate works, not a turnkey package.
POSSIBLE_OVERLAPS = dict(PACKAGES)
POSSIBLE_OVERLAPS["finishing.putty.walls"] = ["prep.priming"]

UNIT_CANON = {
    "м2": "m2", "м²": "m2", "мкв": "m2", "квм": "m2", "кв.м": "m2", "м2.": "m2",
    "sqm": "m2", "sq.m": "m2", "sqmt": "m2", "squaremeter": "m2", "squaremeters": "m2",
    "kvadratnymetr": "m2",
    "м": "m", "пм": "m", "погм": "m", "мп": "m", "linearm": "m", "lm": "m",
    "шт": "pcs", "шт.": "pcs", "pc": "pcs", "pcs": "pcs", "piece": "pcs", "pieces": "pcs",
    "ед": "pcs", "ед.": "pcs", "штук": "pcs",
    "кг": "kg", "кг.": "kg", "kg.": "kg",
    "т": "t", "тонн": "t",
    "л": "l", "л.": "l", "литр": "l", "litre": "l", "liter": "l",
    "компл": "set", "комплект": "set", "set": "set", "компл.": "set",
    "усл": "service", "услуга": "service",
}


def tag_label(tag):
    return TAGS.get(tag, {}).get("label", tag or "Unknown work item")


def guess_tag(text):
    """Heuristic tag for the local fallback parser (no LLM)."""
    if not text:
        return "other"
    s = normalize_text(text)
    best, best_score = "other", 0
    for tag, meta in TAGS.items():
        score = sum(2 if normalize_text(kw) in s else 0 for kw in meta["keywords"])
        score += sum(3 if normalize_text(syn) in s else 0
                     for syn in WORK_SYNONYMS.get(tag, []))
        if score > best_score:
            best, best_score = tag, score
    return best


def package_for_text(text):
    """Recognise a package/turnkey line even when its tag is 'other'."""
    s = normalize_text(text)
    for tag, hints in PACKAGE_HINTS.items():
        if any(hint in s for hint in hints):
            return tag
    return None


def is_area(unit):
    if not unit:
        return False
    return canonical_unit(unit) == "m2"


def norm_unit(unit):
    """Backward-compatible normalisation (still used by the engine)."""
    if not unit:
        return ""
    u = str(unit).lower().strip().replace("²", "2").replace(" ", "")
    return re.sub(r"[.\s]+$", "", u)


def canonical_unit(unit):
    """Map spelling variants (m², sqm, кв.м) to one comparable unit."""
    u = norm_unit(unit)
    return UNIT_CANON.get(u, u)


def units_compatible(a, b):
    """Two values are comparable only when both units are known and equal.

    Treating an empty unit as compatible with everything merged unrelated
    lines after tables with blank separator columns were parsed.
    """
    ca, cb = canonical_unit(a), canonical_unit(b)
    return bool(ca) and bool(cb) and ca == cb


def _positive(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def geometry(params):
    """Return comparison corridors. Works even when the user left fields empty."""
    area = _positive(params.get("floor_area"))
    height = _positive(params.get("ceiling_height"))
    wall_area = _positive(params.get("wall_area"))
    perimeter = _positive(params.get("perimeter"))
    notes = []
    area_estimated = False
    height_assumed = False

    if not area and wall_area and height:
        area = round(wall_area / (4.9 * height), 1)
        area_estimated = True
        notes.append("Floor area was estimated from the wall area in the estimate.")
    elif not area and perimeter:
        area = round((perimeter / 4.9) ** 2 / 1.5, 1)
        area_estimated = True
        notes.append("Floor area was estimated from the perimeter in the estimate.")

    if not height:
        height = 2.7
        height_assumed = True
        notes.append("Ceiling height 2.7 m was assumed because no height was found; geometry checks are indicative only.")

    if not area:
        return {
            "available": False, "floor_area": None, "height": height,
            "rooms": params.get("rooms"), "bathrooms": params.get("bathrooms"),
            "wall_gross": None, "wall_net": None, "wall_source": "not available",
            "wall_max": None, "floor_max": None, "ceiling_max": None,
            "floor_expected": None, "ceiling_expected": None,
            "area_estimated": False, "height_assumed": height_assumed, "notes": notes,
        }

    if wall_area:
        wall_gross = wall_area
        wall_source = "wall area supplied"
    elif perimeter:
        wall_gross = perimeter * height
        wall_source = "perimeter x height"
    else:
        # Nearly rectangular room: P ~ 4*sqrt(1.5*S) ~ 4.9*sqrt(S)
        wall_gross = 4.9 * math.sqrt(area) * height
        wall_source = "estimated from floor area (no floor plan supplied)"

    wall_net = wall_gross * 0.85  # doors and windows deducted
    return {
        "available": True,
        "floor_area": round(area, 1),
        "height": round(height, 2),
        "rooms": params.get("rooms"),
        "bathrooms": params.get("bathrooms"),
        "wall_gross": round(wall_gross, 1),
        "wall_net": round(wall_net, 1),
        "wall_source": wall_source,
        "wall_max": round(max(3.5 * area, wall_net * 1.25), 1),
        "floor_max": round(area * 1.25, 1),
        "ceiling_max": round(area * 1.20, 1),
        "floor_expected": round(area * 1.10, 1),
        "ceiling_expected": round(area * 1.10, 1),
        "area_estimated": area_estimated,
        "height_assumed": height_assumed,
        "notes": notes,
    }
