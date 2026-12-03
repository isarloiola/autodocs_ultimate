/* static/js/pages/usuarios.js — extraído de templates/usuarios/lista.html */
function usuarios() {
  return {
    podeGerenciarAdmins: PAGE.podeGerenciarAdmins,
    rows:    [],
    logs:    [],
    gerentes:[],
    lojas:   [],
    aba:     'usuarios',
    busca:   '',
    labelNivel(n) {
      if (n === 'admin') return 'ADMIN PRINCIPAL';
      if (n === 'admin-operacional') return 'ADMIN OPERACIONAL';
      if (n === 'entrega-tecnica') return 'ENTREGA TÉCNICA';
      if (n === 'acessorio') return 'ACESSÓRIOS';
      return (n || '').toUpperCase();
    },
    modal: {
      aberto: false,
      id:     null,
      form:   { nivel: 'vendedor', ativo: true, gerente_id: '' },
    },
    redef: {
      aberto: false,
      id:     null,
      nome:   '',
      nova:   '',
      confirmar: '',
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

    get filtrados() {
      const q = this.busca.toLowerCase().trim();
      if (!q) return this.rows;
      return this.rows.filter(u =>
        (u.nome  || '').toLowerCase().includes(q) ||
        (u.login || '').toLowerCase().includes(q) ||
        (u.nivel || '').toLowerCase().includes(q)
      );
    },

    async init() {
      await Promise.all([this.carregar(), this.carregarGerentes(), this.carregarLojas()]);
    },

    async carregar() {
      const res = await fetch('/usuarios/api/');
      this.rows = await res.json();
    },

    async carregarGerentes() {
      const res    = await fetch('/usuarios/api/gerentes');
      this.gerentes = await res.json();
    },

    async carregarLojas() {
      try {
        const res  = await fetch('/configuracoes/lojas/api/lista');
        this.lojas = await res.json();
      } catch(e) { this.lojas = []; }
    },

    async carregarLogs() {
      const res = await fetch('/usuarios/api/logs?limite=200');
      this.logs = await res.json();
    },

    async abrirModal(u = null) {
      await this.carregarLojas();
      if (u) {
        const rawLoja = (u.loja || '').trim();
        const todas = rawLoja === '*';
        const sel = (!todas && rawLoja) ? rawLoja.split(',').map(s => s.trim().toUpperCase()).filter(Boolean) : [];
        this.modal = {
          aberto: true, id: u.id,
          form: { ...u, ativo: !!u.ativo, gerente_ids: u.gerentes_ids || [], todas_lojas: todas, lojas_sel: sel },
        };
      } else {
        this.modal = { aberto: true, id: null, form: { nivel: 'vendedor', ativo: true, gerente_ids: [], loja: '', todas_lojas: false, lojas_sel: [] } };
      }
    },

    toggleTodasLojas(checked) {
      this.modal.form.todas_lojas = checked;
      this.modal.form.loja = checked ? '*' : (this.modal.form.lojas_sel || []).join(',');
    },

    toggleLojaUsuario(loja, checked) {
      if (!this.modal.form.lojas_sel) this.modal.form.lojas_sel = [];
      const u = loja.toUpperCase();
      if (checked) {
        if (!this.modal.form.lojas_sel.includes(u)) this.modal.form.lojas_sel.push(u);
      } else {
        this.modal.form.lojas_sel = this.modal.form.lojas_sel.filter(x => x !== u);
      }
      this.modal.form.loja = this.modal.form.lojas_sel.join(',');
    },

    toggleGerente(id, checked) {
      if (!this.modal.form.gerente_ids) this.modal.form.gerente_ids = [];
      if (checked) {
        if (!this.modal.form.gerente_ids.includes(id)) this.modal.form.gerente_ids.push(id);
      } else {
        this.modal.form.gerente_ids = this.modal.form.gerente_ids.filter(x => x !== id);
      }
    },

    async salvar() {
      const url    = this.modal.id ? '/usuarios/api/' + this.modal.id : '/usuarios/api/';
      const method = this.modal.id ? 'PUT' : 'POST';
      const body   = { ...this.modal.form };
      if (['consultor', 'acessorio'].includes(body.nivel)) {
        body.loja = body.todas_lojas ? '*' : (body.lojas_sel || []).join(',');
      }
      if (body.nivel === 'consultor' && !body.loja) {
        toast('Selecione ao menos uma loja autorizada para o Consultor.', 'error');
        return;
      }
      body.gerente_ids = body.gerente_ids || [];
      const res    = await fetch(url, {
        method,
        headers: jsonHeaders(),
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (data.ok) {
        this.modal.aberto = false;
        toast(data.msg || 'Usuário salvo.', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao salvar.', 'error');
      }
    },

    async excluir(id) {
      if (!confirm('Excluir este usuário? Esta ação não pode ser desfeita.')) return;
      const res  = await fetch('/usuarios/api/' + id, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) { toast('Usuário excluído.', 'success'); this.carregar(); }
      else toast(data.msg || 'Erro ao excluir.', 'error');
    },

    abrirRedefinirSenha(u) {
      this.redef = { aberto: true, id: u.id, nome: u.nome, nova: '', confirmar: '' };
    },

    async confirmarRedefinirSenha() {
      if (this.redef.nova.length < 8) { toast('Mínimo 8 caracteres.', 'error'); return; }
      if (this.redef.nova !== this.redef.confirmar) { toast('Senhas não coincidem.', 'error'); return; }
      const res = await fetch('/usuarios/api/' + this.redef.id + '/redefinir-senha', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ nova_senha: this.redef.nova }),
      });
      const data = await res.json();
      if (data.ok) {
        this.redef.aberto = false;
        toast('Senha redefinida com sucesso.', 'success');
      } else {
        toast(data.msg || 'Erro ao redefinir senha.', 'error');
      }
    },
  };
}
