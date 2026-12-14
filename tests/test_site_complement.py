import copy
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, MagicMock, patch

from pharmaleads.site_contacts import apply_contacts, merge_patch, verified_contacts, merge_evidence
from pharmaleads.complementar_sites import pending_domains, promote_pilot, run_complement, run_configured_complement


SITE = 'https://farmaciareal.com.br/'
AUDIT = {'run_id': 'pilot:123', 'engine': 'legacy+crawl4ai', 'checked_at': '2026-12-14T20:00:00+00:00', 'status': 'completed'}


def result():
    return {'emails': ['Contato@farmaciareal.com.br', '99663-4747@clinica.homepet'],
            'whatsapp_links': ['https://api.whatsapp.com/send?phone=5511999998888'],
            'evidencias': [
                {'campo': 'email', 'valor': 'Contato@farmaciareal.com.br', 'url': SITE + 'contato'},
                {'campo': 'email', 'valor': '99663-4747@clinica.homepet', 'url': SITE},
                {'campo': 'whatsapp_link', 'valor': 'https://api.whatsapp.com/send?phone=5511999998888', 'url': SITE}]}


def row():
    return {'chave': 'a', 'site': SITE, 'telefone': '1133334444', 'emails': '', 'whatsapp_link': '',
            'score_contato': 2, 'dados_brutos': {'crm': {'status': 'respondido'}, 'cnpj': 'original',
                'whatsapp_verificacao': {'estado': 'confirmado', 'numero': '551133334444'}}}


