"""
email_sender.py
Envio de e-mails via SMTP configurável (Gmail, Outlook, SMTP personalizado).
Configurações persistidas em config.db via database.get_config / set_config.
"""

from contextlib import contextmanager
import json
import logging
import re
import smtplib
import socket
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart   import MIMEMultipart
from email.mime.text        import MIMEText
from core.text_utils import aplicar_placeholders as _aplicar_placeholders

logger = logging.getLogger("autodocs.email")

_EMAIL_RE = re.compile(r"^[^@\s<>\"',;]+@[^@\s<>\"',;]+\.[^@\s<>\"',;]{2,}$")

# Presets de provedores conhecidos
SMTP_PRESETS = {
    "Gmail":         {"host": "smtp.gmail.com",      "porta": 587, "tls": True, "seguranca": "STARTTLS"},
    "Outlook":       {"host": "smtp.office365.com",  "porta": 587, "tls": True, "seguranca": "STARTTLS"},
    "Yahoo":         {"host": "smtp.mail.yahoo.com", "porta": 587, "tls": True, "seguranca": "STARTTLS"},
    "Personalizado": {"host": "",                    "porta": 587, "tls": True, "seguranca": "STARTTLS"},
}


# ---------------------------------------------------------------------------
# HELPERS DE CONFIGURAÇÃO
# ---------------------------------------------------------------------------

def parse_lista_emails(raw, max_len: int | None = 2000) -> tuple[list[str], list[str]]:
    """Separa múltiplos e-mails, remove duplicados (case-insensitive) e valida formato."""
    if raw is None:
        texto = ""
    elif isinstance(raw, (list, tuple)):
        texto = ",".join(str(x or "").strip() for x in raw)
    else:
        texto = str(raw).strip()

    if max_len is not None and len(texto) > max_len:
        raise ValueError(f"Lista de e-mails muito longa (máximo {max_len} caracteres).")

    tokens = [t.strip() for t in re.split(r"[;,\s]+", texto) if t.strip()]
    validos: list[str] = []
    invalidos: list[str] = []
    vistos: set[str] = set()
    for tok in tokens:
        low = tok.lower()
        if _EMAIL_RE.match(tok):
            if low not in vistos:
                vistos.add(low)
                validos.append(tok)
        else:
            invalidos.append(tok)
    return validos, invalidos


