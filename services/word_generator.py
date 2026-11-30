"""
word_generator.py
Geração de documentos Word (.docx) a partir de templates com tags {{ campo }}.
Suporta: {{campo}}, {{ campo }}, {{ CAMPO }}, {{ Campo }} — qualquer espaço e case.
"""

import io
import os
import re
import logging
import tempfile
import zipfile
from copy import deepcopy
from datetime import date
from docx import Document
from docx.shared import Cm
from docx.text.paragraph import Paragraph
from lxml import etree
from core.paths import resolver_pasta_arquivos, sanitizar_nome_arquivo

logger = logging.getLogger("autodocs.word")

# Formatos de template aceitos (Word + LibreOffice Writer/Calc)
EXTENSOES_TEMPLATE = (".docx", ".odt", ".ods", ".xlsx")

MIMETYPES_TEMPLATE = {
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".odt":  "application/vnd.oasis.opendocument.text",
    ".ods":  "application/vnd.oasis.opendocument.spreadsheet",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}


def extensao_valida_upload(nome_arquivo: str) -> bool:
    """Aceita extensões suportadas pelo gerador (.docx, .odt, .ods, .xlsx)."""
    return bool(nome_arquivo) and os.path.splitext(nome_arquivo.strip())[1].lower() in EXTENSOES_TEMPLATE


def eh_template_suportado(nome_arquivo: str) -> bool:
    """True se o arquivo for um template válido (.docx, .odt, .ods, .xlsx) não temporário."""
    if not nome_arquivo or nome_arquivo.startswith(("PREENCHIDO_", "~$", ".~lock.")):
        return False
    return os.path.splitext(nome_arquivo)[1].lower() in EXTENSOES_TEMPLATE


def mimetype_template(nome_arquivo: str) -> str:
    """Retorna o MIME type correspondente à extensão do template."""
    ext = os.path.splitext(nome_arquivo or "")[1].lower()
    return MIMETYPES_TEMPLATE.get(ext, MIMETYPES_TEMPLATE[".docx"])


class DocumentoPreenchido:
    """Wrapper compatível com python-docx (`doc.save(...)`) para templates .odt/.ods/.xlsx."""

    def __init__(self, conteudo_bytes: bytes, extensao: str):
        self._conteudo = conteudo_bytes
        self.extensao = extensao

    def save(self, destino) -> None:
        if isinstance(destino, (str, os.PathLike)):
            with open(destino, "wb") as f:
                f.write(self._conteudo)
        else:
            destino.write(self._conteudo)

# Resolvido em runtime para suportar exe PyInstaller
def _pasta_arquivos():
    return resolver_pasta_arquivos()

MESES_EXTENSO = {
    "01": "JANEIRO",  "02": "FEVEREIRO", "03": "MARÇO",    "04": "ABRIL",
    "05": "MAIO",     "06": "JUNHO",     "07": "JULHO",    "08": "AGOSTO",
    "09": "SETEMBRO", "10": "OUTUBRO",   "11": "NOVEMBRO", "12": "DEZEMBRO",
}

# Regex que captura {{ qualquer_coisa }} com qualquer quantidade de espaços
_TAG_RE = re.compile(r'\{\{\s*(\w+)\s*\}\}')

# Chaves especiais de imagem suportadas em templates .docx: (largura_max_cm, altura_max_cm)
IMAGE_TAGS_CONFIG: dict[str, tuple[float, float]] = {
    "logo_loja": (4.2, 1.8),
    "assinatura_cliente": (5.0, 1.8),
    "assinatura_entregador": (4.6, 1.6),
}

