"""Executa uma rodada do coletor; cada CSV válido é salvo em public.pharmaleads."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .banco import Banco
from .config import ErroPharmaLeads
from .gerador import montar_consultas, validar_segmentos

MARCADOR_PROGRESSO = 'PHARMALEADS_PROGRESS '
SEM_RESULTADOS = 3
FALHA_SINCRONIZACAO = 4
TEMPO_LIMITE = 124

TERMOS_POR_SEGMENTO = {'varejo': 3, 'manipulacao': 1, 'homeopatia': 1,
                       'veterinaria': 1, 'distribuidoras': 2}


def configuracao() -> tuple[list[str], int, bool, bool]:
    locais = [x.strip() for x in os.environ.get('LOCAIS', '').splitlines() if x.strip()]
    segmentos = [x.strip() for x in os.environ.get('SEGMENTOS', '').split(',') if x.strip()]
    try:
        profundidade = int(os.environ.get('PROFUNDIDADE', '1'))
    except ValueError:
        raise ErroPharmaLeads('Profundidade inválida.') from None
    if (not locais or len(locais) > 20 or
            any(len(x) > 100 or '#!#' in x or any(ord(c) < 32 for c in x) for x in locais)):
        raise ErroPharmaLeads('Informe de 1 a 20 locais válidos.')
    validar_segmentos(segmentos)
    if not segmentos or not 1 <= profundidade <= 10:
        raise ErroPharmaLeads('Segmentos ou profundidade inválidos.')
    if len(montar_consultas(locais, segmentos)) > 20:
        raise ErroPharmaLeads('Esta coleta excede 20 buscas.')
    if not all(os.environ.get(x) for x in ('SUPABASE_EMAIL', 'SUPABASE_PASSWORD')):
        raise ErroPharmaLeads('Configure SUPABASE_EMAIL e SUPABASE_PASSWORD no ambiente do coletor.')
    return (montar_consultas(locais, segmentos), profundidade,
            os.environ.get('EMAILS', 'true') == 'true', os.environ.get('ENRIQUECER_SITES') == 'true')


def _sinalizar_grupo(pid: int, sinal: int) -> None:
    try:
        os.killpg(pid, sinal)
    except ProcessLookupError:
        pass


def _encerrar(proc: subprocess.Popen) -> None:
    if os.name == 'posix':
        _sinalizar_grupo(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            pass
        finally:
            # O líder pode sair antes do Chromium. Finalize o grupo restante.
            _sinalizar_grupo(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
    elif proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _rodar_processo(comando: list[str], timeout: int = 1500) -> None:
    """Roda o Gosom e encerra o processo quando o serviço recebe SIGTERM."""
    # O scraper não precisa receber as credenciais usadas para gravar os leads.
    permitidas = {'PATH', 'HOME', 'USERPROFILE', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP',
                  'TMPDIR', 'LOCALAPPDATA', 'APPDATA', 'LANG', 'LC_ALL', 'LD_LIBRARY_PATH',
                  'PLAYWRIGHT_BROWSERS_PATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR'}
    ambiente = {chave: valor for chave, valor in os.environ.items() if chave.upper() in permitidas}
    ambiente['DISABLE_TELEMETRY'] = '1'
    proc = subprocess.Popen(
        comando,
        stdout=sys.stderr if os.environ.get('PHARMALEADS_PROGRESS') == '1' else None,
        start_new_session=os.name == 'posix',
        env=ambiente,
    )
    anterior = signal.getsignal(signal.SIGTERM) if hasattr(signal, 'SIGTERM') else None

    def _parar(_signum=None, _frame=None):
        _encerrar(proc)
        raise SystemExit(143)

    try:
        if hasattr(signal, 'SIGTERM'):
            signal.signal(signal.SIGTERM, _parar)
        codigo = proc.wait(timeout=timeout)
        if codigo:
            _encerrar(proc)
            raise subprocess.CalledProcessError(codigo, comando)
    except subprocess.TimeoutExpired:
        _encerrar(proc)
        raise
    finally:
        if hasattr(signal, 'SIGTERM') and anterior is not None:
            signal.signal(signal.SIGTERM, anterior)
        if proc.poll() is None:
            _encerrar(proc)


# Compatibilidade com testes e integrações que ainda substituem o executor antigo.
_rodar_docker = _rodar_processo


def _sanitizar_erro(exc: BaseException | str, proxies: str) -> str:
    texto = str(exc)
    return texto.replace(proxies, '[redacted-proxy]') if proxies else texto


def _comando_gosom(base: Path, saida: Path, profundidade: int, emails: bool) -> list[str]:
    """Monta o comando local no Render ou o comando Docker usado no desenvolvimento."""
    binario = os.environ.get('GOSOM_BIN', '').strip()
    concorrencia = os.environ.get('GOSOM_CONCURRENCY', '1')
    if concorrencia not in {'1', '2', '3', '4'}:
        concorrencia = '1'
    argumentos = ['-input', str(base / 'input.txt'), '-results', str(saida),
                  '-c', concorrencia, '-depth', str(profundidade), '-lang', 'pt-BR',
                  '-exit-on-inactivity', '45s']
    if emails:
        argumentos.append('-email')
    proxies = os.environ.get('GOSOM_PROXIES', '').strip()
    if proxies:
        argumentos.extend(['-proxies', proxies])
    if binario:
        return [binario, *argumentos]
    imagem = os.environ.get('GOSOM_IMAGE', 'gosom/google-maps-scraper:latest')
    argumentos[1] = '/gmapsdata/input.txt'
    argumentos[3] = '/gmapsdata/results.csv'
    return ['docker', 'run', '--rm', '-v', f'{base.resolve()}:/gmapsdata', imagem, *argumentos]


def _progresso(etapa: str, **dados: int) -> None:
    if os.environ.get('PHARMALEADS_PROGRESS') == '1':
        print(MARCADOR_PROGRESSO + json.dumps({'stage': etapa, **dados}), flush=True)


def main() -> int:
    proxies = os.environ.get('GOSOM_PROXIES', '').strip()
    try:
        inicio = time.monotonic()
        consultas, profundidade, emails, enriquecer = configuracao()
        with tempfile.TemporaryDirectory(prefix='pharmaleads-cloud-') as tmp:
            base = Path(tmp)
            banco = Banco()
            try:
                # Um único processo mantém o navegador preparado para toda a rodada.
                # O Gosom devolve input_id em cada linha, portanto segmento e local
                # continuam corretos mesmo com várias consultas no mesmo CSV.
                (base / 'input.txt').write_text('\n'.join(consultas) + '\n', encoding='utf-8')
                saida = base / 'results.csv'
                comando = _comando_gosom(base, saida, profundidade, emails)
                ultimo_erro: Exception | None = None
                parcial = False
                print(f"Rodada com {len(consultas)} buscas; concorrência {comando[comando.index('-c') + 1]}.", flush=True)
                try:
                    max_tentativas = int(os.environ.get('GOSOM_MAX_ATTEMPTS', '2'))
                except ValueError:
                    max_tentativas = 1
                max_tentativas = min(max(max_tentativas, 1), 2)
                for tentativa in range(1, max_tentativas + 1):
                    saida.unlink(missing_ok=True)
                    try:
                        _progresso('searching' if tentativa == 1 else 'retrying')
                        _rodar_docker(comando, timeout=int(os.environ.get('GOSOM_TIMEOUT', '1500')))
                        if not saida.is_file():
                            raise ErroPharmaLeads('Gosom não gerou o CSV de resultados.')
                        _progresso('importing')
                        novos, existentes = banco.importar_csv(saida, sincronizar=False)
                        break
                    except (ErroPharmaLeads, OSError, subprocess.CalledProcessError,
                            subprocess.TimeoutExpired) as exc:
                        ultimo_erro = exc
                        # O processo já foi encerrado pelo executor. Preserve os
                        # registros completos antes de qualquer retry ou limpeza.
                        if saida.is_file():
                            novos, existentes = banco.importar_csv(saida, sincronizar=False)
                            if novos or existentes:
                                parcial = True
                                print(f'Rodada interrompida; salvando CSV parcial: {_sanitizar_erro(exc, proxies)}', flush=True)
                                break
                        if tentativa < max_tentativas:
                            print('Resultado inválido; repetindo a rodada uma vez.', flush=True)
                            time.sleep(min(30, 5 * tentativa))
                else:
                    if isinstance(ultimo_erro, subprocess.TimeoutExpired):
                        raise ultimo_erro
                    raise ErroPharmaLeads(f'Rodada falhou após {max_tentativas} tentativa(s): {_sanitizar_erro(ultimo_erro or "", proxies)}')
                resultados = banco.ultimas_metricas['resultados_por_consulta']
                consultas_com_resultados = 0
                for linha in consultas:
                    consulta, _, rotulo = linha.partition(' #!#')
                    quantidade = resultados[rotulo]
                    consultas_com_resultados += int(quantidade > 0)
                    print(f'Consulta {consulta}: {quantidade} registro(s) no CSV.', flush=True)
                if not (novos or existentes):
                    _progresso('round_complete', queries=len(consultas),
                               queries_with_results=0, duration_seconds=int(time.monotonic() - inicio))
                    print('Gosom terminou sem retornar estabelecimentos utilizáveis.', file=sys.stderr)
                    return SEM_RESULTADOS
                enriquecidos = 0
                if enriquecer:
                    _progresso('enriching')
                    from .enriquecedor import enriquecer_sites
                    candidatos = banco.candidatos_enriquecimento(banco.ultimas_chaves_novas)
                    for contato in enriquecer_sites(candidatos, limite=100):
                        enriquecidos += banco.registrar_enriquecimento(contato)
                pendentes = banco.con.execute('SELECT count(*) FROM sync_pendente').fetchone()[0]
                from .enriquecedor import emails_publicos
                com_email = sum(bool(emails_publicos(registro[0])) for registro in banco.con.execute(
                    'SELECT lugares.emails FROM lugares JOIN sync_pendente USING(chave)'))
                _progresso('syncing', found_leads=novos + existentes, new_leads=novos,
                           with_email=com_email, without_email=pendentes - com_email)
                novos_supabase = 0
                def contar_novos(total: int) -> None:
                    nonlocal novos_supabase
                    novos_supabase += total

                erro_sync = None
                enviados = 0
                if pendentes:
                    for tentativa_sync in range(2):
                        try:
                            enviados = banco.sincronizar_pendentes(
                                obrigatorio=True, ao_enviar=lambda total: _progresso('synced', synced_leads=total),
                                ao_novos=contar_novos,
                            )
                            erro_sync = None
                            break
                        except (ErroPharmaLeads, OSError) as exc:
                            erro_sync = exc
                            if tentativa_sync == 0:
                                time.sleep(3)
                duracao = max(time.monotonic() - inicio, 1)
                _progresso('round_complete', new_supabase_leads=novos_supabase,
                           queries=0 if parcial else len(consultas), duration_seconds=int(duracao),
                           queries_with_results=0 if parcial else consultas_com_resultados,
                           local_duplicates=banco.ultimas_metricas['duplicados_locais'],
                           new_leads_per_hour=int(novos_supabase * 3600 / duracao))
                if erro_sync is not None:
                    print(f'Falha ao gravar no Supabase: {_sanitizar_erro(erro_sync, proxies)}', file=sys.stderr)
                    return FALHA_SINCRONIZACAO
                from .whatsapp_check import run_configured_check
                whatsapp_result = run_configured_check()
                if whatsapp_result is not None:
                    print(json.dumps({'whatsapp': whatsapp_result}), flush=True)
                rotulo_final = 'Coleta parcial' if parcial else 'Coleta concluída'
                print(f'{rotulo_final}: {novos} novos, {existentes} atualizados; '
                      f'{enriquecidos} enriquecidos; {enviados} enviados, '
                      f'{novos_supabase} novos no Supabase em {duracao:.0f}s.', flush=True)
                if parcial:
                    return TEMPO_LIMITE if isinstance(ultimo_erro, subprocess.TimeoutExpired) else 1
            finally:
                banco.fechar()
        return 0
    except subprocess.TimeoutExpired as exc:
        print(f'Rodada excedeu o limite de tempo: {_sanitizar_erro(exc, proxies)}', file=sys.stderr)
        return TEMPO_LIMITE
    except (ErroPharmaLeads, OSError, subprocess.CalledProcessError) as exc:
        print(f'Coleta falhou: {_sanitizar_erro(exc, proxies)}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
