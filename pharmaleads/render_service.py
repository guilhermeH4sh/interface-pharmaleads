"""Web Service do Render que supervisiona uma única coleta por vez."""
from __future__ import annotations

import hmac
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit
from uuid import UUID

from .agenda import entrada_agendada
from .cobertura import cobertura_atual, entradas_seguintes, montar_fila
from .cloud_job import FALHA_SINCRONIZACAO, MARCADOR_PROGRESSO, SEM_RESULTADOS, TEMPO_LIMITE
from .gerador import montar_consultas, validar_segmentos
from .config import ErroPharmaLeads
from .render_jobs import ErroRender, RenderJobs

ATIVOS = {'queued', 'in_progress', 'cancelling'}
ETAPAS_RODADA = {'searching', 'retrying', 'importing', 'enriching', 'syncing', 'skipping'}
META_LEADS = 1000
MAX_BODY = 16_384


def prazo_busca(entrada: dict, repeticoes: int = 0) -> int:
    consultas = len(montar_consultas(entrada['locais'].splitlines(), entrada['segmentos'].split(',')))
    minimo = 1500 if entrada['modo'] == 'avulsa' else 600
    calculado = min(3600, max(minimo, 120 + consultas * int(entrada['profundidade']) * 45))
    try:
        configurado = int(os.environ.get('GOSOM_TIMEOUT', str(calculado)))
    except ValueError:
        raise ErroPharmaLeads('GOSOM_TIMEOUT deve ser um número de segundos.') from None
    if not 300 <= configurado <= 3600:
        raise ErroPharmaLeads('GOSOM_TIMEOUT deve ficar entre 300 e 3600 segundos.')
    return min(3600, max(calculado, configurado) * (2 ** repeticoes))


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def validar_entrada(body: dict) -> dict[str, str]:
    """Aceita somente os campos necessários para uma rodada do PharmaLeads."""
    if not isinstance(body, dict):
        raise ErroPharmaLeads('Configuração inválida.')
    if body.get('modo') == 'piloto_sites':
        try:
            limit = int(body.get('limite', 200))
            pilot_id = str(UUID(str(body['pilot_id'])))
        except (ValueError, TypeError, KeyError):
            raise ErroPharmaLeads('Configuração do piloto inválida.') from None
        if not 1 <= limit <= 200 or isinstance(body.get('limite'), bool):
            raise ErroPharmaLeads('O piloto aceita de 1 a 200 sites.')
        return {'modo': 'piloto_sites', 'limite': str(limit), 'pilot_id': pilot_id,
                'resumo': f'Comparação de {limit} sites',
                'request_id': str(body.get('request_id') or pilot_id)[:100]}
    if body.get('modo') == 'agenda':
        try:
            grupo = int(body['grupo'])
            rodada = int(body.get('rodada', 1))
        except (TypeError, ValueError, KeyError):
            raise ErroPharmaLeads('Grupo ou rodada da agenda inválido.') from None
        return entrada_agendada(grupo, rodada, str(body.get('request_id') or '')[:100],
                                dia=body.get('dia'), cidades_por_uf=body.get('cidades_por_uf'),
                                segmentos=body.get('segmentos'))
    segmentos = [item.strip() for item in str(body.get('segmentos', '')).split(',') if item.strip()]
    try:
        profundidade = int(body.get('profundidade', 1))
    except (TypeError, ValueError):
        raise ErroPharmaLeads('Profundidade inválida.') from None
    if body.get('modo') == 'estadual':
        uf = str(body.get('uf', '')).strip().upper()
        if len(uf) != 2 or not segmentos or not 1 <= profundidade <= 3:
            raise ErroPharmaLeads('Informe UF, tipos de estabelecimento e profundidade de 1 a 3.')
        fila = montar_fila(segmentos, uf=uf)
        try:
            rodada = int(body.get('rodada', 1))
        except (TypeError, ValueError):
            raise ErroPharmaLeads('Rodada estadual inválida.') from None
        if not 1 <= rodada <= len(fila):
            raise ErroPharmaLeads('Rodada estadual inválida.')
        locais = fila[rodada - 1]
        return {
            'locais': '\n'.join(locais), 'segmentos': ','.join(segmentos), 'profundidade': str(profundidade),
            'modo': 'estadual', 'uf': uf, 'rodada': str(rodada), 'total_rodadas': str(len(fila)),
            'emails': 'false', 'enriquecer_sites': 'true' if str(body.get('enriquecer_sites')).lower() == 'true' else 'false',
            'resumo': ' · '.join(locais)[:180],
            'request_id': str(body.get('request_id') or f'render-{int(time.time())}')[:100],
        }
    locais = [item.strip() for item in str(body.get('locais', '')).splitlines() if item.strip()]
    if (not locais or len(locais) > 20 or
            any(len(item) > 100 or '#!#' in item or any(ord(c) < 32 for c in item) for item in locais)):
        raise ErroPharmaLeads('Informe de 1 a 20 locais válidos.')
    segmentos = validar_segmentos(segmentos)
    if not segmentos or not 1 <= profundidade <= 10 or len(montar_consultas(locais, segmentos)) > 20:
        raise ErroPharmaLeads('Esta coleta excede os limites permitidos.')
    modo = 'nacional' if body.get('modo') == 'nacional' else 'avulsa'
    rodada = str(body.get('rodada', '1' if modo == 'nacional' else '0'))
    total = str(body.get('total_rodadas', '1' if modo == 'nacional' else '0'))
    if modo == 'nacional':
        try:
            if int(rodada) < 1 or int(total) < int(rodada):
                raise ValueError()
        except ValueError:
            raise ErroPharmaLeads('Rodada nacional inválida.') from None
    return {
        'locais': '\n'.join(dict.fromkeys(locais)),
        'segmentos': ','.join(segmentos),
        'profundidade': str(profundidade),
        'emails': 'true' if str(body.get('emails', 'false')).lower() == 'true' else 'false',
        'enriquecer_sites': 'true' if str(body.get('enriquecer_sites', 'true')).lower() == 'true' else 'false',
        'modo': modo,
        'rodada': rodada,
        'total_rodadas': total,
        'resumo': str(body.get('resumo', ' · '.join(locais)))[:180],
        'request_id': str(body.get('request_id') or f'render-{int(time.time())}')[:100],
    }


