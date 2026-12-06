import unittest

from pharmaleads.cnpj import unico_publicado, valido


class TestCnpjSite(unittest.TestCase):
    def test_valida_digitos_e_ambiguidade(self):
        self.assertTrue(valido('11.222.333/0001-81'))
        self.assertFalse(valido('11.222.333/0001-82'))
        self.assertFalse(valido('00.000.000/0000-00'))
        self.assertEqual(unico_publicado('CNPJ: 11.222.333/0001-81'), '11222333000181')
        self.assertEqual(unico_publicado('11.222.333/0001-81'), '')
        self.assertEqual(unico_publicado('CNPJ: 11.222.333/0001-82'), '')
        self.assertEqual(unico_publicado('11.222.333/0001-81 e 04.252.011/0001-10'), '')

    def test_estagio_estatico_beautifulsoup_evita_playwright_quando_acha_email(self):
        from unittest.mock import patch
        from pharmaleads.enriquecedor import enriquecer_sites
        html = (
            '<html><head><script type="application/ld+json">'
            '{"email":"sac@farmaciareal.com.br"}</script></head>'
            '<body><a href="https://wa.me/5541999998888">WhatsApp</a>'
            'CNPJ: 11.222.333/0001-81</body></html>'
        )
        with patch('pharmaleads.buscar_emails_sites.baixar', return_value=('https://farmaciareal.com.br/', html)):
            res = enriquecer_sites([{'chave': 'k1', 'site': 'https://farmaciareal.com.br'}])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].emails, ('sac@farmaciareal.com.br',))
        self.assertEqual(res[0].whatsapp_link, 'https://wa.me/5541999998888')
        self.assertEqual(res[0].cnpj, '11222333000181')

    def test_extrai_whatsapp_direto_do_campo_site_sem_navegador(self):
        from pharmaleads.enriquecedor import enriquecer_sites
        res = enriquecer_sites([{'chave': 'k2', 'site': 'https://wa.me/5511988887777'}])
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].whatsapp_link, 'https://wa.me/5511988887777')
