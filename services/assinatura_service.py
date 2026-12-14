"""
services/assinatura_service.py — Validação de assinatura PNG, preview PDF, termo imutável,
complemento posterior e dossiê completo.
"""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import io
import logging
import os
import secrets

from pypdf import PdfReader, PdfWriter
from PIL import Image

from core.checklist_padrao import resolver_config_loja_documento
from core.libreoffice import converter_bytes_para_pdf
from core.paths import caminho_seguro, resolver_pasta_assinaturas, sanitizar_nome_arquivo
from services.database import (
    listar_documentos_assinados,
    obter_assinatura_usuario,
    obter_entrega_digital,
    registrar_documento_assinado,
    registrar_log,
    salvar_assinatura_usuario,
    salvar_entrega_digital,
)
from services.documento_padrao import (
    construir_docx_complemento_posterior,
    construir_docx_termo_entrega,
)
from services.word_generator import preparar_dados_word, preencher_template

logger = logging.getLogger("autodocs.assinaturas")

_MAX_ASSINATURA_BYTES = 1_500_000
_MIN_PIXELS_TRACO = 60


def _decodificar_data_url_png(b64_ou_data_url: str, max_bytes: int = _MAX_ASSINATURA_BYTES) -> bytes:
    raw_str = str(b64_ou_data_url or "").strip()
    if not raw_str:
        raise ValueError("Assinatura não enviada.")
    if raw_str.startswith("data:"):
        if "," not in raw_str:
            raise ValueError("Formato de assinatura inválido.")
        header, b64_part = raw_str.split(",", 1)
        if "image/" not in header.lower():
            raise ValueError("Tipo de mídia de assinatura inválido.")
    else:
        b64_part = raw_str

    if len(b64_part) > int(max_bytes * 1.45):
        raise ValueError("Imagem de assinatura excede o tamanho permitido.")

    try:
        raw_bytes = base64.b64decode(b64_part, validate=True)
    except Exception:
        raise ValueError("Dados base64 de assinatura inválidos.")

    if not raw_bytes or len(raw_bytes) > max_bytes:
        raise ValueError("Assinatura vazia ou acima do limite permitido.")
    return raw_bytes


def validar_e_limpar_assinatura_png(b64_ou_data_url: str) -> bytes:
    """
    Decodifica assinatura PNG do canvas, valida que há traço real (não em branco),
    recorta margens vazias preservando padding e retorna PNG normalizado.
    """
    raw_bytes = _decodificar_data_url_png(b64_ou_data_url)
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            if (img.format or "").upper() not in ("PNG", "WEBP", "JPEG"):
                raise ValueError("Formato de imagem de assinatura não suportado.")
            rgba = img.convert("RGBA")
    except ValueError:
        raise
    except Exception:
        raise ValueError("Não foi possível ler a imagem da assinatura.")

    w, h = rgba.size
    if w < 20 or h < 20 or w > 4000 or h > 2500:
        raise ValueError("Dimensões de assinatura inválidas.")

    pixels = rgba.load()
    xs: list[int] = []
    ys: list[int] = []
    drawn_count = 0
    for y in range(h):
        for x in range(w):
            r, g, b, a = pixels[x, y]
            # Considera traço qualquer pixel visível que não seja branco puro de fundo
            if a > 25 and (r < 245 or g < 245 or b < 245):
                drawn_count += 1
                xs.append(x)
                ys.append(y)

    if drawn_count < _MIN_PIXELS_TRACO or not xs:
        raise ValueError("A assinatura do cliente está em branco. Por favor, assine no quadro antes de finalizar.")

    pad = 12
    x0 = max(0, min(xs) - pad)
    y0 = max(0, min(ys) - pad)
    x1 = min(w, max(xs) + pad + 1)
    y1 = min(h, max(ys) + pad + 1)
    recorte = rgba.crop((x0, y0, x1, y1))
    recorte.thumbnail((900, 340), Image.Resampling.LANCZOS)

    out = io.BytesIO()
    recorte.save(out, format="PNG", optimize=True)
    return out.getvalue()


def gerar_protocolo(entrega_id: int, prefixo: str = "ED") -> str:
    """Gera protocolo único legível para o documento digital."""
    data_str = datetime.now().strftime("%Y%m%d")
    rnd = secrets.token_hex(3).upper()
    return f"{prefixo}-{data_str}-{int(entrega_id):04d}-{rnd}"


