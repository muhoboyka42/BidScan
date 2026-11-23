"""Сервер «Сметы под лупой». Ключ Groq остаётся на сервере."""
from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import RequestEntityTooLarge

from config import MAX_UPLOAD_MB, SAMPLES_DIR
from engine import analyze
from parser import AIUnavailable, NotAnEstimate, check_ai_status, parse_estimate

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024


def _params_from(form):
    data = {}
    for key in ("floor_area", "ceiling_height", "rooms", "bathrooms", "perimeter", "wall_area"):
        value = form.get(key, "")
        value = value.strip() if isinstance(value, str) else value
        if value in (None, ""):
            data[key] = None
            continue
        try:
            data[key] = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"Поле «{key}» должно быть числом")
    if not data.get("floor_area") or data["floor_area"] <= 0:
        raise ValueError("Укажите площадь пола больше нуля")
    if not data.get("ceiling_height") or data["ceiling_height"] <= 0:
        raise ValueError("Укажите высоту потолков больше нуля")
    return data


def _run(files, params, use_ai=True):
    parsed = {}
    warnings = []
    for label in ("A", "B"):
        storage = files.get(label)
        if not storage or not storage.filename:
            continue
        data = storage.read()
        if not data:
            raise NotAnEstimate(f"Файл сметы {label} пустой")
        est, warns = parse_estimate(data, storage.filename, use_ai=use_ai)
        parsed[label] = est
        warnings += [f"{label}: {w}" for w in warns]
    if "A" not in parsed:
        raise NotAnEstimate("Загрузите хотя бы одну смету")
    report = analyze(parsed.get("A"), params, parsed.get("B"), warnings)
    report["ai"] = check_ai_status()
    return report


@app.errorhandler(RequestEntityTooLarge)
def too_large(_):
    return jsonify(error=f"Файл слишком большой — максимум {MAX_UPLOAD_MB} МБ"), 413


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/status")
def status():
    return jsonify(check_ai_status())


@app.route("/api/demo", methods=["POST"])
def demo():
    try:
        params = _params_from(request.form)
        files = {}
        for label, name in (("A", "estimate_a.csv"), ("B", "estimate_b.csv")):
            path = SAMPLES_DIR / name
            if path.exists():
                class _Fake:
                    def __init__(self, filename, payload):
                        self.filename = filename
                        self._payload = payload
                    def read(self):
                        return self._payload
                files[label] = _Fake(name, path.read_bytes())
        return jsonify(_run(files, params))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except (NotAnEstimate, AIUnavailable) as exc:
        return jsonify(error=str(exc)), 400


@app.route("/api/analyze", methods=["POST"])
def analyze_route():
    try:
        params = _params_from(request.form)
        files = {
            "A": request.files.get("estimate_a"),
            "B": request.files.get("estimate_b"),
        }
        return jsonify(_run(files, params))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except NotAnEstimate as exc:
        return jsonify(error=f"Похоже, это не смета: {exc}. Ранее загруженная смета осталась на месте."), 400
    except AIUnavailable as exc:
        if exc.reason == "vision_required":
            return jsonify(error="Для фото нужен рабочий ключ Groq Vision. Пока загрузите .xlsx или .csv."), 400
        return jsonify(error=f"Нейросеть недоступна: {exc.reason}. Для таблиц доступна локальная проверка."), 400


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
