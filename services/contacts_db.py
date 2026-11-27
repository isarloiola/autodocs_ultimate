"""
contacts_db.py
Gerenciamento de contatos, confirmações de entrega e templates de mensagem.
Adiciona novas tabelas ao banco existente (entregas.db) sem quebrar nada.
Usa WAL mode e timeout para evitar lock em uso concorrente.
"""

import logging
from datetime import datetime, timedelta
from core.paths import DB_NAME
from core.db import get_db_conn

logger = logging.getLogger("autodocs.contacts_db")


def get_conn():
    return get_db_conn(DB_NAME)


# ---------------------------------------------------------------------------
# SETUP — NOVAS TABELAS (sem tocar nas existentes)
# ---------------------------------------------------------------------------

def setup_contacts_db():
    """
    Cria as tabelas novas caso não existam.
    Seguro para chamar a qualquer momento — usa CREATE TABLE IF NOT EXISTS.
    """
    with get_conn() as conn:
        c = conn.cursor()

        # Tabela de contatos
        c.execute("""
            CREATE TABLE IF NOT EXISTS contatos (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                nome         TEXT NOT NULL,
                tipo         TEXT NOT NULL DEFAULT 'Outro',
                telefone     TEXT,
                email        TEXT,
                preferencia  TEXT NOT NULL DEFAULT 'Ambos',
                observacoes  TEXT,
                criado_em    TEXT NOT NULL,
                atualizado_em TEXT
            )
        """)

        # Migração: adiciona colunas de cliente se ainda não existirem
        for col in ("cpfcnpj TEXT", "endereco TEXT", "cep TEXT",
                    "cidade TEXT", "estado TEXT"):
            try:
                c.execute(f"ALTER TABLE contatos ADD COLUMN {col}")
            except Exception:
                pass   # coluna já existe


        # Tabela de confirmações de entrega
        c.execute("""
            CREATE TABLE IF NOT EXISTS confirmacoes_entrega (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                entrega_id    INTEGER NOT NULL,
                contato_id    INTEGER,
                contato_nome  TEXT,
                meio          TEXT NOT NULL,
                mensagem      TEXT,
                status        TEXT NOT NULL DEFAULT 'Enviado',
                usuario       TEXT,
                enviado_em    TEXT NOT NULL
            )
        """)

        # Tabela de templates de mensagem
        c.execute("""
            CREATE TABLE IF NOT EXISTS templates_mensagem (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                nome      TEXT NOT NULL UNIQUE,
                conteudo  TEXT NOT NULL,
                meio      TEXT NOT NULL DEFAULT 'Ambos',
                padrao    INTEGER NOT NULL DEFAULT 0
            )
        """)

        # Insere templates padrão se a tabela estiver vazia
        c.execute("SELECT COUNT(*) FROM templates_mensagem")
        if c.fetchone()[0] == 0:
            templates_padrao = [
                (
                    "Confirmação WhatsApp",
                    "Olá, {{nome}}! 😊\n\n"
                    "Passamos para confirmar a entrega do seu *{{veiculo}}* "
                    "agendada para *{{data}}* às *{{hora}}*.\n\n"
                    "Por favor, confirme sua presença respondendo esta mensagem. "
                    "Qualquer dúvida, estamos à disposição! 🚙✨",
                    "WhatsApp",
                    1,
                ),
                (
                    "Confirmação E-mail",
                    "Prezado(a) {{nome}},\n\n"
                    "Gostaríamos de confirmar a entrega do seu veículo {{veiculo}}, "
                    "agendada para o dia {{data}} às {{hora}}.\n\n"
                    "Vendedor responsável: {{vendedor}}\n\n"
                    "Por favor, confirme sua presença respondendo este e-mail.\n\n"
                    "Atenciosamente,\nEquipe",
                    "Email",
                    1,
                ),
            ]
            c.executemany(
                "INSERT INTO templates_mensagem (nome, conteudo, meio, padrao) VALUES (?,?,?,?)",
                templates_padrao,
            )

        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_confirmacoes_entrega_id ON confirmacoes_entrega(entrega_id)",
            "CREATE INDEX IF NOT EXISTS idx_confirmacoes_entrega_status ON confirmacoes_entrega(entrega_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_contatos_tipo_nome ON contatos(tipo, nome)",
        ):
            try:
                c.execute(idx_sql)
            except Exception:
                pass

    logger.info("Tabelas de contatos/confirmações verificadas/criadas.")


# ---------------------------------------------------------------------------
# CRUD — CONTATOS
# ---------------------------------------------------------------------------

_COLS_CONTATO = [
    "id", "nome", "tipo", "telefone", "email",
    "preferencia", "observacoes", "cpfcnpj", "endereco", "cep", "cidade", "estado",
]
_SEL_CONTATO = (
    "SELECT id, nome, tipo, telefone, email, preferencia, observacoes, "
    "cpfcnpj, endereco, cep, cidade, estado FROM contatos"
)


