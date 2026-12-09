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
WHATSAPP_URL = re.compile(r"https?://(?:wa\.me/\d+|(?:api\.|web\.)?whatsapp\.com/send\?[^\s\"'<>]+)", re.I)
PAGINAS_CONTATO = re.compile(r'contat[oe]|fale|atendimento|ouvidoria|\bsac\b', re.I)
USER_AGENT = (
    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
    '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
)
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
    whatsapp_links: tuple[str, ...] = ()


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


def whatsapp_do_site(url: str) -> str:
    """Reconhece links WhatsApp informados diretamente no campo site do Maps."""
    try:
        partes = urlsplit((url or '').strip())
        host = (partes.hostname or '').lower()
        if partes.scheme == 'https' and host in ('wa.me', 'api.whatsapp.com', 'web.whatsapp.com', 'whatsapp.com'):
            return url.strip()
    except ValueError:
        pass
    return ''


def _whatsapps(links: list[str], texto: str = '') -> tuple[str, ...]:
    from .whatsapp_check import published
    found = []
    numbers = set()
    for link in [*links, *WHATSAPP_URL.findall(texto or '')]:
        phone = published(link)
        if phone and phone not in numbers:
            numbers.add(phone)
            found.append(link)
    return tuple(found[:10])


def _whatsapp(links: list[str], texto: str = '') -> str:
    found = _whatsapps(links, texto)
    return found[0] if found else ''


def _redes(links: list[str]) -> dict[str, str]:
    saida: dict[str, str] = {}
    for link in links:
        host = (urlsplit(link).hostname or '').lower()
        for rede, dominios in REDES.items():
            if rede not in saida and any(host == dominio or host.endswith('.' + dominio) for dominio in dominios):
                saida[rede] = link
    return saida


def _coletar_estatico(lead: dict) -> ContatoSite | None:
    """Estágio 1 leve: HTTP seguro por IP público + BeautifulSoup antes de abrir Chromium."""
    direto = whatsapp_do_site(str(lead.get('site', '')))
    if direto:
        return ContatoSite(chave=lead['chave'], emails=(), whatsapp_link=direto, redes_sociais={}, cnpj='', whatsapp_links=(direto,))
    try:
        from .buscar_emails_sites import baixar, dominio, extrair_dom, normalizar
    except ImportError:
        return None
    site = normalizar(str(lead.get('site', '')))
    if not site:
        return None
    host = dominio(site)
    try:
        base, html = baixar(site, host)
    except Exception:
        return None
    if not html:
        return None
    texto, brutos = extrair_dom(html)
    links = [urljoin_safe(base, href) for href in brutos]
    links = [link for link in links if link]
    emails = _emails(texto, links)
    whatsapp_links = _whatsapps(links, html)
    whatsapp = whatsapp_links[0] if whatsapp_links else ""
    redes = _redes(links)
    cnpj = unico_publicado(texto)
    contato_url = next(
        (href for href in links
         if url_publica(href) and dominio(href) == host and PAGINAS_CONTATO.search(urlsplit(href).path)),
        '',
    )
    if contato_url:
        try:
            base2, html2 = baixar(contato_url, host)
            if html2:
                texto2, brutos2 = extrair_dom(html2)
                links2 = [link for link in (urljoin_safe(base2, h) for h in brutos2) if link]
                if not emails:
                    emails = _emails(texto2, links2)
                whatsapp_links = _whatsapps([*whatsapp_links, *links2], html2)
                whatsapp = whatsapp_links[0] if whatsapp_links else ""
                for rede, link_rede in _redes(links2).items():
                    redes.setdefault(rede, link_rede)
                if not cnpj:
                    cnpj = unico_publicado(texto2)
        except Exception:
            pass
    if not emails and not whatsapp:
        return None
    return ContatoSite(chave=lead['chave'], emails=emails, whatsapp_link=whatsapp,
                       redes_sociais=redes, cnpj=cnpj, whatsapp_links=whatsapp_links)


def urljoin_safe(base: str, href: str) -> str:
    from urllib.parse import urljoin
    try:
        return href if href.lower().startswith('mailto:') else urljoin(base, href)
    except ValueError:
        return ''


