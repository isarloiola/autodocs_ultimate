"""
services/repositories/entrega_digital_repo.py — Persistência da trilha paralela de Entrega Digital e Assinaturas.
"""
import json
from datetime import datetime

from services.repositories._ctx import db_conn, logger


def _json_loads_dict(raw: str) -> dict:
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _json_loads_list(raw: str) -> list:
    try:
        val = json.loads(raw or "[]")
        return val if isinstance(val, list) else []
    except Exception:
        return []


def obter_entrega_digital(entrega_id: int) -> dict | None:
    """Retorna o estado da Entrega Digital para um agendamento/entrega ou None."""
    with db_conn() as conn:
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

    with db_conn() as conn:
        if existente is None:
            base = {
                "entrega_id": eid,
                "loja": "",
                "status": "rascunho",
                "km_entrega": "0",
                "emplacamento_opcao": "",
                "app_status": "",
                "rodas_tipo": "",
                "autoriza_imagem": 1,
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

    with db_conn() as conn:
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
    with db_conn() as conn:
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
    with db_conn() as conn:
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
        with db_conn() as conn:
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
                    "tem_checklist_pdf": False,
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
                    "tem_checklist_pdf": False,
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
                elif tipo == "checklist_sem_assinatura":
                    item["tem_checklist_pdf"] = True
                if doc_status == "ativo":
                    if tipo == "dossie_completo":
                        item["ultimo_doc_id"] = int(doc_id)
                        item["ultimo_doc_tipo"] = tipo
                    elif tipo == "termo_assinado" and item["ultimo_doc_tipo"] != "dossie_completo":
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
    with db_conn() as conn:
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
    with db_conn() as conn:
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
    with db_conn() as conn:
        conn.execute("DELETE FROM assinaturas_usuarios WHERE usuario_id=?", (int(usuario_id),))