class SiteContactTests(unittest.TestCase):
    def test_future_collection_keeps_extra_contacts_and_primary(self):
        previous = {'emails': ['EXTRA@farmaciareal.com.br'],
                    'whatsapp_link': 'https://wa.me/551133334444',
                    'whatsapp_links': ['https://wa.me/551133334444', 'https://wa.me/5511999998888'],
                    'evidencias': [{'campo': 'email', 'valor': 'extra@farmaciareal.com.br', 'url': SITE}]}
        incoming = {'emails': ['extra@farmaciareal.com.br', 'novo@farmaciareal.com.br'],
                    'whatsapp_link': 'https://wa.me/5511988877777',
                    'whatsapp_links': ['https://api.whatsapp.com/send?phone=5511999998888']}
        merged = merge_evidence(previous, incoming)
        self.assertEqual(len(merged['whatsapp_links']), 3)
        self.assertIn(incoming['whatsapp_link'], merged['whatsapp_links'])
        self.assertEqual(len(merged['emails']), 2)
        self.assertEqual(merged['whatsapp_link'], previous['whatsapp_link'])
        self.assertEqual(merged['evidencias'], previous['evidencias'])

    def test_only_supported_values_with_same_domain_evidence(self):
        data = result()
        data['emails'].append('fora@outrarede.com.br')
        data['evidencias'].append({'campo': 'email', 'valor': 'fora@outrarede.com.br', 'url': 'https://outrarede.com.br/'})
        emails, links, sources = verified_contacts(SITE, [data, data])
        self.assertEqual(emails, ['contato@farmaciareal.com.br'])
        self.assertEqual(links, ['https://wa.me/5511999998888'])
        self.assertEqual(len(sources), 2)

    def test_merge_keeps_crm_cnpj_confirmation_and_primary_whatsapp(self):
        original = row()
        original['emails'] = 'ANTIGO@farmaciareal.com.br'
        original['whatsapp_link'] = 'https://wa.me/551133334444'
        untouched = copy.deepcopy(original)
        patch_data, metrics = merge_patch(original, SITE, [result()], AUDIT)
        self.assertEqual(original, untouched)
        self.assertEqual(patch_data['emails'], 'ANTIGO@farmaciareal.com.br, contato@farmaciareal.com.br')
        self.assertEqual(patch_data['whatsapp_link'], original['whatsapp_link'])
        for field in ('crm', 'cnpj', 'whatsapp_verificacao'):
            self.assertEqual(patch_data['dados_brutos'][field], original['dados_brutos'][field])
        self.assertEqual(metrics, {'emails_added': 1, 'whatsapp_added': 1})
        self.assertEqual(set(patch_data), {'emails', 'whatsapp_link', 'dados_brutos', 'score_contato'})

    def test_second_promotion_is_noop_even_with_new_wall_time(self):
        original = row()
        patch_data, _ = merge_patch(original, SITE, [result()], AUDIT)
        original.update(patch_data)
        data, metrics = merge_patch(original, SITE, [result(), result()], {**AUDIT, 'checked_at': '2026-12-15T20:00:00+00:00'})
        self.assertIsNone(data)
        self.assertEqual(metrics, {'emails_added': 0, 'whatsapp_added': 0, 'unchanged': 1})

    def test_whatsapp_alias_and_email_case_do_not_duplicate(self):
        original = row()
        original.update(emails='CONTATO@farmaciareal.com.br', whatsapp_link='https://web.whatsapp.com/send?phone=5511999998888')
        data, metrics = merge_patch(original, SITE, [result()], AUDIT)
        self.assertEqual(metrics, {'emails_added': 0, 'whatsapp_added': 0})
        self.assertEqual(data['emails'], original['emails'])
        self.assertEqual(len(data['dados_brutos']['enriquecimento_site']['whatsapp_links']), 1)

    def test_site_changed_or_result_without_evidence_is_not_promoted(self):
        data, metrics = merge_patch(row(), 'https://outra.com.br/', [result()], AUDIT)
        self.assertIsNone(data)
        self.assertEqual(metrics, {'skipped_site_changed': 1})
        data, metrics = merge_patch(row(), SITE, [{'emails': ['semfonte@farmaciareal.com.br']}], AUDIT)
        self.assertEqual(data['emails'], '')
        self.assertNotIn('enriquecimento_site', data['dados_brutos'])

    def test_optimistic_conflict_reloads_preserving_recent_edits(self):
        first = row()
        recent = copy.deepcopy(first)
        recent['dados_brutos']['crm']['note'] = 'edição concorrente'
        client = Mock()
        client._requisicao.side_effect = [[first], False, [recent], True]
        metrics = apply_contacts(client, 'a', SITE, [result()], AUDIT)
        self.assertEqual(metrics['updated'], 1)
        args = client._requisicao.call_args.kwargs
        self.assertEqual(args['dados']['p_after']['dados_brutos']['crm']['note'], 'edição concorrente')
        self.assertEqual(args['recurso'], 'rpc/pharmaleads_merge_site_contacts')

    def test_preview_never_writes(self):
        client = Mock()
        client._requisicao.return_value = [row()]
        self.assertEqual(apply_contacts(client, 'a', SITE, [result()], AUDIT, apply=False)['would_update'], 1)
        client._requisicao.assert_called_once()

    def test_idempotent_apply_does_not_call_rpc(self):
        current = row()
        current.update(merge_patch(current, SITE, [result()], AUDIT)[0])
        client = Mock()
        client._requisicao.return_value = [current]
        metrics = apply_contacts(client, 'a', SITE, [result()], AUDIT)
        self.assertEqual(metrics['unchanged'], 1)
        client._requisicao.assert_called_once()


