"""
blueprints/configuracoes/lojas_routes.py — Lojas, quarentena, modelos, templates, parâmetros, revisões e logos.
"""
import io
import os

from flask import jsonify, make_response, request, send_file, session

from blueprints.auth_bp import login_required, perm_required
from blueprints.configuracoes.helpers import (
    _MAX_LOGO_BYTES,
    _caminho_seguro,
    _contar_modelos_loja,
    _pasta_loja,
    _perms_atuais,
    _tem_acesso_leitura_lojas,
    _usuario_pode_editar_loja_doc,
    _usuario_pode_ver_loja_doc,
    configuracoes_bp,
)
from core.checklist_padrao import (
    _normalizar_regras_modelos,
    resolver_logo_loja_path,
    resolver_pasta_loja_existente,
)
from core.extensions import limiter
from core.paths import caminho_seguro, validar_nome_segmento as _validar_nome
from core.security import autorizar_loja_templates as _autorizar_loja_templates, get_current_user
from services.auth import _registrar_log_acesso, verificar_senha_usuario
from services.database import (
    arquivar_e_excluir_loja,
    carregar_configs_lojas,
    diagnosticar_impacto_loja,
    get_lojas_disponiveis,
    listar_lojas_quarentena,
    restaurar_loja_quarentena,
    salvar_config_loja,
)
from services.word_generator import (
    eh_template_suportado,
    extensao_valida_upload,
    mimetype_template,
)


@configuracoes_bp.get("/lojas/api/lista")
@login_required
def lojas_lista_publica():
    """Retorna nomes das lojas ativas — acessível a qualquer usuário logado (p/ dropdowns)."""
    return jsonify(get_lojas_disponiveis(incluir_historico_entregas=False))


@configuracoes_bp.get("/lojas/api/")
@login_required
def lojas_listar():
    """Admin/admin-operacional lista todas as lojas; entrega-tecnica lista apenas a própria loja."""
    user, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms):
        return jsonify({"ok": False, "msg": "Sem permissão"}), 403
    nivel = user.get("nivel") or session.get("nivel", "")
    if nivel == "entrega-tecnica":
        loja_user = (user.get("loja") or session.get("loja") or "").strip().upper()
        return jsonify([loja_user] if loja_user else [])
    return jsonify(get_lojas_disponiveis(incluir_historico_entregas=False))


@configuracoes_bp.get("/lojas/api/resumo")
@login_required
def lojas_resumo():
    """Retorna contagem de modelos e presença de logo por loja visível para exibição imediata."""
    user, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms):
        return jsonify({"ok": False, "msg": "Sem permissão"}), 403
    nivel = user.get("nivel") or session.get("nivel", "")
    if nivel == "entrega-tecnica":
        loja_user = (user.get("loja") or session.get("loja") or "").strip().upper()
        lojas_lista = [loja_user] if loja_user else []
    else:
        lojas_lista = get_lojas_disponiveis(incluir_historico_entregas=False)

    configs_raw = carregar_configs_lojas() or {}
    configs_up = {
        str(k).strip().upper(): v
        for k, v in configs_raw.items()
        if isinstance(v, dict)
    } if isinstance(configs_raw, dict) else {}

    resumo = {}
    for nome in lojas_lista:
        loja_up = str(nome).strip().upper()
        if not loja_up:
            continue
        cfg_l = configs_up.get(loja_up) or {}
        resumo[loja_up] = {
            "modelos_qtd": _contar_modelos_loja(loja_up),
            "tem_logo": bool(resolver_logo_loja_path(loja_up)),
            "tem_doc_override": bool(
                isinstance(cfg_l.get("doc_padrao_override"), dict)
                and cfg_l.get("doc_padrao_override")
            ),
            "regras_revisao_modelos": _normalizar_regras_modelos(cfg_l.get("regras_revisao_modelos")),
            "vendedor_pode_agendar": bool(cfg_l.get("vendedor_pode_agendar", False)),
        }
    return jsonify(resumo)


@configuracoes_bp.post("/lojas/api/")
@perm_required("configurar_lojas")
def lojas_criar():
    d = request.get_json() or {}
    nome = (d.get("nome") or "").strip().upper()
    if not nome or not _validar_nome(nome):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    pasta = _caminho_seguro(_pasta_loja(nome))
    if pasta is None:
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    if os.path.exists(pasta):
        return jsonify({"ok": False, "msg": "Loja já existe."}), 409
    os.makedirs(pasta, exist_ok=True)
    salvar_config_loja(nome, {
        "cnpj": "", "dominio": "", "app_name": "App Cliente",
        "forms_url": "", "forms_mapping": "",
        "smtp_host": "", "smtp_port": "", "smtp_user": "",
        "smtp_pass": "", "smtp_from": "", "smtp_nome": "",
    })
    return jsonify({"ok": True, "nome": nome})


