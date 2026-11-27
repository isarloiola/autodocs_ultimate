"""blueprints/chat_bp.py — Chat de agendamento para vendedores"""
import html, os, io, re, logging
from functools import wraps
from services.pdf_extractor import extract_data_from_pdf
from services.nfe_xml_extractor import extract_data_from_nfe_xml

from flask import Blueprint, request, jsonify, render_template, session
from blueprints.auth_bp import login_required
from core.security import get_current_user
from services.database import carregar_chat_sessoes, salvar_chat_sessao, remover_chat_sessao

chat_bp = Blueprint("chat", __name__, url_prefix="/chat")
logger  = logging.getLogger("autodocs.chat")


def _chat_permitido(f):
    """Bloqueia acesso ao chat de agendamento para perfis somente visualização/acessórios."""
    @wraps(f)
    def decorated(*args, **kwargs):
        user = get_current_user() or {}
        if user.get("nivel") in ("consultor", "acessorio"):
            if request.path.startswith("/chat/api/"):
                return jsonify({
                    "ok": False,
                    "msg": "Perfil somente visualização não pode realizar agendamentos.",
                }), 403
            return render_template("403.html", permissao="agendar_chat"), 403
        return f(*args, **kwargs)
    return decorated


def _get_user_sessions(uid: int) -> dict:
    """Carrega sessões de chat do banco (stateless para múltiplos workers Gunicorn)."""
    return carregar_chat_sessoes(uid)


def _salvar_sessao(uid: int, sid: int, sess: dict):
    salvar_chat_sessao(uid, sid, sess)


def _next_sessao_id(uid: int) -> int:
    s = _get_user_sessions(uid)
    return max(s.keys(), default=-1) + 1

_PULAR = {"não","nao","n","nenhuma","-","nao tem","sem","pular","skip","nenhum"}


# ── Helpers de mensagem ───────────────────────────────────────────────────────

def _ts():
    from datetime import datetime
    return datetime.now().strftime("%H:%M")

def _bot(text: str) -> dict:
    return {"role": "bot",  "text": text, "ts": _ts()}

def _usr(text: str) -> dict:
    return {"role": "user", "text": text, "ts": _ts()}

def _esc(val) -> str:
    """Escapa caracteres HTML de dados de usuário/PDF sem afetar a marcação do bot."""
    return html.escape(str(val or ""), quote=True)

def _usuario_chat() -> dict:
    user = get_current_user()
    if user:
        return user
    return {
        "id": session.get("usuario_id"),
        "login": session.get("login", ""),
        "nome": session.get("nome", ""),
        "nivel": session.get("nivel", ""),
    }


def _lojas_disponiveis_chat(uid: int | None, nivel: str = "") -> list[str]:
    """Retorna lojas habilitadas para agendamento via chat."""
    from services.auth import get_lojas_do_vendedor, get_todas_lojas_gerentes
    lojas = sorted(set(get_lojas_do_vendedor(uid))) if uid else []
    if not lojas and nivel != "vendedor":
        lojas = sorted(set(get_todas_lojas_gerentes()))
    return lojas


def _resumo(dados: dict) -> str:
    linhas = ["📋 <b>Resumo do agendamento:</b>"]
    if dados.get("loja"):     linhas.append(f"• Loja:     <b>{_esc(dados['loja'])}</b>")
    linhas.append(f"• Cliente:  <b>{_esc(dados.get('nome',''))}</b>")
    if dados.get("cpfcnpj"):  linhas.append(f"• CPF/CNPJ: {_esc(dados['cpfcnpj'])}")
    if dados.get("telefone"): linhas.append(f"• Telefone: {_esc(dados['telefone'])}")
    if dados.get("email"):    linhas.append(f"• E-mail:   {_esc(dados['email'])}")
    linhas.append(f"• Veículo:  <b>{_esc(dados.get('veiculo',''))}</b>")
    if dados.get("cor"):      linhas.append(f"• Cor:      {_esc(dados['cor'])}")
    if dados.get("chassi"):   linhas.append(f"• Chassi:   {_esc(dados['chassi'])}")
    if dados.get("proposta"): linhas.append(f"• Proposta: {_esc(dados['proposta'])}")
    addr = ", ".join(p for p in [dados.get("endereco",""), dados.get("cidade",""),
                                  dados.get("estado","")] if p)
    if addr: linhas.append(f"• Endereço: {_esc(addr)}")
    if "emplacamento" in dados:
        linhas.append(f"• Emplacamento: {'Sim (por conta da loja)' if dados['emplacamento'] else 'Não'}")
    if dados.get("acessorios"):   linhas.append(f"• Acessórios: {_esc(dados['acessorios'])}")
    linhas.append(f"• Data:     <b>{_esc(dados.get('data',''))}</b>")
    linhas.append(f"• Hora:     <b>{_esc(dados.get('hora',''))}</b>")
    if dados.get("obs"):      linhas.append(f"• Obs:      {_esc(dados['obs'])}")
    return "\n".join(linhas)


# ── Helpers de edição ─────────────────────────────────────────────────────────

_MAPA_CAMPOS_EDICAO = [
    ("loja",        "Loja"),
    ("nome",        "Nome do cliente"),
    ("cpfcnpj",     "CPF/CNPJ"),
    ("telefone",    "Telefone"),
    ("email",       "E-mail"),
    ("endereco",    "Endereço"),
    ("veiculo",     "Veículo"),
    ("cor",         "Cor"),
    ("chassi",      "Chassi"),
    ("proposta",    "Proposta"),
    ("data",        "Data"),
    ("hora",        "Hora"),
    ("emplacamento","Emplacamento"),
    ("acessorios",  "Acessórios"),
    ("obs",         "Observação"),
]
_CAMPOS_OPCIONAIS_SET = {
    "cpfcnpj","telefone","email","endereco","cor","chassi","proposta","acessorios","obs"
}


def _campos_preenchidos(dados: dict, incluir_loja: bool = True) -> list:
    result = []
    for key, label in _MAPA_CAMPOS_EDICAO:
        if key == "loja" and not incluir_loja:
            continue
        val = dados.get(key)
        if key == "emplacamento" and key in dados:
            result.append((key, label, "Sim (por conta da loja)" if val else "Não"))
        elif val:
            result.append((key, label, str(val)))
    return result


def _campos_vazios_opcionais(dados: dict) -> list:
    return [
        (key, label) for key, label in _MAPA_CAMPOS_EDICAO
        if key in _CAMPOS_OPCIONAIS_SET and not dados.get(key)
    ]