_IMAGE_TAG_SPLIT_RE = re.compile(
    r'(\{\{\s*(?:' + "|".join(IMAGE_TAGS_CONFIG.keys()) + r')\s*\}\})',
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# PREPARAÇÃO DOS DADOS
# ---------------------------------------------------------------------------

def preparar_dados_word(dados: dict, extras: dict | None = None) -> dict:
    """
    Recebe o dict bruto do banco e devolve {chave_lower: valor} pronto para
    substituição via regex. Inclui aliases, campos calculados, dados da loja e
    chaves opcionais da Entrega Digital.
    """
    d = dict(dados)

    # ── Data ────────────────────────────────────────────────────────────────
    data_str = str(d.get("data_entrega", ""))
    if data_str and len(data_str) == 10:
        try:
            dia, mes, ano = data_str.split("/")
            d["data"] = data_str
            d["dia"]  = dia
            d["mes"]  = MESES_EXTENSO.get(mes, mes)
            d["ano"]  = ano
        except ValueError:
            logger.warning(f"Data inválida: {data_str}")

    # ── Ano atual (independente da data de entrega) ──────────────────────────
    d["ano_atual"] = str(date.today().year)

    # ── Chassi fatiado (ch1…ch17) ───────────────────────────────────────────
    chassi_str = str(d.get("chassi", "")).strip()
    for i in range(17):
        d[f"ch{i + 1}"] = chassi_str[i] if i < len(chassi_str) else ""

    # ── Aliases ─────────────────────────────────────────────────────────────
    d["cpf"]      = d.get("cpfcnpj", "")
    d["carro"]    = d.get("veiculo", "")      # {{ carro }} = {{ veiculo }}
    d["cliente"]  = d.get("nome", "")         # {{ cliente }} = {{ nome }}
    d["modelo"]   = d.get("veiculo", "")      # {{ modelo }}
    d["cor_veiculo"] = d.get("cor", "")       # {{ cor_veiculo }}
    d["placa"]    = d.get("vu", "")           # {{ placa }}
    d["obs"]      = d.get("observacoes", "")  # {{ obs }}

    # ── Metadados da loja (para templates legados e Documento Padrão) ───────
    loja_raw = str(d.get("loja", "") or "").strip()
    veiculo_raw = str(d.get("veiculo", "") or "").strip()
    d.setdefault("loja", loja_raw)
    d.setdefault("loja_nome", loja_raw)
    d.setdefault("loja_cnpj", "")
    d.setdefault("loja_cidade", "Rio de Janeiro")
    d.setdefault("app_name", "")
    d.setdefault("regra_revisao", "")
    if loja_raw:
        try:
            from core.checklist_padrao import resolver_config_loja_documento
            cfg_loja = resolver_config_loja_documento(loja_raw, veiculo_raw)
            if not (extras and "loja_nome" in extras):
                d["loja_nome"] = cfg_loja.get("nome_exibicao_doc") or loja_raw
            if not (extras and "loja_cnpj" in extras):
                d["loja_cnpj"] = cfg_loja.get("cnpj") or ""
            if not (extras and "loja_cidade" in extras):
                d["loja_cidade"] = cfg_loja.get("cidade_doc") or "Rio de Janeiro"
            if not (extras and "app_name" in extras):
                d["app_name"] = cfg_loja.get("app_name") or ""
            if not (extras and "regra_revisao" in extras):
                d["regra_revisao"] = cfg_loja.get("regra_revisao_efetiva") or ""
        except Exception:
            pass

    # ── Defaults da Entrega Digital (saem vazios na trilha tradicional) ──────
    for chave_digital in (
        "entregador", "km_entrega", "data_assinatura", "hora_assinatura",
        "protocolo_assinatura", "hash_documento",
        "chk_emplacado", "chk_empl_proprio", "chk_empl_voltar",
        "chk_app_aceito", "chk_app_dispensado",
    ):
        d.setdefault(chave_digital, "")

    if isinstance(extras, dict):
        for k, v in extras.items():
            if k is not None:
                d[str(k)] = v

    # ── Devolve dict com chaves em minúsculo ─────────────────────────────────
    return {str(k).lower(): (str(v) if v is not None else "") for k, v in d.items()}


# ---------------------------------------------------------------------------
# SUBSTITUIÇÃO NO DOCUMENTO
# ---------------------------------------------------------------------------

def _substituir_texto(texto: str, ctx: dict) -> str:
    """Substitui {{ tag }} pelo valor em ctx (case-insensitive, espaços livres)."""
    return _TAG_RE.sub(
        lambda m: ctx.get(m.group(1).lower(), m.group(0)),
        texto,
    )


def _normalizar_imagens(imagens: dict | None) -> dict[str, bytes]:
    """Normaliza mapa {chave_lower: bytes_png} aceitando bytes ou caminho em disco."""
    out: dict[str, bytes] = {}
    if not isinstance(imagens, dict):
        return out
    for k, val in imagens.items():
        if not val:
            continue
        chave = str(k).strip().lower()
        if isinstance(val, (bytes, bytearray)):
            out[chave] = bytes(val)
        elif isinstance(val, (str, os.PathLike)) and os.path.isfile(val):
            try:
                with open(val, "rb") as f:
                    out[chave] = f.read()
            except OSError:
                pass
    return out


def _calcular_dimensoes_imagem_cm(img_bytes: bytes, max_w_cm: float, max_h_cm: float) -> tuple[float, float]:
    """Calcula largura e altura proporcionais em cm respeitando a caixa máxima."""
    try:
        from PIL import Image
        with Image.open(io.BytesIO(img_bytes)) as im:
            w_px, h_px = im.size
        if w_px > 0 and h_px > 0:
            ratio = min(max_w_cm / w_px, max_h_cm / h_px)
            return max(0.3, w_px * ratio), max(0.3, h_px * ratio)
    except Exception:
        pass
    return max_w_cm, max_h_cm


def _inserir_imagem_no_run(run, img_bytes: bytes, chave: str) -> None:
    max_w, max_h = IMAGE_TAGS_CONFIG.get(chave, (4.5, 1.8))
    w_cm, h_cm = _calcular_dimensoes_imagem_cm(img_bytes, max_w, max_h)
    run.add_picture(io.BytesIO(img_bytes), width=Cm(w_cm), height=Cm(h_cm))


def _substituir_no_elemento(elemento_base, ctx: dict, parent, imagens: dict[str, bytes] | None = None):
    """Percorre todos os parágrafos do elemento (body, header, footer, textboxes) e substitui tags."""
    if elemento_base is None:
        return

    imagens_norm = imagens or {}
    ctx_texto = dict(ctx)
    for img_key in IMAGE_TAGS_CONFIG:
        ctx_texto.setdefault(img_key, "")

    for p in elemento_base.xpath(".//w:p"):
        paragrafo = Paragraph(p, parent)
        texto_para = paragrafo.text

        # Atalho rápido: se não há {{ no parágrafo, pula
        if "{{" not in texto_para:
            continue

        tem_tag_imagem = any(
            m.group(1).lower() in IMAGE_TAGS_CONFIG
            for m in _TAG_RE.finditer(texto_para)
        )

        if tem_tag_imagem:
            fonte_nome = fonte_tam = negrito = italico = None
            if paragrafo.runs:
                r0 = paragrafo.runs[0]
                fonte_nome = r0.font.name
                fonte_tam  = r0.font.size
                negrito    = r0.font.bold
                italico    = r0.font.italic

            partes = _IMAGE_TAG_SPLIT_RE.split(texto_para)
            paragrafo.clear()

            for parte in partes:
                if not parte:
                    continue
                m_img = _TAG_RE.fullmatch(parte.strip())
                if m_img and m_img.group(1).lower() in IMAGE_TAGS_CONFIG:
                    chave_img = m_img.group(1).lower()
                    img_bytes = imagens_norm.get(chave_img)
                    if img_bytes:
                        run_img = paragrafo.add_run()
                        try:
                            _inserir_imagem_no_run(run_img, img_bytes, chave_img)
                        except Exception as e:
                            logger.warning(f"Falha ao inserir imagem '{chave_img}': {e}")
                else:
                    txt_sub = _substituir_texto(parte, ctx_texto)
                    if txt_sub:
                        run_txt = paragrafo.add_run(txt_sub)
                        if fonte_nome:
                            run_txt.font.name = fonte_nome
                        if fonte_tam:
                            run_txt.font.size = fonte_tam
                        if negrito is not None:
                            run_txt.font.bold = negrito
                        if italico is not None:
                            run_txt.font.italic = italico
            continue

        # 1ª passagem: run-a-run (preserva formatação)
        for run in paragrafo.runs:
            if "{{" in run.text:
                run.text = _substituir_texto(run.text, ctx_texto)

        # 2ª passagem: o Word às vezes fatia uma tag entre runs diferentes.
        # Se ainda restou alguma tag, substitui no nível do parágrafo inteiro.
        texto_atual = paragrafo.text
        if "{{" in texto_atual and _TAG_RE.search(texto_atual):
            fonte_nome = fonte_tam = negrito = italico = None
            if paragrafo.runs:
                r0 = paragrafo.runs[0]
                fonte_nome = r0.font.name
                fonte_tam  = r0.font.size
                negrito    = r0.font.bold
                italico    = r0.font.italic

            paragrafo.text = _substituir_texto(texto_atual, ctx_texto)

            for run in paragrafo.runs:
                if fonte_nome:        run.font.name   = fonte_nome
                if fonte_tam:         run.font.size   = fonte_tam
                if negrito is not None:  run.font.bold   = negrito
                if italico is not None:  run.font.italic = italico


_XML_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)