@configuracoes_bp.get("/lojas/api/quarentena")
@perm_required("excluir_loja")
def lojas_listar_quarentena():
    """Lista lojas excluídas preservadas em quarentena."""
    return jsonify(listar_lojas_quarentena())


@configuracoes_bp.post("/lojas/api/quarentena/restaurar")
@perm_required("excluir_loja")
def lojas_restaurar_quarentena():
    """Restaura uma loja a partir de um pacote .zip na quarentena."""
    user = get_current_user() or {}
    d = request.get_json(silent=True) or {}
    arquivo = (d.get("arquivo") or "").strip()
    if not arquivo:
        return jsonify({"ok": False, "msg": "Informe o pacote de quarentena."}), 400
    ok, msg, loja_rest = restaurar_loja_quarentena(arquivo, usuario_nome=user.get("nome", ""))
    if ok:
        _registrar_log_acesso(
            user.get("login", ""),
            "RESTAURAR_LOJA",
            f"Loja={loja_rest} | Arquivo={arquivo}",
        )
        return jsonify({"ok": True, "msg": msg, "loja": loja_rest}), 200
    status = 409 if "já existe" in msg.lower() else (404 if "não encontrado" in msg.lower() else 400)
    return jsonify({"ok": False, "msg": msg}), status


@configuracoes_bp.get("/lojas/api/<loja>/impacto")
@perm_required("excluir_loja")
def lojas_impacto(loja):
    """Retorna diagnóstico de impacto e bloqueios antes da exclusão de uma loja."""
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    impacto = diagnosticar_impacto_loja(loja)
    if not impacto.get("existe"):
        return jsonify({"ok": False, "msg": "Loja não encontrada."}), 404
    return jsonify({"ok": True, **impacto})


@configuracoes_bp.delete("/lojas/api/<loja>")
@perm_required("excluir_loja")
@limiter.limit("10 per minute")
def lojas_excluir(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400

    user = get_current_user() or {}
    login_u = user.get("login", "")
    loja_up = loja.strip().upper()
    body = request.get_json(silent=True) or {}
    confirmacao_nome = str(body.get("confirmacao_nome") or "").strip().upper()
    senha_atual = str(body.get("senha_atual") or "")
    ciente = body.get("ciente", True)

    if ciente is False or str(ciente).strip().lower() == "false":
        return jsonify({"ok": False, "msg": "Confirme a ciência da operação antes de prosseguir."}), 400

    if confirmacao_nome != loja_up:
        _registrar_log_acesso(
            login_u,
            "EXCLUIR_LOJA_BLOQUEADA",
            f"Loja={loja_up} | Motivo=Confirmacao nominal invalida",
        )
        return jsonify({
            "ok": False,
            "msg": f"Confirmação inválida. Digite exatamente '{loja_up}' para excluir.",
        }), 400

    if not verificar_senha_usuario(user.get("id"), senha_atual):
        _registrar_log_acesso(
            login_u,
            "EXCLUIR_LOJA_SENHA_INVALIDA",
            f"Loja={loja_up}",
        )
        return jsonify({"ok": False, "msg": "Senha atual do Administrador Principal incorreta."}), 403

    impacto = diagnosticar_impacto_loja(loja_up)
    if not impacto.get("existe"):
        return jsonify({"ok": False, "msg": "Loja não encontrada."}), 404

    if impacto.get("bloqueado"):
        motivo = "; ".join(impacto.get("motivos_bloqueio") or [])
        _registrar_log_acesso(
            login_u,
            "EXCLUIR_LOJA_BLOQUEADA",
            f"Loja={loja_up} | Motivo={motivo}",
        )
        return jsonify({
            "ok": False,
            "msg": f"Exclusão bloqueada: {motivo}.",
            "impacto": impacto,
        }), 409

    res = arquivar_e_excluir_loja(loja_up, usuario_nome=user.get("nome", ""))
    _registrar_log_acesso(
        login_u,
        "EXCLUIR_LOJA",
        f"Loja={loja_up} | Quarentena={res['arquivo_quarentena']} | Backup={res['backup_db']}",
    )
    return jsonify({
        "ok": True,
        "msg": f"Loja '{loja_up}' arquivada na quarentena com backup automático.",
        **res,
    })


@configuracoes_bp.get("/lojas/api/<loja>/veiculos")
@login_required
def veiculos_listar(loja):
    user, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms) or not _autorizar_loja_templates(loja, user, escrita=False):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja):
        return jsonify([])
    pasta = _caminho_seguro(_pasta_loja(loja))
    if pasta is None or not os.path.exists(pasta):
        return jsonify([])
    with os.scandir(pasta) as it:
        veiculos = sorted([f.name for f in it if f.is_dir()])
    return jsonify(veiculos)