def _msg_editar_escolha(dados: dict, incluir_loja: bool = True) -> str:
    campos = _campos_preenchidos(dados, incluir_loja=incluir_loja)
    linhas = ["Qual item deseja <b>editar</b>?\n"]
    for i, (key, label, val) in enumerate(campos, 1):
        linhas.append(f"{i}. <b>{_esc(label)}</b>: {_esc(val)}")
    return "\n".join(linhas) + "\n\nDigite o <b>número</b>:"


def _msg_adicionar_escolha(dados: dict):
    vazios = _campos_vazios_opcionais(dados)
    if not vazios:
        return None
    linhas = ["Deseja <b>adicionar</b> algo? Campos disponíveis:\n"]
    for i, (key, label) in enumerate(vazios, 1):
        linhas.append(f"{i}. <b>{label}</b>")
    return "\n".join(linhas) + "\n\nDigite o <b>número</b> ou <b>não</b> para confirmar o envio:"


def _next_or_edit(sess: dict, dados: dict, normal_step: str, uid: int = None, nivel: str = "") -> str:
    """Avança para o próximo step normal, ou retorna ao fluxo de edição."""
    if not uid:
        try:
            from flask import session, has_request_context
            if has_request_context():
                uid = session.get("usuario_id")
                if not nivel:
                    nivel = session.get("nivel", "")
        except ImportError:
            pass

    if sess.pop("editando", False):
        retorno = sess.pop("retorno_apos_edicao", "editar_confirmado")
        if retorno == "adicionar_escolha":
            sess["step"] = "adicionar_escolha"
            msg_add = _msg_adicionar_escolha(dados)
            if msg_add:
                return msg_add
            sess["step"] = "resumo"
            return _msg_do_step("resumo", dados, uid, nivel)
        sess["step"] = "editar_confirmado"
        return _resumo(dados) + "\n\n✅ Alterado! Agora está correto? (<b>sim / não</b>)"
    
    if "step_history" not in sess:
        sess["step_history"] = []
    if sess["step"] not in sess["step_history"] and sess["step"] not in ("conferir_pdf", "resumo", "aguardando"):
        sess["step_history"].append(sess["step"])

    next_step = _proximo_step(dados, uid, nivel)
    sess["step"] = next_step
    return _msg_do_step(next_step, dados, uid, nivel)


def _mesma_pessoa(dados_atual: dict, dados_novo: dict) -> bool:
    """True quando os dois conjuntos de dados parecem ser do mesmo cliente."""
    def _nd(s): return re.sub(r'\D', '', s or '')
    da = _nd(dados_atual.get('cpfcnpj', ''))
    dn = _nd(dados_novo.get('cpfcnpj', ''))
    if da and dn:
        return da == dn
    na = (dados_atual.get('nome') or '').upper().strip()
    nn = (dados_novo.get('nome') or '').upper().strip()
    if not na or not nn:
        return True
    wa, wn = na.split(), nn.split()
    return wa[0] == wn[0] if wa and wn else True


def _nova_sessao(user: dict) -> dict:
    uid = user.get("id")
    nivel = user.get("nivel", "")
    lojas = _lojas_disponiveis_chat(uid, nivel)
    nome_esc = _esc(user.get("nome", ""))

    if not lojas and nivel == "vendedor":
        return {
            "step": "bloqueado", "dados": {}, "agendamento_id": None, "step_history": [],
            "messages": [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋 Sou o assistente de agendamento."),
                _bot("⚠️ Você ainda não possui permissão para realizar agendamentos em nenhuma loja. Solicite à Entrega Técnica de sua loja que realize a importação do seu usuário."),
            ]
        }

    dados = {}
    if len(lojas) == 1:
        dados["loja"] = lojas[0]
        return {
            "step": "nome", "dados": dados, "agendamento_id": None, "step_history": [],
            "messages": [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋 Sou o assistente de agendamento.\n🏪 Loja: <b>{_esc(lojas[0])}</b> (definida automaticamente)."),
                _bot("Qual é o <b>nome do cliente</b>?\n💡 <i>Dica: Enviar o PDF da Nota Fiscal ou Proposta Comercial pelo botão acima é mais rápido e eficiente, pois o sistema preenche tudo automaticamente!</i>"),
            ],
        }
    else:
        lista_lojas = "\n".join(f"  <b>{i}</b>. <b>{_esc(l)}</b>" for i, l in enumerate(lojas, 1))
        return {
            "step": "escolher_loja", "dados": dados, "agendamento_id": None, "step_history": [],
            "messages": [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋 Sou o assistente de agendamento."),
                _bot(f"Por favor, selecione o número da <b>loja</b> para este agendamento:\n\n{lista_lojas}"),
            ],
        }


def _perguntar_veiculo(loja: str = None) -> str:
    from services.database import get_modelos_disponiveis
    modelos = get_modelos_disponiveis(loja)
    if modelos:
        lista = "\n".join(f"  • {_esc(m)}" for m in modelos)
        return f"Modelos disponíveis:\n{lista}\n\nQual o <b>veículo</b>?"
    return "Qual o <b>veículo</b>? (ex: Ranger XLS, Maverick Lariat...)"


def _proximo_step(dados: dict, uid: int = None, nivel: str = "") -> str:
    if not uid:
        try:
            from flask import session, has_request_context
            if has_request_context():
                uid = session.get("usuario_id")
                if not nivel:
                    nivel = session.get("nivel", "")
        except ImportError:
            pass

    if uid:
        lojas = _lojas_disponiveis_chat(uid, nivel)
        if not dados.get("loja"):
            if len(lojas) == 1:
                dados["loja"] = lojas[0]
            elif len(lojas) > 1:
                return "escolher_loja"

    if not dados.get("nome"):           return "nome"
    if "cpfcnpj" not in dados:          return "cpfcnpj"
    if "email" not in dados or not dados.get("email"): return "email"
    
    veiculo = dados.get("veiculo")
    if not veiculo:
        return "veiculo"
        
    # Se o veículo em dados não for um modelo exato do sistema,
    # e houver modelos semelhantes cadastrados, vamos para "confirmar_veiculo_semelhante"
    from services.database import get_modelos_disponiveis, obter_veiculos_semelhantes
    loja = dados.get("loja")
    modelos = get_modelos_disponiveis(loja)
    if modelos and veiculo.strip().upper() not in [m.upper().strip() for m in modelos]:
        semelhantes = obter_veiculos_semelhantes(veiculo, loja)
        if semelhantes and not dados.get("veiculo_confirmado_sistema"):
            return "confirmar_veiculo_semelhante"

    if "proposta" not in dados:         return "proposta"
    if "tipo_proposta" not in dados or not dados.get("tipo_proposta"): return "tipo_proposta"
    if not dados.get("data"):           return "data"
    if not dados.get("hora"):           return "hora"
    if "emplacamento" not in dados:     return "emplacamento"
    if "acessorios" not in dados:       return "acessorios"
    if "obs"   not in dados:            return "obs"
    return "resumo"


