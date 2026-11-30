"""
services/auth/vinculos_repo.py — Relacionamentos vendedor <-> gerente, lojas efetivas e buscas por escopo.
"""
import sqlite3

from services.auth._ctx import _conn
from services.auth.rbac import parse_lojas_usuario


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


def get_todas_lojas_gerentes() -> list[str]:
    """Retorna todas as lojas ativas comandadas por gerentes ou admins."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT loja FROM usuarios "
            "WHERE nivel IN ('entrega-tecnica','admin','admin-operacional') AND ativo=1 AND loja IS NOT NULL AND TRIM(loja) != ''"
        )
        return [r[0] for r in cur.fetchall()]


def buscar_gerentes_por_loja(loja: str) -> list[int]:
    """Retorna IDs dos gerentes (entrega-tecnica) ativos de uma loja."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id FROM usuarios WHERE nivel='entrega-tecnica' AND loja=? AND ativo=1",
            (loja,),
        )
        return [row[0] for row in cur.fetchall()]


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
