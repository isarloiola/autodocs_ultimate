"""
services/repositories/migrations.py — Inicialização idempotente de schemas e controle em `schema_migrations`.
"""
import json
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

from services.repositories._ctx import config_conn, db_conn, logger, pasta_arquivos
from services.repositories.config_repo import get_config, set_config

BASELINE_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("001_core_entregas_e_indices", "Tabela principal entregas, log_alteracoes e índices de consulta"),
    ("002_chat_e_solicitacoes", "Tabelas agendamentos_chat, solicitacoes_vinculo, solicitacoes_cadastro e chat_sessions"),
    ("003_entrega_digital_e_assinaturas", "Tabelas entregas_digitais, assinaturas_documentos e assinaturas_usuarios"),
    ("004_exclusoes_loja_config", "Sincronização inicial de exclusões de loja e config.db"),
    (
        "005_indices_compostos_e_jobs",
        "Índices compostos de performance (entregas, entrega digital, log_acesso) e tabela background_jobs",
    ),
    (
        "006_contatos_escopo_loja",
        "Coluna loja e índice de escopo multi-loja na tabela contatos",
    ),
)


def _garantir_tabela_migrations(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version     TEXT PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at  TEXT NOT NULL
        )
        """
    )


def _registrar_migration(conn: sqlite3.Connection, version: str, description: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
        (version, description, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )


def listar_migrations_aplicadas() -> list[dict]:
    """Retorna as versões registradas em `schema_migrations` em ordem crescente."""
    with db_conn() as conn:
        _garantir_tabela_migrations(conn)
        cur = conn.cursor()
        cur.execute("SELECT version, description, applied_at FROM schema_migrations ORDER BY version")
        return [
            {"version": r[0], "description": r[1], "applied_at": r[2]}
            for r in cur.fetchall()
        ]


def setup_inicial():
    """Cria pastas, banco principal, banco de configurações, contatos, auth e registra schema_migrations."""
    pasta_arq = pasta_arquivos()
    if not os.path.exists(pasta_arq) or not os.listdir(pasta_arq):
        os.makedirs(pasta_arq, exist_ok=True)
        if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
            meipass_pasta = os.path.join(sys._MEIPASS, "grupo de arquivos")
            if os.path.exists(meipass_pasta):
                try:
                    shutil.copytree(meipass_pasta, pasta_arq, dirs_exist_ok=True)
                    logger.info("Templates 'grupo de arquivos' extraídos com sucesso do executável.")
                except Exception as e:
                    logger.error(f"Erro ao extrair templates do executável: {e}")
        if not os.listdir(pasta_arq):
            for modelo in ["Compass", "Renegade", "Commander", "Wrangler"]:
                os.makedirs(os.path.join(pasta_arq, modelo), exist_ok=True)

    _setup_db_entregas()
    _setup_db_config()

    try:
        from services.contacts_db import setup_contacts_db
        setup_contacts_db()
    except Exception as e:
        logger.error(f"Erro ao inicializar contacts_db: {e}")

    try:
        from services.auth import setup_auth_db
        setup_auth_db()
    except Exception as e:
        logger.error(f"Erro ao inicializar auth_db: {e}")

    _setup_agendamentos_chat()
    _setup_solicitacoes_vinculo()
    _setup_solicitacoes_cadastro()
    _setup_chat_sessions()
    _setup_entrega_digital()
    _setup_background_jobs()
    _setup_indices_compostos()
    _migrar_exclusoes_loja()

    with db_conn() as conn:
        _garantir_tabela_migrations(conn)
        for ver, desc in BASELINE_MIGRATIONS:
            _registrar_migration(conn, ver, desc)


def _setup_db_entregas():
    with db_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS entregas (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                hora          TEXT,
                data_entrega  TEXT,
                veiculo       TEXT,
                cor           TEXT,
                chassi        TEXT,
                tipo_proposta TEXT,
                proposta      TEXT,
                vendedor      TEXT,
                vu            TEXT,
                emplacamento  INTEGER,
                acessorios    TEXT,
                nome          TEXT,
                cpfcnpj       TEXT,
                telefone      TEXT,
                email         TEXT,
                endereco      TEXT,
                cep           TEXT,
                cidade        TEXT,
                estado        TEXT,
                observacoes   TEXT,
                forms_enviado INTEGER DEFAULT 0,
                status        TEXT DEFAULT 'agendado'
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS log_alteracoes (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp  TEXT NOT NULL,
                usuario    TEXT,
                acao       TEXT NOT NULL,
                entrega_id INTEGER,
                detalhe    TEXT
            )
        """)

        for col_def in [
            "fordpass INTEGER DEFAULT 0",
            "revisao  INTEGER DEFAULT 0",
            "pendencias TEXT DEFAULT ''",
            "sales INTEGER DEFAULT 0",
            "pend_financeiro INTEGER DEFAULT 0",
            "pend_oficina INTEGER DEFAULT 0",
            "loja TEXT DEFAULT ''",
            "gerente TEXT DEFAULT ''",
            "acessorios_ok INTEGER DEFAULT 0",
        ]:
            try:
                cursor.execute(f"ALTER TABLE entregas ADD COLUMN {col_def}")
            except sqlite3.OperationalError:
                pass

        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_entregas_vendedor ON entregas(vendedor)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_vendedor_upper ON entregas(UPPER(vendedor))",
            "CREATE INDEX IF NOT EXISTS idx_entregas_chassi ON entregas(chassi)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_data ON entregas(data_entrega)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_status ON entregas(status)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_status_data ON entregas(status, data_entrega)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_loja ON entregas(loja)",
            "CREATE INDEX IF NOT EXISTS idx_entregas_loja_upper ON entregas(UPPER(loja))",
            "CREATE INDEX IF NOT EXISTS idx_log_alteracoes_ts ON log_alteracoes(timestamp)",
        ):
            try:
                cursor.execute(idx_sql)
            except Exception:
                pass