def _msg_do_step(step: str, dados: dict, uid: int = None, nivel: str = "") -> str:
    msgs = {
        "conferir_pdf":  "Os dados estão corretos? (<b>sim</b> / <b>não</b> para preencher manualmente)",
        "nome":          "Qual é o <b>nome do cliente</b>?\n💡 <i>Dica: Enviar o PDF da Nota Fiscal ou Proposta Comercial pelo botão acima é mais rápido e eficiente, pois o sistema preenche tudo automaticamente!</i>",
        "cpfcnpj":       "Qual é o <b>CPF ou CNPJ</b>? (ou <i>não</i> para pular)",
        "email":         "Qual o <b>e-mail</b> do cliente? (necessário para o agendamento)\n💡 Se tiver a proposta em PDF, envie pelo botão acima — ela contém o e-mail.\n(ou digite o e-mail)",
        "proposta":      "Qual o <b>número da proposta</b>? (ou <i>não</i> para pular)",
        "data":          "Selecione a <b>data desejada</b> para a entrega:",
        "hora":          "Selecione o <b>horário</b> desejado:",
        "emplacamento":  "Haverá <b>emplacamento</b> por conta da loja?",
        "acessorios":    "Deseja registrar <b>acessórios</b>? (ex: Insulfilme, Santo Antônio...) — ou <i>não</i> para pular",
        "obs":           "Alguma <b>observação</b> para a entrega técnica? (ou <i>não</i> para pular)",
    }
    if step == "escolher_loja":
        lojas = _lojas_disponiveis_chat(uid, nivel)
        lista_lojas = "\n".join(f"  <b>{i}</b>. <b>{_esc(l)}</b>" for i, l in enumerate(lojas, 1))
        return f"Por favor, selecione o número da <b>loja</b> para este agendamento:\n\n{lista_lojas}"
    if step == "veiculo": return _perguntar_veiculo(dados.get("loja"))
    if step == "tipo_proposta":
        from services.database import obter_tipos_proposta_existentes
        tipos = obter_tipos_proposta_existentes()
        linhas = []
        for t in tipos:
            if t == "VD":
                linhas.append("• <b>VD</b> (Venda Direta)")
            elif t == "SR":
                linhas.append("• <b>SR</b> (Showroom)")
            else:
                linhas.append(f"• <b>{_esc(t)}</b>")
        lista = "\n".join(linhas)
        return f"Qual o <b>tipo da proposta</b>? Selecione:\n{lista}"
    if step == "confirmar_veiculo_semelhante":
        from services.database import obter_veiculos_semelhantes
        semelhantes = obter_veiculos_semelhantes(dados.get("veiculo"), dados.get("loja"))
        lista = "\n".join(f"  <b>{i}</b>. <b>{_esc(m)}</b>" for i, m in enumerate(semelhantes, 1))
        return (
            f"Encontramos estes modelos semelhantes no sistema para <b>{_esc(dados.get('veiculo'))}</b>:\n"
            f"{lista}\n\n"
            f"Selecione o <b>número</b> correspondente ou digite o modelo correto caso não esteja na lista."
        )
    if step == "resumo":  return _resumo(dados) + "\n\nConfirmar o envio? (<b>sim / não</b>)"
    return msgs.get(step, "")


def _msg_confirmado(ult: dict) -> str:
    base = f"✅ Solicitação <b>CONFIRMADA</b>!\n📅 {_esc(ult['data_confirmada'])} às {_esc(ult['hora_confirmada'])}"
    motivo = (ult.get("motivo_alteracao") or "").strip()
    if motivo:
        base += f"\n⚠️ Data/hora diferente da solicitada — motivo: <i>{_esc(motivo)}</i>"
    base += f"\nPor: {_esc(ult['confirmado_por'])}"
    return base


def _aplicar_resultado(sess: dict, ult: dict):
    if ult["status"] == "confirmado":
        sess["step"] = "nova_apos_resultado"
        sess["messages"].append(_bot(_msg_confirmado(ult)))
        sess["messages"].append(_bot("Deseja fazer um novo agendamento? (<b>sim / não</b>)"))
    elif ult["status"] == "recusado":
        sess["step"] = "nova_apos_resultado"
        motivo = _esc(ult.get("motivo_recusa") or "Sem motivo informado")
        sess["messages"].append(_bot(f"❌ Solicitação <b>RECUSADA</b>.\nMotivo: {motivo}"))
        sess["messages"].append(_bot("Deseja fazer uma nova solicitação? (<b>sim / não</b>)"))


def _inicializar(uid: int, user: dict, sessao_id: int = 0) -> dict:
    from services.database import get_agendamento_chat_recente, get_agendamento_chat

    user_sessions = _get_user_sessions(uid)
    ult = get_agendamento_chat_recente(user["login"])

    if sessao_id in user_sessions:
        sess = user_sessions[sessao_id]
        lojas_atuais = _lojas_disponiveis_chat(uid, user.get("nivel", ""))
        if sess["step"] == "aguardando" and ult and ult["status"] != "pendente":
            _aplicar_resultado(sess, ult)
            _salvar_sessao(uid, sessao_id, sess)
        elif sess["step"] == "bloqueado" and lojas_atuais:
            sess = _nova_sessao(user)
            _salvar_sessao(uid, sessao_id, sess)
        elif (
            sess["step"] in ("nome", "escolher_loja")
            and not (sess.get("dados") or {}).get("nome")
            and not sess.get("step_history")
            and (
                (sess["step"] == "nome" and len(lojas_atuais) > 1)
                or (sess["step"] == "escolher_loja" and len(lojas_atuais) <= 1)
            )
        ):
            sess = _nova_sessao(user)
            _salvar_sessao(uid, sessao_id, sess)
        return sess

    if sessao_id == 0 and ult and ult["status"] in ("pendente", "confirmado", "recusado"):
        dados_ult = {
            "nome": ult["nome_cliente"], "cpfcnpj": ult.get("cpfcnpj",""),
            "veiculo": ult["veiculo"], "proposta": ult.get("proposta",""),
            "data": ult["data_desejada"], "hora": ult["hora_desejada"],
            "obs": ult.get("observacao",""),
        }
        nome_esc = _esc(user["nome"])
        if ult["status"] == "pendente":
            msgs = [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋"),
                _bot("Você tem uma solicitação <b>aguardando confirmação</b>:"),
                _bot(_resumo(dados_ult)),
                _bot("⏳ Aguardando a entrega técnica confirmar..."),
            ]
            step = "aguardando"
        elif ult["status"] == "confirmado":
            msgs = [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋"),
                _bot(_msg_confirmado(ult)),
                _bot("Deseja fazer um novo agendamento? (<b>sim / não</b>)"),
            ]
            step = "nova_apos_resultado"
        else:
            motivo = _esc(ult.get("motivo_recusa") or "Sem motivo informado")
            msgs = [
                _bot(f"Olá, <b>{nome_esc}</b>! 👋"),
                _bot(f"❌ Sua última solicitação foi <b>RECUSADA</b>.\nMotivo: {motivo}"),
                _bot("Deseja fazer uma nova solicitação? (<b>sim / não</b>)"),
            ]
            step = "nova_apos_resultado"
        user_sessions[sessao_id] = {"step": step, "dados": dados_ult,
                                    "agendamento_id": ult["id"], "messages": msgs, "step_history": []}
    else:
        user_sessions[sessao_id] = _nova_sessao(user)

    _salvar_sessao(uid, sessao_id, user_sessions[sessao_id])
    return user_sessions[sessao_id]


