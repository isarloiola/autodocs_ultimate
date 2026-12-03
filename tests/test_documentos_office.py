"""
tests/test_documentos_office.py — Testes de geração .docx/.odt/.ods/.xlsx, LibreOffice headless e extratores NF-e XML/PDF.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

from lxml import etree
from pypdf import PdfReader

from blueprints import configuracoes_bp as cfg_bp, docs_bp, entregas_bp as ent_bp
import core.paths as paths
from core.security import gerar_api_token
from services import auth, database, word_generator
from services.nfe_xml_extractor import extract_data_from_nfe_xml
from services.pdf_extractor import extract_data_from_pdf
from tests.base_case import AutoDocsBaseTestCase


class DocumentosOfficeTestCase(AutoDocsBaseTestCase):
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

    def test_pdf_extractor_excludes_store_cnpj(self):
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

    def test_libreoffice_calc_ods_and_xlsx_templates(self):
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

    def test_nfe_xml_and_multibrand_pdf_extraction(self):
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


if __name__ == "__main__":
    unittest.main()
