import io
import json
import os
import unittest
from unittest.mock import Mock, patch

from pharmaleads.config import ErroPharmaLeads
from pharmaleads.whatsapp_check import EvolutionApi, escolher_provedor, rows_for_check, run


class TestWhatsappCheck(unittest.TestCase):
    def test_evolution_url_validation(self):
        with self.assertRaises(ErroPharmaLeads):
            EvolutionApi('http://remote.example.com', 'inst', 'key')
        with self.assertRaises(ErroPharmaLeads):
            EvolutionApi('https://user:pass@evo.example.com', 'inst', 'key')
        local = EvolutionApi('http://127.0.0.1:8080', 'pharma', 'key-local')
        self.assertEqual(local.base_url, 'http://127.0.0.1:8080')
        remote = EvolutionApi('https://evo.example.com/', 'pharma', 'key-rem')
        self.assertEqual(remote.base_url, 'https://evo.example.com')

    def test_evolution_check_batch_and_run_persists_metodo(self):
        evo = EvolutionApi('http://127.0.0.1:8080', 'pharma', 'apikey-1')
        evo.opener = Mock()
        resp = io.BytesIO(json.dumps([
            {'number': '5541999998888', 'exists': True, 'jid': '5541999998888@s.whatsapp.net'},
            {'number': '554133334444', 'exists': False, 'jid': ''},
        ]).encode())
        resp.status = 200
        evo.opener.open.return_value = resp
        db = Mock()
        db._requisicao.return_value = [{'chave': 'k1'}]
        rows = [
            {'chave': 'k1', 'telefone': '41999998888', 'telefone_normalizado': '5541999998888',
             'dados_brutos': {}, 'whatsapp_verificacao': None},
            {'chave': 'k2', 'telefone': '4133334444', 'telefone_normalizado': '554133334444',
             'dados_brutos': {}, 'whatsapp_verificacao': None},
        ]
        res = run(db, evo, rows, limit=10, delay=0)
        self.assertEqual(res['consultados'], 2)
        self.assertEqual(res['confirmados'], 1)
        self.assertEqual(res['indisponiveis'], 1)
        self.assertEqual(res['gravados'], 2)
        patch_payload = db._requisicao.call_args_list[0].args[2]['whatsapp_verificacao']
        self.assertEqual(patch_payload['metodo'], 'evolution')
        self.assertEqual(patch_payload['estado'], 'confirmado')

    def test_rows_for_check_paginates_by_cursor_beyond_500(self):
        db = Mock()
        page1 = [{'chave': f'a-{i:03d}', 'telefone': '41999998888', 'telefone_normalizado': '5541999998888',
                  'dados_brutos': {}, 'whatsapp_verificacao': None} for i in range(250)]
        page2 = [{'chave': f'b-{i:03d}', 'telefone': '41999998888', 'telefone_normalizado': '5541999998888',
                  'dados_brutos': {}, 'whatsapp_verificacao': None} for i in range(250)]
        page3 = [{'chave': 'c-001', 'telefone': '41999998888', 'telefone_normalizado': '5541999998888',
                  'dados_brutos': {}, 'whatsapp_verificacao': None}]
        pages = [page1, page2, page3, []]
        seen_cursors = []

        def fake_req(parametros=None, **_):
            seen_cursors.append(parametros.get('chave'))
            return pages.pop(0)

        db._requisicao.side_effect = fake_req
        picked = list(rows_for_check(db, limit=600, only_mobile=True))
        self.assertEqual(len(picked), 501)
        self.assertEqual(db._requisicao.call_args_list[0].kwargs['parametros']['celular'], 'eq.1')
        self.assertEqual(seen_cursors, [None, 'gt.a-249', 'gt.b-249', 'gt.c-001'])

    def test_escolher_provedor_auto_prefers_evolution_when_configured(self):
        with patch.dict(os.environ, {
            'PHARMALEADS_EVOLUTION_URL': 'http://127.0.0.1:8080',
            'PHARMALEADS_EVOLUTION_INSTANCE': 'pharma',
            'PHARMALEADS_EVOLUTION_APIKEY': 'key',
        }, clear=True):
            self.assertIsInstance(escolher_provedor('auto'), EvolutionApi)


if __name__ == '__main__':
    unittest.main()