def listar_contatos(tipo: str = None, termo: str = None) -> list[dict]:
    with get_conn() as conn:
        c = conn.cursor()
        q = _SEL_CONTATO
        params = []
        conds = []
        if tipo:
            conds.append("tipo = ?")
            params.append(tipo)
        if termo:
            conds.append(
                "(nome LIKE ? OR telefone LIKE ? OR email LIKE ? OR cpfcnpj LIKE ?)"
            )
            like = f"%{termo}%"
            params.extend([like, like, like, like])
        if conds:
            q += " WHERE " + " AND ".join(conds)
        q += " ORDER BY nome"
        c.execute(q, params)
        return [dict(zip(_COLS_CONTATO, row)) for row in c.fetchall()]


def buscar_contato(id_contato: int) -> dict | None:
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(_SEL_CONTATO + " WHERE id = ?", (id_contato,))
        row = c.fetchone()
        if not row:
            return None
        return dict(zip(_COLS_CONTATO, row))


def inserir_contato(nome: str, tipo: str, telefone: str, email: str,
                    preferencia: str, observacoes: str = "",
                    cpfcnpj: str = "", endereco: str = "",
                    cep: str = "", cidade: str = "", estado: str = "") -> int:
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO contatos "
            "(nome, tipo, telefone, email, preferencia, observacoes, criado_em, "
            " cpfcnpj, endereco, cep, cidade, estado) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (nome, tipo, telefone, email, preferencia, observacoes, agora,
             cpfcnpj, endereco, cep, cidade, estado),
        )
        return c.lastrowid


def atualizar_contato(id_contato: int, nome: str, tipo: str, telefone: str,
                      email: str, preferencia: str, observacoes: str = "",
                      cpfcnpj: str = "", endereco: str = "",
                      cep: str = "", cidade: str = "", estado: str = ""):
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "UPDATE contatos SET nome=?, tipo=?, telefone=?, email=?, "
            "preferencia=?, observacoes=?, atualizado_em=?, "
            "cpfcnpj=?, endereco=?, cep=?, cidade=?, estado=? WHERE id=?",
            (nome, tipo, telefone, email, preferencia, observacoes, agora,
             cpfcnpj, endereco, cep, cidade, estado, id_contato),
        )


def excluir_contato(id_contato: int):
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM contatos WHERE id=?", (id_contato,))


def importar_vendedores_existentes(loja: str = None):
    """
    Importa vendedores para contatos a partir de duas fontes:
    - Usuários com nivel='vendedor' (filtra por loja se fornecida)
    - Coluna vendedor da tabela entregas (legado, filtra por loja se fornecida)
    Não duplica contatos já existentes (verifica por nome+tipo).
    """
    with get_conn() as conn:
        c = conn.cursor()

        # Fonte 1: usuários com nivel='vendedor'
        if loja:
            c.execute(
                "SELECT nome FROM usuarios WHERE nivel='vendedor' AND ativo=1 AND loja=? ORDER BY nome",
                (loja,),
            )
        else:
            c.execute("SELECT nome FROM usuarios WHERE nivel='vendedor' AND ativo=1 ORDER BY nome")
        nomes = {row[0] for row in c.fetchall()}

        # Fonte 2: vendedor das entregas (dados legado)
        if loja:
            c.execute(
                "SELECT DISTINCT vendedor FROM entregas "
                "WHERE vendedor IS NOT NULL AND vendedor != '' AND loja=? ORDER BY vendedor",
                (loja,),
            )
        else:
            c.execute(
                "SELECT DISTINCT vendedor FROM entregas "
                "WHERE vendedor IS NOT NULL AND vendedor != '' ORDER BY vendedor"
            )
        nomes |= {row[0] for row in c.fetchall()}

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        importados = 0
        
        # Busca contatos de Vendedores existentes para evitar duplicidade de forma segura em Python (com acentuação)
        c.execute("SELECT nome FROM contatos WHERE tipo = 'Vendedor'")
        existentes_nomes = {row[0].strip().upper() for row in c.fetchall() if row[0]}

        for v in sorted(nomes):
            if v.strip().upper() not in existentes_nomes:
                c.execute(
                    "INSERT INTO contatos (nome, tipo, telefone, email, preferencia, observacoes, criado_em) "
                    "VALUES (?,?,?,?,?,?,?)",
                    (v, "Vendedor", "", "", "Ambos", "Importado automaticamente do sistema", agora),
                )
                importados += 1

    if importados:
        logger.info(f"{importados} vendedor(es) importado(s) para contatos.")
    return importados


# ---------------------------------------------------------------------------
# CRUD — TEMPLATES
# ---------------------------------------------------------------------------

def listar_templates(meio: str = None) -> list[dict]:
    with get_conn() as conn:
        c = conn.cursor()
        q = "SELECT id, nome, conteudo, meio, padrao FROM templates_mensagem"
        if meio and meio != "Ambos":
            q += " WHERE meio IN (?, 'Ambos')"
            c.execute(q, (meio,))
        else:
            c.execute(q)
        cols = ["id", "nome", "conteudo", "meio", "padrao"]
        return [dict(zip(cols, row)) for row in c.fetchall()]