_ODS_TEXT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
_ODS_OFFICE_NS = "urn:oasis:names:tc:opendocument:xmlns:office:1.0"
_ODS_TABLE_NS = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"

_XLSX_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_XLSX_DRAW_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_XML_SPACE_ATTR = "{http://www.w3.org/XML/1998/namespace}space"


def _ods_expandir_quebras(elemento, texto: str, no_final_de=None) -> None:
    """Insere `<text:line-break/>` no lugar de `\\n` mantendo nós adjacentes intactos."""
    partes = texto.split("\n")
    tag_br = f"{{{_ODS_TEXT_NS}}}line-break"
    if no_final_de is None:
        # Substitui `elemento.text` antes de quaisquer filhos já existentes
        elemento.text = partes[0]
        for idx, parte in enumerate(partes[1:]):
            br = etree.Element(tag_br)
            br.tail = parte
            elemento.insert(idx, br)
    else:
        # Substitui `no_final_de.tail` no pai logo após `no_final_de`
        no_final_de.tail = partes[0]
        idx_base = list(elemento).index(no_final_de) + 1
        for offset, parte in enumerate(partes[1:]):
            br = etree.Element(tag_br)
            br.tail = parte
            elemento.insert(idx_base + offset, br)


def _odf_extrair_texto_com_quebras(elem) -> str:
    """Extrai texto de nó ODF preservando `<text:line-break/>`, `<text:tab/>` e `<text:s/>`."""
    partes = []
    if elem.text:
        partes.append(elem.text)
    br_tag = f"{{{_ODS_TEXT_NS}}}line-break"
    s_tag = f"{{{_ODS_TEXT_NS}}}s"
    tab_tag = f"{{{_ODS_TEXT_NS}}}tab"
    for filho in elem:
        if filho.tag == br_tag:
            partes.append("\n")
        elif filho.tag == tab_tag:
            partes.append("\t")
        elif filho.tag == s_tag:
            try:
                qtd = max(1, int(filho.get(f"{{{_ODS_TEXT_NS}}}c", "1")))
            except ValueError:
                qtd = 1
            partes.append(" " * qtd)
        else:
            partes.append(_odf_extrair_texto_com_quebras(filho))
        if filho.tail:
            partes.append(filho.tail)
    return "".join(partes)


