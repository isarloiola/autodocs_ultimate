"""
email_sender.py
Envio de e-mails via SMTP configurável (Gmail, Outlook, SMTP personalizado).
Configurações persistidas em config.db via database.get_config / set_config.
"""

import json
import smtplib
import logging
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart   import MIMEMultipart
from email.mime.text        import MIMEText
from core.text_utils import aplicar_placeholders as _aplicar_placeholders

logger = logging.getLogger("autodocs.email")

# Presets de provedores conhecidos
SMTP_PRESETS = {
    "Gmail":       {"host": "smtp.gmail.com",   "porta": 587, "tls": True},
    "Outlook":     {"host": "smtp.office365.com","porta": 587, "tls": True},
    "Yahoo":       {"host": "smtp.mail.yahoo.com","porta": 587, "tls": True},
    "Personalizado": {"host": "",               "porta": 587, "tls": True},
}


# ---------------------------------------------------------------------------
# HELPERS DE CONFIGURAÇÃO
# ---------------------------------------------------------------------------

def _parse_porta_smtp(val, padrao: int = 587) -> int:
    try:
        porta = int(str(val).strip())
        return porta if 1 <= porta <= 65535 else padrao
    except (TypeError, ValueError):
        return padrao


def _carregar_loja_smtp_cfg(get_config_fn, loja: str) -> dict:
    """Mescla config por loja do banco/config.json (carregar_configs_lojas) e de get_config_fn."""
    loja_up = (loja or "").strip().upper()
    if not loja_up:
        return {}

    merged: dict = {}
    try:
        from services.database import carregar_configs_lojas
        disk_map = carregar_configs_lojas() or {}
        if isinstance(disk_map, dict):
            loja_disk = disk_map.get(loja_up) or {}
            if isinstance(loja_disk, dict):
                merged.update({k: v for k, v in loja_disk.items() if v not in (None, "")})
    except Exception as e:
        logger.warning(f"Erro ao carregar config em disco para loja '{loja}': {e}")

    try:
        raw = get_config_fn("lojas_config", "{}")
        cfg_map = json.loads(raw or "{}") if isinstance(raw, str) else (raw or {})
        if isinstance(cfg_map, dict):
            loja_mem = cfg_map.get(loja_up) or {}
            if isinstance(loja_mem, dict):
                merged.update({k: v for k, v in loja_mem.items() if v not in (None, "")})
    except Exception as e:
        logger.warning(f"Erro ao ler lojas_config para loja '{loja}': {e}")

    return merged


def get_smtp_config(get_config_fn, loja: str | None = None) -> dict:
    """Lê configurações SMTP globais (com fallback de chaves PT) e aplica override da loja."""
    porta_raw = get_config_fn("smtp_port", "") or get_config_fn("smtp_porta", "587")
    porta = _parse_porta_smtp(porta_raw, 587)
    tls_raw = str(get_config_fn("smtp_tls", "") or "").strip()
    tls = (tls_raw == "1") if tls_raw else (porta != 465)

    cfg = {
        "provedor": get_config_fn("smtp_provedor", "Gmail") or "Gmail",
        "host":     (get_config_fn("smtp_host", "") or "smtp.gmail.com").strip(),
        "porta":    porta,
        "tls":      tls,
        "usuario":  (get_config_fn("smtp_user", "") or get_config_fn("smtp_usuario", "")).strip(),
        "senha":    get_config_fn("smtp_pass", "") or get_config_fn("smtp_senha", ""),
        "remetente": (get_config_fn("smtp_from", "") or get_config_fn("smtp_remetente", "")).strip(),
        "nome_exibicao": (get_config_fn("smtp_nome_exibicao", "") or "AutoDocs").strip(),
    }

    if loja:
        loja_cfg = _carregar_loja_smtp_cfg(get_config_fn, loja)
        if loja_cfg.get("smtp_host"):
            cfg["host"] = str(loja_cfg["smtp_host"]).strip()
        if loja_cfg.get("smtp_port"):
            porta_loja = _parse_porta_smtp(loja_cfg["smtp_port"], cfg["porta"])
            cfg["porta"] = porta_loja
            if "smtp_tls" in loja_cfg and str(loja_cfg["smtp_tls"]).strip() != "":
                cfg["tls"] = str(loja_cfg["smtp_tls"]).strip() == "1"
            else:
                cfg["tls"] = (porta_loja != 465)
        if loja_cfg.get("smtp_user"):
            cfg["usuario"] = str(loja_cfg["smtp_user"]).strip()
        if loja_cfg.get("smtp_pass"):
            cfg["senha"] = str(loja_cfg["smtp_pass"])
        if loja_cfg.get("smtp_from"):
            cfg["remetente"] = str(loja_cfg["smtp_from"]).strip()
        if loja_cfg.get("smtp_nome"):
            cfg["nome_exibicao"] = str(loja_cfg["smtp_nome"]).strip()

    return cfg


def salvar_smtp_config(set_config_fn, cfg: dict):
    """Persiste as configurações SMTP via set_config do database.py."""
    set_config_fn("smtp_provedor",       cfg.get("provedor", "Gmail"))
    set_config_fn("smtp_host",           cfg.get("host", ""))
    set_config_fn("smtp_porta",          str(cfg.get("porta", 587)))
    set_config_fn("smtp_tls",            "1" if cfg.get("tls", True) else "0")
    set_config_fn("smtp_usuario",        cfg.get("usuario", ""))
    set_config_fn("smtp_senha",          cfg.get("senha", ""))
    set_config_fn("smtp_remetente",      cfg.get("remetente", ""))
    set_config_fn("smtp_nome_exibicao",  cfg.get("nome_exibicao", "AutoDocs"))


