/* static/js/pages/pendencias.js — extraído de templates/entregas/pendencias.html */
function pendenciasPainel() {
  return {
    rows: [],
    carregando: false,
    filtroLoja: '',
    modalPrint: {
      aberto: false,
      loja: '',
    },
    modalObs: {
      aberto: false,
      id: null,
      titulo: '',
      texto: '',
    },

    async carregar() {
      this.carregando = true;
      try {
        const p = new URLSearchParams();
        if (this.filtroLoja) p.set('loja', this.filtroLoja);
        const res = await fetch('/entregas/api/pendencias-entregues?' + p.toString());
        this.rows = await res.json();
      } catch(e) {
        toast('Erro ao carregar painel de pendências.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    _verificarRemocaoSeResolvido(row) {
      if (
        row &&
        row.fordpass &&
        row.revisao &&
        row.pend_financeiro &&
        row.pend_oficina &&
        !(row.pendencias_texto || '').trim()
      ) {
        this.rows = this.rows.filter(r => r.id !== row.id);
      }
    },

    async toggleCampo(row, campo) {
      const novoValor = row[campo] ? 0 : 1;
      try {
        const res = await fetch('/entregas/api/' + row.id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo, valor: novoValor })
        });
        const data = await res.json();
        if (data.ok) {
          row[campo] = novoValor;
          toast('Status atualizado!', 'success');
          this._verificarRemocaoSeResolvido(row);
        } else {
          toast(data.msg || 'Erro ao atualizar.', 'error');
        }
      } catch(e) {
        toast('Erro de comunicação.', 'error');
      }
    },

    abrirObsModal(row) {
      this.modalObs = {
        aberto: true,
        id: row.id,
        titulo: `${row.veiculo || ''} — ${row.nome || ''}`.trim(),
        texto: row.pendencias_texto || '',
      };
    },

    async salvarObsModal() {
      const id = this.modalObs.id;
      const texto = this.modalObs.texto;
      await this.salvar(id, texto);
      this.modalObs.aberto = false;
    },

    async salvar(id, texto) {
      try {
        const res = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'pendencias', valor: texto })
        });
        const data = await res.json();
        if (data.ok) {
          toast('Pendências atualizadas!', 'success');
          const row = this.rows.find(r => r.id === id);
          if (row) {
            row.pendencias_texto = texto;
            row.pendencias = texto;
            this._verificarRemocaoSeResolvido(row);
          }
        } else {
          toast(data.msg || 'Erro ao salvar.', 'error');
        }
      } catch(e) {
        toast('Erro de comunicação.', 'error');
      }
    },

    async resolver(id) {
      if (!confirm('Esta ação limpará a observação de pendência e marcará App, Revisão, Financeiro e Oficina como concluídos. Confirmar?')) return;
      try {
        const res = await fetch('/entregas/api/' + id + '/resolver', {
          method: 'POST',
          headers: jsonHeaders(),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Pendências resolvidas!', 'success');
          this.rows = this.rows.filter(r => r.id !== id);
        } else {
          toast(data.msg || 'Erro ao resolver pendências.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao resolver pendências.', 'error');
      }
    },

    exportarCSV() {
      const p = new URLSearchParams();
      if (this.filtroLoja) p.set('loja', this.filtroLoja);
      window.open('/entregas/api/pendencias-exportar?' + p.toString(), '_blank');
    },

    imprimir() {
      const p = new URLSearchParams();
      if (this.filtroLoja) p.set('loja', this.filtroLoja);
      window.open('/entregas/relatorio-impressao?' + p.toString(), '_blank');
    },

    abrirImprimir() {
      this.modalPrint = {
        aberto: true,
        loja: this.filtroLoja || '',
      };
    },

    executarImpressao() {
      this.modalPrint.aberto = false;
      const p = new URLSearchParams();
      if (this.modalPrint.loja) p.set('loja', this.modalPrint.loja);
      window.open('/entregas/relatorio-impressao?' + p.toString(), '_blank');
    }
  };
}
