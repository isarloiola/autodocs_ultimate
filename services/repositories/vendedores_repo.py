"""
services/repositories/vendedores_repo.py — Mesclagem e consulta de vendedores temporários/clientes.
"""
from services.repositories._ctx import db_conn, logger
from services.repositories.entregas_repo import registrar_log


def get_vendedores_com_contagem(loja_filtro: str | None = None) -> list[tuple[str, int]]:
    """Retorna [(nome_vendedor_upper, qtd_entregas), ...] ordenado por nome."""
    try:
        with db_conn() as conn:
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
        with db_conn() as conn:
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
        with db_conn() as conn:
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
        with db_conn() as conn:
            cur = conn.cursor()
            ph = ",".join("?" * len(origens))
            cur.execute(
                f"UPDATE entregas SET nome=? WHERE nome IN ({ph})",
                [destino] + origens,
            )
            n = max(0, cur.rowcount)
        registrar_log("MESCLAR_CLIENTE", detalhe=f"{origens} → {destino}")
        return n
    except Exception as e:
        logger.error(f"Erro ao mesclar cliente: {e}")
        return 0


def buscar_contato_vendedor(vendedor_nome: str) -> tuple[str, str]:
    """Busca (telefone, email) de um vendedor na tabela contatos ou usuarios."""
    if not vendedor_nome or not vendedor_nome.strip():
        return "", ""
    nome_up = vendedor_nome.strip().upper()
    with db_conn() as conn:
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
