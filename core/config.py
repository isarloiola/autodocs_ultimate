"""
config.py — Configurações Web & API-First do AutoDocs (Linux Production Ready)
"""
import os
import secrets
from dotenv import load_dotenv
from core.paths import BASE_DIR, DB_NAME, CONFIG_DB, PASTA_ARQUIVOS, SESSION_DIR

load_dotenv()

_REDIS_URL = os.getenv("REDIS_URL", "").strip()


class Config:
    SECRET_KEY                 = os.getenv("SECRET_KEY", "").strip()
    API_TOKEN_TTL              = int(os.getenv("API_TOKEN_TTL", "28800"))
    TEMPLATES_AUTO_RELOAD      = False
    SESSION_PERMANENT          = False
    SESSION_COOKIE_HTTPONLY    = True
    SESSION_COOKIE_SAMESITE    = "Lax"
    SESSION_COOKIE_SECURE      = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"
    PERMANENT_SESSION_LIFETIME = 28800
    MAX_CONTENT_LENGTH         = 32 * 1024 * 1024
    TRUSTED_PROXIES            = int(os.getenv("TRUSTED_PROXIES", "1"))

    DB_NAME                    = DB_NAME
    CONFIG_DB                  = CONFIG_DB
    PASTA_ARQUIVOS             = PASTA_ARQUIVOS

    # Escalabilidade horizontal: usa Redis se REDIS_URL estiver definido; senão Cachelib/Memory
    if _REDIS_URL:
        import redis as _redis
        SESSION_TYPE          = "redis"
        SESSION_REDIS         = _redis.from_url(_REDIS_URL)
        RATELIMIT_STORAGE_URL = _REDIS_URL
    else:
        SESSION_TYPE          = "cachelib"
        SESSION_DIR           = SESSION_DIR
        RATELIMIT_STORAGE_URL = "memory://"

    RATELIMIT_DEFAULT = "300 per minute"


class DevelopmentConfig(Config):
    SECRET_KEY = os.getenv("SECRET_KEY", "").strip() or secrets.token_hex(32)
    DEBUG = True
    TEMPLATES_AUTO_RELOAD = True


class ProductionConfig(Config):
    DEBUG = False


config = {
    "development": DevelopmentConfig,
    "production":  ProductionConfig,
    "default":     ProductionConfig,
}
