"""
forms_sender.py
Envio de dados de entregas para o Google Forms configurado.
"""

from datetime import datetime
import json
import logging
import os
import time
from core.db import get_db_conn
from services.database import carregar_configs_lojas, marcar_forms_enviado, registrar_log

logger = logging.getLogger("autodocs.forms")

URL_FORMS = os.getenv("AUTODOCS_DEFAULT_FORMS_URL", "").strip()

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/91.0.4472.124 Safari/537.36"
    ),
    "Content-Type": "application/x-www-form-urlencoded",
}


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def _parse_data(data_str: str) -> tuple[str, str, str]:
    """Devolve (dia, mes, ano) como strings sem zeros à esquerda; suporta DD/MM/YYYY e YYYY-MM-DD."""
    s = (data_str or "").strip()
    if len(s) >= 10:
        parte = s[:10]
        try:
            if "/" in parte:
                d, m, a = parte.split("/")
                return str(int(d)), str(int(m)), str(int(a))
            if "-" in parte:
                a, m, d = parte.split("-")
                return str(int(d)), str(int(m)), str(int(a))
        except ValueError:
            pass
    hoje = datetime.now()
    return str(hoje.day), str(hoje.month), str(hoje.year)


def _normalizar_url_form_response(url: str) -> str:
    """Converte eventual URL /viewform (com ou sem query string) para /formResponse."""
    u = (url or "").strip()
    if not u:
        return ""
    if "/viewform" in u:
        base = u.split("/viewform", 1)[0].rstrip("/")
        return f"{base}/formResponse"
    return u


def _montar_payload(dados: dict, loja: str, entregador: str,
                    telefone_entregador: str = "", mapping: dict = None,
                    opcoes: dict = None) -> dict:
    dia, mes, ano = _parse_data(str(dados.get("data_entrega", "")))

    def v(campo, fallback="Não Informado"):
        val = dados.get(campo)
        return val if val else fallback

    telefone_envio = telefone_entregador if telefone_entregador else v("telefone", "0000000000")

    _tp = str(dados.get("tipo_proposta") or "").strip().upper().replace(".", "")
    origem = "Venda Direta" if _tp == "VD" else "Showroom"
    proposta_num = str(dados.get("proposta") or "").strip()
    proposta_fmt = " ".join(p for p in [_tp, proposta_num] if p)
    chassi_fmt = str(v("chassi")).strip().upper()
    opts = opcoes or {}
    entregador_nome = (entregador or "").strip() or "Entrega Técnica"

    std_map = {
        "loja":                  loja,
        "vendedor":              v("vendedor"),
        "nome":                  v("nome"),
        "email":                 v("email", "nao_informado@email.com"),
        "cpfcnpj":               v("cpfcnpj", "00000000000"),
        "telefone":              v("telefone", "0000000000"),
        "observacoes":           v("observacoes", "s.r"),
        "observacoes_forms":     opts["observacoes_forms"] if "observacoes_forms" in opts else (dados.get("observacoes") or ""),
        "proposta":              proposta_fmt,
        "veiculo":               v("veiculo"),
        "cor":                   v("cor"),
        "chassi":                chassi_fmt,
        "genero":                opts.get("genero") or "Masculino",
        "loja_repetido":         loja,
        "origem":                origem,
        "teste_drive":           opts.get("teste_drive") or "Sim",
        "recebeu_brinde":        opts.get("teste_drive") or "Sim",
        "recomendaria":          opts.get("recomendaria") or "Sim",
        "status_entrega_forms":  opts.get("status_entrega_forms") or "Na Data Agenda",
        "pesquisa_satisfacao":   opts.get("status_entrega_forms") or "Na Data Agenda",
        "proprietario":          v("nome"),
        "entregador":            entregador_nome,
        "telefone_envio":        telefone_envio,
        "entregador_duplicado":  entregador_nome,
        "nota_1":                str(opts.get("nota_1") or "10"),
        "nota_2":                str(opts.get("nota_2") or "10"),
        "nota_3":                str(opts.get("nota_3") or "10"),
        "nota_4":                str(opts.get("nota_4") or "10"),
        "pageHistory":           "0,1",
    }

    if mapping:
        payload = {}
        for key, forms_entry in mapping.items():
            if key in ("pageHistory", "fvv", "valores_fixos"):
                continue
            if key == "data_entrega" and isinstance(forms_entry, str) and forms_entry:
                payload[f"{forms_entry}_year"] = ano
                payload[f"{forms_entry}_month"] = mes
                payload[f"{forms_entry}_day"] = dia
            elif key in std_map and isinstance(forms_entry, str) and forms_entry:
                payload[forms_entry] = std_map[key]

        valores_fixos = mapping.get("valores_fixos")
        if isinstance(valores_fixos, dict):
            for k, val in valores_fixos.items():
                payload[str(k)] = str(val)

        payload["fvv"] = str(mapping.get("fvv", "1"))
        payload["pageHistory"] = str(mapping.get("pageHistory", "0,1"))
        return payload
    else:
        return {
            "entry.1900904534":      loja,
            "entry.778017530":       std_map["vendedor"],
            "entry.841904096":       std_map["nome"],
            "entry.516853406":       std_map["email"],
            "entry.2130662547":      std_map["cpfcnpj"],
            "entry.784651140":       std_map["telefone"],
            "entry.1105380552":      std_map["observacoes"],
            "entry.377737978":       std_map["veiculo"],
            "entry.956430562":       std_map["cor"],
            "entry.797386733":       std_map["chassi"],
            "entry.1616852741":      std_map["genero"],
            "entry.1994767313":      std_map["loja_repetido"],
            "entry.979354576":       std_map["origem"],
            "entry.666263130":       std_map["recebeu_brinde"],
            "entry.1814475690":      std_map["pesquisa_satisfacao"],
            "entry.553677788_year":  ano,
            "entry.553677788_month": mes,
            "entry.553677788_day":   dia,
            "entry.1937055310":      "",
            "entry.1059417137":      std_map["entregador"],
            "entry.1929419223":      std_map["telefone_envio"],
            "entry.74643897":        std_map["entregador_duplicado"],
            "entry.1078827516":      std_map["nota_1"],
            "entry.1861740965":      std_map["nota_2"],
            "entry.1735626631":      std_map["nota_3"],
            "entry.1734660529":      std_map["nota_4"],
            "pageHistory":           std_map["pageHistory"],
        }


