import io
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pharmaleads.config import ErroPharmaLeads
from pharmaleads.whatsapp_check import EvolutionApi, escolher_provedor, rows_for_check, run, candidates, pending_candidates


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
            return pages.pop(0) if pages else []

        db._requisicao.side_effect = fake_req
        picked = list(rows_for_check(db, limit=600, only_mobile=True))
        self.assertEqual(len(picked), 501)
        self.assertEqual(db._requisicao.call_args_list[0].kwargs['parametros']['celular'], 'eq.1')
        self.assertEqual(seen_cursors, [None, 'gt.a-249', 'gt.b-249', 'gt.c-001', None])

    def test_escolher_provedor_auto_prefers_evolution_when_configured(self):
        with patch.dict(os.environ, {
            'PHARMALEADS_EVOLUTION_URL': 'http://127.0.0.1:8080',
            'PHARMALEADS_EVOLUTION_INSTANCE': 'pharma',
            'PHARMALEADS_EVOLUTION_APIKEY': 'key',
        }, clear=True):
            self.assertIsInstance(escolher_provedor('auto'), EvolutionApi)

    def lead(self, **changes):
        return {'chave': 'one', 'telefone': '41999998888', 'telefone_normalizado': '5541999998888',
                'site': 'https://farmacia.example', 'dados_brutos': {}, 'whatsapp_verificacao': None, **changes}

    def test_tries_alternative_after_public_number_is_negative(self):
        row = self.lead(dados_brutos={'enriquecimento_site': {'whatsapp_link': 'https://wa.me/554133334444'}})
        db = Mock()
        db._requisicao.return_value = [{'chave': 'one'}]
        provider = SimpleNamespace(metodo='zapi', check=Mock(side_effect=[False, True]))
        result = run(db, provider, [row], delay=0)
        self.assertEqual(result['consultados'], 2)
        self.assertEqual(result['confirmados'], 1)
        payload = db._requisicao.call_args.args[2]
        self.assertEqual(payload['whatsapp_verificacao']['numero'], '5541999998888')
        self.assertEqual(len(payload['dados_brutos']['whatsapp_consultas']), 2)
        self.assertIn('dados_brutos', db._requisicao.call_args.args[1])

    def test_new_number_is_checked_after_recent_negative(self):
        previous = {'numero': '554133334444', 'estado': 'indisponivel',
                    'verificado_em': datetime.now(timezone.utc).isoformat()}
        row = self.lead(whatsapp_verificacao=previous)
        self.assertEqual([item['numero'] for item in pending_candidates(row)], ['5541999998888'])
        row['whatsapp_verificacao']['estado'] = 'confirmado'
        self.assertEqual(pending_candidates(row), [])

    def test_retry_window_preserves_manual_and_rechecks_old_automatic(self):
        now = datetime.now(timezone.utc)
        verification = {'numero': '5541999998888', 'estado': 'indisponivel', 'verificado_em': now.isoformat()}
        row = self.lead(whatsapp_verificacao=verification)
        self.assertEqual(pending_candidates(row), [])
        verification['verificado_em'] = (now - timedelta(days=31)).isoformat()
        self.assertEqual(len(pending_candidates(row)), 1)
        verification.update(estado='confirmado', metodo='zapi', verificado_em=(now - timedelta(days=91)).isoformat())
        self.assertEqual(len(pending_candidates(row)), 1)
        verification.pop('metodo')
        self.assertEqual(pending_candidates(row), [])

    def test_failure_records_inconclusive_and_keeps_status(self):
        db = Mock()
        db._requisicao.return_value = [{'chave': 'one'}]
        provider = SimpleNamespace(metodo='zapi', check=Mock(side_effect=RuntimeError('provider token')))
        result = run(db, provider, [self.lead()], delay=0)
        payload = db._requisicao.call_args.args[2]
        self.assertNotIn('whatsapp_verificacao', payload)
        attempt = payload['dados_brutos']['whatsapp_consultas'][0]
        self.assertEqual(attempt['estado'], 'inconclusivo')
        self.assertNotIn('token', json.dumps(payload))
        self.assertEqual(result['inconclusivos'], 1)
        row = self.lead(dados_brutos=payload['dados_brutos'])
        self.assertEqual(pending_candidates(row), [])

    def test_shared_number_is_queried_once_and_conflict_is_respected(self):
        db = Mock()
        db._requisicao.side_effect = [[{'chave': 'one'}], []]
        provider = SimpleNamespace(metodo='zapi', check=Mock(return_value=True))
        result = run(db, provider, [self.lead(), self.lead(chave='two')], delay=0)
        self.assertEqual(provider.check.call_count, 1)
        self.assertEqual(result['gravados'], 1)
        self.assertEqual(result['conflitos'], 1)

    def test_collects_multiple_site_links_without_using_generated_links(self):
        row = self.lead(whatsapp_link='https://wa.me/554122223333', dados_brutos={
            'enriquecimento_site': {'whatsapp_link': 'https://wa.me/554133334444',
              'whatsapp_links': ['https://wa.me/554133334444', 'https://api.whatsapp.com/send?phone=554144445555']}})
        self.assertEqual([item['numero'] for item in candidates(row)],
                         ['554133334444', '554144445555', '5541999998888'])

    def test_enrichment_visits_contact_page_for_more_candidates(self):
        from pharmaleads.enriquecedor import _coletar_estatico
        homepage = '<a href="https://wa.me/554133334444">WhatsApp</a><a href="/contato">Contato</a> contato@farmacia.example'
        contact = '<a href="https://wa.me/5541999998888">WhatsApp filial</a>'
        with patch('pharmaleads.buscar_emails_sites.baixar', side_effect=[
            ('https://farmacia.example', homepage), ('https://farmacia.example/contato', contact)]):
            found = _coletar_estatico(self.lead())
        self.assertEqual(len(found.whatsapp_links), 2)

    def test_scheduled_check_respects_switch_and_runs_bounded_batch(self):
        from pharmaleads.whatsapp_check import run_configured_check
        with patch.dict(os.environ, {}, clear=True), patch('pharmaleads.whatsapp_check.Supabase') as db:
            self.assertIsNone(run_configured_check())
            db.assert_not_called()
        with patch.dict(os.environ, {'PHARMALEADS_WHATSAPP_CHECK_ENABLED': 'true'}, clear=True), \
             patch('pharmaleads.whatsapp_check.Supabase') as db, \
             patch('pharmaleads.whatsapp_check.escolher_provedor') as provider, \
             patch('pharmaleads.whatsapp_check.rows_for_check', return_value=[]) as rows, \
             patch('pharmaleads.whatsapp_check.run', return_value={'gravados': 0}) as execute:
            db.return_value.modo_usuario = True
            self.assertEqual(run_configured_check(), {'gravados': 0})
            self.assertEqual(rows.call_args.args, (db.return_value, 500))
            self.assertIsInstance(rows.call_args.kwargs["deadline"], float)
            execute.assert_called_once_with(db.return_value, provider.return_value, [], limit=500, seconds=120)


if __name__ == '__main__':
    unittest.main()
