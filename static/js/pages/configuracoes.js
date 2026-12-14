/* static/js/pages/configuracoes.js — Lógica Alpine da tela de Configurações.
   Depende das constantes globais podeConfigurarLojas, podeConsultarParams,
   podeSistemaBackups, podeGerenciarDocPadrao e podeEditarDocPadraoLoja definidas no template. */
const _SMTP_EMAIL_RE = /^[^@\s<>"',;]+@[^@\s<>"',;]+\.[^@\s<>"',;]{2,}$/;

function _normalizarSegurancaSmtpJs(sec, porta) {
  const raw = String(sec || '').trim().toLowerCase();
  if (raw === 'starttls' || raw === 'tls') return 'STARTTLS';
  if (raw === 'ssl' || raw === 'smtps') return 'SSL';
  if (raw === 'nenhuma' || raw === 'none' || raw === 'plain' || raw === 'sem') return 'Nenhuma';
  return String(porta || '').trim() === '465' ? 'SSL' : 'STARTTLS';
}

function _parseListaEmailsJs(raw) {
  const tokens = Array.isArray(raw) ? raw : String(raw || '').split(/[;,\s]+/);
  const validos = [];
  const invalidos = [];
  const vistos = new Set();
  for (const item of tokens) {
    const tok = String(item || '').trim();
    if (!tok) continue;
    const low = tok.toLowerCase();
    if (_SMTP_EMAIL_RE.test(tok)) {
      if (!vistos.has(low)) {
        vistos.add(low);
        validos.push(tok);
      }
    } else {
      invalidos.push(tok);
    }
  }
  return { validos, invalidos };
}

function _criarEstadoLoja(nome, cfg = {}, resLoja = {}) {
  const ccInicial = Array.isArray(cfg.smtp_cc_lista) ? cfg.smtp_cc_lista : cfg.smtp_cc;
  const { validos: ccLista } = _parseListaEmailsJs(ccInicial);
  const portaStr = (cfg.smtp_port !== undefined && cfg.smtp_port !== null) ? String(cfg.smtp_port) : '';
  return {
    nome,
    aberto: false,
    veiculos: [],
    veiculosCarregados: false,
    modelos_qtd: Number(resLoja.modelos_qtd ?? cfg.modelos_qtd ?? 0),
    novoVeiculo: '',
    cnpj: cfg.cnpj || '',
    dominio: cfg.dominio || '',
    forms_url: cfg.forms_url || '',
    forms_mapping: cfg.forms_mapping || '',
    smtp_host: cfg.smtp_host || '',
    smtp_port: portaStr,
    smtp_security: _normalizarSegurancaSmtpJs(cfg.smtp_security, portaStr),
    smtp_user: cfg.smtp_user || '',
    smtp_pass: '',
    smtp_pass_definida: Boolean(cfg.smtp_pass_definida),
    smtp_from: cfg.smtp_from || '',
    smtp_nome: cfg.smtp_nome || '',
    smtp_cc: ccLista.join(', '),
    smtp_cc_lista: ccLista,
    smtp_cc_input: '',
    smtp_cc_erro: '',
    smtp_mostrar_senha: false,
    smtp_teste_dest: '',
    smtpResultado: null,
    salvandoSmtp: false,
    testandoSmtpLoja: false,
    app_name: cfg.app_name || 'App Cliente',
    tem_app: Boolean(cfg.tem_app),
    nome_exibicao_doc: cfg.nome_exibicao_doc || '',
    cidade_doc: cfg.cidade_doc || '',
    regra_revisao: cfg.regra_revisao || '',
    regras_revisao_modelos: cfg.regras_revisao_modelos || resLoja.regras_revisao_modelos || {},
    telefone_posvenda: cfg.telefone_posvenda || '',
    exibir_pesquisa_entrega: cfg.exibir_pesquisa_entrega !== false,
    vendedor_pode_agendar: Boolean(cfg.vendedor_pode_agendar ?? resLoja.vendedor_pode_agendar ?? false),
    tem_logo: Boolean(cfg.tem_logo || resLoja.tem_logo),
    tem_doc_override: Boolean(cfg.tem_doc_override || resLoja.tem_doc_override),
    logoVersao: Date.now(),
    editavel: false,
  };
}

