"""
blueprints/entregas_bp.py — CRUD completo de entregas
"""
from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import login_required, perm_required
from core.db import get_db_conn
from core.paths import PASTA_ARQUIVOS as PASTA_ARQ, caminho_seguro, validar_nome_segmento
from core.security import autorizar_acesso_entrega, get_current_user, resolver_escopo_usuario
from core.text_utils import converter_data_iso_para_br
from services.database import (
    buscar_entregas, buscar_registro_completo,
    salvar_entrega, atualizar_entrega_existente,
    excluir_entrega, mudar_status_entrega,
    get_config, buscar_campos_extras_entregas, buscar_contato_vendedor,
    buscar_resumo_entregas_digitais,
    lojas_vendedor_pode_agendar,
)
from services.word_generator import eh_template_suportado
import os as _os, logging

entregas_bp = Blueprint("entregas", __name__, url_prefix="/entregas")
logger      = logging.getLogger("autodocs.entregas")

_CAMPOS_TEXT = [
    "veiculo", "cor", "chassi", "tipo_proposta", "proposta", "vendedor",
    "vu", "acessorios", "nome", "cpfcnpj", "telefone", "endereco",
    "cep", "cidade", "estado", "observacoes",
]


def _upper_campos(dados: dict) -> dict:
    for campo in _CAMPOS_TEXT:
        if dados.get(campo):
            dados[campo] = str(dados[campo]).upper()
    return dados


def _sincronizar_contato(dados: dict):
    try:
        from services.contacts_db import listar_contatos, inserir_contato, atualizar_contato
        nome = (dados.get("nome") or "").strip()
        if not nome:
            return
        telefone = (dados.get("telefone") or "").strip()
        email    = (dados.get("email")    or "").strip()
        cpfcnpj  = (dados.get("cpfcnpj")  or "").strip()
        endereco = (dados.get("endereco") or "").strip()
        cep      = (dados.get("cep")      or "").strip()
        cidade   = (dados.get("cidade")   or "").strip()
        estado   = (dados.get("estado")   or "").strip()
        loja_ent = (dados.get("loja")     or "").strip().upper()
        existentes = listar_contatos(tipo="Cliente", termo=nome)
        exatos = [c for c in existentes if c["nome"].upper() == nome.upper()]
        if exatos:
            c = exatos[0]
            atualizar_contato(
                c["id"],
                nome=nome,
                tipo="Cliente",
                telefone=telefone or c["telefone"],
                email=email or c["email"],
                preferencia=c["preferencia"],
                observacoes=c.get("observacoes", ""),
                cpfcnpj=cpfcnpj or c.get("cpfcnpj", ""),
                endereco=endereco or c.get("endereco", ""),
                cep=cep or c.get("cep", ""),
                cidade=cidade or c.get("cidade", ""),
                estado=estado or c.get("estado", ""),
                loja=(loja_ent if not c.get("loja") else None),
            )
        else:
            inserir_contato(
                nome=nome,
                tipo="Cliente",
                telefone=telefone,
                email=email,
                preferencia="Ambos",
                cpfcnpj=cpfcnpj,
                endereco=endereco,
                cep=cep,
                cidade=cidade,
                estado=estado,
                loja=loja_ent,
            )
    except Exception as e:
        logger.warning(f"Erro ao sincronizar contato do cliente: {e}")


def _lojas_escopo_veiculos(user: dict | None) -> list[str] | None:
    """Retorna lojas autorizadas para listagem de modelos de veículos (None = todas)."""
    u = user or {}
    nivel = u.get("nivel", "")
    if nivel in ("admin", "admin-operacional"):
        return None
    if nivel == "entrega-tecnica":
        loja_u = (u.get("loja") or "").strip().upper()
        return [loja_u] if loja_u else []
    if nivel in ("consultor", "acessorio", "vendedor"):
        lojas_u = u.get("lojas")
        if lojas_u is None:
            return None if nivel in ("consultor", "acessorio") else []
        return [str(l).strip().upper() for l in lojas_u if str(l or "").strip()]
    return []


