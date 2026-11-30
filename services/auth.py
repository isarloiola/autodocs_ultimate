"""
auth.py
Sistema de autenticação, hierarquia de usuários e controle de sessão.
Adiciona novas tabelas ao banco existente sem quebrar nada.

HIERARQUIA (do mais alto ao mais baixo):
  admin      → acesso total, gerencia usuários
  gerente    → acesso total exceto gerenciar usuários
  consultor  → somente visualização nas lojas autorizadas pelo admin (sem editar/criar/excluir)
  vendedor   → visualizar próprias entregas, confirmar

As permissões são verificadas via has_perm(permissao) em qualquer parte do app.
"""

import sqlite3
import hashlib
import hmac
import os
import secrets
import logging
import threading
from datetime import datetime
from core.paths import DB_NAME, CONFIG_DB
from core.db import get_db_conn

# Armazenamento thread-local: cada thread (desktop, cada requisição web) tem
# sua própria sessão sem interferir nas outras.
_tls = threading.local()

# ── Sessões online (global, protegido por lock) ───────────────────────────────
_online: dict[str, dict] = {}
_online_lock = threading.Lock()

logger = logging.getLogger("autodocs.auth")

# ---------------------------------------------------------------------------
# HIERARQUIA E PERMISSÕES
# ---------------------------------------------------------------------------

# Níveis de acesso disponíveis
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


# ---------------------------------------------------------------------------
# SESSÃO ATUAL (singleton em memória)
# ---------------------------------------------------------------------------

class Sessao:
    """
    Mantém o usuário logado usando threading.local().
    Cada thread (app desktop, cada requisição web) tem sua própria sessão
    independente — múltiplos usuários simultâneos sem interferência.
    """

    @staticmethod
    def _s():
        """Retorna o estado desta thread, inicializando se necessário."""
        if not hasattr(_tls, "autenticado"):
            _tls.usuario_id   = None
            _tls.nome         = ""
            _tls.login        = ""
            _tls.nivel        = "vendedor"
            _tls.perms        = set()
            _tls.senha_padrao = 1
            _tls.loja         = ""
            _tls.autenticado  = False
            _tls.session_key  = None
        return _tls

    @classmethod
    def iniciar(cls, usuario_id: int, nome: str, login: str, nivel: str, senha_padrao: int = 1, loja: str = ""):
        s = cls._s()
        s.usuario_id  = usuario_id
        s.nome        = nome
        s.login       = login
        s.nivel       = nivel
        s.perms       = _perms_do_nivel(nivel)
        s.senha_padrao = senha_padrao
        s.loja        = loja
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
        s     = cls._s()
        login = s.login
        key   = s.session_key
        if key:
            with _online_lock:
                _online.pop(key, None)
        s.usuario_id  = None
        s.nome        = ""
        s.login       = ""
        s.nivel       = "vendedor"
        s.perms       = set()
        s.loja        = ""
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
            "id":    s.usuario_id,
            "nome":  s.nome,
            "login": s.login,
            "nivel": s.nivel,
            "perms": list(s.perms),
            "senha_padrao": s.senha_padrao,
            "loja":  s.loja,
        }


# Atalho global
def has_perm(permissao: str) -> bool:
    return Sessao.has_perm(permissao)


# ---------------------------------------------------------------------------
# CONEXÃO
# ---------------------------------------------------------------------------

def _conn():
    return get_db_conn(DB_NAME)


# ---------------------------------------------------------------------------
# SETUP — TABELAS DE USUÁRIOS
# ---------------------------------------------------------------------------