@configuracoes_bp.post("/lojas/api/<loja>/veiculos")
@perm_required("gerenciar_templates")
def veiculos_criar(loja):
    if not _autorizar_loja_templates(loja, escrita=True):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    d = request.get_json() or {}
    nome = (d.get("nome") or "").strip().upper()
    if not nome or not _validar_nome(nome):
        return jsonify({"ok": False, "msg": "Informe o nome do modelo."}), 400
    pasta = _caminho_seguro(_pasta_loja(loja), nome)
    if pasta is None:
        return jsonify({"ok": False, "msg": "Caminho inválido."}), 400
    if os.path.exists(pasta):
        return jsonify({"ok": False, "msg": "Modelo já existe."}), 409
    os.makedirs(pasta, exist_ok=True)
    return jsonify({"ok": True, "nome": nome})


@configuracoes_bp.delete("/lojas/api/<loja>/veiculos/<veiculo>")
@perm_required("gerenciar_templates")
def veiculos_excluir(loja, veiculo):
    import shutil
    if not _autorizar_loja_templates(loja, escrita=True):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    pasta = _caminho_seguro(_pasta_loja(loja), veiculo)
    if pasta is None or not os.path.exists(pasta):
        return jsonify({"ok": False, "msg": "Modelo não encontrado."}), 404
    shutil.rmtree(pasta)
    return jsonify({"ok": True})


@configuracoes_bp.get("/lojas/api/<loja>/templates/<veiculo>")
@login_required
def templates_listar(loja, veiculo):
    user, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms) or not _autorizar_loja_templates(loja, user, escrita=False):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo):
        return jsonify([])
    pasta = _caminho_seguro(_pasta_loja(loja), veiculo)
    if pasta is None or not os.path.exists(pasta):
        return jsonify([])
    with os.scandir(pasta) as it:
        files = sorted([
            f.name for f in it
            if f.is_file() and eh_template_suportado(f.name)
        ])
    return jsonify(files)


@configuracoes_bp.post("/lojas/api/<loja>/templates/<veiculo>")
@perm_required("gerenciar_templates")
def templates_upload(loja, veiculo):
    if not _autorizar_loja_templates(loja, escrita=True):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    arquivo = request.files.get("template")
    if not arquivo or not extensao_valida_upload(arquivo.filename):
        return jsonify({"ok": False, "msg": "Envie um arquivo .docx, .odt, .ods ou .xlsx"}), 400
    from werkzeug.utils import secure_filename
    nome = secure_filename(arquivo.filename)
    if not nome or not extensao_valida_upload(nome):
        return jsonify({"ok": False, "msg": "Nome de arquivo inválido."}), 400
    pasta = _caminho_seguro(_pasta_loja(loja), veiculo)
    if pasta is None:
        return jsonify({"ok": False, "msg": "Caminho inválido."}), 400
    os.makedirs(pasta, exist_ok=True)
    arquivo.save(os.path.join(pasta, nome))
    return jsonify({"ok": True, "arquivo": nome})


@configuracoes_bp.delete("/lojas/api/<loja>/templates/<veiculo>/<nome>")
@perm_required("gerenciar_templates")
def templates_excluir(loja, veiculo, nome):
    if not _autorizar_loja_templates(loja, escrita=True):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo) or not _validar_nome(nome):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    caminho = _caminho_seguro(_pasta_loja(loja), veiculo, nome)
    if caminho is None or not os.path.exists(caminho):
        return jsonify({"ok": False, "msg": "Arquivo não encontrado."}), 404
    os.remove(caminho)
    return jsonify({"ok": True})


