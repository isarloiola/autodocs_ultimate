import base64
import gc
import hashlib
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from docx import Document
from PIL import Image, ImageDraw
from pypdf import PdfReader

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import blueprints.configuracoes_bp as configuracoes_bp
import blueprints.docs_bp as docs_bp
import blueprints.entregas_bp as entregas_bp
from core.app_factory import create_app
from core.checklist_padrao import resolver_config_loja_documento
import core.paths as paths
from services import auth, contacts_db, database, word_generator


def _gerar_png_assinatura_bytes(vazio: bool = False, cor: tuple = (15, 23, 42, 255)) -> bytes:
    img = Image.new("RGBA", (320, 120), (255, 255, 255, 0))
    if not vazio:
        draw = ImageDraw.Draw(img)
        draw.line([(20, 90), (110, 30), (200, 80), (290, 25)], fill=cor, width=4)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _gerar_png_data_url(vazio: bool = False) -> str:
    return "data:image/png;base64," + base64.b64encode(_gerar_png_assinatura_bytes(vazio=vazio)).decode("ascii")


class EntregaDigitalAssinaturasTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_dir = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls._tmp_dir.name, "test_ed_entregas.db")
        cls.cfg_path = os.path.join(cls._tmp_dir.name, "test_ed_config.db")
        cls.lojas_dir = os.path.join(cls._tmp_dir.name, "lojas")
        cls.assinaturas_dir = os.path.join(cls._tmp_dir.name, "assinaturas")
        os.makedirs(cls.lojas_dir, exist_ok=True)
        os.makedirs(cls.assinaturas_dir, exist_ok=True)

        cls._orig_paths = {
            "paths.DB_NAME": paths.DB_NAME,
            "paths.CONFIG_DB": paths.CONFIG_DB,
            "paths.PASTA_ARQUIVOS": paths.PASTA_ARQUIVOS,
            "paths.ASSINATURAS_DIR": paths.ASSINATURAS_DIR,
            "database.DB_NAME": database.DB_NAME,
            "database.CONFIG_DB": database.CONFIG_DB,
            "database.PASTA_ARQUIVOS": database.PASTA_ARQUIVOS,
            "auth.DB_NAME": auth.DB_NAME,
            "auth.CONFIG_DB": auth.CONFIG_DB,
            "contacts_db.DB_NAME": contacts_db.DB_NAME,
            "configuracoes_bp.PASTA_ARQ": configuracoes_bp.PASTA_ARQ,
            "docs_bp.PASTA_ARQ": docs_bp.PASTA_ARQ,
            "entregas_bp.PASTA_ARQ": entregas_bp.PASTA_ARQ,
        }

        paths.DB_NAME = cls.db_path
        paths.CONFIG_DB = cls.cfg_path
        paths.PASTA_ARQUIVOS = cls.lojas_dir
        paths.ASSINATURAS_DIR = cls.assinaturas_dir
        database.DB_NAME = cls.db_path
        database.CONFIG_DB = cls.cfg_path
        database.PASTA_ARQUIVOS = cls.lojas_dir
        auth.DB_NAME = cls.db_path
        auth.CONFIG_DB = cls.cfg_path
        contacts_db.DB_NAME = cls.db_path
        configuracoes_bp.PASTA_ARQ = cls.lojas_dir
        docs_bp.PASTA_ARQ = cls.lojas_dir
        entregas_bp.PASTA_ARQ = cls.lojas_dir

        database.setup_inicial()

        cls.app = create_app("development")
        cls.app.config["WTF_CSRF_ENABLED"] = False
        cls.app.config["TESTING"] = True

        # Cria usuários para todos os perfis relevantes e libera senha_padrao
        auth.criar_usuario("Admin Principal", "adm_ed", "SenhaForte123", "admin", loja="*")
        auth.criar_usuario("Admin Operacional", "adm_op_ed", "SenhaForte123", "admin-operacional", loja="*")
        auth.criar_usuario("Entregador Alfa", "ent_alfa", "SenhaForte123", "entrega-tecnica", loja="LOJA ALFA")
        auth.criar_usuario("Entregador Beta", "ent_beta", "SenhaForte123", "entrega-tecnica", loja="LOJA BETA")
        auth.criar_usuario("Vendedor Alfa", "vend_alfa", "SenhaForte123", "vendedor", loja="LOJA ALFA")
        auth.criar_usuario("Vendedor Beta", "vend_beta", "SenhaForte123", "vendedor", loja="LOJA BETA")

        from core.db import get_db_conn
        with get_db_conn(cls.db_path) as conn:
            conn.execute("UPDATE usuarios SET senha_padrao = 0")

        cls._clients = {}
        for idx, login_u in enumerate(("adm_ed", "adm_op_ed", "ent_alfa", "ent_beta", "vend_alfa", "vend_beta")):
            c = cls.app.test_client()
            resp = c.post(
                "/auth/login",
                json={"login": login_u, "senha": "SenhaForte123"},
                environ_base={"REMOTE_ADDR": f"10.252.0.{10 + idx}"},
            )
            assert resp.status_code == 200, resp.get_data(as_text=True)
            cls._clients[login_u] = c

        # Cria duas lojas isoladas no temp dir
        os.makedirs(os.path.join(cls.lojas_dir, "LOJA ALFA", "COMPASS"), exist_ok=True)
        os.makedirs(os.path.join(cls.lojas_dir, "LOJA BETA", "BRONCO"), exist_ok=True)
        database.salvar_config_loja("LOJA ALFA", {
            "cnpj": "11.111.111/0001-11",
            "dominio": "alfa.com.br",
            "app_name": "My Alfa App",
            "tem_app": True,
            "smtp_host": "smtp.alfa.com.br",
            "smtp_port": "587",
            "smtp_user": "entregas@alfa.com.br",
            "smtp_pass": "segredo",
            "smtp_from": "entregas@alfa.com.br",
            "smtp_nome": "Loja Alfa",
            "exibir_pesquisa_entrega": True,
        })
        database.salvar_config_loja("LOJA BETA", {
            "cnpj": "22.222.222/0001-22",
            "dominio": "beta.com.br",
            "app_name": "",
            "tem_app": False,
            "exibir_pesquisa_entrega": False,
        })

        # Cria uma entrega em LOJA ALFA e outra em LOJA BETA
        database.salvar_entrega({
            "hora": "14:00",
            "data_entrega": "30/11/2026",
            "veiculo": "COMPASS",
            "cor": "PRETO",
            "chassi": "9BWZZZ377VT004251",
            "tipo_proposta": "VD",
            "proposta": "9001",
            "vendedor": "Vendedor Alfa",
            "vu": "ABC1D23",
            "emplacamento": 1,
            "acessorios": "INSULFILM",
            "nome": "CARLOS SILVA",
            "cpfcnpj": "123.456.789-00",
            "telefone": "(21) 99999-1111",
            "email": "carlos.silva@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        entregas_alfa = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VT004251")
        cls.entrega_alfa_id = entregas_alfa[0][0]

        database.salvar_entrega({
            "hora": "15:00",
            "data_entrega": "30/11/2026",
            "veiculo": "BRONCO",
            "cor": "AZUL",
            "chassi": "3FMCR9C6XPRA11111",
            "tipo_proposta": "SR",
            "proposta": "9002",
            "vendedor": "Vendedor Beta",
            "vu": "",
            "emplacamento": 0,
            "nome": "MARIA SOUZA",
            "cpfcnpj": "987.654.321-00",
            "telefone": "(21) 98888-2222",
            "email": "maria.souza@example.com",
            "loja": "LOJA BETA",
        }, "novo")
        entregas_beta = database.buscar_entregas(status="agendado", termo_busca="3FMCR9C6XPRA11111")
        cls.entrega_beta_id = entregas_beta[0][0]

    @classmethod
    def tearDownClass(cls):
        paths.DB_NAME = cls._orig_paths["paths.DB_NAME"]
        paths.CONFIG_DB = cls._orig_paths["paths.CONFIG_DB"]
        paths.PASTA_ARQUIVOS = cls._orig_paths["paths.PASTA_ARQUIVOS"]
        paths.ASSINATURAS_DIR = cls._orig_paths["paths.ASSINATURAS_DIR"]
        database.DB_NAME = cls._orig_paths["database.DB_NAME"]
        database.CONFIG_DB = cls._orig_paths["database.CONFIG_DB"]
        database.PASTA_ARQUIVOS = cls._orig_paths["database.PASTA_ARQUIVOS"]
        auth.DB_NAME = cls._orig_paths["auth.DB_NAME"]
        auth.CONFIG_DB = cls._orig_paths["auth.CONFIG_DB"]
        contacts_db.DB_NAME = cls._orig_paths["contacts_db.DB_NAME"]
        configuracoes_bp.PASTA_ARQ = cls._orig_paths["configuracoes_bp.PASTA_ARQ"]
        docs_bp.PASTA_ARQ = cls._orig_paths["docs_bp.PASTA_ARQ"]
        entregas_bp.PASTA_ARQ = cls._orig_paths["entregas_bp.PASTA_ARQ"]
        gc.collect()
        try:
            cls._tmp_dir.cleanup()
        except Exception:
            pass

    def _login(self, login_str: str, senha: str = "SenhaForte123"):
        return self._clients[login_str]

    def test_word_generator_image_and_text_tags_and_backward_compat(self):
        tmpl_path = os.path.join(self._tmp_dir.name, "tmpl_tags_img.docx")
        doc = Document()
        doc.sections[0].header.paragraphs[0].text = "Loja: {{ loja_nome }} {{ logo_loja }}"
        doc.add_paragraph("Cliente: {{ nome }} | Entregador: {{ entregador }} | KM: {{ km_entrega }}")
        tbl = doc.add_table(rows=1, cols=2)
        tbl.rows[0].cells[0].paragraphs[0].text = "Cli: {{ assinatura_cliente }}"
        tbl.rows[0].cells[1].paragraphs[0].text = "Ent: {{ assinatura_entregador }} | Proto: {{ protocolo_assinatura }}"
        doc.save(tmpl_path)

        dados = database.buscar_registro_completo(self.entrega_alfa_id)
        # 1) Modo tradicional (sem imagens / sem assinatura): tags novas devem sair vazias
        ctx_sem = word_generator.preparar_dados_word(dados)
        doc_sem = word_generator.preencher_template(tmpl_path, ctx_sem)
        out_sem = io.BytesIO()
        doc_sem.save(out_sem)
        with zipfile.ZipFile(io.BytesIO(out_sem.getvalue())) as z:
            xml_doc = z.read("word/document.xml").decode("utf-8")
            xml_hdr = z.read("word/header1.xml").decode("utf-8")
            self.assertNotIn("assinatura_cliente", xml_doc)
            self.assertNotIn("logo_loja", xml_hdr)
            self.assertEqual([n for n in z.namelist() if n.startswith("word/media/")], [])

        # 2) Modo com imagens + extras
        ctx_com = word_generator.preparar_dados_word(dados, extras={
            "entregador": "Entregador Alfa",
            "km_entrega": "12",
            "protocolo_assinatura": "ED-TEST-001",
            "chk_emplacado": "X",
        })
        png_logo = _gerar_png_assinatura_bytes(vazio=False, cor=(15, 23, 42, 255))
        png_cli = _gerar_png_assinatura_bytes(vazio=False, cor=(180, 20, 20, 255))
        png_ent = _gerar_png_assinatura_bytes(vazio=False, cor=(20, 120, 40, 255))
        doc_com = word_generator.preencher_template(
            tmpl_path,
            ctx_com,
            imagens={"logo_loja": png_logo, "assinatura_cliente": png_cli, "assinatura_entregador": png_ent},
        )
        out_com = io.BytesIO()
        doc_com.save(out_com)
        with zipfile.ZipFile(io.BytesIO(out_com.getvalue())) as z:
            media = [n for n in z.namelist() if n.startswith("word/media/")]
            self.assertEqual(len(media), 3)
            xml_doc = z.read("word/document.xml").decode("utf-8")
            xml_hdr = z.read("word/header1.xml").decode("utf-8")
            self.assertIn("<w:drawing>", xml_doc)
            self.assertIn("<w:drawing>", xml_hdr)
            self.assertIn("Entregador Alfa", xml_doc)
            self.assertIn("ED-TEST-001", xml_doc)
            self.assertIn("CARLOS SILVA", xml_doc)

    def test_store_logo_upload_get_delete_and_permissions(self):
        adm = self._login("adm_ed")
        adm_op = self._login("adm_op_ed")
        ent_alfa = self._login("ent_alfa")
        ent_beta = self._login("ent_beta")
        vend = self._login("vend_alfa")

        png_bytes = _gerar_png_assinatura_bytes(vazio=False)

        # Perfis sem permissão na LOJA ALFA não podem subir nem remover logo
        for c in (adm_op, ent_beta, vend):
            r_up = c.post(
                "/configuracoes/lojas/api/LOJA%20ALFA/logo",
                data={"logo": (io.BytesIO(png_bytes), "logo.png")},
                content_type="multipart/form-data",
            )
            self.assertEqual(r_up.status_code, 403)
            r_del = c.delete("/configuracoes/lojas/api/LOJA%20ALFA/logo")
            self.assertEqual(r_del.status_code, 403)

        # Entregador da própria loja PODE subir, visualizar e remover a logo da sua loja
        r_ent_up = ent_alfa.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/logo",
            data={"logo": (io.BytesIO(png_bytes), "logo_ent.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_ent_up.status_code, 200, r_ent_up.get_data(as_text=True))
        with ent_alfa.get("/configuracoes/lojas/api/LOJA%20ALFA/logo") as r_ent_get:
            self.assertEqual(r_ent_get.status_code, 200)
        r_ent_del = ent_alfa.delete("/configuracoes/lojas/api/LOJA%20ALFA/logo")
        self.assertEqual(r_ent_del.status_code, 200)
        self.assertEqual(ent_alfa.get("/configuracoes/lojas/api/LOJA%20ALFA/logo").status_code, 404)

        # Arquivo inválido rejeitado
        r_bad = adm.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/logo",
            data={"logo": (io.BytesIO(b"nao-eh-imagem"), "logo.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_bad.status_code, 400)

        # Admin sobe logo válida
        r_ok = adm.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/logo",
            data={"logo": (io.BytesIO(png_bytes), "logo.png")},
            content_type="multipart/form-data",
        )
        self.assertEqual(r_ok.status_code, 200)

        # Salvar params da loja preserva logo_arquivo e tem_logo
        r_save = adm.post("/configuracoes/lojas/api/params", json={
            "loja": "LOJA ALFA",
            "cnpj": "11.111.111/0001-11",
            "dominio": "alfa.com.br",
            "app_name": "My Alfa App",
            "tem_app": True,
            "cidade_doc": "Niterói",
            "regra_revisao": "Revisão a cada 10.000 km ou 12 meses.",
        })
        self.assertEqual(r_save.status_code, 200)

        r_params = adm.get("/configuracoes/lojas/api/params").get_json()
        self.assertTrue(r_params["LOJA ALFA"]["tem_logo"])
        self.assertEqual(r_params["LOJA ALFA"]["modelos_qtd"], 1)
        self.assertEqual(r_params["LOJA ALFA"]["cidade_doc"], "Niterói")

        # Resumo imediato de modelos e logo por loja (com escopo por perfil)
        r_res_adm = adm.get("/configuracoes/lojas/api/resumo")
        self.assertEqual(r_res_adm.status_code, 200)
        res_adm = r_res_adm.get_json()
        self.assertEqual(res_adm["LOJA ALFA"]["modelos_qtd"], 1)
        self.assertTrue(res_adm["LOJA ALFA"]["tem_logo"])
        self.assertEqual(res_adm["LOJA BETA"]["modelos_qtd"], 1)

        r_res_op = adm_op.get("/configuracoes/lojas/api/resumo")
        self.assertEqual(r_res_op.status_code, 200)
        self.assertIn("LOJA ALFA", r_res_op.get_json())

        r_res_ent = ent_alfa.get("/configuracoes/lojas/api/resumo")
        self.assertEqual(r_res_ent.status_code, 200)
        self.assertEqual(list(r_res_ent.get_json().keys()), ["LOJA ALFA"])

        self.assertEqual(vend.get("/configuracoes/lojas/api/resumo").status_code, 403)

        # Leitura da logo respeita escopo
        with ent_alfa.get("/configuracoes/lojas/api/LOJA%20ALFA/logo") as r_logo_ok:
            self.assertEqual(r_logo_ok.status_code, 200)
        self.assertEqual(ent_beta.get("/configuracoes/lojas/api/LOJA%20ALFA/logo").status_code, 403)

        # Remoção pelo admin
        r_rem = adm.delete("/configuracoes/lojas/api/LOJA%20ALFA/logo")
        self.assertEqual(r_rem.status_code, 200)
        self.assertEqual(ent_alfa.get("/configuracoes/lojas/api/LOJA%20ALFA/logo").status_code, 404)

    def test_doc_padrao_global_and_store_override_and_tem_app(self):
        adm = self._login("adm_ed")
        adm_op = self._login("adm_op_ed")

        # Admin Operacional não edita template global nem override de loja
        self.assertEqual(adm_op.post("/configuracoes/doc-padrao/api/global", json={}).status_code, 403)
        self.assertEqual(adm_op.post("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA", json={}).status_code, 403)

        # Lê schema global
        g_res = adm.get("/configuracoes/doc-padrao/api/global")
        self.assertEqual(g_res.status_code, 200)
        schema = g_res.get_json()["schema"]
        schema["titulo_documento"] = "TERMO GLOBAL ATUALIZADO"
        self.assertEqual(adm.post("/configuracoes/doc-padrao/api/global", json=schema).status_code, 200)

        # LOJA BETA (tem_app=False) herda título global e oculta item requer_app
        beta_cfg = adm.get("/configuracoes/doc-padrao/api/loja/LOJA%20BETA").get_json()
        self.assertFalse(beta_cfg["usa_override"])
        self.assertFalse(beta_cfg["tem_app_efetivo"])
        self.assertEqual(beta_cfg["titulo_documento"], "TERMO GLOBAL ATUALIZADO")
        ids_beta = {
            it["id"] for grp in beta_cfg["checklist_grupos"] for it in grp["itens"]
        }
        self.assertNotIn("app_conectado", ids_beta)

        # LOJA ALFA (tem_app=True) exibe item app_conectado com app_name substituído
        alfa_cfg = adm.get("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA").get_json()
        self.assertTrue(alfa_cfg["tem_app_efetivo"])
        itens_alfa = [it for grp in alfa_cfg["checklist_grupos"] for it in grp["itens"]]
        app_it = next((i for i in itens_alfa if i["id"] == "app_conectado"), None)
        self.assertIsNotNone(app_it)
        self.assertIn("My Alfa App", app_it["label"])

        # Override específico para LOJA ALFA isola alterações do global
        schema_alfa = dict(alfa_cfg["raw_efetivo"])
        schema_alfa["titulo_documento"] = "TERMO EXCLUSIVO ALFA"
        r_ov = adm.post("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA", json=schema_alfa)
        self.assertEqual(r_ov.status_code, 200)
        self.assertTrue(r_ov.get_json()["config"]["usa_override"])

        # Salvar params da loja mantém doc_padrao_override
        adm.post("/configuracoes/lojas/api/params", json={
            "loja": "LOJA ALFA", "cnpj": "11.111.111/0001-11", "app_name": "My Alfa App", "tem_app": True
        })
        alfa_cfg2 = adm.get("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA").get_json()
        self.assertTrue(alfa_cfg2["usa_override"])
        self.assertEqual(alfa_cfg2["titulo_documento"], "TERMO EXCLUSIVO ALFA")

        # Reset da loja volta a herdar o global
        r_rst_loja = adm.delete("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA")
        self.assertEqual(r_rst_loja.status_code, 200)
        self.assertFalse(r_rst_loja.get_json()["config"]["usa_override"])
        self.assertEqual(r_rst_loja.get_json()["config"]["titulo_documento"], "TERMO GLOBAL ATUALIZADO")

        # Reset global
        self.assertEqual(adm.post("/configuracoes/doc-padrao/api/global/reset").status_code, 200)

    def test_entrega_digital_tablet_skip_mandatory_sig_posterior_and_anti_idor(self):
        adm = self._login("adm_ed")
        ent_alfa = self._login("ent_alfa")
        ent_beta = self._login("ent_beta")
        vend_beta = self._login("vend_beta")

        # Sobe logo para LOJA ALFA para validar inclusão no documento padrão
        adm.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/logo",
            data={"logo": (io.BytesIO(_gerar_png_assinatura_bytes(False)), "logo.png")},
            content_type="multipart/form-data",
        )

        # Anti-IDOR: vendedor de outra entrega e entregador de outra loja recebem 403
        self.assertEqual(vend_beta.get(f"/entrega-digital/{self.entrega_alfa_id}").status_code, 403)
        self.assertEqual(ent_beta.get(f"/entrega-digital/api/{self.entrega_alfa_id}").status_code, 403)

        # Rejeita finalizar sem aceite ou com assinatura vazia
        r_sem_aceite = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/finalizar", json={
            "aceite_cliente": False,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_sem_aceite.status_code, 400)

        r_sig_vazia = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/finalizar", json={
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=True),
        })
        self.assertEqual(r_sig_vazia.status_code, 400)

        # Salvar e gerenciar assinatura do entregador
        r_ms_save = ent_alfa.post("/entrega-digital/api/minha-assinatura", json={
            "assinatura": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_ms_save.status_code, 200)
        self.assertTrue(ent_alfa.get("/entrega-digital/api/minha-assinatura").get_json()["tem_assinatura"])

        # Preview de páginas PNG via LibreOffice + pypdfium2
        r_prev = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/preview", json={
            "km_entrega": "15",
            "emplacamento_opcao": "emplacado",
            "app_status": "ativado",
            "pular_checklist": True,
            "pular_pesquisa": True,
        })
        self.assertEqual(r_prev.status_code, 200, r_prev.get_data(as_text=True))
        prev_data = r_prev.get_json()
        self.assertGreaterEqual(prev_data["total_paginas"], 1)
        self.assertTrue(prev_data["paginas"][0].startswith("data:image/png;base64,"))

        # Finaliza pulando checklist e pesquisa, mas COM assinatura obrigatória do cliente
        r_fin = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/finalizar", json={
            "km_entrega": "15",
            "emplacamento_opcao": "emplacado",
            "app_status": "ativado",
            "autoriza_imagem": True,
            "pular_checklist": True,
            "pular_pesquisa": True,
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
            "usar_assinatura_salva": True,
        })
        self.assertEqual(r_fin.status_code, 200, r_fin.get_data(as_text=True))
        fin_data = r_fin.get_json()
        self.assertTrue(fin_data["ok"])
        self.assertEqual(fin_data["estado"]["status"], "assinado_parcial")
        self.assertEqual(fin_data["estado"]["checklist_status"], "pulado")
        self.assertEqual(fin_data["estado"]["pesquisa_status"], "pulada")

        termo_doc_id = fin_data["doc_id"]

        # Download do Termo Assinado original
        r_dl1 = ent_alfa.get(f"/entrega-digital/download/{termo_doc_id}")
        self.assertEqual(r_dl1.status_code, 200)
        self.assertEqual(r_dl1.mimetype, "application/pdf")
        termo_bytes_antes = r_dl1.data
        self.assertTrue(termo_bytes_antes.startswith(b"%PDF-"))
        self.assertEqual(hashlib.sha256(termo_bytes_antes).hexdigest(), fin_data["sha256"])

        # Anti-IDOR no download
        self.assertEqual(ent_beta.get(f"/entrega-digital/download/{termo_doc_id}").status_code, 403)
        self.assertEqual(vend_beta.get(f"/entrega-digital/download/{termo_doc_id}").status_code, 403)

        # Resumo em /entregas/api/ reflete estado assinado + pendências
        lista_alfa = ent_alfa.get("/entregas/api/?status=agendado").get_json()
        row_alfa = next(r for r in lista_alfa if r["id"] == self.entrega_alfa_id)
        self.assertTrue(row_alfa["entrega_digital"]["tem_assinado"])
        self.assertTrue(row_alfa["entrega_digital"]["checklist_pendente"])
        self.assertTrue(row_alfa["entrega_digital"]["pesquisa_pendente"])

        # Preenchimento posterior de Checklist e Pesquisa
        r_comp = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/complemento", json={
            "km_entrega": "15",
            "rodas_tipo": "liga_leve",
            "ressalvas": "Sem avarias constatadas.",
            "checklist": {
                "nota_fiscal": "SIM",
                "manuais_garantia": "SIM",
                "chaves": "SIM",
                "estepe_ferramentas": "SIM",
            },
            "pesquisa": {
                "notas": {"satisfacao_concessionaria": 10, "satisfacao_entregador": 10},
                "perguntas": {"teste_drive": "SIM", "explicacao_manuais": "SIM"},
                "comentario": "Atendimento excelente.",
            },
            "usar_assinatura_salva": True,
        })
        self.assertEqual(r_comp.status_code, 200, r_comp.get_data(as_text=True))
        comp_data = r_comp.get_json()
        self.assertEqual(comp_data["estado"]["status"], "completo")
        self.assertEqual(comp_data["estado"]["checklist_status"], "preenchido_posterior")
        self.assertEqual(comp_data["estado"]["pesquisa_status"], "preenchida_posterior")

        # Termo Assinado original permanece 100% intacto byte-a-byte
        termo_bytes_depois = ent_alfa.get(f"/entrega-digital/download/{termo_doc_id}").data
        self.assertEqual(termo_bytes_antes, termo_bytes_depois)

        # Dossiê Completo contém páginas do Termo + Complemento
        dossie_bytes = ent_alfa.get(f"/entrega-digital/download/{comp_data['dossie_doc_id']}").data
        self.assertGreater(
            len(PdfReader(io.BytesIO(dossie_bytes)).pages),
            len(PdfReader(io.BytesIO(termo_bytes_antes)).pages),
        )

        # Configura SMTP da loja antes do teste de envio por e-mail
        adm.post("/configuracoes/lojas/api/params", json={
            "loja": "LOJA ALFA",
            "cnpj": "11.111.111/0001-11",
            "app_name": "My Alfa App",
            "tem_app": True,
            "smtp_host": "smtp.alfa.com.br",
            "smtp_port": "587",
            "smtp_user": "entregas@alfa.com.br",
            "smtp_pass": "segredo",
            "smtp_from": "entregas@alfa.com.br",
            "smtp_nome": "Loja Alfa",
        })

        # Envio por e-mail com anexo PDF (mock SMTP)
        mock_smtp_cls = MagicMock()
        mock_srv = mock_smtp_cls.return_value.__enter__.return_value
        with patch("services.email_sender.smtplib.SMTP", mock_smtp_cls):
            r_mail = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/enviar-email", json={
                "email": "carlos.silva@example.com",
            })
        self.assertEqual(r_mail.status_code, 200, r_mail.get_data(as_text=True))
        self.assertTrue(mock_srv.sendmail.called)
        raw_mime = mock_srv.sendmail.call_args[0][2]
        self.assertIn("application/pdf", raw_mime)
        self.assertIn("attachment", raw_mime)

        # Remove assinatura salva do perfil
        self.assertEqual(ent_alfa.delete("/entrega-digital/api/minha-assinatura").status_code, 200)
        self.assertFalse(ent_alfa.get("/entrega-digital/api/minha-assinatura").get_json()["tem_assinatura"])

    def test_configuracoes_jinja_flags_and_revisao_3_niveis(self):
        adm = self._login("adm_ed")
        adm_op = self._login("adm_op_ed")
        ent_alfa = self._login("ent_alfa")

        # 1) Escopo Jinja2 em /configuracoes/ para admin e admin-operacional
        html_adm = adm.get("/configuracoes/").get_data(as_text=True)
        self.assertIn("const podeConfigurarLojas = true;", html_adm)
        self.assertIn("const podeConsultarParams = true;", html_adm)
        self.assertIn("const podeSistemaBackups = true;", html_adm)
        self.assertIn("const podeGerenciarDocPadrao = true;", html_adm)
        self.assertIn("iniciarEdicaoDocPadrao()", html_adm)
        self.assertIn("cancelarEdicaoDocPadrao()", html_adm)
        self.assertIn("Editar Template Geral", html_adm)
        self.assertIn("Cancelar Edição", html_adm)

        html_op = adm_op.get("/configuracoes/").get_data(as_text=True)
        self.assertIn("const podeConfigurarLojas = false;", html_op)
        self.assertIn("const podeConsultarParams = true;", html_op)
        self.assertIn("const podeGerenciarDocPadrao = false;", html_op)
        self.assertNotIn("Editar Template Geral", html_op)
        self.assertNotIn("Cancelar Edição", html_op)

        # 2) Presets e Herança em 3 níveis: global -> loja -> modelo
        from core.checklist_padrao import resolver_config_loja_documento
        r_pre = adm.get("/configuracoes/doc-padrao/api/presets")
        self.assertEqual(r_pre.status_code, 200)
        self.assertGreaterEqual(len(r_pre.get_json()["presets"]), 5)

        # Define regra da loja LOJA ALFA (16k) e exceção para COMPASS (10k)
        adm.post("/configuracoes/lojas/api/params", json={
            "loja": "LOJA ALFA",
            "cnpj": "11.111.111/0001-11",
            "app_name": "My Alfa App",
            "tem_app": True,
            "regra_revisao": "Regra padrão da loja: 16.000 km ou 12 meses.",
        })
        r_mod = adm.post("/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo", json={
            "veiculo": "COMPASS",
            "regra": "Regra específica COMPASS: 10.000 km ou 12 meses.",
        })
        self.assertEqual(r_mod.status_code, 200)

        # Admin-operacional recebe 403 ao tentar alterar regra de modelo
        self.assertEqual(
            adm_op.post("/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo", json={"veiculo": "COMPASS", "regra": "x"}).status_code,
            403,
        )

        # Verifica resolução por modelo vs loja vs global
        res_compass = resolver_config_loja_documento("LOJA ALFA", "Compass Longitude")
        self.assertEqual(res_compass["regra_revisao_origem"], "modelo")
        self.assertIn("10.000 km", res_compass["regra_revisao_efetiva"])

        res_outro = resolver_config_loja_documento("LOJA ALFA", "RENEGADE")
        self.assertEqual(res_outro["regra_revisao_origem"], "loja")
        self.assertIn("16.000 km", res_outro["regra_revisao_efetiva"])

        res_beta = resolver_config_loja_documento("LOJA BETA", "BRONCO")
        self.assertEqual(res_beta["regra_revisao_origem"], "global")

        # Tag {{ regra_revisao }} no word_generator.py
        dados_alfa = database.buscar_registro_completo(self.entrega_alfa_id)
        ctx = word_generator.preparar_dados_word(dados_alfa)
        self.assertIn("10.000 km", ctx["regra_revisao"])

        # API do tablet devolve regra do modelo resolvida
        est_resp = ent_alfa.get(f"/entrega-digital/api/{self.entrega_alfa_id}").get_json()
        self.assertEqual(est_resp["config_loja"]["regra_revisao_origem"], "modelo")
        self.assertIn("10.000 km", est_resp["config_loja"]["regra_revisao_efetiva"])

        # Entregador ajusta regra no tablet ao finalizar -> persiste no estado e snapshot
        r_fin_rev = ent_alfa.post(f"/entrega-digital/api/{self.entrega_alfa_id}/finalizar", json={
            "km_entrega": "22",
            "emplacamento_opcao": "emplacado",
            "regra_revisao_texto": "Regra ajustada no tablet: 20.000 km ou 12 meses (Diesel).",
            "pular_checklist": True,
            "pular_pesquisa": True,
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin_rev.status_code, 200, r_fin_rev.get_data(as_text=True))
        self.assertEqual(
            r_fin_rev.get_json()["estado"]["regra_revisao_texto"],
            "Regra ajustada no tablet: 20.000 km ou 12 meses (Diesel).",
        )

        # Limpar regra do modelo volta a herdar a regra da loja
        r_clr = adm.post("/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo", json={
            "veiculo": "COMPASS",
            "regra": "",
        })
        self.assertEqual(r_clr.status_code, 200)
        res_compass_pos = resolver_config_loja_documento("LOJA ALFA", "COMPASS")
        self.assertEqual(res_compass_pos["regra_revisao_origem"], "loja")
        self.assertIn("16.000 km", res_compass_pos["regra_revisao_efetiva"])

    def test_limpar_sessoes_expiradas(self):
        import time
        from core.app_factory import _limpar_sessoes_expiradas

        with tempfile.TemporaryDirectory() as tmp_sess:
            antigo = os.path.join(tmp_sess, "sessao_antiga")
            recente = os.path.join(tmp_sess, "sessao_recente")
            oculto = os.path.join(tmp_sess, ".manter")
            for p in (antigo, recente, oculto):
                with open(p, "wb") as f:
                    f.write(b"x")

            agora = time.time()
            os.utime(antigo, (agora - 40000, agora - 40000))
            os.utime(oculto, (agora - 40000, agora - 40000))
            os.utime(recente, (agora - 60, agora - 60))

            removidos = _limpar_sessoes_expiradas(tmp_sess, 28800)
            self.assertEqual(removidos, 1)
            self.assertFalse(os.path.exists(antigo))
            self.assertTrue(os.path.exists(recente))
            self.assertTrue(os.path.exists(oculto))

    def test_fase2_schema_migrations_e_fachadas_modulares(self):
        from blueprints import chat_bp, configuracoes_bp as cfg_bp_mod
        from blueprints.configuracoes import doc_padrao_routes, lojas_routes, sistema_routes
        from services import chat_engine, integracoes
        from services.auth import rbac, solicitacoes_repo, users_repo, vinculos_repo
        from services.repositories import (
            chat_repo,
            config_repo,
            entrega_digital_repo,
            entregas_repo,
            lojas_fs_repo,
            migrations,
            vendedores_repo,
        )

        # Idempotência de setup_inicial() e presença das 4 migrations baseline
        database.setup_inicial()
        migs = database.listar_migrations_aplicadas()
        versoes = [m["version"] for m in migs]
        self.assertEqual(versoes, [
            "001_core_entregas_e_indices",
            "002_chat_e_solicitacoes",
            "003_entrega_digital_e_assinaturas",
            "004_exclusoes_loja_config",
            "005_indices_compostos_e_jobs",
            "006_contatos_escopo_loja",
        ])

        # Fachadas preservam referências públicas esperadas
        self.assertIs(database.listar_migrations_aplicadas, migrations.listar_migrations_aplicadas)
        self.assertIs(database.get_config, config_repo.get_config)
        self.assertIs(database.salvar_entrega, entregas_repo.salvar_entrega)
        self.assertIs(database.get_lojas_disponiveis, lojas_fs_repo.get_lojas_disponiveis)
        self.assertIs(database.carregar_chat_sessoes, chat_repo.carregar_chat_sessoes)
        self.assertIs(database.obter_entrega_digital, entrega_digital_repo.obter_entrega_digital)
        self.assertIs(database.mesclar_vendedor, vendedores_repo.mesclar_vendedor)
        self.assertIs(auth.Sessao, rbac.Sessao)
        self.assertIs(auth.criar_usuario, users_repo.criar_usuario)
        self.assertIs(auth.listar_gerentes, vinculos_repo.listar_gerentes)
        self.assertIs(auth.criar_solicitacao_cadastro, solicitacoes_repo.criar_solicitacao_cadastro)
        self.assertIs(chat_bp._inicializar, chat_engine._inicializar)
        self.assertIsNotNone(cfg_bp_mod.configuracoes_bp)
        self.assertTrue(hasattr(sistema_routes, "pagina"))
        self.assertTrue(hasattr(lojas_routes, "lojas_resumo"))
        self.assertTrue(hasattr(doc_padrao_routes, "doc_padrao_get_global"))
        self.assertIsNotNone(integracoes)

    def test_fase3_offline_first_anti_cdn_e_templates_modulares(self):
        adm = self._login("adm_ed")
        anon = self.app.test_client()

        rotas_auth = [
            "/entregas/",
            "/entregas/entregues",
            "/entregas/revisoes",
            "/entregas/pendencias",
            "/entregas/relatorio-impressao",
            "/chat/",
            "/contatos/",
            "/solicitacoes/",
            "/usuarios/",
            "/usuarios/solicitacoes",
            "/dashboard/",
            "/configuracoes/",
            "/docs/relatorio",
        ]
        rotas_publicas = [
            "/auth/login",
            "/auth/cadastrar",
        ]
        cdns_proibidas = (
            "cdn.tailwindcss.com",
            "cdn.jsdelivr.net",
            "fonts.googleapis.com",
            "fonts.gstatic.com",
            "cdnjs.cloudflare.com",
            "unpkg.com",
        )

        html_entregas = ""
        for rota in rotas_auth:
            with adm.get(rota) as resp:
                self.assertEqual(resp.status_code, 200, f"Rota {rota} retornou {resp.status_code}")
                body = resp.get_data(as_text=True)
            for cdn in cdns_proibidas:
                self.assertNotIn(cdn, body, f"CDN proibida {cdn} encontrada em {rota}")
            if rota == "/entregas/":
                html_entregas = body

        for rota in rotas_publicas:
            with anon.get(rota) as resp:
                self.assertEqual(resp.status_code, 200, f"Rota {rota} retornou {resp.status_code}")
                body = resp.get_data(as_text=True)
            for cdn in cdns_proibidas:
                self.assertNotIn(cdn, body, f"CDN proibida {cdn} encontrada em {rota}")

        # Verifica assets locais (100% offline-first)
        assets_locais = [
            "/static/vendor/alpine.min.js",
            "/static/vendor/tailwindcss-play.js",
            "/static/js/core/api.js",
            "/static/js/core/trocar_senha.js",
            "/static/js/pages/configuracoes.js",
            "/static/js/pages/dashboard.js",
        ]
        for asset in assets_locais:
            with adm.get(asset) as resp:
                self.assertEqual(resp.status_code, 200, f"Asset local {asset} retornou {resp.status_code}")
                _ = resp.get_data()

        # Marcadores de acessibilidade WCAG em base.html e autodocs.css
        self.assertIn('aria-live="polite"', html_entregas)
        self.assertIn("keydown.escape.window", html_entregas)
        with adm.get("/static/css/autodocs.css") as resp_css:
            self.assertEqual(resp_css.status_code, 200)
            css_text = resp_css.get_data(as_text=True)
        self.assertIn(":focus-visible", css_text)
        self.assertIn("prefers-reduced-motion", css_text)

    def test_entregador_edita_doc_padrao_propria_loja_isolado(self):
        ent_alfa = self._login("ent_alfa")
        adm_op = self._login("adm_op_ed")
        vend_alfa = self._login("vend_alfa")

        # UI de /configuracoes/ libera edição do documento da loja para entrega-tecnica, sem Template Geral
        with ent_alfa.get("/configuracoes/") as r_cfg:
            self.assertEqual(r_cfg.status_code, 200)
            html_ent = r_cfg.get_data(as_text=True)
        self.assertIn("const podeGerenciarDocPadrao = false;", html_ent)
        self.assertIn("const podeEditarDocPadraoLoja = true;", html_ent)
        self.assertIn("📄 Documento Padrão", html_ent)
        self.assertNotIn("Editar Template Geral", html_ent)

        # Leitura da própria loja permitida; escrita global e em outra loja bloqueadas (403)
        cfg_alfa = ent_alfa.get("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA")
        self.assertEqual(cfg_alfa.status_code, 200)
        schema_loja = dict(cfg_alfa.get_json()["raw_efetivo"])
        schema_loja["titulo_documento"] = "TERMO EDITADO PELO ENTREGADOR ALFA"

        self.assertEqual(ent_alfa.post("/configuracoes/doc-padrao/api/global", json=schema_loja).status_code, 403)
        self.assertEqual(ent_alfa.post("/configuracoes/doc-padrao/api/global/reset").status_code, 403)
        self.assertEqual(ent_alfa.post("/configuracoes/doc-padrao/api/loja/LOJA%20BETA", json=schema_loja).status_code, 403)
        self.assertEqual(ent_alfa.delete("/configuracoes/doc-padrao/api/loja/LOJA%20BETA").status_code, 403)

        # Admin operacional e vendedor permanecem sem permissão de alterar documento da loja (403)
        self.assertEqual(adm_op.post("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA", json=schema_loja).status_code, 403)
        self.assertEqual(vend_alfa.post("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA", json=schema_loja).status_code, 403)
        self.assertEqual(adm_op.delete("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA").status_code, 403)

        # Entregador salva personalização na própria loja e resumo reflete tem_doc_override=True
        r_save = ent_alfa.post("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA", json=schema_loja)
        self.assertEqual(r_save.status_code, 200, r_save.get_data(as_text=True))
        self.assertTrue(r_save.get_json()["config"]["usa_override"])
        self.assertEqual(r_save.get_json()["config"]["titulo_documento"], "TERMO EDITADO PELO ENTREGADOR ALFA")

        resumo_ent = ent_alfa.get("/configuracoes/lojas/api/resumo").get_json()
        self.assertTrue(resumo_ent["LOJA ALFA"]["tem_doc_override"])

        # LOJA BETA permanece herdando o template global
        adm = self._login("adm_ed")
        beta_cfg = adm.get("/configuracoes/doc-padrao/api/loja/LOJA%20BETA").get_json()
        self.assertFalse(beta_cfg["usa_override"])

        # Entregador restaura a própria loja ao Padrão Global
        r_rst = ent_alfa.delete("/configuracoes/doc-padrao/api/loja/LOJA%20ALFA")
        self.assertEqual(r_rst.status_code, 200, r_rst.get_data(as_text=True))
        self.assertFalse(r_rst.get_json()["config"]["usa_override"])

        # Entregador também pode editar a regra de revisão por modelo (própria loja apenas)
        ent_beta = self._login("ent_beta")
        self.assertIn("aplicarPresetModelo", html_ent)
        self.assertIn("🖼️ Enviar Logo", html_ent)

        r_rev_ok = ent_alfa.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo",
            json={"veiculo": "COMPASS", "regra": "Revisão COMPASS em 12.000 km."},
        )
        self.assertEqual(r_rev_ok.status_code, 200, r_rev_ok.get_data(as_text=True))
        self.assertEqual(
            ent_alfa.get("/configuracoes/lojas/api/resumo").get_json()["LOJA ALFA"]["regras_revisao_modelos"].get("COMPASS"),
            "Revisão COMPASS em 12.000 km.",
        )
        cfg_comp = resolver_config_loja_documento("LOJA ALFA", veiculo="COMPASS")
        self.assertEqual(
            cfg_comp["regra_revisao_efetiva"],
            "Revisão COMPASS em 12.000 km.",
        )
        self.assertEqual(cfg_comp["regra_revisao_origem"], "modelo")

        # Outra loja, admin operacional e vendedor continuam bloqueados (403)
        for c in (ent_beta, adm_op, vend_alfa):
            r_forb = c.post(
                "/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo",
                json={"veiculo": "COMPASS", "regra": "Tentativa não autorizada"},
            )
            self.assertEqual(r_forb.status_code, 403)

        # Entregador limpa regra do modelo e volta a herdar a da loja
        r_rev_clr = ent_alfa.post(
            "/configuracoes/lojas/api/LOJA%20ALFA/revisao-modelo",
            json={"veiculo": "COMPASS", "regra": ""},
        )
        self.assertEqual(r_rev_clr.status_code, 200)
        self.assertEqual(r_rev_clr.get_json()["regras_revisao_modelos"], {})

    def test_vendedor_agendar_e_editar_configuravel_por_loja(self):
        adm = self._login("adm_ed")
        adm_op = self._login("adm_op_ed")
        ent_alfa = self._login("ent_alfa")
        vend_alfa = self._login("vend_alfa")
        vend_beta = self._login("vend_beta")

        # Entrega existente de LOJA ALFA criada pelo admin para validar PUT quando bloqueado
        ok_pre, msg_pre = database.salvar_entrega({
            "hora": "09:00",
            "data_entrega": "08/12/2026",
            "veiculo": "COMPASS",
            "cor": "BRANCA",
            "chassi": "9BWZZZ377VTAGD001",
            "tipo_proposta": "VD",
            "proposta": "7001",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE PRE AGENDAMENTO",
            "cpfcnpj": "123.456.789-01",
            "telefone": "(21) 98888-1000",
            "email": "pre@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_pre, msg_pre)
        eid_pre = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTAGD001")[0][0]

        xml_nfe = """<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">
<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe versao="4.00" Id="NFe1">
<ide><nNF>123</nNF></ide>
<emit><CNPJ>11111111000111</CNPJ><xNome>LOJA ALFA LTDA</xNome></emit>
<dest><CPF>12345678901</CPF><xNome>CLIENTE XML AGENDAMENTO</xNome>
<enderDest><xLgr>RUA A</xLgr><nro>10</nro><xMun>NITEROI</xMun><UF>RJ</UF><CEP>24000000</CEP></enderDest></dest>
<det nItem="1"><prod><xProd>COMPASS</xProd><veicProd><chassi>9BWZZZ377VTXML001</chassi><xCor>PRETA</xCor></veicProd></prod></det>
</infNFe></NFe></nfeProc>"""

        # 1. Padrão desabilitado: UI mostra botão bloqueado e endpoints diretos retornam 403
        with vend_alfa.get("/entregas/") as r_off:
            self.assertEqual(r_off.status_code, 200)
            html_off = r_off.get_data(as_text=True)
        self.assertIn("🔒 ＋ Nova Entrega", html_off)
        self.assertIn("avisoAgendamentoBloqueado()", html_off)
        self.assertIn("vendedorPodeAgendar: false", html_off)

        self.assertEqual(vend_alfa.post("/entregas/api/", json={
            "hora": "10:00", "data_entrega": "09/12/2026", "veiculo": "COMPASS",
            "chassi": "9BWZZZ377VTAGD999", "nome": "BLOQUEADO", "loja": "LOJA ALFA",
        }).status_code, 403)
        self.assertEqual(vend_alfa.post("/entregas/api/extrair-pdf", json={"xml_texto": xml_nfe, "loja": "LOJA ALFA"}).status_code, 403)
        self.assertEqual(vend_alfa.put(f"/entregas/api/{eid_pre}", json={
            "hora": "10:00", "data_entrega": "08/12/2026", "veiculo": "COMPASS",
            "cor": "PRATA", "chassi": "9BWZZZ377VTAGD001", "nome": "CLIENTE PRE AGENDAMENTO", "loja": "LOJA ALFA",
        }).status_code, 403)

        # 2. Somente Admin Principal pode ativar/desativar vendedor_pode_agendar
        self.assertEqual(ent_alfa.post("/configuracoes/lojas/api/params", json={"loja": "LOJA ALFA", "vendedor_pode_agendar": True}).status_code, 403)
        self.assertEqual(adm_op.post("/configuracoes/lojas/api/params", json={"loja": "LOJA ALFA", "vendedor_pode_agendar": True}).status_code, 403)

        # 3. Admin habilita apenas LOJA ALFA (LOJA BETA continua desabilitada)
        try:
            r_en = adm.post("/configuracoes/lojas/api/params", json={
                "loja": "LOJA ALFA",
                "vendedor_pode_agendar": True,
            })
            self.assertEqual(r_en.status_code, 200)
            self.assertTrue(database.loja_permite_agendamento_vendedor("LOJA ALFA"))
            self.assertFalse(database.loja_permite_agendamento_vendedor("LOJA BETA"))

            with vend_alfa.get("/entregas/") as r_on:
                self.assertEqual(r_on.status_code, 200)
                html_on = r_on.get_data(as_text=True)
            self.assertIn("abrirModal('novo')", html_on)
            self.assertIn("vendedorPodeAgendar: true", html_on)
            self.assertNotIn("🔒 ＋ Nova Entrega", html_on)

            # Catálogo de veículos escopado por loja
            r_veic_ok = vend_alfa.get("/entregas/api/veiculos?loja=LOJA%20ALFA")
            self.assertEqual(r_veic_ok.status_code, 200)
            self.assertIn("COMPASS", [v.upper() for v in r_veic_ok.get_json()])
            self.assertEqual(vend_alfa.get("/entregas/api/veiculos?loja=LOJA%20BETA").status_code, 403)

            # Extração NF-e permitida apenas para loja habilitada
            r_xml_ok = vend_alfa.post("/entregas/api/extrair-pdf", json={"xml_texto": xml_nfe, "loja": "LOJA ALFA"})
            self.assertEqual(r_xml_ok.status_code, 200, r_xml_ok.get_data(as_text=True))
            self.assertEqual(r_xml_ok.get_json()["campos"]["chassi"], "9BWZZZ377VTXML001")
            self.assertEqual(vend_alfa.post("/entregas/api/extrair-pdf", json={"xml_texto": xml_nfe, "loja": "LOJA BETA"}).status_code, 403)

            # Criação trava vendedor ao usuário autenticado e status_alvo='agendado'
            r_cr = vend_alfa.post("/entregas/api/", json={
                "hora": "11:00",
                "data_entrega": "10/12/2026",
                "veiculo": "COMPASS",
                "cor": "AZUL",
                "chassi": "9BWZZZ377VTAGD901",
                "tipo_proposta": "VD",
                "proposta": "7002",
                "vendedor": "OUTRO VENDEDOR",
                "status_alvo": "entregue",
                "nome": "CLIENTE DO VENDEDOR",
                "cpfcnpj": "321.654.987-00",
                "telefone": "(21) 97777-2222",
                "email": "clivend@example.com",
                "loja": "LOJA ALFA",
            })
            self.assertEqual(r_cr.status_code, 200, r_cr.get_data(as_text=True))
            eid_new = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTAGD901")[0][0]
            reg_new = database.buscar_registro_completo(eid_new)
            self.assertEqual(reg_new["vendedor"], "VENDEDOR ALFA")
            self.assertEqual(reg_new["status"], "agendado")
            self.assertEqual(reg_new["loja"], "LOJA ALFA")

            # Criação para loja sem habilitação retorna 403
            self.assertEqual(vend_alfa.post("/entregas/api/", json={
                "hora": "11:30", "data_entrega": "10/12/2026", "veiculo": "BRONCO",
                "chassi": "9BWZZZ377VTAGD902", "nome": "OUTRA LOJA", "loja": "LOJA BETA",
            }).status_code, 403)

            # Edição bloqueia troca para loja não autorizada (403) e preserva vendedor/status em edição válida
            self.assertEqual(vend_alfa.put(f"/entregas/api/{eid_new}", json={
                "hora": "11:00", "data_entrega": "10/12/2026", "veiculo": "COMPASS",
                "cor": "VERMELHA", "chassi": "9BWZZZ377VTAGD901", "nome": "CLIENTE DO VENDEDOR", "loja": "LOJA BETA",
            }).status_code, 403)

            r_ed = vend_alfa.put(f"/entregas/api/{eid_new}", json={
                "hora": "14:00",
                "data_entrega": "10/12/2026",
                "veiculo": "COMPASS",
                "cor": "VERMELHA",
                "chassi": "9BWZZZ377VTAGD901",
                "vendedor": "HACKER",
                "status_alvo": "entregue",
                "nome": "CLIENTE DO VENDEDOR",
                "observacoes": "HORARIO CONFIRMADO",
                "loja": "LOJA ALFA",
            })
            self.assertEqual(r_ed.status_code, 200, r_ed.get_data(as_text=True))
            reg_ed = database.buscar_registro_completo(eid_new)
            self.assertEqual(reg_ed["vendedor"], "VENDEDOR ALFA")
            self.assertEqual(reg_ed["status"], "agendado")
            self.assertEqual(reg_ed["cor"], "VERMELHA")
            self.assertEqual(reg_ed["observacoes"], "HORARIO CONFIRMADO")

            # Anti-IDOR: não edita entrega de outro vendedor
            self.assertEqual(vend_alfa.put(f"/entregas/api/{self.entrega_beta_id}", json={
                "hora": "10:00", "data_entrega": "06/12/2026", "veiculo": "BRONCO",
                "chassi": "3FMCR9C6XPRA11111", "nome": "MARIA SOUZA",
            }).status_code, 403)

            # LOJA BETA continua bloqueada para vend_beta
            with vend_beta.get("/entregas/") as r_beta:
                self.assertEqual(r_beta.status_code, 200)
                self.assertIn("🔒 ＋ Nova Entrega", r_beta.get_data(as_text=True))
            self.assertEqual(vend_beta.post("/entregas/api/", json={
                "hora": "15:00", "data_entrega": "10/12/2026", "veiculo": "BRONCO",
                "chassi": "9BWZZZ377VTAGD903", "nome": "BETA BLOQ", "loja": "LOJA BETA",
            }).status_code, 403)

            # Vendedor continua impedido de marcar entregue; após entregue pelo entregador, edição é bloqueada
            self.assertEqual(vend_alfa.post(f"/entregas/api/{eid_new}/entregar").status_code, 403)
            self.assertEqual(ent_alfa.post(f"/entregas/api/{eid_new}/entregar").status_code, 200)
            self.assertEqual(vend_alfa.put(f"/entregas/api/{eid_new}", json={
                "hora": "15:00", "data_entrega": "10/12/2026", "veiculo": "COMPASS",
                "cor": "PRETA", "chassi": "9BWZZZ377VTAGD901", "nome": "CLIENTE DO VENDEDOR", "loja": "LOJA ALFA",
            }).status_code, 403)
        finally:
            adm.post("/configuracoes/lojas/api/params", json={
                "loja": "LOJA ALFA",
                "vendedor_pode_agendar": False,
            })

    def test_vendedor_entrega_digital_pdf_sem_marcar_entregue(self):
        vend_alfa = self._login("vend_alfa")
        vend_beta = self._login("vend_beta")

        ok_s, msg_s = database.salvar_entrega({
            "hora": "16:30",
            "data_entrega": "06/12/2026",
            "veiculo": "COMPASS",
            "cor": "PRETA",
            "chassi": "9BWZZZ377VTVEND01",
            "tipo_proposta": "VD",
            "proposta": "9099",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE VENDEDOR DIGITAL",
            "cpfcnpj": "111.333.555-77",
            "telefone": "(21) 97777-8888",
            "email": "vend_dig@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_s, msg_s)
        eid_vend = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTVEND01")[0][0]

        # UI de /entregas/ exibe Entrega Digital ao vendedor, mas oculta botão Entregar
        with vend_alfa.get("/entregas/") as r_lista:
            self.assertEqual(r_lista.status_code, 200)
            html_vend = r_lista.get_data(as_text=True)
        self.assertIn("abrirEntregaDigital(", html_vend)
        self.assertNotIn('@click="entregar(r.id)"', html_vend)

        # Vendedor acessa sua entrega digital, com pode_entregar=False
        self.assertEqual(vend_alfa.get(f"/entrega-digital/{eid_vend}").status_code, 200)
        r_est = vend_alfa.get(f"/entrega-digital/api/{eid_vend}")
        self.assertEqual(r_est.status_code, 200, r_est.get_data(as_text=True))
        self.assertFalse(r_est.get_json()["pode_entregar"])

        # Vendedor finaliza assinatura eletrônica e gera PDF registrado no servidor
        r_fin = vend_alfa.post(f"/entrega-digital/api/{eid_vend}/finalizar", json={
            "km_entrega": "10",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": True,
            "pular_pesquisa": True,
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin.status_code, 200, r_fin.get_data(as_text=True))
        fin = r_fin.get_json()
        self.assertTrue(fin["ok"])
        doc_id = fin["doc_id"]
        self.assertTrue(fin["download_url"].endswith(f"/entrega-digital/download/{doc_id}"))

        # Download do PDF registrado no servidor e integridade SHA-256
        with vend_alfa.get(fin["download_url"]) as r_pdf:
            self.assertEqual(r_pdf.status_code, 200)
            self.assertEqual(r_pdf.mimetype, "application/pdf")
            pdf_bytes = r_pdf.data
        self.assertTrue(pdf_bytes.startswith(b"%PDF-"))
        self.assertEqual(hashlib.sha256(pdf_bytes).hexdigest(), fin["sha256"])

        # Veículo continua 'agendado' e vendedor NÃO pode marcar como entregue (403)
        self.assertEqual(database.buscar_registro_completo(eid_vend)["status"], "agendado")
        self.assertEqual(vend_alfa.post(f"/entregas/api/{eid_vend}/entregar").status_code, 403)

        # Anti-IDOR: vend_alfa não acessa entrega de outro vendedor; vend_beta não baixa o PDF do vend_alfa
        self.assertEqual(vend_alfa.get(f"/entrega-digital/{self.entrega_beta_id}").status_code, 403)
        self.assertEqual(vend_alfa.get(f"/entrega-digital/api/{self.entrega_beta_id}").status_code, 403)
        self.assertEqual(vend_beta.get(fin["download_url"]).status_code, 403)

    def test_autoriza_imagem_padrao_marcado_e_preserva_desmarcado(self):
        ent_alfa = self._login("ent_alfa")
        ok_s, msg_s = database.salvar_entrega({
            "data_entrega": "2026-12-04",
            "hora_entrega": "15:00",
            "veiculo": "TRACKER",
            "cor": "BRANCA",
            "chassi": "9BWZZZ377VTIMG001",
            "tipo_proposta": "VD",
            "proposta": "9199",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE IMAGEM PADRAO",
            "cpfcnpj": "111.222.333-44",
            "telefone": "(21) 96666-7777",
            "email": "img_padrao@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_s, msg_s)
        eid = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTIMG001")[0][0]

        with ent_alfa.get(f"/entrega-digital/{eid}") as r_page:
            self.assertEqual(r_page.status_code, 200)
            html = r_page.get_data(as_text=True)
        self.assertIn('id="ed-autoriza-imagem-2" checked', html)
        self.assertIn('id="ed-autoriza-imagem-3" checked', html)

        # Rascunho omitindo autoriza_imagem deve iniciar marcado (True)
        r1 = ent_alfa.post(f"/entrega-digital/api/{eid}/rascunho", json={"km_entrega": "10"})
        self.assertEqual(r1.status_code, 200, r1.get_data(as_text=True))
        self.assertTrue(r1.get_json()["estado"]["autoriza_imagem"])

        # Desmarcar explicitamente grava False
        r2 = ent_alfa.post(f"/entrega-digital/api/{eid}/rascunho", json={"autoriza_imagem": False})
        self.assertEqual(r2.status_code, 200, r2.get_data(as_text=True))
        self.assertFalse(r2.get_json()["estado"]["autoriza_imagem"])

        # Novo rascunho omitindo autoriza_imagem preserva a escolha desmarcada (False)
        r3 = ent_alfa.post(f"/entrega-digital/api/{eid}/rascunho", json={"km_entrega": "20"})
        self.assertEqual(r3.status_code, 200, r3.get_data(as_text=True))
        self.assertFalse(r3.get_json()["estado"]["autoriza_imagem"])

    def test_gerar_checklist_sem_assinatura_etapa1_etapa3_e_imutabilidade(self):
        from services.documento_padrao import construir_docx_termo_entrega

        ent_alfa = self._login("ent_alfa")
        vend_alfa = self._login("vend_alfa")
        vend_beta = self._login("vend_beta")

        ok_s, msg_s = database.salvar_entrega({
            "data_entrega": "2026-12-04",
            "hora_entrega": "16:00",
            "veiculo": "COMPASS",
            "cor": "AZUL",
            "chassi": "9BWZZZ377VTCHK001",
            "tipo_proposta": "VD",
            "proposta": "9299",
            "vendedor": "Outro Vendedor",
            "nome": "CLIENTE CHECKLIST SEM ASS",
            "cpfcnpj": "222.333.444-55",
            "telefone": "(21) 95555-6666",
            "email": "chk_sem_ass@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_s, msg_s)
        eid = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTCHK001")[0][0]
        dados_entrega = database.buscar_registro_completo(eid)
        cfg_alfa = resolver_config_loja_documento("LOJA ALFA", "COMPASS")

        # 1. DOCX da Etapa 1: pesquisa em branco, uso de imagem em branco, sem desenho de assinatura
        docx_bytes = construir_docx_termo_entrega(
            dados_entrega,
            cfg_alfa,
            {
                "km_entrega": "12",
                "emplacamento_opcao": "emplacado",
                "app_status": "ativado",
                "checklist_status": "pendente",
                "checklist": {},
                "autoriza_imagem": True,
                "pesquisa": {},
            },
            assinatura_cliente_png=_gerar_png_assinatura_bytes(vazio=False),
            assinatura_entregador_png=None,
            auditoria={"protocolo": "CHK-TESTE", "assinado_em": "04/12/2026 16:00:00", "entregador": "Entregador Alfa", "operador": "ent_alfa", "ip": "127.0.0.1"},
            incluir_checklist=True,
            incluir_pesquisa=True,
            forcar_checklist_em_branco=True,
            pesquisa_em_branco=True,
            autoriza_imagem_em_branco=True,
            sem_assinatura_cliente=True,
        )
        with zipfile.ZipFile(io.BytesIO(docx_bytes), "r") as zf:
            xml_doc = zf.read("word/document.xml").decode("utf-8")
        self.assertIn("☐ AUTORIZO   ☐ NÃO AUTORIZO", xml_doc)
        self.assertIn("☐ SIM    ☐ NÃO", xml_doc)
        self.assertIn("_____ / 10", xml_doc)
        self.assertIn("sem assinatura eletrônica do cliente", xml_doc)
        self.assertNotIn("Documento assinado presencialmente", xml_doc)
        self.assertNotIn("ASSINATURAS E EVIDÊNCIA ELETRÔNICA", xml_doc)
        xml_assinaturas = xml_doc.split("ASSINATURAS", 1)[1]
        self.assertNotIn("<w:drawing>", xml_assinaturas)

        # Salva assinatura no perfil do entregador para confirmar que Etapa 1 a ignora
        r_sig = ent_alfa.post("/entrega-digital/api/minha-assinatura", json={"assinatura": _gerar_png_data_url(vazio=False)})
        self.assertEqual(r_sig.status_code, 200)

        # 2. Endpoint Etapa 1 totalmente em branco
        r_e1 = ent_alfa.post(f"/entrega-digital/api/{eid}/gerar-sem-assinatura", json={
            "origem": "etapa1",
            "km_entrega": "12",
            "emplacamento_opcao": "emplacado",
            "checklist": {},
            "usar_assinatura_salva": True,
        })
        self.assertEqual(r_e1.status_code, 200, r_e1.get_data(as_text=True))
        d1 = r_e1.get_json()
        self.assertTrue(d1["ok"])
        self.assertEqual(d1["tipo"], "checklist_sem_assinatura")
        self.assertTrue(d1["protocolo"].startswith("CHK-"))
        self.assertEqual(d1["versao"], 1)
        self.assertEqual(d1["estado"]["status"], "checklist_gerado")
        dl1 = ent_alfa.get(d1["download_url"])
        self.assertEqual(dl1.status_code, 200)
        self.assertTrue(dl1.data.startswith(b"%PDF-"))
        self.assertEqual(hashlib.sha256(dl1.data).hexdigest(), d1["sha256"])

        lista_1 = ent_alfa.get("/entregas/api/?status=agendado").get_json()
        row_1 = next(r for r in lista_1 if r["id"] == eid)
        self.assertFalse(row_1["entrega_digital"]["tem_assinado"])
        self.assertTrue(row_1["entrega_digital"]["tem_checklist_pdf"])

        # 3. Endpoint Etapa 1 com marcações parciais
        r_e1b = ent_alfa.post(f"/entrega-digital/api/{eid}/gerar-sem-assinatura", json={
            "origem": "etapa1",
            "checklist": {"nota_fiscal": "SIM"},
        })
        self.assertEqual(r_e1b.status_code, 200, r_e1b.get_data(as_text=True))
        d1b = r_e1b.get_json()
        self.assertEqual(d1b["versao"], 2)
        self.assertEqual(d1b["estado"]["checklist"].get("nota_fiscal"), "SIM")

        # 4. Endpoint Etapa 3 (pesquisa preenchida, autoriza_imagem=False, assinatura entregador salva, sem aceite/assinatura cliente)
        r_e3 = ent_alfa.post(f"/entrega-digital/api/{eid}/gerar-sem-assinatura", json={
            "origem": "etapa3",
            "checklist": {"nota_fiscal": "SIM", "chaves": "SIM"},
            "autoriza_imagem": False,
            "pesquisa": {
                "notas": {"satisfacao_concessionaria": 9},
                "perguntas": {"teste_drive": "SIM"},
                "comentario": "Tudo certo",
            },
            "usar_assinatura_salva": True,
        })
        self.assertEqual(r_e3.status_code, 200, r_e3.get_data(as_text=True))
        d3 = r_e3.get_json()
        self.assertEqual(d3["versao"], 3)
        self.assertFalse(d3["estado"]["autoriza_imagem"])
        self.assertEqual(d3["estado"]["pesquisa_status"], "preenchida_entrega")
        dl3 = ent_alfa.get(d3["download_url"])
        self.assertEqual(dl3.status_code, 200)
        self.assertTrue(dl3.data.startswith(b"%PDF-"))

        # 5. Imutabilidade: após finalizar termo assinado, gerar sem assinatura não o sobrescreve nem altera tem_assinado
        r_fin = ent_alfa.post(f"/entrega-digital/api/{eid}/finalizar", json={
            "km_entrega": "12",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": False,
            "checklist": {"nota_fiscal": "SIM"},
            "pular_pesquisa": True,
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin.status_code, 200, r_fin.get_data(as_text=True))
        fin = r_fin.get_json()
        termo_id = fin["doc_id"]
        termo_bytes_antes = ent_alfa.get(f"/entrega-digital/download/{termo_id}").data
        versao_assinado_antes = fin["estado"]["versao_atual"]
        status_antes = fin["estado"]["status"]

        r_after = ent_alfa.post(f"/entrega-digital/api/{eid}/gerar-sem-assinatura", json={"origem": "etapa1"})
        self.assertEqual(r_after.status_code, 200, r_after.get_data(as_text=True))
        est_api = ent_alfa.get(f"/entrega-digital/api/{eid}").get_json()
        termo_doc = next(d for d in est_api["documentos"] if d["id"] == termo_id)
        self.assertEqual(termo_doc["status"], "ativo")
        self.assertEqual(est_api["estado"]["status"], status_antes)
        self.assertEqual(est_api["estado"]["versao_atual"], versao_assinado_antes)
        self.assertEqual(ent_alfa.get(f"/entrega-digital/download/{termo_id}").data, termo_bytes_antes)

        lista_2 = ent_alfa.get("/entregas/api/?status=agendado").get_json()
        row_2 = next(r for r in lista_2 if r["id"] == eid)
        self.assertTrue(row_2["entrega_digital"]["tem_assinado"])
        self.assertTrue(row_2["entrega_digital"]["tem_checklist_pdf"])

        # 6. RBAC e Anti-IDOR para vendedor
        ok_v, msg_v = database.salvar_entrega({
            "data_entrega": "2026-12-04",
            "hora_entrega": "16:30",
            "veiculo": "COMPASS",
            "cor": "CINZA",
            "chassi": "9BWZZZ377VTCHK002",
            "tipo_proposta": "VD",
            "proposta": "9300",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE VEND CHECKLIST",
            "cpfcnpj": "333.444.555-66",
            "telefone": "(21) 94444-5555",
            "email": "vend_chk@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_v, msg_v)
        eid_v = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTCHK002")[0][0]

        rv = vend_alfa.post(f"/entrega-digital/api/{eid_v}/gerar-sem-assinatura", json={"origem": "etapa1"})
        self.assertEqual(rv.status_code, 200, rv.get_data(as_text=True))
        dv = rv.get_json()
        self.assertEqual(database.buscar_registro_completo(eid_v)["status"], "agendado")
        self.assertEqual(vend_alfa.post(f"/entregas/api/{eid_v}/entregar").status_code, 403)
        self.assertEqual(vend_beta.post(f"/entrega-digital/api/{eid_v}/gerar-sem-assinatura", json={"origem": "etapa1"}).status_code, 403)
        self.assertEqual(vend_beta.get(dv["download_url"]).status_code, 403)

    def test_pesquisa_em_branco_ao_pular_ou_sem_respostas(self):
        ent_alfa = self._clients["ent_alfa"]
        ent_beta = self._clients["ent_beta"]

        # 1. Entrega na LOJA ALFA (exibir_pesquisa_entrega=True) -> Pular Pesquisa deve gerar bloco em branco no Preview, Termo Assinado e Sem Assinatura (Etapa 3)
        ok_a, msg_a = database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "10:00",
            "veiculo": "COMPASS",
            "cor": "PRETO",
            "chassi": "9BWZZZ377VTPESQ01",
            "tipo_proposta": "VD",
            "proposta": "9501",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE PESQUISA PULADA",
            "cpfcnpj": "111.222.333-01",
            "telefone": "(21) 95555-0001",
            "email": "pesq1@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_a, msg_a)
        eid_a = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTPESQ01")[0][0]

        import services.assinatura_service as asvc
        with patch.object(asvc, "construir_docx_termo_entrega", wraps=asvc.construir_docx_termo_entrega) as spy_docx:
            r_prev = ent_alfa.post(f"/entrega-digital/api/{eid_a}/preview", json={
                "km_entrega": "10",
                "emplacamento_opcao": "emplacado",
                "pular_checklist": False,
                "checklist": {"nota_fiscal": "SIM"},
                "pular_pesquisa": True,
                "pesquisa": {},
            })
            self.assertEqual(r_prev.status_code, 200, r_prev.get_data(as_text=True))
            _, kwargs_prev = spy_docx.call_args
            self.assertTrue(kwargs_prev["incluir_pesquisa"])
            self.assertTrue(kwargs_prev["pesquisa_em_branco"])

        r_fin = ent_alfa.post(f"/entrega-digital/api/{eid_a}/finalizar", json={
            "km_entrega": "10",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": False,
            "checklist": {"nota_fiscal": "SIM"},
            "pular_pesquisa": True,
            "pesquisa": {},
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin.status_code, 200, r_fin.get_data(as_text=True))
        fin = r_fin.get_json()
        self.assertEqual(fin["estado"]["status"], "assinado_parcial")
        self.assertEqual(fin["estado"]["pesquisa_status"], "pulada")

        dl_fin = ent_alfa.get(f"/entrega-digital/download/{fin['doc_id']}")
        self.assertEqual(dl_fin.status_code, 200)
        txt_fin = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(dl_fin.data)).pages)
        self.assertIn("PESQUISA DE SATISFAÇÃO DO CLIENTE", txt_fin)
        self.assertIn("_____ / 10", txt_fin)
        self.assertIn("Comentários do Cliente", txt_fin)

        # Etapa 3 sem assinatura também mantém pesquisa em branco quando pulada
        r_e3 = ent_alfa.post(f"/entrega-digital/api/{eid_a}/gerar-sem-assinatura", json={
            "origem": "etapa3",
            "pular_pesquisa": True,
            "pesquisa": {},
        })
        self.assertEqual(r_e3.status_code, 200, r_e3.get_data(as_text=True))
        dl_e3 = ent_alfa.get(r_e3.get_json()["download_url"])
        txt_e3 = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(dl_e3.data)).pages)
        self.assertIn("_____ / 10", txt_e3)

        # 2. Entrega na LOJA ALFA avançando sem preencher (pular_pesquisa=False, pesquisa={}) -> também sai em branco
        ok_a2, _ = database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "11:00",
            "veiculo": "COMPASS",
            "cor": "BRANCO",
            "chassi": "9BWZZZ377VTPESQ02",
            "tipo_proposta": "VD",
            "proposta": "9502",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE PESQUISA VAZIA",
            "cpfcnpj": "111.222.333-02",
            "telefone": "(21) 95555-0002",
            "email": "pesq2@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_a2)
        eid_a2 = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTPESQ02")[0][0]
        r_fin2 = ent_alfa.post(f"/entrega-digital/api/{eid_a2}/finalizar", json={
            "km_entrega": "5",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": True,
            "pular_pesquisa": False,
            "pesquisa": {},
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin2.status_code, 200, r_fin2.get_data(as_text=True))
        dl_fin2 = ent_alfa.get(f"/entrega-digital/download/{r_fin2.get_json()['doc_id']}")
        txt_fin2 = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(dl_fin2.data)).pages)
        self.assertIn("_____ / 10", txt_fin2)

        # 3. Quando preenchida, exibe notas/respostas preenchidas e NÃO placeholders em branco
        ok_a3, _ = database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "12:00",
            "veiculo": "COMPASS",
            "cor": "PRATA",
            "chassi": "9BWZZZ377VTPESQ03",
            "tipo_proposta": "VD",
            "proposta": "9503",
            "vendedor": "Vendedor Alfa",
            "nome": "CLIENTE PESQUISA PREENCHIDA",
            "cpfcnpj": "111.222.333-03",
            "telefone": "(21) 95555-0003",
            "email": "pesq3@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        self.assertTrue(ok_a3)
        eid_a3 = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTPESQ03")[0][0]
        r_fin3 = ent_alfa.post(f"/entrega-digital/api/{eid_a3}/finalizar", json={
            "km_entrega": "5",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": True,
            "pular_pesquisa": False,
            "pesquisa": {
                "notas": {"satisfacao_concessionaria": 10},
                "perguntas": {"teste_drive": "SIM"},
                "comentario": "Atendimento excelente!",
            },
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin3.status_code, 200, r_fin3.get_data(as_text=True))
        dl_fin3 = ent_alfa.get(f"/entrega-digital/download/{r_fin3.get_json()['doc_id']}")
        txt_fin3 = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(dl_fin3.data)).pages)
        self.assertIn("10 / 10", txt_fin3)
        self.assertIn("Atendimento excelente!", txt_fin3)
        self.assertNotIn("_____ / 10", txt_fin3)

        # 4. LOJA BETA tem exibir_pesquisa_entrega=False -> não exibe pesquisa mesmo pulada
        ok_b, _ = database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "13:00",
            "veiculo": "BRONCO",
            "cor": "AZUL",
            "chassi": "9BWZZZ377VTPESQ04",
            "tipo_proposta": "VD",
            "proposta": "9504",
            "vendedor": "Vendedor Beta",
            "nome": "CLIENTE BETA SEM PESQUISA",
            "cpfcnpj": "111.222.333-04",
            "telefone": "(21) 95555-0004",
            "email": "pesq4@example.com",
            "loja": "LOJA BETA",
        }, "novo")
        self.assertTrue(ok_b)
        eid_b = database.buscar_entregas(status="agendado", termo_busca="9BWZZZ377VTPESQ04")[0][0]
        r_fin_b = ent_beta.post(f"/entrega-digital/api/{eid_b}/finalizar", json={
            "km_entrega": "8",
            "emplacamento_opcao": "emplacado",
            "pular_checklist": True,
            "pular_pesquisa": True,
            "aceite_cliente": True,
            "assinatura_cliente": _gerar_png_data_url(vazio=False),
        })
        self.assertEqual(r_fin_b.status_code, 200, r_fin_b.get_data(as_text=True))
        fin_b = r_fin_b.get_json()
        self.assertEqual(fin_b["estado"]["pesquisa_status"], "nao_aplicavel")
        dl_b = ent_beta.get(f"/entrega-digital/download/{fin_b['doc_id']}")
        txt_b = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(dl_b.data)).pages)
        self.assertNotIn("PESQUISA DE SATISFAÇÃO DO CLIENTE", txt_b)
        self.assertNotIn("_____ / 10", txt_b)


if __name__ == "__main__":
    unittest.main()