def setup_auth_db():
    """
    Cria as tabelas de usuários e log de acesso.
    Seguro para chamar múltiplas vezes.
    Cria o usuário admin padrão se o banco estiver vazio.
    """
    with _conn() as conn:
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                nome         TEXT NOT NULL,
                login        TEXT NOT NULL UNIQUE,
                senha_hash   TEXT NOT NULL,
                salt         TEXT NOT NULL,
                nivel        TEXT NOT NULL DEFAULT 'vendedor',
                ativo        INTEGER NOT NULL DEFAULT 1,
                criado_em    TEXT NOT NULL,
                ultimo_login TEXT,
                criado_por   INTEGER
            )
        """)

        # Migrations — adiciona colunas novas sem quebrar bancos legados
        for col_def in [
            "gerente_id INTEGER REFERENCES usuarios(id)",
            "loja TEXT DEFAULT ''",
            "hash_version TEXT DEFAULT 'sha256'",
            "senha_padrao INTEGER DEFAULT 1",
            "cpf TEXT DEFAULT ''",
            "email TEXT DEFAULT ''",
            "telefone TEXT DEFAULT ''",
        ]:
            try:
                cur.execute(f"ALTER TABLE usuarios ADD COLUMN {col_def}")
            except Exception:
                pass

        # Tabela de relacionamento N:N vendedor ↔ gerente
        cur.execute("""
            CREATE TABLE IF NOT EXISTS vendedor_gerentes (
                vendedor_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                gerente_id  INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                PRIMARY KEY (vendedor_id, gerente_id)
            )
        """)

        # Migra gerente_id existente → junction table (executa 1x, ignora duplicatas)
        cur.execute(
            "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) "
            "SELECT id, gerente_id FROM usuarios WHERE gerente_id IS NOT NULL"
        )

        cur.execute("""
            CREATE TABLE IF NOT EXISTS log_acesso (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp  TEXT NOT NULL,
                login      TEXT NOT NULL,
                acao       TEXT NOT NULL,
                ip         TEXT,
                detalhe    TEXT
            )
        """)

        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_usuarios_cpf ON usuarios(cpf)",
            "CREATE INDEX IF NOT EXISTS idx_usuarios_nivel_loja ON usuarios(nivel, loja)",
            "CREATE INDEX IF NOT EXISTS idx_log_acesso_ts ON log_acesso(timestamp)",
        ):
            try:
                cur.execute(idx_sql)
            except Exception:
                pass

        # ── CORREÇÃO EXTRA: garante hash_version correto em admins legados ──
        # Caso o banco já exista mas tenha sido criado com a versão bugada
        # (hash PBKDF2 gravado com hash_version='sha256'), corrige silenciosamente.
        cur.execute(
            "UPDATE usuarios SET hash_version='pbkdf2' "
            "WHERE login='admin' AND hash_version != 'pbkdf2'"
        )

        # Migração automática: converte nível 'gerente' em 'entrega-tecnica'
        cur.execute("UPDATE usuarios SET nivel='entrega-tecnica' WHERE nivel='gerente'")

        # Cria admin padrão se não existir nenhum usuário
        cur.execute("SELECT COUNT(*) FROM usuarios")
        if cur.fetchone()[0] == 0:
            salt  = secrets.token_hex(16)
            default_pwd = os.getenv("AUTODOCS_ADMIN_DEFAULT_PASSWORD", "admin123")
            hsh   = _hash_senha(default_pwd, salt)
            agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            cur.execute(
                # ── FIX: hash_version='pbkdf2' explícito — não depende do DEFAULT ──
                "INSERT INTO usuarios "
                "(nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("Administrador", "admin", hsh, salt, "pbkdf2", "admin", 1, agora),
            )
            logger.warning(
                "Usuário admin padrão criado. Altere a senha imediatamente após o primeiro login."
            )

    logger.info("Tabelas de autenticação verificadas/criadas.")


# ---------------------------------------------------------------------------
# HASH DE SENHA
# ---------------------------------------------------------------------------

def _hash_senha(senha: str, salt: str) -> str:
    """PBKDF2-SHA256 com 260 000 iterações (OWASP 2024)."""
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt.encode("utf-8"), 260_000)
    return dk.hex()


def _hash_senha_sha256_legacy(senha: str, salt: str) -> str:
    """SHA-256 simples — usado apenas para migração de senhas antigas."""
    return hashlib.sha256(f"{salt}{senha}".encode("utf-8")).hexdigest()


def verificar_senha_usuario(id_usuario: int, senha: str) -> bool:
    """Verifica a senha atual de um usuário ativo sem alterar sessão ou ultimo_login."""
    if not id_usuario or not senha:
        return False
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT senha_hash, salt, COALESCE(hash_version, 'sha256'), ativo "
                "FROM usuarios WHERE id=?",
                (int(id_usuario),),
            )
            row = cur.fetchone()
        if not row:
            return False
        hsh, salt, hash_ver, ativo = row
        if not ativo:
            return False
        if hash_ver == "pbkdf2":
            calculado = _hash_senha(senha, salt)
        else:
            calculado = _hash_senha_sha256_legacy(senha, salt)
        return hmac.compare_digest(calculado, hsh or "")
    except Exception:
        logger.exception("Erro ao verificar senha do usuário %s", id_usuario)
        return False


# ---------------------------------------------------------------------------
# AUTENTICAÇÃO
# ---------------------------------------------------------------------------

def autenticar(login: str, senha: str, ip: str = None) -> tuple[bool, str]:
    """
    Tenta autenticar o usuário.
    Retorna (sucesso: bool, mensagem: str).
    Em caso de sucesso, inicia a Sessao automaticamente.
    Faz upgrade automático de hash SHA-256 legado → PBKDF2 na primeira autenticação bem-sucedida.
    """
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, nome, login, senha_hash, salt, nivel, ativo, "
                "COALESCE(hash_version,'sha256'), COALESCE(senha_padrao, 1), COALESCE(loja, '') "
                "FROM usuarios WHERE login=?",
                (login.strip(),),
            )
            row = cur.fetchone()

        if not row:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Usuário não encontrado")
            return False, "Usuário ou senha incorretos."

        id_, nome, login_db, hsh, salt, nivel, ativo, hash_ver, senha_padrao, loja = row

        if not ativo:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Conta inativa")
            return False, "Conta inativa. Contate o administrador."

        # Verifica hash de acordo com a versão armazenada
        if hash_ver == "pbkdf2":
            ok = _hash_senha(senha, salt) == hsh
        else:
            ok = _hash_senha_sha256_legacy(senha, salt) == hsh

        if not ok:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Senha incorreta")
            return False, "Usuário ou senha incorretos."

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        with _conn() as conn:
            if hash_ver != "pbkdf2":
                # Upgrade automático para PBKDF2
                novo_salt = secrets.token_hex(16)
                novo_hsh  = _hash_senha(senha, novo_salt)
                conn.execute(
                    "UPDATE usuarios SET ultimo_login=?, senha_hash=?, salt=?, hash_version='pbkdf2' WHERE id=?",
                    (agora, novo_hsh, novo_salt, id_),
                )
            else:
                conn.execute(
                    "UPDATE usuarios SET ultimo_login=? WHERE id=?",
                    (agora, id_),
                )

        Sessao.iniciar(id_, nome, login_db, nivel, senha_padrao, loja)
        _registrar_log_acesso(login, "LOGIN_OK", f"Nível: {nivel}")
        return True, "Login realizado com sucesso."

    except Exception as e:
        logger.error(f"Erro na autenticação: {e}")
        return False, f"Erro interno: {e}"


def encerrar_sessao():
    login = Sessao.login()
    Sessao.encerrar()
    _registrar_log_acesso(login, "LOGOUT", "")


# ---------------------------------------------------------------------------
# SESSÕES ONLINE (utilitários de módulo)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# CRUD DE USUÁRIOS
# ---------------------------------------------------------------------------

def listar_usuarios() -> list[dict]:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, criado_em, ultimo_login, loja, cpf, email, telefone "
            "FROM usuarios ORDER BY nivel DESC, nome"
        )
        rows_base = cur.fetchall()
        result = []
        for row in rows_base:
            uid = row[0]
            cur.execute(
                "SELECT g.id, g.nome FROM usuarios g "
                "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
                "WHERE vg.vendedor_id=?",
                (uid,),
            )
            gerentes = cur.fetchall()
            result.append({
                "id": row[0], "nome": row[1], "login": row[2], "nivel": row[3],
                "ativo": row[4], "criado_em": row[5], "ultimo_login": row[6],
                "loja": row[7] or "",
                "cpf": row[8] or "",
                "email": row[9] or "",
                "telefone": row[10] or "",
                "gerentes_ids":   [g[0] for g in gerentes],
                "gerentes_nomes": ", ".join(g[1] for g in gerentes),
            })
        return result


def buscar_usuario(id_usuario: int) -> dict | None:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, criado_em, ultimo_login, loja, cpf, email, telefone "
            "FROM usuarios WHERE id=?",
            (id_usuario,),
        )
        row = cur.fetchone()
        if not row:
            return None
        uid = row[0]
        cur.execute(
            "SELECT g.id, g.nome FROM usuarios g "
            "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
            "WHERE vg.vendedor_id=?",
            (uid,),
        )
        gerentes = cur.fetchall()
        return {
            "id": row[0], "nome": row[1], "login": row[2], "nivel": row[3],
            "ativo": row[4], "criado_em": row[5], "ultimo_login": row[6],
            "loja": row[7] or "",
            "cpf": row[8] or "",
            "email": row[9] or "",
            "telefone": row[10] or "",
            "gerentes_ids":   [g[0] for g in gerentes],
            "gerentes_nomes": ", ".join(g[1] for g in gerentes),
        }


def criar_usuario(nome: str, login: str, senha: str,
                  nivel: str, criado_por: int = None,
                  gerente_ids: list = None,
                  loja: str = "",
                  cpf: str = "",
                  email: str = "",
                  telefone: str = "",
                  executor_nivel: str | None = None) -> tuple[bool, str]:
    if nivel not in HIERARQUIA:
        return False, f"Nível inválido. Use: {', '.join(HIERARQUIA)}"
    if not senha or len(senha) < 8:
        return False, "A senha deve ter no mínimo 8 caracteres."

    exec_nivel = (executor_nivel or "").strip()
    creator_row = None
    if criado_por:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, nivel, loja FROM usuarios WHERE id=?", (criado_por,))
            creator_row = cur.fetchone()
        if not exec_nivel and creator_row:
            exec_nivel = (creator_row[1] or "").strip()

    # ── Regra anti-escalonamento: só Admin Principal cria perfis administrativos ──
    if exec_nivel and nivel in NIVEIS_ADMIN and exec_nivel != "admin":
        return False, "Apenas o Administrador Principal pode criar contas administrativas."

    # ── Regra: se o gerente/admin o criou, vincula ao criador (para Vendedor) ──
    if nivel == "vendedor" and creator_row and creator_row[1] in ("entrega-tecnica", "admin", "admin-operacional"):
        if not gerente_ids or not any(gerente_ids):
            gerente_ids = [creator_row[0]]

    # ── Regra: consultor só pode ser criado por administradores
    if nivel == "consultor" and (criado_por or exec_nivel):
        if not exec_nivel or exec_nivel not in NIVEIS_ADMIN:
            return False, "Apenas administradores podem criar contas de Consultor."

    # ── Regra: se acessório for criado por entrega-tecnica, fica restrito à loja dele
    if nivel == "acessorio" and creator_row and creator_row[1] == "entrega-tecnica":
        loja = creator_row[2] or ""

    # Validações Estritas
    if nivel == "entrega-tecnica" and not str(loja or "").strip():
        return False, "Loja é obrigatória para o perfil Entrega Técnica."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
        if nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."
    else:
        loja = str(loja or "").strip()

    # Se estiver importando vendedor, a associação de gerente é criada depois da aprovação
    # Portanto, não exigimos gerente_ids se for importação pendente (gerente_ids vazio)

    try:
        salt    = secrets.token_hex(16)
        hsh     = _hash_senha(senha, salt)
        agora   = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        primary = int(gerente_ids[0]) if gerente_ids else None
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO usuarios (nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em, criado_por, gerente_id, loja, cpf, email, telefone) "
                "VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?,?)",
                (nome, login.strip(), hsh, salt, "pbkdf2", nivel, agora, criado_por, primary, loja or "", cpf.strip(), email.strip(), telefone.strip()),
            )
            novo_id = cur.lastrowid
            for gid in (gerente_ids or []):
                if gid:
                    cur.execute(
                        "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) VALUES(?,?)",
                        (novo_id, int(gid)),
                    )
        logger.info(f"Usuário criado: {login} [{nivel}]")

        # Sincronização automática para Contatos (Vendedor ou Consultor)
        if nivel in ("vendedor", "consultor"):
            try:
                from services.contacts_db import listar_contatos, inserir_contato, atualizar_contato
                tipo_contato = "Vendedor" if nivel == "vendedor" else "Consultor"
                existentes = listar_contatos(tipo=tipo_contato, termo=nome)
                exatos = [c for c in existentes if c["nome"].upper() == nome.upper()]
                if exatos:
                    c = exatos[0]
                    atualizar_contato(
                        c["id"], nome, tipo_contato,
                        telefone or c["telefone"], email or c["email"],
                        c["preferencia"], c["observacoes"],
                        cpf.strip(), c["endereco"], c["cep"],
                        c["cidade"], c["estado"]
                    )
                else:
                    inserir_contato(
                        nome=nome, tipo=tipo_contato, telefone=telefone, email=email,
                        preferencia="Ambos", observacoes="Sincronizado automaticamente do sistema",
                        cpfcnpj=cpf.strip()
                    )
            except Exception as e:
                logger.warning(f"Falha ao sincronizar contato do vendedor/consultor '{nome}': {e}")

        return True, "Usuário criado com sucesso."
    except sqlite3.IntegrityError:
        return False, f"Login '{login}' já está em uso."
    except Exception:
        logger.exception("Erro ao criar usuário")
        return False, "Erro interno ao criar usuário."


def alterar_senha(id_usuario: int, nova_senha: str) -> tuple[bool, str]:
    try:
        salt = secrets.token_hex(16)
        hsh  = _hash_senha(nova_senha, salt)
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET senha_hash=?, salt=?, senha_padrao=0 WHERE id=?",
                (hsh, salt, id_usuario),
            )
        logger.info(f"Senha alterada para usuário ID {id_usuario}")
        return True, "Senha alterada com sucesso."
    except Exception as e:
        return False, str(e)


def alterar_login(id_usuario: int, novo_login: str) -> tuple[bool, str]:
    try:
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET login=? WHERE id=?",
                (novo_login.strip(), id_usuario),
            )
        logger.info(f"Login alterado para usuário ID {id_usuario}: {novo_login}")
        return True, "Login alterado com sucesso."
    except sqlite3.IntegrityError:
        return False, f"Login '{novo_login}' já está em uso."
    except Exception as e:
        return False, str(e)


def atualizar_usuario(id_usuario: int, nome: str, nivel: str, ativo: bool,
                      gerente_ids: list = None,
                      loja: str = "",
                      cpf: str | None = None,
                      email: str | None = None,
                      telefone: str | None = None,
                      executor_nivel: str | None = None) -> tuple[bool, str]:
    if nivel not in HIERARQUIA:
        return False, f"Nível inválido. Use: {', '.join(HIERARQUIA)}"

    # Validações Estritas
    if nivel == "entrega-tecnica" and not str(loja or "").strip():
        return False, "Loja é obrigatória para o perfil Entrega Técnica."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
        if nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."
    else:
        loja = str(loja or "").strip()

    # Não exigimos gerente_ids se o usuário for vendedor mas estiver sem associação por importação pendente
    
    try:
        old_nome = None
        cpf_atual = ""
        email_atual = ""
        tel_atual = ""
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT nome, cpf, email, telefone, nivel, ativo FROM usuarios WHERE id=?",
                (id_usuario,),
            )
            row = cur.fetchone()
            if not row:
                return False, "Usuário não encontrado."
            old_nome = row[0]
            cpf_atual = row[1] or ""
            email_atual = row[2] or ""
            tel_atual = row[3] or ""
            nivel_atual = (row[4] or "").strip()

            if executor_nivel is not None:
                exec_n = (executor_nivel or "").strip()
                if exec_n != "admin":
                    if nivel_atual in NIVEIS_ADMIN:
                        return False, "Apenas o Administrador Principal pode alterar contas administrativas."
                    if nivel in NIVEIS_ADMIN:
                        return False, "Apenas o Administrador Principal pode promover usuários a níveis administrativos."

            if nivel_atual == "admin" and (nivel != "admin" or not ativo):
                cur.execute(
                    "SELECT COUNT(*) FROM usuarios WHERE nivel='admin' AND ativo=1 AND id!=?",
                    (id_usuario,),
                )
                if cur.fetchone()[0] == 0:
                    return False, "Não é possível rebaixar ou desativar o último Administrador Principal."

        cpf = cpf_atual if cpf is None else str(cpf).strip()
        email = email_atual if email is None else str(email).strip()
        telefone = tel_atual if telefone is None else str(telefone).strip()

        primary = int(gerente_ids[0]) if gerente_ids else None
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET nome=?, nivel=?, ativo=?, gerente_id=?, loja=?, cpf=?, email=?, telefone=? WHERE id=?",
                (nome, nivel, 1 if ativo else 0, primary, loja or "", cpf, email, telefone, id_usuario),
            )
        if gerente_ids is not None:
            sincronizar_gerentes_do_vendedor(id_usuario, gerente_ids)

        # Sincronização automática para Contatos
        if nivel in ("vendedor", "consultor"):
            try:
                from services.contacts_db import listar_contatos, inserir_contato, atualizar_contato
                tipo_contato = "Vendedor" if nivel == "vendedor" else "Consultor"
                busca_nome = old_nome if old_nome else nome
                existentes = listar_contatos(tipo=tipo_contato, termo=busca_nome)
                exatos = [c for c in existentes if c["nome"].upper() == busca_nome.upper()]
                if exatos:
                    c = exatos[0]
                    atualizar_contato(
                        c["id"], nome, tipo_contato,
                        telefone or c["telefone"], email or c["email"],
                        c["preferencia"], c["observacoes"],
                        cpf.strip(), c["endereco"], c["cep"],
                        c["cidade"], c["estado"]
                    )
                else:
                    # check if new name already exists
                    existentes_novos = listar_contatos(tipo=tipo_contato, termo=nome)
                    exatos_novos = [c for c in existentes_novos if c["nome"].upper() == nome.upper()]
                    if exatos_novos:
                        c = exatos_novos[0]
                        atualizar_contato(
                            c["id"], nome, tipo_contato,
                            telefone or c["telefone"], email or c["email"],
                            c["preferencia"], c["observacoes"],
                            cpf.strip(), c["endereco"], c["cep"],
                            c["cidade"], c["estado"]
                        )
                    else:
                        inserir_contato(
                            nome=nome, tipo=tipo_contato, telefone=telefone, email=email,
                            preferencia="Ambos", observacoes="Sincronizado automaticamente do sistema",
                            cpfcnpj=cpf.strip()
                        )
            except Exception as e:
                logger.warning(f"Falha ao sincronizar contato do vendedor/consultor '{nome}' na atualização: {e}")

        return True, "Usuário atualizado."
    except Exception:
        logger.exception("Erro ao atualizar usuário")
        return False, "Erro interno ao atualizar usuário."


def excluir_usuario(id_usuario: int, executor_id: int | None = None,
                    executor_nivel: str | None = None) -> tuple[bool, str]:
    """Não permite excluir o próprio usuário logado, contas protegidas sem privilégio nem o último admin."""
    meu_id = executor_id if executor_id is not None else Sessao.usuario_id()
    if meu_id is not None and int(id_usuario) == int(meu_id):
        return False, "Você não pode excluir seu próprio usuário."
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT nivel FROM usuarios WHERE id=?", (id_usuario,))
            alvo = cur.fetchone()
            if not alvo:
                return False, "Usuário não encontrado."
            alvo_nivel = (alvo[0] or "").strip()
            if executor_nivel is not None and (executor_nivel or "").strip() != "admin":
                if alvo_nivel in NIVEIS_ADMIN:
                    return False, "Apenas o Administrador Principal pode excluir contas administrativas."
            if alvo_nivel == "admin":
                cur.execute(
                    "SELECT COUNT(*) FROM usuarios WHERE nivel='admin' AND ativo=1 AND id!=?",
                    (id_usuario,),
                )
                if cur.fetchone()[0] == 0:
                    return False, "Não é possível remover o último administrador."
            cur.execute("DELETE FROM usuarios WHERE id=?", (id_usuario,))
        return True, "Usuário removido."
    except Exception:
        logger.exception("Erro ao excluir usuário %s", id_usuario)
        return False, "Erro interno ao remover usuário."


def excluir_usuarios_por_nomes(nomes: list[str]) -> tuple[int, list[str]]:
    """Exclui usuários vendedor pelo nome (case-insensitive). Retorna (qtd, nomes_excluídos)."""
    if not nomes:
        return 0, []
    nomes_upper = [n.strip().upper() for n in nomes]
    try:
        with _conn() as conn:
            cur = conn.cursor()
            ph  = ",".join("?" for _ in nomes_upper)
            cur.execute(
                f"SELECT id, nome FROM usuarios WHERE UPPER(nome) IN ({ph}) AND nivel='vendedor'",
                nomes_upper,
            )
            encontrados = cur.fetchall()
            if not encontrados:
                return 0, []
            ids        = [r[0] for r in encontrados]
            nomes_enc  = [r[1] for r in encontrados]
            ph_ids     = ",".join("?" for _ in ids)
            cur.execute(f"DELETE FROM vendedor_gerentes WHERE vendedor_id IN ({ph_ids})", ids)
            cur.execute(f"DELETE FROM usuarios WHERE id IN ({ph_ids})", ids)
        return len(ids), nomes_enc
    except Exception as e:
        return 0, []


# ---------------------------------------------------------------------------
# LOG DE ACESSO
# ---------------------------------------------------------------------------

def _registrar_log_acesso(login: str, acao: str, detalhe: str = ""):
    try:
        with _conn() as conn:
            conn.execute(
                "INSERT INTO log_acesso (timestamp, login, acao, detalhe) VALUES (?,?,?,?)",
                (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), login, acao, detalhe),
            )
    except Exception as e:
        logger.error(f"Erro ao registrar log de acesso: {e}")


def get_log_acesso(limite: int = 200) -> list[dict]:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT timestamp, login, acao, detalhe "
            "FROM log_acesso ORDER BY id DESC LIMIT ?",
            (limite,),
        )
        cols = ["timestamp","login","acao","detalhe"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# GERENTES / VENDEDORES — funções de relacionamento
# ---------------------------------------------------------------------------

def listar_gerentes() -> list[dict]:
    """Retorna todos os usuários de nível entrega-tecnica ou administrativo ativos."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, loja, nivel FROM usuarios "
            "WHERE nivel IN ('entrega-tecnica','admin','admin-operacional') AND ativo=1 "
            "ORDER BY UPPER(TRIM(COALESCE(loja, ''))), nome"
        )
        return [
            {"id": r[0], "nome": r[1], "loja": r[2] or "", "nivel": r[3] or ""}
            for r in cur.fetchall()
        ]