@configuracoes_bp.get("/lojas/api/<loja>/templates/<veiculo>/<nome>")
@login_required
def templates_download(loja, veiculo, nome):
    user, perms = _perms_atuais()
    if not _tem_acesso_leitura_lojas(perms) or not _autorizar_loja_templates(loja, user, escrita=False):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo) or not _validar_nome(nome):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    caminho = _caminho_seguro(_pasta_loja(loja), veiculo, nome)
    if caminho is None or not os.path.exists(caminho):
        return jsonify({"ok": False, "msg": "Arquivo não encontrado."}), 404
    return send_file(
        caminho,
        as_attachment=True,
        download_name=nome,
        mimetype=mimetype_template(nome),
    )


@configuracoes_bp.get("/lojas/api/params")
@perm_required("consultar_lojas")
def lojas_get_params():
    from services.email_sender import _normalizar_seguranca_smtp, _parse_porta_smtp, parse_lista_emails

    configs = carregar_configs_lojas() or {}
    seguro = {}
    for nome, cfg in configs.items():
        if not isinstance(cfg, dict):
            continue
        loja_up = str(nome).strip().upper()
        copia = dict(cfg)
        copia["smtp_pass_definida"] = bool((copia.get("smtp_pass") or "").strip())
        copia["smtp_pass"] = ""
        porta_loja = _parse_porta_smtp(copia.get("smtp_port"), 587) if str(copia.get("smtp_port") or "").strip() else 587
        copia["smtp_security"] = _normalizar_seguranca_smtp(
            copia.get("smtp_security"),
            porta=porta_loja,
            tls_flag=(str(copia.get("smtp_tls")).strip() if str(copia.get("smtp_tls") or "").strip() else None),
        )
        cc_validos, _ = parse_lista_emails(copia.get("smtp_cc"), max_len=None)
        copia["smtp_cc_lista"] = cc_validos
        copia["smtp_cc"] = ", ".join(cc_validos)
        copia["tem_logo"] = bool(resolver_logo_loja_path(loja_up))
        copia["modelos_qtd"] = _contar_modelos_loja(loja_up)
        copia["tem_doc_override"] = bool(
            isinstance(copia.get("doc_padrao_override"), dict) and copia.get("doc_padrao_override")
        )
        copia.pop("doc_padrao_override", None)
        app_nome = (copia.get("app_name") or "").strip()
        if "tem_app" in copia:
            copia["tem_app"] = bool(copia.get("tem_app"))
        else:
            copia["tem_app"] = bool(app_nome and app_nome.lower() != "app cliente")
        copia.setdefault("nome_exibicao_doc", "")
        copia.setdefault("cidade_doc", "")
        copia.setdefault("regra_revisao", "")
        copia.setdefault("telefone_posvenda", "")
        copia["regras_revisao_modelos"] = _normalizar_regras_modelos(copia.get("regras_revisao_modelos"))
        copia["exibir_pesquisa_entrega"] = bool(copia.get("exibir_pesquisa_entrega", True))
        copia["vendedor_pode_agendar"] = bool(copia.get("vendedor_pode_agendar", False))
        seguro[loja_up] = copia
    return jsonify(seguro)


