# AutoDocs — Plataforma Web & API-First de Entregas Automotivas

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-Stateless%20%2F%20API--First-000000?style=for-the-badge&logo=flask)
![Gunicorn](https://img.shields.io/badge/Gunicorn-gthread%20Multi--Worker-499848?style=for-the-badge&logo=gunicorn&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Security](https://img.shields.io/badge/Architecture-Zero%20Trust%20%2F%20RBAC-D4AF37?style=for-the-badge)
![Accessibility](https://img.shields.io/badge/Frontend-Offline--First%20%2F%20WCAG%202.1%20AA-8B5CF6?style=for-the-badge)

Sistema corporativo de **gestão, agendamento, geração documental, entrega digital com assinatura eletrônica e confirmação de entregas de veículos**, projetado como uma plataforma **100% Web Stateless, API-First, Offline-First e Zero Trust**, pronta para produção em servidores Linux.

---

## Principais Funcionalidades

- **Agendamento & Chat Multi-Loja**
  - Fluxo completo de entregas agendadas e concluídas, controle de horários, chassis, propostas (`SR`/`VD`), acessórios, revisões e pendências financeiras/oficina.
  - **Extração Inteligente de NF-e via XML e PDF (`nfe_xml_extractor` / `pdfplumber`)**: suporte multi-marca com filtro anti-ruído de CNPJs e domínios da própria concessionária.
  - **Chatbot Stateless Multi-Loja (`chat_sessions`)** e agendamento/edição direta pelo vendedor configurável por loja (`vendedor_pode_agendar`).
- **Geração Documental (`.docx`, `.odt`, `.ods`, `.xlsx` → `.zip` / `.pdf`)**
  - Preenchimento automatizado de templates Word (`.docx`), LibreOffice Writer (`.odt`) e LibreOffice Calc (`.ods` / `.xlsx`) por **Loja / Modelo**, com placeholders de texto e imagem (`{{ logo_loja }}`, `{{ assinatura_cliente }}`, `{{ assinatura_entregador }}`, `{{ regra_revisao }}`, `{{ ch1 }}..{{ ch17 }}`, datas por extenso), preservando fórmulas, células mescladas, caixas de texto, cabeçalhos e rodapés.
  - Download unitário, pacote `.zip` com todos os documentos da entrega ou conversão direta em PDF via **LibreOffice Headless isolado** (`-env:UserInstallation` + `flock`).
- **Entrega Digital Offline-First (Tablet Wi-Fi)**
  - Trilha paralela otimizada para tablet na rede Wi-Fi da loja (sem dependência de CDNs externas) para coleta de checklist, pesquisa de satisfação, aceite e **assinatura eletrônica obrigatória**.
  - **Documento Padrão** editável globalmente e por loja (inclusive upload de **logo** e regra de **1ª revisão por modelo** editáveis pela equipe da própria loja em escopo isolado).
  - Geração de **Termo PDF imutável com hash SHA-256** e protocolo verificável; preenchimento posterior de checklist/pesquisa gera PDF **Complemento** + **Dossiê completo mesclado** mantendo o Termo original assinado intacto byte a byte.
  - Geração de PDF da Entrega Digital disponível também para vendedores sem marcar o veículo como entregue.
- **Google Forms Multi-Loja, Vendedores Temporários & Gestão Segura de Lojas**
  - Envio unitário ou em lote diretamente pela aba **Entregues**, com `forms_url` e `forms_mapping` (JSON) independentes por filial, suporte a formulários multipágina (`fvv`, `pageHistory`), valores fixos e marcação visual `forms_enviado`.
  - **Vendedores Temporários + Migração Segura**: digitação livre com autocomplete dos nomes existentes na loja e migração em lote quando o vendedor cria sua conta oficial.
  - **Exclusão Segura de Lojas**: diagnóstico prévio de impacto e bloqueios (`HTTP 409`), backup WAL-safe automático e arquivamento em **quarentena `.zip` recuperável**.
- **Confirmações Multicanal, Fila Assíncrona & Observabilidade**
  - Disparo de confirmações via **E-mail (SMTP por filial ou fallback global)** e **WhatsApp** com histórico auditável.
  - **Fila Assíncrona Leve (`/api/v1/jobs*`)**: execução opcional não bloqueante (`?async=1` / `assincrono: true` → `HTTP 202`) para tarefas lentas de rede, compartilhada entre workers via SQLite (`background_jobs`).
  - **Migrations Versionadas (`schema_migrations`)**, suporte opcional a **Redis** com fallback seguro para `cachelib`/`memory://`, e healthchecks `/healthz` + `/readyz` estendido (SQLite, `soffice`, espaço em disco e backend de sessão).

---

## Arquitetura & Segurança (Zero Trust / API-First)

- **RBAC em 6 Níveis com Isolamento por Loja**:
  - `admin`, `admin-operacional` (com proteção **anti-escalonamento**), `entrega-tecnica`, `consultor`, `acessorio` e `vendedor`.
  - Proteção **Anti-IDOR** por recurso (`autorizar_acesso_entrega`) aplicada em entregas, documentos e Entrega Digital.
- **Re-validação Contínua (`Zero Trust`)**:
  - Validação no banco a cada requisição (`carregar_usuario_zero_trust`), bloqueio imediato de usuários desativados e revogação instantânea de Bearer Tokens quando a senha é alterada.
- **Frontend 100% Offline-First & Acessibilidade**:
  - Assets locais em `static/vendor/` (Alpine.js + Tailwind CSS locais), **zero CDNs externas**, **CSP estrita local** e conformidade **WCAG 2.1 AA** (`:focus-visible`, `aria-live`, modal acessível e `prefers-reduced-motion`).
- **Endurecimento Web & API**:
  - Senhas com **PBKDF2-SHA256 (260.000 iterações)** e troca obrigatória da senha inicial no primeiro acesso.
  - API v1 (`/api/v1/*`, `/api/v1/jobs*`) com autenticação `Authorization: Bearer <token>` e especificação OpenAPI (`/api/v1/openapi.json`).
  - Headers de segurança (`X-Request-ID`, `CSP`, `HSTS`, `X-Frame-Options`, `Cache-Control: no-store` em APIs), proteção CSRF, prevenção de Path Traversal (`core/paths.py`) e Rate Limiting (`Flask-Limiter`).

---

## Estrutura do Projeto

```text
autodocs-ultimate/
├── blueprints/
│   ├── configuracoes/       # Rotas modulares (sistema, lojas, doc padrão)
│   └── ...                  # Rotas web, Entrega Digital, Chat, Docs e API v1 (/api/v1/*)
├── core/                    # App factory, SQLite WAL, Zero Trust, paths seguros, LibreOffice, health
├── services/
│   ├── auth/                # RBAC, repositórios de usuários, vínculos, solicitações e auditoria
│   ├── repositories/        # Migrations versionadas e repositórios SQLite/Filesystem
│   └── ...                  # Gerador Office, Entrega Digital, extratores XML/PDF, chat engine, task queue
├── templates/               # Templates Jinja2 modulares (com partials em templates/configuracoes/)
├── static/
│   ├── css/                 # Estilos modulares (autodocs.css, entrega_digital.css)
│   ├── js/                  # core/api.js, core/trocar_senha.js e scripts por página em pages/
│   └── vendor/              # Alpine.js e Tailwind locais (100% offline-first, sem CDNs)
├── tests/                   # Suíte modularizada por domínio e contratos RBAC (base_case.py)
├── docs/                    # Arquitetura viva (ARCHITECTURE.md) e convenções (AI_CONVENTIONS.md)
├── scripts/
│   └── check.sh             # Gate completo: py_compile, scandir, higiene Git anti-vazamento, Ruff e testes
├── lojas/                   # Diretório local de templates e config.json por filial (ignorado no Git)
├── wsgi.py                  # Entrypoint WSGI para produção
├── gunicorn.conf.py         # Workers gthread e tuning Linux
├── env.example              # Modelo de variáveis de ambiente
├── SECURITY.md              # Política de segurança e checklist de produção
└── LINUX_SETUP.md           # Guia de deploy com systemd + LibreOffice + Redis
```

---

## Documentação Técnica & Segurança

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — visão em camadas, matriz RBAC completa, tabelas SQLite e fluxos principais.
- [SECURITY.md](SECURITY.md) — controles nativos, recomendações de deploy seguro e reporte de vulnerabilidades.
- [LINUX_SETUP.md](LINUX_SETUP.md) — passo a passo de implantação em servidores Linux (Ubuntu/Debian).
- [docs/AI_CONVENTIONS.md](docs/AI_CONVENTIONS.md) — padrões de engenharia, limites por arquivo e checklist operacional.

---

## Como Executar

### 1. Desenvolvimento Local

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp env.example .env
# Gere uma SECRET_KEY segura:
python3 -c "import secrets; print(secrets.token_hex(32))"

FLASK_ENV=development python3 wsgi.py
```

> Na primeira inicialização, os bancos SQLite (`data/entregas.db` e `data/config.db`) são criados automaticamente com o usuário inicial `admin` (usando `AUTODOCS_ADMIN_DEFAULT_PASSWORD` do `.env` ou `admin123` em desenvolvimento, com **troca obrigatória no primeiro login**).

### 2. Produção Linux (Gunicorn)

```bash
gunicorn -c gunicorn.conf.py --bind 0.0.0.0:8082 wsgi:app
```

Consulte [LINUX_SETUP.md](LINUX_SETUP.md) para instalação completa de **LibreOffice** (Writer + Calc), fontes compatíveis, **Redis** (multi-worker) e serviço `systemd`.

---

## Configuração por Loja (Multi-Filial)

Cada filial criada em **Configurações → Lojas & Documentos** armazena seus templates `.docx`, `.odt` (LibreOffice Writer), `.ods` (Calc) e `.xlsx` em `lojas/<LOJA>/<MODELO>/` e seus parâmetros locais em `lojas/<LOJA>/config.json` (não versionados no Git):

```json
{
  "cnpj": "00.000.000/0001-00",
  "dominio": "exemplo.com.br",
  "app_name": "App Cliente",
  "forms_url": "https://docs.google.com/forms/d/e/SEU_FORM_ID/formResponse",
  "forms_mapping": "{\"vendedor\":\"entry.111\",\"nome\":\"entry.222\",\"chassi\":\"entry.333\",\"data_entrega\":\"entry.444\",\"pageHistory\":\"0,1\",\"fvv\":\"1\",\"valores_fixos\":{\"entry.555\":\"Unidade Matriz\"}}"
}
```

---

## Variáveis de Ambiente (`env.example`)

| Variável | Padrão | Descrição |
|---|---|---|
| `SECRET_KEY` | — | Chave criptográfica para sessões e assinatura dos Bearer Tokens |
| `FLASK_ENV` | `production` | Ambiente (`development` ou `production`) |
| `PORT` | `5000` | Porta HTTP quando executado via app factory / Gunicorn |
| `API_TOKEN_TTL` | `28800` | Validade do token Bearer em segundos (8h padrão) |
| `SESSION_COOKIE_SECURE` | `false` | Defina `true` atrás de proxy reverso com HTTPS |
| `TRUSTED_PROXIES` | `1` | Quantidade de proxies confiáveis para `ProxyFix` |
| `REDIS_URL` | *(vazio)* | URL Redis opcional para sessões e rate-limiting distribuídos |
| `AUTODOCS_TASK_WORKERS` | `2` | Workers da fila assíncrona leve (`/api/v1/jobs*`) |
| `AUTODOCS_MIN_DISK_MB` | `100` | Espaço mínimo livre em disco verificado pelo `/readyz` |
| `AUTODOCS_ADMIN_DEFAULT_PASSWORD` | *(vazio)* | Senha inicial do `admin` no primeiro boot (fallback `admin123` em dev) |
| `AUTODOCS_DEFAULT_FORMS_URL` | *(vazio)* | URL padrão opcional de fallback do Google Forms |
| `AUTODOCS_EXCLUIR_CNPJS` | *(vazio)* | CNPJs da empresa separados por vírgula para ignorar no extrator de NF-e |

---

## Testes Automatizados & Gate de Qualidade

```bash
# Gate completo (compilação, os.scandir, higiene Git anti-vazamento, Ruff opcional e testes)
./scripts/check.sh

# Ou apenas a suíte unittest com detecção estrita de vazamentos de recursos:
.venv/bin/python3 -W error::ResourceWarning -m unittest discover -s tests -v
```

Cobre segurança Zero Trust, matriz RBAC dos 6 perfis (incluindo anti-escalonamento), isolamento Anti-IDOR entre lojas e vendedores, API v1, fila assíncrona (`/api/v1/jobs*`), Entrega Digital (SHA-256, Documento Padrão, logo e regra de revisão em 3 níveis), extração XML/PDF, geração `.docx`/`.odt`/`.ods`/`.xlsx`, exclusão segura com quarentena `.zip` e contrato offline-first anti-CDN.
