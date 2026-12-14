import csv
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from pharmaleads.config import ErroPharmaLeads
from pharmaleads.scraper_store import connection_parameters, pooler_parameters, HOST, ROLE, PROJECT
from pharmaleads.scraper_cron import main, pending_cities, run, scheduled_group
from pharmaleads.supabase import Supabase


class TestIsolation(unittest.TestCase):
    def test_rejects_other_project_admin_and_pooler_before_connect(self):
        for url in (
            'postgresql://pharmaleads_collector:fake@database.invalid/postgres',
            f'postgresql://postgres:fake@{HOST}/postgres',
            f'postgresql://{ROLE}:fake@{HOST}/postgres?hostaddr=127.0.0.1',
            f'postgresql://{ROLE}:fake@{HOST}:6543/postgres',
            f'postgresql://{ROLE}:fake@{HOST}/other',
            f'postgresql://{ROLE}.another-project:fake@aws-0-us-east-2.pooler.supabase.com:5432/postgres',
            f'postgresql://{ROLE}.{PROJECT}:fake@aws-0-us-east-1.pooler.supabase.com:5432/postgres',
            f'postgresql://{ROLE}.{PROJECT}:fake@aws-1-us-east-2.pooler.supabase.com:5432/postgres',
            f'postgresql://{ROLE}.{PROJECT}:fake@aws-0-us-east-2.pooler.supabase.com:6543/postgres',
        ):
            with self.subTest(url=url), self.assertRaises(ErroPharmaLeads):
                connection_parameters(url)
        params = connection_parameters(f'postgresql://{ROLE}:fake@{HOST}/postgres')
        self.assertEqual(params['sslmode'], 'verify-full')
        self.assertEqual(params['user'], ROLE)
        pooler = connection_parameters(
            f'postgresql://{ROLE}.{PROJECT}:fake@aws-0-us-east-2.pooler.supabase.com:5432/postgres')
        self.assertEqual(pooler['user'], f'{ROLE}.{PROJECT}')
        self.assertEqual(pooler['host'], 'aws-0-us-east-2.pooler.supabase.com')
        self.assertEqual(pooler['sslmode'], 'verify-full')
        self.assertTrue(Path(pooler['sslrootcert']).is_file())
        self.assertIn('BEGIN CERTIFICATE', Path(pooler['sslrootcert']).read_text())
        self.assertEqual(pooler_parameters('abc@#%&')['password'], 'abc@#%&')
        with self.assertRaises(ErroPharmaLeads):
            pooler_parameters('')

    def test_rest_refuses_other_host_before_authentication(self):
        with self.assertRaises(ErroPharmaLeads):
            Supabase('https://database.invalid', 'sb_secret_fake')

    def test_disabled_does_not_connect(self):
        with patch.dict(os.environ, {'CRON_ENABLED': 'false'}), patch('sys.argv', ['cron']), \
                patch('pharmaleads.scraper_cron.ScraperStore') as store:
            self.assertEqual(main(), 0)
            store.assert_not_called()

    def test_overlap_does_not_start_browser_or_read_queue(self):
        store = Mock()
        store.acquire.return_value = False
        with patch('pharmaleads.scraper_cron.subprocess.Popen') as process:
            run(store)
            process.assert_not_called()
            store.progress.assert_not_called()

    def test_checkpoint_skips_completed_and_delayed_cities(self):
        cities = pending_cities({}, 3)
        progress = {cities[0]: (True, False), cities[1]: (False, True)}
        self.assertEqual(pending_cities(progress, 1), [cities[2]])
        self.assertEqual(pending_cities({cities[0]: (True, False)}, 1, cities[0]), [])

    def test_full_catalog_has_no_city_cap_and_resumes_in_order(self):
        from pharmaleads.agenda import municipios_por_uf
        catalog = municipios_por_uf()
        expected = [city for uf in sorted(catalog) for city in catalog[uf]]
        self.assertGreater(len(expected), 5500)
        self.assertEqual(len(expected), len(set(expected)))
        self.assertEqual(pending_cities({}, 0), expected)
        progress = {city: (True, False) for city in expected[:205]}
        self.assertEqual(pending_cities(progress, 0), expected[205:])

    def test_three_sessions_cover_all_states_and_advance_each_state(self):
        from pharmaleads.agenda import municipios_por_uf
        catalog = municipios_por_uf()
        states = sorted(catalog)
        groups = [pending_cities({}, 0, group=g) for g in range(3)]
        self.assertEqual(set().union(*(set(cities) for cities in groups)),
                         {city for cities in catalog.values() for city in cities})
        for group, cities in enumerate(groups):
            assigned = states[group::3]
            second = [catalog[uf][1] for uf in assigned if len(catalog[uf]) > 1]
            self.assertEqual(cities[:len(assigned)], [catalog[uf][0] for uf in assigned])
            self.assertEqual(cities[len(assigned):len(assigned) + len(second)], second)
            completed = {city: (True, False) for city in cities[:len(assigned)]}
            self.assertEqual(pending_cities(completed, len(second), group=group), second)

    def test_cron_prioriza_menos_exploradas_sem_perder_grupo_e_checkpoints(self):
        from pharmaleads.agenda import municipios_por_uf
        catalog = municipios_por_uf()
        assigned = sorted(catalog)[::3]
        coverage = {city: 100 for cities in catalog.values() for city in cities}
        preferred = [catalog[uf][-1] for uf in assigned]
        for city in preferred:
            coverage[city] = 1
        # As cidades menos exploradas entram antes das demais de sua UF.
        cities = pending_cities({}, len(assigned), group=0, coverage=coverage)
        self.assertEqual(cities, preferred)
        progress = {preferred[0]: (True, False)}
        remaining = pending_cities(progress, 0, group=0, coverage=coverage)
        self.assertNotIn(preferred[0], remaining)
        self.assertEqual({city[-2:] for city in remaining}, set(assigned))

    def test_utc_schedule_selects_corresponding_group(self):
        for hour, group in [(0, 2), (9, 2), (10, 0), (15, 0),
                            (16, 1), (21, 1), (22, 2)]:
            with self.subTest(hour=hour):
                self.assertEqual(scheduled_group(datetime(2026, 12, 1, hour,
                                                          tzinfo=timezone.utc)), group)

    def test_one_city_saved_then_completed(self):
        city = pending_cities({}, 1)[0]
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        store.save.side_effect = lambda rows: (len(rows), 0)

        def gosom(command, **kwargs):
            self.assertNotIn('CRON_DATABASE_PASSWORD', kwargs['env'])
            self.assertNotIn('SUPABASE_PASSWORD', kwargs['env'])
            self.assertNotIn('RENDER_API_KEY', kwargs['env'])
            self.assertEqual(command[command.index('-c') + 1], '1')
            self.assertEqual(command[command.index('-exit-on-inactivity') + 1], '30s')
            self.assertNotIn('-email', command)
            lines = Path(command[command.index('-input') + 1]).read_text(encoding='utf-8').splitlines()
            with Path(command[command.index('-results') + 1]).open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=['cid', 'title', 'input_id', 'address'])
                writer.writeheader()
                writer.writerow(dict(cid='gosom-test', title='Farmácia Teste',
                                     input_id=lines[0].split(' #!#')[1], address=city))
            return Mock(poll=Mock(return_value=0))

        with patch.dict(os.environ, {'CRON_ENABLED': 'true', 'CRON_DATABASE_PASSWORD': 'fake-secret',
                                    'SUPABASE_PASSWORD': 'fake-secret', 'RENDER_API_KEY': 'fake-secret'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', side_effect=gosom), \
                patch('pharmaleads.scraper_cron._encerrar'), patch('pharmaleads.scraper_cron.time.sleep'):
            result = run(store, city=city)
        self.assertEqual(result['inserted'], 1)
        store.checkpoint.assert_called_once_with(city, True, 1, 0)

    def test_kill_switch_stops_child_without_checkpoint(self):
        store = Mock()
        store.acquire.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        store.enabled.side_effect = [True, True, False]
        process = Mock(poll=Mock(return_value=None))
        with patch.dict(os.environ, {'CRON_ENABLED': 'true'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', return_value=process), \
                patch('pharmaleads.scraper_cron._encerrar') as close:
            run(store, city=pending_cities({}, 1)[0])
        close.assert_called_once_with(process)
        store.checkpoint.assert_not_called()
        store.save.assert_not_called()

    def test_long_runs_are_rejected_before_acquiring_lock(self):
        for settings in ({'CRON_MAX_SECONDS': '7200'}, {'CRON_CITY_SECONDS': '300'}):
            store = Mock()
            with patch.dict(os.environ, settings), self.assertRaises(ErroPharmaLeads):
                run(store)
            store.acquire.assert_not_called()

    def test_total_deadline_does_not_start_browser(self):
        store = Mock()
        store.acquire.return_value = True
        with patch.dict(os.environ, {'CRON_ENABLED': 'true'}), \
                patch('pharmaleads.scraper_cron.time.monotonic', side_effect=[0, 901]), \
                patch('pharmaleads.scraper_cron.subprocess.Popen') as process:
            run(store)
        process.assert_not_called()
        store.checkpoint.assert_not_called()

    def test_empty_output_is_not_marked_completed(self):
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        city = pending_cities({}, 1)[0]
        with patch.dict(os.environ, {'CRON_ENABLED': 'true'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', return_value=Mock(poll=Mock(return_value=0))), \
                patch('pharmaleads.scraper_cron._encerrar'):
            result = run(store, city=city)
        self.assertEqual(result['failed'], 1)
        store.checkpoint.assert_called_once_with(city, False, 0, 0)

    def test_zero_byte_csv_does_not_complete_city_or_abort_queue(self):
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        def gosom(command, **kwargs):
            Path(command[command.index('-results') + 1]).touch()
            return Mock(poll=Mock(return_value=0))
        with patch.dict(os.environ, {'CRON_ENABLED': 'true', 'CRON_MAX_CITIES': '2'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', side_effect=gosom), \
                patch('pharmaleads.scraper_cron._encerrar'):
            result = run(store)
        self.assertEqual(result['failed'], 2)
        self.assertEqual(store.checkpoint.call_count, 2)
        store.save.assert_not_called()

    def test_proxy_passed_to_gosom_and_kept_out_of_child_env(self):
        city = pending_cities({}, 1)[0]
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        store.save.side_effect = lambda rows: (len(rows), 0)

        def gosom(command, **kwargs):
            self.assertEqual(command[command.index('-proxies') + 1], 'http://user:pass@proxy.local:8080')
            self.assertNotIn('GOSOM_PROXIES', kwargs['env'])
            lines = Path(command[command.index('-input') + 1]).read_text(encoding='utf-8').splitlines()
            with Path(command[command.index('-results') + 1]).open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=['cid', 'title', 'input_id', 'address'])
                writer.writeheader()
                writer.writerow(dict(cid='gosom-proxy', title='Farmácia Proxy',
                                     input_id=lines[0].split(' #!#')[1], address=city))
            return Mock(poll=Mock(return_value=0))

        with patch.dict(os.environ, {'CRON_ENABLED': 'true', 'GOSOM_PROXIES': 'http://user:pass@proxy.local:8080'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', side_effect=gosom), \
                patch('pharmaleads.scraper_cron._encerrar'), patch('pharmaleads.scraper_cron.time.sleep'):
            result = run(store, city=city)
        self.assertEqual(result['inserted'], 1)
        store.checkpoint.assert_called_once_with(city, True, 1, 0)

    def test_timeout_preserves_rows_but_keeps_city_pending(self):
        city = pending_cities({}, 1)[0]
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        store.save.side_effect = lambda rows: (len(rows), 0)

        def gosom(command, **kwargs):
            lines = Path(command[command.index('-input') + 1]).read_text(encoding='utf-8').splitlines()
            with Path(command[command.index('-results') + 1]).open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=['cid', 'title', 'input_id', 'address'])
                writer.writeheader()
                writer.writerow(dict(cid='gosom-timeout', title='Farmácia Parcial',
                                     input_id=lines[0].split(' #!#')[1], address=city))
            return Mock(poll=Mock(return_value=None))

        tempos = iter([0, 1, 2, 3])
        with patch.dict(os.environ, {'CRON_ENABLED': 'true', 'CRON_CITY_SECONDS': '30'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', side_effect=gosom), \
                patch('pharmaleads.scraper_cron.time.monotonic', side_effect=lambda: next(tempos, 40)), \
                patch('pharmaleads.scraper_cron._encerrar'), patch('pharmaleads.scraper_cron.time.sleep'):
            result = run(store, city=city)
        self.assertEqual((result['processed'], result['failed'], result['inserted']), (0, 1, 1))
        store.checkpoint.assert_called_once_with(city, False, 1, 0)

    def test_cron_enriches_sites_with_beautifulsoup_and_reuses_url_cache(self):
        import json
        from pharmaleads.enriquecedor import ContatoSite

        city = pending_cities({}, 1)[0]
        store = Mock()
        store.acquire.return_value = store.enabled.return_value = True
        store.progress.return_value = {}
        store.coverage.return_value = {}
        saved_batches = []

        def capture_save(rows):
            saved_batches.extend(rows)
            return len(rows), 0

        store.save.side_effect = capture_save

        def gosom(command, **kwargs):
            lines = Path(command[command.index('-input') + 1]).read_text(encoding='utf-8').splitlines()
            label = lines[0].split(' #!#')[1]
            with Path(command[command.index('-results') + 1]).open('w', newline='', encoding='utf-8') as f:
                writer = csv.DictWriter(f, fieldnames=['cid', 'title', 'input_id', 'address', 'website'])
                writer.writeheader()
                writer.writerow(dict(cid='g1', title='Filial 1', input_id=label, address=city,
                                     website='https://farmaciaexemplo.com.br'))
                writer.writerow(dict(cid='g2', title='Filial 2', input_id=label, address=city,
                                     website='https://farmaciaexemplo.com.br/'))
            return Mock(poll=Mock(return_value=0))

        fake_static = Mock(side_effect=lambda lead: ContatoSite(
            chave=lead['chave'],
            emails=('contato@farmaciaexemplo.com.br',),
            whatsapp_link='https://wa.me/5511999998888',
            redes_sociais={'instagram': 'https://instagram.com/farmaciaexemplo'},
            cnpj='12345678000195',
        ))

        with patch.dict(os.environ, {'CRON_ENABLED': 'true'}), \
                patch('pharmaleads.scraper_cron.subprocess.Popen', side_effect=gosom), \
                patch('pharmaleads.scraper_cron._coletar_estatico', fake_static), \
                patch('pharmaleads.scraper_cron._encerrar'), patch('pharmaleads.scraper_cron.time.sleep'):
            result = run(store, city=city)

        self.assertEqual(result['inserted'], 2)
        self.assertEqual(fake_static.call_count, 1)
        by_key = {row['chave']: row for row in saved_batches}
        for key in ('g1', 'g2'):
            self.assertEqual(by_key[key]['emails'], 'contato@farmaciaexemplo.com.br')
            self.assertEqual(by_key[key]['whatsapp_link'], 'https://wa.me/5511999998888')
            brutos = json.loads(by_key[key]['dados_brutos'])
            self.assertEqual(brutos['enriquecimento_site']['whatsapp_link'], 'https://wa.me/5511999998888')
        # O CNPJ extraído do site vale para a primeira filial consultada, sem replicar para filiais irmãs.
        self.assertEqual(json.loads(by_key['g1']['dados_brutos']).get('cnpj'), '12345678000195')
        self.assertNotIn('cnpj', json.loads(by_key['g2']['dados_brutos']))


if __name__ == '__main__':
    unittest.main()
