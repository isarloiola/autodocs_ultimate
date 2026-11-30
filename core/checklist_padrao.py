"""
core/checklist_padrao.py — Schema do Documento Padrão Geral, herança por loja e resolução de logo.
"""
from __future__ import annotations

from copy import deepcopy
import json
import os
import re

from core.paths import caminho_seguro, resolver_pasta_arquivos, validar_nome_segmento


DEFAULT_DOC_PADRAO: dict = {
    "versao": "1.0",
    "titulo_documento": "TERMO DE ENTREGA TÉCNICA E VISTORIA DE SAÍDA",
    "subtitulo_documento": "Checklist de Entrega, Termos de Responsabilidade e Assinatura Eletrônica",
    "checklist_grupos": [
        {
            "id": "documentacao",
            "titulo": "1. Documentação e Chaves",
            "itens": [
                {
                    "id": "nota_fiscal",
                    "label": "Nota Fiscal de Compra (Concessionária / Fábrica)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "manuais_garantia",
                    "label": "Manual do Proprietário, Livreto de Garantia e Assistência 24h (impresso ou digital)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "chaves",
                    "label": "Chaves: Principal e Reserva (comandos / presencial e lâmina de emergência)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "doc_emplacamento",
                    "label": "Documentação de Emplacamento conforme opção escolhida (CRLV/Placas ou ATPV, NFs, Decalque e Parafusos)",
                    "padrao_ok": False,
                    "ativo": True,
                    "requer_app": False,
                },
            ],
        },
        {
            "id": "seguranca_exterior",
            "titulo": "2. Itens Obrigatórios, Segurança e Exterior",
            "itens": [
                {
                    "id": "estepe_ferramentas",
                    "label": "Estepe (ou Kit Reparo), Macaco, Chave de Roda, Triângulo de Segurança e Funil/Reboque",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "rodas_parafusos",
                    "label": "Rodas (Liga-Leve / Calotas) e Parafusos de Segurança",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "pintura_lataria",
                    "label": "Pintura, Lataria, Vidros e Lanternas conferidos (sem riscos ou avarias)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "lavagem_conservacao",
                    "label": "Lavagem, Higienização e Conservação Geral (externa e interna)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "antena",
                    "label": "Antena (Tubarão / Removível / Integrada)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "motor_bateria",
                    "label": "Compartimento do Motor, Fluidos e Bateria Original verificados",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "bateria_ev_hibrido",
                    "label": "Veículo Híbrido / Elétrico entregue com bateria carregada",
                    "padrao_ok": False,
                    "ativo": True,
                    "requer_app": False,
                },
            ],
        },
        {
            "id": "interior_tecnologia",
            "titulo": "3. Interior, Tecnologia e Acessórios",
            "itens": [
                {
                    "id": "tapetes",
                    "label": "Tapetes instalados",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "multimidia",
                    "label": "Central Multimídia / Rádio / Câmera de Ré / Conectividade (CarPlay / Android Auto / Bluetooth) demonstrados",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "comandos_internos",
                    "label": "Painel, Ar-Condicionado, Vidros, Travas, Retrovisores, Faróis, Limpadores e Bancos demonstrados",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "combustivel",
                    "label": "Orientação de Combustível / Abastecimento (Flex / Diesel S10 / Etiqueta Inmetro)",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "acessorios_instalados",
                    "label": "Acessórios contratados conferidos e instalados (Insulfilm, Protetor de Cárter, Calhas, Frisos, Capota, etc.)",
                    "padrao_ok": False,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "estetica",
                    "label": "Serviços de Estética realizados (quando contratados)",
                    "padrao_ok": False,
                    "ativo": True,
                    "requer_app": False,
                },
            ],
        },
        {
            "id": "garantia_posvenda",
            "titulo": "4. Garantia, Pós-Venda e Conectividade",
            "itens": [
                {
                    "id": "orientacao_revisoes",
                    "label": "Orientação sobre Plano de Revisões, Garantia de Fábrica e itens de desgaste / uso severo",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "pos_venda_24h",
                    "label": "Apresentação do Pós-Venda, Agendamento de Serviços e Assistência 24h",
                    "padrao_ok": True,
                    "ativo": True,
                    "requer_app": False,
                },
                {
                    "id": "app_conectado",
                    "label": "Aplicativo Conectado ({{ app_name }}) apresentado / demonstrado",
                    "padrao_ok": False,
                    "ativo": True,
                    "requer_app": True,
                },
            ],
        },
    ],
    "pesquisa_notas": [
        {
            "id": "satisfacao_concessionaria",
            "label": "Satisfação com a concessionária",
            "escala_max": 10,
            "ativo": True,
        },
        {
            "id": "satisfacao_vendedor",
            "label": "Satisfação com o(a) vendedor(a)",
            "escala_max": 10,
            "ativo": True,
        },
        {
            "id": "satisfacao_entregador",
            "label": "Satisfação com o(a) entregador(a)",
            "escala_max": 10,
            "ativo": True,
        },
        {
            "id": "recomendacao_nps",
            "label": "Probabilidade de recomendar a concessionária a amigos/familiares",
            "escala_max": 10,
            "ativo": True,
        },
    ],
    "pesquisa_perguntas": [
        {"id": "teste_drive", "label": "Foi oferecido Test Drive?", "ativo": True},
        {"id": "oferecido_acessorios", "label": "Foram oferecidos Acessórios?", "ativo": True},
        {"id": "oferecido_seguro", "label": "Foi oferecido Seguro?", "ativo": True},
        {"id": "explicacao_manuais", "label": "Recebeu explicações sobre Manuais e Garantia?", "ativo": True},
    ],
    "clausulas": {
        "emplacamento_opcoes": {
            "emplacado": "Retiro o veículo devidamente emplacado (CRLV / documentação de circulação conferida).",
            "conta_propria": (
                "Farei o emplacamento por conta própria. Recebi toda a documentação necessária "
                "(ATPV, Nota Fiscal da Concessionária, Nota Fiscal da Fabricante, decalque do chassi "
                "e kit de parafusos para as placas)."
            ),
            "voltara": "Voltarei posteriormente à concessionária com o veículo para que seja devidamente emplacado.",
        },
        "emplacamento_aviso_ctb": (
            "Estou ciente de que a circulação do veículo sem placa é considerada infração GRAVÍSSIMA, "
            "sujeita a multa no valor de R$ 293,47, 7 pontos na CNH, apreensão e remoção do veículo. "
            "Caso o veículo já possua placas e documentação emitidos pelo DETRAN, o condutor poderá "
            "responder nos termos da Lei. Pelo exposto, isento a concessionária de responsabilidade "
            "pela retirada sem emplacamento."
        ),
        "declaracao_recebimento": (
            "Declaro ter vistoriado e recebido o veículo descrito neste termo, conforme a Nota Fiscal de venda "
            "e seus respectivos opcionais/acessórios, em perfeitas condições de uso, funcionamento e aparência, "
            "ciente de que não serão aceitas reclamações posteriores referentes a avarias ou danos ocasionados "
            "fora da garantia ou por mau uso."
        ),
        "clausula_revisao_padrao": (
            "Declaro estar ciente do cronograma de revisões e manutenções programadas descrito no Manual de Garantia "
            "do fabricante, devendo ser cumprido rigorosamente dentro dos prazos e quilometragens em concessionária "
            "autorizada sob pena de perda da garantia."
        ),
        "clausula_lgpd": (
            "Declaro estar ciente e concordar com o tratamento dos meus dados pessoais pela concessionária e "
            "montadora para fins de entrega, garantia, conectividade e pós-venda, em conformidade com a "
            "Lei nº 13.709/2018 (LGPD)."
        ),
        "texto_uso_imagem": (
            "Autorizo a utilização gratuita de minha imagem e/ou vídeo do momento da entrega do veículo "
            "para fins de divulgação institucional e redes sociais da concessionária."
        ),
    },
}

