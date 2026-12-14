"""
tests/test_security_zero_trust.py — Testes de segurança Zero Trust, anti-traversal, hardening P0/P1 e utilitários.
"""
from __future__ import annotations

from datetime import datetime, timedelta
import io
import json
import os
import smtplib
import sqlite3
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from docx import Document

from blueprints import configuracoes_bp as cfg_bp, docs_bp, entregas_bp as ent_bp
from core.app_factory import create_app
from core import config as cfg_mod
import core.paths as paths
from core.security import gerar_api_token
from core.text_utils import aplicar_placeholders, converter_data_iso_para_br
from services import auth, contacts_db, database, email_sender
from tests.base_case import AutoDocsBaseTestCase


class SecurityZeroTrustTestCase(AutoDocsBaseTestCase):
    def test_paths_security_and_sanitization(self):
        self.assertTrue(paths.validar_nome_segmento("Ranger XLT"))
        self.assertFalse(paths.validar_nome_segmento("../etc"))
        self.assertFalse(paths.validar_nome_segmento("a/b"))
        self.assertFalse(paths.validar_nome_segmento("a\\b"))
        self.assertFalse(paths.validar_nome_segmento(""))

        base = self._tmp_dir.name
        self.assertIsNotNone(paths.caminho_seguro(base, "sub", "arq.docx"))
        self.assertIsNone(paths.caminho_seguro(base, "..", "fora.txt"))

        self.assertEqual(paths.sanitizar_nome_arquivo('João: /Teste*'), "João_Teste")
        self.assertEqual(paths.sanitizar_nome_arquivo("", "fallback"), "fallback")

    def test_text_utils(self):
        msg = "Olá {{nome}}, entrega em {{data}} ({{obs}})"
        out = aplicar_placeholders(msg, {
            "nome": "Maria",
            "data_entrega": "20/05/2026",
            "observacoes": "Sem obs",
        })
        self.assertEqual(out, "Olá Maria, entrega em 20/05/2026 (Sem obs)")
        self.assertEqual(converter_data_iso_para_br("2026-05-20"), "20/05/2026")
        self.assertEqual(converter_data_iso_para_br("20/05/2026"), "20/05/2026")
        self.assertIsNone(converter_data_iso_para_br(""))

    def test_api_first_and_zero_trust(self):
        client = self.app.test_client()

        # Healthchecks públicos
        self.assertEqual(client.get("/healthz").status_code, 200)
        self.assertEqual(client.get("/readyz").status_code, 200)
        self.assertEqual(client.get("/api/v1/healthz").status_code, 200)
        self.assertEqual(client.get("/api/v1/readyz").status_code, 200)

        # Sem token -> 401 JSON padronizado
        r_unauth = client.get("/api/v1/entregas")
        self.assertEqual(r_unauth.status_code, 401)
        self.assertEqual(r_unauth.get_json()["error"]["code"], "UNAUTHORIZED")

        # Cria dois vendedores para testar Anti-IDOR e revogação imediata
        ok1, _ = auth.criar_usuario("Vend Alpha", "vend_alpha", "SenhaAlpha123", "vendedor", loja="LOJA ALPHA")
        ok2, _ = auth.criar_usuario("Vend Beta", "vend_beta", "SenhaBeta123", "vendedor", loja="LOJA ALPHA")
        self.assertTrue(ok1 and ok2)

        # Cria entrega pertencente a Vend Alpha
        database.salvar_entrega({
            "hora": "11:00",
            "data_entrega": "29/05/2026",
            "veiculo": "RANGER",
            "cor": "PRETA",
            "chassi": "9BFZT000000000001",
            "vendedor": "Vend Alpha",
            "nome": "Cliente Alpha",
            "loja": "LOJA ALPHA",
        }, "novo")
        eid_alpha = database.buscar_entregas(termo_busca="9BFZT000000000001")[0][0]

        # Login Bearer de Vend Beta
        r_login_beta = client.post("/api/v1/auth/login", json={
            "login": "vend_beta",
            "senha": "SenhaBeta123",
        })
        self.assertEqual(r_login_beta.status_code, 200)
        token_beta = r_login_beta.get_json()["data"]["token"]
        headers_beta = {"Authorization": f"Bearer {token_beta}"}

        # Verifica headers Zero Trust (X-Request-ID e Cache-Control: no-store)
        r_me = client.get("/api/v1/auth/me", headers=headers_beta)
        self.assertEqual(r_me.status_code, 200)
        self.assertTrue(r_me.headers.get("X-Request-ID"))
        self.assertIn("no-store", r_me.headers.get("Cache-Control", ""))

        # Anti-IDOR: Vend Beta tenta acessar entrega de Vend Alpha -> 403
        r_idor_v1 = client.get(f"/api/v1/entregas/{eid_alpha}", headers=headers_beta)
        self.assertEqual(r_idor_v1.status_code, 403)
        r_idor_web = client.get(f"/entregas/api/{eid_alpha}", headers=headers_beta)
        self.assertEqual(r_idor_web.status_code, 403)

        # Revogação imediata: alterar senha de Vend Beta invalida o Bearer token atual
        uid_beta = r_login_beta.get_json()["data"]["user"]["id"]
        auth.alterar_senha(uid_beta, "NovaSenhaBeta123!")
        r_revoked = client.get("/api/v1/auth/me", headers=headers_beta)
        self.assertEqual(r_revoked.status_code, 401)

    def test_p0_security_fixes(self):
        client = self.app.test_client()

        def _criar_token(nome, login, senha, nivel, loja, gerente_ids=None):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, gerente_ids=gerente_ids, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                return uid, gerar_api_token(udb["id"], udb["senha_hash"])

        _, tok_adm = _criar_token("Admin P0", "adm_p0", "SenhaP0Admin123", "admin", "")
        uid_ent_a, tok_ent_a = _criar_token("Ent P0 Alpha", "ent_p0_a", "SenhaP0Ent123", "entrega-tecnica", "LOJA ALPHA")
        _, tok_ent_g = _criar_token("Ent P0 Gamma", "ent_p0_g", "SenhaP0Ent123", "entrega-tecnica", "LOJA GAMMA")
        _, tok_con = _criar_token("Cons P0", "cons_p0", "SenhaP0Cons123", "consultor", "LOJA ALPHA")
        _, tok_vend = _criar_token("Vend P0", "vend_p0", "SenhaP0Vend123", "vendedor", "LOJA ALPHA", gerente_ids=[uid_ent_a])

        # 1. Proteção de /configuracoes/lojas/api/params e mascaramento de smtp_pass
        for tok in (tok_vend, tok_con, tok_ent_a):
            self.assertEqual(
                client.get("/configuracoes/lojas/api/params", headers={"Authorization": f"Bearer {tok}"}).status_code,
                403,
            )

        with tempfile.TemporaryDirectory() as loja_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                r_save_p = client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA P0",
                        "cnpj": "11.111.111/0001-11",
                        "smtp_host": "smtp.loja.local",
                        "smtp_port": "587",
                        "smtp_user": "loja@teste.com",
                        "smtp_pass": "SenhaSecretaSmtp123",
                        "smtp_from": "loja@teste.com",
                        "smtp_nome": "Loja P0",
                    },
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                self.assertEqual(r_save_p.status_code, 200)

                r_get_p = client.get("/configuracoes/lojas/api/params", headers={"Authorization": f"Bearer {tok_adm}"})
                self.assertEqual(r_get_p.status_code, 200)
                params_adm = r_get_p.get_json()
                self.assertEqual(params_adm["LOJA P0"]["smtp_pass"], "")
                self.assertTrue(params_adm["LOJA P0"]["smtp_pass_definida"])

                # Re-salvar outro campo com smtp_pass vazio preserva a senha existente
                client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA P0",
                        "cnpj": "22.222.222/0001-22",
                        "smtp_host": "smtp.loja.local",
                        "smtp_port": "587",
                        "smtp_user": "loja@teste.com",
                        "smtp_pass": "",
                    },
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                self.assertEqual(
                    database.carregar_configs_lojas()["LOJA P0"]["smtp_pass"],
                    "SenhaSecretaSmtp123",
                )

                # 2. Mascaramento de smtp_pass global em /configuracoes/api/
                client.post(
                    "/configuracoes/api/",
                    json={
                        "smtp_host": "smtp.global.local",
                        "smtp_port": "587",
                        "smtp_user": "global@teste.com",
                        "smtp_pass": "GlobalPass123",
                        "smtp_from": "global@teste.com",
                    },
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                cfg_global = client.get("/configuracoes/api/", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
                self.assertEqual(cfg_global["smtp_pass"], "")
                self.assertTrue(cfg_global["smtp_pass_definida"])
                cfg_key = client.get("/configuracoes/api/?chave=smtp_pass", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
                self.assertEqual(cfg_key["valor"], "")
                self.assertTrue(cfg_key["definida"])
                client.post(
                    "/configuracoes/api/",
                    json={"smtp_host": "smtp2.global.local", "smtp_pass": ""},
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                self.assertEqual(database.get_config("smtp_pass"), "GlobalPass123")

                # 3. email_sender lê chaves globais EN, fallback PT e config.json da loja
                cfg_en = email_sender.get_smtp_config(database.get_config)
                self.assertEqual(cfg_en["host"], "smtp2.global.local")
                self.assertEqual(cfg_en["porta"], 587)
                self.assertEqual(cfg_en["usuario"], "global@teste.com")
                self.assertEqual(cfg_en["senha"], "GlobalPass123")

                os.makedirs(os.path.join(loja_tmp, "LOJA DISCO SMTP"), exist_ok=True)
                with open(os.path.join(loja_tmp, "LOJA DISCO SMTP", "config.json"), "w", encoding="utf-8") as f:
                    json.dump({
                        "smtp_host": "smtp.disco.local",
                        "smtp_port": "465",
                        "smtp_user": "disco@teste.com",
                        "smtp_pass": "DiscoPass465",
                        "smtp_from": "disco@teste.com",
                        "smtp_nome": "Loja Disco",
                    }, f)
                cfg_loja = email_sender.get_smtp_config(database.get_config, loja="LOJA DISCO SMTP")
                self.assertEqual(cfg_loja["host"], "smtp.disco.local")
                self.assertEqual(cfg_loja["porta"], 465)
                self.assertFalse(cfg_loja["tls"])
                self.assertEqual(cfg_loja["senha"], "DiscoPass465")

                pt_only = {
                    "smtp_host": "smtp.pt.local",
                    "smtp_porta": "587",
                    "smtp_usuario": "pt@teste.com",
                    "smtp_senha": "PtPass123",
                    "smtp_remetente": "pt@teste.com",
                }
                cfg_pt = email_sender.get_smtp_config(lambda k, d="": pt_only.get(k, d))
                self.assertEqual(cfg_pt["usuario"], "pt@teste.com")
                self.assertEqual(cfg_pt["senha"], "PtPass123")

                # 4. Path traversal e Anti-IDOR em /docs/upload-template e DELETE /docs/template
                buf_doc = io.BytesIO()
                d_tmp = Document()
                d_tmp.add_paragraph("Teste")
                d_tmp.save(buf_doc)
                doc_bytes = buf_doc.getvalue()

                r_cross_up = client.post(
                    "/docs/upload-template/RANGER",
                    data={"loja": "LOJA GAMMA", "template": (io.BytesIO(doc_bytes), "t.docx")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_ent_a}"},
                )
                self.assertEqual(r_cross_up.status_code, 403)

                r_trav_up = client.post(
                    "/docs/upload-template/..",
                    data={"loja": "LOJA ALPHA", "template": (io.BytesIO(doc_bytes), "t.docx")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                self.assertEqual(r_trav_up.status_code, 400)

                r_adm_up = client.post(
                    "/docs/upload-template/RANGER",
                    data={"loja": "LOJA GAMMA", "template": (io.BytesIO(doc_bytes), "termo_p0.docx")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_adm}"},
                )
                self.assertEqual(r_adm_up.status_code, 200)

                r_cross_del = client.delete(
                    "/docs/template/RANGER/termo_p0.docx?loja=LOJA%20GAMMA",
                    headers={"Authorization": f"Bearer {tok_ent_a}"},
                )
                self.assertEqual(r_cross_del.status_code, 403)

                r_same_del = client.delete(
                    "/docs/template/RANGER/termo_p0.docx?loja=LOJA%20GAMMA",
                    headers={"Authorization": f"Bearer {tok_ent_g}"},
                )
                self.assertEqual(r_same_del.status_code, 200)

        # 5. Anti-XSS no chat (bot escapa payload sem remover tags de formatação + template usa x-text para user)
        hdr_vend = {"Authorization": f"Bearer {tok_vend}"}
        html_chat = client.get("/chat/", headers=hdr_vend).data.decode("utf-8")
        self.assertIn("msg.role === 'user'", html_chat)
        self.assertIn('x-text="msg.text"', html_chat)
        r_chat_init = client.post("/chat/api/iniciar", json={"sessao_id": 0}, headers=hdr_vend)
        self.assertEqual(r_chat_init.status_code, 200)
        self.assertEqual(r_chat_init.get_json()["step"], "nome")
        xss_nome = "<img src=x onerror=alert(1)>"
        for msg_txt in [xss_nome, "não", "xss@teste.com", "CARRO_XSS_TESTE", "não", "VD", "29/11/2026", "14:00", "não", "não", "não"]:
            resp_c = client.post("/chat/api/mensagem", json={"texto": msg_txt, "sessao_id": 0}, headers=hdr_vend)
            self.assertEqual(resp_c.status_code, 200)
        resumo_json = resp_c.get_json()
        self.assertEqual(resumo_json["step"], "resumo")
        resumo_txt = resumo_json["resposta"]
        self.assertNotIn("<img src=x onerror=alert(1)>", resumo_txt)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", resumo_txt)
        self.assertIn("<b>Resumo do agendamento:</b>", resumo_txt)

        # 6. Anti-IDOR cross-store em POST /solicitacoes/api/<id>/recusar
        ag_gamma_id = database.criar_agendamento_chat(
            criado_por="vend_p0", nome_vendedor="Vend P0", nome_cliente="Cliente Recusa",
            veiculo="RANGER", data_desejada="30/11/2026", hora_desejada="10:00",
            loja="LOJA GAMMA",
        )
        self.assertEqual(
            client.post(
                f"/solicitacoes/api/{ag_gamma_id}/recusar",
                json={"motivo": "Tentativa cross-store"},
                headers={"Authorization": f"Bearer {tok_ent_a}"},
            ).status_code,
            403,
        )
        self.assertEqual(
            client.post(
                f"/solicitacoes/api/{ag_gamma_id}/recusar",
                json={"motivo": "Recusado pela loja correta"},
                headers={"Authorization": f"Bearer {tok_ent_g}"},
            ).status_code,
            200,
        )
        self.assertEqual(database.get_agendamento_chat(ag_gamma_id)["status"], "recusado")

    def test_p1_scalability_backup_audit_and_hardening(self):
        client = self.app.test_client()

        def _criar_token(nome, login, senha, nivel, loja):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                return uid, gerar_api_token(udb["id"], udb["senha_hash"])

        adm_id, tok_adm = _criar_token("Admin P1", "adm_p1", "SenhaP1Adm123", "admin", "")
        _, tok_ent = _criar_token("Entregador Auditor P1", "ent_p1", "SenhaP1Ent123", "entrega-tecnica", "LOJA P1")

        # 1. registrar_log grava nome do usuário autenticado na requisição Flask
        r_cr = client.post(
            "/entregas/api/",
            json={
                "hora": "09:00",
                "data_entrega": "28/11/2026",
                "veiculo": "RANGER",
                "cor": "BRANCA",
                "chassi": "9BFP1AUDITOR00001",
                "vendedor": "Vend Auditor",
                "nome": "Cliente Auditoria",
                "loja": "LOJA P1",
            },
            headers={"Authorization": f"Bearer {tok_ent}"},
        )
        self.assertEqual(r_cr.status_code, 200)
        logs = database.get_logs(10)
        self.assertTrue(any(l[1] == "Entregador Auditor P1" and l[2] == "INSERIR" for l in logs))

        # 2. Impede autoexclusão do admin via API
        r_self_del = client.delete(f"/usuarios/api/{adm_id}", headers={"Authorization": f"Bearer {tok_adm}"})
        self.assertEqual(r_self_del.status_code, 400)
        self.assertIsNotNone(auth.buscar_usuario(adm_id))

        # 3. Senha mínima de 8 caracteres em criar_usuario, /auth/cadastrar e /usuarios/api/criar-vendedor
        ok_curta, msg_curta = auth.criar_usuario("Curta", "curta_u", "123456", "vendedor", loja="LOJA P1")
        self.assertFalse(ok_curta)
        self.assertIn("8", msg_curta)

        r_cad_curta = client.post(
            "/auth/cadastrar",
            json={
                "nome": "Cad Curta", "login": "cad_curta", "senha": "123456",
                "nivel": "vendedor", "loja": "LOJA P1",
                "cpf": "444.555.666-01", "email": "curta@teste.com", "telefone": "11999990001",
            },
            environ_base={"REMOTE_ADDR": "10.250.0.21"},
        )
        self.assertEqual(r_cad_curta.status_code, 400)

        r_vend_curta = client.post(
            "/usuarios/api/criar-vendedor",
            json={
                "nome": "Vend Curta", "login": "vend_curta", "senha": "123456",
                "cpf": "444.555.666-02", "email": "vcurta@teste.com", "telefone": "11999990002",
            },
            headers={"Authorization": f"Bearer {tok_ent}"},
        )
        self.assertEqual(r_vend_curta.status_code, 400)

        # 4. fazer_backup WAL-safe cria entregas e config válidos com integrity_check OK
        with tempfile.TemporaryDirectory() as bkp_tmp:
            with patch.object(database, "BACKUPS_DIR", bkp_tmp):
                bkp_path = database.fazer_backup()
                self.assertTrue(os.path.isfile(bkp_path))
                arqs = os.listdir(bkp_tmp)
                self.assertTrue(any(f.startswith("entregas_") and f.endswith(".db") for f in arqs))
                self.assertTrue(any(f.startswith("config_") and f.endswith(".db") for f in arqs))

                c_bkp = sqlite3.connect(bkp_path)
                try:
                    self.assertEqual(c_bkp.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                    self.assertGreater(c_bkp.execute("SELECT COUNT(*) FROM entregas").fetchone()[0], 0)
                finally:
                    c_bkp.close()

        # 5. Paginação opcional ?limit=1&offset=0 em /api/v1/entregas e /entregas/api/
        r_v1_pag = client.get("/api/v1/entregas?limit=1&offset=0", headers={"Authorization": f"Bearer {tok_adm}"})
        self.assertEqual(r_v1_pag.status_code, 200)
        d_v1_pag = r_v1_pag.get_json()
        self.assertEqual(len(d_v1_pag["data"]), 1)
        self.assertEqual(d_v1_pag["meta"]["limit"], 1)
        self.assertEqual(d_v1_pag["meta"]["offset"], 0)

        r_web_pag = client.get("/entregas/api/?limit=1&offset=0", headers={"Authorization": f"Bearer {tok_adm}"})
        self.assertEqual(r_web_pag.status_code, 200)
        self.assertEqual(len(r_web_pag.get_json()), 1)

        # 6. entregas_pendentes_48h() sem N+1 e ignorando confirmação status='Falhou'
        hoje_br = datetime.now().strftime("%d/%m/%Y")
        amanha_br = (datetime.now() + timedelta(days=1)).strftime("%d/%m/%Y")
        database.salvar_entrega({
            "hora": "10:00", "data_entrega": hoje_br, "veiculo": "RANGER",
            "cor": "AZUL", "chassi": "9BFP148HFALHOU001", "vendedor": "Vend 48h",
            "nome": "Cliente Pendente Falhou", "loja": "LOJA 48H",
        }, "novo")
        database.salvar_entrega({
            "hora": "11:00", "data_entrega": amanha_br, "veiculo": "RANGER",
            "cor": "PRETA", "chassi": "9BFP148HOK0000002", "vendedor": "Vend 48h",
            "nome": "Cliente Confirmado", "loja": "LOJA 48H",
        }, "novo")
        eid_falhou = database.buscar_entregas(termo_busca="9BFP148HFALHOU001")[0][0]
        eid_ok = database.buscar_entregas(termo_busca="9BFP148HOK0000002")[0][0]
        contacts_db.registrar_confirmacao(eid_falhou, None, "Cli Falhou", "Email", "msg", status="Falhou")
        contacts_db.registrar_confirmacao(eid_ok, None, "Cli OK", "Email", "msg", status="Enviado")

        pends = contacts_db.entregas_pendentes_48h(loja_filtro="LOJA 48H")
        pend_ids = {p["id"] for p in pends}
        self.assertIn(eid_falhou, pend_ids)
        self.assertNotIn(eid_ok, pend_ids)

        # 7. Chunking em buscar_campos_extras_entregas (>500 IDs)
        extras = database.buscar_campos_extras_entregas(list(range(1, 650)))
        self.assertIn(eid_ok, extras)

        # 8. Rate limit em POST /auth/cadastrar (IP dedicado para não afetar outros testes)
        codes = []
        for _ in range(12):
            r_rl = client.post(
                "/auth/cadastrar",
                json={"nome": "", "login": ""},
                environ_base={"REMOTE_ADDR": "10.250.0.99"},
            )
            codes.append(r_rl.status_code)
        self.assertIn(429, codes)

        # 9. ProductionConfig exige SECRET_KEY explícito (fail-fast)
        with patch.object(cfg_mod.ProductionConfig, "SECRET_KEY", ""):
            with self.assertRaises(RuntimeError):
                create_app("production")

    def test_smtp_por_loja_seguranca_cc_e_envio_teste(self):
        client = self.app.test_client()
        ok, msg = auth.criar_usuario("Admin SMTP", "adm_smtp", "SenhaSmtpAdm123!", "admin", "")
        self.assertTrue(ok, msg)
        ok_l, msg_l = auth.autenticar("adm_smtp", "SenhaSmtpAdm123!")
        self.assertTrue(ok_l, msg_l)
        uid_adm = auth.Sessao.usuario_id()
        auth.Sessao.encerrar()
        udb = auth.buscar_usuario_para_zero_trust(uid_adm)
        with self.app.app_context():
            tok_adm = gerar_api_token(udb["id"], udb["senha_hash"])
        hdr = {"Authorization": f"Bearer {tok_adm}"}

        # 1. Parser de múltiplos e-mails
        validos, invalidos = email_sender.parse_lista_emails(
            "cli1@emp.com; CLI1@EMP.COM,\n cli2@emp.com invalido@ semarroba"
        )
        self.assertEqual(validos, ["cli1@emp.com", "cli2@emp.com"])
        self.assertEqual(invalidos, ["invalido@", "semarroba"])

        with tempfile.TemporaryDirectory() as loja_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                # Rejeições 400 para porta, segurança, from e CC inválidos
                for campo_bad in (
                    {"smtp_port": "99999"},
                    {"smtp_security": "TLS_DESCONHECIDO"},
                    {"smtp_from": "remetente_invalido"},
                    {"smtp_cc_lista": ["ok@teste.com", "invalido@"]},
                ):
                    r_bad = client.post(
                        "/configuracoes/lojas/api/params",
                        json={"loja": "LOJA SMTP", **campo_bad},
                        headers=hdr,
                    )
                    self.assertEqual(r_bad.status_code, 400, campo_bad)

                # Salvar SMTP com segurança explícita e CC em lista (deduplicado)
                r_ok = client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA SMTP",
                        "smtp_host": "smtp.office365.com",
                        "smtp_port": "587",
                        "smtp_security": "STARTTLS",
                        "smtp_user": "entregas@loja.com.br",
                        "smtp_pass": "SenhaApp123",
                        "smtp_from": "entregas@loja.com.br",
                        "smtp_nome": "Loja SMTP",
                        "smtp_cc_lista": ["copia1@loja.com.br", "COPIA1@LOJA.COM.BR", "copia2@loja.com.br"],
                    },
                    headers=hdr,
                )
                self.assertEqual(r_ok.status_code, 200, r_ok.get_json())
                d_ok = r_ok.get_json()
                self.assertTrue(d_ok["smtp_pass_definida"])
                self.assertEqual(d_ok["smtp_security"], "STARTTLS")
                self.assertEqual(d_ok["smtp_cc_lista"], ["copia1@loja.com.br", "copia2@loja.com.br"])

                r_get = client.get("/configuracoes/lojas/api/params", headers=hdr).get_json()
                self.assertEqual(r_get["LOJA SMTP"]["smtp_pass"], "")
                self.assertTrue(r_get["LOJA SMTP"]["smtp_pass_definida"])
                self.assertEqual(r_get["LOJA SMTP"]["smtp_security"], "STARTTLS")
                self.assertEqual(r_get["LOJA SMTP"]["smtp_cc_lista"], ["copia1@loja.com.br", "copia2@loja.com.br"])

                # Envio STARTTLS com múltiplos destinatários + CC (deduplicando copia1) e 2º ehlo()
                fake_srv = MagicMock()
                fake_srv.sendmail.return_value = {}
                fake_ctx = MagicMock()
                fake_ctx.__enter__.return_value = fake_srv
                fake_ctx.__exit__.return_value = False

                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    ok_send, msg_send = email_sender.enviar_email(
                        destinatario_email="cli1@teste.com; copia1@loja.com.br",
                        assunto="Confirmação",
                        corpo="Olá",
                        get_config_fn=database.get_config,
                        loja="LOJA SMTP",
                    )
                    self.assertTrue(ok_send, msg_send)
                    self.assertGreaterEqual(fake_srv.ehlo.call_count, 2)
                    fake_srv.starttls.assert_called_once()
                    _, to_addrs, raw_msg = fake_srv.sendmail.call_args.args
                    self.assertEqual(to_addrs, ["cli1@teste.com", "copia1@loja.com.br", "copia2@loja.com.br"])
                    self.assertIn("To: cli1@teste.com, copia1@loja.com.br", raw_msg)
                    self.assertIn("Cc: copia2@loja.com.br", raw_msg)

                # Teste de recusa parcial no SMTP
                fake_srv.sendmail.return_value = {"copia2@loja.com.br": (550, b"Mailbox unavailable")}
                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    ok_parcial, msg_parcial = email_sender.enviar_email(
                        destinatario_email="cli1@teste.com",
                        assunto="Teste",
                        corpo="Olá",
                        get_config_fn=database.get_config,
                        loja="LOJA SMTP",
                    )
                    self.assertFalse(ok_parcial)
                    self.assertIn("recusou", msg_parcial)

                # Endpoint testar-smtp com envio real de teste
                fake_srv.sendmail.return_value = {}
                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    r_test_env = client.post(
                        "/configuracoes/api/testar-smtp",
                        json={"loja": "LOJA SMTP", "enviar_teste": True, "destinatario": "teste@loja.com.br"},
                        headers=hdr,
                    )
                    self.assertEqual(r_test_env.status_code, 200, r_test_env.get_json())
                    self.assertIn("E-mail de teste enviado", r_test_env.get_json()["msg"])
                    # Envio de teste não inclui CC automático
                    _, to_addrs_teste, _ = fake_srv.sendmail.call_args.args
                    self.assertEqual(to_addrs_teste, ["teste@loja.com.br"])

                # Diagnóstico amigável: erro 535 e SendAsDenied
                fake_srv.login.side_effect = smtplib.SMTPAuthenticationError(535, b"5.7.3 Authentication unsuccessful")
                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    r_auth_err = client.post(
                        "/configuracoes/api/testar-smtp",
                        json={"loja": "LOJA SMTP"},
                        headers=hdr,
                    )
                    self.assertEqual(r_auth_err.status_code, 400)
                    self.assertIn("535", r_auth_err.get_json()["msg"])

                fake_srv.login.side_effect = None
                fake_srv.sendmail.side_effect = smtplib.SMTPDataError(
                    554, b"5.2.252 SendAsDenied; entregas@loja.com.br not allowed to send as outro@loja.com.br"
                )
                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    r_send_as = client.post(
                        "/configuracoes/api/testar-smtp",
                        json={"loja": "LOJA SMTP", "enviar_teste": True, "destinatario": "teste@loja.com.br"},
                        headers=hdr,
                    )
                    self.assertEqual(r_send_as.status_code, 400)
                    self.assertIn("SendAsDenied", r_send_as.get_json()["msg"])

                # Modo SSL e Nenhuma + limpar_smtp_pass
                fake_srv.sendmail.side_effect = None
                r_ssl = client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA SSL",
                        "smtp_host": "smtp.ssl.local",
                        "smtp_port": "465",
                        "smtp_security": "SSL",
                        "smtp_user": "ssl@loja.com.br",
                        "smtp_pass": "PassSSL",
                    },
                    headers=hdr,
                )
                self.assertEqual(r_ssl.status_code, 200)
                with patch.object(email_sender.smtplib, "SMTP_SSL", return_value=fake_ctx) as mock_ssl:
                    ok_ssl, msg_ssl = email_sender.enviar_email(
                        destinatario_email="cli@teste.com",
                        assunto="SSL",
                        corpo="Corpo",
                        get_config_fn=database.get_config,
                        loja="LOJA SSL",
                    )
                    self.assertTrue(ok_ssl, msg_ssl)
                    mock_ssl.assert_called_once()

                r_relay = client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA RELAY",
                        "smtp_host": "relay.interno.local",
                        "smtp_port": "25",
                        "smtp_security": "Nenhuma",
                        "smtp_user": "",
                        "smtp_from": "autodocs@empresa.com.br",
                    },
                    headers=hdr,
                )
                self.assertEqual(r_relay.status_code, 200)
                fake_srv.reset_mock()
                with patch.object(email_sender.smtplib, "SMTP", return_value=fake_ctx):
                    ok_rel, msg_rel = email_sender.enviar_email(
                        destinatario_email="cli@teste.com",
                        assunto="Relay",
                        corpo="Corpo",
                        get_config_fn=database.get_config,
                        loja="LOJA RELAY",
                    )
                    self.assertTrue(ok_rel, msg_rel)
                    fake_srv.starttls.assert_not_called()
                    fake_srv.login.assert_not_called()

                # limpar_smtp_pass remove senha salva
                r_clr = client.post(
                    "/configuracoes/lojas/api/params",
                    json={
                        "loja": "LOJA SMTP",
                        "smtp_host": "smtp.office365.com",
                        "smtp_port": "587",
                        "smtp_security": "STARTTLS",
                        "smtp_user": "entregas@loja.com.br",
                        "smtp_pass": "",
                        "limpar_smtp_pass": True,
                    },
                    headers=hdr,
                )
                self.assertEqual(r_clr.status_code, 200)
                self.assertFalse(r_clr.get_json()["smtp_pass_definida"])
                self.assertEqual(database.carregar_configs_lojas()["LOJA SMTP"]["smtp_pass"], "")


if __name__ == "__main__":
    unittest.main()
