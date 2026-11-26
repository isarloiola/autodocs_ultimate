"""
wsgi.py — Ponto de entrada único do AutoDocs (Gunicorn em Linux / Waitress ou Flask em dev).
Produção Linux: gunicorn -c gunicorn.conf.py wsgi:app
Desenvolvimento: FLASK_ENV=development python wsgi.py
"""
import os
from core.app_factory import create_app

app = create_app(os.getenv("FLASK_ENV", "production"))


if __name__ == "__main__":
    env = os.getenv("FLASK_ENV", "development")
    port = int(os.getenv("PORT", "5000"))
    dev_app = create_app(env)
    if env == "development":
        dev_app.run(host="0.0.0.0", port=port, debug=True)
    else:
        from waitress import serve
        serve(dev_app, host="0.0.0.0", port=port, threads=8)
