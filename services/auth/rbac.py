"""
services/auth/rbac.py — Hierarquia de perfis, permissões RBAC, normalização de lojas e Sessao thread-local.
"""
import secrets
from datetime import datetime

from services.auth._ctx import _online, _online_lock, _tls, logger

HIERARQUIA = [
    "vendedor",
    "acessorio",
    "consultor",
    "entrega-tecnica",
    "admin-operacional",
    "admin",
]
NIVEIS_ADMIN = ("admin", "admin-operacional")


def eh_admin_principal(nivel: str) -> bool:
    """True apenas para o perfil Administrador Principal ('admin')."""
    return (nivel or "").strip() == "admin"


def eh_nivel_administrativo(nivel: str) -> bool:
    """True para perfis administrativos globais ('admin' e 'admin-operacional')."""
    return (nivel or "").strip() in NIVEIS_ADMIN


def pode_gerenciar_alvo_usuario(executor_nivel: str, alvo_nivel: str) -> bool:
    """Admin principal gerencia todos; admin-operacional não gerencia contas administrativas."""
    exec_n = (executor_nivel or "").strip()
    alvo_n = (alvo_nivel or "").strip()
    if exec_n == "admin":
        return True
    if exec_n == "admin-operacional":
        return alvo_n not in NIVEIS_ADMIN
    return False


PERMISSOES: dict[str, set[str]] = {
    "vendedor": {
        "ver_proprias_entregas",
        "confirmar_entrega",
        "gerar_word",
        "gerar_relatorio",
        "entrega_digital",
    },
    "acessorio": {
        "ver_entregas_escopo",
        "editar_acessorios",
    },
    "consultor": {
        "ver_entregas_escopo",
        "ver_historico",
        "ver_dashboard",
        "gerar_relatorio",
        "exportar_dados",
    },
    "entrega-tecnica": {
        "ver_entregas_escopo",
        "ver_todas_entregas",
        "ver_historico",
        "exportar_dados",
        "gerenciar_contatos",
        "criar_entrega",
        "editar_entrega",
        "editar_acessorios",
        "excluir_entrega",
        "entregar_veiculo",
        "enviar_forms",
        "fazer_backup",
        "ver_dashboard",
        "gerenciar_templates",
        "ver_usuarios",
        "criar_vendedor",
        "gerenciar_solicitacoes_cadastro",
        "gerar_word",
        "gerar_relatorio",
        "confirmar_entrega",
        "entrega_digital",
        "editar_doc_padrao_loja",
    },
    "admin-operacional": {
        "ver_entregas_escopo",
        "ver_todas_entregas",
        "acesso_todas_lojas",
        "ver_historico",
        "exportar_dados",
        "gerenciar_contatos",
        "criar_entrega",
        "editar_entrega",
        "editar_acessorios",
        "excluir_entrega",
        "entregar_veiculo",
        "enviar_forms",
        "ver_dashboard",
        "ver_usuarios",
        "criar_vendedor",
        "gerenciar_solicitacoes_cadastro",
        "gerenciar_usuarios",
        "aprovar_vinculos",
        "ver_todos_logs",
        "gerar_word",
        "gerar_relatorio",
        "confirmar_entrega",
        "consultar_lojas",
        "entrega_digital",
    },
    "admin": {
        "ver_entregas_escopo",
        "ver_todas_entregas",
        "acesso_todas_lojas",
        "ver_historico",
        "exportar_dados",
        "gerenciar_contatos",
        "criar_entrega",
        "editar_entrega",
        "editar_acessorios",
        "excluir_entrega",
        "entregar_veiculo",
        "enviar_forms",
        "fazer_backup",
        "ver_dashboard",
        "gerenciar_templates",
        "ver_usuarios",
        "criar_vendedor",
        "gerenciar_solicitacoes_cadastro",
        "gerar_word",
        "gerar_relatorio",
        "confirmar_entrega",
        "gerenciar_usuarios",
        "aprovar_vinculos",
        "ver_todos_logs",
        "configurar_smtp",
        "configurar_sistema",
        "consultar_lojas",
        "configurar_lojas",
        "excluir_loja",
        "gerenciar_admins",
        "restaurar_backup",
        "entrega_digital",
        "gerenciar_doc_padrao",
        "editar_doc_padrao_loja",
    },
}


