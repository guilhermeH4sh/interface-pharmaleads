import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from pharmaleads.banco import Banco
from pharmaleads.enriquecedor import ContatoSite, _redes, emails_publicos, enriquecer_sites, whatsapp_do_site


class TestSiteSafety(unittest.TestCase):
    def test_packaged_iana_list_rejects_social_handle_false_email(self):
        self.assertEqual(emails_publicos('99663-4747@clinica.homepet'), [])
        self.assertEqual(emails_publicos('contato@farmaciareal.com.br'), ['contato@farmaciareal.com.br'])

    def test_social_links_reject_active_schemes_credentials_and_malformed_ports(self):
        self.assertEqual(_redes([
            'javascript://instagram.com/%0Aalert(1)',
            'https://user:password@facebook.com/page',
            'https://linkedin.com:notaport/page',
            'https://instagram.com/farmacia',
        ]), {'instagram': 'https://instagram.com/farmacia'})

    def test_direct_whatsapp_requires_valid_number_host_and_authority(self):
        for url in ('https://user:password@wa.me/5511988887777',
                    'https://wa.me:10000/5511988887777', 'https://wa.me/invalid',
                    'https://wa.me.evil.test/5511988887777'):
            self.assertEqual(whatsapp_do_site(url), '')
        self.assertEqual(whatsapp_do_site('https://wa.me/5511988887777'),
                         'https://wa.me/5511988887777')

    def test_enrichment_browser_does_not_receive_service_credentials(self):
        page = SimpleNamespace(goto=AsyncMock(side_effect=RuntimeError('site indisponível')),
                               close=AsyncMock())
        context = SimpleNamespace(route=AsyncMock(), new_page=AsyncMock(return_value=page),
                                  close=AsyncMock(), route_web_socket=AsyncMock(), add_init_script=AsyncMock())
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
        launch = AsyncMock(return_value=browser)
        manager = MagicMock()
        manager.__aenter__ = AsyncMock(return_value=SimpleNamespace(
            chromium=SimpleNamespace(launch=launch)))
        manager.__aexit__ = AsyncMock(return_value=False)
        module = ModuleType('playwright.async_api')
        module.async_playwright = MagicMock(return_value=manager)
        with patch.dict(sys.modules, {'playwright': ModuleType('playwright'),
                                      'playwright.async_api': module}), patch.dict(os.environ, {
            'PATH': 'safe-path', 'SUPABASE_PASSWORD': 'fake-secret',
            'RENDER_API_KEY': 'fake-secret', 'ZAPI_TOKEN': 'fake-secret',
        }, clear=True), patch('pharmaleads.enriquecedor._coletar_estatico', return_value=None):
            self.assertEqual(enriquecer_sites([{'chave': 'k', 'site': 'https://farmaciareal.com.br'}]), [])
        environment = launch.call_args.kwargs['env']
        self.assertEqual(environment['PATH'], 'safe-path')
        for key in ('SUPABASE_PASSWORD', 'RENDER_API_KEY', 'ZAPI_TOKEN'):
            self.assertNotIn(key, environment)
        page.close.assert_awaited_once()
        browser.close.assert_awaited_once()

    def test_new_visit_preserves_existing_evidence_and_primary_whatsapp(self):
        with tempfile.TemporaryDirectory() as folder:
            db = Banco(Path(folder) / 'leads.db')
            try:
                previous = {'cnpj': '11222333000181', 'enriquecimento_site': {
                    'emails': ['anterior@farmaciareal.com.br'],
                    'whatsapp_link': 'https://wa.me/5511988887777',
                    'whatsapp_links': ['https://wa.me/5511988887777'],
                    'redes_sociais': {'instagram': 'https://instagram.com/farmacia'},
                    'url_origem': 'https://farmaciareal.com.br/contato',
                }}
                db.con.execute('INSERT INTO lugares(chave,emails,whatsapp_link,telefone,site,dados_brutos) '
                               'VALUES(?,?,?,?,?,?)', ('k', 'anterior@farmaciareal.com.br',
                               'https://wa.me/5511988887777', '', 'https://farmaciareal.com.br',
                               json.dumps(previous)))
                db.con.commit()
                self.assertTrue(db.registrar_enriquecimento(ContatoSite(
                    chave='k', emails=('novo@farmaciareal.com.br',),
                    whatsapp_link='https://wa.me/5511977776666',
                    redes_sociais={'facebook': 'javascript://facebook.com/%0Aalert(1)'})))
                row = db.con.execute('SELECT * FROM lugares WHERE chave=?', ('k',)).fetchone()
                raw = json.loads(row['dados_brutos'])
                evidence = raw['enriquecimento_site']
                self.assertEqual(row['whatsapp_link'], 'https://wa.me/5511988887777')
                self.assertEqual(set(evidence['emails']), {'anterior@farmaciareal.com.br',
                                                           'novo@farmaciareal.com.br'})
                self.assertEqual(len(evidence['whatsapp_links']), 2)
                self.assertEqual(evidence['redes_sociais'], {'instagram': 'https://instagram.com/farmacia'})
                self.assertEqual(evidence['url_origem'], previous['enriquecimento_site']['url_origem'])
                self.assertEqual(raw['cnpj'], previous['cnpj'])
                self.assertEqual(db.con.execute('SELECT count(*) FROM sync_pendente').fetchone()[0], 1)
            finally:
                db.fechar()
