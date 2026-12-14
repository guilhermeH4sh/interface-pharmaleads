"""Cliente da API Render e adaptação dos One-Off Jobs para o painel."""
from __future__ import annotations

import base64
import json
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .supabase import SemRedirecionamento
from .isolation import RENDER_SERVICE_ID

COMANDO_JOB = '/opt/pharmaleads-venv/bin/python -m pharmaleads.render_one_off '
MARCADOR_JOB = 'PHARMALEADS_JOB_STATE '
ATIVOS = ('pending', 'running')
ESTADOS = {'pending': 'queued', 'running': 'in_progress'}
CONCLUSOES = {'succeeded': 'success', 'failed': 'failure', 'canceled': 'cancelled'}
ETAPAS = {'queued', 'preparing', 'searching', 'retrying', 'importing', 'enriching', 'syncing', 'skipping'}


class ErroRender(Exception):
    """Falha de comunicação com o Render, sem expor a credencial."""


def codificar_entrada(entrada: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(entrada, ensure_ascii=False).encode()).decode().rstrip('=')


def decodificar_entrada(texto: str) -> dict:
    if len(texto) > 16_384 or not re.fullmatch(r'[A-Za-z0-9_-]+', texto):
        raise ValueError('Argumento inválido.')
    dados = base64.urlsafe_b64decode(texto + '=' * (-len(texto) % 4))
    entrada = json.loads(dados)
    if not isinstance(entrada, dict):
        raise ValueError('Entrada inválida.')
    return entrada


