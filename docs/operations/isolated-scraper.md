# Executor municipal exclusivo — alterações locais, não publicadas

> Registro histórico anterior à publicação. Para o estado atual, a agenda e as
> proteções de isolamento, consulte [Isolamento da coleta PharmaLeads](feature-isolamento-pharmaleads.md).

## Escopo autorizado

- Supabase: `zofekhywrxlgziqcfeml`, host `zofekhywrxlgziqcfeml.supabase.co`.
- Render: somente `srv-dbpeenom7kps73amrt80`, URL `https://pharmaleads-collector.onrender.com`.
- Não criar outro serviço, acionar outro cron ou executar migrations em outro banco.
- A proposta `render.scraper.yaml` foi retirada: criava um segundo serviço. Esta entrega não configura uma agenda remota. O serviço autorizado é Web Service; criar um Cron Job nativo separado exigiria ampliar expressamente o escopo.

## Cobertura máxima com carga limitada

O executor `python -m pharmaleads.scraper_cron` considera todos os municípios do catálogo local IBGE, ordenados alfabeticamente dentro de cada UF sem diferença de acentos. Os 27 estados são distribuídos em três grupos fixos de nove, correspondentes às janelas de 10h, 16h e 22h UTC (07h, 13h e 19h de Brasília). Em cada sessão as UFs do grupo se alternam, uma cidade por vez; o checkpoint faz a próxima sessão desse grupo avançar para cidades ainda pendentes. O DF possui apenas Brasília. `CRON_MAX_CITIES=0` remove o teto de 105/200 cidades. Um valor positivo permite testes menores e não pode exceder o catálogo.

A execução processa cidades sequencialmente até acabar a fila ou atingir `CRON_MAX_SECONDS` (padrão e máximo 900 segundos: 15 minutos). O limite por cidade é 180 segundos (3 minutos), também máximo. Valores antigos acima desses limites são recusados; o encerramento de subprocessos e consultas em andamento pode acrescentar alguns segundos. Profundidade padrão 2, máximo 3; um navegador, quatro termos por cidade, sem busca adicional de e-mails. Não há garantia de processar todo o Brasil em uma execução nem de esgotar os resultados do Google.

O checkpoint persistente ignora municípios concluídos. Falhas aguardam seis horas; após três tentativas a cidade exige revisão. A fila não reinicia pelo calendário. Ao terminar todo o catálogo, fica vazia até uma nova campanha ou revisão explícita dos checkpoints; não há reset automático. Cidades posteriores continuam disponíveis mesmo quando uma anterior está em espera. O grupo padrão é escolhido pelo horário UTC da execução; `--city` seleciona uma cidade específica para teste, independentemente do grupo.

CSV vazio ou sem arquivo não marca sucesso e não interrompe as demais cidades. Uma interrupção durante gravação mantém a cidade pendente: lotes confirmados permanecem e são deduplicados na retomada.

## Isolamento e limites

- `isolation.py` fixa o projeto, serviço e coletor autorizados.
- Agenda e proxy recusam URLs diferentes antes de transmitir token/chave Render; o cliente One-Off recusa outro service ID.
- Frontend recusa configuração de autenticação alternativa. Cliente REST recusa outros projetos.
- O novo executor usa `scraper_store.py`: **Session pooler** IPv4 no host confirmado `aws-0-us-east-2.pooler.supabase.com`, porta 5432, usuário `pharmaleads_collector.zofekhywrxlgziqcfeml`, TLS verificado. Host, usuário e projeto são fixos no código; o Render precisa apenas de `CRON_DATABASE_PASSWORD`, a senha exclusiva dessa role. O Transaction pooler (6543) e outros destinos são recusados.
- Uma conexão por execução. Trava de sessão `pg_try_advisory_lock`: uma segunda execução sai sem iniciar navegador. Limite proposto da role: duas conexões para permitir essa verificação.
- Lotes de até 50 com pausa de cinco segundos; teto teórico 600 registros/minuto, reduzido pelo tempo das consultas. Statement timeout 8s, lock timeout 2s e transação 15s.
- Gosom recebe somente variáveis de sistema necessárias; não recebe as credenciais do banco ou do Render.
- Apenas origem Google Maps é aceita pelo executor. O upsert preserva CRM, e-mails e verificações existentes.

## Provisionamento pendente

`supabase/proposals/isolated_scraper.sql` foi aplicado pelo usuário ao projeto autorizado e seus objetos foram verificados. Cria permissões específicas em `public.pharmaleads` e schema privado `pharmaleads_ops` com controle e checkpoint; `enabled=false` e zero checkpoints no momento da conferência. A role `pharmaleads_collector` recebeu LOGIN e senha em uma etapa posterior, também verificada sem consultar a senha. Não usa pg_cron ou manutenção pesada. As migrations históricas não devem ser reexecutadas como procedimento de ativação.

Antes de ativar: publicar primeiro o código que filtra o ambiente entregue ao Gosom; só depois configurar `CRON_DATABASE_PASSWORD` no Render. A versão publicada anteriormente repassa o ambiente do serviço ao subprocesso e não deve receber essa nova senha. Validar TLS/conectividade pelo Session pooler a partir do Render, imagem Docker e consumo de memória. O Dockerfile do serviço existente inclui a dependência do novo executor, mas nenhuma imagem foi construída ou publicada nesta etapa.

A trava do novo executor não coordena caminhos legados que não a utilizam. Não habilitar execução automática enquanto houver possibilidade de acionamento concorrente pelo coletor legado. Definir o acionamento exclusivamente no serviço autorizado antes de publicar; não usar a remoção do teto municipal como autorização para habilitar serviços adicionais.

O proxy do Vite aponta `/api` somente para `127.0.0.1:8765`; testar a API em desenvolvimento exige iniciar o servidor local nesse endereço. O desenvolvimento não encaminha chamadas de coleta à Vercel de produção.

## Teste de uma cidade

Após provisionamento aprovado, em ambiente controlado:

```text
CRON_ENABLED=true
CRON_MAX_CITIES=1
CRON_MAX_SECONDS=180
CRON_CITY_SECONDS=120
python -m pharmaleads.scraper_cron --city "Sorocaba, SP"
```

O controle no banco também precisa estar habilitado pelo administrador. Confirmar logs, gravação, deduplicação, checkpoint, interrupção e retomada. Iniciar duas execuções controladas: a segunda deve sair com `another_run_holds_lock`. Medir memória/CPU, conexões, locks e latência do painel antes de ampliar o tempo disponível.

## Desligamento

`CRON_ENABLED=false` impede próximas execuções antes de conectar. Não altera o ambiente de um processo já iniciado. Para parar uma execução corrente, somente no projeto autorizado: `UPDATE pharmaleads_ops.control SET enabled=false WHERE id=1;`. A verificação ocorre entre lotes e durante a espera pelo Gosom, respeitando os timeouts das consultas em andamento.

Cancelar a execução específica no serviço autorizado se necessário. O fechamento da conexão libera a trava. Preservar leads/checkpoints; não excluir tabelas nem executar VACUUM. Após corrigir uma falha, revisar somente o checkpoint da cidade correspondente antes de liberá-la novamente.

## Evidência e limites

Os testes locais verificam rejeição de destinos, catálogo completo, retomada, limite de tempo, CSV vazio, interrupção e ausência de credenciais no navegador. PostgreSQL WASM testa SQL/RLS/upsert localmente. Não comprovam permissões remotas, capacidade máxima do plano ou conectividade da imagem no Render. Nenhum commit, deploy, agenda remota ou alteração de banco faz parte desta etapa.
