"""blueprints/solicitacoes_bp.py — Gestor: confirmar/recusar solicitações de chat"""
from flask import Blueprint, abort, request, jsonify, render_template, session
from blueprints.auth_bp import login_required

solicitacoes_bp = Blueprint("solicitacoes", __name__, url_prefix="/solicitacoes")

_NIVEIS_GESTOR = ("entrega-tecnica", "admin")


def _check_gestor():
    return session.get("nivel", "") in _NIVEIS_GESTOR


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
    
    loja = None
    if session.get("nivel") == "entrega-tecnica" and session.get("loja"):
        loja = session.get("loja")
    elif request.args.get("loja"):
        loja = request.args.get("loja")
        
    rows   = listar_agendamentos_chat(status, loja=loja)
    return jsonify(rows)


@solicitacoes_bp.get("/api/count")
@login_required
def api_count():
    if not _check_gestor():
        return jsonify({"count": 0})
    from services.database import contar_pendentes_chat
    
    loja = None
    if session.get("nivel") == "entrega-tecnica" and session.get("loja"):
        loja = session.get("loja")
        
    count = contar_pendentes_chat(loja=loja)
    
    # Se for admin, também soma os vínculos de vendedor pendentes
    if session.get("nivel") == "admin":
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
    if session.get("nivel") == "entrega-tecnica":
        loja_user = (session.get("loja") or "").strip().upper()
        loja_ag = (ag.get("loja") or "").strip().upper()
        if not loja_user or loja_user != loja_ag:
            return jsonify({"ok": False, "msg": "Sem permissão para solicitação de outra loja"}), 403
    if data != ag.get("data_desejada","") or hora != ag.get("hora_desejada",""):
        if not motivo:
            return jsonify({"ok": False, "msg": "Informe o motivo da alteração de data/hora"}), 400
    ok = confirmar_agendamento_chat(id, session["nome"], data, hora, veiculo, motivo)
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
    dados  = request.get_json() or {}
    motivo = (dados.get("motivo") or "").strip()
    from services.database import recusar_agendamento_chat
    ok = recusar_agendamento_chat(id, session["nome"], motivo)
    return jsonify({"ok": ok, "msg": "Recusado." if ok else "Erro ao recusar."})


@solicitacoes_bp.get("/api/vinculos")
@login_required
def api_listar_vinculos():
    if session.get("nivel") != "admin":
        abort(403)
    status = request.args.get("status") or None
    from services.database import listar_solicitacoes_vinculo
    rows = listar_solicitacoes_vinculo(status)
    return jsonify(rows)


@solicitacoes_bp.post("/api/vinculos/<int:id>/aprovar")
@login_required
def api_aprovar_vinculo(id):
    if session.get("nivel") != "admin":
        abort(403)
    from services.database import responder_solicitacao_vinculo
    ok = responder_solicitacao_vinculo(id, "aprovado", session["nome"])
    return jsonify({"ok": ok, "msg": "Aprovado com sucesso." if ok else "Erro ao aprovar."})


@solicitacoes_bp.post("/api/vinculos/<int:id>/recusar")
@login_required
def api_recusar_vinculo(id):
    if session.get("nivel") != "admin":
        abort(403)
    from services.database import responder_solicitacao_vinculo
    ok = responder_solicitacao_vinculo(id, "recusado", session["nome"])
    return jsonify({"ok": ok, "msg": "Recusado com sucesso." if ok else "Erro ao recusar."})
