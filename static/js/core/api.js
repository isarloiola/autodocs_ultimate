/* static/js/core/api.js — Wrapper central de fetch (CSRF + JSON + tratamento de 401/403/429).
   Uso: const { ok, data, status } = await apiFetch('/rota', { method: 'POST', body: {...} });
   Não lança exceção em erros HTTP; retorna sempre { ok, status, data }. */
async function apiFetch(url, opts = {}) {
  const init = Object.assign({ method: 'GET', headers: {} }, opts);
  init.headers = Object.assign({ 'X-CSRFToken': csrfToken() }, init.headers || {});
  if (init.body && !(init.body instanceof FormData) && typeof init.body !== 'string') {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(init.body);
  }
  let res;
  try {
    res = await fetch(url, init);
  } catch (e) {
    if (!opts.silent) toast('Falha de rede. Verifique a conexão com o servidor.', 'error');
    return { ok: false, status: 0, data: { ok: false, msg: 'Falha de rede.' } };
  }
  let data = null;
  const tipo = res.headers.get('content-type') || '';
  if (tipo.includes('application/json')) {
    try { data = await res.json(); } catch (e) { data = null; }
  }
  if (!opts.silent) {
    if (res.status === 401) {
      toast('Sessão expirada. Faça login novamente.', 'error');
      setTimeout(() => { window.location.href = '/auth/login'; }, 1200);
    } else if (res.status === 403) {
      toast((data && data.msg) || 'Acesso negado.', 'error');
    } else if (res.status === 429) {
      toast('Muitas requisições. Aguarde alguns instantes.', 'error');
    }
  }
  return { ok: res.ok && (!data || data.ok !== false), status: res.status, data };
}
window.apiFetch = apiFetch;
