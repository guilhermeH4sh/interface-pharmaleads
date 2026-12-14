"""Enriquecimento limitado ao domínio informado, sem uso de LLM."""
from __future__ import annotations

import asyncio
import re
import time
from urllib.parse import urljoin, urlsplit

from .buscar_emails_sites import dominio, extrair_dom, normalizar
from .cnpj import unico_publicado
from .enriquecedor import ContatoSite, USER_AGENT, _coletar_estatico, _emails, _redes, _whatsapps, emails_publicos
from .site_transport import guard_context

RELEVANT = re.compile(r'contat|atendimento|fale|ouvidoria|\bsac\b|sobre|quem.somos|unidades|lojas|filiais', re.I)


async def collect_pipeline(lead: dict, seconds=60) -> dict:
    """Mesmo estágio HTTP do legado; o navegador busca os campos ainda ausentes."""
    started = time.monotonic()
    static = await asyncio.to_thread(_coletar_estatico, lead)
    dynamic = {'ok': False, 'emails': [], 'whatsapp_links': [], 'redes_sociais': {},
               'paginas': [], 'evidencias': []}
    if not static or not (static.emails and static.whatsapp_link):
        try:
            dynamic = await collect(lead, max_pages=max(1, 5 - len(lead.get('_trace_pages', []))),
                                    seconds=max(1, seconds - (time.monotonic() - started)))
        except Exception as exc:
            dynamic['erro'] = type(exc).__name__
    emails = list(dict.fromkeys([*(static.emails if static else ()), *dynamic.get('emails', [])]))
    whatsapp = _whatsapps([static.whatsapp_link if static else '',
                          *(static.whatsapp_links if static else ()), *dynamic.get('whatsapp_links', [])])
    dynamic.update(ok=bool(static or dynamic.get('ok')), emails=emails, whatsapp_links=list(whatsapp),
        redes_sociais={**(static.redes_sociais if static else {}), **dynamic.get('redes_sociais', {})},
        cnpj=(static.cnpj if static else '') or dynamic.get('cnpj', ''),
        paginas=[*lead.get('_trace_pages', []), *dynamic.get('paginas', [])],
        evidencias=[*(static.evidencias if static else ()), *dynamic.get('evidencias', [])])
    return dynamic


def extract_contact(key: str, url: str, html: str) -> tuple[ContatoSite, list[str], list[dict]]:
    text, raw_links = extrair_dom(html)
    links = [urljoin(url, link) for link in raw_links]
    emails = tuple(dict.fromkeys(emails_publicos(', '.join(_emails(text, links)))))
    whatsapp = _whatsapps(links, html)
    evidence = [{'campo': 'email', 'valor': email, 'url': url} for email in emails]
    evidence += [{'campo': 'whatsapp_link', 'valor': link, 'url': url} for link in whatsapp]
    contact = ContatoSite(key, emails, whatsapp[0] if whatsapp else '', _redes(links),
                          unico_publicado(text), whatsapp)
    if contact.cnpj:
        evidence.append({'campo': 'cnpj', 'valor': contact.cnpj, 'url': url})
    evidence += [{'campo': name, 'valor': link, 'url': url} for name, link in contact.redes_sociais.items()]
    candidates = [normalized for link in links if (normalized := normalizar(link)) and
                  dominio(normalized) == dominio(url) and RELEVANT.search(urlsplit(normalized).path)]
    return contact, list(dict.fromkeys(candidates)), evidence


async def collect(lead: dict, *, max_pages=5, seconds=60) -> dict:
    return await asyncio.wait_for(_collect(lead, max_pages=max_pages, deadline=time.monotonic() + seconds),
                                  timeout=seconds + 10)


async def _collect(lead: dict, *, max_pages=5, deadline=None) -> dict:
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    site = normalizar(lead['site'])
    if not site:
        raise ValueError('Site inválido.')
    host = dominio(site)
    queue, visited, evidence, contacts = [site], [], [], []
    page_errors = 0
    browser = BrowserConfig(headless=True, verbose=False, user_agent=USER_AGENT, ignore_https_errors=False,
        extra_args=['--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
    # Usa o mesmo headless-shell do Playwright legado; o padrão da biblioteca
    # força o Chromium completo, que pode travar ao abrir páginas no Windows.
    browser.chrome_channel = ''
    config = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=15000,
                               wait_until='domcontentloaded', verbose=False,
                               remove_overlay_elements=False, delay_before_return_html=0.8,
                               js_code='window.scrollTo(0, document.body.scrollHeight)')
    async with AsyncWebCrawler(config=browser) as crawler:
        crawler.crawler_strategy.set_hook('on_page_context_created', guard_context)
        # A navegação principal também permanece no domínio original.
        async def before_goto(page, context, url, **kwargs):
            if not normalizar(url) or dominio(url) != host:
                raise ValueError('Navegação fora do domínio.')
            return page
        crawler.crawler_strategy.set_hook('before_goto', before_goto)
        while queue and len(visited) < max_pages:
            remaining = deadline - time.monotonic() if deadline else 60
            if remaining < 1:
                page_errors += 1
                break
            url = queue.pop(0)
            if url in visited:
                continue
            visited.append(url)
            try:
                result = await asyncio.wait_for(crawler.arun(url=url, config=config), timeout=min(17, remaining))
            except (asyncio.TimeoutError, ValueError):
                page_errors += 1
                continue
            final_url = getattr(result, 'redirected_url', None) or result.url or url
            if not result.success or dominio(final_url) != host:
                page_errors += 1
                continue
            contact, candidates, found = extract_contact(lead['chave'], final_url, result.html or '')
            contacts.append(contact)
            evidence.extend(found)
            queue.extend(candidate for candidate in candidates if candidate not in visited and candidate not in queue)
    emails = tuple(dict.fromkeys(email for c in contacts for email in c.emails))
    whatsapps = _whatsapps([link for c in contacts for link in c.whatsapp_links])
    social = {name: link for c in contacts for name, link in c.redes_sociais.items()}
    cnpjs = {c.cnpj for c in contacts if c.cnpj}
    return {'ok': bool(contacts), 'emails': list(emails), 'whatsapp_links': list(whatsapps),
            'redes_sociais': social, 'cnpj': next(iter(cnpjs)) if len(cnpjs) == 1 else '',
            'paginas': visited, 'evidencias': evidence, 'page_errors': page_errors,
            **({'erro': 'PageErrors'} if not contacts and page_errors else {})}
