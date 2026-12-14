"""Cliente REST restrito a public.pharmaleads; somente leitura e upsert."""
from __future__ import annotations

import base64
import http.client
import json
import os
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from . import config
from .config import ErroPharmaLeads


def ler_configuracao() -> dict:
    valores = {}
    arquivo = config.raiz() / '.env'
    if arquivo.exists():
        for linha in arquivo.read_text(encoding='utf-8-sig').splitlines():
            linha = linha.strip()
            if linha and not linha.startswith('#') and '=' in linha:
                chave, valor = linha.split('=', 1)
                valor = valor.strip()
                try:
                    valores[chave.strip()] = json.loads(valor) if valor.startswith(chr(34)) else valor.strip(chr(39))
                except ValueError:
                    raise ErroPharmaLeads('Configuração .env inválida. Rode configurar-supabase novamente.') from None
    nomes = ('SUPABASE_URL', 'SUPABASE_SECRET_KEY', 'SUPABASE_AUTH_MODE',
             'SUPABASE_PUBLISHABLE_KEY', 'SUPABASE_EMAIL', 'SUPABASE_PASSWORD', 'SUPABASE_USER_ID')
    return {k: os.environ.get(k, valores.get(k, '')) for k in nomes}


def configuracao() -> tuple[str, str]:
    valores = ler_configuracao()
    return valores['SUPABASE_URL'].strip(), valores['SUPABASE_SECRET_KEY'].strip()


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Não encaminha a chave de servidor para outra URL.