_SLUG_RE = re.compile(r"[^a-z0-9_]+")


def _sanitizar_slug(valor: str, fallback: str) -> str:
    txt = str(valor or "").strip().lower()
    txt = re.sub(r"[áàâã]", "a", txt)
    txt = re.sub(r"[éèê]", "e", txt)
    txt = re.sub(r"[íìî]", "i", txt)
    txt = re.sub(r"[óòôõ]", "o", txt)
    txt = re.sub(r"[úùû]", "u", txt)
    txt = txt.replace("ç", "c")
    slug = _SLUG_RE.sub("_", txt).strip("_")[:64]
    return slug or fallback


def validar_schema_doc_padrao(payload: dict) -> tuple[bool, str, dict]:
    """Valida e normaliza o schema editável do Documento Padrão (global ou override de loja)."""
    if not isinstance(payload, dict):
        return False, "Payload inválido para documento padrão.", {}

    base = deepcopy(DEFAULT_DOC_PADRAO)
    titulo = str(payload.get("titulo_documento") or base["titulo_documento"]).strip()[:160]
    subtitulo = str(payload.get("subtitulo_documento") or base["subtitulo_documento"]).strip()[:240]
    if not titulo:
        return False, "Informe o título do documento.", {}

    grupos_in = payload.get("checklist_grupos")
    if not isinstance(grupos_in, list) or not grupos_in:
        return False, "Informe ao menos um grupo no checklist.", {}
    if len(grupos_in) > 12:
        return False, "Máximo de 12 grupos no checklist.", {}

    grupos_out: list[dict] = []
    grupos_ids_vistos: set[str] = set()
    itens_ids_vistos: set[str] = set()

    for gi, grp in enumerate(grupos_in):
        if not isinstance(grp, dict):
            return False, "Grupo de checklist inválido.", {}
        g_titulo = str(grp.get("titulo") or "").strip()[:140]
        if not g_titulo:
            return False, f"Informe o título do grupo #{gi + 1}.", {}
        g_id = _sanitizar_slug(grp.get("id") or g_titulo, f"grupo_{gi + 1}")
        while g_id in grupos_ids_vistos:
            g_id = f"{g_id}_{gi + 1}"
        grupos_ids_vistos.add(g_id)

        itens_in = grp.get("itens")
        if not isinstance(itens_in, list):
            return False, f"Lista de itens inválida no grupo '{g_titulo}'.", {}
        if len(itens_in) > 25:
            return False, f"Máximo de 25 itens no grupo '{g_titulo}'.", {}

        itens_out: list[dict] = []
        for ii, it in enumerate(itens_in):
            if not isinstance(it, dict):
                return False, f"Item inválido no grupo '{g_titulo}'.", {}
            label = str(it.get("label") or "").strip()[:260]
            if not label:
                return False, f"Informe a descrição de todos os itens do grupo '{g_titulo}'.", {}
            it_id = _sanitizar_slug(it.get("id") or label, f"{g_id}_item_{ii + 1}")
            while it_id in itens_ids_vistos:
                it_id = f"{it_id}_{ii + 1}"
            itens_ids_vistos.add(it_id)
            itens_out.append({
                "id": it_id,
                "label": label,
                "padrao_ok": bool(it.get("padrao_ok", False)),
                "ativo": bool(it.get("ativo", True)),
                "requer_app": bool(it.get("requer_app", False)),
            })

        grupos_out.append({"id": g_id, "titulo": g_titulo, "itens": itens_out})

    notas_in = payload.get("pesquisa_notas")
    if not isinstance(notas_in, list):
        notas_in = base["pesquisa_notas"]
    if len(notas_in) > 15:
        return False, "Máximo de 15 notas na pesquisa.", {}
    notas_out: list[dict] = []
    notas_ids_vistos: set[str] = set()
    for ni, nota in enumerate(notas_in):
        if not isinstance(nota, dict):
            return False, "Item de nota da pesquisa inválido.", {}
        label = str(nota.get("label") or "").strip()[:200]
        if not label:
            return False, f"Informe o rótulo da nota #{ni + 1} da pesquisa.", {}
        nid = _sanitizar_slug(nota.get("id") or label, f"nota_{ni + 1}")
        while nid in notas_ids_vistos:
            nid = f"{nid}_{ni + 1}"
        notas_ids_vistos.add(nid)
        try:
            escala_max = int(nota.get("escala_max", 10))
        except (TypeError, ValueError):
            escala_max = 10
        if escala_max not in (5, 10):
            escala_max = 10
        notas_out.append({
            "id": nid,
            "label": label,
            "escala_max": escala_max,
            "ativo": bool(nota.get("ativo", True)),
        })

    pergs_in = payload.get("pesquisa_perguntas")
    if not isinstance(pergs_in, list):
        pergs_in = base["pesquisa_perguntas"]
    if len(pergs_in) > 15:
        return False, "Máximo de 15 perguntas na pesquisa.", {}
    pergs_out: list[dict] = []
    pergs_ids_vistos: set[str] = set()
    for pi, perg in enumerate(pergs_in):
        if not isinstance(perg, dict):
            return False, "Pergunta de pesquisa inválida.", {}
        label = str(perg.get("label") or "").strip()[:220]
        if not label:
            return False, f"Informe o texto da pergunta #{pi + 1} da pesquisa.", {}
        pid = _sanitizar_slug(perg.get("id") or label, f"pergunta_{pi + 1}")
        while pid in pergs_ids_vistos:
            pid = f"{pid}_{pi + 1}"
        pergs_ids_vistos.add(pid)
        pergs_out.append({
            "id": pid,
            "label": label,
            "ativo": bool(perg.get("ativo", True)),
        })

    claus_in = payload.get("clausulas") if isinstance(payload.get("clausulas"), dict) else {}
    claus_base = base["clausulas"]
    emp_in = claus_in.get("emplacamento_opcoes") if isinstance(claus_in.get("emplacamento_opcoes"), dict) else {}
    emp_base = claus_base["emplacamento_opcoes"]

    clausulas_out = {
        "emplacamento_opcoes": {
            "emplacado": str(emp_in.get("emplacado") or emp_base["emplacado"]).strip()[:600],
            "conta_propria": str(emp_in.get("conta_propria") or emp_base["conta_propria"]).strip()[:600],
            "voltara": str(emp_in.get("voltara") or emp_base["voltara"]).strip()[:600],
        },
        "emplacamento_aviso_ctb": str(claus_in.get("emplacamento_aviso_ctb") or claus_base["emplacamento_aviso_ctb"]).strip()[:1500],
        "declaracao_recebimento": str(claus_in.get("declaracao_recebimento") or claus_base["declaracao_recebimento"]).strip()[:1500],
        "clausula_revisao_padrao": str(claus_in.get("clausula_revisao_padrao") or claus_base["clausula_revisao_padrao"]).strip()[:1500],
        "clausula_lgpd": str(claus_in.get("clausula_lgpd") or claus_base["clausula_lgpd"]).strip()[:1500],
        "texto_uso_imagem": str(claus_in.get("texto_uso_imagem") or claus_base["texto_uso_imagem"]).strip()[:1000],
    }

    return True, "OK", {
        "versao": str(payload.get("versao") or base["versao"])[:20],
        "titulo_documento": titulo,
        "subtitulo_documento": subtitulo,
        "checklist_grupos": grupos_out,
        "pesquisa_notas": notas_out,
        "pesquisa_perguntas": pergs_out,
        "clausulas": clausulas_out,
    }


