"""blueprints/configuracoes_bp.py — Configurações do sistema e gestão de lojas/documentos"""
import os
import shutil
from flask import Blueprint, request, jsonify, render_template, session, send_file
from blueprints.auth_bp import login_required, perm_required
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
    return any(
        f.is_file() and eh_template_suportado(f.name)
        for f in os.scandir(pasta)
    )


def _caminho_seguro(*partes: str) -> str | None:
    """Retorna caminho absoluto se ficar dentro de PASTA_ARQ, senão None."""
    return caminho_seguro(PASTA_ARQ, *partes)


def _perms_atuais() -> tuple[dict, set[str]]:
    user = get_current_user() or {}
    perms = set(user.get("perms") or session.get("perms", []))
    return user, perms


def _tem_acesso_leitura_lojas(perms: set[str]) -> bool:
    return bool({"consultar_lojas", "gerenciar_templates", "configurar_sistema"} & perms)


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
    veiculos = sorted([f.name for f in os.scandir(pasta) if f.is_dir()])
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
    files = sorted([
        f.name for f in os.scandir(pasta)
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
        copia = dict(cfg)
        copia["smtp_pass_definida"] = bool((copia.get("smtp_pass") or "").strip())
        copia["smtp_pass"] = ""
        seguro[nome] = copia
    return jsonify(seguro)


@configuracoes_bp.post("/lojas/api/params")
@perm_required("configurar_lojas")
def lojas_salvar_params():
    d = request.get_json() or {}
    loja = (d.get("loja") or "").strip().upper()
    if not loja or not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400

    configs_exist = carregar_configs_lojas() or {}
    existente = configs_exist.get(loja, {}) if isinstance(configs_exist, dict) else {}
    smtp_pass_novo = (d.get("smtp_pass") or "").strip()
    if not smtp_pass_novo and not d.get("limpar_smtp_pass"):
        smtp_pass_final = (existente.get("smtp_pass") or "").strip()
    else:
        smtp_pass_final = smtp_pass_novo

    salvar_config_loja(loja, {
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
    return jsonify({"ok": True})
