"""
services/auth/users_repo.py — Schema auth, hash de senhas, autenticação e CRUD de usuários.
"""
import hashlib
import hmac
import os
import secrets
import sqlite3
from datetime import datetime

from services.auth._ctx import _conn, logger
from services.auth.audit import _registrar_log_acesso
from services.auth.rbac import (
    HIERARQUIA,
    NIVEIS_ADMIN,
    Sessao,
    formatar_lojas_usuario,
)
from services.auth.vinculos_repo import (
    get_lojas_efetivas_usuario,
    sincronizar_gerentes_do_vendedor,
)


def setup_auth_db():
    """
    Cria as tabelas de usuários e log de acesso.
    Seguro para chamar múltiplas vezes.
    Cria o usuário admin padrão se o banco estiver vazio.
    """
    with _conn() as conn:
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS usuarios (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                nome         TEXT NOT NULL,
                login        TEXT NOT NULL UNIQUE,
                senha_hash   TEXT NOT NULL,
                salt         TEXT NOT NULL,
                nivel        TEXT NOT NULL DEFAULT 'vendedor',
                ativo        INTEGER NOT NULL DEFAULT 1,
                criado_em    TEXT NOT NULL,
                ultimo_login TEXT,
                criado_por   INTEGER
            )
        """)

        for col_def in [
            "gerente_id INTEGER REFERENCES usuarios(id)",
            "loja TEXT DEFAULT ''",
            "hash_version TEXT DEFAULT 'sha256'",
            "senha_padrao INTEGER DEFAULT 1",
            "cpf TEXT DEFAULT ''",
            "email TEXT DEFAULT ''",
            "telefone TEXT DEFAULT ''",
        ]:
            try:
                cur.execute(f"ALTER TABLE usuarios ADD COLUMN {col_def}")
            except Exception:
                pass

        cur.execute("""
            CREATE TABLE IF NOT EXISTS vendedor_gerentes (
                vendedor_id INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                gerente_id  INTEGER NOT NULL REFERENCES usuarios(id) ON DELETE CASCADE,
                PRIMARY KEY (vendedor_id, gerente_id)
            )
        """)

        cur.execute(
            "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) "
            "SELECT id, gerente_id FROM usuarios WHERE gerente_id IS NOT NULL"
        )

        cur.execute("""
            CREATE TABLE IF NOT EXISTS log_acesso (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp  TEXT NOT NULL,
                login      TEXT NOT NULL,
                acao       TEXT NOT NULL,
                ip         TEXT,
                detalhe    TEXT
            )
        """)

        for idx_sql in (
            "CREATE INDEX IF NOT EXISTS idx_usuarios_cpf ON usuarios(cpf)",
            "CREATE INDEX IF NOT EXISTS idx_usuarios_nivel_loja ON usuarios(nivel, loja)",
            "CREATE INDEX IF NOT EXISTS idx_log_acesso_ts ON log_acesso(timestamp)",
        ):
            try:
                cur.execute(idx_sql)
            except Exception:
                pass

        cur.execute(
            "UPDATE usuarios SET hash_version='pbkdf2' "
            "WHERE login='admin' AND hash_version != 'pbkdf2'"
        )
        cur.execute("UPDATE usuarios SET nivel='entrega-tecnica' WHERE nivel='gerente'")

        cur.execute("SELECT COUNT(*) FROM usuarios")
        if cur.fetchone()[0] == 0:
            salt = secrets.token_hex(16)
            default_pwd = os.getenv("AUTODOCS_ADMIN_DEFAULT_PASSWORD", "admin123")
            hsh = _hash_senha(default_pwd, salt)
            agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
            cur.execute(
                "INSERT INTO usuarios "
                "(nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em) "
                "VALUES (?,?,?,?,?,?,?,?)",
                ("Administrador", "admin", hsh, salt, "pbkdf2", "admin", 1, agora),
            )
            logger.warning(
                "Usuário admin padrão criado. Altere a senha imediatamente após o primeiro login."
            )

    logger.info("Tabelas de autenticação verificadas/criadas.")


def _hash_senha(senha: str, salt: str) -> str:
    """PBKDF2-SHA256 com 260 000 iterações (OWASP 2024)."""
    dk = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), salt.encode("utf-8"), 260_000)
    return dk.hex()


def _hash_senha_sha256_legacy(senha: str, salt: str) -> str:
    """SHA-256 simples — usado apenas para migração de senhas antigas."""
    return hashlib.sha256(f"{salt}{senha}".encode("utf-8")).hexdigest()


def verificar_senha_usuario(id_usuario: int, senha: str) -> bool:
    """Verifica a senha atual de um usuário ativo sem alterar sessão ou ultimo_login."""
    if not id_usuario or not senha:
        return False
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT senha_hash, salt, COALESCE(hash_version, 'sha256'), ativo "
                "FROM usuarios WHERE id=?",
                (int(id_usuario),),
            )
            row = cur.fetchone()
        if not row:
            return False
        hsh, salt, hash_ver, ativo = row
        if not ativo:
            return False
        if hash_ver == "pbkdf2":
            calculado = _hash_senha(senha, salt)
        else:
            calculado = _hash_senha_sha256_legacy(senha, salt)
        return hmac.compare_digest(calculado, hsh or "")
    except Exception:
        logger.exception("Erro ao verificar senha do usuário %s", id_usuario)
        return False


def autenticar(login: str, senha: str, ip: str = None) -> tuple[bool, str]:
    """
    Tenta autenticar o usuário.
    Retorna (sucesso: bool, mensagem: str).
    Faz upgrade automático de SHA-256 legado -> PBKDF2 na primeira autenticação bem-sucedida.
    """
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, nome, login, senha_hash, salt, nivel, ativo, "
                "COALESCE(hash_version,'sha256'), COALESCE(senha_padrao, 1), COALESCE(loja, '') "
                "FROM usuarios WHERE login=?",
                (login.strip(),),
            )
            row = cur.fetchone()

        if not row:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Usuário não encontrado")
            return False, "Usuário ou senha incorretos."

        id_, nome, login_db, hsh, salt, nivel, ativo, hash_ver, senha_padrao, loja = row

        if not ativo:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Conta inativa")
            return False, "Conta inativa. Contate o administrador."

        if hash_ver == "pbkdf2":
            ok = _hash_senha(senha, salt) == hsh
        else:
            ok = _hash_senha_sha256_legacy(senha, salt) == hsh

        if not ok:
            _registrar_log_acesso(login, "FALHA_LOGIN", "Senha incorreta")
            return False, "Usuário ou senha incorretos."

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        with _conn() as conn:
            if hash_ver != "pbkdf2":
                novo_salt = secrets.token_hex(16)
                novo_hsh = _hash_senha(senha, novo_salt)
                conn.execute(
                    "UPDATE usuarios SET ultimo_login=?, senha_hash=?, salt=?, hash_version='pbkdf2' WHERE id=?",
                    (agora, novo_hsh, novo_salt, id_),
                )
            else:
                conn.execute(
                    "UPDATE usuarios SET ultimo_login=? WHERE id=?",
                    (agora, id_),
                )

        Sessao.iniciar(id_, nome, login_db, nivel, senha_padrao, loja)
        _registrar_log_acesso(login, "LOGIN_OK", f"Nível: {nivel}")
        return True, "Login realizado com sucesso."

    except Exception as e:
        logger.error(f"Erro na autenticação: {e}")
        return False, f"Erro interno: {e}"


def encerrar_sessao():
    login = Sessao.login()
    Sessao.encerrar()
    _registrar_log_acesso(login, "LOGOUT", "")


def listar_usuarios() -> list[dict]:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, criado_em, ultimo_login, loja, cpf, email, telefone "
            "FROM usuarios ORDER BY nivel DESC, nome"
        )
        rows_base = cur.fetchall()
        result = []
        for row in rows_base:
            uid = row[0]
            cur.execute(
                "SELECT g.id, g.nome FROM usuarios g "
                "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
                "WHERE vg.vendedor_id=?",
                (uid,),
            )
            gerentes = cur.fetchall()
            result.append({
                "id": row[0], "nome": row[1], "login": row[2], "nivel": row[3],
                "ativo": row[4], "criado_em": row[5], "ultimo_login": row[6],
                "loja": row[7] or "",
                "cpf": row[8] or "",
                "email": row[9] or "",
                "telefone": row[10] or "",
                "gerentes_ids": [g[0] for g in gerentes],
                "gerentes_nomes": ", ".join(g[1] for g in gerentes),
            })
        return result


def buscar_usuario(id_usuario: int) -> dict | None:
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, criado_em, ultimo_login, loja, cpf, email, telefone "
            "FROM usuarios WHERE id=?",
            (id_usuario,),
        )
        row = cur.fetchone()
        if not row:
            return None
        uid = row[0]
        cur.execute(
            "SELECT g.id, g.nome FROM usuarios g "
            "JOIN vendedor_gerentes vg ON vg.gerente_id = g.id "
            "WHERE vg.vendedor_id=?",
            (uid,),
        )
        gerentes = cur.fetchall()
        return {
            "id": row[0], "nome": row[1], "login": row[2], "nivel": row[3],
            "ativo": row[4], "criado_em": row[5], "ultimo_login": row[6],
            "loja": row[7] or "",
            "cpf": row[8] or "",
            "email": row[9] or "",
            "telefone": row[10] or "",
            "gerentes_ids": [g[0] for g in gerentes],
            "gerentes_nomes": ", ".join(g[1] for g in gerentes),
        }


def criar_usuario(
    nome: str,
    login: str,
    senha: str,
    nivel: str,
    criado_por: int = None,
    gerente_ids: list = None,
    loja: str = "",
    cpf: str = "",
    email: str = "",
    telefone: str = "",
    executor_nivel: str | None = None,
) -> tuple[bool, str]:
    if nivel not in HIERARQUIA:
        return False, f"Nível inválido. Use: {', '.join(HIERARQUIA)}"
    if not senha or len(senha) < 8:
        return False, "A senha deve ter no mínimo 8 caracteres."

    exec_nivel = (executor_nivel or "").strip()
    creator_row = None
    if criado_por:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, nivel, loja FROM usuarios WHERE id=?", (criado_por,))
            creator_row = cur.fetchone()
        if not exec_nivel and creator_row:
            exec_nivel = (creator_row[1] or "").strip()

    if exec_nivel and nivel in NIVEIS_ADMIN and exec_nivel != "admin":
        return False, "Apenas o Administrador Principal pode criar contas administrativas."

    if nivel == "vendedor" and creator_row and creator_row[1] in ("entrega-tecnica", "admin", "admin-operacional"):
        if not gerente_ids or not any(gerente_ids):
            gerente_ids = [creator_row[0]]

    if nivel == "consultor" and (criado_por or exec_nivel):
        if not exec_nivel or exec_nivel not in NIVEIS_ADMIN:
            return False, "Apenas administradores podem criar contas de Consultor."

    if nivel == "acessorio" and creator_row and creator_row[1] == "entrega-tecnica":
        loja = creator_row[2] or ""

    if nivel == "entrega-tecnica" and not str(loja or "").strip():
        return False, "Loja é obrigatória para o perfil Entrega Técnica."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
        if nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."
    else:
        loja = str(loja or "").strip()

    try:
        salt = secrets.token_hex(16)
        hsh = _hash_senha(senha, salt)
        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")
        primary = int(gerente_ids[0]) if gerente_ids else None
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO usuarios (nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em, criado_por, gerente_id, loja, cpf, email, telefone) "
                "VALUES (?,?,?,?,?,?,1,?,?,?,?,?,?,?)",
                (nome, login.strip(), hsh, salt, "pbkdf2", nivel, agora, criado_por, primary, loja or "", cpf.strip(), email.strip(), telefone.strip()),
            )
            novo_id = cur.lastrowid
            for gid in (gerente_ids or []):
                if gid:
                    cur.execute(
                        "INSERT OR IGNORE INTO vendedor_gerentes(vendedor_id, gerente_id) VALUES(?,?)",
                        (novo_id, int(gid)),
                    )
        logger.info(f"Usuário criado: {login} [{nivel}]")

        if nivel in ("vendedor", "consultor"):
            _sincronizar_contato_usuario(
                nome=nome,
                nivel=nivel,
                telefone=telefone,
                email=email,
                cpf=cpf,
                loja=loja,
            )

        return True, "Usuário criado com sucesso."
    except sqlite3.IntegrityError:
        return False, f"Login '{login}' já está em uso."
    except Exception:
        logger.exception("Erro ao criar usuário")
        return False, "Erro interno ao criar usuário."


def _sincronizar_contato_usuario(
    nome: str,
    nivel: str,
    telefone: str = "",
    email: str = "",
    cpf: str = "",
    loja: str = "",
    nome_anterior: str = "",
) -> None:
    """Sincroniza contato espelho de vendedores/consultores preservando escopo de loja."""
    try:
        from services.contacts_db import atualizar_contato, inserir_contato, listar_contatos

        tipo_contato = "Vendedor" if nivel == "vendedor" else "Consultor"
        loja_norm = str(loja or "").strip().upper()
        if loja_norm in ("*", "TODAS"):
            loja_norm = ""

        candidatos = []
        if nome_anterior:
            candidatos.append(nome_anterior)
        if not candidatos or nome.upper() != (nome_anterior or "").upper():
            candidatos.append(nome)

        alvo = None
        for termo_busca in candidatos:
            existentes = listar_contatos(tipo=tipo_contato, termo=termo_busca)
            exatos = [c for c in existentes if c["nome"].upper() == termo_busca.upper()]
            if exatos:
                alvo = exatos[0]
                break

        if alvo:
            atualizar_contato(
                alvo["id"],
                nome=nome,
                tipo=tipo_contato,
                telefone=telefone or alvo["telefone"],
                email=email or alvo["email"],
                preferencia=alvo["preferencia"],
                observacoes=alvo["observacoes"],
                cpfcnpj=cpf.strip() or alvo.get("cpfcnpj", ""),
                endereco=alvo["endereco"],
                cep=alvo["cep"],
                cidade=alvo["cidade"],
                estado=alvo["estado"],
                loja=(loja_norm if loja_norm and not alvo.get("loja") else None),
            )
        else:
            inserir_contato(
                nome=nome,
                tipo=tipo_contato,
                telefone=telefone,
                email=email,
                preferencia="Ambos",
                observacoes="Sincronizado automaticamente do sistema",
                cpfcnpj=cpf.strip(),
                loja=loja_norm,
            )
    except Exception as e:
        logger.warning(f"Falha ao sincronizar contato do vendedor/consultor '{nome}': {e}")


def alterar_senha(id_usuario: int, nova_senha: str) -> tuple[bool, str]:
    try:
        salt = secrets.token_hex(16)
        hsh = _hash_senha(nova_senha, salt)
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET senha_hash=?, salt=?, senha_padrao=0 WHERE id=?",
                (hsh, salt, id_usuario),
            )
        logger.info(f"Senha alterada para usuário ID {id_usuario}")
        return True, "Senha alterada com sucesso."
    except Exception as e:
        return False, str(e)


def alterar_login(id_usuario: int, novo_login: str) -> tuple[bool, str]:
    try:
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET login=? WHERE id=?",
                (novo_login.strip(), id_usuario),
            )
        logger.info(f"Login alterado para usuário ID {id_usuario}: {novo_login}")
        return True, "Login alterado com sucesso."
    except sqlite3.IntegrityError:
        return False, f"Login '{novo_login}' já está em uso."
    except Exception as e:
        return False, str(e)


def atualizar_usuario(
    id_usuario: int,
    nome: str,
    nivel: str,
    ativo: bool,
    gerente_ids: list = None,
    loja: str = "",
    cpf: str | None = None,
    email: str | None = None,
    telefone: str | None = None,
    executor_nivel: str | None = None,
) -> tuple[bool, str]:
    if nivel not in HIERARQUIA:
        return False, f"Nível inválido. Use: {', '.join(HIERARQUIA)}"

    if nivel == "entrega-tecnica" and not str(loja or "").strip():
        return False, "Loja é obrigatória para o perfil Entrega Técnica."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
        if nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."
    else:
        loja = str(loja or "").strip()

    try:
        old_nome = None
        cpf_atual = ""
        email_atual = ""
        tel_atual = ""
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT nome, cpf, email, telefone, nivel, ativo FROM usuarios WHERE id=?",
                (id_usuario,),
            )
            row = cur.fetchone()
            if not row:
                return False, "Usuário não encontrado."
            old_nome = row[0]
            cpf_atual = row[1] or ""
            email_atual = row[2] or ""
            tel_atual = row[3] or ""
            nivel_atual = (row[4] or "").strip()

            if executor_nivel is not None:
                exec_n = (executor_nivel or "").strip()
                if exec_n != "admin":
                    if nivel_atual in NIVEIS_ADMIN:
                        return False, "Apenas o Administrador Principal pode alterar contas administrativas."
                    if nivel in NIVEIS_ADMIN:
                        return False, "Apenas o Administrador Principal pode promover usuários a níveis administrativos."

            if nivel_atual == "admin" and (nivel != "admin" or not ativo):
                cur.execute(
                    "SELECT COUNT(*) FROM usuarios WHERE nivel='admin' AND ativo=1 AND id!=?",
                    (id_usuario,),
                )
                if cur.fetchone()[0] == 0:
                    return False, "Não é possível rebaixar ou desativar o último Administrador Principal."

        cpf = cpf_atual if cpf is None else str(cpf).strip()
        email = email_atual if email is None else str(email).strip()
        telefone = tel_atual if telefone is None else str(telefone).strip()

        primary = int(gerente_ids[0]) if gerente_ids else None
        with _conn() as conn:
            conn.execute(
                "UPDATE usuarios SET nome=?, nivel=?, ativo=?, gerente_id=?, loja=?, cpf=?, email=?, telefone=? WHERE id=?",
                (nome, nivel, 1 if ativo else 0, primary, loja or "", cpf, email, telefone, id_usuario),
            )
        if gerente_ids is not None:
            sincronizar_gerentes_do_vendedor(id_usuario, gerente_ids)

        if nivel in ("vendedor", "consultor"):
            _sincronizar_contato_usuario(
                nome=nome,
                nivel=nivel,
                telefone=telefone,
                email=email,
                cpf=cpf,
                loja=loja,
                nome_anterior=old_nome or "",
            )

        return True, "Usuário atualizado."
    except Exception:
        logger.exception("Erro ao atualizar usuário")
        return False, "Erro interno ao atualizar usuário."


def excluir_usuario(
    id_usuario: int,
    executor_id: int | None = None,
    executor_nivel: str | None = None,
) -> tuple[bool, str]:
    """Não permite excluir o próprio usuário logado, contas protegidas sem privilégio nem o último admin."""
    meu_id = executor_id if executor_id is not None else Sessao.usuario_id()
    if meu_id is not None and int(id_usuario) == int(meu_id):
        return False, "Você não pode excluir seu próprio usuário."
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT nivel FROM usuarios WHERE id=?", (id_usuario,))
            alvo = cur.fetchone()
            if not alvo:
                return False, "Usuário não encontrado."
            alvo_nivel = (alvo[0] or "").strip()
            if executor_nivel is not None and (executor_nivel or "").strip() != "admin":
                if alvo_nivel in NIVEIS_ADMIN:
                    return False, "Apenas o Administrador Principal pode excluir contas administrativas."
            if alvo_nivel == "admin":
                cur.execute(
                    "SELECT COUNT(*) FROM usuarios WHERE nivel='admin' AND ativo=1 AND id!=?",
                    (id_usuario,),
                )
                if cur.fetchone()[0] == 0:
                    return False, "Não é possível remover o último administrador."
            cur.execute("DELETE FROM usuarios WHERE id=?", (id_usuario,))
        return True, "Usuário removido."
    except Exception:
        logger.exception("Erro ao excluir usuário %s", id_usuario)
        return False, "Erro interno ao remover usuário."


def excluir_usuarios_por_nomes(nomes: list[str]) -> tuple[int, list[str]]:
    """Exclui usuários vendedor pelo nome (case-insensitive). Retorna (qtd, nomes_excluídos)."""
    if not nomes:
        return 0, []
    nomes_upper = [n.strip().upper() for n in nomes]
    try:
        with _conn() as conn:
            cur = conn.cursor()
            ph = ",".join("?" for _ in nomes_upper)
            cur.execute(
                f"SELECT id, nome FROM usuarios WHERE UPPER(nome) IN ({ph}) AND nivel='vendedor'",
                nomes_upper,
            )
            encontrados = cur.fetchall()
            if not encontrados:
                return 0, []
            ids = [r[0] for r in encontrados]
            nomes_enc = [r[1] for r in encontrados]
            ph_ids = ",".join("?" for _ in ids)
            cur.execute(f"DELETE FROM vendedor_gerentes WHERE vendedor_id IN ({ph_ids})", ids)
            cur.execute(f"DELETE FROM usuarios WHERE id IN ({ph_ids})", ids)
        return len(ids), nomes_enc
    except Exception:
        return 0, []


def verificar_cpf_existente(cpf: str, excluir_usuario_id: int | None = None) -> str | None:
    """Retorna o nome do usuário que já possui o CPF informado, ou None."""
    if not cpf:
        return None
    with _conn() as conn:
        cur = conn.cursor()
        if excluir_usuario_id is not None:
            cur.execute("SELECT nome FROM usuarios WHERE cpf=? AND id != ?", (cpf, excluir_usuario_id))
        else:
            cur.execute("SELECT nome FROM usuarios WHERE cpf=?", (cpf,))
        row = cur.fetchone()
        return row[0] if row else None


def verificar_nome_existente(nome: str) -> bool:
    """Retorna True se já existir usuário cadastrado com o mesmo nome (case-insensitive)."""
    if not nome or not nome.strip():
        return False
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM usuarios WHERE UPPER(nome) = ?", (nome.strip().upper(),))
        return cur.fetchone()[0] > 0


def buscar_contato_usuario_por_nome(nome: str) -> tuple[str, str]:
    """Retorna (telefone, email) do usuário pelo nome, ou ('', '')."""
    if not nome or not nome.strip():
        return "", ""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT telefone, email FROM usuarios WHERE UPPER(nome) = ?",
            (nome.strip().upper(),),
        )
        row = cur.fetchone()
        if row:
            return (row[0] or ""), (row[1] or "")
        return "", ""


def listar_nomes_vendedores_usuarios() -> set[str]:
    """Retorna um set com nomes em UPPER de todos os usuários com nível 'vendedor'."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT UPPER(nome) FROM usuarios WHERE nivel='vendedor'")
        return {row[0] for row in cur.fetchall() if row[0]}


