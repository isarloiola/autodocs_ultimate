/* static/js/pages/cadastrar.js — extraído de templates/auth/cadastrar.html */
const LOJAS_DISPONIVEIS = PAGE.lojas;

function signupForm() {
  return {
    lojasDisponiveis: LOJAS_DISPONIVEIS,
    todas_lojas: false,
    lojas_sel: [],
    form: {
      nome: '',
      nivel: 'vendedor',
      cpf: '',
      loja: '',
      email: '',
      telefone: '',
      login: '',
      senha: ''
    },
    erro: '',
    sucesso: '',
    carregando: false,

    toggleTodasLojas(checked) {
      this.todas_lojas = checked;
    },

    toggleLoja(loja, checked) {
      const u = String(loja || '').trim().toUpperCase();
      if (!u) return;
      if (checked) {
        if (!this.lojas_sel.includes(u)) this.lojas_sel.push(u);
      } else {
        this.lojas_sel = this.lojas_sel.filter(x => x !== u);
      }
    },

    maskCpf(e) {
      const digits = e.target.value.replace(/\D/g, "").slice(0, 11);
      this.form.cpf = mascaraCpfCnpj(digits);
    },

    maskTelefone(e) {
      this.form.telefone = mascaraTelefone(e.target.value);
    },

    async submit() {
      const payload = { ...this.form };
      if (payload.nivel === 'consultor') {
        payload.loja = this.todas_lojas ? '*' : this.lojas_sel.join(',');
        if (!payload.loja) {
          this.erro = 'Por favor, selecione ao menos uma loja para consulta.';
          return;
        }
      } else if (!payload.loja) {
        this.erro = 'Por favor, selecione sua loja principal.';
        return;
      }
      this.carregando = true;
      this.erro = '';
      this.sucesso = '';

      try {
        const res = await fetch('/auth/cadastrar', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
          },
          body: JSON.stringify(payload)
        });
        
        const data = await res.json();
        if (data.ok) {
          this.sucesso = data.msg;
          // Limpa formulário
          this.todas_lojas = false;
          this.lojas_sel = [];
          this.form = {
            nome: '',
            nivel: 'vendedor',
            cpf: '',
            loja: '',
            email: '',
            telefone: '',
            login: '',
            senha: ''
          };
          setTimeout(() => {
            window.location.href = '/auth/login';
          }, 4000);
        } else {
          this.erro = data.msg || 'Falha ao solicitar cadastro.';
        }
      } catch (e) {
        this.erro = 'Erro de rede. Verifique sua conexão e tente novamente.';
      } finally {
        this.carregando = false;
      }
    }
  };
}
