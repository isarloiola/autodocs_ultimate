"""blueprints/usuarios_bp.py — Gerenciamento de usuários (somente admin)"""
import logging
from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import perm_required, login_required
from core.security import get_current_user

logger = logging.getLogger("autodocs.usuarios")
from services.auth import (
    listar_usuarios, buscar_usuario, criar_usuario,
    atualizar_usuario, excluir_usuario, get_log_acesso,
    listar_gerentes, sincronizar_gerentes_do_vendedor, HIERARQUIA, NIVEIS_ADMIN,
    pode_gerenciar_alvo_usuario,
    verificar_cpf_existente, verificar_nome_existente,
)
from services.database import get_lojas_disponiveis

usuarios_bp = Blueprint("usuarios", __name__, url_prefix="/usuarios")


@usuarios_bp.get("/")
@perm_required("gerenciar_usuarios")
def lista():
    user = get_current_user() or {}
    perms = set(user.get("perms") or session.get("perms", []))
    pode_gerenciar_admins = "gerenciar_admins" in perms
    niveis_disponiveis = (
        list(HIERARQUIA)
        if pode_gerenciar_admins
        else [n for n in HIERARQUIA if n not in NIVEIS_ADMIN]
    )
    return render_template(
        "usuarios/lista.html",
        niveis=niveis_disponiveis,
        pode_gerenciar_admins=pode_gerenciar_admins,
    )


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
    d = request.get_json() or {}
    user = get_current_user() or {}
    exec_nivel = user.get("nivel") or session.get("nivel", "")
    nivel_novo = (d.get("nivel") or "vendedor").strip()
    if not pode_gerenciar_alvo_usuario(exec_nivel, nivel_novo):
        return jsonify({
            "ok": False,
            "msg": "Apenas o Administrador Principal pode criar contas administrativas.",
        }), 403
    gerente_ids = [int(x) for x in (d.get("gerente_ids") or []) if x]
    ok, msg = criar_usuario(
        nome=d.get("nome", ""),
        login=d.get("login", ""),
        senha=d.get("senha", ""),
        nivel=nivel_novo,
        criado_por=user.get("id") or session.get("usuario_id"),
        gerente_ids=gerente_ids,
        loja=d.get("loja", ""),
        executor_nivel=exec_nivel,
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.put("/api/<int:id>")
@perm_required("gerenciar_usuarios")
def api_editar(id):
    d = request.get_json() or {}
    user = get_current_user() or {}
    exec_nivel = user.get("nivel") or session.get("nivel", "")
    alvo = buscar_usuario(id)
    if not alvo:
        return jsonify({"ok": False, "msg": "Usuário não encontrado."}), 404
    nivel_novo = (d.get("nivel") or "vendedor").strip()
    if not pode_gerenciar_alvo_usuario(exec_nivel, alvo["nivel"]) or not pode_gerenciar_alvo_usuario(exec_nivel, nivel_novo):
        return jsonify({
            "ok": False,
            "msg": "Apenas o Administrador Principal pode editar ou promover contas administrativas.",
        }), 403
    gerente_ids = [int(x) for x in (d.get("gerente_ids") or []) if x]
    ok, msg = atualizar_usuario(
        id,
        d.get("nome", ""),
        nivel_novo,
        bool(d.get("ativo", True)),
        gerente_ids=gerente_ids,
        loja=d.get("loja", ""),
        cpf=d.get("cpf") if "cpf" in d else None,
        email=d.get("email") if "email" in d else None,
        telefone=d.get("telefone") if "telefone" in d else None,
        executor_nivel=exec_nivel,
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.delete("/api/<int:id>")
@perm_required("gerenciar_usuarios")
def api_excluir(id):
    user = get_current_user() or {}
    exec_nivel = user.get("nivel") or session.get("nivel", "")
    alvo = buscar_usuario(id)
    if not alvo:
        return jsonify({"ok": False, "msg": "Usuário não encontrado."}), 404
    if not pode_gerenciar_alvo_usuario(exec_nivel, alvo["nivel"]):
        return jsonify({
            "ok": False,
            "msg": "Apenas o Administrador Principal pode excluir contas administrativas.",
        }), 403
    executor_id = user.get("id") or session.get("usuario_id")
    ok, msg = excluir_usuario(id, executor_id=executor_id, executor_nivel=exec_nivel)
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.post("/api/<int:id>/redefinir-senha")
@perm_required("gerenciar_usuarios")
def api_redefinir_senha(id):
    user = get_current_user() or {}
    exec_nivel = user.get("nivel") or session.get("nivel", "")
    alvo = buscar_usuario(id)
    if not alvo:
        return jsonify({"ok": False, "msg": "Usuário não encontrado."}), 404
    if not pode_gerenciar_alvo_usuario(exec_nivel, alvo["nivel"]):
        return jsonify({
            "ok": False,
            "msg": "Apenas o Administrador Principal pode redefinir a senha de contas administrativas.",
        }), 403
    d = request.get_json() or {}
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
    user = get_current_user() or {}
    d    = request.get_json() or {}
    loja = user.get("loja") or session.get("loja", "")
    uid_criador = user.get("id") or session.get("usuario_id")
    nivel = d.get("nivel", "vendedor")
    if nivel not in ("vendedor", "acessorio"):
        nivel = "vendedor"

    cpf = (d.get("cpf") or "").strip()
    email = (d.get("email") or "").strip()
    telefone = (d.get("telefone") or "").strip()
    senha = d.get("senha") or ""

    if not d.get("nome", "").strip() or not d.get("login", "").strip() or not senha.strip():
        return jsonify({"ok": False, "msg": "Nome, login e senha são obrigatórios."}), 400
    if len(senha) < 8:
        return jsonify({"ok": False, "msg": "A senha deve ter no mínimo 8 caracteres."}), 400

    if not cpf or not email or not telefone:
        return jsonify({"ok": False, "msg": "CPF, E-mail e Telefone são obrigatórios para Vendedor/Consultor."}), 400

    # Validar se já existe usuário com este CPF no banco
    try:
        dono_cpf = verificar_cpf_existente(cpf)
        if dono_cpf:
            return jsonify({"ok": False, "msg": f"Este CPF já pertence ao usuário cadastrado '{dono_cpf}'."}), 400
    except Exception:
        logger.exception("Erro ao verificar CPF ao criar vendedor")
        return jsonify({"ok": False, "msg": "Erro interno de banco de dados."}), 500

    ok, msg = criar_usuario(
        nome=d.get("nome", ""),
        login=d.get("login", ""),
        senha=senha,
        nivel=nivel,
        criado_por=uid_criador,
        gerente_ids=[uid_criador] if uid_criador else [],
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
    lojas = get_lojas_disponiveis(incluir_historico_entregas=False) or ["LOJA MATRIZ"]
    return render_template("usuarios/solicitacoes_cadastro.html", lojas=lojas)


@usuarios_bp.get("/api/solicitacoes")
@perm_required("gerenciar_solicitacoes_cadastro")
def api_listar_solicitacoes():
    status = request.args.get("status", "pendente")
    user = get_current_user() or {}
    from services.auth import listar_solicitacoes_cadastro
    return jsonify(listar_solicitacoes_cadastro(
        user.get("nivel") or session.get("nivel"),
        status,
        loja_usuario=user.get("loja") if user else session.get("loja"),
    ))


@usuarios_bp.post("/api/solicitacoes/<int:id>/processar")
@perm_required("gerenciar_solicitacoes_cadastro")
def api_processar_solicitacao(id):
    d = request.get_json() or {}
    acao = (d.get("acao") or "").strip() # 'aprovado' ou 'recusado'
    dados_editados = d.get("dados", {})
    user = get_current_user() or {}
    
    from services.auth import processar_solicitacao_cadastro
    ok, msg = processar_solicitacao_cadastro(
        solic_id=id,
        status_acao=acao,
        processado_por=user.get("nome") or session.get("nome"),
        dados_editados=dados_editados
    )
    return jsonify({"ok": ok, "msg": msg}), (200 if ok else 400)


@usuarios_bp.get("/api/solicitacoes/count")
@login_required
def api_solicitacoes_count():
    from services.auth import contar_solicitacoes_cadastro_pendentes
    user = get_current_user() or {}
    nivel = user.get("nivel") or session.get("nivel")
    if nivel in ("entrega-tecnica", "admin", "admin-operacional"):
        return jsonify({"count": contar_solicitacoes_cadastro_pendentes()})
    return jsonify({"count": 0})