def sincronizar_gerentes_do_vendedor(vendedor_id: int, gerente_ids: list):
    """Substitui completamente a lista de gerentes do vendedor."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM vendedor_gerentes WHERE vendedor_id=?", (vendedor_id,))
        for gid in gerente_ids:
            if gid:
                cur.execute(
                    "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) VALUES(?,?)",
                    (vendedor_id, int(gid)),
                )
        primary = int(gerente_ids[0]) if gerente_ids else None
        cur.execute("UPDATE usuarios SET gerente_id=? WHERE id=?", (primary, vendedor_id))


def get_nomes_vendedores_do_gerente(gerente_nome: str) -> list[str]:
    """Retorna nomes dos vendedores atrelados a este gerente via junction table."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT v.nome FROM usuarios v "
            "JOIN vendedor_gerentes vg ON vg.vendedor_id = v.id "
            "JOIN usuarios g ON g.id = vg.gerente_id "
            "WHERE g.nome=? AND v.ativo=1",
            (gerente_nome,),
        )
        return [r[0] for r in cur.fetchall()]


def get_gerentes_do_vendedor(vendedor_nome: str) -> list[str]:
    """Retorna nomes dos gerentes do vendedor (pode ser mais de um)."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT g.nome FROM usuarios g "
            "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
            "JOIN usuarios v ON v.id = vg.vendedor_id "
            "WHERE v.nome=?",
            (vendedor_nome,),
        )
        return [r[0] for r in cur.fetchall()]


def get_lojas_efetivas_usuario(usuario_id: int | None, nivel: str, loja_coluna: str) -> list[str] | None:
    """Retorna None para '*', ou lista deduplicada em UPPER com lojas próprias + vínculos."""
    lojas_base = parse_lojas_usuario(loja_coluna)
    if lojas_base is None:
        return None
    if nivel != "vendedor" or not usuario_id:
        return sorted(set(lojas_base))
    conjunto = set(lojas_base)
    for loja_g in get_lojas_do_vendedor(int(usuario_id)):
        limpa = str(loja_g or "").strip().upper()
        if limpa and limpa not in ("*", "TODAS"):
            conjunto.add(limpa)
    return sorted(conjunto)


def _usuario_pertence_a_loja(nivel_usuario: str, loja_usuario: str, loja_alvo_up: str) -> bool:
    """Verifica se o usuário tem vínculo com a loja especificada."""
    if not loja_alvo_up:
        return True
    lojas_u = parse_lojas_usuario(loja_usuario)
    if nivel_usuario == "consultor" and lojas_u is None:
        return True
    return bool(lojas_u) and loja_alvo_up in lojas_u


def usuario_pertence_a_loja_id(
    usuario_id: int | None, nivel_usuario: str, loja_usuario: str, loja_alvo_up: str
) -> bool:
    """Verifica vínculo com a loja considerando também gerentes associados ao vendedor."""
    if not loja_alvo_up:
        return True
    lojas_u = get_lojas_efetivas_usuario(usuario_id, nivel_usuario, loja_usuario)
    if nivel_usuario == "consultor" and lojas_u is None:
        return True
    return bool(lojas_u) and loja_alvo_up in lojas_u


def get_vendedores_disponiveis_para(nivel: str, nome: str, loja: str = "") -> list[str]:
    """Retorna nomes de vendedores (contas + temporários das entregas) para o formulário."""
    if nivel == "vendedor":
        return [nome] if nome else []

    loja_up = (loja or "").strip().upper()
    nomes_map: dict[str, str] = {}

    def _add(val: str):
        limpo = str(val or "").strip()
        if limpo:
            chave = limpo.upper()
            if chave not in nomes_map:
                nomes_map[chave] = chave

    with _conn() as conn:
        cur = conn.cursor()
        if nivel in ("admin", "admin-operacional", "consultor"):
            cur.execute(
                "SELECT id, nome, nivel, loja FROM usuarios "
                "WHERE ativo=1 AND nivel IN ('vendedor','consultor','entrega-tecnica') ORDER BY nome"
            )
            for r_id, r_nome, r_nivel, r_loja in cur.fetchall():
                if not loja_up or usuario_pertence_a_loja_id(r_id, r_nivel, r_loja or "", loja_up):
                    _add(r_nome)
        elif nivel == "entrega-tecnica":
            _add(nome)
            cur.execute(
                "SELECT v.nome FROM usuarios v "
                "JOIN vendedor_gerentes vg ON vg.vendedor_id = v.id "
                "JOIN usuarios g ON g.id = vg.gerente_id "
                "WHERE g.nome=? AND v.ativo=1 ORDER BY v.nome",
                (nome,),
            )
            for (r_nome,) in cur.fetchall():
                _add(r_nome)
            if loja_up:
                cur.execute(
                    "SELECT nome FROM usuarios "
                    "WHERE ativo=1 AND nivel='vendedor' AND UPPER(TRIM(loja))=UPPER(?) ORDER BY nome",
                    (loja_up,),
                )
                for (r_nome,) in cur.fetchall():
                    _add(r_nome)
                cur.execute(
                    "SELECT DISTINCT v.nome FROM usuarios v "
                    "JOIN vendedor_gerentes vg ON vg.vendedor_id = v.id "
                    "JOIN usuarios g ON g.id = vg.gerente_id "
                    "WHERE v.ativo=1 AND v.nivel='vendedor' AND g.ativo=1 AND UPPER(TRIM(g.loja))=UPPER(?) "
                    "ORDER BY v.nome",
                    (loja_up,),
                )
                for (r_nome,) in cur.fetchall():
                    _add(r_nome)
            cur.execute(
                "SELECT nome, loja FROM usuarios WHERE nivel='consultor' AND ativo=1 ORDER BY nome"
            )
            for r_nome, r_loja in cur.fetchall():
                if not loja_up or _usuario_pertence_a_loja("consultor", r_loja or "", loja_up):
                    _add(r_nome)

        # Soma vendedores temporários já digitados nas entregas da loja (ou todas, se sem loja)
        try:
            if loja_up:
                cur.execute(
                    "SELECT DISTINCT UPPER(TRIM(vendedor)) FROM entregas "
                    "WHERE UPPER(TRIM(loja))=UPPER(?) AND vendedor IS NOT NULL AND TRIM(vendedor) != ''",
                    (loja_up,),
                )
            elif nivel in ("admin", "admin-operacional", "consultor"):
                cur.execute(
                    "SELECT DISTINCT UPPER(TRIM(vendedor)) FROM entregas "
                    "WHERE vendedor IS NOT NULL AND TRIM(vendedor) != ''"
                )
            else:
                cur.execute("SELECT 1 WHERE 0")
            for (v_nome,) in cur.fetchall():
                _add(v_nome)
        except sqlite3.OperationalError:
            pass

    return sorted(nomes_map.values())


def listar_contas_vendedores(loja_filtro: str | None = None) -> list[dict]:
    """Lista contas ativas elegíveis como destino de migração de vendedores temporários."""
    loja_up = (loja_filtro or "").strip().upper()
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, loja FROM usuarios "
            "WHERE ativo=1 AND nivel IN ('vendedor', 'entrega-tecnica', 'consultor') "
            "ORDER BY CASE nivel WHEN 'vendedor' THEN 0 WHEN 'entrega-tecnica' THEN 1 ELSE 2 END, nome"
        )
        contas = []
        for uid, u_nome, u_login, u_nivel, u_loja in cur.fetchall():
            if loja_up and not usuario_pertence_a_loja_id(uid, u_nivel, u_loja or "", loja_up):
                continue
            contas.append({
                "id": uid,
                "nome": u_nome,
                "login": u_login,
                "nivel": u_nivel,
                "loja": u_loja or "",
            })
        return contas


def get_loja_do_usuario(login: str) -> str:
    """Retorna a loja do usuário pelo login."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT loja FROM usuarios WHERE login=?", (login,))
        row = cur.fetchone()
        return (row[0] or "") if row else ""