def formatar_lojas_usuario(loja) -> str:
    """Normaliza string ou lista de lojas para armazenamento ('*' = todas, ou 'LOJA A,LOJA B')."""
    if isinstance(loja, (list, tuple, set)):
        itens = [str(x).strip().upper() for x in loja if str(x).strip()]
        if "*" in itens or "TODAS" in itens:
            return "*"
        return ",".join(sorted(set(itens)))
    s = str(loja or "").strip().upper()
    if s in ("*", "TODAS"):
        return "*"
    if "," in s:
        itens = [p.strip().upper() for p in s.split(",") if p.strip()]
        if "*" in itens or "TODAS" in itens:
            return "*"
        return ",".join(sorted(set(itens)))
    return s


def parse_lojas_usuario(loja_str: str) -> list[str] | None:
    """Retorna None se '*' (todas as lojas), [] se vazio, ou lista de lojas em UPPER."""
    s = str(loja_str or "").strip().upper()
    if not s:
        return []
    if s in ("*", "TODAS"):
        return None
    itens = [p.strip().upper() for p in s.split(",") if p.strip()]
    if "*" in itens or "TODAS" in itens:
        return None
    return itens


def _perms_do_nivel(nivel: str) -> set[str]:
    """Retorna o conjunto exato de permissões do nível informado."""
    return set(PERMISSOES.get(nivel, set()))


class Sessao:
    """
    Mantém o usuário logado usando threading.local().
    Cada thread tem sua própria sessão independente sem interferência entre usuários.
    """

    @staticmethod
    def _s():
        if not hasattr(_tls, "autenticado"):
            _tls.usuario_id = None
            _tls.nome = ""
            _tls.login = ""
            _tls.nivel = "vendedor"
            _tls.perms = set()
            _tls.senha_padrao = 1
            _tls.loja = ""
            _tls.autenticado = False
            _tls.session_key = None
        return _tls

    @classmethod
    def iniciar(cls, usuario_id: int, nome: str, login: str, nivel: str, senha_padrao: int = 1, loja: str = ""):
        s = cls._s()
        s.usuario_id = usuario_id
        s.nome = nome
        s.login = login
        s.nivel = nivel
        s.perms = _perms_do_nivel(nivel)
        s.senha_padrao = senha_padrao
        s.loja = loja
        s.autenticado = True
        key = secrets.token_hex(8)
        s.session_key = key
        with _online_lock:
            _online[key] = {
                "nome": nome, "login": login, "nivel": nivel,
                "fonte": "Desktop",
                "desde": datetime.now().strftime("%H:%M"),
            }
        logger.info(f"Sessão iniciada: {login} [{nivel}]")

    @classmethod
    def encerrar(cls):
        s = cls._s()
        login = s.login
        key = s.session_key
        if key:
            with _online_lock:
                _online.pop(key, None)
        s.usuario_id = None
        s.nome = ""
        s.login = ""
        s.nivel = "vendedor"
        s.perms = set()
        s.loja = ""
        s.autenticado = False
        s.session_key = None
        logger.info(f"Sessão encerrada: {login}")

    @classmethod
    def autenticado(cls) -> bool:
        return cls._s().autenticado

    @classmethod
    def usuario_id(cls) -> int | None:
        return cls._s().usuario_id

    @classmethod
    def nome(cls) -> str:
        return cls._s().nome

    @classmethod
    def login(cls) -> str:
        return cls._s().login

    @classmethod
    def nivel(cls) -> str:
        return cls._s().nivel

    @classmethod
    def has_perm(cls, permissao: str) -> bool:
        return permissao in cls._s().perms

    @classmethod
    def senha_padrao(cls) -> int:
        return cls._s().senha_padrao

    @classmethod
    def loja(cls) -> str:
        return cls._s().loja

    @classmethod
    def info(cls) -> dict:
        s = cls._s()
        return {
            "id": s.usuario_id,
            "nome": s.nome,
            "login": s.login,
            "nivel": s.nivel,
            "perms": list(s.perms),
            "senha_padrao": s.senha_padrao,
            "loja": s.loja,
        }


def has_perm(permissao: str) -> bool:
    return Sessao.has_perm(permissao)


def registrar_online(key: str, nome: str, login: str, nivel: str, fonte: str = "Web"):
    with _online_lock:
        _online[key] = {
            "nome": nome, "login": login, "nivel": nivel,
            "fonte": fonte,
            "desde": datetime.now().strftime("%H:%M"),
        }


def remover_online(key: str):
    with _online_lock:
        _online.pop(key, None)


def listar_online() -> list[dict]:
    with _online_lock:
        return list(_online.values())
