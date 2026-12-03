"""
tests/test_operacao_fase4.py — Testes da Fase 4 (fila assíncrona leve, migration 005, Redis e /readyz).
"""
from __future__ import annotations

import base64
import io
import os
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from PIL import Image, ImageDraw

from core import config as cfg_mod
from core.db import get_db_conn
from core.health import verificar_prontidao
from core.security import gerar_api_token
from services import auth, database, task_queue
from tests.base_case import AutoDocsBaseTestCase


def _png_assinatura_data_url() -> str:
    img = Image.new("RGBA", (320, 120), (255, 255, 255, 0))
    draw = ImageDraw.Draw(img)
    draw.line([(20, 90), (110, 30), (200, 80), (290, 25)], fill=(15, 23, 42, 255), width=4)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


class OperacaoFase4TestCase(AutoDocsBaseTestCase):
    @staticmethod
    def _headers_bearer(login: str, nivel: str, loja: str, nome: str) -> tuple[int, dict]:
        ok, msg = auth.criar_usuario(nome, login, "SenhaForte123", nivel, loja=loja)
        assert ok, msg
        with get_db_conn() as conn:
            conn.execute("UPDATE usuarios SET senha_padrao = 0 WHERE login = ?", (login,))
            row = conn.execute("SELECT id, senha_hash FROM usuarios WHERE login = ?", (login,)).fetchone()
        uid, shash = int(row[0]), str(row[1])
        return uid, {"Authorization": f"Bearer {gerar_api_token(uid, shash)}"}

    def test_task_queue_execucao_retry_e_falha(self):
        tentativas = {"n": 0}

        def _instavel():
            tentativas["n"] += 1
            if tentativas["n"] == 1:
                return False, "Falha transitória SMTP"
            return True, "Entregue na segunda tentativa"

        job_ok = task_queue.enfileirar_tarefa(
            "teste_retry",
            _instavel,
            max_tentativas=3,
            backoff_segundos=0.0,
            criado_por="Tester",
            resumo="Teste retry",
        )
        self.assertTrue(task_queue.aguardar_tarefas(timeout=5.0))
        info_ok = task_queue.obter_tarefa(job_ok)
        self.assertIsNotNone(info_ok)
        self.assertEqual(info_ok["status"], "concluido")
        self.assertEqual(info_ok["tentativas"], 2)
        self.assertTrue(info_ok["resultado"]["ok"])

        def _sempre_falha():
            raise RuntimeError("Erro permanente simulado")

        job_err = task_queue.enfileirar_tarefa(
            "teste_falha",
            _sempre_falha,
            max_tentativas=2,
            backoff_segundos=0.0,
            criado_por="Tester",
        )
        self.assertTrue(task_queue.aguardar_tarefas(timeout=5.0))
        info_err = task_queue.obter_tarefa(job_err)
        self.assertIsNotNone(info_err)
        self.assertEqual(info_err["status"], "falhou")
        self.assertEqual(info_err["tentativas"], 2)
        self.assertIn("Erro permanente simulado", info_err["erro"])

    def test_envio_assincrono_email_forms_e_anti_idor_jobs(self):
        with self.app.app_context():
            _, hdr_adm = self._headers_bearer("adm_f4", "admin", "*", "Admin Fase 4")
            _, hdr_ent = self._headers_bearer("ent_f4", "entrega-tecnica", "LOJA F4", "Entregador Fase 4")
            _, hdr_vend = self._headers_bearer("vend_f4", "vendedor", "LOJA F4", "Vendedor Outro")

        os.makedirs(os.path.join(self.lojas_dir, "LOJA F4", "RANGER"), exist_ok=True)
        database.salvar_config_loja("LOJA F4", {
            "smtp_host": "smtp.f4.com.br",
            "smtp_port": "587",
            "smtp_user": "f4@empresa.com.br",
            "smtp_pass": "segredo",
            "smtp_from": "f4@empresa.com.br",
            "smtp_nome": "Loja F4",
            "forms_url": "https://docs.google.com/forms/d/e/F4TEST/formResponse",
        })
        database.salvar_entrega({
            "hora": "09:00",
            "data_entrega": "05/12/2026",
            "veiculo": "RANGER",
            "cor": "BRANCA",
            "chassi": "9BFFASE4000000001",
            "vendedor": "Vendedor Loja",
            "nome": "Cliente Fase 4",
            "email": "cli_f4@example.com",
            "loja": "LOJA F4",
        }, "novo")
        eid = database.buscar_entregas(termo_busca="9BFFASE4000000001")[0][0]

        client = self.app.test_client()

        # 1) Finaliza termo para gerar PDF assinado, depois dispara envio assíncrono de e-mail
        r_fin = client.post(
            f"/entrega-digital/api/{eid}/finalizar",
            json={
                "km_entrega": "12",
                "emplacamento_opcao": "emplacado",
                "pular_checklist": True,
                "pular_pesquisa": True,
                "aceite_cliente": True,
                "assinatura_cliente": _png_assinatura_data_url(),
            },
            headers=hdr_ent,
        )
        self.assertEqual(r_fin.status_code, 200, r_fin.get_data(as_text=True))

        mock_smtp_cls = MagicMock()
        mock_srv = mock_smtp_cls.return_value.__enter__.return_value
        with patch("services.email_sender.smtplib.SMTP", mock_smtp_cls):
            r_email = client.post(
                f"/entrega-digital/api/{eid}/enviar-email",
                json={"email": "cli_f4@example.com", "assincrono": True},
                headers=hdr_ent,
            )
            self.assertEqual(r_email.status_code, 202, r_email.get_data(as_text=True))
            d_email = r_email.get_json()
            self.assertTrue(d_email["ok"])
            self.assertTrue(d_email["queued"])
            job_email = d_email["job_id"]
            self.assertTrue(task_queue.aguardar_tarefas(timeout=5.0))

        self.assertTrue(mock_srv.sendmail.called)
        r_job = client.get(f"/api/v1/jobs/{job_email}", headers=hdr_ent)
        self.assertEqual(r_job.status_code, 200)
        self.assertEqual(r_job.get_json()["data"]["status"], "concluido")

        # Anti-IDOR: outro vendedor sem relação não pode consultar a tarefa
        r_idor = client.get(f"/api/v1/jobs/{job_email}", headers=hdr_vend)
        self.assertEqual(r_idor.status_code, 403)
        self.assertEqual(r_idor.get_json()["error"]["code"], "FORBIDDEN")

        # 2) Envio de Google Forms em modo assíncrono
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.text = "ok"
        with patch("requests.post", return_value=fake_resp) as mock_post:
            r_forms = client.post(
                "/entregas/api/enviar-forms",
                json={"ids": [eid], "entregador": "Entregador Fase 4", "assincrono": True},
                headers=hdr_ent,
            )
            self.assertEqual(r_forms.status_code, 202, r_forms.get_data(as_text=True))
            job_forms = r_forms.get_json()["job_id"]
            self.assertTrue(task_queue.aguardar_tarefas(timeout=5.0))

        self.assertTrue(mock_post.called)
        r_job_f = client.get(f"/api/v1/jobs/{job_forms}", headers=hdr_adm)
        self.assertEqual(r_job_f.status_code, 200)
        self.assertEqual(r_job_f.get_json()["data"]["status"], "concluido")
        self.assertEqual(r_job_f.get_json()["data"]["resultado"]["sucessos"], 1)

        # OpenAPI publica os novos endpoints de jobs
        r_spec = client.get("/api/v1/openapi.json", headers=hdr_adm)
        self.assertEqual(r_spec.status_code, 200)
        paths_spec = r_spec.get_json()["paths"]
        self.assertIn("/api/v1/jobs", paths_spec)
        self.assertIn("/api/v1/jobs/{job_id}", paths_spec)

    def test_migration_005_indices_compostos_e_background_jobs(self):
        database.setup_inicial()
        versoes = [m["version"] for m in database.listar_migrations_aplicadas()]
        self.assertIn("005_indices_compostos_e_jobs", versoes)

        with get_db_conn(self.db_path) as conn:
            tabelas = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            indices = {
                r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }

        self.assertIn("background_jobs", tabelas)
        for idx_nome in (
            "idx_entregas_loja_status_data",
            "idx_entregas_vendedor_status",
            "idx_entregas_digitais_loja_status",
            "idx_assinaturas_docs_eid_tipo_status",
            "idx_log_acesso_login_ts",
            "idx_background_jobs_status_criado",
            "idx_background_jobs_usuario",
        ):
            self.assertIn(idx_nome, indices)

    def test_readyz_estendido_db_soffice_e_disco(self):
        client = self.app.test_client()
        for rota in ("/readyz", "/api/v1/readyz"):
            r = client.get(rota)
            self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
            d = r.get_json()
            self.assertEqual(d["status"], "ready")
            self.assertEqual(d["database"], "ok")
            self.assertIn("soffice", d)
            self.assertIn("disk", d)
            self.assertGreater(d["disk"]["free_mb"], 0)
            self.assertTrue(d["disk"]["ok"])

        # Simula disco criticamente baixo -> HTTP 503 degraded
        fake_usage = SimpleNamespace(total=1024 * 1024 * 100, used=1024 * 1024 * 90, free=1024 * 1024 * 10)
        with patch("core.health.shutil.disk_usage", return_value=fake_usage):
            payload_deg, code_deg = verificar_prontidao(min_disk_mb=100)
        self.assertEqual(code_deg, 503)
        self.assertEqual(payload_deg["status"], "degraded")
        self.assertFalse(payload_deg["disk"]["ok"])

    def test_config_redis_fallback_seguro(self):
        cfg_off = cfg_mod.resolver_config_redis("")
        self.assertFalse(cfg_off["ativo"])
        self.assertEqual(cfg_off["session_type"], "cachelib")
        self.assertEqual(cfg_off["ratelimit_uri"], "memory://")

        cfg_inv = cfg_mod.resolver_config_redis("redis://127.0.0.1:1/0")
        self.assertFalse(cfg_inv["ativo"])
        self.assertEqual(cfg_inv["session_type"], "cachelib")
        self.assertEqual(cfg_inv["ratelimit_uri"], "memory://")


if __name__ == "__main__":
    unittest.main()
