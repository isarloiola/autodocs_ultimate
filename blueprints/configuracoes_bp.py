"""
blueprints/configuracoes_bp.py — Fachada compatível do blueprint de configurações.

Mantém `PASTA_ARQ` e `configuracoes_bp` para `core.app_factory` e `patch.object` em testes.
"""
from core.paths import PASTA_ARQUIVOS as PASTA_ARQ
from blueprints.configuracoes import configuracoes_bp

__all__ = ["PASTA_ARQ", "configuracoes_bp"]
