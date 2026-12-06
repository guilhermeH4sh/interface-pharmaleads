import csv
import io
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, call, patch

from pharmaleads import cloud_job
from pharmaleads.config import ErroPharmaLeads


class TestCloudJob(unittest.TestCase):
    def test_gosom_does_not_inherit_service_credentials(self):
        process = MagicMock()
        process.wait.return_value = 0
        process.poll.return_value = 0
        with patch.dict(os.environ, {'PATH': 'safe-path', 'SUPABASE_PASSWORD': 'secret',
                                    'RENDER_API_KEY': 'secret', 'CRON_DATABASE_PASSWORD': 'secret'}), \
                patch.object(cloud_job.subprocess, 'Popen', return_value=process) as popen:
            cloud_job._rodar_processo(['google-maps-scraper'], timeout=1)
        child_env = popen.call_args.kwargs['env']
        self.assertEqual(child_env['PATH'], 'safe-path')
        self.assertNotIn('SUPABASE_PASSWORD', child_env)
        self.assertNotIn('RENDER_API_KEY', child_env)
        self.assertNotIn('CRON_DATABASE_PASSWORD', child_env)

    def test_limites_da_coleta(self):
        with patch.dict(os.environ, {'LOCAIS':'Curitiba, PR', 'SEGMENTOS':'varejo,manipulacao',
                                     'PROFUNDIDADE':'1', 'SUPABASE_EMAIL':'teste@example.com',
                                     'SUPABASE_PASSWORD':'senha'}, clear=True):
            consultas, profundidade, emails, enriquecer = cloud_job.configuracao()
            self.assertEqual((len(consultas), profundidade, emails, enriquecer), (4, 1, True, False))
        with patch.dict(os.environ, {'LOCAIS':'Curitiba, PR', 'SEGMENTOS':'invalido',
                                     'SUPABASE_EMAIL':'teste@example.com', 'SUPABASE_PASSWORD':'senha'}, clear=True):
            with self.assertRaises(ErroPharmaLeads):
                cloud_job.configuracao()

    def test_docker_realimenta_o_supabase_apos_importacao(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = {'LOCAIS':'Curitiba, PR', 'SEGMENTOS':'varejo', 'PROFUNDIDADE':'1',
                      'EMAILS':'false', 'PHARMALEADS_HOME':tmp, 'SUPABASE_EMAIL':'teste@example.com',
                      'SUPABASE_PASSWORD':'senha'}
            fake_client = MagicMock()
            fake_client.ultimo_novos = 1
            fake_client.salvar.side_effect = len
            fake_config = {'SUPABASE_URL':'https://zofekhywrxlgziqcfeml.supabase.co', 'SUPABASE_SECRET_KEY':'sb_secret_fake'}

            def docker(command, **_):
                pasta = Path(command[command.index('-v') + 1].split(':/gmapsdata')[0])
                self.assertEqual(command[command.index('-c') + 1], '1')
                self.assertNotIn('-email', command)
                entradas = (pasta / 'input.txt').read_text(encoding='utf-8').splitlines()
                rotulos = [entrada.split(' #!#', 1)[1] for entrada in entradas]
                self.assertEqual(len(set(rotulos)), 3)
                with (pasta / 'results.csv').open('w', encoding='utf-8', newline='') as f:
                    writer = csv.DictWriter(f, fieldnames=['cid','title','address','input_id','emails'])
                    writer.writeheader()
                    writer.writerow({'cid':'cid-cloud-1','title':'Farmácia real',
                                     'address':'Curitiba, PR','input_id':rotulos[0],
                                     'emails':'contato@farmacia.com.br'})
                    writer.writerow({'cid':'cid-cloud-2','title':'Farmácia sem contato',
                                     'address':'Curitiba, PR','input_id':rotulos[1],
                                     'emails':''})

            saida = io.StringIO()
            with patch.dict(os.environ, {**config, 'PHARMALEADS_PROGRESS': '1'}, clear=True), patch('pharmaleads.cloud_job._rodar_docker', side_effect=docker), patch('pharmaleads.supabase.ler_configuracao', return_value=fake_config), patch('pharmaleads.supabase.Supabase', return_value=fake_client), redirect_stdout(saida):
                self.assertEqual(cloud_job.main(), 0)
            self.assertIn('"found_leads": 2', saida.getvalue())
            self.assertIn('"with_email": 1', saida.getvalue())
            self.assertIn('"without_email": 1', saida.getvalue())
            self.assertIn('"queries_with_results": 2', saida.getvalue())
            self.assertIn('Consulta farmácia 24 horas em Curitiba, PR: 0', saida.getvalue())
            records = fake_client.salvar.call_args.args[0]
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0]['chave'], 'cid-cloud-1')
            self.assertEqual(records[0]['emails'], 'contato@farmacia.com.br')
            self.assertEqual(records[1]['chave'], 'cid-cloud-2')
            self.assertEqual(records[1]['emails'], '')
            self.assertEqual({(r['segmento'], r['local_busca']) for r in records}, {('varejo', 'Curitiba, PR')})

    def test_csv_sem_leads_timeout_e_gravacao_falha_tem_codigos_distintos(self):
        cenarios = {'vazio': cloud_job.SEM_RESULTADOS, 'timeout': cloud_job.TEMPO_LIMITE,
                    'supabase': cloud_job.FALHA_SINCRONIZACAO}
        for cenario, esperado in cenarios.items():
            with self.subTest(cenario=cenario), tempfile.TemporaryDirectory() as tmp:
                env = {'LOCAIS': 'Curitiba, PR', 'SEGMENTOS': 'varejo', 'PHARMALEADS_HOME': tmp,
                       'GOSOM_BIN': sys.executable, 'GOSOM_MAX_ATTEMPTS': '1',
                       'SUPABASE_EMAIL': 'teste@example.com', 'SUPABASE_PASSWORD': 'senha'}

                def gosom(comando, timeout):
                    if cenario == 'timeout':
                        raise subprocess.TimeoutExpired(comando, timeout)
                    linhas = 'title,address\n'
                    if cenario == 'supabase':
                        linhas += 'Farmácia Centro,Rua Exemplo 1\n'
                    Path(comando[comando.index('-results') + 1]).write_text(linhas, encoding='utf-8')

                with patch.dict(os.environ, env, clear=True), patch.object(cloud_job, '_rodar_docker', side_effect=gosom), patch.object(
                    cloud_job.Banco, 'sincronizar_pendentes', side_effect=ErroPharmaLeads('rede indisponível')
                ) as sincronizar, patch('pharmaleads.cloud_job.time.sleep'):
                    self.assertEqual(cloud_job.main(), esperado)
                    self.assertEqual(sincronizar.call_count, 2 if cenario == 'supabase' else 0)

    def test_render_executa_o_binario_sem_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            saida = base / 'results.csv'
            with patch.dict(os.environ, {'GOSOM_BIN': '/usr/bin/google-maps-scraper'}, clear=True):
                comando = cloud_job._comando_gosom(base, saida, 2, True)
            self.assertEqual(comando[0], '/usr/bin/google-maps-scraper')
            self.assertNotIn('docker', comando)
            self.assertEqual(comando[comando.index('-input') + 1], str(base / 'input.txt'))
            self.assertEqual(comando[comando.index('-results') + 1], str(saida))
            self.assertEqual(comando[comando.index('-exit-on-inactivity') + 1], '45s')
            self.assertIn('-email', comando)

    def test_proxy_passado_para_gosom_sem_vazar_no_env_filho(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            saida = base / 'results.csv'
            with patch.dict(os.environ, {'GOSOM_BIN': '/usr/bin/google-maps-scraper',
                                         'GOSOM_PROXIES': 'http://u:p@proxy:8080'}, clear=True):
                comando = cloud_job._comando_gosom(base, saida, 2, False)
        self.assertEqual(comando[comando.index('-proxies') + 1], 'http://u:p@proxy:8080')
        process = MagicMock()
        process.wait.return_value = 0
        process.poll.return_value = 0
        with patch.dict(os.environ, {'PATH': 'safe', 'GOSOM_PROXIES': 'http://u:p@proxy:8080'}, clear=True), \
                patch.object(cloud_job.subprocess, 'Popen', return_value=process) as popen:
            cloud_job._rodar_processo(['google-maps-scraper'], timeout=1)
        self.assertNotIn('GOSOM_PROXIES', popen.call_args.kwargs['env'])

    def test_timeout_preserva_csv_parcial_e_informa_interrupcao(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'LOCAIS': 'Curitiba, PR', 'SEGMENTOS': 'varejo', 'PHARMALEADS_HOME': tmp,
                   'GOSOM_BIN': sys.executable, 'GOSOM_MAX_ATTEMPTS': '2',
                   'SUPABASE_EMAIL': 'teste@example.com', 'SUPABASE_PASSWORD': 'senha'}

            def gosom(comando, timeout):
                Path(comando[comando.index('-results') + 1]).write_text(
                    'cid,title,address\ncid-parcial,Farmácia Centro,Curitiba PR\n', encoding='utf-8')
                raise subprocess.TimeoutExpired(comando, timeout)

            with patch.dict(os.environ, env, clear=True), patch.object(
                cloud_job, '_rodar_docker', side_effect=gosom
            ) as executar, patch.object(cloud_job.Banco, 'sincronizar_pendentes', return_value=1) as sync:
                self.assertEqual(cloud_job.main(), cloud_job.TEMPO_LIMITE)
                executar.assert_called_once()
                sync.assert_called_once()

    def test_linux_encerra_o_grupo_mesmo_se_o_lider_sair_antes(self):
        processo = MagicMock(pid=123)
        with patch.object(cloud_job.os, 'name', 'posix'), patch.object(
            cloud_job.os, 'killpg', create=True
        ) as killpg, patch.object(signal, 'SIGKILL', 9, create=True):
            cloud_job._encerrar(processo)
        self.assertEqual(killpg.call_args_list, [call(123, signal.SIGTERM), call(123, 9)])
        self.assertEqual(processo.wait.call_args_list, [call(timeout=8), call(timeout=5)])
