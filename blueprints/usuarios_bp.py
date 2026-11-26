"""blueprints/usuarios_bp.py — Gerenciamento de usuários (somente admin)"""
from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import perm_required, login_required
from services.auth import (
    listar_usuarios, buscar_usuario, criar_usuario,
    atualizar_usuario, excluir_usuario, get_log_acesso,
    listar_gerentes, sincronizar_gerentes_do_vendedor, HIERARQUIA,
    verificar_cpf_existente, verificar_nome_existente,
)
from services.database import get_lojas_disponiveis

usuarios_bp = Blueprint("usuarios", __name__, url_prefix="/usuarios")


@usuarios_bp.get("/")
@perm_required("gerenciar_usuarios")
def lista():
    return render_template("usuarios/lista.html", niveis=HIERARQUIA)


@usuarios_bp.get("/api/gerentes")
@perm_required("gerenciar_usuarios")
def api_gerentes():
    return jsonify(listar_gerentes())


@usuarios_bp.get("/api/")
@perm_required("gerenciar_usuarios")
def api_listar():
    return jsonify(listar_usuarios())


@usuarios_bp.get("/api/<int:id>")
@perm_required("gerenciar_usuarios")
def api_get(id):
    u = buscar_usuario(id)
    if not u:
        return jsonify({"ok": False, "msg": "Não encontrado"}), 404
    return jsonify(u)


@usuarios_bp.post("/api/")
@perm_required("gerenciar_usuarios")
def api_criar():
    d = request.get_json()
    gerente_ids = [int(x) for x in (d.get("gerente_ids") or []) if x]
    ok, msg = criar_usuario(
        nome=d.get("nome", ""),
        login=d.get("login", ""),
        senha=d.get("senha", ""),
        nivel=d.get("nivel", "vendedor"),
        criado_por=session.get("usuario_id"),
        gerente_ids=gerente_ids,
        loja=d.get("loja", ""),
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.put("/api/<int:id>")
@perm_required("gerenciar_usuarios")
def api_editar(id):
    d = request.get_json()
    gerente_ids = [int(x) for x in (d.get("gerente_ids") or []) if x]
    ok, msg = atualizar_usuario(
        id,
        d.get("nome", ""),
        d.get("nivel", "vendedor"),
        bool(d.get("ativo", True)),
        gerente_ids=gerente_ids,
        loja=d.get("loja", ""),
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.delete("/api/<int:id>")
@perm_required("gerenciar_usuarios")
def api_excluir(id):
    ok, msg = excluir_usuario(id)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.post("/api/<int:id>/redefinir-senha")
@perm_required("gerenciar_usuarios")
def api_redefinir_senha(id):
    d = request.get_json()
    nova = (d.get("nova_senha") or "").strip()
    if len(nova) < 8:
        return jsonify({"ok": False, "msg": "Mínimo 8 caracteres."}), 400
    from services.auth import alterar_senha
    ok, msg = alterar_senha(id, nova)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.post("/api/criar-vendedor")
@perm_required("criar_vendedor")
def api_criar_vendedor():
    """Entrega Técnica cria um vendedor ou acessório para sua própria loja."""
    d    = request.get_json() or {}
    loja = session.get("loja", "")
    nivel = d.get("nivel", "vendedor")
    if nivel not in ("vendedor", "acessorio"):
        nivel = "vendedor"
        
    cpf = (d.get("cpf") or "").strip()
    email = (d.get("email") or "").strip()
    telefone = (d.get("telefone") or "").strip()
    
    if not d.get("nome", "").strip() or not d.get("login", "").strip() or not d.get("senha", "").strip():
        return jsonify({"ok": False, "msg": "Nome, login e senha são obrigatórios."}), 400
        
    if not cpf or not email or not telefone:
        return jsonify({"ok": False, "msg": "CPF, E-mail e Telefone são obrigatórios para Vendedor/Consultor."}), 400
        
    # Validar se já existe usuário com este CPF no banco
    try:
        dono_cpf = verificar_cpf_existente(cpf)
        if dono_cpf:
            return jsonify({"ok": False, "msg": f"Este CPF já pertence ao usuário cadastrado '{dono_cpf}'."}), 400
    except Exception as e:
        return jsonify({"ok": False, "msg": f"Erro de banco de dados: {str(e)}"}), 500
        
    ok, msg = criar_usuario(
        nome=d.get("nome", ""),
        login=d.get("login", ""),
        senha=d.get("senha", ""),
        nivel=nivel,
        criado_por=session.get("usuario_id"),
        gerente_ids=[session.get("usuario_id")],
        loja=loja,
        cpf=cpf,
        email=email,
        telefone=telefone
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.get("/api/logs")
@perm_required("ver_todos_logs")
def api_logs():
    try:
        limite = max(1, min(int(request.args.get("limite", 200)), 1000))
    except (TypeError, ValueError):
        limite = 200
    return jsonify(get_log_acesso(limite))


@usuarios_bp.get("/api/verificar-nome")
@login_required
def api_verificar_nome():
    nome = request.args.get("nome", "").strip()
    return jsonify({"existe": verificar_nome_existente(nome)})


@usuarios_bp.get("/solicitacoes")
@perm_required("gerenciar_solicitacoes_cadastro")
def solicitacoes_cadastro_page():
    lojas = get_lojas_disponiveis() or ["LOJA MATRIZ"]
    return render_template("usuarios/solicitacoes_cadastro.html", lojas=lojas)


@usuarios_bp.get("/api/solicitacoes")
@perm_required("gerenciar_solicitacoes_cadastro")
def api_listar_solicitacoes():
    status = request.args.get("status", "pendente")
    from services.auth import listar_solicitacoes_cadastro
    return jsonify(listar_solicitacoes_cadastro(
        session.get("nivel"), status, loja_usuario=session.get("loja")
    ))


@usuarios_bp.post("/api/solicitacoes/<int:id>/processar")
@perm_required("gerenciar_solicitacoes_cadastro")
def api_processar_solicitacao(id):
    d = request.get_json()
    acao = (d.get("acao") or "").strip() # 'aprovado' ou 'recusado'
    dados_editados = d.get("dados", {})
    
    from services.auth import processar_solicitacao_cadastro
    ok, msg = processar_solicitacao_cadastro(
        solic_id=id,
        status_acao=acao,
        processado_por=session.get("nome"),
        dados_editados=dados_editados
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.get("/api/solicitacoes/count")
@login_required
def api_solicitacoes_count():
    from services.auth import contar_solicitacoes_cadastro_pendentes
    if session.get("nivel") in ("entrega-tecnica", "admin"):
        return jsonify({"count": contar_solicitacoes_cadastro_pendentes()})
    return jsonify({"count": 0})

