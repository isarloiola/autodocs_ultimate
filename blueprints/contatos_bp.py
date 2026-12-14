"""blueprints/contatos_bp.py — CRUD de contatos e templates de mensagem"""
import logging
import secrets
from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import login_required, perm_required
from core.security import get_current_user
from services.auth import (
    buscar_usuarios_para_autocomplete,
    listar_nomes_vendedores_usuarios,
    buscar_gerentes_por_loja,
    buscar_vendedores_externos,
)
from services.contacts_db import (
    listar_contatos, buscar_contato, buscar_contato_com_lojas,
    contato_pertence_as_lojas, inserir_contato,
    atualizar_contato, excluir_contato,
    listar_templates, salvar_template, excluir_template,
    importar_vendedores_existentes,
)

logger = logging.getLogger("autodocs.contatos")

contatos_bp = Blueprint("contatos", __name__, url_prefix="/contatos")

TIPOS_CONTATO = ["Cliente", "Vendedor", "Consultor", "Entrega Técnica", "Outro"]
PREFS_CONTATO = ["WhatsApp", "Email", "Ambos"]


def _lojas_escopo_contatos(user: dict | None = None) -> list[str] | None:
    """Retorna lista de lojas autorizadas em UPPER (ou None para acesso global)."""
    u = user if user is not None else (get_current_user() or {})
    nivel = (u.get("nivel") or session.get("nivel") or "").strip()
    if nivel in ("admin", "admin-operacional"):
        return None
    if nivel == "entrega-tecnica":
        loja_u = (u.get("loja") or session.get("loja") or "").strip().upper()
        return [loja_u] if loja_u else []
    lojas_u = u.get("lojas")
    if lojas_u is None:
        return None if nivel in ("consultor", "acessorio") else []
    return [str(l).strip().upper() for l in lojas_u if str(l or "").strip()]


def _ctx_escopo_contatos() -> tuple[dict, str, list[str] | None]:
    user = get_current_user() or {}
    nivel = (user.get("nivel") or session.get("nivel") or "").strip()
    return user, nivel, _lojas_escopo_contatos(user)


@contatos_bp.get("/")
@perm_required("gerenciar_contatos")
def lista():
    return render_template("contatos/lista.html",
                           tipos=TIPOS_CONTATO,
                           preferencias=PREFS_CONTATO)


@contatos_bp.get("/api/buscar")
@login_required
def api_buscar():
    """Busca leve de contatos — acessível a usuários logados dentro do seu escopo de lojas."""
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify([])

    _, _, lojas_escopo = _ctx_escopo_contatos()
    contatos = listar_contatos(termo=q, lojas=lojas_escopo)
    nomes_existentes = {c["nome"].strip().upper() for c in contatos}

    usuarios_list = []
    try:
        for u in buscar_usuarios_para_autocomplete(q, lojas=lojas_escopo):
            if u["nome"].strip().upper() not in nomes_existentes:
                usuarios_list.append(u)
    except Exception as e:
        logger.warning(f"Erro ao buscar usuários para autocomplete: {e}")

    return jsonify(contatos + usuarios_list)


@contatos_bp.get("/api/")
@perm_required("gerenciar_contatos")
def api_listar():
    tipo  = request.args.get("tipo")
    termo = request.args.get("q")
    _, _, lojas_escopo = _ctx_escopo_contatos()
    loja_q = (request.args.get("loja") or "").strip().upper()
    lojas_filtro = [loja_q] if (lojas_escopo is None and loja_q) else lojas_escopo
    contatos = listar_contatos(tipo, termo, lojas=lojas_filtro)

    # Busca nomes de todos os usuários com nível 'vendedor' para identificar órfãos
    nomes_usuarios = set()
    try:
        nomes_usuarios = listar_nomes_vendedores_usuarios()
    except Exception as e:
        logger.warning(f"Erro ao listar nomes de usuários para detecção de órfãos: {e}")

    for c in contatos:
        if c["tipo"] == "Vendedor":
            c["tem_usuario"] = c["nome"].upper() in nomes_usuarios
        else:
            c["tem_usuario"] = True

    return jsonify(contatos)