class ComplementTests(unittest.TestCase):
    def test_oneoff_runs_complement_once_only_after_success(self):
        from pharmaleads.render_one_off import main
        for status in ('success', 'failure', 'cancelled'):
            with self.subTest(status=status), patch('sys.argv', ['job', 'config']), patch(
                'pharmaleads.render_one_off.decodificar_entrada', return_value={'modo': 'avulsa'}), patch(
                'pharmaleads.render_one_off.ColetorRender') as collector, patch(
                'pharmaleads.render_one_off.signal.signal'), patch(
                'pharmaleads.complementar_sites.run_configured_complement') as extra:
                collector.return_value.executar_job.return_value = status
                self.assertEqual(main(), 0 if status == 'success' else 1)
                self.assertEqual(extra.call_count, int(status == 'success'))

    def test_cron_upsert_merges_existing_evidence_while_holding_row_lock(self):
        from pharmaleads.scraper_store import ScraperStore
        store = ScraperStore.__new__(ScraperStore)
        store.locked = True
        store.conn = MagicMock()
        store.conn.execute.side_effect = [[('a', {'enriquecimento_site': {
            'whatsapp_links': ['https://wa.me/5511999998888']}})], [], []]
        store.save([{'chave': 'a', 'dados_brutos': {'fonte_dados': 'Google Maps',
            'enriquecimento_site': {'emails': ['contato@farmaciareal.com.br']}}}])
        calls = store.conn.execute.call_args_list
        self.assertIn('FOR UPDATE', calls[0].args[0])
        import json
        payload = json.loads(calls[1].args[1][0])
        evidence = payload[0]['dados_brutos']['enriquecimento_site']
        self.assertEqual(evidence['whatsapp_links'], ['https://wa.me/5511999998888'])
        self.assertEqual(evidence['emails'], ['contato@farmaciareal.com.br'])

    def test_domain_cache_applies_to_other_representatives_with_ttl(self):
        now = datetime(2026, 12, 14, tzinfo=timezone.utc)
        recent = {'run_id': 'x', 'site': SITE, 'version': 1, 'checked_at': '2026-12-13T00:00:00Z', 'status': 'completed'}
        a, b = row(), {**row(), 'chave': 'b', 'site': SITE + 'loja2'}
        a['checkpoint'] = recent
        self.assertEqual(pending_domains([a, b], now=now), [])
        a['checkpoint'] = {**recent, 'checked_at': '2026-11-01T00:00:00Z'}
        self.assertEqual(len(pending_domains([a, b], now=now)), 1)

    def test_failures_retry_after_three_days_and_full_contacts_are_skipped(self):
        now = datetime(2026, 12, 14, tzinfo=timezone.utc)
        a = row()
        a['checkpoint'] = {'site': SITE, 'version': 1, 'checked_at': '2026-12-10T00:00:00Z', 'status': 'error'}
        self.assertEqual(len(pending_domains([a], now=now)), 1)
        a.update(emails='a@farmaciareal.com.br', whatsapp_link='https://wa.me/5511999998888')
        self.assertEqual(pending_domains([a], now=now), [])

    def test_cancelled_run_does_not_start_browser(self):
        import threading
        stop = threading.Event()
        stop.set()
        client = Mock()
        client.listar_chave.return_value = [row()]
        with patch('pharmaleads.complementar_sites.execute_site') as execute:
            run_complement(client=client, stop=stop)
        execute.assert_not_called()

    def test_single_complement_call_and_checkpoint_no_legacy_revisit(self):
        client = Mock()
        client.listar_chave.return_value = [row()]
        with patch('pharmaleads.complementar_sites.execute_site', return_value=result()) as execute, patch(
            'pharmaleads.complementar_sites.apply_contacts', return_value={'emails_added': 1}) as apply:
            metrics = run_complement(client=client)
        self.assertEqual(metrics['sites'], 1)
        self.assertEqual(execute.call_args.args[1], 'crawl4ai')
        self.assertEqual(apply.call_args.args[4]['status'], 'completed')
        execute.assert_called_once()

    def test_pilot_must_be_complete_before_any_writes(self):
        store = Mock()
        store.get_run.return_value = {'state': 'running'}
        with self.assertRaises(ValueError):
            promote_pilot('x', apply=True, store=store)
        store.client._requisicao.assert_not_called()

    def test_optional_phase_failure_does_not_lose_successful_collection(self):
        with patch('pharmaleads.complementar_sites.run_complement', side_effect=RuntimeError('secret')), patch.dict(
            'os.environ', {'SITE_COMPLEMENT_ENABLED': 'true'}):
            self.assertEqual(run_configured_complement(), {'errors': 1})

    def test_disable_is_respected(self):
        with patch('pharmaleads.complementar_sites.run_complement') as run, patch.dict(
            'os.environ', {'SITE_COMPLEMENT_ENABLED': 'false'}):
            self.assertIsNone(run_configured_complement())
        run.assert_not_called()

    def test_database_kill_switch_prevents_navigation(self):
        client = Mock()
        with patch('pharmaleads.complementar_sites.execute_site') as execute:
            metrics = run_complement(client=client, enabled=lambda: False)
        self.assertEqual(metrics['sites'], 0)
        client.listar_chave.assert_not_called()
        execute.assert_not_called()