def _processar(uid: int, user: dict, texto: str, sessao_id: int = 0) -> str:
    sess = _get_user_sessions(uid).get(sessao_id)
    if not sess:
        return "Sessão não encontrada. Recarregue a página."
    resposta = _processar_interno(uid, user, texto, sess)
    _salvar_sessao(uid, sessao_id, sess)
    return resposta


def _reiniciar_mantendo_loja(sess: dict, dados: dict, uid: int, user: dict) -> str:
    """Apaga dados do cliente preservando a loja selecionada (ou volta para escolher_loja)."""
    nivel = user.get("nivel", "")
    lojas = _lojas_disponiveis_chat(uid, nivel)
    loja_atual = dados.get("loja")
    if loja_atual:
        sess["dados"] = {"loja": loja_atual}
        sess["step"] = "nome"
        sess["step_history"] = ["escolher_loja"] if len(lojas) > 1 else []
        return (
            f"🗑️ Dados apagados (loja mantida: <b>{_esc(loja_atual)}</b>). Vamos recomeçar. Qual é o <b>nome do cliente</b>?\n"
            "💡 <i>Dica: Enviar o PDF da Nota Fiscal ou Proposta Comercial pelo botão acima é mais rápido e eficiente, pois o sistema preenche tudo automaticamente!</i>"
        )
    sess["dados"] = {}
    sess["step_history"] = []
    if len(lojas) > 1:
        sess["step"] = "escolher_loja"
        return "🗑️ Dados apagados. Vamos recomeçar.\n\n" + _msg_do_step("escolher_loja", sess["dados"], uid, nivel)
    if len(lojas) == 1:
        sess["dados"]["loja"] = lojas[0]
    sess["step"] = "nome"
    return "🗑️ Dados apagados. Vamos recomeçar. Qual é o <b>nome do cliente</b>?\n💡 <i>Dica: Enviar o PDF da Nota Fiscal ou Proposta Comercial pelo botão acima é mais rápido e eficiente, pois o sistema preenche tudo automaticamente!</i>"


