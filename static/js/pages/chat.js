/* static/js/pages/chat.js — extraído de templates/chat/index.html */
function chat() {
  return {
    lojas: PAGE.lojasVendedor,
    tiposProposta: PAGE.tiposProposta,
    // Exibição corrente
    messages:    [],
    step:        '',
    texto:       '',
    dataValor:   '',
    carregando:  true,
    enviando:    false,
    typing:      false,
    verificando: false,
    xmlModalAberto: false,
    xmlTexto:    '',

    // Multi-sessão
    sessaoAtual:   0,
    sessaoCache:   {},    // {id: {messages, step}} — não reativo, só cache
    sessoes:       [],    // lista para a sidebar
    sidebarAberto: true,

    horarios: ['8:00','8:30','9:00','9:30','10:00','10:30','11:00','11:30',
               '12:00','13:00','13:30','14:00','14:30','15:00','15:30',
               '16:00','16:30','17:00','17:30','18:00'],

    _saveCache() {
      this.sessaoCache[this.sessaoAtual] = { messages: [...this.messages], step: this.step };
    },
    _loadCache(id, messages, step) {
      this.sessaoCache[id] = { messages: [...messages], step };
    },

    async init() {
      this.sidebarAberto = window.innerWidth > 600;
      this.carregando    = true;
      try {
        const res  = await fetch('/chat/api/iniciar', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
          body:    JSON.stringify({ sessao_id: 0 }),
        });
        const data = await res.json();
        this.messages    = data.messages || [];
        this.step        = data.step     || '';
        if (Array.isArray(data.lojas)) this.lojas = data.lojas;
        this.sessaoAtual = 0;
        this._loadCache(0, this.messages, this.step);
        await this._recarregarSessoes();
      } catch(e) {
        this.messages = [{ role: 'bot', text: '❌ Erro ao iniciar. Recarregue a página.', ts: '' }];
      } finally {
        this.carregando = false;
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      }
    },

    async _recarregarSessoes() {
      try {
        const res = await fetch('/chat/api/sessoes');
        this.sessoes = await res.json();
      } catch(e) {}
    },

    _badgeSessao(step) {
      if (step === 'aguardando')           return 'sb-pending';
      if (step === 'nova_apos_resultado')  return 'sb-done';
      return 'sb-active';
    },
    _labelSessao(step) {
      if (step === 'aguardando')           return '⏳ Pendente';
      if (step === 'nova_apos_resultado')  return '✅ Encerrado';
      if (!step || step === 'nome')        return '🆕 Novo';
      return '✏️ Em andamento';
    },

    async trocarSessao(id) {
      if (id === this.sessaoAtual || this.enviando) return;
      this._saveCache();
      if (this.sessaoCache[id]) {
        this.messages    = this.sessaoCache[id].messages;
        this.step        = this.sessaoCache[id].step;
        this.sessaoAtual = id;
      } else {
        try {
          const res  = await fetch('/chat/api/iniciar', {
            method:  'POST',
            headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
            body:    JSON.stringify({ sessao_id: id }),
          });
          const data   = await res.json();
          this.messages    = data.messages || [];
          this.step        = data.step     || '';
          if (Array.isArray(data.lojas)) this.lojas = data.lojas;
          this.sessaoAtual = id;
          this._loadCache(id, this.messages, this.step);
        } catch(e) { toast('Erro ao carregar sessão.', 'error'); return; }
      }
      this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
    },

    async novaSessao() {
      try {
        const res  = await fetch('/chat/api/nova-sessao', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken() },
        });
        const data = await res.json();
        this._saveCache();
        this.messages    = data.messages || [];
        this.step        = data.step     || 'nome';
        if (Array.isArray(data.lojas)) this.lojas = data.lojas;
        this.sessaoAtual = data.sessao_id;
        this._loadCache(data.sessao_id, this.messages, this.step);
        await this._recarregarSessoes();
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      } catch(e) { toast('Erro ao criar nova sessão.', 'error'); }
    },

    async deletarSessao(id) {
      try {
        const res  = await fetch('/chat/api/deletar-sessao', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
          body:    JSON.stringify({ sessao_id: id }),
        });
        const data = await res.json();
        delete this.sessaoCache[id];
        this.sessoes = data.sessoes || [];
        if (this.sessoes.length === 0) { await this.init(); return; }
        const ids = new Set(this.sessoes.map(s => s.id));
        if (!ids.has(this.sessaoAtual)) {
          // sessão atual foi deletada → ir para a primeira restante
          await this.trocarSessao(this.sessoes[0].id);
        } else if (id === this.sessaoAtual) {
          // sessão única foi resetada → recarregar
          const resI = await fetch('/chat/api/iniciar', {
            method:  'POST',
            headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
            body:    JSON.stringify({ sessao_id: this.sessaoAtual }),
          });
          const dataI = await resI.json();
          this.messages = dataI.messages || [];
          this.step     = dataI.step     || '';
          if (Array.isArray(dataI.lojas)) this.lojas = dataI.lojas;
          this._loadCache(this.sessaoAtual, this.messages, this.step);
          this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
        }
      } catch(e) { toast('Erro ao excluir conversa.', 'error'); }
    },

    async resetar() {
      if (this.enviando) return;
      this.enviando = true;
      try {
        const res  = await fetch('/chat/api/resetar', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
          body:    JSON.stringify({ sessao_id: this.sessaoAtual }),
        });
        const data = await res.json();
        this.messages = data.messages || [];
        this.step     = data.step     || 'nome';
        if (Array.isArray(data.lojas)) this.lojas = data.lojas;
        this._loadCache(this.sessaoAtual, this.messages, this.step);
        await this._recarregarSessoes();
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      } catch(e) { toast('Erro ao reiniciar.', 'error'); }
      finally    { this.enviando = false; }
    },

    async enviar() {
      const txt = this.texto.trim();
      if (!txt || this.enviando) return;
      if (['sair','exit','reiniciar','resetar'].includes(txt.toLowerCase())) {
        this.texto = '';
        await this.resetar();
        return;
      }
      const sid     = this.sessaoAtual;
      this.texto    = '';
      this.enviando = true;
      this.typing   = true;
      this._scrollBottom();
      try {
        const res  = await fetch('/chat/api/mensagem', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
          body:    JSON.stringify({ texto: txt, sessao_id: sid }),
        });
        const data = await res.json();
        this.messages = [...this.messages,
          { role: 'user', text: txt,                      ts: _ts() },
          { role: 'bot',  text: data.resposta || '...', ts: _ts() },
        ];
        this.step = data.step || this.step;
        this._loadCache(sid, this.messages, this.step);

        if (data.nova_sessao_id != null) {
          const novaSid = data.nova_sessao_id;
          if (data.nova_sessao) {
            this._loadCache(novaSid, data.nova_sessao.messages || [], data.nova_sessao.step || 'nome');
          }
          await this._recarregarSessoes();
          await this.trocarSessao(novaSid);
        } else {
          await this._recarregarSessoes();
        }
      } catch(e) {
        this.messages = [...this.messages, { role: 'bot', text: '❌ Erro de conexão.', ts: _ts() }];
      } finally {
        this.enviando = false;
        this.typing   = false;
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      }
    },

    enviarRapido(txt) { this.texto = txt; this.enviar(); },

    enviarData() {
      if (!this.dataValor) return;
      const [y, m, d] = this.dataValor.split('-');
      this.texto    = `${d}/${m}/${y}`;
      this.dataValor = '';
      this.enviar();
    },

    hoje() { return new Date().toISOString().slice(0, 10); },

    _focusInput() {
      this.$nextTick(() => {
        const ref = this.$refs.inputText || this.$refs.inputData;
        if (ref && !ref.disabled) ref.focus();
      });
    },

    async verificarStatus() {
      this.verificando = true;
      try {
        const res  = await fetch('/chat/api/status?sessao_id=' + this.sessaoAtual);
        const data = await res.json();
        if (data.status_agendamento && data.status_agendamento !== 'pendente') {
          const resI = await fetch('/chat/api/iniciar', {
            method:  'POST',
            headers: { 'X-CSRFToken': csrfToken(), 'Content-Type': 'application/json' },
            body:    JSON.stringify({ sessao_id: this.sessaoAtual }),
          });
          const dataI = await resI.json();
          this.messages = dataI.messages || [];
          this.step     = dataI.step     || '';
          if (Array.isArray(dataI.lojas)) this.lojas = dataI.lojas;
          this._loadCache(this.sessaoAtual, this.messages, this.step);
        } else {
          toast('Ainda aguardando resposta da entrega técnica.', 'info');
        }
      } catch(e) { toast('Erro ao verificar.', 'error'); }
      finally    { this.verificando = false; }
    },

    async _aplicarRespostaExtracao(res, labelFallback = 'Documento') {
      const data = await res.json();
      if (data.ok) {
        this.messages = [...this.messages,
          { role: 'bot', text: data.mensagem || (labelFallback + ' processado.'), ts: _ts() },
        ];
        if (data.proximo) {
          this.messages = [...this.messages, { role: 'bot', text: data.proximo, ts: _ts() }];
        }
        this.step = data.step || this.step;
        this._loadCache(this.sessaoAtual, this.messages, this.step);
        await this._recarregarSessoes();
        toast(labelFallback + ' processado com sucesso!', 'success');
        return true;
      } else {
        this.messages = [...this.messages,
          { role: 'bot', text: '❌ ' + (data.erro || 'Erro ao processar documento.'), ts: _ts() },
        ];
        return false;
      }
    },

    async uploadPdf(e) {
      if (this.step === 'escolher_loja' || this.step === 'bloqueado') {
        toast('Por favor, selecione a loja primeiro no chat antes de enviar o documento.', 'error');
        e.target.value = '';
        return;
      }
      const file = e.target.files[0];
      e.target.value = '';
      if (!file) return;
      const nomeLow = (file.name || '').toLowerCase();
      if (!nomeLow.endsWith('.pdf') && !nomeLow.endsWith('.xml')) {
        toast('Apenas arquivos PDF ou XML são aceitos.', 'error'); return;
      }
      const form = new FormData();
      form.append('file', file);
      form.append('sessao_id', this.sessaoAtual);
      this.enviando = true;
      this.typing   = true;
      this._scrollBottom();
      try {
        const res  = await fetch('/chat/api/upload', {
          method:  'POST',
          headers: { 'X-CSRFToken': csrfToken() },
          body:    form,
        });
        await this._aplicarRespostaExtracao(res, nomeLow.endsWith('.xml') ? 'XML da NF-e' : 'PDF');
      } catch(e) {
        this.messages = [...this.messages, { role: 'bot', text: '❌ Erro ao enviar arquivo.', ts: _ts() }];
      } finally {
        this.enviando = false;
        this.typing   = false;
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      }
    },

    async enviarXmlColado() {
      if (this.step === 'escolher_loja' || this.step === 'bloqueado') {
        toast('Por favor, selecione a loja primeiro no chat antes de enviar o XML.', 'error');
        return;
      }
      const xml = (this.xmlTexto || '').trim();
      if (!xml || this.enviando) return;
      this.enviando = true;
      this.typing   = true;
      this._scrollBottom();
      try {
        const res = await fetch('/chat/api/upload', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ xml_texto: xml, sessao_id: this.sessaoAtual }),
        });
        const ok = await this._aplicarRespostaExtracao(res, 'XML da NF-e');
        if (ok) {
          this.xmlTexto = '';
          this.xmlModalAberto = false;
        }
      } catch(e) {
        this.messages = [...this.messages, { role: 'bot', text: '❌ Erro ao processar XML.', ts: _ts() }];
      } finally {
        this.enviando = false;
        this.typing   = false;
        this.$nextTick(() => { this._scrollBottom(); this._focusInput(); });
      }
    },

    _scrollBottom() {
      const el = document.getElementById('chat-messages');
      if (el) el.scrollTop = el.scrollHeight;
    },
  };
}

function _ts() {
  return new Date().toLocaleTimeString('pt-BR', { hour: '2-digit', minute: '2-digit' });
}
