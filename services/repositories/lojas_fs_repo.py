"""
services/repositories/lojas_fs_repo.py — Backups WAL-safe, lojas/modelos em disco, quarentena e restauração.
"""
import json
import os
import shutil
import sqlite3
import zipfile
from datetime import datetime

from core.paths import caminho_seguro, sanitizar_nome_arquivo, validar_nome_segmento
from services.repositories._ctx import (
    backups_dir,
    config_conn,
    config_db,
    db_conn,
    logger,
    pasta_arquivos,
)
from services.repositories.config_repo import (
    carregar_configs_lojas,
    get_config,
    remover_config_loja,
    salvar_config_loja,
    set_config,
)
from services.repositories.entregas_repo import registrar_log


def _backup_sqlite_wal_safe(origem_conn: sqlite3.Connection, destino_path: str):
    """Executa cópia atômica compatível com modo WAL usando a API oficial sqlite3.Connection.backup."""
    dst = sqlite3.connect(destino_path)
    try:
        origem_conn.backup(dst)
    finally:
        dst.close()


def fazer_backup() -> str:
    pasta_backup = backups_dir()
    os.makedirs(pasta_backup, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    nome_backup = f"entregas_{timestamp}.db"
    caminho = os.path.join(pasta_backup, nome_backup)

    with db_conn() as src:
        _backup_sqlite_wal_safe(src, caminho)

    cfg_path = config_db()
    if os.path.exists(cfg_path):
        caminho_cfg = os.path.join(pasta_backup, f"config_{timestamp}.db")
        with config_conn() as src_cfg:
            _backup_sqlite_wal_safe(src_cfg, caminho_cfg)

    logger.info(f"Backup WAL-safe criado: {caminho}")

    for prefixo in ("entregas_", "config_"):
        arqs = sorted(
            [f for f in os.listdir(pasta_backup) if f.startswith(prefixo) and f.endswith(".db")],
            reverse=True,
        )
        for antigo in arqs[14:]:
            try:
                os.remove(os.path.join(pasta_backup, antigo))
            except Exception:
                pass

    registrar_log("BACKUP", detalhe=caminho)
    return caminho


def listar_backups() -> list[dict]:
    """Lista arquivos de backup existentes em BACKUPS_DIR ordenados do mais recente ao mais antigo."""
    pasta = backups_dir()
    if not os.path.isdir(pasta):
        return []
    itens = []
    for nome in sorted(os.listdir(pasta), reverse=True):
        if not nome.endswith(".db"):
            continue
        caminho = os.path.join(pasta, nome)
        if not os.path.isfile(caminho):
            continue
        st = os.stat(caminho)
        itens.append({
            "nome": nome,
            "tamanho": st.st_size,
            "modificado_em": datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
        })
    return itens


def backup_automatico():
    hoje = datetime.now().strftime("%Y-%m-%d")
    ultimo = get_config("ultimo_backup", "")
    if ultimo != hoje:
        try:
            caminho = fazer_backup()
            set_config("ultimo_backup", hoje)
            logger.info(f"Backup automático: {caminho}")
            return caminho
        except Exception as e:
            logger.warning(f"Falha no backup automático: {e}")
    return None


def get_lojas_disponiveis(incluir_historico_entregas: bool = True) -> list[str]:
    """Retorna todas as lojas conhecidas (pastas em lojas/, lojas_config e opcionalmente entregas)."""
    lojas_set: set[str] = set()
    pasta_base = pasta_arquivos()

    if os.path.isdir(pasta_base):
        try:
            with os.scandir(pasta_base) as it_arq:
                for entry in it_arq:
                    if entry.is_dir():
                        from services.word_generator import eh_template_suportado
                        with os.scandir(entry.path) as it_sub:
                            tem_docx = any(
                                f.is_file() and eh_template_suportado(f.name)
                                for f in it_sub
                            )
                        if not tem_docx:
                            lojas_set.add(entry.name.strip().upper())
        except Exception:
            pass

    try:
        cfg = json.loads(get_config("lojas_config", "{}") or "{}")
        for nome in cfg.keys():
            if nome and nome.strip():
                lojas_set.add(nome.strip().upper())
    except Exception:
        pass

    if incluir_historico_entregas:
        try:
            with db_conn() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT DISTINCT loja FROM entregas "
                    "WHERE loja IS NOT NULL AND TRIM(loja) != ''"
                )
                for r in cur.fetchall():
                    lojas_set.add(r[0].strip().upper())
        except Exception:
            pass

    return sorted(lojas_set)