@configuracoes_bp.post("/lojas/api/params")
@perm_required("configurar_lojas")
def lojas_salvar_params():
    from services.email_sender import _EMAIL_RE, _normalizar_seguranca_smtp, parse_lista_emails

    d = request.get_json() or {}
    loja = (d.get("loja") or "").strip().upper()
    if not loja or not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400

    configs_exist = carregar_configs_lojas() or {}
    existente = {}
    if isinstance(configs_exist, dict):
        if isinstance(configs_exist.get(loja), dict):
            existente = dict(configs_exist[loja])
        else:
            for k, v in configs_exist.items():
                if str(k).strip().upper() == loja and isinstance(v, dict):
                    existente = dict(v)
                    break

    smtp_port_str = str(d.get("smtp_port") or "").strip()
    porta_num = 587
    if smtp_port_str:
        try:
            porta_num = int(smtp_port_str)
            if not (1 <= porta_num <= 65535):
                raise ValueError
            smtp_port_str = str(porta_num)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "msg": "Porta SMTP inválida (use um número entre 1 e 65535)."}), 400

    smtp_sec_raw = str(d.get("smtp_security") or "").strip()
    if smtp_sec_raw and smtp_sec_raw.lower() not in ("starttls", "tls", "ssl", "smtps", "nenhuma", "none", "plain", "sem"):
        return jsonify({"ok": False, "msg": "Segurança SMTP inválida (use STARTTLS, SSL ou Nenhuma)."}), 400
    smtp_security = _normalizar_seguranca_smtp(smtp_sec_raw, porta=porta_num)

    smtp_from_str = (d.get("smtp_from") or "").strip()
    if smtp_from_str and not _EMAIL_RE.match(smtp_from_str):
        return jsonify({"ok": False, "msg": "E-mail Remetente (From Address) inválido."}), 400

    raw_cc = d.get("smtp_cc_lista") if isinstance(d.get("smtp_cc_lista"), list) else d.get("smtp_cc")
    try:
        cc_validos, cc_invalidos = parse_lista_emails(raw_cc, max_len=2000)
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 400
    if cc_invalidos:
        return jsonify({
            "ok": False,
            "msg": f"E-mail(s) em cópia (CC) inválido(s): {', '.join(cc_invalidos[:5])}",
        }), 400

    smtp_pass_novo = (d.get("smtp_pass") or "").strip()
    if not smtp_pass_novo and not d.get("limpar_smtp_pass"):
        smtp_pass_final = (existente.get("smtp_pass") or "").strip()
    else:
        smtp_pass_final = smtp_pass_novo

    merged = dict(existente)
    merged.update({
        "cnpj": (d.get("cnpj") or "").strip(),
        "dominio": (d.get("dominio") or "").strip().lower(),
        "forms_url": (d.get("forms_url") or "").strip(),
        "forms_mapping": (d.get("forms_mapping") or "").strip(),
        "smtp_host": (d.get("smtp_host") or "").strip(),
        "smtp_port": smtp_port_str,
        "smtp_security": smtp_security,
        "smtp_user": (d.get("smtp_user") or "").strip(),
        "smtp_pass": smtp_pass_final,
        "smtp_from": smtp_from_str,
        "smtp_nome": (d.get("smtp_nome") or "").strip(),
        "smtp_cc": ", ".join(cc_validos),
        "app_name": (d.get("app_name") or "").strip(),
    })
    if "tem_app" in d:
        merged["tem_app"] = bool(d.get("tem_app"))
    elif "tem_app" not in merged:
        app_nome = merged["app_name"]
        merged["tem_app"] = bool(app_nome and app_nome.lower() != "app cliente")
    for campo_doc in ("nome_exibicao_doc", "cidade_doc", "regra_revisao", "telefone_posvenda"):
        if campo_doc in d:
            merged[campo_doc] = str(d.get(campo_doc) or "").strip()
    if "exibir_pesquisa_entrega" in d:
        merged["exibir_pesquisa_entrega"] = bool(d.get("exibir_pesquisa_entrega"))
    if "vendedor_pode_agendar" in d:
        merged["vendedor_pode_agendar"] = bool(d.get("vendedor_pode_agendar"))
    if "regras_revisao_modelos" in d and isinstance(d.get("regras_revisao_modelos"), dict):
        merged["regras_revisao_modelos"] = _normalizar_regras_modelos(d.get("regras_revisao_modelos"))

    salvar_config_loja(loja, merged)
    return jsonify({
        "ok": True,
        "smtp_pass_definida": bool(smtp_pass_final),
        "smtp_security": smtp_security,
        "smtp_cc": ", ".join(cc_validos),
        "smtp_cc_lista": cc_validos,
    })


def _obter_config_loja_dict(configs_exist: dict | None, loja_up: str) -> dict:
    if not isinstance(configs_exist, dict):
        return {}
    if isinstance(configs_exist.get(loja_up), dict):
        return dict(configs_exist[loja_up])
    for k, v in configs_exist.items():
        if str(k).strip().upper() == loja_up and isinstance(v, dict):
            return dict(v)
    return {}


