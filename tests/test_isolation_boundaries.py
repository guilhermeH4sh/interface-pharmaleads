import socket
import unittest
from unittest.mock import Mock, patch

from pharmaleads.enriquecedor import destino_publico, url_publica
from pharmaleads.isolation import RENDER_SERVICE_ID
from pharmaleads.render_jobs import ErroRender, RenderJobs


class TestBoundaries(unittest.TestCase):
    def test_render_rejects_other_resources_and_path_injection_before_network(self):
        client = RenderJobs(RENDER_SERVICE_ID, 'fake')
        client.opener = Mock()
        for path, method in (
            ('/services', 'GET'), ('/services/srv-other/jobs', 'POST'),
            (f'{client.caminho}/job-test/../../other', 'POST'),
            (f'/services/{RENDER_SERVICE_ID}', 'DELETE'),
            ('/logs', 'GET'),
        ):
            with self.subTest(path=path), self.assertRaises(ErroRender):
                client._api(path, metodo=method)
        client.opener.open.assert_not_called()

    def test_logs_require_job_ownership_before_fetch(self):
        client = RenderJobs(RENDER_SERVICE_ID, 'fake')
        client.opener = Mock()
        client.opener.open.side_effect = OSError('ownership lookup failed')
        with self.assertRaises(ErroRender):
            client._api('/logs', parametros=[('resource', 'job-external')])
        request = client.opener.open.call_args.args[0]
        self.assertEqual(request.full_url,
                         f'https://api.render.com/v1/services/{RENDER_SERVICE_ID}/jobs/job-external')
        self.assertEqual(client.opener.open.call_count, 1)

    def test_site_dns_must_be_entirely_public(self):
        def addr(ip):
            return (socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443))
        for ips, expected in ((['8.8.8.8'], True), (['10.0.0.1'], False),
                              (['8.8.8.8', '127.0.0.1'], False), ([], False)):
            with patch('pharmaleads.enriquecedor.socket.getaddrinfo', return_value=[addr(ip) for ip in ips]):
                self.assertEqual(destino_publico('https://pharmacy.example.com'), expected)
        with patch('pharmaleads.enriquecedor.socket.getaddrinfo', side_effect=OSError()):
            self.assertFalse(destino_publico('https://pharmacy.example.com'))

    def test_forbidden_addresses_ports_and_credentials(self):
        for url in ('http://127.0.0.1', 'http://169.254.169.254', 'http://[::1]',
                    'https://example.com:10000', 'https://user:pass@example.com',
                    'file:///etc/passwd'):
            self.assertFalse(url_publica(url), url)