def get_modelos_disponiveis(loja: str = None) -> list[str]:
    """Retorna lista de modelos: pastas do sistema (primário) ou histórico de entregas (fallback)."""
    pasta_base = pasta_arquivos()

    if loja:
        pasta_loja = os.path.join(pasta_base, loja.strip().upper())
        try:
            if os.path.exists(pasta_loja) and os.path.isdir(pasta_loja):
                with os.scandir(pasta_loja) as it:
                    pastas = sorted(
                        f.name for f in it if f.is_dir() and f.name.strip()
                    )
                if pastas:
                    return pastas
        except Exception as e:
            logger.warning(f"Erro ao buscar modelos de pastas da loja {loja}: {e}")

    try:
        if os.path.exists(pasta_base):
            modelos_detectados = set()
            with os.scandir(pasta_base) as it_arq:
                for f in it_arq:
                    if f.is_dir() and f.name.strip():
                        from services.word_generator import eh_template_suportado
                        with os.scandir(f.path) as it_sub:
                            tem_docx = any(sf.is_file() and eh_template_suportado(sf.name) for sf in it_sub)
                        if tem_docx:
                            modelos_detectados.add(f.name)
                        else:
                            with os.scandir(f.path) as it_mod:
                                for sf in it_mod:
                                    if sf.is_dir() and sf.name.strip():
                                        modelos_detectados.add(sf.name)
            if modelos_detectados:
                return sorted(list(modelos_detectados))
    except Exception as e:
        logger.warning(f"Erro ao varrer todos os modelos de pastas: {e}")

    try:
        with db_conn() as conn:
            cur = conn.cursor()
            if loja:
                cur.execute(
                    "SELECT DISTINCT veiculo FROM entregas "
                    "WHERE veiculo IS NOT NULL AND TRIM(veiculo) != '' AND UPPER(loja)=UPPER(?) "
                    "ORDER BY veiculo",
                    (loja.strip(),),
                )
            else:
                cur.execute(
                    "SELECT DISTINCT veiculo FROM entregas "
                    "WHERE veiculo IS NOT NULL AND TRIM(veiculo) != '' "
                    "ORDER BY veiculo"
                )
            modelos = [r[0].strip() for r in cur.fetchall() if r[0] and r[0].strip()]
        if modelos:
            return modelos[:30]
    except Exception:
        pass

    return []


def _pasta_quarentena_lojas() -> str:
    """Retorna o diretório de quarentena de lojas excluídas dentro de BACKUPS_DIR."""
    return os.path.join(backups_dir(), "lojas_excluidas")


def _resolver_pasta_loja_existente(loja_up: str) -> str | None:
    """Resolve a pasta física da loja em PASTA_ARQUIVOS de forma segura e case-insensitive."""
    if not loja_up or not validar_nome_segmento(loja_up):
        return None
    pasta_base = pasta_arquivos()
    direta = caminho_seguro(pasta_base, loja_up)
    if direta and os.path.isdir(direta):
        return direta
    if os.path.isdir(pasta_base):
        try:
            with os.scandir(pasta_base) as it:
                for entry in it:
                    if entry.is_dir() and entry.name.strip().upper() == loja_up:
                        segura = caminho_seguro(pasta_base, entry.name)
                        if segura and os.path.isdir(segura):
                            return segura
        except Exception:
            pass
    return None


