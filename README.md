# AutoDocs — Plataforma Web & API-First de Entregas Automotivas

![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-Stateless%20%2F%20API--First-000000?style=for-the-badge&logo=flask)
![Gunicorn](https://img.shields.io/badge/Gunicorn-gthread%20Multi--Worker-499848?style=for-the-badge&logo=gunicorn&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL%20Mode-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Security](https://img.shields.io/badge/Architecture-Zero%20Trust%20%2F%20RBAC-D4AF37?style=for-the-badge)

Sistema corporativo de **gestão, agendamento, geração documental e confirmação de entregas de veículos**, projetado como uma plataforma **100% Web Stateless, API-First e Zero Trust**, pronta para produção em servidores Linux.

---

## Principais Funcionalidades

- **Agendamento & Gestão de Entregas**
  - Fluxo completo de entregas agendadas e concluídas, controle de horários, chassis, propostas (`SR`/`VD`), acessórios, revisões e pendências financeiras/oficina.
  - **Extração Inteligente de PDF (`pdfplumber`)**: leitura automática de DANFE e propostas comerciais com filtro anti-ruído de CNPJs/domínios da própria concessionária.
- **Geração Documental (`.docx`, `.odt`, `.ods`, `.xlsx` → `.zip` / `.pdf`)**
  - Preenchimento automatizado de templates Word (`.docx`), LibreOffice Writer (`.odt`) e LibreOffice Calc (`.ods` / `.xlsx`) por **Loja / Modelo** (`{{ nome }}`, `{{ chassi }}`, `{{ ch1 }}..{{ ch17 }}`, datas por extenso), preservando fórmulas, células mescladas, quebras de linha, caixas de texto, cabeçalhos e rodapés.
  - Download unitário, pacote `.zip` com todos os documentos da entrega ou impressão direta em PDF via **LibreOffice Headless**.
- **Integração Automática com Google Forms Multi-Loja**
  - Envio unitário ou em lote diretamente pela aba **Entregues**, com `forms_url` e `forms_mapping` (JSON) independentes por filial, suporte a formulários multipágina (`fvv`, `pageHistory`), valores fixos por loja e controle visual `forms_enviado`.
- **Vendedores Temporários + Migração Segura**
  - Permite registrar vendas digitando livremente o nome do vendedor (com autocomplete dos nomes existentes na loja) antes mesmo de ele criar conta no sistema.
  - Quando o vendedor cria sua conta, o entregador/admin migra suas entregas em 1 clique — removendo automaticamente o nome temporário ao zerar as pendências.
- **Confirmações Multicanal, Chat & Auditoria**
  - Disparo de confirmações via **E-mail (SMTP por filial)** e **WhatsApp** com histórico auditável.
  - Painel de métricas, solicitações de cadastro/vínculo, chat interno stateless persistido no banco (`chat_sessions`) e trilha completa de logs.

---

## Arquitetura & Segurança (Zero Trust / API-First)

- **RBAC em 5 Níveis com Isolamento por Loja**:
  - `admin`, `entrega-tecnica`, `consultor`, `acessorio` e `vendedor`.
  - Proteção **Anti-IDOR** por recurso (`autorizar_acesso_entrega`): cada usuário acessa exclusivamente as entregas da sua loja ou carteira.
- **Re-validação Contínua (`Zero Trust`)**:
  - Validação no banco a cada requisição (`carregar_usuario_zero_trust`), bloqueio imediato de usuários desativados e revogação instantânea de Bearer Tokens quando a senha é alterada.
- **Endurecimento Web & API**:
  - Senhas com **PBKDF2-SHA256 (260.000 iterações)** e troca obrigatória no primeiro acesso.
  - API v1 (`/api/v1/*`) com autenticação `Authorization: Bearer <token>`, especificação OpenAPI (`/api/v1/openapi.json`) e healthchecks (`/healthz` e `/readyz`).
  - Headers de segurança (`X-Request-ID`, `CSP`, `HSTS`, `X-Frame-Options`, `Cache-Control: no-store` em APIs), proteção CSRF e Rate Limiting (`Flask-Limiter`).

---

## Estrutura do Projeto

```text
autodocs-ultimate/
├── blueprints/              # Rotas web e API v1 (/api/v1/*, entregas, docs, auth, config...)
├── core/                    # App factory, SQLite WAL, Zero Trust, paths seguros, config
├── services/                # Regras de negócio (Word, PDF, Google Forms, SMTP, auth, DB)
├── templates/               # Interfaces HTML5 (Tailwind + Alpine.js + HTMX)
├── static/                  # CSS e scripts JS modulares
├── tests/                   # Suíte automatizada (unittest)
├── lojas/                   # Diretório local de templates (.docx/.odt/.ods/.xlsx) e config.json por filial
├── wsgi.py                  # Entrypoint WSGI para produção
├── gunicorn.conf.py         # Workers gthread e tuning Linux
├── env.example              # Modelo de variáveis de ambiente
└── LINUX_SETUP.md           # Guia completo de deploy com systemd + LibreOffice + Redis
```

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

FLASK_ENV=development python3 -m core.app_factory
```

> Na primeira inicialização, os bancos SQLite (`data/entregas.db` e `data/config.db`) são criados automaticamente com o usuário inicial `admin` (senha padrão `admin123`, com troca obrigatória no primeiro login).

### 2. Produção Linux (Gunicorn)

```bash
gunicorn -c gunicorn.conf.py --bind 0.0.0.0:8082 wsgi:app
```

Consulte [LINUX_SETUP.md](LINUX_SETUP.md) para instalação completa de **LibreOffice**, fontes compatíveis, **Redis** (multi-worker) e serviço `systemd`.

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
| `AUTODOCS_DEFAULT_FORMS_URL` | *(vazio)* | URL padrão opcional de fallback do Google Forms |
| `AUTODOCS_EXCLUIR_CNPJS` | *(vazio)* | CNPJs da empresa separados por vírgula para ignorar no extrator de PDF |

---

## Testes Automatizados

```bash
.venv/bin/python3 -m unittest discover -s tests -v
```

Cobre segurança Zero Trust, isolamento Anti-IDOR entre lojas e vendedores, API v1, persistência stateless de chat, extração de PDF, geração de documentos, envio de Google Forms customizado por loja e fluxo de vendedores temporários + migração.
