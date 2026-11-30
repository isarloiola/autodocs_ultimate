"""
services/auth/solicitacoes_repo.py — Fluxo de auto-cadastro e aprovação de novas contas.
"""
import secrets
import sqlite3
from datetime import datetime

from services.auth._ctx import _conn, logger
from services.auth.rbac import NIVEIS_ADMIN, formatar_lojas_usuario
from services.auth.users_repo import _hash_senha


def criar_solicitacao_cadastro(
    nome: str,
    login: str,
    senha: str,
    nivel: str,
    loja: str | list | tuple | set,
    cpf: str,
    email: str,
    telefone: str,
) -> tuple[bool, str]:
    """Cria uma solicitação de cadastro pendente no banco, com hash da senha."""
    nome = nome.strip()
    login = login.strip()
    nivel = nivel.strip()

    if not nome or not login or not senha:
        return False, "Nome, usuário e senha são obrigatórios."
    if len(senha) < 8:
        return False, "A senha deve ter no mínimo 8 caracteres."

    if nivel not in ("vendedor", "acessorio", "consultor", "entrega-tecnica"):
        return False, "Perfil inválido selecionado."

    if nivel in ("consultor", "acessorio"):
        loja = formatar_lojas_usuario(loja)
    else:
        loja = str(loja or "").strip()

    if not loja:
        return False, "Selecione ao menos uma loja."

    with _conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT id FROM usuarios WHERE UPPER(login) = ?", (login.upper(),))
        if cur.fetchone():
            return False, "Este nome de usuário já está em uso por outra conta."

        cur.execute(
            "SELECT id FROM solicitacoes_cadastro WHERE UPPER(login) = ? AND status = 'pendente'",
            (login.upper(),),
        )
        if cur.fetchone():
            return False, "Já existe uma solicitação de cadastro pendente para este usuário."

        if cpf:
            cur.execute("SELECT nome FROM usuarios WHERE cpf = ?", (cpf,))
            u = cur.fetchone()
            if u:
                return False, f"Este CPF já pertence ao usuário '{u[0]}'."

            cur.execute(
                "SELECT nome FROM solicitacoes_cadastro WHERE cpf = ? AND status = 'pendente'",
                (cpf,),
            )
            s = cur.fetchone()
            if s:
                return False, f"Este CPF já possui uma solicitação de cadastro pendente enviada por '{s[0]}'."

        salt = secrets.token_hex(16)
        hsh = _hash_senha(senha, salt)
        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        try:
            cur.execute(
                "INSERT INTO solicitacoes_cadastro "
                "(nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status, criado_em) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pendente', ?)",
                (nome, login, hsh, salt, nivel, loja, cpf, email, telefone, agora),
            )
            conn.commit()
            return True, "Solicitação de cadastro enviada com sucesso! Aguarde aprovação."
        except sqlite3.IntegrityError:
            return False, "Erro de integridade no banco de dados. Nome de usuário já cadastrado."
        except Exception as e:
            logger.error(f"Erro ao salvar solicitação de cadastro: {e}")
            return False, f"Erro interno ao salvar solicitação: {e}"


