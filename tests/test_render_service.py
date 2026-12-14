import os
import unittest
from io import StringIO
from unittest.mock import MagicMock, patch

from pharmaleads.config import ErroPharmaLeads
from pharmaleads.cloud_job import FALHA_SINCRONIZACAO, MARCADOR_PROGRESSO, SEM_RESULTADOS, TEMPO_LIMITE
from pharmaleads.render_service import ColetorRender, prazo_busca, validar_entrada


class TestRenderService(unittest.TestCase):
    def setUp(self):
        cobertura = patch('pharmaleads.render_service.cobertura_atual', return_value={})
        self.cobertura = cobertura.start()
        self.addCleanup(cobertura.stop)

    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_falha_na_primeira_rodada_nao_aborta_fila_estadual(self, popen):
        processos = []

        def executar(*args, **kwargs):
            processo = MagicMock(stdout=StringIO(''))
            processo.wait.return_value = 1 if not processos else 0
            processos.append(processo)
            return processo

        popen.side_effect = executar
        coletor = ColetorRender()
        self.assertEqual(coletor.executar_job({'modo': 'estadual', 'uf': 'SP',
                                              'segmentos': 'varejo'}), 'failure')
        self.assertGreater(len(processos), 1)
        self.assertEqual(coletor.status()['skipped_rounds'], 1)

    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_busca_estadual_percorre_municipios_sem_habilitar_email_no_gosom(self, popen):
        ambientes = []

        def executar(*args, env, **kwargs):
            ambientes.append(env)
            processo = MagicMock(stdout=StringIO(''))
            processo.wait.return_value = 0
            return processo

        popen.side_effect = executar
        coletor = ColetorRender()
        self.assertEqual(coletor.executar_job({'modo': 'estadual', 'uf': 'SP', 'segmentos': 'varejo',
                                             'profundidade': 2, 'enriquecer_sites': True}), 'success')
        self.assertGreater(len(ambientes), 1)
        locais = [local for env in ambientes for local in env['LOCAIS'].splitlines()]
        self.assertIn('São Paulo, SP', locais)
        self.assertIn('Campinas, SP', locais)
        self.assertEqual(len(locais), len(set(locais)))
        self.assertTrue(all(local.endswith(', SP') for local in locais))
        self.assertTrue(all(env['PROFUNDIDADE'] == '2' and env['EMAILS'] == 'false' and
                            env['ENRIQUECER_SITES'] == 'true' for env in ambientes))

    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_expoe_motivo_terminal_da_coleta_avulsa(self, popen):
        for codigo, motivo in ((SEM_RESULTADOS, 'empty'), (TEMPO_LIMITE, 'timeout'), (FALHA_SINCRONIZACAO, 'sync')):
            with self.subTest(motivo=motivo):
                popen.side_effect = lambda *a, **kw: MagicMock(
                    stdout=StringIO(''), wait=MagicMock(return_value=codigo))
                coletor = ColetorRender()
                entrada = {'locais': 'Curitiba, PR', 'segmentos': 'varejo'}
                self.assertEqual(coletor.executar_job(entrada), 'failure')
                self.assertEqual(coletor.status()['failure_reason'], motivo)

    def test_prazo_considera_profundidade_e_nao_aceita_prazo_menor(self):
        entrada = validar_entrada({'locais': 'Curitiba, PR\nLondrina, PR',
                                   'segmentos': 'varejo,manipulacao', 'profundidade': 3,
                                   'modo': 'nacional'})
        with patch.dict(os.environ, {'GOSOM_TIMEOUT': '300'}):
            self.assertEqual(prazo_busca(entrada), 1200)
            self.assertEqual(prazo_busca(entrada, 1), 2400)
        with patch.dict(os.environ, {'GOSOM_TIMEOUT': '3000'}):
            self.assertEqual(prazo_busca(entrada, 1), 3600)

    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_timeout_repete_mesma_rodada_sem_marcar_fila_como_falha(self, popen):
        ambientes = []
        def executar(*a, env, **kw):
            ambientes.append(env)
            codigo = TEMPO_LIMITE if len(ambientes) == 1 else 0
            evento = MARCADOR_PROGRESSO + '{"stage":"round_complete","new_supabase_leads":10}\n'
            return MagicMock(stdout=StringIO(evento), wait=MagicMock(return_value=codigo))
        popen.side_effect = executar
        coletor = ColetorRender()
        coletor._run = {'status': 'queued'}
        entrada = validar_entrada({'locais': 'Curitiba, PR', 'segmentos': 'varejo',
                                   'modo': 'nacional'})
        with patch.dict(os.environ, {'GOSOM_TIMEOUT': '600'}), patch(
                'pharmaleads.render_service.entradas_seguintes', return_value=None):
            coletor._executar(entrada)
        self.assertEqual(len(ambientes), 2)
        self.assertEqual(ambientes[0]['LOCAIS'], ambientes[1]['LOCAIS'])
        self.assertEqual(int(ambientes[1]['GOSOM_TIMEOUT']), int(ambientes[0]['GOSOM_TIMEOUT']) * 2)
        self.assertEqual(coletor.status()['new_supabase_leads'], 20)
        self.assertEqual(coletor.status()['completed_rounds'], 1)
        self.assertEqual(coletor.status()['conclusion'], 'success')
        self.assertNotIn('skipped_rounds', coletor.status())

    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_timeout_persistente_para_sem_descartar_rodada(self, popen):
        popen.side_effect = lambda *a, **kw: MagicMock(
            stdout=StringIO(''), wait=MagicMock(return_value=TEMPO_LIMITE))
        coletor = ColetorRender()
        coletor._run = {'status': 'queued', 'completed_rounds': 0}
        entrada = validar_entrada({'locais': 'Curitiba, PR', 'segmentos': 'varejo',
                                   'modo': 'nacional'})
        with patch('pharmaleads.render_service.entradas_seguintes') as seguinte:
            coletor._executar(entrada)
        seguinte.assert_not_called()
        self.assertEqual(popen.call_count, 2)
        self.assertEqual(coletor.status()['completed_rounds'], 0)
        self.assertEqual(coletor.status()['failure_reason'], 'timeout')
        self.assertNotIn('skipped_rounds', coletor.status())

    def test_fila_priorizada_fica_estavel_apos_inicio(self):
        from pharmaleads.cobertura import locais_nacionais
        locais = locais_nacionais()
        self.cobertura.return_value = {local: 100 for local in locais}
        self.cobertura.return_value[locais[-1]] = 0
        coletor = ColetorRender()
        entrada = coletor._preparar({'locais': locais[0], 'segmentos': 'varejo,manipulacao',
                                     'modo': 'nacional'})
        self.assertEqual(entrada['locais'].splitlines()[0], locais[-1])
        self.cobertura.return_value = {locais[-1]: 9999}
        seguinte = coletor._proxima_rodada(entrada, coletor._fila)
        self.assertEqual(seguinte['locais'].splitlines(), coletor._fila[1])
        self.cobertura.assert_called_once()

    @patch('pharmaleads.render_service.entradas_seguintes')
    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_meta_para_sem_iniciar_proxima_rodada(self, popen, seguinte):
        popen.return_value.wait.return_value = 0
        popen.return_value.stdout = StringIO(
            MARCADOR_PROGRESSO + '{"stage":"round_complete","new_supabase_leads":1000,"queries":8,"queries_with_results":6}\n'
        )
        coletor = ColetorRender()
        coletor._run = {'id': 1, 'status': 'queued', 'conclusion': None}
        entrada = validar_entrada({'locais': 'Curitiba, PR', 'segmentos': 'manipulacao',
                                   'modo': 'nacional', 'rodada': 1, 'total_rodadas': 2})
        coletor._executar(entrada)
        self.assertEqual(coletor.status()['new_supabase_leads'], 1000)
        self.assertEqual(coletor.status()['status'], 'completed')
        self.assertEqual(coletor.status()['conclusion'], 'success')
        seguinte.assert_not_called()
        popen.assert_called_once()

    def test_valida_emails_desativado_por_padrao(self):
        entrada = validar_entrada({
            'locais': 'Curitiba, PR', 'segmentos': 'varejo,manipulacao',
            'profundidade': '1',
        })
        self.assertEqual(entrada['emails'], 'false')
        self.assertEqual(entrada['modo'], 'avulsa')
        com_email = validar_entrada({
            'locais': 'Curitiba, PR', 'segmentos': 'varejo',
            'profundidade': '1', 'emails': 'true',
        })
        self.assertEqual(com_email['emails'], 'true')
        with self.assertRaises(ErroPharmaLeads):
            validar_entrada({'locais': 'Curitiba, PR', 'segmentos': 'invalido', 'profundidade': 1})

    def test_bloqueia_inicio_em_processo_no_web_service_render(self):
        from pharmaleads.render_service import Handler
        handler = object.__new__(Handler)
        handler._autorizado = MagicMock(return_value=True)
        handler._json = MagicMock()
        handler.path = '/v1/start'
        with patch.dict(os.environ, {'RENDER_SERVICE_ID': 'srv-dbpeenom7kps73amrt80'}):
            handler.do_POST()
        self.assertEqual(handler._json.call_args.args[0], 503)
        self.assertIn('RENDER_API_KEY', handler._json.call_args.args[1]['error'])

    @patch('pharmaleads.render_service.threading.Thread')
    def test_impede_duas_coletas_simultaneas(self, thread):
        thread.return_value = MagicMock()
        coletor = ColetorRender()
        entrada = {'locais': 'Curitiba, PR', 'segmentos': 'manipulacao', 'profundidade': 1}
        run = coletor.iniciar(entrada)
        self.assertEqual(run['status'], 'queued')
        with self.assertRaisesRegex(ErroPharmaLeads, 'andamento'):
            coletor.iniciar(entrada)
        thread.return_value.start.assert_called_once()

    def test_titulo_nacional_e_url_publica(self):
        with patch.dict(os.environ, {'RENDER_EXTERNAL_HOSTNAME': 'coletor.onrender.com'}):
            coletor = ColetorRender()
            self.assertEqual(coletor._url_publica(), 'https://coletor.onrender.com/health')
            self.assertEqual(coletor._titulo({
                'modo': 'nacional', 'rodada': '2', 'total_rodadas': '10', 'resumo': 'São Paulo, SP'
            }), 'Nacional 2/10 · São Paulo, SP')

    @patch('pharmaleads.render_service.entradas_seguintes', return_value=None)
    @patch('pharmaleads.render_service.subprocess.Popen')
    def test_ultima_rodada_nacional_conclui_com_sucesso(self, popen, _seguinte):
        popen.return_value.wait.return_value = 0
        popen.return_value.stdout = StringIO(
            MARCADOR_PROGRESSO + '{"stage":"syncing"}\n' +
            MARCADOR_PROGRESSO + '{"stage":"synced","synced_leads":12}\n'
        )
        coletor = ColetorRender()
        def verificar_progresso():
            self.assertEqual(coletor.status()['stage'], 'syncing')
            self.assertEqual(coletor.status()['synced_leads'], 12)
            return 0
        popen.return_value.wait.side_effect = verificar_progresso
        coletor._run = {
            'id': 1, 'status': 'queued', 'conclusion': None, 'url': '',
            'created_at': '2026-11-10T00:00:00+00:00', 'title': 'Na fila',
        }
        entrada = validar_entrada({
            'locais': 'Curitiba, PR', 'segmentos': 'manipulacao', 'profundidade': 1,
            'modo': 'nacional', 'rodada': 2, 'total_rodadas': 2, 'request_id': 'teste-r2',
        })
        coletor._executar(entrada)
        self.assertEqual(coletor.status()['status'], 'completed')
        self.assertEqual(coletor.status()['conclusion'], 'success')
        self.assertEqual(coletor.status()['completed_rounds'], 1)
        ambiente = popen.call_args.kwargs['env']
        self.assertEqual(ambiente['GOSOM_BIN'], '/usr/bin/google-maps-scraper')
        self.assertEqual(ambiente['EMAILS'], 'false')


if __name__ == '__main__':
    unittest.main()
