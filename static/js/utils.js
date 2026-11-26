/* utils.js — Utilitários globais AutoDocs Jeep */

/** Retorna o token CSRF do meta tag */
function csrfToken() {
  return document.querySelector('meta[name="csrf-token"]')?.content || '';
}

/** Exibe uma notificação toast temporária */
function toast(msg, tipo = 'info', duracaoMs = 3500) {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const el = document.createElement('div');
  el.className = 'toast toast-' + tipo;
  el.textContent = msg;
  container.appendChild(el);
  setTimeout(() => el.remove(), duracaoMs);
}

/** Headers padrão para fetch() com CSRF */
function jsonHeaders() {
  return {
    'Content-Type': 'application/json',
    'X-CSRFToken': csrfToken(),
  };
}

/** Aplica máscara CPF (000.000.000-00) ou CNPJ (00.000.000/0000-00) */
function mascaraCpfCnpj(valor) {
  let v = valor.replace(/\D/g, '');
  if (v.length <= 11) {
    v = v.replace(/(\d{3})(\d)/, '$1.$2');
    v = v.replace(/(\d{3})(\d)/, '$1.$2');
    v = v.replace(/(\d{3})(\d{1,2})$/, '$1-$2');
  } else {
    v = v.slice(0, 14);
    v = v.replace(/(\d{2})(\d)/, '$1.$2');
    v = v.replace(/(\d{3})(\d)/, '$1.$2');
    v = v.replace(/(\d{3})(\d)/, '$1/$2');
    v = v.replace(/(\d{4})(\d{1,2})$/, '$1-$2');
  }
  return v;
}

/** Aplica máscara de telefone (XX) XXXXX-XXXX */
function mascaraTelefone(valor) {
  let v = valor.replace(/\D/g, '').slice(0, 11);
  if (v.length > 6) {
    v = v.replace(/^(\d{2})(\d{5})(\d{0,4}).*/, '($1) $2-$3');
  } else if (v.length > 2) {
    v = v.replace(/^(\d{2})(\d{0,5})/, '($1) $2');
  } else if (v.length > 0) {
    v = v.replace(/^(\d{0,2})/, '($1');
  }
  return v;
}

/** Aplica máscara de CEP (00000-000) */
function mascaraCep(valor) {
  let v = valor.replace(/\D/g, '').slice(0, 8);
  if (v.length > 5) v = v.replace(/(\d{5})(\d)/, '$1-$2');
  return v;
}

/** Converte data ISO (YYYY-MM-DD) → BR (DD/MM/YYYY) */
function isoParaBR(iso) {
  if (!iso) return '';
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
}

/** Converte data BR (DD/MM/YYYY) → ISO (YYYY-MM-DD) */
function brParaISO(br) {
  if (!br) return '';
  const [d, m, y] = br.split('/');
  return `${y}-${m}-${d}`;
}

/** Configura HTMX para incluir CSRF token automaticamente */
document.addEventListener('htmx:configRequest', function(evt) {
  evt.detail.headers['X-CSRFToken'] = csrfToken();
});
