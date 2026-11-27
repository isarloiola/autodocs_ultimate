"""
logger_config.py
Configuração centralizada de logging para o AutoDocs.
"""

import logging
import os
import sys
from logging.handlers import RotatingFileHandler, WatchedFileHandler
from core.paths import BASE_DIR as _BASE, LOG_FILE

LOG_MAX_BYTES    = 5 * 1024 * 1024   # 5 MB
LOG_BACKUP_COUNT = 3                  # autodocs.log + .1 .2 .3


def setup_logging(nivel: str = "INFO"):
    nivel_numerico = getattr(logging, nivel.upper(), logging.INFO)
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)

    root = logging.getLogger()
    root.setLevel(nivel_numerico)

    if not root.handlers:
        fmt = logging.Formatter(
            fmt="%(asctime)s | %(levelname)-8s | %(name)-25s | %(message)s",
            datefmt="%d/%m/%Y %H:%M:%S",
        )

        if os.name == "posix":
            fh = WatchedFileHandler(LOG_FILE, encoding="utf-8", delay=False)
        else:
            fh = RotatingFileHandler(
                LOG_FILE,
                maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT,
                encoding="utf-8",
                delay=False,
            )
        fh.setLevel(nivel_numerico)
        fh.setFormatter(fmt)

        ch = logging.StreamHandler()
        ch.setLevel(logging.WARNING)
        ch.setFormatter(fmt)

        root.addHandler(fh)
        root.addHandler(ch)

    log = logging.getLogger("autodocs")

    log.info("=" * 60)
    log.info("AutoDocs iniciando")
    log.info(f"  Python     : {sys.version}")
    log.info(f"  Executável : {sys.executable}")
    log.info(f"  Frozen     : {getattr(sys, 'frozen', False)}")
    log.info(f"  Base dir   : {_BASE}")
    log.info(f"  Log file   : {LOG_FILE}")
    log.info(f"  CWD        : {os.getcwd()}")
    log.info("=" * 60)


def instalar_exception_hook():
    """Captura exceções não tratadas e grava no log."""
    def _hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logging.getLogger("autodocs.UNHANDLED").critical(
            "Exceção não tratada", exc_info=(exc_type, exc_value, exc_tb)
        )
    sys.excepthook = _hook
