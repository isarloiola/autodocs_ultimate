"""
services/repositories/entregas_repo.py — CRUD de entregas, auditoria, métricas e consultas operacionais.
"""
import re
from datetime import datetime

from services.repositories._ctx import db_conn, logger
from services.repositories.config_repo import (
    get_app_name_for_loja,
    get_app_names_map,
    get_config,
)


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

        with db_conn() as conn:
            conn.execute(
                "INSERT INTO log_alteracoes(timestamp, usuario, acao, entrega_id, detalhe) "
                "VALUES(?,?,?,?,?)",
                (datetime.now().strftime("%d/%m/%Y %H:%M:%S"), usuario, acao, entrega_id, detalhe),
            )
    except Exception as e:
        logger.error(f"Erro ao registrar log: {e}")


def get_logs(limite: int = 100) -> list:
    try:
        with db_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT timestamp, usuario, acao, entrega_id, detalhe "
                "FROM log_alteracoes ORDER BY id DESC LIMIT ?",
                (limite,),
            )
            return cursor.fetchall()
    except Exception as e:
        logger.error(f"Erro ao buscar logs: {e}")
        return []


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


def buscar_entregas(
    status="agendado",
    data_filtro=None,
    termo_busca=None,
    apenas_proprias=False,
    nome_usuario=None,
    gerente_nomes=None,
    nomes_equipe=None,
    loja_filtro=None,
    gerente_filtro=None,
    ordenar_desc=False,
    limit: int | None = None,
    offset: int = 0,
):
    """
    Visibilidade configurável por nível:
    - gerente_filtro + nomes_equipe: gerente vê entregas na coluna gerente (com fallback legado).
    - nome_usuario + gerente_nomes: vendedor vê próprias + agendados dos gerentes.
    - nome_usuario só: vê apenas próprias entregas.
    - nenhum / apenas_proprias=True: usa Sessao.nome() (compatibilidade desktop).
    - sem restrição: admin/consultor.
    """
    base = "SELECT id, hora, data_entrega, veiculo, nome, chassi, vendedor, status, loja FROM entregas"
    conds = []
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

    with db_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(base, params)
        return cursor.fetchall()


def buscar_registro_completo(id_registro: int) -> dict | None:
    try:
        with db_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM entregas WHERE id=?", (id_registro,))
            colunas = [d[0] for d in cursor.description]
            row = cursor.fetchone()
            return dict(zip(colunas, row)) if row else None
    except Exception as e:
        logger.error(f"Erro ao buscar registro {id_registro}: {e}")
        return None


_CAMPOS_UPPER = frozenset({
    "veiculo", "cor", "chassi", "proposta", "tipo_proposta", "vendedor", "vu",
    "nome", "cpfcnpj", "acessorios", "endereco", "cidade", "estado",
})


def salvar_entrega(
    dados: dict,
    modo: str,
    id_registro=None,
    status_alvo="agendado",
) -> tuple[bool, str]:
    def _u(k, v):
        if k in _CAMPOS_UPPER and isinstance(v, str):
            return v.strip().upper()
        return v

    try:
        acao_log = None
        entrega_log_id = id_registro
        with db_conn() as conn:
            cursor = conn.cursor()

            campos = [
                "hora", "data_entrega", "veiculo", "cor", "chassi", "tipo_proposta",
                "proposta", "vendedor", "vu", "emplacamento", "acessorios", "nome",
                "cpfcnpj", "telefone", "email", "endereco", "cep", "cidade", "estado",
                "observacoes", "fordpass", "revisao", "pendencias",
                "sales", "pend_financeiro", "pend_oficina",
            ]
            if modo != "editar" or dados.get("loja"):
                campos.append("loja")
            valores = [_u(c, dados.get(c, "")) for c in campos]

            if modo == "editar" and id_registro:
                set_clause = ", ".join(f"{c}=?" for c in campos)
                cursor.execute(
                    f"UPDATE entregas SET {set_clause} WHERE id=?",
                    valores + [id_registro],
                )
                acao_log = "EDITAR"
            else:
                chassi = dados.get("chassi", "").strip()
                if chassi:
                    cursor.execute("SELECT id FROM entregas WHERE chassi=?", (chassi,))
                    existente = cursor.fetchone()
                    if existente:
                        return False, f"DUPLICADO:{existente[0]}"

                ph = ", ".join("?" for _ in campos)
                cursor.execute(
                    f"INSERT INTO entregas ({', '.join(campos)}, status) VALUES ({ph}, ?)",
                    valores + [status_alvo],
                )
                acao_log = "INSERIR"
                entrega_log_id = cursor.lastrowid

        if acao_log:
            registrar_log(
                acao_log,
                entrega_id=entrega_log_id,
                detalhe=f"Chassi: {dados.get('chassi', '')}",
            )
        return True, "ok"

    except Exception:
        logger.exception("Erro ao salvar entrega")
        return False, "Erro interno ao salvar entrega."