def _listar_veiculos_disco(lojas_alvo: list[str] | None, upper: bool = False) -> list[str]:
    """Lê subpastas de veículos do disco para as lojas especificadas (ou todas se None)."""
    nomes: set[str] = set()
    if lojas_alvo is not None:
        for loja_nome in lojas_alvo:
            if not validar_nome_segmento(loja_nome):
                continue
            pasta = caminho_seguro(PASTA_ARQ, loja_nome)
            if pasta and _os.path.isdir(pasta):
                with _os.scandir(pasta) as it:
                    for f in it:
                        if f.is_dir():
                            nomes.add(f.name.upper() if upper else f.name)
        return sorted(nomes)

    if _os.path.exists(PASTA_ARQ):
        with _os.scandir(PASTA_ARQ) as it_arq:
            for entrada in it_arq:
                if not entrada.is_dir():
                    continue
                with _os.scandir(entrada.path) as it_ent:
                    tem_tpl = any(
                        f.is_file() and eh_template_suportado(f.name)
                        for f in it_ent
                    )
                if tem_tpl:
                    nomes.add(entrada.name.upper() if upper else entrada.name)
                else:
                    with _os.scandir(entrada.path) as it_v:
                        for v in it_v:
                            if v.is_dir():
                                nomes.add(v.name.upper() if upper else v.name)
    return sorted(nomes)


def _autorizar_agendamento_ou_edicao(
    user: dict | None,
    modo: str = "criar",
    reg: dict | None = None,
    loja_alvo: str | None = None,
) -> tuple[bool, str]:
    """Autoriza criação/edição direta de entregas (inclui vendedor quando habilitado na loja)."""
    u = user or {}
    perms = u.get("perms") or []
    nivel = u.get("nivel", "")
    loja_up = (loja_alvo or "").strip().upper()

    if modo == "criar":
        if "criar_entrega" in perms:
            return True, ""
        if nivel == "vendedor":
            lojas_hab = lojas_vendedor_pode_agendar(u)
            if not lojas_hab:
                return False, "Agendamento direto por vendedores não está habilitado para sua loja."
            if loja_up and loja_up not in lojas_hab:
                return False, "Agendamento direto por vendedores não está habilitado para a loja selecionada."
            return True, ""
        return False, "Sem permissão: criar_entrega"

    if modo == "editar":
        if not reg:
            return False, "Não encontrado"
        if not autorizar_acesso_entrega(reg, u):
            return False, "Acesso negado a esta entrega"
        if "editar_entrega" in perms:
            return True, ""
        if nivel == "vendedor":
            loja_ent = (reg.get("loja") or "").strip().upper()
            lojas_hab = lojas_vendedor_pode_agendar(u)
            if not loja_ent or loja_ent not in lojas_hab:
                return False, "Edição direta por vendedores não está habilitada para a loja desta entrega."
            if loja_up and loja_up != loja_ent and loja_up not in lojas_hab:
                return False, "Agendamento direto por vendedores não está habilitado para a loja selecionada."
            status_ent = (reg.get("status") or "").strip().lower()
            if status_ent == "entregue" or status_ent != "agendado":
                return False, "Entregas já concluídas (ou fora de agendamento) não podem ser alteradas pelo vendedor."
            return True, ""
        return False, "Sem permissão: editar_entrega"

    return False, "Modo inválido"


@entregas_bp.get("/api/veiculos")
@login_required
def api_veiculos():
    """Lê subpastas de veículos do disco — reflete edições feitas no Explorer."""
    user = get_current_user() or {}
    loja_param = (request.args.get("loja") or "").strip().upper()
    escopo = _lojas_escopo_veiculos(user)

    if loja_param:
        if not validar_nome_segmento(loja_param):
            return jsonify([]), 400
        if escopo is not None and loja_param not in escopo:
            return jsonify([]), 403
        return jsonify(_listar_veiculos_disco([loja_param], upper=False))

    return jsonify(_listar_veiculos_disco(escopo, upper=False))


@entregas_bp.get("/api/vendedores-disponiveis")
@login_required
def api_vendedores_disponiveis():
    """Retorna vendedores (com conta + temporários da loja) para o formulário de entrega."""
    from services.auth import get_vendedores_disponiveis_para
    user = get_current_user() or {}
    nivel = user.get("nivel", "vendedor")
    nome = user.get("nome", "")
    if nivel in ("admin", "admin-operacional", "consultor"):
        loja = (request.args.get("loja") or "").strip()
    elif nivel == "entrega-tecnica":
        loja = (user.get("loja") or "").strip()
    else:
        loja = ""
    return jsonify(get_vendedores_disponiveis_para(nivel, nome, loja=loja))