@contatos_bp.get("/api/lojas")
@login_required
def api_lojas():
    """Retorna todas as lojas conhecidas no sistema."""
    from services.database import get_lojas_disponiveis
    from services.auth import get_todas_lojas_gerentes
    lojas = set(get_lojas_disponiveis()) | set(get_todas_lojas_gerentes())
    return jsonify(sorted(list(lojas)))


@contatos_bp.post("/api/<int:id>/criar-usuario")
@perm_required("gerenciar_contatos")
def api_criar_usuario(id):
    """Cria rapidamente um usuário Vendedor a partir de um contato do tipo Vendedor."""
    user, nivel_criador, lojas_escopo = _ctx_escopo_contatos()
    c = buscar_contato_com_lojas(id)
    if not c or c["tipo"] != "Vendedor":
        return jsonify({"ok": False, "msg": "Contato não encontrado ou não é do tipo Vendedor."}), 404
    if not contato_pertence_as_lojas(c, lojas_escopo):
        return jsonify({"ok": False, "msg": "Sem permissão para acessar contato de outra loja."}), 403

    dados = request.get_json() or {}
    login = (dados.get("login") or "").strip()
    senha = (dados.get("senha") or "").strip()
    loja  = (dados.get("loja") or "").strip()

    if not login or not senha:
        return jsonify({"ok": False, "msg": "Preencha login e senha."}), 400

    # Validar lógica do cargo logado:
    # Se for entrega-tecnica, herda a loja da sessão.
    # Se for admin/admin-operacional, usa a loja do payload.
    id_criador = user.get("id") or session.get("usuario_id")

    if nivel_criador == "entrega-tecnica":
        loja = user.get("loja") or session.get("loja", "")
        gerente_ids = [id_criador]
    elif nivel_criador in ("admin", "admin-operacional"):
        g_loja = buscar_gerentes_por_loja(loja)
        gerente_ids = g_loja if g_loja else [id_criador]
    else:
        return jsonify({"ok": False, "msg": "Apenas Administrador e Entrega Técnica podem criar usuários."}), 403

    from services.auth import criar_usuario
    ok, msg = criar_usuario(
        nome=c["nome"],
        login=login,
        senha=senha,
        nivel="vendedor",
        criado_por=id_criador,
        gerente_ids=gerente_ids,
        loja=loja,
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@contatos_bp.get("/api/<int:id>")
@perm_required("gerenciar_contatos")
def api_get(id):
    _, _, lojas_escopo = _ctx_escopo_contatos()
    c = buscar_contato_com_lojas(id)
    if not c:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    if not contato_pertence_as_lojas(c, lojas_escopo):
        return jsonify({"ok": False, "msg": "Sem permissão para acessar contato de outra loja."}), 403
    return jsonify(c)


@contatos_bp.post("/api/")
@perm_required("gerenciar_contatos")
def api_criar():
    d = request.get_json() or {}
    _, nivel, lojas_escopo = _ctx_escopo_contatos()
    if nivel == "entrega-tecnica":
        tipo = "Cliente"
        loja = lojas_escopo[0] if lojas_escopo else ""
    else:
        tipo = d.get("tipo", "Outro")
        loja = (d.get("loja") or "").strip().upper()

    id_ = inserir_contato(
        nome=d.get("nome", ""),
        tipo=tipo,
        telefone=d.get("telefone", ""),
        email=d.get("email", ""),
        preferencia=d.get("preferencia", "Ambos"),
        observacoes=d.get("observacoes", ""),
        cpfcnpj=d.get("cpfcnpj", ""),
        endereco=d.get("endereco", ""),
        cep=d.get("cep", ""),
        cidade=d.get("cidade", ""),
        estado=d.get("estado", ""),
        loja=loja,
    )
    return jsonify({"ok": True, "id": id_})


@contatos_bp.put("/api/<int:id>")
@perm_required("gerenciar_contatos")
def api_editar(id):
    _, nivel, lojas_escopo = _ctx_escopo_contatos()
    c = buscar_contato_com_lojas(id)
    if not c:
        return jsonify({"ok": False, "msg": "Contato não encontrado."}), 404
    if not contato_pertence_as_lojas(c, lojas_escopo):
        return jsonify({"ok": False, "msg": "Sem permissão para editar contato de outra loja."}), 403

    d = request.get_json() or {}
    if nivel == "entrega-tecnica":
        tipo = c["tipo"]
        loja = c.get("loja") or (lojas_escopo[0] if lojas_escopo else "")
    else:
        tipo = d.get("tipo", c["tipo"])
        loja = d.get("loja") if "loja" in d else None

    atualizar_contato(
        id,
        nome=d.get("nome", ""),
        tipo=tipo,
        telefone=d.get("telefone", ""),
        email=d.get("email", ""),
        preferencia=d.get("preferencia", "Ambos"),
        observacoes=d.get("observacoes", ""),
        cpfcnpj=d.get("cpfcnpj", ""),
        endereco=d.get("endereco", ""),
        cep=d.get("cep", ""),
        cidade=d.get("cidade", ""),
        estado=d.get("estado", ""),
        loja=loja,
    )
    return jsonify({"ok": True})


@contatos_bp.delete("/api/<int:id>")
@perm_required("gerenciar_contatos")
def api_excluir(id):
    _, _, lojas_escopo = _ctx_escopo_contatos()
    c = buscar_contato_com_lojas(id)
    if not c:
        return jsonify({"ok": False, "msg": "Contato não encontrado."}), 404
    if not contato_pertence_as_lojas(c, lojas_escopo):
        return jsonify({"ok": False, "msg": "Sem permissão para excluir contato de outra loja."}), 403
    if lojas_escopo is not None:
        outras_lojas = set(c.get("lojas") or []) - set(lojas_escopo)
        if outras_lojas:
            return jsonify({
                "ok": False,
                "msg": "Este contato também está vinculado a outra loja e só pode ser excluído por um administrador.",
            }), 409

    excluir_contato(id)
    return jsonify({"ok": True})


@contatos_bp.post("/api/importar-vendedores")
@perm_required("gerenciar_contatos")
def api_importar():
    user = get_current_user() or {}
    nivel = user.get("nivel") or session.get("nivel", "")
    loja  = (user.get("loja") or session.get("loja", "")) if nivel not in ("admin", "admin-operacional") else None
    n = importar_vendedores_existentes(loja=loja)
    return jsonify({"ok": True, "importados": n})


@contatos_bp.get("/api/buscar-vendedor-externo")
@perm_required("gerenciar_contatos")
def api_buscar_vendedor_externo():
    q = (request.args.get("q") or "").strip()
    if not q:
        return jsonify([])
    try:
        return jsonify(buscar_vendedores_externos(q))
    except Exception:
        logger.exception("Erro ao buscar vendedor externo")
        return jsonify({"error": "Erro interno ao buscar vendedor."}), 500


@contatos_bp.post("/api/importar-vendedor")
@perm_required("gerenciar_contatos")
def api_importar_vendedor_externo():
    dados = request.get_json() or {}
    usuario_id = dados.get("usuario_id")
    
    user = get_current_user() or {}
    nivel_criador = user.get("nivel") or session.get("nivel", "")
    id_criador = user.get("id") or session.get("usuario_id")
    gerente_id = id_criador
    
    if usuario_id:
        # Modo A: Importar vendedor existente
        cpf = (dados.get("cpf") or "").strip()
        
        from services.auth import _conn
        try:
            with _conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT id, nome, login, loja, cpf FROM usuarios WHERE id=?", (usuario_id,))
                vendedor = cur.fetchone()
                if not vendedor:
                    return jsonify({"ok": False, "msg": "Vendedor não encontrado no sistema."}), 404
                
                vendedor_id, nome, login, loja_vendedor, cpf_atual = vendedor
                
                if not cpf_atual and cpf:
                    if len(cpf) < 11:
                        return jsonify({"ok": False, "msg": "CPF inválido."}), 400
                    
                    cur.execute("SELECT id, nome FROM usuarios WHERE cpf=? AND id != ?", (cpf, vendedor_id))
                    exists = cur.fetchone()
                    if exists:
                        return jsonify({"ok": False, "msg": f"Este CPF já pertence ao usuário cadastrado '{exists[1]}'."}), 400
                    
                    cur.execute("UPDATE usuarios SET cpf=? WHERE id=?", (cpf, vendedor_id))
                    conn.commit()
                    cpf_atual = cpf
                elif not cpf_atual and not cpf:
                    return jsonify({"ok": False, "msg": "O CPF é obrigatório para realizar a importação."}), 400
                
                # Sincroniza informações com a tabela contatos
                existentes = listar_contatos(tipo="Vendedor", termo=nome)
                exatos = [c for c in existentes if c["nome"].upper() == nome.upper()]
                cpf_final = cpf_atual or cpf
                loja_sync = (loja_vendedor or user.get("loja") or session.get("loja") or "").strip().upper()
                if exatos:
                    c = exatos[0]
                    atualizar_contato(
                        c["id"],
                        nome=c["nome"],
                        tipo="Vendedor",
                        telefone=c["telefone"],
                        email=c["email"],
                        preferencia=c["preferencia"],
                        observacoes=c["observacoes"],
                        cpfcnpj=cpf_final,
                        endereco=c["endereco"],
                        cep=c["cep"],
                        cidade=c["cidade"],
                        estado=c["estado"],
                        loja=(loja_sync if loja_sync and not c.get("loja") else None),
                    )
                else:
                    inserir_contato(
                        nome=nome, tipo="Vendedor", telefone="", email="",
                        preferencia="Ambos", observacoes="Sincronizado automaticamente do sistema",
                        cpfcnpj=cpf_final, loja=loja_sync,
                    )
                
                if nivel_criador in ("admin", "admin-operacional"):
                    # Admin vincula direto
                    cur.execute(
                        "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) VALUES(?,?)",
                        (vendedor_id, gerente_id)
                    )
                    cur.execute(
                        "UPDATE usuarios SET gerente_id = ? WHERE id = ? AND (gerente_id IS NULL OR gerente_id = '')",
                        (gerente_id, vendedor_id)
                    )
                    conn.commit()
                    return jsonify({"ok": True, "msg": f"Vendedor '{nome}' importado com sucesso para a sua gerência!"})
                else:
                    # Entregador solicita ao admin
                    # Verifica se já está vinculado para evitar duplicidade
                    cur.execute("SELECT COUNT(*) FROM vendedor_gerentes WHERE vendedor_id=? AND gerente_id=?", (vendedor_id, gerente_id))
                    ja_vinculado = cur.fetchone()[0] > 0
                    if ja_vinculado:
                        return jsonify({"ok": False, "msg": "Vendedor já está vinculado à sua gerência."}), 400
                        
                    from services.database import criar_solicitacao_vinculo
                    criar_solicitacao_vinculo(vendedor_id, gerente_id, session.get("loja", ""))
                    return jsonify({"ok": True, "msg": f"Solicitação de importação para '{nome}' enviada para aprovação do administrador!"})
                    
        except Exception:
            logger.exception("Erro na importação de vendedor")
            return jsonify({"ok": False, "msg": "Erro interno ao importar vendedor."}), 500
            
    else:
        # Modo B: Cadastro rápido e Importação de novo vendedor
        nome = dados.get("nome", "").strip()
        cpf = dados.get("cpf", "").strip()
        telefone = dados.get("telefone", "").strip()
        email = dados.get("email", "").strip()
        
        if not nome:
            return jsonify({"ok": False, "msg": "Nome completo é obrigatório."}), 400
        if not cpf or len(cpf) < 11:
            return jsonify({"ok": False, "msg": "CPF obrigatório inválido."}), 400
            
        from services.auth import _conn
        try:
            with _conn() as conn:
                cur = conn.cursor()
                cur.execute("SELECT id, nome FROM usuarios WHERE cpf=?", (cpf,))
                exists = cur.fetchone()
                if exists:
                    return jsonify({"ok": False, "msg": f"Este CPF já pertence ao usuário cadastrado '{exists[1]}'."}), 400
            
            loja_cad = (user.get("loja") or session.get("loja") or "").strip().upper()
            inserir_contato(
                nome=nome, tipo="Vendedor", telefone=telefone, email=email,
                preferencia="Ambos", observacoes="Cadastrado via importação de outra loja",
                cpfcnpj=cpf, loja=loja_cad,
            )
            
            import re
            login_base = re.sub(r'[^a-zA-Z0-9]', '', nome.split()[0].lower())
            if not login_base:
                login_base = "vendedor"
            
            login = login_base
            idx = 1
            while True:
                with _conn() as conn:
                    cur = conn.cursor()
                    cur.execute("SELECT id FROM usuarios WHERE login=?", (login,))
                    exists = cur.fetchone()
                    if not exists:
                        break
                    login = f"{login_base}{idx}"
                    idx += 1
            
            from services.auth import criar_usuario
            senha_padrao = secrets.token_urlsafe(9)
            loja = session.get("loja", "")
            
            if nivel_criador in ("admin", "admin-operacional"):
                # Admin cria e vincula direto
                ok, msg = criar_usuario(
                    nome=nome, login=login, senha=senha_padrao, nivel="vendedor",
                    criado_por=id_criador, gerente_ids=[id_criador],
                    cpf=cpf, loja=loja, email=email, telefone=telefone
                )
                if ok:
                    return jsonify({
                        "ok": True,
                        "msg": f"Vendedor '{nome}' criado e importado com sucesso!",
                        "login": login,
                        "senha": senha_padrao
                    })
                else:
                    return jsonify({"ok": False, "msg": msg}), 400
            else:
                # Entregador cria o usuário sem vínculo imediato
                ok, msg = criar_usuario(
                    nome=nome, login=login, senha=senha_padrao, nivel="vendedor",
                    criado_por=id_criador, gerente_ids=[], # Sem gerente vinculados
                    cpf=cpf, loja=loja, email=email, telefone=telefone
                )
                if ok:
                    # Busca ID do usuário criado
                    with _conn() as conn:
                        cur = conn.cursor()
                        cur.execute("SELECT id FROM usuarios WHERE login=?", (login,))
                        new_uid = cur.fetchone()[0]
                        
                    from services.database import criar_solicitacao_vinculo
                    criar_solicitacao_vinculo(new_uid, id_criador, loja)
                    
                    return jsonify({
                        "ok": True,
                        "msg": f"Vendedor '{nome}' cadastrado. Solicitação de importação enviada para aprovação do administrador!",
                        "login": login,
                        "senha": senha_padrao
                    })
                else:
                    return jsonify({"ok": False, "msg": msg}), 400
                
        except Exception:
            logger.exception("Erro ao criar vendedor")
            return jsonify({"ok": False, "msg": "Erro interno ao criar vendedor."}), 500


@contatos_bp.get("/api/templates")
@perm_required("gerenciar_contatos")
def api_templates():
    meio = request.args.get("meio")
    return jsonify(listar_templates(meio))


@contatos_bp.post("/api/templates")
@perm_required("gerenciar_contatos")
def api_salvar_template():
    d = request.get_json()
    salvar_template(
        nome=d.get("nome", ""),
        conteudo=d.get("conteudo", ""),
        meio=d.get("meio", "Ambos"),
        id_template=d.get("id"),
    )
    return jsonify({"ok": True})


@contatos_bp.delete("/api/templates/<int:id>")
@perm_required("gerenciar_contatos")
def api_excluir_template(id):
    excluir_template(id)
    return jsonify({"ok": True})
