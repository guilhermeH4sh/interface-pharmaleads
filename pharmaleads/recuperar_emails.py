"""Refaz as buscas dos leads atuais e acrescenta somente e-mails no Supabase."""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from . import config
from .banco import pegar
from .coletor import Opcoes, localizar_gosom, montar_comando
from .config import ErroPharmaLeads
from .enriquecedor import emails_publicos
from .supabase import Supabase


def consulta(lead: dict) -> str:
    link = lead.get('link') or ''
    try:
        url = urlsplit(link)
        if (url.scheme == 'https' and url.hostname in ('www.google.com', 'maps.google.com', 'maps.app.goo.gl')
                and not (url.username or url.password or '#!#' in link or any(c.isspace() for c in link))):
            return link
    except ValueError:
        pass
    partes = [lead.get(campo) or '' for campo in ('nome', 'endereco', 'local_busca')]
    return ' '.join(' '.join(partes).replace('#!#', ' ').split()) or lead['chave']


def resultados(csv_path: Path, chaves: set[str]) -> dict[str, str]:
    """Ignora resultados que não correspondem a uma chave do lote."""
    encontrados = {}
    csv.field_size_limit(20 * 1024 * 1024)
    with csv_path.open(encoding='utf-8-sig', newline='') as arquivo:
        for linha in csv.DictReader(arquivo):
            if None in linha or None in linha.values():
                continue
            identidades = {pegar(linha, campo) for campo in ('cid', 'place_id', 'data_id', 'link')}
            if not any(identidades):
                identidades.add(f"{pegar(linha, 'title', 'name')}|{pegar(linha, 'address')}".lower())
            for chave in chaves.intersection(identidades):
                email = pegar(linha, 'emails', 'email')
                encontrados[chave] = ', '.join(filter(None, (encontrados.get(chave), email)))
    return encontrados


def salvar_estado(caminho: Path, estado: dict) -> None:
    temporario = caminho.with_suffix('.tmp')
    temporario.write_text(json.dumps(estado, ensure_ascii=False), encoding='utf-8')
    temporario.replace(caminho)


@contextmanager
def bloquear_estado(caminho: Path):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    with caminho.with_suffix('.lock').open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as erro:
            raise ErroPharmaLeads('Já existe uma busca usando este arquivo de progresso.') from erro
        yield


def atualizar_escopo(cliente: Supabase, estado: dict) -> int:
    """Inclui leads recentes sem e-mail sem alterar o progresso já concluído."""
    existentes = {lead['chave'] for lead in estado['leads']}
    novos = []
    for lead in cliente.listar_chave('chave,nome,endereco,local_busca,link,site,emails'):
        if lead['chave'] in existentes or emails_publicos(lead.get('emails') or ''):
            continue
        novos.append({campo: lead.get(campo) or '' for campo in
                      ('chave', 'nome', 'endereco', 'local_busca', 'link')})
    novos.sort(key=lambda lead: lead['chave'])
    estado['leads'].extend(novos)
    return len(novos)