def diagnosticar_impacto_loja(loja: str) -> dict:
    """Calcula impacto e bloqueios de integridade antes de excluir/arquivar uma loja."""
    from services.auth import parse_lojas_usuario
    from services.word_generator import eh_template_suportado

    loja_up = (loja or "").strip().upper()
    pasta_loja = _resolver_pasta_loja_existente(loja_up)
    tem_pasta = bool(pasta_loja and os.path.isdir(pasta_loja))

    modelos: list[str] = []
    templates_qtd = 0
    arquivos_total = 0
    tem_config_json = False

    if tem_pasta and pasta_loja:
        tem_config_json = os.path.isfile(os.path.join(pasta_loja, "config.json"))
        try:
            with os.scandir(pasta_loja) as it_mod:
                modelos = sorted([f.name for f in it_mod if f.is_dir()])
            for _, _, files in os.walk(pasta_loja):
                arquivos_total += len(files)
                for fn in files:
                    if eh_template_suportado(fn):
                        templates_qtd += 1
        except Exception as e:
            logger.warning(f"Erro ao inspecionar pasta da loja '{loja_up}': {e}")

    try:
        raw_db = json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        raw_db = {}
    tem_config_db = isinstance(raw_db, dict) and any(
        str(k).strip().upper() == loja_up for k in raw_db.keys()
    )

    configs_merged = carregar_configs_lojas() or {}
    cfg_loja = configs_merged.get(loja_up) or {}
    if not isinstance(cfg_loja, dict):
        cfg_loja = {}

    tem_forms = bool(str(cfg_loja.get("forms_url") or "").strip())
    tem_smtp = bool(
        str(cfg_loja.get("smtp_host") or "").strip()
        and (
            str(cfg_loja.get("smtp_user") or "").strip()
            or str(cfg_loja.get("smtp_security") or "").strip() == "Nenhuma"
        )
    )

    usuarios_ativos_lista: list[dict] = []
    entregas_agendadas = 0
    entregas_entregues = 0
    solicitacoes_chat_pendentes = 0
    solicitacoes_cadastro_pendentes = 0

    try:
        with db_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT id, nome, nivel, COALESCE(loja, '') FROM usuarios WHERE ativo=1 ORDER BY nome"
            )
            for uid, u_nome, u_nivel, u_loja in cur.fetchall():
                lojas_u = parse_lojas_usuario(u_loja)
                if lojas_u is not None and loja_up in lojas_u:
                    usuarios_ativos_lista.append({
                        "id": uid,
                        "nome": u_nome,
                        "nivel": u_nivel,
                    })

            cur.execute(
                "SELECT COUNT(*) FROM entregas "
                "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? "
                "AND LOWER(TRIM(COALESCE(status, ''))) != 'entregue'",
                (loja_up,),
            )
            entregas_agendadas = int(cur.fetchone()[0] or 0)

            cur.execute(
                "SELECT COUNT(*) FROM entregas "
                "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? "
                "AND LOWER(TRIM(COALESCE(status, ''))) = 'entregue'",
                (loja_up,),
            )
            entregas_entregues = int(cur.fetchone()[0] or 0)

            try:
                cur.execute(
                    "SELECT COUNT(*) FROM agendamentos_chat "
                    "WHERE UPPER(TRIM(COALESCE(loja, ''))) = ? AND status='pendente'",
                    (loja_up,),
                )
                solicitacoes_chat_pendentes = int(cur.fetchone()[0] or 0)
            except sqlite3.OperationalError:
                pass

            try:
                cur.execute(
                    "SELECT COALESCE(loja, '') FROM solicitacoes_cadastro WHERE status='pendente'"
                )
                for (s_loja,) in cur.fetchall():
                    lojas_s = parse_lojas_usuario(s_loja)
                    if lojas_s is not None and loja_up in lojas_s:
                        solicitacoes_cadastro_pendentes += 1
            except sqlite3.OperationalError:
                pass
    except Exception as e:
        logger.warning(f"Erro ao diagnosticar banco para loja '{loja_up}': {e}")

    usuarios_ativos = len(usuarios_ativos_lista)
    motivos_bloqueio: list[str] = []
    if usuarios_ativos > 0:
        motivos_bloqueio.append(f"{usuarios_ativos} usuário(s) ativo(s) vinculado(s) à loja")
    if entregas_agendadas > 0:
        motivos_bloqueio.append(f"{entregas_agendadas} entrega(s) agendada(s) em aberto")

    return {
        "loja": loja_up,
        "existe": bool(tem_pasta or tem_config_db),
        "tem_pasta": tem_pasta,
        "tem_config_db": tem_config_db,
        "tem_config_json": tem_config_json,
        "tem_forms": tem_forms,
        "tem_smtp": tem_smtp,
        "modelos": modelos,
        "modelos_qtd": len(modelos),
        "templates_qtd": templates_qtd,
        "arquivos_total": arquivos_total,
        "usuarios_ativos": usuarios_ativos,
        "usuarios_ativos_lista": usuarios_ativos_lista[:10],
        "entregas_agendadas": entregas_agendadas,
        "entregas_entregues": entregas_entregues,
        "solicitacoes_chat_pendentes": solicitacoes_chat_pendentes,
        "solicitacoes_cadastro_pendentes": solicitacoes_cadastro_pendentes,
        "bloqueado": len(motivos_bloqueio) > 0,
        "motivos_bloqueio": motivos_bloqueio,
    }


