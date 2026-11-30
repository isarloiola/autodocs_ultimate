"""
core/paths.py — Resolução centralizada de caminhos absolutos e validação anti path-traversal.
Funciona tanto em execução direta (.py) quanto empacotada via PyInstaller (.exe).
"""
import os
import re
import sys

BASE_DIR = (
    os.path.dirname(sys.executable)
    if getattr(sys, "frozen", False)
    else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

DATA_DIR        = os.path.join(BASE_DIR, "data")
LOGS_DIR        = os.path.join(BASE_DIR, "logs")
DB_NAME         = os.path.join(DATA_DIR, "entregas.db")
CONFIG_DB       = os.path.join(DATA_DIR, "config.db")
PASTA_ARQUIVOS  = os.path.join(BASE_DIR, "lojas")
ASSINATURAS_DIR = os.path.join(DATA_DIR, "assinaturas")
LOG_FILE        = os.path.join(LOGS_DIR, "autodocs.log")
BACKUPS_DIR     = os.path.join(BASE_DIR, "backups")
SESSION_DIR     = os.path.join(BASE_DIR, "flask_session")


def resolver_pasta_assinaturas() -> str:
    """Retorna e garante a existência da pasta permanente de PDFs assinados."""
    os.makedirs(ASSINATURAS_DIR, exist_ok=True)
    return ASSINATURAS_DIR


def resolver_pasta_arquivos() -> str:
    """Retorna o caminho efetivo da pasta de lojas/templates Word."""
    if os.path.exists(PASTA_ARQUIVOS):
        return PASTA_ARQUIVOS
    legado = os.path.join(BASE_DIR, "grupo de arquivos")
    if os.path.exists(legado):
        return legado
    return PASTA_ARQUIVOS


def validar_nome_segmento(nome: str) -> bool:
    """
    Rejeita nomes vazios ou com tentativas de path traversal.
    Preserva espaços e acentos (ao contrário de secure_filename).
    """
    if not nome or nome in (".", ".."):
        return False
    return ".." not in nome and "/" not in nome and "\\" not in nome and "\x00" not in nome


def caminho_seguro(base_dir: str, *partes: str) -> str | None:
    """Retorna o caminho absoluto resolvido se permanecer estritamente dentro de base_dir."""
    base = os.path.realpath(os.path.abspath(base_dir))
    alvo = os.path.realpath(os.path.abspath(os.path.join(base, *partes)))
    if alvo != base and not alvo.startswith(base + os.sep):
        return None
    return alvo


def sanitizar_nome_arquivo(nome: str, fallback: str = "arquivo") -> str:
    """Remove caracteres inválidos para nomes de arquivo no Windows/Linux."""
    limpo = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(nome or ""))
    limpo = re.sub(r"[\s_]+", "_", limpo).strip(" ._")
    return limpo or fallback
