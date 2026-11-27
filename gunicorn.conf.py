"""
gunicorn.conf.py — Configuração de produção Linux para alta escalabilidade.
"""
import multiprocessing
import os

bind = f"0.0.0.0:{os.getenv('PORT', '5000')}"
_default_workers = min(4, max(2, multiprocessing.cpu_count()))
workers = int(os.getenv("WEB_CONCURRENCY", _default_workers))
worker_class = "gthread"
threads = int(os.getenv("GUNICORN_THREADS", "6"))
timeout = int(os.getenv("GUNICORN_TIMEOUT", "90"))
graceful_timeout = 30
keepalive = 5
max_requests = int(os.getenv("GUNICORN_MAX_REQUESTS", "1000"))
max_requests_jitter = int(os.getenv("GUNICORN_MAX_REQUESTS_JITTER", "100"))

accesslog = "-"
errorlog = "-"
loglevel = os.getenv("LOG_LEVEL", "info").lower()
