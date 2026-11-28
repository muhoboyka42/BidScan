"""BidScan Flask server. The AI key stays on the server in .env."""
import hashlib
import io
import re
import uuid
from copy import deepcopy
from pathlib import Path
from statistics import median

from flask import Flask, jsonify, render_template, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

import history
from config import ALLOWED_IMAGE, ALLOWED_TABLE, MAX_UPLOAD_MB, SAMPLES_DIR
from engine import analyze
from parser import AIUnavailable, NotAnEstimate, UnsupportedFileFormat, check_ai_status, parse_estimate
from ontology import canonical_unit

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
history.init_db()


def _asset_version():
    """Change static URLs whenever static files change, so browsers reload them."""
    digest = hashlib.sha256()
    for name in ("app.js", "style.css"):
        digest.update((Path(__file__).resolve().parent / "static" / name).read_bytes())
    return digest.hexdigest()[:10]

_USER_ID_RE = re.compile(r"^[A-Za-z0-9_@.\-]{1,120}$")
_PARAM_FIELDS = ("floor_area", "ceiling_height", "rooms", "bathrooms", "perimeter", "wall_area")


def _user_id(value):
    value = str(value or "").strip()
    if _USER_ID_RE.fullmatch(value):
        return value
    return "user-" + uuid.uuid4().hex[:12]


