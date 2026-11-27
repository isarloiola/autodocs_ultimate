"""blueprints/solicitacoes_bp.py — Gestor: confirmar/recusar solicitações de chat"""
from flask import Blueprint, abort, request, jsonify, render_template, session
from blueprints.auth_bp import login_required
from core.security import get_current_user

solicitacoes_bp = Blueprint("solicitacoes", __name__, url_prefix="/solicitacoes")

_NIVEIS_GESTOR = ("entrega-tecnica", "admin", "admin-operacional")
_NIVEIS_ADMIN = ("admin", "admin-operacional")


def _user_atual() -> dict:
    user = get_current_user()
    if user:
        return user
    return {
        "nivel": session.get("nivel", ""),
        "loja": session.get("loja", ""),
        "nome": session.get("nome", "Sistema"),
    }


def _check_gestor():
    return _user_atual().get("nivel", "") in _NIVEIS_GESTOR


@solicitacoes_bp.get("/")
@login_required
def pagina():
    if not _check_gestor():
        abort(403)
    return render_template("solicitacoes/lista.html")


@solicitacoes_bp.get("/api/")
@login_required
def api_listar():
    if not _check_gestor():
        abort(403)
    from services.database import listar_agendamentos_chat
    status = request.args.get("status") or None
    user = _user_atual()
    nivel = user.get("nivel", "")

    loja = None
    if nivel == "entrega-tecnica":
        loja_u = (user.get("loja") or "").strip().upper()
        if not loja_u:
            return jsonify([])
        loja = loja_u
    elif request.args.get("loja"):
        loja = request.args.get("loja")

    rows = listar_agendamentos_chat(status, loja=loja)
    return jsonify(rows)


@solicitacoes_bp.get("/api/count")
@login_required
def api_count():
    if not _check_gestor():
        return jsonify({"count": 0})
    from services.database import contar_pendentes_chat
    user = _user_atual()
    nivel = user.get("nivel", "")

    loja = None
    if nivel == "entrega-tecnica":
        loja_u = (user.get("loja") or "").strip().upper()
        if not loja_u:
            return jsonify({"count": 0})
        loja = loja_u

    count = contar_pendentes_chat(loja=loja)

    # Se for admin ou admin-operacional, também soma os vínculos de vendedor pendentes
    if nivel in _NIVEIS_ADMIN:
        from services.database import listar_solicitacoes_vinculo
        try:
            count += len(listar_solicitacoes_vinculo("pendente"))
        except Exception:
            pass

    return jsonify({"count": count})


@solicitacoes_bp.post("/api/<int:id>/confirmar")
@login_required
def api_confirmar(id):
    if not _check_gestor():
        abort(403)
    user     = _user_atual()
    dados    = request.get_json() or {}
    data     = (dados.get("data_confirmada")  or "").strip()
    hora     = (dados.get("hora_confirmada")  or "").strip()
    veiculo  = (dados.get("veiculo")          or "").strip()
    motivo   = (dados.get("motivo_alteracao") or "").strip()
    if not data or not hora:
        return jsonify({"ok": False, "msg": "Data e hora são obrigatórios"}), 400
    if not veiculo:
        return jsonify({"ok": False, "msg": "Selecione o veículo"}), 400
    # Se data/hora divergem da solicitação, motivo é obrigatório
    from services.database import get_agendamento_chat, confirmar_agendamento_chat
    ag = get_agendamento_chat(id)
    if not ag:
        return jsonify({"ok": False, "msg": "Solicitação não encontrada"}), 404
    if user.get("nivel") == "entrega-tecnica":
        loja_user = (user.get("loja") or "").strip().upper()
        loja_ag = (ag.get("loja") or "").strip().upper()
        if not loja_user or loja_user != loja_ag:
            return jsonify({"ok": False, "msg": "Sem permissão para solicitação de outra loja"}), 403
    if data != ag.get("data_desejada","") or hora != ag.get("hora_desejada",""):
        if not motivo:
            return jsonify({"ok": False, "msg": "Informe o motivo da alteração de data/hora"}), 400
    ok = confirmar_agendamento_chat(id, user.get("nome", "Sistema"), data, hora, veiculo, motivo)
    entrega_id = None
    if ok:
        ag_atualizado = get_agendamento_chat(id)
        if ag_atualizado:
            entrega_id = ag_atualizado.get("entrega_id")
    return jsonify({
        "ok": ok,
        "msg": "Confirmado com sucesso." if ok else "Erro ao confirmar.",
        "entrega_id": entrega_id
    })


@solicitacoes_bp.post("/api/<int:id>/recusar")
@login_required
def api_recusar(id):
    if not _check_gestor():
        abort(403)
    user   = _user_atual()
    dados  = request.get_json() or {}
    motivo = (dados.get("motivo") or "").strip()
    from services.database import get_agendamento_chat, recusar_agendamento_chat
    ag = get_agendamento_chat(id)
    if not ag:
        return jsonify({"ok": False, "msg": "Solicitação não encontrada"}), 404
    if user.get("nivel") == "entrega-tecnica":
        loja_user = (user.get("loja") or "").strip().upper()
        loja_ag = (ag.get("loja") or "").strip().upper()
        if not loja_user or loja_user != loja_ag:
            return jsonify({"ok": False, "msg": "Sem permissão para solicitação de outra loja"}), 403
    ok = recusar_agendamento_chat(id, user.get("nome", "Sistema"), motivo)
    return jsonify({"ok": ok, "msg": "Recusado." if ok else "Erro ao recusar."})


@solicitacoes_bp.get("/api/vinculos")
@login_required
def api_listar_vinculos():
    if _user_atual().get("nivel") not in _NIVEIS_ADMIN:
        abort(403)
    status = request.args.get("status") or None
    from services.database import listar_solicitacoes_vinculo
    rows = listar_solicitacoes_vinculo(status)
    return jsonify(rows)


@solicitacoes_bp.post("/api/vinculos/<int:id>/aprovar")
@login_required
def api_aprovar_vinculo(id):
    user = _user_atual()
    if user.get("nivel") not in _NIVEIS_ADMIN:
        abort(403)
    from services.database import responder_solicitacao_vinculo
    ok = responder_solicitacao_vinculo(id, "aprovado", user.get("nome", "Sistema"))
    return jsonify({"ok": ok, "msg": "Aprovado com sucesso." if ok else "Erro ao aprovar."})


@solicitacoes_bp.post("/api/vinculos/<int:id>/recusar")
@login_required
def api_recusar_vinculo(id):
    user = _user_atual()
    if user.get("nivel") not in _NIVEIS_ADMIN:
        abort(403)
    from services.database import responder_solicitacao_vinculo
    ok = responder_solicitacao_vinculo(id, "recusado", user.get("nome", "Sistema"))
    return jsonify({"ok": ok, "msg": "Recusado com sucesso." if ok else "Erro ao recusar."})
