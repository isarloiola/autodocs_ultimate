/* static/js/pages/solicitacoes_cadastro.js — extraído de templates/usuarios/solicitacoes_cadastro.html */
const LOJAS_DISPONIVEIS = PAGE.lojas;
const IS_ADMIN = PAGE.isAdmin;

function solicitacoesCadastro() {
  return {
    lojas: LOJAS_DISPONIVEIS,
    status_filtro: 'pendente',
    carregando: false,
    rows: [],
    modalOpen: false,
    selectedId: null,
    modalForm: {
      nome: '',
      nivel: 'vendedor',
      loja: '',
      todas_lojas: false,
      lojas_sel: [],
      cpf: '',
      email: '',
      telefone: ''
    },
    usaMultiLojas() {
      return this.modalForm.nivel === 'consultor' || (IS_ADMIN && this.modalForm.nivel === 'acessorio');
    },
    onNivelChange() {
      if (this.usaMultiLojas()) {
        if (!this.modalForm.todas_lojas && (!this.modalForm.lojas_sel || this.modalForm.lojas_sel.length === 0) && this.modalForm.loja) {
          const raw = this.modalForm.loja.trim().toUpperCase();
          if (raw === '*') {
            this.modalForm.todas_lojas = true;
          } else {
            this.modalForm.lojas_sel = raw.split(',').map(s => s.trim()).filter(Boolean);
          }
        }
      } else if (!this.modalForm.loja && this.modalForm.lojas_sel && this.modalForm.lojas_sel.length > 0) {
        this.modalForm.loja = this.modalForm.lojas_sel[0];
      }
    },
    toggleTodasLojas(checked) {
      this.modalForm.todas_lojas = checked;
    },
    toggleLojaModal(loja, checked) {
      if (!this.modalForm.lojas_sel) this.modalForm.lojas_sel = [];
      const u = String(loja || '').trim().toUpperCase();
      if (!u) return;
      if (checked) {
        if (!this.modalForm.lojas_sel.includes(u)) this.modalForm.lojas_sel.push(u);
      } else {
        this.modalForm.lojas_sel = this.modalForm.lojas_sel.filter(x => x !== u);
      }
    },
    conviteModal: { aberto: false, copiado: false },
    get linkConvite() {
      return window.location.origin + '/auth/cadastrar';
    },
    abrirModalConvite() {
      this.conviteModal = { aberto: true, copiado: false };
    },
    async copiarLinkConvite() {
      let ok = false;
      if (navigator.clipboard && window.isSecureContext) {
        try {
          await navigator.clipboard.writeText(this.linkConvite);
          ok = true;
        } catch (e) {}
      }
      if (!ok) {
        const input = document.createElement('textarea');
        input.value = this.linkConvite;
        input.style.position = 'fixed';
        input.style.left = '-9999px';
        document.body.appendChild(input);
        input.select();
        try { ok = document.execCommand('copy'); } catch (e) {}
        document.body.removeChild(input);
      }
      if (ok) {
        this.conviteModal.copiado = true;
        toast('Link de convite copiado!', 'success');
        setTimeout(() => { this.conviteModal.copiado = false; }, 2000);
      } else {
        toast('Selecione e copie o texto manualmente.', 'error');
      }
    },
    enviarConviteWhatsApp() {
      const msg = `Olá! Acesse o link para solicitar seu cadastro no AutoDocs: ${this.linkConvite}`;
      window.open(`https://api.whatsapp.com/send?text=${encodeURIComponent(msg)}`, '_blank');
    },

    async carregar() {
      this.carregando = true;
      try {
        const res = await fetch(`/usuarios/api/solicitacoes?status=${this.status_filtro}`);
        const data = await res.json();
        this.rows = data;
      } catch (e) {
        toast('Erro ao buscar solicitações de cadastro.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    filtrar(status) {
      this.status_filtro = status;
      this.carregar();
    },

    abrirAprovarModal(r) {
      this.selectedId = r.id;
      const rawLoja = (r.loja || '').trim();
      const todas = rawLoja === '*';
      const sel = (!todas && rawLoja) ? rawLoja.split(',').map(s => s.trim().toUpperCase()).filter(Boolean) : [];
      this.modalForm = {
        nome: r.nome,
        nivel: r.nivel,
        loja: todas ? '*' : (sel[0] || rawLoja),
        todas_lojas: todas,
        lojas_sel: sel,
        cpf: r.cpf || '',
        email: r.email || '',
        telefone: r.telefone || ''
      };
      this.modalOpen = true;
    },

    async confirmarAprovacao() {
      const lojaFinal = this.usaMultiLojas()
        ? (this.modalForm.todas_lojas ? '*' : (this.modalForm.lojas_sel || []).join(','))
        : (this.modalForm.loja || '').trim();

      if (!lojaFinal) {
        toast('Selecione ao menos uma loja autorizada.', 'error');
        return;
      }

      const dadosEnviar = {
        nome: this.modalForm.nome,
        nivel: this.modalForm.nivel,
        loja: lojaFinal,
        cpf: this.modalForm.cpf,
        email: this.modalForm.email,
        telefone: this.modalForm.telefone,
      };

      try {
        const res = await fetch(`/usuarios/api/solicitacoes/${this.selectedId}/processar`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            acao: 'aprovado',
            dados: dadosEnviar
          })
        });
        const data = await res.json();
        if (data.ok) {
          toast(data.msg, 'success');
          this.modalOpen = false;
          this.carregar();
        } else {
          toast(data.msg || 'Erro ao aprovar cadastro.', 'error');
        }
      } catch (e) {
        toast('Erro de conexão ao processar aprovação.', 'error');
      }
    },

    async recusar(id) {
      if (!confirm('Deseja realmente recusar esta solicitação de cadastro? Ela será excluída permanentemente.')) {
        return;
      }
      try {
        const res = await fetch(`/usuarios/api/solicitacoes/${id}/processar`, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            acao: 'recusado'
          })
        });
        const data = await res.json();
        if (data.ok) {
          toast(data.msg, 'success');
          this.carregar();
        } else {
          toast(data.msg || 'Erro ao recusar cadastro.', 'error');
        }
      } catch (e) {
        toast('Erro de conexão ao processar recusa.', 'error');
      }
    }
  };
}