def buscar_usuarios_para_autocomplete(termo: str, lojas: list[str] | None = None) -> list[dict]:
    """Busca usuários ativos por nome, login ou e-mail para autocomplete de contatos."""
    if lojas is not None:
        escopo = {
            str(l).strip().upper()
            for l in lojas
            if str(l or "").strip() and str(l).strip().upper() not in ("*", "TODAS")
        }
        if not escopo:
            return []
    else:
        escopo = None

    like = f"%{termo}%"
    mapa_tipos = {
        "admin": "Administrador",
        "admin-operacional": "Admin Operacional",
        "vendedor": "Vendedor",
        "entrega-tecnica": "Entrega Técnica",
        "consultor": "Consultor",
        "acessorio": "Acessórios",
    }
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, nivel, telefone, email, loja FROM usuarios "
            "WHERE (nome LIKE ? OR login LIKE ? OR email LIKE ?) AND ativo = 1",
            (like, like, like),
        )
        rows = cur.fetchall()

    resultados = []
    for u_id, u_nome, u_nivel, u_tel, u_email, u_loja in rows:
        lojas_u = get_lojas_efetivas_usuario(u_id, u_nivel, u_loja or "")
        if escopo is not None:
            if u_nivel in NIVEIS_ADMIN:
                continue
            if lojas_u is None or not bool(set(lojas_u) & escopo):
                continue
        resultados.append({
            "id": f"usr_{u_id}",
            "nome": u_nome,
            "tipo": mapa_tipos.get(u_nivel, "Outro"),
            "telefone": u_tel or "",
            "email": u_email or "",
            "preferencia": "Ambos",
            "observacoes": f"Usuário registrado com nível {u_nivel}",
            "cpfcnpj": "",
            "endereco": "",
            "cep": "",
            "cidade": "",
            "estado": "",
            "loja": (lojas_u[0] if lojas_u else ""),
            "lojas": lojas_u or [],
        })
    return resultados


def buscar_usuario_para_zero_trust(usuario_id: int) -> dict | None:
    """Retorna dados completos de segurança do usuário para re-validação Zero Trust."""
    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, nome, login, nivel, ativo, loja, senha_padrao, senha_hash, telefone "
            "FROM usuarios WHERE id=?",
            (usuario_id,),
        )
        row = cur.fetchone()
        if not row:
            return None
        return {
            "id": row[0],
            "nome": row[1],
            "login": row[2],
            "nivel": row[3],
            "ativo": bool(row[4]),
            "loja": row[5] or "",
            "senha_padrao": row[6] if row[6] is not None else 1,
            "senha_hash": row[7] or "",
            "telefone": row[8] or "",
        }
