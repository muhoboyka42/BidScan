"""Настройки проекта. Ключ хранится только на сервере в .env."""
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

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODELS_URL = os.getenv("GROQ_MODELS_URL", "https://api.groq.com/openai/v1/models")
GROQ_CHAT_URL = os.getenv("GROQ_CHAT_URL", "https://api.groq.com/openai/v1/chat/completions")

# Порядок пробуется сверху вниз: если модель недоступна — берём следующую.
TEXT_MODELS = [
    m.strip() for m in os.getenv(
        "GROQ_TEXT_MODELS",
        "llama-3.3-70b-versatile,llama-3.1-8b-instant,openai/gpt-oss-120b",
    ).split(",") if m.strip()
]
VISION_MODELS = [
    m.strip() for m in os.getenv(
        "GROQ_VISION_MODELS",
        "meta-llama/llama-4-scout-17b-16e-instruct,llama-3.2-90b-vision-preview,llama-3.2-11b-vision-preview",
    ).split(",") if m.strip()
]

REQUEST_TIMEOUT = float(os.getenv("GROQ_TIMEOUT", "25"))
UPLOAD_DIR = BASE_DIR / "uploads"
SAMPLES_DIR = BASE_DIR / "samples"
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "10"))

ALLOWED_TABLE = {".csv", ".txt", ".xlsx"}
ALLOWED_IMAGE = {".png", ".jpg", ".jpeg", ".webp"}
