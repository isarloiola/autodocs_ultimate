/* static/js/pages/forcar_trocar_senha.js — extraído de templates/auth/forcar_trocar_senha.html */
function forcePasswordForm() {
  return {
    form: { senha_atual: '', nova_senha: '', confirmar: '' },
    erro: '',
    sucesso: '',
    carregando: false,

    async submit() {
      if (!this.form.senha_atual || !this.form.nova_senha || !this.form.confirmar) {
        this.erro = 'Preencha todos os campos.';
        return;
      }
      if (this.form.nova_senha.length < 8) {
        this.erro = 'A nova senha deve possuir no mínimo 8 caracteres.';
        return;
      }
      const fracos = ['admin123', '123456', 'senha123', 'auto123'];
      if (fracos.includes(this.form.nova_senha.toLowerCase())) {
        this.erro = 'Esta nova senha é muito comum e fraca. Escolha outra.';
        return;
      }
      if (this.form.nova_senha !== this.form.confirmar) {
        this.erro = 'A confirmação não coincide com a nova senha.';
        return;
      }
      this.carregando = true;
      this.erro = '';
      this.sucesso = '';
      try {
        const res = await fetch('/auth/trocar-senha', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-CSRFToken': csrfToken(),
          },
          body: JSON.stringify(this.form),
        });
        const data = await res.json();
        if (data.ok) {
          this.sucesso = 'Senha alterada com sucesso! Redirecionando...';
          setTimeout(() => {
            window.location.href = '/entregas/';
          }, 1500);
        } else {
          this.erro = data.msg || 'Erro ao alterar a senha.';
        }
      } catch(e) {
        this.erro = 'Erro de conexão. Tente novamente.';
      } finally {
        this.carregando = false;
      }
    },
  };
}
