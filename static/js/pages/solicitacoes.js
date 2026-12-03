/* static/js/pages/solicitacoes.js — extraído de templates/solicitacoes/lista.html */
function solicitacoes() {
  return {
    rows:         [],
    carregando:   false,
    filtroStatus: 'pendente',
    aba:          'agendamentos', // 'agendamentos' ou 'vinculos'
    horarios:     [],
    veiculos:     [],
    detalhes:     { aberto: false, row: null },
    confirmar:    { aberto: false, row: null, data: '', hora: '', veiculo: '', motivo: '', salvando: false },
    recusar:      { aberto: false, row: null, motivo: '', salvando: false },
    conf: {
      aberto: false,
      id: null,
      selecionados: [],    // [{id, nome, telefone, email}]
      busca: '',
      resultadosBusca: [],
      mensagem: '',
      historico: [],
      enviando: false,
    },

    async init() {
      this.horarios = Array.from({ length: 22 }, (_, i) => {
        const h = Math.floor(i / 2) + 8;
        const m = i % 2 === 0 ? '00' : '30';
        return `${String(h).padStart(2,'0')}:${m}`;
      });
      try {
        const res = await fetch('/entregas/api/veiculos');
        this.veiculos = await res.json();
      } catch(e) {}
      await this.carregar();
    },

    mascaraData(v) {
      v = v.replace(/\D/g, '');
      if (v.length > 2) v = v.slice(0,2) + '/' + v.slice(2);
      if (v.length > 5) v = v.slice(0,5) + '/' + v.slice(5);
      return v.slice(0, 10);
    },

    toYYYYMMDD(dateStr) {
      if (!dateStr) return '';
      const parts = dateStr.split('/');
      if (parts.length === 3) {
        return `${parts[2]}-${parts[1].padStart(2, '0')}-${parts[0].padStart(2, '0')}`;
      }
      return dateStr;
    },
    toDDMMAAAA(dateStr) {
      if (!dateStr) return '';
      const parts = dateStr.split('-');
      if (parts.length === 3) {
        return `${parts[2]}/${parts[1]}/${parts[0]}`;
      }
      return dateStr;
    },

    alterado() {
      if (!this.confirmar.row) return false;
      const data_formatada = this.toDDMMAAAA(this.confirmar.data);
      return data_formatada !== (this.confirmar.row.data_desejada || '') ||
             this.confirmar.hora !== (this.confirmar.row.hora_desejada || '');
    },

    async carregar() {
      this.carregando = true;
      try {
        const p   = new URLSearchParams();
        if (this.filtroStatus) p.set('status', this.filtroStatus);
        
        let url = '/solicitacoes/api/?' + p.toString();
        if (this.aba === 'vinculos') {
          url = '/solicitacoes/api/vinculos?' + p.toString();
        }
        
        const res = await fetch(url);
        this.rows = await res.json();
      } catch(e) {
        toast('Erro ao carregar solicitações.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    async aprovarVinculo(id) {
      if (!confirm('Aprovar o vínculo deste vendedor para a loja solicitada?')) return;
      try {
        const res = await fetch(`/solicitacoes/api/vinculos/${id}/aprovar`, {
          method: 'POST',
          headers: jsonHeaders()
        });
        const data = await res.json();
        if (data.ok) {
          toast('Vínculo aprovado com sucesso!', 'success');
          await this.carregar();
        } else {
          toast(data.msg || 'Erro ao aprovar.', 'error');
        }
      } catch (e) {
        toast('Erro de conexão.', 'error');
      }
    },

    async recusarVinculo(id) {
      if (!confirm('Recusar o vínculo deste vendedor?')) return;
      try {
        const res = await fetch(`/solicitacoes/api/vinculos/${id}/recusar`, {
          method: 'POST',
          headers: jsonHeaders()
        });
        const data = await res.json();
        if (data.ok) {
          toast('Vínculo recusado.', 'success');
          await this.carregar();
        } else {
          toast(data.msg || 'Erro ao recusar.', 'error');
        }
      } catch (e) {
        toast('Erro de conexão.', 'error');
      }
    },

    verDetalhes(row) {
      this.detalhes = { aberto: true, row };
    },

    abrirConfirmar(row) {
      this.confirmar = {
        aberto:   true,
        row,
        data:     this.toYYYYMMDD(row.data_desejada || ''),
        hora:     row.hora_desejada || '',
        veiculo:  row.veiculo       || '',
        motivo:   '',
        salvando: false,
      };
    },

    abrirRecusar(row) {
      this.recusar = { aberto: true, row, motivo: '', salvando: false };
    },

    async executarConfirmar() {
      if (!this.confirmar.data) {
        toast('Data é obrigatória.', 'error'); return;
      }
      const data_formatada = this.toDDMMAAAA(this.confirmar.data);
      if (!this.confirmar.hora) {
        toast('Hora é obrigatória.', 'error'); return;
      }
      if (!this.confirmar.veiculo) {
        toast('Selecione o veículo.', 'error'); return;
      }
      if (this.alterado() && !this.confirmar.motivo.trim()) {
        toast('Informe o motivo da alteração de data/hora.', 'error'); return;
      }
      this.confirmar.salvando = true;
      try {
        const res  = await fetch('/solicitacoes/api/' + this.confirmar.row.id + '/confirmar', {
          method:  'POST',
          headers: jsonHeaders(),
          body:    JSON.stringify({
            data_confirmada:  data_formatada,
            hora_confirmada:  this.confirmar.hora,
            veiculo:          this.confirmar.veiculo,
            motivo_alteracao: this.alterado() ? this.confirmar.motivo.trim() : '',
          }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Agendamento confirmado!', 'success');
          this.confirmar.aberto = false;
          await this.carregar();
          if (data.entrega_id) {
            await this.abrirConfirmacao(data.entrega_id);
          }
        } else {
          toast(data.msg || 'Erro ao confirmar.', 'error');
        }
      } finally {
        this.confirmar.salvando = false;
      }
    },

    async executarRecusar() {
      this.recusar.salvando = true;
      try {
        const res  = await fetch('/solicitacoes/api/' + this.recusar.row.id + '/recusar', {
          method:  'POST',
          headers: jsonHeaders(),
          body:    JSON.stringify({ motivo: this.recusar.motivo }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Solicitação recusada.', 'success');
          this.recusar.aberto = false;
          await this.carregar();
        } else {
          toast(data.msg || 'Erro ao recusar.', 'error');
        }
      } finally {
        this.recusar.salvando = false;
      }
    },

    async abrirConfirmacao(id) {
      this.conf = {
        aberto: true, id,
        selecionados: [],
        busca: '', resultadosBusca: [],
        mensagem: '', historico: [], enviando: false,
      };
      try {
        const [regRes, tmplRes, histRes] = await Promise.all([
          fetch('/entregas/api/' + id),
          fetch('/confirmacoes/api/templates?meio=WhatsApp'),
          fetch('/confirmacoes/api/' + id),
        ]);
        const reg  = await regRes.json();
        const tmpl = await tmplRes.json();
        const hist = await histRes.json();

        this.conf.selecionados = [{
          id: null,
          nome:     reg.nome     || 'Cliente',
          telefone: reg.telefone || '',
          email:    reg.email    || '',
        }];
        if (reg.vendedor) {
          this.conf.selecionados.push({
            id: null,
            nome:     reg.vendedor + ' (Vendedor)',
            telefone: reg.vendedor_telefone || '',
            email:    reg.vendedor_email    || '',
          });
        }
        this.conf.historico = hist;
        if (tmpl.length > 0) this.conf.mensagem = tmpl[0].conteudo;
      } catch(e) {
        toast('Erro ao carregar dados de confirmação.', 'error');
      }
    },

    async buscarContatosConf() {
      const q = this.conf.busca.trim();
      if (q.length < 2) { this.conf.resultadosBusca = []; return; }
      try {
        const res = await fetch('/contatos/api/buscar?q=' + encodeURIComponent(q));
        this.conf.resultadosBusca = await res.json();
      } catch(e) { this.conf.resultadosBusca = []; }
    },

    adicionarContato(c) {
      if (!this.conf.selecionados.find(s => s.id === c.id && c.id !== null)) {
        this.conf.selecionados.push({ id: c.id, nome: c.nome, telefone: c.telefone || '', email: c.email || '' });
      }
      this.conf.busca = '';
      this.conf.resultadosBusca = [];
    },

    removerContato(idx) {
      this.conf.selecionados.splice(idx, 1);
    },

    async _recarregarHistorico() {
      const res = await fetch('/confirmacoes/api/' + this.conf.id);
      this.conf.historico = await res.json();
    },

    async enviarWhatsapp() {
      this.conf.enviando = true;
      let erros = 0;
      try {
        for (const contato of this.conf.selecionados) {
          if (!contato.telefone) { erros++; continue; }
          const res  = await fetch('/confirmacoes/api/' + this.conf.id + '/whatsapp', {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({
              telefone:     contato.telefone,
              mensagem:     this.conf.mensagem,
              contato_id:   contato.id,
              contato_nome: contato.nome,
            }),
          });
          const data = await res.json();
          if (data.ok) window.open(data.url, '_blank');
          else erros++;
        }
        if (erros === 0) toast('WhatsApp(s) abertos.', 'success');
        else toast(erros + ' contato(s) sem telefone ou com erro.', 'error');
        await this._recarregarHistorico();
      } finally {
        this.conf.enviando = false;
      }
    },

    async enviarEmail() {
      this.conf.enviando = true;
      let enviados = 0, erros = 0;
      try {
        for (const contato of this.conf.selecionados) {
          if (!contato.email) continue;
          const res  = await fetch('/confirmacoes/api/' + this.conf.id + '/email', {
            method: 'POST',
            headers: jsonHeaders(),
            body: JSON.stringify({
              email:        contato.email,
              mensagem:     this.conf.mensagem,
              contato_id:   contato.id,
              contato_nome: contato.nome,
            }),
          });
          const data = await res.json();
          if (data.ok) enviados++;
          else erros++;
        }
        if (enviados > 0) toast(enviados + ' e-mail(s) enviados.', 'success');
        if (erros > 0)    toast(erros + ' e-mail(s) falharam.', 'error');
        await this._recarregarHistorico();
      } finally {
        this.conf.enviando = false;
      }
    },
  };
}
