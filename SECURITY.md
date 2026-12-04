# Política de Segurança (`SECURITY.md`)

## Versões Suportadas

| Branch / Versão | Suporte de Segurança |
| :--- | :--- |
| `main` (último commit) | Suportado |

---

## Controles de Segurança Nativos

O **AutoDocs** implementa defesa em profundidade para operação corporativa:

1. **Arquitetura Zero Trust & RBAC (6 Níveis)**
   - Re-validação contínua do usuário ativo no SQLite a cada requisição (`carregar_usuario_zero_trust()`).
   - Revogação automática de tokens Bearer quando a senha do usuário é alterada (`_token_version`).
   - Controle de acesso baseado em função (`admin`, `admin-operacional`, `entrega-tecnica`, `consultor`, `acessorio`, `vendedor`) com proteção **anti-escalonamento** (`pode_gerenciar_alvo_usuario`) e isolamento **Anti-IDOR** por entrega/loja (`autorizar_acesso_entrega`).
2. **Autenticação & Armazenamento de Credenciais**
   - Hash de senhas com **PBKDF2-SHA256 (260.000 iterações)** e salt individual por usuário.
   - Troca obrigatória da senha inicial no primeiro acesso (`senha_padrao`).
3. **Hardening HTTP, Sessões & Arquivos**
   - Proteção CSRF (`Flask-WTF`), Rate Limiting (`Flask-Limiter`), `Cache-Control: no-store` em APIs e cabeçalhos `X-Frame-Options`, `X-Content-Type-Options` e `Referrer-Policy`.
   - **CSP 100% local** sem dependência de CDNs externas (assets estáticos versionados localmente em `static/vendor/`).
   - Validação estrita anti **Path Traversal** (`core/paths.py`) para qualquer caminho de loja, modelo ou anexo.
4. **Integridade Documental & Backups**
   - Termos da Entrega Digital gerados de forma imutável com **SHA-256**; complementos posteriores geram dossiê mesclado sem alterar os bytes do termo assinado original.
   - Backups automáticos **WAL-safe** (`sqlite3.Connection.backup`) e quarentena recuperável antes de exclusões de loja.
5. **Higiene Contínua de Repositório (`./scripts/check.sh`)**
   - Bloqueia rastreamento de bancos `.db*`, `.env*`, pastas `data/`, `lojas/`, `backups/`, `flask_session/` e realiza varredura automática contra exposição acidental de caminhos locais absolutos, chaves privadas, IPs internos de LAN e URLs reais de formulários.

---

## Checklist Obrigatório para Produção

Ao implantar o AutoDocs em ambiente produtivo:

- [ ] Defina uma `SECRET_KEY` criptograficamente aleatória (`python3 -c "import secrets; print(secrets.token_hex(32))"`).
- [ ] Defina `AUTODOCS_ADMIN_DEFAULT_PASSWORD` no `.env` antes da primeira inicialização (ou realize a troca imediata no primeiro login).
- [ ] Execute atrás de proxy reverso (Nginx/Caddy) com **TLS/HTTPS** ativo e configure `SESSION_COOKIE_SECURE=true` e `TRUSTED_PROXIES=1`.
- [ ] Garanta que `.env`, `data/`, `lojas/`, `backups/`, `logs/` e `flask_session/` nunca sejam adicionados ao controle de versão nem expostos pelo servidor web.
- [ ] Restrinja permissões de sistema operacional no diretório da aplicação e execute o serviço com usuário dedicado de privilégio mínimo.

---

## Reporte Responsável de Vulnerabilidades

Caso identifique uma possível falha de segurança:

- **Não abra uma Issue pública** contendo detalhes exploráveis, tokens ou provas de conceito ativas.
- Utilize a aba **Security → Advisories → Report a vulnerability** (*GitHub Private Vulnerability Reporting*) diretamente neste repositório.
- Inclua descrição do comportamento encontrado, impacto potencial e passos mínimos para reprodução em ambiente isolado.