def get_lojas_do_vendedor(vendedor_id: int) -> list[str]:
    """Retorna a lista de lojas comandadas pelos gerentes associados a este vendedor."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT g.loja FROM usuarios g "
            "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
            "WHERE vg.vendedor_id=? AND g.ativo=1 AND g.loja IS NOT NULL AND TRIM(g.loja) != ''",
            (vendedor_id,),
        )
        return [r[0] for r in cur.fetchall()]


def get_todas_lojas_gerentes() -> list[str]:
    """Retorna todas as lojas ativas comandadas por gerentes ou admins."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT loja FROM usuarios "
            "WHERE nivel IN ('entrega-tecnica','admin','admin-operacional') AND ativo=1 AND loja IS NOT NULL AND TRIM(loja) != ''"
        )
        return [r[0] for r in cur.fetchall()]


# ---------------------------------------------------------------------------
# AUTO-CADASTRO E SOLICITAÇÕES
# ---------------------------------------------------------------------------

def criar_solicitacao_cadastro(nome: str, login: str, senha: str, nivel: str, loja: str | list | tuple | set, cpf: str, email: str, telefone: str) -> tuple[bool, str]:
    """Cria uma solicitação de cadastro pendente no banco, com hash da senha."""
    import secrets
    nome = nome.strip()
    login = login.strip()
    nivel = nivel.strip()
    
    if not nome or not login or not senha:
        return False, "Nome, usuário e senha são obrigatórios."
    if len(senha) < 8:
        return False, "A senha deve ter no mínimo 8 caracteres."
        
    if nivel not in ("vendedor", "acessorio", "consultor", "entrega-tecnica"):
        return False, "Perfil inválido selecionado."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
    else:
        loja = str(loja or "").strip()

    if not loja:
        return False, "Selecione ao menos uma loja."

    # Verifica se já existe um usuário ativo/inativo com o mesmo login
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM usuarios WHERE UPPER(login) = ?", (login.upper(),))
        if cur.fetchone():
            return False, "Este nome de usuário já está em uso por outra conta."

        # Verifica se já existe uma solicitação pendente com o mesmo login
        cur.execute("SELECT id FROM solicitacoes_cadastro WHERE UPPER(login) = ? AND status = 'pendente'", (login.upper(),))
        if cur.fetchone():
            return False, "Já existe uma solicitação de cadastro pendente para este usuário."

        # Se for vendedor, valida o CPF
        if cpf:
            cur.execute("SELECT nome FROM usuarios WHERE cpf = ?", (cpf,))
            u = cur.fetchone()
            if u:
                return False, f"Este CPF já pertence ao usuário '{u[0]}'."
                
            cur.execute("SELECT nome FROM solicitacoes_cadastro WHERE cpf = ? AND status = 'pendente'", (cpf,))
            s = cur.fetchone()
            if s:
                return False, f"Este CPF já possui uma solicitação de cadastro pendente enviada por '{s[0]}'."

        # Cria hash seguro da senha
        salt = secrets.token_hex(16)
        hsh = _hash_senha(senha, salt)
        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        try:
            cur.execute(
                "INSERT INTO solicitacoes_cadastro "
                "(nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status, criado_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pendente', ?)",
                (nome, login, hsh, salt, nivel, loja, cpf, email, telefone, agora)
            )
            conn.commit()
            return True, "Solicitação de cadastro enviada com sucesso! Aguarde aprovação."
        except sqlite3.IntegrityError:
            return False, "Erro de integridade no banco de dados. Nome de usuário já cadastrado."
        except Exception as e:
            logger.error(f"Erro ao salvar solicitação de cadastro: {e}")
            return False, f"Erro interno ao salvar solicitação: {e}"


