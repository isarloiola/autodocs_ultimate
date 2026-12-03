/* static/js/core/trocar_senha.js — Modal global de troca de senha no cabeçalho/base. */
function trocarSenhaModal() {
  return {
    open: false,
    salvando: false,
    form: { atual: '', nova: '', confirmar: '' },
    abrir() {
      this.form = { atual: '', nova: '', confirmar: '' };
      this.open = true;
    },
    async salvar() {
      if (this.form.nova !== this.form.confirmar) {
        toast('As senhas não coincidem.', 'error');
        return;
      }
      this.salvando = true;
      try {
        const res = await fetch('/auth/trocar-senha', {
          method: 'POST',
          headers: jsonHeaders(),
          body: JSON.stringify({
            senha_atual: this.form.atual,
            nova_senha:  this.form.nova,
            confirmar:   this.form.confirmar,
          }),
        });
        const data = await res.json();
        if (data.ok) {
          this.open = false;
          toast('Senha alterada com sucesso.', 'success');
        } else {
          toast(data.msg || 'Erro ao alterar senha.', 'error');
        }
      } finally {
        this.salvando = false;
      }
    },
  };
}