@entregas_bp.get("/api/vendedores-temporarios")
@perm_required("criar_vendedor")
def api_vendedores_temporarios():
    """Lista vendedores temporários (sem conta ativa) presentes nas entregas e contas de destino."""
    from services.auth import listar_contas_vendedores
    from services.database import get_vendedores_com_contagem

    user = get_current_user() or {}
    nivel = user.get("nivel", "")
    if nivel in ("admin", "admin-operacional"):
        loja_escopo = (request.args.get("loja") or "").strip().upper() or None
    elif nivel == "entrega-tecnica":
        loja_escopo = (user.get("loja") or "").strip().upper()
        if not loja_escopo:
            return jsonify({"temporarios": [], "contas": []})
    else:
        return jsonify({"ok": False, "msg": "Sem permissão."}), 403

    contagens = get_vendedores_com_contagem(loja_filtro=loja_escopo)
    with get_db_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT UPPER(TRIM(nome)) FROM usuarios WHERE ativo=1")
        nomes_contas = {row[0] for row in cur.fetchall() if row[0]}

    temporarios = [
        {"nome": nome_v, "total": total}
        for nome_v, total in contagens
        if nome_v not in nomes_contas
    ]
    contas = listar_contas_vendedores(loja_filtro=loja_escopo)
    return jsonify({"temporarios": temporarios, "contas": contas})