def listar_solicitacoes_cadastro(
    nivel_usuario_atual: str, status: str = "pendente", loja_usuario: str = None
) -> list[dict]:
    """Lista as solicitações de cadastro, filtrando por perfil e loja do aprovador."""
    with _conn() as conn:
        cur = conn.cursor()
        if nivel_usuario_atual in NIVEIS_ADMIN:
            cur.execute(
                "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                "FROM solicitacoes_cadastro WHERE status = ? ORDER BY id DESC",
                (status,)
            )
        elif nivel_usuario_atual == "entrega-tecnica":
            if loja_usuario:
                cur.execute(
                    "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                    "FROM solicitacoes_cadastro "
                    "WHERE status = ? AND nivel IN ('vendedor', 'acessorio') AND UPPER(loja) = UPPER(?) "
                    "ORDER BY id DESC",
                    (status, loja_usuario)
                )
            else:
                cur.execute(
                    "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                    "FROM solicitacoes_cadastro "
                    "WHERE status = ? AND nivel IN ('vendedor', 'acessorio') ORDER BY id DESC",
                    (status,)
                )
        else:
            return []

        cols = ["id", "nome", "login", "nivel", "loja", "cpf", "email", "telefone", "status", "criado_em"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def processar_solicitacao_cadastro(solic_id: int, status_acao: str, processado_por: str, dados_editados: dict = None) -> tuple[bool, str]:
    """Aprova ou recusa uma solicitação de cadastro. Se aprovado, insere o usuário na tabela 'usuarios'."""
    if status_acao not in ("aprovado", "recusado"):
        return False, "Ação inválida."

    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status "
            "FROM solicitacoes_cadastro WHERE id = ?",
            (solic_id,)
        )
        row = cur.fetchone()
        if not row:
            return False, "Solicitação de cadastro não encontrada."

        nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status_atual = row
        if status_atual != "pendente":
            return False, f"Esta solicitação já foi processada anteriormente (Status: {status_atual})."

        # Mesclar dados se houver edições do aprovador
        if dados_editados:
            nome = str(dados_editados.get("nome", nome) or "").strip()
            nivel = str(dados_editados.get("nivel", nivel) or "").strip()
            loja_edit = dados_editados.get("loja", loja)
            if isinstance(loja_edit, (list, tuple, set)):
                loja = loja_edit
            else:
                loja = str(loja_edit or "").strip()
            cpf = str(dados_editados.get("cpf", cpf) or "").strip()
            email = str(dados_editados.get("email", email) or "").strip()
            telefone = str(dados_editados.get("telefone", telefone) or "").strip()

        # Encontra o nível e loja de quem está processando
        cur.execute("SELECT id, nivel, loja FROM usuarios WHERE nome = ? OR login = ?", (processado_por, processado_por))
        proc_row = cur.fetchone()
        if not proc_row:
            return False, "Usuário processador não encontrado."
        proc_id, proc_nivel, proc_loja = proc_row

        # Bloqueia tentativa de aprovar/alterar solicitação para perfis administrativos ou inválidos
        if nivel not in ("vendedor", "acessorio", "entrega-tecnica", "consultor"):
            return False, "Perfil inválido para aprovação de auto-cadastro."

        # Apenas administradores podem processar solicitações de entrega-tecnica e consultor
        if nivel in ("entrega-tecnica", "consultor") and proc_nivel not in NIVEIS_ADMIN:
            return False, "Apenas administradores podem aprovar/recusar contas de Entrega Técnica ou Consultor."
        if nivel in ("vendedor", "acessorio") and proc_nivel not in ("admin", "admin-operacional", "entrega-tecnica"):
            return False, "Sem permissão para aprovar/recusar contas."

        if nivel in ("consultor", "acessorio"):
            loja = formatar_lojas_usuario(loja)
        else:
            loja = str(loja or "").strip()

        if proc_nivel == "entrega-tecnica" and proc_loja and loja and proc_loja.strip().upper() != loja.strip().upper():
            return False, "Entrega Técnica só pode aprovar cadastros da própria loja."

        if status_acao == "aprovado" and nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        try:
            if status_acao == "aprovado":
                # Verifica duplicidade de login e CPF logo antes de aprovar
                cur.execute("SELECT id FROM usuarios WHERE UPPER(login) = ?", (login.upper(),))
                if cur.fetchone():
                    return False, f"Não é possível aprovar: O login '{login}' já foi ocupado."
                if cpf:
                    cur.execute("SELECT nome FROM usuarios WHERE cpf = ?", (cpf,))
                    dup = cur.fetchone()
                    if dup:
                        return False, f"Não é possível aprovar: O CPF '{cpf}' já pertence ao usuário '{dup[0]}'."

                # Insere o usuário aprovado na tabela de usuarios
                cur.execute(
                    "INSERT INTO usuarios "
                    "(nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em, criado_por, loja, cpf, email, telefone, senha_padrao) "
                    "VALUES (?, ?, ?, ?, 'pbkdf2', ?, 1, ?, ?, ?, ?, ?, ?, 0)",
                    (nome, login, senha_hash, salt, nivel, agora, processado_por, loja, cpf, email, telefone)
                )
                novo_user_id = cur.lastrowid
                
                # Se for vendedor, associa ao entregador/gerente que o aprovou
                if nivel == "vendedor" and proc_nivel in ("entrega-tecnica", "admin", "admin-operacional"):
                    cur.execute(
                        "INSERT INTO vendedor_gerentes (vendedor_id, gerente_id) VALUES (?, ?)",
                        (novo_user_id, proc_id)
                    )

            # Atualiza status da solicitação
            cur.execute(
                "UPDATE solicitacoes_cadastro "
                "SET status = ?, processado_por = ?, processado_em = ? "
                "WHERE id = ?",
                (status_acao, processado_por, agora, solic_id)
            )
            conn.commit()
            
            msg = "Cadastro aprovado com sucesso! Usuário já pode logar." if status_acao == "aprovado" else "Solicitação recusada com sucesso."
            return True, msg

        except Exception as e:
            logger.error(f"Erro ao processar solicitação de cadastro {solic_id}: {e}", exc_info=True)
            return False, "Erro interno de banco ao processar solicitação."


