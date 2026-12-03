"""
core/health.py — Verificações de prontidão (`/readyz`) do AutoDocs.
"""
from __future__ import annotations

import logging
import os
import shutil

from core import paths
from core.db import get_db_conn
from core.libreoffice import soffice_exe

logger = logging.getLogger("autodocs.health")


def _caminho_existente_para_disco() -> str:
    for candidato in (paths.ASSINATURAS_DIR, paths.BACKUPS_DIR, paths.DATA_DIR, paths.BASE_DIR):
        atual = os.path.abspath(candidato)
        while atual and not os.path.exists(atual):
            pai = os.path.dirname(atual)
            if pai == atual:
                break
            atual = pai
        if atual and os.path.exists(atual):
            return atual
    return os.path.abspath(paths.BASE_DIR)


def verificar_prontidao(min_disk_mb: int | None = None, session_type: str = "") -> tuple[dict, int]:
    """Verifica disponibilidade de SQLite, LibreOffice headless e espaço livre em disco."""
    if min_disk_mb is None:
        try:
            min_disk_mb = max(1, int(os.getenv("AUTODOCS_MIN_DISK_MB", "100")))
        except (TypeError, ValueError):
            min_disk_mb = 100

    db_ok = False
    try:
        with get_db_conn() as conn:
            conn.execute("SELECT 1")
        db_ok = True
    except Exception:
        logger.exception("Falha na verificação do SQLite em /readyz")

    exe = soffice_exe()
    soffice_ok = bool(exe)

    free_mb = 0.0
    disk_ok = False
    try:
        alvo_disco = _caminho_existente_para_disco()
        usage = shutil.disk_usage(alvo_disco)
        free_mb = round(usage.free / (1024 * 1024), 1)
        disk_ok = free_mb >= float(min_disk_mb)
    except Exception:
        logger.exception("Falha ao verificar espaço em disco em /readyz")

    pronto = db_ok and disk_ok
    payload = {
        "status": "ready" if pronto else "degraded",
        "database": "ok" if db_ok else "unavailable",
        "soffice": {
            "disponivel": soffice_ok,
            "status": "ok" if soffice_ok else "indisponivel",
        },
        "disk": {
            "free_mb": free_mb,
            "min_required_mb": min_disk_mb,
            "ok": disk_ok,
        },
    }
    if session_type:
        payload["session_backend"] = session_type
    return payload, (200 if pronto else 503)
