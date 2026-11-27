"""
nfe_xml_extractor.py — Leitor seguro e universal de XML NF-e (padrão SEFAZ 4.00) para todas as lojas.
"""
import re
from lxml import etree
from services.pdf_extractor import _match_veiculo_pasta, extrair_vendedor_de_texto


def _normalizar_xml(conteudo: bytes | str) -> bytes:
    """Normaliza XML colado de navegadores (remove prefixos '- <tag>') e prepara UTF-8 seguro."""
    if isinstance(conteudo, bytes):
        try:
            texto = conteudo.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = conteudo.decode("latin-1", errors="replace")
    else:
        texto = str(conteudo or "").lstrip("\ufeff")

    # Remove prefixos de visualização em árvore (- <tag> / + <tag>) comuns ao copiar de browsers
    texto = re.sub(r"(?m)^\s*[-+]\s*(?=<)", "", texto)

    inicio = texto.find("<")
    fim = texto.rfind(">")
    if inicio != -1 and fim != -1 and fim >= inicio:
        texto = texto[inicio:fim + 1]
    else:
        texto = ""

    # Ajusta eventual declaração XML de encoding antigo para UTF-8 antes de recodificar
    texto = re.sub(
        r'(<\?xml[^?]*encoding=["\'])([^"\']+)(["\'][^?]*\?>)',
        r'\1utf-8\3',
        texto,
        count=1,
        flags=re.I,
    )
    return texto.strip().encode("utf-8")


def _localname(el) -> str:
    try:
        return etree.QName(el).localname
    except Exception:
        return ""


def _child(parent, name: str):
    if parent is None:
        return None
    for ch in parent:
        if isinstance(ch.tag, str) and _localname(ch) == name:
            return ch
    return None


def _children(parent, name: str) -> list:
    if parent is None:
        return []
    return [ch for ch in parent if isinstance(ch.tag, str) and _localname(ch) == name]


def _text(parent, *path: str) -> str:
    cur = parent
    for seg in path:
        cur = _child(cur, seg)
        if cur is None:
            return ""
    return (cur.text or "").strip()


def _formatar_cpfcnpj(digitos: str) -> str:
    d = re.sub(r"\D", "", digitos or "")
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return d


def _limpar_telefone(fone: str) -> str:
    d = re.sub(r"\D", "", fone or "")
    if d.startswith("55") and len(d) in (12, 13):
        d = d[2:]
    return d


