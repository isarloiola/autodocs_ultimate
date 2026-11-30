"""blueprints/configuracoes_bp.py — Configurações do sistema e gestão de lojas/documentos"""
import io
import os
import shutil
from flask import Blueprint, request, jsonify, render_template, session, send_file, make_response
from blueprints.auth_bp import login_required, perm_required
from core.checklist_padrao import (
    PRESETS_REVISAO,
    _normalizar_regras_modelos,
    obter_doc_padrao_global,
    resetar_doc_padrao_global,
    resolver_config_loja_documento,
    resolver_logo_loja_path,
    resolver_pasta_loja_existente,
    salvar_doc_padrao_global,
    validar_schema_doc_padrao,
)
from core.extensions import limiter
from core.paths import PASTA_ARQUIVOS as PASTA_ARQ, validar_nome_segmento as _validar_nome, caminho_seguro
from core.security import (
    get_current_user,
    is_api_request,
    autorizar_loja_templates as _autorizar_loja_templates,
)
from services.auth import verificar_senha_usuario, _registrar_log_acesso
from services.database import (
    get_config, set_config, get_lojas_disponiveis,
    carregar_configs_lojas, salvar_config_loja,
    diagnosticar_impacto_loja, arquivar_e_excluir_loja,
    listar_lojas_quarentena, restaurar_loja_quarentena,
)
from services.word_generator import (
    eh_template_suportado,
    extensao_valida_upload,
    mimetype_template,
)

configuracoes_bp = Blueprint("configuracoes", __name__, url_prefix="/configuracoes")

_CHAVES = [
    "forms_url",
    "smtp_host", "smtp_port", "smtp_user", "smtp_pass", "smtp_from",
]
_CHAVES_PUBLICAS = {"forms_url"}


# ── Helpers ───────────────────────────────────────────────────────────────────

def _pasta_loja(loja: str) -> str:
    return os.path.join(PASTA_ARQ, loja) if loja else PASTA_ARQ


def _tem_docx_diretos(pasta: str) -> bool:
    """True se a pasta contém templates diretamente (pasta de veículo legado, não loja)."""
    if not os.path.isdir(pasta):
        return False
    with os.scandir(pasta) as it:
        return any(
            f.is_file() and eh_template_suportado(f.name)
            for f in it
        )


def _caminho_seguro(*partes: str) -> str | None:
    """Retorna caminho absoluto se ficar dentro de PASTA_ARQ, senão None."""
    return caminho_seguro(PASTA_ARQ, *partes)


def _perms_atuais() -> tuple[dict, set[str]]:
    user = get_current_user() or {}
    perms = set(user.get("perms") or session.get("perms", []))
    return user, perms


def _tem_acesso_leitura_lojas(perms: set[str]) -> bool:
    return bool({"consultar_lojas", "gerenciar_templates", "configurar_sistema", "gerenciar_doc_padrao"} & perms)


def _usuario_pode_ver_loja_doc(user: dict, perms: set[str], loja_up: str) -> bool:
    """Autoriza leitura da config/logo de uma loja para admins, consulta ou entrega_digital do escopo."""
    if {"gerenciar_doc_padrao", "consultar_lojas", "configurar_lojas"} & perms:
        return True
    if "entrega_digital" in perms or "gerenciar_templates" in perms:
        nivel = (user.get("nivel") or "").strip()
        if nivel in ("admin", "admin-operacional"):
            return True
        loja_u = (user.get("loja") or session.get("loja") or "").strip().upper()
        lojas_u = [l.strip().upper() for l in (user.get("lojas") or []) if l]
        if lojas_u:
            return loja_up in lojas_u
        return bool(loja_u) and loja_u == loja_up
    return False


# ── Configurações gerais ──────────────────────────────────────────────────────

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
    from services.email_sender import testar_conexao_smtp
    dados = request.get_json(silent=True) or {}
    loja = (dados.get("loja") or "").strip() or None
    ok, msg = testar_conexao_smtp(get_config, loja=loja)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@configuracoes_bp.post("/api/backup")
@perm_required("fazer_backup")
def api_fazer_backup():
    from services.database import fazer_backup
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
    from services.database import listar_backups
    return jsonify(listar_backups())


# ── Gestão de Lojas ───────────────────────────────────────────────────────────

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


def _contar_modelos_loja(loja: str) -> int:
    """Conta subpastas de modelos de veículo dentro da pasta física da loja."""
    if not loja or not _validar_nome(loja):
        return 0
    pasta = _caminho_seguro(_pasta_loja(loja))
    if not pasta or not os.path.isdir(pasta):
        pasta = resolver_pasta_loja_existente(loja)
    if not pasta or not os.path.isdir(pasta):
        return 0
    try:
        with os.scandir(pasta) as it:
            return sum(1 for f in it if f.is_dir())
    except OSError:
        return 0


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

    resumo = {}
    for nome in lojas_lista:
        loja_up = str(nome).strip().upper()
        if not loja_up:
            continue
        resumo[loja_up] = {
            "modelos_qtd": _contar_modelos_loja(loja_up),
            "tem_logo": bool(resolver_logo_loja_path(loja_up)),
        }
    return jsonify(resumo)


@configuracoes_bp.post("/lojas/api/")
@perm_required("configurar_lojas")
def lojas_criar():
    d    = request.get_json() or {}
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


# ── Gestão de Modelos (veículos por loja) ─────────────────────────────────────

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
    d    = request.get_json() or {}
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
    if not _autorizar_loja_templates(loja, escrita=True):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    pasta = _caminho_seguro(_pasta_loja(loja), veiculo)
    if pasta is None or not os.path.exists(pasta):
        return jsonify({"ok": False, "msg": "Modelo não encontrado."}), 404
    shutil.rmtree(pasta)
    return jsonify({"ok": True})