def obter_doc_padrao_global() -> dict:
    """Lê o Template Padrão Geral em config.db, com fallback seguro para DEFAULT_DOC_PADRAO."""
    from services.database import get_config
    raw = get_config("doc_padrao_global", "")
    if not raw:
        return deepcopy(DEFAULT_DOC_PADRAO)
    try:
        parsed = json.loads(raw)
        ok, _, norm = validar_schema_doc_padrao(parsed)
        if ok:
            return norm
    except Exception:
        pass
    return deepcopy(DEFAULT_DOC_PADRAO)


def salvar_doc_padrao_global(payload: dict) -> dict:
    """Valida e persiste o Template Padrão Geral em config.db."""
    from services.database import set_config
    ok, msg, norm = validar_schema_doc_padrao(payload)
    if not ok:
        raise ValueError(msg)
    set_config("doc_padrao_global", json.dumps(norm, ensure_ascii=False))
    return norm


def resetar_doc_padrao_global() -> dict:
    """Restaura o Template Padrão Geral para os valores originais de fábrica."""
    from services.database import set_config
    padrao = deepcopy(DEFAULT_DOC_PADRAO)
    set_config("doc_padrao_global", json.dumps(padrao, ensure_ascii=False))
    return padrao


def resolver_pasta_loja_existente(loja: str) -> str | None:
    """Resolve a pasta física da loja (case-insensitive) dentro de PASTA_ARQUIVOS."""
    if not loja or not validar_nome_segmento(loja):
        return None
    base = resolver_pasta_arquivos()
    if not os.path.isdir(base):
        return None
    cand = caminho_seguro(base, loja)
    if cand and os.path.isdir(cand):
        return cand
    alvo = loja.strip().upper()
    try:
        with os.scandir(base) as it:
            for entry in it:
                if entry.is_dir() and entry.name.strip().upper() == alvo:
                    return caminho_seguro(base, entry.name)
    except OSError:
        pass
    return None


