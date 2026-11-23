"""Онтология работ, эвристики геометрии и коридоры нормы.

Всё, что здесь посчитано, явно показывается пользователю в отчёте.
Никаких баз рыночных цен: только математика и геометрические коридоры.
"""
import math
import re

AREA_UNITS = {"м2", "м²", "м кв", "кв.м", "кв м", "м2.", "sqm", "м²."}
LINEAR_UNITS = {"м", "п.м", "пог.м", "м.п.", "пм"}
MASS_UNITS = {"кг", "кг.", "kg"}

# surface: walls / floor / ceiling / None
# consumption: ориентировочный расход материала на 1 м2 соответствующей поверхности
TAGS = {
    "demolition": {
        "label": "Демонтаж", "keywords": ["демонтаж", "снятие", "разборка", "удаление старой"],
        "surface": None, "unit": "м2",
    },
    "prep.priming": {
        "label": "Грунтовка поверхностей", "keywords": ["грунтовк", "грунт "],
        "surface": "walls", "unit": "м2",
    },
    "finishing.putty.walls": {
        "label": "Шпаклевание стен", "keywords": ["шпаклевк", "шпакляк", "шпатлевк", "шпаклюв"],
        "surface": "walls", "unit": "м2",
    },
    "finishing.putty.ceiling": {
        "label": "Шпаклевание потолка", "keywords": ["шпаклевк потол", "шпакляк потол"],
        "surface": "ceiling", "unit": "м2",
    },
    "finishing.paint.walls": {
        "label": "Покраска стен", "keywords": ["покраск", "окраск", "малярк", "покрасить"],
        "surface": "walls", "unit": "м2",
    },
    "finishing.paint.ceiling": {
        "label": "Покраска потолка", "keywords": ["покраск потол", "белёвк", "беление"],
        "surface": "ceiling", "unit": "м2",
    },
    "finishing.wallpaper": {
        "label": "Оклейка обоями", "keywords": ["обой", "обои", "оклейк"],
        "surface": "walls", "unit": "м2",
    },
    "floor.screed": {
        "label": "Стяжка пола", "keywords": ["стяжк", "наливн пол", "самовыравнив"],
        "surface": "floor", "unit": "м2",
    },
    "floor.tile": {
        "label": "Укладка напольной плитки", "keywords": ["плитк пол", "напольн плитк", "укладк плитк пол"],
        "surface": "floor", "unit": "м2",
    },
    "floor.laminate": {
        "label": "Настил ламината", "keywords": ["ламинат", " паркет", "линолеум"],
        "surface": "floor", "unit": "м2",
    },
    "wall.tile": {
        "label": "Укладка плитки на стены", "keywords": ["плитк стен", "стенов плитк", "облицовк плитк"],
        "surface": "walls", "unit": "м2",
    },
    "ceiling.drywall": {
        "label": "Монтаж ГКЛ потолка", "keywords": ["гкл", "гипсокартон", "подвесн потол", "натяжн потол"],
        "surface": "ceiling", "unit": "м2",
    },
    "electrical.turnkey": {
        "label": "Электромонтаж под ключ", "keywords": ["электромонтаж под ключ", "электрика под ключ",
                                                        "электро под ключ", "электрические работы под ключ"],
        "surface": None, "unit": "компл",
    },
    "electrical.wiring": {
        "label": "Прокладка кабеля", "keywords": ["прокладк кабел", "кабел", "электропроводк", "проводк"],
        "surface": None, "unit": "м",
    },
    "electrical.sockets": {
        "label": "Установка розеток / выключателей", "keywords": ["розетк", "выключател", "установк розет"],
        "surface": None, "unit": "шт",
    },
    "electrical.lighting": {
        "label": "Установка светильников", "keywords": ["светильник", "люстр", "подсветк"],
        "surface": None, "unit": "шт",
    },
    "plumbing.turnkey": {
        "label": "Сантехника под ключ", "keywords": ["сантехник под ключ", "сантехника под ключ",
                                                     "трубы под ключ", "водоснабжение под ключ"],
        "surface": None, "unit": "компл",
    },
    "plumbing.pipe": {
        "label": "Разводка труб", "keywords": ["разводк труб", "трубопровод", "замена труб", "полипропилен"],
        "surface": None, "unit": "м",
    },
    "plumbing.fixtures": {
        "label": "Установка сантехприборов", "keywords": ["установк раковин", "унитаз", "душев", "ванн",
                                                           "смесител", "сантехприбор"],
        "surface": None, "unit": "шт",
    },
    "material.putty": {
        "label": "Шпаклевка (материал)", "keywords": ["шпаклевк 25", "шпаклевк гипс", "мешок шпаклев",
                                                     "шпатлевк 25", "шпаклевка кг", "шпаклевка 25 кг"],
        "surface": "walls", "unit": "кг",
        "consumption": {"rate": 2.4, "unit": "кг/м²",
                        "note": "укрупнённая норма: 2 слоя × 1,2 кг/м²"},
    },
    "material.primer": {
        "label": "Грунтовка (материал)", "keywords": ["грунтовк глуб", "грунтовка кг", "грунтовка л",
                                                    "грунт-концентрат"],
        "surface": "walls", "unit": "л",
        "consumption": {"rate": 0.1, "unit": "л/м²",
                        "note": "укрупнённая норма: 0,1 л/м² на слой"},
    },
    "material.tile_glue": {
        "label": "Клей для плитки", "keywords": ["клей для плитк", "плиточный клей", "клей плиточн"],
        "surface": "floor", "unit": "кг",
        "consumption": {"rate": 5.0, "unit": "кг/м²",
                        "note": "укрупнённая норма: 5 кг/м²"},
    },
    "material.paint": {
        "label": "Краска (материал)", "keywords": ["краска л", "краска кг", "лаятекс", "акриловая краска"],
        "surface": "walls", "unit": "л",
        "consumption": {"rate": 0.24, "unit": "л/м²",
                        "note": "укрупнённая норма: 2 слоя × 0,12 л/м²"},
    },
    "other": {
        "label": "Прочая работа", "keywords": [], "surface": None, "unit": "",
    },
}

