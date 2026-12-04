"""
services/documento_padrao.py — Gerador do Documento Padrão A4 (Checklist, Termos, Pesquisa e Assinaturas).
"""
from __future__ import annotations

from datetime import datetime
import io
import os

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image


_FONT_BASE = "DejaVu Sans"
_COR_TITULO = RGBColor(0x1E, 0x29, 0x3B)
_COR_SUB = RGBColor(0x47, 0x55, 0x69)
_COR_ACCENT = RGBColor(0x8A, 0x6D, 0x1B)
_COR_TEXTO = RGBColor(0x0F, 0x17, 0x2A)


def _set_cell_shading(cell, hex_color: str) -> None:
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{hex_color}"/>')
    cell._tc.get_or_add_tcPr().append(shd)


def _set_cell_margins(cell, top: int = 45, bottom: int = 45, left: int = 85, right: int = 85) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_table_borders(table, color: str = "CBD5E1", sz: str = "4") -> None:
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:right w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f"</w:tblBorders>"
    )
    tblPr.append(borders)


def _set_row_cant_split(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))


def _set_repeat_header(row) -> None:
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:tblHeader"))


def _add_run(p, text: str, size: float = 8.5, bold: bool = False, italic: bool = False, color: RGBColor = _COR_TEXTO):
    r = p.add_run(text)
    r.font.name = _FONT_BASE
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.italic = italic
    r.font.color.rgb = color
    return r


def _novo_doc_a4() -> Document:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width = Cm(21.0)
    sec.page_height = Cm(29.7)
    sec.top_margin = Cm(1.1)
    sec.bottom_margin = Cm(1.1)
    sec.left_margin = Cm(1.2)
    sec.right_margin = Cm(1.2)

    normal = doc.styles["Normal"]
    normal.font.name = _FONT_BASE
    normal.font.size = Pt(8.5)
    normal.font.color.rgb = _COR_TEXTO
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(2)
    return doc


def _inserir_png_limitado(paragraph, png_bytes: bytes | None, max_w_cm: float, max_h_cm: float) -> bool:
    if not png_bytes:
        return False
    try:
        with Image.open(io.BytesIO(png_bytes)) as im:
            w_px, h_px = im.size
        if w_px <= 0 or h_px <= 0:
            return False
        ratio = min(max_w_cm / w_px, max_h_cm / h_px)
        w_cm = max(0.4, w_px * ratio)
        h_cm = max(0.3, h_px * ratio)
        r = paragraph.add_run()
        r.add_picture(io.BytesIO(png_bytes), width=Cm(w_cm), height=Cm(h_cm))
        return True
    except Exception:
        return False


def _carregar_logo_bytes(config_loja: dict) -> bytes | None:
    logo_path = config_loja.get("logo_path")
    if logo_path and os.path.isfile(logo_path):
        try:
            with open(logo_path, "rb") as f:
                return f.read()
        except OSError:
            return None
    return None


