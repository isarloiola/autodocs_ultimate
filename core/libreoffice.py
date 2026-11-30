"""
core/libreoffice.py — Conversão headless isolada via LibreOffice com controle de concorrência POSIX.
"""
from __future__ import annotations

from contextlib import contextmanager
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

_SOFFICE_PATHS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "soffice",
]


def soffice_exe() -> str | None:
    """Localiza o binário do LibreOffice no Windows ou Linux."""
    for p in _SOFFICE_PATHS:
        if shutil.which(p) or os.path.exists(p):
            return p
    return None


@contextmanager
def libreoffice_slot(max_slots: int = 2):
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


def converter_arquivo_para_pdf(exe: str, arquivo_path: str, out_dir: str, profile_dir: str) -> str:
    """Converte arquivo (.docx, .odt, .ods, .xlsx) para PDF via LibreOffice com perfil isolado."""
    profile_uri = Path(profile_dir).resolve().as_uri()
    with libreoffice_slot():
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


def converter_bytes_para_pdf(conteudo_bytes: bytes, extensao: str = ".docx", nome_base: str = "doc") -> bytes:
    """Salva bytes em diretório temporário isolado, converte para PDF via LibreOffice e retorna bytes."""
    exe = soffice_exe()
    if not exe:
        raise RuntimeError(
            "LibreOffice não encontrado. Instale em https://www.libreoffice.org/download/ "
            "e reinicie o servidor."
        )
    ext = (extensao or ".docx").lower()
    if not ext.startswith("."):
        ext = "." + ext
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in (nome_base or "doc")) or "doc"
    with tempfile.TemporaryDirectory() as tmp:
        profile_dir = os.path.join(tmp, "lo_profile")
        os.makedirs(profile_dir, exist_ok=True)
        arq_path = os.path.join(tmp, safe + ext)
        with open(arq_path, "wb") as f:
            f.write(conteudo_bytes)
        pdf_path = converter_arquivo_para_pdf(exe, arq_path, tmp, profile_dir)
        with open(pdf_path, "rb") as f:
            return f.read()


def documento_para_pdf(doc, nome_base: str, extensao: str = ".docx") -> io.BytesIO:
    """Salva objeto python-docx ou DocumentoPreenchido, converte para PDF e devolve BytesIO."""
    buf = io.BytesIO()
    doc.save(buf)
    pdf_bytes = converter_bytes_para_pdf(buf.getvalue(), extensao=extensao, nome_base=nome_base)
    return io.BytesIO(pdf_bytes)