class ColetorRender:
    def __init__(self, ao_atualizar=None) -> None:
        self._lock = threading.RLock()
        self._parar = threading.Event()
        self._processo: subprocess.Popen | None = None
        self._run: dict | None = None
        self._ao_atualizar = ao_atualizar
        self._fila: list[list[str]] | None = None

    def status(self) -> dict | None:
        with self._lock:
            return dict(self._run) if self._run else None

    def _preparar(self, entrada: dict) -> dict:
        entrada = validar_entrada(entrada)
        if entrada['modo'] == 'piloto_sites':
            raise ErroPharmaLeads('O piloto de sites exige um One-Off Job isolado.')
        with self._lock:
            if self._run and self._run['status'] in ATIVOS:
                raise ErroPharmaLeads('Já existe uma coleta online em andamento.')
            self._fila = None
            if entrada['modo'] in {'nacional', 'estadual'}:
                try:
                    cobertura = cobertura_atual()
                except (ErroPharmaLeads, OSError):
                    print('Cobertura indisponível; mantendo a ordem do catálogo nesta sessão.', flush=True)
                    cobertura = {}
                self._fila = montar_fila(entrada['segmentos'].split(','),
                                         uf=entrada.get('uf', ''), cobertura=cobertura)
                indice = int(entrada['rodada']) - 1
                if not 0 <= indice < len(self._fila):
                    raise ErroPharmaLeads('Rodada fora da fila de localidades.')
                locais = self._fila[indice]
                entrada.update(locais='\n'.join(locais), resumo=' · '.join(locais)[:180],
                               total_rodadas=str(len(self._fila)))
            self._parar.clear()
            fila = entrada['modo'] != 'avulsa'
            rodada = int(entrada['rodada']) if fila else 1
            self._run = {
                'id': int(time.time() * 1000),
                'status': 'queued',
                'conclusion': None,
                'url': self._url_publica(),
                'created_at': _agora(),
                'title': self._titulo(entrada),
                'stage': 'queued',
                'round': rodada,
                'total_rounds': int(entrada['total_rodadas']) - rodada + 1 if fila else 1,
                'completed_rounds': 0,
                'synced_leads': 0,
                'new_supabase_leads': 0,
            }
            if entrada['modo'] != 'agenda':
                self._run['goal_leads'] = META_LEADS
        return entrada

    def iniciar(self, entrada: dict) -> dict:
        with self._lock:
            entrada = self._preparar(entrada)
            threading.Thread(target=self._executar, args=(entrada,), daemon=True,
                             name='pharmaleads-render-worker').start()
            return dict(self._run)

    def executar_job(self, entrada: dict) -> str:
        entrada = self._preparar(entrada)
        self._executar(entrada)
        return self.status()['conclusion']

    def solicitar_parada(self) -> tuple[bool, dict | None]:
        with self._lock:
            ativo = bool(self._run and self._run['status'] in ATIVOS)
            if ativo:
                self._parar.set()
                self._run['status'] = 'cancelling'
                processo = self._processo
                if processo and processo.poll() is None:
                    try:
                        processo.terminate()
                    except ProcessLookupError:
                        pass
            run = dict(self._run) if self._run else None
        return ativo, run

    @staticmethod
    def _url_publica() -> str:
        hostname = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip()
        return f'https://{hostname}/health' if hostname else ''

    @staticmethod
    def _titulo(entrada: dict) -> str:
        if entrada['modo'] == 'agenda':
            return f"Agenda {entrada['grupo']}h · {entrada['rodada']}/{entrada['total_rodadas']} · {entrada['resumo']}"
        if entrada['modo'] == 'nacional':
            return f"Nacional {entrada['rodada']}/{entrada['total_rodadas']} · {entrada['resumo']}"
        if entrada['modo'] == 'estadual':
            return f"{entrada['uf']} {entrada['rodada']}/{entrada['total_rodadas']} · {entrada['resumo']}"
        return f"Coleta · {entrada['resumo']}"

    def _atualizar(self, **campos) -> None:
        with self._lock:
            if self._run:
                self._run.update(campos)
                if self._ao_atualizar:
                    self._ao_atualizar(dict(self._run))

    @staticmethod
    def _proxima_rodada(entrada: dict, fila=None) -> dict | None:
        if entrada['modo'] == 'avulsa':
            return None
        rodada = int(entrada['rodada'])
        if entrada['modo'] == 'agenda':
            if rodada >= int(entrada['total_rodadas']):
                return None
            return entrada_agendada(int(entrada['grupo']), rodada + 1, entrada['request_id'],
                                    dia=entrada['dia'], cidades_por_uf=entrada['cidades_por_uf'],
                                    segmentos=entrada['segmentos'])
        return entradas_seguintes(rodada, entrada['segmentos'].split(','), entrada['profundidade'],
                                  entrada['emails'], entrada['enriquecer_sites'], entrada['request_id'],
                                  uf=entrada.get('uf', ''), fila=fila)

    def _executar(self, entrada: dict) -> None:
        atual = entrada
        concluidas = puladas = vazias = enviados = novos_supabase = 0
        inicio = time.monotonic()
        resultado = 'success'
        falha = None
        repeticoes_timeout = 0
        try:
            while atual and not self._parar.is_set():
                ambiente = os.environ.copy()
                ambiente.update({
                    'LOCAIS': atual['locais'],
                    'SEGMENTOS': atual['segmentos'],
                    'PROFUNDIDADE': atual['profundidade'],
                    'EMAILS': atual['emails'],
                    'ENRIQUECER_SITES': atual['enriquecer_sites'],
                    # O plano One-Off atual tem 2 GB. Limita a uma sessão em
                    # cada fase para evitar que os navegadores excedam a RAM.
                    'GOSOM_CONCURRENCY': ambiente.get('GOSOM_CONCURRENCY', '1'),
                    'SITE_CONCURRENCY': ambiente.get('SITE_CONCURRENCY', '1'),
                    'GOSOM_MAX_ATTEMPTS': '1' if atual['modo'] != 'avulsa' else '2',
                    'GOSOM_TIMEOUT': str(prazo_busca(atual, repeticoes_timeout)),
                    'GOSOM_BIN': ambiente.get('GOSOM_BIN', '/usr/bin/google-maps-scraper'),
                    'PHARMALEADS_HOME': ambiente.get('PHARMALEADS_HOME', '/tmp/pharmaleads'),
                    'PHARMALEADS_PROGRESS': '1',
                })
                with self._lock:
                    if self._parar.is_set():
                        break
                    rodada = int(atual['rodada']) if atual['modo'] != 'avulsa' else 1
                    self._atualizar(status='in_progress', stage='preparing', round=rodada, title=self._titulo(atual))
                    processo = subprocess.Popen(
                        [sys.executable, '-m', 'pharmaleads.cloud_job'], env=ambiente,
                        stdout=subprocess.PIPE, text=True, encoding='utf-8', errors='replace',
                    )
                    self._processo = processo
                with processo.stdout as saida:
                    for linha in saida:
                        if not linha.startswith(MARCADOR_PROGRESSO):
                            print(linha, end='', flush=True)
                            continue
                        if self._parar.is_set():
                            continue
                        evento = json.loads(linha[len(MARCADOR_PROGRESSO):])
                        etapa = evento.get('stage')
                        if etapa in ETAPAS_RODADA:
                            contagens = {campo: evento[campo] for campo in
                                        ('found_leads', 'new_leads', 'with_email', 'without_email')
                                        if type(evento.get(campo)) is int and evento[campo] >= 0}
                            self._atualizar(stage=etapa, **contagens)
                        elif etapa == 'synced':
                            enviados += evento['synced_leads']
                            self._atualizar(synced_leads=enviados)
                        elif etapa == 'round_complete':
                            novos_supabase += evento.get('new_supabase_leads', 0)
                            duracao = max(time.monotonic() - inicio, 1)
                            self._atualizar(new_supabase_leads=novos_supabase,
                                           new_leads_per_hour=int(novos_supabase * 3600 / duracao),
                                           queries_completed=(self._run or {}).get('queries_completed', 0) + evento.get('queries', 0),
                                           queries_with_results=(self._run or {}).get('queries_with_results', 0) + evento.get('queries_with_results', 0),
                                           local_duplicates=(self._run or {}).get('local_duplicates', 0) + evento.get('local_duplicates', 0))
                codigo = processo.wait()
                with self._lock:
                    self._processo = None
                if self._parar.is_set():
                    break
                if codigo == TEMPO_LIMITE:
                    if repeticoes_timeout < 1:
                        repeticoes_timeout += 1
                        print(f'Prazo excedido na rodada {rodada}; repetindo a mesma rodada '
                              'com prazo ampliado. Resultados parciais foram preservados.', flush=True)
                        self._atualizar(stage='retrying')
                        continue
                    resultado, falha = 'failure', 'timeout'
                    print(f'Rodada {rodada} continua incompleta após a repetição; '
                          'coleta interrompida sem avançar a fila.', flush=True)
                    break
                repeticoes_timeout = 0
                if codigo == SEM_RESULTADOS:
                    vazias += 1
                    concluidas += 1
                    self._atualizar(completed_rounds=concluidas, empty_rounds=vazias)
                    atual = self._proxima_rodada(atual, self._fila)
                    continue
                if codigo != 0:
                    motivo, categoria = {
                        TEMPO_LIMITE: ('Tempo limite na busca', 'timeout'),
                        FALHA_SINCRONIZACAO: ('Falha ao gravar no Supabase', 'sync'),
                    }.get(codigo, (f'Falha (código {codigo})', 'collector'))
                    if resultado == 'success':
                        falha = categoria
                    if atual['modo'] in {'nacional', 'estadual', 'agenda'}:
                        puladas += 1
                        concluidas += 1
                        print(f"{motivo}: pulando rodada {rodada} ({atual['resumo']}).", flush=True)
                        resultado = 'failure'
                        self._atualizar(stage='skipping', completed_rounds=concluidas,
                                       skipped_rounds=puladas, title=self._titulo(atual))
                        atual = self._proxima_rodada(atual, self._fila)
                        continue
                    resultado = 'failure'
                    break
                concluidas += 1
                self._atualizar(completed_rounds=concluidas)
                if atual['modo'] != 'agenda' and novos_supabase >= META_LEADS:
                    print(f'Meta atingida: {novos_supabase} leads únicos novos.', flush=True)
                    break
                atual = self._proxima_rodada(atual, self._fila)
            if resultado == 'success' and concluidas and concluidas == vazias + puladas:
                resultado = 'failure'
                if not puladas:
                    falha = 'empty'
            if (entrada['modo'] != 'agenda' and not self._parar.is_set()
                    and resultado == 'success' and novos_supabase < META_LEADS):
                print(f'Fila concluída: {novos_supabase}/{META_LEADS} leads únicos novos. '
                      'As consultas restantes acabaram; revise o rendimento e amplie as localidades.', flush=True)
        except Exception as exc:  # mantém o servidor vivo e registra o erro nos logs do Render
            print(f'Falha no supervisor da coleta: {exc}', file=sys.stderr, flush=True)
            resultado = 'failure'
            falha = 'collector'
        finally:
            with self._lock:
                self._processo = None
                if self._parar.is_set():
                    resultado = 'cancelled'
                detalhes = {'failure_reason': falha} if resultado == 'failure' and falha else {}
                self._atualizar(status='completed', conclusion=resultado, stage=resultado, **detalhes)