def _params_from(form):
    data = {}
    for key in _PARAM_FIELDS:
        value = form.get(key, "")
        value = value.strip() if isinstance(value, str) else value
        if value in (None, ""):
            data[key] = None
            continue
        try:
            number = float(str(value).replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError(f"Field '{key}' must be a number.")
        if number < 0:
            raise ValueError(f"Field '{key}' cannot be negative.")
        data[key] = number
    for key in ("floor_area", "ceiling_height"):
        if data[key] is not None and data[key] <= 0:
            raise ValueError(f"Field '{key}' must be greater than zero.")
    return data


def _resolve_params(form_params, parsed, warnings):
    """Use entered values first, then values found inside the estimates.

    This makes the check work when the user forgets the fields at the top:
    the estimates themselves contain the object dimensions in most cases.
    """
    params, sources = {}, {}
    found = {}
    for label, est in (("A", parsed.get("A")), ("B", parsed.get("B"))):
        if not est:
            continue
        for key, entry in (est.get("object_info") or {}).items():
            if key not in _PARAM_FIELDS:
                continue
            value = entry.get("value") if isinstance(entry, dict) else entry
            evidence = entry.get("evidence") if isinstance(entry, dict) else ""
            found.setdefault(key, []).append((value, f"estimate {label}", evidence))

    def _differs(left, right):
        return abs(float(left) - float(right)) > max(0.01, abs(float(right)) * 0.02)

    for key in _PARAM_FIELDS:
        entered = form_params.get(key)
        recovered = [r for r in found.get(key, []) if r[0] is not None]
        if entered is not None:
            params[key] = entered
            sources[key] = {"source": "entered by user", "evidence": ""}
            for value, source, _ in recovered:
                if _differs(value, entered):
                    warnings.append(
                        f"Your '{key}' ({entered}) differs from the value found in {source} "
                        f"({value}); your value is used."
                    )
        elif recovered:
            params[key] = recovered[0][0]
            sources[key] = {"source": recovered[0][1], "evidence": recovered[0][2]}
            if len(recovered) > 1 and any(_differs(r[0], recovered[0][0]) for r in recovered[1:]):
                values = ", ".join(f"{r[1]}: {r[0]}" for r in recovered)
                warnings.append(f"Estimates disagree about '{key}' ({values}); estimate A is used.")
        else:
            params[key] = None

    if params.get("floor_area") is None:
        candidates = []
        for est in parsed.values():
            if not est:
                continue
            for item in est.get("items", []):
                if item.get("tag") in ("floor.screed", "floor.tile", "floor.laminate") \
                        and canonical_unit(item.get("unit")) == "m2" and item.get("qty"):
                    candidates.append(float(item["qty"]))
        if candidates:
            params["floor_area"] = round(median(candidates), 1)
            sources["floor_area"] = {
                "source": "inferred from floor work quantities",
                "evidence": "Median quantity of floor-area work lines in the estimate.",
            }
            warnings.append("Floor area was not stated directly; it was inferred from floor work quantities.")

    if params.get("ceiling_height") is None:
        params["ceiling_height"] = 2.7
        sources["ceiling_height"] = {
            "source": "assumption",
            "evidence": "Typical ceiling height; add the real height for geometry checks.",
        }
        warnings.append("Ceiling height was not found in the form or the estimate; 2.7 m was assumed.")

    return params, sources


def _run(files, form_params, user_id, use_ai=True):
    parsed, warnings, stored_files = {}, [], {}
    raw_uploads = {}
    for label in ("A", "B"):
        storage = files.get(label)
        if not storage or not storage.filename:
            continue
        ext = Path(storage.filename).suffix.lower()
        if ext not in ALLOWED_TABLE | ALLOWED_IMAGE:
            shown = ext or "no extension"
            raise UnsupportedFileFormat(
                f"File format '{shown}' is not supported. "
                "Supported formats: .xlsx, .csv, .png, .jpg, .jpeg, .webp."
            )
        data = storage.read()
        if not data:
            raise NotAnEstimate(f"Estimate {label} is empty.")
        raw_uploads[label] = (storage.filename, data)

    identical_bytes = (
        "A" in raw_uploads and "B" in raw_uploads and
        raw_uploads["A"][1] == raw_uploads["B"][1]
    )
    for label in ("A", "B"):
        if label not in raw_uploads:
            continue
        filename, data = raw_uploads[label]
        if label == "B" and identical_bytes:
            est = deepcopy(parsed["A"])
            warns = [w[3:] for w in warnings if w.startswith("A: ")]
        else:
            est, warns = parse_estimate(data, filename, use_ai=use_ai)
        parsed[label] = est
        stored_files[label] = {"filename": filename, "size": len(data), "bytes": data}
        warnings += [f"{label}: {w}" for w in warns]
    if "A" not in parsed and "B" in parsed:
        parsed["A"], parsed["B"] = parsed["B"], None
        stored_files["A"], stored_files["B"] = stored_files["B"], None
        warnings.append("Only one estimate was readable; it is shown as estimate A.")
    if "A" not in parsed:
        raise NotAnEstimate("Upload at least one estimate.")

    params, sources = _resolve_params(form_params, parsed, warnings)
    report = analyze(parsed.get("A"), params, parsed.get("B"), warnings,
                     param_sources=sources, identical_files=identical_bytes)
    report["ai"] = check_ai_status()

    file_meta = {k: {kk: vv for kk, vv in v.items() if kk != "bytes"}
                 for k, v in stored_files.items() if v}
    file_bytes = {k: (v["filename"], v["bytes"]) for k, v in stored_files.items() if v}
    payload = {
        "title": ("Estimate comparison" if parsed.get("B") else "Single estimate check"),
        "user_id": user_id,
        "form_params": form_params,
        "parameters": report["parameters"],
        "files": file_meta,
        "estimates": parsed,
        "report": report,
        "warnings": warnings,
        "ai": report["ai"],
    }
    saved = history.save_entry(user_id, payload, file_bytes)
    report["history"] = saved
    return report


@app.errorhandler(RequestEntityTooLarge)
def too_large(_):
    return jsonify(error=f"File is too large - the limit is {MAX_UPLOAD_MB} MB."), 413


@app.route("/")
def index():
    return render_template("index.html", asset_version=_asset_version())


@app.route("/api/status")
def status():
    return jsonify(check_ai_status())


@app.route("/api/demo", methods=["POST"])
def demo():
    try:
        params = _params_from(request.form)
        user_id = _user_id(request.form.get("user_id"))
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
        return jsonify(_run(files, params, user_id))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except UnsupportedFileFormat as exc:
        return jsonify(error=str(exc)), 400
    except (NotAnEstimate, AIUnavailable) as exc:
        return jsonify(error=str(exc)), 400


@app.route("/api/analyze", methods=["POST"])
def analyze_route():
    try:
        params = _params_from(request.form)
        user_id = _user_id(request.form.get("user_id"))
        files = {
            "A": request.files.get("estimate_a"),
            "B": request.files.get("estimate_b"),
        }
        return jsonify(_run(files, params, user_id))
    except ValueError as exc:
        return jsonify(error=str(exc)), 400
    except UnsupportedFileFormat as exc:
        return jsonify(error=str(exc)), 400
    except NotAnEstimate as exc:
        return jsonify(error=f"This does not look like an estimate: {exc}. "
                             "Previously selected files were not changed."), 400
    except AIUnavailable as exc:
        if exc.reason == "vision_required":
            return jsonify(error="AI Vision is unavailable. Please upload an .xlsx or .csv table."), 400
        return jsonify(error=f"The AI is unavailable ({exc.reason}). Tables can still be checked locally."), 400


@app.route("/api/history", methods=["GET"])
def history_list():
    user_id = request.args.get("user_id", "").strip()
    if not user_id:
        return jsonify(error="user_id is required."), 400
    return jsonify({"user_id": user_id, "entries": history.list_entries(user_id)})


@app.route("/api/history/<int:entry_id>", methods=["GET"])
def history_detail(entry_id):
    user_id = request.args.get("user_id", "").strip()
    if not user_id:
        return jsonify(error="user_id is required."), 400
    entry = history.get_entry(user_id, entry_id)
    if entry is None:
        return jsonify(error="History entry not found for this user ID."), 404
    return jsonify(entry)


@app.route("/api/history/<int:entry_id>", methods=["DELETE"])
def history_delete(entry_id):
    user_id = request.args.get("user_id", "").strip()
    if not user_id:
        return jsonify(error="user_id is required."), 400
    if not history.delete_entry(user_id, entry_id):
        return jsonify(error="History entry not found for this user ID."), 404
    return jsonify({"deleted": entry_id})


@app.route("/api/history/<int:entry_id>/file/<label>", methods=["GET"])
def history_file(entry_id, label):
    user_id = request.args.get("user_id", "").strip()
    if not user_id:
        return jsonify(error="user_id is required."), 400
    if label not in ("A", "B"):
        return jsonify(error="Unknown estimate label."), 400
    found = history.get_file(user_id, entry_id, label)
    if found is None:
        return jsonify(error="File not found for this history entry."), 404
    filename, content = found
    return send_file(io.BytesIO(content), as_attachment=True, download_name=filename,
                     mimetype="application/octet-stream")


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