def arquivar_e_excluir_loja(loja: str, usuario_nome: str = "") -> dict:
    """
    Executa backup do banco, arquiva toda a loja em ZIP na quarentena e remove
    a pasta física + entrada em lojas_config.
    """
    loja_up = (loja or "").strip().upper()
    impacto = diagnosticar_impacto_loja(loja_up)
    if not impacto["existe"]:
        raise FileNotFoundError(f"Loja '{loja_up}' não encontrada.")
    if impacto["bloqueado"]:
        raise ValueError("; ".join(impacto["motivos_bloqueio"]))

    backup_db_path = fazer_backup()
    pasta_q = _pasta_quarentena_lojas()
    os.makedirs(pasta_q, exist_ok=True)

    prefixo = sanitizar_nome_arquivo(loja_up, "LOJA")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_name = f"{prefixo}_{ts}.zip"
    zip_path = os.path.join(pasta_q, zip_name)
    sufixo = 1
    while os.path.exists(zip_path):
        zip_name = f"{prefixo}_{ts}_{sufixo}.zip"
        zip_path = os.path.join(pasta_q, zip_name)
        sufixo += 1

    try:
        raw_db = json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        raw_db = {}
    cfg_loja_db = None
    if isinstance(raw_db, dict):
        for k, v in raw_db.items():
            if str(k).strip().upper() == loja_up and isinstance(v, dict):
                cfg_loja_db = v
                break

    manifest = {
        "loja": loja_up,
        "excluida_em": datetime.now().strftime("%d/%m/%Y %H:%M:%S"),
        "excluida_por": usuario_nome or "Sistema",
        "config_db": cfg_loja_db,
        "modelos": impacto["modelos"],
        "modelos_qtd": impacto["modelos_qtd"],
        "templates_qtd": impacto["templates_qtd"],
        "arquivos_total": impacto["arquivos_total"],
        "backup_db": os.path.basename(backup_db_path),
    }

    pasta_loja = _resolver_pasta_loja_existente(loja_up)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("__manifest__.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        if pasta_loja and os.path.isdir(pasta_loja):
            for root, dirs, files in os.walk(pasta_loja):
                rel_root = os.path.relpath(root, pasta_loja).replace("\\", "/")
                for d in sorted(dirs):
                    rel_dir = d if rel_root == "." else f"{rel_root}/{d}"
                    zf.writestr(rel_dir.strip("/") + "/", b"")
                for fn in sorted(files):
                    full_f = os.path.join(root, fn)
                    rel_f = fn if rel_root == "." else f"{rel_root}/{fn}"
                    zf.write(full_f, rel_f)

    with zipfile.ZipFile(zip_path, "r") as zf:
        if zf.testzip() is not None:
            raise RuntimeError("Falha na verificação de integridade do pacote de quarentena.")

    if pasta_loja and os.path.exists(pasta_loja):
        shutil.rmtree(pasta_loja)
    remover_config_loja(loja_up)

    registrar_log(
        "EXCLUIR_LOJA",
        detalhe=(
            f"Loja={loja_up} | Quarentena={zip_name} | Backup={os.path.basename(backup_db_path)} | "
            f"Modelos={impacto['modelos_qtd']} | Templates={impacto['templates_qtd']}"
        ),
        usuario=usuario_nome,
    )
    return {
        "loja": loja_up,
        "arquivo_quarentena": zip_name,
        "backup_db": os.path.basename(backup_db_path),
        "modelos_qtd": impacto["modelos_qtd"],
        "templates_qtd": impacto["templates_qtd"],
        "arquivos_total": impacto["arquivos_total"],
    }


def listar_lojas_quarentena() -> list[dict]:
    """Lista os pacotes .zip de lojas em quarentena ordenados do mais recente ao mais antigo."""
    pasta_q = _pasta_quarentena_lojas()
    if not os.path.isdir(pasta_q):
        return []

    arquivos = [
        fn for fn in os.listdir(pasta_q)
        if fn.lower().endswith(".zip") and os.path.isfile(os.path.join(pasta_q, fn))
    ]
    arquivos.sort(
        key=lambda fn: (os.stat(os.path.join(pasta_q, fn)).st_mtime, fn),
        reverse=True,
    )

    itens: list[dict] = []
    for fn in arquivos:
        caminho = os.path.join(pasta_q, fn)
        st = os.stat(caminho)
        manifest = {}
        try:
            with zipfile.ZipFile(caminho, "r") as zf:
                if "__manifest__.json" in zf.namelist():
                    manifest = json.loads(zf.read("__manifest__.json").decode("utf-8"))
        except Exception:
            manifest = {}

        itens.append({
            "arquivo": fn,
            "loja": manifest.get("loja") or fn.rsplit("_", 2)[0],
            "excluida_em": manifest.get("excluida_em") or datetime.fromtimestamp(st.st_mtime).strftime("%d/%m/%Y %H:%M:%S"),
            "excluida_por": manifest.get("excluida_por") or "—",
            "modelos_qtd": int(manifest.get("modelos_qtd") or 0),
            "templates_qtd": int(manifest.get("templates_qtd") or 0),
            "arquivos_total": int(manifest.get("arquivos_total") or 0),
            "backup_db": manifest.get("backup_db") or "",
            "tamanho": st.st_size,
        })
    return itens


def restaurar_loja_quarentena(arquivo_zip: str, usuario_nome: str = "") -> tuple[bool, str, str | None]:
    """Restaura uma loja da quarentena com validação anti zip-slip."""
    nome_zip = (arquivo_zip or "").strip()
    if not validar_nome_segmento(nome_zip) or not nome_zip.lower().endswith(".zip"):
        return False, "Nome de arquivo de quarentena inválido.", None

    pasta_q = _pasta_quarentena_lojas()
    zip_path = caminho_seguro(pasta_q, nome_zip)
    if not zip_path or not os.path.isfile(zip_path):
        return False, "Pacote de quarentena não encontrado.", None

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            if "__manifest__.json" not in zf.namelist():
                return False, "Pacote de quarentena sem manifesto válido.", None
            manifest = json.loads(zf.read("__manifest__.json").decode("utf-8"))
            loja_up = str(manifest.get("loja") or "").strip().upper()
            if not validar_nome_segmento(loja_up):
                return False, "Nome da loja no manifesto é inválido.", None

            try:
                raw_db = json.loads(get_config("lojas_config", "{}") or "{}")
            except Exception:
                raw_db = {}
            ja_no_db = isinstance(raw_db, dict) and any(
                str(k).strip().upper() == loja_up for k in raw_db.keys()
            )
            if _resolver_pasta_loja_existente(loja_up) or ja_no_db:
                return False, f"A loja '{loja_up}' já existe ativa. Remova ou renomeie antes de restaurar.", None

            pasta_destino = caminho_seguro(pasta_arquivos(), loja_up)
            if not pasta_destino:
                return False, "Caminho de destino inválido.", None

            membros_validos: list[tuple[zipfile.ZipInfo, str, bool]] = []
            for info in zf.infolist():
                raw_name = info.filename
                if raw_name.startswith("/") or raw_name.startswith("\\"):
                    return False, "Pacote contém caminho absoluto não permitido.", None
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    return False, "Pacote contém link simbólico não permitido.", None
                norm = raw_name.replace("\\", "/").strip("/")
                if not norm or norm == "__manifest__.json":
                    continue
                partes = [p for p in norm.split("/") if p]
                if any(p in (".", "..") for p in partes):
                    return False, "Pacote contém travessia de diretório.", None
                destino_item = caminho_seguro(pasta_destino, *partes)
                if not destino_item:
                    return False, "Pacote contém caminho fora da pasta da loja.", None
                membros_validos.append((info, destino_item, info.is_dir() or raw_name.endswith("/")))

            os.makedirs(pasta_destino, exist_ok=True)
            for info, destino_item, eh_dir in membros_validos:
                if eh_dir:
                    os.makedirs(destino_item, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(destino_item), exist_ok=True)
                    with zf.open(info, "r") as src, open(destino_item, "wb") as dst:
                        shutil.copyfileobj(src, dst)

            cfg_restaurar = manifest.get("config_db")
            if not isinstance(cfg_restaurar, dict):
                cfg_json_path = os.path.join(pasta_destino, "config.json")
                if os.path.isfile(cfg_json_path):
                    try:
                        with open(cfg_json_path, "r", encoding="utf-8") as f:
                            cfg_restaurar = json.load(f)
                    except Exception:
                        cfg_restaurar = None
            if not isinstance(cfg_restaurar, dict):
                cfg_restaurar = {
                    "cnpj": "", "dominio": "", "app_name": "App Cliente",
                    "forms_url": "", "forms_mapping": "",
                    "smtp_host": "", "smtp_port": "", "smtp_user": "",
                    "smtp_pass": "", "smtp_from": "", "smtp_nome": "",
                }
            salvar_config_loja(loja_up, cfg_restaurar)
    except Exception:
        logger.exception("Erro ao restaurar loja da quarentena '%s'", nome_zip)
        return False, "Erro interno ao restaurar pacote da loja.", None

    try:
        os.remove(zip_path)
    except Exception:
        pass

    registrar_log(
        "RESTAURAR_LOJA",
        detalhe=f"Loja={loja_up} | Arquivo={nome_zip}",
        usuario=usuario_nome,
    )
    return True, f"Loja '{loja_up}' restaurada com sucesso.", loja_up