class Handler(BaseHTTPRequestHandler):
    server_version = 'PharmaLeadsRender/1.0'

    def _json(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(data)

    def _autorizado(self) -> bool:
        esperado = os.environ.get('RENDER_COLLECTOR_TOKEN', '')
        recebido = self.headers.get('Authorization', '')
        return bool(esperado) and hmac.compare_digest(recebido, f'Bearer {esperado}')

    def _body(self) -> dict:
        tamanho = int(self.headers.get('Content-Length', '0'))
        if tamanho < 1 or tamanho > MAX_BODY:
            raise ErroPharmaLeads('Configuração muito grande ou vazia.')
        return json.loads(self.rfile.read(tamanho))

    @property
    def coletor(self) -> ColetorRender:
        return self.server.coletor  # type: ignore[attr-defined]

    def _one_off(self, caminho: str) -> None:
        if not self._autorizado():
            self._json(HTTPStatus.UNAUTHORIZED, {'error': 'Token inválido.'})
            return
        try:
            jobs = RenderJobs(os.environ.get('RENDER_SERVICE_ID', ''), self.headers.get('X-Render-Api-Key', ''))
            if caminho == '/v1/jobs/status':
                run = jobs.status()
                anterior = self.coletor.status()
                # Se a API do Render encontrou o job, o status dela é a fonte
                # autoritativa. O estado em memória serve apenas para coletas
                # antigas do Web Service que não aparecem na lista de jobs.
                if anterior and anterior['status'] in ATIVOS and not run:
                    run = anterior
                self._json(HTTPStatus.OK, {'run': run})
                return
            with self.server.lock_jobs:  # type: ignore[attr-defined]
                ativos = jobs.ativos()
                ativo = next((job for job in ativos if jobs.entrada_do_job(job) is not None), None)
                outra_coleta = next((job for job in ativos if jobs.e_coleta(job)), None)
                if caminho == '/v1/jobs/stop':
                    if ativo:
                        run = jobs.cancelar(ativo)
                        cancelling = True
                    elif outra_coleta:
                        # Coletas iniciadas manualmente antes da integração com
                        # o painel também são One-Off Jobs canceláveis no Render.
                        run = jobs.cancelar(outra_coleta)
                        cancelling = True
                    else:
                        cancelling, run = self.coletor.solicitar_parada()
                    self._json(HTTPStatus.ACCEPTED, {'cancelling': cancelling, 'run': run})
                    return
                anterior = self.coletor.status()
                if ativos or (anterior and anterior['status'] in ATIVOS):
                    run = jobs.resumir(outra_coleta) if outra_coleta else anterior
                    self._json(HTTPStatus.CONFLICT, {'error': 'Já existe uma coleta ativa neste serviço do Render.', 'run': run})
                    return
                entrada = validar_entrada(self._body())
                if entrada['modo'] == 'agenda':
                    if entrada['rodada'] != '1' or not entrada['request_id']:
                        raise ErroPharmaLeads('Inicie a agenda na primeira rodada com um identificador.')
                    existente = jobs.buscar_agenda(entrada['request_id'])
                    if existente:
                        self._json(HTTPStatus.ACCEPTED, {'queued': False, 'run': existente})
                        return
                run = jobs.iniciar(entrada)
                self._json(HTTPStatus.ACCEPTED, {'queued': True, 'run': run})
        except ErroRender as exc:
            self._json(HTTPStatus.BAD_GATEWAY, {'error': str(exc)})
        except (ErroPharmaLeads, ValueError) as exc:
            self._json(HTTPStatus.BAD_REQUEST, {'error': str(exc)})

    def do_GET(self) -> None:
        caminho = urlsplit(self.path).path
        if caminho == '/v1/jobs/status':
            self._one_off(caminho)
            return
        if caminho == '/health':
            self._json(HTTPStatus.OK, {'ok': True, 'service': 'pharmaleads-collector'})
            return
        if caminho != '/v1/status':
            self._json(HTTPStatus.NOT_FOUND, {'error': 'Rota não encontrada.'})
            return
        if not self._autorizado():
            self._json(HTTPStatus.UNAUTHORIZED, {'error': 'Token inválido.'})
            return
        self._json(HTTPStatus.OK, {'run': self.coletor.status()})

    def do_POST(self) -> None:
        caminho = urlsplit(self.path).path
        if caminho in ('/v1/jobs/start', '/v1/jobs/stop'):
            self._one_off(caminho)
            return
        if caminho not in ('/v1/start', '/v1/stop'):
            self._json(HTTPStatus.NOT_FOUND, {'error': 'Rota não encontrada.'})
            return
        if not self._autorizado():
            self._json(HTTPStatus.UNAUTHORIZED, {'error': 'Token inválido.'})
            return
        try:
            if caminho == '/v1/start':
                if (os.environ.get('RENDER_SERVICE_ID')
                        and os.environ.get('ALLOW_IN_PROCESS_COLLECTION', 'false').lower() != 'true'):
                    self._json(HTTPStatus.SERVICE_UNAVAILABLE, {
                        'error': 'Coleta direta no Web Service desativada para evitar OOM; use /v1/jobs/start com RENDER_API_KEY.',
                    })
                    return
                run = self.coletor.iniciar(self._body())
                self._json(HTTPStatus.ACCEPTED, {'queued': True, 'run': run})
            else:
                ativo, run = self.coletor.solicitar_parada()
                self._json(HTTPStatus.ACCEPTED, {'cancelling': ativo, 'run': run})
        except (ErroPharmaLeads, json.JSONDecodeError, UnicodeDecodeError) as exc:
            codigo = HTTPStatus.CONFLICT if 'andamento' in str(exc) else HTTPStatus.BAD_REQUEST
            self._json(codigo, {'error': str(exc), 'run': self.coletor.status()})

    def log_message(self, formato: str, *args) -> None:
        print(f'{self.address_string()} - {formato % args}', flush=True)


def main() -> None:
    if not os.environ.get('RENDER_COLLECTOR_TOKEN'):
        raise SystemExit('Configure RENDER_COLLECTOR_TOKEN antes de iniciar o serviço.')
    porta = int(os.environ.get('PORT', '10000'))
    servidor = ThreadingHTTPServer(('0.0.0.0', porta), Handler)
    coletor = ColetorRender()
    servidor.coletor = coletor  # type: ignore[attr-defined]
    servidor.lock_jobs = threading.Lock()  # type: ignore[attr-defined]

    def encerrar(_signum=None, _frame=None):
        coletor.solicitar_parada()
        threading.Thread(target=servidor.shutdown, daemon=True).start()

    if hasattr(signal, 'SIGTERM'):
        signal.signal(signal.SIGTERM, encerrar)
    if hasattr(signal, 'SIGINT'):
        signal.signal(signal.SIGINT, encerrar)
    print(f'Coletor PharmaLeads ouvindo na porta {porta}.', flush=True)
    try:
        servidor.serve_forever()
    finally:
        servidor.server_close()


if __name__ == '__main__':
    main()
