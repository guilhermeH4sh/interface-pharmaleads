"""Destinos autorizados e ambiente mínimo dos navegadores do coletor."""

import os

PROJECT_ID = 'zofekhywrxlgziqcfeml'
SUPABASE_HOST = f'{PROJECT_ID}.supabase.co'
RENDER_SERVICE_ID = 'srv-dbpeenom7kps73amrt80'
COLLECTOR_URL = 'https://pharmaleads-collector.onrender.com'
POOLER_HOST = 'aws-0-us-east-2.pooler.supabase.com'


def browser_environment(source=None) -> dict[str, str]:
    """Não repassa credenciais do banco, Render ou provedores ao navegador."""
    allowed = {'PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP',
               'TMPDIR', 'LOCALAPPDATA', 'APPDATA', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH',
               'PLAYWRIGHT_BROWSERS_PATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR'}
    source = os.environ if source is None else source
    return {**{key: value for key, value in source.items() if key.upper() in allowed},
            'DISABLE_TELEMETRY': '1'}
