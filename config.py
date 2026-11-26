"""Project settings. The AI key is kept only on the server in .env."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_env():
    path = BASE_DIR / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env()

# OpenAI-compatible ARK Cloud gateway (key from https://shop.ark-labs.cloud/dashboard)
AI_BASE_URL = os.getenv("AI_BASE_URL", "https://api.ark-labs.cloud/api/v1").strip()
AI_API_KEY = os.getenv("AI_API_KEY", "").strip()

# Qwen3.6 is a fast multimodal model: it reads tables and estimate photos.
# The others are fallbacks if the primary model is temporarily unavailable.
TEXT_MODELS = [
    m.strip() for m in os.getenv(
        "AI_TEXT_MODELS",
        "arklabsai/Qwen3.6-35B-A3B,arklabsai/Qwen3.8-Flash-Next,arklabsai/Qwen3.5-122B-A10B",
    ).split(",") if m.strip()
]
VISION_MODELS = [
    m.strip() for m in os.getenv(
        "AI_VISION_MODELS",
        "arklabsai/Qwen3.6-35B-A3B,arklabsai/Qwen3.5-122B-A10B",
    ).split(",") if m.strip()
]

REQUEST_TIMEOUT = float(os.getenv("AI_TIMEOUT", "40"))
UPLOAD_DIR = BASE_DIR / "uploads"
SAMPLES_DIR = BASE_DIR / "samples"
HISTORY_DB = BASE_DIR / "history.db"
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))

ALLOWED_TABLE = {".csv", ".txt", ".xlsx"}
ALLOWED_IMAGE = {".png", ".jpg", ".jpeg", ".webp"}