def _buscar_cfg_loja(loja: str) -> dict:
    """Obtém a config da loja de carregar_configs_lojas() de forma case-insensitive."""
    from services.database import carregar_configs_lojas
    loja_up = (loja or "").strip().upper()
    if not loja_up:
        return {}
    configs = carregar_configs_lojas() or {}
    if isinstance(configs, dict):
        if isinstance(configs.get(loja_up), dict):
            return dict(configs[loja_up])
        for k, v in configs.items():
            if str(k).strip().upper() == loja_up and isinstance(v, dict):
                return dict(v)
    return {}


def resolver_logo_loja_path(loja: str) -> str | None:
    """Retorna o caminho absoluto validado da imagem de logo da loja, ou None se não existir."""
    pasta = resolver_pasta_loja_existente(loja)
    if not pasta:
        return None
    cfg = _buscar_cfg_loja(loja)
    nome_logo = str(cfg.get("logo_arquivo") or "logo.png").strip()
    if not validar_nome_segmento(nome_logo):
        nome_logo = "logo.png"
    caminho = caminho_seguro(pasta, nome_logo)
    if caminho and os.path.isfile(caminho):
        return caminho
    fallback = caminho_seguro(pasta, "logo.png")
    if fallback and os.path.isfile(fallback):
        return fallback
    return None


