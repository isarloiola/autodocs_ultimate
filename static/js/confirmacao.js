/* confirmacao.js — Utilitários de confirmação standalone */

/**
 * Componente Alpine para a página confirmacao/modal.html (standalone).
 * Usado quando a confirmação é acessada diretamente por ID de entrega.
 */
function confirmacaoStandalone(entregaId) {
  return {
    entrega: null,
    telefone: '',
    email: '',
    mensagem: '',
    historico: [],
    enviando: false,
    templates: [],
    templateSel: null,

    async init() {
      try {
        const [regRes, tmplRes, histRes] = await Promise.all([
          fetch('/entregas/api/' + entregaId),
          fetch('/confirmacoes/api/templates'),
          fetch('/confirmacoes/api/' + entregaId),
        ]);
        this.entrega   = await regRes.json();
        this.templates = await tmplRes.json();
        this.historico = await histRes.json();

        this.telefone = this.entrega.telefone || '';
        this.email    = this.entrega.email    || '';

        const waTmpl = this.templates.find(t => t.meio !== 'Email');
        if (waTmpl) this.mensagem = waTmpl.conteudo;
      } catch(e) {
        toast('Erro ao carregar dados.', 'error');
      }
    },

    aplicarTemplate(tmpl) {
      this.mensagem = tmpl.conteudo;
    },

    async enviarWhatsapp() {
      if (!this.telefone) { toast('Informe o telefone.', 'error'); return; }
      this.enviando = true;
      try {
        const res  = await fetch('/confirmacoes/api/' + entregaId + '/whatsapp', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ telefone: this.telefone, mensagem: this.mensagem }),
        });
        const data = await res.json();
        if (data.ok) {
          window.open(data.url, '_blank');
          toast('WhatsApp aberto.', 'success');
          await this._recarregar();
        } else {
          toast(data.msg || 'Erro.', 'error');
        }
      } finally {
        this.enviando = false;
      }
    },

    async enviarEmail() {
      if (!this.email) { toast('Informe o e-mail.', 'error'); return; }
      this.enviando = true;
      try {
        const res  = await fetch('/confirmacoes/api/' + entregaId + '/email', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ email: this.email, mensagem: this.mensagem }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('E-mail enviado.', 'success');
          await this._recarregar();
        } else {
          toast(data.msg || 'Erro ao enviar e-mail.', 'error');
        }
      } finally {
        this.enviando = false;
      }
    },

    async _recarregar() {
      const res = await fetch('/confirmacoes/api/' + entregaId);
      this.historico = await res.json();
    },
  };
}
