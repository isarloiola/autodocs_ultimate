"""
core/security.py — Camada Zero Trust (Autenticação Unificada, Re-validação Contínua, Anti-IDOR).
"""
import hashlib
import logging
from functools import wraps
from flask import current_app, g, jsonify, redirect, request, session, url_for, render_template
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

logger = logging.getLogger("autodocs.security")

_TOKEN_SALT = "autodocs-api-v1-bearer"


def _token_version(senha_hash: str) -> str:
    """Derivação curta do hash da senha para invalidar tokens quando a senha é alterada."""
    return hashlib.sha256((senha_hash or "").encode("utf-8")).hexdigest()[:16]


def gerar_api_token(usuario_id: int, senha_hash: str) -> str:
    """Gera Bearer token stateless assinado com SECRET_KEY e vinculado à versão da senha."""
    s = URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_TOKEN_SALT)
    return s.dumps({"uid": usuario_id, "tv": _token_version(senha_hash)})


def validar_api_token(token: str) -> dict | None:
    """Valida assinatura e expiração do Bearer token; retorna payload ou None."""
    if not token:
        return None
    ttl = int(current_app.config.get("API_TOKEN_TTL", 28800))
    s = URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt=_TOKEN_SALT)
    try:
        data = s.loads(token, max_age=ttl)
        if not isinstance(data, dict) or "uid" not in data:
            return None
        return data
    except (BadSignature, SignatureExpired):
        return None


