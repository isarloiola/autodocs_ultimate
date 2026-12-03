"""
blueprints/configuracoes/doc_padrao_routes.py — Presets, Template Geral (GLOBAL) e override por loja.
"""
from flask import jsonify, request

from blueprints.auth_bp import login_required, perm_required
from blueprints.configuracoes.helpers import (
    _perms_atuais,
    _usuario_pode_editar_loja_doc,
    _usuario_pode_ver_loja_doc,
    configuracoes_bp,
)
from core.checklist_padrao import (
    PRESETS_REVISAO,
    obter_doc_padrao_global,
    resetar_doc_padrao_global,
    resolver_config_loja_documento,
    salvar_doc_padrao_global,
    validar_schema_doc_padrao,
)
from core.paths import validar_nome_segmento as _validar_nome
from core.security import get_current_user
from services.auth import _registrar_log_acesso
from services.database import carregar_configs_lojas, salvar_config_loja


@configuracoes_bp.get("/doc-padrao/api/presets")
@login_required
def doc_padrao_presets():
    """Retorna os presets rápidos de regra de 1ª revisão para configurações e tablet."""
    return jsonify({"ok": True, "presets": PRESETS_REVISAO})


@configuracoes_bp.get("/doc-padrao/api/global")
@login_required
def doc_padrao_get_global():
    _, perms = _perms_atuais()
    if not (perms & {"gerenciar_doc_padrao", "consultar_lojas", "configurar_lojas", "entrega_digital"}):
        return jsonify({"ok": False, "msg": "Sem permissão."}), 403
    return jsonify({"ok": True, "schema": obter_doc_padrao_global()})


@configuracoes_bp.post("/doc-padrao/api/global")
@perm_required("gerenciar_doc_padrao")
def doc_padrao_salvar_global():
    payload = request.get_json(silent=True) or {}
    try:
        salvo = salvar_doc_padrao_global(payload)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    user = get_current_user() or {}
    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_GLOBAL_SALVO", "Template geral atualizado")
    return jsonify({"ok": True, "msg": "Template Padrão Geral salvo.", "schema": salvo})


@configuracoes_bp.post("/doc-padrao/api/global/reset")
@perm_required("gerenciar_doc_padrao")
def doc_padrao_reset_global():
    padrao = resetar_doc_padrao_global()
    user = get_current_user() or {}
    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_GLOBAL_RESET", "Template geral restaurado")
    return jsonify({"ok": True, "msg": "Template Padrão Geral restaurado ao original.", "schema": padrao})


@configuracoes_bp.get("/doc-padrao/api/loja/<loja>")
@login_required
def doc_padrao_get_loja(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_ver_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    res = resolver_config_loja_documento(loja_up)
    res.pop("logo_path", None)
    return jsonify({"ok": True, **res})


@configuracoes_bp.post("/doc-padrao/api/loja/<loja>")
@login_required
def doc_padrao_salvar_loja(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_editar_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para editar o documento desta loja."}), 403
    payload = request.get_json(silent=True) or {}
    ok, msg, norm = validar_schema_doc_padrao(payload)
    if not ok:
        return jsonify({"ok": False, "msg": msg}), 400

    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg["doc_padrao_override"] = norm
    salvar_config_loja(loja_up, cfg)

    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_LOJA_SALVO", f"Loja={loja_up}")
    res = resolver_config_loja_documento(loja_up)
    res.pop("logo_path", None)
    return jsonify({"ok": True, "msg": f"Modelo personalizado salvo para {loja_up}.", "config": res})


@configuracoes_bp.delete("/doc-padrao/api/loja/<loja>")
@login_required
def doc_padrao_reset_loja(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_editar_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para restaurar o documento desta loja."}), 403
    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg.pop("doc_padrao_override", None)
    salvar_config_loja(loja_up, cfg)

    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_LOJA_RESET", f"Loja={loja_up}")
    res = resolver_config_loja_documento(loja_up)
    res.pop("logo_path", None)
    return jsonify({"ok": True, "msg": f"{loja_up} restaurada para o Template Geral.", "config": res})