def _normalizar_seguranca_smtp(val, porta: int = 587, tls_flag: str | None = None) -> str:
    """Normaliza o modo de segurança SMTP para STARTTLS, SSL ou Nenhuma."""
    raw = str(val or "").strip().lower()
    if raw in ("starttls", "tls"):
        return "STARTTLS"
    if raw in ("ssl", "smtps"):
        return "SSL"
    if raw in ("nenhuma", "none", "plain", "sem"):
        return "Nenhuma"
    if tls_flag is not None and str(tls_flag).strip() != "":
        return "STARTTLS" if str(tls_flag).strip() == "1" else "SSL"
    return "SSL" if porta == 465 else "STARTTLS"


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
    sec_raw = str(get_config_fn("smtp_security", "") or "").strip()
    seguranca = _normalizar_seguranca_smtp(sec_raw, porta=porta, tls_flag=tls_raw or None)

    cfg = {
        "provedor": get_config_fn("smtp_provedor", "Gmail") or "Gmail",
        "host":     (get_config_fn("smtp_host", "") or "smtp.gmail.com").strip(),
        "porta":    porta,
        "seguranca": seguranca,
        "tls":      seguranca == "STARTTLS",
        "usuario":  (get_config_fn("smtp_user", "") or get_config_fn("smtp_usuario", "")).strip(),
        "senha":    get_config_fn("smtp_pass", "") or get_config_fn("smtp_senha", ""),
        "remetente": (get_config_fn("smtp_from", "") or get_config_fn("smtp_remetente", "")).strip(),
        "nome_exibicao": (get_config_fn("smtp_nome_exibicao", "") or "AutoDocs").strip(),
        "cc":       [],
        "cc_str":   "",
        "origem":   "global",
    }

    if loja:
        loja_cfg = _carregar_loja_smtp_cfg(get_config_fn, loja)
        if loja_cfg.get("smtp_host"):
            # Loja com SMTP próprio não herda credenciais nem remetente do fallback global
            cfg["origem"] = "loja"
            cfg["host"] = str(loja_cfg["smtp_host"]).strip()
            porta_loja = _parse_porta_smtp(loja_cfg.get("smtp_port"), 587) if loja_cfg.get("smtp_port") else 587
            cfg["porta"] = porta_loja
            sec_loja = str(loja_cfg.get("smtp_security") or "").strip()
            tls_loja = str(loja_cfg.get("smtp_tls") or "").strip()
            seg_loja = _normalizar_seguranca_smtp(sec_loja, porta=porta_loja, tls_flag=tls_loja or None)
            cfg["seguranca"] = seg_loja
            cfg["tls"] = seg_loja == "STARTTLS"
            cfg["usuario"] = str(loja_cfg.get("smtp_user") or "").strip()
            cfg["senha"] = str(loja_cfg.get("smtp_pass") or "")
            cfg["remetente"] = str(loja_cfg.get("smtp_from") or "").strip()
        else:
            if loja_cfg.get("smtp_port") or loja_cfg.get("smtp_security") or loja_cfg.get("smtp_tls"):
                porta_loja = _parse_porta_smtp(loja_cfg.get("smtp_port"), cfg["porta"]) if loja_cfg.get("smtp_port") else cfg["porta"]
                cfg["porta"] = porta_loja
                sec_loja = str(loja_cfg.get("smtp_security") or "").strip()
                tls_loja = str(loja_cfg.get("smtp_tls") or "").strip()
                seg_loja = _normalizar_seguranca_smtp(sec_loja, porta=porta_loja, tls_flag=tls_loja or None)
                cfg["seguranca"] = seg_loja
                cfg["tls"] = seg_loja == "STARTTLS"
            if loja_cfg.get("smtp_user"):
                cfg["usuario"] = str(loja_cfg["smtp_user"]).strip()
            if loja_cfg.get("smtp_pass"):
                cfg["senha"] = str(loja_cfg["smtp_pass"])
            if loja_cfg.get("smtp_from"):
                cfg["remetente"] = str(loja_cfg["smtp_from"]).strip()
        if loja_cfg.get("smtp_nome"):
            cfg["nome_exibicao"] = str(loja_cfg["smtp_nome"]).strip()
        if loja_cfg.get("smtp_cc"):
            cc_validos, _ = parse_lista_emails(loja_cfg.get("smtp_cc"), max_len=None)
            cfg["cc"] = cc_validos
            cfg["cc_str"] = ", ".join(cc_validos)

    return cfg


def salvar_smtp_config(set_config_fn, cfg: dict):
    """Persiste as configurações SMTP via set_config do database.py."""
    porta = _parse_porta_smtp(cfg.get("porta", 587), 587)
    seguranca = _normalizar_seguranca_smtp(
        cfg.get("seguranca", ""),
        porta=porta,
        tls_flag="1" if cfg.get("tls", True) else "0",
    )
    set_config_fn("smtp_provedor",       cfg.get("provedor", "Gmail"))
    set_config_fn("smtp_host",           cfg.get("host", ""))
    set_config_fn("smtp_porta",          str(porta))
    set_config_fn("smtp_security",       seguranca)
    set_config_fn("smtp_tls",            "1" if seguranca == "STARTTLS" else "0")
    set_config_fn("smtp_usuario",        cfg.get("usuario", ""))
    set_config_fn("smtp_senha",          cfg.get("senha", ""))
    set_config_fn("smtp_remetente",      cfg.get("remetente", ""))
    set_config_fn("smtp_nome_exibicao",  cfg.get("nome_exibicao", "AutoDocs"))