def _aplicar_app_placeholder(texto: str, app_name: str) -> str:
    return re.sub(r"\{\{\s*app_name\s*\}\}", app_name or "App da Marca", texto or "")


PRESETS_REVISAO: list[dict] = [
    {
        "id": "10k_12m",
        "label": "10.000 km ou 12 meses",
        "texto": (
            "Declaro estar ciente de que a 1ª revisão será feita a cada 10.000 km ou 12 meses, "
            "o que ocorrer primeiro. Deixar de seguir o cronograma de manutenção invalida a garantia do veículo."
        ),
    },
    {
        "id": "10k_12m_severo",
        "label": "10.000 km ou 12 meses (6 meses uso severo)",
        "texto": (
            "Declaro estar ciente do plano de manutenção a cada 10.000 km ou 12 meses "
            "(ou 6 meses em condição de uso severo), o que ocorrer primeiro, conforme Manual de Garantia."
        ),
    },
    {
        "id": "12k_12m",
        "label": "12.000 km ou 12 meses",
        "texto": (
            "Declaro estar ciente de que a 1ª revisão será feita aos 12.000 km ou 12 meses, "
            "o que ocorrer primeiro, conforme Manual de Garantia do fabricante."
        ),
    },
    {
        "id": "16k_12m_inteligente",
        "label": "16.000 km, 12 meses ou Revisão Inteligente",
        "texto": (
            "Declaro estar ciente de que a 1ª revisão será feita a cada 16.000 km, ou a cada 12 meses, "
            "ou a cada aviso da Revisão Inteligente no painel do veículo, o que ocorrer PRIMEIRO. "
            "Deixar de seguir o cronograma invalida a garantia do veículo."
        ),
    },
    {
        "id": "20k_12m",
        "label": "20.000 km ou 12 meses",
        "texto": (
            "Declaro estar ciente de que a 1ª revisão será feita a cada 20.000 km, ou a cada 12 meses, "
            "ou conforme aviso da Revisão Inteligente no painel, o que ocorrer PRIMEIRO."
        ),
    },
    {
        "id": "5k_6m",
        "label": "5.000 km ou 6 meses (±1.000 km / ±30 dias)",
        "texto": (
            "Declaro estar ciente de que as revisões programadas devem ser realizadas dentro dos prazos do "
            "Manual de Garantia (1ª revisão em 5.000 km com tolerância de ±1.000 km ou 6 meses com tolerância "
            "de ±30 dias), sob pena de perda da garantia."
        ),
    },
]