class Supabase:
    def __init__(self, url: str | None = None, segredo: str | None = None, *,
                 publica=None, email=None, senha=None, uid=None):
        valores = ler_configuracao()
        url = (url if url is not None else valores['SUPABASE_URL']).rstrip('/')
        self.modo_usuario = publica is not None or (segredo is None and valores['SUPABASE_AUTH_MODE'] == 'user')
        self.segredo = segredo if segredo is not None else valores['SUPABASE_SECRET_KEY']
        partes = urlsplit(url)
        if (partes.scheme != 'https' or not partes.hostname
                or partes.hostname != 'zofekhywrxlgziqcfeml.supabase.co'
                or partes.port not in (None, 443)
                or partes.username or partes.password or partes.path or partes.query or partes.fragment):
            raise ErroPharmaLeads('SUPABASE_URL deve apontar exclusivamente para o projeto pharmaleads (zofekhywrxlgziqcfeml).')
        if self.modo_usuario:
            self.segredo = publica if publica is not None else valores['SUPABASE_PUBLISHABLE_KEY']
            self.email = email if email is not None else valores['SUPABASE_EMAIL']
            self.senha = senha if senha is not None else valores['SUPABASE_PASSWORD']
            self.uid = uid if uid is not None else valores['SUPABASE_USER_ID']
            if not self.segredo.startswith('sb_publishable_') or not all((self.email, self.senha, self.uid)):
                raise ErroPharmaLeads('Configure chave pública, e-mail, senha e UID com: python -m pharmaleads configurar-supabase')
            self.token = self.refresh_token = ''
            self.expira = 0
        elif not self.segredo.startswith('sb_secret_'):
            try:
                conteudo = self.segredo.split('.')[1]
                role = json.loads(base64.urlsafe_b64decode(conteudo + '=' * (-len(conteudo) % 4)))['role']
            except (IndexError, ValueError, KeyError, TypeError):
                role = ''
            if role != 'service_role':
                raise ErroPharmaLeads('Configure uma chave de servidor em SUPABASE_SECRET_KEY. Rode: python -m pharmaleads configurar-supabase')
        self.endpoint = url + '/rest/v1/pharmaleads'
        self.auth_endpoint = url + '/auth/v1/token'
        self.opener = build_opener(SemRedirecionamento())

    def _autenticar(self):
        if self.token and time.monotonic() < self.expira:
            return
        grant = 'refresh_token' if self.refresh_token else 'password'
        dados = {'refresh_token': self.refresh_token} if self.refresh_token else {
            'email': self.email, 'password': self.senha}
        req = Request(self.auth_endpoint + '?' + urlencode({'grant_type': grant}),
            data=json.dumps(dados).encode('utf-8'), method='POST',
            headers={'apikey': self.segredo, 'Content-Type': 'application/json'})
        try:
            with self.opener.open(req, timeout=60) as resposta:
                sessao = json.loads(resposta.read())
            if sessao.get('user', {}).get('id') != self.uid:
                raise ErroPharmaLeads('O login pertence a outro UID. Use o usuário autorizado em pharmaleads.')
            token, refresh = sessao['access_token'], sessao['refresh_token']
            ttl = float(sessao['expires_in'])
            if not token or not refresh or ttl <= 0:
                raise ValueError()
            self.token, self.refresh_token = token, refresh
            self.expira = time.monotonic() + max(1, ttl - min(60, ttl / 2))
        except HTTPError as erro:
            raise ErroPharmaLeads(f'Login/renovação Supabase falhou (HTTP {erro.code}). Confira e-mail, senha, confirmação do usuário e se o login por senha está habilitado.') from None
        except (URLError, OSError, ValueError, KeyError, TypeError):
            raise ErroPharmaLeads('Não foi possível autenticar no Supabase. Confira a conexão e a configuração local.') from None

    def _requisicao(self, metodo='GET', parametros=None, dados=None, *, prefer=None, recurso=None):
        if recurso not in (None, 'pharmaleads_site_pilots', 'pharmaleads_site_pilot_items',
                            'rpc/pharmaleads_merge_site_contacts'):
            raise ErroPharmaLeads('Recurso fora do PharmaLeads recusado.')
        if recurso == 'rpc/pharmaleads_merge_site_contacts' and metodo != 'POST':
            raise ErroPharmaLeads('Operação de mesclagem inválida.')
        endpoint = self.endpoint if recurso is None else self.endpoint.rsplit('/', 1)[0] + '/' + recurso
        url = endpoint + ('?' + urlencode(parametros) if parametros else '')
        headers = {'apikey': self.segredo, 'Accept': 'application/json', 'Accept-Profile': 'public'}
        if self.modo_usuario:
            self._autenticar()
            headers['Authorization'] = 'Bearer ' + self.token
        elif not self.segredo.startswith('sb_secret_'):
            headers['Authorization'] = 'Bearer ' + self.segredo
        corpo = None
        if dados is not None:
            corpo = json.dumps(dados, ensure_ascii=False, allow_nan=False).encode('utf-8')
            headers.update({'Content-Type': 'application/json', 'Content-Profile': 'public',
                            'Prefer': prefer or 'resolution=merge-duplicates,return=minimal'})
        for tentativa in range(3):
            req = Request(url, data=corpo, headers=headers, method=metodo)
            try:
                with self.opener.open(req, timeout=60) as resposta:
                    texto = resposta.read()
                    return json.loads(texto) if texto else []
            except HTTPError as erro:
                if erro.code in (429, 502, 503, 504) and tentativa < 2:
                    time.sleep(2 ** tentativa)
                    continue
                # Respostas do servidor podem conter dados privados. Só exibe o status.
                raise ErroPharmaLeads(f'Supabase respondeu HTTP {erro.code}. Confira a chave/JWT e as permissões RLS de pharmaleads; o CSV foi preservado.') from None
            except (URLError, TimeoutError, OSError, ValueError, http.client.HTTPException):
                if tentativa < 2:
                    time.sleep(2 ** tentativa)
                    continue
                raise ErroPharmaLeads('Não foi possível comunicar com o Supabase. Confira a conexão; o CSV foi preservado.') from None

    def verificar(self, colunas):
        self._requisicao(parametros={'select': ','.join(colunas), 'limit': '0'})

    def listar(self, colunas='*', filtros=None):
        offset = 0
        while True:
            pagina = self._requisicao(parametros={**(filtros or {}), 'select': colunas,
                'order': 'chave.asc', 'limit': '500', 'offset': str(offset)})
            if not pagina:
                return
            yield from pagina
            # Não presume que o limite configurado no servidor seja 500.
            offset += len(pagina)

    def buscar(self, chaves):
        citado = lambda x: '"' + x.replace('\\', '\\\\').replace('"', '\\"') + '"'
        return {r['chave']: r for r in self.listar(filtros={
            'chave': 'in.(' + ','.join(citado(x) for x in chaves) + ')'})}

    def listar_chave(self, colunas='*', filtros=None):
        """Lê registros paginando por cursor na chave primária, sem OFFSET."""
        parametros = {**(filtros or {}), 'select': colunas, 'order': 'chave.asc', 'limit': '500'}
        while pagina := self._requisicao(parametros=parametros):
            yield from pagina
            parametros['chave'] = f"gt.{pagina[-1]['chave']}"

    def listar_referencia_receita(self):
        """Lê a carteira pela chave para o cruzamento, sem OFFSET crescente."""
        colunas = 'chave,nome,endereco,local_busca,telefone,telefone_normalizado,dados_brutos'
        parametros = {'select': colunas, 'order': 'chave.asc', 'limit': '500'}
        while pagina := self._requisicao(parametros=parametros):
            yield from pagina
            parametros['chave'] = f"gt.{pagina[-1]['chave']}"

    def adicionar_emails(self, chave: str, encontrados: str) -> bool:
        """Acrescenta endereços a um lead existente, sem tocar nos outros campos."""
        from .enriquecedor import EMAIL, emails_publicos

        novos = emails_publicos(encontrados)
        if not novos:
            return False
        filtro = {'chave': f'eq.{chave}'}
        for _ in range(4):
            registros = self._requisicao(parametros={**filtro, 'select': 'emails', 'limit': '1'})
            if not registros:
                return False
            anterior = registros[0]['emails']
            existentes = {email.casefold() for email in EMAIL.findall(anterior or '')}
            adicionais = []
            for email in novos:
                if email.casefold() not in existentes:
                    adicionais.append(email)
                    existentes.add(email.casefold())
            if not adicionais:
                return False
            valor = ', '.join([anterior, *adicionais] if anterior else adicionais)
            # Só grava se ninguém mudou os e-mails depois da leitura.
            alterados = self._requisicao('PATCH', {
                **filtro, 'emails': 'is.null' if anterior is None else f'eq.{anterior}',
                'select': 'chave',
            }, {'emails': valor}, prefer='return=representation')
            if alterados:
                return True
        raise ErroPharmaLeads('O lead mudou durante a gravação dos e-mails. Tente novamente.')

    def salvar(self, registros):
        from .enriquecedor import emails_publicos
        self.ultimo_novos = 0
        if not registros:
            return 0
        # Uma leitura por lote evita uma consulta por lead já conhecido.
        chaves = [r['chave'] for r in registros]
        citado = lambda x: '"' + x.replace('\\', '\\\\').replace('"', '\\"') + '"'
        opcionais = ('nome', 'endereco', 'categoria', 'telefone', 'telefone_normalizado',
                     'celular', 'whatsapp_link', 'site', 'latitude', 'longitude',
                     'avaliacao', 'qtd_avaliacoes', 'link')
        colunas = ('chave', 'emails', 'dados_brutos', 'primeira_coleta', *opcionais)
        existentes = {}
        for i in range(0, len(chaves), 40):
            lote_chaves = chaves[i:i + 40]
            for r in self._requisicao(parametros={
                'select': ','.join(colunas), 'chave': 'in.(' + ','.join(citado(x) for x in lote_chaves) + ')',
            }):
                existentes[r['chave']] = r
        for registro in registros:
            anterior = existentes.get(registro['chave']) or {}
            if anterior.get('primeira_coleta'):
                registro['primeira_coleta'] = anterior['primeira_coleta']
            if 'whatsapp_link' in registro and anterior.get('whatsapp_link'):
                registro['whatsapp_link'] = anterior['whatsapp_link']
            if 'celular' in registro and not registro.get('telefone') and anterior.get('telefone'):
                registro['celular'] = anterior.get('celular') or 0
            for campo in opcionais:
                if campo != 'celular' and campo in registro and registro[campo] in (None, ''):
                    if anterior.get(campo) not in (None, ''):
                        registro[campo] = anterior[campo]
            if 'score_contato' in registro:
                registro['score_contato'] = sum((
                    bool(registro.get('telefone')),
                    bool(registro.get('site')),
                    bool(emails_publicos(registro.get('emails')) or emails_publicos(anterior.get('emails'))),
                ))
            brutos = registro.get('dados_brutos') or {}
            antigos = anterior.get('dados_brutos') or {}
            if isinstance(brutos, dict) and isinstance(antigos, dict):
                if antigos.get('enriquecimento_site') or brutos.get('enriquecimento_site'):
                    from .site_contacts import merge_evidence
                    brutos['enriquecimento_site'] = merge_evidence(
                        antigos.get('enriquecimento_site'), brutos.get('enriquecimento_site'))
                if brutos.get('cnpj') and antigos.get('cnpj') and brutos['cnpj'] != antigos['cnpj']:
                    brutos['cnpj_conflito'] = brutos['cnpj']
                    brutos['cnpj'] = antigos['cnpj']
                    brutos['cnpj_origem'] = antigos.get('cnpj_origem')
                    brutos['cnpj_confianca'] = antigos.get('cnpj_confianca')
                for campo, valor in antigos.items():
                    brutos.setdefault(campo, valor)
        # Insere novos leads, inclusive sem e-mail. Contatos já cadastrados são
        # preservados no upsert e complementados separadamente.
        novos_registros = [{**r, 'emails': ', '.join(emails_publicos(r.get('emails')))}
                           for r in registros]
        inseridos = self._requisicao('POST', {'on_conflict': 'chave', 'select': 'chave'}, novos_registros,
                                    prefer='resolution=ignore-duplicates,return=representation')
        self.ultimo_novos = len(inseridos)
        chaves_inseridas = {item['chave'] for item in inseridos}
        # Atualiza os demais dados sem tocar na coluna de e-mails.
        sem_emails = [{k: v for k, v in registro.items() if k != 'emails'} for registro in registros]
        self._requisicao('POST', {'on_conflict': 'chave'}, sem_emails)
        for registro in registros:
            email = registro.get('emails')
            novos = {e.casefold() for e in emails_publicos(email)}
            if not novos:
                continue
            anterior = existentes.get(registro['chave'])
            if anterior is not None:
                atuais = {e.casefold() for e in emails_publicos(anterior.get('emails'))}
                if not novos.issubset(atuais):
                    self.adicionar_emails(registro['chave'], email)
            elif registro['chave'] not in chaves_inseridas:
                self.adicionar_emails(registro['chave'], email)
        return len(registros)

    def inserir_receita(self, registros):
        """Insere novos cadastros sem atualizar uma chave que já exista."""
        inseridos = self._requisicao('POST', {'on_conflict': 'chave', 'select': 'chave'}, registros,
                                    prefer='resolution=ignore-duplicates,return=representation')
        return len(inseridos)

    def atualizar_dados_receita(self, chave, anterior, atualizado):
        """Atualiza somente o JSON cadastral se ele não mudou desde a leitura."""
        alterados = self._requisicao('PATCH', {
            'chave': f'eq.{chave}', 'dados_brutos': 'eq.' + json.dumps(anterior), 'select': 'chave',
        }, {'dados_brutos': atualizado}, prefer='return=representation')
        return bool(alterados)