def _erro_smtp_amigavel(exc: Exception, cfg: dict) -> str:
    """Traduz exceções técnicas de SMTP em orientações práticas para configuração por loja."""
    raw = str(exc)
    user = (cfg.get("usuario") or "").strip()
    host = (cfg.get("host") or "").strip()
    host_low = host.lower()
    porta = cfg.get("porta") or 587
    seg = cfg.get("seguranca") or ("STARTTLS" if cfg.get("tls", True) else "SSL")
    eh_ms = "office365" in host_low or "outlook" in host_low

    if "SendAsDenied" in raw or "5.7.60" in raw:
        return (
            "O servidor recusou o remetente (SendAsDenied). "
            "Deixe o campo 'E-mail Remetente (From Address)' vazio ou igual ao 'Usuário SMTP'."
        )
    if "5.7.139" in raw or "SmtpClientAuthentication is disabled" in raw:
        return (
            "O SMTP autenticado está DESATIVADO nesta conta do Microsoft 365. "
            "Ative 'SMTP autenticado' para este usuário em admin.microsoft.com."
        )
    if isinstance(exc, smtplib.SMTPAuthenticationError) or "535" in raw:
        dicas = [
            f"Confira se o Usuário SMTP está com o e-mail completo (atual: {user or 'vazio'}) e redigite a senha.",
        ]
        if eh_ms:
            dicas.append(
                "No Microsoft 365 com MFA, utilize uma Senha de Aplicativo e confirme se o SMTP autenticado está habilitado."
            )
        elif "gmail" in host_low:
            dicas.append(
                "No Gmail com verificação em duas etapas, utilize uma Senha de Aplicativo de 16 dígitos."
            )
        return "Usuário ou senha recusados pelo servidor SMTP (535). " + " ".join(dicas)
    if isinstance(exc, ssl.SSLError):
        return (
            f"Falha TLS/SSL em {host}:{porta} ({seg}). "
            "Verifique se a porta combina com a segurança (587 = STARTTLS, 465 = SSL)."
        )
    if isinstance(exc, socket.gaierror) or "Name or service not known" in raw:
        return (
            f"Servidor SMTP '{host}' não encontrado. "
            "Para Microsoft 365 use smtp.office365.com (587/STARTTLS) ou Gmail smtp.gmail.com (587/STARTTLS)."
        )
    if isinstance(exc, (socket.timeout, TimeoutError, ConnectionRefusedError, smtplib.SMTPConnectError)):
        return (
            f"Não foi possível conectar ao servidor {host}:{porta} ({seg}). "
            "Verifique host, porta, segurança e firewall de saída."
        )
    return f"Erro SMTP: {raw}"


@contextmanager
def _sessao_smtp(cfg: dict, timeout: int = 15):
    """Abre conexão SMTP respeitando STARTTLS / SSL / Nenhuma e realiza login quando aplicável."""
    contexto = ssl.create_default_context()
    seg = cfg.get("seguranca") or ("STARTTLS" if cfg.get("tls", True) else "SSL")
    host = cfg["host"]
    porta = int(cfg["porta"])
    user = (cfg.get("usuario") or "").strip()
    senha = cfg.get("senha") or ""

    if seg == "SSL":
        with smtplib.SMTP_SSL(host, porta, context=contexto, timeout=timeout) as server:
            if user:
                server.login(user, senha)
            yield server
    else:
        with smtplib.SMTP(host, porta, timeout=timeout) as server:
            server.ehlo()
            if seg == "STARTTLS":
                server.starttls(context=contexto)
                server.ehlo()
            if user:
                server.login(user, senha)
            yield server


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
    incluir_cc:         bool = True,
) -> tuple[bool, str]:
    """
    Envia um e-mail via SMTP configurado (por loja ou fallback global).

    Retorna
    -------
    (sucesso: bool, mensagem: str)
    """
    try:
        dests_to, invalidos = parse_lista_emails(destinatario_email, max_len=2000)
    except ValueError as e:
        return False, str(e)
    if not dests_to or invalidos:
        return False, "E-mail do destinatário inválido ou não informado."

    if not get_config_fn:
        from services.database import get_config as default_get_config
        get_config_fn = default_get_config

    if dados_entrega:
        corpo = _aplicar_placeholders(corpo, dados_entrega)

    cfg = get_smtp_config(get_config_fn, loja=loja)
    seg = cfg.get("seguranca") or "STARTTLS"

    if not cfg["host"]:
        return False, "SMTP não configurado. Configure na loja ou no Fallback Global."
    if seg != "Nenhuma" and (not cfg["usuario"] or not cfg["senha"]):
        return False, "SMTP não configurado. Informe Usuário e Senha SMTP na loja ou no Fallback Global."
    if seg == "Nenhuma" and bool(cfg["usuario"]) != bool(cfg["senha"]):
        return False, "Informe usuário e senha SMTP ou deixe ambos vazios para envio sem autenticação."

    try:
        remetente_cfg = (cfg.get("remetente") or "").strip()
        nome_exib = (cfg.get("nome_exibicao") or "AutoDocs").strip() or "AutoDocs"
        if "@" in remetente_cfg:
            remetente = remetente_cfg
        else:
            if remetente_cfg:
                nome_exib = remetente_cfg
            remetente = cfg["usuario"]
        if not remetente:
            return False, "Informe o E-mail Remetente (From Address) para envio sem autenticação."
        from_addr = f"{nome_exib} <{remetente}>"

        msg = MIMEMultipart("mixed" if anexos else "alternative")
        msg["Subject"] = assunto
        msg["From"]    = from_addr
        msg["To"]      = ", ".join(dests_to)

        cc_filtrados: list[str] = []
        if incluir_cc and cfg.get("cc"):
            vistos_to = {d.lower() for d in dests_to}
            for cc_addr in cfg["cc"]:
                if cc_addr.lower() not in vistos_to:
                    cc_filtrados.append(cc_addr)
            if cc_filtrados:
                msg["Cc"] = ", ".join(cc_filtrados)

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

        todos_dest = dests_to + cc_filtrados
        with _sessao_smtp(cfg, timeout=15) as server:
            recusados = server.sendmail(remetente, todos_dest, msg.as_string())
        if isinstance(recusados, dict) and recusados:
            return False, f"Servidor SMTP recusou destinatário(s): {', '.join(recusados.keys())}"

        logger.info(f"E-mail enviado para {dests_to[0][:4]}**** (total={len(todos_dest)})")
        return True, "E-mail enviado com sucesso."

    except Exception as e:
        msg_erro = _erro_smtp_amigavel(e, cfg)
        logger.error(msg_erro)
        return False, msg_erro