def _migrar_exclusoes_loja():
    """Sincroniza listas de exclusão opcionais definidas via variáveis de ambiente."""
    _nd = lambda s: re.sub(r"\D", "", s or "")

    env_cnpjs = [_nd(c) for c in (os.getenv("AUTODOCS_EXCLUIR_CNPJS", "") or "").split(",") if _nd(c)]
    if env_cnpjs:
        atual_cnpjs = get_config("cnpjs_loja", "")
        norm_atuais = {_nd(c) for c in atual_cnpjs.split(",") if c.strip()}
        por_adicionar = [c for c in env_cnpjs if c not in norm_atuais]
        if por_adicionar:
            base = atual_cnpjs.rstrip(",") + "," if atual_cnpjs.strip() else ""
            set_config("cnpjs_loja", base + ",".join(por_adicionar))

    env_doms = [d.strip().lower() for d in (os.getenv("AUTODOCS_EXCLUIR_DOMINIOS", "") or "").split(",") if d.strip()]
    if env_doms:
        atual_doms = get_config("dominios_email_loja", "")
        doms_atuais = {d.strip().lower() for d in atual_doms.split(",") if d.strip()}
        doms_add = [d for d in env_doms if d not in doms_atuais]
        if doms_add:
            base = atual_doms.rstrip(",") + "," if atual_doms.strip() else ""
            set_config("dominios_email_loja", base + ",".join(doms_add))

    env_nomes = [n.strip().upper() for n in (os.getenv("AUTODOCS_EXCLUIR_NOMES", "") or "").split(",") if n.strip()]
    if env_nomes:
        atual_nomes = get_config("nomes_loja", "")
        nomes_atuais = {n.strip().upper() for n in atual_nomes.split(",") if n.strip()}
        nomes_add = [n for n in env_nomes if n not in nomes_atuais]
        if nomes_add:
            base = atual_nomes.rstrip(",") + "," if atual_nomes.strip() else ""
            set_config("nomes_loja", base + ",".join(nomes_add))


