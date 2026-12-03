"""blueprints/confirmacoes_bp.py — Confirmações de entrega via WhatsApp e E-mail"""
from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import login_required, perm_required
from core.security import autorizar_acesso_entrega, get_current_user, resolver_escopo_usuario
from services.contacts_db import (
    listar_confirmacoes, registrar_confirmacao,
    listar_templates, entregas_pendentes_48h,
)
from services.database import buscar_registro_completo
from services.whatsapp_sender import gerar_link_whatsapp

confirmacoes_bp = Blueprint("confirmacoes", __name__, url_prefix="/confirmacoes")


@confirmacoes_bp.get("/<int:entrega_id>")
@perm_required("confirmar_entrega")
def pagina(entrega_id):
    from services.database import buscar_registro_completo as _buscar
    dados = _buscar(entrega_id)
    if not dados:
        return render_template("403.html", permissao=None), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return render_template("403.html", permissao="acesso_entrega"), 403
    return render_template("confirmacao/modal.html", entrega=dados)


@confirmacoes_bp.get("/api/<int:entrega_id>")
@login_required
def api_listar(entrega_id):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return jsonify({"ok": False, "msg": "Entrega não encontrada"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
    return jsonify(listar_confirmacoes(entrega_id))


@confirmacoes_bp.post("/api/<int:entrega_id>/whatsapp")
@perm_required("confirmar_entrega")
def api_whatsapp(entrega_id):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return jsonify({"ok": False, "msg": "Entrega não encontrada"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403

    body     = request.get_json() or {}
    mensagem = body.get("mensagem", "")
    telefone = body.get("telefone") or dados.get("telefone", "")

    if not telefone:
        return jsonify({"ok": False, "msg": "Telefone não informado"}), 400

    url = gerar_link_whatsapp(telefone, mensagem, dados)

    registrar_confirmacao(
        entrega_id=entrega_id,
        contato_id=body.get("contato_id"),
        contato_nome=body.get("contato_nome", dados.get("nome", "")),
        meio="WhatsApp",
        mensagem=mensagem,
        status="Enviado",
        usuario=session.get("nome", "Sistema"),
    )

    return jsonify({"ok": True, "url": url})


@confirmacoes_bp.post("/api/<int:entrega_id>/email")
@perm_required("confirmar_entrega")
def api_email(entrega_id):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return jsonify({"ok": False, "msg": "Entrega não encontrada"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403

    body       = request.get_json(silent=True) or {}
    email_dest = body.get("email") or dados.get("email", "")
    assunto    = body.get("assunto", "Confirmação de Entrega")
    mensagem   = body.get("mensagem", "")

    if not email_dest:
        return jsonify({"ok": False, "msg": "E-mail não informado"}), 400

    assincrono = bool(body.get("assincrono")) or (
        str(request.args.get("async", "")).strip().lower() in ("1", "true", "sim")
    )
    if assincrono:
        from services import email_sender
        from services.database import get_config as _get_config
        from services.task_queue import enfileirar_tarefa

        user = get_current_user() or {}
        user_id = user.get("id")
        user_nome = user.get("nome") or session.get("nome") or "Sistema"
        dados_copia = dict(dados)
        loja = dados_copia.get("loja") or ""
        contato_id = body.get("contato_id")
        contato_nome = body.get("contato_nome", dados_copia.get("nome", ""))

        def _exec_confirmacao_email():
            return email_sender.enviar_email(
                destinatario_email=email_dest,
                assunto=assunto,
                corpo=mensagem,
                get_config_fn=_get_config,
                dados_entrega=dados_copia,
                loja=loja,
            )

        def _pos_confirmacao_email(ok_res: bool, _resultado: dict, _erro: str) -> None:
            registrar_confirmacao(
                entrega_id=entrega_id,
                contato_id=contato_id,
                contato_nome=contato_nome,
                meio="Email",
                mensagem=mensagem,
                status="Enviado" if ok_res else "Falhou",
                usuario=user_nome,
            )

        job_id = enfileirar_tarefa(
            "confirmacao_email",
            _exec_confirmacao_email,
            max_tentativas=2,
            backoff_segundos=0.5,
            criado_por=user_nome,
            usuario_id=user_id,
            loja=loja,
            entrega_id=entrega_id,
            resumo=f"Confirmação por e-mail para {email_dest[:4]}***",
            on_complete=_pos_confirmacao_email,
        )
        return jsonify({
            "ok": True,
            "queued": True,
            "job_id": job_id,
            "status_url": f"/api/v1/jobs/{job_id}",
            "msg": "Envio de e-mail enfileirado em segundo plano.",
        }), 202

    ok, msg = False, "Módulo de e-mail não configurado"
    try:
        from services import email_sender
        from services.database import get_config as _get_config
        loja = dados.get("loja")
        ok, msg = email_sender.enviar_email(
            destinatario_email=email_dest,
            assunto=assunto,
            corpo=mensagem,
            get_config_fn=_get_config,
            dados_entrega=dados,
            loja=loja
        )
    except Exception as e:
        msg = str(e)

    registrar_confirmacao(
        entrega_id=entrega_id,
        contato_id=body.get("contato_id"),
        contato_nome=body.get("contato_nome", dados.get("nome", "")),
        meio="Email",
        mensagem=mensagem,
        status="Enviado" if ok else "Falhou",
        usuario=session.get("nome", "Sistema"),
    )

    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@confirmacoes_bp.get("/api/pendentes-48h")
@login_required
def api_pendentes():
    escopo = resolver_escopo_usuario(get_current_user(), request.args.get("loja"))
    if escopo["vazio"]:
        return jsonify([])
    if escopo["nome_usuario"]:
        nome_up = escopo["nome_usuario"].strip().upper()
        return jsonify([
            e for e in entregas_pendentes_48h()
            if (e.get("vendedor") or "").strip().upper() == nome_up
        ])
    return jsonify(entregas_pendentes_48h(loja_filtro=escopo["loja_filtro"]))


@confirmacoes_bp.get("/api/templates")
@login_required
def api_templates():
    meio = request.args.get("meio")
    return jsonify(listar_templates(meio))