# ---------------------------------------------------------------------------
# ENVIO
# ---------------------------------------------------------------------------

def enviar_email(
    destinatario_email: str,
    assunto:            str,
    corpo:              str,
    get_config_fn       = None,
    dados_entrega:      dict = None,
    html:               bool = False,
    loja:               str = None,
    anexos:             list[tuple[str, bytes, str]] | None = None,
) -> tuple[bool, str]:
    """
    Envia um e-mail via SMTP configurado.

    Parâmetros
    ----------
    destinatario_email : e-mail do destinatário
    assunto            : assunto do e-mail
    corpo              : corpo do e-mail (pode ter {{placeholders}})
    get_config_fn      : referência à função get_config do database.py
    dados_entrega      : dict para substituir placeholders
    html               : se True, envia como text/html
    loja               : nome da loja para carregar SMTP específico
    anexos             : lista opcional de (nome_arquivo, bytes_conteudo, mimetype)

    Retorna
    -------
    (sucesso: bool, mensagem: str)
    """
    if not destinatario_email or "@" not in destinatario_email:
        return False, "E-mail do destinatário inválido ou não informado."

    if not get_config_fn:
        from services.database import get_config as default_get_config
        get_config_fn = default_get_config

    if dados_entrega:
        corpo = _aplicar_placeholders(corpo, dados_entrega)

    cfg = get_smtp_config(get_config_fn, loja=loja)

    if not cfg["host"] or not cfg["usuario"] or not cfg["senha"]:
        return False, "SMTP não configurado. Acesse ⚙️ Config → E-mail SMTP."

    try:
        remetente_cfg = (cfg.get("remetente") or "").strip()
        nome_exib = (cfg.get("nome_exibicao") or "AutoDocs").strip() or "AutoDocs"
        if "@" in remetente_cfg:
            remetente = remetente_cfg
        else:
            if remetente_cfg:
                nome_exib = remetente_cfg
            remetente = cfg["usuario"]
        from_addr = f"{nome_exib} <{remetente}>"

        msg = MIMEMultipart("mixed" if anexos else "alternative")
        msg["Subject"] = assunto
        msg["From"]    = from_addr
        msg["To"]      = destinatario_email

        tipo_mime = "html" if html else "plain"
        msg.attach(MIMEText(corpo, tipo_mime, "utf-8"))

        if anexos:
            for item in anexos:
                if not item or len(item) < 2:
                    continue
                nome_arq = str(item[0] or "documento.pdf")
                conteudo = item[1]
                mime_str = str(item[2] if len(item) > 2 else "application/pdf")
                subtype = mime_str.split("/", 1)[1] if "/" in mime_str else "pdf"
                if isinstance(conteudo, (bytes, bytearray)) and conteudo:
                    parte = MIMEApplication(bytes(conteudo), _subtype=subtype)
                    parte.add_header("Content-Disposition", "attachment", filename=nome_arq)
                    msg.attach(parte)

        contexto = ssl.create_default_context()

        if cfg["tls"]:
            with smtplib.SMTP(cfg["host"], cfg["porta"], timeout=15) as server:
                server.ehlo()
                server.starttls(context=contexto)
                server.login(cfg["usuario"], cfg["senha"])
                server.sendmail(remetente, destinatario_email, msg.as_string())
        else:
            with smtplib.SMTP_SSL(cfg["host"], cfg["porta"],
                                   context=contexto, timeout=15) as server:
                server.login(cfg["usuario"], cfg["senha"])
                server.sendmail(remetente, destinatario_email, msg.as_string())

        logger.info(f"E-mail enviado para {destinatario_email[:4]}****")
        return True, "E-mail enviado com sucesso."

    except smtplib.SMTPAuthenticationError:
        msg = "Falha de autenticação SMTP. Verifique usuário/senha."
        logger.error(msg)
        return False, msg
    except smtplib.SMTPConnectError as e:
        msg = f"Não foi possível conectar ao servidor SMTP: {e}"
        logger.error(msg)
        return False, msg
    except Exception as e:
        msg = f"Erro ao enviar e-mail: {e}"
        logger.error(msg)
        return False, msg


# ---------------------------------------------------------------------------
# TESTE DE CONEXÃO
# ---------------------------------------------------------------------------

def testar_conexao_smtp(get_config_fn, loja: str | None = None) -> tuple[bool, str]:
    """Testa a conexão SMTP sem enviar e-mail."""
    cfg = get_smtp_config(get_config_fn, loja=loja)
    if not cfg["host"] or not cfg["usuario"] or not cfg["senha"]:
        return False, "Credenciais SMTP não configuradas."
    try:
        contexto = ssl.create_default_context()
        if cfg["tls"]:
            with smtplib.SMTP(cfg["host"], cfg["porta"], timeout=10) as s:
                s.ehlo()
                s.starttls(context=contexto)
                s.login(cfg["usuario"], cfg["senha"])
        else:
            with smtplib.SMTP_SSL(cfg["host"], cfg["porta"],
                                   context=contexto, timeout=10) as s:
                s.login(cfg["usuario"], cfg["senha"])
        return True, "Conexão SMTP bem-sucedida!"
    except Exception as e:
        logger.warning(f"Falha no teste de conexão SMTP (loja={loja}): {e}")
        return False, f"Falha na conexão SMTP: {e}"
