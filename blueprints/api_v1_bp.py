"""
blueprints/api_v1_bp.py — Endpoints API-First v1 (Stateless Bearer Auth, Healthchecks, OpenAPI).
"""
import logging
from flask import Blueprint, current_app, g, jsonify, request
from core.extensions import csrf, limiter
from core.health import verificar_prontidao
from core.security import (
    autorizar_acesso_entrega,
    gerar_api_token,
    get_current_user,
    require_auth,
    require_perm,
    resolver_escopo_usuario,
)
from core.text_utils import converter_data_iso_para_br
from services.auth import autenticar, buscar_usuario_para_zero_trust, eh_nivel_administrativo, Sessao
from services.database import buscar_entregas, buscar_registro_completo
from services.task_queue import listar_tarefas_recentes, obter_tarefa

logger = logging.getLogger("autodocs.api_v1")

api_v1_bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")
csrf.exempt(api_v1_bp)


def _ok(data=None, meta: dict | None = None, status: int = 200):
    payload = {"ok": True, "data": data, "request_id": getattr(g, "request_id", None)}
    if meta:
        payload["meta"] = meta
    return jsonify(payload), status


def _err(code: str, message: str, status: int = 400):
    return jsonify({
        "ok": False,
        "error": {"code": code, "message": message},
        "request_id": getattr(g, "request_id", None),
    }), status


# ── Healthchecks (Liveness & Readiness) ───────────────────────────────

@api_v1_bp.get("/healthz")
def healthz():
    return jsonify({"status": "alive"}), 200


@api_v1_bp.get("/readyz")
def readyz():
    payload, code = verificar_prontidao(session_type=current_app.config.get("SESSION_TYPE", ""))
    return jsonify(payload), code


# ── Autenticação Stateless (Bearer Token) ─────────────────────────────

@api_v1_bp.post("/auth/login")
@limiter.limit("10 per minute")
def api_login():
    dados = request.get_json(silent=True) or {}
    login_str = (dados.get("login") or "").strip()
    senha_str = dados.get("senha") or ""
    if not login_str or not senha_str:
        return _err("INVALID_CREDENTIALS", "Informe login e senha.", 400)

    ok, msg = autenticar(login_str, senha_str, ip=request.remote_addr)
    if not ok:
        return _err("UNAUTHORIZED", msg, 401)

    uid = Sessao.usuario_id()
    Sessao.encerrar()

    user_db = buscar_usuario_para_zero_trust(uid)
    if not user_db or not user_db.get("ativo"):
        return _err("FORBIDDEN", "Usuário inativo.", 403)

    token = gerar_api_token(user_db["id"], user_db["senha_hash"])
    return _ok({
        "token": token,
        "token_type": "Bearer",
        "expires_in": int(current_app.config.get("API_TOKEN_TTL", 28800)),
        "user": {
            "id": user_db["id"],
            "nome": user_db["nome"],
            "login": user_db["login"],
            "nivel": user_db["nivel"],
            "loja": user_db["loja"],
            "senha_padrao": user_db["senha_padrao"],
        },
    })


@api_v1_bp.post("/auth/refresh")
@require_auth
def api_refresh():
    user = get_current_user()
    user_db = buscar_usuario_para_zero_trust(user["id"])
    if not user_db or not user_db.get("ativo"):
        return _err("UNAUTHORIZED", "Usuário inválido ou inativo.", 401)
    token = gerar_api_token(user_db["id"], user_db["senha_hash"])
    return _ok({
        "token": token,
        "token_type": "Bearer",
        "expires_in": int(current_app.config.get("API_TOKEN_TTL", 28800)),
    })


@api_v1_bp.get("/auth/me")
@require_auth
def api_me():
    return _ok(get_current_user())


# ── Entregas (API-First com Zero Trust & Anti-IDOR) ───────────────────

