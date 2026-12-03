"""
services/task_queue.py — Fila assíncrona leve com retry e persistência em SQLite (`background_jobs`).

Projetada para desacoplar tarefas de rede lentas (envio de e-mail SMTP com anexo e submissão
em lote ao Google Forms) sem exigir um broker separado, mantendo estado consultável por
todos os workers Gunicorn via tabela `background_jobs`.
"""
from __future__ import annotations

import atexit
from concurrent.futures import Future, ThreadPoolExecutor, wait as wait_futures
from datetime import datetime
import json
import logging
import os
import threading
import time
import uuid
from typing import Any, Callable

from core.db import get_db_conn
from services.repositories._ctx import db_name

logger = logging.getLogger("autodocs.task_queue")

_EXECUTOR: ThreadPoolExecutor | None = None
_EXECUTOR_LOCK = threading.Lock()
_FUTURES_ATIVOS: set[Future] = set()
_FUTURES_LOCK = threading.Lock()


def _max_workers() -> int:
    try:
        return max(1, min(8, int(os.getenv("AUTODOCS_TASK_WORKERS", "2"))))
    except (TypeError, ValueError):
        return 2


def _obter_executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is None:
            _EXECUTOR = ThreadPoolExecutor(
                max_workers=_max_workers(),
                thread_name_prefix="autodocs-bg",
            )
        return _EXECUTOR


def _encerrar_pool() -> None:
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is not None:
            _EXECUTOR.shutdown(wait=False, cancel_futures=False)
            _EXECUTOR = None


atexit.register(_encerrar_pool)


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _interpretar_resultado(res: Any) -> tuple[bool, dict, str]:
    if isinstance(res, tuple) and len(res) >= 2:
        ok = bool(res[0])
        msg = str(res[1] or "")
        return ok, {"ok": ok, "msg": msg}, ("" if ok else msg)
    if isinstance(res, dict):
        if "ok" in res:
            ok = bool(res["ok"])
            err = "" if ok else str(res.get("msg") or "Falha na execução da tarefa.")
            return ok, res, err
        if "sucessos" in res and "erros" in res:
            sucessos = int(res.get("sucessos", 0))
            erros = int(res.get("erros", 0))
            ok = erros == 0 and sucessos > 0
            err = "" if ok else f"Envio parcial ou com falhas (sucessos={sucessos}, erros={erros})."
            return ok, res, err
        return True, res, ""
    if isinstance(res, bool):
        return res, {"ok": res}, ("" if res else "Falha na execução da tarefa.")
    return True, {"valor": "" if res is None else str(res)}, ""


def _atualizar_job(
    target_db: str,
    job_id: str,
    *,
    status: str,
    tentativas: int,
    resultado: dict | None = None,
    erro: str = "",
) -> None:
    res_json = json.dumps(resultado or {}, ensure_ascii=False, default=str)
    with get_db_conn(target_db) as conn:
        conn.execute(
            """
            UPDATE background_jobs
               SET status = ?, tentativas = ?, resultado_json = ?, erro = ?, atualizado_em = ?
             WHERE job_id = ?
            """,
            (status, tentativas, res_json, erro[:1000], _agora(), job_id),
        )


def _formatar_linha_job(row) -> dict:
    item = dict(row)
    raw_res = item.pop("resultado_json", "{}") or "{}"
    try:
        item["resultado"] = json.loads(raw_res)
    except (TypeError, ValueError):
        item["resultado"] = {}
    return item