def contar_solicitacoes_cadastro_pendentes() -> int:
    """Retorna o número de solicitações de cadastro pendentes (usado na UI desktop e badges)."""
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM solicitacoes_cadastro WHERE status = 'pendente'")
            return cur.fetchone()[0]
    except Exception:
        return 0


def verificar_cpf_existente(cpf: str, excluir_usuario_id: int | None = None) -> str | None:
    """Retorna o nome do usuário que já possui o CPF informado, ou None."""
    if not cpf:
        return None
    with _conn() as conn:
        cur = conn.cursor()
        if excluir_usuario_id is not None:
            cur.execute("SELECT nome FROM usuarios WHERE cpf=? AND id != ?", (cpf, excluir_usuario_id))
        else:
            cur.execute("SELECT nome FROM usuarios WHERE cpf=?", (cpf,))
        row = cur.fetchone()
        return row[0] if row else None


def verificar_nome_existente(nome: str) -> bool:
    """Retorna True se já existir usuário cadastrado com o mesmo nome (case-insensitive)."""
    if not nome or not nome.strip():
        return False
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM usuarios WHERE UPPER(nome) = ?", (nome.strip().upper(),))
        return cur.fetchone()[0] > 0


def buscar_gerentes_por_loja(loja: str) -> list[int]:
    """Retorna IDs dos gerentes (entrega-tecnica) ativos de uma loja."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM usuarios WHERE nivel='entrega-tecnica' AND loja=? AND ativo=1",
            (loja,),
        )
        return [row[0] for row in cur.fetchall()]


def buscar_contato_usuario_por_nome(nome: str) -> tuple[str, str]:
    """Retorna (telefone, email) do usuário pelo nome, ou ('', '')."""
    if not nome or not nome.strip():
        return "", ""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT telefone, email FROM usuarios WHERE UPPER(nome) = ?",
            (nome.strip().upper(),),
        )
        row = cur.fetchone()
        if row:
            return (row[0] or ""), (row[1] or "")
        return "", ""


def listar_nomes_vendedores_usuarios() -> set[str]:
    """Retorna um set com nomes em UPPER de todos os usuários com nível 'vendedor'."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT UPPER(nome) FROM usuarios WHERE nivel='vendedor'")
        return {row[0] for row in cur.fetchall() if row[0]}


