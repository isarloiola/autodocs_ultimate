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

echo "==> [3/5] Verificação de higiene Git (sem arquivos sensíveis rastreados)"
"$PYTHON_BIN" - <<'PY'
import fnmatch, subprocess, sys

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
excecoes = {".env.example", "env.example", "lojas/.gitkeep"}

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
print(f"    OK ({len(tracked)} arquivos rastreados, 0 sensíveis)")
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