def varrer(cliente: Supabase, caminho: Path, tamanho: int, limite: int, concorrencia: int,
           somente_sem_email: bool = False, timeout_min: int = 30,
           atualizar: bool = False) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    if caminho.exists():
        estado = json.loads(caminho.read_text(encoding='utf-8'))
    else:
        leads = list(cliente.listar_chave('chave,nome,endereco,local_busca,link,site,emails'))
        if not leads:
            raise ErroPharmaLeads('Nenhum lead acessível no Supabase.')
        # Processa primeiro os leads com site e sem e-mail para validar a coleta cedo.
        leads.sort(key=lambda lead: (not (lead['site'] and not lead['emails']), lead['chave']))
        for lead in leads:
            del lead['emails'], lead['site']
        estado = {'leads': leads, 'consultados': 0, 'encontrados': 0, 'atualizados': 0, 'sem_correspondencia': []}
        salvar_estado(caminho, estado)
    if atualizar:
        adicionados = atualizar_escopo(cliente, estado)
        if adicionados:
            salvar_estado(caminho, estado)
        print(f'{adicionados} leads recentes sem e-mail acrescentados ao escopo.', flush=True)

    opcoes = Opcoes(bin=localizar_gosom(), concorrencia=concorrencia, profundidade=1,
                    emails=True, inatividade='1m', timeout_min=timeout_min)
    total = len(estado['leads'])
    inicio = estado['consultados']
    fim = min(total, inicio + limite) if limite else total
    print(f'Base fixada em {total} leads. Retomando em {inicio}/{total}.', flush=True)
    with tempfile.TemporaryDirectory(prefix='pharmaleads-emails-') as pasta:
        entrada = Path(pasta) / 'consultas.txt'
        saida = Path(pasta) / 'resultados.csv'
        tamanho_atual = tamanho
        falhas_consecutivas = 0
        while estado['consultados'] < fim:
            posicao = estado['consultados']
            lote_original = estado['leads'][posicao:min(posicao + tamanho_atual, fim)]
            lote = lote_original
            if somente_sem_email:
                chaves_originais = {lead['chave'] for lead in lote_original}
                cobertos = {row['chave'] for row in cliente.buscar(chaves_originais).values()
                            if emails_publicos(row.get('emails') or '')}
                lote = [lead for lead in lote_original if lead['chave'] not in cobertos]
            chaves = {lead['chave'] for lead in lote}
            encontrados = {}
            falha = None
            if lote:
                entrada.write_text('\n'.join(consulta(lead) for lead in lote) + '\n', encoding='utf-8')
                saida.unlink(missing_ok=True)
                print(f'Buscando {len(lote)} leads na faixa {posicao + 1} a {posicao + len(lote_original)} de {total}.', flush=True)
                try:
                    with caminho.with_suffix('.gosom.log').open('w', encoding='utf-8') as log:
                        subprocess.run(montar_comando(opcoes, entrada, saida), check=True,
                                       stdout=log, stderr=subprocess.STDOUT, timeout=opcoes.timeout_min * 60,
                                       env={**os.environ, 'DISABLE_TELEMETRY': '1'})
                except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as erro:
                    falha = erro
                if saida.is_file():
                    encontrados = resultados(saida, chaves)
            for chave, emails in encontrados.items():
                estado['atualizados'] += cliente.adicionar_emails(chave, emails)
            if chaves and (falha is not None or not encontrados) and chaves - encontrados.keys():
                # Um site problemático não deve impedir todos os leads seguintes.
                # Isola o lote e preserva qualquer linha completa já retornada.
                salvar_estado(caminho, estado)
                if tamanho_atual > 1:
                    tamanho_atual = 1
                    print('Lote sem resultado completo; isolando leads individualmente.', flush=True)
                    continue
                if falha is not None:
                    falhas_consecutivas += 1
                    if falhas_consecutivas >= 3:
                        raise ErroPharmaLeads('Três leads seguidos falharam; confira o Gosom ou a conexão.')
                estado.setdefault('falhas_sem_resultado', []).extend(chaves - encontrados.keys())
                print(f'Lead sem resultado registrado para nova tentativa: {posicao + 1}/{total}.', flush=True)
            else:
                falhas_consecutivas = 0
            estado['consultados'] += len(lote_original)
            estado['pulados_com_email'] = estado.get('pulados_com_email', 0) + len(lote_original) - len(lote)
            estado['encontrados'] += len(encontrados)
            estado['sem_correspondencia'].extend(sorted(chaves - encontrados.keys()))
            salvar_estado(caminho, estado)
            if tamanho_atual == 1:
                tamanho_atual = tamanho
            print(f"{estado['consultados']}/{total} verificados, {estado['encontrados']} correspondências, "
                  f"{estado['pulados_com_email']} já tinham e-mail, "
                  f"{estado['atualizados']} leads com e-mails acrescentados.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--estado', type=Path, default=config.pasta_dados() / 'recuperacao_emails.json')
    parser.add_argument('--lote', type=int, default=160)
    parser.add_argument('--limite', type=int, default=0, help='Máximo nesta execução. Zero continua até o fim.')
    parser.add_argument('--concorrencia', type=int, choices=range(1, 9), default=4)
    parser.add_argument('--timeout-min', type=int, default=30,
                        help='Tempo máximo de cada lote do Gosom, em minutos.')
    parser.add_argument('--somente-sem-email', action='store_true',
                        help='Pula leads que já têm e-mail com domínio público no Supabase.')
    parser.add_argument('--atualizar-escopo', action='store_true',
                        help='Acrescenta ao estado leads recentes que continuam sem e-mail.')
    args = parser.parse_args()
    if args.lote < 1 or args.limite < 0 or args.timeout_min < 1:
        parser.error('Informe lote e timeout positivos e limite não negativo.')
    try:
        with bloquear_estado(args.estado):
            varrer(Supabase(), args.estado, args.lote, args.limite, args.concorrencia,
                   args.somente_sem_email, args.timeout_min, args.atualizar_escopo)
        return 0
    except (ErroPharmaLeads, OSError, ValueError, subprocess.SubprocessError) as erro:
        print(f'Busca interrompida: {erro}', flush=True)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
