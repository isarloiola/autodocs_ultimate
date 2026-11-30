"""blueprints/chat_bp.py — Camada HTTP do chat de agendamento (lógica em `services.chat_engine`)."""
import logging
import re
from functools import wraps

from flask import Blueprint, jsonify, render_template, request, session

from blueprints.auth_bp import login_required
from core.security import get_current_user
from services.chat_engine import (  # noqa: F401
    _bot,
    _esc,
    _get_user_sessions,
    _inicializar,
    _lojas_disponiveis_chat,
    _mesma_pessoa,
    _msg_do_step,
    _next_sessao_id,
    _nova_sessao,
    _processar,
    _salvar_sessao,
    _usr,
)
from services.database import (
    get_agendamento_chat,
    get_exclusoes_loja,
    obter_tipos_proposta_existentes,
    remover_chat_sessao,
)
from services.nfe_xml_extractor import extract_data_from_nfe_xml
from services.pdf_extractor import extract_data_from_pdf

chat_bp = Blueprint("chat", __name__, url_prefix="/chat")
logger = logging.getLogger("autodocs.chat")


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


def _extrair_dados_pdf(conteudo: bytes) -> dict:
    return extract_data_from_pdf(conteudo)


@chat_bp.get("/")
@login_required
@_chat_permitido
def index():
    user = _usuario_chat()
    uid = user["id"]
    lojas = _lojas_disponiveis_chat(uid, user.get("nivel", ""))
    return render_template("chat/index.html", lojas_vendedor=lojas, tipos_proposta=obter_tipos_proposta_existentes())


@chat_bp.post("/api/iniciar")
@login_required
@_chat_permitido
def api_iniciar():
    user = _usuario_chat()
    uid = user["id"]
    dados_req = request.get_json() or {}
    sid = int(dados_req.get("sessao_id", 0))
    sess = _inicializar(uid, user, sid)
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
    user = _usuario_chat()
    uid = user["id"]
    dados_req = request.get_json() or {}
    sid = int(dados_req.get("sessao_id", 0))
    sess = _nova_sessao(user)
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
    user = _usuario_chat()
    uid = user["id"]
    dados_req = request.get_json() or {}
    texto = (dados_req.get("texto") or "").strip()
    sid = int(dados_req.get("sessao_id", 0))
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
    nova_sessao_id = sess.pop("nova_sessao_id", None)
    _salvar_sessao(uid, sid, sess)
    nova_sessao_data = None
    if nova_sessao_id is not None:
        nova_sess = _get_user_sessions(uid).get(nova_sessao_id)
        if nova_sess:
            nova_sessao_data = {"messages": nova_sess["messages"], "step": nova_sess["step"]}
    return jsonify({
        "resposta": resposta,
        "step": sess["step"],
        "nova_sessao_id": nova_sessao_id,
        "nova_sessao": nova_sessao_data,
    })


@chat_bp.get("/api/status")
@login_required
@_chat_permitido
def api_status():
    uid = _usuario_chat()["id"]
    sid = int(request.args.get("sessao_id", 0))
    sess = _get_user_sessions(uid).get(sid)
    step = sess["step"] if sess else "novo"
    ag_id = sess["agendamento_id"] if sess else None
    status_ag = None
    if ag_id:
        agt = get_agendamento_chat(ag_id)
        if agt:
            status_ag = agt["status"]
    return jsonify({"step": step, "agendamento_id": ag_id, "status_agendamento": status_ag})


