# Arquitetura do AutoDocs

Documento vivo da arquitetura do **AutoDocs** (`apps/autodocs-ultimate`). Reflete o estado real do código e o roadmap de evolução modular.

---

## 1. Visão Geral em Camadas

```text
  [Navegador / Tablet Wi-Fi / Cliente API]
                    │
                    ▼
          wsgi.py + gunicorn.conf.py
                    │
                    ▼
        core/app_factory.py (Flask Factory)
          ├── ProxyFix + X-Request-ID + CSP + Cache-Control (/api/)
          ├── Sessão (cachelib ou Redis) + CSRFProtect + Limiter
          └── Zero Trust before_request (carregar_usuario_zero_trust)
                    │
                    ▼
        blueprints/ (Camada HTTP & Validação de Permissão)
          ├── Web UI + configuracoes/ (sistema, lojas, doc_padrao)
          ├── chat_bp.py -> services/chat_engine.py (Stateless)
          ├── /api/v1/* (api_v1_bp.py — Bearer Token stateless)
          └── /entrega-digital/* (assinaturas_bp.py — Tablet Offline-First)
                    │
                    ▼
        services/ (Regras de Negócio, Documentos & Repositórios)
          ├── auth/ (rbac, users_repo, vinculos_repo, solicitacoes_repo, audit)
          ├── repositories/ (migrations, config, entregas, entrega_digital,
          │                  lojas_fs, chat, vendedores; fachada em database.py)
          ├── chat_engine.py + task_queue.py + contacts_db.py
          ├── Documentos Office & Entrega Digital
          │     (word_generator.py, documento_padrao.py, assinatura_service.py,
          │      pdf_extractor.py, nfe_xml_extractor.py, html_report.py)
          └── email_sender.py, forms_sender.py, whatsapp_sender.py + integracoes/
                    │
                    ▼
        core/ (Infraestrutura Pura) & Armazenamento Local
          ├── db.py (WAL), paths.py (anti-traversal), security.py (Anti-IDOR)
          ├── health.py (/readyz), libreoffice.py (soffice + flock), checklist_padrao.py
          └── data/entregas.db | data/config.db | data/assinaturas/ | lojas/
```

---

## 2. Entrypoints e Operação Linux

- **`wsgi.py`**: instancia `app = create_app(...)` para Gunicorn em produção (`gunicorn -c gunicorn.conf.py wsgi:app`) ou servidor de desenvolvimento (`FLASK_ENV=development python3 wsgi.py`).
- **`gunicorn.conf.py`**: worker class `gthread`, workers calculados por CPU (`min(4, max(2, cpu))`, padrão `WEB_CONCURRENCY`), `6` threads por worker, `timeout = 90`, `max_requests = 1000`.
- **Healthchecks**:
  - `GET /healthz`: liveness (`{"status": "alive"}`).
  - `GET /readyz` e `GET /api/v1/readyz` (`core/health.py`): readiness verificando SQLite (`SELECT 1`), disponibilidade de `soffice`, espaço livre em disco (`AUTODOCS_MIN_DISK_MB`, padrão `100 MB`) e backend de sessão ativo (`cachelib` ou `redis`).
- **Cache de sessões (`flask_session/`) e Redis opcional**: no boot de cada worker em modo `cachelib`, `_limpar_sessoes_expiradas()` limpa arquivos com idade superior a `PERMANENT_SESSION_LIFETIME + 300s`. Com `REDIS_URL` configurado e ativo (`resolver_config_redis()` em `core/config.py`), sessões e Rate Limiting ficam unificados entre todos os workers, com fallback seguro para `cachelib`/`memory://` se o Redis estiver indisponível.

---

## 3. Hierarquia RBAC e Permissões (`services/auth/`)

Ordem crescente definida em `HIERARQUIA`:
`vendedor` → `acessorio` → `consultor` → `entrega-tecnica` → `admin-operacional` → `admin`