def renderizar_preview_paginas_png(pdf_bytes: bytes, max_paginas: int = 12) -> list[str]:
    """Renderiza cada página do PDF como data URL PNG usando pypdfium2 (funciona em iOS/Android)."""
    import pypdfium2 as pdfium

    paginas: list[str] = []
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        total = min(len(doc), max_paginas)
        for idx in range(total):
            page = doc[idx]
            try:
                bitmap = page.render(scale=1.55)
                pil_img = bitmap.to_pil()
                buf = io.BytesIO()
                pil_img.save(buf, format="PNG", optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                paginas.append(f"data:image/png;base64,{b64}")
            finally:
                page.close()
    finally:
        doc.close()
    return paginas


def _mesclar_pdfs(lista_pdf_bytes: list[bytes]) -> bytes:
    writer = PdfWriter()
    for pdf_bytes in lista_pdf_bytes:
        if not pdf_bytes:
            continue
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for page in reader.pages:
            writer.add_page(page)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _salvar_pdf_permanente(loja: str, protocolo: str, pdf_bytes: bytes) -> tuple[str, str]:
    """Persiste o PDF em data/assinaturas/<LOJA>/<ANO>/<MES>/<protocolo>.pdf e retorna (rel_path, sha256)."""
    base_dir = resolver_pasta_assinaturas()
    agora = datetime.now()
    loja_dir = sanitizar_nome_arquivo((loja or "GERAL").strip().upper(), "GERAL")
    rel_dir = os.path.join(loja_dir, agora.strftime("%Y"), agora.strftime("%m"))
    abs_dir = caminho_seguro(base_dir, rel_dir)
    if abs_dir is None:
        raise ValueError("Caminho de armazenamento inválido.")
    os.makedirs(abs_dir, exist_ok=True)

    nome_arq = f"{sanitizar_nome_arquivo(protocolo, 'DOC')}.pdf"
    abs_file = caminho_seguro(abs_dir, nome_arq)
    if abs_file is None:
        raise ValueError("Nome de arquivo de protocolo inválido.")

    with open(abs_file, "wb") as f:
        f.write(pdf_bytes)

    sha256_hex = hashlib.sha256(pdf_bytes).hexdigest()
    rel_path = os.path.relpath(abs_file, base_dir)
    return rel_path, sha256_hex


def ler_pdf_permanente(rel_path: str) -> bytes | None:
    """Lê com segurança um PDF armazenado em ASSINATURAS_DIR."""
    base_dir = resolver_pasta_assinaturas()
    abs_file = caminho_seguro(base_dir, rel_path)
    if abs_file is None or not os.path.isfile(abs_file):
        return None
    with open(abs_file, "rb") as f:
        return f.read()


def _emplacamento_default(dados_entrega: dict, existente: dict | None) -> str:
    if existente and existente.get("emplacamento_opcao"):
        return str(existente["emplacamento_opcao"])
    return "emplacado" if dados_entrega.get("emplacamento") else "conta_propria"


def _normalizar_checklist_respostas(raw: dict | None, config_loja: dict) -> dict[str, str]:
    valid_ids = {
        it["id"]
        for grp in config_loja.get("checklist_grupos", [])
        for it in grp.get("itens", [])
    }
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        if k not in valid_ids:
            continue
        val_up = str(v or "").strip().upper()
        if val_up in ("SIM", "S", "OK"):
            out[k] = "SIM"
        elif val_up in ("NAO", "NÃO", "N"):
            out[k] = "NAO"
        elif val_up in ("NA", "N/A"):
            out[k] = "NA"
    return out


def _normalizar_pesquisa_respostas(raw: dict | None, config_loja: dict) -> dict:
    if not isinstance(raw, dict):
        return {"notas": {}, "perguntas": {}, "comentario": ""}
    notas_cfg = {n["id"]: int(n.get("escala_max", 10)) for n in config_loja.get("pesquisa_notas", [])}
    pergs_ids = {p["id"] for p in config_loja.get("pesquisa_perguntas", [])}

    notas_out: dict[str, int] = {}
    raw_notas = raw.get("notas") if isinstance(raw.get("notas"), dict) else {}
    for k, v in raw_notas.items():
        if k not in notas_cfg or v in (None, ""):
            continue
        try:
            num = int(v)
        except (TypeError, ValueError):
            continue
        escala = notas_cfg[k]
        if 1 <= num <= escala:
            notas_out[k] = num

    pergs_out: dict[str, str] = {}
    raw_pergs = raw.get("perguntas") if isinstance(raw.get("perguntas"), dict) else {}
    for k, v in raw_pergs.items():
        if k not in pergs_ids:
            continue
        val_up = str(v or "").strip().upper()
        if val_up in ("SIM", "S"):
            pergs_out[k] = "SIM"
        elif val_up in ("NAO", "NÃO", "N"):
            pergs_out[k] = "NAO"

    comentario = str(raw.get("comentario") or "").strip()[:1000]
    return {"notas": notas_out, "perguntas": pergs_out, "comentario": comentario}


def _resolver_assinatura_entregador_opcional(payload: dict, user: dict) -> bytes | None:
    b64_ent = str(payload.get("assinatura_entregador") or "").strip()
    if b64_ent:
        return validar_e_limpar_assinatura_png(b64_ent)
    if payload.get("usar_assinatura_salva", True) and user.get("id"):
        salva = obter_assinatura_usuario(int(user["id"]))
        if salva:
            try:
                return _decodificar_data_url_png(salva)
            except ValueError:
                return None
    return None


def _gerar_pdfs_templates_extras(
    dados_entrega: dict,
    estado_digital: dict,
    config_loja: dict,
    auditoria: dict,
    templates_extras: list[str],
    ass_cli_png: bytes | None,
    ass_ent_png: bytes | None,
) -> list[bytes]:
    """Preenche templates extras selecionados na pasta do veículo e converte cada um para PDF."""
    if not templates_extras:
        return []
    from blueprints.docs_bp import _encontrar_template

    emp_op = estado_digital.get("emplacamento_opcao") or ""
    app_st = estado_digital.get("app_status") or ""
    agora_dt = str(auditoria.get("assinado_em") or "")
    data_ass, _, hora_ass = agora_dt.partition(" ")

    extras_ctx = {
        "loja_nome": config_loja.get("nome_exibicao_doc") or dados_entrega.get("loja") or "",
        "loja_cnpj": config_loja.get("cnpj") or "",
        "loja_cidade": config_loja.get("cidade_doc") or "",
        "app_name": config_loja.get("app_name") or "",
        "regra_revisao": estado_digital.get("regra_revisao_texto") or config_loja.get("regra_revisao_efetiva") or "",
        "entregador": auditoria.get("entregador") or "",
        "km_entrega": estado_digital.get("km_entrega") or "0",
        "data_assinatura": data_ass,
        "hora_assinatura": hora_ass,
        "protocolo_assinatura": auditoria.get("protocolo") or "",
        "chk_emplacado": "X" if emp_op == "emplacado" else " ",
        "chk_empl_proprio": "X" if emp_op == "conta_propria" else " ",
        "chk_empl_voltar": "X" if emp_op == "voltara" else " ",
        "chk_app_aceito": "X" if app_st == "ativado" else " ",
        "chk_app_dispensado": "X" if app_st == "dispensado" else " ",
    }
    tags = preparar_dados_word(dados_entrega, extras=extras_ctx)

    imagens: dict[str, bytes] = {}
    if config_loja.get("logo_path") and os.path.isfile(config_loja["logo_path"]):
        with open(config_loja["logo_path"], "rb") as f:
            imagens["logo_loja"] = f.read()
    if ass_cli_png:
        imagens["assinatura_cliente"] = ass_cli_png
    if ass_ent_png:
        imagens["assinatura_entregador"] = ass_ent_png

    loja = dados_entrega.get("loja") or ""
    veiculo = dados_entrega.get("veiculo") or ""
    pdfs: list[bytes] = []
    for nome_tmpl in templates_extras:
        caminho = _encontrar_template(veiculo, loja, str(nome_tmpl))
        if not caminho:
            continue
        ext = os.path.splitext(caminho)[1].lower() or ".docx"
        doc = preencher_template(caminho, tags, imagens=imagens)
        buf = io.BytesIO()
        doc.save(buf)
        pdf_bytes = converter_bytes_para_pdf(
            buf.getvalue(),
            extensao=ext,
            nome_base=f"extra_{dados_entrega['id']}_{os.path.splitext(nome_tmpl)[0]}",
        )
        pdfs.append(pdf_bytes)
    return pdfs


def _normalizar_estado_rascunho_ou_envio(
    dados_entrega: dict,
    config_loja: dict,
    payload: dict,
    existente: dict | None,
    usuario_nome: str,
    momento: str = "entrega",
) -> dict:
    """Normaliza o estado da entrega digital combinando payload atual e estado existente."""
    agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    km = str(payload.get("km_entrega") if "km_entrega" in payload else (existente or {}).get("km_entrega") or "0").strip()[:20] or "0"
    emp_op = str(payload.get("emplacamento_opcao") or _emplacamento_default(dados_entrega, existente)).strip()
    if emp_op not in ("emplacado", "conta_propria", "voltara"):
        emp_op = _emplacamento_default(dados_entrega, existente)

    if config_loja.get("tem_app_efetivo"):
        app_st = str(payload.get("app_status") if "app_status" in payload else (existente or {}).get("app_status") or "").strip()
        if app_st not in ("ativado", "dispensado", "nao_aplica", ""):
            app_st = ""
    else:
        app_st = ""

    rodas = str(payload.get("rodas_tipo") if "rodas_tipo" in payload else (existente or {}).get("rodas_tipo") or "").strip()
    if rodas not in ("liga_leve", "calotas", ""):
        rodas = ""

    autoriza_img = (
        bool(payload.get("autoriza_imagem"))
        if "autoriza_imagem" in payload
        else (bool(existente.get("autoriza_imagem")) if existente is not None else True)
    )
    ressalvas = str(
        payload.get("ressalvas") if "ressalvas" in payload else (existente or {}).get("ressalvas") or ""
    ).strip()[:2000]
    regra_rev_texto = str(
        payload.get("regra_revisao_texto")
        if "regra_revisao_texto" in payload
        else ((existente or {}).get("regra_revisao_texto") or config_loja.get("regra_revisao_efetiva") or "")
    ).strip()[:1500]

    # Checklist
    pular_chk = bool(payload.get("pular_checklist"))
    if pular_chk:
        chk_status = "pulado"
        chk_dict = (existente or {}).get("checklist") or {}
        chk_em = (existente or {}).get("checklist_preenchido_em") or ""
        chk_por = (existente or {}).get("checklist_preenchido_por") or ""
    elif "checklist" in payload and isinstance(payload.get("checklist"), dict):
        chk_dict = _normalizar_checklist_respostas(payload.get("checklist"), config_loja)
        if chk_dict:
            chk_status = "preenchido_posterior" if momento == "posterior" else "preenchido_entrega"
            chk_em = agora
            chk_por = usuario_nome
        else:
            chk_status = (existente or {}).get("checklist_status") or "pendente"
            chk_em = (existente or {}).get("checklist_preenchido_em") or ""
            chk_por = (existente or {}).get("checklist_preenchido_por") or ""
    else:
        chk_dict = (existente or {}).get("checklist") or {}
        chk_status = (existente or {}).get("checklist_status") or "pendente"
        chk_em = (existente or {}).get("checklist_preenchido_em") or ""
        chk_por = (existente or {}).get("checklist_preenchido_por") or ""

    # Pesquisa
    exibe_pesq = bool(config_loja.get("exibir_pesquisa_entrega", True))
    if not exibe_pesq:
        pesq_status = "nao_aplicavel"
        pesq_dict = (existente or {}).get("pesquisa") or {}
        pesq_em = (existente or {}).get("pesquisa_preenchida_em") or ""
        pesq_por = (existente or {}).get("pesquisa_preenchida_por") or ""
    elif bool(payload.get("pular_pesquisa")):
        pesq_status = "pulada"
        pesq_dict = (existente or {}).get("pesquisa") or {}
        pesq_em = (existente or {}).get("pesquisa_preenchida_em") or ""
        pesq_por = (existente or {}).get("pesquisa_preenchida_por") or ""
    elif "pesquisa" in payload and isinstance(payload.get("pesquisa"), dict):
        pesq_dict = _normalizar_pesquisa_respostas(payload.get("pesquisa"), config_loja)
        tem_resp = bool(pesq_dict.get("notas") or pesq_dict.get("perguntas") or pesq_dict.get("comentario"))
        if tem_resp:
            pesq_status = "preenchida_posterior" if momento == "posterior" else "preenchida_entrega"
            pesq_em = agora
            pesq_por = usuario_nome
        else:
            pesq_status = (existente or {}).get("pesquisa_status") or "pendente"
            pesq_em = (existente or {}).get("pesquisa_preenchida_em") or ""
            pesq_por = (existente or {}).get("pesquisa_preenchida_por") or ""
    else:
        pesq_dict = (existente or {}).get("pesquisa") or {}
        pesq_status = (existente or {}).get("pesquisa_status") or "pendente"
        pesq_em = (existente or {}).get("pesquisa_preenchida_em") or ""
        pesq_por = (existente or {}).get("pesquisa_preenchida_por") or ""

    return {
        "loja": dados_entrega.get("loja") or "",
        "km_entrega": km,
        "emplacamento_opcao": emp_op,
        "app_status": app_st,
        "rodas_tipo": rodas,
        "autoriza_imagem": autoriza_img,
        "ressalvas": ressalvas,
        "regra_revisao_texto": regra_rev_texto,
        "checklist_status": chk_status,
        "checklist": chk_dict,
        "checklist_preenchido_em": chk_em,
        "checklist_preenchido_por": chk_por,
        "pesquisa_status": pesq_status,
        "pesquisa": pesq_dict,
        "pesquisa_preenchida_em": pesq_em,
        "pesquisa_preenchida_por": pesq_por,
    }


def _resolver_opcoes_pesquisa_doc(config_loja: dict, estado: dict) -> tuple[bool, bool]:
    """
    Retorna `(incluir_pesquisa, pesquisa_em_branco)` para geração do Termo/Checklist:
    sempre que a pesquisa estiver habilitada na loja e ainda não possuir respostas
    (pendente ou pulada), ela é exibida em branco para preenchimento manual.
    """
    if not bool(config_loja.get("exibir_pesquisa_entrega", True)):
        return False, False
    pesq_dict = estado.get("pesquisa") or {}
    pesq_preenchida = bool(
        estado.get("pesquisa_status") in ("preenchida_entrega", "preenchida_posterior")
        and (pesq_dict.get("notas") or pesq_dict.get("perguntas") or pesq_dict.get("comentario"))
    )
    return True, (not pesq_preenchida)


def gerar_preview_termo(dados_entrega: dict, payload: dict, user: dict) -> dict:
    """Gera preview PNG das páginas do termo atual (sem gravar documento assinado)."""
    config_loja = resolver_config_loja_documento(
        dados_entrega.get("loja") or "",
        dados_entrega.get("veiculo") or "",
    )
    existente = obter_entrega_digital(int(dados_entrega["id"]))
    estado = _normalizar_estado_preview(dados_entrega, config_loja, payload, existente, user)

    ass_cli_png = None
    if payload.get("assinatura_cliente"):
        try:
            ass_cli_png = _decodificar_data_url_png(payload["assinatura_cliente"])
        except ValueError:
            ass_cli_png = None
    ass_ent_png = None
    try:
        ass_ent_png = _resolver_assinatura_entregador_opcional(payload, user)
    except ValueError:
        ass_ent_png = None

    auditoria = {
        "protocolo": "PRÉ-VISUALIZAÇÃO",
        "assinado_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "entregador": user.get("nome") or "Entregador",
        "operador": user.get("login") or user.get("nome") or "",
        "ip": "tablet-loja",
    }

    incluir_pesq, pesq_branco = _resolver_opcoes_pesquisa_doc(config_loja, estado)
    docx_bytes = construir_docx_termo_entrega(
        dados_entrega,
        config_loja,
        estado,
        assinatura_cliente_png=ass_cli_png,
        assinatura_entregador_png=ass_ent_png,
        auditoria=auditoria,
        incluir_checklist=(estado["checklist_status"] != "pulado"),
        incluir_pesquisa=incluir_pesq,
        pesquisa_em_branco=pesq_branco,
    )
    pdf_principal = converter_bytes_para_pdf(
        docx_bytes,
        extensao=".docx",
        nome_base=f"preview_{dados_entrega['id']}",
    )

    extras_nomes = payload.get("templates_extras")
    if not isinstance(extras_nomes, list):
        extras_nomes = []
    pdfs_extras = _gerar_pdfs_templates_extras(
        dados_entrega, estado, config_loja, auditoria, extras_nomes, ass_cli_png, ass_ent_png
    )
    pdf_final = _mesclar_pdfs([pdf_principal] + pdfs_extras) if pdfs_extras else pdf_principal
    paginas = renderizar_preview_paginas_png(pdf_final)
    return {"ok": True, "total_paginas": len(paginas), "paginas": paginas}


def _normalizar_estado_preview(dados_entrega, config_loja, payload, existente, user):
    return _normalizar_estado_rascunho_ou_envio(
        dados_entrega,
        config_loja,
        payload,
        existente,
        user.get("nome") or "Entregador",
        momento="entrega",
    )


def salvar_rascunho_digital(dados_entrega: dict, payload: dict, user: dict) -> dict:
    """Salva rascunho de checklist/pesquisa antes da assinatura do cliente."""
    config_loja = resolver_config_loja_documento(
        dados_entrega.get("loja") or "",
        dados_entrega.get("veiculo") or "",
    )
    eid = int(dados_entrega["id"])
    existente = obter_entrega_digital(eid)
    campos = _normalizar_estado_rascunho_ou_envio(
        dados_entrega, config_loja, payload, existente, user.get("nome") or "Entregador", momento="entrega"
    )
    if existente and existente.get("status") in ("assinado_parcial", "completo"):
        campos["status"] = existente["status"]
    else:
        campos["status"] = "rascunho"
    return salvar_entrega_digital(eid, campos)


def _calcular_status_geral(estado: dict, config_loja: dict) -> str:
    chk_ok = estado.get("checklist_status") in ("preenchido_entrega", "preenchido_posterior")
    exibe_pesq = bool(config_loja.get("exibir_pesquisa_entrega", True))
    pesq_ok = (not exibe_pesq) or estado.get("pesquisa_status") in ("preenchida_entrega", "preenchida_posterior")
    return "completo" if (chk_ok and pesq_ok) else "assinado_parcial"


def finalizar_termo_assinado(
    dados_entrega: dict,
    payload: dict,
    user: dict,
    ip_cliente: str = "",
    user_agent: str = "",
) -> dict:
    """
    Valida aceite e assinatura obrigatória do cliente, gera o PDF definitivo
    com o Documento Padrão + templates extras opcionais, salva imutavelmente em disco
    e registra no banco com SHA-256.
    """
    if not payload.get("aceite_cliente"):
        raise ValueError("É obrigatório que o cliente confirme a leitura e aceite o termo antes de assinar.")

    ass_cli_png = validar_e_limpar_assinatura_png(payload.get("assinatura_cliente") or "")
    ass_ent_png = _resolver_assinatura_entregador_opcional(payload, user)

    eid = int(dados_entrega["id"])
    loja = dados_entrega.get("loja") or ""
    config_loja = resolver_config_loja_documento(loja, dados_entrega.get("veiculo") or "")
    existente = obter_entrega_digital(eid)
    docs_atuais = listar_documentos_assinados(eid)
    versao = max([int((existente or {}).get("versao_atual") or 0)] + [int(d.get("versao") or 0) for d in docs_atuais]) + 1

    usuario_nome = user.get("nome") or "Entregador"
    campos = _normalizar_estado_rascunho_ou_envio(
        dados_entrega, config_loja, payload, existente, usuario_nome, momento="entrega"
    )
    campos["versao_atual"] = versao
    campos["status"] = _calcular_status_geral(campos, config_loja)

    if payload.get("salvar_assinatura_entregador") and ass_ent_png and user.get("id"):
        b64_ent = "data:image/png;base64," + base64.b64encode(ass_ent_png).decode("ascii")
        salvar_assinatura_usuario(int(user["id"]), b64_ent)

    estado_salvo = salvar_entrega_digital(eid, campos)

    agora_br = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    protocolo = gerar_protocolo(eid, "ED")
    auditoria = {
        "protocolo": protocolo,
        "assinado_em": agora_br,
        "entregador": usuario_nome,
        "operador": user.get("login") or usuario_nome,
        "ip": ip_cliente or "rede-local",
    }

    incluir_pesq, pesq_branco = _resolver_opcoes_pesquisa_doc(config_loja, estado_salvo)
    docx_bytes = construir_docx_termo_entrega(
        dados_entrega,
        config_loja,
        estado_salvo,
        assinatura_cliente_png=ass_cli_png,
        assinatura_entregador_png=ass_ent_png,
        auditoria=auditoria,
        incluir_checklist=(estado_salvo["checklist_status"] != "pulado"),
        incluir_pesquisa=incluir_pesq,
        pesquisa_em_branco=pesq_branco,
    )
    pdf_principal = converter_bytes_para_pdf(
        docx_bytes,
        extensao=".docx",
        nome_base=f"termo_{eid}_v{versao}",
    )

    extras_nomes = payload.get("templates_extras")
    if not isinstance(extras_nomes, list):
        extras_nomes = []
    pdfs_extras = _gerar_pdfs_templates_extras(
        dados_entrega, estado_salvo, config_loja, auditoria, extras_nomes, ass_cli_png, ass_ent_png
    )
    pdf_final = _mesclar_pdfs([pdf_principal] + pdfs_extras) if pdfs_extras else pdf_principal

    rel_path, sha256_hex = _salvar_pdf_permanente(loja, protocolo, pdf_final)
    doc_id = registrar_documento_assinado({
        "entrega_id": eid,
        "entrega_digital_id": estado_salvo.get("id"),
        "versao": versao,
        "tipo": "termo_assinado",
        "loja": loja,
        "protocolo": protocolo,
        "templates_extras": extras_nomes,
        "cliente_nome": dados_entrega.get("nome") or "",
        "cliente_cpfcnpj": dados_entrega.get("cpfcnpj") or "",
        "entregador_usuario": usuario_nome,
        "assinado_em": agora_br,
        "ip_assinante": ip_cliente or "",
        "user_agent": user_agent or "",
        "hash_sha256": sha256_hex,
        "caminho_pdf": rel_path,
        "dados_snapshot": {
            "veiculo": dados_entrega.get("veiculo"),
            "chassi": dados_entrega.get("chassi"),
            "km_entrega": estado_salvo.get("km_entrega"),
            "emplacamento_opcao": estado_salvo.get("emplacamento_opcao"),
            "regra_revisao_texto": estado_salvo.get("regra_revisao_texto"),
            "checklist_status": estado_salvo.get("checklist_status"),
            "pesquisa_status": estado_salvo.get("pesquisa_status"),
        },
    })

    registrar_log(
        "ENTREGA_DIGITAL_ASSINADA",
        entrega_id=eid,
        detalhe=f"Protocolo={protocolo} | v{versao} | SHA256={sha256_hex[:16]}...",
        usuario=usuario_nome,
    )

    return {
        "ok": True,
        "doc_id": doc_id,
        "protocolo": protocolo,
        "versao": versao,
        "sha256": sha256_hex,
        "estado": estado_salvo,
    }


def salvar_complemento_posterior(
    dados_entrega: dict,
    payload: dict,
    user: dict,
    ip_cliente: str = "",
    user_agent: str = "",
) -> dict:
    """
    Permite ao entregador/admin preencher Checklist e/ou Pesquisa após a assinatura do cliente.
    Preserva o Termo Assinado original 100% intacto e gera um PDF Complementar + Dossiê Completo.
    """
    eid = int(dados_entrega["id"])
    loja = dados_entrega.get("loja") or ""
    config_loja = resolver_config_loja_documento(loja, dados_entrega.get("veiculo") or "")
    existente = obter_entrega_digital(eid)
    usuario_nome = user.get("nome") or "Entregador"
    agora_br = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    tem_chk = isinstance(payload.get("checklist"), dict)
    tem_pesq = isinstance(payload.get("pesquisa"), dict)
    if not tem_chk and not tem_pesq:
        raise ValueError("Preencha o checklist e/ou a pesquisa antes de salvar o complemento.")

    campos: dict = {"loja": loja}
    if tem_chk:
        chk_dict = _normalizar_checklist_respostas(payload.get("checklist"), config_loja)
        if not chk_dict:
            raise ValueError("Marque ao menos um item do checklist.")
        campos["checklist"] = chk_dict
        campos["checklist_status"] = "preenchido_posterior"
        campos["checklist_preenchido_em"] = agora_br
        campos["checklist_preenchido_por"] = usuario_nome
        if "km_entrega" in payload:
            campos["km_entrega"] = str(payload.get("km_entrega") or "0").strip()[:20] or "0"
        if payload.get("rodas_tipo") in ("liga_leve", "calotas", ""):
            campos["rodas_tipo"] = payload.get("rodas_tipo") or ""
        if "ressalvas" in payload:
            campos["ressalvas"] = str(payload.get("ressalvas") or "").strip()[:2000]

    if tem_pesq:
        pesq_dict = _normalizar_pesquisa_respostas(payload.get("pesquisa"), config_loja)
        if not (pesq_dict.get("notas") or pesq_dict.get("perguntas") or pesq_dict.get("comentario")):
            raise ValueError("Informe ao menos uma resposta da pesquisa de satisfação.")
        campos["pesquisa"] = pesq_dict
        campos["pesquisa_status"] = "preenchida_posterior"
        campos["pesquisa_preenchida_em"] = agora_br
        campos["pesquisa_preenchida_por"] = usuario_nome

    estado_tmp = salvar_entrega_digital(eid, campos)

    docs = listar_documentos_assinados(eid)
    termo_ativo = next((d for d in docs if d.get("tipo") == "termo_assinado" and d.get("status") == "ativo"), None)
    if not termo_ativo:
        termo_ativo = next((d for d in docs if d.get("tipo") == "termo_assinado"), None)

    if not termo_ativo:
        estado_salvo = salvar_entrega_digital(eid, {"status": "rascunho"})
        return {"ok": True, "somente_rascunho": True, "estado": estado_salvo}

    novo_status = _calcular_status_geral(estado_tmp, config_loja)
    estado_salvo = salvar_entrega_digital(eid, {"status": novo_status})

    ass_ent_png = _resolver_assinatura_entregador_opcional(payload, user)
    versao_ref = int(termo_ativo.get("versao") or 1)
    proto_comp = gerar_protocolo(eid, "COMP")
    auditoria_comp = {
        "protocolo": proto_comp,
        "assinado_em": agora_br,
        "entregador": usuario_nome,
        "operador": user.get("login") or usuario_nome,
        "ip": ip_cliente or "rede-local",
    }

    docx_comp = construir_docx_complemento_posterior(
        dados_entrega,
        config_loja,
        estado_salvo,
        termo_ref=termo_ativo,
        assinatura_entregador_png=ass_ent_png,
        auditoria=auditoria_comp,
    )
    pdf_comp = converter_bytes_para_pdf(
        docx_comp,
        extensao=".docx",
        nome_base=f"comp_{eid}_v{versao_ref}",
    )
    rel_comp, sha_comp = _salvar_pdf_permanente(loja, proto_comp, pdf_comp)
    comp_id = registrar_documento_assinado({
        "entrega_id": eid,
        "entrega_digital_id": estado_salvo.get("id"),
        "versao": versao_ref,
        "tipo": "complemento_posterior",
        "loja": loja,
        "protocolo": proto_comp,
        "cliente_nome": dados_entrega.get("nome") or "",
        "cliente_cpfcnpj": dados_entrega.get("cpfcnpj") or "",
        "entregador_usuario": usuario_nome,
        "assinado_em": agora_br,
        "ip_assinante": ip_cliente or "",
        "user_agent": user_agent or "",
        "hash_sha256": sha_comp,
        "caminho_pdf": rel_comp,
        "dados_snapshot": {
            "termo_referencia": termo_ativo.get("protocolo"),
            "checklist_status": estado_salvo.get("checklist_status"),
            "pesquisa_status": estado_salvo.get("pesquisa_status"),
        },
    })

    # Dossiê Completo: mescla o Termo Assinado original (bytes intocados) + Complemento Posterior
    termo_bytes = ler_pdf_permanente(termo_ativo["caminho_pdf"])
    dossie_id = None
    proto_dossie = None
    if termo_bytes:
        pdf_dossie = _mesclar_pdfs([termo_bytes, pdf_comp])
        proto_dossie = gerar_protocolo(eid, "DOSSIE")
        rel_dossie, sha_dossie = _salvar_pdf_permanente(loja, proto_dossie, pdf_dossie)
        dossie_id = registrar_documento_assinado({
            "entrega_id": eid,
            "entrega_digital_id": estado_salvo.get("id"),
            "versao": versao_ref,
            "tipo": "dossie_completo",
            "loja": loja,
            "protocolo": proto_dossie,
            "cliente_nome": dados_entrega.get("nome") or "",
            "cliente_cpfcnpj": dados_entrega.get("cpfcnpj") or "",
            "entregador_usuario": usuario_nome,
            "assinado_em": agora_br,
            "ip_assinante": ip_cliente or "",
            "user_agent": user_agent or "",
            "hash_sha256": sha_dossie,
            "caminho_pdf": rel_dossie,
            "dados_snapshot": {
                "termo_referencia": termo_ativo.get("protocolo"),
                "complemento_referencia": proto_comp,
            },
        })

    registrar_log(
        "ENTREGA_DIGITAL_COMPLEMENTO",
        entrega_id=eid,
        detalhe=f"Complemento={proto_comp} | Dossie={proto_dossie or '-'}",
        usuario=usuario_nome,
    )

    return {
        "ok": True,
        "somente_rascunho": False,
        "complemento_doc_id": comp_id,
        "complemento_protocolo": proto_comp,
        "dossie_doc_id": dossie_id,
        "dossie_protocolo": proto_dossie,
        "estado": estado_salvo,
    }


def gerar_checklist_sem_assinatura(
    dados_entrega: dict,
    payload: dict,
    user: dict,
    ip_cliente: str = "",
    user_agent: str = "",
) -> dict:
    """
    Salva as marcações e gera o Termo/Checklist completo em PDF sem assinatura
    eletrônica do cliente (tipo 'checklist_sem_assinatura'), sem sobrescrever
    eventuais Termos Assinados nem marcar a entrega como assinada.
    """
    origem = str((payload or {}).get("origem") or "etapa1").strip().lower()
    if origem not in ("etapa1", "etapa3"):
        origem = "etapa1"

    eid = int(dados_entrega["id"])
    loja = dados_entrega.get("loja") or ""
    config_loja = resolver_config_loja_documento(loja, dados_entrega.get("veiculo") or "")
    existente = obter_entrega_digital(eid)
    docs_atuais = listar_documentos_assinados(eid)
    usuario_nome = user.get("nome") or "Entregador"

    if origem == "etapa3":
        ass_ent_png = _resolver_assinatura_entregador_opcional(payload or {}, user)
        if (payload or {}).get("salvar_assinatura_entregador") and ass_ent_png and user.get("id"):
            b64_ent = "data:image/png;base64," + base64.b64encode(ass_ent_png).decode("ascii")
            salvar_assinatura_usuario(int(user["id"]), b64_ent)
    else:
        ass_ent_png = None

    payload_norm = dict(payload or {})
    if origem == "etapa1":
        payload_norm["pular_checklist"] = False
        payload_norm.pop("pesquisa", None)
        payload_norm.pop("pular_pesquisa", None)
        payload_norm.pop("autoriza_imagem", None)

    campos = _normalizar_estado_rascunho_ou_envio(
        dados_entrega, config_loja, payload_norm, existente, usuario_nome, momento="entrega"
    )
    if existente and existente.get("status") in ("assinado_parcial", "completo"):
        campos["status"] = existente["status"]
    else:
        campos["status"] = "checklist_gerado"

    estado_salvo = salvar_entrega_digital(eid, campos)

    versao_doc = (
        max([int(d.get("versao") or 0) for d in docs_atuais if d.get("tipo") == "checklist_sem_assinatura"] or [0])
        + 1
    )
    agora_br = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
    protocolo = gerar_protocolo(eid, "CHK")
    auditoria = {
        "protocolo": protocolo,
        "assinado_em": agora_br,
        "entregador": usuario_nome,
        "operador": user.get("login") or usuario_nome,
        "ip": ip_cliente or "rede-local",
    }

    exibe_pesq = bool(config_loja.get("exibir_pesquisa_entrega", True))
    if origem == "etapa1":
        incluir_chk = True
        forcar_chk_branco = True
        incluir_pesq = exibe_pesq
        pesq_branco = exibe_pesq
        img_branco = True
        estado_pdf = dict(estado_salvo)
        estado_pdf["pesquisa"] = {}
    else:
        incluir_chk = estado_salvo.get("checklist_status") != "pulado"
        forcar_chk_branco = incluir_chk
        incluir_pesq, pesq_branco = _resolver_opcoes_pesquisa_doc(config_loja, estado_salvo)
        img_branco = False
        estado_pdf = estado_salvo

    docx_bytes = construir_docx_termo_entrega(
        dados_entrega,
        config_loja,
        estado_pdf,
        assinatura_cliente_png=None,
        assinatura_entregador_png=ass_ent_png,
        auditoria=auditoria,
        incluir_checklist=incluir_chk,
        incluir_pesquisa=incluir_pesq,
        forcar_checklist_em_branco=forcar_chk_branco,
        pesquisa_em_branco=pesq_branco,
        autoriza_imagem_em_branco=img_branco,
        sem_assinatura_cliente=True,
    )
    pdf_principal = converter_bytes_para_pdf(
        docx_bytes,
        extensao=".docx",
        nome_base=f"checklist_{eid}_v{versao_doc}",
    )

    extras_nomes = (payload or {}).get("templates_extras")
    if not isinstance(extras_nomes, list):
        extras_nomes = []
    pdfs_extras = _gerar_pdfs_templates_extras(
        dados_entrega, estado_pdf, config_loja, auditoria, extras_nomes, None, ass_ent_png
    )
    pdf_final = _mesclar_pdfs([pdf_principal] + pdfs_extras) if pdfs_extras else pdf_principal

    rel_path, sha256_hex = _salvar_pdf_permanente(loja, protocolo, pdf_final)
    doc_id = registrar_documento_assinado({
        "entrega_id": eid,
        "entrega_digital_id": estado_salvo.get("id"),
        "versao": versao_doc,
        "tipo": "checklist_sem_assinatura",
        "loja": loja,
        "protocolo": protocolo,
        "templates_extras": extras_nomes,
        "cliente_nome": dados_entrega.get("nome") or "",
        "cliente_cpfcnpj": dados_entrega.get("cpfcnpj") or "",
        "entregador_usuario": usuario_nome,
        "assinado_em": agora_br,
        "ip_assinante": ip_cliente or "",
        "user_agent": user_agent or "",
        "hash_sha256": sha256_hex,
        "caminho_pdf": rel_path,
        "dados_snapshot": {
            "origem": origem,
            "sem_assinatura_cliente": True,
            "veiculo": dados_entrega.get("veiculo"),
            "chassi": dados_entrega.get("chassi"),
            "km_entrega": estado_salvo.get("km_entrega"),
            "emplacamento_opcao": estado_salvo.get("emplacamento_opcao"),
            "regra_revisao_texto": estado_salvo.get("regra_revisao_texto"),
            "checklist_status": estado_salvo.get("checklist_status"),
            "pesquisa_status": estado_salvo.get("pesquisa_status"),
        },
    })

    registrar_log(
        "ENTREGA_DIGITAL_SEM_ASSINATURA",
        entrega_id=eid,
        detalhe=f"Protocolo={protocolo} | origem={origem} | v{versao_doc} | SHA256={sha256_hex[:16]}...",
        usuario=usuario_nome,
    )

    return {
        "ok": True,
        "tipo": "checklist_sem_assinatura",
        "origem": origem,
        "doc_id": doc_id,
        "protocolo": protocolo,
        "versao": versao_doc,
        "sha256": sha256_hex,
        "estado": estado_salvo,
    }