def _ods_substituir_paragrafo(p, ctx: dict) -> bool:
    """Substitui tags `{{ campo }}` em `<text:p>` / `<text:h>` do OpenDocument (.odt/.ods)."""
    texto_total = "".join(p.itertext())
    if "{{" not in texto_total:
        return False

    alterado = False
    # 1ª passagem: nó a nó (preserva spans e formatações parciais dentro de parágrafos/células)
    nos = list(p.iter())
    for no in nos:
        if no.text and "{{" in no.text:
            novo = _substituir_texto(no.text, ctx)
            if novo != no.text:
                alterado = True
                if "\n" in novo:
                    _ods_expandir_quebras(no, novo)
                else:
                    no.text = novo
        if no is not p and no.tail and "{{" in no.tail:
            novo = _substituir_texto(no.tail, ctx)
            if novo != no.tail:
                alterado = True
                pai = no.getparent()
                if pai is not None and "\n" in novo:
                    _ods_expandir_quebras(pai, novo, no_final_de=no)
                else:
                    no.tail = novo

    # 2ª passagem: fallback caso o LibreOffice tenha fatiado `{{ tag }}` entre `<text:span>` distintos
    texto_atual = _odf_extrair_texto_com_quebras(p)
    if "{{" in texto_atual and _TAG_RE.search(texto_atual):
        novo = _substituir_texto(texto_atual, ctx)
        if novo != texto_atual:
            alterado = True
            span_tag = f"{{{_ODS_TEXT_NS}}}span"
            primeiro_span = next((c for c in p if c.tag == span_tag), None)
            estilo_span = primeiro_span.get(f"{{{_ODS_TEXT_NS}}}style-name") if (
                primeiro_span is not None and not (p.text or "").strip()
            ) else None

            for filho in list(p):
                p.remove(filho)
            p.text = None

            if estilo_span:
                span = etree.SubElement(p, span_tag)
                span.set(f"{{{_ODS_TEXT_NS}}}style-name", estilo_span)
                if "\n" in novo:
                    _ods_expandir_quebras(span, novo)
                else:
                    span.text = novo
            else:
                if "\n" in novo:
                    _ods_expandir_quebras(p, novo)
                else:
                    p.text = novo

    return alterado


