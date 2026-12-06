import http.client
import io
import json
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

from pharmaleads.supabase import Supabase
from pharmaleads.config import ErroPharmaLeads


class TestTransporte(unittest.TestCase):
    def setUp(self):
        self.cliente = Supabase('https://zofekhywrxlgziqcfeml.supabase.co', 'sb_secret_fake')
        self.cliente.opener = Mock()

    def test_paginacao_respeita_limite_menor_do_servidor(self):
        paginas = [[{'chave': 'a'}], [{'chave': 'b'}], []]
        self.cliente.opener.open.side_effect = [io.BytesIO(json.dumps(p).encode()) for p in paginas]
        self.assertEqual(len(list(self.cliente.listar())), 2)
        chamadas = self.cliente.opener.open.call_args_list
        self.assertEqual([parse_qs(urlsplit(c.args[0].full_url).query)['offset'][0]
                          for c in chamadas], ['0', '1', '2'])

    def test_listar_chave_avanca_cursor_sem_offset(self):
        paginas = [[{'chave': 'a'}, {'chave': 'b'}], [{'chave': 'c'}], []]
        self.cliente.opener.open.side_effect = [io.BytesIO(json.dumps(p).encode()) for p in paginas]
        lidos = list(self.cliente.listar_chave(colunas='chave'))
        self.assertEqual([r['chave'] for r in lidos], ['a', 'b', 'c'])
        chamadas = self.cliente.opener.open.call_args_list
        queries = [parse_qs(urlsplit(c.args[0].full_url).query) for c in chamadas]
        self.assertNotIn('offset', queries[0])
        self.assertEqual(queries[1]['chave'], ['gt.b'])
        self.assertEqual(queries[2]['chave'], ['gt.c'])

    def test_salvar_fatia_consulta_de_existentes_em_blocos_de_40(self):
        registros = [{'chave': f'k-{i:02d}', 'nome': f'F {i}', 'dados_brutos': {}} for i in range(45)]
        self.cliente.opener.open.side_effect = [
            io.BytesIO(b'[]'),
            io.BytesIO(b'[]'),
            io.BytesIO(json.dumps([{'chave': r['chave']} for r in registros]).encode()),
            io.BytesIO(b''),
        ]
        self.assertEqual(self.cliente.salvar(registros), 45)
        chamadas = self.cliente.opener.open.call_args_list
        self.assertEqual(chamadas[0].args[0].method, 'GET')
        self.assertEqual(chamadas[1].args[0].method, 'GET')
        q1 = parse_qs(urlsplit(chamadas[0].args[0].full_url).query)['chave'][0]
        q2 = parse_qs(urlsplit(chamadas[1].args[0].full_url).query)['chave'][0]
        self.assertIn('"k-00"', q1)
        self.assertIn('"k-39"', q1)
        self.assertNotIn('"k-40"', q1)
        self.assertIn('"k-40"', q2)
        self.assertIn('"k-44"', q2)

    def test_upsert_restrito_a_tabela_com_chave_e_json(self):
        self.cliente.opener.open.side_effect = [io.BytesIO(b'[]'), io.BytesIO(b'[{"chave":"1"}]'), io.BytesIO(b'')]
        self.cliente.adicionar_emails = Mock(return_value=True)
        self.cliente.salvar([{'chave': '1', 'emails': 'contato@farmacia.com.br',
                             'dados_brutos': {'title': 'Farmácia'}}])
        req = self.cliente.opener.open.call_args.args[0]
        self.assertEqual(urlsplit(req.full_url).path, '/rest/v1/pharmaleads')
        self.assertEqual(parse_qs(urlsplit(req.full_url).query), {'on_conflict': ['chave']})
        self.assertEqual(req.method, 'POST')
        self.assertIsInstance(json.loads(req.data)[0]['dados_brutos'], dict)
        self.assertNotIn('Authorization', req.headers)  # sb_secret não é JWT
        primeira = self.cliente.opener.open.call_args_list[1].args[0]
        self.assertEqual(json.loads(primeira.data)[0]['emails'], 'contato@farmacia.com.br')
        self.assertIn('resolution=ignore-duplicates', primeira.headers['Prefer'])
        self.assertEqual(self.cliente.ultimo_novos, 1)

    def test_coleta_sem_email_insere_lead(self):
        self.cliente.opener.open.side_effect = [
            io.BytesIO(b'[]'), io.BytesIO(b'[{"chave":"1"}]'), io.BytesIO(b'')]
        self.cliente.adicionar_emails = Mock()
        self.assertEqual(self.cliente.salvar([{'chave': '1', 'nome': 'Farmácia'}]), 1)
        self.assertEqual(self.cliente.ultimo_novos, 1)
        insercao, atualizacao = [chamada.args[0] for chamada in self.cliente.opener.open.call_args_list[1:]]
        self.assertEqual(json.loads(insercao.data)[0]['emails'], '')
        self.assertNotIn('emails', json.loads(atualizacao.data)[0])
        self.cliente.adicionar_emails.assert_not_called()

    def test_recoleta_nao_consulta_cada_email_nem_apaga_cnpj(self):
        antigo = {'chave': '1', 'emails': 'contato@farmacia.com.br',
                  'primeira_coleta': '2026-01-01T00:00:00Z',
                  'telefone': '41990000000', 'celular': 1, 'site': 'https://farmacia.com.br',
                  'dados_brutos': {'cnpj': '11222333000181', 'cnpj_origem': 'https://farmacia.com.br'}}
        self.cliente.opener.open.side_effect = [
            io.BytesIO(json.dumps([antigo]).encode()), io.BytesIO(b'[]'), io.BytesIO(b'')]
        self.cliente.adicionar_emails = Mock()
        registro = {'chave': '1', 'emails': '', 'telefone': '', 'celular': 0, 'site': '',
                    'primeira_coleta': '2026-11-11T00:00:00Z', 'dados_brutos': {'title': 'Farmácia'}}
        self.assertEqual(self.cliente.salvar([registro]), 1)
        self.assertEqual(self.cliente.ultimo_novos, 0)
        self.cliente.adicionar_emails.assert_not_called()
        self.assertEqual(registro['dados_brutos']['cnpj'], '11222333000181')
        self.assertEqual(registro['primeira_coleta'], '2026-01-01T00:00:00Z')
        atualizacao = json.loads(self.cliente.opener.open.call_args.args[0].data)[0]
        self.assertEqual(atualizacao['telefone'], antigo['telefone'])
        self.assertEqual(atualizacao['celular'], antigo['celular'])
        self.assertEqual(atualizacao['site'], antigo['site'])
        self.assertNotIn('emails', atualizacao)

    def test_nao_grava_enderecos_reservados_ou_placeholders(self):
        self.assertFalse(self.cliente.adicionar_emails(
            '1', 'nome@example.com; sememail@farmacia.com.br; nome@dominio.invalid',
        ))
        self.cliente.opener.open.assert_not_called()

    def test_acrescenta_emails_sem_perder_alteracao_concorrente(self):
        self.cliente.opener.open.side_effect = [
            io.BytesIO(b'[{"emails":"original@farmacia.com.br"}]'), io.BytesIO(b'[]'),
            io.BytesIO(b'[{"emails":"original@farmacia.com.br, concorrente@farmacia.com.br"}]'),
            io.BytesIO(b'[{"chave":"1"}]'),
        ]
        self.assertTrue(self.cliente.adicionar_emails('1', 'ORIGINAL@farmacia.com.br, novo@farmacia.com.br'))
        request = self.cliente.opener.open.call_args.args[0]
        self.assertEqual(request.method, 'PATCH')
        self.assertEqual(json.loads(request.data), {
            'emails': 'original@farmacia.com.br, concorrente@farmacia.com.br, novo@farmacia.com.br',
        })
        filtros = parse_qs(urlsplit(request.full_url).query)
        self.assertEqual(filtros['chave'], ['eq.1'])
        self.assertEqual(filtros['emails'], ['eq.original@farmacia.com.br, concorrente@farmacia.com.br'])

    def test_falha_http_nao_vaza_chave_ou_resposta(self):
        erro = HTTPError('url', 401, 'sb_secret_fake', {}, io.BytesIO(b'dados privados'))
        self.cliente.opener.open.side_effect = erro
        with self.assertRaises(ErroPharmaLeads) as resultado:
            self.cliente.verificar(['chave'])
        self.assertIn('401', str(resultado.exception))
        self.assertNotIn('sb_secret_fake', str(resultado.exception))
        self.assertNotIn('dados privados', str(resultado.exception))

    def test_repete_requisicao_em_incomplete_read(self):
        self.cliente.opener.open.side_effect = [
            http.client.IncompleteRead(b'parcial'),
            io.BytesIO(b'[{"chave":"ok"}]'),
        ]
        self.assertEqual(self.cliente._requisicao(), [{'chave': 'ok'}])
        self.assertEqual(self.cliente.opener.open.call_count, 2)

    def test_chave_publica_e_url_insegura_sao_rejeitadas(self):
        with self.assertRaises(ErroPharmaLeads):
            Supabase('https://zofekhywrxlgziqcfeml.supabase.co', 'sb_publishable_fake')
        with self.assertRaises(ErroPharmaLeads):
            Supabase('http://teste.supabase.co', 'sb_secret_fake')