# Пакетные работы, в которые обычно входят перечисленные подэтапы.
PACKAGES = {
    "electrical.turnkey": ["electrical.wiring", "electrical.sockets", "electrical.lighting"],
    "plumbing.turnkey": ["plumbing.pipe", "plumbing.fixtures"],
    "finishing.putty.walls": ["prep.priming"],
    "finish.walls.turnkey": ["prep.priming", "finishing.putty.walls", "finishing.paint.walls"],
}


def tag_label(tag):
    return TAGS.get(tag, {}).get("label", tag or "Неизвестная работа")


def guess_tag(text):
    """Эвристический тег для fallback-парсера (без LLM)."""
    if not text:
        return "other"
    s = str(text).lower()
    best, best_score = "other", 0
    for tag, meta in TAGS.items():
        score = sum(1 for kw in meta["keywords"] if kw in s)
        if score > best_score:
            best, best_score = tag, score
    return best


def is_area(unit):
    if not unit:
        return False
    u = str(unit).lower().strip().replace(" ", "")
    return u in {x.replace(" ", "") for x in AREA_UNITS} or u.startswith("м2") or u.startswith("м²")


def norm_unit(unit):
    if not unit:
        return ""
    u = str(unit).lower().strip().replace("²", "2").replace(" ", "")
    u = re.sub(r"[.\s]+$", "", u)
    return u


def geometry(params):
    """Возвращает коридоры нормы, вычисленные из 3–5 параметров пользователя."""
    area = float(params["floor_area"])
    height = float(params["ceiling_height"])
    rooms = params.get("rooms") or None
    baths = params.get("bathrooms") or None
    wall_area = params.get("wall_area") or None
    perimeter = params.get("perimeter") or None

    if wall_area:
        wall_gross = float(wall_area)
        wall_source = "площадь стен задана пользователем"
    elif perimeter:
        wall_gross = float(perimeter) * height
        wall_source = "периметр × высота"
    else:
        # Прямоугольник с соотношением сторон ~1.5: P ≈ 4·√(1.5·S) ≈ 4.9·√S
        wall_gross = 4.9 * math.sqrt(area) * height
        wall_source = "оценка по площади пола (без плана БТИ)"

    wall_net = wall_gross * 0.85  # вычет проёмов (двери/окна)
    return {
        "floor_area": area,
        "height": height,
        "rooms": rooms,
        "bathrooms": baths,
        "wall_gross": round(wall_gross, 1),
        "wall_net": round(wall_net, 1),
        "wall_source": wall_source,
        # «жёсткий» потолок: даже с перегородками и запасом не более 3.5 × площадь пола
        "wall_max": round(max(3.5 * area, wall_net * 1.25), 1),
        "floor_max": round(area * 1.25, 1),
        "ceiling_max": round(area * 1.20, 1),
        "floor_expected": round(area * 1.10, 1),
        "ceiling_expected": round(area * 1.10, 1),
    }
