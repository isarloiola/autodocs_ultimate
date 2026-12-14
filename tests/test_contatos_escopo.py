"""
tests/test_contatos_escopo.py — Testes de escopo por loja, Anti-IDOR e busca em /contatos.
"""
from __future__ import annotations

from core.db import get_db_conn
from blueprints.entregas_bp import _sincronizar_contato
from services import auth, contacts_db, database
from tests.base_case import AutoDocsBaseTestCase


class ContatosEscopoLojaTestCase(AutoDocsBaseTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        auth.criar_usuario("Admin Contatos", "adm_ct", "SenhaForte123", "admin", loja="*")
        auth.criar_usuario("Admin Op Contatos", "adm_op_ct", "SenhaForte123", "admin-operacional", loja="*")
        auth.criar_usuario("Entregador Alfa CT", "ent_alfa_ct", "SenhaForte123", "entrega-tecnica", loja="LOJA ALFA")
        auth.criar_usuario("Entregador Beta CT", "ent_beta_ct", "SenhaForte123", "entrega-tecnica", loja="LOJA BETA")

        with get_db_conn(cls.db_path) as conn:
            conn.execute("UPDATE usuarios SET senha_padrao = 0")
            rows = conn.execute("SELECT id, login FROM usuarios").fetchall()
            uid_map = {login: uid for uid, login in rows}

        auth.criar_usuario(
            "Vendedor Alfa CT",
            "vend_alfa_ct",
            "SenhaForte123",
            "vendedor",
            loja="LOJA ALFA",
            gerente_ids=[uid_map["ent_alfa_ct"]],
            cpf="100.100.100-01",
            email="vend_alfa@example.com",
            telefone="(21) 91111-1111",
        )
        auth.criar_usuario(
            "Vendedor Beta CT",
            "vend_beta_ct",
            "SenhaForte123",
            "vendedor",
            loja="LOJA BETA",
            gerente_ids=[uid_map["ent_beta_ct"]],
            cpf="200.200.200-02",
            email="vend_beta@example.com",
            telefone="(21) 92222-2222",
        )
        auth.criar_usuario(
            "Vendedor Orfao Multi CT",
            "vend_multi_ct",
            "SenhaForte123",
            "vendedor",
            loja="LOJA GAMMA",
            gerente_ids=[uid_map["ent_alfa_ct"]],
            cpf="300.300.300-03",
            email="vend_multi@example.com",
            telefone="(21) 93333-3333",
        )
        with get_db_conn(cls.db_path) as conn:
            conn.execute("UPDATE usuarios SET senha_padrao = 0")

    def _login(self, login: str, idx: int = 1):
        c = self.app.test_client()
        r = c.post(
            "/auth/login",
            json={"login": login, "senha": "SenhaForte123"},
            environ_base={"REMOTE_ADDR": f"10.253.1.{idx}"},
        )
        self.assertEqual(r.status_code, 200, r.get_data(as_text=True))
        return c

    def test_escopo_clientes_entregas_e_anti_idor(self):
        adm = self._login("adm_ct", 1)
        adm_op = self._login("adm_op_ct", 2)
        ent_alfa = self._login("ent_alfa_ct", 3)
        ent_beta = self._login("ent_beta_ct", 4)
        vend_alfa = self._login("vend_alfa_ct", 5)

        # 1. Cliente com entrega agendada na LOJA ALFA (sem loja fixa na tabela contatos -> inferido pela entrega)
        database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "09:00",
            "veiculo": "COMPASS",
            "cor": "BRANCO",
            "chassi": "9BWCT000000000001",
            "vendedor": "Vendedor Alfa CT",
            "nome": "CLIENTE AGENDADO ALFA",
            "cpfcnpj": "111.111.111-11",
            "telefone": "(21) 90001-0001",
            "email": "cli_alfa@example.com",
            "loja": "LOJA ALFA",
        }, "novo")
        id_cli_alfa = contacts_db.inserir_contato(
            nome="CLIENTE AGENDADO ALFA",
            tipo="Cliente",
            telefone="(21) 90001-0001",
            email="cli_alfa@example.com",
            preferencia="WhatsApp",
            cpfcnpj="111.111.111-11",
            loja="",
        )

        # 2. Cliente com entrega ENTREGUE na LOJA ALFA -> visível para Alfa
        database.salvar_entrega({
            "data_entrega": "2026-12-10",
            "hora_entrega": "10:00",
            "veiculo": "RENEGADE",
            "cor": "PRETO",
            "chassi": "9BWCT000000000002",
            "vendedor": "Vendedor Alfa CT",
            "nome": "CLIENTE ENTREGUE ALFA",
            "cpfcnpj": "222.222.222-22",
            "loja": "LOJA ALFA",
        }, "novo")
        eid_entregue = database.buscar_entregas(termo_busca="9BWCT000000000002")[0][0]
        self.assertTrue(database.mudar_status_entrega(eid_entregue, "entregue"))
        id_cli_entregue = contacts_db.inserir_contato(
            nome="CLIENTE ENTREGUE ALFA",
            tipo="Cliente",
            telefone="(21) 90002-0002",
            email="",
            preferencia="Ambos",
            cpfcnpj="222.222.222-22",
            loja="",
        )

        # 3. Cliente apenas com entrega CANCELADA (e sem loja manual) -> NÃO deve aparecer em Alfa nem Beta
        database.salvar_entrega({
            "data_entrega": "2026-12-11",
            "hora_entrega": "11:00",
            "veiculo": "COMMANDER",
            "cor": "CINZA",
            "chassi": "9BWCT000000000003",
            "vendedor": "Vendedor Alfa CT",
            "nome": "CLIENTE CANCELADO ALFA",
            "cpfcnpj": "333.333.333-33",
            "loja": "LOJA ALFA",
        }, "novo")
        eid_canc = database.buscar_entregas(termo_busca="9BWCT000000000003")[0][0]
        self.assertTrue(database.mudar_status_entrega(eid_canc, "cancelado"))
        id_cli_canc = contacts_db.inserir_contato(
            nome="CLIENTE CANCELADO ALFA",
            tipo="Cliente",
            telefone="(21) 90003-0003",
            email="",
            preferencia="Ambos",
            cpfcnpj="333.333.333-33",
            loja="",
        )

        # 4. Cliente cadastrado manualmente por Beta (tentando forjar tipo/loja) -> fica Cliente da LOJA BETA
        r_post_b = ent_beta.post("/contatos/api/", json={
            "nome": "CLIENTE MANUAL BETA",
            "tipo": "Vendedor",
            "telefone": "(21) 90004-0004",
            "email": "manual_beta@example.com",
            "cpfcnpj": "444.444.444-44",
            "loja": "LOJA ALFA",
        })
        self.assertEqual(r_post_b.status_code, 200)
        id_cli_beta = r_post_b.get_json()["id"]
        row_beta_db = contacts_db.buscar_contato(id_cli_beta)
        self.assertEqual(row_beta_db["tipo"], "Cliente")
        self.assertEqual(row_beta_db["loja"], "LOJA BETA")

        # 5. Cliente compartilhado com entregas em ALFA e BETA
        database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "14:00",
            "veiculo": "TORO",
            "cor": "PRATA",
            "chassi": "9BWCT000000000005",
            "vendedor": "Vendedor Alfa CT",
            "nome": "CLIENTE COMPARTILHADO",
            "cpfcnpj": "555.555.555-55",
            "loja": "LOJA ALFA",
        }, "novo")
        database.salvar_entrega({
            "data_entrega": "2026-12-14",
            "hora_entrega": "15:00",
            "veiculo": "FASTBACK",
            "cor": "AZUL",
            "chassi": "9BWCT000000000006",
            "vendedor": "Vendedor Beta CT",
            "nome": "CLIENTE COMPARTILHADO",
            "cpfcnpj": "555.555.555-55",
            "loja": "LOJA BETA",
        }, "novo")
        id_cli_comp = contacts_db.inserir_contato(
            nome="CLIENTE COMPARTILHADO",
            tipo="Cliente",
            telefone="(21) 90005-0005",
            email="",
            preferencia="Ambos",
            cpfcnpj="555.555.555-55",
            loja="",
        )

        # 6. Vendedor órfão da LOJA BETA sem conta de usuário (visível só para Beta e Admins)
        id_vend_orfao_b = contacts_db.inserir_contato(
            nome="Vendedor Temporario Beta",
            tipo="Vendedor",
            telefone="(21) 90006-0006",
            email="",
            preferencia="Ambos",
            loja="LOJA BETA",
        )

        # ── Verificação das listagens por perfil ──
        ids_alfa = {c["id"] for c in ent_alfa.get("/contatos/api/").get_json()}
        ids_beta = {c["id"] for c in ent_beta.get("/contatos/api/").get_json()}
        ids_adm = {c["id"] for c in adm.get("/contatos/api/").get_json()}
        ids_adm_op = {c["id"] for c in adm_op.get("/contatos/api/").get_json()}

        # Alfa vê apenas clientes/vendedores com vínculo na LOJA ALFA
        self.assertIn(id_cli_alfa, ids_alfa)
        self.assertIn(id_cli_entregue, ids_alfa)
        self.assertIn(id_cli_comp, ids_alfa)
        self.assertNotIn(id_cli_canc, ids_alfa)
        self.assertNotIn(id_cli_beta, ids_alfa)
        self.assertNotIn(id_vend_orfao_b, ids_alfa)

        # Nomes de vendedores de Alfa vs Beta na listagem de Alfa
        nomes_alfa = {c["nome"] for c in ent_alfa.get("/contatos/api/?tipo=Vendedor").get_json()}
        self.assertIn("Vendedor Alfa CT", nomes_alfa)
        self.assertIn("Vendedor Orfao Multi CT", nomes_alfa)  # vinculado via gerente ent_alfa_ct
        self.assertNotIn("Vendedor Beta CT", nomes_alfa)

        # Beta vê apenas clientes/vendedores da LOJA BETA
        self.assertIn(id_cli_beta, ids_beta)
        self.assertIn(id_cli_comp, ids_beta)
        self.assertIn(id_vend_orfao_b, ids_beta)
        self.assertNotIn(id_cli_alfa, ids_beta)
        self.assertNotIn(id_cli_entregue, ids_beta)
        self.assertNotIn(id_cli_canc, ids_beta)

        # Admin / Admin-Operacional vêem todos e podem filtrar por loja
        for cid in (id_cli_alfa, id_cli_entregue, id_cli_canc, id_cli_beta, id_cli_comp, id_vend_orfao_b):
            self.assertIn(cid, ids_adm)
            self.assertIn(cid, ids_adm_op)

        ids_adm_filtro_beta = {c["id"] for c in adm.get("/contatos/api/?loja=LOJA+BETA").get_json()}
        self.assertIn(id_cli_beta, ids_adm_filtro_beta)
        self.assertIn(id_cli_comp, ids_adm_filtro_beta)
        self.assertNotIn(id_cli_alfa, ids_adm_filtro_beta)

        # ── Anti-IDOR em GET / PUT / DELETE / criar-usuario ──
        self.assertEqual(ent_alfa.get(f"/contatos/api/{id_cli_beta}").status_code, 403)
        self.assertEqual(
            ent_alfa.put(f"/contatos/api/{id_cli_beta}", json={"nome": "HACK"}).status_code,
            403,
        )
        self.assertEqual(ent_alfa.delete(f"/contatos/api/{id_cli_beta}").status_code, 403)
        self.assertEqual(
            ent_alfa.post(
                f"/contatos/api/{id_vend_orfao_b}/criar-usuario",
                json={"login": "inv", "senha": "Senha1234"},
            ).status_code,
            403,
        )

        # Contato compartilhado (ALFA + BETA): Beta recebe 409 Conflict ao tentar excluir; Admin consegue excluir
        r_del_comp_b = ent_beta.delete(f"/contatos/api/{id_cli_comp}")
        self.assertEqual(r_del_comp_b.status_code, 409)
        self.assertFalse(r_del_comp_b.get_json()["ok"])
        self.assertEqual(adm.delete(f"/contatos/api/{id_cli_comp}").status_code, 200)

        # Exclusão permitida apenas de contato exclusivo da própria loja
        self.assertEqual(ent_beta.delete(f"/contatos/api/{id_cli_beta}").status_code, 200)

        # ── Autocomplete /contatos/api/buscar respeita escopo de loja (inclusive usuários) ──
        # Cria usuário Entrega Técnica em BETA que não está na tabela contatos para testar autocomplete de usuarios
        res_b_cli = ent_alfa.get("/contatos/api/buscar?q=MANUAL").get_json()
        self.assertEqual(res_b_cli, [])  # já excluído e era Beta
        res_alfa_vend = vend_alfa.get("/contatos/api/buscar?q=Entregador").get_json()
        nomes_auto_v = {x["nome"] for x in res_alfa_vend}
        self.assertIn("Entregador Alfa CT", nomes_auto_v)
        self.assertNotIn("Entregador Beta CT", nomes_auto_v)

        res_adm_auto = adm.get("/contatos/api/buscar?q=Entregador").get_json()
        nomes_auto_adm = {x["nome"] for x in res_adm_auto}
        self.assertIn("Entregador Alfa CT", nomes_auto_adm)
        self.assertIn("Entregador Beta CT", nomes_auto_adm)

        # UI /contatos/ renderiza filtro de loja para admin e badge de loja para entrega-tecnica
        html_adm = adm.get("/contatos/").get_data(as_text=True)
        self.assertIn('x-model="lojaFiltro"', html_adm)
        self.assertIn("<th>Loja(s)</th>", html_adm)
        html_ent = ent_alfa.get("/contatos/").get_data(as_text=True)
        self.assertIn("LOJA ALFA", html_ent)
        self.assertNotIn('x-model="lojaFiltro"', html_ent)

    def test_sincronizar_contato_preserva_cpfcnpj_e_endereco_sem_inversao(self):
        # Regressão: atualização via _sincronizar_contato não pode inverter cpfcnpj/endereco
        _sincronizar_contato({
            "nome": "CLIENTE SYNC REGRESSAO",
            "cpfcnpj": "777.888.999-00",
            "telefone": "(21) 97777-0000",
            "email": "sync@example.com",
            "endereco": "Av. das Americas, 100",
            "cep": "22640-100",
            "cidade": "Rio de Janeiro",
            "estado": "RJ",
            "loja": "LOJA ALFA",
        })
        # Segunda chamada atualiza campo mantendo cpfcnpj e endereco nos campos corretos
        _sincronizar_contato({
            "nome": "CLIENTE SYNC REGRESSAO",
            "cpfcnpj": "777.888.999-00",
            "telefone": "(21) 97777-1111",
            "email": "sync@example.com",
            "endereco": "Av. das Americas, 200",
            "cep": "22640-100",
            "cidade": "Rio de Janeiro",
            "estado": "RJ",
            "loja": "LOJA ALFA",
        })
        enc = contacts_db.listar_contatos(tipo="Cliente", termo="CLIENTE SYNC REGRESSAO")
        self.assertEqual(len(enc), 1)
        c = enc[0]
        self.assertEqual(c["cpfcnpj"], "777.888.999-00")
        self.assertEqual(c["endereco"], "Av. das Americas, 200")
        self.assertEqual(c["cep"], "22640-100")
        self.assertEqual(c["cidade"], "Rio de Janeiro")
        self.assertEqual(c["estado"], "RJ")
        self.assertEqual(c["loja"], "LOJA ALFA")
