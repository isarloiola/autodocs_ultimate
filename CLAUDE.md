# CLAUDE.md

Guia de referência da arquitetura do **AutoDocs** (Web-Only, API-First, Zero Trust, Linux Production).

## Execução

```bash
# Produção Linux (Gunicorn multi-worker)
gunicorn -c gunicorn.conf.py wsgi:app

# Desenvolvimento local
FLASK_ENV=development python flask_app.py

# Instalar dependências
pip install -r requirements.txt

# Executar suíte de testes automatizados
python -m unittest discover -s tests -v
```

## Visão Geral da Arquitetura

**AutoDocs** é uma aplicação **100% Web & API-First**, projetada para implantação escalável em servidores **Linux** (Gunicorn + Nginx/Caddy + Redis opcional), seguindo princípios **Zero Trust**:

- **`wsgi.py` / `gunicorn.conf.py` / `app.py`**: entrypoints para Gunicorn (produção Linux) e Waitress/Flask (desenvolvimento).
- **`flask_app.py`**: Factory Flask com `ProxyFix` (proxy reverso), `X-Request-ID`, headers de segurança, `Cache-Control: no-store` em APIs, error handlers JSON globais e healthchecks `/healthz` e `/readyz`.
- **`core/`**:
  - `core/paths.py`: caminhos absolutos (`BASE_DIR`, `DB_NAME`, `CONFIG_DB`, `PASTA_ARQUIVOS`, `LOG_FILE`, `BACKUPS_DIR`, `SESSION_DIR`), `sanitizar_nome_arquivo()`, `caminho_seguro()`, `validar_nome_segmento()`.
  - `core/db.py`: SQLite com WAL, `synchronous=NORMAL`, `busy_timeout=10000`, `temp_store=MEMORY` e `foreign_keys=ON`.
  - `core/security.py`: Zero Trust (`carregar_usuario_zero_trust()` com re-validação no banco a cada requisição, Bearer tokens stateless via `itsdangerous` com revogação por versão de senha, e `autorizar_acesso_entrega()` anti-IDOR).
  - `core/text_utils.py` e `core/extensions.py`: utilitários e instâncias compartilhadas `csrf` e `limiter`.
- **`blueprints/`**:
  - `api_v1_bp.py`: API-First `/api/v1/*` (`healthz`, `readyz`, `auth/login`, `auth/refresh`, `auth/me`, `entregas`, `openapi.json`).
  - Blueprints web/UI existentes (`auth_bp`, `entregas_bp`, `contatos_bp`, `confirmacoes_bp`, `usuarios_bp`, `dashboard_bp`, `docs_bp`, `configuracoes_bp`, `chat_bp`, `solicitacoes_bp`), com sessões de chat persistidas no banco (`chat_sessions`) para operação stateless multi-worker.
- **`tests/test_autodocs.py`**: suíte automatizada cobrindo segurança Zero Trust, Anti-IDOR, API-First, persistência do chat, banco, relatórios e geração de documentos.