def _add_sec_titulo(doc: Document, titulo: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    _add_run(p, titulo, size=9.2, bold=True, color=_COR_TITULO)


def _add_cabecalho_corporativo(
    doc: Document,
    config_loja: dict,
    titulo: str,
    subtitulo: str,
    protocolo: str,
    data_hora: str,
) -> None:
    tbl = doc.add_table(rows=1, cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4")
    row = tbl.rows[0]
    _set_row_cant_split(row)

    c_logo, c_info = row.cells[0], row.cells[1]
    c_logo.width = Cm(5.0)
    c_info.width = Cm(13.6)
    c_logo.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    c_info.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    _set_cell_shading(c_logo, "F8FAFC")
    _set_cell_shading(c_info, "F8FAFC")
    _set_cell_margins(c_logo, 60, 60, 80, 80)
    _set_cell_margins(c_info, 60, 60, 100, 100)

    p_logo = c_logo.paragraphs[0]
    p_logo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_logo.paragraph_format.space_after = Pt(0)
    logo_bytes = _carregar_logo_bytes(config_loja)
    if not _inserir_png_limitado(p_logo, logo_bytes, 4.3, 1.65):
        _add_run(p_logo, config_loja.get("nome_exibicao_doc") or config_loja.get("loja") or "CONCESSIONÁRIA", size=10.5, bold=True, color=_COR_TITULO)

    p_tit = c_info.paragraphs[0]
    p_tit.paragraph_format.space_after = Pt(1)
    _add_run(p_tit, titulo, size=10.5, bold=True, color=_COR_TITULO)

    if subtitulo:
        p_sub = c_info.add_paragraph()
        p_sub.paragraph_format.space_after = Pt(2)
        _add_run(p_sub, subtitulo, size=7.8, color=_COR_SUB)

    p_loja = c_info.add_paragraph()
    p_loja.paragraph_format.space_after = Pt(1)
    nome_loja = config_loja.get("nome_exibicao_doc") or config_loja.get("loja") or ""
    cnpj = config_loja.get("cnpj") or ""
    cidade = config_loja.get("cidade_doc") or ""
    linha_loja = " • ".join(x for x in (nome_loja, f"CNPJ: {cnpj}" if cnpj else "", cidade) if x)
    _add_run(p_loja, linha_loja, size=7.8, bold=True, color=_COR_TEXTO)

    p_proto = c_info.add_paragraph()
    p_proto.paragraph_format.space_after = Pt(0)
    _add_run(p_proto, f"Protocolo: {protocolo}   |   Registro: {data_hora}", size=7.5, color=_COR_ACCENT, bold=True)


def _add_dados_entrega_grid(
    doc: Document,
    dados: dict,
    estado_digital: dict,
    entregador_nome: str,
) -> None:
    _add_sec_titulo(doc, "DADOS DO CLIENTE, VEÍCULO E ENTREGA")
    tbl = doc.add_table(rows=5, cols=4)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4")

    widths = (Cm(3.2), Cm(6.3), Cm(3.2), Cm(5.9))
    pares = [
        ("Cliente:", str(dados.get("nome") or "—"), "CPF / CNPJ:", str(dados.get("cpfcnpj") or "—")),
        ("Telefone:", str(dados.get("telefone") or "—"), "E-mail:", str(dados.get("email") or "—")),
        ("Veículo:", str(dados.get("veiculo") or "—"), "Cor:", str(dados.get("cor") or "—")),
        ("Chassi:", str(dados.get("chassi") or "—"), "Placa / VU:", str(dados.get("vu") or "—")),
        (
            "Vendedor:",
            str(dados.get("vendedor") or "—"),
            "Entregador / KM:",
            f"{entregador_nome or '—'} • KM: {estado_digital.get('km_entrega') or '0'}",
        ),
    ]
    for idx, (k1, v1, k2, v2) in enumerate(pares):
        row = tbl.rows[idx]
        _set_row_cant_split(row)
        vals = (k1, v1, k2, v2)
        for ci, txt in enumerate(vals):
            cell = row.cells[ci]
            cell.width = widths[ci]
            _set_cell_margins(cell, 35, 35, 70, 70)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            if ci in (0, 2):
                _set_cell_shading(cell, "F1F5F9")
                _add_run(p, txt, size=7.8, bold=True, color=_COR_TITULO)
            else:
                _add_run(p, txt, size=7.8, color=_COR_TEXTO)

    acess = str(dados.get("acessorios") or "").strip()
    obs_cad = str(dados.get("observacoes") or "").strip()
    if acess or obs_cad:
        row_extra = tbl.add_row()
        _set_row_cant_split(row_extra)
        row_extra.cells[0].width = widths[0]
        _set_cell_shading(row_extra.cells[0], "F1F5F9")
        _set_cell_margins(row_extra.cells[0], 35, 35, 70, 70)
        p0 = row_extra.cells[0].paragraphs[0]
        p0.paragraph_format.space_after = Pt(0)
        _add_run(p0, "Acessórios / Obs.:", size=7.8, bold=True, color=_COR_TITULO)

        merged = row_extra.cells[1].merge(row_extra.cells[3])
        merged.width = Cm(15.4)
        _set_cell_margins(merged, 35, 35, 70, 70)
        p1 = merged.paragraphs[0]
        p1.paragraph_format.space_after = Pt(0)
        partes = []
        if acess:
            partes.append(f"Acessórios: {acess}")
        if obs_cad:
            partes.append(f"Obs. Cadastro: {obs_cad}")
        _add_run(p1, "  |  ".join(partes), size=7.8, color=_COR_TEXTO)


def _add_bloco_checklist(doc: Document, config_loja: dict, estado_digital: dict) -> None:
    _add_sec_titulo(doc, "CHECKLIST DE VISTORIA E ENTREGA TÉCNICA")
    respostas = estado_digital.get("checklist") or {}
    rodas_tipo = str(estado_digital.get("rodas_tipo") or "").strip()
    app_status = str(estado_digital.get("app_status") or "").strip()

    tbl = doc.add_table(rows=1, cols=4)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4")
    col_w = (Cm(13.8), Cm(1.6), Cm(1.6), Cm(1.6))

    hdr = tbl.rows[0]
    _set_row_cant_split(hdr)
    _set_repeat_header(hdr)
    for ci, label in enumerate(("Item Verificado", "SIM", "NÃO", "N/A")):
        cell = hdr.cells[ci]
        cell.width = col_w[ci]
        _set_cell_shading(cell, "1E293B")
        _set_cell_margins(cell, 40, 40, 65, 65)
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER
        _add_run(p, label, size=7.8, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))

    for grp in config_loja.get("checklist_grupos", []):
        r_grp = tbl.add_row()
        _set_row_cant_split(r_grp)
        c_grp = r_grp.cells[0].merge(r_grp.cells[3])
        c_grp.width = Cm(18.6)
        _set_cell_shading(c_grp, "E2E8F0")
        _set_cell_margins(c_grp, 35, 35, 70, 70)
        pg = c_grp.paragraphs[0]
        pg.paragraph_format.space_after = Pt(0)
        _add_run(pg, str(grp.get("titulo") or ""), size=7.8, bold=True, color=_COR_TITULO)

        for it in grp.get("itens", []):
            it_id = it["id"]
            label = str(it.get("label") or "")
            if it_id == "rodas_parafusos" and rodas_tipo:
                rodas_fmt = "Liga-Leve" if rodas_tipo == "liga_leve" else ("Calotas" if rodas_tipo == "calotas" else rodas_tipo)
                label = f"{label} [{rodas_fmt}]"
            if it_id == "app_conectado" and app_status:
                mapa_app = {"ativado": "Ativado/Aceito", "dispensado": "Dispensado", "nao_aplica": "N/A"}
                label = f"{label} ({mapa_app.get(app_status, app_status)})"

            val = str(respostas.get(it_id) or "").upper()
            r_it = tbl.add_row()
            _set_row_cant_split(r_it)
            for ci in range(4):
                r_it.cells[ci].width = col_w[ci]
                _set_cell_margins(r_it.cells[ci], 28, 28, 60, 60)

            p_lbl = r_it.cells[0].paragraphs[0]
            p_lbl.paragraph_format.space_after = Pt(0)
            _add_run(p_lbl, label, size=7.6, color=_COR_TEXTO)

            for ci, opc in ((1, "SIM"), (2, "NAO"), (3, "NA")):
                p_opc = r_it.cells[ci].paragraphs[0]
                p_opc.paragraph_format.space_after = Pt(0)
                p_opc.alignment = WD_ALIGN_PARAGRAPH.CENTER
                marcado = (val == opc) or (opc == "NAO" and val == "NÃO") or (opc == "NA" and val == "N/A")
                simbolo = "☑" if marcado else "☐"
                _add_run(p_opc, simbolo, size=8.5, bold=marcado, color=_COR_TITULO if marcado else _COR_SUB)


def _add_bloco_pesquisa(
    doc: Document,
    config_loja: dict,
    estado_digital: dict,
    em_branco: bool = False,
) -> None:
    pesquisa = estado_digital.get("pesquisa") or {}
    notas_resp = pesquisa.get("notas") if isinstance(pesquisa.get("notas"), dict) else {}
    pergs_resp = pesquisa.get("perguntas") if isinstance(pesquisa.get("perguntas"), dict) else {}
    comentario = str(pesquisa.get("comentario") or "").strip()

    _add_sec_titulo(doc, "PESQUISA DE SATISFAÇÃO DO CLIENTE")
    tbl = doc.add_table(rows=1, cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4")
    hdr = tbl.rows[0]
    _set_row_cant_split(hdr)
    hdr.cells[0].width = Cm(13.8)
    hdr.cells[1].width = Cm(4.8)
    for ci, txt in enumerate(("Quesito Avaliado", "Resposta / Nota")):
        _set_cell_shading(hdr.cells[ci], "1E293B")
        _set_cell_margins(hdr.cells[ci], 35, 35, 65, 65)
        p = hdr.cells[ci].paragraphs[0]
        p.paragraph_format.space_after = Pt(0)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT if ci == 0 else WD_ALIGN_PARAGRAPH.CENTER
        _add_run(p, txt, size=7.8, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))

    for n in config_loja.get("pesquisa_notas", []):
        r = tbl.add_row()
        _set_row_cant_split(r)
        r.cells[0].width, r.cells[1].width = Cm(13.8), Cm(4.8)
        _set_cell_margins(r.cells[0], 30, 30, 65, 65)
        _set_cell_margins(r.cells[1], 30, 30, 65, 65)
        p0 = r.cells[0].paragraphs[0]
        p0.paragraph_format.space_after = Pt(0)
        _add_run(p0, n["label"], size=7.7)
        p1 = r.cells[1].paragraphs[0]
        p1.paragraph_format.space_after = Pt(0)
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if em_branco:
            txt_nota = f"_____ / {n.get('escala_max', 10)}"
            _add_run(p1, txt_nota, size=7.8, bold=False, color=_COR_SUB)
        else:
            val = notas_resp.get(n["id"])
            txt_nota = f"{val} / {n.get('escala_max', 10)}" if val not in (None, "") else "Não avaliado"
            _add_run(p1, txt_nota, size=7.8, bold=True, color=_COR_TITULO)

    for q in config_loja.get("pesquisa_perguntas", []):
        r = tbl.add_row()
        _set_row_cant_split(r)
        r.cells[0].width, r.cells[1].width = Cm(13.8), Cm(4.8)
        _set_cell_margins(r.cells[0], 30, 30, 65, 65)
        _set_cell_margins(r.cells[1], 30, 30, 65, 65)
        p0 = r.cells[0].paragraphs[0]
        p0.paragraph_format.space_after = Pt(0)
        _add_run(p0, q["label"], size=7.7)
        p1 = r.cells[1].paragraphs[0]
        p1.paragraph_format.space_after = Pt(0)
        p1.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if em_branco:
            _add_run(p1, "☐ SIM    ☐ NÃO", size=7.8, bold=False, color=_COR_SUB)
        else:
            val = str(pergs_resp.get(q["id"]) or "").upper()
            txt_resp = "SIM" if val == "SIM" else ("NÃO" if val in ("NAO", "NÃO") else "—")
            _add_run(p1, txt_resp, size=7.8, bold=True, color=_COR_TITULO)

    if em_branco:
        r = tbl.add_row()
        _set_row_cant_split(r)
        c = r.cells[0].merge(r.cells[1])
        c.width = Cm(18.6)
        _set_cell_margins(c, 35, 35, 65, 65)
        pc = c.paragraphs[0]
        pc.paragraph_format.space_after = Pt(0)
        _add_run(pc, "Comentários do Cliente: ", size=7.7, bold=True)
        _add_run(
            pc,
            "________________________________________________________________________",
            size=7.7,
            color=_COR_SUB,
        )
    elif comentario:
        r = tbl.add_row()
        _set_row_cant_split(r)
        c = r.cells[0].merge(r.cells[1])
        c.width = Cm(18.6)
        _set_cell_margins(c, 35, 35, 65, 65)
        pc = c.paragraphs[0]
        pc.paragraph_format.space_after = Pt(0)
        _add_run(pc, "Comentários do Cliente: ", size=7.7, bold=True)
        _add_run(pc, comentario, size=7.7)


def _add_caixa_aviso(doc: Document, texto: str, fill_hex: str = "F8FAFC") -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    _set_table_borders(tbl, color="CBD5E1", sz="4")
    r = tbl.rows[0]
    _set_row_cant_split(r)
    c = r.cells[0]
    c.width = Cm(18.6)
    _set_cell_shading(c, fill_hex)
    _set_cell_margins(c, 45, 45, 80, 80)
    p = c.paragraphs[0]
    p.paragraph_format.space_after = Pt(0)
    _add_run(p, texto, size=7.6, color=_COR_TEXTO)


def construir_docx_termo_entrega(
    dados_entrega: dict,
    config_loja: dict,
    estado_digital: dict,
    assinatura_cliente_png: bytes | None = None,
    assinatura_entregador_png: bytes | None = None,
    auditoria: dict | None = None,
    incluir_checklist: bool = True,
    incluir_pesquisa: bool = True,
    forcar_checklist_em_branco: bool = False,
    pesquisa_em_branco: bool = False,
    autoriza_imagem_em_branco: bool = False,
    sem_assinatura_cliente: bool = False,
) -> bytes:
    """Gera o Documento Padrão A4 completo (.docx em bytes) para assinatura/finalização."""
    aud = auditoria or {}
    protocolo = str(aud.get("protocolo") or "RASCUNHO")
    data_hora = str(aud.get("assinado_em") or datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
    entregador_nome = str(aud.get("entregador") or estado_digital.get("checklist_preenchido_por") or "")

    doc = _novo_doc_a4()
    _add_cabecalho_corporativo(
        doc,
        config_loja,
        config_loja.get("titulo_documento") or "TERMO DE ENTREGA TÉCNICA E VISTORIA DE SAÍDA",
        config_loja.get("subtitulo_documento") or "",
        protocolo,
        data_hora,
    )
    _add_dados_entrega_grid(doc, dados_entrega, estado_digital, entregador_nome)

    # ── Checklist (exibe completo se preenchido ou em branco quando forçado) ──
    chk_status = str(estado_digital.get("checklist_status") or "pendente")
    chk_dict = estado_digital.get("checklist") or {}
    if incluir_checklist and (
        forcar_checklist_em_branco
        or (chk_status in ("preenchido_entrega", "preenchido_posterior") and chk_dict)
    ):
        _add_bloco_checklist(doc, config_loja, estado_digital)
    elif chk_status == "pulado" or not incluir_checklist:
        _add_sec_titulo(doc, "CHECKLIST DE VISTORIA E ENTREGA TÉCNICA")
        _add_caixa_aviso(
            doc,
            "Checklist detalhado de itens dispensado/adiado no momento da assinatura presencial "
            "(disponível para registro complementar posterior pelo entregador, sem alteração deste termo).",
            fill_hex="FFFBEB",
        )

    ressalvas = str(estado_digital.get("ressalvas") or "").strip()
    if ressalvas:
        p_res = doc.add_paragraph()
        p_res.paragraph_format.space_before = Pt(3)
        p_res.paragraph_format.space_after = Pt(2)
        _add_run(p_res, "Ressalvas / Observações da Vistoria: ", size=7.8, bold=True, color=_COR_TITULO)
        _add_run(p_res, ressalvas, size=7.8, color=_COR_TEXTO)

    # ── Termo de Responsabilidade de Emplacamento ──
    clausulas = config_loja.get("clausulas") or {}
    emp_opcoes = clausulas.get("emplacamento_opcoes") or {}
    emp_sel = str(estado_digital.get("emplacamento_opcao") or "").strip()

    _add_sec_titulo(doc, "TERMO DE RESPONSABILIDADE — EMPLACAMENTO E RETIRADA")
    tbl_emp = doc.add_table(rows=1, cols=1)
    tbl_emp.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_emp.autofit = False
    _set_table_borders(tbl_emp, color="CBD5E1", sz="4")
    r_emp = tbl_emp.rows[0]
    _set_row_cant_split(r_emp)
    c_emp = r_emp.cells[0]
    c_emp.width = Cm(18.6)
    _set_cell_margins(c_emp, 50, 50, 85, 85)

    p_e0 = c_emp.paragraphs[0]
    p_e0.paragraph_format.space_after = Pt(3)
    _add_run(
        p_e0,
        f"Eu, {dados_entrega.get('nome') or '—'}, inscrito(a) no CPF/CNPJ nº {dados_entrega.get('cpfcnpj') or '—'}, "
        f"adquirente do veículo {dados_entrega.get('veiculo') or '—'}, chassi {dados_entrega.get('chassi') or '—'}, declaro que:",
        size=7.8,
        bold=True,
    )
    for key in ("emplacado", "conta_propria", "voltara"):
        txt_op = emp_opcoes.get(key, "")
        if not txt_op:
            continue
        p_op = c_emp.add_paragraph()
        p_op.paragraph_format.space_after = Pt(2)
        marcado = (emp_sel == key)
        _add_run(p_op, f"{'☑' if marcado else '☐'}  ", size=8.5, bold=marcado, color=_COR_TITULO if marcado else _COR_SUB)
        _add_run(p_op, txt_op, size=7.6, bold=marcado)

    aviso_ctb = clausulas.get("emplacamento_aviso_ctb", "")
    if aviso_ctb:
        p_ctb = c_emp.add_paragraph()
        p_ctb.paragraph_format.space_before = Pt(2)
        p_ctb.paragraph_format.space_after = Pt(0)
        _add_run(p_ctb, aviso_ctb, size=7.3, color=_COR_SUB)

    # ── Declaração de Recebimento, Garantia, App (condicional) e LGPD ──
    _add_sec_titulo(doc, "RECEBIMENTO, GARANTIA, CONECTIVIDADE E PRIVACIDADE (LGPD)")
    tbl_leg = doc.add_table(rows=1, cols=1)
    tbl_leg.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_leg.autofit = False
    _set_table_borders(tbl_leg, color="CBD5E1", sz="4")
    r_leg = tbl_leg.rows[0]
    _set_row_cant_split(r_leg)
    c_leg = r_leg.cells[0]
    c_leg.width = Cm(18.6)
    _set_cell_margins(c_leg, 50, 50, 85, 85)

    p_l0 = c_leg.paragraphs[0]
    p_l0.paragraph_format.space_after = Pt(3)
    _add_run(p_l0, clausulas.get("declaracao_recebimento", ""), size=7.6)

    p_rev = c_leg.add_paragraph()
    p_rev.paragraph_format.space_after = Pt(3)
    _add_run(p_rev, "Garantia e Revisões: ", size=7.6, bold=True, color=_COR_TITULO)
    regra_rev_final = (
        str(estado_digital.get("regra_revisao_texto") or "").strip()
        or config_loja.get("regra_revisao_efetiva", "")
    )
    _add_run(p_rev, regra_rev_final, size=7.6)

    if config_loja.get("tem_app_efetivo"):
        app_nome = config_loja.get("app_name") or "Aplicativo da Marca"
        app_st = str(estado_digital.get("app_status") or "").strip()
        p_app = c_leg.add_paragraph()
        p_app.paragraph_format.space_after = Pt(3)
        _add_run(p_app, f"Aplicativo Conectado ({app_nome}): ", size=7.6, bold=True, color=_COR_TITULO)
        _add_run(
            p_app,
            f"{'☑' if app_st == 'ativado' else '☐'} Aceito / Ativado   "
            f"{'☑' if app_st == 'dispensado' else '☐'} Dispensado pelo cliente   "
            f"{'☑' if app_st == 'nao_aplica' else '☐'} Não se aplica",
            size=7.6,
        )

    p_lgpd = c_leg.add_paragraph()
    p_lgpd.paragraph_format.space_after = Pt(3)
    _add_run(p_lgpd, "LGPD: ", size=7.6, bold=True, color=_COR_TITULO)
    _add_run(p_lgpd, clausulas.get("clausula_lgpd", ""), size=7.4, color=_COR_SUB)

    if autoriza_imagem_em_branco:
        txt_op_img = "☐ AUTORIZO   ☐ NÃO AUTORIZO  —  "
    else:
        autoriza_img = bool(estado_digital.get("autoriza_imagem", True))
        txt_op_img = f"{'☑' if autoriza_img else '☐'} AUTORIZO   {'☑' if not autoriza_img else '☐'} NÃO AUTORIZO  —  "
    p_img = c_leg.add_paragraph()
    p_img.paragraph_format.space_after = Pt(0)
    _add_run(
        p_img,
        txt_op_img,
        size=7.6,
        bold=True,
        color=_COR_TITULO,
    )
    _add_run(p_img, clausulas.get("texto_uso_imagem", ""), size=7.4, color=_COR_SUB)

    # ── Pesquisa de Satisfação (preenchida ou em branco para caneta) ──
    pesq_status = str(estado_digital.get("pesquisa_status") or "pendente")
    pesq_dict = estado_digital.get("pesquisa") or {}
    if incluir_pesquisa and config_loja.get("exibir_pesquisa_entrega", True):
        if pesquisa_em_branco:
            _add_bloco_pesquisa(doc, config_loja, estado_digital, em_branco=True)
        elif pesq_status in ("preenchida_entrega", "preenchida_posterior") and (
            pesq_dict.get("notas") or pesq_dict.get("perguntas") or pesq_dict.get("comentario")
        ):
            _add_bloco_pesquisa(doc, config_loja, estado_digital, em_branco=False)

    # ── Bloco de Assinaturas ──
    _add_sec_titulo(doc, "ASSINATURAS" if sem_assinatura_cliente else "ASSINATURAS E EVIDÊNCIA ELETRÔNICA")
    if sem_assinatura_cliente:
        assinatura_cliente_png = None
    tbl_sig = doc.add_table(rows=1, cols=2)
    tbl_sig.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_sig.autofit = False
    _set_table_borders(tbl_sig, color="CBD5E1", sz="4")
    r_sig = tbl_sig.rows[0]
    _set_row_cant_split(r_sig)

    for ci in (0, 1):
        r_sig.cells[ci].width = Cm(9.3)
        _set_cell_margins(r_sig.cells[ci], 60, 50, 90, 90)
        r_sig.cells[ci].vertical_alignment = WD_ALIGN_VERTICAL.BOTTOM

    # Assinatura do Cliente
    c_cli = r_sig.cells[0]
    p_c_img = c_cli.paragraphs[0]
    p_c_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_c_img.paragraph_format.space_after = Pt(2)
    if not _inserir_png_limitado(p_c_img, assinatura_cliente_png, 5.2, 1.7):
        _add_run(p_c_img, "\n\n", size=8.0)

    p_c_line = c_cli.add_paragraph()
    p_c_line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_c_line.paragraph_format.space_after = Pt(1)
    _add_run(p_c_line, "________________________________________", size=8.0, color=_COR_SUB)

    p_c_lbl = c_cli.add_paragraph()
    p_c_lbl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_c_lbl.paragraph_format.space_after = Pt(0)
    _add_run(p_c_lbl, f"Assinatura do Cliente\n{dados_entrega.get('nome') or ''} • CPF/CNPJ: {dados_entrega.get('cpfcnpj') or '—'}", size=7.4, bold=True)

    # Assinatura do Entregador
    c_ent = r_sig.cells[1]
    p_e_img = c_ent.paragraphs[0]
    p_e_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_e_img.paragraph_format.space_after = Pt(2)
    if not _inserir_png_limitado(p_e_img, assinatura_entregador_png, 4.8, 1.55):
        _add_run(p_e_img, "\n\n", size=8.0)

    p_e_line = c_ent.add_paragraph()
    p_e_line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_e_line.paragraph_format.space_after = Pt(1)
    _add_run(p_e_line, "________________________________________", size=8.0, color=_COR_SUB)

    p_e_lbl = c_ent.add_paragraph()
    p_e_lbl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_e_lbl.paragraph_format.space_after = Pt(0)
    _add_run(p_e_lbl, f"Responsável pela Entrega\n{entregador_nome or 'Concessionária'}", size=7.4, bold=True)

    # Rodapé de Auditoria
    cidade = config_loja.get("cidade_doc") or "Rio de Janeiro"
    tel_pv = config_loja.get("telefone_posvenda") or ""
    ip_txt = str(aud.get("ip") or "rede-local")
    operador = str(aud.get("operador") or entregador_nome or "Sistema")
    if sem_assinatura_cliente:
        audit_txt = (
            f"Local/Data: {cidade}, {data_hora}  |  Protocolo: {protocolo}  |  Operador: {operador}  |  IP: {ip_txt}\n"
            f"Documento emitido sem assinatura eletrônica do cliente no AutoDocs (pronto para conferência e assinatura física). "
            f"Hash criptográfico SHA-256 vinculado ao protocolo {protocolo} registrado no servidor."
        )
    else:
        audit_txt = (
            f"Local/Data: {cidade}, {data_hora}  |  Protocolo: {protocolo}  |  Operador: {operador}  |  IP: {ip_txt}\n"
            f"Documento assinado presencialmente em modo Entrega Digital no AutoDocs. "
            f"Hash criptográfico SHA-256 vinculado ao protocolo {protocolo} registrado em banco imutável."
        )
    if tel_pv:
        audit_txt += f"  |  Pós-Venda: {tel_pv}"
    p_sp = doc.add_paragraph()
    p_sp.paragraph_format.space_before = Pt(3)
    p_sp.paragraph_format.space_after = Pt(0)
    _add_caixa_aviso(doc, audit_txt, fill_hex="F1F5F9")

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def construir_docx_complemento_posterior(
    dados_entrega: dict,
    config_loja: dict,
    estado_digital: dict,
    termo_ref: dict | None = None,
    assinatura_entregador_png: bytes | None = None,
    auditoria: dict | None = None,
) -> bytes:
    """
    Gera o PDF de Complemento Posterior (Checklist e/ou Pesquisa preenchidos após a assinatura)
    sem alterar ou forjar a assinatura original do cliente.
    """
    aud = auditoria or {}
    protocolo = str(aud.get("protocolo") or "COMPLEMENTO")
    data_hora = str(aud.get("assinado_em") or datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
    responsavel = str(aud.get("entregador") or estado_digital.get("checklist_preenchido_por") or "Entregador")

    doc = _novo_doc_a4()
    _add_cabecalho_corporativo(
        doc,
        config_loja,
        "REGISTRO COMPLEMENTAR POSTERIOR À ENTREGA",
        config_loja.get("titulo_documento") or "Termo de Entrega Técnica",
        protocolo,
        data_hora,
    )

    if termo_ref:
        ref_txt = (
            f"ATESTE DE INTEGRIDADE: Este registro complementar foi preenchido posteriormente em {data_hora} "
            f"por {responsavel}. O Termo Assinado original pelo cliente permanece intacto e inalterado "
            f"(Protocolo {termo_ref.get('protocolo')}, assinado em {termo_ref.get('assinado_em')}, "
            f"SHA-256: {str(termo_ref.get('hash_sha256') or '')[:24]}...)."
        )
    else:
        ref_txt = f"Registro complementar preenchido em {data_hora} por {responsavel}."

    p_sp = doc.add_paragraph()
    p_sp.paragraph_format.space_before = Pt(3)
    p_sp.paragraph_format.space_after = Pt(2)
    _add_caixa_aviso(doc, ref_txt, fill_hex="EFF6FF")

    _add_dados_entrega_grid(doc, dados_entrega, estado_digital, responsavel)

    chk_status = str(estado_digital.get("checklist_status") or "")
    if chk_status in ("preenchido_entrega", "preenchido_posterior") and (estado_digital.get("checklist") or {}):
        _add_bloco_checklist(doc, config_loja, estado_digital)
        ressalvas = str(estado_digital.get("ressalvas") or "").strip()
        if ressalvas:
            p_res = doc.add_paragraph()
            p_res.paragraph_format.space_before = Pt(3)
            _add_run(p_res, "Ressalvas registradas: ", size=7.8, bold=True)
            _add_run(p_res, ressalvas, size=7.8)

    pesq_status = str(estado_digital.get("pesquisa_status") or "")
    pesq_dict = estado_digital.get("pesquisa") or {}
    if pesq_status in ("preenchida_entrega", "preenchida_posterior") and (
        pesq_dict.get("notas") or pesq_dict.get("perguntas") or pesq_dict.get("comentario")
    ):
        _add_bloco_pesquisa(doc, config_loja, estado_digital)

    _add_sec_titulo(doc, "RESPONSÁVEL PELO REGISTRO COMPLEMENTAR")
    tbl_sig = doc.add_table(rows=1, cols=1)
    tbl_sig.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl_sig.autofit = False
    _set_table_borders(tbl_sig, color="CBD5E1", sz="4")
    r_sig = tbl_sig.rows[0]
    _set_row_cant_split(r_sig)
    c_ent = r_sig.cells[0]
    c_ent.width = Cm(18.6)
    _set_cell_margins(c_ent, 50, 50, 85, 85)
    p_img = c_ent.paragraphs[0]
    p_img.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_img.paragraph_format.space_after = Pt(2)
    if not _inserir_png_limitado(p_img, assinatura_entregador_png, 4.8, 1.55):
        _add_run(p_img, "\n", size=8.0)

    p_line = c_ent.add_paragraph()
    p_line.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_line.paragraph_format.space_after = Pt(1)
    _add_run(p_line, "________________________________________", size=8.0, color=_COR_SUB)

    p_lbl = c_ent.add_paragraph()
    p_lbl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_lbl.paragraph_format.space_after = Pt(0)
    _add_run(
        p_lbl,
        f"Responsável pelo Registro Posterior: {responsavel}  •  Data/Hora: {data_hora}  •  IP: {aud.get('ip') or 'rede-local'}",
        size=7.6,
        bold=True,
    )

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
