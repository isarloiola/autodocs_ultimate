/* static/js/pages/contatos.js — extraído de templates/contatos/lista.html */
function contatos() {
  return {
    q:    '',
    tipo: '',
    lojaFiltro: '',
    lojasDisponiveis: [],
    rows: [],
    modal: {
      aberto: false,
      id:     null,
      form:   { tipo: 'Outro', preferencia: 'Ambos', loja: '' },
    },
    vendedor: {
      aberto: false,
      form:   { nome: '', login: '', senha: '', nivel: 'vendedor', cpf: '', email: '', telefone: '' },
    },
    quickUser: {
      aberto: false,
      form:   { id: null, nome: '', login: '', senha: 'vendedor123', loja: '' },
      lojas:  [],
    },
    importExterno: {
      aberto: false,
      q: '',
      carregando: false,
      resultados: [],
      vendedorEncontrado: null,
      modoCadastroNovo: false,
      inputCpf: '',
      form: { nome: '', cpf: '', telefone: '', email: '' }
    },

    async init() {
      if (PAGE.isAdmin) {
        await this.carregarLojasDisponiveis();
      }
      await this.carregar();
    },

    async carregarLojasDisponiveis() {
      if (this.lojasDisponiveis.length) return this.lojasDisponiveis;
      try {
        const res = await fetch('/contatos/api/lojas');
        const lista = await res.json();
        this.lojasDisponiveis = Array.isArray(lista) ? lista : [];
      } catch (e) {
        console.error("Erro ao carregar lojas", e);
      }
      return this.lojasDisponiveis;
    },

    async carregar() {
      const p = new URLSearchParams();
      if (this.q)          p.set('q',    this.q);
      if (this.tipo)       p.set('tipo', this.tipo);
      if (this.lojaFiltro) p.set('loja', this.lojaFiltro);
      const res  = await fetch('/contatos/api/?' + p.toString());
      this.rows  = await res.json();
    },

    abrirModal(c = null) {
      if (c) {
        this.modal = { aberto: true, id: c.id, form: { loja: c.loja || '', ...c } };
      } else {
        const defaultTipo = PAGE.nivel === 'entrega-tecnica' ? 'Cliente' : 'Outro';
        this.modal = {
          aberto: true,
          id: null,
          form: {
            tipo: defaultTipo,
            preferencia: 'Ambos',
            cpfcnpj: '',
            endereco: '',
            cep: '',
            cidade: '',
            estado: '',
            loja: PAGE.isAdmin ? '' : (PAGE.loja || ''),
          },
        };
      }
    },

    async salvar() {
      // Forçar tipo Cliente se for entrega-tecnica
      if (PAGE.nivel === 'entrega-tecnica' && !this.modal.id) {
        this.modal.form.tipo = 'Cliente';
      }
      const url    = this.modal.id ? '/contatos/api/' + this.modal.id : '/contatos/api/';
      const method = this.modal.id ? 'PUT' : 'POST';
      const res    = await fetch(url, {
        method,
        headers: jsonHeaders(),
        body: JSON.stringify(this.modal.form),
      });
      const data = await res.json();
      if (data.ok) {
        this.modal.aberto = false;
        toast('Contato salvo com sucesso.', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao salvar.', 'error');
      }
    },

    async excluir(id) {
      if (!confirm('Excluir este contato? Esta ação não pode ser desfeita.')) return;
      const res  = await fetch('/contatos/api/' + id, {
        method: 'DELETE',
        headers: { 'X-CSRFToken': csrfToken() },
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        toast('Contato excluído.', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao excluir.', 'error');
      }
    },

    abrirModalVendedor() {
      this.vendedor = { aberto: true, form: { nome: '', login: '', senha: '', nivel: 'vendedor', cpf: '', email: '', telefone: '' } };
    },

    sugerirLogin(nome) {
      if (!nome) return '';
      return nome.toLowerCase()
                 .normalize("NFD").replace(/[\u0300-\u036f]/g, "") // remove acentos
                 .replace(/[^a-z0-9\s]/g, "") // remove caracteres especiais
                 .trim()
                 .replace(/\s+/g, "."); // substitui espaços por pontos
    },

    async salvarVendedor() {
      const form = this.vendedor.form;
      if (!form.nome.trim() || !form.cpf.trim() || !form.email.trim() || !form.telefone.trim() || !form.login.trim()) {
        toast('Todos os campos obrigatórios (*) devem ser preenchidos.', 'error');
        return;
      }
      const res  = await fetch('/usuarios/api/criar-vendedor', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(this.vendedor.form),
      });
      const data = await res.json();
      if (data.ok) {
        this.vendedor.aberto = false;
        toast('Vendedor criado com sucesso!', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao criar vendedor.', 'error');
      }
    },

    abrirModalImportarExterno() {
      this.importExterno = {
        aberto: true,
        q: '',
        carregando: false,
        resultados: [],
        vendedorEncontrado: null,
        modoCadastroNovo: false,
        inputCpf: '',
        form: { nome: '', cpf: '', telefone: '', email: '' }
      };
    },

    async buscarExterno() {
      const termo = this.importExterno.q.trim();
      if (!termo) {
        toast('Digite o termo de busca.', 'error');
        return;
      }
      
      this.importExterno.carregando = true;
      this.importExterno.resultados = [];
      this.importExterno.vendedorEncontrado = null;
      this.importExterno.modoCadastroNovo = false;

      try {
        const res = await fetch('/contatos/api/buscar-vendedor-externo?q=' + encodeURIComponent(termo));
        const data = await res.json();
        this.importExterno.carregando = false;
        
        if (!data || data.length === 0) {
          this.importExterno.modoCadastroNovo = true;
          this.importExterno.form = { nome: '', cpf: '', telefone: '', email: '' };
        } else if (data.length === 1) {
          this.importExterno.vendedorEncontrado = data[0];
          this.importExterno.inputCpf = '';
        } else {
          this.importExterno.resultados = data;
        }
      } catch (e) {
        this.importExterno.carregando = false;
        toast('Erro ao buscar vendedor.', 'error');
      }
    },

    selecionarResult(id) {
      if (!id) {
        this.importExterno.vendedorEncontrado = null;
        return;
      }
      const found = this.importExterno.resultados.find(r => r.id == id);
      if (found) {
        this.importExterno.vendedorEncontrado = found;
        this.importExterno.inputCpf = '';
      }
    },

    async confirmarImportacao() {
      let payload = {};
      if (this.importExterno.modoCadastroNovo) {
        const f = this.importExterno.form;
        if (!f.nome.trim()) {
          toast('Nome é obrigatório.', 'error');
          return;
        }
        if (!f.cpf.trim() || f.cpf.replace(/\D/g, '').length < 11) {
          toast('CPF inválido.', 'error');
          return;
        }
        payload = {
          nome: f.nome.trim(),
          cpf: f.cpf.trim(),
          telefone: f.telefone.trim(),
          email: f.email.trim()
        };
      } else if (this.importExterno.vendedorEncontrado) {
        const v = this.importExterno.vendedorEncontrado;
        let cpf = v.cpf;
        if (!cpf) {
          cpf = this.importExterno.inputCpf.trim();
          if (!cpf || cpf.replace(/\D/g, '').length < 11) {
            toast('CPF obrigatório inválido.', 'error');
            return;
          }
        }
        payload = {
          usuario_id: v.id,
          cpf: cpf
        };
      } else {
        return;
      }

      try {
        const res = await fetch('/contatos/api/importar-vendedor', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (data.ok) {
          this.importExterno.aberto = false;
          toast(data.msg || 'Vendedor importado com sucesso!', 'success');
          
          if (data.login) {
            alert('Vendedor cadastrado com sucesso!\n\nLogin de acesso: ' + data.login + '\nSenha padrão: ' + data.senha);
          }
          
          this.carregar();
        } else {
          toast(data.msg || 'Erro na importação.', 'error');
        }
      } catch (e) {
        toast('Erro ao enviar requisição.', 'error');
      }
    },

    mascaraCPF(v) {
      v = v.replace(/\D/g, "");
      if (v.length > 11) v = v.slice(0, 11);
      if (v.length > 9) {
        return v.replace(/^(\d{3})(\d{3})(\d{3})(\d{2})$/, "$1.$2.$3-$4");
      } else if (v.length > 6) {
        return v.replace(/^(\d{3})(\d{3})(\d{0,3})$/, "$1.$2.$3");
      } else if (v.length > 3) {
        return v.replace(/^(\d{3})(\d{0,3})$/, "$1.$2");
      }
      return v;
    },

    mascaraCEP(v) {
      v = v.replace(/\D/g, "");
      if (v.length > 8) v = v.slice(0, 8);
      if (v.length > 5) {
        return v.replace(/^(\d{5})(\d{1,3})$/, "$1-$2");
      }
      return v;
    },

    mascaraTelefone(v) {
      v = v.replace(/\D/g, "");
      if (v.length > 11) v = v.slice(0, 11);
      if (v.length > 10) {
        return v.replace(/^(\d{2})(\d{5})(\d{4})$/, "($1) $2-$3");
      } else if (v.length > 6) {
        return v.replace(/^(\d{2})(\d{4})(\d{0,4})$/, "($1) $2-$3");
      } else if (v.length > 2) {
        return v.replace(/^(\d{2})(\d{0,5})$/, "($1) $2");
      }
      return v;
    },

    abrirModalCriarUsuario(c) {
      // Gera sugestão de login a partir do nome completo
      const slug = c.nome.toLowerCase()
                         .normalize("NFD").replace(/[\u0300-\u036f]/g, "") // remove acentos
                         .replace(/[^a-z0-9\s]/g, "") // remove caracteres especiais
                         .trim()
                         .replace(/\s+/g, "."); // substitui espaços por pontos
      this.quickUser = {
        aberto: true,
        form: {
          id: c.id,
          nome: c.nome,
          login: slug,
          senha: 'vendedor123',
          loja: PAGE.loja
        },
        lojas: []
      };
      
      // Se for admin / admin-operacional, carrega as lojas disponíveis
      if (PAGE.isAdmin) { this.carregarLojas(); }
    },

    async carregarLojas() {
      this.quickUser.lojas = await this.carregarLojasDisponiveis();
    },

    async salvarQuickUser() {
      const res = await fetch('/contatos/api/' + this.quickUser.form.id + '/criar-usuario', {
        method: 'POST',
        headers: jsonHeaders(),
        body: JSON.stringify(this.quickUser.form),
      });
      const data = await res.json();
      if (data.ok) {
        this.quickUser.aberto = false;
        toast('Conta de usuário criada com sucesso!', 'success');
        this.carregar();
      } else {
        toast(data.msg || 'Erro ao criar conta.', 'error');
      }
    },
  };
}
