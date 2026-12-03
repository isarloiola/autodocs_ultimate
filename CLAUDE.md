# CLAUDE.md

Guia de referência rápida do **AutoDocs** (Web App & API-First, Zero Trust, Linux Production).

> Antes de fazer mudanças estruturais ou criar novos arquivos, consulte também:
> - [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — mapa de módulos, RBAC, tabelas SQLite e fluxos principais.
> - [docs/AI_CONVENTIONS.md](docs/AI_CONVENTIONS.md) — regras de código, limites por arquivo, armadilhas conhecidas e checklist de I.A.

---

## Comandos Essenciais

```bash
# Gate completo (sintaxe + verificações estáticas + testes com -W error::ResourceWarning)
./scripts/check.sh

# Suíte de testes diretamente
.venv/bin/python3 -m unittest discover -s tests -v

# Desenvolvimento local
FLASK_ENV=development .venv/bin/python3 wsgi.py

# Produção Linux (Gunicorn gthread multi-worker)
.venv/bin/gunicorn -c gunicorn.conf.py --bind 0.0.0.0:8082 wsgi:app

# Reload sem derrubar conexões (ATENÇÃO: enviar HUP ao processo Python master, NÃO ao /bin/sh -c)
ps -eo pid,ppid,cmd | grep "gunicorn.*8082" | grep -v grep
kill -HUP <MASTER_PID_PYTHON>

# Healthchecks após reload
curl -fsS http://127.0.0.1:8082/healthz && echo ""
curl -fsS http://127.0.0.1:8082/readyz && echo ""
```

---

## Visão Geral da Arquitetura

- **Entrypoints:** `wsgi.py`, `gunicorn.conf.py`, `core/app_factory.py` (`create_app()`, `ProxyFix`, headers de segurança/CSP, `X-Request-ID`, handlers JSON globais, limpeza de sessões expiradas e healthchecks `/healthz` e `/readyz`).
- **`core/`** — infraestrutura pura e configuração base:
  - `paths.py`: caminhos absolutos (`BASE_DIR`, `DB_NAME`, `CONFIG_DB`, `PASTA_ARQUIVOS`, `ASSINATURAS_DIR`, `BACKUPS_DIR`, `SESSION_DIR`), `caminho_seguro()`, `validar_nome_segmento()`, `sanitizar_nome_arquivo()`.
  - `db.py`: SQLite com WAL, `synchronous=NORMAL`, `busy_timeout=10000`, `temp_store=MEMORY` e `foreign_keys=ON`.
  - `config.py` (com fallback seguro de `REDIS_URL`), `extensions.py`, `health.py` (`/readyz` estendido: SQLite + `soffice` + disco), `logging.py`, `text_utils.py`.
  - `security.py`: Zero Trust (`carregar_usuario_zero_trust()` re-validado no banco a cada requisição, Bearer tokens `itsdangerous` invalidados por versão da senha, `autorizar_acesso_entrega()`, `autorizar_loja_templates()`, `resolver_escopo_usuario()`).
  - `libreoffice.py`: conversão headless para PDF via `soffice` isolado (`-env:UserInstallation`) com `flock`.
  - `checklist_padrao.py`: schema do Documento Padrão Geral + personalização por loja (`doc_padrao_global` / `doc_padrao_override`), resolução em 3 níveis de revisão (Modelo → Loja → Global), presets de 1ª revisão e logos de loja.
- **`services/`** — regras de negócio e persistência modularizada:
  - `repositories/`: `migrations.py` (`schema_migrations` `001`..`005`), `config_repo.py`, `entregas_repo.py`, `entrega_digital_repo.py`, `lojas_fs_repo.py` (lojas, quarentena, backups WAL-safe), `chat_repo.py`, `vendedores_repo.py` e `_ctx.py` (`services/database.py` atua como fachada compatível).
  - `auth/`: `rbac.py` (hierarquia `vendedor` → `acessorio` → `consultor` → `entrega-tecnica` → `admin-operacional` → `admin`), `users_repo.py`, `vinculos_repo.py`, `solicitacoes_repo.py`, `audit.py` e `_ctx.py`.
  - `chat_engine.py`: máquina de estados conversacional stateless do chatbot.
  - `task_queue.py`: fila assíncrona leve com retry/backoff e estado em `background_jobs` (`/api/v1/jobs/*`).
  - `integracoes/`: namespace reservado para integrações externas (ex.: futura `services/integracoes/nbs/`).
  - `word_generator.py` (`.docx`, `.odt`, `.ods`, `.xlsx` + tags de texto e imagens `{{ logo_loja }}`, `{{ assinatura_cliente }}`, `{{ assinatura_entregador }}`).
  - `documento_padrao.py` e `assinatura_service.py` (trilha paralela de Entrega Digital: Termo PDF imutável com SHA-256, Complemento posterior e Dossiê completo sem alterar o original).
  - `pdf_extractor.py`, `nfe_xml_extractor.py`, `html_report.py`, `contacts_db.py`, `email_sender.py`, `forms_sender.py`, `whatsapp_sender.py`.
- **`blueprints/`** — camada HTTP/API fina:
  - `api_v1_bp.py` (`/api/v1/*`, `/api/v1/jobs/*`, OpenAPI), `assinaturas_bp.py` (`/entrega-digital/*`), `auth_bp.py`, `chat_bp.py` (delega para `chat_engine.py`), `configuracoes/` (`sistema_routes.py`, `lojas_routes.py`, `doc_padrao_routes.py`, `helpers.py` com fachada em `configuracoes_bp.py`), `confirmacoes_bp.py`, `contatos_bp.py`, `dashboard_bp.py`, `docs_bp.py`, `entregas_bp.py`, `solicitacoes_bp.py`, `usuarios_bp.py`.
- **`templates/` & `static/`** — Frontend 100% local (sem CDNs externas) & WCAG 2.1 AA:
  - `static/vendor/`: `alpine.min.js` e `tailwindcss-play.js` servidos localmente.
  - `static/js/core/`: `api.js` (`apiFetch` centralizado) e `trocar_senha.js`.
  - `static/js/pages/`: scripts extraídos por página (`configuracoes.js`, `dashboard.js`, `chat.js`, `entregues.js`, `contatos.js`, `pendencias.js`, `revisoes.js`, `solicitacoes.js`, `usuarios.js`, `solicitacoes_cadastro.js`, `login.js`, `cadastrar.js`, `forcar_trocar_senha.js`).
  - `templates/configuracoes/`: partials modulares por aba/modal (`_tab_lojas.html`, `_tab_doc_padrao.html`, `_tab_sistema.html`, `_modal_exclusao.html`, `_modal_ajuda.html`).
- **`tests/`** — suíte modularizada por domínio (`base_case.py` compartilhada):
  - `test_auth_rbac.py` (RBAC, isolamento multi-loja e matriz de contrato dos 6 perfis), `test_entregas_api.py`, `test_chat_multiloja.py`, `test_documentos_office.py`, `test_lojas_quarentena.py`, `test_security_zero_trust.py`, `test_operacao_fase4.py` (fila leve, migration `005`, Redis fallback, `/readyz` estendido) e `test_assinaturas.py` (Entrega Digital, Documento Padrão, logos, regras 3 níveis, sessões, `schema_migrations` e contrato offline-first anti-CDN).

---

## Regras Inegociáveis de Segurança e Produção

1. **Nunca versionar dados de produção**: `*.db`, `*.db-wal`, `*.db-shm`, `.env`, `lojas/*` (exceto `.gitkeep`), `data/`, `backups/`, `logs/`, `flask_session/`.
2. **Backup sempre WAL-safe**: usar `sqlite3.Connection.backup` (`_backup_sqlite_wal_safe()`), nunca copiar `.db` direto enquanto houver escrita.
3. **Toda alteração exige gate verde**: rodar `./scripts/check.sh` antes de recarregar Gunicorn ou commitar.
