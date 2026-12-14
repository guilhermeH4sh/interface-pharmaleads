"""Transporte de páginas públicas com conexão fixada ao IP validado."""
from __future__ import annotations

import asyncio
import http.client
import ipaddress
import socket
import ssl
from urllib.parse import quote, urlsplit

from .enriquecedor import USER_AGENT, url_publica

MAX_RESPONSE = 2 * 1024 * 1024


def public_address(url: str) -> tuple[str, int, str]:
    if not url_publica(url):
        raise ValueError('URL não pública.')
    parts = urlsplit(url)
    port = parts.port or (443 if parts.scheme == 'https' else 80)
    addresses = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(
        parts.hostname, port, type=socket.SOCK_STREAM)))
    if not addresses or any(not ipaddress.ip_address(ip).is_global or
                            ipaddress.ip_address(ip).is_multicast for ip in addresses):
        raise ValueError('Destino não público.')
    return parts.hostname.encode('idna').decode('ascii'), port, next((ip for ip in addresses if ':' not in ip), addresses[0])


def fetch_public(url: str, method='GET') -> tuple[int, dict, bytes]:
    if method not in ('GET', 'HEAD'):
        raise ValueError('Método bloqueado.')
    host, port, address = public_address(url)
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(host, port, timeout=5)
    try:
        connection.sock = socket.create_connection((address, port), timeout=5)
        if parts.scheme == 'https':
            connection.sock = ssl.create_default_context().wrap_socket(connection.sock, server_hostname=host)
        path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
        if parts.query:
            path += '?' + quote(parts.query, safe='=&%/:?+@,;[]')
        connection.request(method, path, headers={'Host': host, 'User-Agent': USER_AGENT,
                                                  'Accept': '*/*', 'Accept-Encoding': 'identity'})
        response = connection.getresponse()
        body = response.read(MAX_RESPONSE + 1)
        if len(body) > MAX_RESPONSE:
            raise ValueError('Resposta acima do limite.')
        headers = {k.lower(): v for k, v in response.getheaders() if k.lower() not in {
            'connection', 'transfer-encoding', 'content-length', 'set-cookie', 'alt-svc'}}
        return response.status, headers, body
    finally:
        connection.close()


async def guard_context(page, context, **_):
    """O Chromium não resolve novamente o DNS após nossa validação (rebinding)."""
    async def intercept(route):
        request = route.request
        if request.method not in ('GET', 'HEAD') or request.resource_type in ('image', 'media', 'font', 'stylesheet'):
            await route.abort()
            return
        try:
            status, headers, body = await asyncio.to_thread(fetch_public, request.url, request.method)
            await route.fulfill(status=status, headers=headers, body=body)
        except Exception:
            await route.abort()

    await context.route('**/*', intercept)
    if not hasattr(context, 'route_web_socket'):
        raise RuntimeError('Versão de navegador sem bloqueio de WebSocket.')
    async def close_socket(ws):
        await ws.close()
    await context.route_web_socket('**/*', close_socket)
    await context.add_init_script("""(() => {
      if (globalThis.ServiceWorkerContainer) Object.defineProperty(
        ServiceWorkerContainer.prototype, 'register', {
          value: () => Promise.reject(new Error('Service workers disabled')),
          configurable: false, writable: false
        });
    })();""")
    return page