def enfileirar_tarefa(
    tipo: str,
    fn: Callable[[], Any],
    *,
    max_tentativas: int = 3,
    backoff_segundos: float = 1.5,
    criado_por: str = "",
    usuario_id: int | None = None,
    loja: str = "",
    entrega_id: int | None = None,
    resumo: str = "",
    on_complete: Callable[[bool, dict, str], None] | None = None,
) -> str:
    """Enfileira tarefa assíncrona em background com retry e grava progresso em `background_jobs`."""
    job_id = uuid.uuid4().hex[:16]
    tentativas_max = max(1, int(max_tentativas))
    backoff = max(0.0, float(backoff_segundos))
    target_db = db_name()
    agora = _agora()

    with get_db_conn(target_db) as conn:
        conn.execute(
            """
            INSERT INTO background_jobs (
                job_id, tipo, status, tentativas, max_tentativas,
                criado_por, usuario_id, loja, entrega_id, resumo,
                resultado_json, erro, criado_em, atualizado_em
            ) VALUES (?, ?, 'pendente', 0, ?, ?, ?, ?, ?, ?, '{}', '', ?, ?)
            """,
            (
                job_id,
                str(tipo or "tarefa")[:64],
                tentativas_max,
                str(criado_por or "")[:120],
                usuario_id,
                str(loja or "")[:80],
                entrega_id,
                str(resumo or "")[:240],
                agora,
                agora,
            ),
        )

    def _runner() -> None:
        ok = False
        resultado: dict = {}
        erro = ""

        for tentativa in range(1, tentativas_max + 1):
            try:
                _atualizar_job(target_db, job_id, status="executando", tentativas=tentativa)
                res_bruto = fn()
                ok, resultado, erro = _interpretar_resultado(res_bruto)
            except Exception as exc:
                ok = False
                resultado = {"ok": False, "msg": str(exc)}
                erro = str(exc) or exc.__class__.__name__
                logger.warning("Erro na tarefa %s (%s) tentativa %d/%d: %s", job_id, tipo, tentativa, tentativas_max, erro)

            if ok:
                break
            if tentativa < tentativas_max and backoff > 0:
                time.sleep(backoff * tentativa)

        status_final = "concluido" if ok else "falhou"
        try:
            _atualizar_job(
                target_db,
                job_id,
                status=status_final,
                tentativas=tentativa,
                resultado=resultado,
                erro=erro,
            )
        except Exception as exc:
            logger.error("Falha ao gravar status final do job %s: %s", job_id, exc)

        if on_complete is not None:
            try:
                on_complete(ok, resultado, erro)
            except Exception as exc:
                logger.warning("Erro no callback on_complete do job %s: %s", job_id, exc)

    executor = _obter_executor()
    fut = executor.submit(_runner)
    with _FUTURES_LOCK:
        _FUTURES_ATIVOS.add(fut)
    fut.add_done_callback(lambda f: _remover_future(f))
    return job_id


def _remover_future(fut: Future) -> None:
    with _FUTURES_LOCK:
        _FUTURES_ATIVOS.discard(fut)


def obter_tarefa(job_id: str) -> dict | None:
    """Consulta o estado atual de uma tarefa em `background_jobs`."""
    if not job_id or not str(job_id).strip():
        return None
    with get_db_conn(db_name(), row_factory=True) as conn:
        row = conn.execute(
            "SELECT * FROM background_jobs WHERE job_id = ?",
            (str(job_id).strip(),),
        ).fetchone()
        return _formatar_linha_job(row) if row else None


def listar_tarefas_recentes(
    limite: int = 30,
    usuario_id: int | None = None,
    loja_filtro: str | None = None,
) -> list[dict]:
    """Lista tarefas recentes filtradas opcionalmente por usuário ou loja."""
    lim = max(1, min(int(limite), 200))
    clausulas: list[str] = []
    params: list[Any] = []
    if usuario_id is not None:
        clausulas.append("usuario_id = ?")
        params.append(int(usuario_id))
    if loja_filtro:
        clausulas.append("UPPER(loja) = UPPER(?)")
        params.append(loja_filtro.strip())

    where_sql = f"WHERE {' AND '.join(clausulas)}" if clausulas else ""
    with get_db_conn(db_name(), row_factory=True) as conn:
        rows = conn.execute(
            f"SELECT * FROM background_jobs {where_sql} ORDER BY criado_em DESC, rowid DESC LIMIT ?",
            (*params, lim),
        ).fetchall()
        return [_formatar_linha_job(r) for r in rows]


def aguardar_tarefas(timeout: float = 10.0) -> bool:
    """Aguarda a conclusão das tarefas em andamento (útil em testes e desligamento)."""
    prazo = time.monotonic() + max(0.1, float(timeout))
    while True:
        with _FUTURES_LOCK:
            pendentes = list(_FUTURES_ATIVOS)
        if not pendentes:
            return True
        restante = prazo - time.monotonic()
        if restante <= 0:
            return False
        wait_futures(pendentes, timeout=restante)
