"""
database.py — Camada de acesso a dados (SQLite) para entregas, configurações, backups e chat.
"""

import os
import sys
import sqlite3
import shutil
import logging
from datetime import datetime
from core.paths import BASE_DIR as _BASE, BACKUPS_DIR, DB_NAME, PASTA_ARQUIVOS, CONFIG_DB
from core.db import get_db_conn, get_config_conn

logger = logging.getLogger("autodocs.database")


# ---------------------------------------------------------------------------
# SETUP INICIAL
# ---------------------------------------------------------------------------

def setup_inicial():
    """Cria pastas, banco principal, banco de configurações, contatos e auth."""
    if not os.path.exists(PASTA_ARQUIVOS) or not os.listdir(PASTA_ARQUIVOS):
        os.makedirs(PASTA_ARQUIVOS, exist_ok=True)
        if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
            meipass_pasta = os.path.join(sys._MEIPASS, "grupo de arquivos")
            if os.path.exists(meipass_pasta):
                try:
                    shutil.copytree(meipass_pasta, PASTA_ARQUIVOS, dirs_exist_ok=True)
                    logger.info("Templates 'grupo de arquivos' extraídos com sucesso do executável.")
                except Exception as e:
                    logger.error(f"Erro ao extrair templates do executável: {e}")
        if not os.listdir(PASTA_ARQUIVOS):
            for modelo in ["Compass", "Renegade", "Commander", "Wrangler"]:
                os.makedirs(os.path.join(PASTA_ARQUIVOS, modelo), exist_ok=True)

    _setup_db_entregas()
    _setup_db_config()

    # ── PATCHES: novos módulos ──────────────────────────────────────────────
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
    _migrar_exclusoes_loja()
    # ────────────────────────────────────────────────────────────────────────


