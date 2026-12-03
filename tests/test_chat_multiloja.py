"""
tests/test_chat_multiloja.py — Testes do fluxo stateless de Chat multi-loja, migração e templates.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from unittest.mock import patch

from docx import Document

from blueprints import chat_bp, configuracoes_bp as cfg_bp, docs_bp, entregas_bp as ent_bp
import core.paths as paths
from core.security import gerar_api_token
from services import auth, database
from tests.base_case import AutoDocsBaseTestCase


class ChatMultilojaTestCase(AutoDocsBaseTestCase):
    def test_chat_sessions_stateless_persistence(self):
        user = {"id": 999, "login": "vend_alpha", "nome": "Vend Alpha", "nivel": "vendedor"}
        sess = chat_bp._inicializar(999, user, 0)
        self.assertIsNotNone(sess)
        carregado = database.carregar_chat_sessoes(999)
        self.assertIn(0, carregado)

    def test_vendedor_multi_loja_chat_migrar_e_docs(self):
        def _criar_e_login_dados(nome, login, senha, nivel, loja, gerente_ids=None):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, gerente_ids=gerente_ids, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            auth.alterar_senha(uid, senha)
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                tok = gerar_api_token(udb["id"], udb["senha_hash"])
            return uid, tok

        gid_a, _ = _criar_e_login_dados("Ent ML A", "ent_ml_a", "SenhaMl123", "entrega-tecnica", "LOJA A")
        gid_b, tok_ent_b = _criar_e_login_dados("Ent ML B", "ent_ml_b", "SenhaMl123", "entrega-tecnica", "LOJA B")
        _, tok_ent_c = _criar_e_login_dados("Ent ML C", "ent_ml_c", "SenhaMl123", "entrega-tecnica", "LOJA C")
        vid, tok_vend = _criar_e_login_dados(
            "Vendedor Multiloja", "vend_multiloja", "SenhaMl123", "vendedor", "LOJA A", gerente_ids=[gid_a]
        )

        # listar_gerentes agora traz `loja` para identificar o entregador de cada filial
        gerentes = auth.listar_gerentes()
        self.assertTrue(any(g["id"] == gid_b and g["loja"] == "LOJA B" for g in gerentes))

        # 1. Cliente web do vendedor inicia chat com 1 loja -> auto-seleciona LOJA A (step='nome')
        c_vend = self.app.test_client()
        self.assertEqual(
            c_vend.post("/auth/login", json={"login": "vend_multiloja", "senha": "SenhaMl123"}).status_code,
            200,
        )
        r_init1 = c_vend.post("/chat/api/iniciar", json={"sessao_id": 0})
        self.assertEqual(r_init1.status_code, 200)
        d_init1 = r_init1.get_json()
        self.assertEqual(d_init1["step"], "nome")
        self.assertEqual(d_init1["lojas"], ["LOJA A"])

        # 2. Admin adiciona entregador da LOJA B como segundo responsável deste vendedor
        auth.sincronizar_gerentes_do_vendedor(vid, [gid_a, gid_b])

        # Reabrir o chat sem preencher nome atualiza automaticamente para escolher_loja
        r_init2 = c_vend.post("/chat/api/iniciar", json={"sessao_id": 0})
        self.assertEqual(r_init2.status_code, 200)
        d_init2 = r_init2.get_json()
        self.assertEqual(d_init2["step"], "escolher_loja")
        self.assertEqual(d_init2["lojas"], ["LOJA A", "LOJA B"])

        # Escolhe LOJA B, testa voltar para escolher_loja e escolhe LOJA B novamente
        r_sel = c_vend.post("/chat/api/mensagem", json={"texto": "LOJA B", "sessao_id": 0}).get_json()
        self.assertEqual(r_sel["step"], "nome")
        r_back = c_vend.post("/chat/api/mensagem", json={"texto": "voltar", "sessao_id": 0}).get_json()
        self.assertEqual(r_back["step"], "escolher_loja")
        r_sel2 = c_vend.post("/chat/api/mensagem", json={"texto": "LOJA B", "sessao_id": 0}).get_json()
        self.assertEqual(r_sel2["step"], "nome")

        # Upload de PDF + sobrescrita + rejeição (`não`) preservam LOJA B sem perder a loja
        with patch(
            "blueprints.chat_bp.extract_data_from_pdf",
            return_value={"nome": "CLIENTE PDF 1", "veiculo": "CARRO_B", "email": "pdf1@teste.com"},
        ):
            r_up1 = c_vend.post(
                "/chat/api/upload",
                data={"sessao_id": "0", "file": (io.BytesIO(b"%PDF-1.4"), "prop1.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(r_up1.status_code, 200)
            self.assertEqual(r_up1.get_json()["step"], "conferir_pdf")

        with patch(
            "blueprints.chat_bp.extract_data_from_pdf",
            return_value={"nome": "OUTRO CLIENTE PDF", "veiculo": "CARRO_B", "email": "pdf2@teste.com"},
        ):
            r_up2 = c_vend.post(
                "/chat/api/upload",
                data={"sessao_id": "0", "file": (io.BytesIO(b"%PDF-1.4"), "prop2.pdf")},
                content_type="multipart/form-data",
            )
            self.assertEqual(r_up2.get_json()["step"], "confirmar_sobrescrever")

        r_conf_sob = c_vend.post("/chat/api/mensagem", json={"texto": "sim", "sessao_id": 0}).get_json()
        self.assertEqual(r_conf_sob["step"], "conferir_pdf")
        r_rej = c_vend.post("/chat/api/mensagem", json={"texto": "não", "sessao_id": 0}).get_json()
        self.assertEqual(r_rej["step"], "nome")

        # Preenche agendamento completo -> resumo exibe Loja: LOJA B e edição permite trocar Loja
        for txt in ["Cliente Multi", "não", "multi@teste.com", "CARRO_B", "não", "VD", "28/11/2026", "14:00", "sim", "não", "não"]:
            resp = c_vend.post("/chat/api/mensagem", json={"texto": txt, "sessao_id": 0}).get_json()
        self.assertEqual(resp["step"], "resumo")
        self.assertIn("Loja:     <b>LOJA B</b>", resp["resposta"])

        r_ed = c_vend.post("/chat/api/mensagem", json={"texto": "não", "sessao_id": 0}).get_json()
        self.assertEqual(r_ed["step"], "editar_escolha")
        self.assertIn("1. <b>Loja</b>: LOJA B", r_ed["resposta"])

        # Troca para LOJA A e volta para LOJA B na edição antes de confirmar envio
        self.assertEqual(c_vend.post("/chat/api/mensagem", json={"texto": "1", "sessao_id": 0}).get_json()["step"], "escolher_loja")
        r_troca_a = c_vend.post("/chat/api/mensagem", json={"texto": "LOJA A", "sessao_id": 0}).get_json()
        self.assertIn("Loja:     <b>LOJA A</b>", r_troca_a["resposta"])
        self.assertEqual(c_vend.post("/chat/api/mensagem", json={"texto": "não", "sessao_id": 0}).get_json()["step"], "editar_escolha")
        self.assertEqual(c_vend.post("/chat/api/mensagem", json={"texto": "1", "sessao_id": 0}).get_json()["step"], "escolher_loja")
        r_troca_b = c_vend.post("/chat/api/mensagem", json={"texto": "LOJA B", "sessao_id": 0}).get_json()
        self.assertIn("Loja:     <b>LOJA B</b>", r_troca_b["resposta"])
        r_res_ok = c_vend.post("/chat/api/mensagem", json={"texto": "sim", "sessao_id": 0}).get_json()
        if r_res_ok["step"] == "adicionar_escolha":
            r_res_ok = c_vend.post("/chat/api/mensagem", json={"texto": "não", "sessao_id": 0}).get_json()
        self.assertEqual(r_res_ok["step"], "resumo")
        self.assertIn("Loja:     <b>LOJA B</b>", r_res_ok["resposta"])
        r_send = c_vend.post("/chat/api/mensagem", json={"texto": "sim", "sessao_id": 0}).get_json()
        self.assertEqual(r_send["step"], "aguardando")

        # Apenas o entregador da LOJA B enxerga a solicitação em /solicitacoes/api/
        c_ent_a = self.app.test_client()
        c_ent_b = self.app.test_client()
        c_ent_a.post("/auth/login", json={"login": "ent_ml_a", "senha": "SenhaMl123"})
        c_ent_b.post("/auth/login", json={"login": "ent_ml_b", "senha": "SenhaMl123"})
        sols_a = c_ent_a.get("/solicitacoes/api/").get_json()
        sols_b = c_ent_b.get("/solicitacoes/api/").get_json()
        self.assertFalse(any(s.get("nome_cliente") == "CLIENTE MULTI" for s in sols_a))
        self.assertTrue(any(s.get("nome_cliente") == "CLIENTE MULTI" and s.get("loja") == "LOJA B" for s in sols_b))

        # 3. Entregador da LOJA B e Admin filtrando LOJA B veem o vendedor disponível
        client = self.app.test_client()
        disp_b = client.get("/entregas/api/vendedores-disponiveis", headers={"Authorization": f"Bearer {tok_ent_b}"}).get_json()
        self.assertIn("VENDEDOR MULTILOJA", disp_b)
        self.assertFalse(
            "VENDEDOR MULTILOJA" in client.get("/entregas/api/vendedores-disponiveis", headers={"Authorization": f"Bearer {tok_ent_c}"}).get_json()
        )
        _, tok_adm = _criar_e_login_dados("Admin ML", "admin_ml", "SenhaMl123", "admin", "")
        disp_adm_b = client.get("/entregas/api/vendedores-disponiveis?loja=LOJA%20B", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        self.assertIn("VENDEDOR MULTILOJA", disp_adm_b)

        # 4. Migração de vendedor temporário na LOJA B aceita Vendedor Multiloja (e LOJA C recebe 403)
        r_tmp = client.post(
            "/entregas/api/",
            json={
                "hora": "16:00",
                "data_entrega": "29/11/2026",
                "veiculo": "CARRO_B",
                "cor": "PRETO",
                "chassi": "9BWZZZ377VT006666",
                "vendedor": "TEMP MULTILOJA",
                "nome": "Cliente Temp B",
                "loja": "LOJA B",
            },
            headers={"Authorization": f"Bearer {tok_ent_b}"},
        )
        self.assertEqual(r_tmp.status_code, 200, r_tmp.get_json())

        contas_b = client.get("/entregas/api/vendedores-temporarios", headers={"Authorization": f"Bearer {tok_ent_b}"}).get_json()["contas"]
        self.assertTrue(any(c["id"] == vid for c in contas_b))

        r_mig_b = client.post(
            "/entregas/api/vendedores-temporarios/migrar",
            json={"origens": ["TEMP MULTILOJA"], "destino_usuario_id": vid},
            headers={"Authorization": f"Bearer {tok_ent_b}"},
        )
        self.assertEqual(r_mig_b.status_code, 200, r_mig_b.get_json())
        self.assertEqual(r_mig_b.get_json()["atualizados"], 1)

        r_mig_c = client.post(
            "/entregas/api/vendedores-temporarios/migrar",
            json={"origens": ["TEMP MULTILOJA"], "destino_usuario_id": vid},
            headers={"Authorization": f"Bearer {tok_ent_c}"},
        )
        self.assertEqual(r_mig_c.status_code, 403)

        # 5. Vendedor consulta templates da LOJA B em /docs/templates/ sem cair na LOJA A
        with tempfile.TemporaryDirectory() as loja_tmp:
            os.makedirs(os.path.join(loja_tmp, "LOJA A", "CARRO_B"), exist_ok=True)
            os.makedirs(os.path.join(loja_tmp, "LOJA B", "CARRO_B"), exist_ok=True)
            d_a = Document()
            d_a.add_paragraph("Modelo Loja A")
            d_a.save(os.path.join(loja_tmp, "LOJA A", "CARRO_B", "doc_loja_a.docx"))
            d_b = Document()
            d_b.add_paragraph("Modelo Loja B")
            d_b.save(os.path.join(loja_tmp, "LOJA B", "CARRO_B", "doc_loja_b.docx"))

            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                tmpls_b = client.get(
                    "/docs/templates/CARRO_B?loja=LOJA%20B",
                    headers={"Authorization": f"Bearer {tok_vend}"},
                ).get_json()
                self.assertEqual(tmpls_b, ["doc_loja_b.docx"])


if __name__ == "__main__":
    unittest.main()