function configPage() {
  let countdownTimer = null;

  return {
    podeConfigurarLojas,
    podeGerenciarDocPadrao,
    podeEditarDocPadraoLoja,
    aba: 'lojas',
    salvando: false,
    testandoSmtp: false,
    fazendoBackup: false,
    smtpPassDefinida: false,
    ajudaTemplatesAberto: false,
    presetsRevisao: [],
    form: {
      smtp_host: '', smtp_port: '',
      smtp_user: '', smtp_pass: '', smtp_from: '',
    },

    // Lojas
    lojas: [],
    lojasCarregadas: false,
    novaLoja: '',

    // Documento Padrão
    docPadrao: {
      escopo: 'GLOBAL',
      escopoAtual: 'GLOBAL',
      carregando: false,
      salvando: false,
      editando: false,
      usaOverride: false,
      schema: null,
      schemaOriginalJson: '',
    },

    // Sistema & Backups
    backups: [],
    quarentena: [],
    restaurandoArquivo: '',

    // Exclusão segura
    exclusaoModal: {
      aberto: false,
      loja: '',
      carregandoImpacto: false,
      impacto: null,
      confirmacaoNome: '',
      senhaAtual: '',
      ciente: false,
      countdown: 0,
      executando: false,
    },

    async init() {
      await this.carregarLojas();
    },

    formatarTamanho(bytes) {
      const n = Number(bytes || 0);
      if (n < 1024) return n + ' B';
      if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
      return (n / (1024 * 1024)).toFixed(2) + ' MB';
    },

    // ── Aba Sistema & Backups ─────────────────────────────────
    async carregarSistema() {
      if (!podeSistemaBackups) return;
      await Promise.all([
        this.carregarBackups(),
        this.carregarQuarentena(),
        this.carregarConfigSmtp(),
      ]);
    },

    async carregarConfigSmtp() {
      try {
        const res  = await fetch('/configuracoes/api/');
        if (!res.ok) return;
        const data = await res.json();
        this.smtpPassDefinida = Boolean(data.smtp_pass_definida);
        this.form = {
          smtp_host: data.smtp_host || '',
          smtp_port: data.smtp_port || '',
          smtp_user: data.smtp_user || '',
          smtp_pass: '',
          smtp_from: data.smtp_from || '',
        };
      } catch(e) {
        toast('Erro ao carregar SMTP fallback.', 'error');
      }
    },

    async salvarSmtpFallback() {
      this.salvando = true;
      try {
        const res = await fetch('/configuracoes/api/', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(this.form),
        });
        const data = await res.json();
        if (data.ok) {
          if (this.form.smtp_pass) {
            this.smtpPassDefinida = true;
            this.form.smtp_pass = '';
          }
          toast('Configurações de fallback SMTP salvas.', 'success');
        } else {
          toast(data.msg || 'Erro ao salvar.', 'error');
        }
      } finally {
        this.salvando = false;
      }
    },

    async _executarTesteSmtp(lojaNome = '', lojaObj = null, extra = {}) {
      this.testandoSmtp = true;
      if (lojaObj) {
        lojaObj.testandoSmtpLoja = true;
        lojaObj.smtpResultado = null;
      }
      try {
        if (lojaObj && lojaObj.editavel) {
          const salvo = await this.salvarLojaParams(lojaObj, { silencioso: true });
          if (!salvo) return;
        }
        const payload = { ...(lojaNome ? { loja: lojaNome } : {}), ...extra };
        const res = await fetch('/configuracoes/api/testar-smtp', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        const ok = Boolean(data.ok);
        const msg = data.msg || (ok ? 'Conexão SMTP OK!' : 'Falha no SMTP.');
        if (lojaObj) {
          lojaObj.smtpResultado = { ok, msg };
        }
        toast(msg, ok ? 'success' : 'error');
      } catch(e) {
        const msgRede = 'Erro de rede ao testar SMTP.';
        if (lojaObj) {
          lojaObj.smtpResultado = { ok: false, msg: msgRede };
        }
        toast(msgRede, 'error');
      } finally {
        this.testandoSmtp = false;
        if (lojaObj) {
          lojaObj.testandoSmtpLoja = false;
        }
      }
    },

    async testarSmtp(lojaNome = '', lojaObj = null) {
      await this._executarTesteSmtp(lojaNome, lojaObj, {});
    },

    async enviarEmailTesteLoja(loja) {
      if (!loja) return;
      const destRaw = String(loja.smtp_teste_dest || '').trim();
      if (destRaw) {
        const { validos, invalidos } = _parseListaEmailsJs(destRaw);
        if (invalidos.length || !validos.length) {
          const msg = `Destinatário(s) de teste inválido(s): ${(invalidos.length ? invalidos : [destRaw]).join(', ')}`;
          loja.smtpResultado = { ok: false, msg };
          toast(msg, 'error');
          return;
        }
      }
      await this._executarTesteSmtp(loja.nome, loja, {
        enviar_teste: true,
        destinatario: destRaw,
      });
    },

    smtpLojaCompleto(loja) {
      if (!loja) return false;
      const host = Boolean((loja.smtp_host || '').trim());
      if (!host) return false;
      const seg = _normalizarSegurancaSmtpJs(loja.smtp_security, loja.smtp_port);
      if (seg === 'Nenhuma') return true;
      const user = Boolean((loja.smtp_user || '').trim());
      const pass = Boolean((loja.smtp_pass || '').trim() || loja.smtp_pass_definida);
      return user && pass;
    },

    smtpLojaParcial(loja) {
      if (!loja || this.smtpLojaCompleto(loja)) return false;
      return Boolean(
        (loja.smtp_host || '').trim() ||
        (loja.smtp_user || '').trim() ||
        (loja.smtp_pass || '').trim() ||
        loja.smtp_pass_definida ||
        (loja.smtp_from || '').trim()
      );
    },

    aplicarPresetSmtp(loja, preset) {
      if (!loja || !podeConfigurarLojas || !loja.editavel) return;
      if (preset === 'outlook') {
        loja.smtp_host = 'smtp.office365.com';
        loja.smtp_port = '587';
        loja.smtp_security = 'STARTTLS';
      } else if (preset === 'gmail') {
        loja.smtp_host = 'smtp.gmail.com';
        loja.smtp_port = '587';
        loja.smtp_security = 'STARTTLS';
      } else if (preset === 'yahoo') {
        loja.smtp_host = 'smtp.mail.yahoo.com';
        loja.smtp_port = '587';
        loja.smtp_security = 'STARTTLS';
      } else if (preset === 'ssl465') {
        loja.smtp_port = '465';
        loja.smtp_security = 'SSL';
      }
      loja.smtpResultado = null;
      this.salvarLojaParams(loja);
    },

    adicionarCcLoja(loja, opcoes = {}) {
      if (!loja) return true;
      const raw = String(loja.smtp_cc_input || '').trim();
      if (!raw) {
        loja.smtp_cc_erro = '';
        return true;
      }
      const { validos, invalidos } = _parseListaEmailsJs(raw);
      if (!Array.isArray(loja.smtp_cc_lista)) {
        loja.smtp_cc_lista = [];
      }
      const vistos = new Set(loja.smtp_cc_lista.map(e => String(e).toLowerCase()));
      let adicionou = false;
      for (const em of validos) {
        const low = em.toLowerCase();
        if (!vistos.has(low)) {
          vistos.add(low);
          loja.smtp_cc_lista.push(em);
          adicionou = true;
        }
      }
      loja.smtp_cc = loja.smtp_cc_lista.join(', ');
      if (invalidos.length) {
        loja.smtp_cc_input = invalidos.join(', ');
        loja.smtp_cc_erro = `E-mail(s) inválido(s): ${invalidos.join(', ')}`;
        return false;
      }
      loja.smtp_cc_input = '';
      loja.smtp_cc_erro = '';
      if (adicionou && !opcoes.naoSalvar && podeConfigurarLojas && loja.editavel) {
        this.salvarLojaParams(loja);
      }
      return true;
    },

    colarCcLoja(loja, e) {
      if (!loja) return;
      const pasted = e.clipboardData ? (e.clipboardData.getData('text') || '') : '';
      if (/[;,\s]/.test(pasted)) {
        e.preventDefault();
        loja.smtp_cc_input = [String(loja.smtp_cc_input || '').trim(), pasted].filter(Boolean).join(' ');
        this.adicionarCcLoja(loja);
      }
    },

    removerCcLoja(loja, idx) {
      if (!loja || !podeConfigurarLojas || !loja.editavel) return;
      if (!Array.isArray(loja.smtp_cc_lista)) return;
      loja.smtp_cc_lista.splice(idx, 1);
      loja.smtp_cc = loja.smtp_cc_lista.join(', ');
      loja.smtp_cc_erro = '';
      this.salvarLojaParams(loja);
    },

    async limparSenhaSmtpLoja(loja) {
      if (!loja || !podeConfigurarLojas || !loja.editavel) return;
      loja.smtp_pass = '';
      await this.salvarLojaParams(loja, { limpar_smtp_pass: true });
    },

    async salvarSmtpLoja(loja) {
      if (!loja || !podeConfigurarLojas) return false;
      loja.salvandoSmtp = true;
      try {
        return await this.salvarLojaParams(loja);
      } finally {
        loja.salvandoSmtp = false;
      }
    },

    async carregarBackups() {
      try {
        const res = await fetch('/configuracoes/api/backups');
        if (res.ok) this.backups = await res.json();
      } catch(e) {
        toast('Erro ao listar backups.', 'error');
      }
    },

    async executarBackup() {
      this.fazendoBackup = true;
      try {
        const res = await fetch('/configuracoes/api/backup', {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken() },
        });
        const data = await res.json();
        toast(data.msg || (data.ok ? 'Backup concluído!' : 'Erro ao gerar backup.'), data.ok ? 'success' : 'error');
        if (data.ok) await this.carregarBackups();
      } catch(e) {
        toast('Erro de rede ao gerar backup.', 'error');
      } finally {
        this.fazendoBackup = false;
      }
    },

    async carregarQuarentena() {
      try {
        const res = await fetch('/configuracoes/lojas/api/quarentena');
        if (res.ok) this.quarentena = await res.json();
      } catch(e) {
        toast('Erro ao carregar quarentena.', 'error');
      }
    },

    async restaurarLojaQuarentena(item) {
      if (!confirm('Restaurar a loja "' + item.loja + '" da quarentena?')) return;
      this.restaurandoArquivo = item.arquivo;
      try {
        const res = await fetch('/configuracoes/lojas/api/quarentena/restaurar', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ arquivo: item.arquivo }),
        });
        const data = await res.json();
        if (data.ok) {
          toast(data.msg || 'Loja restaurada.', 'success');
          await Promise.all([this.carregarQuarentena(), this.carregarLojas()]);
        } else {
          toast(data.msg || 'Erro ao restaurar loja.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao restaurar loja.', 'error');
      } finally {
        this.restaurandoArquivo = '';
      }
    },

    // ── Lojas tab ─────────────────────────────────────────────
    async carregarLojas() {
      try {
        const reqs = [
          fetch('/configuracoes/lojas/api/'),
          fetch('/configuracoes/lojas/api/resumo'),
          fetch('/configuracoes/doc-padrao/api/presets'),
        ];
        if (podeConsultarParams) {
          reqs.push(fetch('/configuracoes/lojas/api/params'));
        }
        const [lojasRes, resumoRes, presetsRes, paramsRes] = await Promise.all(reqs);
        const nomes = await lojasRes.json();
        const resumoMap = (resumoRes && resumoRes.ok) ? await resumoRes.json() : {};
        if (presetsRes && presetsRes.ok) {
          const pd = await presetsRes.json();
          this.presetsRevisao = pd.presets || [];
        }
        const paramsMap = (podeConsultarParams && paramsRes && paramsRes.ok) ? await paramsRes.json() : {};
        this.lojas = nomes.map(nome => {
          const lojaUp = nome.toUpperCase();
          const cfg = paramsMap[lojaUp] || {};
          const resLoja = resumoMap[lojaUp] || {};
          return _criarEstadoLoja(nome, cfg, resLoja);
        });
      } catch(e) {
        toast('Erro ao carregar lojas.', 'error');
      } finally {
        this.lojasCarregadas = true;
      }
    },

    async salvarLojaParams(loja, opcoes = {}) {
      if (String(loja.smtp_cc_input || '').trim()) {
        const okCc = this.adicionarCcLoja(loja, { naoSalvar: true });
        if (!okCc) {
          toast(loja.smtp_cc_erro || 'E-mail em cópia inválido.', 'error');
          return false;
        }
      }
      const { validos: ccLista } = _parseListaEmailsJs(loja.smtp_cc_lista || []);
      try {
        const res = await fetch('/configuracoes/lojas/api/params', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            loja: loja.nome,
            cnpj: loja.cnpj,
            dominio: loja.dominio,
            forms_url: loja.forms_url,
            forms_mapping: loja.forms_mapping,
            smtp_host: loja.smtp_host,
            smtp_port: loja.smtp_port,
            smtp_security: _normalizarSegurancaSmtpJs(loja.smtp_security, loja.smtp_port),
            smtp_user: loja.smtp_user,
            smtp_pass: opcoes.limpar_smtp_pass ? '' : loja.smtp_pass,
            limpar_smtp_pass: Boolean(opcoes.limpar_smtp_pass),
            smtp_from: loja.smtp_from,
            smtp_nome: loja.smtp_nome,
            smtp_cc: ccLista.join(', '),
            smtp_cc_lista: ccLista,
            app_name: loja.app_name,
            tem_app: Boolean(loja.tem_app),
            nome_exibicao_doc: loja.nome_exibicao_doc,
            cidade_doc: loja.cidade_doc,
            regra_revisao: loja.regra_revisao,
            telefone_posvenda: loja.telefone_posvenda,
            exibir_pesquisa_entrega: Boolean(loja.exibir_pesquisa_entrega),
            vendedor_pode_agendar: Boolean(loja.vendedor_pode_agendar),
          })
        });
        const data = await res.json();
        if (data.ok) {
          if (opcoes.limpar_smtp_pass) {
            loja.smtp_pass_definida = false;
            loja.smtp_pass = '';
          } else if (loja.smtp_pass) {
            loja.smtp_pass_definida = true;
            loja.smtp_pass = '';
          } else if (typeof data.smtp_pass_definida === 'boolean') {
            loja.smtp_pass_definida = data.smtp_pass_definida;
          }
          if (data.smtp_security) loja.smtp_security = data.smtp_security;
          if (Array.isArray(data.smtp_cc_lista)) {
            loja.smtp_cc_lista = data.smtp_cc_lista;
            loja.smtp_cc = data.smtp_cc || data.smtp_cc_lista.join(', ');
          }
          if (!opcoes.silencioso) {
            toast('Parâmetros salvos para ' + loja.nome, 'success');
          }
          return true;
        }
        toast(data.msg || 'Erro ao salvar parâmetros da loja.', 'error');
        return false;
      } catch(e) {
        toast('Erro de rede ao salvar configurações.', 'error');
        return false;
      }
    },

    async uploadLogoLoja(loja, e) {
      const file = e.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('logo', file);
      try {
        const res = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/logo', {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken() },
          body: fd,
        });
        const data = await res.json();
        if (data.ok) {
          loja.tem_logo = true;
          loja.logoVersao = Date.now();
          toast(data.msg || 'Logo atualizada!', 'success');
        } else {
          toast(data.msg || 'Erro ao enviar logo.', 'error');
        }
      } catch(err) {
        toast('Erro de rede ao enviar logo.', 'error');
      } finally {
        e.target.value = '';
      }
    },

    async removerLogoLoja(loja) {
      if (!confirm('Remover a logo da loja "' + loja.nome + '"?')) return;
      try {
        const res = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/logo', {
          method: 'DELETE',
          headers: { 'X-CSRFToken': csrfToken() },
        });
        const data = await res.json();
        if (data.ok) {
          loja.tem_logo = false;
          toast(data.msg || 'Logo removida.', 'success');
        } else {
          toast(data.msg || 'Erro ao remover logo.', 'error');
        }
      } catch(err) {
        toast('Erro de rede ao remover logo.', 'error');
      }
    },

    // ── Aba Documento Padrão (Global + Loja) ──────────────────
    async abrirAbaDocPadrao(escopo = '') {
      let alvo = (escopo || '').trim();
      if (!alvo || (alvo === 'GLOBAL' && !this.podeGerenciarDocPadrao && !podeConsultarParams)) {
        if (!this.lojasCarregadas) {
          await this.carregarLojas();
        }
        alvo = (this.lojas && this.lojas.length > 0) ? this.lojas[0].nome : '';
      }
      if (!alvo) {
        toast('Nenhuma loja vinculada ao seu perfil para editar o documento.', 'error');
        return;
      }
      this.docPadrao.escopo = alvo;
      await this.carregarDocPadrao(alvo);
    },

    podeEditarEscopoAtual() {
      if (this.docPadrao.escopo === 'GLOBAL') {
        return Boolean(this.podeGerenciarDocPadrao);
      }
      return Boolean(this.podeGerenciarDocPadrao || this.podeEditarDocPadraoLoja);
    },

    podeEditarDocAtual() {
      return Boolean(this.podeEditarEscopoAtual() && this.docPadrao.editando && this.docPadrao.schema);
    },

    temAlteracoesDocPadrao() {
      return Boolean(
        this.docPadrao.schema &&
        this.docPadrao.schemaOriginalJson &&
        JSON.stringify(this.docPadrao.schema) !== this.docPadrao.schemaOriginalJson
      );
    },

    iniciarEdicaoDocPadrao() {
      if (!this.podeEditarEscopoAtual() || !this.docPadrao.schema) return;
      this.docPadrao.schemaOriginalJson = JSON.stringify(this.docPadrao.schema);
      this.docPadrao.editando = true;
      const alvo = this.docPadrao.escopo === 'GLOBAL'
        ? 'Template Padrão Geral'
        : ('modelo da loja ' + this.docPadrao.escopo);
      toast('Edição liberada para ' + alvo + '. Salve ou cancele ao concluir.', 'info');
    },

    cancelarEdicaoDocPadrao() {
      if (!this.docPadrao.editando) return;
      if (this.temAlteracoesDocPadrao() && !confirm('Descartar as alterações não salvas no Documento Padrão?')) {
        return;
      }
      if (this.docPadrao.schemaOriginalJson) {
        try {
          this.docPadrao.schema = JSON.parse(this.docPadrao.schemaOriginalJson);
        } catch (e) {}
      }
      this.docPadrao.editando = false;
      toast('Edição cancelada. Alterações não salvas foram descartadas.', 'info');
    },

    async trocarEscopoDocPadrao(novoEscopo) {
      const destino = novoEscopo || 'GLOBAL';
      if (destino === this.docPadrao.escopoAtual) return;
      if (this.docPadrao.editando && this.temAlteracoesDocPadrao()) {
        if (!confirm('Existem alterações não salvas no Documento Padrão. Descartar e trocar de escopo?')) {
          this.docPadrao.escopo = this.docPadrao.escopoAtual;
          return;
        }
      }
      await this.carregarDocPadrao(destino);
    },

    async carregarDocPadrao(escopo) {
      this.docPadrao.escopo = escopo || 'GLOBAL';
      this.docPadrao.editando = false;
      this.docPadrao.carregando = true;
      try {
        const url = this.docPadrao.escopo === 'GLOBAL'
          ? '/configuracoes/doc-padrao/api/global'
          : '/configuracoes/doc-padrao/api/loja/' + encodeURIComponent(this.docPadrao.escopo);
        const res = await fetch(url);
        const data = await res.json();
        if (!res.ok || !data.ok) {
          toast(data.msg || 'Erro ao carregar documento padrão.', 'error');
          return;
        }
        this.docPadrao.escopoAtual = this.docPadrao.escopo;
        if (this.docPadrao.escopo === 'GLOBAL') {
          this.docPadrao.usaOverride = false;
          this.docPadrao.schema = data.schema;
        } else {
          this.docPadrao.usaOverride = Boolean(data.usa_override);
          this.docPadrao.schema = data.raw_efetivo;
        }
        this.docPadrao.schemaOriginalJson = JSON.stringify(this.docPadrao.schema || null);
      } catch(e) {
        toast('Erro de rede ao carregar documento padrão.', 'error');
      } finally {
        this.docPadrao.carregando = false;
      }
    },

    personalizarLojaDoc() {
      this.iniciarEdicaoDocPadrao();
    },

    async restaurarLojaGlobal() {
      const lojaNome = this.docPadrao.escopo;
      if (!confirm('Remover personalização de "' + lojaNome + '" e voltar a herdar o Template Geral?')) return;
      this.docPadrao.salvando = true;
      try {
        const res = await fetch('/configuracoes/doc-padrao/api/loja/' + encodeURIComponent(lojaNome), {
          method: 'DELETE',
          headers: { 'X-CSRFToken': csrfToken() },
        });
        const data = await res.json();
        if (data.ok) {
          const item = this.lojas.find(l => l.nome === lojaNome);
          if (item) item.tem_doc_override = false;
          toast(data.msg || 'Loja restaurada ao padrão global.', 'success');
          await this.carregarDocPadrao(lojaNome);
        } else {
          toast(data.msg || 'Erro ao restaurar loja.', 'error');
        }
      } finally {
        this.docPadrao.salvando = false;
      }
    },

    async salvarDocPadrao() {
      if (!this.docPadrao.schema) return;
      this.docPadrao.salvando = true;
      try {
        const ehGlobal = this.docPadrao.escopo === 'GLOBAL';
        const url = ehGlobal
          ? '/configuracoes/doc-padrao/api/global'
          : '/configuracoes/doc-padrao/api/loja/' + encodeURIComponent(this.docPadrao.escopo);
        const res = await fetch(url, {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(this.docPadrao.schema),
        });
        const data = await res.json();
        if (data.ok) {
          if (ehGlobal) {
            this.docPadrao.schema = data.schema;
          } else {
            this.docPadrao.usaOverride = true;
            this.docPadrao.schema = data.config.raw_efetivo;
            const item = this.lojas.find(l => l.nome === this.docPadrao.escopo);
            if (item) item.tem_doc_override = true;
          }
          this.docPadrao.schemaOriginalJson = JSON.stringify(this.docPadrao.schema);
          this.docPadrao.editando = false;
          toast(data.msg || 'Documento padrão salvo!', 'success');
        } else {
          toast(data.msg || 'Erro ao salvar documento padrão.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao salvar documento padrão.', 'error');
      } finally {
        this.docPadrao.salvando = false;
      }
    },

    async resetarDocPadraoGlobal() {
      if (!confirm('Restaurar o Template Padrão Geral para os itens e textos originais de fábrica?')) return;
      this.docPadrao.salvando = true;
      try {
        const res = await fetch('/configuracoes/doc-padrao/api/global/reset', {
          method: 'POST',
          headers: { 'X-CSRFToken': csrfToken() },
        });
        const data = await res.json();
        if (data.ok) {
          this.docPadrao.schema = data.schema;
          this.docPadrao.schemaOriginalJson = JSON.stringify(data.schema);
          this.docPadrao.editando = false;
          toast(data.msg || 'Padrão de fábrica restaurado.', 'success');
        } else {
          toast(data.msg || 'Erro ao restaurar.', 'error');
        }
      } finally {
        this.docPadrao.salvando = false;
      }
    },

    adicionarGrupoChecklist() {
      if (!this.docPadrao.schema) return;
      const n = this.docPadrao.schema.checklist_grupos.length + 1;
      this.docPadrao.schema.checklist_grupos.push({
        id: 'grupo_' + Date.now(),
        titulo: n + '. Novo Grupo',
        itens: [{ id: 'item_' + Date.now(), label: 'Novo item de conferência', padrao_ok: true, ativo: true, requer_app: false }],
      });
    },

    removerGrupoChecklist(gi) {
      if (!this.docPadrao.schema) return;
      if (this.docPadrao.schema.checklist_grupos.length <= 1) return;
      this.docPadrao.schema.checklist_grupos.splice(gi, 1);
    },

    adicionarItemChecklist(gi) {
      const grp = this.docPadrao.schema?.checklist_grupos?.[gi];
      if (!grp) return;
      grp.itens.push({
        id: 'item_' + Date.now() + '_' + grp.itens.length,
        label: '',
        padrao_ok: true,
        ativo: true,
        requer_app: false,
      });
    },

    removerItemChecklist(gi, ii) {
      const grp = this.docPadrao.schema?.checklist_grupos?.[gi];
      if (!grp) return;
      grp.itens.splice(ii, 1);
    },

    moverItemChecklist(gi, ii, delta) {
      const itens = this.docPadrao.schema?.checklist_grupos?.[gi]?.itens;
      if (!itens) return;
      const dest = ii + delta;
      if (dest < 0 || dest >= itens.length) return;
      const [item] = itens.splice(ii, 1);
      itens.splice(dest, 0, item);
    },

    adicionarNotaPesquisa() {
      this.docPadrao.schema?.pesquisa_notas?.push({
        id: 'nota_' + Date.now(),
        label: 'Nova avaliação',
        escala_max: 10,
        ativo: true,
      });
    },

    adicionarPerguntaPesquisa() {
      this.docPadrao.schema?.pesquisa_perguntas?.push({
        id: 'perg_' + Date.now(),
        label: 'Nova pergunta SIM/NÃO?',
        ativo: true,
      });
    },

    async criarLoja() {
      const nome = this.novaLoja.trim().toUpperCase();
      if (!nome) { toast('Informe o nome da loja.', 'error'); return; }
      const res  = await fetch('/configuracoes/lojas/api/', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ nome }),
      });
      const data = await res.json();
      if (data.ok) {
        this.lojas.push(_criarEstadoLoja(data.nome));
        this.lojas.sort((a, b) => a.nome.localeCompare(b.nome));
        this.novaLoja = '';
        toast('Loja "' + data.nome + '" criada.', 'success');
      } else {
        toast(data.msg || 'Erro ao criar loja.', 'error');
      }
    },

    // ── Exclusão Segura de Loja ───────────────────────────────
    _limparCountdown() {
      if (countdownTimer) {
        clearInterval(countdownTimer);
        countdownTimer = null;
      }
    },

    fecharModalExcluirLoja() {
      if (this.exclusaoModal.executando) return;
      this._limparCountdown();
      this.exclusaoModal.aberto = false;
    },

    async abrirModalExcluirLoja(loja) {
      this._limparCountdown();
      this.exclusaoModal = {
        aberto: true,
        loja: loja.nome,
        carregandoImpacto: true,
        impacto: null,
        confirmacaoNome: '',
        senhaAtual: '',
        ciente: false,
        countdown: 5,
        executando: false,
      };
      try {
        const res = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/impacto');
        const data = await res.json();
        if (!res.ok || !data.ok) {
          toast(data.msg || 'Erro ao diagnosticar loja.', 'error');
          this.exclusaoModal.aberto = false;
          return;
        }
        this.exclusaoModal.impacto = data;
        if (!data.bloqueado) {
          countdownTimer = setInterval(() => {
            if (this.exclusaoModal.countdown > 0) {
              this.exclusaoModal.countdown -= 1;
            } else {
              this._limparCountdown();
            }
          }, 1000);
        }
      } catch(e) {
        toast('Erro de rede ao analisar impacto da loja.', 'error');
        this.exclusaoModal.aberto = false;
      } finally {
        this.exclusaoModal.carregandoImpacto = false;
      }
    },

    podeConfirmarExclusao() {
      const m = this.exclusaoModal;
      return !m.executando &&
             m.impacto &&
             !m.impacto.bloqueado &&
             m.countdown === 0 &&
             m.confirmacaoNome.trim().toUpperCase() === (m.loja || '').toUpperCase() &&
             m.senhaAtual.length > 0 &&
             m.ciente;
    },

    async confirmarExclusaoLoja() {
      if (!this.podeConfirmarExclusao()) return;
      this.exclusaoModal.executando = true;
      try {
        const res = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(this.exclusaoModal.loja), {
          method: 'DELETE',
          headers: jsonHeaders(),
          body: JSON.stringify({
            confirmacao_nome: this.exclusaoModal.confirmacaoNome.trim().toUpperCase(),
            senha_atual: this.exclusaoModal.senhaAtual,
            ciente: this.exclusaoModal.ciente,
          }),
        });
        const data = await res.json();
        if (data.ok) {
          const nomeExcluida = this.exclusaoModal.loja;
          this._limparCountdown();
          this.exclusaoModal.aberto = false;
          this.lojas = this.lojas.filter(l => l.nome !== nomeExcluida);
          toast(data.msg || 'Loja movida para a quarentena.', 'success');
        } else {
          if (data.impacto) {
            this.exclusaoModal.impacto = data.impacto;
          }
          toast(data.msg || 'Erro ao excluir loja.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao excluir loja.', 'error');
      } finally {
        this.exclusaoModal.executando = false;
      }
    },

    async toggleLoja(loja) {
      loja.aberto = !loja.aberto;
      if (loja.aberto) {
        await this.carregarVeiculos(loja);
      }
    },

    async carregarVeiculos(loja) {
      const res   = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/veiculos');
      const nomes = await res.json();
      const mapMod = loja.regras_revisao_modelos || {};
      loja.veiculos = nomes.map(nome => ({
        nome,
        aberto: false,
        templates: [],
        regraRevisaoDraft: mapMod[nome.toUpperCase()] || '',
        salvandoRevisao: false,
      }));
      loja.veiculosCarregados = true;
      loja.modelos_qtd = loja.veiculos.length;
    },

    aplicarPresetLoja(loja, presetId) {
      if (!presetId) return;
      const pr = this.presetsRevisao.find(p => p.id === presetId);
      if (!pr) return;
      loja.regra_revisao = pr.texto;
      if (this.podeConfigurarLojas && loja.editavel) {
        this.salvarLojaParams(loja);
      }
    },

    aplicarPresetModelo(veiculo, presetId) {
      if (!presetId) return;
      const pr = this.presetsRevisao.find(p => p.id === presetId);
      if (pr) veiculo.regraRevisaoDraft = pr.texto;
    },

    async salvarRevisaoModelo(loja, veiculo, limpar = false) {
      veiculo.salvandoRevisao = true;
      try {
        const regra = limpar ? '' : (veiculo.regraRevisaoDraft || '').trim();
        const res = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/revisao-modelo', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({ veiculo: veiculo.nome, regra }),
        });
        const data = await res.json();
        if (data.ok) {
          loja.regras_revisao_modelos = data.regras_revisao_modelos || {};
          veiculo.regraRevisaoDraft = loja.regras_revisao_modelos[veiculo.nome.toUpperCase()] || '';
          toast(data.msg || 'Regra do modelo atualizada.', 'success');
        } else {
          toast(data.msg || 'Erro ao salvar regra do modelo.', 'error');
        }
      } catch(e) {
        toast('Erro de rede ao salvar regra do modelo.', 'error');
      } finally {
        veiculo.salvandoRevisao = false;
      }
    },

    async criarVeiculo(loja) {
      const nome = (loja.novoVeiculo || '').trim().toUpperCase();
      if (!nome) { toast('Informe o nome do modelo.', 'error'); return; }
      const res  = await fetch('/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/veiculos', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify({ nome }),
      });
      const data = await res.json();
      if (data.ok) {
        loja.veiculos.push({ nome: data.nome, aberto: false, templates: [], regraRevisaoDraft: '', salvandoRevisao: false });
        loja.veiculos.sort((a, b) => a.nome.localeCompare(b.nome));
        loja.veiculosCarregados = true;
        loja.modelos_qtd = loja.veiculos.length;
        loja.novoVeiculo = '';
        toast('Modelo "' + data.nome + '" adicionado.', 'success');
      } else {
        toast(data.msg || 'Erro ao adicionar modelo.', 'error');
      }
    },

    async excluirVeiculo(loja, veiculo) {
      if (!confirm('Excluir modelo "' + veiculo.nome + '" e todos os seus templates?')) return;
      const res  = await fetch(
        '/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) + '/veiculos/' + encodeURIComponent(veiculo.nome),
        { method: 'DELETE', headers: { 'X-CSRFToken': csrfToken() } }
      );
      const data = await res.json();
      if (data.ok) {
        loja.veiculos = loja.veiculos.filter(v => v.nome !== veiculo.nome);
        loja.modelos_qtd = loja.veiculos.length;
        toast('Modelo excluído.', 'success');
      } else {
        toast(data.msg || 'Erro ao excluir modelo.', 'error');
      }
    },

    async toggleVeiculo(loja, veiculo) {
      veiculo.aberto = !veiculo.aberto;
      if (veiculo.aberto) {
        await this.carregarTemplates(loja, veiculo);
      }
    },

    async carregarTemplates(loja, veiculo) {
      const res = await fetch(
        '/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) +
        '/templates/' + encodeURIComponent(veiculo.nome)
      );
      veiculo.templates = await res.json();
    },

    async uploadTemplate(loja, veiculo, e) {
      const file = e.target.files[0];
      if (!file) return;
      const fd = new FormData();
      fd.append('template', file);
      const res  = await fetch(
        '/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) +
        '/templates/' + encodeURIComponent(veiculo.nome),
        { method: 'POST', headers: { 'X-CSRFToken': csrfToken() }, body: fd }
      );
      const data = await res.json();
      if (data.ok) {
        toast('Template enviado: ' + data.arquivo, 'success');
        await this.carregarTemplates(loja, veiculo);
        e.target.value = '';
      } else {
        toast(data.msg || 'Erro no upload.', 'error');
      }
    },

    async excluirTemplate(loja, veiculo, nome) {
      if (!confirm('Excluir template "' + nome + '"?')) return;
      const res  = await fetch(
        '/configuracoes/lojas/api/' + encodeURIComponent(loja.nome) +
        '/templates/' + encodeURIComponent(veiculo.nome) +
        '/' + encodeURIComponent(nome),
        { method: 'DELETE', headers: { 'X-CSRFToken': csrfToken() } }
      );
      const data = await res.json();
      if (data.ok) {
        veiculo.templates = veiculo.templates.filter(t => t !== nome);
        toast('Template excluído.', 'success');
      } else {
        toast(data.msg || 'Erro ao excluir template.', 'error');
      }
    },
  };
}
