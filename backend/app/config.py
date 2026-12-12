from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = ROOT / ".env"


def load_env() -> None:
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip())


load_env()

DATA = ROOT / "data"
DERIVED = DATA / "derived"
UPLOADS = DATA / "uploads"
DB_PATH = DATA / "app.db"
MENU_CSV = DATA / "紫荆菜谱总表.csv"

LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "deepseek").strip().lower()
CURSOR_API_KEY = os.environ.get("CURSOR_API_KEY", "").strip()
CURSOR_MODEL = os.environ.get("CURSOR_MODEL", "composer-2.5").strip()
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com").strip().rstrip("/")
DEEPSEEK_MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-chat").strip()
DEMO_DISPLAY_NAME = os.environ.get("DEMO_DISPLAY_NAME", "演示同学").strip() or "演示同学"
DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo123")
