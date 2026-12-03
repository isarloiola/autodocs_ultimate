"""
services/repositories/config_repo.py — Configurações persistentes (config.db) e parâmetros por loja.
"""
import json
import os
import re

from services.repositories._ctx import config_conn, logger, pasta_arquivos


def get_config(chave: str, padrao: str = "") -> str:
    try:
        with config_conn() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT valor FROM configuracoes WHERE chave=?", (chave,))
            row = cursor.fetchone()
            return row[0] if row else padrao
    except Exception as e:
        logger.error(f"Erro ao ler config '{chave}': {e}")
        return padrao


def set_config(chave: str, valor: str):
    try:
        with config_conn() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO configuracoes(chave, valor) VALUES(?,?) "
                "ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor",
                (chave, valor),
            )
    except Exception as e:
        logger.error(f"Erro ao salvar config '{chave}': {e}")


def get_app_name_for_loja(loja: str) -> str:
    if not loja:
        return "App Cliente"
    loja_clean = loja.strip().upper()

    try:
        config_raw = get_config("lojas_config", "{}")
        config_data = json.loads(config_raw)
        loja_cfg = config_data.get(loja_clean) or {}
        val = loja_cfg.get("app_name")
        if val:
            return val
    except Exception:
        pass

    val = get_config(f"app_name_{loja.strip().lower()}")
    if val:
        return val

    return "App Cliente"


def get_app_names_map() -> dict[str, str]:
    res = {}
    try:
        config_raw = get_config("lojas_config", "{}")
        config_data = json.loads(config_raw)
        for name, cfg in config_data.items():
            val = cfg.get("app_name")
            if val:
                res[name.lower()] = val
    except Exception:
        pass
    return res


def carregar_configs_lojas() -> dict:
    """Carrega configurações de todas as lojas (config.db + lojas/<LOJA>/config.json)."""
    try:
        data = json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        data = {}

    pasta_base = pasta_arquivos()
    if os.path.isdir(pasta_base):
        with os.scandir(pasta_base) as it:
            for entry in it:
                if entry.is_dir():
                    cfg_file = os.path.join(entry.path, "config.json")
                    if os.path.isfile(cfg_file):
                        try:
                            with open(cfg_file, "r", encoding="utf-8") as f:
                                loja_disk = json.load(f)
                            if isinstance(loja_disk, dict) and entry.name.upper() not in data:
                                data[entry.name.upper()] = loja_disk
                        except Exception:
                            pass
    return data


def salvar_config_loja(loja: str, dados: dict):
    """Salva configurações da loja no config.db e em lojas/<LOJA>/config.json."""
    loja_up = loja.strip().upper()
    config_data = carregar_configs_lojas()
    config_data[loja_up] = dados
    set_config("lojas_config", json.dumps(config_data, ensure_ascii=False))

    pasta_loja = os.path.join(pasta_arquivos(), loja_up)
    os.makedirs(pasta_loja, exist_ok=True)
    cfg_file = os.path.join(pasta_loja, "config.json")
    with open(cfg_file, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)


def remover_config_loja(loja: str) -> dict | None:
    """Remove uma loja de 'lojas_config' no config.db e retorna a configuração removida."""
    loja_up = (loja or "").strip().upper()
    if not loja_up:
        return None
    try:
        data = json.loads(get_config("lojas_config", "{}") or "{}")
    except Exception:
        data = {}
    if not isinstance(data, dict):
        return None
    removido = data.pop(loja_up, None)
    if removido is None:
        # Busca case-insensitive caso tenha chave legada não normalizada
        for k in list(data.keys()):
            if str(k).strip().upper() == loja_up:
                removido = data.pop(k)
    set_config("lojas_config", json.dumps(data, ensure_ascii=False))
    return removido if isinstance(removido, dict) else None


def get_exclusoes_loja() -> tuple[set[str], set[str], set[str]]:
    """Retorna (cnpjs_normalizados, dominios_lower, nomes_upper) de todas as lojas para exclusão no extrator."""
    _norm = lambda s: re.sub(r"\D", "", s or "")

    cnpjs: set[str] = set()
    for c in (get_config("cnpjs_loja", "") or "").split(","):
        nc = _norm(c)
        if nc:
            cnpjs.add(nc)

    dominios: set[str] = set()
    for d in (get_config("dominios_email_loja", "") or "").split(","):
        if d.strip():
            dominios.add(d.strip().lower())

    nomes: set[str] = set()
    for n in (get_config("nomes_loja", "") or "").split(","):
        if n.strip():
            nomes.add(n.strip().upper())

    try:
        for nome_loja, cfg in (carregar_configs_lojas() or {}).items():
            if nome_loja:
                nomes.add(str(nome_loja).strip().upper())
            if isinstance(cfg, dict):
                nc = _norm(cfg.get("cnpj", ""))
                if nc:
                    cnpjs.add(nc)
                dom = (cfg.get("dominio") or "").strip().lower()
                if dom:
                    dominios.add(dom)
    except Exception:
        pass

    return cnpjs, dominios, nomes


def loja_permite_agendamento_vendedor(loja: str) -> bool:
    """Retorna True se a loja permitir que vendedores agendem/editem entregas diretamente."""
    loja_up = (loja or "").strip().upper()
    if not loja_up:
        return False
    configs = carregar_configs_lojas() or {}
    if not isinstance(configs, dict):
        return False
    cfg = configs.get(loja_up)
    if not isinstance(cfg, dict):
        for k, v in configs.items():
            if str(k).strip().upper() == loja_up and isinstance(v, dict):
                cfg = v
                break
    return bool(cfg.get("vendedor_pode_agendar", False)) if isinstance(cfg, dict) else False


def lojas_vendedor_pode_agendar(user: dict | None) -> list[str]:
    """Retorna as lojas autorizadas do vendedor nas quais o agendamento direto está habilitado."""
    if not user or user.get("nivel") != "vendedor":
        return []
    lojas_u = user.get("lojas")
    if isinstance(lojas_u, (list, tuple, set)):
        candidatas = [str(item or "") for item in lojas_u]
    else:
        loja_raw = str(user.get("loja") or "")
        candidatas = [p for p in loja_raw.split(",") if p.strip() and p.strip() != "*"]

    permitidas: list[str] = []
    vistos: set[str] = set()
    for item in candidatas:
        loja_up = item.strip().upper()
        if not loja_up or loja_up in vistos:
            continue
        vistos.add(loja_up)
        if loja_permite_agendamento_vendedor(loja_up):
            permitidas.append(loja_up)
    return permitidas