def _ods_processar_xml(raw_bytes: bytes, ctx: dict) -> bytes | None:
    """Processa `content.xml` / `styles.xml` de um pacote ODF (`.odt`/`.ods`)."""
    root = etree.fromstring(raw_bytes, parser=_XML_PARSER)
    modificado = False

    for tag in (f"{{{_ODS_TEXT_NS}}}p", f"{{{_ODS_TEXT_NS}}}h"):
        for p in root.iter(tag):
            if _ods_substituir_paragrafo(p, ctx):
                modificado = True

    attr_sv = f"{{{_ODS_OFFICE_NS}}}string-value"
    for cell in root.iter(f"{{{_ODS_TABLE_NS}}}table-cell"):
        sv = cell.get(attr_sv)
        if sv and "{{" in sv:
            novo_sv = _substituir_texto(sv, ctx)
            if novo_sv != sv:
                cell.set(attr_sv, novo_sv)
                modificado = True

    if not modificado:
        return None
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8")


def _preencher_odf(caminho_template: str, ctx: dict) -> bytes:
    """Preenche um template OpenDocument (`.odt` ou `.ods`) mantendo estilos, fórmulas e `mimetype`."""
    buf = io.BytesIO()
    xml_alvo = {"content.xml", "styles.xml"}

    with zipfile.ZipFile(caminho_template, "r") as zin:
        infos = zin.infolist()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            # Pela especificação ODF, `mimetype` deve ser a 1ª entrada sem compressão
            for info in infos:
                if info.filename == "mimetype":
                    mime_info = zipfile.ZipInfo("mimetype", date_time=info.date_time)
                    mime_info.compress_type = zipfile.ZIP_STORED
                    zout.writestr(mime_info, zin.read("mimetype"))
                    break

            for info in infos:
                if info.filename == "mimetype":
                    continue
                dados_entry = zin.read(info.filename)
                if info.filename in xml_alvo:
                    novo_xml = _ods_processar_xml(dados_entry, ctx)
                    if novo_xml is not None:
                        dados_entry = novo_xml
                out_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                out_info.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(out_info, dados_entry)

    return buf.getvalue()