@chat_bp.post("/api/upload")
@login_required
@_chat_permitido
def api_upload():
    user = _usuario_chat()
    uid = user["id"]
    body = request.get_json(silent=True) or {}
    sid = int(body.get("sessao_id", request.form.get("sessao_id", 0)))

    xml_raw = (
        body.get("xml_texto")
        or body.get("xml")
        or request.form.get("xml_texto")
        or request.form.get("xml")
        or ""
    ).strip()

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

    _nd_f = lambda s: re.sub(r"\D", "", s or "")
    _exc_cnpj, _exc_dom, _exc_nomes = get_exclusoes_loja()

    cnpj_ext = _nd_f(extraido.get("cpfcnpj") or "")
    email_ext = (extraido.get("email") or "").lower()
    dom_ext = email_ext.split("@")[-1] if "@" in email_ext else ""
    nome_ext = (extraido.get("nome") or "").strip().upper()

    if cnpj_ext and cnpj_ext in _exc_cnpj:
        extraido.pop("cpfcnpj", None)
    if dom_ext and dom_ext in _exc_dom:
        extraido.pop("email", None)
    if any(nome_ext == n or nome_ext.startswith(n) for n in _exc_nomes):
        extraido.pop("nome", None)

    _CAMPOS_VALIDOS = (
        "nome", "cpfcnpj", "veiculo", "veiculo_bruto", "proposta", "telefone", "email", "chassi",
        "cor", "endereco", "cep", "cidade", "estado", "emplacamento", "acessorios", "tipo_proposta",
    )
    campos = {k: v for k, v in extraido.items() if k in _CAMPOS_VALIDOS and (v or v == 0) and v != ""}

    if not campos:
        return jsonify({"ok": False, "erro": f"Nenhum campo reconhecido no {origem.upper()}.", "campos": {}})

    dados = sess["dados"]
    rotulos = {
        "nome": "Nome", "cpfcnpj": "CPF/CNPJ", "veiculo": "Veículo", "proposta": "Proposta",
        "telefone": "Telefone", "email": "E-mail", "chassi": "Chassi", "cor": "Cor",
        "endereco": "Endereço", "cep": "CEP", "cidade": "Cidade", "estado": "Estado",
        "vendedor": "Vendedor", "acessorios": "Acessórios",
    }

    if dados.get("nome") and campos.get("nome") and not _mesma_pessoa(dados, campos):
        sess["step_antes_upload"] = sess["step"]
        sess["dados_pendentes"] = campos
        sess["step"] = "confirmar_sobrescrever"
        msg_conf = (
            f"⚠️ Esta nota parece ser de um <b>cliente diferente</b>:\n"
            f"• Atual: <b>{_esc(dados.get('nome', ''))}</b>\n"
            f"• Nova:  <b>{_esc(campos.get('nome', ''))}</b>\n\n"
            "Deseja <b>sobrescrever</b> os dados? (<b>sim / não</b>)"
        )
        sess["messages"].append(_bot(msg_conf))
        _salvar_sessao(uid, sid, sess)
        return jsonify({
            "ok": True, "origem": origem, "campos": campos, "step": "confirmar_sobrescrever",
            "mensagem": msg_conf, "proximo": None,
        })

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
    if not dados.get("email"):
        aviso_email = "\n\n⚠️ <b>Aviso:</b> Não encontramos o e-mail do cliente. Como o e-mail é obrigatório para concluir o agendamento, por favor informe o e-mail a seguir ou envie o XML da NF-e / Proposta Comercial."

    sess["step"] = "conferir_pdf"
    label_doc = "XML da NF-e" if origem == "xml" else "PDF"
    msg_extraido = f"📄 {label_doc} processado! {len(mesclados)} campo(s) identificado(s):\n" + "\n".join(mesclados) + aviso_email
    msg_prox = _msg_do_step("conferir_pdf", sess["dados"], uid, user.get("nivel", ""))

    sess["messages"].append(_bot(msg_extraido))
    if msg_prox:
        sess["messages"].append(_bot(msg_prox))
    _salvar_sessao(uid, sid, sess)

    return jsonify({
        "ok": True, "origem": origem, "campos": campos, "step": "conferir_pdf",
        "mensagem": msg_extraido, "proximo": msg_prox,
    })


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
            "id": sid,
            "step": s["step"],
            "nome_cliente": d.get("nome", ""),
            "veiculo": d.get("veiculo", ""),
            "agendamento_id": s.get("agendamento_id"),
        })
    result.sort(key=lambda x: x["id"])
    return jsonify(result)


@chat_bp.post("/api/nova-sessao")
@login_required
@_chat_permitido
def api_nova_sessao():
    user = _usuario_chat()
    uid = user["id"]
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
    user = _usuario_chat()
    uid = user["id"]
    dados_req = request.get_json() or {}
    sid = int(dados_req.get("sessao_id", -1))
    user_sessions = _get_user_sessions(uid)
    if sid in user_sessions:
        if len(user_sessions) > 1:
            remover_chat_sessao(uid, sid)
        else:
            _salvar_sessao(uid, sid, _nova_sessao(user))
    user_sessions = _get_user_sessions(uid)
    result = [
        {
            "id": k,
            "step": s["step"],
            "nome_cliente": s["dados"].get("nome", ""),
            "veiculo": s["dados"].get("veiculo", ""),
        }
        for k, s in user_sessions.items()
    ]
    result.sort(key=lambda x: x["id"])
    return jsonify({"ok": True, "sessoes": result})
