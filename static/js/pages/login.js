/* static/js/pages/login.js — extraído de templates/auth/login.html */
function loginForm(centralTiUrlConfig = '') {
  return {
    form: { login: '', senha: '' },
    erro: '',
    carregando: false,
    conviteCopiado: false,
    centralTiUrl: (function () {
      const cfg = (centralTiUrlConfig || '').trim();
      if (cfg) return cfg;
      const host = window.location.hostname || 'localhost';
      return `https://${host}:9090/#/tickets`;
    })(),

    async copiarConvite() {
      const link = window.location.origin + '/auth/cadastrar';
      let ok = false;
      if (navigator.clipboard && window.isSecureContext) {
        try {
          await navigator.clipboard.writeText(link);
          ok = true;
        } catch (e) {}
      }
      if (!ok) {
        const input = document.createElement('textarea');
        input.value = link;
        input.style.position = 'fixed';
        input.style.left = '-9999px';
        document.body.appendChild(input);
        input.select();
        try { ok = document.execCommand('copy'); } catch (e) {}
        document.body.removeChild(input);
      }
      if (ok) {
        this.conviteCopiado = true;
        setTimeout(() => { this.conviteCopiado = false; }, 2500);
      } else {
        alert('Copie o link de convite:\n' + link);
      }
    },

    async submit() {
      if (!this.form.login.trim() || !this.form.senha) {
        this.erro = 'Preencha login e senha.';
        return;
      }
      this.carregando = true;
      this.erro = '';
      try {
        const res = await fetch('/auth/login', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
          },
          body: JSON.stringify(this.form),
        });
        const data = await res.json();
        if (data.ok) {
          window.location.href = data.redirect || '/entregas/';
        } else {
          this.erro = data.msg || 'Credenciais inválidas.';
        }
      } catch(e) {
        this.erro = 'Erro de conexão. Tente novamente.';
      } finally {
        this.carregando = false;
      }
    },
  };
}