_preencher_ods = _preencher_odf


def _xlsx_definir_texto(t_elem, texto: str) -> None:
    t_elem.text = texto
    if texto != texto.strip() or "\n" in texto:
        t_elem.set(_XML_SPACE_ATTR, "preserve")


def _xlsx_substituir_si_ou_is(elem, ctx: dict) -> bool:
    """Substitui tags em `<si>` (sharedStrings) ou `<is>` (inlineStr) de um `.xlsx`."""
    t_tag = f"{{{_XLSX_MAIN_NS}}}t"
    r_tag = f"{{{_XLSX_MAIN_NS}}}r"
    rpr_tag = f"{{{_XLSX_MAIN_NS}}}rPr"

    # Coleta apenas `<t>` diretos de `<si>`/`<is>` ou filhos de `<r>` (ignora `<rPh>` fonético)
    ts = []
    for filho in elem:
        if filho.tag == t_tag:
            ts.append(filho)
        elif filho.tag == r_tag:
            for sub in filho:
                if sub.tag == t_tag:
                    ts.append(sub)

    texto_total = "".join(t.text or "" for t in ts)
    if "{{" not in texto_total:
        return False

    alterado = False
    for t in ts:
        if t.text and "{{" in t.text:
            novo = _substituir_texto(t.text, ctx)
            if novo != t.text:
                _xlsx_definir_texto(t, novo)
                alterado = True

    texto_atual = "".join(t.text or "" for t in ts)
    if "{{" in texto_atual and _TAG_RE.search(texto_atual):
        novo = _substituir_texto(texto_atual, ctx)
        if novo != texto_atual:
            alterado = True
            primeiro_r = elem.find(r_tag)
            primeiro_rpr = deepcopy(primeiro_r.find(rpr_tag)) if primeiro_r is not None else None
            if primeiro_rpr is not None:
                primeiro_r_rpr = primeiro_rpr
            else:
                primeiro_r_rpr = None

            for filho in list(elem):
                if filho.tag in (t_tag, r_tag):
                    elem.remove(filho)

            if primeiro_r is not None:
                r = etree.SubElement(elem, r_tag)
                if primeiro_r_rpr is not None:
                    r.append(primeiro_r_rpr)
                t = etree.SubElement(r, t_tag)
                _xlsx_definir_texto(t, novo)
            else:
                t = etree.SubElement(elem, t_tag)
                _xlsx_definir_texto(t, novo)

    return alterado