def _processar_interno(uid: int, user: dict, texto: str, sess: dict) -> str:
    from services.database import (buscar_cliente_por_cpfcnpj, criar_agendamento_chat,
                                    get_agendamento_chat)

    step  = sess["step"]
    dados = sess["dados"]
    txt   = texto.strip()
    nivel = user.get("nivel", "")
    lojas_vendedor = _lojas_disponiveis_chat(uid, nivel)
    incluir_loja_edicao = len(lojas_vendedor) > 1

    if step == "bloqueado":
        return "⚠️ Você não está autorizado a realizar agendamentos. Entre em contato com a Entrega Técnica."

    # Interceptação de "voltar" / "desfazer"
    if txt.lower() in ("voltar", "desfazer", "/voltar", "/desfazer"):
        history = sess.get("step_history", [])
        if not history:
            if len(lojas_vendedor) > 1:
                dados.pop("loja", None)
                sess["step"] = "escolher_loja"
                return "↩️ Voltamos à seleção de loja.\n\n" + _msg_do_step("escolher_loja", dados, uid, nivel)
            return "Não há etapas anteriores para voltar. Qual é o <b>nome do cliente</b>?"
        
        # Remove a última etapa real
        prev_step = history.pop()
        sess["step"] = prev_step
        
        # Limpa os dados inseridos correspondentes a essa etapa
        mapa_limpeza = {
            "escolher_loja": ["loja"],
            "nome": ["nome"],
            "cpfcnpj": ["cpfcnpj", "cliente_existente"],
            "confirmar_cadastro": ["telefone", "email"],
            "veiculo": ["veiculo", "veiculo_confirmado_sistema"],
            "confirmar_veiculo_semelhante": ["veiculo", "veiculo_confirmado_sistema"],
            "proposta": ["proposta"],
            "tipo_proposta": ["tipo_proposta"],
            "data": ["data"],
            "hora": ["hora"],
            "emplacamento": ["emplacamento"],
            "acessorios": ["acessorios"],
            "obs": ["obs"]
        }
        for campo in mapa_limpeza.get(prev_step, []):
            dados.pop(campo, None)
            
        return "↩️ Voltamos à etapa anterior.\n\n" + _msg_do_step(prev_step, dados, uid, nivel)

    if step == "escolher_loja":
        lojas = lojas_vendedor
        txt_upper = txt.upper().strip()
        lojas_upper = [l.upper().strip() for l in lojas]
        
        loja_selecionada = None
        if txt_upper in lojas_upper:
            idx = lojas_upper.index(txt_upper)
            loja_selecionada = lojas[idx]
        else:
            try:
                n = int(txt)
                if 1 <= n <= len(lojas):
                    loja_selecionada = lojas[n - 1]
            except ValueError:
                pass
                
        if not loja_selecionada:
            if not lojas:
                loja_selecionada = txt
            else:
                lista_lojas = "\n".join(f"  <b>{i}</b>. <b>{_esc(l)}</b>" for i, l in enumerate(lojas, 1))
                return f"❗ Loja inválida. Por favor, selecione o número de uma das lojas abaixo:\n\n{lista_lojas}"
                
        loja_antiga = dados.get("loja")
        dados["loja"] = loja_selecionada
        if loja_antiga and loja_antiga.upper().strip() != loja_selecionada.upper().strip():
            dados.pop("veiculo_confirmado_sistema", None)
        msg_loja = f"Loja selecionada: <b>{_esc(loja_selecionada)}</b>\n\n"
        res_prox = _next_or_edit(sess, dados, "nome", uid, nivel)
        return msg_loja + res_prox

    if step == "conferir_pdf":
        if txt.lower() in ("sim","s","yes","ok","confirmar","correto"):
            prox = _proximo_step(dados, uid, nivel)
            sess["step"] = prox
            return _msg_do_step(prox, dados, uid, nivel)
        loja_atual = dados.get("loja")
        sess["dados"] = {"loja": loja_atual} if loja_atual else {}
        if loja_atual or len(lojas_vendedor) <= 1:
            if not loja_atual and len(lojas_vendedor) == 1:
                sess["dados"]["loja"] = lojas_vendedor[0]
            sess["step"] = "nome"
            sess["step_history"] = ["escolher_loja"] if (loja_atual and len(lojas_vendedor) > 1) else []
            return "Ok, vamos preencher manualmente. Qual é o <b>nome do cliente</b>?\n💡 <i>Dica: Enviar o PDF da Nota Fiscal ou Proposta Comercial pelo botão acima é mais rápido e eficiente, pois o sistema preenche tudo automaticamente!</i>"
        sess["step"] = "escolher_loja"
        sess["step_history"] = []
        return "Ok, vamos preencher manualmente.\n\n" + _msg_do_step("escolher_loja", sess["dados"], uid, nivel)

    if step == "nome":
        if len(txt) < 2:
            return "❗ Por favor informe o nome completo do cliente."
        dados["nome"] = txt
        return _next_or_edit(sess, dados, "cpfcnpj")

    if step == "cpfcnpj":
        if txt.lower() not in _PULAR:
            dados["cpfcnpj"] = txt
            if not sess.get("editando"):
                cliente = buscar_cliente_por_cpfcnpj(txt)
                if cliente:
                    dados["cliente_existente"] = cliente
                    sess["step"] = "confirmar_cadastro"
                    return (
                        f"🔍 Cadastro encontrado:\n"
                        f"• Nome:     <b>{_esc(cliente['nome'])}</b>\n"
                        f"• Telefone: {_esc(cliente.get('telefone') or '—')}\n"
                        f"• E-mail:   {_esc(cliente.get('email') or '—')}\n\n"
                        f"Os dados estão corretos? (<b>sim / não</b>)"
                    )
        else:
            dados["cpfcnpj"] = ""
        return _next_or_edit(sess, dados, "veiculo")

    if step == "confirmar_cadastro":
        cliente = dados.pop("cliente_existente", {})
        if txt.lower() in ("sim","s","yes","ok","correto"):
            dados["nome"]     = cliente.get("nome", dados.get("nome",""))
            dados["telefone"] = cliente.get("telefone","")
            dados["email"]    = cliente.get("email","")
        return _next_or_edit(sess, dados, "veiculo")

    if step == "veiculo":
        dados["veiculo"] = txt
        return _next_or_edit(sess, dados, "proposta")

    if step == "confirmar_veiculo_semelhante":
        from services.database import obter_veiculos_semelhantes
        semelhantes = obter_veiculos_semelhantes(dados.get("veiculo"), dados.get("loja"))
        try:
            n = int(txt)
            if 1 <= n <= len(semelhantes):
                dados["veiculo"] = semelhantes[n - 1]
        except ValueError:
            dados["veiculo"] = txt
            
        dados["veiculo_confirmado_sistema"] = True
        return _next_or_edit(sess, dados, "proposta")

    if step == "proposta":
        dados["proposta"] = "" if txt.lower() in _PULAR else txt
        return _next_or_edit(sess, dados, "data")

    if step == "data":
        if not re.match(r"^\d{2}/\d{2}/\d{4}$", txt):
            return "❗ Use o formato <b>DD/MM/AAAA</b> — ex: 30/05/2026."
        dados["data"] = txt
        return _next_or_edit(sess, dados, "hora")

    if step == "hora":
        txt = re.sub(r"[hH]", ":", txt).strip()
        if re.match(r"^\d{1,2}:\d{2}$", txt):
            h, m = txt.split(":")
            txt  = f"{int(h):02d}:{m}"
        elif re.match(r"^\d{1,2}$", txt):
            txt = f"{int(txt):02d}:00"
        else:
            return "❗ Use um horário válido — ex: <b>14:00</b> ou <b>9h30</b>."
        dados["hora"] = txt
        return _next_or_edit(sess, dados, "emplacamento")

    if step == "emplacamento":
        dados["emplacamento"] = 1 if txt.lower() in ("sim","s","yes","ok") else 0
        return _next_or_edit(sess, dados, "acessorios")

    if step == "acessorios":
        dados["acessorios"] = "" if txt.lower() in _PULAR else txt
        return _next_or_edit(sess, dados, "obs")

    if step == "obs":
        dados["obs"] = "" if txt.lower() in _PULAR else txt
        return _next_or_edit(sess, dados, "resumo")

    if step == "email":
        if txt.lower() in ("cancelar", "cancel", "apagar", "limpar"):
            return _reiniciar_mantendo_loja(sess, dados, uid, user)
        if txt.lower() in _PULAR or not txt:
            return "📧 O e-mail é <b>obrigatório</b> para concluir o agendamento. Por favor, forneça o e-mail ou envie o PDF da Proposta Comercial pelo botão acima."
        if not re.match(r'[^@\s]+@[^@\s]+\.[^@\s]+', txt):
            return "❗ E-mail inválido. Por favor, informe no formato <b>nome@dominio.com</b>."
        dados["email"] = txt.strip().lower()
        return _next_or_edit(sess, dados, "veiculo", uid, nivel)

    if step == "tipo_proposta":
        if txt.lower() in ("cancelar", "cancel", "apagar", "limpar"):
            return _reiniciar_mantendo_loja(sess, dados, uid, user)
        
        from services.database import obter_tipos_proposta_existentes
        tipos_validos = obter_tipos_proposta_existentes()
        
        val = txt.strip().upper()
        if val in ("VENDA DIRETA", "VENDA-DIRETA"):
            val = "VD"
        elif val in ("SHOWROOM", "SHOW ROOM"):
            val = "SR"
            
        if val in [t.upper() for t in tipos_validos]:
            idx = [t.upper() for t in tipos_validos].index(val)
            dados["tipo_proposta"] = tipos_validos[idx]
        else:
            opcoes_str = " ou ".join(f"<b>{_esc(t)}</b>" for t in tipos_validos)
            return f"❗ Opção inválida. Por favor, selecione uma das opções válidas: {opcoes_str}."
        return _next_or_edit(sess, dados, "data")

    if step == "resumo":
        if txt.lower() in ("sim","s","yes","confirmar","ok"):
            if not dados.get("email"):
                sess["step"] = "email"
                return "📧 Insira o <b>e-mail</b> do cliente ou envie o PDF da proposta pelo botão acima — é obrigatório para o agendamento.\n(ou <b>cancelar</b> para apagar tudo e recomeçar)"
            id_ = criar_agendamento_chat(
                user["login"], user["nome"], dados["nome"],
                dados["veiculo"], dados["data"], dados["hora"],
                dados.get("obs",""), dados.get("cpfcnpj",""),
                dados.get("proposta",""), dados.get("telefone",""),
                dados.get("email",""), dados.get("chassi",""),
                dados.get("cor",""), dados.get("endereco",""),
                dados.get("cep",""), dados.get("cidade",""),
                dados.get("estado",""), dados.get("emplacamento", 0),
                dados.get("acessorios",""), dados.get("loja",""),
                dados.get("tipo_proposta",""),
                veiculo_bruto=dados.get("veiculo_bruto", ""),
            )
            sess["agendamento_id"] = id_
            sess["step"] = "aguardando"
            nova_sid = _next_sessao_id(uid)
            _salvar_sessao(uid, nova_sid, _nova_sessao(user))
            sess["nova_sessao_id"] = nova_sid
            return "✅ Solicitação enviada! Aguardando confirmação da entrega técnica."
        sess["step"] = "editar_escolha"
        return _msg_editar_escolha(dados, incluir_loja=incluir_loja_edicao)

    if step == "editar_escolha":
        try:
            n = int(txt)
        except ValueError:
            return _msg_editar_escolha(dados, incluir_loja=incluir_loja_edicao) + "\n\n❗ Digite o número do item."
        campos = _campos_preenchidos(dados, incluir_loja=incluir_loja_edicao)
        if n < 1 or n > len(campos):
            return _msg_editar_escolha(dados, incluir_loja=incluir_loja_edicao) + f"\n\n❗ Número inválido. Escolha entre 1 e {len(campos)}."
        key, label, _ = campos[n - 1]
        _COMPLEX_STEPS = {"loja", "veiculo", "data", "hora", "emplacamento"}
        if key in _COMPLEX_STEPS:
            sess["editando"] = True
            target_step = "escolher_loja" if key == "loja" else key
            sess["step"] = target_step
            return _msg_do_step(target_step, dados, uid, nivel)
        sess["campo_edicao"] = key
        sess["step"] = "editar_valor"
        return f"Digite o novo valor para <b>{_esc(label)}</b>:"

    if step == "editar_valor":
        key = sess.pop("campo_edicao", None)
        if key:
            dados[key] = txt
        retorno = sess.pop("retorno_apos", "editar_confirmado")
        if retorno == "adicionar_escolha":
            sess["step"] = "adicionar_escolha"
            msg_add = _msg_adicionar_escolha(dados)
            if msg_add:
                return msg_add
            sess["step"] = "resumo"
            return _msg_do_step("resumo", dados, uid, nivel)
        sess["step"] = "editar_confirmado"
        return _resumo(dados) + "\n\n✅ Alterado! Agora está correto? (<b>sim / não</b>)"

    if step == "editar_confirmado":
        if txt.lower() in ("sim","s","yes","ok","correto"):
            if not dados.get("email"):
                sess["step"] = "email"
                sess["email_obrigatorio"] = True
                return "📧 Insira o <b>e-mail</b> do cliente ou envie o PDF da proposta pelo botão acima — é obrigatório para o envio.\n(ou <b>cancelar</b> para apagar tudo e recomeçar)"
            msg_add = _msg_adicionar_escolha(dados)
            if msg_add:
                sess["step"] = "adicionar_escolha"
                return msg_add
            sess["step"] = "resumo"
            return _msg_do_step("resumo", dados, uid, nivel)
        sess["step"] = "editar_escolha"
        return _msg_editar_escolha(dados, incluir_loja=incluir_loja_edicao)

    if step == "adicionar_escolha":
        if txt.lower() in ("não","nao","n","nenhuma","nenhum","pular","skip","nope"):
            sess["step"] = "resumo"
            return _msg_do_step("resumo", dados, uid, nivel)
        try:
            n = int(txt)
        except ValueError:
            msg_add = _msg_adicionar_escolha(dados)
            return (msg_add or _msg_do_step("resumo", dados, uid, nivel)) + "\n\n❗ Digite o número ou <b>não</b>."
        vazios = _campos_vazios_opcionais(dados)
        if n < 1 or n > len(vazios):
            msg_add = _msg_adicionar_escolha(dados)
            return (msg_add or _msg_do_step("resumo", dados, uid, nivel)) + f"\n\n❗ Número inválido. Escolha entre 1 e {len(vazios)}."
        key, label = vazios[n - 1]
        _COMPLEX_STEPS = {"veiculo", "data", "hora", "emplacamento"}
        if key in _COMPLEX_STEPS:
            sess["editando"] = True
            sess["retorno_apos_edicao"] = "adicionar_escolha"
            sess["step"] = key
            return _msg_do_step(key, dados, uid, nivel)
        sess["campo_edicao"] = key
        sess["retorno_apos"] = "adicionar_escolha"
        sess["step"] = "editar_valor"
        return f"Digite o <b>{_esc(label)}</b>:"

    if step == "confirmar_sobrescrever":
        if txt.lower() in ("sim","s","yes","ok"):
            loja_atual = dados.get("loja")
            sess["dados"] = sess.pop("dados_pendentes", {})
            dados = sess["dados"]
            if loja_atual and not dados.get("loja"):
                dados["loja"] = loja_atual
            sess["step"] = "conferir_pdf"
            return _msg_do_step("conferir_pdf", dados, uid, nivel)
        sess.pop("dados_pendentes", None)
        passo = sess.pop("step_antes_upload", None) or _proximo_step(sess["dados"], uid, nivel)
        sess["step"] = passo
        return _msg_do_step(passo, sess["dados"], uid, nivel)

    if step == "aguardando":
        agt = get_agendamento_chat(sess["agendamento_id"]) if sess["agendamento_id"] else None
        if agt and agt["status"] == "confirmado":
            sess["step"] = "nova_apos_resultado"
            return _msg_confirmado(agt) + "\nDeseja fazer um novo agendamento? (<b>sim / não</b>)"
        if agt and agt["status"] == "recusado":
            sess["step"] = "nova_apos_resultado"
            motivo = _esc(agt.get("motivo_recusa") or "Sem motivo informado")
            return f"❌ <b>RECUSADO.</b> Motivo: {motivo}\nDeseja uma nova solicitação? (<b>sim / não</b>)"
        return "⏳ Ainda aguardando confirmação da entrega técnica."

    if step == "nova_apos_resultado":
        if txt.lower() in ("sim","s","yes","ok"):
            nova_sid = _next_sessao_id(uid)
            _salvar_sessao(uid, nova_sid, _nova_sessao(user))
            sess["nova_sessao_id"] = nova_sid
            return "Ótimo! 👋 Abrindo novo agendamento..."
        return "Ok! Se precisar agendar, é só falar. 😊"

    return "Não entendi. Tente novamente."