@configuracoes_bp.post("/lojas/api/<loja>/revisao-modelo")
@login_required
def lojas_salvar_revisao_modelo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_editar_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para alterar regras de revisão desta loja."}), 403
    d = request.get_json(silent=True) or {}
    veiculo = (d.get("veiculo") or "").strip().upper()
    if not veiculo or not _validar_nome(veiculo):
        return jsonify({"ok": False, "msg": "Modelo de veículo inválido."}), 400
    regra = str(d.get("regra") or "").strip()[:1500]

    cfg = _obter_config_loja_dict(carregar_configs_lojas(), loja_up)

    regras_modelos = _normalizar_regras_modelos(cfg.get("regras_revisao_modelos"))
    if regra:
        regras_modelos[veiculo] = regra
    else:
        regras_modelos.pop(veiculo, None)
    cfg["regras_revisao_modelos"] = regras_modelos
    salvar_config_loja(loja_up, cfg)

    _registrar_log_acesso(
        user.get("login", ""),
        "REVISAO_MODELO_SALVA",
        f"Loja={loja_up} | Veiculo={veiculo} | {'HerdaLoja' if not regra else 'Propria'}",
    )
    return jsonify({
        "ok": True,
        "msg": (
            f"Regra de revisão salva para {veiculo} ({loja_up})."
            if regra
            else f"{veiculo} voltou a herdar a regra padrão da loja {loja_up}."
        ),
        "regras_revisao_modelos": regras_modelos,
    })


@configuracoes_bp.post("/lojas/api/<loja>/logo")
@login_required
def lojas_upload_logo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_editar_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para alterar a logo desta loja."}), 403

    arquivo = request.files.get("logo")
    if not arquivo or not arquivo.filename:
        return jsonify({"ok": False, "msg": "Selecione uma imagem PNG, JPG ou WEBP."}), 400

    raw = arquivo.read(_MAX_LOGO_BYTES + 1)
    if not raw:
        return jsonify({"ok": False, "msg": "Arquivo de imagem vazio."}), 400
    if len(raw) > _MAX_LOGO_BYTES:
        return jsonify({"ok": False, "msg": "A logo deve ter no máximo 2 MB."}), 400

    try:
        from PIL import Image, ImageOps
        with Image.open(io.BytesIO(raw)) as img:
            if (img.format or "").upper() not in ("PNG", "JPEG", "WEBP"):
                return jsonify({"ok": False, "msg": "Formato inválido. Use PNG, JPG ou WEBP."}), 400
            img = ImageOps.exif_transpose(img).convert("RGBA")
            img.thumbnail((800, 320), Image.Resampling.LANCZOS)
            out_buf = io.BytesIO()
            img.save(out_buf, format="PNG", optimize=True)
            png_bytes = out_buf.getvalue()
    except Exception:
        return jsonify({"ok": False, "msg": "Não foi possível processar a imagem enviada."}), 400

    pasta = resolver_pasta_loja_existente(loja_up) or _caminho_seguro(_pasta_loja(loja_up))
    if pasta is None:
        return jsonify({"ok": False, "msg": "Caminho de loja inválido."}), 400
    os.makedirs(pasta, exist_ok=True)
    destino = caminho_seguro(pasta, "logo.png")
    if destino is None:
        return jsonify({"ok": False, "msg": "Destino de logo inválido."}), 400

    with open(destino, "wb") as f:
        f.write(png_bytes)

    cfg = _obter_config_loja_dict(carregar_configs_lojas(), loja_up)
    cfg["logo_arquivo"] = "logo.png"
    salvar_config_loja(loja_up, cfg)
    _registrar_log_acesso(user.get("login", ""), "LOGO_LOJA_ATUALIZADA", f"Loja={loja_up}")

    return jsonify({"ok": True, "msg": f"Logo atualizada para {loja_up}."})


@configuracoes_bp.delete("/lojas/api/<loja>/logo")
@login_required
def lojas_remover_logo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_editar_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para remover a logo desta loja."}), 403
    logo_path = resolver_logo_loja_path(loja_up)
    if logo_path and os.path.isfile(logo_path):
        os.remove(logo_path)

    cfg = _obter_config_loja_dict(carregar_configs_lojas(), loja_up)
    cfg.pop("logo_arquivo", None)
    salvar_config_loja(loja_up, cfg)
    _registrar_log_acesso(user.get("login", ""), "LOGO_LOJA_REMOVIDA", f"Loja={loja_up}")
    return jsonify({"ok": True, "msg": f"Logo removida de {loja_up}."})


@configuracoes_bp.get("/lojas/api/<loja>/logo")
@login_required
def lojas_ver_logo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    user, perms = _perms_atuais()
    loja_up = loja.strip().upper()
    if not _usuario_pode_ver_loja_doc(user, perms, loja_up):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    logo_path = resolver_logo_loja_path(loja_up)
    if not logo_path or not os.path.isfile(logo_path):
        return jsonify({"ok": False, "msg": "Logo não configurada."}), 404
    resp = make_response(send_file(logo_path, mimetype="image/png"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp
