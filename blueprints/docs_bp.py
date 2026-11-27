"""
blueprints/docs_bp.py — Geração de Word, ZIP, PDF e relatório HTML
"""
from contextlib import contextmanager
import os, io, tempfile, zipfile

from flask import Blueprint, request, jsonify, send_file, session
from blueprints.auth_bp import login_required, perm_required
from core.security import (
    autorizar_acesso_entrega,
    autorizar_loja_templates,
    get_current_user,
    resolver_escopo_usuario,
)
from core.paths import (
    PASTA_ARQUIVOS as PASTA_ARQ,
    caminho_seguro,
    validar_nome_segmento,
    sanitizar_nome_arquivo,
)
from core.text_utils import converter_data_iso_para_br
from services.database  import buscar_registro_completo
from services.word_generator import (
    preparar_dados_word,
    preencher_template,
    eh_template_suportado,
    extensao_valida_upload,
    mimetype_template,
)
from services.html_report    import _montar_html

docs_bp    = Blueprint("docs", __name__, url_prefix="/docs")


def _resolver_dir_ci(base_dir: str, nome: str) -> str | None:
    """Resolve subdiretório em `base_dir` ignorando maiúsculas/minúsculas (Linux)."""
    if not nome or not os.path.isdir(base_dir):
        return None
    cand = os.path.join(base_dir, nome)
    if os.path.isdir(cand):
        return cand
    alvo = nome.strip().upper()
    try:
        for entry in os.scandir(base_dir):
            if entry.is_dir() and entry.name.strip().upper() == alvo:
                return entry.path
    except OSError:
        pass
    return None


def _pasta_loja(loja: str) -> str:
    """Retorna a pasta base para uma loja (ou a pasta raiz se sem loja)."""
    if not loja:
        return PASTA_ARQ
    return _resolver_dir_ci(PASTA_ARQ, loja) or os.path.join(PASTA_ARQ, loja)


def _caminho_seguro(*partes: str) -> str | None:
    """Retorna caminho absoluto se ficar dentro de PASTA_ARQ, senão None (anti path-traversal)."""
    return caminho_seguro(PASTA_ARQ, *partes)


def _arquivos_docx(pasta: str) -> list[str]:
    if not os.path.isdir(pasta):
        return []
    return [
        os.path.join(pasta, f)
        for f in sorted(os.listdir(pasta))
        if eh_template_suportado(f)
    ]


def _pasta_veiculo(loja: str, veiculo: str) -> str:
    base = _pasta_loja(loja)
    return _resolver_dir_ci(base, veiculo) or os.path.join(base, veiculo.upper())


def _listar_templates(veiculo: str, loja: str = "") -> list[str]:
    """
    Busca templates para o veículo (case-insensitive no Linux):
    1. Tenta na loja da entrega.
    2. Percorre todas as lojas (admin ou entrega sem loja).
    3. Fallback: pasta raiz legado.
    """
    if loja:
        res = _arquivos_docx(_pasta_veiculo(loja, veiculo))
        if res:
            return res

    if os.path.isdir(PASTA_ARQ):
        loja_up = (loja or "").strip().upper()
        for entry in os.scandir(PASTA_ARQ):
            if entry.is_dir() and entry.name.strip().upper() != loja_up:
                pasta_v = _resolver_dir_ci(entry.path, veiculo)
                if pasta_v:
                    res = _arquivos_docx(pasta_v)
                    if res:
                        return res

    pasta_legado = _resolver_dir_ci(PASTA_ARQ, veiculo)
    return _arquivos_docx(pasta_legado) if pasta_legado else []


def _encontrar_template(veiculo: str, loja: str, nome: str) -> str | None:
    """Localiza o caminho exato de um template pelo nome, usando a mesma busca de _listar_templates."""
    if not validar_nome_segmento(nome) or not validar_nome_segmento(veiculo):
        return None
    candidatos = [
        _pasta_veiculo(loja, veiculo) if loja else None,
    ]
    if os.path.isdir(PASTA_ARQ):
        loja_up = (loja or "").strip().upper()
        for entry in os.scandir(PASTA_ARQ):
            if entry.is_dir() and entry.name.strip().upper() != loja_up:
                pasta_v = _resolver_dir_ci(entry.path, veiculo)
                if pasta_v:
                    candidatos.append(pasta_v)
    pasta_legado = _resolver_dir_ci(PASTA_ARQ, veiculo)
    if pasta_legado:
        candidatos.append(pasta_legado)

    for pasta in candidatos:
        if pasta:
            caminho = _caminho_seguro(pasta, nome)
            if caminho and os.path.exists(caminho):
                return caminho
    return None


@docs_bp.get("/templates/<veiculo>")
@login_required
def listar_templates(veiculo):
    user = get_current_user() or {}
    nivel = user.get("nivel") or session.get("nivel", "vendedor")
    loja_req = (request.args.get("loja") or "").strip()
    user_lojas = user.get("lojas") if user.get("lojas") is not None else (session.get("lojas") or [])
    if nivel in ("admin", "admin-operacional") or not user_lojas or (
        loja_req and loja_req.upper() in [l.upper() for l in user_lojas]
    ):
        loja = loja_req or (user_lojas[0] if user_lojas else "")
    else:
        loja = user_lojas[0] if user_lojas else (user.get("loja") or session.get("loja", ""))
    templates = [os.path.basename(t) for t in _listar_templates(veiculo, loja)]
    return jsonify(templates)


@docs_bp.get("/gerar/<int:id_entrega>/<nome_template>")
@perm_required("gerar_word")
def gerar_um(id_entrega, nome_template):
    dados = buscar_registro_completo(id_entrega)
    if not dados:
        return jsonify({"ok": False, "msg": "Registro não encontrado"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403

    loja    = dados.get("loja", "") or session.get("loja", "")
    veiculo = dados.get("veiculo", "")
    caminho = _encontrar_template(veiculo, loja, nome_template)
    if not caminho:
        return jsonify({"ok": False, "msg": "Template não encontrado"}), 404

    tags = preparar_dados_word(dados)
    doc  = preencher_template(caminho, tags)

    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)

    nome_cliente  = sanitizar_nome_arquivo(dados.get("nome", "cliente"), "cliente")
    nome_download = f"AUTODOCS_{nome_cliente}_{sanitizar_nome_arquivo(nome_template, 'template.docx')}"
    return send_file(
        buf,
        as_attachment=True,
        download_name=nome_download,
        mimetype=mimetype_template(nome_template),
    )


@docs_bp.get("/gerar-todos/<int:id_entrega>")
@perm_required("gerar_word")
def gerar_todos(id_entrega):
    dados = buscar_registro_completo(id_entrega)
    if not dados:
        return jsonify({"ok": False, "msg": "Registro não encontrado"}), 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return jsonify({"ok": False, "msg": "Acesso negado a esta entrega"}), 403

    loja      = dados.get("loja", "") or session.get("loja", "")
    veiculo   = dados.get("veiculo", "")
    templates = _listar_templates(veiculo, loja)
    if not templates:
        return jsonify({"ok": False, "msg": "Nenhum template encontrado"}), 404

    tags    = preparar_dados_word(dados)
    zip_buf = io.BytesIO()
    nome_cli = sanitizar_nome_arquivo(dados.get("nome", "cliente"), "cliente")
    veic_seg = sanitizar_nome_arquivo(veiculo, "veiculo")

    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for tmpl_path in templates:
            doc     = preencher_template(tmpl_path, tags)
            doc_buf = io.BytesIO()
            doc.save(doc_buf)
            zf.writestr(os.path.basename(tmpl_path), doc_buf.getvalue())

    zip_buf.seek(0)
    return send_file(
        zip_buf,
        as_attachment=True,
        download_name=f"Docs_{nome_cli}_{veic_seg}.zip",
        mimetype="application/zip"
    )



_SOFFICE_PATHS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "soffice",   # Linux / PATH
]


def _soffice_exe() -> str | None:
    import shutil
    for p in _SOFFICE_PATHS:
        if shutil.which(p) or os.path.exists(p):
            return p
    return None