def buscar_usuarios_para_autocomplete(termo: str) -> list[dict]:
    """Busca usuários ativos por nome, login ou e-mail para autocomplete de contatos."""
    like = f"%{termo}%"
    mapa_tipos = {
        "admin": "Administrador",
        "admin-operacional": "Admin Operacional",
        "vendedor": "Vendedor",
        "entrega-tecnica": "Entrega Técnica",
        "consultor": "Consultor",
    }
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, nivel, telefone, email FROM usuarios "
            "WHERE (nome LIKE ? OR login LIKE ? OR email LIKE ?) AND ativo = 1",
            (like, like, like),
        )
        resultados = []
        for u_id, u_nome, u_nivel, u_tel, u_email in cur.fetchall():
            resultados.append({
                "id": f"usr_{u_id}",
                "nome": u_nome,
                "tipo": mapa_tipos.get(u_nivel, "Outro"),
                "telefone": u_tel or "",
                "email": u_email or "",
                "preferencia": "Ambos",
                "observacoes": f"Usuário registrado com nível {u_nivel}",
                "cpfcnpj": "",
                "endereco": "",
                "cep": "",
                "cidade": "",
                "estado": "",
            })
        return resultados


def buscar_vendedores_externos(termo: str) -> list[dict]:
    """Busca vendedores por nome, CPF ou login."""
    like = f"%{termo}%"
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, loja, cpf FROM usuarios "
            "WHERE nivel='vendedor' AND (nome LIKE ? OR cpf LIKE ? OR login LIKE ?)",
            (like, like, like),
        )
        return [
            {
                "id": r[0],
                "nome": r[1],
                "login": r[2],
                "loja": r[3] or "Não informada",
                "cpf": r[4] or "",
            }
            for r in cur.fetchall()
        ]