@entregas_bp.post("/api/vendedores-temporarios/migrar")
@perm_required("criar_vendedor")
def api_migrar_vendedores_temporarios():
    """Migra entregas de vendedores temporários para uma conta de usuário oficial."""
    from services.auth import buscar_usuario, usuario_pertence_a_loja_id
    from services.database import mesclar_vendedor

    body = request.get_json(silent=True) or {}
    origens = body.get("origens")
    if not isinstance(origens, list) or not [o for o in origens if str(o or "").strip()]:
        return jsonify({"ok": False, "msg": "Selecione ao menos um vendedor temporário."}), 400

    try:
        destino_id = int(body.get("destino_usuario_id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "msg": "Selecione o vendedor com conta de destino."}), 400

    destino = buscar_usuario(destino_id)
    if not destino or not destino.get("ativo"):
        return jsonify({"ok": False, "msg": "Conta de vendedor de destino não encontrada ou inativa."}), 404
    if destino.get("nivel") not in ("vendedor", "entrega-tecnica", "consultor"):
        return jsonify({"ok": False, "msg": "Conta de destino inválida para atribuição de vendas."}), 400

    user = get_current_user() or {}
    nivel = user.get("nivel", "")
    if nivel == "entrega-tecnica":
        loja_escopo = (user.get("loja") or "").strip().upper()
        if not loja_escopo:
            return jsonify({"ok": False, "msg": "Usuário sem loja vinculada."}), 403
        if not usuario_pertence_a_loja_id(
            destino["id"], destino.get("nivel", ""), destino.get("loja", ""), loja_escopo
        ):
            return jsonify({"ok": False, "msg": "Acesso negado: conta de destino pertence a outra loja."}), 403
    elif nivel in ("admin", "admin-operacional"):
        loja_escopo = (body.get("loja") or "").strip().upper() or None
    else:
        return jsonify({"ok": False, "msg": "Sem permissão."}), 403

    origens_limpas = [str(o).strip() for o in origens if str(o or "").strip()]
    atualizados = mesclar_vendedor(origens_limpas, destino["nome"], loja_filtro=loja_escopo)
    return jsonify({
        "ok": True,
        "atualizados": atualizados,
        "destino": destino["nome"].strip().upper(),
    })


# ── Páginas ───────────────────────────────────────────────────────────

def _lojas_visiveis_ui() -> list[str]:
    """Retorna lojas disponíveis para dropdown de filtro na UI conforme o perfil."""
    user = get_current_user() or {}
    nivel = user.get("nivel", "")
    if nivel in ("admin", "admin-operacional"):
        from services.database import get_lojas_disponiveis
        return get_lojas_disponiveis()
    if nivel in ("consultor", "acessorio"):
        lojas_user = user.get("lojas")
        if lojas_user is None:
            from services.database import get_lojas_disponiveis
            return get_lojas_disponiveis()
        return list(lojas_user)
    return []


@entregas_bp.get("/")
@login_required
def lista():
    user = get_current_user() or {}
    nivel = user.get("nivel", "")
    lojas_vendedor_hab = lojas_vendedor_pode_agendar(user) if nivel == "vendedor" else []
    escopo_veiculos = (
        lojas_vendedor_hab
        if (nivel == "vendedor" and lojas_vendedor_hab)
        else _lojas_escopo_veiculos(user)
    )
    veiculos = _listar_veiculos_disco(escopo_veiculos, upper=True)
    horarios = [f"{h:02d}:{m:02d}" for h in range(8, 19) for m in (0, 30)]
    estados  = ["RJ","AL","AP","AM","BA","CE","DF","ES","GO","MA","MT","MS",
                "MG","PA","PB","PR","PE","PI","AC","RN","RS","RO","RR","SC",
                "SP","SE","TO"]
    lojas = _lojas_visiveis_ui()
    from services.database import obter_tipos_proposta_existentes
    return render_template("entregas/lista.html",
                           veiculos=veiculos,
                           horarios=horarios,
                           estados=estados,
                           lojas=lojas,
                           tipos_proposta=obter_tipos_proposta_existentes(),
                           vendedor_pode_agendar=len(lojas_vendedor_hab) > 0,
                           lojas_vendedor_agendar=lojas_vendedor_hab)


@entregas_bp.get("/entregues")
@login_required
def entregues():
    user = get_current_user() or {}
    return render_template(
        "entregues/lista.html",
        lojas=_lojas_visiveis_ui(),
        usuario_telefone=user.get("telefone", ""),
    )


# ── API JSON ──────────────────────────────────────────────────────────

@entregas_bp.get("/api/")
@login_required
def api_listar():
    status      = request.args.get("status", "agendado")
    data_filtro = request.args.get("data")
    termo       = request.args.get("q")

    # Convert YYYY-MM-DD → DD/MM/YYYY (input[type=date] sends ISO format)
    if data_filtro and "-" in data_filtro:
        data_filtro = converter_data_iso_para_br(data_filtro)

    limit_raw = request.args.get("limit")
    limit = None
    offset = 0
    if limit_raw is not None and str(limit_raw).strip() != "":
        try:
            limit = max(1, min(int(limit_raw), 1000))
            offset = max(0, int(request.args.get("offset", 0) or 0))
        except (TypeError, ValueError):
            return jsonify({"ok": False, "msg": "Parâmetro limit/offset inválido."}), 400

    escopo = resolver_escopo_usuario(get_current_user(), request.args.get("loja"))
    if escopo["vazio"]:
        return jsonify([])

    rows = buscar_entregas(
        status=status, data_filtro=data_filtro,
        termo_busca=termo,
        nome_usuario=escopo["nome_usuario"],
        loja_filtro=escopo["loja_filtro"],
        ordenar_desc=(status == "entregue"),
        limit=limit,
        offset=offset,
    )

    extra_map = {}
    digital_map = {}
    if rows:
        ids_rows = [r[0] for r in rows]
        try:
            extra_map = buscar_campos_extras_entregas(ids_rows)
        except Exception as e:
            logger.warning(f"Erro ao buscar campos extras: {e}")
        try:
            digital_map = buscar_resumo_entregas_digitais(ids_rows)
        except Exception as e:
            logger.warning(f"Erro ao buscar resumo entrega digital: {e}")

    ret = []
    for r in rows:
        eid = r[0]
        extra = extra_map.get(eid, {
            "fordpass": 0, "revisao": 0, "pendencias": "", "sales": 0,
            "pend_financeiro": 0, "pend_oficina": 0, "acessorios": "", "acessorios_ok": 0,
            "forms_enviado": 0,
        })
        dig = digital_map.get(eid, {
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
        ret.append({
            "id":      r[0],
            "hora":    r[1],
            "data":    r[2],
            "veiculo": r[3],
            "cliente": r[4],
            "chassi":  r[5],
            "vendedor": r[6],
            "status":  r[7],
            "loja":    r[8],
            "fordpass": extra["fordpass"],
            "revisao": extra["revisao"],
            "pendencias": extra["pendencias"],
            "sales": extra["sales"],
            "pend_financeiro": extra["pend_financeiro"],
            "pend_oficina": extra["pend_oficina"],
            "acessorios": extra.get("acessorios", ""),
            "acessorios_ok": extra.get("acessorios_ok", 0),
            "forms_enviado": extra.get("forms_enviado", 0),
            "entrega_digital": dig,
        })
    return jsonify(ret)


@entregas_bp.get("/api/<int:id>")
@login_required
def api_get(id):
    dados = buscar_registro_completo(id)
    if not dados:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
        
    vendedor_nome = (dados.get("vendedor") or "").strip()
    vendedor_telefone, vendedor_email = ("", "")
    if vendedor_nome:
        try:
            vendedor_telefone, vendedor_email = buscar_contato_vendedor(vendedor_nome)
        except Exception:
            pass
            
    dados["vendedor_telefone"] = vendedor_telefone
    dados["vendedor_email"] = vendedor_email
    return jsonify(dados)


@entregas_bp.post("/api/")
@login_required
def api_criar():
    dados = request.get_json() or {}
    user = get_current_user() or {}
    nivel = user.get("nivel", "vendedor")
    nome_u = user.get("nome", "")
    loja_u = user.get("loja", "")
    loja_req = (dados.get("loja") or "").strip().upper()

    ok_perm, msg_perm = _autorizar_agendamento_ou_edicao(user, modo="criar", loja_alvo=loja_req or None)
    if not ok_perm:
        return jsonify({"ok": False, "msg": msg_perm}), 403

    # Vendedor só pode criar com seu próprio nome, em loja autorizada/habilitada e como agendado
    if nivel == "vendedor":
        dados["vendedor"] = nome_u.upper()
        lojas_hab = lojas_vendedor_pode_agendar(user)
        dados["loja"] = loja_req if loja_req in lojas_hab else lojas_hab[0]
        dados["status_alvo"] = "agendado"
    else:
        # Stampa a loja do criador na entrega
        dados.setdefault("loja", loja_u)

    # Stampa o gerente responsável para isolar visibilidade
    if nivel == "entrega-tecnica":
        dados["gerente"] = nome_u
    elif nivel == "vendedor":
        from services.auth import get_gerentes_do_vendedor
        gerentes = get_gerentes_do_vendedor(nome_u)
        dados["gerente"] = gerentes[0] if gerentes else ""
    _upper_campos(dados)

    status_alvo = "agendado" if nivel == "vendedor" else dados.get("status_alvo", "agendado")
    ok, msg = salvar_entrega(dados, modo="novo", status_alvo=status_alvo)
    if not ok and msg.startswith("DUPLICADO:"):
        id_dup = int(msg.split(":")[1])
        return jsonify({"ok": False, "msg": "DUPLICADO", "id_existente": id_dup}), 409
    if ok:
        _sincronizar_contato(dados)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@entregas_bp.post("/api/extrair-pdf")
@entregas_bp.post("/api/extrair-documento")
@login_required
def api_extrair_pdf():
    """Extrai dados de NF-e (arquivo PDF/XML ou XML colado) ou Proposta Comercial."""
    body = request.get_json(silent=True) or {}
    xml_raw = (
        body.get("xml_texto")
        or body.get("xml")
        or request.form.get("xml_texto")
        or request.form.get("xml")
        or ""
    ).strip()

    user = get_current_user() or {}
    loja_req = (body.get("loja") or request.form.get("loja") or "").strip()
    ok_perm, msg_perm = _autorizar_agendamento_ou_edicao(user, modo="criar", loja_alvo=loja_req or None)
    if not ok_perm:
        return jsonify({"ok": False, "erro": msg_perm, "msg": msg_perm}), 403

    if user.get("nivel") == "vendedor":
        lojas_hab = lojas_vendedor_pode_agendar(user)
        loja = (loja_req.upper() if loja_req else lojas_hab[0]) or None
    else:
        loja = (
            loja_req
            or user.get("loja")
            or session.get("loja")
            or ""
        ).strip() or None

    origem = "pdf"
    if xml_raw:
        if len(xml_raw.encode("utf-8", errors="ignore")) > 5 * 1024 * 1024:
            return jsonify({"ok": False, "erro": "XML muito grande (máx. 5 MB)."}), 400
        from services.nfe_xml_extractor import extract_data_from_nfe_xml
        extraido = extract_data_from_nfe_xml(xml_raw, loja=loja)
        origem = "xml"
    else:
        if "file" not in request.files:
            return jsonify({"ok": False, "erro": "Envie um arquivo PDF/XML de NF-e ou cole o conteúdo XML."}), 400

        file = request.files["file"]
        nome_arq = (file.filename or "").lower().strip()
        conteudo = file.read()
        if len(conteudo) > 15 * 1024 * 1024:
            return jsonify({"ok": False, "erro": "Arquivo muito grande (máx. 15 MB)."}), 400

        if nome_arq.endswith(".xml"):
            from services.nfe_xml_extractor import extract_data_from_nfe_xml
            extraido = extract_data_from_nfe_xml(conteudo, loja=loja)
            origem = "xml"
        elif nome_arq.endswith(".pdf"):
            from services.pdf_extractor import extract_data_from_pdf
            extraido = extract_data_from_pdf(conteudo, loja=loja)
            origem = "pdf"
        else:
            return jsonify({"ok": False, "erro": "Formato não suportado. Envie um arquivo .pdf ou .xml."}), 400

    if "erro" in extraido:
        if extraido["erro"] == "scanned":
            erro_msg = (
                "⚠️ O arquivo enviado é uma imagem/foto escaneada e não possui texto digital legível. "
                "Por favor, faça upload de um PDF digital legível, envie o arquivo XML ou cole o XML manualmente."
            )
        else:
            erro_msg = extraido["erro"]
        return jsonify({"ok": False, "erro": erro_msg, "campos": {}}), 422

    _CAMPOS_VALIDOS = (
        "nome", "cpfcnpj", "veiculo", "veiculo_bruto", "proposta",
        "telefone", "email", "chassi", "cor", "endereco", "cep",
        "cidade", "estado", "vendedor", "emplacamento", "acessorios",
        "tipo_proposta",
    )
    campos = {
        k: v for k, v in extraido.items()
        if k in _CAMPOS_VALIDOS and (v or v == 0) and v != ""
    }
    if not campos:
        return jsonify({"ok": False, "erro": f"Nenhum campo reconhecido no {origem.upper()}.", "campos": {}}), 422

    return jsonify({"ok": True, "origem": origem, "campos": campos})


@entregas_bp.post("/api/<int:id>/sobrescrever")
@login_required
def api_sobrescrever(id):
    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    user = get_current_user() or {}
    ok_perm, msg_perm = _autorizar_agendamento_ou_edicao(user, modo="editar", reg=reg)
    if not ok_perm:
        return jsonify({"ok": False, "msg": msg_perm}), 403
    dados = request.get_json() or {}
    if user.get("nivel") == "vendedor":
        dados["vendedor"] = (user.get("nome") or "").upper()
        dados["loja"] = (reg.get("loja") or "").strip().upper()
        dados.pop("status_alvo", None)
        dados.pop("status", None)
    _upper_campos(dados)
    ok, msg = atualizar_entrega_existente(dados, id)
    return jsonify({"ok": ok, "msg": msg})


@entregas_bp.put("/api/<int:id>")
@login_required
def api_editar(id):
    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    user = get_current_user() or {}
    dados = request.get_json() or {}
    loja_req = (dados.get("loja") or "").strip().upper() or None
    ok_perm, msg_perm = _autorizar_agendamento_ou_edicao(user, modo="editar", reg=reg, loja_alvo=loja_req)
    if not ok_perm:
        return jsonify({"ok": False, "msg": msg_perm}), 403
    if user.get("nivel") == "vendedor":
        dados["vendedor"] = (user.get("nome") or "").upper()
        lojas_hab = lojas_vendedor_pode_agendar(user)
        dados["loja"] = loja_req if (loja_req and loja_req in lojas_hab) else (reg.get("loja") or "").strip().upper()
        dados.pop("status_alvo", None)
        dados.pop("status", None)
    _upper_campos(dados)
    ok, msg = salvar_entrega(dados, modo="editar", id_registro=id)
    if ok:
        _sincronizar_contato(dados)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@entregas_bp.delete("/api/<int:id>")
@perm_required("excluir_entrega")
def api_excluir(id):
    reg    = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(reg, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
    chassi = reg.get("chassi", "")
    ok     = excluir_entrega(id, chassi)
    return jsonify({"ok": ok})


@entregas_bp.post("/api/<int:id>/entregar")
@perm_required("entregar_veiculo")
def api_entregar(id):
    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(reg, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
    ok = mudar_status_entrega(id, "entregue")
    return jsonify({"ok": ok})


@entregas_bp.post("/api/<int:id>/retornar")
@perm_required("editar_entrega")
def api_retornar(id):
    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(reg, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
    ok = mudar_status_entrega(id, "agendado")
    return jsonify({"ok": ok})


@entregas_bp.post("/api/enviar-forms")
@perm_required("enviar_forms")
def api_enviar_forms():
    """Envia uma ou mais entregas diretamente para o Google Forms da loja."""
    body = request.get_json(silent=True) or {}
    raw_ids = body.get("ids")
    if raw_ids is None and body.get("id") is not None:
        raw_ids = [body.get("id")]
    if not isinstance(raw_ids, list) or not raw_ids:
        return jsonify({"ok": False, "msg": "Informe ao menos uma entrega para envio."}), 400

    ids_validos: list[int] = []
    for item in raw_ids:
        try:
            eid = int(item)
        except (TypeError, ValueError):
            return jsonify({"ok": False, "msg": "ID de entrega inválido."}), 400
        if eid not in ids_validos:
            ids_validos.append(eid)
    if len(ids_validos) > 40:
        return jsonify({"ok": False, "msg": "Envie no máximo 40 entregas por lote."}), 400

    user = get_current_user()
    lojas_lote: set[str] = set()
    for eid in ids_validos:
        reg = buscar_registro_completo(eid)
        if not reg:
            return jsonify({"ok": False, "msg": f"Entrega #{eid} não encontrada."}), 404
        if not autorizar_acesso_entrega(reg, user):
            return jsonify({"ok": False, "msg": f"Acesso negado à entrega #{eid}."}), 403
        if reg.get("loja"):
            lojas_lote.add(reg["loja"].strip())

    entregador = (body.get("entregador") or (user or {}).get("nome") or "").strip()
    if not entregador:
        return jsonify({"ok": False, "msg": "Informe o nome do responsável pela entrega."}), 400
    telefone_entregador = (body.get("telefone_entregador") or (user or {}).get("telefone") or "").strip()

    _OPCOES_PERMITIDAS = (
        "genero",
        "teste_drive",
        "recomendaria",
        "status_entrega_forms",
        "nota_1",
        "nota_2",
        "nota_4",
        "observacoes_forms",
    )
    opcoes = {}
    for k in _OPCOES_PERMITIDAS:
        if k in body and body[k] is not None:
            opcoes[k] = str(body[k]).strip() if k != "observacoes_forms" else str(body[k])

    from services.forms_sender import enviar_lote

    assincrono = bool(body.get("assincrono")) or (
        str(request.args.get("async", "")).strip().lower() in ("1", "true", "sim")
    )
    if assincrono:
        from services.task_queue import enfileirar_tarefa

        user_id = (user or {}).get("id")
        user_nome = (user or {}).get("nome") or "Sistema"
        loja_job = next(iter(lojas_lote)) if len(lojas_lote) == 1 else ""
        ids_copia = list(ids_validos)
        opcoes_copia = dict(opcoes)

        def _exec_forms():
            return enviar_lote(
                ids_copia,
                loja="",
                entregador=entregador,
                telefone_entregador=telefone_entregador,
                opcoes=opcoes_copia,
            )

        job_id = enfileirar_tarefa(
            "google_forms_lote",
            _exec_forms,
            max_tentativas=1,
            backoff_segundos=0.0,
            criado_por=user_nome,
            usuario_id=user_id,
            loja=loja_job,
            entrega_id=ids_copia[0] if len(ids_copia) == 1 else None,
            resumo=f"Envio Forms em lote ({len(ids_copia)} entrega(s))",
        )
        return jsonify({
            "ok": True,
            "queued": True,
            "job_id": job_id,
            "status_url": f"/api/v1/jobs/{job_id}",
            "total_enfileirado": len(ids_copia),
            "msg": f"Envio de {len(ids_copia)} entrega(s) para o Google Forms enfileirado em segundo plano.",
        }), 202

    res = enviar_lote(
        ids_validos,
        loja="",
        entregador=entregador,
        telefone_entregador=telefone_entregador,
        opcoes=opcoes,
    )
    ok_geral = res["erros"] == 0 and res["sucessos"] > 0
    return jsonify({"ok": ok_geral, **res}), (200 if res["sucessos"] > 0 else 502)


@entregas_bp.get("/api/exportar")
@perm_required("exportar_dados")
def api_exportar():
    """Retorna CSV dos IDs solicitados."""
    import csv, io
    ids_raw = request.args.get("ids", "")
    if not ids_raw:
        return jsonify({"ok": False, "msg": "IDs não informados"}), 400

    ids = [int(x) for x in ids_raw.split(",") if x.strip().isdigit()]
    if not ids:
        return jsonify({"ok": False, "msg": "Nenhum ID válido informado"}), 400

    with get_db_conn() as conn:
        cur = conn.cursor()
        ph  = ",".join("?" for _ in ids)
        cur.execute(f"SELECT * FROM entregas WHERE id IN ({ph})", ids)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()

    user = get_current_user()
    idx_loja = cols.index("loja") if "loja" in cols else None
    idx_vend = cols.index("vendedor") if "vendedor" in cols else None
    rows = [
        r for r in rows
        if autorizar_acesso_entrega({
            "loja": r[idx_loja] if idx_loja is not None else "",
            "vendedor": r[idx_vend] if idx_vend is not None else "",
        }, user)
    ]

    buf = io.StringIO()
    w   = csv.writer(buf, delimiter=";")
    w.writerow(cols)
    w.writerows(rows)
    buf.seek(0)

    from flask import Response
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=exportacao.csv"}
    )


@entregas_bp.put("/api/<int:id>/campo")
@login_required
def api_atualizar_campo(id):
    user = get_current_user()
    perms = set(user.get("perms", [])) if user else set()
    dados = request.get_json() or {}
    campo = dados.get("campo")
    valor = dados.get("valor")
    if not campo:
        return jsonify({"ok": False, "msg": "Campo não informado"}), 400

    from services.database import atualizar_campo_entrega, _CAMPOS_INLINE
    if campo not in _CAMPOS_INLINE:
        return jsonify({"ok": False, "msg": f"Campo '{campo}' não é editável inline."}), 400

    if campo in ("acessorios", "acessorios_ok"):
        if "editar_acessorios" not in perms and "editar_entrega" not in perms:
            return jsonify({"ok": False, "msg": "Sem permissão: editar_acessorios"}), 403
        if campo == "acessorios":
            valor = str(valor or "").strip().upper()
        else:
            valor = 1 if valor in (1, True, "1", "true", "True") else 0
    elif "editar_entrega" not in perms:
        return jsonify({"ok": False, "msg": "Sem permissão: editar_entrega"}), 403

    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(reg, user):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403

    ok = atualizar_campo_entrega(id, campo, valor)
    return jsonify({"ok": ok})


@entregas_bp.post("/api/<int:id>/resolver")
@perm_required("editar_entrega")
def api_resolver_pendencias(id):
    reg = buscar_registro_completo(id)
    if not reg:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not autorizar_acesso_entrega(reg, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403
    from services.database import resolver_pendencias_entrega
    ok = resolver_pendencias_entrega(id)
    return jsonify({"ok": ok})


@entregas_bp.get("/revisoes")
@login_required
def revisoes():
    return render_template("entregas/revisoes.html", lojas=_lojas_visiveis_ui())


def _filtrar_rows_por_escopo(rows: list[dict], loja_param: str | None = None) -> list[dict]:
    escopo = resolver_escopo_usuario(get_current_user(), loja_param)
    if escopo["vazio"]:
        return []
    if escopo["nome_usuario"]:
        nome_up = escopo["nome_usuario"].strip().upper()
        return [r for r in rows if (r.get("vendedor") or "").strip().upper() == nome_up]
    lf = escopo["loja_filtro"]
    if lf is None:
        return rows
    if isinstance(lf, (list, tuple, set)):
        lojas_set = {str(x).strip().upper() for x in lf if str(x).strip()}
        return [r for r in rows if (r.get("loja") or "").strip().upper() in lojas_set]
    lp = str(lf).strip().upper()
    return [r for r in rows if (r.get("loja") or "").strip().upper() == lp]


@entregas_bp.get("/api/revisoes-pendentes")
@login_required
def api_revisoes_pendentes():
    from services.database import get_revisoes_pendentes
    return jsonify(_filtrar_rows_por_escopo(get_revisoes_pendentes(), request.args.get("loja")))


@entregas_bp.get("/pendencias")
@login_required
def pendencias():
    return render_template("entregas/pendencias.html", lojas=_lojas_visiveis_ui())


@entregas_bp.get("/api/pendencias-entregues")
@login_required
def api_pendencias_entregues():
    from services.database import get_pendencias_entregues
    return jsonify(_filtrar_rows_por_escopo(get_pendencias_entregues(), request.args.get("loja")))


@entregas_bp.get("/api/pendencias-exportar")
@login_required
def api_pendencias_exportar():
    import csv, io
    from services.database import get_pendencias_entregues
    rows = _filtrar_rows_por_escopo(get_pendencias_entregues(), request.args.get("loja"))
        
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["ID", "Data", "Hora", "Veiculo", "Cliente", "Chassi", "Vendedor", "Pendencias"])
    for r in rows:
        w.writerow([
            r.get("id"), r.get("data_entrega"), r.get("hora"), r.get("veiculo"),
            r.get("nome"), r.get("chassi"), r.get("vendedor"), r.get("pendencias")
        ])
    buf.seek(0)
    
    from flask import Response
    return Response(
        buf.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": "attachment; filename=relatorio_pendencias.csv"}
    )


@entregas_bp.get("/relatorio-impressao")
@login_required
def relatorio_impressao():
    from services.database import get_pendencias_entregues
    loja_param = request.args.get("loja")
    rows = _filtrar_rows_por_escopo(get_pendencias_entregues(), loja_param)
    loja = session.get("loja", "")

    from datetime import datetime
    data_geracao = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    return render_template("entregas/relatorio_pendencias.html", rows=rows, data_geracao=data_geracao, loja_selecionada=loja_param or loja or "Todas")