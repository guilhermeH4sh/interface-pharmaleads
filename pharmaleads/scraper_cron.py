"""Cron isolado: Gosom, checkpoint persistente e somente banco PharmaLeads."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from .agenda import municipios_por_uf
from .banco import Banco
from .buscar_emails_sites import normalizar as normalizar_url
from .cloud_job import _encerrar
from .cobertura import priorizar_locais
from .config import ErroPharmaLeads, SEGMENTOS_PADRAO
from .enriquecedor import ContatoSite, _coletar_estatico, url_publica
from .gerador import montar_consultas
from .scraper_store import ScraperStore


SCHEDULE_UTC_HOURS = (10, 16, 22)


class StopRun(Exception):
    pass


def log(event: str, **data) -> None:
    print(json.dumps({'event': event, **data}, ensure_ascii=False), flush=True)


def bounded(name: str, default: int, low: int, high: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except ValueError:
        value = 0
    if not low <= value <= high:
        raise ErroPharmaLeads(f'{name} deve ficar entre {low} e {high}.')
    return value


def scheduled_group(now: datetime | None = None) -> int:
    """Identifica a janela do cron em UTC, inclusive nos minutos seguintes ao disparo."""
    hour = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).hour
    return max((index for index, scheduled in enumerate(SCHEDULE_UTC_HOURS)
                if hour >= scheduled), default=2)


def pending_cities(progress: dict, limit: int, city: str | None = None,
                   group: int | None = None, coverage: dict | None = None) -> list[str]:
    catalog = municipios_por_uf()
    if coverage is not None:
        catalog = {uf: priorizar_locais(list(cities), coverage) for uf, cities in catalog.items()}
    if group is not None and group not in range(len(SCHEDULE_UTC_HOURS)):
        raise ErroPharmaLeads('Grupo de estados inválido.')
    states = sorted(catalog)
    if group is not None:
        states = [uf for index, uf in enumerate(states) if index % len(SCHEDULE_UTC_HOURS) == group]
    if group is None:
        cities = [name for uf in states for name in catalog[uf]]
    else:
        # Alterna as UFs da sessão para uma cidade lenta não monopolizar o prazo.
        cities = [catalog[uf][index] for index in range(max(map(len, (catalog[uf] for uf in states))))
                  for uf in states if index < len(catalog[uf])]
    if city:
        if city not in (name for uf in catalog for name in catalog[uf]):
            raise ErroPharmaLeads('Cidade não pertence ao catálogo IBGE.')
        cities = [city]
    pending = [name for name in cities if not any(progress.get(name, (False, False)))]
    return pending[:limit] if limit else pending


def enrich_local_sites(local: Banco, site_cache: dict[str, tuple | None], check) -> int:
    candidatos = [dict(r) for r in local.con.execute(
        "SELECT chave, site FROM lugares WHERE site <> '' ORDER BY chave"
    ).fetchall()]
    if not candidatos:
        return 0
    grupos: dict[str, list[dict]] = {}
    enriched = 0
    for lead in candidatos:
        url = normalizar_url(str(lead['site']))
        if not url or not url_publica(url):
            continue
        if url in site_cache:
            cached = site_cache[url]
            if cached is not None:
                emails, whatsapp_link, redes, whatsapp_links = cached
                enriched += int(local.registrar_enriquecimento(ContatoSite(
                    chave=lead['chave'], emails=emails,
                    whatsapp_link=whatsapp_link, redes_sociais=redes, cnpj='', whatsapp_links=whatsapp_links,
                )))
        else:
            grupos.setdefault(url, []).append({**lead, 'site': url})
    if not grupos:
        return enriched
    check()
    ineditos = [grupo[0] for grupo in list(grupos.values())[:40]]
    with ThreadPoolExecutor(max_workers=min(4, len(ineditos))) as pool:
        for lead0, contato in zip(ineditos, pool.map(_coletar_estatico, ineditos)):
            url = lead0['site']
            if contato is not None:
                site_cache[url] = (contato.emails, contato.whatsapp_link, dict(contato.redes_sociais), contato.whatsapp_links)
                enriched += int(local.registrar_enriquecimento(contato))
                for extra in grupos[url][1:]:
                    enriched += int(local.registrar_enriquecimento(ContatoSite(
                        chave=extra['chave'], emails=contato.emails,
                        whatsapp_link=contato.whatsapp_link,
                        redes_sociais=dict(contato.redes_sociais), cnpj='', whatsapp_links=contato.whatsapp_links,
                    )))
            else:
                site_cache[url] = None
    return enriched


def run(store, *, city=None, group=None) -> dict:
    max_seconds = bounded('CRON_MAX_SECONDS', 900, 60, 900)
    city_seconds = bounded('CRON_CITY_SECONDS', 180, 30, 180)
    # Zero remove o teto artificial de cidades; o prazo total continua obrigatório.
    catalog_size = sum(map(len, municipios_por_uf().values()))
    max_cities = bounded('CRON_MAX_CITIES', 0, 0, catalog_size)
    depth = bounded('CRON_DEPTH', 3, 1, 10)
    deadline = time.monotonic() + max_seconds
    totals = dict(processed=0, failed=0, inserted=0, updated=0)
    if not store.acquire():
        log('skipped', reason='another_run_holds_lock')
        return totals
    stopped = False
    previous = {}

    def stop(*_):
        nonlocal stopped
        stopped = True

    def check():
        if stopped or time.monotonic() >= deadline:
            raise StopRun('signal_or_total_timeout')
        if os.environ.get('CRON_ENABLED', 'false').lower() != 'true' or not store.enabled():
            raise StopRun('kill_switch')

    for sig in (signal.SIGTERM, signal.SIGINT):
        previous[sig] = signal.signal(sig, stop)
    try:
        check()
        group = scheduled_group() if group is None else group
        cities = pending_cities(store.progress(), max_cities, city, group, store.coverage())
        site_cache: dict[str, tuple | None] = {}
        log('started', cities=len(cities), group=group, max_seconds=max_seconds, depth=depth)
        for name in cities:
            check()
            inserted = updated = 0
            with tempfile.TemporaryDirectory(prefix='pharmaleads-cron-') as folder:
                base = Path(folder)
                csv = base / 'results.csv'
                queries = montar_consultas([name], SEGMENTOS_PADRAO)
                (base / 'input.txt').write_text('\n'.join(queries) + '\n', encoding='utf-8')
                command = [os.environ.get('GOSOM_BIN', '/usr/bin/google-maps-scraper'),
                           '-input', str(base / 'input.txt'), '-results', str(csv),
                           '-c', '1', '-depth', str(depth), '-lang', 'pt-BR',
                           '-exit-on-inactivity', '30s']
                proxies = os.environ.get('GOSOM_PROXIES', '').strip()
                if proxies:
                    command.extend(['-proxies', proxies])
                log('city_started', city=name, queries=len(queries))
                # O navegador não precisa das credenciais do banco ou do Render.
                browser_env = {k: v for k, v in os.environ.items() if k.upper() in {
                    'PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP',
                    'TMPDIR', 'LOCALAPPDATA', 'APPDATA', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH',
                    'PLAYWRIGHT_BROWSERS_PATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
                }}
                browser_env['DISABLE_TELEMETRY'] = '1'
                process = subprocess.Popen(command, env=browser_env, start_new_session=os.name == 'posix')
                city_deadline = time.monotonic() + city_seconds
                process_ok = False
                try:
                    while process.poll() is None:
                        check()
                        if time.monotonic() >= city_deadline:
                            break
                        try:
                            process.wait(timeout=min(5, max(0.1, city_deadline - time.monotonic())))
                        except subprocess.TimeoutExpired:
                            pass
                    process_ok = process.poll() == 0
                finally:
                    # Inclui os processos Chromium restantes no grupo do Gosom.
                    _encerrar(process)
                check()
                csv_has_data = csv.is_file() and csv.stat().st_size > 0
                imported_any = False
                if csv_has_data:
                    if csv.stat().st_size > 20 * 1024 * 1024:
                        raise ErroPharmaLeads('CSV acima de 20 MB; cidade permanece pendente.')
                    local = Banco(base / 'leads.db')
                    try:
                        found, repeated = local.importar_csv(csv, sincronizar=False)
                        imported_any = (found + repeated) > 0
                        enriched = 0
                        if imported_any and deadline - time.monotonic() > 25:
                            enriched = enrich_local_sites(local, site_cache, check)
                        cursor = local.con.execute('SELECT * FROM lugares ORDER BY chave')
                        while records := cursor.fetchmany(50):
                            check()
                            new, changed = store.save([dict(r) for r in records])
                            inserted += new
                            updated += changed
                            totals['inserted'] += new
                            totals['updated'] += changed
                            log('batch_saved', city=name, inserted=new, updated=changed, enriched=enriched)
                            # Limita a no máximo 600 registros/minuto, além do tempo do banco.
                            time.sleep(5)
                    finally:
                        local.fechar()
                check()
                # CSV parcial não comprova que todas as consultas da cidade terminaram.
                # Preserva os leads, mas mantém a cidade pendente para outra sessão.
                success = process_ok and csv_has_data and imported_any
                store.checkpoint(name, success, inserted, updated)
                totals['processed' if success else 'failed'] += 1
                log('city_finished', city=name, success=success, inserted=inserted, updated=updated)
    except StopRun as exc:
        totals['stopped'] = str(exc)
        log('stopped', reason=str(exc))
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        log('finished', **totals)
    return totals


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--city', help='Limita a uma cidade exata do catálogo, por exemplo Sorocaba, SP.')
    args = parser.parse_args()
    if os.environ.get('CRON_ENABLED', 'false').lower() != 'true':
        log('skipped', reason='CRON_ENABLED_false')
        return 0
    store = None
    try:
        store = ScraperStore(os.environ.get('CRON_DATABASE_PASSWORD', ''))
        result = run(store, city=args.city)
        if result['processed'] and not result.get('stopped'):
            from .whatsapp_check import run_configured_check
            whatsapp_result = run_configured_check()
            if whatsapp_result is not None:
                log('whatsapp_finished', **whatsapp_result)
        return int(result['failed'] > 0 or bool(result.get('stopped')))
    except Exception as exc:
        # Drivers podem incluir DSN/host nas exceções. Não registrar sua mensagem.
        log('failed', error_type=type(exc).__name__)
        return 1
    finally:
        if store:
            store.close()


if __name__ == '__main__':
    raise SystemExit(main())