def _xlsx_substituir_drawing_p(p, ctx: dict) -> bool:
    """Substitui tags em parágrafos `<a:p>` de caixas de texto/desenhos de um `.xlsx`."""
    t_tag = f"{{{_XLSX_DRAW_NS}}}t"
    r_tag = f"{{{_XLSX_DRAW_NS}}}r"
    rpr_tag = f"{{{_XLSX_DRAW_NS}}}rPr"
    br_tag = f"{{{_XLSX_DRAW_NS}}}br"
    ts = list(p.iter(t_tag))
    if not ts:
        return False

    texto_total = "".join(t.text or "" for t in ts)
    if "{{" not in texto_total:
        return False

    alterado = False
    for t in ts:
        if t.text and "{{" in t.text:
            novo = _substituir_texto(t.text, ctx)
            if novo != t.text:
                t.text = novo
                alterado = True

    texto_atual = "".join(t.text or "" for t in p.iter(t_tag))
    if "{{" in texto_atual and _TAG_RE.search(texto_atual):
        novo = _substituir_texto(texto_atual, ctx)
        if novo != texto_atual:
            alterado = True
            primeiro_r = p.find(r_tag)
            primeiro_rpr = (
                deepcopy(primeiro_r.find(rpr_tag))
                if (primeiro_r is not None and primeiro_r.find(rpr_tag) is not None)
                else None
            )
            for filho in list(p):
                if filho.tag in (r_tag, br_tag):
                    p.remove(filho)
            end_rpr = p.find(f"{{{_XLSX_DRAW_NS}}}endParaRPr")
            insert_idx = list(p).index(end_rpr) if end_rpr is not None else len(p)

            for i, linha in enumerate(novo.split("\n")):
                if i > 0:
                    br = etree.Element(br_tag)
                    p.insert(insert_idx, br)
                    insert_idx += 1
                r = etree.Element(r_tag)
                if primeiro_rpr is not None:
                    r.append(deepcopy(primeiro_rpr))
                t = etree.SubElement(r, t_tag)
                t.text = linha
                p.insert(insert_idx, r)
                insert_idx += 1

    return alterado


