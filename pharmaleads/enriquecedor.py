"""Enriquecimento opcional de sites públicos dos leads com Playwright."""
from __future__ import annotations

import ipaddress
import asyncio
import os
import re
import socket
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlsplit

from .config import ErroPharmaLeads, pasta_dados
from .cnpj import unico_publicado

EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
REDES = {
    'instagram': ('instagram.com',),
    'facebook': ('facebook.com', 'fb.com'),
    'linkedin': ('linkedin.com',),
}


DOMINIOS_RESERVADOS = ('example.com', 'example.net', 'example.org')
SUFIXOS_RESERVADOS = {'example', 'invalid', 'local', 'localhost', 'test'}
CAIXAS_PLACEHOLDER = {'sememail', 'naoinformado', 'naopossui', 'seuemail', 'youremail', 'exemplo', 'example'}
ROTULO_DNS = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


@lru_cache(maxsize=4)
def _tlds_publicos(arquivo: Path) -> set[str] | None:
    try:
        linhas = arquivo.read_text(encoding='ascii').splitlines()
    except FileNotFoundError:
        return None
    return {linha.casefold() for linha in linhas if linha and not linha.startswith('#')}


def emails_publicos(texto: str | None) -> list[str]:
    """Descarta placeholders e domínios inválidos; preserva a grafia dos endereços."""
    tlds = _tlds_publicos(pasta_dados() / 'email-tlds-iana.txt')
    validos = []
    for email in EMAIL.findall(texto or ''):
        caixa, dominio = email.casefold().rsplit('@', 1)
        if re.sub(r'\W', '', caixa) in CAIXAS_PLACEHOLDER:
            continue
        if any(dominio == reservado or dominio.endswith('.' + reservado) for reservado in DOMINIOS_RESERVADOS):
            continue
        rotulos = dominio.split('.')
        sufixo = rotulos[-1]
        if sufixo in SUFIXOS_RESERVADOS or (tlds is not None and sufixo not in tlds):
            continue
        if all(ROTULO_DNS.fullmatch(rotulo) for rotulo in rotulos):
            validos.append(email)
    return validos


@dataclass(frozen=True)
class ContatoSite:
    chave: str
    emails: tuple[str, ...]
    whatsapp_link: str
    redes_sociais: dict[str, str]
    cnpj: str = ''


def url_publica(url: str) -> bool:
    """Aceita apenas páginas HTTP(S) externas; evita endereços locais óbvios."""
    try:
        partes = urlsplit(url)
        if (partes.scheme not in ('http', 'https') or not partes.hostname
                or partes.username or partes.password or partes.port not in (None, 80, 443)):
            return False
        host = partes.hostname.lower().rstrip('.')
        if host == 'localhost' or host.endswith('.local'):
            return False
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            return True
    except ValueError:
        return False


def destino_publico(url: str) -> bool:
    """Recusa DNS privado, misto ou indisponível antes de visitar a página."""
    if not url_publica(url):
        return False
    try:
        p = urlsplit(url)
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80),
                                      type=socket.SOCK_STREAM)
        return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_global for a in addresses)
    except (OSError, ValueError):
        return False


def _emails(texto: str, links: list[str]) -> tuple[str, ...]:
    encontrados = list(EMAIL.findall(texto or ''))
    encontrados.extend(unquote(link[7:].split('?', 1)[0]) for link in links if link.lower().startswith('mailto:'))
    unicos = []
    for email in encontrados:
        email = email.strip('.,;:()[]{}<>').lower()
        if email and email not in unicos:
            unicos.append(email)
    return tuple(unicos[:12])


def _whatsapp(links: list[str]) -> str:
    for link in links:
        host = (urlsplit(link).hostname or '').lower()
        if host in ('wa.me', 'api.whatsapp.com', 'web.whatsapp.com'):
            return link
    return ''


def _redes(links: list[str]) -> dict[str, str]:
    saida: dict[str, str] = {}
    for link in links:
        host = (urlsplit(link).hostname or '').lower()
        for rede, dominios in REDES.items():
            if rede not in saida and any(host == dominio or host.endswith('.' + dominio) for dominio in dominios):
                saida[rede] = link
    return saida


def enriquecer_sites(leads: list[dict], limite: int = 25) -> list[ContatoSite]:
    """Visita sites com paralelismo limitado e extrai apenas dados publicados."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise ErroPharmaLeads('Playwright não está instalado para o enriquecimento de sites.') from exc

    candidatos = [lead for lead in leads if url_publica(str(lead.get('site', '')))][:limite]
    if not candidatos:
        return []
    try:
        concorrencia = max(1, min(3, int(os.environ.get('SITE_CONCURRENCY', '1'))))
        timeout = max(3000, min(15000, int(os.environ.get('SITE_TIMEOUT_MS', '8000'))))
    except ValueError:
        raise ErroPharmaLeads('SITE_CONCURRENCY e SITE_TIMEOUT_MS devem ser números inteiros.') from None

    async def coletar() -> list[ContatoSite]:
        async with async_playwright() as runtime:
            navegador = await runtime.chromium.launch(headless=True)
            contexto = await navegador.new_context(user_agent='PharmaLeads/1.0 (+contato público)',
                                                  service_workers='block')
            async def filtrar(route):
                request = route.request
                if request.method not in ('GET', 'HEAD') or not await asyncio.to_thread(destino_publico, request.url):
                    await route.abort()
                else:
                    await route.continue_()
            await contexto.route('**/*', filtrar)
            semaforo = asyncio.Semaphore(concorrencia)

            async def visitar(lead: dict) -> ContatoSite | None:
                async with semaforo:
                    pagina = await contexto.new_page()
                    try:
                        await pagina.goto(lead['site'], wait_until='domcontentloaded', timeout=timeout)
                        links = await pagina.locator('a[href]').evaluate_all('(els) => els.map((a) => a.href)')
                        texto = (await pagina.locator('body').inner_text(timeout=timeout))[:100_000]
                        return ContatoSite(
                            chave=lead['chave'], emails=_emails(texto, links),
                            whatsapp_link=_whatsapp(links), redes_sociais=_redes(links),
                            cnpj=unico_publicado(texto),
                        )
                    except Exception:
                        # A falha de um site não encerra a rodada.
                        return None
                    finally:
                        await pagina.close()

            try:
                resultados = await asyncio.gather(*(visitar(lead) for lead in candidatos))
                return [contato for contato in resultados if contato is not None]
            finally:
                await contexto.close()
                await navegador.close()

    return asyncio.run(coletar())