def salvar_template(nome: str, conteudo: str, meio: str, id_template: int = None):
    with get_conn() as conn:
        c = conn.cursor()
        if id_template:
            c.execute(
                "UPDATE templates_mensagem SET nome=?, conteudo=?, meio=? WHERE id=?",
                (nome, conteudo, meio, id_template),
            )
        else:
            c.execute(
                "INSERT INTO templates_mensagem (nome, conteudo, meio, padrao) VALUES (?,?,?,0)",
                (nome, conteudo, meio),
            )


def excluir_template(id_template: int):
    with get_conn() as conn:
        c = conn.cursor()
        c.execute("DELETE FROM templates_mensagem WHERE id=? AND padrao=0", (id_template,))


def get_template_padrao(meio: str) -> dict | None:
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT id, nome, conteudo, meio FROM templates_mensagem "
            "WHERE padrao=1 AND (meio=? OR meio='Ambos') LIMIT 1",
            (meio,),
        )
        row = c.fetchone()
        if not row:
            return None
        return dict(zip(["id", "nome", "conteudo", "meio"], row))


# ---------------------------------------------------------------------------
# CRUD — CONFIRMAÇÕES
# ---------------------------------------------------------------------------

def registrar_confirmacao(entrega_id: int, contato_id: int | None,
                           contato_nome: str, meio: str, mensagem: str,
                           status: str = "Enviado", usuario: str = "Sistema") -> int:
    # Sanitiza contato_id
    if isinstance(contato_id, str):
        if contato_id.startswith("usr_"):
            contato_id = None
        else:
            try:
                contato_id = int(contato_id)
            except ValueError:
                contato_id = None

    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "INSERT INTO confirmacoes_entrega "
            "(entrega_id, contato_id, contato_nome, meio, mensagem, status, usuario, enviado_em) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (entrega_id, contato_id, contato_nome, meio, mensagem, status, usuario, agora),
        )
        return c.lastrowid


def atualizar_status_confirmacao(id_conf: int, novo_status: str):
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "UPDATE confirmacoes_entrega SET status=? WHERE id=?",
            (novo_status, id_conf),
        )


def listar_confirmacoes(entrega_id: int = None, limite: int = 200) -> list[dict]:
    with get_conn() as conn:
        c = conn.cursor()
        q = (
            "SELECT id, entrega_id, contato_nome, meio, status, usuario, enviado_em, mensagem "
            "FROM confirmacoes_entrega"
        )
        params = []
        if entrega_id:
            q += " WHERE entrega_id=?"
            params.append(entrega_id)
        q += " ORDER BY id DESC LIMIT ?"
        params.append(limite)
        c.execute(q, params)
        cols = ["id", "entrega_id", "contato_nome", "meio", "status", "usuario", "enviado_em", "mensagem"]
        return [dict(zip(cols, row)) for row in c.fetchall()]


def entrega_tem_confirmacao(entrega_id: int) -> bool:
    with get_conn() as conn:
        c = conn.cursor()
        c.execute(
            "SELECT COUNT(*) FROM confirmacoes_entrega WHERE entrega_id=? AND status != 'Falhou'",
            (entrega_id,),
        )
        return c.fetchone()[0] > 0


# ---------------------------------------------------------------------------
# ALERTA 48 HORAS
# ---------------------------------------------------------------------------

def entregas_pendentes_48h(loja_filtro=None) -> list[dict]:
    """
    Retorna entregas agendadas nas próximas 48h que ainda não têm confirmação enviada.
    Suporta filtro opcional por loja (string única ou coleção de lojas).
    """
    agora = datetime.now()
    limite = agora + timedelta(hours=48)

    # Gera lista de datas no formato dd/mm/yyyy para o período
    datas_periodo = set()
    d = agora
    while d <= limite:
        datas_periodo.add(d.strftime("%d/%m/%Y"))
        d += timedelta(days=1)

    with get_conn() as conn:
        c = conn.cursor()

        # Busca todas as entregas agendadas no período
        ph = ",".join("?" for _ in datas_periodo)
        params = list(datas_periodo)
        extra = ""
        if loja_filtro is not None and loja_filtro != "":
            if isinstance(loja_filtro, (list, tuple, set)):
                lojas = [str(l).strip().upper() for l in loja_filtro if str(l).strip()]
                if not lojas:
                    return []
                lph = ",".join("?" for _ in lojas)
                extra = f" AND UPPER(e.loja) IN ({lph})"
                params.extend(lojas)
            else:
                extra = " AND UPPER(e.loja)=UPPER(?)"
                params.append(loja_filtro)

        c.execute(
            f"SELECT e.id, e.hora, e.data_entrega, e.veiculo, e.nome, e.chassi, e.vendedor "
            f"FROM entregas e "
            f"WHERE e.status='agendado' AND e.data_entrega IN ({ph}){extra} "
            f"AND NOT EXISTS ("
            f"  SELECT 1 FROM confirmacoes_entrega c "
            f"  WHERE c.entrega_id = e.id AND c.status != 'Falhou'"
            f")",
            params,
        )
        cols = ["id", "hora", "data_entrega", "veiculo", "nome", "chassi", "vendedor"]
        pendentes = [dict(zip(cols, row)) for row in c.fetchall()]

    return pendentes
