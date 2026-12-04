/* entregas.js — Componente Alpine.js para gestão de entregas */

const RASCUNHO_ENTREGA_KEY = 'autodocs_rascunho_nova_entrega_v1';

function entregas() {
  const ctx = window.__AUTODOCS_ENTREGAS_CTX || {};
  return {
    // ── Contexto de perfil e agendamento por vendedor ─────────────
    sessionNivel: ctx.nivel || '',
    sessionNome: String(ctx.nome || '').trim().toUpperCase(),
    vendedorPodeAgendar: Boolean(ctx.vendedorPodeAgendar),
    lojasVendedorAgendar: Array.isArray(ctx.lojasVendedorAgendar)
      ? ctx.lojasVendedorAgendar.map(l => String(l).trim().toUpperCase()).filter(Boolean)
      : [],

    // ── Estado dos filtros e tabela ──────────────────────────────
    filtros: { q: '', status: 'agendado', data: '', loja: '' },
    rows: [],
    carregando: false,

    // ── Estado do modal de entrega ───────────────────────────────
    modal: {
      aberto: false,
      modo: 'novo',        // 'novo' | 'editar'
      id: null,
      form: {},
      salvando: false,
      duplicado: false,
      idDuplicado: null,
      rascunhoRestaurado: false,
      _snapshotInicial: '',
    },

    // ── Modal de visualização rápida (somente leitura) ───────────
    detalhe: { aberto: false, dados: {} },

    // ── Veículos e vendedores (carregados ao abrir modal) ────────
    veiculos: [],
    vendedoresDisponiveis: [],
    qtdTemporarios: 0,
    migrarModal: {
      aberto: false,
      carregando: false,
      salvando: false,
      temporarios: [],
      contas: [],
      origens: [],
      destinoId: '',
    },

    // ── Busca de contato no formulário de entrega ────────────────
    contBusca: '',
    contResultados: [],

    // ── Estado do extrator de PDF/XML no modal de entrega ────────
    pdfExtraindo: false,
    pdfDrag: false,
    pdfStatus: '',
    pdfErro: false,
    xmlColarAberto: false,
    xmlTexto: '',

    // ── Estado do modal de documentos ───────────────────────────
    docs: {
      aberto: false,
      id: null,
      veiculo: '',
      loja: '',
      templates: [],
      carregando: false,
    },

    // ── Estado do modal Entrega Digital (trilha paralela) ───────
    digitalModal: {
      aberto: false,
      carregando: false,
      id: null,
      cliente: '',
      veiculo: '',
      loja: '',
      estado: null,
      configLoja: null,
      documentos: [],
      email: '',
      enviandoEmail: false,
    },

    // ── Estado do modal de confirmação (multi-contato) ───────────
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

    // ── Estado do modal de pendências ────────────────────────────
    pendenciaModal: {
      aberto: false,
      id: null,
      texto: '',
    },

    acessorioModal: {
      aberto: false,
      id: null,
      cliente: '',
      veiculo: '',
      acessorios: '',
      acessorios_ok: false,
    },

    // ── Carregar registros via API ───────────────────────────────
    async carregar() {
      this.carregando = true;
      try {
        const p = new URLSearchParams();
        if (this.filtros.q)      p.set('q',      this.filtros.q);
        if (this.filtros.status) p.set('status', this.filtros.status);
        if (this.filtros.data)   p.set('data',   this.filtros.data);
        if (this.filtros.loja)   p.set('loja',   this.filtros.loja);
        const res  = await fetch('/entregas/api/?' + p.toString());
        this.rows  = await res.json();
        this._atualizarContagemTemporarios();
      } catch(e) {
        toast('Erro ao carregar registros.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    limparFiltros() {
      this.filtros = { q: '', status: 'agendado', data: '', loja: '' };
      this.carregar();
    },

    // ── Rascunho e fechamento seguro do modal de entrega ──────────
    _temDadosPreenchidos(formObj) {
      if (!formObj || typeof formObj !== 'object') return false;
      return Object.entries(formObj).some(([k, v]) => {
        if (k === 'emplacamento' && (v === 0 || v === '0')) return false;
        if (this.sessionNivel === 'vendedor') {
          if (k === 'vendedor' && String(v || '').trim().toUpperCase() === this.sessionNome) return false;
          if (k === 'loja' && this.lojasVendedorAgendar.length === 1 && String(v || '').trim().toUpperCase() === this.lojasVendedorAgendar[0]) return false;
        }
        if (v === null || v === undefined) return false;
        return String(v).trim() !== '';
      });
    },

    avisoAgendamentoBloqueado() {
      toast('Agendamento direto por vendedores não está habilitado para sua loja. Utilize o Chat ou solicite ao Administrador Principal.', 'info', 4500);
    },

    vendedorPodeEditarLinha(r) {
      if (!r || !this.vendedorPodeAgendar) return false;
      if (String(r.status || '').trim().toLowerCase() !== 'agendado') return false;
      return this.lojasVendedorAgendar.includes(String(r.loja || '').trim().toUpperCase());
    },

    modalTemAlteracoes() {
      if (this.modal.modo === 'novo') {
        return this._temDadosPreenchidos(this.modal.form);
      }
      return JSON.stringify(this.modal.form) !== this.modal._snapshotInicial;
    },

    salvarRascunhoSeNovo() {
      if (!this.modal.aberto || this.modal.modo !== 'novo') return;
      try {
        if (this._temDadosPreenchidos(this.modal.form)) {
          sessionStorage.setItem(RASCUNHO_ENTREGA_KEY, JSON.stringify(this.modal.form));
        } else {
          sessionStorage.removeItem(RASCUNHO_ENTREGA_KEY);
        }
      } catch (e) {}
    },

    _limparRascunhoStorage() {
      try {
        sessionStorage.removeItem(RASCUNHO_ENTREGA_KEY);
      } catch (e) {}
    },

    limparRascunhoNovo() {
      this._limparRascunhoStorage();
      this.modal.form = {};
      if (this.sessionNivel === 'vendedor') {
        if (this.lojasVendedorAgendar.length) {
          this.modal.form.loja = this.lojasVendedorAgendar[0];
        }
        if (this.sessionNome) {
          this.modal.form.vendedor = this.sessionNome;
        }
      }
      this.modal.rascunhoRestaurado = false;
      this.contBusca = '';
      this.contResultados = [];
      this.pdfStatus = '';
      this.pdfErro = false;
      this.xmlColarAberto = false;
      this.xmlTexto = '';
    },

    fecharModal() {
      if (this.modal.salvando) return;
      if (this.modalTemAlteracoes()) {
        if (!confirm('Existem dados preenchidos que ainda não foram salvos. Deseja fechar e descartar?')) {
          return;
        }
      }
      if (this.modal.modo === 'novo') {
        this._limparRascunhoStorage();
      }
      this.modal.aberto = false;
      this.modal.rascunhoRestaurado = false;
      this.xmlColarAberto = false;
      this.xmlTexto = '';
    },

    async verDetalhes(id) {
      try {
        const res = await fetch('/entregas/api/' + id);
        if (!res.ok) throw new Error();
        this.detalhe.dados = await res.json();
        this.detalhe.aberto = true;
      } catch (e) {
        toast('Erro ao carregar detalhes.', 'error');
      }
    },

    // ── Abrir modal novo/editar ───────────────────────────────────
    async abrirModal(modo, id = null) {
      if (modo === 'novo' && this.sessionNivel === 'vendedor' && (!this.vendedorPodeAgendar || !this.lojasVendedorAgendar.length)) {
        this.avisoAgendamentoBloqueado();
        return;
      }
      const formInicial = {};
      if (modo === 'novo' && this.sessionNivel === 'vendedor') {
        if (this.lojasVendedorAgendar.length) formInicial.loja = this.lojasVendedorAgendar[0];
        if (this.sessionNome) formInicial.vendedor = this.sessionNome;
      }
      this.modal = {
        aberto: true,
        modo,
        id,
        form: formInicial,
        salvando: false,
        duplicado: false,
        idDuplicado: null,
        rascunhoRestaurado: false,
        _snapshotInicial: '',
      };
      this.contBusca = '';
      this.contResultados = [];
      this.pdfExtraindo = false;
      this.pdfDrag = false;
      this.pdfStatus = '';
      this.pdfErro = false;
      this.xmlColarAberto = false;
      this.xmlTexto = '';

      const promessas = [this._carregarVeiculos(formInicial.loja || this.filtros.loja || '')];
      if (this.sessionNivel !== 'vendedor') {
        promessas.push(this._carregarVendedores());
      }
      await Promise.all(promessas);
      // Aguarda Alpine renderizar as opções do x-for antes de definir o valor
      await new Promise(r => setTimeout(r, 50));
      if (modo === 'editar' && id) {
        await this._carregarForm(id);
      } else if (modo === 'novo') {
        try {
          const salvo = sessionStorage.getItem(RASCUNHO_ENTREGA_KEY);
          if (salvo) {
            const parsed = JSON.parse(salvo);
            if (this._temDadosPreenchidos(parsed)) {
              if (this.sessionNivel === 'vendedor') {
                if (!parsed.loja || !this.lojasVendedorAgendar.includes(String(parsed.loja).trim().toUpperCase())) {
                  parsed.loja = this.lojasVendedorAgendar[0] || '';
                }
                if (this.sessionNome) parsed.vendedor = this.sessionNome;
              }
              this.modal.form = parsed;
              this.modal.rascunhoRestaurado = true;
              if (this.sessionNivel === 'vendedor' && parsed.loja && parsed.loja !== formInicial.loja) {
                await this._carregarVeiculos(parsed.loja);
              }
              const veiculo = this.modal.form.veiculo;
              if (veiculo) {
                await this.$nextTick();
                this.modal.form.veiculo = '';
                await this.$nextTick();
                this.modal.form.veiculo = veiculo;
              }
            }
          }
        } catch (e) {}
      }
    },

    async onLojaModalChange() {
      this.modal.form.veiculo = '';
      await this._carregarVeiculos(this.modal.form.loja || '');
      this.salvarRascunhoSeNovo();
    },

    async _carregarVeiculos(loja = '') {
      try {
        const alvo = loja || (this.modal && this.modal.form && this.modal.form.loja) || this.filtros.loja || '';
        const q = alvo ? '?loja=' + encodeURIComponent(alvo) : '';
        const res = await fetch('/entregas/api/veiculos' + q);
        const data = await res.json();
        this.veiculos = Array.isArray(data) ? data.map(v => v.toUpperCase()) : [];
      } catch(e) { this.veiculos = []; }
    },

    async _carregarVendedores() {
      try {
        const q = this.filtros.loja ? '?loja=' + encodeURIComponent(this.filtros.loja) : '';
        const res = await fetch('/entregas/api/vendedores-disponiveis' + q);
        const data = await res.json();
        this.vendedoresDisponiveis = data.map(v => v.toUpperCase());
      } catch(e) { this.vendedoresDisponiveis = []; }
    },

    async _carregarForm(id) {
      try {
        const res  = await fetch('/entregas/api/' + id);
        const data = await res.json();
        if (this.sessionNivel === 'vendedor' && data.loja) {
          await this._carregarVeiculos(data.loja);
        }
        this.modal.form = { ...data };
        if (this.sessionNivel === 'vendedor' && this.sessionNome) {
          this.modal.form.vendedor = this.sessionNome;
        }
        if (data.data_entrega) {
          this.modal.form.data_entrega_iso = brParaISO(data.data_entrega);
        }
        // Bump veiculo para forçar o select a reavaliar após x-for renderizar
        await this.$nextTick();
        const veiculo = this.modal.form.veiculo;
        this.modal.form.veiculo = '';
        await this.$nextTick();
        this.modal.form.veiculo = veiculo;
        this.modal._snapshotInicial = JSON.stringify(this.modal.form);
      } catch(e) {
        toast('Erro ao carregar dados.', 'error');
      }
    },

    // ── Duplicar entrega (copia tudo exceto chassi e proposta) ──────
    async duplicar(id) {
      try {
        const [res] = await Promise.all([
          fetch('/entregas/api/' + id),
          this._carregarVeiculos(),
          this._carregarVendedores(),
        ]);
        // Aguarda Alpine renderizar as opções do x-for antes de definir o valor
        await new Promise(r => setTimeout(r, 50));
        const data = await res.json();
        const form = { ...data };
        delete form.id;
        form.chassi   = '';
        form.proposta = '';
        if (data.data_entrega) form.data_entrega_iso = brParaISO(data.data_entrega);
        this.contBusca = '';
        this.contResultados = [];
        this.modal = {
          aberto: true, modo: 'novo', id: null,
          form, salvando: false, duplicado: false, idDuplicado: null,
          rascunhoRestaurado: false, _snapshotInicial: '',
        };
        await this.$nextTick();
        const veiculo = this.modal.form.veiculo;
        this.modal.form.veiculo = '';
        await this.$nextTick();
        this.modal.form.veiculo = veiculo;
        this.salvarRascunhoSeNovo();
        toast('Dados copiados — preencha o chassi e a proposta.', 'info');
      } catch(e) {
        toast('Erro ao duplicar.', 'error');
      }
    },

    // ── Busca de contato no formulário de entrega ─────────────────
    async buscarContatoForm() {
      const q = this.contBusca.trim();
      if (q.length < 2) { this.contResultados = []; return; }
      try {
        const res = await fetch('/contatos/api/buscar?q=' + encodeURIComponent(q));
        this.contResultados = await res.json();
      } catch(e) { this.contResultados = []; }
    },

    limparCliente() {
      ['nome','cpfcnpj','telefone','email','endereco','cep','cidade','estado'].forEach(c => {
        this.modal.form[c] = '';
      });
      this.contBusca = '';
      this.contResultados = [];
      this.salvarRascunhoSeNovo();
    },

    selecionarContatoForm(c) {
      this.modal.form.nome     = c.nome;
      this.modal.form.cpfcnpj  = c.cpfcnpj  || '';
      this.modal.form.telefone = c.telefone || '';
      this.modal.form.email    = c.email    || '';
      this.modal.form.endereco = c.endereco || '';
      this.modal.form.cep      = c.cep      || '';
      this.modal.form.cidade   = c.cidade   || '';
      this.modal.form.estado   = c.estado   || '';
      this.contBusca      = '';
      this.contResultados = [];
      this.salvarRascunhoSeNovo();
    },

    // ── Extração de PDF / XML (Nota Fiscal / Proposta) ────────────
    async extrairPdf(e) {
      const file = e.target.files?.[0];
      e.target.value = '';
      if (file) await this._processarPdf(file);
    },

    async extrairPdfDrop(e) {
      this.pdfDrag = false;
      const file = e.dataTransfer?.files?.[0];
      if (file) await this._processarPdf(file);
    },

    _matchOpcaoLista(valor, lista) {
      if (!valor || !Array.isArray(lista) || !lista.length) return '';
      const vUp = String(valor).trim().toUpperCase();
      const exata = lista.find(op => op.toUpperCase() === vUp);
      if (exata) return exata;
      const tokens = vUp.split(/[^A-Z0-9]+/).filter(t => t.length >= 2);
      const porTokens = lista
        .slice()
        .sort((a, b) => b.length - a.length)
        .find(op => {
          const opTokens = op.toUpperCase().split(/[^A-Z0-9]+/).filter(t => t.length >= 2);
          return opTokens.length > 0 && opTokens.every(t => tokens.includes(t));
        });
      if (porTokens) return porTokens;
      return lista.find(op => vUp.includes(op.toUpperCase()) || op.toUpperCase().includes(vUp)) || '';
    },

    _aplicarCamposExtraidos(c, origem = 'pdf') {
      let preenchidos = 0;
      const setTxt = (campo, val, upper = true) => {
        if (val !== undefined && val !== null && String(val).trim() !== '') {
          this.modal.form[campo] = upper ? String(val).trim().toUpperCase() : String(val).trim();
          preenchidos++;
        }
      };

      setTxt('nome', c.nome);
      setTxt('chassi', c.chassi);
      setTxt('cor', c.cor);
      setTxt('proposta', c.proposta, false);
      setTxt('endereco', c.endereco);
      setTxt('cidade', c.cidade);
      setTxt('estado', c.estado);
      setTxt('acessorios', c.acessorios);
      setTxt('email', c.email, false);

      if (c.cpfcnpj) {
        this.modal.form.cpfcnpj = mascaraCpfCnpj(String(c.cpfcnpj));
        preenchidos++;
      }
      if (c.telefone) {
        this.modal.form.telefone = mascaraTelefone(String(c.telefone));
        preenchidos++;
      }
      if (c.cep) {
        this.modal.form.cep = mascaraCep(String(c.cep));
        preenchidos++;
      }
      if (c.emplacamento !== undefined && c.emplacamento !== null) {
        this.modal.form.emplacamento = String(c.emplacamento);
        preenchidos++;
      }

      const veiculoMatch = this._matchOpcaoLista(c.veiculo || c.veiculo_bruto, this.veiculos);
      if (veiculoMatch) {
        this.modal.form.veiculo = veiculoMatch;
        preenchidos++;
      }
      if (this.sessionNivel === 'vendedor') {
        if (this.sessionNome) this.modal.form.vendedor = this.sessionNome;
      } else if (c.vendedor) {
        const vendedorMatch = this._matchOpcaoLista(c.vendedor, this.vendedoresDisponiveis);
        this.modal.form.vendedor = vendedorMatch || String(c.vendedor).trim().toUpperCase();
        preenchidos++;
      }

      const labelDoc = origem === 'xml' ? 'XML da NF-e' : 'PDF';
      let avisoVeic = '';
      if (!veiculoMatch && c.veiculo_bruto) {
        avisoVeic = ` (Veículo na nota: ${c.veiculo_bruto} — selecione o modelo manualmente)`;
      }
      this.pdfErro = false;
      this.pdfStatus = `✔ ${preenchidos} campo(s) preenchido(s) a partir do ${labelDoc}. Revise e informe data/hora.${avisoVeic}`;
      this.salvarRascunhoSeNovo();
      toast(`Dados extraídos do ${labelDoc} com sucesso!`, 'success');
    },

    async _processarPdf(file) {
      const nomeLow = (file.name || '').toLowerCase();
      if (!nomeLow.endsWith('.pdf') && !nomeLow.endsWith('.xml')) {
        toast('Apenas arquivos PDF ou XML são aceitos.', 'error');
        return;
      }
      if (file.size > 15 * 1024 * 1024) {
        toast('Arquivo muito grande (máx. 15 MB).', 'error');
        return;
      }
      this.pdfExtraindo = true;
      this.pdfStatus = '';
      this.pdfErro = false;
      try {
        const fd = new FormData();
        fd.append('file', file);
        const lojaExtracao = (this.modal && this.modal.form && this.modal.form.loja) || this.filtros.loja || '';
        if (lojaExtracao) fd.append('loja', lojaExtracao);
        const res = await fetch('/entregas/api/extrair-pdf', {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken() },
          body: fd,
        });
        const data = await res.json();
        if (!data.ok || !data.campos) {
          this.pdfErro = true;
          this.pdfStatus = data.erro || 'Não foi possível extrair os dados do arquivo.';
          toast(this.pdfStatus, 'error');
          return;
        }
        this._aplicarCamposExtraidos(data.campos, data.origem || (nomeLow.endsWith('.xml') ? 'xml' : 'pdf'));
      } catch (err) {
        this.pdfErro = true;
        this.pdfStatus = 'Erro de rede ao processar o arquivo.';
        toast(this.pdfStatus, 'error');
      } finally {
        this.pdfExtraindo = false;
      }
    },

    async extrairXmlColado() {
      const xml = (this.xmlTexto || '').trim();
      if (!xml) {
        toast('Cole o conteúdo do XML antes de extrair.', 'error');
        return;
      }
      this.pdfExtraindo = true;
      this.pdfStatus = '';
      this.pdfErro = false;
      try {
        const res = await fetch('/entregas/api/extrair-pdf', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            xml_texto: xml,
            loja: (this.modal && this.modal.form && this.modal.form.loja) || this.filtros.loja || '',
          }),
        });
        const data = await res.json();
        if (!data.ok || !data.campos) {
          this.pdfErro = true;
          this.pdfStatus = data.erro || 'Não foi possível extrair os dados do XML.';
          toast(this.pdfStatus, 'error');
          return;
        }
        this._aplicarCamposExtraidos(data.campos, 'xml');
        this.xmlTexto = '';
        this.xmlColarAberto = false;
      } catch (err) {
        this.pdfErro = true;
        this.pdfStatus = 'Erro de rede ao processar o XML.';
        toast(this.pdfStatus, 'error');
      } finally {
        this.pdfExtraindo = false;
      }
    },

    // ── Salvar entrega (novo ou editar) ───────────────────────────
    async salvar() {
      this.modal.salvando  = true;
      this.modal.duplicado = false;
      try {
        const form = { ...this.modal.form };
        if (form.data_entrega_iso) {
          form.data_entrega = isoParaBR(form.data_entrega_iso);
        }
        delete form.data_entrega_iso;
        form.emplacamento = Number(form.emplacamento || 0);

        const url    = this.modal.modo === 'editar'
          ? '/entregas/api/' + this.modal.id
          : '/entregas/api/';
        const method = this.modal.modo === 'editar' ? 'PUT' : 'POST';

        const res  = await fetch(url, {
          method,
          headers: jsonHeaders(),
          body: JSON.stringify(form),
        });
        const data = await res.json();

        if (res.status === 409 && data.msg === 'DUPLICADO') {
          this.modal.duplicado   = true;
          this.modal.idDuplicado = data.id_existente;
          return;
        }
        if (data.ok) {
          this._limparRascunhoStorage();
          this.modal.rascunhoRestaurado = false;
          this.modal.aberto = false;
          toast('Entrega salva com sucesso.', 'success');
          this.carregar();
        } else {
          toast(data.msg || 'Erro ao salvar.', 'error');
        }
      } catch(e) {
        toast('Erro de comunicação.', 'error');
      } finally {
        this.modal.salvando = false;
      }
    },

    // ── Sobrescrever registro duplicado ───────────────────────────
    async sobrescrever() {
      const form = { ...this.modal.form };
      if (form.data_entrega_iso) form.data_entrega = isoParaBR(form.data_entrega_iso);
      delete form.data_entrega_iso;
      form.emplacamento = Number(form.emplacamento || 0);

      const res  = await fetch('/entregas/api/' + this.modal.idDuplicado + '/sobrescrever', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(form),
      });
      const data = await res.json();
      if (data.ok) {
        this._limparRascunhoStorage();
        this.modal.rascunhoRestaurado = false;
        this.modal.aberto = false;
        toast('Registro sobrescrito.', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao sobrescrever.', 'error');
      }
    },

    // ── Ações de status ───────────────────────────────────────────
    async entregar(id) {
      if (!confirm('Confirmar entrega deste veículo?')) return;
      const res  = await fetch('/entregas/api/' + id + '/entregar', {
        method: 'POST', headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) { toast('Marcado como entregue.', 'success'); this.carregar(); }
      else toast('Erro ao marcar entrega.', 'error');
    },

    async retornar(id) {
      if (!confirm('Retornar para status Agendado?')) return;
      const res  = await fetch('/entregas/api/' + id + '/retornar', {
        method: 'POST', headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) { toast('Retornado para agendado.', 'success'); this.carregar(); }
      else toast('Erro.', 'error');
    },

    async excluir(id) {
      if (!confirm('Excluir este registro? Esta ação não pode ser desfeita.')) return;
      const res  = await fetch('/entregas/api/' + id, {
        method: 'DELETE', headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) { toast('Registro excluído.', 'success'); this.carregar(); }
      else toast('Erro ao excluir.', 'error');
    },

    // ── Modal Documentos ──────────────────────────────────────────
    async abrirDocs(id, veiculo, loja) {
      this.docs = { aberto: true, id, veiculo, loja: loja || '', templates: [], carregando: true };
      try {
        const res = await fetch('/docs/templates/' + encodeURIComponent(veiculo) + '?loja=' + encodeURIComponent(loja || ''));
        this.docs.templates = await res.json();
      } finally {
        this.docs.carregando = false;
      }
    },

    async _recarregarTemplates() {
      const res = await fetch('/docs/templates/' + encodeURIComponent(this.docs.veiculo) + '?loja=' + encodeURIComponent(this.docs.loja || ''));
      this.docs.templates = await res.json();
    },

    async uploadTemplate(e) {
      const file = e.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('template', file);
      fd.append('loja', this.docs.loja || '');
      const res  = await fetch('/docs/upload-template/' + encodeURIComponent(this.docs.veiculo), {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken() },
        body: fd,
      });
      const data = await res.json();
      if (data.ok) {
        toast('Template enviado: ' + data.arquivo, 'success');
        await this._recarregarTemplates();
        e.target.value = '';
      } else {
        toast(data.msg || 'Erro no upload.', 'error');
      }
    },

    async excluirTemplate(nome) {
      if (!confirm('Excluir template "' + nome + '"? Esta ação não pode ser desfeita.')) return;
      const params = new URLSearchParams({ loja: this.docs.loja || '' });
      const res  = await fetch('/docs/template/' + encodeURIComponent(this.docs.veiculo) + '/' + encodeURIComponent(nome) + '?' + params, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json();
      if (data.ok) {
        toast('Template excluído.', 'success');
        await this._recarregarTemplates();
      } else {
        toast(data.msg || 'Erro ao excluir.', 'error');
      }
    },

    // ── Relatório ─────────────────────────────────────────────────
    gerarRelatorio() {
      // filtros.data está em YYYY-MM-DD; o backend aceita ambos os formatos
      const data = this.filtros.data || new Date().toISOString().slice(0, 10);
      const p = new URLSearchParams({ data });
      if (this.filtros.loja) p.set('loja', this.filtros.loja);
      window.open('/docs/relatorio?' + p.toString(), '_blank');
    },

    // ── Modal Confirmação (multi-contato) ─────────────────────────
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

        // Pré-seleciona o cliente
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

    // Busca contatos adicionais para a confirmação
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

    async toggleCampo(id, campo, valor) {
      const numericVal = valor ? 1 : 0;
      try {
        const res = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo, valor: numericVal }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Campo atualizado.', 'success');
          const row = this.rows.find(r => r.id === id);
          if (row) row[campo] = numericVal;
        } else {
          toast(data.msg || 'Erro ao atualizar campo.', 'error');
          this.carregar(); // Recarrega estado anterior
        }
      } catch(e) {
        toast('Erro ao atualizar campo.', 'error');
        this.carregar();
      }
    },

    async salvarPendencia(id, texto) {
      try {
        const res = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'pendencias', valor: texto }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Pendência atualizada.', 'success');
          const row = this.rows.find(r => r.id === id);
          if (row) row.pendencias = texto;
        } else {
          toast(data.msg || 'Erro ao salvar pendência.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao salvar pendência.', 'error');
      }
    },

    abrirAcessorioModal(row) {
      this.acessorioModal = {
        aberto: true,
        id: row.id,
        cliente: row.cliente || '',
        veiculo: row.veiculo || '',
        acessorios: row.acessorios || '',
        acessorios_ok: row.acessorios_ok == 1,
      };
    },

    async salvarAcessorios() {
      const id = this.acessorioModal.id;
      const texto = (this.acessorioModal.acessorios || '').trim().toUpperCase();
      const okVal = this.acessorioModal.acessorios_ok ? 1 : 0;
      try {
        const res1 = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'acessorios', valor: texto }),
        });
        const d1 = await res1.json();
        const res2 = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'acessorios_ok', valor: okVal }),
        });
        const d2 = await res2.json();
        if (d1.ok && d2.ok) {
          toast('Acessórios atualizados.', 'success');
          const row = this.rows.find(r => r.id === id);
          if (row) {
            row.acessorios = texto;
            row.acessorios_ok = okVal;
          }
          this.acessorioModal.aberto = false;
        } else {
          toast((d1.msg || d2.msg || 'Erro ao salvar acessórios.'), 'error');
        }
      } catch (e) {
        toast('Erro de rede ao salvar acessórios.', 'error');
      }
    },

    abrirPendenciaModal(row) {
      this.pendenciaModal = {
        aberto: true,
        id: row.id,
        texto: row.pendencias || '',
      };
    },

    async salvarPendenciaModal() {
      const id = this.pendenciaModal.id;
      const texto = this.pendenciaModal.texto;
      try {
        const res = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'pendencias', valor: texto }),
        });
        const data = await res.json();
        if (data.ok) {
          toast('Pendência atualizada.', 'success');
          const row = this.rows.find(r => r.id === id);
          if (row) row.pendencias = texto;
          this.pendenciaModal.aberto = false;
        } else {
          toast(data.msg || 'Erro ao salvar pendência.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao salvar pendência.', 'error');
      }
    },

    async limparPendenciasModal() {
      if (!confirm('Deseja realmente limpar e remover todas as pendências deste veículo?')) return;
      this.pendenciaModal.texto = '';
      await this.salvarPendenciaModal();
    },

    // ── Migração de Vendedores Temporários ───────────────────────
    async _atualizarContagemTemporarios() {
      try {
        const q = this.filtros.loja ? '?loja=' + encodeURIComponent(this.filtros.loja) : '';
        const res = await fetch('/entregas/api/vendedores-temporarios' + q);
        if (!res.ok) return;
        const data = await res.json();
        this.qtdTemporarios = (data.temporarios || []).length;
      } catch (e) {}
    },

    async abrirModalMigrarVendedor() {
      this.migrarModal = {
        aberto: true,
        carregando: true,
        salvando: false,
        temporarios: [],
        contas: [],
        origens: [],
        destinoId: '',
      };
      try {
        const q = this.filtros.loja ? '?loja=' + encodeURIComponent(this.filtros.loja) : '';
        const res = await fetch('/entregas/api/vendedores-temporarios' + q);
        const data = await res.json();
        this.migrarModal.temporarios = data.temporarios || [];
        this.migrarModal.contas = data.contas || [];
        this.qtdTemporarios = this.migrarModal.temporarios.length;
      } catch (e) {
        toast('Erro ao carregar vendedores temporários.', 'error');
      } finally {
        this.migrarModal.carregando = false;
      }
    },

    async executarMigracaoVendedor() {
      if (this.migrarModal.origens.length === 0) {
        toast('Selecione ao menos um vendedor temporário.', 'error');
        return;
      }
      if (!this.migrarModal.destinoId) {
        toast('Selecione a conta de destino.', 'error');
        return;
      }
      this.migrarModal.salvando = true;
      try {
        const res = await fetch('/entregas/api/vendedores-temporarios/migrar', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            origens: this.migrarModal.origens,
            destino_usuario_id: Number(this.migrarModal.destinoId),
            loja: this.filtros.loja || '',
          }),
        });
        const data = await res.json();
        if (data.ok) {
          toast(`${data.atualizados} entrega(s) migrada(s) para ${data.destino}.`, 'success');
          this.migrarModal.aberto = false;
          await Promise.all([this.carregar(), this._carregarVendedores()]);
        } else {
          toast(data.msg || 'Erro ao migrar entregas.', 'error');
        }
      } catch (e) {
        toast('Erro de rede ao migrar entregas.', 'error');
      } finally {
        this.migrarModal.salvando = false;
      }
    },

    // ── Entrega Digital (Trilha Paralela) ────────────────────────
    async abrirEntregaDigital(r) {
      this.digitalModal = {
        aberto: true,
        carregando: true,
        id: r.id,
        cliente: r.cliente || r.nome || '',
        veiculo: r.veiculo || '',
        loja: r.loja || '',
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

    // ── Helpers de máscara (Alpine @input) ───────────────────────
    onCpfCnpj(e)  { this.modal.form.cpfcnpj  = mascaraCpfCnpj(e.target.value);  e.target.value = this.modal.form.cpfcnpj; },
    onTelefone(e) { this.modal.form.telefone  = mascaraTelefone(e.target.value); e.target.value = this.modal.form.telefone; },
    onCep(e)      { this.modal.form.cep       = mascaraCep(e.target.value);      e.target.value = this.modal.form.cep; },
  };
}
