"""
word_generator.py
Geração de documentos Word (.docx) a partir de templates com tags {{ campo }}.
Suporta: {{campo}}, {{ campo }}, {{ CAMPO }}, {{ Campo }} — qualquer espaço e case.
"""

import os
import re
import logging
import tempfile
from datetime import date
from docx import Document
from docx.text.paragraph import Paragraph
from core.paths import resolver_pasta_arquivos, sanitizar_nome_arquivo

logger = logging.getLogger("autodocs.word")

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


# ---------------------------------------------------------------------------
# PREPARAÇÃO DOS DADOS
# ---------------------------------------------------------------------------

def preparar_dados_word(dados: dict) -> dict:
    """
    Recebe o dict bruto do banco e devolve {chave_lower: valor} pronto para
    substituição via regex.  Inclui aliases e campos calculados.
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

    # ── Devolve dict com chaves em minúsculo ─────────────────────────────────
    return {k.lower(): (str(v) if v is not None else "") for k, v in d.items()}


# ---------------------------------------------------------------------------
# SUBSTITUIÇÃO NO DOCUMENTO
# ---------------------------------------------------------------------------

def _substituir_texto(texto: str, ctx: dict) -> str:
    """Substitui {{ tag }} pelo valor em ctx (case-insensitive, espaços livres)."""
    return _TAG_RE.sub(
        lambda m: ctx.get(m.group(1).lower(), m.group(0)),
        texto,
    )


def _substituir_no_elemento(elemento_base, ctx: dict, doc: Document):
    """Percorre todos os parágrafos do elemento (body, header, footer) e substitui tags."""
    if elemento_base is None:
        return

    for p in elemento_base.xpath(".//w:p"):
        paragrafo = Paragraph(p, doc)
        texto_para = paragrafo.text

        # Atalho rápido: se não há {{ no parágrafo, pula
        if "{{" not in texto_para:
            continue

        # 1ª passagem: run-a-run (preserva formatação)
        for run in paragrafo.runs:
            if "{{" in run.text:
                run.text = _substituir_texto(run.text, ctx)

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

            paragrafo.text = _substituir_texto(texto_atual, ctx)

            for run in paragrafo.runs:
                if fonte_nome:        run.font.name   = fonte_nome
                if fonte_tam:         run.font.size   = fonte_tam
                if negrito is not None:  run.font.bold   = negrito
                if italico is not None:  run.font.italic = italico


def preencher_template(caminho_template: str, ctx: dict) -> Document:
    """Abre um template .docx e preenche todas as tags. Retorna o Document preenchido."""
    doc = Document(caminho_template)

    _substituir_no_elemento(doc.element, ctx, doc)

    for section in doc.sections:
        if hasattr(section, "header") and section.header:
            _substituir_no_elemento(section.header._element, ctx, doc)
        if hasattr(section, "footer") and section.footer:
            _substituir_no_elemento(section.footer._element, ctx, doc)

    return doc


# ---------------------------------------------------------------------------
# FUNÇÃO PRINCIPAL
# ---------------------------------------------------------------------------

def gerar_documentos(dados: dict) -> tuple[bool, str, list[str]]:
    """
    Gera todos os documentos Word para um registro.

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
        if f.endswith(".docx")
        and not f.startswith("PREENCHIDO_")
        and not f.startswith("~$")
    ]

    if not templates:
        msg = f"Nenhum template Word (.docx) encontrado na pasta '{veiculo}'."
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
