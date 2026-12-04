"""
blueprints/assinaturas_bp.py — Rotas da trilha paralela de Entrega Digital (Tablet, Checklist/Pesquisa, Assinatura e Downloads).
"""
from __future__ import annotations

import base64
import io
import os

from flask import Blueprint, jsonify, make_response, render_template, request, send_file, url_for

from core.checklist_padrao import resolver_config_loja_documento, resolver_pasta_loja_existente
from core.extensions import limiter
from core.paths import PASTA_ARQUIVOS, caminho_seguro, sanitizar_nome_arquivo, validar_nome_segmento
from core.security import autorizar_acesso_entrega, get_current_user, require_perm
from services.assinatura_service import (
    finalizar_termo_assinado,
    gerar_checklist_sem_assinatura,
    gerar_preview_termo,
    ler_pdf_permanente,
    salvar_complemento_posterior,
    salvar_rascunho_digital,
    validar_e_limpar_assinatura_png,
)
from services.database import (
    buscar_documento_assinado,
    buscar_registro_completo,
    get_config,
    listar_documentos_assinados,
    obter_assinatura_usuario,
    obter_entrega_digital,
    registrar_log,
    remover_assinatura_usuario,
    salvar_assinatura_usuario,
)
from services.word_generator import eh_template_suportado

assinaturas_bp = Blueprint("assinaturas", __name__, url_prefix="/entrega-digital")


def _listar_templates_loja_veiculo(loja: str, veiculo: str) -> list[str]:
    if not veiculo or not validar_nome_segmento(veiculo):
        return []
    pasta_loja = resolver_pasta_loja_existente(loja) if loja else None
    if not pasta_loja:
        return []
    alvo = veiculo.strip().upper()
    pasta_v = None
    try:
        with os.scandir(pasta_loja) as it:
            for entry in it:
                if entry.is_dir() and entry.name.strip().upper() == alvo:
                    pasta_v = caminho_seguro(pasta_loja, entry.name)
                    break
    except OSError:
        return []
    if not pasta_v or not os.path.isdir(pasta_v):
        return []
    return sorted(f for f in os.listdir(pasta_v) if eh_template_suportado(f))


def _carregar_entrega_autorizada(entrega_id: int):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return None, (jsonify({"ok": False, "msg": "Entrega não encontrada."}), 404)
    user = get_current_user()
    if not autorizar_acesso_entrega(dados, user):
        return None, (jsonify({"ok": False, "msg": "Acesso negado a esta entrega."}), 403)
    return dados, None


@assinaturas_bp.get("/<int:entrega_id>")
@require_perm("entrega_digital")
def pagina_coletar(entrega_id: int):
    dados = buscar_registro_completo(entrega_id)
    if not dados:
        return render_template("403.html", permissao=None), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return render_template("403.html", permissao="acesso_entrega"), 403
    modo = (request.args.get("modo") or "tablet").strip().lower()
    if modo not in ("tablet", "checklist", "pesquisa"):
        modo = "tablet"
    return render_template(
        "assinaturas/coletar.html",
        entrega=dados,
        modo_inicial=modo,
    )


