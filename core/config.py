"""
config.py — Configurações Web & API-First do AutoDocs (Linux Production Ready)
"""
import logging
import os
import secrets
from dotenv import load_dotenv
from core.paths import BASE_DIR, DB_NAME, CONFIG_DB, PASTA_ARQUIVOS, SESSION_DIR

load_dotenv()

logger = logging.getLogger("autodocs.config")
_REDIS_URL = os.getenv("REDIS_URL", "").strip()


def resolver_config_redis(redis_url: str | None = None) -> dict:
    """Resolve configuração Redis para sessão e rate limiter com fallback seguro para local."""
    url = (os.getenv("REDIS_URL", "") if redis_url is None else redis_url).strip()
    if not url:
        return {
            "ativo": False,
            "session_type": "cachelib",
            "session_redis": None,
            "ratelimit_uri": "memory://",
            "motivo": "desabilitado",
        }
    try:
        import redis as _redis

        client = _redis.from_url(url, socket_connect_timeout=1.5, socket_timeout=1.5)
        client.ping()
        return {
            "ativo": True,
            "session_type": "redis",
            "session_redis": client,
            "ratelimit_uri": url,
            "motivo": "conectado",
        }
    except Exception as exc:
        logger.warning(
            "REDIS_URL definido, mas indisponível (%s). Usando cachelib/memory:// local.",
            exc,
        )
        return {
            "ativo": False,
            "session_type": "cachelib",
            "session_redis": None,
            "ratelimit_uri": "memory://",
            "motivo": f"fallback: {exc}",
        }


_REDIS_CFG = resolver_config_redis(_REDIS_URL)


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

    # Escalabilidade horizontal: usa Redis se REDIS_URL estiver ativo; senão Cachelib/Memory
    REDIS_ATIVO = _REDIS_CFG["ativo"]
    if _REDIS_CFG["ativo"]:
        SESSION_TYPE          = "redis"
        SESSION_REDIS         = _REDIS_CFG["session_redis"]
        RATELIMIT_STORAGE_URI = _REDIS_CFG["ratelimit_uri"]
        RATELIMIT_STORAGE_URL = _REDIS_CFG["ratelimit_uri"]
    else:
        SESSION_TYPE          = "cachelib"
        SESSION_DIR           = SESSION_DIR
        RATELIMIT_STORAGE_URI = "memory://"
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
