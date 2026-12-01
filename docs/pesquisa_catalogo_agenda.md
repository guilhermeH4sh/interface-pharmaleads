# Pesquisa do catálogo e coleta automática

## Interface

- Ao abrir Leads, nenhuma linha é consultada ou exibida até uma pesquisa explícita.
- Nos filtros inferiores, escolher um estado ou Todas as UFs, selecionar os tipos e clicar em Aplicar filtros consulta apenas `public.pharmaleads`. O formulário superior duplicado foi removido.
- Aplicar os filtros laterais também confirma o recorte escolhido. Limpar filtros esconde os resultados e exige nova pesquisa.
- A consulta inclui contatos já adicionados ao CRM. Não tem limite de 50 resultados: usa paginação e preserva exportação e seleção do recorte completo.
- A tela consulta atualizações do catálogo a cada minuto quando visível. Não consulta nem inicia jobs do Render.
- As métricas gerais continuam agregadas; não representam necessariamente o recorte da tabela.

## Executor municipal e agenda

O único serviço autorizado é `srv-dbpeenom7kps73amrt80`. Nenhuma agenda foi criada ou ativada nesta alteração.

O executor incremental usa todos os municípios do catálogo `api/municipios_ibge.json`, em ordem alfabética por UF. O padrão `CRON_MAX_CITIES=0` considera toda a fila pendente e a execução para pelo prazo total de 15 minutos, mantendo lotes pequenos e concorrência 1. Checkpoints concluídos são ignorados nas próximas execuções.

O fluxo legado de `agenda.py` permanece por compatibilidade, com limites próprios. Ele não recebe automaticamente o comportamento do novo executor. Não ativar os dois caminhos simultaneamente. O roteamento legado agora recusa URL ou service ID fora do PharmaLeads.

Consulte [o procedimento de isolamento, ativação e rollback](operations/isolated-scraper.md). O provisionamento do checkpoint e da credencial exclusiva ainda é necessário antes de executar o novo fluxo em produção.
