"""
tests/test_auth_rbac.py — Testes de autenticação, hierarquia RBAC, isolamento multi-loja e contratos por perfil.
"""
from __future__ import annotations

import io
import os
import tempfile
import unittest
from unittest.mock import patch

from docx import Document

from blueprints import configuracoes_bp as cfg_bp, docs_bp, entregas_bp as ent_bp
from core.db import get_db_conn
import core.paths as paths
from core.security import gerar_api_token
from services import auth, database
from tests.base_case import AutoDocsBaseTestCase


class AuthRbacTestCase(AutoDocsBaseTestCase):
    def test_auth_hierarchy_and_crud(self):
        perms_vend = auth._perms_do_nivel("vendedor")
        perms_admin = auth._perms_do_nivel("admin")
        self.assertIn("gerar_word", perms_vend)
        self.assertNotIn("ver_todos_logs", perms_vend)
        self.assertIn("ver_todos_logs", perms_admin)
        self.assertIn("gerenciar_usuarios", perms_admin)

        ok, msg = auth.criar_usuario(
            "Vendedor Teste", "vend_teste", "SenhaForte123", "vendedor",
            loja="LOJA ALPHA", cpf="111.222.333-44"
        )
        self.assertTrue(ok, msg)
        self.assertEqual(auth.verificar_cpf_existente("111.222.333-44"), "Vendedor Teste")
        self.assertTrue(auth.verificar_nome_existente("vendedor teste"))

        ok_login, _ = auth.autenticar("vend_teste", "SenhaForte123")
        self.assertTrue(ok_login)
        auth.encerrar_sessao()

    def test_flask_routes_and_permissions(self):
        client = self.app.test_client()

        # Garante ao menos uma entrega com payload XSS escapável para /docs/relatorio
        ok_save, msg_save = database.salvar_entrega({
            "hora": "10:00",
            "data_entrega": "25/05/2026",
            "veiculo": "RANGER",
            "cor": "BRANCO",
            "chassi": "9BFXX123456789012",
            "tipo_proposta": "SR",
            "proposta": "12345",
            "vendedor": "Vendedor Teste",
            "nome": "Cliente <script>alert(1)</script>",
            "observacoes": "<b>Obs</b>",
            "loja": "LOJA ALPHA",
        }, "novo")
        self.assertTrue(ok_save, msg_save)

        # Rota protegida sem login redireciona ou retorna 401
        resp_unauth = client.get("/entregas/api/", headers={"Accept": "application/json"})
        self.assertIn(resp_unauth.status_code, (302, 401))

        # Login como admin padrão (que tem senha_padrao=1 -> troca senha ou acessa direto após update)
        ok, _ = auth.autenticar("admin", "admin123")
        self.assertTrue(ok)
        admin_id = auth.Sessao.usuario_id()
        auth.encerrar_sessao()

        # Troca senha para remover flag senha_padrao=1
        auth.alterar_senha(admin_id, "AdminNova123!")

        resp_login = client.post("/auth/login", json={
            "login": "admin",
            "senha": "AdminNova123!",
        })
        self.assertEqual(resp_login.status_code, 200)
        self.assertTrue(resp_login.get_json()["ok"])

        # Verifica rota /dashboard/api/logs (corrigida de ver_logs -> ver_todos_logs)
        resp_logs = client.get("/dashboard/api/logs?limite=5")
        self.assertEqual(resp_logs.status_code, 200)

        # Verifica rota /entregas/api/
        resp_ent = client.get("/entregas/api/")
        self.assertEqual(resp_ent.status_code, 200)
        self.assertIsInstance(resp_ent.get_json(), list)

        # Verifica rota /solicitacoes/api/
        resp_sol = client.get("/solicitacoes/api/")
        self.assertEqual(resp_sol.status_code, 200)

        # Verifica /docs/relatorio com XSS escapado e renderizador offline em Canvas 2D
        resp_rel = client.get("/docs/relatorio?data=2026-05-25")
        self.assertEqual(resp_rel.status_code, 200)
        self.assertNotIn(b"<script>alert(1)</script>", resp_rel.data)
        html_rel = resp_rel.get_data(as_text=True)
        self.assertNotIn("cdnjs.cloudflare.com", html_rel)
        self.assertNotIn("html2canvas", html_rel)
        for marcador in ("renderizarRelatorioCanvas", "copiarImagem", "baixarImagem", "img-fallback-modal"):
            self.assertIn(marcador, html_rel)

    def test_role_isolation_entregador_loja_and_consultor(self):
        client = self.app.test_client()

        # Cria entregador da loja Alpha e consultor
        ok_ent, _ = auth.criar_usuario("Entregador Alpha", "ent_alpha", "SenhaEnt123", "entrega-tecnica", loja="LOJA ALPHA")
        ok_con, _ = auth.criar_usuario("Consultor Um", "cons_um", "SenhaCons123", "consultor", loja="LOJA ALPHA")
        self.assertTrue(ok_ent and ok_con)

        # Cria entrega na loja Beta e entrega na loja Alpha (vendedor != Consultor Um)
        database.salvar_entrega({
            "hora": "14:00", "data_entrega": "30/05/2026", "veiculo": "RANGER",
            "cor": "AZUL", "chassi": "9BFZT000000000099", "vendedor": "Outro Vendedor",
            "nome": "Cliente Beta", "loja": "LOJA BETA",
        }, "novo")
        database.salvar_entrega({
            "hora": "15:00", "data_entrega": "30/05/2026", "veiculo": "MAVERICK",
            "cor": "PRETA", "chassi": "9BFZT000000000098", "vendedor": "Outro Vendedor",
            "nome": "Cliente Alpha", "loja": "LOJA ALPHA",
        }, "novo")
        eid_beta = database.buscar_entregas(termo_busca="9BFZT000000000099")[0][0]
        eid_alpha = database.buscar_entregas(termo_busca="9BFZT000000000098")[0][0]

        # Login entregador Alpha: vê Alpha (200), bloqueado em Beta (403)
        tok_ent = client.post("/api/v1/auth/login", json={"login": "ent_alpha", "senha": "SenhaEnt123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)

        # Entregador não pode excluir loja nem alterar parâmetros da loja (403)
        self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA ALPHA", headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)
        self.assertEqual(client.post("/configuracoes/lojas/api/params", json={"loja": "LOJA ALPHA", "cnpj": "00"}, headers={"Authorization": f"Bearer {tok_ent}"}).status_code, 403)

        # Consultor (Alpha): vê Alpha (200), bloqueado em Beta (403), somente leitura (403 em mutações)
        tok_con = client.post("/api/v1/auth/login", json={"login": "cons_um", "senha": "SenhaCons123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)
        self.assertEqual(client.get("/dashboard/api/metricas", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 200)
        self.assertEqual(client.put(f"/entregas/api/{eid_alpha}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con}"}).status_code, 403)

        # Consultor com todas as lojas ('*') vê Alpha e Beta
        ok_con_all, _ = auth.criar_usuario("Consultor All", "cons_all", "SenhaCons123", "consultor", loja="*")
        self.assertTrue(ok_con_all)
        tok_con_all = client.post("/api/v1/auth/login", json={"login": "cons_all", "senha": "SenhaCons123"}).get_json()["data"]["token"]
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_alpha}", headers={"Authorization": f"Bearer {tok_con_all}"}).status_code, 200)
        self.assertEqual(client.get(f"/api/v1/entregas/{eid_beta}", headers={"Authorization": f"Bearer {tok_con_all}"}).status_code, 200)

        # Auto-cadastro de consultor: entregador NÃO vê nem aprova; apenas admin aprova
        ok_sol, msg_sol = auth.criar_solicitacao_cadastro(
            "Consultor Novo", "cons_novo", "SenhaNova123", "consultor",
            "LOJA ALPHA", "222.333.444-55", "cons@exemplo.com.br", "11999990000"
        )
        self.assertTrue(ok_sol, msg_sol)
        sols_ent = auth.listar_solicitacoes_cadastro("entrega-tecnica", "pendente", loja_usuario="LOJA ALPHA")
        self.assertFalse(any(s["login"] == "cons_novo" for s in sols_ent))
        sols_adm = auth.listar_solicitacoes_cadastro("admin", "pendente")
        sol_id = next(s["id"] for s in sols_adm if s["login"] == "cons_novo")
        ok_aprov_ent, _ = auth.processar_solicitacao_cadastro(sol_id, "aprovado", "ent_alpha")
        self.assertFalse(ok_aprov_ent)
        ok_aprov_adm, msg_aprov = auth.processar_solicitacao_cadastro(sol_id, "aprovado", "admin")
        self.assertTrue(ok_aprov_adm, msg_aprov)

    def test_acessorio_role_and_checkbox(self):
        client = self.app.test_client()
        ok_ac, msg_ac = auth.criar_usuario("Vendedor Acess", "vend_acess", "SenhaAcess123", "acessorio", loja="LOJA ALPHA,LOJA DELTA")
        self.assertTrue(ok_ac, msg_ac)

        database.salvar_entrega({
            "hora": "10:00", "data_entrega": "01/06/2026", "veiculo": "RANGER",
            "cor": "PRATA", "chassi": "9BFZT000000000777", "vendedor": "Vend X",
            "nome": "Cliente Acess", "loja": "LOJA ALPHA",
        }, "novo")
        database.salvar_entrega({
            "hora": "11:00", "data_entrega": "01/06/2026", "veiculo": "COMPASS",
            "cor": "PRETA", "chassi": "9BFZT000000000778", "vendedor": "Vend Y",
            "nome": "Cliente Outra", "loja": "LOJA BETA",
        }, "novo")
        eid_ok = database.buscar_entregas(termo_busca="9BFZT000000000777")[0][0]
        eid_no = database.buscar_entregas(termo_busca="9BFZT000000000778")[0][0]

        tok_ac = client.post("/api/v1/auth/login", json={"login": "vend_acess", "senha": "SenhaAcess123"}).get_json()["data"]["token"]
        hdr = {"Authorization": f"Bearer {tok_ac}"}

        # Pode editar acessorios e marcar checkbox acessorios_ok na loja autorizada
        r1 = client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "acessorios", "valor": "insulfilme"}, headers=hdr)
        self.assertEqual(r1.status_code, 200)
        r2 = client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers=hdr)
        self.assertEqual(r2.status_code, 200)
        reg = database.buscar_registro_completo(eid_ok)
        self.assertEqual(reg["acessorios"], "INSULFILME")
        self.assertEqual(reg["acessorios_ok"], 1)

        # Bloqueado em loja não autorizada (403)
        self.assertEqual(client.put(f"/entregas/api/{eid_no}/campo", json={"campo": "acessorios_ok", "valor": 1}, headers=hdr).status_code, 403)
        # Bloqueado em outros campos (fordpass) e exclusão (403)
        self.assertEqual(client.put(f"/entregas/api/{eid_ok}/campo", json={"campo": "fordpass", "valor": 1}, headers=hdr).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_ok}", headers=hdr).status_code, 403)

    def test_consultor_readonly_multiloja_cadastro_aprovacao_e_modal(self):
        client = self.app.test_client()

        def _criar_e_login(nome, login, senha, nivel, loja):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            auth.alterar_senha(uid, senha)
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                tok = gerar_api_token(udb["id"], udb["senha_hash"])
            return uid, tok

        _, tok_adm = _criar_e_login("Admin Consultor Test", "adm_cons_t", "SenhaAdm123!", "admin", "")
        _, tok_ent_a = _criar_e_login("Ent Consultor A", "ent_cons_a", "SenhaEnt123!", "entrega-tecnica", "LOJA ALPHA")

        # 1. Auto-cadastro de consultor: sem loja falha (400); múltiplas lojas (lista/string) e '*' funcionam
        r_sem_loja = client.post("/auth/cadastrar", json={
            "nome": "Consultor Sem Loja",
            "login": "cons_sem_loja",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "",
            "cpf": "333.444.555-00",
            "email": "sem@teste.com",
            "telefone": "(11) 98888-0000",
        })
        self.assertEqual(r_sem_loja.status_code, 400)

        r_lista = client.post("/auth/cadastrar", json={
            "nome": "Consultor Multi Cadastro",
            "login": "cons_multi_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": ["LOJA ALPHA", "LOJA BETA", "LOJA GAMMA"],
            "cpf": "333.444.555-66",
            "email": "multi.cons@teste.com",
            "telefone": "(11) 98888-1111",
        })
        self.assertEqual(r_lista.status_code, 200, r_lista.get_json())

        r_str = client.post("/auth/cadastrar", json={
            "nome": "Consultor String Cadastro",
            "login": "cons_str_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "LOJA ALPHA,LOJA BETA",
            "cpf": "333.444.555-77",
            "email": "str.cons@teste.com",
            "telefone": "(11) 98888-2222",
        })
        self.assertEqual(r_str.status_code, 200, r_str.get_json())

        r_all = client.post("/auth/cadastrar", json={
            "nome": "Consultor Todas Cadastro",
            "login": "cons_all_cad",
            "senha": "SenhaCons123!",
            "nivel": "consultor",
            "loja": "*",
            "cpf": "333.444.555-88",
            "email": "all.cons@teste.com",
            "telefone": "(11) 98888-3333",
        })
        self.assertEqual(r_all.status_code, 200, r_all.get_json())

        sols_adm = client.get("/usuarios/api/solicitacoes?status=pendente", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        sol_multi = next(s for s in sols_adm if s["login"] == "cons_multi_cad")
        self.assertEqual(sol_multi["loja"], "LOJA ALPHA,LOJA BETA,LOJA GAMMA")
        sol_str = next(s for s in sols_adm if s["login"] == "cons_str_cad")
        self.assertEqual(sol_str["loja"], "LOJA ALPHA,LOJA BETA")
        sol_all = next(s for s in sols_adm if s["login"] == "cons_all_cad")
        self.assertEqual(sol_all["loja"], "*")

        # 2. Entregador não vê nem aprova solicitação de consultor; Admin aprova apenas LOJA ALPHA e LOJA BETA
        sols_ent = client.get("/usuarios/api/solicitacoes?status=pendente", headers={"Authorization": f"Bearer {tok_ent_a}"}).get_json()
        self.assertFalse(any(s["login"] == "cons_multi_cad" for s in sols_ent))

        r_aprov_ent = client.post(
            f"/usuarios/api/solicitacoes/{sol_multi['id']}/processar",
            json={"acao": "aprovado", "dados": {"loja": "LOJA ALPHA"}},
            headers={"Authorization": f"Bearer {tok_ent_a}"},
        )
        self.assertEqual(r_aprov_ent.status_code, 400)

        r_aprov_adm = client.post(
            f"/usuarios/api/solicitacoes/{sol_multi['id']}/processar",
            json={"acao": "aprovado", "dados": {"nivel": "consultor", "loja": ["LOJA ALPHA", "LOJA BETA"]}},
            headers={"Authorization": f"Bearer {tok_adm}"},
        )
        self.assertEqual(r_aprov_adm.status_code, 200, r_aprov_adm.get_json())

        usuarios_lista = client.get("/usuarios/api/", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        cons_user = next(u for u in usuarios_lista if u["login"] == "cons_multi_cad")
        self.assertEqual(cons_user["loja"], "LOJA ALPHA,LOJA BETA")
        self.assertEqual(cons_user["cpf"], "333.444.555-66")
        self.assertEqual(cons_user["email"], "multi.cons@teste.com")
        self.assertEqual(cons_user["telefone"], "(11) 98888-1111")
        self.assertEqual(cons_user["gerentes_ids"], [])

        # 3. Cria entregas em LOJA ALPHA, LOJA BETA e LOJA GAMMA para testar isolamento e somente leitura
        def _criar_entrega(chassi, loja, cliente, data="27/11/2026", status_alvo="agendado"):
            ok_s, msg_s = database.salvar_entrega({
                "hora": "10:00",
                "data_entrega": data,
                "veiculo": "SUV TESTE",
                "cor": "BRANCO",
                "chassi": chassi,
                "vendedor": "Vend Teste",
                "nome": cliente,
                "loja": loja,
            }, "novo", status_alvo=status_alvo)
            self.assertTrue(ok_s, msg_s)
            return database.buscar_entregas(status=status_alvo, termo_busca=chassi)[0][0]

        eid_a = _criar_entrega("9BFCONS0000000001", "LOJA ALPHA", "Cliente Cons Alpha")
        eid_b = _criar_entrega("9BFCONS0000000002", "LOJA BETA", "Cliente Cons Beta")
        eid_g = _criar_entrega("9BFCONS0000000003", "LOJA GAMMA", "Cliente Cons Gamma")

        # Login web (sessão) e Bearer para o consultor aprovado
        c_cons = self.app.test_client()
        r_login_web = c_cons.post("/auth/login", json={"login": "cons_multi_cad", "senha": "SenhaCons123!"})
        self.assertEqual(r_login_web.status_code, 200)
        cons_db = auth.buscar_usuario_para_zero_trust(cons_user["id"])
        with self.app.app_context():
            tok_cons = gerar_api_token(cons_db["id"], cons_db["senha_hash"])
        hdr_cons = {"Authorization": f"Bearer {tok_cons}"}

        # Consultor vê Alpha e Beta, mas NÃO Gamma
        lista_web = client.get("/entregas/api/", headers=hdr_cons).get_json()
        chassis_vis = {r["chassi"] for r in lista_web}
        self.assertIn("9BFCONS0000000001", chassis_vis)
        self.assertIn("9BFCONS0000000002", chassis_vis)
        self.assertNotIn("9BFCONS0000000003", chassis_vis)

        lista_v1 = client.get("/api/v1/entregas", headers=hdr_cons).get_json()["data"]
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in lista_v1})

        lista_f_alpha = client.get("/entregas/api/?loja=LOJA%20ALPHA", headers=hdr_cons).get_json()
        self.assertTrue(all(r["loja"] == "LOJA ALPHA" for r in lista_f_alpha))
        self.assertIn("9BFCONS0000000001", {r["chassi"] for r in lista_f_alpha})
        self.assertEqual(client.get("/entregas/api/?loja=LOJA%20GAMMA", headers=hdr_cons).get_json(), [])

        self.assertEqual(client.get(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get(f"/entregas/api/{eid_b}", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get(f"/entregas/api/{eid_g}", headers=hdr_cons).status_code, 403)

        self.assertEqual(client.get("/dashboard/api/metricas", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/hoje", headers=hdr_cons).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/pendentes", headers=hdr_cons).status_code, 200)

        revs = client.get("/entregas/api/revisoes-pendentes", headers=hdr_cons).get_json()
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in revs})
        pends = client.get("/entregas/api/pendencias-entregues", headers=hdr_cons).get_json()
        self.assertNotIn("9BFCONS0000000003", {r["chassi"] for r in pends})

        rel_html = client.get("/docs/relatorio?data=2026-11-27", headers=hdr_cons)
        self.assertEqual(rel_html.status_code, 200)
        self.assertIn(b"CLIENTE CONS ALPHA", rel_html.data)
        self.assertIn(b"CLIENTE CONS BETA", rel_html.data)
        self.assertNotIn(b"CLIENTE CONS GAMMA", rel_html.data)

        csv_resp = client.get(f"/entregas/api/exportar?ids={eid_a},{eid_g}", headers=hdr_cons)
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn(b"9BFCONS0000000001", csv_resp.data)
        self.assertNotIn(b"9BFCONS0000000003", csv_resp.data)

        # Consultor é estritamente somente leitura (403 em chat, mutações e administração)
        self.assertEqual(c_cons.get("/chat/").status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/iniciar", json={"sessao_id": 0}).status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/mensagem", json={"texto": "oi", "sessao_id": 0}).status_code, 403)
        self.assertEqual(c_cons.post("/chat/api/upload", data={"file": (io.BytesIO(b"%PDF-1.4"), "a.pdf")}, content_type="multipart/form-data").status_code, 403)

        self.assertEqual(client.post("/entregas/api/", json={"nome": "X"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.put(f"/entregas/api/{eid_a}", json={"nome": "X"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.delete(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.put(f"/entregas/api/{eid_a}/campo", json={"campo": "revisao", "valor": 1}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/entregar", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/retornar", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/entregas/api/{eid_a}/resolver", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post("/entregas/api/enviar-forms", json={"ids": [eid_a]}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.post(f"/confirmacoes/api/{eid_a}/whatsapp", json={"telefone": "11999999999"}, headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/contatos/api/", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/solicitacoes/api/", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get("/usuarios/api/", headers=hdr_cons).status_code, 403)

        # 4. Admin altera lojas do consultor dinamicamente (preservando CPF/e-mail/telefone)
        r_upd = client.put(
            f"/usuarios/api/{cons_user['id']}",
            json={"nome": cons_user["nome"], "nivel": "consultor", "ativo": True, "loja": "LOJA GAMMA"},
            headers={"Authorization": f"Bearer {tok_adm}"},
        )
        self.assertEqual(r_upd.status_code, 200, r_upd.get_json())
        cons_atualizado = client.get(f"/usuarios/api/{cons_user['id']}", headers={"Authorization": f"Bearer {tok_adm}"}).get_json()
        self.assertEqual(cons_atualizado["loja"], "LOJA GAMMA")
        self.assertEqual(cons_atualizado["cpf"], "333.444.555-66")
        self.assertEqual(cons_atualizado["email"], "multi.cons@teste.com")
        self.assertEqual(cons_atualizado["telefone"], "(11) 98888-1111")

        # Zero Trust reflete imediatamente a troca de loja
        self.assertEqual(client.get(f"/entregas/api/{eid_a}", headers=hdr_cons).status_code, 403)
        self.assertEqual(client.get(f"/entregas/api/{eid_g}", headers=hdr_cons).status_code, 200)

        # 5. Renderização HTML: cadastro multi-loja, modal protegido contra clique fora e UI read-only do consultor
        html_cad = client.get("/auth/cadastrar").data.decode("utf-8")
        self.assertIn("Lojas para Consulta *", html_cad)
        self.assertIn("Todas as Lojas (*)", html_cad)

        c_ent = self.app.test_client()
        self.assertEqual(c_ent.post("/auth/login", json={"login": "ent_cons_a", "senha": "SenhaEnt123!"}).status_code, 200)
        html_ent = c_ent.get("/entregas/").data.decode("utf-8")
        self.assertNotIn('@click.self="modal.aberto = false"', html_ent)
        self.assertIn("fecharModal()", html_ent)
        self.assertIn("limparRascunhoNovo()", html_ent)

        html_cons_ent = c_cons.get("/entregas/").data.decode("utf-8")
        self.assertNotIn("/chat", html_cons_ent)
        self.assertNotIn("＋ Nova Entrega", html_cons_ent)
        self.assertNotIn("abrirModal('editar'", html_cons_ent)
        self.assertNotIn("excluir(r.id)", html_cons_ent)
        self.assertIn("Todas as lojas autorizadas", html_cons_ent)

        html_cons_pend = c_cons.get("/entregas/pendencias").data.decode("utf-8")
        self.assertNotIn("resolver(r.id)", html_cons_pend)
        self.assertIn("Todas as lojas autorizadas", html_cons_pend)

        html_cons_rev = c_cons.get("/entregas/revisoes").data.decode("utf-8")
        self.assertNotIn("marcarRevisaoAgendada(r.id)", html_cons_rev)
        self.assertIn("Todas as lojas autorizadas", html_cons_rev)

    def test_admin_operacional_permissoes_e_anti_escalonamento(self):
        client = self.app.test_client()

        # Proteção contra rebaixar/desativar o último Admin Principal ativo
        ativos_adm = [u for u in auth.listar_usuarios() if u["nivel"] == "admin" and u["ativo"]]
        if len(ativos_adm) == 1:
            ultimo_id = ativos_adm[0]["id"]
            ok_reb, msg_reb = auth.atualizar_usuario(
                ultimo_id, ativos_adm[0]["nome"], "vendedor", True, executor_nivel="admin"
            )
            self.assertFalse(ok_reb)
            self.assertIn("último", msg_reb.lower())
            ok_des, _ = auth.atualizar_usuario(
                ultimo_id, ativos_adm[0]["nome"], "admin", False, executor_nivel="admin"
            )
            self.assertFalse(ok_des)

        def _criar_user_token(nome, login, senha, nivel, loja=""):
            ok, msg = auth.criar_usuario(nome, login, senha, nivel, loja=loja)
            self.assertTrue(ok, msg)
            ok_l, msg_l = auth.autenticar(login, senha)
            self.assertTrue(ok_l, msg_l)
            uid = auth.Sessao.usuario_id()
            auth.Sessao.encerrar()
            auth.alterar_senha(uid, senha)
            udb = auth.buscar_usuario_para_zero_trust(uid)
            with self.app.app_context():
                return uid, gerar_api_token(udb["id"], udb["senha_hash"])

        adm_id, tok_adm = _criar_user_token("Admin Principal Op", "adm_princ_op", "SenhaAdmPrinc123!", "admin", "")
        _, tok_op = _criar_user_token("Admin Operacional", "adm_oper_1", "SenhaAdmOp123!", "admin-operacional", "")
        hdr_adm = {"Authorization": f"Bearer {tok_adm}"}
        hdr_op = {"Authorization": f"Bearer {tok_op}"}

        # 1. Acesso operacional multi-loja (entregas, dashboard, logs, vínculos, solicitações)
        database.salvar_entrega({
            "hora": "09:00", "data_entrega": "05/12/2026", "veiculo": "RANGER",
            "cor": "PRATA", "chassi": "9BFOP000000000001", "vendedor": "Vend A",
            "nome": "Cli Op A", "loja": "LOJA OP A",
        }, "novo")
        database.salvar_entrega({
            "hora": "10:00", "data_entrega": "05/12/2026", "veiculo": "COMPASS",
            "cor": "PRETA", "chassi": "9BFOP000000000002", "vendedor": "Vend B",
            "nome": "Cli Op B", "loja": "LOJA OP B",
        }, "novo")

        r_ent = client.get("/api/v1/entregas", headers=hdr_op)
        self.assertEqual(r_ent.status_code, 200)
        chassis = {item["chassi"] for item in r_ent.get_json()["data"]}
        self.assertIn("9BFOP000000000001", chassis)
        self.assertIn("9BFOP000000000002", chassis)

        self.assertEqual(client.get("/dashboard/api/metricas", headers=hdr_op).status_code, 200)
        self.assertEqual(client.get("/dashboard/api/logs?limite=10", headers=hdr_op).status_code, 200)
        self.assertEqual(client.get("/usuarios/api/logs?limite=10", headers=hdr_op).status_code, 200)

        # Aprovação de auto-cadastro (entrega-tecnica e consultor) por admin-operacional
        ok_s1, msg_s1 = auth.criar_solicitacao_cadastro(
            "Entregador Via Op", "ent_via_op", "SenhaEntOp123!", "entrega-tecnica",
            "LOJA OP A", "601.100.200-01", "entop@teste.com", "11988881001"
        )
        ok_s2, msg_s2 = auth.criar_solicitacao_cadastro(
            "Consultor Via Op", "cons_via_op", "SenhaConsOp123!", "consultor",
            "LOJA OP A,LOJA OP B", "601.100.200-02", "consop@teste.com", "11988881002"
        )
        self.assertTrue(ok_s1 and ok_s2, f"{msg_s1} | {msg_s2}")

        sols = client.get("/usuarios/api/solicitacoes?status=pendente", headers=hdr_op).get_json()
        for login_sol in ("ent_via_op", "cons_via_op"):
            sid = next(s["id"] for s in sols if s["login"] == login_sol)
            r_ap = client.post(
                f"/usuarios/api/solicitacoes/{sid}/processar",
                json={"acao": "aprovado"},
                headers=hdr_op,
            )
            self.assertEqual(r_ap.status_code, 200, r_ap.get_json())

        # Aprovação de vínculo de vendedor por admin-operacional
        ok_v, _ = auth.criar_usuario("Vend Vinc Op", "vend_vinc_op", "SenhaVendOp123!", "vendedor", loja="LOJA OP A")
        self.assertTrue(ok_v)
        lista_u = client.get("/usuarios/api/", headers=hdr_op).get_json()
        vend_vinc_id = next(u["id"] for u in lista_u if u["login"] == "vend_vinc_op")
        ent_via_id = next(u["id"] for u in lista_u if u["login"] == "ent_via_op")
        database.criar_solicitacao_vinculo(vend_vinc_id, ent_via_id, "LOJA OP A")
        vincs = client.get("/solicitacoes/api/vinculos?status=pendente", headers=hdr_op).get_json()
        vid = next(v["id"] for v in vincs if v["login_vendedor"] == "vend_vinc_op")
        self.assertEqual(client.post(f"/solicitacoes/api/vinculos/{vid}/aprovar", headers=hdr_op).status_code, 200)

        # CRUD de usuários comuns por admin-operacional
        r_cr_u = client.post(
            "/usuarios/api/",
            json={
                "nome": "Vend Criado Op",
                "login": "vend_criado_op",
                "senha": "SenhaVendCriado123!",
                "nivel": "vendedor",
                "loja": "LOJA OP A",
            },
            headers=hdr_op,
        )
        self.assertEqual(r_cr_u.status_code, 200, r_cr_u.get_json())
        vend_cr_id = next(u["id"] for u in client.get("/usuarios/api/", headers=hdr_op).get_json() if u["login"] == "vend_criado_op")
        self.assertEqual(
            client.put(
                f"/usuarios/api/{vend_cr_id}",
                json={"nome": "Vend Criado Op Edit", "nivel": "vendedor", "ativo": True, "loja": "LOJA OP B"},
                headers=hdr_op,
            ).status_code,
            200,
        )
        self.assertEqual(
            client.post(
                f"/usuarios/api/{vend_cr_id}/redefinir-senha",
                json={"nova_senha": "NovaSenhaVend123!"},
                headers=hdr_op,
            ).status_code,
            200,
        )

        # 2. Anti-Escalonamento de Privilégios (403)
        for nivel_proibido in ("admin", "admin-operacional"):
            self.assertEqual(
                client.post(
                    "/usuarios/api/",
                    json={
                        "nome": "Escalonamento",
                        "login": f"esc_{nivel_proibido}",
                        "senha": "SenhaEsc123!",
                        "nivel": nivel_proibido,
                    },
                    headers=hdr_op,
                ).status_code,
                403,
            )
            self.assertEqual(
                client.put(
                    f"/usuarios/api/{vend_cr_id}",
                    json={"nome": "Promovido", "nivel": nivel_proibido, "ativo": True, "loja": ""},
                    headers=hdr_op,
                ).status_code,
                403,
            )

        self.assertEqual(
            client.put(
                f"/usuarios/api/{adm_id}",
                json={"nome": "Hack", "nivel": "vendedor", "ativo": True, "loja": ""},
                headers=hdr_op,
            ).status_code,
            403,
        )
        self.assertEqual(
            client.post(
                f"/usuarios/api/{adm_id}/redefinir-senha",
                json={"nova_senha": "HackSenha123!"},
                headers=hdr_op,
            ).status_code,
            403,
        )
        self.assertEqual(client.delete(f"/usuarios/api/{adm_id}", headers=hdr_op).status_code, 403)
        self.assertEqual(client.delete(f"/usuarios/api/{vend_cr_id}", headers=hdr_op).status_code, 200)

        # 3. Modo Consulta em Lojas e bloqueio de rotas críticas (403)
        with tempfile.TemporaryDirectory() as loja_tmp, tempfile.TemporaryDirectory() as bkp_tmp:
            with patch.object(paths, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "PASTA_ARQUIVOS", loja_tmp), \
                 patch.object(database, "BACKUPS_DIR", bkp_tmp), \
                 patch.object(docs_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(cfg_bp, "PASTA_ARQ", loja_tmp), \
                 patch.object(ent_bp, "PASTA_ARQ", loja_tmp):

                self.assertEqual(client.post("/configuracoes/lojas/api/", json={"nome": "LOJA CONSULTA"}, headers=hdr_adm).status_code, 200)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/params",
                        json={"loja": "LOJA CONSULTA", "cnpj": "99.999.999/0001-99", "smtp_pass": "SegredoConsulta123"},
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    client.post("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", json={"nome": "CARRO_C"}, headers=hdr_adm).status_code,
                    200,
                )
                buf_doc = io.BytesIO()
                d_tmp = Document()
                d_tmp.add_paragraph("Modelo Consulta")
                d_tmp.save(buf_doc)
                doc_bytes = buf_doc.getvalue()
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C",
                        data={"template": (io.BytesIO(doc_bytes), "doc.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_adm,
                    ).status_code,
                    200,
                )

                # Consultas liberadas (200) para admin-operacional
                self.assertIn("LOJA CONSULTA", client.get("/configuracoes/lojas/api/", headers=hdr_op).get_json())
                r_params_op = client.get("/configuracoes/lojas/api/params", headers=hdr_op)
                self.assertEqual(r_params_op.status_code, 200)
                params_op = r_params_op.get_json()
                self.assertEqual(params_op["LOJA CONSULTA"]["smtp_pass"], "")
                self.assertTrue(params_op["LOJA CONSULTA"]["smtp_pass_definida"])
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", headers=hdr_op).get_json(), ["CARRO_C"])
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C", headers=hdr_op).get_json(), ["doc.docx"])
                r_dl = client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C/doc.docx", headers=hdr_op)
                self.assertEqual(r_dl.status_code, 200)
                r_dl.close()

                # Sessão Web HTML: admin-operacional vê modo consulta e não vê criação/exclusão nem opções admin
                c_web = self.app.test_client()
                self.assertEqual(c_web.post("/auth/login", json={"login": "adm_oper_1", "senha": "SenhaAdmOp123!"}).status_code, 200)
                html_cfg = c_web.get("/configuracoes/").data.decode("utf-8")
                self.assertIn("Modo Consulta (Admin Operacional)", html_cfg)
                self.assertNotIn("Nova Loja", html_cfg)
                self.assertNotIn("Zona de Perigo", html_cfg)
                self.assertNotIn("Sistema &amp; Backups", html_cfg)

                html_usr = c_web.get("/usuarios/").data.decode("utf-8")
                self.assertNotIn('<option value="admin">', html_usr)
                self.assertNotIn('<option value="admin-operacional">', html_usr)

                # Mutações críticas bloqueadas (403)
                self.assertEqual(client.post("/configuracoes/lojas/api/", json={"nome": "LOJA PROIBIDA"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/params", json={"loja": "LOJA CONSULTA", "cnpj": "00"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/lojas/api/LOJA%20CONSULTA/impacto", headers=hdr_op).status_code, 403)
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA", json={"confirmacao_nome": "LOJA CONSULTA", "senha_atual": "SenhaAdmOp123!"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/lojas/api/quarentena", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/quarentena/restaurar", json={"arquivo": "x.zip"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/testar-smtp", json={"loja": "LOJA CONSULTA"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos", json={"nome": "OUTRO"}, headers=hdr_op).status_code, 403)
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA/veiculos/CARRO_C", headers=hdr_op).status_code, 403)
                self.assertEqual(
                    client.post(
                        "/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C",
                        data={"template": (io.BytesIO(doc_bytes), "novo.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_op,
                    ).status_code,
                    403,
                )
                self.assertEqual(client.delete("/configuracoes/lojas/api/LOJA%20CONSULTA/templates/CARRO_C/doc.docx", headers=hdr_op).status_code, 403)
                self.assertEqual(
                    client.post(
                        "/docs/upload-template/CARRO_C",
                        data={"loja": "LOJA CONSULTA", "template": (io.BytesIO(doc_bytes), "novo.docx")},
                        content_type="multipart/form-data",
                        headers=hdr_op,
                    ).status_code,
                    403,
                )
                self.assertEqual(client.delete("/docs/template/CARRO_C/doc.docx?loja=LOJA%20CONSULTA", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/backup", headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/api/backups", headers=hdr_op).status_code, 403)
                self.assertEqual(client.get("/configuracoes/api/", headers=hdr_op).status_code, 403)
                self.assertEqual(client.post("/configuracoes/api/", json={"smtp_host": "x"}, headers=hdr_op).status_code, 403)

    def test_matriz_contrato_rbac_todos_perfis(self):
        """Contrato RBAC por rota validando anônimo + todos os 6 perfis do sistema."""
        perfis = ("vendedor", "acessorio", "consultor", "entrega-tecnica", "admin-operacional", "admin")
        clientes_web = {}
        headers_bearer = {}
        credenciais_token: list[tuple[str, str, int, str]] = []

        for perfil in perfis:
            login_u = f"rbac_{perfil.replace('-', '_')}"
            ok, msg = auth.criar_usuario(f"User {perfil}", login_u, "SenhaRbac123!", perfil, loja="LOJA CONTRATO")
            self.assertTrue(ok, msg)

        with get_db_conn(self.db_path) as conn:
            for perfil in perfis:
                login_u = f"rbac_{perfil.replace('-', '_')}"
                conn.execute("UPDATE usuarios SET senha_padrao = 0 WHERE login = ?", (login_u,))
                row = conn.execute("SELECT id, senha_hash FROM usuarios WHERE login = ?", (login_u,)).fetchone()
                credenciais_token.append((perfil, login_u, int(row[0]), str(row[1])))

        for idx, (perfil, login_u, uid, shash) in enumerate(credenciais_token):
            c = self.app.test_client()
            r_login = c.post(
                "/auth/login",
                json={"login": login_u, "senha": "SenhaRbac123!"},
                environ_base={"REMOTE_ADDR": f"10.251.0.{10 + idx}"},
            )
            self.assertEqual(r_login.status_code, 200, r_login.get_data(as_text=True))
            clientes_web[perfil] = c

            with self.app.app_context():
                headers_bearer[perfil] = {"Authorization": f"Bearer {gerar_api_token(uid, shash)}"}

        # Anônimo bloqueado
        anon = self.app.test_client()
        self.assertIn(anon.get("/entregas/api/", headers={"Accept": "application/json"}).status_code, (302, 401))
        self.assertEqual(anon.get("/api/v1/entregas").status_code, 401)
        self.assertEqual(anon.get("/configuracoes/").status_code, 302)

        matriz_rotas = [
            ("/entregas/", {
                "vendedor": 200, "acessorio": 200, "consultor": 200,
                "entrega-tecnica": 200, "admin-operacional": 200, "admin": 200,
            }),
            ("/dashboard/", {
                "vendedor": 403, "acessorio": 403, "consultor": 200,
                "entrega-tecnica": 200, "admin-operacional": 200, "admin": 200,
            }),
            ("/dashboard/api/logs", {
                "vendedor": 403, "acessorio": 403, "consultor": 403,
                "entrega-tecnica": 403, "admin-operacional": 200, "admin": 200,
            }),
            ("/configuracoes/", {
                "vendedor": 403, "acessorio": 403, "consultor": 403,
                "entrega-tecnica": 200, "admin-operacional": 200, "admin": 200,
            }),
            ("/api/v1/openapi.json", {
                "vendedor": 403, "acessorio": 403, "consultor": 200,
                "entrega-tecnica": 200, "admin-operacional": 200, "admin": 200,
            }),
        ]

        for rota, esperados in matriz_rotas:
            for perfil, status_esperado in esperados.items():
                if rota.startswith("/api/v1/") or "/api/" in rota:
                    resp = self.app.test_client().get(rota, headers=headers_bearer[perfil])
                else:
                    resp = clientes_web[perfil].get(rota)
                with resp:
                    self.assertEqual(
                        resp.status_code,
                        status_esperado,
                        f"Contrato RBAC falhou em {rota} para perfil={perfil}: {resp.status_code} != {status_esperado}",
                    )

        # Criação estrutural de loja é exclusiva do Admin Principal
        for perfil in perfis:
            r_loja = self.app.test_client().post(
                "/configuracoes/lojas/api/",
                json={"nome": f"LOJA_CONTRATO_{perfil.upper()}"},
                headers=headers_bearer[perfil],
            )
            esperado_loja = 200 if perfil == "admin" else 403
            self.assertEqual(
                r_loja.status_code,
                esperado_loja,
                f"Contrato criação de loja falhou para {perfil}: {r_loja.status_code}",
            )

    def test_login_exibe_botao_central_ti_configuravel(self):
        anon = self.app.test_client()

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AUTODOCS_CENTRAL_TI_URL", None)
            with anon.get("/auth/login") as r_padrao:
                self.assertEqual(r_padrao.status_code, 200)
                html_padrao = r_padrao.get_data(as_text=True)
            self.assertIn('id="btn-abrir-chamado-ti"', html_padrao)
            self.assertIn("Abrir Chamado no Central TI", html_padrao)
            self.assertIn('target="_blank"', html_padrao)
            self.assertIn('rel="noopener noreferrer"', html_padrao)

        with patch.dict(os.environ, {"AUTODOCS_CENTRAL_TI_URL": "https://suporte.exemplo.com/#/tickets"}):
            with anon.get("/auth/login") as r_custom:
                self.assertEqual(r_custom.status_code, 200)
                html_custom = r_custom.get_data(as_text=True)
            self.assertIn("https://suporte.exemplo.com/#/tickets", html_custom)

        with patch.dict(os.environ, {"AUTODOCS_CENTRAL_TI_URL": "off"}):
            with anon.get("/auth/login") as r_off:
                self.assertEqual(r_off.status_code, 200)
                html_off = r_off.get_data(as_text=True)
            self.assertNotIn('id="btn-abrir-chamado-ti"', html_off)

    def test_modo_privacidade_exclusivo_admin(self):
        """Botão e script do modo privacidade devem ser carregados exclusivamente para admin."""
        perfis = ("vendedor", "acessorio", "consultor", "entrega-tecnica", "admin-operacional", "admin")
        clientes_web = {}

        for perfil in perfis:
            login_u = f"priv_{perfil.replace('-', '_')}"
            ok, msg = auth.criar_usuario(f"Priv {perfil}", login_u, "SenhaPriv123!", perfil, loja="LOJA PRIV")
            self.assertTrue(ok, msg)

        with get_db_conn(self.db_path) as conn:
            for perfil in perfis:
                login_u = f"priv_{perfil.replace('-', '_')}"
                conn.execute("UPDATE usuarios SET senha_padrao = 0 WHERE login = ?", (login_u,))

        for idx, perfil in enumerate(perfis):
            login_u = f"priv_{perfil.replace('-', '_')}"
            c = self.app.test_client()
            with c.post(
                "/auth/login",
                json={"login": login_u, "senha": "SenhaPriv123!"},
                environ_base={"REMOTE_ADDR": f"10.252.0.{10 + idx}"},
            ) as r_login:
                self.assertEqual(r_login.status_code, 200, r_login.get_data(as_text=True))
            clientes_web[perfil] = c

        # Admin: script, botão e marcador priv-blur carregados em todas as rotas principais
        for rota in ("/entregas/", "/dashboard/", "/usuarios/"):
            with clientes_web["admin"].get(rota) as resp:
                self.assertEqual(resp.status_code, 200)
                html = resp.get_data(as_text=True)
            self.assertIn("privacy_mode.js", html)
            self.assertIn('id="btn-privacy-toggle"', html)
            self.assertIn("data-privacy-toggle", html)
            self.assertIn("priv-blur", html)

        # Demais perfis: nenhum carregamento do script ou botão do modo privacidade
        for perfil in perfis:
            if perfil == "admin":
                continue
            with clientes_web[perfil].get("/entregas/") as resp:
                self.assertEqual(resp.status_code, 200)
                html = resp.get_data(as_text=True)
            self.assertNotIn("privacy_mode.js", html)
            self.assertNotIn('id="btn-privacy-toggle"', html)
            self.assertNotIn("data-privacy-toggle", html)


if __name__ == "__main__":
    unittest.main()
