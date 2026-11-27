"""
core/db.py — Gerenciador centralizado de conexões SQLite otimizado para alta concorrência (Linux/Gunicorn).
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
from core import paths

_wal_initialized: set[str] = set()
_wal_lock = threading.Lock()


def _configurar_pragmas(conn: sqlite3.Connection, db_path: str, foreign_keys: bool = True):
    conn.execute("PRAGMA busy_timeout=10000")
    chave = os.path.realpath(os.path.abspath(db_path))
    with _wal_lock:
        if chave not in _wal_initialized:
            conn.execute("PRAGMA journal_mode=WAL")
            _wal_initialized.add(chave)
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    if foreign_keys:
        conn.execute("PRAGMA foreign_keys=ON")


@contextmanager
def get_db_conn(db_path: str | None = None, row_factory: bool = False):
    """
    Context manager para conexão ao banco principal (entregas.db por padrão).
    Aplica WAL mode, busy_timeout e commit/rollback automático.
    """
    alvo = db_path or paths.DB_NAME
    if os.path.dirname(alvo):
        os.makedirs(os.path.dirname(alvo), exist_ok=True)
    conn = sqlite3.connect(alvo, timeout=10)
    if row_factory:
        conn.row_factory = sqlite3.Row
    _configurar_pragmas(conn, alvo, foreign_keys=True)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


@contextmanager
def get_config_conn(config_path: str | None = None):
    """Context manager para conexão ao banco de configurações (config.db por padrão)."""
    alvo = config_path or paths.CONFIG_DB
    if os.path.dirname(alvo):
        os.makedirs(os.path.dirname(alvo), exist_ok=True)
    conn = sqlite3.connect(alvo, timeout=10)
    _configurar_pragmas(conn, alvo, foreign_keys=False)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
