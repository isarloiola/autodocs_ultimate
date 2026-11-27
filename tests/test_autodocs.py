import gc
import os
import sys
import tempfile
import unittest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import core.paths as paths
from services import auth
from services import database
from services import contacts_db
from services import html_report
from services import word_generator
from core.text_utils import aplicar_placeholders, converter_data_iso_para_br
from core.app_factory import create_app


class AutoDocsTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls._tmp_dir.name, "test_entregas.db")
        cls.cfg_path = os.path.join(cls._tmp_dir.name, "test_config.db")

        # Redireciona todos os bancos para o diretório temporário isolado
        paths.DB_NAME = cls.db_path
        paths.CONFIG_DB = cls.cfg_path
        database.DB_NAME = cls.db_path
        database.CONFIG_DB = cls.cfg_path
        auth.DB_NAME = cls.db_path
        auth.CONFIG_DB = cls.cfg_path
        contacts_db.DB_NAME = cls.db_path

        database.setup_inicial()

        cls.app = create_app("development")
        cls.app.config["WTF_CSRF_ENABLED"] = False
        cls.app.config["TESTING"] = True

    @classmethod
    def tearDownClass(cls):
        gc.collect()
        try:
            cls._tmp_dir.cleanup()
        except Exception:
            pass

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

    def test_auth_hierarchy_and_crud(self):
        perms_vend = auth._perms_do_nivel("vendedor")
        perms_admin = auth._perms_do_nivel("admin")
        self.assertIn("gerar_word", perms_vend)
        self.assertNotIn("ver_todos_logs", perms_vend)
        self.assertIn("ver_todos_logs", perms_admin)
        self.assertIn("gerenciar_usuarios", perms_admin)

        ok, msg = auth.criar_usuario(
            "Vendedor Teste", "vend_teste", "SenhaForte123", "vendedor",
            loja="LOJA ALPHA", cpf="111.222.333-44"
        )
        self.assertTrue(ok, msg)
        self.assertEqual(auth.verificar_cpf_existente("111.222.333-44"), "Vendedor Teste")
        self.assertTrue(auth.verificar_nome_existente("vendedor teste"))

        ok_login, _ = auth.autenticar("vend_teste", "SenhaForte123")
        self.assertTrue(ok_login)
        auth.encerrar_sessao()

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

    def test_word_generator_prepare(self):
        ctx = word_generator.preparar_dados_word({
            "nome": "Carlos",
            "data_entrega": "15/06/2026",
            "chassi": "12345678901234567",
            "veiculo": "RANGER",
        })
        self.assertEqual(ctx["dia"], "15")
        self.assertEqual(ctx["mes"], "JUNHO")
        self.assertEqual(ctx["ano"], "2026")
        self.assertEqual(ctx["ch1"], "1")
        self.assertEqual(ctx["ch17"], "7")
        self.assertEqual(ctx["cliente"], "Carlos")

    def test_flask_routes_and_permissions(self):
        client = self.app.test_client()

        # Rota protegida sem login redireciona ou retorna 401
        resp_unauth = client.get("/entregas/api/", headers={"Accept": "application/json"})
        self.assertIn(resp_unauth.status_code, (302, 401))

        # Login como admin padrão (que tem senha_padrao=1 -> troca senha ou acessa direto após update)
        ok, _ = auth.autenticar("admin", "admin123")
        self.assertTrue(ok)
        admin_id = auth.Sessao.usuario_id()
        auth.encerrar_sessao()

        # Troca senha para remover flag senha_padrao=1
        auth.alterar_senha(admin_id, "AdminNova123!")

        resp_login = client.post("/auth/login", json={
            "login": "admin",
            "senha": "AdminNova123!",
        })
        self.assertEqual(resp_login.status_code, 200)
        self.assertTrue(resp_login.get_json()["ok"])

        # Verifica rota /dashboard/api/logs (corrigida de ver_logs -> ver_todos_logs)
        resp_logs = client.get("/dashboard/api/logs?limite=5")
        self.assertEqual(resp_logs.status_code, 200)

        # Verifica rota /entregas/api/
        resp_ent = client.get("/entregas/api/")
        self.assertEqual(resp_ent.status_code, 200)
        self.assertIsInstance(resp_ent.get_json(), list)

        # Verifica rota /solicitacoes/api/
        resp_sol = client.get("/solicitacoes/api/")
        self.assertEqual(resp_sol.status_code, 200)

        # Verifica /docs/relatorio com XSS escapado
        resp_rel = client.get("/docs/relatorio?data=2026-05-25")
        self.assertEqual(resp_rel.status_code, 200)
        self.assertNotIn(b"<script>alert(1)</script>", resp_rel.data)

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

    def test_chat_sessions_stateless_persistence(self):
        from blueprints import chat_bp
        user = {"id": 999, "login": "vend_alpha", "nome": "Vend Alpha", "nivel": "vendedor"}
        sess = chat_bp._inicializar(999, user, 0)
        self.assertIsNotNone(sess)
        carregado = database.carregar_chat_sessoes(999)
        self.assertIn(0, carregado)

    def test_role_isolation_entregador_loja_and_consultor(self):
        client = self.app.test_client()

        # Cria entregador da loja Alpha e consultor
        ok_ent, _ = auth.criar_usuario("Entregador Alpha", "ent_alpha", "SenhaEnt123", "entrega-tecnica", loja="LOJA ALPHA")
        ok_con, _ = auth.criar_usuario("Consultor Um", "cons_um", "SenhaCons123", "consultor", loja="LOJA ALPHA")
        self.assertTrue(ok_ent and ok_con)

        # Cria entrega na loja Beta e entrega na loja Alpha (vendedor != Consultor Um)
        database.salvar_entrega({
            "hora": "14:00", "data_entrega": "30/05/2026", "veiculo": "RANGER",
            "cor": "AZUL", "chassi": "9BFZT000000000099", "vendedor": "Outro Vendedor",
            "nome": "Cliente Beta", "loja": "LOJA BETA",
        }, "novo")
        database.salvar_entrega({
            "hora": "15:00", "data_entrega": "30/05/2026", "veiculo": "MAVERICK",
            "cor": "PRETA", "chassi": "9BFZT000000000098", "vendedor": "Outro Vendedor",
            "nome": "Cliente Alpha", "loja": "LOJA ALPHA",
        }, "novo")
        eid_beta = database.buscar_entregas(termo_busca="9BFZT000000000099")[0][0]
        eid_alpha = database.buscar_entregas(termo_busca="9BFZT000000000098")[0][0]

        # Login entregador Alpha: vê Alpha (200), bloqueado em Beta (403)
        tok_ent = client.post("/api/v1/auth/login", json={"login": "ent_alpha", "senha": "SenhaEnt123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)

        # Entregador não pode excluir loja nem alterar parâmetros da loja (403)
        self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA ALPHA", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)
        self.assertEqual(client.post("/configuracoes/lojas/api/params", json={"loja": "LOJA ALPHA", "cnpj": "00"}, headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)

        # Consultor (Alpha): vê Alpha (200), bloqueado em Beta (403), somente leitura (403 em mutações)
        tok_con = client.post("/api/v1/auth/login", json={"login": "cons_um", "senha": "SenhaCons123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)
        self.assertEqual(client.get("/dashboard/api/metricas", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 200)
        self.assertEqual(client.put(f"/entregas/api/{eid_alpha}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)

        # Consultor com todas as lojas ('*') vê Alpha e Beta
        ok_con_all, _ = auth.criar_usuario("Consultor All", "cons_all", "SenhaCons123", "consultor", loja="*")
        self.assertTrue(ok_con_all)
        tok_con_all = client.post("/api/v1/auth/login", json={"login": "cons_all", "senha": "SenhaCons123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con_all}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_con_all}"}).status_code, 200)

        # Auto-cadastro de consultor: entregador NÃO vê nem aprova; apenas admin aprova
        ok_sol, msg_sol = auth.criar_solicitacao_cadastro(
            "Consultor Novo", "cons_novo", "SenhaNova123", "consultor",
            "LOJA ALPHA", "222.333.444-55", "cons@exemplo.com.br", "11999990000"
        )
        self.assertTrue(ok_sol, msg_sol)
        sols_ent = auth.listar_solicitacoes_cadastro("entrega-tecnica", "pendente", loja_usuario="LOJA ALPHA")
        self.assertFalse(any(s["login"] == "cons_novo" for s in sols_ent))
        sols_adm = auth.listar_solicitacoes_cadastro("admin", "pendente")
        sol_id = next(s["id"] for s in sols_adm if s["login"] == "cons_novo")
        ok_aprov_ent, _ = auth.processar_solicitacao_cadastro(sol_id, "aprovado", "ent_alpha")
        self.assertFalse(ok_aprov_ent)
        ok_aprov_adm, msg_aprov = auth.processar_solicitacao_cadastro(sol_id, "aprovado", "admin")
        self.assertTrue(ok_aprov_adm, msg_aprov)

    def test_acessorio_role_and_checkbox(self):
        client = self.app.test_client()
        ok_ac, msg_ac = auth.criar_usuario("Vendedor Acess", "vend_acess", "SenhaAcess123", "acessorio", loja="LOJA ALPHA,LOJA DELTA")
        self.assertTrue(ok_ac, msg_ac)

        database.salvar_entrega({
            "hora": "10:00", "data_entrega": "01/06/2026", "veiculo": "RANGER",
            "cor": "PRATA", "chassi": "9BFZT000000000777", "vendedor": "Vend X",
            "nome": "Cliente Acess", "loja": "LOJA ALPHA",
        }, "novo")
        database.salvar_entrega({
            "hora": "11:00", "data_entrega": "01/06/2026", "veiculo": "COMPASS",
            "cor": "PRETA", "chassi": "9BFZT000000000778", "vendedor": "Vend Y",
            "nome": "Cliente Outra", "loja": "LOJA BETA",
        }, "novo")
        eid_ok = database.buscar_entregas(termo_busca="9BFZT000000000777")[0][0]
        eid_no = database.buscar_entregas(termo_busca="9BFZT000000000778")[0][0]

        tok_ac = client.post("/api/v1/auth/login", json={"login": "vend_acess", "senha": "SenhaAcess123"}).get_json()["data"]["token"]
        hdr = {"Authorization": f"Bearer {tok_ac}"}

        # Pode editar acessorios e marcar checkbox acessorios_ok na loja autorizada
        r1 = client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "acessorios", "valor": "insulfilme"}, headers=hdr)
        self.assertEqual(r1.status_code, 200)
        r2 = client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers=hdr)
        self.assertEqual(r2.status_code, 200)
        reg = database.buscar_registro_completo(eid_ok)
        self.assertEqual(reg["acessorios"], "INSULFILME")
        self.assertEqual(reg["acessorios_ok"], 1)

        # Bloqueado em loja não autorizada (403)
        self.assertEqual(client.put(f"/entregas/api/{eid_no}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers=hdr).status_code, 403)
        # Bloqueado em outros campos (fordpass) e exclusão (403)
        self.assertEqual(client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "fordpass", "valor": 1}, headers=hdr).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_ok}", headers=hdr).status_code, 403)

    def test_pdf_extractor_excludes_store_cnpj(self):
        from unittest.mock import patch, MagicMock
        from services.pdf_extractor import extract_data_from_pdf

        database.set_config("cnpjs_loja", "11222333000181")

        def _fake_pdf(texto: str):
            page = MagicMock()
            page.extract_text.return_value = texto
            pdf = MagicMock()
            pdf.pages = [page]
            ctx = MagicMock()
            ctx.__enter__.return_value = pdf
            ctx.__exit__.return_value = False
            return ctx

        # DANFE contendo apenas o CNPJ fictício da loja (11.222.333/0001-81) -> não deve preencher cpfcnpj
        danfe_sem_cliente = (
            "DANFE NOTA FISCAL ELETRÔNICA\n"
            "CNPJ: 11.222.333/0001-81\n"
            "DESTINATÁRIO / REMETENTE\n"
            "NOME/RAZÃO SOCIAL\n"
            "JOAO DA SILVA\n"
            "CNPJ / CPF: 11.222.333/0001-81\n"
            "CHASSI: 9BFZT000000000123\n"
        )
        with patch("pdfplumber.open", return_value=_fake_pdf(danfe_sem_cliente)):
            res1 = extract_data_from_pdf(b"%PDF-1.4 fake")
        self.assertNotIn("cpfcnpj", res1)
        self.assertEqual(res1.get("chassi"), "9BFZT000000000123")

        # Proposta onde o CNPJ da loja aparece na linha do cliente, mas existe CPF do cliente
        proposta_txt = (
            "Proposta Ativa Número: 0012345\n"
            "Cliente: MARIA SOUZA CNPJ: 11.222.333/0001-81\n"
            "CPF: 123.456.789-00\n"
            "Chassi: 9BFZT000000000456\n"
        )
        with patch("pdfplumber.open", return_value=_fake_pdf(proposta_txt)):
            res2 = extract_data_from_pdf(b"%PDF-1.4 fake")
        self.assertEqual(res2.get("cpfcnpj"), "123.456.789-00")

    def test_entregador_extrair_pdf_endpoint(self):
        import io
        from unittest.mock import patch

        client = self.app.test_client()
        ok_ent, _ = auth.criar_usuario("Entregador PDF", "ent_pdf", "SenhaEnt123", "entrega-tecnica", loja="LOJA ALPHA")
        ok_con, _ = auth.criar_usuario("Consultor PDF", "con_pdf", "SenhaCon123", "consultor", loja="LOJA ALPHA")
        self.assertTrue(ok_ent and ok_con)

        tok_ent = client.post("/api/v1/auth/login", json={"login": "ent_pdf", "senha": "SenhaEnt123"}).get_json()["data"]["token"]
        tok_con = client.post("/api/v1/auth/login", json={"login": "con_pdf", "senha": "SenhaCon123"}).get_json()["data"]["token"]

        # Consultor sem permissão criar_entrega -> 403
        r_con = client.post(
            "/entregas/api/extrair-pdf",
            data={"file": (io.BytesIO(b"%PDF-1.4 fake"), "nota.pdf")},
            content_type="multipart/form-data",
            headers={"Authorization": f"Bearer {tok_con}"},
        )
        self.assertEqual(r_con.status_code, 403)

        # Arquivo não-PDF -> 400
        r_txt = client.post(
            "/entregas/api/extrair-pdf",
            data={"file": (io.BytesIO(b"hello"), "nota.txt")},
            content_type="multipart/form-data",
            headers={"Authorization": f"Bearer {tok_ent}"},
        )
        self.assertEqual(r_txt.status_code, 400)

        # Entregador envia PDF válido -> 200 com campos extraídos
        fake_extracted = {
            "nome": "CARLOS PEREIRA",
            "cpfcnpj": "111.222.333-44",
            "chassi": "9BFZT000000000999",
            "veiculo": "RANGER",
            "cor": "BRANCO",
            "proposta": "98765",
        }
        with patch("services.pdf_extractor.extract_data_from_pdf", return_value=fake_extracted):
            r_ok = client.post(
                "/entregas/api/extrair-pdf",
                data={"file": (io.BytesIO(b"%PDF-1.4 fake"), "danfe.pdf")},
                content_type="multipart/form-data",
                headers={"Authorization": f"Bearer {tok_ent}"},
            )
        self.assertEqual(r_ok.status_code, 200)
        body = r_ok.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["campos"]["nome"], "CARLOS PEREIRA")
        self.assertEqual(body["campos"]["chassi"], "9BFZT000000000999")

    def test_custom_store_forms_payload_and_endpoint(self):
        import json
        from unittest.mock import patch, MagicMock
        from services import forms_sender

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
        from core.security import gerar_api_token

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

    def test_libreoffice_calc_ods_and_xlsx_templates(self):
        import io
        import zipfile
        from unittest.mock import patch
        from lxml import etree
        from pypdf import PdfReader
        from core.security import gerar_api_token
        import blueprints.docs_bp as docs_bp
        import blueprints.configuracoes_bp as cfg_bp
        import blueprints.entregas_bp as ent_bp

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
            return tok

        tok_calc = _criar_e_token("Admin Calc", "admin_calc", "SenhaCalc123", "admin", "LOJA CALC")
        tok_outra = _criar_e_token("Ent Outra Calc", "ent_outra_calc", "SenhaCalc123", "entrega-tecnica", "LOJA OUTRA")

        # Cria pacote .ods mínimo válido (mimetype ZIP_STORED na 1ª posição + manifest + content + styles)
        manifest_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
            '<manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
            '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
            '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
            '</manifest:manifest>'
        ).encode("utf-8")

        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-styles'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
            ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
            ' office:version="1.2">'
            '<office:automatic-styles>'
            '<style:page-layout style:name="pm1">'
            '<style:page-layout-properties fo:margin-top="1cm" fo:margin-bottom="1cm" fo:margin-left="1cm" fo:margin-right="1cm"/>'
            '<style:footer-style><style:header-footer-properties fo:min-height="0.6cm"/></style:footer-style>'
            '</style:page-layout>'
            '</office:automatic-styles>'
            '<office:master-styles>'
            '<style:master-page style:name="Default" style:page-layout-name="pm1">'
            '<style:footer><text:p>Chassi Footer: {{ chassi }}</text:p></style:footer>'
            '</style:master-page>'
            '</office:master-styles>'
            '</office:document-styles>'
        ).encode("utf-8")

        content_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-content'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
            ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
            ' xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2"'
            ' office:version="1.2">'
            '<office:automatic-styles>'
            '<style:style style:name="co1" style:family="table-column">'
            '<style:table-column-properties style:column-width="12cm"/>'
            '</style:style>'
            '<style:style style:name="ta1" style:family="table" style:master-page-name="Default">'
            '<style:table-properties table:display="true"/>'
            '</style:style>'
            '</office:automatic-styles>'
            '<office:body><office:spreadsheet>'
            '<table:table table:name="Checklist" table:style-name="ta1">'
            '<table:table-column table:style-name="co1"/>'
            '<table:table-column table:style-name="co1"/>'
            '<table:table-row>'
            '<table:table-cell office:value-type="string">'
            '<text:p>Cliente: <text:span text:style-name="T1">{{</text:span><text:span text:style-name="T2"> NOME }}</text:span></text:p>'
            '</table:table-cell>'
            '<table:table-cell/>'
            '</table:table-row>'
            '<table:table-row>'
            '<table:table-cell office:value-type="string">'
            '<text:p>Obs: {{ obs }}</text:p>'
            '</table:table-cell>'
            '<table:table-cell/>'
            '</table:table-row>'
            '<table:table-row>'
            '<table:table-cell table:formula="of:=1+1" office:value-type="float" office:value="2">'
            '<text:p>2</text:p>'
            '</table:table-cell>'
            '<table:table-cell office:value-type="string">'
            '<text:p>Prefixo: {{ ch1 }}{{ ch2 }}{{ ch3 }}</text:p>'
            '</table:table-cell>'
            '</table:table-row>'
            '</table:table>'
            '</office:spreadsheet></office:body>'
            '</office:document-content>'
        ).encode("utf-8")

        ods_buf = io.BytesIO()
        with zipfile.ZipFile(ods_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            mi = zipfile.ZipInfo("mimetype")
            mi.compress_type = zipfile.ZIP_STORED
            zf.writestr(mi, b"application/vnd.oasis.opendocument.spreadsheet")
            zf.writestr("META-INF/manifest.xml", manifest_xml)
            zf.writestr("styles.xml", styles_xml)
            zf.writestr("content.xml", content_xml)
        ods_bytes = ods_buf.getvalue()

        # Cria pacote .xlsx completo mínimo (compatível com LibreOffice Calc Headless -> PDF)
        content_types_xlsx = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            '<Override PartName="/xl/drawings/drawing1.xml" ContentType="application/vnd.openxmlformats-officedocument.drawing+xml"/>'
            '</Types>'
        ).encode("utf-8")

        root_rels_xlsx = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>'
        ).encode("utf-8")

        workbook_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Resumo" sheetId="1" r:id="rId1"/></sheets>'
            '</workbook>'
        ).encode("utf-8")

        wb_rels_xlsx = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" Target="sharedStrings.xml"/>'
            '</Relationships>'
        ).encode("utf-8")

        styles_xlsx = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="1"><font><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/></cellXfs>'
            '</styleSheet>'
        ).encode("utf-8")

        shared_strings_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="2" uniqueCount="2">'
            '<si><r><rPr><b/></rPr><t>{{ veic</t></r><r><t>ulo }}</t></r></si>'
            '<si><t>Chassi: {{ chassi }}</t></si>'
            '</sst>'
        ).encode("utf-8")

        sheet1_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
            ' xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<cols><col min="1" max="2" width="35" customWidth="1"/></cols>'
            '<sheetData>'
            '<row r="1">'
            '<c r="A1" t="s"><v>0</v></c>'
            '<c r="B1" t="s"><v>1</v></c>'
            '</row>'
            '<row r="2">'
            '<c r="A2" t="inlineStr"><is><t>Loja: {{ loja }}</t></is></c>'
            '<c r="B2"><f>1+2</f><v>3</v></c>'
            '</row>'
            '</sheetData>'
            '<headerFooter><oddFooter>&amp;C{{ cliente }} - {{ dia }}</oddFooter></headerFooter>'
            '<drawing r:id="rId1"/>'
            '</worksheet>'
        ).encode("utf-8")

        sheet1_rels_xlsx = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing" Target="../drawings/drawing1.xml"/>'
            '</Relationships>'
        ).encode("utf-8")

        drawing1_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"'
            ' xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            '<xdr:oneCellAnchor>'
            '<xdr:from><xdr:col>0</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>3</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>'
            '<xdr:ext cx="1905000" cy="381000"/>'
            '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="2" name="Caixa"/><xdr:cNvSpPr/></xdr:nvSpPr>'
            '<xdr:spPr/><xdr:txBody><a:bodyPr/><a:lstStyle/>'
            '<a:p><a:r><a:t>Placa: {{ placa }}</a:t></a:r></a:p>'
            '</xdr:txBody></xdr:sp><xdr:clientData/>'
            '</xdr:oneCellAnchor>'
            '</xdr:wsDr>'
        ).encode("utf-8")

        xlsx_buf = io.BytesIO()
        with zipfile.ZipFile(xlsx_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("[Content_Types].xml", content_types_xlsx)
            zf.writestr("_rels/.rels", root_rels_xlsx)
            zf.writestr("xl/workbook.xml", workbook_xml)
            zf.writestr("xl/_rels/workbook.xml.rels", wb_rels_xlsx)
            zf.writestr("xl/styles.xml", styles_xlsx)
            zf.writestr("xl/sharedStrings.xml", shared_strings_xml)
            zf.writestr("xl/worksheets/sheet1.xml", sheet1_xml)
            zf.writestr("xl/worksheets/_rels/sheet1.xml.rels", sheet1_rels_xlsx)
            zf.writestr("xl/drawings/drawing1.xml", drawing1_xml)
        xlsx_bytes = xlsx_buf.getvalue()

        with tempfile.TemporaryDirectory() as loja_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                # 1. Upload de templates .ods e .xlsx (e rejeição de extensão não suportada)
                r_bad = client.post(
                    "/docs/upload-template/SUV_CALC",
                    data={"loja": "LOJA CALC", "template": (io.BytesIO(b"x"), "invalido.txt")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_calc}"},
                )
                self.assertEqual(r_bad.status_code, 400)

                r_up_ods = client.post(
                    "/docs/upload-template/SUV_CALC",
                    data={"loja": "LOJA CALC", "template": (io.BytesIO(ods_bytes), "checklist.ods")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_calc}"},
                )
                self.assertEqual(r_up_ods.status_code, 200, r_up_ods.get_json())

                r_up_xlsx = client.post(
                    "/configuracoes/lojas/api/LOJA%20CALC/templates/SUV_CALC",
                    data={"template": (io.BytesIO(xlsx_bytes), "resumo.xlsx")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_calc}"},
                )
                self.assertEqual(r_up_xlsx.status_code, 200, r_up_xlsx.get_json())

                # 2. Listagem reconhece .ods e .xlsx em ambas as APIs
                lista_docs = client.get(
                    "/docs/templates/SUV_CALC?loja=LOJA%20CALC",
                    headers={"Authorization": f"Bearer {tok_calc}"},
                ).get_json()
                self.assertEqual(lista_docs, ["checklist.ods", "resumo.xlsx"])

                lista_cfg = client.get(
                    "/configuracoes/lojas/api/LOJA%20CALC/templates/SUV_CALC",
                    headers={"Authorization": f"Bearer {tok_calc}"},
                ).get_json()
                self.assertEqual(lista_cfg, ["checklist.ods", "resumo.xlsx"])

                # 3. Cria entrega com caracteres especiais XML (&, <) e quebra de linha
                r_ent = client.post(
                    "/entregas/api/",
                    json={
                        "hora": "10:00",
                        "data_entrega": "26/11/2026",
                        "veiculo": "SUV_CALC",
                        "cor": "PRATA",
                        "chassi": "9BWZZZ377VT008888",
                        "vendedor": "Vendedor Calc",
                        "vu": "ABC1D23",
                        "nome": "CLIENTE & FILHOS <LTDA>",
                        "observacoes": "Linha 1\nLinha 2",
                        "loja": "LOJA CALC",
                    },
                    headers={"Authorization": f"Bearer {tok_calc}"},
                )
                self.assertEqual(r_ent.status_code, 200, r_ent.get_json())
                eid = database.buscar_entregas(termo_busca="9BWZZZ377VT008888")[0][0]

                # 4. Download individual preenchido (.ods) + valida estrutura ZIP/XML ODF
                r_ods = client.get(f"/docs/gerar/{eid}/checklist.ods", headers={"Authorization": f"Bearer {tok_calc}"})
                self.assertEqual(r_ods.status_code, 200)
                self.assertIn("opendocument.spreadsheet", r_ods.content_type)
                with zipfile.ZipFile(io.BytesIO(r_ods.data), "r") as zout:
                    infos = zout.infolist()
                    self.assertEqual(infos[0].filename, "mimetype")
                    self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                    c_root = etree.fromstring(zout.read("content.xml"))
                    c_texto = "".join(c_root.itertext())
                    self.assertIn("Cliente: CLIENTE & FILHOS <LTDA>", c_texto)
                    self.assertIn("Prefixo: 9BW", c_texto)
                    # Verifica que `\n` virou `<text:line-break/>` e fórmula foi preservada
                    brs = c_root.findall(".//{urn:oasis:names:tc:opendocument:xmlns:text:1.0}line-break")
                    self.assertGreaterEqual(len(brs), 1)
                    formulas = [
                        el.get("{urn:oasis:names:tc:opendocument:xmlns:table:1.0}formula")
                        for el in c_root.iter("{urn:oasis:names:tc:opendocument:xmlns:table:1.0}table-cell")
                        if el.get("{urn:oasis:names:tc:opendocument:xmlns:table:1.0}formula")
                    ]
                    self.assertIn("of:=1+1", formulas)

                    s_root = etree.fromstring(zout.read("styles.xml"))
                    self.assertIn("Chassi Footer: 9BWZZZ377VT008888", "".join(s_root.itertext()))

                # 5. Download individual preenchido (.xlsx) + valida sharedStrings/inlineStr/formula/footer/drawing
                r_xlsx = client.get(f"/docs/gerar/{eid}/resumo.xlsx", headers={"Authorization": f"Bearer {tok_calc}"})
                self.assertEqual(r_xlsx.status_code, 200)
                self.assertIn("spreadsheetml.sheet", r_xlsx.content_type)
                with zipfile.ZipFile(io.BytesIO(r_xlsx.data), "r") as zx:
                    ss_root = etree.fromstring(zx.read("xl/sharedStrings.xml"))
                    ss_texto = "".join(ss_root.itertext())
                    self.assertIn("SUV_CALC", ss_texto)
                    self.assertIn("Chassi: 9BWZZZ377VT008888", ss_texto)
                    # Negrito <b/> do primeiro run preservado após colapso de tag fatiada
                    self.assertIsNotNone(ss_root.find(".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}b"))

                    sh_root = etree.fromstring(zx.read("xl/worksheets/sheet1.xml"))
                    sh_texto = "".join(sh_root.itertext())
                    self.assertIn("Loja: LOJA CALC", sh_texto)
                    self.assertIn("CLIENTE && FILHOS <LTDA> - 26", sh_texto)
                    f_elem = sh_root.find(".//{http://schemas.openxmlformats.org/spreadsheetml/2006/main}f")
                    self.assertIsNotNone(f_elem)
                    self.assertEqual(f_elem.text, "1+2")

                    dr_root = etree.fromstring(zx.read("xl/drawings/drawing1.xml"))
                    self.assertIn("Placa: ABC1D23", "".join(dr_root.itertext()))

                # 6. Download em lote (.zip) inclui ambos os formatos
                r_zip = client.get(f"/docs/gerar-todos/{eid}", headers={"Authorization": f"Bearer {tok_calc}"})
                self.assertEqual(r_zip.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(r_zip.data), "r") as zbatch:
                    self.assertEqual(sorted(zbatch.namelist()), ["checklist.ods", "resumo.xlsx"])

                # 7. Anti-IDOR em /docs/imprimir e /docs/imprimir-todos
                r_imp_403 = client.get(f"/docs/imprimir/{eid}/checklist.ods", headers={"Authorization": f"Bearer {tok_outra}"})
                self.assertEqual(r_imp_403.status_code, 403)
                r_imp_all_403 = client.get(f"/docs/imprimir-todos/{eid}", headers={"Authorization": f"Bearer {tok_outra}"})
                self.assertEqual(r_imp_all_403.status_code, 403)

                # 8. Conversão real LibreOffice Calc Headless -> PDF (individual e lote)
                r_pdf = client.get(f"/docs/imprimir/{eid}/checklist.ods", headers={"Authorization": f"Bearer {tok_calc}"})
                self.assertEqual(r_pdf.status_code, 200)
                self.assertEqual(r_pdf.mimetype, "application/pdf")
                self.assertTrue(r_pdf.data.startswith(b"%PDF"))
                pdf_reader = PdfReader(io.BytesIO(r_pdf.data))
                self.assertGreaterEqual(len(pdf_reader.pages), 1)
                pdf_text = "\n".join(page.extract_text() or "" for page in pdf_reader.pages)
                self.assertIn("CLIENTE & FILHOS <LTDA>", pdf_text)
                self.assertIn("9BWZZZ377VT008888", pdf_text)
                self.assertNotIn("Err:", pdf_text)

                r_pdf_all = client.get(f"/docs/imprimir-todos/{eid}", headers={"Authorization": f"Bearer {tok_calc}"})
                self.assertEqual(r_pdf_all.status_code, 200)
                self.assertEqual(r_pdf_all.mimetype, "application/pdf")
                merged_reader = PdfReader(io.BytesIO(r_pdf_all.data))
                self.assertGreaterEqual(len(merged_reader.pages), 2)
                merged_text = "\n".join(page.extract_text() or "" for page in merged_reader.pages)
                self.assertIn("SUV_CALC", merged_text)
                self.assertIn("LOJA CALC", merged_text)
                self.assertIn("9BWZZZ377VT008888", merged_text)
                self.assertIn("CLIENTE & FILHOS <LTDA> - 26", merged_text)

    def test_libreoffice_writer_odt_template(self):
        import io
        import zipfile
        from unittest.mock import patch
        from lxml import etree
        from pypdf import PdfReader
        from core.security import gerar_api_token
        import blueprints.docs_bp as docs_bp
        import blueprints.configuracoes_bp as cfg_bp
        import blueprints.entregas_bp as ent_bp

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
            return tok

        tok_odt = _criar_e_token("Admin ODT", "admin_odt", "SenhaOdt123", "admin", "LOJA ODT")
        tok_outro = _criar_e_token("Ent Outro ODT", "ent_outro_odt", "SenhaOdt123", "entrega-tecnica", "LOJA OUTRO ODT")

        manifest_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
            '<manifest:file-entry manifest:full-path="/" manifest:version="1.2" manifest:media-type="application/vnd.oasis.opendocument.text"/>'
            '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
            '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
            '</manifest:manifest>'
        ).encode("utf-8")

        styles_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-styles'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"'
            ' xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
            ' office:version="1.2">'
            '<office:automatic-styles>'
            '<style:page-layout style:name="Mpm1">'
            '<style:page-layout-properties fo:page-width="21.001cm" fo:page-height="29.7cm"'
            ' fo:margin-top="2cm" fo:margin-bottom="2cm" fo:margin-left="2cm" fo:margin-right="2cm"/>'
            '<style:header-style><style:header-footer-properties fo:min-height="0.6cm"/></style:header-style>'
            '<style:footer-style><style:header-footer-properties fo:min-height="0.6cm"/></style:footer-style>'
            '</style:page-layout>'
            '</office:automatic-styles>'
            '<office:master-styles>'
            '<style:master-page style:name="Standard" style:page-layout-name="Mpm1">'
            '<style:header><text:p>Filial: {{ loja }}</text:p></style:header>'
            '<style:footer><text:p>Chassi: {{ chassi }}</text:p></style:footer>'
            '</style:master-page>'
            '</office:master-styles>'
            '</office:document-styles>'
        ).encode("utf-8")

        content_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<office:document-content'
            ' xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"'
            ' xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
            ' xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"'
            ' xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
            ' xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"'
            ' office:version="1.2">'
            '<office:body><office:text>'
            '<text:h text:outline-level="1">Termo - {{ veiculo }}</text:h>'
            '<text:p>Cliente:<text:line-break/><text:span text:style-name="T1">{{</text:span><text:span text:style-name="T2"> NOME }}</text:span></text:p>'
            '<table:table table:name="Dados">'
            '<table:table-column/>'
            '<table:table-row><table:table-cell><text:p>Obs: {{ obs }}</text:p></table:table-cell></table:table-row>'
            '</table:table>'
            '<text:p><draw:frame text:anchor-type="as-char" svg:width="6cm" svg:height="1.2cm">'
            '<draw:text-box><text:p>Placa: {{ placa }}</text:p></draw:text-box>'
            '</draw:frame></text:p>'
            '</office:text></office:body>'
            '</office:document-content>'
        ).encode("utf-8")

        odt_buf = io.BytesIO()
        with zipfile.ZipFile(odt_buf, "w", zipfile.ZIP_DEFLATED) as zf:
            mi = zipfile.ZipInfo("mimetype")
            mi.compress_type = zipfile.ZIP_STORED
            zf.writestr(mi, b"application/vnd.oasis.opendocument.text")
            zf.writestr("META-INF/manifest.xml", manifest_xml)
            zf.writestr("styles.xml", styles_xml)
            zf.writestr("content.xml", content_xml)
        odt_bytes = odt_buf.getvalue()

        with tempfile.TemporaryDirectory() as loja_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                # 1. Upload .odt
                r_up = client.post(
                    "/docs/upload-template/SEDAN_ODT",
                    data={"loja": "LOJA ODT", "template": (io.BytesIO(odt_bytes), "termo.odt")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_odt}"},
                )
                self.assertEqual(r_up.status_code, 200, r_up.get_json())

                # 2. Listagem reconhece .odt em ambas as APIs
                self.assertEqual(
                    client.get("/docs/templates/SEDAN_ODT?loja=LOJA%20ODT", headers={"Authorization": f"Bearer {tok_odt}"}).get_json(),
                    ["termo.odt"],
                )
                self.assertEqual(
                    client.get("/configuracoes/lojas/api/LOJA%20ODT/templates/SEDAN_ODT", headers={"Authorization": f"Bearer {tok_odt}"}).get_json(),
                    ["termo.odt"],
                )

                # 3. Cria entrega
                r_ent = client.post(
                    "/entregas/api/",
                    json={
                        "hora": "11:15",
                        "data_entrega": "26/11/2026",
                        "veiculo": "SEDAN_ODT",
                        "cor": "BRANCO",
                        "chassi": "9BWZZZ377VT007777",
                        "vendedor": "Vendedor ODT",
                        "vu": "XYZ9A88",
                        "nome": "CLIENTE & FILHOS <LTDA>",
                        "observacoes": "Linha 1\nLinha 2",
                        "loja": "LOJA ODT",
                    },
                    headers={"Authorization": f"Bearer {tok_odt}"},
                )
                self.assertEqual(r_ent.status_code, 200, r_ent.get_json())
                eid = database.buscar_entregas(termo_busca="9BWZZZ377VT007777")[0][0]

                # 4. Download individual preenchido (.odt) + valida pacote ODF e XML
                r_odt = client.get(f"/docs/gerar/{eid}/termo.odt", headers={"Authorization": f"Bearer {tok_odt}"})
                self.assertEqual(r_odt.status_code, 200)
                self.assertIn("opendocument.text", r_odt.content_type)
                with zipfile.ZipFile(io.BytesIO(r_odt.data), "r") as zout:
                    infos = zout.infolist()
                    self.assertEqual(infos[0].filename, "mimetype")
                    self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                    c_root = etree.fromstring(zout.read("content.xml"))
                    c_texto = "".join(c_root.itertext())
                    self.assertIn("Termo - SEDAN_ODT", c_texto)
                    self.assertIn("Cliente:CLIENTE & FILHOS <LTDA>", c_texto)
                    self.assertIn("Obs: LINHA 1", c_texto)
                    self.assertIn("Placa: XYZ9A88", c_texto)
                    brs = c_root.findall(".//{urn:oasis:names:tc:opendocument:xmlns:text:1.0}line-break")
                    self.assertGreaterEqual(len(brs), 2)

                    s_root = etree.fromstring(zout.read("styles.xml"))
                    s_texto = "".join(s_root.itertext())
                    self.assertIn("Filial: LOJA ODT", s_texto)
                    self.assertIn("Chassi: 9BWZZZ377VT007777", s_texto)

                # 5. Lote (.zip) inclui termo.odt
                r_zip = client.get(f"/docs/gerar-todos/{eid}", headers={"Authorization": f"Bearer {tok_odt}"})
                self.assertEqual(r_zip.status_code, 200)
                with zipfile.ZipFile(io.BytesIO(r_zip.data), "r") as zbatch:
                    self.assertEqual(zbatch.namelist(), ["termo.odt"])

                # 6. Anti-IDOR em /docs/imprimir/<id>/termo.odt
                r_403 = client.get(f"/docs/imprimir/{eid}/termo.odt", headers={"Authorization": f"Bearer {tok_outro}"})
                self.assertEqual(r_403.status_code, 403)

                # 7. Conversão real LibreOffice Writer Headless -> PDF
                r_pdf = client.get(f"/docs/imprimir/{eid}/termo.odt", headers={"Authorization": f"Bearer {tok_odt}"})
                self.assertEqual(r_pdf.status_code, 200)
                self.assertEqual(r_pdf.mimetype, "application/pdf")
                self.assertTrue(r_pdf.data.startswith(b"%PDF"))
                pdf_reader = PdfReader(io.BytesIO(r_pdf.data))
                self.assertGreaterEqual(len(pdf_reader.pages), 1)
                pdf_text = "\n".join(page.extract_text() or "" for page in pdf_reader.pages)
                self.assertIn("SEDAN_ODT", pdf_text)
                self.assertIn("CLIENTE & FILHOS <LTDA>", pdf_text)
                self.assertIn("9BWZZZ377VT007777", pdf_text)
                self.assertIn("XYZ9A88", pdf_text)
                self.assertIn("LOJA ODT", pdf_text)

    def test_vendedor_multi_loja_chat_migrar_e_docs(self):
        import io
        from unittest.mock import patch
        from docx import Document
        from core.security import gerar_api_token
        import blueprints.docs_bp as docs_bp
        import blueprints.configuracoes_bp as cfg_bp
        import blueprints.entregas_bp as ent_bp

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

        gid_a, tok_ent_a = _criar_e_login_dados("Ent ML A", "ent_ml_a", "SenhaMl123", "entrega-tecnica", "LOJA A")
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

    def test_consultor_readonly_multiloja_cadastro_aprovacao_e_modal(self):
        import io
        from core.security import gerar_api_token

        client = self.app.test_client()

        def _criar_e_login(nome, login, senha, nivel, loja):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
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

        _, tok_adm = _criar_e_login("Admin Consultor Test", "adm_cons_t", "SenhaAdm123!", "admin", "")
        _, tok_ent_a = _criar_e_login("Ent Consultor A", "ent_cons_a", "SenhaEnt123!", "entrega-tecnica", "LOJA ALPHA")

        # 1. Auto-cadastro de consultor: sem loja falha (400); múltiplas lojas (lista/string) e '*' funcionam
        r_sem_loja = client.post("/auth/cadastrar", json={
            "nome": "Consultor Sem Loja",
            "login": "cons_sem_loja",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "",
            "cpf": "333.444.555-00",
            "email": "sem@teste.com",
            "telefone": "(11) 98888-0000",
        })
        self.assertEqual(r_sem_loja.status_code, 400)

        r_lista = client.post("/auth/cadastrar", json={
            "nome": "Consultor Multi Cadastro",
            "login": "cons_multi_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": ["LOJA ALPHA", "LOJA BETA", "LOJA GAMMA"],
            "cpf": "333.444.555-66",
            "email": "multi.cons@teste.com",
            "telefone": "(11) 98888-1111",
        })
        self.assertEqual(r_lista.status_code, 200, r_lista.get_json())

        r_str = client.post("/auth/cadastrar", json={
            "nome": "Consultor String Cadastro",
            "login": "cons_str_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "LOJA ALPHA,LOJA BETA",
            "cpf": "333.444.555-77",
            "email": "str.cons@teste.com",
            "telefone": "(11) 98888-2222",
        })
        self.assertEqual(r_str.status_code, 200, r_str.get_json())

        r_all = client.post("/auth/cadastrar", json={
            "nome": "Consultor Todas Cadastro",
            "login": "cons_all_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "*",
            "cpf": "333.444.555-88",
            "email": "all.cons@teste.com",
            "telefone": "(11) 98888-3333",
        })
        self.assertEqual(r_all.status_code, 200, r_all.get_json())

        sols_adm = client.get("/usuarios/api/solicitacoes?status=pendente", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        sol_multi = next(s for s in sols_adm if s["login"] == "cons_multi_cad")
        self.assertEqual(sol_multi["loja"], "LOJA ALPHA,LOJA BETA,LOJA GAMMA")
        sol_str = next(s for s in sols_adm if s["login"] == "cons_str_cad")
        self.assertEqual(sol_str["loja"], "LOJA ALPHA,LOJA BETA")
        sol_all = next(s for s in sols_adm if s["login"] == "cons_all_cad")
        self.assertEqual(sol_all["loja"], "*")

        # 2. Entregador não vê nem aprova solicitação de consultor; Admin aprova apenas LOJA ALPHA e LOJA BETA
        sols_ent = client.get("/usuarios/api/solicitacoes?status=pendente", headers={"Authorization": f"Bearer {tok_ent_a}"}).get_json()
        self.assertFalse(any(s["login"] == "cons_multi_cad" for s in sols_ent))

        r_aprov_ent = client.post(
            f"/usuarios/api/solicitacoes/{sol_multi['id']}/processar",
            json={"acao": "aprovado", "dados": {"loja": "LOJA ALPHA"}},
            headers={"Authorization": f"Bearer {tok_ent_a}"},
        )
        self.assertEqual(r_aprov_ent.status_code, 400)

        r_aprov_adm = client.post(
            f"/usuarios/api/solicitacoes/{sol_multi['id']}/processar",
            json={"acao": "aprovado", "dados": {"nivel": "consultor", "loja": ["LOJA ALPHA", "LOJA BETA"]}},
            headers={"Authorization": f"Bearer {tok_adm}"},
        )
        self.assertEqual(r_aprov_adm.status_code, 200, r_aprov_adm.get_json())

        usuarios_lista = client.get("/usuarios/api/", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        cons_user = next(u for u in usuarios_lista if u["login"] == "cons_multi_cad")
        self.assertEqual(cons_user["loja"], "LOJA ALPHA,LOJA BETA")
        self.assertEqual(cons_user["cpf"], "333.444.555-66")
        self.assertEqual(cons_user["email"], "multi.cons@teste.com")
        self.assertEqual(cons_user["telefone"], "(11) 98888-1111")
        self.assertEqual(cons_user["gerentes_ids"], [])

        # 3. Cria entregas em LOJA ALPHA, LOJA BETA e LOJA GAMMA para testar isolamento e somente leitura
        def _criar_entrega(chassi, loja, cliente, data="27/11/2026", status_alvo="agendado"):
            ok_s, msg_s = database.salvar_entrega({
                "hora": "10:00",
                "data_entrega": data,
                "veiculo": "SUV TESTE",
                "cor": "BRANCO",
                "chassi": chassi,
                "vendedor": "Vend Teste",
                "nome": cliente,
                "loja": loja,
            }, "novo", status_alvo=status_alvo)
            self.assertTrue(ok_s, msg_s)
            return database.buscar_entregas(status=status_alvo, termo_busca=chassi)[0][0]

        eid_a = _criar_entrega("9BFCONS0000000001", "LOJA ALPHA", "Cliente Cons Alpha")
        eid_b = _criar_entrega("9BFCONS0000000002", "LOJA BETA", "Cliente Cons Beta")
        eid_g = _criar_entrega("9BFCONS0000000003", "LOJA GAMMA", "Cliente Cons Gamma")

        # Login web (sessão) e Bearer para o consultor aprovado
        c_cons = self.app.test_client()
        r_login_web = c_cons.post("/auth/login", json={"login": "cons_multi_cad", "senha": "SenhaCons123!"})
        self.assertEqual(r_login_web.status_code, 200)
        cons_db = auth.buscar_usuario_para_zero_trust(cons_user["id"])
        with self.app.app_context():
            tok_cons = gerar_api_token(cons_db["id"], cons_db["senha_hash"])
        hdr_cons = {"Authorization": f"Bearer {tok_cons}"}

        # Consultor vê Alpha e Beta, mas NÃO Gamma
        lista_web = client.get("/entregas/api/", headers=hdr_cons).get_json()
        chassis_vis = {r["chassi"] for r in lista_web}
        self.assertIn("9BFCONS0000000001", chassis_vis)
        self.assertIn("9BFCONS0000000002", chassis_vis)
        self.assertNotIn("9BFCONS0000000003", chassis_vis)

        lista_v1 = client.get("/api/v1/entregas", headers=hdr_cons).get_json()["data"]
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in lista_v1})

        lista_f_alpha = client.get("/entregas/api/?loja=LOJA%20ALPHA", headers=hdr_cons).get_json()
        self.assertTrue(all(r["loja"] == "LOJA ALPHA" for r in lista_f_alpha))
        self.assertIn("9BFCONS0000000001", {r["chassi"] for r in lista_f_alpha})
        self.assertEqual(client.get("/entregas/api/?loja=LOJA%20GAMMA", headers=hdr_cons).get_json(), [])

        self.assertEqual(client.get(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get(f"/entregas/api/{eid_b}", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get(f"/entregas/api/{eid_g}", headers=hdr_cons).status_code, 403)

        self.assertEqual(client.get("/dashboard/api/metricas", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/hoje", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/pendentes", headers=hdr_cons).status_code, 200)

        revs = client.get("/entregas/api/revisoes-pendentes", headers=hdr_cons).get_json()
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in revs})
        pends = client.get("/entregas/api/pendencias-entregues", headers=hdr_cons).get_json()
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in pends})

        rel_html = client.get("/docs/relatorio?data=2026-11-27", headers=hdr_cons)
        self.assertEqual(rel_html.status_code, 200)
        self.assertIn(b"CLIENTE CONS ALPHA", rel_html.data)
        self.assertIn(b"CLIENTE CONS BETA", rel_html.data)
        self.assertNotIn(b"CLIENTE CONS GAMMA", rel_html.data)

        csv_resp = client.get(f"/entregas/api/exportar?ids={eid_a},{eid_g}", headers=hdr_cons)
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b"9BFCONS0000000001", csv_resp.data)
        self.assertNotIn(b"9BFCONS0000000003", csv_resp.data)

        # Consultor é estritamente somente leitura (403 em chat, mutações e administração)
        self.assertEqual(c_cons.get("/chat/").status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/iniciar", json={"sessao_id": 0}).status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/mensagem", json={"texto": "oi", "sessao_id": 0}).status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/upload", data={"file": (io.BytesIO(b"%PDF-1.4"), "a.pdf")}, content_type="multipart/form-data").status_code, 403)

        self.assertEqual(client.post("/entregas/api/", json={"nome": "X"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.put(f"/entregas/api/{eid_a}", json={"nome": "X"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.put(f"/entregas/api/{eid_a}/campo", json={"campo": "revisao", "valor": 1}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/entregar", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/retornar", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/resolver", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post("/entregas/api/enviar-forms", json={"ids": [eid_a]}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/confirmacoes/api/{eid_a}/whatsapp", json={"telefone": "11999999999"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/contatos/api/", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/solicitacoes/api/", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/usuarios/api/", headers=hdr_cons).status_code, 403)

        # 4. Admin altera lojas do consultor dinamicamente (preservando CPF/e-mail/telefone)
        r_upd = client.put(
            f"/usuarios/api/{cons_user['id']}",
            json={"nome": cons_user["nome"], "nivel": "consultor", "ativo": True, "loja": "LOJA GAMMA"},
            headers={"Authorization": f"Bearer {tok_adm}"},
        )
        self.assertEqual(r_upd.status_code, 200, r_upd.get_json())
        cons_atualizado = client.get(f"/usuarios/api/{cons_user['id']}", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        self.assertEqual(cons_atualizado["loja"], "LOJA GAMMA")
        self.assertEqual(cons_atualizado["cpf"], "333.444.555-66")
        self.assertEqual(cons_atualizado["email"], "multi.cons@teste.com")
        self.assertEqual(cons_atualizado["telefone"], "(11) 98888-1111")

        # Zero Trust reflete imediatamente a troca de loja
        self.assertEqual(client.get(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get(f"/entregas/api/{eid_g}", headers=hdr_cons).status_code, 200)

        # 5. Renderização HTML: cadastro multi-loja, modal protegido contra clique fora e UI read-only do consultor
        html_cad = client.get("/auth/cadastrar").data.decode("utf-8")
        self.assertIn("Lojas para Consulta *", html_cad)
        self.assertIn("Todas as Lojas (*)", html_cad)

        c_ent = self.app.test_client()
        self.assertEqual(c_ent.post("/auth/login", json={"login": "ent_cons_a", "senha": "SenhaEnt123!"}).status_code, 200)
        html_ent = c_ent.get("/entregas/").data.decode("utf-8")
        self.assertNotIn('@click.self="modal.aberto = false"', html_ent)
        self.assertIn("fecharModal()", html_ent)
        self.assertIn("limparRascunhoNovo()", html_ent)

        html_cons_ent = c_cons.get("/entregas/").data.decode("utf-8")
        self.assertNotIn("/chat", html_cons_ent)
        self.assertNotIn("＋ Nova Entrega", html_cons_ent)
        self.assertNotIn("abrirModal('editar'", html_cons_ent)
        self.assertNotIn("excluir(r.id)", html_cons_ent)
        self.assertIn("Todas as lojas autorizadas", html_cons_ent)

        html_cons_pend = c_cons.get("/entregas/pendencias").data.decode("utf-8")
        self.assertNotIn("resolver(r.id)", html_cons_pend)
        self.assertIn("Todas as lojas autorizadas", html_cons_pend)

        html_cons_rev = c_cons.get("/entregas/revisoes").data.decode("utf-8")
        self.assertNotIn("marcarRevisaoAgendada(r.id)", html_cons_rev)
        self.assertIn("Todas as lojas autorizadas", html_cons_rev)

    def test_p0_security_fixes(self):
        import io
        import json
        from unittest.mock import patch
        from docx import Document
        from core.security import gerar_api_token
        from services import email_sender
        import blueprints.docs_bp as docs_bp
        import blueprints.configuracoes_bp as cfg_bp
        import blueprints.entregas_bp as ent_bp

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
        import sqlite3
        from datetime import datetime, timedelta
        from unittest.mock import patch
        from core import config as cfg_mod
        from core.security import gerar_api_token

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

    def test_nfe_xml_and_multibrand_pdf_extraction(self):
        import io
        from unittest.mock import patch, MagicMock
        from core.security import gerar_api_token
        from services.nfe_xml_extractor import extract_data_from_nfe_xml
        from services.pdf_extractor import extract_data_from_pdf

        xml_navegador = """- <nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
- <NFe xmlns="http://www.portalfiscal.inf.br/nfe">
- <infNFe versao="4.00" Id="NFe33261155555555000155550010000000101000000010">
- <ide>
  <nNF>10</nNF>
  </ide>
- <emit>
  <CNPJ>55555555000155</CNPJ>
  <xNome>LOJA GAC EXEMPLO LTDA</xNome>
- <enderEmit>
  <CEP>20771001</CEP>
  <fone>2130001000</fone>
  </enderEmit>
  </emit>
- <dest>
  <CPF>12345678900</CPF>
  <xNome>MARIANA OLIVEIRA SANTOS</xNome>
- <enderDest>
  <xLgr>RUA TESTE EXEMPLO</xLgr>
  <nro>120</nro>
  <xCpl>BLOCO B APTO 302</xCpl>
  <xBairro>CENTRO</xBairro>
  <xMun>RIO DE JANEIRO</xMun>
  <UF>RJ</UF>
  <CEP>20010000</CEP>
  <fone>9284001122</fone>
  </enderDest>
  <email>mariana.teste@exemplo.com</email>
  </dest>
- <det nItem="1">
- <prod>
  <xProd>GS3 ELITE</xProd>
- <veicProd>
  <chassi>9BWZZZ377VT110123</chassi>
  <xCor>Branco Marfim</xCor>
  </veicProd>
  </prod>
  <infAdProd>VEICULO NOVO|MODELO: GS3 ELITE|CHASSI: 9BWZZZ377VT110123|COR EXTERNA: Branco Marfim|</infAdProd>
  </det>
- <infAdic>
  <infCpl>* VENDEDOR: GB Lucas Pereira Vend VN CPF: 999.888.777-00 * PROCON CEP: 20040-000 TEL: 21 2333-0021</infCpl>
  </infAdic>
  </infNFe>
  </NFe>
  </nfeProc>"""

        with tempfile.TemporaryDirectory() as loja_tmp:
            os.makedirs(os.path.join(loja_tmp, "LOJA GAC TESTE", "GS3 ELITE"), exist_ok=True)
            with patch.object(database, "PASTA_ARQUIVOS", loja_tmp):
                # 1. Sem vendedor cadastrado com CPF -> nome limpo sem sigla/cargo
                res_sem_cad = extract_data_from_nfe_xml(xml_navegador, loja="LOJA GAC TESTE")
                self.assertEqual(res_sem_cad.get("vendedor"), "Lucas Pereira")
                self.assertEqual(res_sem_cad.get("nome"), "MARIANA OLIVEIRA SANTOS")
                self.assertEqual(res_sem_cad.get("cpfcnpj"), "123.456.789-00")
                self.assertEqual(res_sem_cad.get("email"), "mariana.teste@exemplo.com")
                self.assertEqual(res_sem_cad.get("telefone"), "9284001122")
                self.assertEqual(res_sem_cad.get("endereco"), "RUA TESTE EXEMPLO, 120 - BLOCO B APTO 302 - CENTRO")
                self.assertEqual(res_sem_cad.get("cep"), "20010000")
                self.assertEqual(res_sem_cad.get("cidade"), "RIO DE JANEIRO")
                self.assertEqual(res_sem_cad.get("estado"), "RJ")
                self.assertEqual(res_sem_cad.get("chassi"), "9BWZZZ377VT110123")
                self.assertEqual(res_sem_cad.get("cor"), "Branco Marfim")
                self.assertEqual(res_sem_cad.get("veiculo"), "GS3 ELITE")
                self.assertNotIn("proposta", res_sem_cad)
                self.assertNotIn("observacoes", res_sem_cad)

                # 2. Com vendedor oficial cadastrado com o CPF -> resolve nome oficial do usuário
                ok_ent, _ = auth.criar_usuario("Ent GAC", "ent_gac", "SenhaGac123!", "entrega-tecnica", loja="LOJA GAC TESTE")
                self.assertTrue(ok_ent)
                auth.autenticar("ent_gac", "SenhaGac123!")
                ent_gac_id = auth.Sessao.usuario_id()
                auth.Sessao.encerrar()

                ok_vend, _ = auth.criar_usuario(
                    "Lucas Oficial Teste", "vend_gac_cpf", "SenhaGac123!", "vendedor",
                    gerente_ids=[ent_gac_id], loja="LOJA GAC TESTE", cpf="999.888.777-00",
                )
                self.assertTrue(ok_vend)
                auth.autenticar("vend_gac_cpf", "SenhaGac123!")
                vend_gac_id = auth.Sessao.usuario_id()
                auth.Sessao.encerrar()

                res_com_cad = extract_data_from_nfe_xml(xml_navegador, loja="LOJA GAC TESTE")
                self.assertEqual(res_com_cad.get("vendedor"), "Lucas Oficial Teste")

                # 3. Bloqueio anti-XXE
                xxe_payload = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><nfeProc/>'
                res_xxe = extract_data_from_nfe_xml(xxe_payload)
                self.assertIn("erro", res_xxe)

                # 4. Endpoints HTTP: /entregas/api/extrair-pdf (.xml e XML colado) + /chat/api/upload
                with self.app.app_context():
                    ent_db = auth.buscar_usuario_para_zero_trust(ent_gac_id)
                    vend_db = auth.buscar_usuario_para_zero_trust(vend_gac_id)
                    tok_ent = gerar_api_token(ent_db["id"], ent_db["senha_hash"])
                    tok_vend = gerar_api_token(vend_db["id"], vend_db["senha_hash"])

                client = self.app.test_client()
                r_up_xml = client.post(
                    "/entregas/api/extrair-pdf",
                    data={"file": (io.BytesIO(xml_navegador.encode("utf-8")), "nota_gac.xml")},
                    content_type="multipart/form-data",
                    headers={"Authorization": f"Bearer {tok_ent}"},
                )
                self.assertEqual(r_up_xml.status_code, 200, r_up_xml.get_json())
                self.assertEqual(r_up_xml.get_json()["origem"], "xml")
                self.assertEqual(r_up_xml.get_json()["campos"]["chassi"], "9BWZZZ377VT110123")
                self.assertEqual(r_up_xml.get_json()["campos"]["vendedor"], "Lucas Oficial Teste")
                self.assertNotIn("proposta", r_up_xml.get_json()["campos"])

                r_paste_xml = client.post(
                    "/entregas/api/extrair-documento",
                    json={"xml_texto": xml_navegador},
                    headers={"Authorization": f"Bearer {tok_ent}"},
                )
                self.assertEqual(r_paste_xml.status_code, 200)
                self.assertEqual(r_paste_xml.get_json()["campos"]["email"], "mariana.teste@exemplo.com")

                # Chat aceita XML colado com 1 clique e já traz e-mail sem aviso de e-mail ausente
                hdr_vend = {"Authorization": f"Bearer {tok_vend}"}
                self.assertEqual(client.post("/chat/api/iniciar", json={"sessao_id": 0}, headers=hdr_vend).status_code, 200)
                r_chat_xml = client.post(
                    "/chat/api/upload",
                    json={"xml_texto": xml_navegador, "sessao_id": 0},
                    headers=hdr_vend,
                )
                self.assertEqual(r_chat_xml.status_code, 200, r_chat_xml.get_json())
                body_chat = r_chat_xml.get_json()
                self.assertTrue(body_chat["ok"])
                self.assertEqual(body_chat["origem"], "xml")
                self.assertEqual(body_chat["step"], "conferir_pdf")
                self.assertIn("mariana.teste@exemplo.com", body_chat["mensagem"])
                self.assertNotIn("Não encontramos o e-mail", body_chat["mensagem"])

                # 5. Melhorias multi-marca no PDF DANFE (pipe '|', telefone destinatário, vendedor com acento, proposta/obs vazios)
                danfe_gac_pdf = (
                    "DANFE NF-e Número: 000010 Série: 1\n"
                    "FONE EMITENTE: (21) 3000-1000\n"
                    "DESTINATÁRIO / REMETENTE\n"
                    "NOME/RAZÃO SOCIAL\n"
                    "MARIANA OLIVEIRA SANTOS\n"
                    "CPF / CNPJ: 123.456.789-00\n"
                    "FONE: (92) 98888-7766 RJ\n"
                    "DADOS DOS PRODUTOS / SERVIÇOS\n"
                    "MODELO: GS3 ELITE|CHASSI: 9BWZZZ377VT110999|COR EXTERNA: Azul Eclipse|PORTAS: 5|\n"
                    "DADOS ADICIONAIS\n"
                    "VENDEDOR: GB João André Vend VN\n"
                    "PROCON TEL: (21) 2333-0021\n"
                )
                page = MagicMock()
                page.extract_text.return_value = danfe_gac_pdf
                pdf = MagicMock()
                pdf.pages = [page]
                ctx = MagicMock()
                ctx.__enter__.return_value = pdf
                ctx.__exit__.return_value = False

                with patch("pdfplumber.open", return_value=ctx):
                    pdf_res = extract_data_from_pdf(b"%PDF-1.4 fake", loja="LOJA GAC TESTE")

                self.assertEqual(pdf_res.get("veiculo"), "GS3 ELITE")
                self.assertEqual(pdf_res.get("cor"), "Azul Eclipse")
                self.assertEqual(pdf_res.get("chassi"), "9BWZZZ377VT110999")
                self.assertEqual(pdf_res.get("telefone"), "92988887766")
                self.assertEqual(pdf_res.get("vendedor"), "João André")
                self.assertNotIn("proposta", pdf_res)
                self.assertNotIn("observacoes", pdf_res)

    def test_admin_operacional_permissoes_e_anti_escalonamento(self):
        import io
        from unittest.mock import patch
        from docx import Document
        from blueprints import docs_bp, configuracoes_bp as cfg_bp, entregas_bp as ent_bp
        from core.security import gerar_api_token

        client = self.app.test_client()

        # Proteção contra rebaixar/desativar o último Admin Principal ativo
        ativos_adm = [u for u in auth.listar_usuarios() if u["nivel"] == "admin" and u["ativo"]]
        if len(ativos_adm) == 1:
            ultimo_id = ativos_adm[0]["id"]
            ok_reb, msg_reb = auth.atualizar_usuario(
                ultimo_id, ativos_adm[0]["nome"], "vendedor", True, executor_nivel="admin"
            )
            self.assertFalse(ok_reb)
            self.assertIn("último", msg_reb.lower())
            ok_des, _ = auth.atualizar_usuario(
                ultimo_id, ativos_adm[0]["nome"], "admin", False, executor_nivel="admin"
            )
            self.assertFalse(ok_des)

        def _criar_user_token(nome, login, senha, nivel, loja=""):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            auth.alterar_senha(uid, senha)
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                return uid, gerar_api_token(udb["id"], udb["senha_hash"])

        adm_id, tok_adm = _criar_user_token("Admin Principal Op", "adm_princ_op", "SenhaAdmPrinc123!", "admin", "")
        op_id, tok_op = _criar_user_token("Admin Operacional", "adm_oper_1", "SenhaAdmOp123!", "admin-operacional", "")
        hdr_adm = {"Authorization": f"Bearer {tok_adm}"}
        hdr_op = {"Authorization": f"Bearer {tok_op}"}

        # 1. Acesso operacional multi-loja (entregas, dashboard, logs, vínculos, solicitações)
        database.salvar_entrega({
            "hora": "09:00", "data_entrega": "05/12/2026", "veiculo": "RANGER",
            "cor": "PRATA", "chassi": "9BFOP000000000001", "vendedor": "Vend A",
            "nome": "Cli Op A", "loja": "LOJA OP A",
        }, "novo")
        database.salvar_entrega({
            "hora": "10:00", "data_entrega": "05/12/2026", "veiculo": "COMPASS",
            "cor": "PRETA", "chassi": "9BFOP000000000002", "vendedor": "Vend B",
            "nome": "Cli Op B", "loja": "LOJA OP B",
        }, "novo")

        r_ent = client.get("/api/v1/entregas", headers=hdr_op)
        self.assertEqual(r_ent.status_code, 200)
        chassis = {item["chassi"] for item in r_ent.get_json()["data"]}
        self.assertIn("9BFOP000000000001", chassis)
        self.assertIn("9BFOP000000000002", chassis)

        self.assertEqual(client.get("/dashboard/api/metricas", headers=hdr_op).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/logs?limite=10", headers=hdr_op).status_code, 200)
        self.assertEqual(client.get("/usuarios/api/logs?limite=10", headers=hdr_op).status_code, 200)

        # Aprovação de auto-cadastro (entrega-tecnica e consultor) por admin-operacional
        ok_s1, msg_s1 = auth.criar_solicitacao_cadastro(
            "Entregador Via Op", "ent_via_op", "SenhaEntOp123!", "entrega-tecnica",
            "LOJA OP A", "601.100.200-01", "entop@teste.com", "11988881001"
        )
        ok_s2, msg_s2 = auth.criar_solicitacao_cadastro(
            "Consultor Via Op", "cons_via_op", "SenhaConsOp123!", "consultor",
            "LOJA OP A,LOJA OP B", "601.100.200-02", "consop@teste.com", "11988881002"
        )
        self.assertTrue(ok_s1 and ok_s2, f"{msg_s1} | {msg_s2}")

        sols = client.get("/usuarios/api/solicitacoes?status=pendente", headers=hdr_op).get_json()
        for login_sol in ("ent_via_op", "cons_via_op"):
            sid = next(s["id"] for s in sols if s["login"] == login_sol)
            r_ap = client.post(
                f"/usuarios/api/solicitacoes/{sid}/processar",
                json={"acao": "aprovado"},
                headers=hdr_op,
            )
            self.assertEqual(r_ap.status_code, 200, r_ap.get_json())

        # Aprovação de vínculo de vendedor por admin-operacional
        ok_v, _ = auth.criar_usuario("Vend Vinc Op", "vend_vinc_op", "SenhaVendOp123!", "vendedor", loja="LOJA OP A")
        self.assertTrue(ok_v)
        lista_u = client.get("/usuarios/api/", headers=hdr_op).get_json()
        vend_vinc_id = next(u["id"] for u in lista_u if u["login"] == "vend_vinc_op")
        ent_via_id = next(u["id"] for u in lista_u if u["login"] == "ent_via_op")
        database.criar_solicitacao_vinculo(vend_vinc_id, ent_via_id, "LOJA OP A")
        vincs = client.get("/solicitacoes/api/vinculos?status=pendente", headers=hdr_op).get_json()
        vid = next(v["id"] for v in vincs if v["login_vendedor"] == "vend_vinc_op")
        self.assertEqual(client.post(f"/solicitacoes/api/vinculos/{vid}/aprovar", headers=hdr_op).status_code, 200)

        # CRUD de usuários comuns por admin-operacional
        r_cr_u = client.post(
            "/usuarios/api/",
            json={
                "nome": "Vend Criado Op",
                "login": "vend_criado_op",
                "senha": "SenhaVendCriado123!",
                "nivel": "vendedor",
                "loja": "LOJA OP A",
            },
            headers=hdr_op,
        )
        self.assertEqual(r_cr_u.status_code, 200, r_cr_u.get_json())
        vend_cr_id = next(u["id"] for u in client.get("/usuarios/api/", headers=hdr_op).get_json() if u["login"] == "vend_criado_op")
        self.assertEqual(
            client.put(
                f"/usuarios/api/{vend_cr_id}",
                json={"nome": "Vend Criado Op Edit", "nivel": "vendedor", "ativo": True, "loja": "LOJA OP B"},
                headers=hdr_op,
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                f"/usuarios/api/{vend_cr_id}/redefinir-senha",
                json={"nova_senha": "NovaSenhaVend123!"},
                headers=hdr_op,
            ).status_code,
            200,
        )

        # 2. Anti-Escalonamento de Privilégios (403)
        for nivel_proibido in ("admin", "admin-operacional"):
            self.assertEqual(
                client.post(
                    "/usuarios/api/",
                    json={
                        "nome": "Escalonamento",
                        "login": f"esc_{nivel_proibido}",
                        "senha": "SenhaEsc123!",
                        "nivel": nivel_proibido,
                    },
                    headers=hdr_op,
                ).status_code,
                403,
            )
            self.assertEqual(
                client.put(
                    f"/usuarios/api/{vend_cr_id}",
                    json={"nome": "Promovido", "nivel": nivel_proibido, "ativo": True, "loja": ""},
                    headers=hdr_op,
                ).status_code,
                403,
            )

        self.assertEqual(
            client.put(
                f"/usuarios/api/{adm_id}",
                json={"nome": "Hack", "nivel": "vendedor", "ativo": True, "loja": ""},
                headers=hdr_op,
            ).status_code,
            403,
        )
        self.assertEqual(
            client.post(
                f"/usuarios/api/{adm_id}/redefinir-senha",
                json={"nova_senha": "HackSenha123!"},
                headers=hdr_op,
            ).status_code,
            403,
        )
        self.assertEqual(client.delete(f"/usuarios/api/{adm_id}", headers=hdr_op).status_code, 403)
        self.assertEqual(client.delete(f"/usuarios/api/{vend_cr_id}", headers=hdr_op).status_code, 200)

        # 3. Modo Consulta em Lojas e bloqueio de rotas críticas (403)
        with tempfile.TemporaryDirectory() as loja_tmp, tempfile.TemporaryDirectory() as bkp_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "BACKUPS_DIR", bkp_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                self.assertEqual(client.post("/configuracoes/lojas/api/", json={"nome": "LOJA CONSULTA"}, headers=hdr_adm).status_code, 200)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/params",
                        json={"loja": "LOJA CONSULTA", "cnpj": "99.999.999/0001-99", "smtp_pass": "SegredoConsulta123"},
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    client.post("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", json={"nome": "CARRO_C"}, headers=hdr_adm).status_code,
                    200,
                )
                buf_doc = io.BytesIO()
                d_tmp = Document()
                d_tmp.add_paragraph("Modelo Consulta")
                d_tmp.save(buf_doc)
                doc_bytes = buf_doc.getvalue()
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C",
                        data={"template": (io.BytesIO(doc_bytes), "doc.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )

                # Consultas liberadas (200) para admin-operacional
                self.assertIn("LOJA CONSULTA", client.get("/configuracoes/lojas/api/", headers=hdr_op).get_json())
                r_params_op = client.get("/configuracoes/lojas/api/params", headers=hdr_op)
                self.assertEqual(r_params_op.status_code, 200)
                params_op = r_params_op.get_json()
                self.assertEqual(params_op["LOJA CONSULTA"]["smtp_pass"], "")
                self.assertTrue(params_op["LOJA CONSULTA"]["smtp_pass_definida"])
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", headers=hdr_op).get_json(), ["CARRO_C"])
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C", headers=hdr_op).get_json(), ["doc.docx"])
                r_dl = client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C/doc.docx", headers=hdr_op)
                self.assertEqual(r_dl.status_code, 200)
                r_dl.close()

                # Sessão Web HTML: admin-operacional vê modo consulta e não vê criação/exclusão nem opções admin
                c_web = self.app.test_client()
                self.assertEqual(c_web.post("/auth/login", json={"login": "adm_oper_1", "senha": "SenhaAdmOp123!"}).status_code, 200)
                html_cfg = c_web.get("/configuracoes/").data.decode("utf-8")
                self.assertIn("Modo Consulta (Admin Operacional)", html_cfg)
                self.assertNotIn("Nova Loja", html_cfg)
                self.assertNotIn("Zona de Perigo", html_cfg)
                self.assertNotIn("Sistema &amp; Backups", html_cfg)

                html_usr = c_web.get("/usuarios/").data.decode("utf-8")
                self.assertNotIn('<option value="admin">', html_usr)
                self.assertNotIn('<option value="admin-operacional">', html_usr)

                # Mutações críticas bloqueadas (403)
                self.assertEqual(client.post("/configuracoes/lojas/api/", json={"nome": "LOJA PROIBIDA"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/params", json={"loja": "LOJA CONSULTA", "cnpj": "00"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/impacto", headers=hdr_op).status_code, 403)
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA", json={"confirmacao_nome": "LOJA CONSULTA", "senha_atual": "SenhaAdmOp123!"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/lojas/api/quarentena", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/quarentena/restaurar", json={"arquivo": "x.zip"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/testar-smtp", json={"loja": "LOJA CONSULTA"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", json={"nome": "OUTRO"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos/CARRO_C", headers=hdr_op).status_code, 403)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C",
                        data={"template": (io.BytesIO(doc_bytes), "novo.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_op,
                    ).status_code,
                    403,
                )
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C/doc.docx", headers=hdr_op).status_code, 403)
                self.assertEqual(
                    client.post(
                        "/docs/upload-template/CARRO_C",
                        data={"loja": "LOJA CONSULTA", "template": (io.BytesIO(doc_bytes), "novo.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_op,
                    ).status_code,
                    403,
                )
                self.assertEqual(client.delete("/docs/template/CARRO_C/doc.docx?loja=LOJA%20CONSULTA", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/backup", headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/api/backups", headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/api/", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/", json={"smtp_host": "x"}, headers=hdr_op).status_code, 403)

    def test_protecao_exclusao_loja_quarentena_e_restauracao(self):
        import io
        from unittest.mock import patch
        from docx import Document
        from blueprints import docs_bp, configuracoes_bp as cfg_bp, entregas_bp as ent_bp
        from core.security import gerar_api_token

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
