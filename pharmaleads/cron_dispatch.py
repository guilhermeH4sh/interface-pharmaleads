"""Dispara o executor isolado em One-Off Job de 2 GB e acompanha o resultado."""
import os
import time

from .isolation import RENDER_SERVICE_ID
from .render_jobs import ErroRender, RenderJobs


def dispatch(client, *, test=False):
    if client.ativos():
        print('Coleta adiada: já existe job ativo.', flush=True)
        return 0
    limits = ('CRON_MAX_CITIES=1 CRON_MAX_SECONDS=240' if test
              else 'CRON_MAX_CITIES=9 CRON_MAX_SECONDS=900')
    command = ('env CRON_ENABLED=true CRON_DEPTH=2 CRON_CITY_SECONDS=180 '
               + limits + ' /opt/pharmaleads-venv/bin/python -m pharmaleads.scraper_cron')
    if test:
        command += ' --city "Votorantim, SP"'
    # Nunca repetir POST após resposta ambígua: poderia duplicar o job.
    job = client._api(client.caminho, metodo='POST', dados={
        'planId': 'plan-srv-008', 'startCommand': command,
    })
    job_id = job['id']
    print(f'Job isolado iniciado: {job_id}', flush=True)
    # Reserva independente para o complemento sem roubar tempo das cidades.
    deadline = time.monotonic() + (660 if test else 1320)
    falhas_consulta = 0
    while time.monotonic() < deadline:
        try:
            current = client._api(f'{client.caminho}/{job_id}')
            falhas_consulta = 0
        except ErroRender:
            falhas_consulta += 1
            if falhas_consulta >= 3:
                raise
            time.sleep(10)
            continue
        if current['status'] not in ('pending', 'running'):
            print(f'Job {job_id}: {current["status"]}', flush=True)
            return 0 if current['status'] == 'succeeded' else 1
        time.sleep(10)
    client._api(f'{client.caminho}/{job_id}/cancel', metodo='POST')
    print(f'Job {job_id}: prazo excedido; cancelamento solicitado.', flush=True)
    return 1


def main():
    if os.environ.get('CRON_DISPATCH_ENABLED', 'false').lower() != 'true':
        print('Disparo automático desligado.', flush=True)
        return 0
    try:
        client = RenderJobs(RENDER_SERVICE_ID, os.environ.get('RENDER_API_KEY', ''))
        return dispatch(client, test=os.environ.get('CRON_DISPATCH_TEST', 'false').lower() == 'true')
    except Exception as exc:
        print(f'Falha no agendador: {type(exc).__name__}. Verifique One-Off Jobs antes de repetir.', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