# ---------------------------------------------------------------------------
# ENVIO INDIVIDUAL
# ---------------------------------------------------------------------------

def _enviar_um(dados: dict, loja: str, entregador: str,
               telefone_entregador: str = "", opcoes: dict = None) -> tuple[bool, str]:
    """
    Tenta enviar um registro ao Google Forms.
    Retorna (sucesso: bool, mensagem: str).
    """
    try:
        import requests
    except ImportError:
        return False, "Biblioteca 'requests' não instalada."

    loja_alvo = (loja or dados.get("loja") or "").strip()
    url = URL_FORMS
    mapping = None

    try:
        config_data = carregar_configs_lojas() or {}
        loja_cfg = config_data.get(loja_alvo.upper(), {})
        if loja_cfg:
            if loja_cfg.get("forms_url"):
                url = loja_cfg["forms_url"]
            if loja_cfg.get("forms_mapping"):
                raw_map = loja_cfg["forms_mapping"]
                try:
                    mapping = json.loads(raw_map) if isinstance(raw_map, str) else raw_map
                except Exception as ex:
                    logger.warning(f"Erro ao parsear mapeamento de forms da loja '{loja_alvo}': {ex}")
    except Exception as e:
        logger.warning(f"Erro ao obter configuracoes de forms por loja: {e}")

    url = _normalizar_url_form_response(url) or _normalizar_url_form_response(URL_FORMS)
    if not url:
        return False, f"URL do Google Forms não configurada para a loja '{loja_alvo or 'padrão'}'."
    payload = _montar_payload(dados, loja_alvo, entregador, telefone_entregador, mapping, opcoes)
    chassi  = dados.get("chassi", "?")

    try:
        resp  = requests.post(url, data=payload, headers=_HEADERS, timeout=15)
        texto = resp.text.lower()

        if resp.status_code == 200 and "obrigatório" not in texto and "required" not in texto:
            marcar_forms_enviado(dados["id"])
            registrar_log("FORMS", entrega_id=dados["id"], detalhe=f"Loja: {loja_alvo} | Chassi: {chassi}")
            logger.info(f"Forms enviado com sucesso — chassi {chassi} (loja {loja_alvo})")
            return True, "ok"
        else:
            msg = f"Falha no Forms (HTTP {resp.status_code}) — chassi {chassi}"
            logger.warning(msg + f"\nResposta (primeiros 500 chars): {resp.text[:500]}")
            return False, msg

    except Exception as e:
        msg = f"Erro de rede ao enviar chassi {chassi}: {e}"
        logger.error(msg)
        return False, msg


# ---------------------------------------------------------------------------
# ENVIO EM LOTE
# ---------------------------------------------------------------------------

def enviar_lote(ids: list[int], loja: str = "", entregador: str = "",
                telefone_entregador: str = "", opcoes: dict = None) -> dict:
    """
    Envia múltiplos registros ao Forms com pausa anti-spam de 2s entre envios.

    Retorna
    -------
    dict com chaves:
        sucessos  : int
        erros     : int
        detalhes  : list[dict]   — {id, chassi, ok, msg}
    """
    if not ids:
        return {"sucessos": 0, "erros": 0, "detalhes": []}

    linhas = []
    with get_db_conn() as conn:
        cursor = conn.cursor()
        for i in range(0, len(ids), 500):
            lote = ids[i:i + 500]
            ph = ",".join("?" for _ in lote)
            cursor.execute(f"SELECT * FROM entregas WHERE id IN ({ph})", lote)
            colunas = [d[0] for d in cursor.description]
            linhas.extend(dict(zip(colunas, row)) for row in cursor.fetchall())

    resultado = {"sucessos": 0, "erros": 0, "detalhes": []}
    delay = 1.0 if len(linhas) <= 10 else 0.5

    for i, dados in enumerate(linhas):
        loja_item = (loja or dados.get("loja") or "").strip()
        ok, msg = _enviar_um(dados, loja_item, entregador, telefone_entregador, opcoes)
        resultado["detalhes"].append({
            "id":     dados["id"],
            "chassi": dados.get("chassi", "?"),
            "ok":     ok,
            "msg":    msg,
        })
        if ok:
            resultado["sucessos"] += 1
        else:
            resultado["erros"] += 1

        # Pausa anti-spam entre envios (exceto após o último)
        if i < len(linhas) - 1:
            time.sleep(delay)

    return resultado
