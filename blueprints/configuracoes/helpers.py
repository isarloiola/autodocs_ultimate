"""
blueprints/configuracoes/helpers.py — Instância do blueprint e utilitários compartilhados.
"""
import os
import sys

from flask import Blueprint, session

from core import paths
from core.checklist_padrao import resolver_pasta_loja_existente
from core.paths import caminho_seguro, validar_nome_segmento as _validar_nome
from core.security import autorizar_loja_templates, get_current_user
from services.word_generator import eh_template_suportado

configuracoes_bp = Blueprint("configuracoes", __name__, url_prefix="/configuracoes")

_CHAVES = [
    "forms_url",
    "smtp_host", "smtp_port", "smtp_security", "smtp_user", "smtp_pass", "smtp_from",
]
_CHAVES_PUBLICAS = {"forms_url"}
_MAX_LOGO_BYTES = 2 * 1024 * 1024


def pasta_arq() -> str:
    """Resolve `PASTA_ARQ` dinamicamente a partir da fachada para respeitar `patch.object` em testes."""
    mod = sys.modules.get("blueprints.configuracoes_bp")
    val = getattr(mod, "PASTA_ARQ", None) if mod else None
    return val or paths.PASTA_ARQUIVOS


def _pasta_loja(loja: str) -> str:
    base = pasta_arq()
    return os.path.join(base, loja) if loja else base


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
    """Retorna caminho absoluto se ficar dentro de pasta_arq(), senão None."""
    return caminho_seguro(pasta_arq(), *partes)


def _perms_atuais() -> tuple[dict, set[str]]:
    user = get_current_user() or {}
    perms = set(user.get("perms") or session.get("perms", []))
    return user, perms


def _tem_acesso_leitura_lojas(perms: set[str]) -> bool:
    return bool({
        "consultar_lojas",
        "gerenciar_templates",
        "configurar_sistema",
        "gerenciar_doc_padrao",
        "editar_doc_padrao_loja",
    } & perms)


def _usuario_pode_ver_loja_doc(user: dict, perms: set[str], loja_up: str) -> bool:
    """Autoriza leitura da config/logo de uma loja para admins, consulta ou entrega_digital do escopo."""
    if {"gerenciar_doc_padrao", "consultar_lojas", "configurar_lojas"} & perms:
        return True
    if "entrega_digital" in perms or "gerenciar_templates" in perms or "editar_doc_padrao_loja" in perms:
        nivel = (user.get("nivel") or "").strip()
        if nivel in ("admin", "admin-operacional"):
            return True
        loja_u = (user.get("loja") or session.get("loja") or "").strip().upper()
        lojas_u = [l.strip().upper() for l in (user.get("lojas") or []) if l]
        if lojas_u:
            return loja_up in lojas_u
        return bool(loja_u) and loja_u == loja_up
    return False


def _usuario_pode_editar_loja_doc(user: dict, perms: set[str], loja_up: str) -> bool:
    """Admin Principal edita qualquer loja; entregador edita apenas a própria loja."""
    if "gerenciar_doc_padrao" in perms:
        return True
    if "editar_doc_padrao_loja" in perms:
        return autorizar_loja_templates(loja_up, user, escrita=True)
    return False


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
