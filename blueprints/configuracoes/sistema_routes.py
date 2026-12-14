"""
blueprints/configuracoes/sistema_routes.py — Página principal, SMTP global e backups.
"""
import os

from flask import jsonify, render_template, request, session

from blueprints.auth_bp import login_required, perm_required
from blueprints.configuracoes.helpers import (
    _CHAVES,
    _CHAVES_PUBLICAS,
    _perms_atuais,
    _tem_acesso_leitura_lojas,
    configuracoes_bp,
)
from core.security import get_current_user, is_api_request
from services.database import fazer_backup, get_config, listar_backups, set_config
from services.email_sender import enviar_email_teste_smtp, testar_conexao_smtp


@configuracoes_bp.get("/")
@login_required
def pagina():
    _, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms):
        if is_api_request():
            return jsonify({"ok": False, "msg": "Sem permissão"}), 403
        return render_template("403.html", permissao="consultar_lojas"), 403
    return render_template("configuracoes.html")


@configuracoes_bp.get("/api/")
@login_required
def api_listar():
    user = get_current_user() or {}
    perms = set(user.get("perms") or session.get("perms", []))
    chave = request.args.get("chave")
    if chave:
        if chave not in _CHAVES_PUBLICAS and "configurar_sistema" not in perms:
            return jsonify({"ok": False, "msg": "Sem permissão"}), 403
        if chave == "smtp_pass":
            definida = bool((get_config("smtp_pass") or "").strip())
            return jsonify({"chave": chave, "valor": "", "definida": definida})
        return jsonify({"chave": chave, "valor": get_config(chave)})
    if "configurar_sistema" not in perms:
        return jsonify({"ok": False, "msg": "Sem permissão"}), 403
    resp = {k: ("" if k == "smtp_pass" else get_config(k)) for k in _CHAVES}
    resp["smtp_pass_definida"] = bool((get_config("smtp_pass") or "").strip())
    return jsonify(resp)


@configuracoes_bp.post("/api/")
@perm_required("configurar_sistema")
def api_salvar():
    dados = request.get_json() or {}
    for chave, valor in dados.items():
        if chave not in _CHAVES:
            continue
        if chave == "smtp_pass":
            val_str = str(valor or "").strip()
            if val_str or dados.get("limpar_smtp_pass"):
                set_config("smtp_pass", val_str)
        else:
            set_config(chave, str(valor or "").strip())
    return jsonify({"ok": True, "msg": "Configurações salvas."})


@configuracoes_bp.post("/api/testar-smtp")
@perm_required("configurar_sistema")
def api_testar_smtp():
    dados = request.get_json(silent=True) or {}
    loja = (dados.get("loja") or "").strip() or None
    enviar_teste = bool(dados.get("enviar_teste"))
    destinatario = (dados.get("destinatario") or "").strip()
    if enviar_teste:
        ok, msg = enviar_email_teste_smtp(get_config, destinatario, loja=loja)
    else:
        ok, msg = testar_conexao_smtp(get_config, loja=loja)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@configuracoes_bp.post("/api/backup")
@perm_required("fazer_backup")
def api_fazer_backup():
    caminho = fazer_backup()
    nome_arq = os.path.basename(caminho)
    return jsonify({
        "ok": True,
        "arquivo": nome_arq,
        "msg": f"Backup criado com sucesso: {nome_arq}",
    })


@configuracoes_bp.get("/api/backups")
@perm_required("fazer_backup")
def api_listar_backups():
    return jsonify(listar_backups())