def extract_data_from_nfe_xml(conteudo: bytes | str, loja: str | None = None) -> dict:
    """
    Extrai dados do cliente, veículo e vendedor a partir de um XML NF-e 4.00 (SEFAZ).
    Suporta arquivo .xml ou texto colado (inclusive com '-' do visualizador do navegador).
    Mantém `proposta` em branco (salvo menção explícita) e `observacoes` em branco.
    """
    xml_bytes = _normalizar_xml(conteudo)
    if not xml_bytes or not xml_bytes.lstrip().startswith(b"<"):
        return {"erro": "Conteúdo XML vazio ou inválido."}

    if re.search(rb"<!(?:DOCTYPE|ENTITY)\b", xml_bytes, re.I):
        return {"erro": "XML rejeitado por conter declarações DOCTYPE/ENTITY não permitidas."}

    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=False,
        recover=False,
    )
    try:
        root = etree.fromstring(xml_bytes, parser=parser)
    except etree.XMLSyntaxError as e:
        return {"erro": f"XML malformado: {e}"}
    except Exception:
        return {"erro": "Não foi possível interpretar o arquivo XML."}

    # Localiza <infNFe> independentemente de a raiz ser <nfeProc>, <NFe> ou <infNFe>
    inf_nfe = root if _localname(root) == "infNFe" else None
    if inf_nfe is None:
        for el in root.iter():
            if isinstance(el.tag, str) and _localname(el) == "infNFe":
                inf_nfe = el
                break
    if inf_nfe is None:
        return {"erro": "XML não corresponde a uma NF-e válida (tag infNFe não encontrada)."}

    try:
        from services.database import get_exclusoes_loja
        _exc, _exc_doms, _exc_nomes = get_exclusoes_loja()
    except Exception:
        _exc, _exc_doms, _exc_nomes = set(), set(), set()

    emit_el = _child(inf_nfe, "emit")
    emit_cnpj = re.sub(r"\D", "", _text(emit_el, "CNPJ"))
    if emit_cnpj:
        _exc.add(emit_cnpj)

    dest_el = _child(inf_nfe, "dest")
    if dest_el is None:
        return {"erro": "NF-e sem bloco de destinatário (<dest>)."}

    dados: dict = {}

    nome_dest = _text(dest_el, "xNome")
    if nome_dest:
        dados["nome"] = nome_dest

    doc_raw = _text(dest_el, "CPF") or _text(dest_el, "CNPJ")
    doc_fmt = _formatar_cpfcnpj(doc_raw)
    doc_dig = re.sub(r"\D", "", doc_fmt)
    if doc_dig and doc_dig not in _exc:
        dados["cpfcnpj"] = doc_fmt

    email_raw = _text(dest_el, "email").lower()
    if email_raw and "@" in email_raw:
        dom = email_raw.split("@")[-1].lower()
        if dom not in _exc_doms:
            dados["email"] = email_raw

    ender_el = _child(dest_el, "enderDest")
    if ender_el is not None:
        tel = _limpar_telefone(_text(ender_el, "fone"))
        if len(tel) >= 8:
            dados["telefone"] = tel

        xlgr = re.sub(r"\s+", " ", _text(ender_el, "xLgr")).strip()
        nro = re.sub(r"\s+", " ", _text(ender_el, "nro")).strip()
        xcpl = re.sub(r"\s+", " ", _text(ender_el, "xCpl")).strip()
        xbairro = re.sub(r"\s+", " ", _text(ender_el, "xBairro")).strip()

        end_base = f"{xlgr}, {nro}" if xlgr and nro else (xlgr or nro)
        partes_end = [p for p in (end_base, xcpl, xbairro) if p]
        if partes_end:
            dados["endereco"] = " - ".join(partes_end)

        cep = re.sub(r"\D", "", _text(ender_el, "CEP"))
        if cep:
            dados["cep"] = cep

        cidade = _text(ender_el, "xMun")
        if cidade:
            dados["cidade"] = cidade

        uf = _text(ender_el, "UF").upper()
        if uf:
            dados["estado"] = uf

    # Escolhe o <det> do veículo (primeiro com <veicProd>, senão o primeiro <det>)
    dets = _children(inf_nfe, "det")
    det_veic = None
    for d_el in dets:
        if _child(_child(d_el, "prod"), "veicProd") is not None:
            det_veic = d_el
            break
    if det_veic is None and dets:
        det_veic = dets[0]

    inf_ad_prod = ""
    if det_veic is not None:
        prod_el = _child(det_veic, "prod")
        veic_el = _child(prod_el, "veicProd")
        inf_ad_prod = _text(det_veic, "infAdProd")

        chassi = _text(veic_el, "chassi").upper()
        if not chassi and inf_ad_prod:
            m_ch = re.search(r"\b([A-HJ-NPR-Z0-9]{17})\b", inf_ad_prod)
            if m_ch:
                chassi = m_ch.group(1)
        if chassi:
            dados["chassi"] = chassi

        cor = _text(veic_el, "xCor")
        if not cor and inf_ad_prod:
            m_cor = re.search(r"COR(?:\s+EXTERNA?)?\s*[:\-]\s*([^|\n]{2,40})", inf_ad_prod, re.I)
            if m_cor:
                cor = m_cor.group(1).strip()
        if cor:
            dados["cor"] = cor

        veic_bruto = _text(prod_el, "xProd")
        if not veic_bruto and inf_ad_prod:
            m_mod = re.search(r"MODELO\s*[:\-]\s*([^|\n]{2,60})", inf_ad_prod, re.I)
            if m_mod:
                veic_bruto = m_mod.group(1).strip()
        if veic_bruto:
            dados["veiculo_bruto"] = veic_bruto
            dados["veiculo"] = _match_veiculo_pasta(veic_bruto, loja=loja)

    # Vendedor e eventual proposta explícita em <infAdic>/<infCpl>
    inf_cpl = _text(_child(inf_nfe, "infAdic"), "infCpl")
    texto_extras = "\n".join(p for p in (inf_cpl, inf_ad_prod) if p)
    if texto_extras:
        vendedor = extrair_vendedor_de_texto(texto_extras, loja=loja, exc_nomes=_exc_nomes)
        if vendedor:
            dados["vendedor"] = vendedor

        m_prop = re.search(r"PROPOSTA\s*(?:N[º°o\.]?)?\s*[:\-]\s*0*(\d{3,10})", texto_extras, re.I)
        if m_prop:
            dados["proposta"] = m_prop.group(1).strip()

    # Garantia final: nunca retornar CNPJ, domínio de e-mail ou nome da própria loja
    if dados.get("cpfcnpj") and re.sub(r"\D", "", dados["cpfcnpj"]) in _exc:
        dados.pop("cpfcnpj", None)
    if dados.get("email"):
        dom_ext = dados["email"].split("@")[-1].lower() if "@" in dados["email"] else ""
        if dom_ext in _exc_doms:
            dados.pop("email", None)
    if dados.get("nome"):
        nome_ext = dados["nome"].strip().upper()
        if any(nome_ext == n or nome_ext.startswith(n) for n in _exc_nomes):
            dados.pop("nome", None)

    return dados
