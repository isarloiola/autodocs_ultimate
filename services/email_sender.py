"""
email_sender.py
Envio de e-mails via SMTP configurável (Gmail, Outlook, SMTP personalizado).
Configurações persistidas em config.db via database.get_config / set_config.
"""

import smtplib
import logging
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text       import MIMEText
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

def get_smtp_config(get_config_fn) -> dict:
    """Lê as configurações SMTP salvas via get_config do database.py."""
    return {
        "provedor": get_config_fn("smtp_provedor", "Gmail"),
        "host":     get_config_fn("smtp_host",     "smtp.gmail.com"),
        "porta":    int(get_config_fn("smtp_porta", "587")),
        "tls":      get_config_fn("smtp_tls", "1") == "1",
        "usuario":  get_config_fn("smtp_usuario",  ""),
        "senha":    get_config_fn("smtp_senha",    ""),
        "remetente":get_config_fn("smtp_remetente",""),
        "nome_exibicao": get_config_fn("smtp_nome_exibicao", "AutoDocs"),
    }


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

    cfg = get_smtp_config(get_config_fn)

    # Sobrescrita específica por loja (se configurada)
    if loja:
        try:
            import json
            config_raw = get_config_fn("lojas_config", "{}")
            config_data = json.loads(config_raw)
            loja_cfg = config_data.get(loja.upper(), {})
            if loja_cfg:
                if loja_cfg.get("smtp_host"):     cfg["host"] = loja_cfg["smtp_host"]
                if loja_cfg.get("smtp_port"):     cfg["porta"] = int(loja_cfg["smtp_port"])
                if loja_cfg.get("smtp_user"):     cfg["usuario"] = loja_cfg["smtp_user"]
                if loja_cfg.get("smtp_pass"):     cfg["senha"] = loja_cfg["smtp_pass"]
                if loja_cfg.get("smtp_from"):     cfg["remetente"] = loja_cfg["smtp_from"]
                if loja_cfg.get("smtp_nome"):     cfg["nome_exibicao"] = loja_cfg["smtp_nome"]
        except Exception as e:
            logger.warning(f"Erro ao aplicar override de SMTP para a loja '{loja}': {e}")

    if not cfg["usuario"] or not cfg["senha"]:
        return False, "SMTP não configurado. Acesse ⚙️ Config → E-mail SMTP."

    try:
        remetente = cfg["remetente"] or cfg["usuario"]
        nome_exib = cfg["nome_exibicao"]
        from_addr = f"{nome_exib} <{remetente}>"

        msg = MIMEMultipart("alternative")
        msg["Subject"] = assunto
        msg["From"]    = from_addr
        msg["To"]      = destinatario_email

        tipo_mime = "html" if html else "plain"
        msg.attach(MIMEText(corpo, tipo_mime, "utf-8"))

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

def testar_conexao_smtp(get_config_fn) -> tuple[bool, str]:
    """Testa a conexão SMTP sem enviar e-mail."""
    cfg = get_smtp_config(get_config_fn)
    if not cfg["usuario"] or not cfg["senha"]:
        return False, "Credenciais não configuradas."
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
        return False, str(e)