def atualizar_entrega_existente(dados: dict, id_registro: int):
    return salvar_entrega(dados, modo="editar", id_registro=id_registro)


def excluir_entrega(id_registro: int, chassi: str = "") -> bool:
    try:
        with db_conn() as conn:
            conn.execute("DELETE FROM entregas WHERE id=?", (id_registro,))
        registrar_log("EXCLUIR", entrega_id=id_registro, detalhe=f"Chassi: {chassi}")
        return True
    except Exception as e:
        logger.error(f"Erro ao excluir entrega {id_registro}: {e}")
        return False


def mudar_status_entrega(id_registro: int, novo_status: str) -> bool:
    try:
        with db_conn() as conn:
            conn.execute("UPDATE entregas SET status=? WHERE id=?", (novo_status, id_registro))
        registrar_log("STATUS", entrega_id=id_registro, detalhe=novo_status)
        return True
    except Exception as e:
        logger.error(f"Erro ao mudar status: {e}")
        return False


def marcar_forms_enviado(id_registro: int):
    try:
        with db_conn() as conn:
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
        with db_conn() as conn:
            conn.execute(f"UPDATE entregas SET {campo}=? WHERE id=?", (valor, id_))
        return True
    except Exception as e:
        logger.error(f"Erro ao atualizar {campo} (id={id_}): {e}")
        return False


def resolver_pendencias_entrega(id_: int) -> bool:
    """Resolve todas as pendências da entrega, limpando texto e marcando flags como OK (1)."""
    try:
        with db_conn() as conn:
            conn.execute(
                "UPDATE entregas SET pendencias='', pend_financeiro=1, pend_oficina=1, fordpass=1, revisao=1 WHERE id=?",
                (id_,),
            )
        return True
    except Exception as e:
        logger.error(f"Erro ao resolver pendências (id={id_}): {e}")
        return False


def get_revisoes_pendentes() -> list:
    """Agendamentos e entregas que ainda não têm revisão marcada (revisao = 0 ou NULL)."""
    try:
        with db_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, hora, data_entrega, veiculo, nome, chassi, vendedor, "
                "proposta, tipo_proposta, cpfcnpj, acessorios, loja, status "
                "FROM entregas "
                "WHERE status IN ('agendado', 'entregue') AND (revisao IS NULL OR revisao=0) "
                "ORDER BY substr(data_entrega,7,4), substr(data_entrega,4,2), "
                "substr(data_entrega,1,2), hora"
            )
            cols = [
                "id", "hora", "data_entrega", "veiculo", "nome", "chassi", "vendedor",
                "proposta", "tipo_proposta", "cpfcnpj", "acessorios", "loja", "status",
            ]
            return [dict(zip(cols, r)) for r in cur.fetchall()]
    except Exception as e:
        logger.error(f"Erro ao buscar revisões pendentes: {e}")
        return []


def get_pendencias_entregues() -> list:
    """Veículos agendados ou entregues com pendência (texto, app, revisão, financeiro ou oficina)."""
    try:
        with db_conn() as conn:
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
                "id", "hora", "data_entrega", "veiculo", "nome", "chassi", "vendedor",
                "pendencias", "loja", "pend_financeiro", "pend_oficina", "fordpass", "revisao", "status",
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


