"""
whatsapp_sender.py
Envio de mensagens via WhatsApp Web (wa.me).
Abre o navegador com a mensagem pré-preenchida.
"""

import re
import logging
from urllib.parse import quote
from core.text_utils import aplicar_placeholders as _aplicar_placeholders

logger = logging.getLogger("autodocs.whatsapp")


def _limpar_telefone(telefone: str) -> str:
    """Remove tudo que não é dígito e adiciona código do Brasil (+55) se necessário."""
    digitos = re.sub(r"\D", "", telefone or "")
    if not digitos:
        return ""
    if digitos.startswith("55") and len(digitos) >= 12:
        return digitos
    return "55" + digitos


def gerar_link_whatsapp(telefone: str, mensagem: str, dados_entrega: dict = None) -> str:
    """Retorna a URL wa.me com a mensagem pré-preenchida para uso na interface Web/API."""
    if dados_entrega:
        mensagem = _aplicar_placeholders(mensagem, dados_entrega)
    numero = _limpar_telefone(telefone)
    if not numero:
        return ""
    return f"https://wa.me/{numero}?text={quote(mensagem)}"


def enviar_whatsapp(telefone: str, mensagem: str, dados_entrega: dict = None) -> tuple[bool, str]:
    """Gera a URL wa.me pronta para redirecionamento no cliente Web."""
    url = gerar_link_whatsapp(telefone, mensagem, dados_entrega)
    if not url:
        msg = "Telefone inválido ou não informado."
        logger.warning(f"WhatsApp: {msg}")
        return False, msg
    return True, url

