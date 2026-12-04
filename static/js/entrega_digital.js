/* entrega_digital.js — Controlador 100% local (sem dependências externas) para Tablet e Complemento */

(function () {
  'use strict';

  const root = document.getElementById('ed-app');
  if (!root) return;

  const ENTREGA_ID = Number(root.dataset.entregaId);
  const MODO_INICIAL = root.dataset.modo || 'tablet';
  const CSRF_TOKEN = document.querySelector('meta[name="csrf-token"]')?.content || '';

  const state = {
    dados: null,
    config: null,
    estadoDb: null,
    documentos: [],
    templatesExtras: [],
    temAssinaturaSalva: false,
    podeEntregar: false,
    etapa: 1, // 1=Checklist, 2=Pesquisa, 3=Assinatura, 4=Concluído
    modoPosterior: false, // true se já há termo assinado e entrou via ?modo=checklist|pesquisa
    pularChecklist: false,
    pularPesquisa: false,
    kmEntrega: '0',
    emplacamentoOpcao: 'conta_propria',
    appStatus: 'ativado',
    rodasTipo: '',
    autorizaImagem: true,
    ressalvas: '',
    regraRevisaoTexto: '',
    checklist: {},
    pesquisa: { notas: {}, perguntas: {}, comentario: '' },
    templatesSelecionados: [],
    aceiteCliente: false,
    usarAssinaturaSalva: true,
    salvarAssinaturaEntregador: false,
    previewPaginas: [],
    carregandoPreview: false,
    resultadoFinal: null,
    dirty: false,
  };

  function headersJson() {
    return { 'Content-Type': 'application/json', 'X-CSRFToken': CSRF_TOKEN };
  }

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  let toastTimer = null;
  function notify(msg, tipo) {
    const el = document.getElementById('ed-toast');
    if (!el) return;
    el.textContent = msg;
    el.className = 'ed-alert-live ' + (
      tipo === 'error' ? 'ed-banner-warn' : (tipo === 'success' ? 'ed-banner-ok' : 'ed-banner-info')
    );
    el.classList.remove('ed-hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('ed-hidden'), 4200);
  }

  // ── Pad de Assinatura HiDPI (PointerEvents) ───────────────────────────────
  function criarPad(canvasEl, hintEl, wrapEl, onChange) {
    if (!canvasEl) return null;
    const ctx = canvasEl.getContext('2d');
    let desenhando = false;
    let temTraco = false;
    let lastPt = null;

    function configurarDimensoes(preservar = false) {
      let snapshot = null;
      if (preservar && temTraco && canvasEl.width > 0 && canvasEl.height > 0) {
        snapshot = canvasEl.toDataURL('image/png');
      }
      const dpr = Math.max(1, window.devicePixelRatio || 1);
      const rect = canvasEl.getBoundingClientRect();
      const w = Math.max(300, Math.round(rect.width));
      const h = Math.max(160, Math.round(rect.height));
      canvasEl.width = w * dpr;
      canvasEl.height = h * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      ctx.lineWidth = 2.6;
      ctx.strokeStyle = '#0f172a';
      if (snapshot) {
        const img = new Image();
        img.onload = () => ctx.drawImage(img, 0, 0, w, h);
        img.src = snapshot;
      }
    }

    function ponto(ev) {
      const rect = canvasEl.getBoundingClientRect();
      return { x: ev.clientX - rect.left, y: ev.clientY - rect.top };
    }

    canvasEl.addEventListener('pointerdown', (ev) => {
      ev.preventDefault();
      canvasEl.setPointerCapture(ev.pointerId);
      desenhando = true;
      lastPt = ponto(ev);
      ctx.beginPath();
      ctx.arc(lastPt.x, lastPt.y, 1.2, 0, Math.PI * 2);
      ctx.fillStyle = '#0f172a';
      ctx.fill();
      if (!temTraco) {
        temTraco = true;
        if (hintEl) hintEl.classList.add('ed-hidden');
        if (wrapEl) wrapEl.classList.add('signed');
        if (onChange) onChange(true);
      }
    });

    canvasEl.addEventListener('pointermove', (ev) => {
      if (!desenhando) return;
      ev.preventDefault();
      const pt = ponto(ev);
      ctx.beginPath();
      ctx.moveTo(lastPt.x, lastPt.y);
      ctx.lineTo(pt.x, pt.y);
      ctx.stroke();
      lastPt = pt;
    });

    function parar(ev) {
      if (!desenhando) return;
      desenhando = false;
      try { canvasEl.releasePointerCapture(ev.pointerId); } catch (_) {}
    }

    canvasEl.addEventListener('pointerup', parar);
    canvasEl.addEventListener('pointercancel', parar);

    configurarDimensoes(false);
    window.addEventListener('resize', () => configurarDimensoes(true));

    return {
      hasStroke: () => temTraco,
      clear() {
        const rect = canvasEl.getBoundingClientRect();
        ctx.clearRect(0, 0, rect.width || canvasEl.width, rect.height || canvasEl.height);
        temTraco = false;
        if (hintEl) hintEl.classList.remove('ed-hidden');
        if (wrapEl) wrapEl.classList.remove('signed');
        if (onChange) onChange(false);
      },
      toDataURL() {
        return temTraco ? canvasEl.toDataURL('image/png') : '';
      },
      loadFromDataURL(url) {
        if (!url) return;
        const rect = canvasEl.getBoundingClientRect();
        const img = new Image();
        img.onload = () => {
          ctx.clearRect(0, 0, rect.width, rect.height);
          ctx.drawImage(img, 0, 0, rect.width, rect.height);
          temTraco = true;
          if (hintEl) hintEl.classList.add('ed-hidden');
          if (wrapEl) wrapEl.classList.add('signed');
          if (onChange) onChange(true);
        };
        img.src = url;
      },
      resize: () => configurarDimensoes(true),
    };
  }

  let padCliente = null;
  let padEntregador = null;
  let padFullscreen = null;

  // ── Carregamento Inicial ──────────────────────────────────────────────────
  async function carregar() {
    try {
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}`);
      const data = await res.json();
      if (!res.ok || !data.ok) {
        document.getElementById('ed-loading').innerHTML =
          `<div class="ed-banner ed-banner-warn">${escapeHtml(data.msg || 'Erro ao carregar entrega.')}</div>`;
        return;
      }
      state.dados = data.entrega;
      state.config = data.config_loja;
      state.estadoDb = data.estado;
      state.documentos = data.documentos || [];
      state.templatesExtras = data.templates_extras || [];
      state.temAssinaturaSalva = Boolean(data.tem_assinatura_salva);
      state.podeEntregar = Boolean(data.pode_entregar);
      state.usarAssinaturaSalva = state.temAssinaturaSalva;

      const est = data.estado || {};
      state.kmEntrega = est.km_entrega || '0';
      state.emplacamentoOpcao = est.emplacamento_opcao || (state.dados.emplacamento ? 'emplacado' : 'conta_propria');
      state.appStatus = est.app_status || (state.config.tem_app_efetivo ? (state.dados.fordpass ? 'ativado' : 'dispensado') : '');
      state.rodasTipo = est.rodas_tipo || '';
      state.autorizaImagem = (data.estado && est.autoriza_imagem !== undefined && est.autoriza_imagem !== null)
        ? Boolean(est.autoriza_imagem)
        : true;
      state.ressalvas = est.ressalvas || '';
      state.regraRevisaoTexto = est.regra_revisao_texto || state.config.regra_revisao_efetiva || '';
      state.checklist = Object.assign({}, est.checklist || {});
      state.pesquisa = {
        notas: Object.assign({}, (est.pesquisa && est.pesquisa.notas) || {}),
        perguntas: Object.assign({}, (est.pesquisa && est.pesquisa.perguntas) || {}),
        comentario: (est.pesquisa && est.pesquisa.comentario) || '',
      };

      const temTermoAssinado = state.documentos.some(d => d.tipo === 'termo_assinado');
      state.modoPosterior = temTermoAssinado && (MODO_INICIAL === 'checklist' || MODO_INICIAL === 'pesquisa');

      if (MODO_INICIAL === 'pesquisa' && state.config.exibir_pesquisa_entrega) {
        state.etapa = 2;
      } else {
        state.etapa = 1;
      }

      renderTopbar();
      renderSummary();
      renderChecklist();
      renderPesquisa();
      renderAssinaturaStep();
      mostrarEtapa(state.etapa);

      document.getElementById('ed-loading').classList.add('ed-hidden');
      document.getElementById('ed-workspace').classList.remove('ed-hidden');
    } catch (err) {
      document.getElementById('ed-loading').innerHTML =
        '<div class="ed-banner ed-banner-warn">Erro de comunicação com o servidor local.</div>';
    }
  }

  function renderTopbar() {
    const logoEl = document.getElementById('ed-logo-img');
    if (state.config.logo_url) {
      logoEl.src = state.config.logo_url;
      logoEl.alt = 'Logo ' + state.config.nome_exibicao_doc;
      logoEl.classList.remove('ed-hidden');
    } else {
      logoEl.classList.add('ed-hidden');
    }
    document.getElementById('ed-store-name').textContent = state.config.nome_exibicao_doc || state.dados.loja || 'AutoDocs';
    document.getElementById('ed-store-sub').textContent = state.modoPosterior
      ? 'Preenchimento Posterior (Checklist / Pesquisa)'
      : 'Entrega Digital Presencial (Tablet)';

    const bannerPost = document.getElementById('ed-posterior-banner');
    if (state.modoPosterior) {
      bannerPost.classList.remove('ed-hidden');
      document.getElementById('ed-stepper').classList.add('ed-hidden');
    } else {
      bannerPost.classList.add('ed-hidden');
      document.getElementById('ed-stepper').classList.remove('ed-hidden');
    }
  }

  function renderSummary() {
    const d = state.dados;
    document.getElementById('ed-sum-cliente').textContent = d.nome || '—';
    document.getElementById('ed-sum-cpf').textContent = d.cpfcnpj || '—';
    document.getElementById('ed-sum-veiculo').textContent = `${d.veiculo || '—'} ${d.cor ? '• ' + d.cor : ''}`;
    document.getElementById('ed-sum-chassi').textContent = d.chassi || '—';
    document.getElementById('ed-sum-placa').textContent = d.vu || 'Sem placa';
    document.getElementById('ed-sum-vendedor').textContent = d.vendedor || '—';
  }

  // ── Etapa 1: Checklist ────────────────────────────────────────────────────
  function renderChecklist() {
    document.getElementById('ed-km-input').value = state.kmEntrega;
    document.getElementById('ed-rodas-select').value = state.rodasTipo;
    document.getElementById('ed-ressalvas-input').value = state.ressalvas;
    document.getElementById('ed-revisao-input').value = state.regraRevisaoTexto || '';

    const origEl = document.getElementById('ed-revisao-origem');
    const origMap = { modelo: 'Regra do modelo', loja: 'Regra da loja', global: 'Padrão global' };
    origEl.textContent = origMap[state.config.regra_revisao_origem] || '';

    const presetSel = document.getElementById('ed-revisao-preset');
    const presets = state.config.presets_revisao || [];
    presetSel.innerHTML = '<option value="">Trocar por outro plano (opcional)...</option>' +
      presets.map(p => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.label)}</option>`).join('');

    // Opções de Emplacamento
    const empWrap = document.getElementById('ed-empl-opcoes');
    const empClaus = (state.config.clausulas && state.config.clausulas.emplacamento_opcoes) || {};
    const empItens = [
      { id: 'emplacado', titulo: 'Veículo sai devidamente emplacado', desc: empClaus.emplacado || '' },
      { id: 'conta_propria', titulo: 'Cliente emplacará por conta própria', desc: empClaus.conta_propria || '' },
      { id: 'voltara', titulo: 'Cliente voltará para emplacar', desc: empClaus.voltara || '' },
    ];
    empWrap.innerHTML = empItens.map(op => `
      <label class="ed-radio-card ${state.emplacamentoOpcao === op.id ? 'selected' : ''}">
        <input type="radio" name="ed_empl" value="${op.id}" ${state.emplacamentoOpcao === op.id ? 'checked' : ''}>
        <div>
          <div style="font-weight:700; font-size:0.9rem;">${escapeHtml(op.titulo)}</div>
          <div style="font-size:0.8rem; color:var(--ed-muted); margin-top:2px;">${escapeHtml(op.desc)}</div>
        </div>
      </label>
    `).join('');
    empWrap.querySelectorAll('input[name="ed_empl"]').forEach(r => {
      r.addEventListener('change', () => {
        state.emplacamentoOpcao = r.value;
        state.dirty = true;
        renderChecklist();
      });
    });

    // Aplicativo Conectado (condicional à loja)
    const appCard = document.getElementById('ed-app-card');
    if (state.config.tem_app_efetivo) {
      appCard.classList.remove('ed-hidden');
      document.getElementById('ed-app-title').textContent = `📱 Aplicativo Conectado (${state.config.app_name})`;
      const appWrap = document.getElementById('ed-app-opcoes');
      const opsApp = [
        { id: 'ativado', txt: `Aceitou e ativou o ${state.config.app_name}` },
        { id: 'dispensado', txt: `Dispensou ativação do ${state.config.app_name}` },
        { id: 'nao_aplica', txt: 'Não se aplica a esta versão / veículo' },
      ];
      appWrap.innerHTML = opsApp.map(o => `
        <label class="ed-radio-card ${state.appStatus === o.id ? 'selected' : ''}">
          <input type="radio" name="ed_app" value="${o.id}" ${state.appStatus === o.id ? 'checked' : ''}>
          <span>${escapeHtml(o.txt)}</span>
        </label>
      `).join('');
      appWrap.querySelectorAll('input[name="ed_app"]').forEach(r => {
        r.addEventListener('change', () => {
          state.appStatus = r.value;
          state.dirty = true;
          renderChecklist();
        });
      });
    } else {
      appCard.classList.add('ed-hidden');
    }

    // Grupos do Checklist
    const gruposWrap = document.getElementById('ed-checklist-grupos');
    gruposWrap.innerHTML = (state.config.checklist_grupos || []).map(grp => `
      <div class="ed-grupo-box">
        <div class="ed-grupo-hdr">${escapeHtml(grp.titulo)}</div>
        ${(grp.itens || []).map(it => {
          const val = state.checklist[it.id] || '';
          return `
            <div class="ed-chk-row" data-item-id="${escapeHtml(it.id)}">
              <div class="ed-chk-label">${escapeHtml(it.label)}</div>
              <div class="ed-tri-btns" role="group" aria-label="${escapeHtml(it.label)}">
                <button type="button" class="ed-pill ${val === 'SIM' ? 'is-sim' : ''}" data-val="SIM">SIM</button>
                <button type="button" class="ed-pill ${val === 'NAO' ? 'is-nao' : ''}" data-val="NAO">NÃO</button>
                <button type="button" class="ed-pill ${val === 'NA' ? 'is-na' : ''}" data-val="NA">N/A</button>
              </div>
            </div>
          `;
        }).join('')}
      </div>
    `).join('');

    gruposWrap.querySelectorAll('.ed-pill').forEach(btn => {
      btn.addEventListener('click', () => {
        const row = btn.closest('.ed-chk-row');
        const id = row.dataset.itemId;
        const val = btn.dataset.val;
        state.checklist[id] = val;
        state.pularChecklist = false;
        state.dirty = true;
        row.querySelectorAll('.ed-pill').forEach(b => {
          b.classList.remove('is-sim', 'is-nao', 'is-na');
        });
        btn.classList.add(val === 'SIM' ? 'is-sim' : (val === 'NAO' ? 'is-nao' : 'is-na'));
      });
    });

    // Templates extras opcionais (só no modo tablet)
    const extrasBox = document.getElementById('ed-extras-box');
    const extrasList = document.getElementById('ed-extras-list');
    if (!state.modoPosterior && state.templatesExtras.length > 0) {
      extrasBox.classList.remove('ed-hidden');
      extrasList.innerHTML = state.templatesExtras.map(t => {
        const checked = state.templatesSelecionados.includes(t) ? 'checked' : '';
        return `
          <label class="ed-radio-card" style="padding:8px 12px;">
            <input type="checkbox" class="ed-extra-chk" value="${escapeHtml(t)}" ${checked}>
            <span style="font-family:monospace; font-size:0.84rem;">${escapeHtml(t)}</span>
          </label>
        `;
      }).join('');
      extrasList.querySelectorAll('.ed-extra-chk').forEach(chk => {
        chk.addEventListener('change', () => {
          state.templatesSelecionados = Array.from(extrasList.querySelectorAll('.ed-extra-chk:checked')).map(c => c.value);
        });
      });
    } else {
      extrasBox.classList.add('ed-hidden');
    }

    // Botões específicos para modo posterior vs tablet
    document.getElementById('btn-pular-checklist').classList.toggle('ed-hidden', state.modoPosterior);
    document.getElementById('btn-chk-gerar-sem-assinatura').classList.toggle('ed-hidden', state.modoPosterior);
    document.getElementById('btn-chk-avancar').classList.toggle('ed-hidden', state.modoPosterior);
    document.getElementById('btn-chk-salvar-posterior').classList.toggle('ed-hidden', !state.modoPosterior);
  }

  // ── Etapa 2: Pesquisa ─────────────────────────────────────────────────────
  function renderPesquisa() {
    const exibe = Boolean(state.config.exibir_pesquisa_entrega);
    const step2Btn = document.getElementById('step-btn-2');
    if (step2Btn) step2Btn.classList.toggle('ed-hidden', !exibe);

    const notasWrap = document.getElementById('ed-pesquisa-notas');
    notasWrap.innerHTML = (state.config.pesquisa_notas || []).map(n => {
      const max = Number(n.escala_max || 10);
      const cur = Number(state.pesquisa.notas[n.id] || 0);
      let nums = '';
      for (let i = 1; i <= max; i++) {
        nums += `<button type="button" class="ed-nota-btn ${cur === i ? 'selected' : ''}" data-nid="${escapeHtml(n.id)}" data-val="${i}">${i}</button>`;
      }
      return `
        <div class="ed-field" style="margin-bottom:14px;">
          <label>${escapeHtml(n.label)} (1 a ${max})</label>
          <div class="ed-notas-row">${nums}</div>
        </div>
      `;
    }).join('');

    notasWrap.querySelectorAll('.ed-nota-btn').forEach(b => {
      b.addEventListener('click', () => {
        const nid = b.dataset.nid;
        const val = Number(b.dataset.val);
        state.pesquisa.notas[nid] = val;
        state.pularPesquisa = false;
        state.dirty = true;
        renderPesquisa();
      });
    });

    const pergsWrap = document.getElementById('ed-pesquisa-perguntas');
    pergsWrap.innerHTML = (state.config.pesquisa_perguntas || []).map(p => {
      const val = state.pesquisa.perguntas[p.id] || '';
      return `
        <div class="ed-chk-row" data-pid="${escapeHtml(p.id)}">
          <div class="ed-chk-label">${escapeHtml(p.label)}</div>
          <div class="ed-tri-btns">
            <button type="button" class="ed-pill ${val === 'SIM' ? 'is-sim' : ''}" data-val="SIM">SIM</button>
            <button type="button" class="ed-pill ${val === 'NAO' ? 'is-nao' : ''}" data-val="NAO">NÃO</button>
          </div>
        </div>
      `;
    }).join('');

    pergsWrap.querySelectorAll('.ed-pill').forEach(b => {
      b.addEventListener('click', () => {
        const pid = b.closest('.ed-chk-row').dataset.pid;
        state.pesquisa.perguntas[pid] = b.dataset.val;
        state.pularPesquisa = false;
        state.dirty = true;
        renderPesquisa();
      });
    });

    document.getElementById('ed-pesquisa-comentario').value = state.pesquisa.comentario || '';
    document.getElementById('ed-autoriza-imagem-2').checked = state.autorizaImagem;
    const txtImg = (state.config.clausulas && state.config.clausulas.texto_uso_imagem) || '';
    document.getElementById('ed-txt-uso-imagem-2').textContent = txtImg;
    document.getElementById('ed-txt-uso-imagem-3').textContent = txtImg;

    document.getElementById('btn-pular-pesquisa').classList.toggle('ed-hidden', state.modoPosterior);
    document.getElementById('btn-pesq-avancar').classList.toggle('ed-hidden', state.modoPosterior);
    document.getElementById('btn-pesq-salvar-posterior').classList.toggle('ed-hidden', !state.modoPosterior);
  }

  // ── Etapa 3: Conferência e Assinatura ─────────────────────────────────────
  function renderAssinaturaStep() {
    document.getElementById('ed-autoriza-imagem-3').checked = state.autorizaImagem;
    document.getElementById('ed-uso-img-step3-box').classList.toggle('ed-hidden', Boolean(state.config.exibir_pesquisa_entrega));

    const optSalvaBox = document.getElementById('ed-opcoes-ass-salva');
    if (state.temAssinaturaSalva) {
      optSalvaBox.classList.remove('ed-hidden');
    } else {
      optSalvaBox.classList.add('ed-hidden');
      state.usarAssinaturaSalva = false;
    }
    document.getElementById('ed-usar-ass-salva').checked = state.usarAssinaturaSalva;
    document.getElementById('ed-pad-ent-container').classList.toggle('ed-hidden', state.usarAssinaturaSalva);
    document.getElementById('ed-salvar-ass-perfil').checked = state.salvarAssinaturaEntregador;

    const respTitulo = document.getElementById('ed-resp-titulo');
    const respLabel = document.getElementById('ed-resp-label');
    const respHint = document.getElementById('ed-hint-entregador');
    if (state.podeEntregar) {
      if (respTitulo) respTitulo.textContent = '🧑‍🔧 Responsável pela Entrega (Opcional)';
      if (respLabel) respLabel.textContent = 'Assinatura do entregador:';
      if (respHint) respHint.textContent = 'Assinatura do entregador (opcional)';
    } else {
      if (respTitulo) respTitulo.textContent = '🧑‍💼 Assinatura do Vendedor / Responsável (Opcional)';
      if (respLabel) respLabel.textContent = 'Assinatura do vendedor/responsável:';
      if (respHint) respHint.textContent = 'Assinatura do vendedor (opcional)';
    }

    atualizarBotaoFinalizar();
  }

  function atualizarBotaoFinalizar() {
    const btn = document.getElementById('btn-finalizar-assinatura');
    if (!btn) return;
    const temCli = padCliente && padCliente.hasStroke();
    const ok = Boolean(state.aceiteCliente && temCli);
    btn.disabled = !ok;
  }

  function montarPayload() {
    return {
      km_entrega: document.getElementById('ed-km-input').value.trim() || '0',
      emplacamento_opcao: state.emplacamentoOpcao,
      app_status: state.appStatus,
      rodas_tipo: document.getElementById('ed-rodas-select').value,
      autoriza_imagem: state.autorizaImagem,
      ressalvas: document.getElementById('ed-ressalvas-input').value.trim(),
      regra_revisao_texto: document.getElementById('ed-revisao-input').value.trim(),
      pular_checklist: state.pularChecklist,
      checklist: state.pularChecklist ? {} : state.checklist,
      pular_pesquisa: state.pularPesquisa,
      pesquisa: state.pularPesquisa ? {} : {
        notas: state.pesquisa.notas,
        perguntas: state.pesquisa.perguntas,
        comentario: document.getElementById('ed-pesquisa-comentario').value.trim(),
      },
      templates_extras: state.templatesSelecionados,
      aceite_cliente: state.aceiteCliente,
      assinatura_cliente: padCliente ? padCliente.toDataURL() : '',
      usar_assinatura_salva: state.usarAssinaturaSalva,
      assinatura_entregador: (!state.usarAssinaturaSalva && padEntregador) ? padEntregador.toDataURL() : '',
      salvar_assinatura_entregador: state.salvarAssinaturaEntregador,
    };
  }

  async function atualizarPreview() {
    const box = document.getElementById('ed-preview-container');
    box.innerHTML = '<div style="padding:24px; text-align:center; color:var(--ed-muted);">Gerando pré-visualização do documento...</div>';
    state.carregandoPreview = true;
    try {
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/preview`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify(montarPayload()),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        box.innerHTML = `<div class="ed-banner ed-banner-warn">${escapeHtml(data.msg || 'Não foi possível gerar o preview.')}</div>`;
        return;
      }
      state.previewPaginas = data.paginas || [];
      if (state.previewPaginas.length === 0) {
        box.innerHTML = '<div style="padding:16px; color:var(--ed-muted);">Nenhuma página gerada.</div>';
        return;
      }
      box.innerHTML = state.previewPaginas.map((src, i) => `
        <div>
          <div style="font-size:0.75rem; color:var(--ed-muted); margin-bottom:4px;">Página ${i + 1} de ${state.previewPaginas.length}</div>
          <img src="${src}" alt="Página ${i + 1} do Termo" class="ed-preview-img">
        </div>
      `).join('');
    } catch (e) {
      box.innerHTML = '<div class="ed-banner ed-banner-warn">Erro ao gerar pré-visualização.</div>';
    } finally {
      state.carregandoPreview = false;
    }
  }

  function mostrarEtapa(num) {
    state.etapa = num;
    for (let i = 1; i <= 4; i++) {
      const sec = document.getElementById(`ed-step-${i}`);
      if (sec) sec.classList.toggle('ed-hidden', i !== num);
      const btn = document.getElementById(`step-btn-${i}`);
      if (btn) {
        btn.classList.toggle('active', i === num);
      }
    }
    if (num === 3) {
      if (!padCliente) {
        padCliente = criarPad(
          document.getElementById('ed-canvas-cliente'),
          document.getElementById('ed-hint-cliente'),
          document.getElementById('ed-wrap-cliente'),
          atualizarBotaoFinalizar
        );
      } else {
        padCliente.resize();
      }
      if (!padEntregador) {
        padEntregador = criarPad(
          document.getElementById('ed-canvas-entregador'),
          document.getElementById('ed-hint-entregador'),
          document.getElementById('ed-wrap-entregador'),
          null
        );
      } else {
        padEntregador.resize();
      }
      atualizarPreview();
    }
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  async function salvarRascunho() {
    try {
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/rascunho`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify(montarPayload()),
      });
      const data = await res.json();
      if (data.ok) {
        state.dirty = false;
        notify('Rascunho salvo com sucesso.', 'success');
      } else {
        notify(data.msg || 'Erro ao salvar rascunho.', 'error');
      }
    } catch (_) {
      notify('Erro de rede ao salvar rascunho.', 'error');
    }
  }

  async function finalizarAssinatura() {
    if (!state.aceiteCliente) {
      notify('Confirme o aceite do cliente antes de finalizar.', 'error');
      return;
    }
    if (!padCliente || !padCliente.hasStroke()) {
      notify('A assinatura do cliente é obrigatória.', 'error');
      return;
    }
    const btn = document.getElementById('btn-finalizar-assinatura');
    btn.disabled = true;
    btn.textContent = '⏳ Gerando PDF e registrando SHA-256...';
    try {
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/finalizar`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify(montarPayload()),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        notify(data.msg || 'Erro ao finalizar documento.', 'error');
        btn.disabled = false;
        btn.textContent = '✅ Finalizar e Salvar Documento Assinado';
        return;
      }
      state.dirty = false;
      state.resultadoFinal = data;
      renderConclusao(data, 'assinado');
      mostrarEtapa(4);
      notify('Documento assinado e salvo permanentemente!', 'success');
    } catch (_) {
      notify('Erro de rede ao finalizar documento.', 'error');
      btn.disabled = false;
      btn.textContent = '✅ Finalizar e Salvar Documento Assinado';
    }
  }

  async function gerarSemAssinatura(origem) {
    const btnId = origem === 'etapa3' ? 'btn-sig-gerar-sem-assinatura' : 'btn-chk-gerar-sem-assinatura';
    const btn = document.getElementById(btnId);
    const txtOriginal = btn ? btn.textContent : '';
    if (btn) {
      btn.disabled = true;
      btn.textContent = '⏳ Gerando PDF sem assinatura...';
    }
    try {
      const payload = montarPayload();
      payload.origem = origem;
      payload.assinatura_cliente = '';
      payload.aceite_cliente = false;
      if (origem === 'etapa1') {
        payload.pular_checklist = false;
        payload.usar_assinatura_salva = false;
        payload.assinatura_entregador = '';
        payload.salvar_assinatura_entregador = false;
      }

      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/gerar-sem-assinatura`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        notify(data.msg || 'Erro ao gerar documento sem assinatura.', 'error');
        return;
      }
      state.dirty = false;
      state.resultadoFinal = data;
      renderConclusao(data, 'sem_assinatura');
      mostrarEtapa(4);
      notify('Checklist PDF gerado e salvo sem assinatura do cliente!', 'success');
    } catch (_) {
      notify('Erro de rede ao gerar documento sem assinatura.', 'error');
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = txtOriginal;
      }
    }
  }

  async function salvarComplementoPosterior(tipo) {
    const payload = {
      usar_assinatura_salva: true,
    };
    if (tipo === 'checklist') {
      if (Object.keys(state.checklist).length === 0) {
        notify('Marque ao menos um item do checklist antes de salvar.', 'error');
        return;
      }
      payload.km_entrega = document.getElementById('ed-km-input').value.trim() || '0';
      payload.rodas_tipo = document.getElementById('ed-rodas-select').value;
      payload.ressalvas = document.getElementById('ed-ressalvas-input').value.trim();
      payload.checklist = state.checklist;
    } else {
      const coment = document.getElementById('ed-pesquisa-comentario').value.trim();
      if (
        Object.keys(state.pesquisa.notas).length === 0 &&
        Object.keys(state.pesquisa.perguntas).length === 0 &&
        !coment
      ) {
        notify('Responda ao menos uma pergunta ou nota da pesquisa.', 'error');
        return;
      }
      payload.pesquisa = {
        notas: state.pesquisa.notas,
        perguntas: state.pesquisa.perguntas,
        comentario: coment,
      };
    }

    try {
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/complemento`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        notify(data.msg || 'Erro ao salvar complemento posterior.', 'error');
        return;
      }
      state.dirty = false;
      state.resultadoFinal = data;
      renderConclusao(data, 'complemento');
      mostrarEtapa(4);
      notify('Complemento salvo e Dossiê atualizado!', 'success');
    } catch (_) {
      notify('Erro de rede ao salvar complemento.', 'error');
    }
  }

  function renderConclusao(data, modoConclusao) {
    const modo = typeof modoConclusao === 'string'
      ? modoConclusao
      : (modoConclusao ? 'complemento' : 'assinado');

    const protoEl = document.getElementById('ed-done-protocolo');
    const shaEl = document.getElementById('ed-done-sha');
    const dlLink = document.getElementById('ed-done-download');
    const viewLink = document.getElementById('ed-done-view');
    const emailInput = document.getElementById('ed-done-email');
    const entregarBtn = document.getElementById('btn-done-entregar');
    const coletarAssBtn = document.getElementById('btn-done-coletar-assinatura');
    const avisoSemAss = document.getElementById('ed-done-aviso-sem-assinatura');
    const pendBox = document.getElementById('ed-done-pendencias');

    if (modo === 'complemento') {
      document.getElementById('ed-done-titulo').textContent = '✅ Complemento Posterior Salvo e Dossiê Gerado!';
      protoEl.textContent = data.dossie_protocolo || data.complemento_protocolo || '—';
      shaEl.textContent = 'Termo original do cliente mantido intacto + Complemento anexado';
      const urlDl = data.dossie_download_url || data.complemento_download_url || '#';
      dlLink.href = urlDl;
      viewLink.href = urlDl + (urlDl.includes('?') ? '&' : '?') + 'inline=1';
    } else if (modo === 'sem_assinatura') {
      document.getElementById('ed-done-titulo').textContent = '📄 Checklist PDF Gerado (Sem Assinatura do Cliente)';
      protoEl.textContent = `${data.protocolo} (v${data.versao})`;
      shaEl.textContent = data.sha256 || '—';
      dlLink.href = data.download_url || '#';
      viewLink.href = data.view_url || '#';
    } else {
      document.getElementById('ed-done-titulo').textContent = '✅ Entrega Digital Assinada e Salva!';
      protoEl.textContent = `${data.protocolo} (v${data.versao})`;
      shaEl.textContent = data.sha256 || '—';
      dlLink.href = data.download_url || '#';
      viewLink.href = data.view_url || '#';
    }

    if (avisoSemAss) avisoSemAss.classList.toggle('ed-hidden', modo !== 'sem_assinatura');
    if (coletarAssBtn) coletarAssBtn.classList.toggle('ed-hidden', modo !== 'sem_assinatura');

    emailInput.value = state.dados.email || '';
    entregarBtn.classList.toggle('ed-hidden', !(state.podeEntregar && state.dados.status === 'agendado'));
    const avisoVend = document.getElementById('ed-done-aviso-vendedor');
    if (avisoVend) {
      avisoVend.classList.toggle('ed-hidden', Boolean(state.podeEntregar));
    }

    if (modo === 'sem_assinatura') {
      pendBox.innerHTML = '';
      return;
    }

    const est = data.estado || {};
    const btnsPend = [];
    if (est.checklist_status === 'pulado' || est.checklist_status === 'pendente') {
      btnsPend.push('<button type="button" id="btn-preencher-chk-pos" class="ed-btn ed-btn-warn ed-btn-sm">📋 Preencher Checklist Depois</button>');
    }
    if (state.config.exibir_pesquisa_entrega && (est.pesquisa_status === 'pulada' || est.pesquisa_status === 'pendente')) {
      btnsPend.push('<button type="button" id="btn-preencher-pesq-pos" class="ed-btn ed-btn-warn ed-btn-sm">⭐ Preencher Pesquisa Depois</button>');
    }
    pendBox.innerHTML = btnsPend.join(' ');
    const bChk = document.getElementById('btn-preencher-chk-pos');
    if (bChk) bChk.addEventListener('click', () => { state.modoPosterior = true; renderTopbar(); renderChecklist(); mostrarEtapa(1); });
    const bPesq = document.getElementById('btn-preencher-pesq-pos');
    if (bPesq) bPesq.addEventListener('click', () => { state.modoPosterior = true; renderTopbar(); renderPesquisa(); mostrarEtapa(2); });
  }

  // ── Bindings de Eventos Estáticos ─────────────────────────────────────────
  document.getElementById('btn-voltar-painel').addEventListener('click', () => {
    if (state.dirty && !confirm('Existem alterações não salvas. Deseja realmente sair?')) return;
    window.location.href = '/entregas/';
  });

  document.getElementById('step-btn-1').addEventListener('click', () => mostrarEtapa(1));
  document.getElementById('step-btn-2').addEventListener('click', () => mostrarEtapa(2));
  document.getElementById('step-btn-3').addEventListener('click', () => mostrarEtapa(3));

  document.getElementById('btn-marcar-padrao-ok').addEventListener('click', () => {
    (state.config.checklist_grupos || []).forEach(grp => {
      (grp.itens || []).forEach(it => {
        if (it.padrao_ok && !state.checklist[it.id]) {
          state.checklist[it.id] = 'SIM';
        }
      });
    });
    state.pularChecklist = false;
    state.dirty = true;
    renderChecklist();
    notify('Itens padrão marcados como SIM.', 'info');
  });

  document.getElementById('btn-chk-rascunho').addEventListener('click', salvarRascunho);

  document.getElementById('ed-revisao-preset').addEventListener('change', (e) => {
    const pid = e.target.value;
    if (!pid) return;
    const pr = (state.config?.presets_revisao || []).find(p => p.id === pid);
    if (pr) {
      state.regraRevisaoTexto = pr.texto;
      document.getElementById('ed-revisao-input').value = pr.texto;
      state.dirty = true;
    }
    e.target.value = '';
  });

  document.getElementById('ed-revisao-input').addEventListener('input', (e) => {
    state.regraRevisaoTexto = e.target.value;
    state.dirty = true;
  });

  document.getElementById('btn-pular-checklist').addEventListener('click', () => {
    state.pularChecklist = true;
    state.dirty = true;
    mostrarEtapa(state.config.exibir_pesquisa_entrega ? 2 : 3);
  });

  document.getElementById('btn-chk-avancar').addEventListener('click', () => {
    state.pularChecklist = false;
    mostrarEtapa(state.config.exibir_pesquisa_entrega ? 2 : 3);
  });

  document.getElementById('btn-chk-gerar-sem-assinatura').addEventListener('click', () => gerarSemAssinatura('etapa1'));

  document.getElementById('btn-chk-salvar-posterior').addEventListener('click', () => salvarComplementoPosterior('checklist'));

  document.getElementById('btn-pesq-voltar').addEventListener('click', () => mostrarEtapa(1));
  document.getElementById('btn-pular-pesquisa').addEventListener('click', () => {
    state.pularPesquisa = true;
    state.dirty = true;
    mostrarEtapa(3);
  });
  document.getElementById('btn-pesq-avancar').addEventListener('click', () => {
    state.pularPesquisa = false;
    mostrarEtapa(3);
  });
  document.getElementById('btn-pesq-salvar-posterior').addEventListener('click', () => salvarComplementoPosterior('pesquisa'));

  document.getElementById('ed-autoriza-imagem-2').addEventListener('change', (e) => {
    state.autorizaImagem = e.target.checked;
    document.getElementById('ed-autoriza-imagem-3').checked = e.target.checked;
  });
  document.getElementById('ed-autoriza-imagem-3').addEventListener('change', (e) => {
    state.autorizaImagem = e.target.checked;
    document.getElementById('ed-autoriza-imagem-2').checked = e.target.checked;
  });

  document.getElementById('btn-atualizar-preview').addEventListener('click', atualizarPreview);
  document.getElementById('btn-limpar-cliente').addEventListener('click', () => padCliente && padCliente.clear());
  document.getElementById('btn-limpar-entregador').addEventListener('click', () => padEntregador && padEntregador.clear());

  document.getElementById('ed-aceite-cliente').addEventListener('change', (e) => {
    state.aceiteCliente = e.target.checked;
    atualizarBotaoFinalizar();
  });

  document.getElementById('ed-usar-ass-salva').addEventListener('change', (e) => {
    state.usarAssinaturaSalva = e.target.checked;
    document.getElementById('ed-pad-ent-container').classList.toggle('ed-hidden', state.usarAssinaturaSalva);
    if (!state.usarAssinaturaSalva && padEntregador) {
      setTimeout(() => padEntregador.resize(), 30);
    }
  });

  document.getElementById('ed-salvar-ass-perfil').addEventListener('change', (e) => {
    state.salvarAssinaturaEntregador = e.target.checked;
  });

  document.getElementById('btn-sig-voltar').addEventListener('click', () => {
    mostrarEtapa(state.config.exibir_pesquisa_entrega ? 2 : 1);
  });

  document.getElementById('btn-sig-gerar-sem-assinatura').addEventListener('click', () => gerarSemAssinatura('etapa3'));

  document.getElementById('btn-finalizar-assinatura').addEventListener('click', finalizarAssinatura);

  // Modo Tela Cheia do Pad de Assinatura
  const fsModal = document.getElementById('ed-fs-modal');
  document.getElementById('btn-ampliar-cliente').addEventListener('click', () => {
    fsModal.classList.remove('ed-hidden');
    if (!padFullscreen) {
      padFullscreen = criarPad(
        document.getElementById('ed-canvas-fs'),
        document.getElementById('ed-hint-fs'),
        document.getElementById('ed-wrap-fs'),
        null
      );
    } else {
      padFullscreen.clear();
      padFullscreen.resize();
    }
    if (padCliente && padCliente.hasStroke()) {
      padFullscreen.loadFromDataURL(padCliente.toDataURL());
    }
  });
  document.getElementById('btn-fs-limpar').addEventListener('click', () => padFullscreen && padFullscreen.clear());
  document.getElementById('btn-fs-cancelar').addEventListener('click', () => fsModal.classList.add('ed-hidden'));
  document.getElementById('btn-fs-confirmar').addEventListener('click', () => {
    if (padFullscreen && padFullscreen.hasStroke() && padCliente) {
      padCliente.loadFromDataURL(padFullscreen.toDataURL());
    }
    fsModal.classList.add('ed-hidden');
  });

  // Botões da Tela de Conclusão
  async function acompanharEnvioEmail(statusUrl) {
    for (let i = 0; i < 6; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      try {
        const res = await fetch(statusUrl, { credentials: 'same-origin' });
        if (!res.ok) break;
        const payload = await res.json();
        const job = payload && payload.data;
        if (!job) break;
        if (job.status === 'concluido') {
          notify((job.resultado && job.resultado.msg) || 'E-mail enviado com sucesso!', 'success');
          return;
        }
        if (job.status === 'falhou') {
          notify(job.erro || (job.resultado && job.resultado.msg) || 'Falha ao enviar e-mail.', 'error');
          return;
        }
      } catch (_) {
        break;
      }
    }
  }

  document.getElementById('btn-done-email').addEventListener('click', async () => {
    const email = document.getElementById('ed-done-email').value.trim();
    if (!email) { notify('Informe o e-mail do cliente.', 'error'); return; }
    const btn = document.getElementById('btn-done-email');
    btn.disabled = true;
    try {
      const docIdEnviar = state.resultadoFinal
        && (state.resultadoFinal.doc_id || state.resultadoFinal.dossie_doc_id || state.resultadoFinal.complemento_doc_id);
      const res = await fetch(`/entrega-digital/api/${ENTREGA_ID}/enviar-email`, {
        method: 'POST',
        headers: headersJson(),
        body: JSON.stringify({ email, doc_id: docIdEnviar || undefined, assincrono: true }),
      });
      const data = await res.json();
      notify(data.msg || (data.ok ? 'E-mail enviado!' : 'Falha no envio.'), data.ok ? 'success' : 'error');
      if (data.ok && data.queued && data.status_url) {
        acompanharEnvioEmail(data.status_url);
      }
    } catch (_) {
      notify('Erro de rede ao enviar e-mail.', 'error');
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById('btn-done-entregar').addEventListener('click', async () => {
    if (!confirm('Confirmar e marcar este veículo como Entregue?')) return;
    const btn = document.getElementById('btn-done-entregar');
    btn.disabled = true;
    try {
      const res = await fetch(`/entregas/api/${ENTREGA_ID}/entregar`, {
        method: 'POST',
        headers: { 'X-CSRFToken': CSRF_TOKEN },
      });
      const data = await res.json();
      if (data.ok) {
        state.dados.status = 'entregue';
        btn.classList.add('ed-hidden');
        notify('Veículo marcado como Entregue!', 'success');
      } else {
        notify('Não foi possível marcar como entregue.', 'error');
        btn.disabled = false;
      }
    } catch (_) {
      notify('Erro de rede.', 'error');
      btn.disabled = false;
    }
  });

  document.getElementById('btn-done-coletar-assinatura').addEventListener('click', () => {
    state.modoPosterior = false;
    renderTopbar();
    renderChecklist();
    renderPesquisa();
    renderAssinaturaStep();
    mostrarEtapa(3);
  });

  document.getElementById('btn-mudar-para-nova-assinatura').addEventListener('click', () => {
    state.modoPosterior = false;
    renderTopbar();
    renderChecklist();
    renderPesquisa();
    mostrarEtapa(1);
  });

  carregar();
})();