# ---------------------------------------------------------------------------
# TESTE DE CONEXÃO E ENVIO DE TESTE
# ---------------------------------------------------------------------------

def testar_conexao_smtp(get_config_fn, loja: str | None = None) -> tuple[bool, str]:
    """Testa a conexão e autenticação SMTP sem enviar e-mail."""
    cfg = get_smtp_config(get_config_fn, loja=loja)
    seg = cfg.get("seguranca") or "STARTTLS"
    if not cfg["host"]:
        return False, "Servidor SMTP não configurado."
    if seg != "Nenhuma" and (not cfg["usuario"] or not cfg["senha"]):
        return False, "Credenciais SMTP não configuradas."
    origem_lbl = f"Loja {loja.strip().upper()}" if (loja and cfg.get("origem") == "loja") else "Fallback Global"
    try:
        with _sessao_smtp(cfg, timeout=10):
            pass
        return True, f"Conexão SMTP bem-sucedida ({origem_lbl} — {cfg['host']}:{cfg['porta']} {seg})!"
    except Exception as e:
        msg_erro = _erro_smtp_amigavel(e, cfg)
        logger.warning(f"Falha no teste de conexão SMTP (loja={loja}): {msg_erro}")
        return False, msg_erro


def enviar_email_teste_smtp(
    get_config_fn,
    destinatario_email: str = "",
    loja: str | None = None,
) -> tuple[bool, str]:
    """Envia um e-mail real de teste utilizando o SMTP da loja (ou fallback global)."""
    cfg = get_smtp_config(get_config_fn, loja=loja)
    alvo = (destinatario_email or "").strip() or (cfg.get("remetente") or "").strip() or (cfg.get("usuario") or "").strip()
    try:
        dests, invalidos = parse_lista_emails(alvo, max_len=2000)
    except ValueError as e:
        return False, str(e)
    if invalidos:
        return False, f"Destinatário(s) de teste inválido(s): {', '.join(invalidos[:5])}"
    if not dests:
        return False, "Informe um e-mail de destino para enviar o teste ou configure o Usuário SMTP."

    origem_lbl = f"Loja {loja.strip().upper()}" if (loja and cfg.get("origem") == "loja") else "Fallback Global"
    assunto = f"[AutoDocs] E-mail de teste — {origem_lbl}"
    corpo = (
        f"Este é um e-mail de teste enviado pelo AutoDocs.\n\n"
        f"Origem SMTP: {origem_lbl}\n"
        f"Servidor:    {cfg['host']}:{cfg['porta']} ({cfg['seguranca']})\n"
        f"Remetente:   {cfg.get('remetente') or cfg.get('usuario') or '—'}\n\n"
        f"Se você recebeu esta mensagem, a configuração de envio está funcionando corretamente!"
    )
    ok, msg = enviar_email(
        destinatario_email=", ".join(dests),
        assunto=assunto,
        corpo=corpo,
        get_config_fn=get_config_fn,
        loja=loja,
        incluir_cc=False,
    )
    if ok:
        return True, (
            f"E-mail de teste enviado para {', '.join(dests)} "
            f"({origem_lbl} — {cfg['host']}:{cfg['porta']} {cfg['seguranca']})."
        )
    return False, msg