| Perfil | Escopo de Lojas | Principais Capacidades | Restrições Chave |
| :--- | :--- | :--- | :--- |
| **`vendedor`** | Próprias entregas | Ver próprias entregas, confirmar presença, gerar docs/relatórios, agendar via Chat, **Entrega Digital** (PDF assinado salvo no servidor) e agendar/editar diretamente suas próprias entregas `'agendado'` quando `vendedor_pode_agendar` estiver habilitado na sua loja | Não acessa entregas de terceiros (Anti-IDOR); não edita entregas já concluídas (`entregue`); não marca veículo como entregue |
| **`acessorio`** | Lojas autorizadas (`*` ou lista) | Ver entregas no escopo e atualizar status de acessórios | Não cria/edita entrega completa |
| **`consultor`** | Lojas autorizadas (`*` ou lista) | Leitura multi-loja, histórico, dashboard, exportação e relatórios | Somente leitura (sem mutações) |
| **`entrega-tecnica`** | Própria loja | CRUD de entregas da loja, confirmar entrega, marcar veículo como entregue, Google Forms, templates, **logo, regra de 1ª revisão por modelo e Documento Padrão da própria loja**, contatos, backup, **Entrega Digital** | Isolado à própria loja; sem admins/config global |
| **`admin-operacional`** | Todas (`*`) | Gestão operacional multi-loja, aprovação de contas/vínculos de não-admins, consulta de lojas/Documento Padrão, Entrega Digital | **Anti-escalonamento**: não edita configs de lojas/SMTP/sistema, não exclui lojas, não gerencia admins |
| **`admin`** | Todas (`*`) | Acesso total (`configurar_lojas`, `excluir_loja`, `restaurar_backup`, `configurar_sistema`, `gerenciar_doc_padrao`, `gerenciar_admins`) | Única role que altera Documento Padrão, configs estruturais e exclui lojas |

Regras adicionais aplicadas em [`core/security.py`](../core/security.py):
- `carregar_usuario_zero_trust()`: re-valida usuário ativo no SQLite em toda requisição e invalida Bearer tokens quando o hash da senha muda (`_token_version`).
- `autorizar_acesso_entrega()`: controle por recurso (Anti-IDOR) aplicado em entregas, geração de documentos e Entrega Digital.
- `pode_gerenciar_alvo_usuario()`: impede `admin-operacional` de criar/editar/remover usuários `admin` ou `admin-operacional`.

---

## 4. Persistência SQLite e Arquivos

### 4.1 Banco Principal (`data/entregas.db` — WAL Mode + FK ON)
- **`entregas`**: fila principal de agendamentos/entregas (`status`, `loja`, `veiculo`, `chassi`, `vendedor`, `acessorios`, `revisao`, etc.).
- **`confirmacoes_entrega`**: histórico de envios/confirmações de presença (WhatsApp / Forms).
- **`templates_mensagem`**: modelos de mensagens de confirmação.
- **`contatos`**: agenda de contatos e vendedores/consultores por loja.
- **`usuarios`**, **`vendedor_gerentes`**, **`solicitacoes_cadastro`**, **`solicitacoes_vinculo`**: contas, hierarquia, vínculo de vendedores multi-loja e aprovações.
- **`chat_sessions`**, **`agendamentos_chat`**: estado stateless do chatbot entre workers Gunicorn.
- **`entregas_digitais`**: estado paralelo da Entrega Digital por `entrega_id` (km, emplacamento, status do app, rodas, ressalvas, status de checklist/pesquisa, regra de revisão efetiva).
- **`assinaturas_documentos`**: trilha imutável append-only dos PDFs gerados (`termo_assinado`, `complemento`, `dossie_completo`) com protocolo e `sha256`.
- **`assinaturas_usuarios`**: assinatura reutilizável do entregador técnico.
- **`log_alteracoes`**, **`log_acesso`**: trilhas de auditoria operacional e autenticação.
- **`background_jobs`**: estado das tarefas assíncronas leves (`services/task_queue.py`) compartilhado entre workers (`GET /api/v1/jobs*`).
- **`schema_migrations`**: registro idempotente das versões de schema aplicadas (`001` a `005`).

### 4.2 Banco de Configurações (`data/config.db`) e Sistema de Arquivos
- Tabela `configuracoes(chave, valor)`:
  - `lojas_config`: parâmetros por filial (`cnpj`, `dominio`, `app_name`, `tem_app`, `regra_revisao`, `regras_revisao_modelos`, `doc_padrao_override`, `exibir_pesquisa_entrega`, `vendedor_pode_agendar`, `logo_arquivo`, SMTP customizado, Google Forms).
  - `doc_padrao_global`: schema editável do Documento Padrão Geral (cabeçalho, grupos/itens de checklist, notas/perguntas de pesquisa, cláusulas legais).
  - Chaves legadas/globais (`ultimo_backup`, `cnpjs_loja`, `dominios_email_loja`, `nomes_loja`, SMTP fallback).
- Pastas locais:
  - `lojas/<LOJA>/<MODELO>/`: templates `.docx`, `.odt`, `.ods`, `.xlsx` e logo `lojas/<LOJA>/logo.png` (+ `config.json` espelho).
  - `data/assinaturas/<LOJA>/<YYYY>/<MM>/`: PDFs permanentes da Entrega Digital.
  - `backups/`: backups WAL-safe de banco e quarentena `.zip` de lojas excluídas.

