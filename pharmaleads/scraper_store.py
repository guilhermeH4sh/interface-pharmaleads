"""Conexão exclusiva do cron, com trava de sessão e checkpoint por cidade."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit, unquote, quote

from .config import ErroPharmaLeads
from .banco import COLUNAS_LUGARES
from .isolation import PROJECT_ID, POOLER_HOST

PROJECT = PROJECT_ID
HOST = f'db.{PROJECT}.supabase.co'
ROLE = 'pharmaleads_collector'
LOCK_ID = 764210033
# CA pública do Supabase usada pelo Session pooler (SSL Configuration no dashboard).
POOLER_CA = Path(__file__).resolve().parent / 'certs' / 'prod-ca-2021.crt'


def connection_parameters(url: str) -> dict:
    try:
        p = urlsplit(url)
        direct = p.hostname == HOST and unquote(p.username or '') == ROLE
        session_pooler = (p.hostname == POOLER_HOST
                          and unquote(p.username or '') == f'{ROLE}.{PROJECT}')
        valid = (p.scheme in ('postgres', 'postgresql') and (direct or session_pooler)
                 and p.port in (None, 5432) and p.path == '/postgres' and bool(p.password)
                 and not p.query and not p.fragment)
    except ValueError:
        valid = False
    if not valid:
        raise ErroPharmaLeads('Use a conexão direta ou o Session pooler do PharmaLeads com a role exclusiva; outros projetos e Transaction pooler são recusados.')
    return dict(host=p.hostname, port=5432, dbname='postgres', user=unquote(p.username),
                password=unquote(p.password), sslmode='verify-full',
                sslrootcert=str(POOLER_CA) if session_pooler else 'system',
                connect_timeout=10, application_name='pharmaleads-isolated-cron',
                keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3,
                options='-c statement_timeout=8000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=15000 -c transaction_timeout=15000')


def pooler_parameters(password: str) -> dict:
    if not password:
        raise ErroPharmaLeads('Configure CRON_DATABASE_PASSWORD no Render.')
    url = (f'postgresql://{ROLE}.{PROJECT}:{quote(password, safe="")}@'
           f'{POOLER_HOST}:5432/postgres')
    return connection_parameters(url)


class ScraperStore:
    def __init__(self, password: str):
        params = pooler_parameters(password)
        import psycopg
        self.conn = psycopg.connect(**params, autocommit=True)
        self.locked = False
        try:
            row = self.conn.execute('SELECT current_user, project_ref FROM pharmaleads_ops.control WHERE id=1').fetchone()
            if row != (ROLE, PROJECT):
                raise ErroPharmaLeads('Identidade ou projeto do banco não corresponde ao coletor exclusivo.')
        except BaseException:
            self.conn.close()
            raise

    def acquire(self) -> bool:
        self.locked = self.conn.execute('SELECT pg_try_advisory_lock(%s)', (LOCK_ID,)).fetchone()[0]
        return self.locked

    def enabled(self) -> bool:
        row = self.conn.execute('SELECT enabled FROM pharmaleads_ops.control WHERE id=1').fetchone()
        return bool(row and row[0])

    def progress(self) -> dict:
        return {r[0]: (r[1], r[2]) for r in self.conn.execute(
            "SELECT city, completed AND touched_at > now() - interval '30 days', "
            "retry_after > now() FROM pharmaleads_ops.city_progress")}

    def coverage(self) -> dict[str, int]:
        return dict(self.conn.execute(
            "SELECT local_busca, count(*) FROM public.pharmaleads "
            "WHERE coalesce(local_busca, '') <> '' GROUP BY local_busca"))

    def checkpoint(self, city: str, completed: bool, inserted: int, updated: int) -> None:
        if not self.locked:
            raise ErroPharmaLeads('Checkpoint sem trava exclusiva.')
        self.conn.execute('''INSERT INTO pharmaleads_ops.city_progress
            (city, completed, attempts, retry_after, inserted, updated)
            VALUES (%s,%s,CASE WHEN %s THEN 0 ELSE 1 END,
                    CASE WHEN %s THEN now()+interval '30 days' ELSE now()+interval '6 hours' END,
                    %s,%s)
            ON CONFLICT (city) DO UPDATE SET completed=excluded.completed,
            attempts=CASE WHEN excluded.completed THEN 0 ELSE city_progress.attempts+1 END,
            retry_after=CASE WHEN excluded.completed THEN now()+interval '30 days'
                             ELSE now()+(interval '6 hours'*least(power(2,city_progress.attempts)::int,16)) END,
            inserted=city_progress.inserted+excluded.inserted,
            updated=city_progress.updated+excluded.updated, touched_at=now()''',
            (city, completed, completed, completed, inserted, updated))

    def save(self, records: list[dict]) -> tuple[int, int]:
        if not self.locked or len(records) > 50:
            raise ErroPharmaLeads('Gravação sem trava ou lote acima de 50 registros.')
        if not records:
            return 0, 0
        for r in records:
            raw = r.get('dados_brutos')
            if isinstance(raw, str):
                raw = json.loads(raw)
            if not isinstance(raw, dict) or raw.get('fonte_dados') != 'Google Maps' or str(r['chave']).startswith('receita:'):
                raise ErroPharmaLeads('O cron aceita somente registros extraídos pelo Gosom.')
            r['dados_brutos'] = raw
        columns = ','.join(COLUNAS_LUGARES)
        select = f'SELECT {columns} FROM jsonb_populate_recordset(NULL::public.pharmaleads, %s::jsonb) AS input'
        # Preserva CRM, verificações e e-mails existentes. Esta coleta não busca e-mails.
        preserved = {'chave', 'primeira_coleta', 'emails', 'celular', 'score_contato', 'whatsapp_link'}
        updates = []
        for c in COLUNAS_LUGARES:
            if c in preserved:
                continue
            if c == 'dados_brutos':
                updates.append("dados_brutos=coalesce(pharmaleads.dados_brutos,'{}'::jsonb)||excluded.dados_brutos")
            elif c == 'ultima_coleta':
                updates.append('ultima_coleta=excluded.ultima_coleta')
            else:
                updates.append(f'{c}=coalesce(nullif(excluded.{c},\'\'),pharmaleads.{c})')
        with self.conn.transaction():
            # Mescla sob a mesma trava de linha usada pela promoção de contatos.
            previous = {r[0]: r[1] for r in self.conn.execute(
                'SELECT chave,dados_brutos FROM public.pharmaleads WHERE chave = ANY(%s) FOR UPDATE',
                ([r['chave'] for r in records],))}
            from .site_contacts import merge_evidence
            for record in records:
                old = previous.get(record['chave']) or {}
                raw = record['dados_brutos']
                if old.get('enriquecimento_site') or raw.get('enriquecimento_site'):
                    raw['enriquecimento_site'] = merge_evidence(old.get('enriquecimento_site'), raw.get('enriquecimento_site'))
            payload = json.dumps(records, ensure_ascii=False, allow_nan=False)
            inserted_keys = [r[0] for r in self.conn.execute(
                f'INSERT INTO public.pharmaleads ({columns}) {select} WHERE true '
                'ON CONFLICT (chave) DO NOTHING RETURNING chave', (payload,))]
            if len(inserted_keys) < len(records):
                self.conn.execute(f'INSERT INTO public.pharmaleads ({columns}) {select} '
                                  'WHERE NOT (input.chave = ANY(%s)) '
                                  f'ON CONFLICT (chave) DO UPDATE SET {",".join(updates)}',
                                  (payload, inserted_keys))
        return len(inserted_keys), len(records) - len(inserted_keys)

    def close(self) -> None:
        # Fechar a conexão também libera a trava se a execução falhar.
        self.conn.close()