def listar_solicitacoes_cadastro(
    nivel_usuario_atual: str,
    status: str = "pendente",
    loja_usuario: str = None,
) -> list[dict]:
    """Lista as solicitações de cadastro, filtrando por perfil e loja do aprovador."""
    with _conn() as conn:
        cur = conn.cursor()
        if nivel_usuario_atual in NIVEIS_ADMIN:
            cur.execute(
                "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                "FROM solicitacoes_cadastro WHERE status = ? ORDER BY id DESC",
                (status,),
            )
        elif nivel_usuario_atual == "entrega-tecnica":
            if loja_usuario:
                cur.execute(
                    "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                    "FROM solicitacoes_cadastro "
                    "WHERE status = ? AND nivel IN ('vendedor', 'acessorio') AND UPPER(loja) = UPPER(?) "
                    "ORDER BY id DESC",
                    (status, loja_usuario),
                )
            else:
                cur.execute(
                    "SELECT id, nome, login, nivel, loja, cpf, email, telefone, status, criado_em "
                    "FROM solicitacoes_cadastro "
                    "WHERE status = ? AND nivel IN ('vendedor', 'acessorio') ORDER BY id DESC",
                    (status,),
                )
        else:
            return []

        cols = ["id", "nome", "login", "nivel", "loja", "cpf", "email", "telefone", "status", "criado_em"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def processar_solicitacao_cadastro(
    solic_id: int,
    status_acao: str,
    processado_por: str,
    dados_editados: dict = None,
) -> tuple[bool, str]:
    """Aprova ou recusa uma solicitação de cadastro. Se aprovado, insere em `usuarios`."""
    if status_acao not in ("aprovado", "recusado"):
        return False, "Ação inválida."

    with _conn() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status "
            "FROM solicitacoes_cadastro WHERE id = ?",
            (solic_id,),
        )
        row = cur.fetchone()
        if not row:
            return False, "Solicitação de cadastro não encontrada."

        nome, login, senha_hash, salt, nivel, loja, cpf, email, telefone, status_atual = row
        if status_atual != "pendente":
            return False, f"Esta solicitação já foi processada anteriormente (Status: {status_atual})."

        if dados_editados:
            nome = str(dados_editados.get("nome", nome) or "").strip()
            nivel = str(dados_editados.get("nivel", nivel) or "").strip()
            loja_edit = dados_editados.get("loja", loja)
            if isinstance(loja_edit, (list, tuple, set)):
                loja = loja_edit
            else:
                loja = str(loja_edit or "").strip()
            cpf = str(dados_editados.get("cpf", cpf) or "").strip()
            email = str(dados_editados.get("email", email) or "").strip()
            telefone = str(dados_editados.get("telefone", telefone) or "").strip()

        cur.execute(
            "SELECT id, nivel, loja FROM usuarios WHERE nome = ? OR login = ?",
            (processado_por, processado_por),
        )
        proc_row = cur.fetchone()
        if not proc_row:
            return False, "Usuário processador não encontrado."
        proc_id, proc_nivel, proc_loja = proc_row

        if nivel not in ("vendedor", "acessorio", "entrega-tecnica", "consultor"):
            return False, "Perfil inválido para aprovação de auto-cadastro."

        if nivel in ("entrega-tecnica", "consultor") and proc_nivel not in NIVEIS_ADMIN:
            return False, "Apenas administradores podem aprovar/recusar contas de Entrega Técnica ou Consultor."
        if nivel in ("vendedor", "acessorio") and proc_nivel not in ("admin", "admin-operacional", "entrega-tecnica"):
            return False, "Sem permissão para aprovar/recusar contas."

        if nivel in ("consultor", "acessorio"):
            loja = formatar_lojas_usuario(loja)
        else:
            loja = str(loja or "").strip()

        if proc_nivel == "entrega-tecnica" and proc_loja and loja and proc_loja.strip().upper() != loja.strip().upper():
            return False, "Entrega Técnica só pode aprovar cadastros da própria loja."

        if status_acao == "aprovado" and nivel == "consultor" and not loja:
            return False, "Selecione ao menos uma loja autorizada para o perfil Consultor."

        agora = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

        try:
            if status_acao == "aprovado":
                cur.execute("SELECT id FROM usuarios WHERE UPPER(login) = ?", (login.upper(),))
                if cur.fetchone():
                    return False, f"Não é possível aprovar: O login '{login}' já foi ocupado."
                if cpf:
                    cur.execute("SELECT nome FROM usuarios WHERE cpf = ?", (cpf,))
                    dup = cur.fetchone()
                    if dup:
                        return False, f"Não é possível aprovar: O CPF '{cpf}' já pertence ao usuário '{dup[0]}'."

                cur.execute(
                    "INSERT INTO usuarios "
                    "(nome, login, senha_hash, salt, hash_version, nivel, ativo, criado_em, criado_por, loja, cpf, email, telefone, senha_padrao) "
                    "VALUES (?, ?, ?, ?, 'pbkdf2', ?, 1, ?, ?, ?, ?, ?, ?, 0)",
                    (nome, login, senha_hash, salt, nivel, agora, processado_por, loja, cpf, email, telefone),
                )
                novo_user_id = cur.lastrowid

                if nivel == "vendedor" and proc_nivel in ("entrega-tecnica", "admin", "admin-operacional"):
                    cur.execute(
                        "INSERT INTO vendedor_gerentes (vendedor_id, gerente_id) VALUES (?, ?)",
                        (novo_user_id, proc_id),
                    )

            cur.execute(
                "UPDATE solicitacoes_cadastro "
                "SET status = ?, processado_por = ?, processado_em = ? "
                "WHERE id = ?",
                (status_acao, processado_por, agora, solic_id),
            )
            conn.commit()

            msg = (
                "Cadastro aprovado com sucesso! Usuário já pode logar."
                if status_acao == "aprovado"
                else "Solicitação recusada com sucesso."
            )
            return True, msg

        except Exception as e:
            logger.error(f"Erro ao processar solicitação de cadastro {solic_id}: {e}", exc_info=True)
            return False, "Erro interno de banco ao processar solicitação."


def contar_solicitacoes_cadastro_pendentes() -> int:
    """Retorna o número de solicitações de cadastro pendentes."""
    try:
        with _conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM solicitacoes_cadastro WHERE status = 'pendente'")
            return cur.fetchone()[0]
    except Exception:
        return 0
