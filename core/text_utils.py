"""
core/text_utils.py — Utilitários compartilhados de formatação de texto e datas.
"""


def aplicar_placeholders(texto: str, dados: dict | None) -> str:
    """Substitui {{campo}} pelos valores do dict de dados da entrega."""
    if not texto or not dados:
        return texto or ""

    copia = dict(dados)
    if "data_entrega" in copia and "data" not in copia:
        copia["data"] = copia["data_entrega"]
    if "observacoes" in copia and "obs" not in copia:
        copia["obs"] = copia["observacoes"]

    resultado = texto
    for chave, valor in copia.items():
        val_str = str(valor) if valor else ""
        resultado = resultado.replace(f"{{{{{chave}}}}}", val_str)
        if chave == "data_entrega":
            resultado = resultado.replace("{{data}}", val_str)
        elif chave == "observacoes":
            resultado = resultado.replace("{{obs}}", val_str)
    return resultado


def converter_data_iso_para_br(data_str: str | None) -> str | None:
    """Converte 'YYYY-MM-DD' para 'DD/MM/YYYY'. Retorna None se inválido."""
    if not data_str:
        return None
    if "-" in data_str:
        try:
            y, m, d = data_str.split("-")
            if len(y) == 4 and len(m) == 2 and len(d) == 2:
                return f"{d}/{m}/{y}"
        except ValueError:
            return None
        return None
    return data_str
