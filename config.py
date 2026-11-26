import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
if local_app_data := os.getenv("LOCALAPPDATA"):
    load_dotenv(Path(local_app_data) / "GADUrcuqui" / "Suministros" / ".env")


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() in ("1", "true")

    MYSQL_HOST = os.getenv("DB_HOST", "127.0.0.1")
    MYSQL_PORT = int(os.getenv("DB_PORT", "3306"))
    MYSQL_USER = os.getenv("DB_USER", "root")
    MYSQL_PASSWORD = os.getenv("DB_PASSWORD", "")
    MYSQL_DB = os.getenv("DB_NAME", "gad_urcuqui_solicitudes")
    MYSQL_CHARSET = "utf8mb4"
    MYSQL_CURSORCLASS = "DictCursor"
