"""Verificação de contas WhatsApp (Z-API ou Evolution API gratuita), sem envio de mensagens."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, parse_qs, quote
from urllib.request import Request, build_opener

from .supabase import Supabase, SemRedirecionamento
from .config import ErroPharmaLeads


def number(value):
    digits = re.sub(r'\D', '', value or '')
    if len(digits) in (10, 11):
        digits = '55' + digits
    return digits if re.fullmatch(r'55[1-9][0-9]{9,10}', digits) else None


def published(link):
    try:
        p = urlsplit(link or '')
        if p.scheme != 'https' or p.username or p.password or p.port not in (None, 443):
            return None
        if p.hostname == 'wa.me' and re.fullmatch(r'/[0-9]+/?', p.path):
            return number(p.path)
        if p.hostname in ('api.whatsapp.com', 'web.whatsapp.com', 'whatsapp.com') and p.path == '/send':
            return number(parse_qs(p.query).get('phone', [''])[0])
    except ValueError:
        pass
    return None


def candidates(row):
    """Candidatos com evidência, seguidos dos telefones cadastrados, sem duplicatas."""
    raw = row.get('dados_brutos') or {}
    evidence = raw.get('enriquecimento_site') or {}
    found = []

    def add(phone, source, url=None):
        if phone and all(item['numero'] != phone for item in found):
            found.append({'numero': phone, 'origem': source, 'url_origem': url})

    for link in [evidence.get('whatsapp_link'), *(evidence.get('whatsapp_links') or []), row.get('site')]:
        if isinstance(link, str):
            add(published(link), 'site_publicado', row.get('site') or link)
    for field in ('telefone_normalizado', 'telefone'):
        add(number(row.get(field)), 'telefone_cadastrado', row.get('link'))
    verification = row.get('whatsapp_verificacao') or {}
    add(number(verification.get('numero')), verification.get('origem', 'verificacao_anterior'),
        verification.get('url_origem'))
    return found[:10]


def candidate(row):
    found = candidates(row)
    return found[0]['numero'] if found else None


def pending_candidates(row, *, retry_days=30, confirmed_days=90, now=None):
    now = now or datetime.now(timezone.utc)
    verification = row.get('whatsapp_verificacao') or {}
    if verification.get('estado') == 'confirmado' and verification.get('metodo') not in ('zapi', 'evolution'):
        return []
    attempts = {a.get('numero'): a for a in (row.get('dados_brutos') or {}).get('whatsapp_consultas', [])
                if isinstance(a, dict)}
    if verification.get('numero'):
        attempts.setdefault(verification['numero'], verification)
    pending = []
    for item in candidates(row):
        previous = attempts.get(item['numero'], {})
        days = confirmed_days if previous.get('estado') == 'confirmado' else retry_days
        interval = timedelta(hours=1) if previous.get('estado') == 'inconclusivo' else timedelta(days=days)
        try:
            when = datetime.fromisoformat(previous.get('verificado_em', '').replace('Z', '+00:00'))
            recent = now - when.astimezone(timezone.utc) < interval
        except (ValueError, TypeError, AttributeError):
            recent = False
        if verification.get('estado') == 'confirmado' and item['numero'] == verification.get('numero') and recent:
            return []
        if not recent:
            pending.append(item)
    return pending


class ZApi:
    metodo = 'zapi'

    def __init__(self):
        self.instance = os.environ.get('PHARMALEADS_ZAPI_INSTANCE_ID', '')
        self.token = os.environ.get('PHARMALEADS_ZAPI_TOKEN', '')
        self.client_token = os.environ.get('PHARMALEADS_ZAPI_CLIENT_TOKEN', '')
        if not all((self.instance, self.token, self.client_token)):
            raise ErroPharmaLeads('Configure as três variáveis PHARMALEADS_ZAPI no serviço exclusivo.')
        self.opener = build_opener(SemRedirecionamento())

    def check(self, phone):
        if number(phone) != phone:
            raise ErroPharmaLeads('Número inválido.')
        url = ('https://api.z-api.io/instances/' + quote(self.instance, safe='')
               + '/token/' + quote(self.token, safe='') + '/phone-exists/' + phone)
        req = Request(url, headers={'Client-Token': self.client_token, 'Accept': 'application/json'})
        try:
            with self.opener.open(req, timeout=15) as response:
                if response.status != 200:
                    raise ValueError()
                raw = response.read(65537)
                if len(raw) > 65536:
                    raise ValueError()
                payload = json.loads(raw)
            if isinstance(payload, list) and len(payload) == 1:
                payload = payload[0]
            if (not isinstance(payload, dict) or type(payload.get('exists')) is not bool
                    or number(payload.get('phone')) != phone):
                raise ValueError()
            return payload['exists']
        except Exception:
            # A URL contém token: nunca propagar exceção ou corpo do provedor.
            raise ErroPharmaLeads('Consulta Z-API inconclusiva; lote interrompido sem marcar indisponibilidade.') from None


class EvolutionApi:
    """Cliente gratuito (open-source) para Evolution API (/chat/whatsappNumbers)."""

    metodo = 'evolution'

    def __init__(self, base_url=None, instance=None, apikey=None):
        raw_url = (base_url if base_url is not None else os.environ.get('PHARMALEADS_EVOLUTION_URL', '')).strip().rstrip('/')
        self.instance = (instance if instance is not None else os.environ.get('PHARMALEADS_EVOLUTION_INSTANCE', '')).strip()
        self.apikey = (apikey if apikey is not None else os.environ.get('PHARMALEADS_EVOLUTION_APIKEY', '')).strip()
        p = urlsplit(raw_url)
        local_http = p.scheme == 'http' and p.hostname in ('127.0.0.1', 'localhost')
        valid_url = ((p.scheme == 'https' or local_http) and bool(p.hostname)
                     and not p.username and not p.password and not p.query and not p.fragment)
        if not valid_url or not re.fullmatch(r'[A-Za-z0-9._-]{1,80}', self.instance) or not self.apikey:
            raise ErroPharmaLeads('Configure PHARMALEADS_EVOLUTION_URL, PHARMALEADS_EVOLUTION_INSTANCE e PHARMALEADS_EVOLUTION_APIKEY.')
        self.base_url = raw_url
        self.opener = build_opener(SemRedirecionamento())

    def check_batch(self, phones: list[str]) -> dict[str, bool]:
        valid = [p for p in phones if number(p) == p]
        if not valid or len(valid) != len(phones):
            raise ErroPharmaLeads('Número inválido.')
        url = f'{self.base_url}/chat/whatsappNumbers/{quote(self.instance, safe="")}'
        body = json.dumps({'numbers': valid}).encode('utf-8')
        req = Request(url, data=body, method='POST', headers={
            'apikey': self.apikey,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        })
        try:
            with self.opener.open(req, timeout=25) as response:
                if response.status not in (200, 201):
                    raise ValueError()
                raw = response.read(262145)
                if len(raw) > 262144:
                    raise ValueError()
                payload = json.loads(raw)
            if not isinstance(payload, list):
                raise ValueError()
            results: dict[str, bool] = {}
            for item in payload:
                if not isinstance(item, dict) or type(item.get('exists')) is not bool:
                    continue
                item_num = number(item.get('number') or str(item.get('jid') or '').split('@', 1)[0])
                if item_num in valid:
                    results[item_num] = item['exists']
            if len(results) != len(set(valid)):
                raise ValueError()
            return results
        except Exception:
            raise ErroPharmaLeads('Consulta Evolution API inconclusiva; lote interrompido sem marcar indisponibilidade.') from None

    def check(self, phone: str) -> bool:
        return self.check_batch([phone])[phone]


def escolher_provedor(nome: str = 'auto'):
    if nome == 'evolution':
        return EvolutionApi()
    if nome == 'zapi':
        return ZApi()
    if all(os.environ.get(k) for k in ('PHARMALEADS_EVOLUTION_URL', 'PHARMALEADS_EVOLUTION_INSTANCE', 'PHARMALEADS_EVOLUTION_APIKEY')):
        return EvolutionApi()
    return ZApi()


def rows_for_check(db, limit=100, *, only_mobile=False, retry_days=30, confirmed_days=90, deadline=None):
    base = {'select': 'chave,telefone,telefone_normalizado,site,link,dados_brutos,whatsapp_verificacao',
            'order': 'chave.asc', 'limit': '250'}
    if only_mobile:
        base['celular'] = 'eq.1'
    selected = set()
    # Primeiro os links publicados, depois os demais contatos. Cada fase usa paginação pela chave.
    for published_first in (True, False):
        params = dict(base)
        if published_first:
            params['dados_brutos->enriquecimento_site->>whatsapp_link'] = 'like.https://*'
        while len(selected) < (limit or 5000):
            if deadline is not None and time.monotonic() >= deadline:
                return
            rows = db._requisicao(parametros=params)
            if not rows:
                break
            for row in rows:
                if deadline is not None and time.monotonic() >= deadline:
                    return
                if row['chave'] not in selected and pending_candidates(row, retry_days=retry_days, confirmed_days=confirmed_days):
                    selected.add(row['chave'])
                    yield row
                    if len(selected) >= (limit or 5000):
                        return
            params['chave'] = 'gt.' + rows[-1]['chave']


def run(db, provider, rows, *, limit=100, seconds=300, delay=1.0, retry_days=30, confirmed_days=90):
    totals = dict(consultados=0, confirmados=0, indisponiveis=0, gravados=0, conflitos=0, erros=0,
                  inconclusivos=0, candidatos=0)
    deadline = time.monotonic() + seconds
    method = getattr(provider, 'metodo', 'zapi')
    buffered = []
    for row in rows:
        pending = pending_candidates(row, retry_days=retry_days, confirmed_days=confirmed_days)
        if pending:
            buffered.append((row, pending))
        if len(buffered) >= (limit or 5000) or time.monotonic() >= deadline:
            break
    phones = list(dict.fromkeys(item['numero'] for _, pending in buffered for item in pending))
    totals['candidatos'] = len(phones)
    cache = {}
    batch = getattr(provider, 'check_batch', None)
    size = 25 if callable(batch) else 1
    for offset in range(0, len(phones), size):
        if time.monotonic() >= deadline:
            break
        chunk = phones[offset:offset + size]
        checked_at = datetime.now(timezone.utc).isoformat()
        try:
            results = batch(chunk) if callable(batch) else {chunk[0]: provider.check(chunk[0])}
            if set(results) != set(chunk) or any(type(value) is not bool for value in results.values()):
                raise ValueError('Resposta inconclusiva.')
            for phone, exists in results.items():
                cache[phone] = {'estado': 'confirmado' if exists else 'indisponivel',
                                'verificado_em': checked_at, 'metodo': method}
            totals['consultados'] += len(results)
        except Exception:
            totals['erros'] += 1
            for phone in chunk:
                cache[phone] = {'estado': 'inconclusivo', 'verificado_em': checked_at,
                                'metodo': method, 'motivo': 'falha_provedor'}
            break
        if offset + size < len(phones) and delay > 0:
            time.sleep(min(delay, max(0, deadline - time.monotonic())))

    # Salva também os resultados completos anteriores ao timeout ou à falha de um lote.
    for row, pending in buffered:
        raw = row.get('dados_brutos') or {}
        history = {a.get('numero'): a for a in raw.get('whatsapp_consultas', []) if isinstance(a, dict)}
        changed = False
        for item in pending:
            if item['numero'] in cache:
                history[item['numero']] = {**item, **cache[item['numero']]}
                changed = True
        if not changed:
            continue
        previous = row.get('whatsapp_verificacao')
        known = dict(history)
        if previous:
            known.setdefault(previous.get('numero'), previous)
        choices = candidates(row)
        confirmed = next((known[item['numero']] for item in choices
                          if known.get(item['numero'], {}).get('estado') == 'confirmado'), None)
        all_negative = all(known.get(item['numero'], {}).get('estado') == 'indisponivel' for item in choices)
        verification = confirmed or (known[choices[0]['numero']] if all_negative else previous)
        recent = sorted(history.values(), key=lambda item: item.get('verificado_em', ''), reverse=True)[:20]
        payload = {'dados_brutos': {**raw, 'whatsapp_consultas': recent}}
        if verification:
            payload['whatsapp_verificacao'] = verification
        params = {'chave': 'eq.' + row['chave'], 'select': 'chave'}
        # Comparação otimista preserva confirmações manuais e enriquecimentos concorrentes.
        for field in ('whatsapp_verificacao', 'dados_brutos', 'telefone', 'telefone_normalizado', 'site'):
            value = row.get(field)
            params[field] = 'is.null' if value is None else 'eq.' + (
                json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else value)
        try:
            saved = db._requisicao('PATCH', params, payload, prefer='return=representation')
            if not saved:
                totals['conflitos'] += 1
                continue
            totals['gravados'] += 1
            if verification and verification != previous:
                totals['confirmados' if verification['estado'] == 'confirmado' else 'indisponiveis'] += 1
            if any(cache.get(item['numero'], {}).get('estado') == 'inconclusivo' for item in pending):
                totals['inconclusivos'] += 1
        except Exception:
            totals['erros'] += 1
            break
    return totals


def run_configured_check():
    """Etapa opcional ao fim da coleta, habilitada pela configuração exclusiva."""
    if os.environ.get('PHARMALEADS_WHATSAPP_CHECK_ENABLED', 'false').lower() != 'true':
        return None
    try:
        db = Supabase()
        if not db.modo_usuario:
            raise ErroPharmaLeads('Use o usuário autorizado do PharmaLeads.')
        provider = escolher_provedor()
        deadline = time.monotonic() + 120
        return run(db, provider, rows_for_check(db, 500, deadline=deadline), limit=500, seconds=120)
    except Exception:
        return {'erros': 1, 'motivo': 'configuracao_ou_provedor_indisponivel'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Consulta Z-API/Evolution e grava resultado e histórico por número.')
    parser.add_argument('--provider', choices=('auto', 'evolution', 'zapi'), default='auto')
    parser.add_argument('--limit', type=int, default=100, help='Máximo de leads por execução (0 = todos até 5000/tempo).')
    parser.add_argument('--delay', type=float, default=1.0, help='Intervalo entre consultas/lotes em segundos (>= 0.2).')
    parser.add_argument('--seconds', type=int, default=300, help='Prazo máximo em segundos (10..3600).')
    parser.add_argument('--somente-celular', action='store_true', help='Restringe a leads marcados como celular.')
    parser.add_argument('--retry-days', type=int, default=30, help='Reconsulta negativas após este número de dias.')
    parser.add_argument('--confirmed-days', type=int, default=90, help='Revalida confirmações automáticas após este número de dias.')
    args = parser.parse_args()
    if not 1 <= args.retry_days <= 365 or not 1 <= args.confirmed_days <= 365 or not 0 <= args.limit <= 5000 or args.delay < 0.2 or not 10 <= args.seconds <= 3600:
        parser.error('Parâmetros fora dos limites: limit 0..5000, delay >= 0.2, seconds 10..3600.')
    try:
        if args.apply and os.environ.get('PHARMALEADS_WHATSAPP_CHECK_ENABLED', 'false').lower() != 'true':
            raise ErroPharmaLeads('Validação automática desligada.')
        provider = escolher_provedor(args.provider) if args.apply else None
        db = Supabase()
        if not db.modo_usuario:
            raise ErroPharmaLeads('Use somente o usuário autorizado do banco PharmaLeads.')
        rows = rows_for_check(db, args.limit, only_mobile=args.somente_celular, retry_days=args.retry_days, confirmed_days=args.confirmed_days, deadline=time.monotonic() + args.seconds)
        result = run(db, provider, rows, limit=args.limit, seconds=args.seconds, delay=args.delay, retry_days=args.retry_days, confirmed_days=args.confirmed_days) if args.apply else {
            'candidatos': sum(1 for _ in rows), 'simulacao': True,
        }
        print(json.dumps(result), flush=True)
        return int(result.get('erros', 0) > 0)
    except Exception:
        print('Falha na validação: conferir configuração exclusiva. Nenhuma credencial será registrada.', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
