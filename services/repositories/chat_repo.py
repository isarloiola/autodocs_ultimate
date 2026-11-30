"""
services/repositories/chat_repo.py — Agendamentos via chat, solicitações de vínculo e sessões stateless.
"""
import json
from datetime import datetime

from services.repositories._ctx import db_conn, logger
from services.repositories.entregas_repo import registrar_log


def criar_solicitacao_vinculo(vendedor_id: int, gerente_id: int, loja: str) -> int:
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM solicitacoes_vinculo WHERE vendedor_id=? AND gerente_id=? AND loja=? AND status='pendente'",
            (vendedor_id, gerente_id, loja.strip().upper()),
        )
        row = cur.fetchone()
        if row:
            return row[0]

        cur.execute(
            "INSERT INTO solicitacoes_vinculo (vendedor_id, gerente_id, loja, status, criado_em) "
            "VALUES (?, ?, ?, 'pendente', ?)",
            (vendedor_id, gerente_id, loja.strip().upper(), datetime.now().strftime("%d/%m/%Y %H:%M:%S")),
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

    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def responder_solicitacao_vinculo(id_: int, status_novo: str, respondido_por: str) -> bool:
    try:
        with db_conn() as conn:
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
                (status_novo, respondido_por, datetime.now().strftime("%d/%m/%Y %H:%M:%S"), id_),
            )

            if status_novo == "aprovado":
                cur.execute(
                    "INSERT OR IGNORE INTO vendedor_gerentes (vendedor_id, gerente_id) VALUES (?, ?)",
                    (vendedor_id, gerente_id),
                )
                cur.execute(
                    "UPDATE usuarios SET gerente_id = ? WHERE id = ? AND (gerente_id IS NULL OR gerente_id = '')",
                    (gerente_id, vendedor_id),
                )
        return True
    except Exception as e:
        logger.error(f"Erro ao responder solicitacao vinculo {id_}: {e}")
        return False


def criar_agendamento_chat(
    criado_por: str,
    nome_vendedor: str,
    nome_cliente: str,
    veiculo: str,
    data_desejada: str,
    hora_desejada: str,
    observacao: str = "",
    cpfcnpj: str = "",
    proposta: str = "",
    telefone: str = "",
    email: str = "",
    chassi: str = "",
    cor: str = "",
    endereco: str = "",
    cep: str = "",
    cidade: str = "",
    estado: str = "",
    emplacamento: int = 0,
    acessorios: str = "",
    loja: str = "",
    tipo_proposta: str = "",
    veiculo_bruto: str = "",
) -> int:
    def _u(v):
        return v.strip().upper() if isinstance(v, str) else v

    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO agendamentos_chat "
            "(criado_em, criado_por, nome_vendedor, nome_cliente, cpfcnpj, veiculo, veiculo_bruto, proposta, "
            "data_desejada, hora_desejada, observacao, telefone, email, "
            "chassi, cor, endereco, cep, cidade, estado, emplacamento, acessorios, loja, tipo_proposta) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                criado_por,
                _u(nome_vendedor),
                _u(nome_cliente),
                _u(cpfcnpj),
                _u(veiculo),
                _u(veiculo_bruto),
                _u(proposta),
                data_desejada,
                hora_desejada,
                observacao,
                telefone,
                email,
                _u(chassi),
                _u(cor),
                _u(endereco),
                cep,
                _u(cidade),
                _u(estado),
                emplacamento,
                _u(acessorios),
                _u(loja),
                _u(tipo_proposta),
            ),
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

    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(query, params)
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def get_agendamento_chat(id_: int) -> dict | None:
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT * FROM agendamentos_chat WHERE id=?", (id_,))
        cols = [d[0] for d in cur.description]
        row = cur.fetchone()
        return dict(zip(cols, row)) if row else None


def get_agendamento_chat_recente(criado_por: str) -> dict | None:
    """Retorna o agendamento mais recente do usuário (qualquer status)."""
    with db_conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT * FROM agendamentos_chat WHERE criado_por=? ORDER BY id DESC LIMIT 1",
            (criado_por,),
        )
        cols = [d[0] for d in cur.description]
        row = cur.fetchone()
        return dict(zip(cols, row)) if row else None


