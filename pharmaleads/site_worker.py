"""Processo de navegação sem credenciais; recebe um único lead por stdin."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import time

MARKER = 'PHARMALEADS_SITE_RESULT '


def main():
    engine = sys.argv[1] if len(sys.argv) == 2 else ''
    if engine not in ('legacy', 'crawl4ai'):
        return 2
    lead = json.loads(sys.stdin.read(8192))
    started, peak, stop = time.monotonic(), [0], threading.Event()
    def sample():
        import psutil
        process = psutil.Process()
        while not stop.is_set():
            try:
                rss = process.memory_info().rss + sum(p.memory_info().rss for p in process.children(recursive=True))
                peak[0] = max(peak[0], rss)
            except psutil.Error:
                pass
            stop.wait(0.25)
    monitor = threading.Thread(target=sample, daemon=True)
    monitor.start()
    try:
        if engine == 'crawl4ai':
            from .crawl4ai_sites import collect_pipeline
            result = asyncio.run(collect_pipeline(lead))
        else:
            from .enriquecedor import enriquecer_sites
            found = enriquecer_sites([lead], limite=1, engine='legacy')
            contact = found[0] if found else None
            result = {'ok': contact is not None,
                      'emails': list(contact.emails) if contact else [],
                      'whatsapp_links': list(contact.whatsapp_links) if contact else [],
                      'redes_sociais': contact.redes_sociais if contact else {},
                      'cnpj': contact.cnpj if contact else '',
                      'paginas': lead.get('_trace_pages', []),
                      'evidencias': list(contact.evidencias) if contact else []}
    except Exception as exc:
        # Não imprime traceback, conteúdo de páginas ou endereços com parâmetros privados.
        result = {'ok': False, 'emails': [], 'whatsapp_links': [], 'redes_sociais': {},
                  'paginas': [], 'evidencias': [], 'erro': type(exc).__name__}
    finally:
        stop.set()
        monitor.join(timeout=1)
    result.update(engine=engine, seconds=round(time.monotonic() - started, 3), peak_rss_bytes=peak[0])
    print(MARKER + json.dumps(result, ensure_ascii=False), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
