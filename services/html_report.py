"""
html_report.py
Geração do relatório HTML diário de entregas.
"""

import os
import html as _html
import logging
import tempfile
from datetime import datetime
from core.db import get_db_conn
from core.paths import DB_NAME

logger = logging.getLogger("autodocs.report")


def _esc(valor, padrao: str = "-") -> str:
    """Escapa texto para inserção segura em HTML (anti-XSS)."""
    if valor is None or valor == "":
        return padrao
    return _html.escape(str(valor), quote=True)

DIAS_SEMANA = {
    0: "Segunda-feira", 1: "Terça-feira",  2: "Quarta-feira",
    3: "Quinta-feira",  4: "Sexta-feira",  5: "Sábado",       6: "Domingo",
}


# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def _texto_data_cabecalho(data_str: str) -> str:
    try:
        dia, mes, ano = data_str.split("/")
        obj = datetime(int(ano), int(mes), int(dia))
        return f"{data_str} — {DIAS_SEMANA[obj.weekday()]}"
    except Exception:
        return data_str


def _buscar_dados_relatorio(
    data_str: str,
    loja_filtro=None,
    nome_usuario: str | None = None,
) -> list:
    conds = ["status = 'agendado'", "data_entrega = ?"]
    params: list = [data_str]

    if nome_usuario:
        conds.append("UPPER(vendedor) = UPPER(?)")
        params.append(nome_usuario)
    elif loja_filtro is not None and loja_filtro != "":
        if isinstance(loja_filtro, (list, tuple, set)):
            lojas = [str(l).strip().upper() for l in loja_filtro if str(l).strip()]
            if not lojas:
                return []
            ph = ",".join("?" for _ in lojas)
            conds.append(f"UPPER(loja) IN ({ph})")
            params.extend(lojas)
        else:
            conds.append("UPPER(loja) = UPPER(?)")
            params.append(str(loja_filtro).strip())

    where_sql = " AND ".join(conds)
    with get_db_conn() as conn:
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT hora, veiculo, cor, chassi, proposta, vendedor, vu,
                   emplacamento, acessorios, nome, cpfcnpj, telefone, email, observacoes
            FROM   entregas
            WHERE  {where_sql}
            ORDER  BY hora
            """,
            params,
        )
        return cursor.fetchall()


# ---------------------------------------------------------------------------
# MONTAGEM DO HTML
# ---------------------------------------------------------------------------

_CSS = """
body {
    font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;
    margin: 20px;
    background-color: #f0f2f5;
    color: #333;
    font-size: 12px;
}
.header {
    text-align: center;
    margin-bottom: 20px;
    border-bottom: 3px solid #2B3A28;
    padding-bottom: 10px;
}
h1  { color: #212529; margin: 0; font-size: 24px; }
p.date { font-size: 1.2em; color: #6c757d; margin-top: 5px; }

table { width: 100%; border-collapse: collapse; background-color: #fff;
        box-shadow: 0 1px 3px rgba(0,0,0,.1); }
th, td { padding: 8px 10px; border: 1px solid #dee2e6; text-align: left; vertical-align: top; }
th { background-color: #2B3A28; color: #fff; text-transform: uppercase; font-size: 11px; }
tr:nth-child(even) { background-color: #f8f9fa; }
tr:hover          { background-color: #e9ecef; }
.vazio { text-align: center; font-style: italic; color: #6c757d; padding: 20px; }

.badge-sim { background:#2B3A28; color:#fff; padding:2px 7px; border-radius:12px; font-size:10px; }
.badge-nao { background:#c0392b; color:#fff; padding:2px 7px; border-radius:12px; font-size:10px; }

.btn-container { text-align:center; margin-bottom:20px; }
.btn { padding:10px 20px; margin:0 10px; font-size:14px; cursor:pointer;
       border:none; border-radius:5px; color:#fff; font-weight:bold; transition:.2s; }
.btn-print { background-color:#2B3A28; }
.btn-print:hover { background-color:#1E291C; }
.btn-copy  { background-color:#D4AF37; color:#000; }
.btn-copy:hover  { background-color:#B8962E; }

@media print {
    .no-print { display:none !important; }
    body { background-color:#fff; margin:0; }
    #relatorio-area { padding:0 !important; box-shadow:none !important; }
}
"""

_JS = """
function copiarImagem() {
    const el  = document.getElementById("relatorio-area");
    const btn = document.querySelector(".btn-copy");
    const orig = btn.innerHTML;
    btn.innerHTML = "⏳ Copiando...";
    html2canvas(el, { scale: 2 }).then(canvas => {
        canvas.toBlob(blob => {
            try {
                navigator.clipboard.write([new ClipboardItem({'image/png': blob})])
                    .then(() => { btn.innerHTML = "✅ Copiado!"; setTimeout(()=>btn.innerHTML=orig,3000); })
                    .catch(err => { alert('Erro: ' + err); btn.innerHTML = orig; });
            } catch(e) {
                alert('Navegador não suporta cópia direta. Tire um print.');
                btn.innerHTML = orig;
            }
        });
    });
}
"""


def _montar_linhas_tabela(dados: list) -> str:
    if not dados:
        return "<tr><td colspan='8' class='vazio'>Nenhum agendamento para esta data.</td></tr>"

    linhas = []
    for row in dados:
        hora, veiculo, cor, chassi, prop, vend, vu, emplac, acess, nome, cpf, tel, email, obs = row
        emplac_badge = '<span class="badge-sim">SIM</span>' if emplac else '<span class="badge-nao">NÃO</span>'
        linhas.append(f"""
        <tr>
            <td><strong>{_esc(hora)}</strong></td>
            <td><strong>{_esc(veiculo)}</strong><br><small style="color:#666">{_esc(cor)}</small></td>
            <td style="font-family:monospace">{_esc(chassi)}</td>
            <td>{_esc(prop)}<br><small style="color:#666">{_esc(vend)}</small></td>
            <td>{_esc(vu)}</td>
            <td>{_esc(acess)}<br><small>Emplacamento: {emplac_badge}</small></td>
            <td>
                <strong>{_esc(nome)}</strong><br>
                <small>{_esc(tel)} | {_esc(cpf)}</small><br>
                <small style="color:#1565C0">{_esc(email)}</small>
            </td>
            <td>{_esc(obs)}</td>
        </tr>""")
    return "\n".join(linhas)


def _montar_html(
    data_str: str,
    loja_filtro=None,
    nome_usuario: str | None = None,
) -> str:
    cabecalho = _texto_data_cabecalho(data_str)
    dados     = _buscar_dados_relatorio(data_str, loja_filtro=loja_filtro, nome_usuario=nome_usuario)
    linhas    = _montar_linhas_tabela(dados)
    total     = len(dados)

    return f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <title>Relatório de Entregas — {_esc(data_str, '')}</title>
  <script src="https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js"></script>
  <style>{_CSS}</style>
</head>
<body>
  <div class="btn-container no-print">
    <button class="btn btn-print" onclick="window.print()">🖨️ Imprimir</button>
    <button class="btn btn-copy"  onclick="copiarImagem()">📋 Copiar como Imagem</button>
  </div>

  <div id="relatorio-area" style="background:#fff;padding:30px;border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)">
    <div class="header">
      <h1>Relatório Diário de Entregas</h1>
      <p class="date">Data: <strong>{_esc(cabecalho, '')}</strong> &nbsp;|&nbsp; Total: <strong>{total}</strong></p>
    </div>
    <table>
      <tr>
        <th>Hora</th>
        <th>Veículo / Cor</th>
        <th>Chassi</th>
        <th>Proposta / Vendedor</th>
        <th>Placa (V.U)</th>
        <th>Acessórios / Emplacamento</th>
        <th>Cliente / Contato / CPF / E-Mail</th>
        <th>Observações</th>
      </tr>
      {linhas}
    </table>
  </div>

  <script>{_JS}</script>
</body>
</html>"""


# ---------------------------------------------------------------------------
# FUNÇÃO PRINCIPAL
# ---------------------------------------------------------------------------

def gerar_relatorio_revisoes(rows: list) -> tuple[bool, str]:
    """
    Gera HTML com agendamentos sem revisão marcada e abre no navegador.
    rows: lista de dicts com keys id, hora, data_entrega, veiculo, nome, chassi, vendedor
    """
    try:
        total   = len(rows)
        hoje    = datetime.now().strftime("%d/%m/%Y %H:%M")
        linhas  = ""
        if not rows:
            linhas = "<tr><td colspan='8' class='vazio'>Nenhuma revisão pendente.</td></tr>"
        else:
            for i, r in enumerate(rows, 1):
                bg    = "#fff" if i % 2 == 1 else "#f8f9fa"
                prop  = _esc(r.get('proposta', ''), '')
                tipo  = _esc(r.get('tipo_proposta', ''), '')
                cpf   = _esc(r.get('cpfcnpj', ''), '')
                acess = _esc(r.get('acessorios', ''), '')
                prop_txt = f"{prop}" + (f" <small style='color:#888'>({tipo})</small>" if tipo else "")
                linhas += f"""
                <tr style="background:{bg}">
                    <td style="text-align:center;font-weight:bold;color:#c0392b">{i}</td>
                    <td><strong>{_esc(r.get('data_entrega'))}</strong>
                        <small style="color:#888"> {_esc(r.get('hora'))}</small></td>
                    <td><strong>{_esc(r.get('veiculo'))}</strong></td>
                    <td>{_esc(r.get('nome'))}<br>
                        <small style="color:#888;font-family:monospace">{cpf}</small></td>
                    <td style="font-family:monospace;font-size:11px">{_esc(r.get('chassi'))}</td>
                    <td>{_esc(r.get('vendedor'))}</td>
                    <td>{prop_txt or '-'}</td>
                    <td style="font-size:11px;color:#555">{acess or '-'}</td>
                </tr>"""

        # Texto para copiar (usado pelo botão JS)
        texto_lista = f"REVISÕES PENDENTES — {hoje}\\n\\n"
        for i, r in enumerate(rows, 1):
            texto_lista += (
                f"{i}. {r.get('veiculo','')} — {r.get('nome','')} "
                f"| Chassi: {r.get('chassi','')} "
                f"| Data: {r.get('data_entrega','')} {r.get('hora','')} "
                f"| Vendedor: {r.get('vendedor','')}\\n"
            )

        html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <title>Revisões Pendentes — {hoje}</title>
  <style>{_CSS}
    .warn {{ color:#c0392b; font-weight:bold; }}
    textarea#txt {{ width:100%; height:140px; font-family:monospace; font-size:12px;
                    background:#1a1a1a; color:#e0e0e0; border:1px solid #333;
                    padding:10px; border-radius:6px; resize:vertical; }}
  </style>
</head>
<body>
  <div class="btn-container no-print">
    <button class="btn btn-print" onclick="window.print()">🖨️ Imprimir</button>
    <button class="btn btn-copy" onclick="copiarTexto()" style="background:#2B3A28;color:#fff">📋 Copiar Texto</button>
  </div>
  <div id="relatorio-area" style="background:#fff;padding:30px;border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)">
    <div class="header">
      <h1>📅 Revisões Pendentes</h1>
      <p class="date">Gerado em: <strong>{hoje}</strong> &nbsp;|&nbsp;
         Total: <strong class="warn">{total}</strong></p>
    </div>
    <table>
      <tr>
        <th>#</th><th>Data / Hora</th><th>Veículo</th>
        <th>Cliente / CPF</th><th>Chassi</th><th>Vendedor</th>
        <th>Proposta / Tipo</th><th>Acessórios</th>
      </tr>
      {linhas}
    </table>
    <h3 style="margin-top:28px;color:#333">Texto para copiar / e-mail</h3>
    <textarea id="txt" readonly>{_esc(texto_lista.replace(chr(92)+'n', chr(10)), '')}</textarea>
  </div>
  <script>
  function copiarTexto() {{
    const ta = document.getElementById('txt');
    ta.select();
    document.execCommand('copy');
    alert('Texto copiado para a área de transferência!');
  }}
  </script>
</body>
</html>"""

        pasta  = tempfile.gettempdir()
        arq    = os.path.join(pasta, "revisoes_pendentes.html")
        with open(arq, "w", encoding="utf-8") as f:
            f.write(html)
        return True, arq

    except Exception as e:
        logger.error(f"Erro ao gerar relatório de revisões: {e}")
        return False, str(e)


def gerar_relatorio_pendencias(rows: list) -> tuple[bool, str]:
    """
    Gera HTML com veículos entregues que possuem pendências e abre no navegador.
    rows: lista de dicts com keys id, data_entrega, veiculo, nome, chassi,
          vendedor, pendencias, pend_financeiro, pend_oficina
    """
    try:
        total = len(rows)
        hoje  = datetime.now().strftime("%d/%m/%Y %H:%M")
        linhas = ""
        if not rows:
            linhas = "<tr><td colspan='8' class='vazio'>Nenhuma pendência registrada.</td></tr>"
        else:
            for i, r in enumerate(rows, 1):
                bg   = "#fff" if i % 2 == 1 else "#f8f9fa"
                pend = _esc(r.get('pendencias', ''), '')
                pf   = r.get('pend_financeiro')
                po   = r.get('pend_oficina')
                badge_pf = ('<span class="badge-nao">SIM</span>' if pf else '-')
                badge_po = ('<span style="background:#7B3F00;color:#fff;padding:2px 7px;'
                            'border-radius:12px;font-size:10px">SIM</span>' if po else '-')
                linhas += f"""
                <tr style="background:{bg}">
                    <td style="text-align:center;font-weight:bold">{i}</td>
                    <td><strong>{_esc(r.get('data_entrega'))}</strong></td>
                    <td><strong>{_esc(r.get('veiculo'))}</strong></td>
                    <td>{_esc(r.get('nome'))}<br>
                        <small style="color:#888;font-family:monospace">{_esc(r.get('chassi'))}</small></td>
                    <td>{_esc(r.get('vendedor'))}</td>
                    <td style="text-align:center">{badge_pf}</td>
                    <td style="text-align:center">{badge_po}</td>
                    <td style="color:#c0392b;font-weight:500">{pend}</td>
                </tr>"""

        html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <title>Pendências de Entregues — {hoje}</title>
  <style>{_CSS}</style>
</head>
<body>
  <div class="btn-container no-print">
    <button class="btn btn-print" onclick="window.print()">🖨️ Imprimir</button>
  </div>
  <div id="relatorio-area" style="background:#fff;padding:30px;border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)">
    <div class="header">
      <h1>⚠️ Pendências — Veículos Entregues</h1>
      <p class="date">Gerado em: <strong>{hoje}</strong> &nbsp;|&nbsp;
         Total com pendência: <strong style="color:#c0392b">{total}</strong></p>
    </div>
    <table>
      <tr>
        <th>#</th><th>Data Entrega</th><th>Veículo</th>
        <th>Cliente / Chassi</th><th>Vendedor</th>
        <th>Pend. Financeiro</th><th>Pend. Oficina</th><th>Pendências (Notas)</th>
      </tr>
      {linhas}
    </table>
  </div>
</body>
</html>"""

        pasta = tempfile.gettempdir()
        arq   = os.path.join(pasta, "pendencias_entregues.html")
        with open(arq, "w", encoding="utf-8") as f:
            f.write(html)
        return True, arq

    except Exception as e:
        logger.error(f"Erro ao gerar relatório de pendências: {e}")
        return False, str(e)


def gerar_relatorio_fordpass(rows: list) -> tuple[bool, str]:
    """
    Relatório de FordPass para todos os veículos entregues.
    rows: lista de dicts — id, data_entrega, veiculo, nome, chassi, vendedor, fordpass, sales, loja (opcional)
    """
    try:
        from services.database import get_app_name_for_loja
        from collections import Counter
        
        # Determina o aplicativo dominante com base nas lojas dos registros
        lojas = [r.get("loja") for r in rows if r.get("loja")]
        if lojas:
            loja_dominante = Counter(lojas).most_common(1)[0][0]
            app_name = get_app_name_for_loja(loja_dominante)
        else:
            app_name = "App Cliente"

        hoje   = datetime.now().strftime("%d/%m/%Y %H:%M")
        total  = len(rows)
        feitos = sum(1 for r in rows if r.get("fordpass"))
        pend   = total - feitos
        sales_sim = sum(1 for r in rows if r.get("sales"))
        linhas = ""
        for i, r in enumerate(rows, 1):
            fp = r.get("fordpass")
            sl = r.get("sales")
            badge_fp = ('<span class="badge-sim">SIM</span>' if fp
                        else '<span class="badge-nao">NÃO</span>')
            badge_sl = ('<span class="badge-sim">SIM</span>' if sl
                        else '<span class="badge-nao">NÃO</span>')
            row_style = "" if fp else ' style="background:#fff3cd"'
            linhas += f"""
            <tr{row_style}>
                <td style="text-align:center">{i}</td>
                <td><strong>{_esc(r.get('data_entrega'))}</strong></td>
                <td><strong>{_esc(r.get('veiculo'))}</strong></td>
                <td>{_esc(r.get('nome'))}</td>
                <td style="font-family:monospace;font-size:11px">{_esc(r.get('chassi'))}</td>
                <td>{_esc(r.get('vendedor'))}</td>
                <td style="text-align:center">{badge_fp}</td>
                <td style="text-align:center">{badge_sl}</td>
            </tr>"""

        html = f"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
  <meta charset="UTF-8">
  <title>{app_name} — {hoje}</title>
  <style>{_CSS}
    .resumo-cards {{ display:flex; gap:20px; margin-bottom:20px; }}
    .card {{ flex:1; background:#fff; border-radius:8px; padding:16px; text-align:center;
             box-shadow:0 1px 4px rgba(0,0,0,.1); }}
    .card-num {{ font-size:32px; font-weight:bold; }}
    tr[style*="fff3cd"] td {{ color:#856404; }}
  </style>
</head>
<body>
  <div class="btn-container no-print">
    <button class="btn btn-print" onclick="window.print()">🖨️ Imprimir</button>
  </div>
  <div id="relatorio-area" style="background:#fff;padding:30px;border-radius:8px;box-shadow:0 2px 10px rgba(0,0,0,.1)">
    <div class="header">
      <h1>🔵 Relatório {app_name}</h1>
      <p class="date">Gerado em: <strong>{hoje}</strong> &nbsp;|&nbsp; Total entregues: <strong>{total}</strong></p>
    </div>
    <div class="resumo-cards no-print">
      <div class="card"><div class="card-num" style="color:#2B3A28">{feitos}</div><div>{app_name} Feito</div></div>
      <div class="card"><div class="card-num" style="color:#c0392b">{pend}</div><div>{app_name} Pendente</div></div>
      <div class="card"><div class="card-num" style="color:#E65100">{sales_sim}</div><div>Sales Ativado</div></div>
      <div class="card"><div class="card-num" style="color:#555">{total}</div><div>Total</div></div>
    </div>
    <table>
      <tr>
        <th>#</th><th>Data Entrega</th><th>Veículo</th>
        <th>Cliente</th><th>Chassi</th><th>Vendedor</th><th>{app_name}</th><th>Sales</th>
      </tr>
      {linhas}
    </table>
  </div>
</body>
</html>"""

        pasta = tempfile.gettempdir()
        app_name_clean = "".join(c for c in app_name if c.isalnum() or c in (' ', '_', '-')).strip().replace(' ', '_').lower()
        arq   = os.path.join(pasta, f"{app_name_clean}_entregues.html")
        with open(arq, "w", encoding="utf-8") as f:
            f.write(html)
        return True, arq

    except Exception as e:
        logger.error(f"Erro ao gerar relatório FordPass: {e}")
        return False, str(e)


def gerar_relatorio_html(data_str: str) -> tuple[bool, str]:
    """
    Gera o HTML e abre no navegador.

    Retorna (sucesso: bool, mensagem: str).
    """
    try:
        html = _montar_html(data_str)

        pasta_temp  = tempfile.gettempdir()
        nome_arq    = f"Relatorio_{data_str.replace('/', '-')}.html"
        caminho     = os.path.join(pasta_temp, nome_arq)

        with open(caminho, "w", encoding="utf-8") as f:
            f.write(html)

        logger.info(f"Relatório HTML gerado: {caminho}")
        return True, caminho

    except Exception as e:
        logger.error(f"Erro ao gerar relatório HTML: {e}")
        return False, str(e)