def _setup_db_config():
    with config_conn() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS configuracoes (
                chave TEXT PRIMARY KEY,
                valor TEXT
            )
        """)

    cfg_atual = get_config("lojas_config", "")
    if not cfg_atual or cfg_atual == "{}":
        cfg = {
            "LOJA MATRIZ": {
                "cnpj": "",
                "dominio": "exemplo.com.br",
                "app_name": "App Cliente",
                "forms_url": "",
                "forms_mapping": "",
                "smtp_host": "",
                "smtp_port": "",
                "smtp_user": "",
                "smtp_pass": "",
                "smtp_from": "",
                "smtp_nome": "AutoDocs",
            },
        }
        set_config("lojas_config", json.dumps(cfg, ensure_ascii=False))

    try:
        pasta_arq = pasta_arquivos()
        cfg_final = json.loads(get_config("lojas_config", "{}") or "{}")
        for loja_nome, dados_loja in cfg_final.items():
            pasta_loja = os.path.join(pasta_arq, loja_nome)
            if os.path.isdir(pasta_loja):
                cfg_file = os.path.join(pasta_loja, "config.json")
                if not os.path.exists(cfg_file):
                    with open(cfg_file, "w", encoding="utf-8") as f:
                        json.dump(dados_loja, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"Erro ao sincronizar config.json das lojas: {e}")


def _setup_agendamentos_chat():
    with db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS agendamentos_chat (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                criado_em       TEXT NOT NULL,
                criado_por      TEXT NOT NULL,
                nome_vendedor   TEXT DEFAULT '',
                nome_cliente    TEXT NOT NULL,
                cpfcnpj         TEXT DEFAULT '',
                veiculo         TEXT NOT NULL,
                veiculo_bruto   TEXT DEFAULT '',
                proposta        TEXT DEFAULT '',
                data_desejada   TEXT NOT NULL,
                hora_desejada   TEXT NOT NULL,
                observacao      TEXT DEFAULT '',
                telefone        TEXT DEFAULT '',
                email           TEXT DEFAULT '',
                status          TEXT NOT NULL DEFAULT 'pendente',
                data_confirmada TEXT,
                hora_confirmada TEXT,
                confirmado_por  TEXT,
                confirmado_em   TEXT,
                motivo_recusa   TEXT,
                entrega_id      INTEGER
            )
        """)
        for col_def in [
            "nome_vendedor TEXT DEFAULT ''",
            "cpfcnpj TEXT DEFAULT ''",
            "proposta TEXT DEFAULT ''",
            "telefone TEXT DEFAULT ''",
            "email TEXT DEFAULT ''",
            "chassi TEXT DEFAULT ''",
            "cor TEXT DEFAULT ''",
            "endereco TEXT DEFAULT ''",
            "cep TEXT DEFAULT ''",
            "cidade TEXT DEFAULT ''",
            "estado TEXT DEFAULT ''",
            "emplacamento INTEGER DEFAULT 0",
            "acessorios TEXT DEFAULT ''",
            "entrega_id INTEGER",
            "motivo_alteracao TEXT DEFAULT ''",
            "loja TEXT DEFAULT ''",
            "tipo_proposta TEXT DEFAULT ''",
            "veiculo_bruto TEXT DEFAULT ''",
        ]:
            try:
                conn.execute(f"ALTER TABLE agendamentos_chat ADD COLUMN {col_def}")
            except sqlite3.OperationalError:
                pass

        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_agendamentos_status ON agendamentos_chat(status)",
            "CREATE INDEX IF NOT EXISTS idx_agendamentos_criador ON agendamentos_chat(criado_por)",
            "CREATE INDEX IF NOT EXISTS idx_agendamentos_loja ON agendamentos_chat(loja)",
        ):
            try:
                conn.execute(idx_sql)
            except Exception:
                pass


def _setup_solicitacoes_vinculo():
    with db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS solicitacoes_vinculo (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                vendedor_id     INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                gerente_id      INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                loja            TEXT NOT NULL,
                status          TEXT NOT NULL DEFAULT 'pendente',
                criado_em       TEXT NOT NULL,
                respondido_por  TEXT,
                respondido_em   TEXT
            )
        """)
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_solicitacoes_vinculo_status ON solicitacoes_vinculo(status)")
        except Exception:
            pass


def _setup_solicitacoes_cadastro():
    with db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS solicitacoes_cadastro (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                nome            TEXT NOT NULL,
                login           TEXT NOT NULL UNIQUE,
                senha_hash      TEXT NOT NULL,
                salt            TEXT NOT NULL,
                nivel           TEXT NOT NULL,
                loja            TEXT DEFAULT '',
                cpf             TEXT DEFAULT '',
                email           TEXT DEFAULT '',
                telefone        TEXT DEFAULT '',
                status          TEXT NOT NULL DEFAULT 'pendente',
                criado_em       TEXT NOT NULL,
                processado_por  TEXT,
                processado_em   TEXT
            )
        """)
        try:
            conn.execute("CREATE INDEX IF NOT EXISTS idx_solicitacoes_cadastro_status ON solicitacoes_cadastro(status)")
        except Exception:
            pass