@contextmanager
def _libreoffice_slot(max_slots: int = 2):
    """Limita processos simultâneos do LibreOffice entre workers Gunicorn via flock POSIX."""
    if os.name != "posix":
        yield
        return
    import fcntl

    tmp_dir = tempfile.gettempdir()
    fds = [
        open(os.path.join(tmp_dir, f"autodocs_lo_slot_{i}.lock"), "w")
        for i in range(max_slots)
    ]
    adquirido = None
    try:
        for fd in fds:
            try:
                fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                adquirido = fd
                break
            except BlockingIOError:
                continue
        if adquirido is None:
            # Todos os slots ocupados: aguarda de forma determinística pelo slot conforme PID
            idx = os.getpid() % max_slots
            adquirido = fds[idx]
            fcntl.flock(adquirido.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        if adquirido is not None:
            try:
                fcntl.flock(adquirido.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        for fd in fds:
            try:
                fd.close()
            except OSError:
                pass


def _converter_arquivo_para_pdf(exe: str, arquivo_path: str, out_dir: str, profile_dir: str) -> str:
    """Converte arquivo (.docx, .odt, .ods, .xlsx) para PDF via LibreOffice com perfil isolado."""
    from pathlib import Path
    import subprocess
    profile_uri = Path(profile_dir).resolve().as_uri()
    with _libreoffice_slot():
        subprocess.run(
            [
                exe, "--headless", "--norestore",
                f"-env:UserInstallation={profile_uri}",
                "--convert-to", "pdf",
                "--outdir", out_dir,
                arquivo_path,
            ],
            capture_output=True, timeout=60, check=True,
        )
    base_stem = os.path.splitext(os.path.basename(arquivo_path))[0]
    return os.path.join(out_dir, base_stem + ".pdf")


def _documento_para_pdf(doc, nome_base: str, extensao: str = ".docx") -> io.BytesIO:
    """Salva documento/planilha preenchida em temp, converte para PDF via LibreOffice, retorna BytesIO."""
    import tempfile
    exe = _soffice_exe()
    if not exe:
        raise RuntimeError(
            "LibreOffice não encontrado. Instale em https://www.libreoffice.org/download/ "
            "e reinicie o servidor."
        )
    ext = (extensao or ".docx").lower()
    if not ext.startswith("."):
        ext = "." + ext
    # nome_base may contain chars invalid for filenames — sanitize lightly
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in nome_base) or "doc"
    with tempfile.TemporaryDirectory() as tmp:
        profile_dir = os.path.join(tmp, "lo_profile")
        os.makedirs(profile_dir, exist_ok=True)
        tmpl_path = os.path.join(tmp, safe + ext)
        doc.save(tmpl_path)
        pdf_path = _converter_arquivo_para_pdf(exe, tmpl_path, tmp, profile_dir)
        with open(pdf_path, "rb") as f:
            return io.BytesIO(f.read())


def _docx_para_pdf(doc, nome_base: str) -> io.BytesIO:
    return _documento_para_pdf(doc, nome_base, ".docx")


@docs_bp.get("/imprimir/<int:id_entrega>/<nome_template>")
@perm_required("gerar_word")
def imprimir_um(id_entrega, nome_template):
    dados = buscar_registro_completo(id_entrega)
    if not dados:
        return "Registro não encontrado", 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return "Acesso negado a esta entrega", 403

    loja    = dados.get("loja", "") or session.get("loja", "")
    veiculo = dados.get("veiculo", "")
    caminho = _encontrar_template(veiculo, loja, nome_template)
    if not caminho:
        return "Template não encontrado", 404

    try:
        tags    = preparar_dados_word(dados)
        doc     = preencher_template(caminho, tags)
        ext     = os.path.splitext(caminho)[1].lower() or ".docx"
        pdf_buf = _documento_para_pdf(doc, f"{id_entrega}", ext)
        pdf_buf.seek(0)
        nome_pdf = os.path.splitext(sanitizar_nome_arquivo(nome_template, "template"))[0] + ".pdf"
        return send_file(pdf_buf, mimetype="application/pdf", download_name=nome_pdf)
    except RuntimeError as e:
        return str(e), 503


@docs_bp.get("/imprimir-todos/<int:id_entrega>")
@perm_required("gerar_word")
def imprimir_todos(id_entrega):
    dados = buscar_registro_completo(id_entrega)
    if not dados:
        return "Registro não encontrado", 404
    if not autorizar_acesso_entrega(dados, get_current_user()):
        return "Acesso negado a esta entrega", 403

    loja      = dados.get("loja", "") or session.get("loja", "")
    veiculo   = dados.get("veiculo", "")
    templates = _listar_templates(veiculo, loja)
    if not templates:
        return "Nenhum template encontrado", 404

    from pypdf import PdfWriter, PdfReader
    import tempfile

    exe = _soffice_exe()
    if not exe:
        return ("LibreOffice não encontrado. Instale em https://www.libreoffice.org/download/ "
                "e reinicie o servidor."), 503

    tags   = preparar_dados_word(dados)
    writer = PdfWriter()

    with tempfile.TemporaryDirectory() as tmp:
        profile_dir = os.path.join(tmp, "lo_profile")
        os.makedirs(profile_dir, exist_ok=True)
        for i, tmpl_path in enumerate(templates):
            ext      = os.path.splitext(tmpl_path)[1].lower() or ".docx"
            doc      = preencher_template(tmpl_path, tags)
            doc_path = os.path.join(tmp, f"doc_{i}{ext}")
            doc.save(doc_path)
            pdf_path = _converter_arquivo_para_pdf(exe, doc_path, tmp, profile_dir)
            for page in PdfReader(pdf_path).pages:
                writer.add_page(page)

        out_buf = io.BytesIO()
        writer.write(out_buf)

    out_buf.seek(0)
    nome_cli = sanitizar_nome_arquivo(dados.get("nome", "cliente"), "cliente")
    veic_seg = sanitizar_nome_arquivo(veiculo, "veiculo")
    return send_file(out_buf, mimetype="application/pdf",
                     download_name=f"Docs_{nome_cli}_{veic_seg}.pdf")


@docs_bp.get("/relatorio")
@perm_required("gerar_relatorio")
def relatorio_html():
    """Devolve o relatório HTML para a data informada (?data=YYYY-MM-DD ou DD/MM/YYYY)."""
    from datetime import datetime as _dt
    data_param = request.args.get("data", "")
    data_br = converter_data_iso_para_br(data_param) or _dt.now().strftime("%d/%m/%Y")

    escopo = resolver_escopo_usuario(get_current_user(), request.args.get("loja"))
    html_str = _montar_html(
        data_br,
        loja_filtro=escopo["loja_filtro"],
        nome_usuario=escopo["nome_usuario"],
    )
    buf = io.BytesIO(html_str.encode("utf-8"))
    buf.seek(0)
    return send_file(
        buf,
        as_attachment=False,
        download_name=f"Relatorio_{data_br.replace('/', '-')}.html",
        mimetype="text/html; charset=utf-8"
    )


@docs_bp.post("/upload-template/<veiculo>")
@perm_required("gerenciar_templates")
def upload_template(veiculo):
    user = get_current_user() or {}
    loja = (request.form.get("loja") or user.get("loja") or session.get("loja") or "").strip()

    if not validar_nome_segmento(veiculo) or (loja and not validar_nome_segmento(loja)):
        return jsonify({"ok": False, "msg": "Nome inválido."}), 400
    if not autorizar_loja_templates(loja, user):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403

    arquivo = request.files.get("template")
    if not arquivo or not extensao_valida_upload(arquivo.filename):
        return jsonify({"ok": False, "msg": "Envie um arquivo .docx, .odt, .ods ou .xlsx"}), 400

    from werkzeug.utils import secure_filename
    nome = secure_filename(arquivo.filename)
    if not nome or not extensao_valida_upload(nome):
        return jsonify({"ok": False, "msg": "Nome de arquivo inválido."}), 400

    pasta = _caminho_seguro(_pasta_veiculo(loja, veiculo))
    destino = _caminho_seguro(pasta, nome) if pasta else None
    if pasta is None or destino is None:
        return jsonify({"ok": False, "msg": "Caminho inválido."}), 400

    os.makedirs(pasta, exist_ok=True)
    arquivo.save(destino)
    return jsonify({"ok": True, "arquivo": nome})


@docs_bp.delete("/template/<veiculo>/<nome>")
@perm_required("gerenciar_templates")
def excluir_template(veiculo, nome):
    user = get_current_user() or {}
    loja = (request.args.get("loja") or user.get("loja") or session.get("loja") or "").strip()

    if (
        not validar_nome_segmento(veiculo)
        or not validar_nome_segmento(nome)
        or (loja and not validar_nome_segmento(loja))
        or not eh_template_suportado(nome)
    ):
        return jsonify({"ok": False, "msg": "Arquivo inválido."}), 400
    if not autorizar_loja_templates(loja, user):
        return jsonify({"ok": False, "msg": "Sem permissão para esta loja."}), 403

    caminho = _caminho_seguro(_pasta_veiculo(loja, veiculo), nome)
    if (caminho is None or not os.path.exists(caminho)) and user.get("nivel") == "admin" and loja:
        pasta_legado = _resolver_dir_ci(PASTA_ARQ, veiculo) or os.path.join(PASTA_ARQ, veiculo.upper())
        caminho = _caminho_seguro(pasta_legado, nome)
    if caminho is None or not os.path.exists(caminho):
        return jsonify({"ok": False, "msg": "Arquivo não encontrado"}), 404
    os.remove(caminho)
    return jsonify({"ok": True})