def get_metricas(nomes_equipe: list = None, loja_filtro: str = None) -> dict:
    try:
        with db_conn() as conn:
            cursor = conn.cursor()
            hoje = datetime.now().strftime("%d/%m/%Y")

            extra, ep = "", []
            if nomes_equipe:
                ph = ",".join("UPPER(?)" for _ in nomes_equipe)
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
                "GROUP BY vendedor ORDER BY 2 DESC LIMIT 5",
                ep,
            )
            top_vendedores = cursor.fetchall()

            cursor.execute(
                f"SELECT veiculo, COUNT(*) FROM entregas WHERE status='entregue'{extra} "
                "GROUP BY veiculo ORDER BY 2 DESC LIMIT 5",
                ep,
            )
            top_veiculos = cursor.fetchall()

        return {
            "agendados": agendados,
            "entregues": entregues,
            "hoje": hoje_count,
            "top_vendedores": top_vendedores,
            "top_veiculos": top_veiculos,
        }
    except Exception as e:
        logger.error(f"Erro nas métricas: {e}")
        return {"agendados": 0, "entregues": 0, "hoje": 0, "top_vendedores": [], "top_veiculos": []}


def get_entregas_hoje(nomes_equipe: list = None, loja_filtro: str = None) -> list:
    hoje = datetime.now().strftime("%d/%m/%Y")
    extra, ep = "", []
    if nomes_equipe:
        ph = ",".join("UPPER(?)" for _ in nomes_equipe)
        extra += f" AND UPPER(vendedor) IN ({ph})"
        ep.extend(n.upper() for n in nomes_equipe)
    if loja_filtro is not None:
        l_conds = []
        _append_loja_cond(l_conds, ep, loja_filtro)
        if l_conds:
            extra += " AND " + " AND ".join(l_conds)
    with db_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT id, hora, veiculo, nome, chassi FROM entregas "
            f"WHERE status='agendado' AND data_entrega=?{extra} ORDER BY hora",
            [hoje] + ep,
        )
        rows = cursor.fetchall()
    return [{"id": r[0], "hora": r[1], "veiculo": r[2], "nome": r[3], "chassi": r[4]} for r in rows]


def buscar_cliente_por_cpfcnpj(cpfcnpj: str) -> dict | None:
    digitos = re.sub(r"\D", "", cpfcnpj)
    if len(digitos) < 5:
        return None
    try:
        with db_conn() as conn:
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
            return dict(zip(["nome", "cpfcnpj", "telefone", "email"], row))
    except Exception as e:
        logger.warning(f"Erro ao buscar cliente por CPF/CNPJ: {e}")
    return None


def obter_veiculos_semelhantes(veiculo_reconhecido: str, loja: str = None) -> list[str]:
    """Retorna lista de modelos semelhantes no sistema para um veículo reconhecido."""
    from services.repositories.lojas_fs_repo import get_modelos_disponiveis

    modelos = get_modelos_disponiveis(loja)
    if not modelos or not veiculo_reconhecido:
        return []

    v_clean = veiculo_reconhecido.strip().upper()
    if v_clean in [m.upper().strip() for m in modelos]:
        return []

    tokens = [w for w in re.split(r"[^A-Z0-9]+", v_clean) if len(w) >= 2]
    if not tokens:
        return []

    semelhantes = []
    for mod in modelos:
        mod_upper = mod.upper().strip()
        mod_tokens = [w for w in re.split(r"[^A-Z0-9]+", mod_upper) if len(w) >= 2]
        if mod_tokens and tokens and (mod_tokens[0] == tokens[0] or any(t in mod_upper for t in tokens)):
            semelhantes.append(mod)

    if not semelhantes:
        import difflib
        semelhantes = difflib.get_close_matches(v_clean, modelos, n=5, cutoff=0.3)

    return semelhantes


def obter_tipos_proposta_existentes() -> list[str]:
    """
    Retorna lista única de tipos de proposta existentes no banco,
    sempre incluindo 'VD' e 'SR' como opções principais e padrão.
    """
    tipos = {"VD", "SR"}
    try:
        with db_conn() as conn:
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

    demais = sorted(list(tipos - {"VD", "SR"}))
    return ["VD", "SR"] + demais


def buscar_campos_extras_entregas(ids: list[int]) -> dict[int, dict]:
    """Retorna campos extras (fordpass, revisao, pendencias, sales, etc.) indexados por ID."""
    if not ids:
        return {}
    extra_map: dict[int, dict] = {}
    with db_conn() as conn:
        cur = conn.cursor()
        for i in range(0, len(ids), 500):
            lote = ids[i:i + 500]
            ph = ",".join("?" for _ in lote)
            cur.execute(
                "SELECT id, fordpass, revisao, pendencias, sales, pend_financeiro, pend_oficina, acessorios, acessorios_ok, forms_enviado "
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
