"""Verificação de contas WhatsApp (Z-API ou Evolution API gratuita), sem envio de mensagens."""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import datetime, timezone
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


def candidate(row):
    # Ignora links antigos gerados a partir do telefone, sem evidência no site.
    evidence = (row.get('dados_brutos') or {}).get('enriquecimento_site') or {}
    return published(evidence.get('whatsapp_link')) or number(row.get('telefone_normalizado') or row.get('telefone'))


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


def rows_for_check(db, limit=100, *, only_mobile=False):
    params = {'select': 'chave,telefone,telefone_normalizado,dados_brutos,whatsapp_verificacao',
              'whatsapp_verificacao': 'is.null', 'order': 'chave.asc', 'limit': '250'}
    if only_mobile:
        params['celular'] = 'eq.1'
    found = 0
    while True:
        rows = db._requisicao(parametros=params)
        if not rows:
            break
        for row in rows:
            if candidate(row):
                yield row
                found += 1
                if limit and found >= limit:
                    return
        params['chave'] = 'gt.' + rows[-1]['chave']


def run(db, provider, rows, *, limit=100, seconds=300, delay=1.0):
    totals = dict(consultados=0, confirmados=0, indisponiveis=0, gravados=0, conflitos=0, erros=0)
    cache: dict[str, bool] = {}
    deadline = time.monotonic() + seconds
    metodo = getattr(provider, 'metodo', 'zapi')
    batch_fn = getattr(provider, 'check_batch', None)

    buffered = list(rows) if limit == 0 else []
    if limit > 0:
        for index, row in enumerate(rows):
            if index >= limit:
                break
            buffered.append(row)

    if callable(batch_fn) and buffered:
        pendentes_nums = []
        vistos = set()
        for row in buffered:
            if row.get('whatsapp_verificacao') is not None:
                continue
            p = candidate(row)
            if p and p not in vistos:
                vistos.add(p)
                pendentes_nums.append(p)
        for i in range(0, len(pendentes_nums), 25):
            if time.monotonic() >= deadline:
                break
            chunk = pendentes_nums[i:i + 25]
            try:
                res = batch_fn(chunk)
                cache.update(res)
                totals['consultados'] += len(res)
            except Exception:
                totals['erros'] += 1
                break
            if i + 25 < len(pendentes_nums) and delay > 0:
                time.sleep(delay)

    for row in buffered:
        if time.monotonic() >= deadline:
            break
        if row.get('whatsapp_verificacao') is not None:
            continue
        phone = candidate(row)
        if not phone:
            continue
        if phone not in cache:
            if callable(batch_fn):
                continue
            try:
                cache[phone] = provider.check(phone)
                if type(cache[phone]) is not bool:
                    raise ValueError()
                totals['consultados'] += 1
            except Exception:
                totals['erros'] += 1
                break
            if delay > 0:
                time.sleep(delay)
        if time.monotonic() >= deadline:
            break
        verification = {'numero': phone, 'estado': 'confirmado' if cache[phone] else 'indisponivel',
                        'verificado_em': datetime.now(timezone.utc).isoformat(), 'metodo': metodo}
        params = {'chave': 'eq.' + row['chave'], 'whatsapp_verificacao': 'is.null', 'select': 'chave'}
        # Protege alterações concorrentes no telefone e na evidência publicada.
        evidence = (row.get('dados_brutos') or {}).get('enriquecimento_site') or {}
        for field, value in (('telefone', row.get('telefone')), ('telefone_normalizado', row.get('telefone_normalizado')),
                             ('dados_brutos->enriquecimento_site->>whatsapp_link', evidence.get('whatsapp_link'))):
            params[field] = 'is.null' if value is None else 'eq.' + value
        try:
            saved = db._requisicao('PATCH', params, {'whatsapp_verificacao': verification}, prefer='return=representation')
            if not saved:
                totals['conflitos'] += 1
                continue
            totals['gravados'] += 1
            totals['confirmados' if cache[phone] else 'indisponiveis'] += 1
        except Exception:
            totals['erros'] += 1
            break
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Consulta Z-API/Evolution e grava somente whatsapp_verificacao.')
    parser.add_argument('--provider', choices=('auto', 'evolution', 'zapi'), default='auto')
    parser.add_argument('--limit', type=int, default=100, help='Máximo de leads por execução (0 = todos até 5000/tempo).')
    parser.add_argument('--delay', type=float, default=1.0, help='Intervalo entre consultas/lotes em segundos (>= 0.2).')
    parser.add_argument('--seconds', type=int, default=300, help='Prazo máximo em segundos (10..3600).')
    parser.add_argument('--somente-celular', action='store_true', help='Prioriza leads marcados como celular.')
    args = parser.parse_args()
    if not 0 <= args.limit <= 5000 or args.delay < 0.2 or not 10 <= args.seconds <= 3600:
        parser.error('Parâmetros fora dos limites: limit 0..5000, delay >= 0.2, seconds 10..3600.')
    try:
        if args.apply and os.environ.get('PHARMALEADS_WHATSAPP_CHECK_ENABLED', 'false').lower() != 'true':
            raise ErroPharmaLeads('Validação automática desligada.')
        provider = escolher_provedor(args.provider) if args.apply else None
        db = Supabase()
        if not db.modo_usuario:
            raise ErroPharmaLeads('Use somente o usuário autorizado do banco PharmaLeads.')
        rows = rows_for_check(db, args.limit, only_mobile=args.somente_celular)
        result = run(db, provider, rows, limit=args.limit, seconds=args.seconds, delay=args.delay) if args.apply else {
            'candidatos': sum(1 for _ in rows), 'simulacao': True,
        }
        print(json.dumps(result), flush=True)
        return int(result.get('erros', 0) > 0)
    except Exception:
        print('Falha na validação: conferir configuração exclusiva. Nenhuma credencial será registrada.', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