def extrair_bearer_token() -> str | None:
    """Extrai o token do header Authorization: Bearer <token>."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:].strip()
        return token or None
    return None


def is_api_request() -> bool:
    """Identifica se a requisição espera resposta JSON (API-First)."""
    if request.path.startswith("/api/") or "/api/" in request.path:
        return True
    if extrair_bearer_token() is not None:
        return True
    if request.is_json:
        return True
    accept = request.headers.get("Accept", "")
    return "application/json" in accept and "text/html" not in accept


def carregar_usuario_zero_trust() -> dict | None:
    """
    Zero Trust: Resolve e re-valida o usuário no banco a cada requisição.
    Aceita Bearer Token (API-First) ou Sessão Web.
    Se o usuário foi desativado, removido ou teve a senha alterada, retorna None.
    """
    if hasattr(g, "_zt_checked"):
        return getattr(g, "current_user", None)

    g._zt_checked = True
    g.current_user = None
    g.auth_mode = None

    from services.auth import (
        buscar_usuario_para_zero_trust,
        _perms_do_nivel,
        get_gerentes_do_vendedor,
        get_lojas_efetivas_usuario,
    )

    bearer = extrair_bearer_token()
    uid = None
    token_tv = None

    if bearer:
        payload = validar_api_token(bearer)
        if not payload:
            return None
        uid = payload.get("uid")
        token_tv = payload.get("tv")
        g.auth_mode = "bearer"
    elif "usuario_id" in session:
        uid = session.get("usuario_id")
        g.auth_mode = "session"

    if not uid:
        return None

    user_db = buscar_usuario_para_zero_trust(int(uid))
    if not user_db or not user_db.get("ativo"):
        if g.auth_mode == "session":
            session.clear()
        return None

    if bearer and token_tv != _token_version(user_db.get("senha_hash", "")):
        return None

    perms = sorted(_perms_do_nivel(user_db["nivel"]))
    lojas = get_lojas_efetivas_usuario(user_db["id"], user_db["nivel"], user_db["loja"])
    gerente_nomes = (
        get_gerentes_do_vendedor(user_db["nome"])
        if user_db["nivel"] == "vendedor"
        else []
    )

    # Sincroniza sessão web com estado real do banco (evita privilégios obsoletos)
    if g.auth_mode == "session":
        session["nome"] = user_db["nome"]
        session["login"] = user_db["login"]
        session["nivel"] = user_db["nivel"]
        session["perms"] = perms
        session["loja"] = user_db["loja"]
        session["lojas"] = lojas
        session["senha_padrao"] = user_db["senha_padrao"]
        session["gerente_nomes"] = gerente_nomes

    user_ctx = {
        "id": user_db["id"],
        "nome": user_db["nome"],
        "login": user_db["login"],
        "nivel": user_db["nivel"],
        "perms": perms,
        "loja": user_db["loja"],
        "lojas": lojas,
        "senha_padrao": user_db["senha_padrao"],
        "gerente_nomes": gerente_nomes,
        "telefone": user_db.get("telefone", ""),
    }
    g.current_user = user_ctx
    return user_ctx


def get_current_user() -> dict | None:
    """Retorna o usuário autenticado e re-validado no ciclo atual."""
    return carregar_usuario_zero_trust()


def autorizar_acesso_entrega(entrega: dict, user: dict | None = None) -> bool:
    """
    Controle de acesso por recurso (Anti-IDOR / Least Privilege):
    - admin / admin-operacional: acesso total a todas as lojas
    - entrega-tecnica (entregador): acesso apenas às entregas da sua própria loja
    - consultor / acessorio: acesso às lojas autorizadas (None = '*' todas, ou lista)
    - vendedor: acesso apenas às entregas em que é o vendedor
    """
    u = user or get_current_user()
    if not u or not entrega:
        return False

    nivel = u.get("nivel", "")
    if nivel in ("admin", "admin-operacional"):
        return True

    if nivel == "entrega-tecnica":
        loja_user = (u.get("loja") or "").strip().upper()
        loja_ent = (entrega.get("loja") or "").strip().upper()
        return bool(loja_user) and bool(loja_ent) and loja_user == loja_ent

    if nivel in ("consultor", "acessorio"):
        lojas_user = u.get("lojas")
        if lojas_user is None:
            return True
        loja_ent = (entrega.get("loja") or "").strip().upper()
        return bool(loja_ent) and loja_ent in lojas_user

    if nivel == "vendedor":
        vend_ent = (entrega.get("vendedor") or "").strip().upper()
        nome_user = (u.get("nome") or "").strip().upper()
        return bool(nome_user) and vend_ent == nome_user

    return False


def autorizar_loja_templates(loja: str, user: dict | None = None, escrita: bool = True) -> bool:
    """Admin acessa tudo; admin-operacional somente leitura; entrega-tecnica acessa apenas a própria loja."""
    u = user or get_current_user() or {}
    nivel = u.get("nivel") or session.get("nivel", "")
    if nivel == "admin":
        return True
    if nivel == "admin-operacional":
        return not escrita
    if nivel == "entrega-tecnica":
        alvo = (loja or "").strip().upper()
        if not alvo:
            return False
        lojas_user = [l.strip().upper() for l in (u.get("lojas") or []) if l]
        if lojas_user:
            return alvo in lojas_user
        loja_user = (u.get("loja") or session.get("loja") or "").strip().upper()
        return bool(loja_user) and loja_user == alvo
    return False


def resolver_escopo_usuario(user: dict | None, loja_param: str | None = None) -> dict:
    """Resolve filtros de visibilidade por perfil e filtro de loja opcional."""
    u = user or get_current_user() or {}
    nivel = u.get("nivel", "")
    lp = (loja_param or "").strip().upper() or None

    if nivel in ("admin", "admin-operacional"):
        return {"vazio": False, "loja_filtro": lp, "nome_usuario": None}

    if nivel == "entrega-tecnica":
        loja_u = (u.get("loja") or "").strip().upper()
        if not loja_u:
            return {"vazio": True, "loja_filtro": [], "nome_usuario": None}
        return {"vazio": False, "loja_filtro": loja_u, "nome_usuario": None}

    if nivel in ("consultor", "acessorio"):
        lojas_u = u.get("lojas")
        if lp:
            if lojas_u is not None and lp not in lojas_u:
                return {"vazio": True, "loja_filtro": [], "nome_usuario": None}
            return {"vazio": False, "loja_filtro": lp, "nome_usuario": None}
        if isinstance(lojas_u, list) and len(lojas_u) == 0:
            return {"vazio": True, "loja_filtro": [], "nome_usuario": None}
        return {"vazio": False, "loja_filtro": lojas_u, "nome_usuario": None}

    nome_u = (u.get("nome") or "").strip()
    if not nome_u:
        return {"vazio": True, "loja_filtro": [], "nome_usuario": None}
    return {"vazio": False, "loja_filtro": None, "nome_usuario": nome_u}


def require_auth(f):
    """Decorator Zero Trust que aceita Bearer Token ou Sessão Web."""
    @wraps(f)
    def decorated(*args, **kwargs):
        user = carregar_usuario_zero_trust()
        if not user:
            if is_api_request():
                return jsonify({
                    "ok": False,
                    "error": {"code": "UNAUTHORIZED", "message": "Autenticação obrigatória."},
                    "msg": "Não autenticado",
                }), 401
            return redirect(url_for("auth.login_page"))
        return f(*args, **kwargs)
    return decorated


def require_perm(permissao: str):
    """Decorator Zero Trust que exige permissão específica re-validada."""
    def decorator(f):
        @wraps(f)
        @require_auth
        def decorated(*args, **kwargs):
            user = get_current_user()
            if not user or permissao not in user.get("perms", []):
                if is_api_request():
                    return jsonify({
                        "ok": False,
                        "error": {"code": "FORBIDDEN", "message": f"Sem permissão: {permissao}"},
                        "msg": f"Sem permissão: {permissao}",
                    }), 403
                return render_template("403.html", permissao=permissao), 403
            return f(*args, **kwargs)
        return decorated
    return decorator
