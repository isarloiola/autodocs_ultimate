"""
tests/test_lojas_quarentena.py — Testes de exclusão segura de lojas, impacto (409), quarentena e restauração.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from unittest.mock import patch

from docx import Document

from blueprints import configuracoes_bp as cfg_bp, docs_bp, entregas_bp as ent_bp
import core.paths as paths
from core.security import gerar_api_token
from services import auth, database
from tests.base_case import AutoDocsBaseTestCase


class LojasQuarentenaTestCase(AutoDocsBaseTestCase):
    def test_protecao_exclusao_loja_quarentena_e_restauracao(self):
        client = self.app.test_client()
        senha_adm = "SenhaExcAdmin123!"
        ok_adm, msg_adm = auth.criar_usuario("Admin Exclusao", "adm_exc", senha_adm, "admin", "")
        self.assertTrue(ok_adm, msg_adm)
        auth.autenticar("adm_exc", senha_adm)
        adm_id = auth.Sessao.usuario_id()
        auth.Sessao.encerrar()
        auth.alterar_senha(adm_id, senha_adm)
        udb = auth.buscar_usuario_para_zero_trust(adm_id)
        with self.app.app_context():
            tok_adm = gerar_api_token(udb["id"], udb["senha_hash"])
        hdr_adm = {"Authorization": f"Bearer {tok_adm}"}

        with tempfile.TemporaryDirectory() as loja_tmp, tempfile.TemporaryDirectory() as bkp_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "BACKUPS_DIR", bkp_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                # Cria loja completa com parâmetros, modelo e template
                self.assertEqual(client.post("/configuracoes/lojas/api/", json={"nome": "LOJA PROTEGIDA"}, headers=hdr_adm).status_code, 200)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/params",
                        json={
                            "loja": "LOJA PROTEGIDA",
                            "cnpj": "12.345.678/0001-99",
                            "app_name": "App Protegida",
                            "forms_url": "https://docs.google.com/forms/d/e/test/formResponse",
                        },
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )
                self.assertEqual(client.post("/configuracoes/lojas/api/LOJA%20PROTEGIDA/veiculos", json={"nome": "SUV_P"}, headers=hdr_adm).status_code, 200)

                buf_doc = io.BytesIO()
                d_tmp = Document()
                d_tmp.add_paragraph("Termo Protegido {{nome}}")
                d_tmp.save(buf_doc)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/LOJA%20PROTEGIDA/templates/SUV_P",
                        data={"template": (io.BytesIO(buf_doc.getvalue()), "termo_p.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )

                # Verifica UI do admin principal: sem forms_url global e com Zona de Perigo + Sistema & Backups
                c_web = self.app.test_client()
                self.assertEqual(c_web.post("/auth/login", json={"login": "adm_exc", "senha": senha_adm}).status_code, 200)
                html_adm = c_web.get("/configuracoes/").data.decode("utf-8")
                self.assertIn("Nova Loja", html_adm)
                self.assertIn("Sistema &amp; Backups", html_adm)
                self.assertIn("Zona de Perigo", html_adm)
                self.assertNotIn('x-model="form.forms_url"', html_adm)

                # 1. Diagnóstico de impacto inicial
                r_imp1 = client.get("/configuracoes/lojas/api/LOJA%20PROTEGIDA/impacto", headers=hdr_adm)
                self.assertEqual(r_imp1.status_code, 200)
                imp1 = r_imp1.get_json()
                self.assertEqual(imp1["modelos_qtd"], 1)
                self.assertEqual(imp1["templates_qtd"], 1)
                self.assertFalse(imp1["bloqueado"])

                # 2. Bloqueios de confirmação nominal e senha (400 / 403)
                env_ip = {"REMOTE_ADDR": "10.250.0.77"}
                self.assertEqual(
                    client.delete("/configuracoes/lojas/api/LOJA%20PROTEGIDA", json={}, headers=hdr_adm, environ_base=env_ip).status_code,
                    400,
                )
                self.assertEqual(
                    client.delete(
                        "/configuracoes/lojas/api/LOJA%20PROTEGIDA",
                        json={"confirmacao_nome": "ERRADA", "senha_atual": senha_adm},
                        headers=hdr_adm,
                        environ_base=env_ip,
                    ).status_code,
                    400,
                )
                self.assertEqual(
                    client.delete(
                        "/configuracoes/lojas/api/LOJA%20PROTEGIDA",
                        json={"confirmacao_nome": "LOJA PROTEGIDA", "senha_atual": "SenhaErrada123"},
                        headers=hdr_adm,
                        environ_base=env_ip,
                    ).status_code,
                    403,
                )

                # 3. Bloqueio de integridade (409) com usuário ativo na loja
                ok_ent, _ = auth.criar_usuario("Ent Protegida", "ent_prot", "SenhaEntP123!", "entrega-tecnica", loja="LOJA PROTEGIDA")
                self.assertTrue(ok_ent)
                ent_id = next(u["id"] for u in auth.listar_usuarios() if u["login"] == "ent_prot")
                r_blk_u = client.delete(
                    "/configuracoes/lojas/api/LOJA%20PROTEGIDA",
                    json={"confirmacao_nome": "LOJA PROTEGIDA", "senha_atual": senha_adm, "ciente": True},
                    headers=hdr_adm,
                    environ_base=env_ip,
                )
                self.assertEqual(r_blk_u.status_code, 409)
                self.assertTrue(r_blk_u.get_json()["impacto"]["bloqueado"])
                self.assertTrue(auth.atualizar_usuario(ent_id, "Ent Protegida", "entrega-tecnica", False, loja="LOJA PROTEGIDA")[0])

                # 4. Bloqueio de integridade (409) com entrega agendada em aberto
                ok_e, msg_e = database.salvar_entrega({
                    "hora": "11:00", "data_entrega": "10/12/2026", "veiculo": "SUV_P",
                    "cor": "BRANCA", "chassi": "9BFPROT0000000001", "vendedor": "Vend Prot",
                    "nome": "Cliente Prot", "loja": "LOJA PROTEGIDA",
                }, "novo")
                self.assertTrue(ok_e, msg_e)
                eid = database.buscar_entregas(termo_busca="9BFPROT0000000001")[0][0]
                r_blk_e = client.delete(
                    "/configuracoes/lojas/api/LOJA%20PROTEGIDA",
                    json={"confirmacao_nome": "LOJA PROTEGIDA", "senha_atual": senha_adm, "ciente": True},
                    headers=hdr_adm,
                    environ_base=env_ip,
                )
                self.assertEqual(r_blk_e.status_code, 409)

                # Conclui entrega (apenas histórico entregue restante) -> agora permite arquivar na quarentena
                self.assertTrue(database.mudar_status_entrega(eid, "entregue"))

                r_del_ok = client.delete(
                    "/configuracoes/lojas/api/LOJA%20PROTEGIDA",
                    json={"confirmacao_nome": "LOJA PROTEGIDA", "senha_atual": senha_adm, "ciente": True},
                    headers=hdr_adm,
                    environ_base=env_ip,
                )
                self.assertEqual(r_del_ok.status_code, 200, r_del_ok.get_json())
                del_data = r_del_ok.get_json()
                zip_name = del_data["arquivo_quarentena"]

                # Pasta e config.db limpos (sem loja fantasma), backups criados e histórico preservado
                self.assertFalse(os.path.exists(os.path.join(loja_tmp, "LOJA PROTEGIDA")))
                self.assertNotIn("LOJA PROTEGIDA", database.carregar_configs_lojas())
                self.assertNotIn("LOJA PROTEGIDA", client.get("/configuracoes/lojas/api/", headers=hdr_adm).get_json())
                self.assertTrue(os.path.isfile(os.path.join(bkp_tmp, "lojas_excluidas", zip_name)))
                self.assertTrue(os.path.isfile(os.path.join(bkp_tmp, del_data["backup_db"])))
                self.assertIsNotNone(database.buscar_registro_completo(eid))

                logs_alt = database.get_logs(20)
                self.assertTrue(any(l[2] == "EXCLUIR_LOJA" and "LOJA PROTEGIDA" in (l[4] or "") for l in logs_alt))
                logs_acc = auth.get_log_acesso(20)
                self.assertTrue(any(l["acao"] == "EXCLUIR_LOJA" and "LOJA PROTEGIDA" in (l["detalhe"] or "") for l in logs_acc))

                # 5. Listagem na quarentena e restauração integral
                quarentena = client.get("/configuracoes/lojas/api/quarentena", headers=hdr_adm).get_json()
                item_q = next(q for q in quarentena if q["arquivo"] == zip_name)
                self.assertEqual(item_q["loja"], "LOJA PROTEGIDA")
                self.assertEqual(item_q["modelos_qtd"], 1)
                self.assertEqual(item_q["templates_qtd"], 1)

                r_rest = client.post(
                    "/configuracoes/lojas/api/quarentena/restaurar",
                    json={"arquivo": zip_name},
                    headers=hdr_adm,
                )
                self.assertEqual(r_rest.status_code, 200, r_rest.get_json())
                self.assertTrue(os.path.isfile(os.path.join(loja_tmp, "LOJA PROTEGIDA", "SUV_P", "termo_p.docx")))
                self.assertTrue(os.path.isfile(os.path.join(loja_tmp, "LOJA PROTEGIDA", "config.json")))
                cfg_rest = database.carregar_configs_lojas().get("LOJA PROTEGIDA", {})
                self.assertEqual(cfg_rest.get("cnpj"), "12.345.678/0001-99")
                self.assertEqual(cfg_rest.get("app_name"), "App Protegida")
                self.assertIn("LOJA PROTEGIDA", client.get("/configuracoes/lojas/api/", headers=hdr_adm).get_json())
                self.assertFalse(os.path.exists(os.path.join(bkp_tmp, "lojas_excluidas", zip_name)))


if __name__ == "__main__":
    unittest.main()
