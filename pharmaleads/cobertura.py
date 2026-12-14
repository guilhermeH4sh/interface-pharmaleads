"""Fila determinística usada pela cobertura nacional no serviço de coleta."""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter
from pathlib import Path

from . import config
from .config import ErroPharmaLeads
from .gerador import validar_segmentos

# Coletas com e-mail visitam também os sites dos estabelecimentos. Mantemos
# cada rodada pequena para controlar memória, duração e bloqueios no serviço.
LIMITE_BUSCAS = 8
MAX_RODADAS_NACIONAL = 200


def _plano() -> tuple[list[str], list[str]]:
    caminho = Path(__file__).resolve().parent.parent / 'api' / 'cobertura_nacional.json'
    dados = json.loads(caminho.read_text(encoding='utf-8'))
    return list(dados['capitais']), list(dados['interior'])


def locais_nacionais() -> list[str]:
    capitais, interior = _plano()
    return capitais + interior


def chave_local(local: str) -> str:
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', local)
                           if not unicodedata.combining(c)).casefold().split())


def cobertura_atual() -> dict[str, int]:
    """Lê somente as localidades da base exclusiva, uma vez por sessão."""
    from .supabase import Supabase
    return dict(Counter(chave_local(r['local_busca']) for r in Supabase().listar_chave(
        'chave,local_busca') if r.get('local_busca')))


def priorizar_locais(locais: list[str], cobertura: dict[str, int]) -> list[str]:
    contagens = Counter()
    for local, quantidade in cobertura.items():
        contagens[chave_local(local)] += quantidade
    # Ordenação estável: empate mantém a ordem do catálogo e a diversidade de UFs.
    return sorted(locais, key=lambda local: contagens[chave_local(local)])


def montar_fila(segmentos: list[str], *, uf: str = '',
                cobertura: dict[str, int] | None = None) -> list[list[str]]:
    """Agrupa as localidades do plano sem ultrapassar oito buscas por rodada."""
    segmentos = validar_segmentos(segmentos)
    por_local = sum(len(config.SEGMENTOS[nome]['termos']) for nome in segmentos)
    tamanho = LIMITE_BUSCAS // por_local
    if por_local < 1 or tamanho < 1:
        raise ErroPharmaLeads('Os segmentos escolhidos não cabem em 8 buscas por rodada.')
    # O plano original desempata cidades com a mesma cobertura.
    locais = locais_nacionais()
    if uf:
        locais = [local for local in locais if local.endswith(f', {uf}')]
        if not locais:
            raise ErroPharmaLeads('Escolha uma UF válida para a busca ampliada.')
        from .agenda import municipios_por_uf
        vistos = set(locais)
        extras = [cidade for cidade in municipios_por_uf().get(uf, ()) if cidade not in vistos]
        locais = [*locais, *extras]
    if cobertura is not None:
        locais = priorizar_locais(locais, cobertura)
    locais = locais[:tamanho * MAX_RODADAS_NACIONAL]
    return [locais[i:i + tamanho] for i in range(0, len(locais), tamanho)]


def entradas_seguintes(rodada: int, segmentos: list[str], profundidade: str,
                       emails: str, enriquecer: str, request_id: str, *, uf: str = '',
                       fila: list[list[str]] | None = None) -> dict | None:
    """Devolve os inputs da próxima rodada, ou None quando a fila acabou."""
    if fila is None:
        fila = montar_fila(segmentos, uf=uf)
    if rodada < 1 or rodada > len(fila):
        raise ErroPharmaLeads('Rodada nacional inválida.')
    if rodada == len(fila):
        return None
    locais = fila[rodada]
    proxima = rodada + 1
    base = re.sub(r'-r\d+$', '', request_id) or 'nacional'
    return {
        'request_id': f'{base}-r{proxima}',
        'locais': '\n'.join(locais),
        'segmentos': ','.join(segmentos),
        'profundidade': profundidade,
        'emails': emails,
        'enriquecer_sites': enriquecer,
        'modo': 'estadual' if uf else 'nacional',
        **({'uf': uf} if uf else {}),
        'rodada': str(proxima),
        'total_rodadas': str(len(fila)),
        'resumo': ' · '.join(locais)[:180],
    }
