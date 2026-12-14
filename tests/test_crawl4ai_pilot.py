import asyncio
import copy
import json
import socket
import threading
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from pharmaleads.crawl4ai_sites import collect_pipeline, extract_contact
from pharmaleads.enriquecedor import ContatoSite
from pharmaleads.config import ErroPharmaLeads
from pharmaleads.enriquecer_carteira import PilotStore, contact_sets, now, run_pilot, select_sites, summarize
from pharmaleads.render_service import validar_entrada
from pharmaleads.site_transport import fetch_public, guard_context, public_address
from pharmaleads.supabase import Supabase


class TestPilot(unittest.TestCase):
    def test_selection_is_unique_per_domain_stable_and_prioritizes_missing_contacts(self):
        rows = [
            {'chave': 'b', 'site': 'https://www.farmacia.com.br', 'emails': 'contato@farmacia.com.br'},
            {'chave': 'a', 'site': 'https://farmacia.com.br/unidades', 'emails': ''},
            {'chave': 'c', 'site': 'https://outra.com.br', 'emails': ''},
            {'chave': 'd', 'site': 'http://127.0.0.1', 'emails': ''},
            {'chave': 'e', 'site': 'https://instagram.com/farmacia', 'emails': ''},
        ]
        selected = select_sites(rows)
        self.assertEqual(selected, select_sites(list(reversed(rows))))
        self.assertEqual(len(selected), 2)
        self.assertEqual(next(row['lead_key'] for row in selected if row['domain'] == 'farmacia.com.br'), 'a')

    def test_extraction_keeps_evidence_and_only_relevant_internal_links(self):
        contact, candidates, evidence = extract_contact('k', 'https://farmacia.com.br/', '''
            <a href="mailto:contato@farmacia.com.br">Email</a>
            <a href="https://wa.me/5511988887777">WhatsApp</a>
            <a href="/contato#footer">Contato</a><a href="https://evil.test/contato">Outro</a>
            <a href="javascript:alert(1)">Fale</a>
        ''')
        self.assertEqual(contact.emails, ('contato@farmacia.com.br',))
        self.assertEqual(len(contact.whatsapp_links), 1)
        self.assertEqual(candidates, ['https://farmacia.com.br/contato'])
        self.assertTrue(all(item['url'] == 'https://farmacia.com.br/' for item in evidence))

    def test_metrics_use_existing_baseline_and_normalized_whatsapp_numbers(self):
        item = {'state': 'done', 'baseline': {'emails': ['antigo@farmacia.com.br'],
                  'whatsapp_links': ['https://wa.me/5511988887777']}, 'results': {
            'legacy': {'ok': True, 'emails': ['ANTIGO@farmacia.com.br', 'novo@farmacia.com.br'],
                       'whatsapp_links': ['https://api.whatsapp.com/send?phone=5511988887777'], 'seconds': 2},
            'crawl4ai': {'ok': True, 'emails': ['novo@farmacia.com.br', 'outro@farmacia.com.br'],
                         'whatsapp_links': ['https://wa.me/5511977776666'], 'seconds': 5},
        }}
        result = summarize([item])
        self.assertEqual(result['engines']['legacy']['new_emails'], 1)
        self.assertEqual(result['engines']['legacy']['new_whatsapp'], 0)
        self.assertEqual(result['crawl_exclusive_emails'], 1)
        self.assertEqual(result['crawl_exclusive_whatsapp'], 1)
        self.assertEqual(result['paired_sites'], 1)

    def test_pilot_input_is_bounded_and_does_not_accept_external_sites(self):
        pilot_id = str(uuid4())
        entry = validar_entrada({'modo': 'piloto_sites', 'limite': 200, 'pilot_id': pilot_id,
                                  'locais': 'http://127.0.0.1'})
        self.assertNotIn('locais', entry)
        for size in (0, 201, True):
            with self.assertRaises(ErroPharmaLeads):
                validar_entrada({'modo': 'piloto_sites', 'limite': size, 'pilot_id': pilot_id})

    def test_claim_does_not_steal_active_lease(self):
        client = Mock()
        store = PilotStore(client)
        row = {'state': 'running', 'lease_until': (now() + timedelta(minutes=1)).isoformat()}
        self.assertIsNone(store.claim(row))
        client._requisicao.assert_not_called()

    def test_checkpoint_reader_does_not_assume_server_page_size(self):
        store = PilotStore(Mock())
        with patch.object(store, 'request', side_effect=[
                [{'ordinal': 0}, {'ordinal': 1}], [{'ordinal': 2}], []]) as request:
            self.assertEqual(len(store.items(str(uuid4()))), 3)
        self.assertEqual(request.call_args_list[1].kwargs['filters']['ordinal'], 'gt.1')

    def test_extra_database_resources_are_rejected_before_authentication(self):
        db = object.__new__(Supabase)
        with self.assertRaises(ErroPharmaLeads):
            db._requisicao(recurso='other_project_table')

    @patch('pharmaleads.enriquecer_carteira.execute_site')
    def test_resume_keeps_finished_engine_and_never_writes_leads(self, execute):
        row = {'domain': 'farmacia.com.br', 'site': 'https://farmacia.com.br', 'lead_key': 'k',
               'ordinal': 0, 'state': 'running', 'baseline': {},
               'results': {'legacy': {'ok': True, 'emails': []}}, 'lease_token': 'token'}
        store = Mock()
        store.prepare.return_value = {}
        store.items.return_value = [row]
        store.claim.side_effect = lambda item: copy.deepcopy(item)
        execute.return_value = {'ok': True, 'emails': ['novo@farmacia.com.br']}
        self.assertEqual(run_pilot({'pilot_id': str(uuid4()), 'limite': 1}, Mock(), threading.Event(), store), 0)
        self.assertEqual(execute.call_count, 1)
        self.assertEqual(execute.call_args.args, ({'chave': 'k', 'site': row['site']}, 'crawl4ai'))
        self.assertEqual(store.finish.call_args.args[1], 'completed')
        store.client.salvar.assert_not_called()

    @patch('pharmaleads.enriquecer_carteira.execute_site')
    def test_completed_pilot_reuses_report_without_visiting_sites(self, execute):
        store = Mock()
        store.prepare.return_value = {'state': 'completed', 'summary': {'sites_done': 1, 'wall_seconds': 50}}
        self.assertEqual(run_pilot({'pilot_id': str(uuid4()), 'limite': 1}, Mock(), threading.Event(), store), 0)
        execute.assert_not_called()
        store.finish.assert_not_called()

    @patch('pharmaleads.enriquecer_carteira.execute_site')
    def test_cancel_releases_item_without_claiming_engine_finished(self, execute):
        stop = threading.Event()
        row = {'domain': 'farmacia.com.br', 'site': 'https://farmacia.com.br', 'lead_key': 'k',
               'ordinal': 0, 'state': 'pending', 'baseline': {}, 'results': {}, 'lease_token': 'token'}
        store = Mock()
        store.prepare.return_value = {}
        store.items.return_value = [row]
        store.claim.side_effect = lambda item: copy.deepcopy(item)
        def cancel(*args, **kwargs):
            stop.set()
            return {'erro': 'Cancelled'}
        execute.side_effect = cancel
        self.assertEqual(run_pilot({'pilot_id': str(uuid4()), 'limite': 1}, Mock(), stop, store), 1)
        self.assertTrue(store.save.call_args.kwargs['release'])
        self.assertFalse(store.save.call_args.kwargs['done'])
        self.assertEqual(row['results'], {})


