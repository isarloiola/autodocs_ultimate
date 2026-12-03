"""
tests/base_case.py — Classe base isolada para os testes modulares do AutoDocs.

Isola bancos SQLite (`entregas.db`, `config.db`), pastas de lojas/assinaturas/backups/sessões,
aguarda eventuais tarefas assíncronas ao finalizar e reseta o rate limiter entre classes.
"""
from __future__ import annotations

import gc
import os
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import blueprints.configuracoes_bp as configuracoes_bp
import blueprints.docs_bp as docs_bp
import blueprints.entregas_bp as entregas_bp
import core.config as cfg_mod
import core.paths as paths
from core.app_factory import create_app
from core.extensions import limiter
from services import auth, contacts_db, database, task_queue


class AutoDocsBaseTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls._tmp_dir.name, "test_entregas.db")
        cls.cfg_path = os.path.join(cls._tmp_dir.name, "test_config.db")
        cls.lojas_dir = os.path.join(cls._tmp_dir.name, "lojas")
        cls.assinaturas_dir = os.path.join(cls._tmp_dir.name, "assinaturas")
        cls.backups_dir = os.path.join(cls._tmp_dir.name, "backups")
        cls.session_dir = os.path.join(cls._tmp_dir.name, "flask_session")
        for pasta in (cls.lojas_dir, cls.assinaturas_dir, cls.backups_dir, cls.session_dir):
            os.makedirs(pasta, exist_ok=True)

        cls._orig_state = [
            (paths, "DB_NAME", paths.DB_NAME),
            (paths, "CONFIG_DB", paths.CONFIG_DB),
            (paths, "PASTA_ARQUIVOS", paths.PASTA_ARQUIVOS),
            (paths, "ASSINATURAS_DIR", paths.ASSINATURAS_DIR),
            (paths, "BACKUPS_DIR", paths.BACKUPS_DIR),
            (paths, "SESSION_DIR", paths.SESSION_DIR),
            (database, "DB_NAME", database.DB_NAME),
            (database, "CONFIG_DB", database.CONFIG_DB),
            (database, "PASTA_ARQUIVOS", database.PASTA_ARQUIVOS),
            (database, "BACKUPS_DIR", database.BACKUPS_DIR),
            (auth, "DB_NAME", auth.DB_NAME),
            (auth, "CONFIG_DB", auth.CONFIG_DB),
            (contacts_db, "DB_NAME", contacts_db.DB_NAME),
            (configuracoes_bp, "PASTA_ARQ", configuracoes_bp.PASTA_ARQ),
            (docs_bp, "PASTA_ARQ", docs_bp.PASTA_ARQ),
            (entregas_bp, "PASTA_ARQ", entregas_bp.PASTA_ARQ),
            (cfg_mod.Config, "SESSION_DIR", getattr(cfg_mod.Config, "SESSION_DIR", paths.SESSION_DIR)),
        ]

        paths.DB_NAME = cls.db_path
        paths.CONFIG_DB = cls.cfg_path
        paths.PASTA_ARQUIVOS = cls.lojas_dir
        paths.ASSINATURAS_DIR = cls.assinaturas_dir
        paths.BACKUPS_DIR = cls.backups_dir
        paths.SESSION_DIR = cls.session_dir
        database.DB_NAME = cls.db_path
        database.CONFIG_DB = cls.cfg_path
        database.PASTA_ARQUIVOS = cls.lojas_dir
        database.BACKUPS_DIR = cls.backups_dir
        auth.DB_NAME = cls.db_path
        auth.CONFIG_DB = cls.cfg_path
        contacts_db.DB_NAME = cls.db_path
        configuracoes_bp.PASTA_ARQ = cls.lojas_dir
        docs_bp.PASTA_ARQ = cls.lojas_dir
        entregas_bp.PASTA_ARQ = cls.lojas_dir
        cfg_mod.Config.SESSION_DIR = cls.session_dir

        try:
            limiter.reset()
        except Exception:
            pass

        database.setup_inicial()

        cls.app = create_app("development")
        cls.app.config["WTF_CSRF_ENABLED"] = False
        cls.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        task_queue.aguardar_tarefas(timeout=5.0)
        for obj, attr, orig_val in getattr(cls, "_orig_state", []):
            setattr(obj, attr, orig_val)
        gc.collect()
        try:
            cls._tmp_dir.cleanup()
        except Exception:
            pass
