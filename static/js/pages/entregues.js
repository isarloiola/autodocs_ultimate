/* static/js/pages/entregues.js — extraído de templates/entregues/lista.html */
const DEFAULT_ENTREGADOR = PAGE.entregador;
const DEFAULT_TELEFONE = PAGE.telefone;

function entreguesPage() {
  return {
    q:            '',
    data:         '',
    lojaFiltro:   '',
    rows:         [],
    carregando:   false,
    selecionados: [],
    detalhe:      { aberto: false, dados: {} },
    digitalModal: {
      aberto: false,
      carregando: false,
      id: null,
      cliente: '',
      estado: null,
      configLoja: null,
      documentos: [],
      email: '',
      enviandoEmail: false,
    },
    modalForms:   {
      aberto: false,
      enviando: false,
      ids: [],
      resumo: '',
      entregador: DEFAULT_ENTREGADOR,
      telefone_entregador: DEFAULT_TELEFONE,
      genero: 'Masculino',
      teste_drive: 'Sim',
      recomendaria: 'Sim',
      status_entrega_forms: 'Na Data Agenda',
      nota_1: '10',
      nota_2: '10',
      nota_4: '10',
    },

    async init() {
      await this.carregar();
    },

    async carregar() {
      this.carregando = true;
      try {
        const p = new URLSearchParams({ status: 'entregue' });
        if (this.q)            p.set('q',            this.q);
        if (this.data)         p.set('data',          this.data);
        if (this.lojaFiltro)   p.set('loja',          this.lojaFiltro);
        const res  = await fetch('/entregas/api/?' + p.toString());
        this.rows  = await res.json();
      } catch(e) {
        toast('Erro ao carregar registros.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    toggleTodos(e) {
      this.selecionados = e.target.checked ? this.rows.map(r => r.id) : [];
    },

    async retornar(id) {
      if (!confirm('Retornar esta entrega para status Agendado?')) return;
      const res  = await fetch('/entregas/api/' + id + '/retornar', {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) { toast('Retornado para agendado.', 'success'); this.carregar(); }
      else toast('Erro ao retornar.', 'error');
    },

    abrirModalForms(ids, row = null) {
      const lista = (ids || []).map(x => Number(x)).filter(Boolean);
      if (lista.length === 0) {
        toast('Selecione ao menos uma entrega para enviar ao Google Forms.', 'info');
        return;
      }
      this.modalForms.ids = lista;
      if (row) {
        this.modalForms.resumo = `Entrega #${row.id} — ${row.cliente || ''} (${row.veiculo || ''}) • Loja: ${row.loja || 'Padrão'}`;
      } else {
        this.modalForms.resumo = `${lista.length} entrega(s) selecionada(s) para envio automático ao Google Forms da respectiva loja.`;
      }
      this.modalForms.entregador = this.modalForms.entregador || DEFAULT_ENTREGADOR;
      this.modalForms.telefone_entregador = this.modalForms.telefone_entregador || DEFAULT_TELEFONE;
      this.modalForms.aberto = true;
    },

    async enviarFormsSubmit() {
      if (!this.modalForms.entregador.trim()) {
        toast('Informe o nome do responsável pela entrega.', 'error');
        return;
      }
      this.modalForms.enviando = true;
      try {
        const res = await fetch('/entregas/api/enviar-forms', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            ids: this.modalForms.ids,
            entregador: this.modalForms.entregador.trim(),
            telefone_entregador: this.modalForms.telefone_entregador.trim(),
            genero: this.modalForms.genero,
            teste_drive: this.modalForms.teste_drive,
            recomendaria: this.modalForms.recomendaria,
            status_entrega_forms: this.modalForms.status_entrega_forms,
            nota_1: this.modalForms.nota_1,
            nota_2: this.modalForms.nota_2,
            nota_4: this.modalForms.nota_4,
          }),
        });
        const data = await res.json();
        if (data.ok) {
          toast(`Formulário enviado com sucesso (${data.sucessos} entrega(s))!`, 'success');
          this.modalForms.aberto = false;
          this.selecionados = [];
          await this.carregar();
        } else {
          const detalheErro = (data.detalhes || []).find(d => !d.ok)?.msg;
          toast(detalheErro || data.msg || 'Erro ao enviar formulário.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao enviar formulário.', 'error');
      } finally {
        this.modalForms.enviando = false;
      }
    },

    async verDetalhes(id) {
      try {
        const res = await fetch('/entregas/api/' + id);
        if (!res.ok) throw new Error();
        this.detalhe.dados  = await res.json();
        this.detalhe.aberto = true;
      } catch(e) {
        toast('Erro ao carregar detalhes.', 'error');
      }
    },

    exportar() {
      if (this.selecionados.length === 0) {
        toast('Selecione ao menos um registro para exportar.', 'info');
        return;
      }
      window.location.href = '/entregas/api/exportar?ids=' + this.selecionados.join(',');
    },

    async abrirEntregaDigital(r) {
      this.digitalModal = {
        aberto: true,
        carregando: true,
        id: r.id,
        cliente: r.cliente || r.nome || '',
        estado: null,
        configLoja: null,
        documentos: [],
        email: '',
        enviandoEmail: false,
      };
      try {
        const res = await fetch('/entrega-digital/api/' + r.id);
        const data = await res.json();
        if (!res.ok || !data.ok) {
          toast(data.msg || 'Erro ao carregar Entrega Digital.', 'error');
          this.digitalModal.aberto = false;
          return;
        }
        this.digitalModal.estado = data.estado;
        this.digitalModal.configLoja = data.config_loja;
        this.digitalModal.documentos = data.documentos || [];
        this.digitalModal.email = (data.entrega && data.entrega.email) || '';
      } catch (e) {
        toast('Erro de rede ao carregar Entrega Digital.', 'error');
        this.digitalModal.aberto = false;
      } finally {
        this.digitalModal.carregando = false;
      }
    },

    nomeTipoDocDigital(tipo) {
      if (tipo === 'dossie_completo') return '📚 Dossiê Completo (Termo + Complemento)';
      if (tipo === 'complemento_posterior') return '📋 Complemento Posterior';
      if (tipo === 'checklist_sem_assinatura') return '🖨️ Checklist sem Assinatura (PDF)';
      return '✍️ Termo Assinado';
    },

    async enviarEmailDigital(docId = null) {
      const email = (this.digitalModal.email || '').trim();
      if (!email) { toast('Informe o e-mail do cliente.', 'error'); return; }
      this.digitalModal.enviandoEmail = true;
      try {
        const res = await fetch('/entrega-digital/api/' + this.digitalModal.id + '/enviar-email', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ email, doc_id: docId }),
        });
        const data = await res.json();
        toast(data.msg || (data.ok ? 'E-mail enviado!' : 'Erro ao enviar e-mail.'), data.ok ? 'success' : 'error');
      } catch (e) {
        toast('Erro de rede ao enviar e-mail.', 'error');
      } finally {
        this.digitalModal.enviandoEmail = false;
      }
    },
  };
}