def _setup_db_entregas():
    with get_db_conn(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute('''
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
        ''')

        cursor.execute('''
            CREATE TABLE IF NOT EXISTS log_alteracoes (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp  TEXT NOT NULL,
                usuario    TEXT,
                acao       TEXT NOT NULL,
                entrega_id INTEGER,
                detalhe    TEXT
            )
        ''')

        # Migrações: adiciona colunas novas sem quebrar banco existente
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
                pass  # coluna já existe

        # Índices para otimização de consultas e velocidade de busca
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
    import re as _re
    _nd = lambda s: _re.sub(r'\D', '', s or '')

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
    with get_config_conn(CONFIG_DB) as conn:
        cursor = conn.cursor()
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS configuracoes (
                chave TEXT PRIMARY KEY,
                valor TEXT
            )
        ''')

    # Seeding inicial limpo quando ainda não há lojas configuradas
    import json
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

    # Sincroniza arquivo config.json dentro de cada pasta em lojas/<LOJA>/
    try:
        cfg_final = json.loads(get_config("lojas_config", "{}") or "{}")
        for loja_nome, dados_loja in cfg_final.items():
            pasta_loja = os.path.join(PASTA_ARQUIVOS, loja_nome)
            if os.path.isdir(pasta_loja):
                cfg_file = os.path.join(pasta_loja, "config.json")
                if not os.path.exists(cfg_file):
                    with open(cfg_file, "w", encoding="utf-8") as f:
                        json.dump(dados_loja, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.warning(f"Erro ao sincronizar config.json das lojas: {e}")


# ---------------------------------------------------------------------------
# CONFIGURAÇÕES PERSISTENTES
# ---------------------------------------------------------------------------

def get_config(chave: str, padrao: str = "") -> str:
    try:
        with get_config_conn(CONFIG_DB) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT valor FROM configuracoes WHERE chave=?", (chave,))
            row = cursor.fetchone()
            return row[0] if row else padrao
    except Exception as e:
        logger.error(f"Erro ao ler config '{chave}': {e}")
        return padrao


def set_config(chave: str, valor: str):
    try:
        with get_config_conn(CONFIG_DB) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO configuracoes(chave, valor) VALUES(?,?) "
                "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                (chave, valor)
            )
    except Exception as e:
        logger.error(f"Erro ao salvar config '{chave}': {e}")


def get_app_name_for_loja(loja: str) -> str:
    if not loja:
        return "App Cliente"
    loja_clean = loja.strip().upper()
    
    import json
    try:
        config_raw = get_config("lojas_config", "{}")
        config_data = json.loads(config_raw)
        loja_cfg = config_data.get(loja_clean) or {}
        val = loja_cfg.get("app_name")
        if val:
            return val
    except Exception:
        pass
        
    val = get_config(f"app_name_{loja.strip().lower()}")
    if val:
        return val

    return "App Cliente"


def get_app_names_map() -> dict[str, str]:
    import json
    res = {}
    try:
        config_raw = get_config("lojas_config", "{}")
        config_data = json.loads(config_raw)
        for name, cfg in config_data.items():
            val = cfg.get("app_name")
            if val:
                res[name.lower()] = val
    except Exception:
        pass
    return res



# ---------------------------------------------------------------------------
# LOG DE ALTERAÇÕES  (patcheado para usar Sessao se disponível)
# ---------------------------------------------------------------------------

def registrar_log(acao: str, entrega_id=None, detalhe: str = "", usuario: str = ""):
    try:
        if not usuario:
            try:
                from flask import has_request_context, session
                if has_request_context():
                    from core.security import get_current_user
                    u = get_current_user() or {}
                    usuario = u.get("nome") or session.get("nome") or ""
            except Exception:
                pass
        if not usuario:
            try:
                from services.auth import Sessao
                usuario = Sessao.nome() or get_config("usuario_atual", "Sistema")
            except Exception:
                usuario = get_config("usuario_atual", "Sistema")

        with get_db_conn(DB_NAME) as conn:
            conn.execute(
                "INSERT INTO log_alteracoes(timestamp, usuario, acao, entrega_id, detalhe) "
                "VALUES(?,?,?,?,?)",
                (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), usuario, acao, entrega_id, detalhe)
            )
    except Exception as e:
        logger.error(f"Erro ao registrar log: {e}")


# ---------------------------------------------------------------------------
# BACKUP
# ---------------------------------------------------------------------------

def _backup_sqlite_wal_safe(origem_conn: sqlite3.Connection, destino_path: str):
    """Executa cópia atômica compatível com modo WAL usando a API oficial sqlite3.Connection.backup."""
    dst = sqlite3.connect(destino_path)
    try:
        origem_conn.backup(dst)
    finally:
        dst.close()


def fazer_backup() -> str:
    pasta_backup = BACKUPS_DIR
    os.makedirs(pasta_backup, exist_ok=True)

    timestamp   = datetime.now().strftime("%Y%m%d_%H%M%S")
    nome_backup = f"entregas_{timestamp}.db"
    caminho     = os.path.join(pasta_backup, nome_backup)

    with get_db_conn(DB_NAME) as src:
        _backup_sqlite_wal_safe(src, caminho)

    if os.path.exists(CONFIG_DB):
        caminho_cfg = os.path.join(pasta_backup, f"config_{timestamp}.db")
        with get_config_conn(CONFIG_DB) as src_cfg:
            _backup_sqlite_wal_safe(src_cfg, caminho_cfg)

    logger.info(f"Backup WAL-safe criado: {caminho}")

    for prefixo in ("entregas_", "config_"):
        arqs = sorted(
            [f for f in os.listdir(pasta_backup) if f.startswith(prefixo) and f.endswith(".db")],
            reverse=True,
        )
        for antigo in arqs[14:]:
            try:
                os.remove(os.path.join(pasta_backup, antigo))
            except Exception:
                pass

    registrar_log("BACKUP", detalhe=caminho)
    return caminho


def listar_backups() -> list[dict]:
    """Lista arquivos de backup existentes em BACKUPS_DIR ordenados do mais recente ao mais antigo."""
    pasta = BACKUPS_DIR
    if not os.path.isdir(pasta):
        return []
    itens = []
    for nome in sorted(os.listdir(pasta), reverse=True):
        if not nome.endswith(".db"):
            continue
        caminho = os.path.join(pasta, nome)
        if not os.path.isfile(caminho):
            continue
        st = os.stat(caminho)
        itens.append({
            "nome": nome,
            "tamanho": st.st_size,
            "modificado_em": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
        })
    return itens


def backup_automatico():
    hoje   = datetime.now().strftime("%Y-%m-%d")
    ultimo = get_config("ultimo_backup", "")
    if ultimo != hoje:
        try:
            caminho = fazer_backup()
            set_config("ultimo_backup", hoje)
            logger.info(f"Backup automático: {caminho}")
            return caminho
        except Exception as e:
            logger.warning(f"Falha no backup automático: {e}")
    return None


# ---------------------------------------------------------------------------
# CRUD
# ---------------------------------------------------------------------------

def _append_loja_cond(conds: list, params: list, loja_filtro) -> None:
    """Adiciona filtro de loja (string única ou coleção de lojas) à cláusula SQL."""
    if loja_filtro is None or loja_filtro == "":
        return
    if isinstance(loja_filtro, (list, tuple, set)):
        lojas = [str(l).strip().upper() for l in loja_filtro if str(l).strip()]
        if not lojas:
            conds.append("1=0")
            return
        ph = ",".join("?" for _ in lojas)
        conds.append(f"UPPER(loja) IN ({ph})")
        params.extend(lojas)
    else:
        conds.append("UPPER(loja)=UPPER(?)")
        params.append(loja_filtro)


def buscar_entregas(status="agendado", data_filtro=None, termo_busca=None,
                    apenas_proprias=False, nome_usuario=None, gerente_nomes=None,
                    nomes_equipe=None, loja_filtro=None, gerente_filtro=None,
                    ordenar_desc=False, limit: int | None = None, offset: int = 0):
    """
    Visibilidade configurável por nível:
    - gerente_filtro + nomes_equipe: gerente vê entregas na coluna gerente (com fallback legado).
    - nome_usuario + gerente_nomes: vendedor vê próprias + agendados dos gerentes.
    - nome_usuario só: vê apenas próprias entregas.
    - nenhum / apenas_proprias=True: usa Sessao.nome() (compatibilidade desktop).
    - sem restrição: admin/consultor.
    """
    base   = "SELECT id, hora, data_entrega, veiculo, nome, chassi, vendedor, status, loja FROM entregas"
    conds  = []
    params = []

    if status != "todos":
        conds.append("status=?")
        params.append(status)

    if data_filtro:
        conds.append("data_entrega=?")
        params.append(data_filtro)

    if termo_busca:
        like = f"%{termo_busca}%"
        conds.append("(nome LIKE ? OR chassi LIKE ? OR vendedor LIKE ? OR cpfcnpj LIKE ?)")
        params.extend([like, like, like, like])

    # Visibilidade — web (Flask) path
    if gerente_filtro:
        _append_loja_cond(conds, params, loja_filtro)
        conds.append("UPPER(gerente)=UPPER(?)")
        params.append(gerente_filtro)
    elif nome_usuario:
        conds.append("UPPER(vendedor)=UPPER(?)")
        params.append(nome_usuario)
    elif loja_filtro is not None:
        _append_loja_cond(conds, params, loja_filtro)
    elif apenas_proprias:
        # Desktop (CustomTkinter) legacy path
        try:
            from services.auth import Sessao
            conds.append("vendedor=?")
            params.append(Sessao.nome())
        except Exception:
            pass

    if conds:
        base += " WHERE " + " AND ".join(conds)

    if ordenar_desc:
        base += (
            " ORDER BY substr(data_entrega,7,4) DESC,"
            " substr(data_entrega,4,2) DESC,"
            " substr(data_entrega,1,2) DESC, hora DESC"
        )
    else:
        base += (
            " ORDER BY CASE WHEN status='agendado' THEN 0 ELSE 1 END,"
            " substr(data_entrega,7,4), substr(data_entrega,4,2),"
            " substr(data_entrega,1,2), hora"
        )

    if limit is not None and int(limit) > 0:
        base += " LIMIT ? OFFSET ?"
        params.extend([int(limit), max(0, int(offset or 0))])

    with get_db_conn(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute(base, params)
        return cursor.fetchall()


def buscar_registro_completo(id_registro: int) -> dict | None:
    try:
        with get_db_conn(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM entregas WHERE id=?", (id_registro,))
            colunas = [d[0] for d in cursor.description]
            row     = cursor.fetchone()
            return dict(zip(colunas, row)) if row else None
    except Exception as e:
        logger.error(f"Erro ao buscar registro {id_registro}: {e}")
        return None


_CAMPOS_UPPER = frozenset({
    "veiculo","cor","chassi","proposta","tipo_proposta","vendedor","vu",
    "nome","cpfcnpj","acessorios","endereco","cidade","estado",
})

def salvar_entrega(dados: dict, modo: str, id_registro=None,
                   status_alvo="agendado") -> tuple[bool, str]:
    def _u(k, v):
        if k in _CAMPOS_UPPER and isinstance(v, str):
            return v.strip().upper()
        return v

    try:
        acao_log = None
        entrega_log_id = id_registro
        with get_db_conn(DB_NAME) as conn:
            cursor = conn.cursor()

            campos = [
                "hora","data_entrega","veiculo","cor","chassi","tipo_proposta",
                "proposta","vendedor","vu","emplacamento","acessorios","nome",
                "cpfcnpj","telefone","email","endereco","cep","cidade","estado",
                "observacoes","fordpass","revisao","pendencias",
                "sales","pend_financeiro","pend_oficina",
            ]
            if modo != "editar" or dados.get("loja"):
                campos.append("loja")
            valores = [_u(c, dados.get(c, "")) for c in campos]

            if modo == "editar" and id_registro:
                set_clause = ", ".join(f"{c}=?" for c in campos)
                cursor.execute(f"UPDATE entregas SET {set_clause} WHERE id=?",
                               valores + [id_registro])
                acao_log = "EDITAR"
            else:
                chassi = dados.get("chassi","").strip()
                if chassi:
                    cursor.execute("SELECT id FROM entregas WHERE chassi=?", (chassi,))
                    existente = cursor.fetchone()
                    if existente:
                        return False, f"DUPLICADO:{existente[0]}"

                ph = ", ".join("?" for _ in campos)
                cursor.execute(
                    f"INSERT INTO entregas ({', '.join(campos)}, status) VALUES ({ph}, ?)",
                    valores + [status_alvo]
                )
                acao_log = "INSERIR"
                entrega_log_id = cursor.lastrowid

        if acao_log:
            registrar_log(acao_log, entrega_id=entrega_log_id,
                          detalhe=f"Chassi: {dados.get('chassi','')}")
        return True, "ok"

    except Exception:
        logger.exception("Erro ao salvar entrega")
        return False, "Erro interno ao salvar entrega."


def atualizar_entrega_existente(dados: dict, id_registro: int):
    return salvar_entrega(dados, modo="editar", id_registro=id_registro)


def excluir_entrega(id_registro: int, chassi: str = "") -> bool:
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute("DELETE FROM entregas WHERE id=?", (id_registro,))
        registrar_log("EXCLUIR", entrega_id=id_registro, detalhe=f"Chassi: {chassi}")
        return True
    except Exception as e:
        logger.error(f"Erro ao excluir entrega {id_registro}: {e}")
        return False


def mudar_status_entrega(id_registro: int, novo_status: str) -> bool:
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute("UPDATE entregas SET status=? WHERE id=?", (novo_status, id_registro))
        registrar_log("STATUS", entrega_id=id_registro, detalhe=novo_status)
        return True
    except Exception as e:
        logger.error(f"Erro ao mudar status: {e}")
        return False


def marcar_forms_enviado(id_registro: int):
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute("UPDATE entregas SET forms_enviado=1 WHERE id=?", (id_registro,))
    except Exception as e:
        logger.error(f"Erro ao marcar forms: {e}")


_CAMPOS_INLINE = {
    "fordpass", "revisao", "pendencias", "sales",
    "pend_financeiro", "pend_oficina", "observacoes",
    "acessorios", "acessorios_ok",
}


def atualizar_campo_entrega(id_: int, campo: str, valor) -> bool:
    """Atualização cirúrgica de um campo inline (fordpass/revisao/pendencias)."""
    if campo not in _CAMPOS_INLINE:
        logger.warning(f"Campo '{campo}' não é editável inline.")
        return False
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute(f"UPDATE entregas SET {campo}=? WHERE id=?", (valor, id_))
        return True
    except Exception as e:
        logger.error(f"Erro ao atualizar {campo} (id={id_}): {e}")
        return False


def resolver_pendencias_entrega(id_: int) -> bool:
    """Resolve todas as pendências da entrega, limpando o texto e marcando app, revisão, financeiro e oficina como OK (1)."""
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute(
                "UPDATE entregas SET pendencias='', pend_financeiro=1, pend_oficina=1, fordpass=1, revisao=1 WHERE id=?",
                (id_,),
            )
        return True
    except Exception as e:
        logger.error(f"Erro ao resolver pendências (id={id_}): {e}")
        return False



def get_vendedores_com_contagem(loja_filtro: str | None = None) -> list[tuple[str, int]]:
    """Retorna [(nome_vendedor_upper, qtd_entregas), ...] ordenado por nome."""
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            sql = """
                SELECT UPPER(TRIM(vendedor)) AS vend, COUNT(*)
                FROM entregas
                WHERE vendedor IS NOT NULL AND TRIM(vendedor) != ''
            """
            params: list = []
            if loja_filtro and str(loja_filtro).strip():
                sql += " AND UPPER(TRIM(loja)) = UPPER(?)"
                params.append(str(loja_filtro).strip())
            sql += " GROUP BY UPPER(TRIM(vendedor)) ORDER BY vend"
            cur.execute(sql, params)
            return [(row[0], row[1]) for row in cur.fetchall()]
    except Exception as e:
        logger.error(f"Erro ao buscar vendedores: {e}")
        return []


def mesclar_vendedor(origens: list[str], destino: str, loja_filtro: str | None = None) -> int:
    """Reescreve o campo vendedor de todas as entregas em 'origens' para 'destino'."""
    origens_norm = [str(o or "").strip().upper() for o in (origens or []) if str(o or "").strip()]
    destino_norm = (destino or "").strip().upper()
    if not origens_norm or not destino_norm:
        return 0
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            ph = ",".join("?" for _ in origens_norm)
            sql = f"UPDATE entregas SET vendedor=? WHERE UPPER(TRIM(vendedor)) IN ({ph})"
            params: list = [destino_norm] + origens_norm
            if loja_filtro and str(loja_filtro).strip():
                sql += " AND UPPER(TRIM(loja)) = UPPER(?)"
                params.append(str(loja_filtro).strip())
            cur.execute(sql, params)
            n = cur.rowcount
        det = f"{origens_norm} → {destino_norm}" + (f" ({loja_filtro})" if loja_filtro else "")
        registrar_log("MESCLAR_VENDEDOR", detalhe=det)
        return max(0, n)
    except Exception as e:
        logger.error(f"Erro ao mesclar vendedor: {e}")
        return 0


def get_clientes_com_contagem() -> list[tuple[str, int]]:
    """Retorna [(nome_cliente, qtd_entregas), ...] ordenado por nome."""
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT nome, COUNT(*) FROM entregas
                WHERE nome IS NOT NULL AND TRIM(nome) != ''
                GROUP BY nome ORDER BY nome
            """)
            return cur.fetchall()
    except Exception as e:
        logger.error(f"Erro ao buscar clientes: {e}")
        return []


def mesclar_cliente(origens: list[str], destino: str) -> int:
    """Reescreve o campo nome de todas as entregas em 'origens' para 'destino'."""
    if not origens or not destino:
        return 0
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            ph  = ",".join("?" * len(origens))
            cur.execute(f"UPDATE entregas SET nome=? WHERE nome IN ({ph})",
                        [destino] + origens)
            n = max(0, cur.rowcount)
        registrar_log("MESCLAR_CLIENTE", detalhe=f"{origens} → {destino}")
        return n
    except Exception as e:
        logger.error(f"Erro ao mesclar cliente: {e}")
        return 0


def get_revisoes_pendentes() -> list:
    """Agendamentos e entregas que ainda não têm revisão marcada (revisao = 0 ou NULL)."""
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, hora, data_entrega, veiculo, nome, chassi, vendedor, "
                "proposta, tipo_proposta, cpfcnpj, acessorios, loja, status "
                "FROM entregas "
                "WHERE status IN ('agendado', 'entregue') AND (revisao IS NULL OR revisao=0) "
                "ORDER BY substr(data_entrega,7,4), substr(data_entrega,4,2), "
                "substr(data_entrega,1,2), hora"
            )
            cols = ["id","hora","data_entrega","veiculo","nome","chassi","vendedor",
                    "proposta","tipo_proposta","cpfcnpj","acessorios","loja","status"]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Erro ao buscar revisões pendentes: {e}")
        return []


def get_pendencias_entregues() -> list:
    """Veículos agendados ou entregues com pendência (texto, app, revisão, financeiro ou oficina)."""
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, hora, data_entrega, veiculo, nome, chassi, vendedor, "
                "pendencias, loja, pend_financeiro, pend_oficina, COALESCE(fordpass, 0), "
                "COALESCE(revisao, 0), status "
                "FROM entregas "
                "WHERE status IN ('agendado', 'entregue') "
                "  AND ( "
                "    (pendencias IS NOT NULL AND TRIM(pendencias) != '') "
                "    OR pend_financeiro = 0 "
                "    OR pend_oficina = 0 "
                "    OR COALESCE(fordpass, 0) = 0 "
                "    OR COALESCE(revisao, 0) = 0 "
                "  ) "
                "ORDER BY substr(data_entrega,7,4) DESC, substr(data_entrega,4,2) DESC, "
                "substr(data_entrega,1,2) DESC"
            )
            cols = [
                "id","hora","data_entrega","veiculo","nome","chassi","vendedor",
                "pendencias","loja","pend_financeiro","pend_oficina","fordpass","revisao","status",
            ]
            rows = cur.fetchall()

        app_map = get_app_names_map()
        app_cache: dict[str, str] = {}
        result = []
        for r in rows:
            d = dict(zip(cols, r))
            p_text = (d.get("pendencias") or "").strip()
            d["pendencias_texto"] = p_text
            loja_raw = (d.get("loja") or "").strip()
            loja_key = loja_raw.lower()
            if loja_key not in app_cache:
                app_cache[loja_key] = app_map.get(loja_key) or get_app_name_for_loja(loja_raw)
            app_name = app_cache[loja_key]
            d["app_name"] = app_name

            auto_pends = []
            if not d.get("fordpass"):
                auto_pends.append(f"{app_name} Pendente")
            if not d.get("revisao"):
                auto_pends.append("Revisão Pendente")
            if d.get("pend_financeiro") == 0:
                auto_pends.append("Pendente de Aprovação Financeira")
            if d.get("pend_oficina") == 0:
                auto_pends.append("Pendente de Aprovação da Oficina")

            if auto_pends:
                extra_text = " / ".join(auto_pends)
                d["pendencias"] = f"{p_text} | {extra_text}" if p_text else extra_text
            result.append(d)
        return result
    except Exception as e:
        logger.error(f"Erro ao buscar pendências de entregues: {e}")
        return []


# ---------------------------------------------------------------------------
# MÉTRICAS
# ---------------------------------------------------------------------------

def get_lojas_disponiveis(incluir_historico_entregas: bool = True) -> list[str]:
    """Retorna todas as lojas conhecidas (pastas em lojas/, lojas_config e opcionalmente entregas)."""
    import json as _json
    lojas_set: set[str] = set()

    # 1. Pastas na raiz de lojas/
    if os.path.isdir(PASTA_ARQUIVOS):
        try:
            with os.scandir(PASTA_ARQUIVOS) as it_arq:
                for entry in it_arq:
                    if entry.is_dir():
                        from services.word_generator import eh_template_suportado
                        with os.scandir(entry.path) as it_sub:
                            tem_docx = any(
                                f.is_file() and eh_template_suportado(f.name)
                                for f in it_sub
                            )
                        if not tem_docx:
                            lojas_set.add(entry.name.strip().upper())
        except Exception:
            pass

    # 2. Chaves de lojas_config no config.db
    try:
        cfg = _json.loads(get_config("lojas_config", "{}") or "{}")
        for nome in cfg.keys():
            if nome and nome.strip():
                lojas_set.add(nome.strip().upper())
    except Exception:
        pass

    # 3. Lojas registradas na tabela entregas (usado para filtros históricos)
    if incluir_historico_entregas:
        try:
            with get_db_conn(DB_NAME) as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT DISTINCT loja FROM entregas "
                    "WHERE loja IS NOT NULL AND TRIM(loja) != ''"
                )
                for r in cur.fetchall():
                    lojas_set.add(r[0].strip().upper())
        except Exception:
            pass

    return sorted(lojas_set)


def carregar_configs_lojas() -> dict:
    """Carrega configurações de todas as lojas (config.db + lojas/<LOJA>/config.json)."""
    import json as _json
    try:
        data = _json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        data = {}

    if os.path.isdir(PASTA_ARQUIVOS):
        with os.scandir(PASTA_ARQUIVOS) as it:
            for entry in it:
                if entry.is_dir():
                    cfg_file = os.path.join(entry.path, "config.json")
                    if os.path.isfile(cfg_file):
                        try:
                            with open(cfg_file, "r", encoding="utf-8") as f:
                                loja_disk = _json.load(f)
                            if isinstance(loja_disk, dict) and entry.name.upper() not in data:
                                data[entry.name.upper()] = loja_disk
                        except Exception:
                            pass
    return data


def salvar_config_loja(loja: str, dados: dict):
    """Salva configurações da loja no config.db e em lojas/<LOJA>/config.json."""
    import json as _json
    loja_up = loja.strip().upper()
    config_data = carregar_configs_lojas()
    config_data[loja_up] = dados
    set_config("lojas_config", _json.dumps(config_data, ensure_ascii=False))

    pasta_loja = os.path.join(PASTA_ARQUIVOS, loja_up)
    os.makedirs(pasta_loja, exist_ok=True)
    cfg_file = os.path.join(pasta_loja, "config.json")
    with open(cfg_file, "w", encoding="utf-8") as f:
        _json.dump(dados, f, ensure_ascii=False, indent=2)


def remover_config_loja(loja: str) -> dict | None:
    """Remove uma loja de 'lojas_config' no config.db e retorna a configuração removida."""
    import json as _json
    loja_up = (loja or "").strip().upper()
    if not loja_up:
        return None
    try:
        data = _json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        data = {}
    if not isinstance(data, dict):
        return None
    removido = data.pop(loja_up, None)
    if removido is None:
        # Busca case-insensitive caso tenha chave legada não normalizada
        for k in list(data.keys()):
            if str(k).strip().upper() == loja_up:
                removido = data.pop(k)
    set_config("lojas_config", _json.dumps(data, ensure_ascii=False))
    return removido if isinstance(removido, dict) else None


def _pasta_quarentena_lojas() -> str:
    """Retorna o diretório de quarentena de lojas excluídas dentro de BACKUPS_DIR."""
    return os.path.join(BACKUPS_DIR, "lojas_excluidas")


def _resolver_pasta_loja_existente(loja_up: str) -> str | None:
    """Resolve a pasta física da loja em PASTA_ARQUIVOS de forma segura e case-insensitive."""
    from core.paths import caminho_seguro, validar_nome_segmento
    if not loja_up or not validar_nome_segmento(loja_up):
        return None
    direta = caminho_seguro(PASTA_ARQUIVOS, loja_up)
    if direta and os.path.isdir(direta):
        return direta
    if os.path.isdir(PASTA_ARQUIVOS):
        try:
            with os.scandir(PASTA_ARQUIVOS) as it:
                for entry in it:
                    if entry.is_dir() and entry.name.strip().upper() == loja_up:
                        segura = caminho_seguro(PASTA_ARQUIVOS, entry.name)
                        if segura and os.path.isdir(segura):
                            return segura
        except Exception:
            pass
    return None


def diagnosticar_impacto_loja(loja: str) -> dict:
    """Calcula impacto e bloqueios de integridade antes de excluir/arquivar uma loja."""
    import json as _json
    from services.auth import parse_lojas_usuario
    from services.word_generator import eh_template_suportado

    loja_up = (loja or "").strip().upper()
    pasta_loja = _resolver_pasta_loja_existente(loja_up)
    tem_pasta = bool(pasta_loja and os.path.isdir(pasta_loja))

    modelos: list[str] = []
    templates_qtd = 0
    arquivos_total = 0
    tem_config_json = False

    if tem_pasta and pasta_loja:
        tem_config_json = os.path.isfile(os.path.join(pasta_loja, "config.json"))
        try:
            with os.scandir(pasta_loja) as it_mod:
                modelos = sorted([f.name for f in it_mod if f.is_dir()])
            for _, _, files in os.walk(pasta_loja):
                arquivos_total += len(files)
                for fn in files:
                    if eh_template_suportado(fn):
                        templates_qtd += 1
        except Exception as e:
            logger.warning(f"Erro ao inspecionar pasta da loja '{loja_up}': {e}")

    try:
        raw_db = _json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        raw_db = {}
    tem_config_db = isinstance(raw_db, dict) and any(
        str(k).strip().upper() == loja_up for k in raw_db.keys()
    )

    configs_merged = carregar_configs_lojas() or {}
    cfg_loja = configs_merged.get(loja_up) or {}
    if not isinstance(cfg_loja, dict):
        cfg_loja = {}

    tem_forms = bool(str(cfg_loja.get("forms_url") or "").strip())
    tem_smtp = bool(
        str(cfg_loja.get("smtp_host") or "").strip()
        and str(cfg_loja.get("smtp_user") or "").strip()
    )

    usuarios_ativos_lista: list[dict] = []
    entregas_agendadas = 0
    entregas_entregues = 0
    solicitacoes_chat_pendentes = 0
    solicitacoes_cadastro_pendentes = 0

    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, nome, nivel, COALESCE(loja, '') FROM usuarios WHERE ativo=1 ORDER BY nome"
            )
            for uid, u_nome, u_nivel, u_loja in cur.fetchall():
                lojas_u = parse_lojas_usuario(u_loja)
                if lojas_u is not None and loja_up in lojas_u:
                    usuarios_ativos_lista.append({
                        "id": uid,
                        "nome": u_nome,
                        "nivel": u_nivel,
                    })

            cur.execute(
                "SELECT COUNT(*) FROM entregas "
                "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? "
                "AND LOWER(TRIM(COALESCE(status, ''))) != 'entregue'",
                (loja_up,),
            )
            entregas_agendadas = int(cur.fetchone()[0] or 0)

            cur.execute(
                "SELECT COUNT(*) FROM entregas "
                "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? "
                "AND LOWER(TRIM(COALESCE(status, ''))) = 'entregue'",
                (loja_up,),
            )
            entregas_entregues = int(cur.fetchone()[0] or 0)

            try:
                cur.execute(
                    "SELECT COUNT(*) FROM agendamentos_chat "
                    "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? AND status='pendente'",
                    (loja_up,),
                )
                solicitacoes_chat_pendentes = int(cur.fetchone()[0] or 0)
            except sqlite3.OperationalError:
                pass

            try:
                cur.execute(
                    "SELECT COALESCE(loja, '') FROM solicitacoes_cadastro WHERE status='pendente'"
                )
                for (s_loja,) in cur.fetchall():
                    lojas_s = parse_lojas_usuario(s_loja)
                    if lojas_s is not None and loja_up in lojas_s:
                        solicitacoes_cadastro_pendentes += 1
            except sqlite3.OperationalError:
                pass
    except Exception as e:
        logger.warning(f"Erro ao diagnosticar banco para loja '{loja_up}': {e}")

    usuarios_ativos = len(usuarios_ativos_lista)
    motivos_bloqueio: list[str] = []
    if usuarios_ativos > 0:
        motivos_bloqueio.append(
            f"{usuarios_ativos} usuário(s) ativo(s) vinculado(s) à loja"
        )
    if entregas_agendadas > 0:
        motivos_bloqueio.append(
            f"{entregas_agendadas} entrega(s) agendada(s) em aberto"
        )

    return {
        "loja": loja_up,
        "existe": bool(tem_pasta or tem_config_db),
        "tem_pasta": tem_pasta,
        "tem_config_db": tem_config_db,
        "tem_config_json": tem_config_json,
        "tem_forms": tem_forms,
        "tem_smtp": tem_smtp,
        "modelos": modelos,
        "modelos_qtd": len(modelos),
        "templates_qtd": templates_qtd,
        "arquivos_total": arquivos_total,
        "usuarios_ativos": usuarios_ativos,
        "usuarios_ativos_lista": usuarios_ativos_lista[:10],
        "entregas_agendadas": entregas_agendadas,
        "entregas_entregues": entregas_entregues,
        "solicitacoes_chat_pendentes": solicitacoes_chat_pendentes,
        "solicitacoes_cadastro_pendentes": solicitacoes_cadastro_pendentes,
        "bloqueado": len(motivos_bloqueio) > 0,
        "motivos_bloqueio": motivos_bloqueio,
    }


def arquivar_e_excluir_loja(loja: str, usuario_nome: str = "") -> dict:
    """
    Executa backup do banco, arquiva toda a loja em ZIP na quarentena e remove
    a pasta física + entrada em lojas_config.
    """
    import json as _json
    import zipfile
    from core.paths import sanitizar_nome_arquivo

    loja_up = (loja or "").strip().upper()
    impacto = diagnosticar_impacto_loja(loja_up)
    if not impacto["existe"]:
        raise FileNotFoundError(f"Loja '{loja_up}' não encontrada.")
    if impacto["bloqueado"]:
        raise ValueError("; ".join(impacto["motivos_bloqueio"]))

    backup_db_path = fazer_backup()
    pasta_q = _pasta_quarentena_lojas()
    os.makedirs(pasta_q, exist_ok=True)

    prefixo = sanitizar_nome_arquivo(loja_up, "LOJA")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"{prefixo}_{ts}.zip"
    zip_path = os.path.join(pasta_q, zip_name)
    sufixo = 1
    while os.path.exists(zip_path):
        zip_name = f"{prefixo}_{ts}_{sufixo}.zip"
        zip_path = os.path.join(pasta_q, zip_name)
        sufixo += 1

    try:
        raw_db = _json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        raw_db = {}
    cfg_loja_db = None
    if isinstance(raw_db, dict):
        for k, v in raw_db.items():
            if str(k).strip().upper() == loja_up and isinstance(v, dict):
                cfg_loja_db = v
                break

    manifest = {
        "loja": loja_up,
        "excluida_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "excluida_por": usuario_nome or "Sistema",
        "config_db": cfg_loja_db,
        "modelos": impacto["modelos"],
        "modelos_qtd": impacto["modelos_qtd"],
        "templates_qtd": impacto["templates_qtd"],
        "arquivos_total": impacto["arquivos_total"],
        "backup_db": os.path.basename(backup_db_path),
    }

    pasta_loja = _resolver_pasta_loja_existente(loja_up)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__manifest__.json", _json.dumps(manifest, ensure_ascii=False, indent=2))
        if pasta_loja and os.path.isdir(pasta_loja):
            for root, dirs, files in os.walk(pasta_loja):
                rel_root = os.path.relpath(root, pasta_loja).replace("\\", "/")
                for d in sorted(dirs):
                    rel_dir = d if rel_root == "." else f"{rel_root}/{d}"
                    zf.writestr(rel_dir.strip("/") + "/", b"")
                for fn in sorted(files):
                    full_f = os.path.join(root, fn)
                    rel_f = fn if rel_root == "." else f"{rel_root}/{fn}"
                    zf.write(full_f, rel_f)

    with zipfile.ZipFile(zip_path, "r") as zf:
        if zf.testzip() is not None:
            raise RuntimeError("Falha na verificação de integridade do pacote de quarentena.")

    if pasta_loja and os.path.exists(pasta_loja):
        shutil.rmtree(pasta_loja)
    remover_config_loja(loja_up)

    registrar_log(
        "EXCLUIR_LOJA",
        detalhe=(
            f"Loja={loja_up} | Quarentena={zip_name} | Backup={os.path.basename(backup_db_path)} | "
            f"Modelos={impacto['modelos_qtd']} | Templates={impacto['templates_qtd']}"
        ),
        usuario=usuario_nome,
    )
    return {
        "loja": loja_up,
        "arquivo_quarentena": zip_name,
        "backup_db": os.path.basename(backup_db_path),
        "modelos_qtd": impacto["modelos_qtd"],
        "templates_qtd": impacto["templates_qtd"],
        "arquivos_total": impacto["arquivos_total"],
    }


def listar_lojas_quarentena() -> list[dict]:
    """Lista os pacotes .zip de lojas em quarentena ordenados do mais recente ao mais antigo."""
    import json as _json
    import zipfile

    pasta_q = _pasta_quarentena_lojas()
    if not os.path.isdir(pasta_q):
        return []

    arquivos = [
        fn for fn in os.listdir(pasta_q)
        if fn.lower().endswith(".zip") and os.path.isfile(os.path.join(pasta_q, fn))
    ]
    arquivos.sort(
        key=lambda fn: (os.stat(os.path.join(pasta_q, fn)).st_mtime, fn),
        reverse=True,
    )

    itens: list[dict] = []
    for fn in arquivos:
        caminho = os.path.join(pasta_q, fn)
        st = os.stat(caminho)
        manifest = {}
        try:
            with zipfile.ZipFile(caminho, "r") as zf:
                if "__manifest__.json" in zf.namelist():
                    manifest = _json.loads(zf.read("__manifest__.json").decode("utf-8"))
        except Exception:
            manifest = {}

        itens.append({
            "arquivo": fn,
            "loja": manifest.get("loja") or fn.rsplit("_", 2)[0],
            "excluida_em": manifest.get("excluida_em") or datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
            "excluida_por": manifest.get("excluida_por") or "—",
            "modelos_qtd": int(manifest.get("modelos_qtd") or 0),
            "templates_qtd": int(manifest.get("templates_qtd") or 0),
            "arquivos_total": int(manifest.get("arquivos_total") or 0),
            "backup_db": manifest.get("backup_db") or "",
            "tamanho": st.st_size,
        })
    return itens


def restaurar_loja_quarentena(arquivo_zip: str, usuario_nome: str = "") -> tuple[bool, str, str | None]:
    """Restaura uma loja da quarentena com validação anti zip-slip."""
    import json as _json
    import zipfile
    from core.paths import caminho_seguro, validar_nome_segmento

    nome_zip = (arquivo_zip or "").strip()
    if not validar_nome_segmento(nome_zip) or not nome_zip.lower().endswith(".zip"):
        return False, "Nome de arquivo de quarentena inválido.", None

    pasta_q = _pasta_quarentena_lojas()
    zip_path = caminho_seguro(pasta_q, nome_zip)
    if not zip_path or not os.path.isfile(zip_path):
        return False, "Pacote de quarentena não encontrado.", None

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "__manifest__.json" not in zf.namelist():
                return False, "Pacote de quarentena sem manifesto válido.", None
            manifest = _json.loads(zf.read("__manifest__.json").decode("utf-8"))
            loja_up = str(manifest.get("loja") or "").strip().upper()
            if not validar_nome_segmento(loja_up):
                return False, "Nome da loja no manifesto é inválido.", None

            try:
                raw_db = _json.loads(get_config("lojas_config", "{}") or "{}")
            except Exception:
                raw_db = {}
            ja_no_db = isinstance(raw_db, dict) and any(
                str(k).strip().upper() == loja_up for k in raw_db.keys()
            )
            if _resolver_pasta_loja_existente(loja_up) or ja_no_db:
                return False, f"A loja '{loja_up}' já existe ativa. Remova ou renomeie antes de restaurar.", None

            pasta_destino = caminho_seguro(PASTA_ARQUIVOS, loja_up)
            if not pasta_destino:
                return False, "Caminho de destino inválido.", None

            # Validação anti zip-slip e symlinks antes de gravar qualquer arquivo
            membros_validos: list[tuple[zipfile.ZipInfo, str, bool]] = []
            for info in zf.infolist():
                raw_name = info.filename
                if raw_name.startswith("/") or raw_name.startswith("\\"):
                    return False, "Pacote contém caminho absoluto não permitido.", None
                # Rejeita symlinks UNIX
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    return False, "Pacote contém link simbólico não permitido.", None
                norm = raw_name.replace("\\", "/").strip("/")
                if not norm or norm == "__manifest__.json":
                    continue
                partes = [p for p in norm.split("/") if p]
                if any(p in (".", "..") for p in partes):
                    return False, "Pacote contém travessia de diretório.", None
                destino_item = caminho_seguro(pasta_destino, *partes)
                if not destino_item:
                    return False, "Pacote contém caminho fora da pasta da loja.", None
                membros_validos.append((info, destino_item, info.is_dir() or raw_name.endswith("/")))

            os.makedirs(pasta_destino, exist_ok=True)
            for info, destino_item, eh_dir in membros_validos:
                if eh_dir:
                    os.makedirs(destino_item, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(destino_item), exist_ok=True)
                    with zf.open(info, "r") as src, open(destino_item, "wb") as dst:
                        shutil.copyfileobj(src, dst)

            cfg_restaurar = manifest.get("config_db")
            if not isinstance(cfg_restaurar, dict):
                cfg_json_path = os.path.join(pasta_destino, "config.json")
                if os.path.isfile(cfg_json_path):
                    try:
                        with open(cfg_json_path, "r", encoding="utf-8") as f:
                            cfg_restaurar = _json.load(f)
                    except Exception:
                        cfg_restaurar = None
            if not isinstance(cfg_restaurar, dict):
                cfg_restaurar = {
                    "cnpj": "", "dominio": "", "app_name": "App Cliente",
                    "forms_url": "", "forms_mapping": "",
                    "smtp_host": "", "smtp_port": "", "smtp_user": "",
                    "smtp_pass": "", "smtp_from": "", "smtp_nome": "",
                }
            salvar_config_loja(loja_up, cfg_restaurar)
    except Exception:
        logger.exception("Erro ao restaurar loja da quarentena '%s'", nome_zip)
        return False, "Erro interno ao restaurar pacote da loja.", None

    try:
        os.remove(zip_path)
    except Exception:
        pass

    registrar_log(
        "RESTAURAR_LOJA",
        detalhe=f"Loja={loja_up} | Arquivo={nome_zip}",
        usuario=usuario_nome,
    )
    return True, f"Loja '{loja_up}' restaurada com sucesso.", loja_up


def get_exclusoes_loja() -> tuple[set[str], set[str], set[str]]:
    """Retorna (cnpjs_normalizados, dominios_lower, nomes_upper) de todas as lojas para exclusão no extrator."""
    import re as _re
    _norm = lambda s: _re.sub(r"\D", "", s or "")

    cnpjs: set[str] = set()
    for c in (get_config("cnpjs_loja", "") or "").split(","):
        nc = _norm(c)
        if nc:
            cnpjs.add(nc)

    dominios: set[str] = set()
    for d in (get_config("dominios_email_loja", "") or "").split(","):
        if d.strip():
            dominios.add(d.strip().lower())

    nomes: set[str] = set()
    for n in (get_config("nomes_loja", "") or "").split(","):
        if n.strip():
            nomes.add(n.strip().upper())

    try:
        for nome_loja, cfg in (carregar_configs_lojas() or {}).items():
            if nome_loja:
                nomes.add(str(nome_loja).strip().upper())
            if isinstance(cfg, dict):
                nc = _norm(cfg.get("cnpj", ""))
                if nc:
                    cnpjs.add(nc)
                dom = (cfg.get("dominio") or "").strip().lower()
                if dom:
                    dominios.add(dom)
    except Exception:
        pass

    return cnpjs, dominios, nomes


def get_metricas(nomes_equipe: list = None, loja_filtro: str = None) -> dict:
    try:
        with get_db_conn(DB_NAME) as conn:
            cursor = conn.cursor()
            hoje   = datetime.now().strftime("%d/%m/%Y")

            extra, ep = "", []
            if nomes_equipe:
                ph    = ",".join("UPPER(?)" for _ in nomes_equipe)
                extra += f" AND UPPER(vendedor) IN ({ph})"
                ep.extend(n.upper() for n in nomes_equipe)
            if loja_filtro is not None:
                l_conds = []
                _append_loja_cond(l_conds, ep, loja_filtro)
                if l_conds:
                    extra += " AND " + " AND ".join(l_conds)

            cursor.execute(f"SELECT COUNT(*) FROM entregas WHERE status='agendado'{extra}", ep)
            agendados = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM entregas WHERE status='entregue'{extra}", ep)
            entregues = cursor.fetchone()[0]

            cursor.execute(
                f"SELECT COUNT(*) FROM entregas WHERE status='agendado' AND data_entrega=?{extra}",
                [hoje] + ep,
            )
            hoje_count = cursor.fetchone()[0]

            cursor.execute(
                f"SELECT vendedor, COUNT(*) FROM entregas WHERE status='entregue'{extra} "
                f"GROUP BY vendedor ORDER BY 2 DESC LIMIT 5",
                ep,
            )
            top_vendedores = cursor.fetchall()

            cursor.execute(
                f"SELECT veiculo, COUNT(*) FROM entregas WHERE status='entregue'{extra} "
                f"GROUP BY veiculo ORDER BY 2 DESC LIMIT 5",
                ep,
            )
            top_veiculos = cursor.fetchall()

        return {
            "agendados":      agendados,
            "entregues":      entregues,
            "hoje":           hoje_count,
            "top_vendedores": top_vendedores,
            "top_veiculos":   top_veiculos,
        }
    except Exception as e:
        logger.error(f"Erro nas métricas: {e}")
        return {"agendados":0,"entregues":0,"hoje":0,"top_vendedores":[],"top_veiculos":[]}


def get_entregas_hoje(nomes_equipe: list = None, loja_filtro: str = None) -> list:
    hoje   = datetime.now().strftime("%d/%m/%Y")
    extra, ep = "", []
    if nomes_equipe:
        ph    = ",".join("UPPER(?)" for _ in nomes_equipe)
        extra += f" AND UPPER(vendedor) IN ({ph})"
        ep.extend(n.upper() for n in nomes_equipe)
    if loja_filtro is not None:
        l_conds = []
        _append_loja_cond(l_conds, ep, loja_filtro)
        if l_conds:
            extra += " AND " + " AND ".join(l_conds)
    with get_db_conn(DB_NAME) as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT id, hora, veiculo, nome, chassi FROM entregas "
            f"WHERE status='agendado' AND data_entrega=?{extra} ORDER BY hora",
            [hoje] + ep,
        )
        rows = cursor.fetchall()
    return [{"id":r[0],"hora":r[1],"veiculo":r[2],"nome":r[3],"chassi":r[4]} for r in rows]


def get_logs(limite: int = 100) -> list:
    try:
        with get_db_conn(DB_NAME) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT timestamp, usuario, acao, entrega_id, detalhe "
                "FROM log_alteracoes ORDER BY id DESC LIMIT ?",
                (limite,)
            )
            return cursor.fetchall()
    except Exception as e:
        logger.error(f"Erro ao buscar logs: {e}")
        return []


# ---------------------------------------------------------------------------
# AGENDAMENTOS VIA CHAT
# ---------------------------------------------------------------------------

def _setup_agendamentos_chat():
    with get_db_conn(DB_NAME) as conn:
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
    with get_db_conn(DB_NAME) as conn:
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
    with get_db_conn(DB_NAME) as conn:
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


def criar_solicitacao_vinculo(vendedor_id: int, gerente_id: int, loja: str) -> int:
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM solicitacoes_vinculo WHERE vendedor_id=? AND gerente_id=? AND loja=? AND status='pendente'",
            (vendedor_id, gerente_id, loja.strip().upper())
        )
        row = cur.fetchone()
        if row:
            return row[0]

        cur.execute(
            "INSERT INTO solicitacoes_vinculo (vendedor_id, gerente_id, loja, status, criado_em) "
            "VALUES (?, ?, ?, 'pendente', ?)",
            (vendedor_id, gerente_id, loja.strip().upper(), datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
        )
        return cur.lastrowid


def listar_solicitacoes_vinculo(status: str = None) -> list[dict]:
    conds = []
    params = []
    if status:
        conds.append("s.status=?")
        params.append(status)

    query = """
        SELECT s.id, s.vendedor_id, s.gerente_id, s.loja, s.status, s.criado_em,
               s.respondido_por, s.respondido_em,
               v.nome as nome_vendedor, v.login as login_vendedor, v.cpf as cpf_vendedor,
               g.nome as nome_gerente
        FROM solicitacoes_vinculo s
        JOIN usuarios v ON v.id = s.vendedor_id
        JOIN usuarios g ON g.id = s.gerente_id
    """
    if conds:
        query += " WHERE " + " AND ".join(conds)
    query += " ORDER BY s.id DESC"

    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def responder_solicitacao_vinculo(id_: int, status_novo: str, respondido_por: str) -> bool:
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute("SELECT vendedor_id, gerente_id, status, loja FROM solicitacoes_vinculo WHERE id=?", (id_,))
            row = cur.fetchone()
            if not row:
                return False

            vendedor_id, gerente_id, status_atual, _loja = row
            if status_atual != "pendente":
                return False

            cur.execute(
                "UPDATE solicitacoes_vinculo SET status=?, respondido_por=?, respondido_em=? WHERE id=?",
                (status_novo, respondido_por, datetime.now().strftime("%d/%m/%Y %H:%M:%S"), id_)
            )

            if status_novo == "aprovado":
                cur.execute(
                    "INSERT OR IGNORE INTO vendedor_gerentes (vendedor_id, gerente_id) VALUES (?, ?)",
                    (vendedor_id, gerente_id)
                )
                cur.execute(
                    "UPDATE usuarios SET gerente_id = ? WHERE id = ? AND (gerente_id IS NULL OR gerente_id = '')",
                    (gerente_id, vendedor_id)
                )
        return True
    except Exception as e:
        logger.error(f"Erro ao responder solicitacao vinculo {id_}: {e}")
        return False


def criar_agendamento_chat(criado_por: str, nome_vendedor: str, nome_cliente: str,
                            veiculo: str, data_desejada: str, hora_desejada: str,
                            observacao: str = "", cpfcnpj: str = "",
                            proposta: str = "", telefone: str = "",
                            email: str = "", chassi: str = "", cor: str = "",
                            endereco: str = "", cep: str = "",
                            cidade: str = "", estado: str = "",
                            emplacamento: int = 0, acessorios: str = "",
                            loja: str = "", tipo_proposta: str = "",
                            veiculo_bruto: str = "") -> int:
    def _u(v): return v.strip().upper() if isinstance(v, str) else v
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO agendamentos_chat "
            "(criado_em, criado_por, nome_vendedor, nome_cliente, cpfcnpj, veiculo, veiculo_bruto, proposta, "
            "data_desejada, hora_desejada, observacao, telefone, email, "
            "chassi, cor, endereco, cep, cidade, estado, emplacamento, acessorios, loja, tipo_proposta) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), criado_por, _u(nome_vendedor),
             _u(nome_cliente), _u(cpfcnpj), _u(veiculo), _u(veiculo_bruto), _u(proposta),
             data_desejada, hora_desejada, observacao, telefone, email,
             _u(chassi), _u(cor), _u(endereco), cep, _u(cidade), _u(estado), emplacamento, _u(acessorios),
             _u(loja), _u(tipo_proposta)),
        )
        return cur.lastrowid


def listar_agendamentos_chat(status: str = None, loja: str = None) -> list[dict]:
    conds = []
    params = []

    if status:
        conds.append("status=?")
        params.append(status)

    if loja:
        if "," in loja:
            lojas_lista = [l.strip().upper() for l in loja.split(",") if l.strip()]
            if lojas_lista:
                ph = ",".join("?" for _ in lojas_lista)
                conds.append(f"UPPER(loja) IN ({ph})")
                params.extend(lojas_lista)
        else:
            conds.append("UPPER(loja)=UPPER(?)")
            params.append(loja.strip())

    query = "SELECT * FROM agendamentos_chat"
    if conds:
        query += " WHERE " + " AND ".join(conds)
    query += " ORDER BY id DESC"

    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def get_agendamento_chat(id_: int) -> dict | None:
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM agendamentos_chat WHERE id=?", (id_,))
        cols = [d[0] for d in cur.description]
        row = cur.fetchone()
        return dict(zip(cols, row)) if row else None


def get_agendamento_chat_recente(criado_por: str) -> dict | None:
    """Retorna o agendamento mais recente do usuário (qualquer status)."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM agendamentos_chat WHERE criado_por=? ORDER BY id DESC LIMIT 1",
            (criado_por,),
        )
        cols = [d[0] for d in cur.description]
        row = cur.fetchone()
        return dict(zip(cols, row)) if row else None


def confirmar_agendamento_chat(id_: int, confirmado_por: str,
                                data_confirmada: str, hora_confirmada: str,
                                veiculo_confirmado: str = "",
                                motivo_alteracao: str = "") -> bool:
    try:
        ag = None
        entrega_id = None
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM agendamentos_chat WHERE id=?", (id_,))
            cols = [d[0] for d in cur.description]
            row  = cur.fetchone()
            if not row:
                return False
            ag = dict(zip(cols, row))

            entrega_id = ag.get("entrega_id")
            if not entrega_id:
                chassi_val = ag.get("chassi","")
                if chassi_val:
                    cur.execute("SELECT id FROM entregas WHERE chassi=?", (chassi_val,))
                    row_exist = cur.fetchone()
                    if row_exist:
                        entrega_id = row_exist[0]

            if not entrega_id:
                campos = [
                    "hora","data_entrega","veiculo","cor","chassi","tipo_proposta",
                    "proposta","vendedor","vu","emplacamento","acessorios","nome",
                    "cpfcnpj","telefone","email","endereco","cep","cidade","estado",
                    "observacoes","fordpass","revisao","pendencias",
                    "sales","pend_financeiro","pend_oficina",
                    "loja","gerente",
                ]
                def _U(v): return v.strip().upper() if isinstance(v, str) else (v or 0)  # noqa
                veiculo_final = veiculo_confirmado.strip().upper() if veiculo_confirmado else _U(ag["veiculo"])
                valores = [
                    hora_confirmada, data_confirmada, veiculo_final,
                    _U(ag.get("cor","")), _U(ag.get("chassi","")), _U(ag.get("tipo_proposta","")),
                    _U(ag.get("proposta","")), _U(ag.get("nome_vendedor") or ag["criado_por"]),
                    "", ag.get("emplacamento", 0), _U(ag.get("acessorios","")), _U(ag["nome_cliente"]),
                    _U(ag.get("cpfcnpj","")), ag.get("telefone",""), ag.get("email",""),
                    _U(ag.get("endereco","")), ag.get("cep",""), _U(ag.get("cidade","")), _U(ag.get("estado","")),
                    ag.get("observacao",""), 0, 0, "", 0, 0, 0,
                    _U(ag.get("loja","")), _U(confirmado_por),
                ]
                ph = ",".join("?" for _ in campos)
                cur.execute(
                    f"INSERT INTO entregas ({','.join(campos)}, status) VALUES ({ph}, ?)",
                    valores + ["agendado"],
                )
                entrega_id = cur.lastrowid

            cur.execute(
                "UPDATE agendamentos_chat SET status='confirmado', confirmado_por=?, "
                "confirmado_em=?, data_confirmada=?, hora_confirmada=?, entrega_id=?,"
                " motivo_alteracao=? WHERE id=?",
                (confirmado_por, datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                 data_confirmada, hora_confirmada, entrega_id, motivo_alteracao, id_),
            )

        if ag and not ag.get("entrega_id"):
            registrar_log("INSERIR", entrega_id=entrega_id,
                          detalhe=f"Via chat | {ag['nome_cliente']}")
        return True
    except Exception as e:
        logger.error(f"Erro ao confirmar agendamento {id_}: {e}")
        return False


def recusar_agendamento_chat(id_: int, recusado_por: str, motivo: str = "") -> bool:
    try:
        with get_db_conn(DB_NAME) as conn:
            conn.execute(
                "UPDATE agendamentos_chat SET status='recusado', confirmado_por=?, "
                "confirmado_em=?, motivo_recusa=? WHERE id=?",
                (recusado_por, datetime.now().strftime("%d/%m/%Y %H:%M:%S"), motivo, id_),
            )
        return True
    except Exception as e:
        logger.error(f"Erro ao recusar agendamento {id_}: {e}")
        return False


def contar_pendentes_chat(loja: str = None) -> int:
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            if loja:
                if "," in loja:
                    lojas_lista = [l.strip().upper() for l in loja.split(",") if l.strip()]
                    if lojas_lista:
                        ph = ",".join("?" for _ in lojas_lista)
                        cur.execute(f"SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente' AND UPPER(loja) IN ({ph})", lojas_lista)
                    else:
                        cur.execute("SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente'")
                else:
                    cur.execute("SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente' AND UPPER(loja)=UPPER(?)", (loja.strip(),))
            else:
                cur.execute("SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente'")
            return cur.fetchone()[0]
    except Exception:
        return 0


def get_modelos_disponiveis(loja: str = None) -> list[str]:
    """Retorna lista de modelos: pastas do sistema (primário) ou histórico de entregas (fallback)."""
    import os
    
    # 1. Se tiver loja selecionada, busca as subpastas daquela loja
    if loja:
        pasta_loja = os.path.join(PASTA_ARQUIVOS, loja.strip().upper())
        try:
            if os.path.exists(pasta_loja) and os.path.isdir(pasta_loja):
                with os.scandir(pasta_loja) as it:
                    pastas = sorted(
                        f.name for f in it if f.is_dir() and f.name.strip()
                    )
                if pastas:
                    return pastas
        except Exception as e:
            logger.warning(f"Erro ao buscar modelos de pastas da loja {loja}: {e}")
            
    # 2. Se não tiver loja selecionada ou a loja não tiver pastas, tenta varrer todas as subpastas de todas as lojas
    try:
        if os.path.exists(PASTA_ARQUIVOS):
            modelos_detectados = set()
            with os.scandir(PASTA_ARQUIVOS) as it_arq:
                for f in it_arq:
                    if f.is_dir() and f.name.strip():
                        # Se for uma subpasta direta com templates (.docx/.odt/.ods/.xlsx), ela mesma é um veículo (legado)
                        from services.word_generator import eh_template_suportado
                        with os.scandir(f.path) as it_sub:
                            tem_docx = any(sf.is_file() and eh_template_suportado(sf.name) for sf in it_sub)
                        if tem_docx:
                            modelos_detectados.add(f.name)
                        else:
                            # Se não, é uma loja, então varremos os veículos dentro dela
                            with os.scandir(f.path) as it_mod:
                                for sf in it_mod:
                                    if sf.is_dir() and sf.name.strip():
                                        modelos_detectados.add(sf.name)
            if modelos_detectados:
                return sorted(list(modelos_detectados))
    except Exception as e:
        logger.warning(f"Erro ao varrer todos os modelos de pastas: {e}")

    # 3. Fallback: Histórico de entregas do banco
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            if loja:
                cur.execute(
                    "SELECT DISTINCT veiculo FROM entregas "
                    "WHERE veiculo IS NOT NULL AND TRIM(veiculo) != '' AND UPPER(loja)=UPPER(?) "
                    "ORDER BY veiculo", (loja.strip(),)
                )
            else:
                cur.execute(
                    "SELECT DISTINCT veiculo FROM entregas "
                    "WHERE veiculo IS NOT NULL AND TRIM(veiculo) != '' "
                    "ORDER BY veiculo"
                )
            modelos = [r[0].strip() for r in cur.fetchall() if r[0] and r[0].strip()]
        if modelos:
            return modelos[:30]
    except Exception:
        pass
        
    return []


def buscar_cliente_por_cpfcnpj(cpfcnpj: str) -> dict | None:
    import re as _re
    digitos = _re.sub(r'\D', '', cpfcnpj)
    if len(digitos) < 5:
        return None
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT nome, cpfcnpj, telefone, email FROM entregas "
                "WHERE REPLACE(REPLACE(REPLACE(cpfcnpj,'.',''),'-',''),'/','') LIKE ? "
                "AND nome IS NOT NULL AND TRIM(nome) != '' "
                "ORDER BY id DESC LIMIT 1",
                (f"%{digitos}%",),
            )
            row = cur.fetchone()
        if row and row[0]:
            return dict(zip(["nome","cpfcnpj","telefone","email"], row))
    except Exception as e:
        logger.warning(f"Erro ao buscar cliente por CPF/CNPJ: {e}")
    return None


def obter_veiculos_semelhantes(veiculo_reconhecido: str, loja: str = None) -> list[str]:
    """Retorna lista de modelos semelhantes no sistema para um veiculo reconhecido."""
    modelos = get_modelos_disponiveis(loja)
    if not modelos or not veiculo_reconhecido:
        return []
        
    v_clean = veiculo_reconhecido.strip().upper()
    
    # 1. Se for match exato, não precisa de semelhantes
    if v_clean in [m.upper().strip() for m in modelos]:
        return []
        
    # 2. Tokenizar
    import re
    tokens = [w for w in re.split(r'[^A-Z0-9]+', v_clean) if len(w) >= 2]
    if not tokens:
        return []
        
    semelhantes = []
    for mod in modelos:
        mod_upper = mod.upper().strip()
        mod_tokens = [w for w in re.split(r'[^A-Z0-9]+', mod_upper) if len(w) >= 2]
        if mod_tokens and tokens and (mod_tokens[0] == tokens[0] or any(t in mod_upper for t in tokens)):
            semelhantes.append(mod)
            
    # Fallback para difflib
    if not semelhantes:
        import difflib
        semelhantes = difflib.get_close_matches(v_clean, modelos, n=5, cutoff=0.3)
        
    return semelhantes


def obter_tipos_proposta_existentes() -> list[str]:
    """
    Retorna uma lista única e limpa de tipos de proposta existentes no banco de dados,
    sempre incluindo 'VD' e 'SR' como opções principais e padrão.
    """
    tipos = {"VD", "SR"}
    try:
        with get_db_conn(DB_NAME) as conn:
            cursor = conn.cursor()

            cursor.execute("SELECT DISTINCT tipo_proposta FROM entregas WHERE tipo_proposta IS NOT NULL AND tipo_proposta != ''")
            for row in cursor.fetchall():
                val = row[0].strip().upper()
                if val:
                    tipos.add(val)

            cursor.execute("SELECT DISTINCT tipo_proposta FROM agendamentos_chat WHERE tipo_proposta IS NOT NULL AND tipo_proposta != ''")
            for row in cursor.fetchall():
                val = row[0].strip().upper()
                if val:
                    tipos.add(val)
    except Exception as e:
        logger.error(f"Erro ao obter tipos de proposta existentes: {e}")
        
    # Coloca VD e SR no início da lista, e ordena os demais alfabeticamente
    demais = sorted(list(tipos - {"VD", "SR"}))
    return ["VD", "SR"] + demais


def buscar_campos_extras_entregas(ids: list[int]) -> dict[int, dict]:
    """Retorna campos extras (fordpass, revisao, pendencias, sales, etc.) indexados por ID."""
    if not ids:
        return {}
    extra_map: dict[int, dict] = {}
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        for i in range(0, len(ids), 500):
            lote = ids[i:i + 500]
            ph = ",".join("?" for _ in lote)
            cur.execute(
                f"SELECT id, fordpass, revisao, pendencias, sales, pend_financeiro, pend_oficina, acessorios, acessorios_ok, forms_enviado "
                f"FROM entregas WHERE id IN ({ph})",
                lote,
            )
            for item in cur.fetchall():
                extra_map[item[0]] = {
                    "fordpass": item[1],
                    "revisao": item[2],
                    "pendencias": item[3],
                    "sales": item[4],
                    "pend_financeiro": item[5],
                    "pend_oficina": item[6],
                    "acessorios": item[7] or "",
                    "acessorios_ok": item[8] or 0,
                    "forms_enviado": item[9] or 0,
                }
    return extra_map


def buscar_contato_vendedor(vendedor_nome: str) -> tuple[str, str]:
    """Busca (telefone, email) de um vendedor na tabela contatos ou usuarios."""
    if not vendedor_nome or not vendedor_nome.strip():
        return "", ""
    nome_up = vendedor_nome.strip().upper()
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT telefone, email FROM contatos WHERE tipo='Vendedor' AND UPPER(nome) = ?",
            (nome_up,),
        )
        r = cur.fetchone()
        if r and (r[0] or r[1]):
            return (r[0] or ""), (r[1] or "")
        cur.execute(
            "SELECT telefone, email FROM usuarios WHERE UPPER(nome) = ?",
            (nome_up,),
        )
        r = cur.fetchone()
        if r:
            return (r[0] or ""), (r[1] or "")
    return "", ""


def _setup_chat_sessions():
    """Cria tabela de sessões do chatbot persistida em banco (stateless multi-worker)."""
    with get_db_conn(DB_NAME) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_sessions (
                usuario_id INTEGER NOT NULL,
                sessao_id  INTEGER NOT NULL,
                state_json TEXT    NOT NULL,
                updated_at TEXT    NOT NULL,
                PRIMARY KEY (usuario_id, sessao_id)
            )
            """
        )


def carregar_chat_sessoes(usuario_id: int) -> dict[int, dict]:
    """Carrega todas as sessões de chat de um usuário a partir do banco."""
    import json
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT sessao_id, state_json FROM chat_sessions WHERE usuario_id=? ORDER BY sessao_id",
            (usuario_id,),
        )
        resultado: dict[int, dict] = {}
        for sid, raw in cur.fetchall():
            try:
                resultado[int(sid)] = json.loads(raw)
            except Exception:
                pass
        return resultado


def salvar_chat_sessao(usuario_id: int, sessao_id: int, state: dict):
    """Persiste uma sessão de chat no banco (suporte multi-worker)."""
    import json
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.dumps(state, ensure_ascii=False)
    with get_db_conn(DB_NAME) as conn:
        conn.execute(
            """
            INSERT INTO chat_sessions (usuario_id, sessao_id, state_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(usuario_id, sessao_id) DO UPDATE SET
                state_json=excluded.state_json,
                updated_at=excluded.updated_at
            """,
            (usuario_id, sessao_id, payload, agora),
        )


def remover_chat_sessao(usuario_id: int, sessao_id: int):
    """Remove uma sessão de chat do banco."""
    with get_db_conn(DB_NAME) as conn:
        conn.execute(
            "DELETE FROM chat_sessions WHERE usuario_id=? AND sessao_id=?",
            (usuario_id, sessao_id),
        )


# ---------------------------------------------------------------------------
# ENTREGA DIGITAL & ASSINATURAS (TRILHA PARALELA)
# ---------------------------------------------------------------------------

def _setup_entrega_digital():
    """Cria tabelas e índices para a trilha paralela de Entrega Digital e Assinaturas."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute('''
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
        ''')
        cur.execute('''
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
        ''')
        cur.execute('''
            CREATE TABLE IF NOT EXISTS assinaturas_usuarios (
                usuario_id    INTEGER PRIMARY KEY,
                assinatura_b64 TEXT NOT NULL,
                atualizado_em TEXT NOT NULL
            )
        ''')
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


def _json_loads_dict(raw: str) -> dict:
    import json
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _json_loads_list(raw: str) -> list:
    import json
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except Exception:
        return []


def obter_entrega_digital(entrega_id: int) -> dict | None:
    """Retorna o estado da Entrega Digital para um agendamento/entrega ou None."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM entregas_digitais WHERE entrega_id=?", (int(entrega_id),))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        d = dict(zip(cols, row))
    d["checklist"] = _json_loads_dict(d.get("checklist_json", "{}"))
    d["pesquisa"] = _json_loads_dict(d.get("pesquisa_json", "{}"))
    d["autoriza_imagem"] = bool(d.get("autoriza_imagem"))
    return d


_ENTREGAS_DIGITAIS_COLS = {
    "loja", "status", "km_entrega", "emplacamento_opcao", "app_status",
    "rodas_tipo", "autoriza_imagem", "ressalvas", "regra_revisao_texto",
    "checklist_status", "checklist_json", "checklist_preenchido_em", "checklist_preenchido_por",
    "pesquisa_status", "pesquisa_json", "pesquisa_preenchida_em", "pesquisa_preenchida_por",
    "versao_atual",
}


def salvar_entrega_digital(entrega_id: int, campos: dict) -> dict:
    """Cria ou atualiza parcialmente o registro de Entrega Digital preservando campos omitidos."""
    import json
    eid = int(entrega_id)
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    existente = obter_entrega_digital(eid)

    normalizado: dict = {}
    for k, v in (campos or {}).items():
        if k == "checklist" and isinstance(v, dict):
            normalizado["checklist_json"] = json.dumps(v, ensure_ascii=False)
        elif k == "pesquisa" and isinstance(v, dict):
            normalizado["pesquisa_json"] = json.dumps(v, ensure_ascii=False)
        elif k in _ENTREGAS_DIGITAIS_COLS:
            if k == "autoriza_imagem":
                normalizado[k] = 1 if v else 0
            elif k == "versao_atual":
                normalizado[k] = int(v or 0)
            else:
                normalizado[k] = str(v if v is not None else "")

    with get_db_conn(DB_NAME) as conn:
        if existente is None:
            base = {
                "entrega_id": eid,
                "loja": "",
                "status": "rascunho",
                "km_entrega": "0",
                "emplacamento_opcao": "",
                "app_status": "",
                "rodas_tipo": "",
                "autoriza_imagem": 0,
                "ressalvas": "",
                "regra_revisao_texto": "",
                "checklist_status": "pendente",
                "checklist_json": "{}",
                "checklist_preenchido_em": "",
                "checklist_preenchido_por": "",
                "pesquisa_status": "pendente",
                "pesquisa_json": "{}",
                "pesquisa_preenchida_em": "",
                "pesquisa_preenchida_por": "",
                "versao_atual": 0,
                "criado_em": agora,
                "atualizado_em": agora,
            }
            base.update(normalizado)
            cols = list(base.keys())
            placeholders = ",".join("?" for _ in cols)
            conn.execute(
                f"INSERT INTO entregas_digitais ({','.join(cols)}) VALUES ({placeholders})",
                [base[c] for c in cols],
            )
        else:
            updates = dict(normalizado)
            updates["atualizado_em"] = agora
            set_sql = ", ".join(f"{c}=?" for c in updates.keys())
            conn.execute(
                f"UPDATE entregas_digitais SET {set_sql} WHERE entrega_id=?",
                list(updates.values()) + [eid],
            )
    return obter_entrega_digital(eid) or {}


def registrar_documento_assinado(dados: dict) -> int:
    """Insere um novo PDF assinado/complemento/dossiê (append-only, marcando anterior do mesmo tipo)."""
    import json
    eid = int(dados["entrega_id"])
    tipo = str(dados["tipo"])
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    extras = dados.get("templates_extras")
    extras_json = (
        json.dumps(extras, ensure_ascii=False)
        if isinstance(extras, list)
        else str(dados.get("templates_extras_json") or "[]")
    )
    snap = dados.get("dados_snapshot")
    snap_json = (
        json.dumps(snap, ensure_ascii=False)
        if isinstance(snap, dict)
        else str(dados.get("dados_snapshot_json") or "{}")
    )

    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE assinaturas_documentos SET status='substituido' "
            "WHERE entrega_id=? AND tipo=? AND status='ativo'",
            (eid, tipo),
        )
        cur.execute(
            """
            INSERT INTO assinaturas_documentos (
                entrega_id, entrega_digital_id, versao, tipo, loja, protocolo, status,
                templates_extras_json, cliente_nome, cliente_cpfcnpj, entregador_usuario,
                assinado_em, ip_assinante, user_agent, hash_sha256, caminho_pdf,
                dados_snapshot_json, criado_em
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                eid,
                dados.get("entrega_digital_id"),
                int(dados.get("versao", 1) or 1),
                tipo,
                str(dados.get("loja") or ""),
                str(dados["protocolo"]),
                "ativo",
                extras_json,
                str(dados.get("cliente_nome") or ""),
                str(dados.get("cliente_cpfcnpj") or ""),
                str(dados.get("entregador_usuario") or ""),
                str(dados.get("assinado_em") or agora),
                str(dados.get("ip_assinante") or ""),
                str(dados.get("user_agent") or "")[:300],
                str(dados["hash_sha256"]),
                str(dados["caminho_pdf"]),
                snap_json,
                agora,
            ),
        )
        return int(cur.lastrowid)


def listar_documentos_assinados(entrega_id: int) -> list[dict]:
    """Lista todo o histórico imutável de documentos digitais gerados para uma entrega."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM assinaturas_documentos WHERE entrega_id=? ORDER BY versao DESC, id DESC",
            (int(entrega_id),),
        )
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    for r in rows:
        r["templates_extras"] = _json_loads_list(r.get("templates_extras_json", "[]"))
    return rows


def buscar_documento_assinado(doc_id: int) -> dict | None:
    """Retorna um registro específico de assinaturas_documentos ou None."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM assinaturas_documentos WHERE id=?", (int(doc_id),))
        row = cur.fetchone()
        if not row:
            return None
        cols = [d[0] for d in cur.description]
        d = dict(zip(cols, row))
    d["templates_extras"] = _json_loads_list(d.get("templates_extras_json", "[]"))
    return d


def buscar_resumo_entregas_digitais(ids: list[int]) -> dict[int, dict]:
    """Retorna resumo em lote da Entrega Digital indexado por entrega_id."""
    if not ids:
        return {}
    ids_limpos = [int(x) for x in ids]
    res: dict[int, dict] = {}
    placeholders = ",".join("?" for _ in ids_limpos)
    try:
        with get_db_conn(DB_NAME) as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT entrega_id, status, checklist_status, pesquisa_status, versao_atual "
                f"FROM entregas_digitais WHERE entrega_id IN ({placeholders})",
                ids_limpos,
            )
            for eid, st, chk_st, pesq_st, ver in cur.fetchall():
                res[int(eid)] = {
                    "status": st or "",
                    "checklist_status": chk_st or "pendente",
                    "pesquisa_status": pesq_st or "pendente",
                    "versao_atual": int(ver or 0),
                    "total_docs": 0,
                    "tem_assinado": False,
                    "ultimo_doc_id": None,
                    "ultimo_doc_tipo": None,
                    "termo_assinado_id": None,
                    "checklist_pendente": False,
                    "pesquisa_pendente": False,
                }

            cur.execute(
                f"SELECT id, entrega_id, tipo, status "
                f"FROM assinaturas_documentos WHERE entrega_id IN ({placeholders}) "
                f"ORDER BY versao DESC, id DESC",
                ids_limpos,
            )
            for doc_id, eid, tipo, doc_status in cur.fetchall():
                eid_i = int(eid)
                item = res.setdefault(eid_i, {
                    "status": "",
                    "checklist_status": "pendente",
                    "pesquisa_status": "pendente",
                    "versao_atual": 0,
                    "total_docs": 0,
                    "tem_assinado": False,
                    "ultimo_doc_id": None,
                    "ultimo_doc_tipo": None,
                    "termo_assinado_id": None,
                    "checklist_pendente": False,
                    "pesquisa_pendente": False,
                })
                item["total_docs"] += 1
                if tipo == "termo_assinado":
                    item["tem_assinado"] = True
                    if item["termo_assinado_id"] is None and doc_status == "ativo":
                        item["termo_assinado_id"] = int(doc_id)
                if doc_status == "ativo":
                    if tipo == "dossie_completo":
                        item["ultimo_doc_id"] = int(doc_id)
                        item["ultimo_doc_tipo"] = tipo
                    elif item["ultimo_doc_id"] is None:
                        item["ultimo_doc_id"] = int(doc_id)
                        item["ultimo_doc_tipo"] = tipo

            for item in res.values():
                if item["tem_assinado"]:
                    item["checklist_pendente"] = item["checklist_status"] in ("pendente", "pulado")
                    item["pesquisa_pendente"] = item["pesquisa_status"] in ("pendente", "pulada")
    except Exception as e:
        logger.warning(f"Erro ao buscar resumo de entregas digitais: {e}")
    return res


def obter_assinatura_usuario(usuario_id: int) -> str | None:
    """Retorna a assinatura base64 salva para o usuário ou None."""
    with get_db_conn(DB_NAME) as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT assinatura_b64 FROM assinaturas_usuarios WHERE usuario_id=?",
            (int(usuario_id),),
        )
        row = cur.fetchone()
        return row[0] if row else None


def salvar_assinatura_usuario(usuario_id: int, b64: str) -> None:
    """Salva ou atualiza a assinatura reutilizável do entregador/usuário."""
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with get_db_conn(DB_NAME) as conn:
        conn.execute(
            """
            INSERT INTO assinaturas_usuarios (usuario_id, assinatura_b64, atualizado_em)
            VALUES (?, ?, ?)
            ON CONFLICT(usuario_id) DO UPDATE SET
                assinatura_b64=excluded.assinatura_b64,
                atualizado_em=excluded.atualizado_em
            """,
            (int(usuario_id), b64, agora),
        )


def remover_assinatura_usuario(usuario_id: int) -> None:
    """Remove a assinatura salva do usuário."""
    with get_db_conn(DB_NAME) as conn:
        conn.execute("DELETE FROM assinaturas_usuarios WHERE usuario_id=?", (int(usuario_id),))



