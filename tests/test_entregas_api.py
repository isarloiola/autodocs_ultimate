"""
tests/test_entregas_api.py — Testes do núcleo de entregas, Google Forms multi-loja e vendedores temporários.
"""
from __future__ import annotations

import json
import os
import unittest
from unittest.mock import MagicMock, patch

from core.security import gerar_api_token
from services import auth, database, forms_sender, html_report
from tests.base_case import AutoDocsBaseTestCase


class EntregasApiTestCase(AutoDocsBaseTestCase):
    def test_database_entrega_and_chat_flow(self):
        dados = {
            "hora": "10:00",
            "data_entrega": "25/05/2026",
            "veiculo": "RANGER",
            "cor": "BRANCO",
            "chassi": "9BFXX123456789012",
            "tipo_proposta": "SR",
            "proposta": "12345",
            "vendedor": "Vendedor Teste",
            "vu": "ABC1D23",
            "emplacamento": 1,
            "acessorios": "Capota",
            "nome": "Cliente <script>alert(1)</script>",
            "cpfcnpj": "123.456.789-00",
            "telefone": "21999998888",
            "email": "cliente@teste.com",
            "endereco": "Rua A, 10",
            "cep": "20000000",
            "cidade": "Rio",
            "estado": "RJ",
            "observacoes": "<b>Obs</b>",
            "loja": "LOJA ALPHA",
        }
        ok_save, msg_save = database.salvar_entrega(dados, "novo")
        self.assertTrue(ok_save, msg_save)
        rows = database.buscar_entregas(termo_busca="9BFXX123456789012")
        self.assertEqual(len(rows), 1)
        eid = rows[0][0]

        extras = database.buscar_campos_extras_entregas([eid])
        self.assertIn(eid, extras)

        completo = database.buscar_registro_completo(eid)
        self.assertEqual(completo["chassi"], "9BFXX123456789012")

        # Verifica escape anti-XSS no relatório HTML
        html_out = html_report._montar_html("25/05/2026")
        self.assertNotIn("<script>alert(1)</script>", html_out.lower())
        self.assertIn("&lt;SCRIPT&gt;ALERT(1)&lt;/SCRIPT&gt;", html_out)
        self.assertIn("&lt;b&gt;Obs&lt;/b&gt;", html_out)

        # Fluxo chat -> confirmação
        ag_id = database.criar_agendamento_chat(
            criado_por="vend_teste",
            nome_vendedor="Vendedor Teste",
            nome_cliente="Cliente Chat",
            cpfcnpj="999.888.777-66",
            telefone="21988887777",
            email="chat@teste.com",
            veiculo="MAVERICK",
            proposta="54321",
            tipo_proposta="VD",
            data_desejada="28/05/2026",
            hora_desejada="15:00",
            loja="LOJA ALPHA",
        )
        self.assertTrue(
            database.confirmar_agendamento_chat(
                ag_id, "Admin", "28/05/2026", "15:00", "MAVERICK"
            )
        )
        ag = database.get_agendamento_chat(ag_id)
        self.assertEqual(ag["status"], "confirmado")
        self.assertIsNotNone(ag["entrega_id"])

    def test_custom_store_forms_payload_and_endpoint(self):
        self.assertEqual(
            forms_sender._normalizar_url_form_response(
                "https://docs.google.com/forms/d/e/EXAMPLE_FORM_ID/viewform?usp=pp_url"
            ),
            "https://docs.google.com/forms/d/e/EXAMPLE_FORM_ID/formResponse",
        )

        # Salva configuração fictícia da LOJA GAMMA em banco/pasta temporários isolados
        tmp_lojas = os.path.join(self._tmp_dir.name, "lojas_test")
        os.makedirs(tmp_lojas, exist_ok=True)
        gamma_url = "https://docs.google.com/forms/d/e/EXAMPLE_FORM_ID/formResponse"
        gamma_mapping = {
            "vendedor": "entry.778017530",
            "nome": "entry.841904096",
            "email": "entry.516853406",
            "cpfcnpj": "entry.2130662547",
            "genero": "entry.1616852741",
            "telefone": "entry.784651140",
            "proposta": "entry.1105380552",
            "veiculo": "entry.377737978",
            "cor": "entry.956430562",
            "chassi": "entry.797386733",
            "origem": "entry.979354576",
            "teste_drive": "entry.666263130",
            "nota_1": "entry.1078827516",
            "nota_2": "entry.1861740965",
            "nota_4": "entry.1734660529",
            "recomendaria": "entry.1087350565",
            "data_entrega": "entry.553677788",
            "status_entrega_forms": "entry.1814475690",
            "observacoes_forms": "entry.1937055310",
            "proprietario": "entry.1638561918",
            "entregador": "entry.1059417137",
            "telefone_envio": "entry.1929419223",
            "entregador_duplicado": "entry.74643897",
            "pageHistory": "0,1",
            "fvv": "1",
            "valores_fixos": {
                "entry.1900904534": "Loja Gamma",
                "entry.1994767313": "Unidade Centro",
            },
        }
        with patch.object(database, "PASTA_ARQUIVOS", tmp_lojas):
            database.salvar_config_loja("LOJA GAMMA", {
                "cnpj": "",
                "dominio": "exemplo.com.br",
                "app_name": "App Cliente",
                "forms_url": gamma_url,
                "forms_mapping": json.dumps(gamma_mapping),
            })

        # Verifica _montar_payload com mapeamento customizado e dados fictícios
        dados_gamma = {
            "id": 999,
            "data_entrega": "27/11/2026",
            "veiculo": "SUV EXEMPLO",
            "cor": "BRANCO",
            "chassi": "9bwzzz377vt004251",
            "tipo_proposta": "VD",
            "proposta": "70017745",
            "vendedor": "VENDEDOR EXEMPLO",
            "nome": "CLIENTE EXEMPLO",
            "cpfcnpj": "000.111.222-33",
            "telefone": "(11) 90000-0001",
            "email": "cliente@exemplo.com",
            "observacoes": "OBS EXEMPLO",
            "loja": "LOJA GAMMA",
        }
        payload = forms_sender._montar_payload(
            dados_gamma,
            "LOJA GAMMA",
            "ENTREGADOR EXEMPLO",
            "(11) 90000-0002",
            mapping=gamma_mapping,
        )
        self.assertEqual(payload["entry.797386733"], "9BWZZZ377VT004251")
        self.assertEqual(payload["entry.979354576"], "Venda Direta")
        self.assertEqual(payload["entry.1105380552"], "VD 70017745")
        self.assertEqual(payload["entry.1900904534"], "Loja Gamma")
        self.assertEqual(payload["entry.1994767313"], "Unidade Centro")
        self.assertEqual(payload["entry.1087350565"], "Sim")
        self.assertEqual(payload["entry.553677788_year"], "2026")
        self.assertEqual(payload["entry.553677788_month"], "11")
        self.assertEqual(payload["entry.553677788_day"], "27")
        self.assertEqual(payload["fvv"], "1")
        self.assertEqual(payload["pageHistory"], "0,1")
        self.assertNotIn("entry.1735626631", payload)

        # Cria entrega LOJA GAMMA e usuários para testar POST /entregas/api/enviar-forms
        ok_save, msg_save = database.salvar_entrega(dados_gamma, "novo", status_alvo="entregue")
        self.assertTrue(ok_save, msg_save)
        eid_gamma = database.buscar_entregas(status="entregue", termo_busca="9BWZZZ377VT004251")[0][0]

        auth.criar_usuario("Vend Gamma", "vend_gamma", "SenhaGamma123", "vendedor", loja="LOJA GAMMA")
        auth.criar_usuario("Ent Alpha F", "ent_alpha_f", "SenhaAlpha123", "entrega-tecnica", loja="LOJA ALPHA")
        auth.criar_usuario(
            "Entregador Exemplo", "ent_gamma", "SenhaGamma123", "entrega-tecnica",
            loja="LOJA GAMMA", telefone="(11) 90000-0002",
        )

        client = self.app.test_client()
        # 1. Sem login -> 401
        self.assertEqual(client.post("/entregas/api/enviar-forms", json={"ids": [eid_gamma]}).status_code, 401)

        # 2. Vendedor sem permissão enviar_forms -> 403
        tok_vend = client.post("/api/v1/auth/login", json={"login": "vend_gamma", "senha": "SenhaGamma123"}).get_json()["data"]["token"]
        self.assertEqual(
            client.post("/entregas/api/enviar-forms", json={"ids": [eid_gamma]}, headers={"Authorization": f"Bearer {tok_vend}"}).status_code,
            403,
        )

        # 3. Entregador de outra loja (LOJA ALPHA) -> 403 Anti-IDOR
        tok_alpha = client.post("/api/v1/auth/login", json={"login": "ent_alpha_f", "senha": "SenhaAlpha123"}).get_json()["data"]["token"]
        self.assertEqual(
            client.post("/entregas/api/enviar-forms", json={"ids": [eid_gamma]}, headers={"Authorization": f"Bearer {tok_alpha}"}).status_code,
            403,
        )

        # 4. Entregador da LOJA GAMMA -> 200 e marca forms_enviado=1
        tok_gamma = client.post("/api/v1/auth/login", json={"login": "ent_gamma", "senha": "SenhaGamma123"}).get_json()["data"]["token"]
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.text = "Sua resposta foi registrada."

        with patch.object(database, "PASTA_ARQUIVOS", tmp_lojas), patch("requests.post", return_value=fake_resp) as mock_post:
            r_ok = client.post(
                "/entregas/api/enviar-forms",
                json={"ids": [eid_gamma], "genero": "Feminino"},
                headers={"Authorization": f"Bearer {tok_gamma}"},
            )

        self.assertEqual(r_ok.status_code, 200, r_ok.get_json())
        body = r_ok.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["sucessos"], 1)
        mock_post.assert_called_once()
        called_url = mock_post.call_args[0][0]
        called_data = mock_post.call_args[1]["data"]
        self.assertEqual(called_url, gamma_url)
        self.assertEqual(called_data["entry.1900904534"], "Loja Gamma")
        self.assertEqual(called_data["entry.1994767313"], "Unidade Centro")
        self.assertEqual(called_data["entry.1616852741"], "Feminino")
        self.assertEqual(called_data["entry.1929419223"], "(11) 90000-0002")
        self.assertEqual(database.buscar_registro_completo(eid_gamma)["forms_enviado"], 1)

    def test_vendedor_temporario_autocomplete_e_migracao(self):
        client = self.app.test_client()

        def _criar_e_token(nome, login, senha, nivel, loja):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                tok = gerar_api_token(udb["id"], udb["senha_hash"])
            return uid, tok

        _, tok_gamma = _criar_e_token("Entregador Temp Gamma", "ent_tmp_gamma", "SenhaTmp123", "entrega-tecnica", "LOJA GAMMA")
        _, tok_alpha = _criar_e_token("Entregador Temp Alpha", "ent_tmp_alpha", "SenhaTmp123", "entrega-tecnica", "LOJA ALPHA")

        # 1. Entregador da LOJA GAMMA cria entrega digitando um vendedor temporário (sem conta)
        r_create = client.post(
            "/entregas/api/",
            json={
                "hora": "15:30",
                "data_entrega": "28/11/2026",
                "veiculo": "SUV EXEMPLO",
                "cor": "PRETO",
                "chassi": "9BWZZZ377VT009999",
                "vendedor": "Carlos Temporario",
                "nome": "Cliente Temp",
                "loja": "LOJA GAMMA",
            },
            headers={"Authorization": f"Bearer {tok_gamma}"},
        )
        self.assertEqual(r_create.status_code, 200, r_create.get_json())

        # 2. Autocomplete da LOJA GAMMA passa a listar CARLOS TEMPORARIO (e LOJA ALPHA não vê)
        disp_gamma = client.get("/entregas/api/vendedores-disponiveis", headers={"Authorization": f"Bearer {tok_gamma}"}).get_json()
        disp_alpha = client.get("/entregas/api/vendedores-disponiveis", headers={"Authorization": f"Bearer {tok_alpha}"}).get_json()
        self.assertIn("CARLOS TEMPORARIO", disp_gamma)
        self.assertNotIn("CARLOS TEMPORARIO", disp_alpha)

        # 3. Endpoint de temporários lista CARLOS TEMPORARIO com total=1
        tmp_res = client.get("/entregas/api/vendedores-temporarios", headers={"Authorization": f"Bearer {tok_gamma}"})
        self.assertEqual(tmp_res.status_code, 200)
        tmps = tmp_res.get_json()["temporarios"]
        self.assertTrue(any(t["nome"] == "CARLOS TEMPORARIO" and t["total"] == 1 for t in tmps))

        # 4. Cria conta oficial para o vendedor na LOJA GAMMA
        carlos_id, tok_carlos = _criar_e_token("Carlos Eduardo Oficial", "carlos_oficial", "SenhaCar123", "vendedor", "LOJA GAMMA")

        # Antes da migração, o vendedor oficial ainda não vê a entrega do nome temporário
        self.assertEqual(len(client.get("/entregas/api/", headers={"Authorization": f"Bearer {tok_carlos}"}).get_json()), 0)

        # 5. Anti-IDOR: entregador da LOJA ALPHA NÃO pode migrar para conta da LOJA GAMMA -> 403
        r_idor = client.post(
            "/entregas/api/vendedores-temporarios/migrar",
            json={"origens": ["CARLOS TEMPORARIO"], "destino_usuario_id": carlos_id},
            headers={"Authorization": f"Bearer {tok_alpha}"},
        )
        self.assertEqual(r_idor.status_code, 403)

        # 6. Entregador da LOJA GAMMA migra CARLOS TEMPORARIO -> Carlos Eduardo Oficial
        r_mig = client.post(
            "/entregas/api/vendedores-temporarios/migrar",
            json={"origens": ["CARLOS TEMPORARIO"], "destino_usuario_id": carlos_id},
            headers={"Authorization": f"Bearer {tok_gamma}"},
        )
        self.assertEqual(r_mig.status_code, 200, r_mig.get_json())
        self.assertEqual(r_mig.get_json()["atualizados"], 1)

        # 7. CARLOS TEMPORARIO sumiu de temporários e do autocomplete; entrega agora pertence ao Carlos oficial
        tmps_pos = client.get("/entregas/api/vendedores-temporarios", headers={"Authorization": f"Bearer {tok_gamma}"}).get_json()["temporarios"]
        self.assertFalse(any(t["nome"] == "CARLOS TEMPORARIO" for t in tmps_pos))

        disp_pos = client.get("/entregas/api/vendedores-disponiveis", headers={"Authorization": f"Bearer {tok_gamma}"}).get_json()
        self.assertNotIn("CARLOS TEMPORARIO", disp_pos)
        self.assertIn("CARLOS EDUARDO OFICIAL", disp_pos)

        ent_carlos = client.get("/entregas/api/", headers={"Authorization": f"Bearer {tok_carlos}"}).get_json()
        self.assertEqual(len(ent_carlos), 1)
        self.assertEqual(ent_carlos[0]["chassi"], "9BWZZZ377VT009999")


if __name__ == "__main__":
    unittest.main()
