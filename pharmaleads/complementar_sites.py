"""Complemento Crawl4AI após a coleta, com cache durável e limite próprio."""
from __future__ import annotations

import argparse
import json
import os
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from .buscar_emails_sites import dominio, normalizar
from .enriquecer_carteira import PilotStore, select_sites, contact_sets
from .site_contacts import apply_contacts
from .site_process import execute_site
from .supabase import Supabase


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def accumulate(total, result):
    for key, value in result.items():
        total[key] = total.get(key, 0) + value


def promote_pilot(pilot_id, *, apply=False, store=None):
    store = store or PilotStore()
    run = store.get_run(pilot_id)
    if not run or run['state'] != 'completed':
        raise ValueError('A promoção exige um piloto concluído.')
    items = store.items(pilot_id)
    if len(items) != run['site_limit'] or any(i['state'] != 'done' for i in items):
        raise ValueError('Piloto incompleto; nada promovido.')
    audit = {'run_id': 'pilot:' + pilot_id, 'engine': 'legacy+crawl4ai',
             'checked_at': timestamp(), 'status': 'completed'}
    totals = {'sites': len(items)}
    for item in items:
        results = [item['results'][engine] for engine in ('legacy', 'crawl4ai')]
        item_audit = {**audit, 'status': 'error' if results[1].get('erro') else 'completed'}
        accumulate(totals, apply_contacts(store.client, item['lead_key'], item['site'], results, item_audit, apply=apply))
    print('PHARMALEADS_CONTACT_PROMOTION ' + json.dumps(totals), flush=True)
    return totals


def pending_domains(rows, *, now=None, limit=5):
    now = now or datetime.now(timezone.utc)
    rows = list(rows)
    cached = set()
    for row in rows:
        checkpoint = row.get('checkpoint') or {}
        if not isinstance(checkpoint, dict) or checkpoint.get('version') != 1:
            continue
        site = normalizar(row.get('site') or '')
        if not site or checkpoint.get('site') != site:
            continue
        try:
            checked = datetime.fromisoformat(checkpoint['checked_at'].replace('Z', '+00:00'))
            days = 3 if checkpoint.get('status') == 'error' else 30
            if checked.tzinfo and checked > now - timedelta(days=days):
                cached.add(dominio(site))
        except (KeyError, TypeError, ValueError):
            continue
    eligible = []
    for row in rows:
        site = normalizar(row.get('site') or '')
        if not site or dominio(site) in cached:
            continue
        evidence = row.get('evidencia') or {}
        evidence = evidence if isinstance(evidence, dict) else {}
        baseline = {'emails': [row.get('emails') or ''],
                    'whatsapp_links': [x for x in [row.get('whatsapp_link'), evidence.get('whatsapp_link'),
                        *(evidence.get('whatsapp_links') or [])] if isinstance(x, str)]}
        email, whatsapp = contact_sets(baseline)
        if not (email and whatsapp):
            eligible.append(row)
    return select_sites(eligible, limit)


def run_complement(*, client=None, stop=None, max_sites=5, seconds=180, enabled=None):
    client = client or Supabase()
    stop = stop or threading.Event()
    timer = threading.Timer(seconds, stop.set)
    timer.daemon = True
    timer.start()
    started = time.monotonic()
    totals = {'sites': 0, 'errors': 0}
    try:
        if enabled is not None and not enabled():
            return totals
        rows = []
        columns = 'chave,site,emails,whatsapp_link,evidencia:dados_brutos->enriquecimento_site,checkpoint:dados_brutos->site_complemento'
        for row in client.listar_chave(columns, {'site': 'not.is.null'}):
            if stop.is_set():
                return totals
            rows.append(row)
        candidates = pending_domains(rows, limit=max_sites)
        run_id = 'complement:' + str(uuid4())
        for item in candidates:
            # Não inicia um subprocesso sem orçamento para fechá-lo e salvar o resultado.
            if (stop.is_set() or (enabled is not None and not enabled())
                    or seconds - (time.monotonic() - started) < 85):
                break
            result = execute_site({'chave': item['lead_key'], 'site': item['site']}, 'crawl4ai', stop=stop)
            if stop.is_set():
                break
            audit = {'run_id': run_id, 'engine': 'crawl4ai', 'checked_at': timestamp(),
                     'status': 'error' if result.get('erro') else 'completed'}
            accumulate(totals, apply_contacts(client, item['lead_key'], item['site'], [result], audit))
            totals['sites'] += 1
            totals['errors'] += int(bool(result.get('erro')))
        return totals
    finally:
        timer.cancel()
        totals['seconds'] = round(time.monotonic() - started, 3)
        print('PHARMALEADS_SITE_COMPLEMENT ' + json.dumps(totals), flush=True)


def run_configured_complement(*, enabled=None):
    """Somente One-Off Jobs chamam esta função; nunca o web service de 512 MB."""
    if os.environ.get('SITE_COMPLEMENT_ENABLED', 'true').lower() != 'true':
        return None
    stop, handlers = threading.Event(), {}
    try:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                handlers[sig] = signal.signal(sig, lambda *_: stop.set())
        return run_complement(stop=stop, enabled=enabled)
    except Exception as exc:
        # A etapa adicional não transforma uma coleta já salva em coleta perdida.
        print('PHARMALEADS_SITE_COMPLEMENT ' + json.dumps({'error_type': type(exc).__name__}), flush=True)
        return {'errors': 1}
    finally:
        for sig, handler in handlers.items():
            signal.signal(sig, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pilot')
    parser.add_argument('--apply', action='store_true', help='Promove o piloto; sem esta opção apenas simula.')
    args = parser.parse_args()
    if args.pilot:
        promote_pilot(args.pilot, apply=args.apply)
    else:
        run_configured_complement()


if __name__ == '__main__':
    main()
