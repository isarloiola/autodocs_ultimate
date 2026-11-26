"""blueprints/configuracoes_bp.py — Configurações do sistema e gestão de lojas/documentos"""
import os
import shutil
from flask import Blueprint, request, jsonify, render_template, session, send_file
from blueprints.auth_bp import login_required, perm_required
from core.paths import PASTA_ARQUIVOS as PASTA_ARQ, validar_nome_segmento as _validar_nome, caminho_seguro
from core.security import get_current_user
from services.database import (
    get_config, set_config, get_lojas_disponiveis,
    carregar_configs_lojas, salvar_config_loja,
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


def _autorizar_loja_templates(loja: str) -> bool:
    """Admin acessa qualquer loja; entrega-tecnica acessa apenas a própria loja."""
    user = get_current_user() or {}
    nivel = user.get("nivel") or session.get("nivel", "")
    if nivel == "admin":
        return True
    if nivel == "entrega-tecnica":
        alvo = (loja or "").strip().upper()
        lojas_user = [l.strip().upper() for l in (user.get("lojas") or []) if l]
        if lojas_user:
            return alvo in lojas_user
        loja_user = (user.get("loja") or session.get("loja") or "").strip().upper()
        return bool(loja_user) and loja_user == alvo
    return False


# ── Configurações gerais ──────────────────────────────────────────────────────

@configuracoes_bp.get("/")
@perm_required("gerenciar_templates")
def pagina():
    return render_template("configuracoes.html")


@configuracoes_bp.get("/api/")
@login_required
def api_listar():
    chave = request.args.get("chave")
    if chave:
        if chave not in _CHAVES_PUBLICAS and "configurar_sistema" not in session.get("perms", []):
            return jsonify({"ok": False, "msg": "Sem permissão"}), 403
        return jsonify({"chave": chave, "valor": get_config(chave)})
    if "configurar_sistema" not in session.get("perms", []):
        return jsonify({"ok": False, "msg": "Sem permissão"}), 403
    return jsonify({k: get_config(k) for k in _CHAVES})


@configuracoes_bp.post("/api/")
@perm_required("configurar_sistema")
def api_salvar():
    dados = request.get_json() or {}
    for chave, valor in dados.items():
        if chave in _CHAVES:
            set_config(chave, str(valor))
    return jsonify({"ok": True, "msg": "Configurações salvas."})


# ── Gestão de Lojas ───────────────────────────────────────────────────────────

@configuracoes_bp.get("/lojas/api/lista")
@login_required
def lojas_lista_publica():
    """Retorna nomes das lojas — acessível a qualquer usuário logado (p/ dropdowns)."""
    return jsonify(get_lojas_disponiveis())


@configuracoes_bp.get("/lojas/api/")
@perm_required("gerenciar_templates")
def lojas_listar():
    """Admin lista todas as lojas; entrega-tecnica lista apenas a própria loja."""
    if session.get("nivel") == "entrega-tecnica":
        loja_user = (session.get("loja") or "").strip().upper()
        return jsonify([loja_user] if loja_user else [])
    return jsonify(get_lojas_disponiveis())


@configuracoes_bp.post("/lojas/api/")
@perm_required("configurar_sistema")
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


@configuracoes_bp.delete("/lojas/api/<loja>")
@perm_required("configurar_sistema")
def lojas_excluir(loja):
    if not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    pasta = _caminho_seguro(_pasta_loja(loja))
    if pasta is None or not os.path.exists(pasta):
        return jsonify({"ok": False, "msg": "Loja não encontrada."}), 404
    shutil.rmtree(pasta)
    return jsonify({"ok": True})


# ── Gestão de Modelos (veículos por loja) ─────────────────────────────────────

@configuracoes_bp.get("/lojas/api/<loja>/veiculos")
@perm_required("gerenciar_templates")
def veiculos_listar(loja):
    if not _autorizar_loja_templates(loja):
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
    if not _autorizar_loja_templates(loja):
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
    if not _autorizar_loja_templates(loja):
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
@perm_required("gerenciar_templates")
def templates_listar(loja, veiculo):
    if not _autorizar_loja_templates(loja):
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
    if not _autorizar_loja_templates(loja):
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
    if not _autorizar_loja_templates(loja):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403
    if not _validar_nome(loja) or not _validar_nome(veiculo) or not _validar_nome(nome):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    caminho = _caminho_seguro(_pasta_loja(loja), veiculo, nome)
    if caminho is None or not os.path.exists(caminho):
        return jsonify({"ok": False, "msg": "Arquivo não encontrado."}), 404
    os.remove(caminho)
    return jsonify({"ok": True})


@configuracoes_bp.get("/lojas/api/<loja>/templates/<veiculo>/<nome>")
@perm_required("gerenciar_templates")
def templates_download(loja, veiculo, nome):
    if not _autorizar_loja_templates(loja):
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
@login_required
def lojas_get_params():
    return jsonify(carregar_configs_lojas())


@configuracoes_bp.post("/lojas/api/params")
@perm_required("configurar_sistema")
def lojas_salvar_params():
    d = request.get_json() or {}
    loja = (d.get("loja") or "").strip().upper()
    if not loja or not _validar_nome(loja):
        return jsonify({"ok": False, "msg": "Loja inválida."}), 400

    salvar_config_loja(loja, {
        "cnpj": (d.get("cnpj") or "").strip(),
        "dominio": (d.get("dominio") or "").strip().lower(),
        "forms_url": (d.get("forms_url") or "").strip(),
        "forms_mapping": (d.get("forms_mapping") or "").strip(),
        "smtp_host": (d.get("smtp_host") or "").strip(),
        "smtp_port": (d.get("smtp_port") or "").strip(),
        "smtp_user": (d.get("smtp_user") or "").strip(),
        "smtp_pass": (d.get("smtp_pass") or "").strip(),
        "smtp_from": (d.get("smtp_from") or "").strip(),
        "smtp_nome": (d.get("smtp_nome") or "").strip(),
        "app_name": (d.get("app_name") or "").strip(),
    })
    return jsonify({"ok": True})