# ── PDF extraction ────────────────────────────────────────────────────────────

def _match_veiculo_pasta(veiculo_str: str) -> str:
    try:
        from services.database import get_modelos_disponiveis
        modelos = get_modelos_disponiveis()
    except Exception:
        modelos = []
    
    v = veiculo_str.upper().strip()
    # 1. Match de substring exato (Prioridade 1, maior tamanho vence)
    for mod in sorted(modelos, key=len, reverse=True):
        if mod.upper() in v:
            return mod

    # 2. Match inteligente por Tokens (Prioridade 2)
    v_words = [w for w in re.split(r'[^A-Z0-9]+', v) if len(w) >= 2]
    for mod in sorted(modelos, key=len, reverse=True):
        mod_upper = mod.upper()
        mod_words = [w for w in re.split(r'[^A-Z0-9]+', mod_upper) if len(w) >= 2]
        if mod_words and all(w in v_words for w in mod_words):
            return mod
    return veiculo_str


def _extrair_dados_pdf(conteudo: bytes) -> dict:
    return extract_data_from_pdf(conteudo)


# ── Rotas ─────────────────────────────────────────────────────────────────────

@chat_bp.get("/")
@login_required
@_chat_permitido
def index():
    from services.database import obter_tipos_proposta_existentes
    user = _usuario_chat()
    uid = user["id"]
    lojas = _lojas_disponiveis_chat(uid, user.get("nivel", ""))
    return render_template("chat/index.html", lojas_vendedor=lojas, tipos_proposta=obter_tipos_proposta_existentes())


