"""Executa as rodadas num One-Off Job separado do serviço web."""
from __future__ import annotations

import json
import signal
import sys
import threading

from .config import ErroPharmaLeads
from .render_jobs import MARCADOR_JOB, decodificar_entrada
from .render_service import ColetorRender


def registrar_progresso(estado: dict) -> None:
    campos = ('title', 'stage', 'round', 'completed_rounds', 'synced_leads',
              'new_supabase_leads', 'goal_leads', 'new_leads_per_hour', 'queries_completed',
              'queries_with_results', 'local_duplicates', 'skipped_rounds',
              'found_leads', 'new_leads', 'with_email', 'without_email', 'empty_rounds', 'failure_reason')
    campos += ('pilot_id', 'sites_done', 'sites_total', 'legacy_new_emails', 'crawl_new_emails',
               'legacy_new_whatsapp', 'crawl_new_whatsapp')
    print(MARCADOR_JOB + json.dumps({campo: estado[campo] for campo in campos if campo in estado}), flush=True)


def main() -> int:
    if len(sys.argv) != 2:
        print('Informe o argumento de configuração do job.', file=sys.stderr)
        return 2
    try:
        entrada = decodificar_entrada(sys.argv[1])
    except ValueError:
        print('Configuração do job inválida.', file=sys.stderr)
        return 2
    if entrada.get('modo') == 'piloto_sites':
        from .enriquecer_carteira import run_pilot
        from .render_service import validar_entrada
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        try:
            return run_pilot(validar_entrada(entrada), registrar_progresso, stop)
        except (ErroPharmaLeads, ValueError) as exc:
            print(f'Piloto preservado; execução interrompida: {exc}', file=sys.stderr)
            return 1
    coletor = ColetorRender(ao_atualizar=registrar_progresso)
    signal.signal(signal.SIGTERM, lambda *_: coletor.solicitar_parada())
    signal.signal(signal.SIGINT, lambda *_: coletor.solicitar_parada())
    try:
        if coletor.executar_job(entrada) != 'success':
            return 1
        from .complementar_sites import run_configured_complement
        run_configured_complement()
        return 0
    except (ErroPharmaLeads, ValueError) as exc:
        print(f'Configuração do job inválida: {exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
