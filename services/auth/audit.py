"""
services/auth/audit.py — Auditoria de autenticação e acessos (`log_acesso`).
"""
from datetime import datetime

from services.auth._ctx import _conn, logger


def _registrar_log_acesso(login: str, acao: str, detalhe: str = ""):
    try:
        with _conn() as conn:
            conn.execute(
                "INSERT INTO log_acesso (timestamp, login, acao, detalhe) VALUES (?,?,?,?)",
                (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), login, acao, detalhe),
            )
    except Exception as e:
        logger.error(f"Erro ao registrar log de acesso: {e}")


def get_log_acesso(limite: int = 200) -> list[dict]:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT timestamp, login, acao, detalhe "
            "FROM log_acesso ORDER BY id DESC LIMIT ?",
            (limite,),
        )
        cols = ["timestamp", "login", "acao", "detalhe"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]