@chat_bp.post("/api/iniciar")
@login_required
@_chat_permitido
def api_iniciar():
    user     = _usuario_chat()
    uid      = user["id"]
    dados_req = request.get_json() or {}
    sid      = int(dados_req.get("sessao_id", 0))
    sess     = _inicializar(uid, user, sid)
    _salvar_sessao(uid, sid, sess)
    return jsonify({
        "messages": sess["messages"],
        "step": sess["step"],
        "lojas": _lojas_disponiveis_chat(uid, user["nivel"]),
    })


@chat_bp.post("/api/resetar")
@login_required
@_chat_permitido
def api_resetar():
    user      = _usuario_chat()
    uid       = user["id"]
    dados_req = request.get_json() or {}
    sid       = int(dados_req.get("sessao_id", 0))
    sess      = _nova_sessao(user)
    _salvar_sessao(uid, sid, sess)
    return jsonify({
        "messages": sess["messages"],
        "step": sess["step"],
        "lojas": _lojas_disponiveis_chat(uid, user["nivel"]),
    })


@chat_bp.post("/api/mensagem")
@login_required
@_chat_permitido
def api_mensagem():
    user      = _usuario_chat()
    uid       = user["id"]
    dados_req = request.get_json() or {}
    texto     = (dados_req.get("texto") or "").strip()
    sid       = int(dados_req.get("sessao_id", 0))
    if not texto:
        return jsonify({"ok": False, "msg": "Texto vazio"}), 400

    sess = _get_user_sessions(uid).get(sid)
    if sess is None:
        sess = _inicializar(uid, user, sid)
        _salvar_sessao(uid, sid, sess)

    sess["messages"].append(_usr(texto))
    resposta = _processar(uid, user, texto, sid)
    sess = _get_user_sessions(uid).get(sid, sess)
    sess["messages"].append(_bot(resposta))
    nova_sessao_id   = sess.pop("nova_sessao_id", None)
    _salvar_sessao(uid, sid, sess)
    nova_sessao_data = None
    if nova_sessao_id is not None:
        nova_sess = _get_user_sessions(uid).get(nova_sessao_id)
        if nova_sess:
            nova_sessao_data = {"messages": nova_sess["messages"], "step": nova_sess["step"]}
    return jsonify({
        "resposta":      resposta,
        "step":          sess["step"],
        "nova_sessao_id": nova_sessao_id,
        "nova_sessao":   nova_sessao_data,
    })


@chat_bp.get("/api/status")
@login_required
@_chat_permitido
def api_status():
    uid  = _usuario_chat()["id"]
    sid  = int(request.args.get("sessao_id", 0))
    sess = _get_user_sessions(uid).get(sid)
    step  = sess["step"] if sess else "novo"
    ag_id = sess["agendamento_id"] if sess else None
    status_ag = None
    if ag_id:
        from services.database import get_agendamento_chat
        agt = get_agendamento_chat(ag_id)
        if agt:
            status_ag = agt["status"]
    return jsonify({"step": step, "agendamento_id": ag_id, "status_agendamento": status_ag})


