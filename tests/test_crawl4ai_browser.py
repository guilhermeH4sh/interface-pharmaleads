"""Teste do navegador real com transporte simulado, sem visitar sites externos."""
import importlib.util
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit


@unittest.skipUnless(importlib.util.find_spec('crawl4ai'), 'Requer o ambiente isolado Crawl4AI.')
class TestRealBrowser(unittest.IsolatedAsyncioTestCase):
    async def test_dynamic_dom_and_internal_contact_page(self):
        from pharmaleads.crawl4ai_sites import collect
        from crawl4ai import AsyncWebCrawler
        original = AsyncWebCrawler.arun
        async def trace(crawler, *args, **kwargs):
            result = await original(crawler, *args, **kwargs)
            if not result.success:
                print(result.error_message)
            return result
        visited = []
        def fetch(url, method='GET'):
            visited.append(url)
            description = '<p>Farmácia de bairro com atendimento ao cliente, informações sobre nossas lojas, '
            description += 'horários de funcionamento, produtos e canais de contato da equipe.</p>'
            description *= 8
            if urlsplit(url).path == '/contato':
                html = '<html><body>' + description + '<a href="https://wa.me/5511988887777">WhatsApp</a></body></html>'
            else:
                html = '<html><body>' + description + '''<a href="/contato">Contato</a><script>
                  setTimeout(() => {const a=document.createElement('a');
                  a.href='mailto:dinamico@farmaciareal.com.br'; a.textContent='Email';
                  document.body.appendChild(a)}, 100);
                </script></body></html>'''
            return 200, {'content-type': 'text/html; charset=utf-8'}, html.encode()
        with patch('pharmaleads.site_transport.fetch_public', side_effect=fetch), \
             patch.object(AsyncWebCrawler, 'arun', trace):
            result = await collect({'chave': 'fixture', 'site': 'https://farmacia.test/'})
        self.assertTrue(result['ok'])
        self.assertIn('dinamico@farmaciareal.com.br', result['emails'])
        self.assertEqual(result['whatsapp_links'], ['https://wa.me/5511988887777'])
        self.assertTrue(any(url.endswith('/contato') for url in visited))
