# Convenções de Engenharia e Guia para I.A. (`AI_CONVENTIONS.md`)

Regras objetivas para manter o **AutoDocs** organizado, escalável, seguro e fácil de evoluir por desenvolvedores ou agentes de I.A.

---

## 1. Tamanho, Coesão e Limites por Arquivo

- **Meta de tamanho por módulo:** manter arquivos Python e JS abaixo de **~450 linhas** (exceção apenas para catálogos/schemas estáticos ou testes legados em migração).
- Ao adicionar funcionalidade em um arquivo que já passou de 500 linhas, **extraia um módulo/helper coeso** antes de aumentar o monólito.
- **Responsabilidade única:**
  - `blueprints/` apenas valida parâmetros, verifica permissão (`@require_auth` / `@require_perm` / `@login_required` / `@perm_required`), delega ao `services/` e serializa resposta HTTP/JSON.
  - Regras de negócio, parsing, geração de arquivos e consultas SQL ficam em `services/` ou `core/`.

---

## 2. Banco de Dados, Sistema de Arquivos e Recursos

- **Conexões SQLite:** usar exclusivamente `with get_db_conn(...) as conn:` ou `with get_config_conn(...) as conn:` de [`core/db.py`](../core/db.py). Nunca abrir `sqlite3.connect()` solto fora de helpers WAL-safe fechados no `finally`.
- **Backups:** toda cópia de banco em execução deve usar `sqlite3.Connection.backup()` (compatível com WAL).
- **Varredura de pastas (`os.scandir`):** **sempre** usar context manager:
  ```python
  with os.scandir(pasta) as it:
      for entry in it:
          ...
  ```
  (Verificado automaticamente em `./scripts/check.sh`.)
- **Prevenção de Path Traversal:** qualquer segmento vindo de rota/JSON/upload (nome de loja, modelo, arquivo) deve passar por `validar_nome_segmento()` e `caminho_seguro()` em [`core/paths.py`](../core/paths.py).

---

## 3. Segurança Zero Trust e RBAC

- **Autenticação contínua:** rotas protegidas devem depender de `core.security.get_current_user()` / `@require_perm` / `@perm_required`, nunca confiar apenas em dados cacheados na `session` sem passar pelo `before_request`.
- **Anti-IDOR obrigatório:** qualquer endpoint que receba `entrega_id` ou `doc_id` deve validar `autorizar_acesso_entrega(entrega, user)`.
- **Anti-escalonamento:** qualquer gestão de usuário deve chamar `pode_gerenciar_alvo_usuario(executor_nivel, alvo_nivel)`.
- **Sigilo de produção:** jamais versionar `.env`, `*.db*`, `lojas/*/config.json`, logos reais, templates de filiais, dumps ou sessões.

---

## 4. Contrato de APIs e Respostas JSON

- Padrão de retorno em APIs internas e v1:
  - Sucesso: `{"ok": True, ...}` (com HTTP `200`/`201`).
  - Erro: `{"ok": False, "msg": "Mensagem clara para o usuário", ...}` (e em erros globais/v1 incluir `"error": {"code": ..., "message": ...}`).
- Nunca retornar stacktrace ou exceção bruta de sistema no JSON de resposta para o cliente; registrar detalhes com `logger.exception(...)` usando `request_id`.

---

## 5. Frontend (Jinja2, Alpine.js, Acessibilidade e Tablet)

- **Separação HTML vs. JS:** não adicionar blocos `<script>` longos (> ~30 linhas) dentro de templates `.html`. Novos scripts devem ir para `static/js/`.
- **Armadilha de escopo no Jinja2 (CRÍTICO):** variáveis definidas via `{% set ... %}` dentro de `{% block content %}` **não existem** dentro de `{% block scripts %}` quando o template estende `base.html`. Em `{% block scripts %}`, consulte `session_perms`, `session_nivel` ou variáveis de contexto diretamente.
- **Offline-first no Tablet (Entrega Digital):** a rota `/entrega-digital/*` **não deve depender de CDNs externas** — todos os estilos e scripts usados no tablet ficam em `static/`. Novos recursos globais também devem evitar adicionar novas CDNs externas.
- **Usabilidade e WCAG 2.1 AA:** formulários com `<label>`, estados de carregamento explícitos (`disabled` + spinner), feedback via `toast()` / `aria-live`, alvos de toque confortáveis em tablet e proteção de edição (`Editar` / `Cancelar Edição` / `Salvar`) em telas de configuração sensível.

---

## 6. Padrão de Testes e Checklist de Encerramento

- Toda correção de bug ou nova feature deve vir acompanhada de teste em `tests/`.
- Usar bancos e pastas temporárias (`tempfile.TemporaryDirectory()`) nos testes; **nunca** ler/alterar `data/entregas.db`, `data/config.db` ou `lojas/` reais durante testes.
- **Fluxo obrigatório antes de finalizar qualquer tarefa no AutoDocs:**
  1. Rodar `./scripts/check.sh` (sintaxe, checks estáticos, higiene Git e todos os testes com `-W error::ResourceWarning`).
  2. Se o servidor Gunicorn estiver rodando em produção e código/template tiver mudado:
     - Conferir o PID do processo **Python master** (`ps -eo pid,ppid,cmd | grep "gunicorn.*8082" | grep -v grep`).
     - Enviar `kill -HUP <MASTER_PID_PYTHON>` (nunca ao `/bin/sh -c`).
     - Validar `curl -fsS http://127.0.0.1:8082/healthz` e `curl -fsS http://127.0.0.1:8082/readyz`.
  3. Atualizar documentação (`CLAUDE.md`, `docs/ARCHITECTURE.md` ou `PENDENCIAS.md`) se mudou escopo, módulo, permissão ou pendência.