@chat_bp.post("/api/upload")
@login_required
@_chat_permitido
def api_upload():
    user = _usuario_chat()
    uid  = user["id"]
    body = request.get_json(silent=True) or {}
    sid  = int(body.get("sessao_id", request.form.get("sessao_id", 0)))

    xml_raw = (
        body.get("xml_texto")
        or body.get("xml")
        or request.form.get("xml_texto")
        or request.form.get("xml")
        or ""
    ).strip()

    file = None
    nome_arq = ""
    conteudo = b""
    if xml_raw:
        if len(xml_raw.encode("utf-8", errors="ignore")) > 5 * 1024 * 1024:
            return jsonify({"ok": False, "erro": "XML muito grande (máx. 5 MB)."}), 400
        origem = "xml"
    else:
        if "file" not in request.files:
            return jsonify({"ok": False, "erro": "Nenhum arquivo ou XML enviado."}), 400
        file = request.files["file"]
        nome_arq = (file.filename or "").lower().strip()
        if not (nome_arq.endswith(".pdf") or nome_arq.endswith(".xml")):
            return jsonify({"ok": False, "erro": "Apenas arquivos PDF ou XML são aceitos."}), 400
        conteudo = file.read()
        if len(conteudo) > 15 * 1024 * 1024:
            return jsonify({"ok": False, "erro": "Arquivo muito grande (máx. 15 MB)."}), 400
        origem = "xml" if nome_arq.endswith(".xml") else "pdf"

    if sid not in _get_user_sessions(uid):
        _inicializar(uid, user, sid)
    sess = _get_user_sessions(uid)[sid]

    loja_sessao = sess.get("dados", {}).get("loja")
    if sess.get("step") in ("escolher_loja", "bloqueado") or not loja_sessao:
        return jsonify({"ok": False, "erro": "Por favor, selecione a loja primeiro no chat antes de enviar o documento."}), 400

    if origem == "xml":
        extraido = extract_data_from_nfe_xml(xml_raw if xml_raw else conteudo, loja=loja_sessao)
    else:
        extraido = extract_data_from_pdf(conteudo)

    if "erro" in extraido:
        if extraido["erro"] == "scanned":
            erro_msg = "⚠️ O arquivo enviado é uma imagem/foto escaneada e não possui texto digital legível. Por favor, faça upload de um PDF digital legível, XML ou digite as informações manualmente."
        else:
            erro_msg = extraido["erro"]
        return jsonify({"ok": False, "erro": erro_msg, "campos": {}})

    from services.database import get_exclusoes_loja
    _nd_f = lambda s: re.sub(r'\D', '', s or '')
    _exc_cnpj, _exc_dom, _exc_nomes = get_exclusoes_loja()

    cnpj_ext  = _nd_f(extraido.get("cpfcnpj") or "")
    email_ext = (extraido.get("email") or "").lower()
    dom_ext   = email_ext.split("@")[-1] if "@" in email_ext else ""
    nome_ext  = (extraido.get("nome") or "").strip().upper()

    if cnpj_ext and cnpj_ext in _exc_cnpj:                               extraido.pop("cpfcnpj", None)
    if dom_ext and dom_ext in _exc_dom:                                   extraido.pop("email",   None)
    if any(nome_ext == n or nome_ext.startswith(n) for n in _exc_nomes): extraido.pop("nome",    None)

    _CAMPOS_VALIDOS = ("nome","cpfcnpj","veiculo","veiculo_bruto","proposta","telefone","email","chassi",
                       "cor","endereco","cep","cidade","estado","emplacamento","acessorios", "tipo_proposta")
    campos = {k: v for k, v in extraido.items() if k in _CAMPOS_VALIDOS and (v or v == 0) and v != ""}

    if not campos:
        return jsonify({"ok": False, "erro": f"Nenhum campo reconhecido no {origem.upper()}.", "campos": {}})

    dados = sess["dados"]

    rotulos = {"nome":"Nome","cpfcnpj":"CPF/CNPJ","veiculo":"Veículo","proposta":"Proposta",
               "telefone":"Telefone","email":"E-mail","chassi":"Chassi","cor":"Cor",
               "endereco":"Endereço","cep":"CEP","cidade":"Cidade","estado":"Estado",
               "vendedor":"Vendedor","acessorios":"Acessórios"}

    # ── Cliente diferente: avisar antes de sobrescrever ───────────────────────
    if dados.get("nome") and campos.get("nome") and not _mesma_pessoa(dados, campos):
        sess["step_antes_upload"] = sess["step"]
        sess["dados_pendentes"]   = campos
        sess["step"] = "confirmar_sobrescrever"
        msg_conf = (
            f"⚠️ Esta nota parece ser de um <b>cliente diferente</b>:\n"
            f"• Atual: <b>{_esc(dados.get('nome',''))}</b>\n"
            f"• Nova:  <b>{_esc(campos.get('nome',''))}</b>\n\n"
            f"Deseja <b>sobrescrever</b> os dados? (<b>sim / não</b>)"
        )
        sess["messages"].append(_bot(msg_conf))
        _salvar_sessao(uid, sid, sess)
        return jsonify({"ok": True, "origem": origem, "campos": campos, "step": "confirmar_sobrescrever",
                        "mensagem": msg_conf, "proximo": None})

    # ── Mesmo cliente ou sessão vazia: mesclar apenas campos ausentes ─────────
    mesclados = []
    for k, v in campos.items():
        if k not in dados or not dados[k]:
            dados[k] = v
            if k == "emplacamento":
                label_emp = "Por conta da loja" if v else "Por conta do cliente"
                mesclados.append(f"• Emplacamento: <b>{label_emp}</b>")
            elif k in rotulos:
                mesclados.append(f"• {rotulos[k]}: <b>{_esc(v)}</b>")

    aviso_email = ""
    # Se o e-mail não estiver nos dados e não veio na nota, exibir aviso
    if not dados.get("email"):
        aviso_email = "\n\n⚠️ <b>Aviso:</b> Não encontramos o e-mail do cliente. Como o e-mail é obrigatório para concluir o agendamento, por favor informe o e-mail a seguir ou envie o XML da NF-e / Proposta Comercial."

    sess["step"] = "conferir_pdf"
    label_doc = "XML da NF-e" if origem == "xml" else "PDF"
    msg_extraido = f"📄 {label_doc} processado! {len(mesclados)} campo(s) identificado(s):\n" + "\n".join(mesclados) + aviso_email
    msg_prox     = _msg_do_step("conferir_pdf", sess["dados"], uid, user.get("nivel", ""))

    sess["messages"].append(_bot(msg_extraido))
    if msg_prox:
        sess["messages"].append(_bot(msg_prox))
    _salvar_sessao(uid, sid, sess)

    return jsonify({"ok": True, "origem": origem, "campos": campos, "step": "conferir_pdf",
                    "mensagem": msg_extraido, "proximo": msg_prox})


@chat_bp.get("/api/sessoes")
@login_required
@_chat_permitido
def api_sessoes():
    uid = _usuario_chat()["id"]
    user_sessions = _get_user_sessions(uid)
    result = []
    for sid, s in user_sessions.items():
        d = s.get("dados", {})
        result.append({
            "id":             sid,
            "step":           s["step"],
            "nome_cliente":   d.get("nome",    ""),
            "veiculo":        d.get("veiculo", ""),
            "agendamento_id": s.get("agendamento_id"),
        })
    result.sort(key=lambda x: x["id"])
    return jsonify(result)


@chat_bp.post("/api/nova-sessao")
@login_required
@_chat_permitido
def api_nova_sessao():
    user = _usuario_chat()
    uid  = user["id"]
    nova_sid = _next_sessao_id(uid)
    sess = _nova_sessao(user)
    _salvar_sessao(uid, nova_sid, sess)
    return jsonify({
        "sessao_id": nova_sid,
        "messages": sess["messages"],
        "step": sess["step"],
        "lojas": _lojas_disponiveis_chat(uid, user["nivel"]),
    })


@chat_bp.post("/api/deletar-sessao")
@login_required
@_chat_permitido
def api_deletar_sessao():
    user      = _usuario_chat()
    uid       = user["id"]
    dados_req = request.get_json() or {}
    sid       = int(dados_req.get("sessao_id", -1))
    user_sessions = _get_user_sessions(uid)
    if sid in user_sessions:
        if len(user_sessions) > 1:
            remover_chat_sessao(uid, sid)
        else:
            _salvar_sessao(uid, sid, _nova_sessao(user))
    user_sessions = _get_user_sessions(uid)
    result = [{"id": k, "step": s["step"],
               "nome_cliente": s["dados"].get("nome",""),
               "veiculo":      s["dados"].get("veiculo","")}
              for k, s in user_sessions.items()]
    result.sort(key=lambda x: x["id"])
    return jsonify({"ok": True, "sessoes": result})
