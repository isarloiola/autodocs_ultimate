/* static/js/pages/dashboard.js — Lógica Alpine do painel gerencial (`/dashboard/`). */
function dashboard() {
  return {
    metricas:   {},
    hoje:       [],
    pendentes:  [],
    logs:       [],
    lojaFiltro: '',

    async init() {
      try {
        const qs = this.lojaFiltro ? '?loja=' + encodeURIComponent(this.lojaFiltro) : '';
        const fetchJson = async (url) => {
          const r = await fetch(url);
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.json();
        };
        const verTodosLogs = Boolean(window.PAGE && window.PAGE.verTodosLogs);
        const reqs = [
          fetchJson('/dashboard/api/metricas' + qs),
          fetchJson('/dashboard/api/hoje' + qs),
          fetchJson('/dashboard/api/pendentes' + qs),
          verTodosLogs
            ? fetchJson('/dashboard/api/logs?limite=30')
            : Promise.resolve([]),
        ];
        const [m, h, p, l] = await Promise.all(reqs);
        this.metricas  = m;
        this.hoje      = h;
        this.pendentes = p;
        this.logs      = l;
      } catch (e) {
        toast('Erro ao carregar dashboard.', 'error');
      }
    },
  };
}
