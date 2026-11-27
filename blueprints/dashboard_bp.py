"""blueprints/dashboard_bp.py — Dashboard de métricas e atividade"""
from flask import Blueprint, jsonify, request, render_template
from blueprints.auth_bp import perm_required
from core.security import get_current_user, resolver_escopo_usuario
from services.database import get_metricas, get_entregas_hoje, get_logs
from services.contacts_db import entregas_pendentes_48h

dashboard_bp = Blueprint("dashboard", __name__, url_prefix="/dashboard")


def _loja_filtro_do_request():
    """Admin pode filtrar por ?loja=X; entrega-tecnica é restrito à própria loja; consultor às suas lojas."""
    escopo = resolver_escopo_usuario(get_current_user(), request.args.get("loja"))
    if escopo["vazio"]:
        return ["__SEM_LOJA__"]
    return escopo["loja_filtro"]


@dashboard_bp.get("/")
@perm_required("ver_dashboard")
def pagina():
    user = get_current_user() or {}
    nivel = user.get("nivel", "")
    lojas = []
    if nivel in ("admin", "admin-operacional"):
        from services.database import get_lojas_disponiveis
        lojas = get_lojas_disponiveis()
    elif nivel == "consultor":
        lojas_user = user.get("lojas")
        if lojas_user is None:
            from services.database import get_lojas_disponiveis
            lojas = get_lojas_disponiveis()
        else:
            lojas = list(lojas_user)
    return render_template("dashboard.html", lojas=lojas)


@dashboard_bp.get("/api/metricas")
@perm_required("ver_dashboard")
def api_metricas():
    return jsonify(get_metricas(loja_filtro=_loja_filtro_do_request()))


@dashboard_bp.get("/api/hoje")
@perm_required("ver_dashboard")
def api_hoje():
    return jsonify(get_entregas_hoje(loja_filtro=_loja_filtro_do_request()))


@dashboard_bp.get("/api/pendentes")
@perm_required("ver_dashboard")
def api_pendentes():
    return jsonify(entregas_pendentes_48h(loja_filtro=_loja_filtro_do_request()))


@dashboard_bp.get("/api/logs")
@perm_required("ver_todos_logs")
def api_logs():
    try:
        limite = max(1, min(int(request.args.get("limite", 50)), 1000))
    except (TypeError, ValueError):
        limite = 50
    rows = get_logs(limite)
    return jsonify([{
        "timestamp": r[0], "usuario": r[1], "acao": r[2],
        "entrega_id": r[3], "detalhe": r[4],
    } for r in rows])
