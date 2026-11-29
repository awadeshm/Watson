"""Paths and settings. Secrets come from .env (gitignored) or the macOS Keychain."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.environ.get("WATSON_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.environ.get("WATSON_DB", DATA_DIR / "watson.db"))
REPOS_DIR = DATA_DIR / "repos"
LOG_DIR = DATA_DIR / "logs"

# "Today" and due dates are in my local time.
TZ = ZoneInfo(os.environ.get("WATSON_TZ", "Asia/Kolkata"))

BOARD_URL = os.environ.get("WATSON_BOARD_URL", "https://watson.awade.sh").rstrip("/")
