#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-$ROOT_DIR/.venv/bin/python3}"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="python3"
fi

echo "==> [1/5] Compilação de sintaxe Python (py_compile)"
mapfile -t PY_FILES < <(find core services blueprints tests wsgi.py -type f -name "*.py" | sort)
"$PYTHON_BIN" -m py_compile "${PY_FILES[@]}"
echo "    OK (${#PY_FILES[@]} arquivos compilados)"

echo "==> [2/5] Verificação de os.scandir() protegido por 'with'"
"$PYTHON_BIN" - <<'PY'
import glob, re, sys

violacoes = []
for pasta in ("core", "services", "blueprints"):
    for path in sorted(glob.glob(f"{pasta}/**/*.py", recursive=True)):
        with open(path, encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, 1):
                if "scandir(" in line and not re.search(r"\bwith\b.*scandir\(", line):
                    violacoes.append(f"{path}:{lineno}: {line.strip()}")

if violacoes:
    print("ERRO: chamadas os.scandir() sem context manager 'with':", file=sys.stderr)
    for v in violacoes:
        print("  -", v, file=sys.stderr)
    sys.exit(1)
print("    OK (0 chamadas os.scandir sem 'with')")
PY

echo "==> [3/5] Verificação de higiene Git (sem arquivos sensíveis ou vazamentos)"
"$PYTHON_BIN" - <<'PY'
import fnmatch, os, re, subprocess, sys

try:
    tracked = subprocess.check_output(["git", "ls-files"], text=True).splitlines()
except Exception as exc:
    print(f"ERRO ao executar git ls-files: {exc}", file=sys.stderr)
    sys.exit(1)

bloqueados = [
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    ".env",
    ".env.*",
    "lojas/*",
    "data/*",
    "flask_session/*",
    "backups/*",
]
excecoes = {".env.example", "env.example", "lojas/.gitkeep", "data/.gitkeep"}

achados = []
for f in tracked:
    if f in excecoes:
        continue
    if any(fnmatch.fnmatch(f, pat) for pat in bloqueados):
        achados.append(f)

if achados:
    print("ERRO: arquivos sensíveis ou de runtime rastreados no Git:", file=sys.stderr)
    for a in achados:
        print("  -", a, file=sys.stderr)
    sys.exit(1)

EXTENSOES_BINARIAS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".pdf",
    ".woff", ".woff2", ".ttf", ".eot", ".zip", ".docx", ".odt", ".ods", ".xlsx",
}
PADROES_PROIBIDOS = [
    ("caminho local absoluto", re.compile(r"(/home/|/Users/|C:\\Users\\)")),
    ("chave privada", re.compile(r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("IP privado 192.168.x.x", re.compile(r"(?<![0-9.])192\.168\.\d+\.\d+(?![0-9.])")),
    ("IP privado 172.16-31.x.x", re.compile(r"(?<![0-9.])172\.(1[6-9]|2\d|3[01])\.\d+\.\d+(?![0-9.])")),
    ("ID real do Google Forms", re.compile(r"docs\.google\.com/forms/d/e/[A-Za-z0-9_-]{25,}")),
]
REGEX_IP_10 = re.compile(r"(?<![0-9.])10\.\d+\.\d+\.\d+(?![0-9.])")

vazamentos = []
for f in tracked:
    if f == "scripts/check.sh" or f.startswith("static/vendor/"):
        continue
    _, ext = os.path.splitext(f.lower())
    if ext in EXTENSOES_BINARIAS or not os.path.isfile(f):
        continue
    with open(f, "rb") as raw_fh:
        raw = raw_fh.read()
    if b"\x00" in raw:
        continue
    texto = raw.decode("utf-8", errors="ignore")
    for lineno, linha in enumerate(texto.splitlines(), 1):
        for desc, pat in PADROES_PROIBIDOS:
            if pat.search(linha):
                vazamentos.append(f"{f}:{lineno}: [{desc}] {linha.strip()[:120]}")
        if not f.startswith("tests/") and REGEX_IP_10.search(linha):
            vazamentos.append(f"{f}:{lineno}: [IP privado 10.x.x.x] {linha.strip()[:120]}")

if vazamentos:
    print("ERRO: possíveis dados internos/sensíveis detectados em arquivos rastreados:", file=sys.stderr)
    for v in vazamentos:
        print("  -", v, file=sys.stderr)
    sys.exit(1)

print(f"    OK ({len(tracked)} arquivos rastreados, 0 arquivos sensíveis e 0 vazamentos de conteúdo)")
PY

echo "==> [4/5] Lint estático (Ruff)"
RUFF_BIN=""
if [ -x "$ROOT_DIR/.venv/bin/ruff" ]; then
  RUFF_BIN="$ROOT_DIR/.venv/bin/ruff"
elif command -v ruff >/dev/null 2>&1; then
  RUFF_BIN="$(command -v ruff)"
fi

if [ -n "$RUFF_BIN" ]; then
  "$RUFF_BIN" check core services blueprints tests wsgi.py
  echo "    OK (Ruff)"
else
  echo "    AVISO: ruff não instalado neste ambiente (opcional; execute 'pip install ruff' para ativar)"
fi

echo "==> [5/5] Suíte de testes automatizados (-W error::ResourceWarning)"
"$PYTHON_BIN" -W error::ResourceWarning -m unittest discover -s tests -v
echo "==> Tudo aprovado!"