class TestLoginJWT(unittest.TestCase):
    def setUp(self):
        self.uid = '677ed1e4-3e73-4f2c-951f-e77386f305da'
        self.cliente = Supabase('https://zofekhywrxlgziqcfeml.supabase.co', publica='sb_publishable_fake',
            email='user@example.test', senha='senha-privada', uid=self.uid)
        self.cliente.opener = Mock()

    def sessao(self, token='jwt1', refresh='refresh1', uid=None):
        return io.BytesIO(json.dumps({'access_token': token, 'refresh_token': refresh,
            'expires_in': 3600, 'user': {'id': uid or self.uid}}).encode())

    def test_login_envia_jwt_para_tabela_sem_enviar_senha(self):
        self.cliente.opener.open.side_effect = [self.sessao(), io.BytesIO(b'[]')]
        self.cliente.verificar(['chave'])
        login, tabela = [c.args[0] for c in self.cliente.opener.open.call_args_list]
        self.assertEqual(urlsplit(login.full_url).path, '/auth/v1/token')
        self.assertEqual(parse_qs(urlsplit(login.full_url).query), {'grant_type': ['password']})
        self.assertEqual(json.loads(login.data)['password'], 'senha-privada')
        self.assertEqual(tabela.headers['Authorization'], 'Bearer jwt1')
        self.assertEqual(tabela.headers['Apikey'], 'sb_publishable_fake')
        self.assertIsNone(tabela.data)

    def test_renova_token_antes_do_upsert(self):
        self.cliente.opener.open.side_effect = [self.sessao(), io.BytesIO(b'[]'),
            self.sessao('jwt2', 'refresh2'), io.BytesIO(b'[]'), io.BytesIO(b'[{"chave":"1"}]'), io.BytesIO(b'')]
        self.cliente.verificar(['chave'])
        self.cliente.expira = 0
        self.cliente.adicionar_emails = Mock(return_value=True)
        self.cliente.salvar([{'chave': '1', 'emails': 'contato@farmacia.com.br'}])
        chamadas = [c.args[0] for c in self.cliente.opener.open.call_args_list]
        self.assertEqual(parse_qs(urlsplit(chamadas[2].full_url).query), {'grant_type': ['refresh_token']})
        self.assertEqual(json.loads(chamadas[2].data), {'refresh_token': 'refresh1'})
        self.assertEqual(chamadas[3].headers['Authorization'], 'Bearer jwt2')
        self.assertEqual(self.cliente.refresh_token, 'refresh2')

    def test_uid_diferente_interrompe_antes_de_consultar_tabela(self):
        self.cliente.opener.open.return_value = self.sessao(uid='outro-uid')
        with self.assertRaisesRegex(ErroPharmaLeads, 'outro UID'):
            self.cliente.verificar(['chave'])
        self.assertEqual(self.cliente.opener.open.call_count, 1)

    def test_login_recusado_nao_expoe_senha(self):
        self.cliente.opener.open.side_effect = HTTPError('url', 400, 'senha-privada', {}, io.BytesIO(b'privado'))
        with self.assertRaises(ErroPharmaLeads) as erro:
            self.cliente.verificar(['chave'])
        self.assertNotIn('senha-privada', str(erro.exception))
        self.assertNotIn('privado', str(erro.exception))
        self.assertIn('400', str(erro.exception))