def _normalizar_regras_modelos(raw) -> dict[str, str]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in raw.items():
        ku = str(k or "").strip().upper()
        vu = str(v or "").strip()
        if ku and vu:
            out[ku] = vu[:1500]
    return out


def resolver_regra_revisao(
    loja: str,
    veiculo: str = "",
    cfg_loja: dict | None = None,
    clausula_global: str = "",
) -> tuple[str, str]:
    """
    Resolve a regra de revisão/garantia em 3 níveis:
    1) Exceção por modelo dentro da loja ('modelo')
    2) Regra padrão da loja ('loja')
    3) Fallback do Template Geral ('global')
    Retorna (texto, origem).
    """
    cfg = cfg_loja if isinstance(cfg_loja, dict) else _buscar_cfg_loja(loja)
    modelos_map = _normalizar_regras_modelos(cfg.get("regras_revisao_modelos"))
    veic_up = (veiculo or "").strip().upper()

    if veic_up and modelos_map:
        if veic_up in modelos_map:
            return modelos_map[veic_up], "modelo"
        for k in sorted(modelos_map.keys(), key=len, reverse=True):
            if k in veic_up or veic_up in k:
                return modelos_map[k], "modelo"

    regra_loja = str(cfg.get("regra_revisao") or "").strip()
    if regra_loja:
        return regra_loja, "loja"

    fallback = str(clausula_global or "").strip() or DEFAULT_DOC_PADRAO["clausulas"]["clausula_revisao_padrao"]
    return fallback, "global"


