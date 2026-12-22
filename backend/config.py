import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

ROOT_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = ROOT_DIR / "frontend"
JOBS_DIR = ROOT_DIR / "jobs"
CACHE_DB_PATH = ROOT_DIR / "cache" / "lecture_cache.db"

JOBS_DIR.mkdir(parents=True, exist_ok=True)
CACHE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

# Keys are strictly loaded from environment variables or UI input (never hardcoded)
ENV_GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
ENV_BACKUP_GEMINI_API_KEY = os.getenv("BACKUP_GEMINI_API_KEY", "").strip()
ENV_OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "").strip()

DEFAULT_MODEL = os.getenv("DEFAULT_MODEL", "gemini-2.5-flash").strip()
FALLBACK_MODEL = os.getenv("FALLBACK_MODEL", "gemini-3.5-flash-lite").strip()
PORT = int(os.getenv("PORT", "8000"))

ALLOWED_AUDIO_EXTS = {
    ".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".wma", ".flac", ".webm", ".amr", ".3gp"
}