# ── Gestão de Templates (.docx / .odt / .ods / .xlsx por modelo) ──────────────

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
    nome  = secure_filename(arquivo.filename)   # secure_filename só para o ARQUIVO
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
    configs = carregar_configs_lojas() or {}
    seguro = {}
    for nome, cfg in configs.items():
        if not isinstance(cfg, dict):
            continue
        loja_up = str(nome).strip().upper()
        copia = dict(cfg)
        copia["smtp_pass_definida"] = bool((copia.get("smtp_pass") or "").strip())
        copia["smtp_pass"] = ""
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
        seguro[loja_up] = copia
    return jsonify(seguro)


@configuracoes_bp.post("/lojas/api/params")
@perm_required("configurar_lojas")
def lojas_salvar_params():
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
        "smtp_port": (d.get("smtp_port") or "").strip(),
        "smtp_user": (d.get("smtp_user") or "").strip(),
        "smtp_pass": smtp_pass_final,
        "smtp_from": (d.get("smtp_from") or "").strip(),
        "smtp_nome": (d.get("smtp_nome") or "").strip(),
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
    if "regras_revisao_modelos" in d and isinstance(d.get("regras_revisao_modelos"), dict):
        merged["regras_revisao_modelos"] = _normalizar_regras_modelos(d.get("regras_revisao_modelos"))

    salvar_config_loja(loja, merged)
    return jsonify({"ok": True})


@configuracoes_bp.get("/doc-padrao/api/presets")
@login_required
def doc_padrao_presets():
    """Retorna os presets rápidos de regra de 1ª revisão para configurações e tablet."""
    return jsonify({"ok": True, "presets": PRESETS_REVISAO})


@configuracoes_bp.post("/lojas/api/<loja>/revisao-modelo")
@perm_required("configurar_lojas")
def lojas_salvar_revisao_modelo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    loja_up = loja.strip().upper()
    d = request.get_json(silent=True) or {}
    veiculo = (d.get("veiculo") or "").strip().upper()
    if not veiculo or not _validar_nome(veiculo):
        return jsonify({"ok": False, "msg": "Modelo de veículo inválido."}), 400
    regra = str(d.get("regra") or "").strip()[:1500]

    configs_exist = carregar_configs_lojas() or {}
    cfg = {}
    if isinstance(configs_exist, dict):
        if isinstance(configs_exist.get(loja_up), dict):
            cfg = dict(configs_exist[loja_up])
        else:
            for k, v in configs_exist.items():
                if str(k).strip().upper() == loja_up and isinstance(v, dict):
                    cfg = dict(v)
                    break

    regras_modelos = _normalizar_regras_modelos(cfg.get("regras_revisao_modelos"))
    if regra:
        regras_modelos[veiculo] = regra
    else:
        regras_modelos.pop(veiculo, None)
    cfg["regras_revisao_modelos"] = regras_modelos
    salvar_config_loja(loja_up, cfg)

    user = get_current_user() or {}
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


# ── Logo e Documento Padrão por Loja ──────────────────────────────────────────

_MAX_LOGO_BYTES = 2 * 1024 * 1024


@configuracoes_bp.post("/lojas/api/<loja>/logo")
@perm_required("configurar_lojas")
def lojas_upload_logo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    loja_up = loja.strip().upper()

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

    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg["logo_arquivo"] = "logo.png"
    salvar_config_loja(loja_up, cfg)

    return jsonify({"ok": True, "msg": f"Logo atualizada para {loja_up}."})


@configuracoes_bp.delete("/lojas/api/<loja>/logo")
@perm_required("configurar_lojas")
def lojas_remover_logo(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome de loja inválido."}), 400
    loja_up = loja.strip().upper()
    logo_path = resolver_logo_loja_path(loja_up)
    if logo_path and os.path.isfile(logo_path):
        os.remove(logo_path)

    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg.pop("logo_arquivo", None)
    salvar_config_loja(loja_up, cfg)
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
@perm_required("gerenciar_doc_padrao")
def doc_padrao_salvar_loja(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    loja_up = loja.strip().upper()
    payload = request.get_json(silent=True) or {}
    ok, msg, norm = validar_schema_doc_padrao(payload)
    if not ok:
        return jsonify({"ok": False, "msg": msg}), 400

    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg["doc_padrao_override"] = norm
    salvar_config_loja(loja_up, cfg)

    user = get_current_user() or {}
    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_LOJA_SALVO", f"Loja={loja_up}")
    res = resolver_config_loja_documento(loja_up)
    res.pop("logo_path", None)
    return jsonify({"ok": True, "msg": f"Modelo personalizado salvo para {loja_up}.", "config": res})


@configuracoes_bp.delete("/doc-padrao/api/loja/<loja>")
@perm_required("gerenciar_doc_padrao")
def doc_padrao_reset_loja(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400
    loja_up = loja.strip().upper()
    configs_exist = carregar_configs_lojas() or {}
    cfg = dict(configs_exist.get(loja_up) or {}) if isinstance(configs_exist, dict) else {}
    cfg.pop("doc_padrao_override", None)
    salvar_config_loja(loja_up, cfg)

    user = get_current_user() or {}
    _registrar_log_acesso(user.get("login", ""), "DOC_PADRAO_LOJA_RESET", f"Loja={loja_up}")
    res = resolver_config_loja_documento(loja_up)
    res.pop("logo_path", None)
    return jsonify({"ok": True, "msg": f"{loja_up} restaurada para o Template Geral.", "config": res})