def resolver_config_loja_documento(loja: str, veiculo: str = "") -> dict:
    """
    Resolve a configuração efetiva de Documento Padrão para uma loja (e veículo opcional):
    combina Template Geral + Override da Loja (se houver) + Logo + App condicional +
    Cláusula de Revisão em 3 níveis (modelo -> loja -> global).
    """
    loja_up = (loja or "").strip().upper()
    cfg = _buscar_cfg_loja(loja_up)
    doc_global = obter_doc_padrao_global()

    raw_override = cfg.get("doc_padrao_override")
    usa_override = False
    schema_bruto = doc_global
    if isinstance(raw_override, dict) and raw_override:
        ok, _, norm_override = validar_schema_doc_padrao(raw_override)
        if ok:
            usa_override = True
            schema_bruto = norm_override

    app_name = str(cfg.get("app_name") or "").strip()
    if "tem_app" in cfg:
        tem_app_efetivo = bool(cfg.get("tem_app"))
    else:
        tem_app_efetivo = bool(app_name and app_name.lower() != "app cliente")

    app_exib = app_name if (app_name and app_name.lower() != "app cliente") else (app_name or "App da Marca")

    # Filtra apenas grupos/itens ativos e respeita `requer_app`
    grupos_efetivos: list[dict] = []
    for grp in schema_bruto.get("checklist_grupos", []):
        itens_visiveis = []
        for it in grp.get("itens", []):
            if not it.get("ativo", True):
                continue
            if it.get("requer_app") and not tem_app_efetivo:
                continue
            item_copia = dict(it)
            item_copia["label"] = _aplicar_app_placeholder(item_copia.get("label", ""), app_exib)
            itens_visiveis.append(item_copia)
        if itens_visiveis:
            grupos_efetivos.append({
                "id": grp["id"],
                "titulo": grp["titulo"],
                "itens": itens_visiveis,
            })

    notas_efetivas = [dict(n) for n in schema_bruto.get("pesquisa_notas", []) if n.get("ativo", True)]
    perguntas_efetivas = [dict(p) for p in schema_bruto.get("pesquisa_perguntas", []) if p.get("ativo", True)]

    clausulas = deepcopy(schema_bruto.get("clausulas", DEFAULT_DOC_PADRAO["clausulas"]))
    regra_revisao_loja = str(cfg.get("regra_revisao") or "").strip()
    regras_modelos = _normalizar_regras_modelos(cfg.get("regras_revisao_modelos"))
    regra_revisao_efetiva, regra_revisao_origem = resolver_regra_revisao(
        loja_up,
        veiculo=veiculo,
        cfg_loja=cfg,
        clausula_global=clausulas.get("clausula_revisao_padrao", ""),
    )

    logo_path = resolver_logo_loja_path(loja_up)

    return {
        "loja": loja_up,
        "nome_exibicao_doc": str(cfg.get("nome_exibicao_doc") or "").strip() or loja_up or "Concessionária",
        "cnpj": str(cfg.get("cnpj") or "").strip(),
        "cidade_doc": str(cfg.get("cidade_doc") or "").strip() or "Rio de Janeiro",
        "telefone_posvenda": str(cfg.get("telefone_posvenda") or "").strip(),
        "app_name": app_exib if tem_app_efetivo else "",
        "tem_app_efetivo": tem_app_efetivo,
        "regra_revisao": regra_revisao_loja,
        "regras_revisao_modelos": regras_modelos,
        "regra_revisao_efetiva": regra_revisao_efetiva,
        "regra_revisao_origem": regra_revisao_origem,
        "presets_revisao": PRESETS_REVISAO,
        "exibir_pesquisa_entrega": bool(cfg.get("exibir_pesquisa_entrega", True)),
        "tem_logo": bool(logo_path),
        "logo_path": logo_path,
        "usa_override": usa_override,
        "titulo_documento": schema_bruto.get("titulo_documento", DEFAULT_DOC_PADRAO["titulo_documento"]),
        "subtitulo_documento": schema_bruto.get("subtitulo_documento", DEFAULT_DOC_PADRAO["subtitulo_documento"]),
        "checklist_grupos": grupos_efetivos,
        "pesquisa_notas": notas_efetivas,
        "pesquisa_perguntas": perguntas_efetivas,
        "clausulas": clausulas,
        "raw_efetivo": schema_bruto,
    }
