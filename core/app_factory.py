"""
core/app_factory.py — Factory principal do AutoDocs Web & API-First (Linux / Gunicorn / Waitress).
"""
import logging
import os
import time
import uuid
from flask import Flask, g, jsonify, redirect, request, session, url_for
from flask_session import Session
from werkzeug.middleware.proxy_fix import ProxyFix

from core import logging as logger_config
from core.config import config
from core.db import get_db_conn
from core.extensions import csrf, limiter
from core.paths import BASE_DIR, SESSION_DIR
from core.security import carregar_usuario_zero_trust, is_api_request

logger = logging.getLogger("autodocs.flask")


def _limpar_sessoes_expiradas(sess_dir: str, max_age_seconds: int) -> int:
    """Remove arquivos de sessão expirados em `sess_dir` para evitar acúmulo indefinido em disco."""
    if not sess_dir or not os.path.isdir(sess_dir):
        return 0
    limite = time.time() - (max(int(max_age_seconds), 60) + 300)
    removidos = 0
    try:
        with os.scandir(sess_dir) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    if entry.stat(follow_symlinks=False).st_mtime < limite:
                        os.remove(entry.path)
                        removidos += 1
                except OSError:
                    # Outro worker pode remover simultaneamente ou arquivo pode estar em uso
                    continue
    except OSError:
        return removidos
    return removidos


