# LINUX_SETUP.md — Guia de Implantação do AutoDocs em Servidor Linux

> Guia completo de implantação do **AutoDocs** em servidores Linux (Ubuntu/Debian) com LibreOffice Headless, Gunicorn multi-worker, Redis opcional e proxy reverso Nginx.

---

## 1. Pré-requisitos do Sistema Operacional (Ubuntu / Debian)

Atualize os pacotes e instale Python 3.12+, **LibreOffice** (necessário para `/docs/imprimir/*` com suporte a Writer `.docx`/`.odt` e Calc `.ods`/`.xlsx`) e **fontes compatíveis com Windows** (essencial para preservar o alinhamento das caixas de texto dos documentos ao converter para PDF):

```bash
sudo apt update
sudo apt install -y \
  python3 python3-venv python3-pip \
  libreoffice libreoffice-writer libreoffice-calc \
  fonts-liberation fonts-dejavu-core fontconfig
```

### Instalar fontes Microsoft (Arial, Calibri/Carlito, Times New Roman, Verdana)
Para evitar deslocamento de caixas de texto nos templates `.docx`:

```bash
# Ubuntu (habilitar multiverse se necessário):
sudo apt install -y ttf-mscorefonts-installer fonts-crosextra-carlito fonts-crosextra-caladea || true
sudo fc-cache -fv
```

Valide que o LibreOffice está acessível no `PATH`:
```bash
which soffice
soffice --version
```

---

## 2. Ambiente Virtual Python e Dependências

Dentro da pasta do projeto (`autodocs_ultimate`):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

---

## 3. Variáveis de Ambiente (`.env`)

Crie o arquivo `.env` a partir de `env.example` e gere uma `SECRET_KEY` criptograficamente segura:

```bash
cp env.example .env
SECRET=$(python3 -c "import secrets; print(secrets.token_hex(32))")
sed -i "s/^SECRET_KEY=.*/SECRET_KEY=${SECRET}/" .env
```

Verifique os campos no `.env`:
- `FLASK_ENV=production`
- `PORT=5000`
- `TRUSTED_PROXIES=1` (se usar Nginx/Caddy na frente)
- `SESSION_COOKIE_SECURE=true` (**apenas** se estiver usando HTTPS no Nginx/Caddy; mantenha `false` se for HTTP na rede local)
- `REDIS_URL=redis://localhost:6379/0` (opcional, recomendado para multi-worker)
- `AUTODOCS_ADMIN_DEFAULT_PASSWORD` *(recomendado em produção)*: defina uma senha inicial forte antes do primeiro boot para evitar a senha padrão de desenvolvimento (`admin123`)

---

## 4. Redis (Opcional — Recomendado para Multi-Worker Gunicorn)

Se desejar compartilhar sessões e rate-limiting entre todos os workers do Gunicorn:

```bash
sudo apt install -y redis-server
sudo systemctl enable --now redis-server
redis-cli ping  # Deve retornar PONG
```

Depois descomente `REDIS_URL=redis://localhost:6379/0` no `.env`.

---

## 5. Pastas de Dados, Logs e Templates (`.docx`)

Garanta que os diretórios existam e tenham permissão de escrita para o usuário do serviço:

```bash
mkdir -p data logs backups flask_session lojas
```

- **Se estiver migrando dados existentes do Windows**, copie para o servidor Linux:
  - `data/entregas.db` e `data/config.db`
  - `lojas/*/config.json` (não versionados no Git por segurança)
- **Se for instalação nova**, o próprio sistema cria `data/entregas.db` e `data/config.db` automaticamente na primeira inicialização (usuário inicial `admin`, usando `AUTODOCS_ADMIN_DEFAULT_PASSWORD` se configurada no `.env`, ou `admin123` em desenvolvimento — **a troca imediata no primeiro login é obrigatória**).

---

## 6. Validação Obrigatória (Testes + Healthchecks)

Antes de colocar em produção, execute o gate completo de qualidade (`./scripts/check.sh`: compilação, verificações estáticas, higiene Git anti-vazamento e suíte de testes com `-W error::ResourceWarning`) e verifique o boot do Gunicorn:

```bash
./scripts/check.sh
# ou diretamente via unittest:
source .venv/bin/activate
python -m unittest discover -s tests -v
```

Teste rápido de inicialização com Gunicorn:
```bash
gunicorn -c gunicorn.conf.py wsgi:app --daemon --pid /tmp/autodocs_test.pid
sleep 2
curl -fsS http://127.0.0.1:5000/healthz
curl -fsS http://127.0.0.1:5000/readyz
kill $(cat /tmp/autodocs_test.pid)
```

---

## 7. Serviço `systemd` (Execução Contínua em Produção)

Crie `/etc/systemd/system/autodocs.service` ajustando `User` e `WorkingDirectory` para o caminho real no servidor:

```ini
[Unit]
Description=AutoDocs Web & API-First (Gunicorn)
After=network.target

[Service]
Type=simple
User=www-data
Group=www-data
WorkingDirectory=/opt/autodocs_ultimate
Environment="PATH=/opt/autodocs_ultimate/.venv/bin:/usr/local/bin:/usr/bin:/bin"
EnvironmentFile=/opt/autodocs_ultimate/.env
ExecStart=/opt/autodocs_ultimate/.venv/bin/gunicorn -c /opt/autodocs_ultimate/gunicorn.conf.py wsgi:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Ative e inicie o serviço:
```bash
sudo chown -R www-data:www-data /opt/autodocs_ultimate
sudo systemctl daemon-reload
sudo systemctl enable --now autodocs
sudo systemctl status autodocs
```

---

## 8. Proxy Reverso Nginx (Opcional / Recomendado)

Exemplo de bloco `/etc/nginx/sites-available/autodocs`:

```nginx
server {
    listen 80;
    server_name _;

    client_max_body_size 32M;

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```