def enriquecer_sites(leads: list[dict], limite: int = 25) -> list[ContatoSite]:
    """Visita sites em 2 estágios (HTTP+BeautifulSoup rápido -> fallback Playwright JS)."""
    candidatos = [lead for lead in leads if url_publica(str(lead.get('site', '')))][:limite]
    if not candidatos:
        return []
    try:
        concorrencia = max(1, min(3, int(os.environ.get('SITE_CONCURRENCY', '1'))))
        timeout = max(3000, min(15000, int(os.environ.get('SITE_TIMEOUT_MS', '8000'))))
    except ValueError:
        raise ErroPharmaLeads('SITE_CONCURRENCY e SITE_TIMEOUT_MS devem ser números inteiros.') from None

    estaticos: list[ContatoSite] = []
    restantes: list[dict] = []
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(candidatos)))) as pool:
        for lead, contato in zip(candidatos, pool.map(_coletar_estatico, candidatos)):
            if contato is not None:
                estaticos.append(contato)
            else:
                restantes.append(lead)
    if not restantes:
        return estaticos

    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        if estaticos:
            return estaticos
        raise ErroPharmaLeads('Playwright não está instalado para o enriquecimento de sites.') from exc
    candidatos = restantes

    async def coletar() -> list[ContatoSite]:
        async with async_playwright() as runtime:
            navegador = await runtime.chromium.launch(headless=True)
            contexto = await navegador.new_context(user_agent=USER_AGENT,
                                                  service_workers='block')
            dns_cache: dict[tuple[str, int], bool] = {}

            async def filtrar(route):
                request = route.request
                if request.resource_type in ('image', 'media', 'font', 'stylesheet') or request.method not in ('GET', 'HEAD'):
                    await route.abort()
                    return
                partes = urlsplit(request.url)
                host = (partes.hostname or '').lower().rstrip('.')
                porta = partes.port or (443 if partes.scheme == 'https' else 80)
                chave_dns = (host, porta)
                if chave_dns not in dns_cache:
                    dns_cache[chave_dns] = await asyncio.to_thread(destino_publico, request.url)
                if not dns_cache[chave_dns]:
                    await route.abort()
                else:
                    await route.continue_()
            await contexto.route('**/*', filtrar)
            semaforo = asyncio.Semaphore(concorrencia)

            async def extrair_pagina(pagina, url: str) -> tuple[str, list[str]]:
                await pagina.goto(url, wait_until='domcontentloaded', timeout=timeout)
                try:
                    await pagina.wait_for_load_state('networkidle', timeout=min(2500, timeout))
                except Exception:
                    pass
                links = await pagina.locator('a[href]').evaluate_all('(els) => els.map((a) => a.href)')
                texto = (await pagina.locator('body').inner_text(timeout=timeout))[:100_000]
                return texto, links

            async def visitar(lead: dict) -> ContatoSite | None:
                async with semaforo:
                    pagina = await contexto.new_page()
                    try:
                        texto, links = await extrair_pagina(pagina, lead['site'])
                        emails = _emails(texto, links)
                        whatsapp_links = _whatsapps(links, texto)
                        whatsapp = whatsapp_links[0] if whatsapp_links else ""
                        redes = _redes(links)
                        cnpj = unico_publicado(texto)
                        host_inicial = (urlsplit(lead['site']).hostname or '').lower().removeprefix('www.')
                        contato_url = next(
                            (href for href in links
                             if url_publica(href)
                             and (urlsplit(href).hostname or '').lower().removeprefix('www.') == host_inicial
                             and PAGINAS_CONTATO.search(urlsplit(href).path)),
                            '',
                        )
                        if contato_url:
                            try:
                                texto2, links2 = await extrair_pagina(pagina, contato_url)
                                if not emails:
                                    emails = _emails(texto2, links2)
                                whatsapp_links = _whatsapps([*whatsapp_links, *links2], texto2)
                                whatsapp = whatsapp_links[0] if whatsapp_links else ""
                                for rede, link_rede in _redes(links2).items():
                                    redes.setdefault(rede, link_rede)
                                if not cnpj:
                                    cnpj = unico_publicado(texto2)
                            except Exception:
                                pass
                        return ContatoSite(
                            chave=lead['chave'], emails=emails,
                            whatsapp_link=whatsapp, redes_sociais=redes, cnpj=cnpj, whatsapp_links=whatsapp_links,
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

    return estaticos + asyncio.run(coletar())