class TestSiteTransport(unittest.TestCase):
    def test_mixed_dns_is_denied_before_connection(self):
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443)) for ip in ('8.8.8.8', '127.0.0.1')]
        with patch('pharmaleads.site_transport.socket.getaddrinfo', return_value=addresses), \
             patch('pharmaleads.site_transport.socket.create_connection') as connect:
            with self.assertRaises(ValueError):
                fetch_public('https://farmacia.com.br')
            connect.assert_not_called()

    def test_connection_uses_pinned_ip_and_original_tls_hostname(self):
        response = Mock(status=200)
        response.read.return_value = b'hello'
        response.getheaders.return_value = [('Content-Type', 'text/html'), ('Set-Cookie', 'secret')]
        connection = Mock()
        connection.getresponse.return_value = response
        with patch('pharmaleads.site_transport.public_address', return_value=('farmacia.com.br', 443, '8.8.8.8')), \
             patch('pharmaleads.site_transport.socket.create_connection') as connect, \
             patch('pharmaleads.site_transport.ssl.create_default_context') as tls, \
             patch('pharmaleads.site_transport.http.client.HTTPConnection', return_value=connection):
            status, headers, body = fetch_public('https://farmacia.com.br/contato')
        connect.assert_called_once_with(('8.8.8.8', 443), timeout=5)
        self.assertEqual(tls.return_value.wrap_socket.call_args.kwargs['server_hostname'], 'farmacia.com.br')
        self.assertNotIn('set-cookie', headers)
        self.assertEqual((status, body), (200, b'hello'))

    def test_browser_cannot_post_or_open_websocket(self):
        context = SimpleNamespace(route=AsyncMock(), route_web_socket=AsyncMock(), add_init_script=AsyncMock())
        asyncio.run(guard_context(None, context))
        intercept = context.route.call_args.args[1]
        route = SimpleNamespace(request=SimpleNamespace(method='POST', resource_type='fetch'), abort=AsyncMock())
        asyncio.run(intercept(route))
        route.abort.assert_awaited_once()
        websocket = SimpleNamespace(close=AsyncMock())
        asyncio.run(context.route_web_socket.call_args.args[1](websocket))
        websocket.close.assert_awaited_once()