class RenderJobs:
    def __init__(self, servico: str, chave: str):
        if servico != RENDER_SERVICE_ID or not chave or not chave.isascii():
            raise ErroRender('One-Off Jobs exigem o serviço exclusivo do PharmaLeads e uma credencial válida.')
        self.servico = servico
        self.caminho = f'/services/{servico}/jobs'
        self.chave = chave
        self.opener = build_opener(SemRedirecionamento())

    def _api(self, caminho: str, *, metodo='GET', dados=None, parametros=()):
        # Autoriza operações específicas antes de montar qualquer requisição.
        service = f'/services/{RENDER_SERVICE_ID}'
        job_path = re.fullmatch(re.escape(service) + r'/jobs/(job-[a-zA-Z0-9-]+)(/cancel)?', caminho)
        allowed = ((caminho == service and metodo == 'GET')
                   or (caminho == service + '/jobs' and metodo in ('GET', 'POST'))
                   or (job_path is not None and metodo == ('POST' if job_path[2] else 'GET')))
        if caminho == '/logs' and metodo == 'GET':
            resources = [value for key, value in parametros if key == 'resource']
            if len(resources) == 1 and re.fullmatch(r'job-[a-zA-Z0-9-]+', resources[0]):
                # Confirma a associação do job pelo endpoint do serviço autorizado.
                self._api(f'{service}/jobs/{resources[0]}')
                allowed = True
        if not allowed:
            raise ErroRender('Operação fora do serviço PharmaLeads recusada.')
        url = 'https://api.render.com/v1' + caminho
        if parametros:
            url += '?' + urlencode(parametros)
        headers = {'Authorization': f'Bearer {self.chave}', 'Accept': 'application/json'}
        corpo = None
        if dados is not None:
            corpo = json.dumps(dados).encode()
            headers['Content-Type'] = 'application/json'
        try:
            with self.opener.open(Request(url, data=corpo, method=metodo, headers=headers), timeout=6) as resposta:
                conteudo = resposta.read()
                return json.loads(conteudo) if conteudo else None
        except HTTPError as erro:
            raise ErroRender(f'A API do Render respondeu HTTP {erro.code}.') from None
        except (URLError, OSError, ValueError):
            raise ErroRender('Não foi possível consultar a API do Render. Verifique One-off Jobs antes de repetir um início.') from None

    def _listar(self, parametros):
        return [item['job'] for item in self._api(self.caminho, parametros=parametros) or []]

    def ativos(self) -> list[dict]:
        return self._listar([('limit', 20), *[('status', estado) for estado in ATIVOS]])

    def iniciar(self, entrada: dict) -> dict:
        job = self._api(self.caminho, metodo='POST', dados={
            'planId': 'plan-srv-008',
            'startCommand': COMANDO_JOB + codificar_entrada(entrada),
        })
        return self.resumir(job)

    def buscar_agenda(self, request_id: str) -> dict | None:
        for job in self._listar([('limit', 20)]):
            entrada = self.entrada_do_job(job)
            if entrada and entrada.get('modo') == 'agenda' and entrada.get('request_id') == request_id:
                return self.resumir(job)
        return None

    def cancelar(self, job: dict) -> dict:
        try:
            self._api(f"{self.caminho}/{job['id']}/cancel", metodo='POST')
        except ErroRender:
            atual = self._api(f"{self.caminho}/{job['id']}")
            if atual['status'] in ATIVOS:
                raise
            return self.resumir(atual)
        return {**self.resumir(job), 'status': 'cancelling', 'can_stop': True}

    def status(self) -> dict | None:
        ativos = [job for job in self.ativos() if self.e_coleta(job)]
        if ativos:
            return self.resumir(ativos[0], consultar_progresso=True)
        recentes = self._listar([('limit', 20)])
        job = next((item for item in recentes if self.e_coleta(item)), None)
        return self.resumir(job, consultar_progresso=True) if job else None

    @classmethod
    def e_coleta(cls, job: dict) -> bool:
        """Inclui a coleta manual anterior à integração do painel."""
        return cls.entrada_do_job(job) is not None or 'pharmaleads.cloud_job' in (job.get('startCommand') or '')

    @staticmethod
    def entrada_do_job(job: dict) -> dict | None:
        comando = job.get('startCommand') or ''
        if not comando.startswith(COMANDO_JOB):
            return None
        try:
            return decodificar_entrada(comando[len(COMANDO_JOB):])
        except ValueError:
            return None

    def resumir(self, job: dict, consultar_progresso=False) -> dict:
        entrada = self.entrada_do_job(job)
        acompanhavel = entrada is not None
        entrada = entrada or {}
        modo = entrada.get('modo')
        fila = modo in {'agenda', 'nacional', 'estadual'}
        rodada = int(entrada['rodada']) if fila else 1
        total = int(entrada['total_rodadas']) if fila else 1
        if modo == 'piloto_sites':
            total = int(entrada['limite'])
        if modo == 'piloto_sites':
            titulo = f'Piloto de {total} sites'
        elif modo == 'nacional':
            titulo = f'Nacional {rodada}/{total}'
        elif modo == 'estadual':
            titulo = f"{entrada['uf']} {rodada}/{total}"
        elif modo == 'agenda':
            titulo = f"Agenda {entrada['grupo']}h · {rodada}/{total}"
        else:
            titulo = 'Coleta' if acompanhavel else 'Coleta iniciada fora do painel'
        if entrada.get('resumo'):
            titulo += f" · {entrada['resumo']}"
        estado = job['status']
        status = ESTADOS.get(estado, 'completed')
        total_execucao = total - rodada + 1
        run = {
            'id': job['id'], 'status': status, 'conclusion': CONCLUSOES.get(estado),
            'url': '', 'created_at': job['createdAt'], 'title': titulo,
            'round': rodada, 'total_rounds': total_execucao,
            'can_stop': acompanhavel,
        }
        if modo == 'piloto_sites':
            run.update(pilot_id=entrada['pilot_id'], sites_total=total)
        # O estado terminal do Render confirma que o job terminou, mas não que
        # todas as rodadas planejadas foram executadas. A contagem real vem dos
        # eventos de progresso; não preencher 100% por inferência.
        if estado == 'pending':
            run['completed_rounds'] = 0
        if consultar_progresso and acompanhavel and estado != 'pending':
            run.update(self._progresso(job, total_execucao, status))
        return run

    def _progresso(self, job: dict, total: int, status: str) -> dict:
        try:
            servico = self._api(f'/services/{self.servico}')
            logs = self._api('/logs', parametros=[
                ('ownerId', servico['ownerId']), ('resource', job['id']),
                ('startTime', job['createdAt']), ('direction', 'backward'),
                ('text', MARCADOR_JOB.strip() + '*'), ('limit', 20),
            ])
        except (ErroRender, KeyError):
            return {}
        # A API pode devolver a página cronologicamente mesmo em consultas backward.
        # Usa o evento mais recente, nunca uma contagem antiga dentro da mesma página.
        for log in sorted((logs or {}).get('logs', []),
                          key=lambda item: item.get('timestamp', ''), reverse=True):
            mensagem = log.get('message', '')
            if not mensagem.startswith(MARCADOR_JOB):
                continue
            try:
                dados = json.loads(mensagem[len(MARCADOR_JOB):])
            except ValueError:
                continue
            if not isinstance(dados, dict):
                continue
            progresso = {}
            titulo = dados.get('title')
            if isinstance(titulo, str):
                progresso['title'] = titulo[:220]
            for campo in ('round', 'completed_rounds', 'synced_leads', 'new_supabase_leads',
                          'goal_leads', 'new_leads_per_hour', 'queries_completed',
                          'queries_with_results', 'local_duplicates', 'found_leads',
                          'new_leads', 'with_email', 'without_email', 'skipped_rounds', 'empty_rounds',
                          'sites_done', 'sites_total', 'legacy_new_emails', 'crawl_new_emails',
                          'legacy_new_whatsapp', 'crawl_new_whatsapp'):
                valor = dados.get(campo)
                if type(valor) is int and valor >= 0:
                    if campo == 'completed_rounds':
                        valor = min(valor, total)
                    progresso[campo] = valor
            if isinstance(dados.get('pilot_id'), str):
                progresso['pilot_id'] = dados['pilot_id']
            if status == 'in_progress' and dados.get('stage') in ETAPAS:
                progresso['stage'] = dados['stage']
            if job['status'] == 'failed' and dados.get('failure_reason') in ('empty', 'timeout', 'sync', 'collector'):
                progresso['failure_reason'] = dados['failure_reason']
            return progresso
        return {}