---

## 5. Fluxos Principais do Sistema

1. **Agendamento & Chat Multi-Loja (`/entregas`, `/chat`)**:
   - Extração de NF-e via XML ou PDF multi-marca (`nfe_xml_extractor.py`, `pdf_extractor.py`).
   - Vendedores multi-loja operam via vínculos em `vendedor_gerentes` e vendedores temporários com migração em lote ao criar conta oficial.
2. **Trilha Tradicional de Documentos (`/docs`, `/entregas`)**:
   - Preenche templates `.docx`, `.odt`, `.ods` e `.xlsx` preservando placeholders de texto e imagens (`{{ logo_loja }}`, `{{ assinatura_cliente }}`, `{{ assinatura_entregador }}`, `{{ regra_revisao }}`, etc.).
   - Converte para PDF via LibreOffice headless isolado (`-env:UserInstallation` + `flock` em `core/libreoffice.py`) ou empacota em `.zip`.
3. **Trilha Paralela de Entrega Digital (`/entrega-digital`)**:
   - Funciona no tablet conectado ao Wi-Fi local da loja sem dependência externa (`static/css/entrega_digital.css`, `static/js/entrega_digital.js`).
   - Checklist e Pesquisa podem ser pulados na entrega; aceite e assinatura eletrônica do cliente são obrigatórios.
   - Gera Termo PDF imutável com SHA-256 em `data/assinaturas/`; preenchimento posterior gera PDF Complemento + Dossiê mesclado (`pypdf`) mantendo o Termo original intacto byte a byte.
   - Regra da 1ª revisão resolvida em 3 níveis: **Modelo → Loja → Global** (`core/checklist_padrao.py`).
4. **Exclusão Segura de Lojas (`/configuracoes/lojas`)**:
   - Diagnóstico prévio de impacto/bloqueios (`409` se houver dependências ativas), backup WAL-safe automático e arquivamento recuperável em quarentena `.zip`.
5. **Integração ERP NBS *(planejada — Fase 2)***:
   - Especificação completa mantida em `/home/agydev/projetos/docs/integracao-nbs/` para futura implementação de `services/integracoes/nbs/`.

---

## 6. Roadmap de Reorganização Arquitetural

- **Fase 0 (Concluída):** Backup WAL-safe pré-reorg, commit baseline da Entrega Digital, atualização de `requirements.txt`, eliminação de vazamentos `os.scandir` e limpeza automática de `flask_session/`.
- **Fase 1 (Concluída):** Documentação viva (`CLAUDE.md`, `docs/ARCHITECTURE.md`, `docs/AI_CONVENTIONS.md`), `pyproject.toml` (Ruff) e gate `./scripts/check.sh`.
- **Fase 2 (Concluída):** Modularização do backend (`services/database.py` → `services/repositories/` com `schema_migrations`, `services/auth.py` → `services/auth/`, extração de `services/chat_engine.py`, pacote `blueprints/configuracoes/` e namespace `services/integracoes/`).
- **Fase 3 (Concluída):** Modularização do frontend (`templates/configuracoes.html` em 5 partials + `static/js/pages/*`, `templates/dashboard.html` → `static/js/pages/dashboard.js`, `templates/base.html` → `static/js/core/trocar_senha.js`), wrapper `static/js/core/api.js`, substituição de CDNs externas por `static/vendor/` (CSP 100% local) e melhorias WCAG 2.1 AA (`:focus-visible`, `aria-live="polite"`, `Esc` em modal e `prefers-reduced-motion`).
- **Fase 4 (Concluída):** Fila assíncrona leve (`services/task_queue.py` + `background_jobs` + `/api/v1/jobs*`), envio opcional não bloqueante em e-mails/Google Forms (`?async=1` / `assincrono: true`), fallback seguro de `REDIS_URL` (`core/config.py`), migration `005_indices_compostos_e_jobs` e `/readyz` estendido (`core/health.py`).
- **Fase 5 (Concluída):** Decomposição de `tests/test_autodocs.py` por domínio sobre `tests/base_case.py` (`test_auth_rbac.py`, `test_entregas_api.py`, `test_chat_multiloja.py`, `test_documentos_office.py`, `test_lojas_quarentena.py`, `test_security_zero_trust.py`, `test_operacao_fase4.py`, `test_assinaturas.py`) + matriz de contrato RBAC cobrindo todos os 6 perfis.