def vincular_vendedor_ao_gerente(
    usuario_id: int, gerente_id: int, cpf: str = "", loja_gerente: str = ""
) -> tuple[bool, str]:
    """Vincula um vendedor existente a um gerente (e opcionalmente atualiza CPF e loja)."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, loja, cpf FROM usuarios WHERE id=?",
            (usuario_id,),
        )
        vendedor = cur.fetchone()
        if not vendedor:
            return False, "Vendedor não encontrado no sistema."

        vendedor_id, nome, loja_vendedor, cpf_atual = vendedor

        if not cpf_atual and cpf:
            if len(cpf) < 11:
                return False, "CPF inválido."
            cur.execute(
                "SELECT nome FROM usuarios WHERE cpf=? AND id != ?",
                (cpf, vendedor_id),
            )
            dup = cur.fetchone()
            if dup:
                return False, f"Este CPF já pertence a '{dup[0]}'."
            cur.execute("UPDATE usuarios SET cpf=? WHERE id=?", (cpf, vendedor_id))

        cur.execute(
            "SELECT 1 FROM vendedor_gerentes WHERE vendedor_id=? AND gerente_id=?",
            (vendedor_id, gerente_id),
        )
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO vendedor_gerentes (vendedor_id, gerente_id) VALUES (?, ?)",
                (vendedor_id, gerente_id),
            )

        if not loja_vendedor and loja_gerente:
            cur.execute(
                "UPDATE usuarios SET loja=? WHERE id=?",
                (loja_gerente, vendedor_id),
            )

        return True, f"Vendedor '{nome}' vinculado com sucesso."


def buscar_usuario_para_zero_trust(usuario_id: int) -> dict | None:
    """Retorna dados completos de segurança do usuário para re-validação Zero Trust."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, loja, senha_padrao, senha_hash, telefone "
            "FROM usuarios WHERE id=?",
            (usuario_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "nome": row[1],
            "login": row[2],
            "nivel": row[3],
            "ativo": bool(row[4]),
            "loja": row[5] or "",
            "senha_padrao": row[6] if row[6] is not None else 1,
            "senha_hash": row[7] or "",
            "telefone": row[8] or "",
        }