def _xlsx_processar_xml(nome_entry: str, raw_bytes: bytes, ctx: dict) -> bytes | None:
    """Processa XMLs relevantes de um `.xlsx` (`sharedStrings`, `sheet*`, `drawing*`)."""
    root = etree.fromstring(raw_bytes, parser=_XML_PARSER)
    modificado = False

    if nome_entry == "xl/sharedStrings.xml":
        for si in root.iter(f"{{{_XLSX_MAIN_NS}}}si"):
            if _xlsx_substituir_si_ou_is(si, ctx):
                modificado = True
    elif nome_entry.startswith("xl/worksheets/") and nome_entry.endswith(".xml"):
        for is_elem in root.iter(f"{{{_XLSX_MAIN_NS}}}is"):
            if _xlsx_substituir_si_ou_is(is_elem, ctx):
                modificado = True
        hf_ctx = None
        for hf_tag in (
            "oddHeader", "oddFooter",
            "evenHeader", "evenFooter",
            "firstHeader", "firstFooter",
        ):
            for hf in root.iter(f"{{{_XLSX_MAIN_NS}}}{hf_tag}"):
                if hf.text and "{{" in hf.text:
                    if hf_ctx is None:
                        # No header/footer OOXML (&C, &P...), `&` literal exige escape `&&`
                        hf_ctx = {k: v.replace("&", "&&") for k, v in ctx.items()}
                    novo = _substituir_texto(hf.text, hf_ctx)
                    if novo != hf.text:
                        hf.text = novo
                        modificado = True
    elif nome_entry.startswith("xl/drawings/") and nome_entry.endswith(".xml"):
        for p in root.iter(f"{{{_XLSX_DRAW_NS}}}p"):
            if _xlsx_substituir_drawing_p(p, ctx):
                modificado = True

    if not modificado:
        return None
    return etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _preencher_xlsx(caminho_template: str, ctx: dict) -> bytes:
    """Preenche um template `.xlsx` (Calc/Excel) preservando estilos, fórmulas e células mescladas."""
    buf = io.BytesIO()
    with zipfile.ZipFile(caminho_template, "r") as zin:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zout:
            for info in zin.infolist():
                dados_entry = zin.read(info.filename)
                eh_alvo = (
                    info.filename == "xl/sharedStrings.xml"
                    or (info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"))
                    or (info.filename.startswith("xl/drawings/") and info.filename.endswith(".xml"))
                )
                if eh_alvo:
                    novo_xml = _xlsx_processar_xml(info.filename, dados_entry, ctx)
                    if novo_xml is not None:
                        dados_entry = novo_xml
                out_info = zipfile.ZipInfo(info.filename, date_time=info.date_time)
                out_info.compress_type = zipfile.ZIP_DEFLATED
                zout.writestr(out_info, dados_entry)
    return buf.getvalue()


def preencher_template(caminho_template: str, ctx: dict, imagens: dict | None = None):
    """Abre um template (.docx, .odt, .ods ou .xlsx) e preenche todas as tags.

    Retorna `docx.Document` (para .docx) ou `DocumentoPreenchido` (para .odt/.ods/.xlsx),
    ambos com `.save(caminho_ou_stream)`.
    """
    ctx_limpo = dict(ctx or {})
    for img_key in IMAGE_TAGS_CONFIG:
        ctx_limpo.setdefault(img_key, "")

    ext = os.path.splitext(caminho_template)[1].lower()
    if ext in (".ods", ".odt"):
        return DocumentoPreenchido(_preencher_odf(caminho_template, ctx_limpo), ext)
    if ext == ".xlsx":
        return DocumentoPreenchido(_preencher_xlsx(caminho_template, ctx_limpo), ".xlsx")

    imagens_norm = _normalizar_imagens(imagens)
    doc = Document(caminho_template)

    _substituir_no_elemento(doc.element, ctx_limpo, doc, imagens_norm)

    for section in doc.sections:
        for hdr_attr in ("header", "first_page_header", "even_page_header"):
            hdr = getattr(section, hdr_attr, None)
            if hdr and (hdr_attr == "header" or not hdr.is_linked_to_previous):
                _substituir_no_elemento(hdr._element, ctx_limpo, hdr, imagens_norm)
        for ftr_attr in ("footer", "first_page_footer", "even_page_footer"):
            ftr = getattr(section, ftr_attr, None)
            if ftr and (ftr_attr == "footer" or not ftr.is_linked_to_previous):
                _substituir_no_elemento(ftr._element, ctx_limpo, ftr, imagens_norm)

    return doc


# ---------------------------------------------------------------------------
# FUNÇÃO PRINCIPAL
# ---------------------------------------------------------------------------

def gerar_documentos(dados: dict) -> tuple[bool, str, list[str]]:
    """
    Gera todos os documentos (.docx, .odt, .ods, .xlsx) para um registro.

    Retorna
    -------
    (sucesso: bool, mensagem: str, arquivos_gerados: list[str])
    """
    pasta_arquivos = _pasta_arquivos()
    veiculo        = dados.get("veiculo", "")
    pasta_veiculo  = os.path.join(pasta_arquivos, veiculo)

    if not os.path.exists(pasta_veiculo):
        msg = f"A pasta '{pasta_veiculo}' não existe."
        logger.error(msg)
        return False, msg, []

    templates = [
        f for f in os.listdir(pasta_veiculo)
        if eh_template_suportado(f)
    ]

    if not templates:
        msg = f"Nenhum template (.docx, .odt, .ods, .xlsx) encontrado na pasta '{veiculo}'."
        logger.warning(msg)
        return False, msg, []

    ctx         = preparar_dados_word(dados)
    pasta_temp  = tempfile.gettempdir()
    nome_cliente = sanitizar_nome_arquivo(dados.get("nome", "cliente"), "cliente")
    arquivos_gerados: list[str] = []

    for template in templates:
        caminho_template = os.path.join(pasta_veiculo, template)
        nome_saida       = f"TEMP_{nome_cliente}_{template}"
        caminho_saida    = os.path.join(pasta_temp, nome_saida)

        try:
            doc = preencher_template(caminho_template, ctx)
            doc.save(caminho_saida)
            arquivos_gerados.append(caminho_saida)
            logger.info(f"Documento gerado: {caminho_saida}")
        except Exception as e:
            logger.error(f"Erro ao processar template '{template}': {e}")
            return False, f"Erro ao processar {template}:\n{e}", arquivos_gerados

    return True, f"{len(arquivos_gerados)} documento(s) gerado(s) com sucesso.", arquivos_gerados
