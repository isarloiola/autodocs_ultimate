/* static/js/pages/revisoes.js — extraído de templates/entregas/revisoes.html */
function revisoesPendentes() {
  return {
    rows: [],
    carregando: false,
    filtroLoja: '',
    modalEmail: {
      aberto: false,
      assunto: '',
      texto: '',
    },

    abrirModalEmail() {
      if (!this.rows.length) {
        toast('Não há revisões pendentes para copiar.', 'error');
        return;
      }
      const lojasUnicas = [...new Set(this.rows.map(r => r.loja).filter(Boolean))];
      const lojaLabel = this.filtroLoja || (lojasUnicas.length === 1 ? lojasUnicas[0] : 'Lojas');
      const hoje = new Date().toLocaleDateString('pt-BR');
      this.modalEmail.assunto = `Abertura de Revisão — ${lojaLabel} (${this.rows.length} veículo${this.rows.length > 1 ? 's' : ''}) - ${hoje}`;

      const linhas = this.rows.map((r, idx) => {
        const partes = [
          `${idx + 1}. ${r.veiculo || 'Veículo não informado'}`,
          `Chassi: ${r.chassi || '—'}`,
          `Cliente: ${r.nome || '—'}`,
          `Entrega: ${r.data_entrega || '—'} ${r.hora || ''}`.trim(),
          `Vendedor: ${r.vendedor || '—'}`,
        ];
        if (r.acessorios) partes.push(`Acessórios: ${r.acessorios}`);
        if (r.loja && lojasUnicas.length > 1) partes.push(`Loja: ${r.loja}`);
        return partes.join(' | ');
      });

      this.modalEmail.texto = [
        'Olá,',
        '',
        'Solicitamos a abertura de revisão para o(s) veículo(s) abaixo:',
        '',
        ...linhas,
        '',
        'Atenciosamente,',
        'Entrega Técnica',
      ].join('\n');

      this.modalEmail.aberto = true;
    },

    async copiarCampo(valor, label) {
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(valor);
        } else {
          const ta = document.createElement('textarea');
          ta.value = valor;
          ta.style.position = 'fixed';
          ta.style.left = '-9999px';
          document.body.appendChild(ta);
          ta.select();
          document.execCommand('copy');
          document.body.removeChild(ta);
        }
        toast(`${label} copiado com sucesso!`, 'success');
      } catch (e) {
        toast(`Não foi possível copiar o ${label.toLowerCase()}.`, 'error');
      }
    },

    async carregar() {
      this.carregando = true;
      try {
        const p = new URLSearchParams();
        if (this.filtroLoja) p.set('loja', this.filtroLoja);
        const res = await fetch('/entregas/api/revisoes-pendentes?' + p.toString());
        this.rows = await res.json();
      } catch(e) {
        toast('Erro ao carregar revisões pendentes.', 'error');
      } finally {
        this.carregando = false;
      }
    },

    async marcarRevisaoAgendada(id) {
      try {
        const res = await fetch('/entregas/api/' + id + '/campo', {
          method: 'PUT',
          headers: jsonHeaders(),
          body: JSON.stringify({ campo: 'revisao', valor: 1 })
        });
        const data = await res.json();
        if (data.ok) {
          toast('Revisão marcada como agendada!', 'success');
          // Efeito de fade-out
          const el = document.getElementById('row-' + id);
          if (el) {
            el.style.opacity = '0';
            el.style.transform = 'translateX(50px)';
            setTimeout(() => {
              this.rows = this.rows.filter(r => r.id !== id);
            }, 500);
          } else {
            this.rows = this.rows.filter(r => r.id !== id);
          }
        } else {
          toast(data.msg || 'Erro ao atualizar campo.', 'error');
        }
      } catch(e) {
        toast('Erro de comunicação.', 'error');
      }
    }
  };
}
