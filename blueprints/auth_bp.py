"""
blueprints/auth_bp.py — Autenticação e controle de sessão web
"""
import os

from flask import (Blueprint, request, jsonify, session,
                   redirect, url_for, render_template)
from core.extensions import limiter
from core.security import (
    get_current_user,
    require_auth as login_required,
    require_perm as perm_required,
)
from services.auth import (
    autenticar, encerrar_sessao, alterar_senha,
    _perms_do_nivel, setup_auth_db,
    get_gerentes_do_vendedor, get_loja_do_usuario,
)
from services.database import get_config, get_lojas_disponiveis

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


# ── Interceptadores Zero Trust ────────────────────────────────────────

@auth_bp.before_app_request
def verificar_senha_padrao():
    if "usuario_id" in session and session.get("senha_padrao") == 1:
        # Permite acessar apenas logout, trocar-senha, healthchecks ou arquivos estáticos
        permitidos = ["auth.logout", "auth.trocar_senha", "static", "api_v1.healthz", "api_v1.readyz"]
        if request.endpoint and request.endpoint not in permitidos:
            if request.is_json or request.path.startswith("/api/"):
                return jsonify({
                    "ok": False,
                    "msg": "Alteração de senha obrigatória — você está usando a senha padrão."
                }), 403
            return render_template("auth/forcar_trocar_senha.html")


# ── Rotas ─────────────────────────────────────────────────────────────

def _resolver_url_central_ti() -> tuple[bool, str]:
    """Resolve visibilidade e URL opcional do atalho para abertura de chamados na Central TI."""
    raw = os.getenv("AUTODOCS_CENTRAL_TI_URL", "").strip()
    if raw.lower() in ("off", "false", "0", "none", "disabled"):
        return False, ""
    if raw.startswith(("http://", "https://")):
        return True, raw
    return True, ""


@auth_bp.get("/login")
def login_page():
    if "usuario_id" in session:
        return redirect(url_for("entregas.lista"))
    central_ti_ativo, central_ti_url = _resolver_url_central_ti()
    return render_template(
        "auth/login.html",
        central_ti_ativo=central_ti_ativo,
        central_ti_url=central_ti_url,
    )


@auth_bp.post("/login")
@limiter.limit("10 per minute")
def login():
    dados = request.get_json()
    if not dados:
        dados = request.form

    login_str = (dados.get("login") or "").strip()
    senha_str = dados.get("senha") or ""

    if not login_str or not senha_str:
        return jsonify({"ok": False, "msg": "Preencha login e senha."}), 400

    ok, msg = autenticar(login_str, senha_str, ip=request.remote_addr)
    if ok:
        from services.auth import Sessao
        session.clear()
        session["usuario_id"] = Sessao.usuario_id()
        session["nome"]       = Sessao.nome()
        session["login"]      = Sessao.login()
        session["nivel"]      = Sessao.nivel()
        session["perms"]      = list(_perms_do_nivel(Sessao.nivel()))
        session["loja"] = get_loja_do_usuario(Sessao.login())
        session["senha_padrao"] = Sessao.senha_padrao()
        # Para vendedores, armazena lista de gerentes para filtro de visibilidade
        if Sessao.nivel() == "vendedor":
            session["gerente_nomes"] = get_gerentes_do_vendedor(Sessao.nome())
        else:
            session["gerente_nomes"] = []
        Sessao.encerrar()
        return jsonify({
            "ok":    True,
            "nome":  session["nome"],
            "nivel": session["nivel"],
            "redirect": url_for("entregas.lista")
        })

    return jsonify({"ok": False, "msg": msg}), 401


@auth_bp.get("/logout")
@login_required
def logout():
    session.clear()
    return redirect(url_for("auth.login_page"))


@auth_bp.post("/trocar-senha")
@login_required
@limiter.limit("10 per minute")
def trocar_senha():
    user      = get_current_user() or {}
    dados     = request.get_json() or {}
    atual     = dados.get("senha_atual", "")
    nova      = dados.get("nova_senha", "")
    confirmar = dados.get("confirmar", "")

    if len(nova) < 8:
        return jsonify({"ok": False, "msg": "Mínimo 8 caracteres."}), 400
    if nova != confirmar:
        return jsonify({"ok": False, "msg": "Senhas não coincidem."}), 400

    login_u = user.get("login") or session.get("login", "")
    uid     = user.get("id") or session.get("usuario_id")
    ok_atual, _ = autenticar(login_u, atual)
    if not ok_atual:
        return jsonify({"ok": False, "msg": "Senha atual incorreta."}), 400

    ok, msg = alterar_senha(uid, nova)
    if ok:
        session["senha_padrao"] = 0
    return jsonify({"ok": ok, "msg": msg})


@auth_bp.get("/me")
@login_required
def me():
    user = get_current_user() or {}
    return jsonify({
        "id":    user.get("id") or session.get("usuario_id"),
        "nome":  user.get("nome") or session.get("nome"),
        "nivel": user.get("nivel") or session.get("nivel"),
        "perms": user.get("perms") or session.get("perms", []),
    })


@auth_bp.get("/cadastrar")
def cadastrar_page():
    if "usuario_id" in session:
        return redirect(url_for("entregas.lista"))
    lojas = get_lojas_disponiveis(incluir_historico_entregas=False) or ["LOJA MATRIZ"]
    return render_template("auth/cadastrar.html", lojas=lojas)


@auth_bp.post("/cadastrar")
@limiter.limit("10 per minute")
def cadastrar():
    dados = request.get_json()
    if not dados:
        dados = request.form

    nome = (dados.get("nome") or "").strip()
    login = (dados.get("login") or "").strip()
    senha = dados.get("senha") or ""
    nivel = (dados.get("nivel") or "vendedor").strip()
    loja_raw = dados.get("loja")
    if not loja_raw and dados.get("lojas"):
        loja_raw = dados.get("lojas")
    if isinstance(loja_raw, (list, tuple, set)):
        loja = list(loja_raw)
    else:
        loja = str(loja_raw or "").strip()
    cpf = (dados.get("cpf") or "").strip()
    email = (dados.get("email") or "").strip()
    telefone = (dados.get("telefone") or "").strip()

    from services.auth import criar_solicitacao_cadastro
    ok, msg = criar_solicitacao_cadastro(
        nome=nome, login=login, senha=senha, nivel=nivel,
        loja=loja, cpf=cpf, email=email, telefone=telefone
    )
    if ok:
        return jsonify({"ok": True, "msg": msg})
    return jsonify({"ok": False, "msg": msg}), 400