def confirmar_agendamento_chat(
    id_: int,
    confirmado_por: str,
    data_confirmada: str,
    hora_confirmada: str,
    veiculo_confirmado: str = "",
    motivo_alteracao: str = "",
) -> bool:
    try:
        ag = None
        entrega_id = None
        with db_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT * FROM agendamentos_chat WHERE id=?", (id_,))
            cols = [d[0] for d in cur.description]
            row = cur.fetchone()
            if not row:
                return False
            ag = dict(zip(cols, row))

            entrega_id = ag.get("entrega_id")
            if not entrega_id:
                chassi_val = ag.get("chassi", "")
                if chassi_val:
                    cur.execute("SELECT id FROM entregas WHERE chassi=?", (chassi_val,))
                    row_exist = cur.fetchone()
                    if row_exist:
                        entrega_id = row_exist[0]

            if not entrega_id:
                campos = [
                    "hora", "data_entrega", "veiculo", "cor", "chassi", "tipo_proposta",
                    "proposta", "vendedor", "vu", "emplacamento", "acessorios", "nome",
                    "cpfcnpj", "telefone", "email", "endereco", "cep", "cidade", "estado",
                    "observacoes", "fordpass", "revisao", "pendencias",
                    "sales", "pend_financeiro", "pend_oficina",
                    "loja", "gerente",
                ]

                def _U(v):
                    return v.strip().upper() if isinstance(v, str) else (v or 0)

                veiculo_final = veiculo_confirmado.strip().upper() if veiculo_confirmado else _U(ag["veiculo"])
                valores = [
                    hora_confirmada, data_confirmada, veiculo_final,
                    _U(ag.get("cor", "")), _U(ag.get("chassi", "")), _U(ag.get("tipo_proposta", "")),
                    _U(ag.get("proposta", "")), _U(ag.get("nome_vendedor") or ag["criado_por"]),
                    "", ag.get("emplacamento", 0), _U(ag.get("acessorios", "")), _U(ag["nome_cliente"]),
                    _U(ag.get("cpfcnpj", "")), ag.get("telefone", ""), ag.get("email", ""),
                    _U(ag.get("endereco", "")), ag.get("cep", ""), _U(ag.get("cidade", "")), _U(ag.get("estado", "")),
                    ag.get("observacao", ""), 0, 0, "", 0, 0, 0,
                    _U(ag.get("loja", "")), _U(confirmado_por),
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
                (
                    confirmado_por,
                    datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
                    data_confirmada,
                    hora_confirmada,
                    entrega_id,
                    motivo_alteracao,
                    id_,
                ),
            )

        if ag and not ag.get("entrega_id"):
            registrar_log(
                "INSERIR",
                entrega_id=entrega_id,
                detalhe=f"Via chat | {ag['nome_cliente']}",
            )
        return True
    except Exception as e:
        logger.error(f"Erro ao confirmar agendamento {id_}: {e}")
        return False


def recusar_agendamento_chat(id_: int, recusado_por: str, motivo: str = "") -> bool:
    try:
        with db_conn() as conn:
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
        with db_conn() as conn:
            cur = conn.cursor()
            if loja:
                if "," in loja:
                    lojas_lista = [l.strip().upper() for l in loja.split(",") if l.strip()]
                    if lojas_lista:
                        ph = ",".join("?" for _ in lojas_lista)
                        cur.execute(
                            f"SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente' AND UPPER(loja) IN ({ph})",
                            lojas_lista,
                        )
                    else:
                        cur.execute("SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente'")
                else:
                    cur.execute(
                        "SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente' AND UPPER(loja)=UPPER(?)",
                        (loja.strip(),),
                    )
            else:
                cur.execute("SELECT COUNT(*) FROM agendamentos_chat WHERE status='pendente'")
            return cur.fetchone()[0]
    except Exception:
        return 0


def carregar_chat_sessoes(usuario_id: int) -> dict[int, dict]:
    """Carrega todas as sessões de chat de um usuário a partir do banco."""
    with db_conn() as conn:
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
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.dumps(state, ensure_ascii=False)
    with db_conn() as conn:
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
    with db_conn() as conn:
        conn.execute(
            "DELETE FROM chat_sessions WHERE usuario_id=? AND sessao_id=?",
            (usuario_id, sessao_id),
        )