@api_v1_bp.get("/entregas")
@require_auth
def api_listar_entregas():
    user = get_current_user()
    status = request.args.get("status", "agendado")
    data_filtro = request.args.get("data")
    if data_filtro and "-" in data_filtro:
        data_filtro = converter_data_iso_para_br(data_filtro)
    termo = request.args.get("q")
    loja_param = request.args.get("loja") or None

    limit_raw = request.args.get("limit")
    offset_raw = request.args.get("offset", "0")
    limit = None
    offset = 0
    if limit_raw is not None and str(limit_raw).strip() != "":
        try:
            limit = max(1, min(int(limit_raw), 1000))
            offset = max(0, int(offset_raw or 0))
        except (TypeError, ValueError):
            return _err("BAD_REQUEST", "Parâmetro limit/offset inválido.", 400)

    escopo = resolver_escopo_usuario(user, loja_param)
    if escopo["vazio"]:
        meta = {"total": 0}
        if limit is not None:
            meta.update({"limit": limit, "offset": offset})
        return _ok([], meta=meta)

    rows = buscar_entregas(
        status=status,
        data_filtro=data_filtro,
        termo_busca=termo,
        nome_usuario=escopo["nome_usuario"],
        loja_filtro=escopo["loja_filtro"],
        ordenar_desc=(status == "entregue"),
        limit=limit,
        offset=offset,
    )
    items = [
        {
            "id": r[0],
            "hora": r[1],
            "data": r[2],
            "veiculo": r[3],
            "cliente": r[4],
            "chassi": r[5],
            "vendedor": r[6],
            "status": r[7],
            "loja": r[8],
        }
        for r in rows
    ]
    meta = {"total": len(items)}
    if limit is not None:
        meta.update({"limit": limit, "offset": offset})
    return _ok(items, meta=meta)


@api_v1_bp.get("/entregas/<int:entrega_id>")
@require_auth
def api_obter_entrega(entrega_id: int):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return _err("NOT_FOUND", "Entrega não encontrada.", 404)
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return _err("FORBIDDEN", "Sem permissão para acessar esta entrega.", 403)
    return _ok(dados)


# ── Tarefas em Background (Fila Leve) ─────────────────────────────────

def _autorizar_consulta_job(job: dict, user: dict | None) -> bool:
    if not user:
        return False
    if eh_nivel_administrativo(user.get("nivel", "")):
        return True
    if job.get("usuario_id") is not None and int(job["usuario_id"]) == int(user.get("id", -1)):
        return True
    if user.get("nivel") == "entrega-tecnica" and job.get("loja"):
        escopo = resolver_escopo_usuario(user)
        loja_f = (escopo.get("loja_filtro") or "").strip().upper()
        return bool(loja_f) and job["loja"].strip().upper() == loja_f
    return False


@api_v1_bp.get("/jobs")
@require_auth
def api_listar_jobs():
    user = get_current_user()
    try:
        limite = max(1, min(int(request.args.get("limite", 30)), 100))
    except (TypeError, ValueError):
        return _err("BAD_REQUEST", "Parâmetro limite inválido.", 400)

    if eh_nivel_administrativo(user.get("nivel", "")):
        jobs = listar_tarefas_recentes(limite=limite, loja_filtro=request.args.get("loja") or None)
    else:
        jobs = listar_tarefas_recentes(limite=limite, usuario_id=user.get("id"))
    return _ok(jobs, meta={"total": len(jobs)})


@api_v1_bp.get("/jobs/<job_id>")
@require_auth
def api_obter_job(job_id: str):
    job = obter_tarefa(job_id)
    if not job:
        return _err("NOT_FOUND", "Tarefa não encontrada.", 404)
    if not _autorizar_consulta_job(job, get_current_user()):
        return _err("FORBIDDEN", "Sem permissão para consultar esta tarefa.", 403)
    return _ok(job)


# ── OpenAPI 3.0.3 Spec ────────────────────────────────────────────────

@api_v1_bp.get("/openapi.json")
@require_perm("ver_dashboard")
def openapi_spec():
    spec = {
        "openapi": "3.0.3",
        "info": {
            "title": "AutoDocs API",
            "version": "1.0.0",
            "description": "API-First Zero Trust para gestão de entregas AutoDocs.",
        },
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "SignedToken",
                }
            }
        },
        "security": [{"bearerAuth": []}],
        "paths": {
            "/api/v1/healthz": {"get": {"summary": "Liveness probe", "security": []}},
            "/api/v1/readyz": {"get": {"summary": "Readiness probe estendido", "security": []}},
            "/api/v1/auth/login": {"post": {"summary": "Autenticar e obter Bearer token", "security": []}},
            "/api/v1/auth/refresh": {"post": {"summary": "Renovar Bearer token"}},
            "/api/v1/auth/me": {"get": {"summary": "Perfil e permissões do usuário autenticado"}},
            "/api/v1/entregas": {"get": {"summary": "Listar entregas conforme escopo Zero Trust"}},
            "/api/v1/entregas/{id}": {"get": {"summary": "Detalhar entrega (com proteção anti-IDOR)"}},
            "/api/v1/jobs": {"get": {"summary": "Listar tarefas assíncronas recentes no escopo do usuário"}},
            "/api/v1/jobs/{job_id}": {"get": {"summary": "Consultar status de tarefa assíncrona"}},
        },
    }
    return jsonify(spec), 200
