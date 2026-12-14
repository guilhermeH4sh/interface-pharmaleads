"""Isola o navegador e limita duração/saída por site e mecanismo."""
import json
import os
import subprocess
import sys
import tempfile
import time

from .cloud_job import _encerrar
from .isolation import browser_environment

MARKER = 'PHARMALEADS_SITE_RESULT '


def execute_site(lead: dict, engine: str, stop=None) -> dict:
    if engine not in ('legacy', 'crawl4ai'):
        raise ValueError('Mecanismo inválido.')
    cache = tempfile.TemporaryDirectory(prefix='pharmaleads-site-')
    environment = {**browser_environment(), 'CRAWL4_AI_BASE_DIRECTORY': cache.name,
                   'LITELLM_LOCAL_MODEL_COST_MAP': 'True', 'CRAWL4AI_NO_CLOUD_NOTICE': '1',
                   'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1', 'PYTHONUNBUFFERED': '1'}
    process = subprocess.Popen([sys.executable, '-m', 'pharmaleads.site_worker', engine],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', env=environment, start_new_session=os.name == 'posix')
    try:
        started = time.monotonic()
        payload = json.dumps({'chave': lead['chave'], 'site': lead['site']})
        while True:
            if stop is not None and stop.is_set():
                raise InterruptedError()
            try:
                output, _ = process.communicate(payload, timeout=1)
                break
            except subprocess.TimeoutExpired:
                payload = None  # Nunca escreve o mesmo lead duas vezes no stdin.
                if time.monotonic() - started >= 75:
                    raise
        if len(output) > 1024 * 1024:
            raise ValueError('Saída acima do limite.')
        for line in reversed(output.splitlines()):
            if line.startswith(MARKER):
                result = json.loads(line[len(MARKER):])
                if isinstance(result, dict):
                    return result
        raise ValueError('Worker sem resultado.')
    except subprocess.TimeoutExpired:
        return {'ok': False, 'engine': engine, 'erro': 'TimeoutExpired', 'emails': [],
                'whatsapp_links': [], 'seconds': 75, 'peak_rss_bytes': 0}
    except InterruptedError:
        return {'ok': False, 'engine': engine, 'erro': 'Cancelled', 'emails': [],
                'whatsapp_links': [], 'seconds': 0, 'peak_rss_bytes': 0}
    except (ValueError, OSError):
        return {'ok': False, 'engine': engine, 'erro': 'WorkerError', 'emails': [],
                'whatsapp_links': [], 'seconds': 0, 'peak_rss_bytes': 0}
    finally:
        _encerrar(process)
        cache.cleanup()