class TestCrawlPipeline(unittest.IsolatedAsyncioTestCase):
    async def test_partial_http_contact_is_preserved_and_browser_fills_missing_field(self):
        contact = ContatoSite('k', ('contato@farmacia.com.br',), '', {})
        with patch('pharmaleads.crawl4ai_sites._coletar_estatico', return_value=contact), \
             patch('pharmaleads.crawl4ai_sites.collect', new_callable=AsyncMock,
                   return_value={'ok': True, 'emails': [], 'whatsapp_links': ['https://wa.me/5511988887777']}) as browser:
            result = await collect_pipeline({'chave': 'k', 'site': 'https://farmacia.com.br'})
        browser.assert_awaited_once()
        self.assertEqual(result['emails'], ['contato@farmacia.com.br'])
        self.assertEqual(result['whatsapp_links'], ['https://wa.me/5511988887777'])

    async def test_complete_http_result_does_not_start_chromium(self):
        contact = ContatoSite('k', ('contato@farmacia.com.br',), 'https://wa.me/5511988887777', {})
        with patch('pharmaleads.crawl4ai_sites._coletar_estatico', return_value=contact), \
             patch('pharmaleads.crawl4ai_sites.collect', new_callable=AsyncMock) as browser:
            result = await collect_pipeline({'chave': 'k', 'site': 'https://farmacia.com.br'})
        browser.assert_not_awaited()
        self.assertTrue(result['ok'])
        self.assertEqual(len(result['whatsapp_links']), 1)

    async def test_browser_failure_does_not_erase_http_contact(self):
        contact = ContatoSite('k', ('contato@farmacia.com.br',), '', {})
        with patch('pharmaleads.crawl4ai_sites._coletar_estatico', return_value=contact), \
             patch('pharmaleads.crawl4ai_sites.collect', new_callable=AsyncMock, side_effect=TimeoutError):
            result = await collect_pipeline({'chave': 'k', 'site': 'https://farmacia.com.br'})
        self.assertTrue(result['ok'])
        self.assertEqual(result['emails'], ['contato@farmacia.com.br'])
        self.assertEqual(result['erro'], 'TimeoutError')