def _setup_chat_sessions():
    """Cria tabela de sessões do chatbot persistida em banco (stateless multi-worker)."""
    with db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                usuario_id INTEGER NOT NULL,
                sessao_id  INTEGER NOT NULL,
                state_json TEXT    NOT NULL,
                updated_at TEXT    NOT NULL,
                PRIMARY KEY (usuario_id, sessao_id)
            )
        """)


def _setup_entrega_digital():
    """Cria tabelas e índices para a trilha paralela de Entrega Digital e Assinaturas."""
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS entregas_digitais (
                id                       INTEGER PRIMARY KEY AUTOINCREMENT,
                entrega_id               INTEGER NOT NULL UNIQUE,
                loja                     TEXT DEFAULT '',
                status                   TEXT DEFAULT 'rascunho',
                km_entrega               TEXT DEFAULT '0',
                emplacamento_opcao       TEXT DEFAULT '',
                app_status               TEXT DEFAULT '',
                rodas_tipo               TEXT DEFAULT '',
                autoriza_imagem          INTEGER DEFAULT 0,
                ressalvas                TEXT DEFAULT '',
                checklist_status         TEXT DEFAULT 'pendente',
                checklist_json           TEXT DEFAULT '{}',
                checklist_preenchido_em  TEXT DEFAULT '',
                checklist_preenchido_por TEXT DEFAULT '',
                pesquisa_status          TEXT DEFAULT 'pendente',
                pesquisa_json            TEXT DEFAULT '{}',
                pesquisa_preenchida_em   TEXT DEFAULT '',
                pesquisa_preenchida_por  TEXT DEFAULT '',
                versao_atual             INTEGER DEFAULT 0,
                criado_em                TEXT NOT NULL,
                atualizado_em            TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS assinaturas_documentos (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                entrega_id            INTEGER NOT NULL,
                entrega_digital_id    INTEGER,
                versao                INTEGER NOT NULL DEFAULT 1,
                tipo                  TEXT NOT NULL,
                loja                  TEXT DEFAULT '',
                protocolo             TEXT NOT NULL UNIQUE,
                status                TEXT DEFAULT 'ativo',
                templates_extras_json TEXT DEFAULT '[]',
                cliente_nome          TEXT DEFAULT '',
                cliente_cpfcnpj       TEXT DEFAULT '',
                entregador_usuario    TEXT DEFAULT '',
                assinado_em           TEXT NOT NULL,
                ip_assinante          TEXT DEFAULT '',
                user_agent            TEXT DEFAULT '',
                hash_sha256           TEXT NOT NULL,
                caminho_pdf           TEXT NOT NULL,
                dados_snapshot_json   TEXT DEFAULT '{}',
                criado_em             TEXT NOT NULL
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS assinaturas_usuarios (
                usuario_id    INTEGER PRIMARY KEY,
                assinatura_b64 TEXT NOT NULL,
                atualizado_em TEXT NOT NULL
            )
        """)
        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_entregas_digitais_eid ON entregas_digitais(entrega_id)",
            "CREATE INDEX IF NOT EXISTS idx_assinaturas_docs_eid ON assinaturas_documentos(entrega_id)",
            "CREATE INDEX IF NOT EXISTS idx_assinaturas_docs_proto ON assinaturas_documentos(protocolo)",
            "CREATE INDEX IF NOT EXISTS idx_assinaturas_docs_loja ON assinaturas_documentos(loja)",
        ):
            cur.execute(idx_sql)
        try:
            cur.execute("ALTER TABLE entregas_digitais ADD COLUMN regra_revisao_texto TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass


def _setup_background_jobs():
    """Cria tabela de controle de tarefas assíncronas leves (compartilhada entre workers)."""
    with db_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS background_jobs (
                job_id         TEXT PRIMARY KEY,
                tipo           TEXT NOT NULL,
                status         TEXT NOT NULL DEFAULT 'pendente',
                tentativas     INTEGER NOT NULL DEFAULT 0,
                max_tentativas INTEGER NOT NULL DEFAULT 3,
                criado_por     TEXT DEFAULT '',
                usuario_id     INTEGER,
                loja           TEXT DEFAULT '',
                entrega_id     INTEGER,
                resumo         TEXT DEFAULT '',
                resultado_json TEXT DEFAULT '{}',
                erro           TEXT DEFAULT '',
                criado_em      TEXT NOT NULL,
                atualizado_em  TEXT NOT NULL
            )
        """)


def _setup_indices_compostos():
    """Aplica índices compostos de performance da migration 005 de forma idempotente."""
    indices = (
        "CREATE INDEX IF NOT EXISTS idx_entregas_loja_status_data ON entregas(UPPER(loja), status, data_entrega)",
        "CREATE INDEX IF NOT EXISTS idx_entregas_vendedor_status ON entregas(UPPER(vendedor), status)",
        "CREATE INDEX IF NOT EXISTS idx_entregas_digitais_loja_status ON entregas_digitais(UPPER(loja), status)",
        "CREATE INDEX IF NOT EXISTS idx_assinaturas_docs_eid_tipo_status ON assinaturas_documentos(entrega_id, tipo, status)",
        "CREATE INDEX IF NOT EXISTS idx_log_acesso_login_ts ON log_acesso(login, timestamp)",
        "CREATE INDEX IF NOT EXISTS idx_background_jobs_status_criado ON background_jobs(status, criado_em)",
        "CREATE INDEX IF NOT EXISTS idx_background_jobs_usuario ON background_jobs(usuario_id, criado_em)",
    )
    with db_conn() as conn:
        for idx_sql in indices:
            try:
                conn.execute(idx_sql)
            except sqlite3.OperationalError as exc:
                logger.warning("Índice composto ignorado (%s): %s", idx_sql, exc)