def create_app(env: str | None = None) -> Flask:
    env_name = env or os.getenv("FLASK_ENV", "production")
    if env_name not in config:
        env_name = "default"

    logger_config.setup_logging(os.getenv("LOG_LEVEL", "INFO"))

    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, "templates"),
        static_folder=os.path.join(BASE_DIR, "static"),
    )
    app.config.from_object(config[env_name])
    if env_name == "production" and not app.config.get("SECRET_KEY"):
        raise RuntimeError("SECRET_KEY é obrigatório em produção.")

    # Suporte a Proxy Reverso Linux (Nginx / Caddy / Traefik / ALB)
    proxies = int(app.config.get("TRUSTED_PROXIES", 1))
    if proxies > 0:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies, x_host=proxies)

    # Extensões
    if app.config.get("SESSION_TYPE") == "cachelib" and not app.config.get("SESSION_CACHELIB"):
        from cachelib.file import FileSystemCache
        sess_dir = app.config.get("SESSION_DIR", SESSION_DIR)
        os.makedirs(sess_dir, exist_ok=True)
        timeout = int(app.config.get("PERMANENT_SESSION_LIFETIME", 28800))
        removidos = _limpar_sessoes_expiradas(sess_dir, timeout)
        if removidos:
            logger.info("Limpeza de sessões expiradas: %d arquivo(s) removido(s).", removidos)
        app.config["SESSION_CACHELIB"] = FileSystemCache(
            sess_dir,
            threshold=200,
            default_timeout=timeout,
        )
    elif app.config.get("SESSION_TYPE") == "filesystem":
        os.makedirs(app.config["SESSION_FILE_DIR"], exist_ok=True)
    Session(app)
    csrf.init_app(app)
    limiter.init_app(app)

    # Setup inicial do banco (idempotente)
    with app.app_context():
        from services.database import setup_inicial
        setup_inicial()

    # ── Zero Trust: Request ID + Re-validação Contínua ───────────────
    @app.before_request
    def zero_trust_before_request():
        req_id = request.headers.get("X-Request-ID", "").strip()
        if not req_id or not req_id.replace("-", "").isalnum() or len(req_id) > 64:
            req_id = uuid.uuid4().hex[:12]
        g.request_id = req_id

        # Re-valida usuário ativo no banco se houver sessão ou Bearer token
        if request.endpoint != "static":
            carregar_usuario_zero_trust()

    # ── Headers de Segurança & Cache ─────────────────────────────────
    @app.after_request
    def security_headers(response):
        response.headers["X-Request-ID"]           = getattr(g, "request_id", "")
        response.headers["X-Frame-Options"]        = "SAMEORIGIN"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"]        = "strict-origin"
        response.headers["Permissions-Policy"]     = "geolocation=(), microphone=(), camera=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval' cdn.jsdelivr.net cdn.tailwindcss.com; "
            "style-src 'self' 'unsafe-inline' cdn.jsdelivr.net cdnjs.cloudflare.com; "
            "img-src 'self' data:; "
            "font-src 'self' cdnjs.cloudflare.com data:; "
            "connect-src 'self'; "
            "frame-ancestors 'self'; "
            "base-uri 'self';"
        )
        if request.path.startswith("/api/") or "/api/" in request.path:
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response.headers["Pragma"] = "no-cache"

        if request.is_secure or request.headers.get("X-Forwarded-Proto") == "https":
            response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        return response

    # ── Error Handlers Globais (API-First) ───────────────────────────
    def _json_error(code: str, message: str, status: int):
        return jsonify({
            "ok": False,
            "error": {"code": code, "message": message},
            "msg": message,
            "request_id": getattr(g, "request_id", None),
        }), status

    @app.errorhandler(400)
    def handle_400(e):
        if is_api_request():
            return _json_error("BAD_REQUEST", "Requisição inválida.", 400)
        return e

    @app.errorhandler(401)
    def handle_401(e):
        if is_api_request():
            return _json_error("UNAUTHORIZED", "Autenticação obrigatória.", 401)
        return redirect(url_for("auth.login_page"))

    @app.errorhandler(403)
    def handle_403(e):
        if is_api_request():
            return _json_error("FORBIDDEN", "Acesso negado.", 403)
        return e

    @app.errorhandler(404)
    def handle_404(e):
        if is_api_request():
            return _json_error("NOT_FOUND", "Recurso não encontrado.", 404)
        return e

    @app.errorhandler(405)
    def handle_405(e):
        if is_api_request():
            return _json_error("METHOD_NOT_ALLOWED", "Método HTTP não permitido.", 405)
        return e

    @app.errorhandler(429)
    def handle_429(e):
        if is_api_request():
            return _json_error("RATE_LIMITED", "Muitas requisições. Tente novamente em instantes.", 429)
        return e

    @app.errorhandler(500)
    def handle_500(e):
        logger.exception("Erro interno não tratado [req=%s]: %s", getattr(g, "request_id", "-"), e)
        if is_api_request():
            return _json_error("INTERNAL_ERROR", "Erro interno do servidor.", 500)
        return e

    # ── Variáveis Globais nos Templates ──────────────────────────────
    @app.context_processor
    def inject_globals():
        from services.database import get_app_names_map
        user = getattr(g, "current_user", None)
        return {
            "session_nome":  user["nome"]  if user else session.get("nome", ""),
            "session_nivel": user["nivel"] if user else session.get("nivel", ""),
            "session_perms": user["perms"] if user else session.get("perms", []),
            "session_loja":  user["loja"]  if user else session.get("loja", ""),
            "app_names_map": get_app_names_map(),
        }

    # ── Healthchecks Raiz ────────────────────────────────────────────
    @app.get("/healthz")
    def root_healthz():
        return jsonify({"status": "alive"}), 200

    @app.get("/readyz")
    def root_readyz():
        try:
            with get_db_conn() as conn:
                conn.execute("SELECT 1")
            return jsonify({"status": "ready", "database": "ok"}), 200
        except Exception:
            logger.exception("Falha no /readyz")
            return jsonify({"status": "degraded", "database": "unavailable"}), 503

    # ── Rota Raiz ────────────────────────────────────────────────────
    @app.route("/")
    def index():
        if not getattr(g, "current_user", None):
            return redirect(url_for("auth.login_page"))
        return redirect(url_for("entregas.lista"))

    # ── Registrar Blueprints ─────────────────────────────────────────
    from blueprints.api_v1_bp        import api_v1_bp
    from blueprints.auth_bp          import auth_bp
    from blueprints.entregas_bp      import entregas_bp
    from blueprints.contatos_bp      import contatos_bp
    from blueprints.confirmacoes_bp  import confirmacoes_bp
    from blueprints.usuarios_bp      import usuarios_bp
    from blueprints.dashboard_bp     import dashboard_bp
    from blueprints.docs_bp          import docs_bp
    from blueprints.configuracoes_bp import configuracoes_bp
    from blueprints.chat_bp          import chat_bp
    from blueprints.solicitacoes_bp  import solicitacoes_bp
    from blueprints.assinaturas_bp   import assinaturas_bp

    app.register_blueprint(api_v1_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(entregas_bp)
    app.register_blueprint(contatos_bp)
    app.register_blueprint(confirmacoes_bp)
    app.register_blueprint(usuarios_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(docs_bp)
    app.register_blueprint(configuracoes_bp)
    app.register_blueprint(chat_bp)
    app.register_blueprint(solicitacoes_bp)
    app.register_blueprint(assinaturas_bp)

    return app


if __name__ == "__main__":
    env = os.getenv("FLASK_ENV", "development")
    port = int(os.getenv("PORT", "5000"))
    app = create_app(env)
    app.run(host="0.0.0.0", port=port, debug=(env == "development"))
