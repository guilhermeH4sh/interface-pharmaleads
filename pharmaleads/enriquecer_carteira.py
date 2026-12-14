"""Piloto pareado e retomável: os mesmos domínios, sem alterar contatos dos leads."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .buscar_emails_sites import dominio, normalizar
from .config import ErroPharmaLeads
from .enriquecedor import emails_publicos, url_publica
from .site_process import execute_site
from .supabase import Supabase
from .whatsapp_check import published

RUNS, ITEMS = 'pharmaleads_site_pilots', 'pharmaleads_site_pilot_items'
ENGINES = ('legacy', 'crawl4ai')


def now():
    return datetime.now(timezone.utc)


def contact_sets(result):
    emails = {e.casefold() for e in emails_publicos(', '.join(result.get('emails') or []))}
    whatsapp = {phone for link in result.get('whatsapp_links') or [] if (phone := published(link))}
    return emails, whatsapp


def select_sites(rows, limit=200):
    selected = {}
    for row in rows:
        site = normalizar(str(row.get('site') or ''))
        if not site or len(site) > 2048 or not url_publica(site):
            continue
        host = dominio(site)
        evidence = row.get('evidencia')
        evidence = evidence if isinstance(evidence, dict) else {}
        links = [row.get('whatsapp_link'), evidence.get('whatsapp_link'), *(evidence.get('whatsapp_links') or [])]
        baseline = {'emails': emails_publicos(row.get('emails') or ''),
                    'whatsapp_links': [link for link in links if isinstance(link, str) and published(link)]}
        email, whatsapp = contact_sets(baseline)
        score = int(bool(email)) + int(bool(whatsapp))
        candidate = {'domain': host, 'site': site, 'lead_key': row['chave'], 'baseline': baseline,
                     'score': score}
        if host not in selected or (score, row['chave']) < (selected[host]['score'], selected[host]['lead_key']):
            selected[host] = candidate
    ordered = sorted(selected.values(), key=lambda r: (r['score'], hashlib.sha256(r['domain'].encode()).hexdigest()))
    return [{k: v for k, v in row.items() if k != 'score'} for row in ordered[:limit]]


def summarize(items):
    summary = {'sites_total': len(items), 'sites_done': 0, 'paired_sites': 0,
               'sites_crawl_adds_over_legacy': 0, 'crawl_exclusive_emails': 0,
               'crawl_exclusive_whatsapp': 0, 'engines': {engine: {
                   'attempted': 0, 'accessible': 0, 'errors': 0, 'sites_new_email': 0,
                   'sites_new_whatsapp': 0, 'sites_new_contact': 0,
                   'new_emails': 0, 'new_whatsapp': 0, 'seconds': 0, 'peak_rss_bytes': 0,
                   'retries': 0, 'timeouts': 0,
                   'page_visits': 0, 'page_errors': 0,
               } for engine in ENGINES}}
    for item in items:
        results = item.get('results') or {}
        baseline = contact_sets(item['baseline'])
        increments = {}
        for engine in ENGINES:
            result = results.get(engine)
            if result is None:
                continue
            metric = summary['engines'][engine]
            emails, whatsapp = contact_sets(result)
            emails -= baseline[0]
            whatsapp -= baseline[1]
            increments[engine] = (emails, whatsapp)
            metric['attempted'] += 1
            metric['accessible'] += int(bool(result.get('ok')))
            metric['errors'] += int(bool(result.get('erro')))
            metric['retries'] += max(0, result.get('attempts', 1) - 1)
            metric['timeouts'] += int(result.get('erro') == 'TimeoutExpired') + int(result.get('first_error') == 'TimeoutExpired')
            metric['page_visits'] += len(result.get('paginas', []))
            metric['page_errors'] += result.get('page_errors', 0)
            metric['sites_new_email'] += int(bool(emails))
            metric['sites_new_whatsapp'] += int(bool(whatsapp))
            metric['sites_new_contact'] += int(bool(emails or whatsapp))
            metric['new_emails'] += len(emails)
            metric['new_whatsapp'] += len(whatsapp)
            metric['seconds'] = round(metric['seconds'] + result.get('seconds', 0), 3)
            metric['peak_rss_bytes'] = max(metric['peak_rss_bytes'], result.get('peak_rss_bytes', 0))
        if len(increments) == 2:
            summary['paired_sites'] += 1
            extra_email = increments['crawl4ai'][0] - increments['legacy'][0]
            extra_wa = increments['crawl4ai'][1] - increments['legacy'][1]
            summary['crawl_exclusive_emails'] += len(extra_email)
            summary['crawl_exclusive_whatsapp'] += len(extra_wa)
            summary['sites_crawl_adds_over_legacy'] += int(bool(extra_email or extra_wa))
        summary['sites_done'] += int(item.get('state') == 'done')
    return summary


class PilotStore:
    def __init__(self, client=None):
        self.client = client or Supabase()

    def request(self, table, method='GET', filters=None, data=None, prefer=None):
        return self.client._requisicao(method, filters, data, recurso=table, prefer=prefer)

    def get_run(self, pilot_id):
        rows = self.request(RUNS, filters={'id': 'eq.' + pilot_id})
        return rows[0] if rows else None

    def items(self, pilot_id):
        rows, cursor = [], -1
        while len(rows) < 200:
            page = self.request(ITEMS, filters={'pilot_id': 'eq.' + pilot_id, 'order': 'ordinal.asc',
                                               'ordinal': f'gt.{cursor}', 'limit': '200'})
            if not page:
                break
            rows.extend(page)
            cursor = page[-1]['ordinal']
        return rows

    def prepare(self, pilot_id, limit):
        run = self.get_run(pilot_id)
        if run is None:
            rows = self.client.listar_chave('chave,site,emails,whatsapp_link,evidencia:dados_brutos->enriquecimento_site')
            sites = select_sites(rows, limit)
            if len(sites) < limit:
                raise ErroPharmaLeads(f'A base possui apenas {len(sites)} domínios elegíveis para o piloto.')
            # O manifesto é congelado antes da primeira visita e sobrevive ao job.
            self.request(RUNS, 'POST', data={'id': pilot_id, 'site_limit': limit, 'manifest': sites},
                         prefer='resolution=ignore-duplicates,return=minimal')
            run = self.get_run(pilot_id)
        if run['site_limit'] != limit:
            raise ErroPharmaLeads('O tamanho do piloto não pode mudar ao retomar.')
        rows = [{**site, 'pilot_id': pilot_id, 'ordinal': i} for i, site in enumerate(run['manifest'])]
        self.request(ITEMS, 'POST', filters={'on_conflict': 'pilot_id,domain'}, data=rows,
                     prefer='resolution=ignore-duplicates,return=minimal')
        return run

    def claim(self, row):
        if row['state'] == 'done':
            return None
        if row.get('lease_until') and datetime.fromisoformat(row['lease_until'].replace('Z', '+00:00')) > now():
            return None
        token = str(uuid4())
        filters = {'pilot_id': 'eq.' + row['pilot_id'], 'domain': 'eq.' + row['domain'],
                   'lease_token': 'eq.' + row['lease_token'] if row.get('lease_token') else 'is.null'}
        claimed = self.request(ITEMS, 'PATCH', filters, {'state': 'running', 'lease_token': token,
            'lease_until': (now() + timedelta(minutes=10)).isoformat(), 'attempts': row['attempts'] + 1},
            'return=representation')
        if not claimed:
            # Uma resposta ambígua não dispara uma segunda visita concorrente.
            claimed = self.request(ITEMS, filters={'pilot_id': 'eq.' + row['pilot_id'],
                'domain': 'eq.' + row['domain'], 'lease_token': 'eq.' + token})
        return claimed[0] if claimed else None

    def save(self, row, results, done=False, release=False):
        filters = {'pilot_id': 'eq.' + row['pilot_id'], 'domain': 'eq.' + row['domain'],
                   'lease_token': 'eq.' + row['lease_token']}
        data = {'results': results, 'state': 'done' if done else 'running', 'updated_at': now().isoformat()}
        if done:
            data['lease_until'] = None
        if release:
            data.update(state='pending', lease_until=None, lease_token=None)
        saved = self.request(ITEMS, 'PATCH', filters, data, 'return=representation')
        if not saved:
            raise ErroPharmaLeads('A posse do item expirou; resultado não sobrescrito.')

    def finish(self, pilot_id, state, summary):
        self.request(RUNS, 'PATCH', {'id': 'eq.' + pilot_id},
                     {'state': state, 'summary': summary, 'updated_at': now().isoformat()})


def run_pilot(entry, notify, stop, store=None):
    store = store or PilotStore()
    pilot_id, limit = entry['pilot_id'], int(entry['limite'])
    started = time.monotonic()
    previous = store.prepare(pilot_id, limit)
    if previous and previous.get('state') == 'completed' and previous.get('summary', {}).get('sites_done') == limit:
        notify({'title': f'Piloto de sites {limit}/{limit}', 'stage': 'success',
                'completed_rounds': limit, 'sites_done': limit, 'sites_total': limit, 'pilot_id': pilot_id})
        print('PHARMALEADS_PILOT_SUMMARY ' + json.dumps(previous['summary']), flush=True)
        return 0
    previous_wall = (previous or {}).get('summary', {}).get('wall_seconds', 0)
    items = store.items(pilot_id)
    def progress():
        summary = summarize(items)
        notify({'title': f"Piloto de sites {summary['sites_done']}/{limit}", 'stage': 'enriching',
                'round': min(summary['sites_done'] + 1, limit), 'completed_rounds': summary['sites_done'],
                'sites_done': summary['sites_done'], 'sites_total': limit, 'pilot_id': pilot_id,
                'legacy_new_emails': summary['engines']['legacy']['new_emails'],
                'crawl_new_emails': summary['engines']['crawl4ai']['new_emails'],
                'legacy_new_whatsapp': summary['engines']['legacy']['new_whatsapp'],
                'crawl_new_whatsapp': summary['engines']['crawl4ai']['new_whatsapp']})
        return summary
    progress()
    for original in items:
        if stop.is_set():
            break
        row = store.claim(original)
        if row is None:
            continue
        results = dict(row.get('results') or {})
        # Alterna a ordem para reduzir o efeito de aquecimento/caching dos sites.
        engines = ENGINES if row['ordinal'] % 2 == 0 else tuple(reversed(ENGINES))
        for engine in engines:
            if engine in results or stop.is_set():
                continue
            result = execute_site({'chave': row['lead_key'], 'site': row['site']}, engine, stop=stop)
            if stop.is_set():
                break
            if result.get('erro') and not stop.is_set():
                first = result
                result = execute_site({'chave': row['lead_key'], 'site': row['site']}, engine, stop=stop)
                if stop.is_set():
                    break
                result['seconds'] = round(result.get('seconds', 0) + first.get('seconds', 0), 3)
                result['peak_rss_bytes'] = max(result.get('peak_rss_bytes', 0), first.get('peak_rss_bytes', 0))
                result['attempts'] = 2
                result['first_error'] = first.get('erro')
            results[engine] = result
            store.save(row, results)
        store.save(row, results, done=all(engine in results for engine in ENGINES), release=stop.is_set())
        original.update(results=results, state='done' if all(engine in results for engine in ENGINES) else 'running')
        store.finish(pilot_id, 'running', {**summarize(items),
                     'wall_seconds': round(previous_wall + time.monotonic() - started, 3)})
        progress()
    summary = progress()
    summary['wall_seconds'] = round(previous_wall + time.monotonic() - started, 3)
    state = 'completed' if summary['sites_done'] == limit else 'cancelled' if stop.is_set() else 'partial'
    if state == 'completed' and summary['engines']['crawl4ai']['accessible'] == 0:
        state = 'failed'
    store.finish(pilot_id, state, summary)
    notify({'title': f"Piloto de sites {summary['sites_done']}/{limit}",
            'stage': 'success' if state == 'completed' else 'failure',
            'completed_rounds': summary['sites_done'], 'sites_done': summary['sites_done'],
            'sites_total': limit, 'pilot_id': pilot_id})
    print('PHARMALEADS_PILOT_SUMMARY ' + json.dumps(summary), flush=True)
    return 0 if state == 'completed' else 1