@assinaturas_bp.get("/api/<int:entrega_id>")
@require_perm("entrega_digital")
def api_estado(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err

    user = get_current_user() or {}
    loja = dados.get("loja") or ""
    config_loja = resolver_config_loja_documento(loja, dados.get("veiculo") or "")
    config_publica = {k: v for k, v in config_loja.items() if k != "logo_path"}
    config_publica["logo_url"] = (
        url_for("configuracoes.lojas_ver_logo", loja=config_loja["loja"])
        if config_loja.get("tem_logo") and config_loja.get("loja")
        else None
    )

    estado = obter_entrega_digital(entrega_id)
    docs = listar_documentos_assinados(entrega_id)
    for d in docs:
        d["download_url"] = url_for("assinaturas.download_documento", doc_id=d["id"])
        d["view_url"] = url_for("assinaturas.download_documento", doc_id=d["id"], inline=1)

    templates_extras = _listar_templates_loja_veiculo(loja, dados.get("veiculo") or "")
    tem_ass_salva = bool(user.get("id") and obter_assinatura_usuario(int(user["id"])))

    return jsonify({
        "ok": True,
        "entrega": dados,
        "config_loja": config_publica,
        "estado": estado,
        "documentos": docs,
        "templates_extras": templates_extras,
        "tem_assinatura_salva": tem_ass_salva,
        "pode_entregar": "entregar_veiculo" in (user.get("perms") or []),
    })


@assinaturas_bp.post("/api/<int:entrega_id>/rascunho")
@require_perm("entrega_digital")
def api_rascunho(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    try:
        estado = salvar_rascunho_digital(dados, payload, user)
        return jsonify({"ok": True, "estado": estado})
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400


@assinaturas_bp.post("/api/<int:entrega_id>/preview")
@require_perm("entrega_digital")
@limiter.limit("30 per minute")
def api_preview(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    try:
        res = gerar_preview_termo(dados, payload, user)
        return jsonify(res)
    except RuntimeError as e:
        return jsonify({"ok": False, "msg": str(e)}), 503
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400


@assinaturas_bp.post("/api/<int:entrega_id>/finalizar")
@require_perm("entrega_digital")
@limiter.limit("30 per minute")
def api_finalizar(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    try:
        res = finalizar_termo_assinado(
            dados,
            payload,
            user,
            ip_cliente=request.remote_addr or "",
            user_agent=request.headers.get("User-Agent", ""),
        )
        res["download_url"] = url_for("assinaturas.download_documento", doc_id=res["doc_id"])
        res["view_url"] = url_for("assinaturas.download_documento", doc_id=res["doc_id"], inline=1)
        return jsonify(res)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"ok": False, "msg": str(e)}), 503


@assinaturas_bp.post("/api/<int:entrega_id>/gerar-sem-assinatura")
@require_perm("entrega_digital")
@limiter.limit("30 per minute")
def api_gerar_sem_assinatura(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    try:
        res = gerar_checklist_sem_assinatura(
            dados,
            payload,
            user,
            ip_cliente=request.remote_addr or "",
            user_agent=request.headers.get("User-Agent", ""),
        )
        res["download_url"] = url_for("assinaturas.download_documento", doc_id=res["doc_id"])
        res["view_url"] = url_for("assinaturas.download_documento", doc_id=res["doc_id"], inline=1)
        return jsonify(res)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"ok": False, "msg": str(e)}), 503


@assinaturas_bp.post("/api/<int:entrega_id>/complemento")
@require_perm("entrega_digital")
@limiter.limit("30 per minute")
def api_complemento(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err
    payload = request.get_json(silent=True) or {}
    user = get_current_user() or {}
    try:
        res = salvar_complemento_posterior(
            dados,
            payload,
            user,
            ip_cliente=request.remote_addr or "",
            user_agent=request.headers.get("User-Agent", ""),
        )
        if res.get("complemento_doc_id"):
            res["complemento_download_url"] = url_for(
                "assinaturas.download_documento", doc_id=res["complemento_doc_id"]
            )
        if res.get("dossie_doc_id"):
            res["dossie_download_url"] = url_for(
                "assinaturas.download_documento", doc_id=res["dossie_doc_id"]
            )
        return jsonify(res)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    except RuntimeError as e:
        return jsonify({"ok": False, "msg": str(e)}), 503


@assinaturas_bp.post("/api/<int:entrega_id>/enviar-email")
@require_perm("entrega_digital")
@limiter.limit("20 per minute")
def api_enviar_email(entrega_id: int):
    dados, err = _carregar_entrega_autorizada(entrega_id)
    if err:
        return err

    body = request.get_json(silent=True) or {}
    email_dest = (body.get("email") or dados.get("email") or "").strip()
    if not email_dest or "@" not in email_dest:
        return jsonify({"ok": False, "msg": "Informe um e-mail válido para o cliente."}), 400

    docs = listar_documentos_assinados(entrega_id)
    doc_alvo = None
    doc_id_req = body.get("doc_id")
    if doc_id_req:
        try:
            alvo_id = int(doc_id_req)
            doc_alvo = next((d for d in docs if int(d["id"]) == alvo_id), None)
        except (TypeError, ValueError):
            doc_alvo = None
    if doc_alvo is None:
        doc_alvo = (
            next((d for d in docs if d["tipo"] == "dossie_completo" and d["status"] == "ativo"), None)
            or next((d for d in docs if d["tipo"] == "termo_assinado" and d["status"] == "ativo"), None)
            or (docs[0] if docs else None)
        )
    if not doc_alvo:
        return jsonify({"ok": False, "msg": "Nenhum documento digital encontrado para envio."}), 404

    pdf_bytes = ler_pdf_permanente(doc_alvo["caminho_pdf"])
    if not pdf_bytes:
        return jsonify({"ok": False, "msg": "Arquivo PDF não localizado no servidor."}), 404

    from services import email_sender
    loja = dados.get("loja") or ""
    nome_cli = sanitizar_nome_arquivo(dados.get("nome") or "cliente", "cliente")
    eh_checklist_sem_ass = doc_alvo.get("tipo") == "checklist_sem_assinatura"
    prefixo_arq = "Checklist_Entrega" if eh_checklist_sem_ass else "Termo_Entrega"
    nome_arq = f"{prefixo_arq}_{nome_cli}_{doc_alvo['protocolo']}.pdf"
    assunto_padrao = (
        f"Checklist de Entrega — {dados.get('veiculo') or 'Veículo'}"
        if eh_checklist_sem_ass
        else f"Comprovante de Entrega — {dados.get('veiculo') or 'Veículo'}"
    )
    assunto = (body.get("assunto") or assunto_padrao).strip()
    corpo = (
        body.get("mensagem")
        or (
            f"Olá, {dados.get('nome') or 'Cliente'}!\n\n"
            f"Segue em anexo o documento digital referente à entrega do seu veículo "
            f"{dados.get('veiculo') or ''} (Chassi: {dados.get('chassi') or '—'}).\n"
            f"Protocolo: {doc_alvo['protocolo']}\n\n"
            f"Atenciosamente,\nEquipe de Entrega Técnica"
        )
    )

    assincrono = bool(body.get("assincrono")) or (
        str(request.args.get("async", "")).strip().lower() in ("1", "true", "sim")
    )
    if assincrono:
        from services.task_queue import enfileirar_tarefa

        user = get_current_user() or {}
        user_id = user.get("id")
        user_nome = user.get("nome") or "Sistema"
        dados_copia = dict(dados)
        protocolo = doc_alvo["protocolo"]

        def _exec_email():
            return email_sender.enviar_email(
                destinatario_email=email_dest,
                assunto=assunto,
                corpo=corpo,
                get_config_fn=get_config,
                dados_entrega=dados_copia,
                loja=loja,
                anexos=[(nome_arq, pdf_bytes, "application/pdf")],
            )

        def _pos_email(ok_res: bool, _resultado: dict, _erro: str) -> None:
            if ok_res:
                registrar_log(
                    "ENTREGA_DIGITAL_EMAIL",
                    entrega_id=entrega_id,
                    detalhe=f"Protocolo={protocolo} | Para={email_dest[:4]}***",
                    usuario=user_nome,
                )

        job_id = enfileirar_tarefa(
            "entrega_digital_email",
            _exec_email,
            max_tentativas=2,
            backoff_segundos=0.5,
            criado_por=user_nome,
            usuario_id=user_id,
            loja=loja,
            entrega_id=entrega_id,
            resumo=f"Envio de termo ({protocolo}) para {email_dest[:4]}***",
            on_complete=_pos_email,
        )
        return jsonify({
            "ok": True,
            "queued": True,
            "job_id": job_id,
            "status_url": f"/api/v1/jobs/{job_id}",
            "msg": "Envio de e-mail enfileirado em segundo plano.",
        }), 202

    ok, msg = email_sender.enviar_email(
        destinatario_email=email_dest,
        assunto=assunto,
        corpo=corpo,
        get_config_fn=get_config,
        dados_entrega=dados,
        loja=loja,
        anexos=[(nome_arq, pdf_bytes, "application/pdf")],
    )
    if ok:
        user = get_current_user() or {}
        registrar_log(
            "ENTREGA_DIGITAL_EMAIL",
            entrega_id=entrega_id,
            detalhe=f"Protocolo={doc_alvo['protocolo']} | Para={email_dest[:4]}***",
            usuario=user.get("nome") or "Sistema",
        )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@assinaturas_bp.get("/download/<int:doc_id>")
@require_perm("entrega_digital")
def download_documento(doc_id: int):
    doc = buscar_documento_assinado(doc_id)
    if not doc:
        return jsonify({"ok": False, "msg": "Documento não encontrado."}), 404

    dados = buscar_registro_completo(int(doc["entrega_id"]))
    if not dados:
        return jsonify({"ok": False, "msg": "Entrega vinculada não encontrada."}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a este documento."}), 403

    pdf_bytes = ler_pdf_permanente(doc["caminho_pdf"])
    if not pdf_bytes:
        return jsonify({"ok": False, "msg": "Arquivo PDF não encontrado no disco."}), 404

    inline = str(request.args.get("inline") or "").strip().lower() in ("1", "true", "sim")
    nome_cli = sanitizar_nome_arquivo(doc.get("cliente_nome") or dados.get("nome") or "cliente", "cliente")
    nome_download = f"{doc['protocolo']}_{nome_cli}.pdf"
    resp = make_response(
        send_file(
            io.BytesIO(pdf_bytes),
            mimetype="application/pdf",
            as_attachment=not inline,
            download_name=nome_download,
        )
    )
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


@assinaturas_bp.get("/api/minha-assinatura")
@require_perm("entrega_digital")
def api_get_minha_assinatura():
    user = get_current_user() or {}
    b64 = obter_assinatura_usuario(int(user["id"])) if user.get("id") else None
    return jsonify({"ok": True, "tem_assinatura": bool(b64), "assinatura": b64 or ""})


@assinaturas_bp.post("/api/minha-assinatura")
@require_perm("entrega_digital")
def api_salvar_minha_assinatura():
    user = get_current_user() or {}
    payload = request.get_json(silent=True) or {}
    try:
        png_limpo = validar_e_limpar_assinatura_png(payload.get("assinatura") or "")
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    b64 = "data:image/png;base64," + base64.b64encode(png_limpo).decode("ascii")
    salvar_assinatura_usuario(int(user["id"]), b64)
    return jsonify({"ok": True, "msg": "Sua assinatura foi salva no perfil."})


@assinaturas_bp.delete("/api/minha-assinatura")
@require_perm("entrega_digital")
def api_remover_minha_assinatura():
    user = get_current_user() or {}
    if user.get("id"):
        remover_assinatura_usuario(int(user["id"]))
    return jsonify({"ok": True, "msg": "Assinatura salva removida."})
