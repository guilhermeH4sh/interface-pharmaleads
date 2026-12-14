# Comparação das sessões ampliadas do PharmaLeads

Resultado observado após publicar `1548ee0` (prioridade por cidades pouco exploradas e prazo proporcional à busca). Nenhuma destas sessões utilizou Crawl4AI. Fontes: logs dos jobs no serviço Render exclusivo do PharmaLeads, eventos terminais do Render e contagem de `public.pharmaleads` no Supabase autorizado.

| Indicador | Sessão anterior | Sessão com ajustes |
| --- | ---: | ---: |
| Leads novos no Supabase | 1.040 | 1.022 |
| Contatos sincronizados, incluindo existentes | 2.810 | 1.109 |
| Novos / sincronizados | 37,0% | 92,2% |
| Duração total do job | 1h37min57s | 42min25s |
| Leads novos por hora, pela duração total | aproximadamente 637 | aproximadamente 1.446 |
| Rodadas processadas | 30, incluindo 3 puladas | 11, todas concluídas |
| Rodadas puladas por timeout | 3 | 0 |
| Estado terminal | Falha parcial por timeout, com meta atingida | Sucesso, com meta atingida |

Rendimento observado: aproximadamente **2,27 vezes mais leads novos por hora**. A proporção de registros já existentes caiu bastante. Essa é uma comparação entre duas sessões com localidades e cobertura inicial diferentes, não um experimento controlado que isola o efeito de cada alteração. Não representa garantia de rendimento para as próximas execuções.

## Identificação e horários

- Anterior: `job-dcf8l6l6e07s73budl40`, criada em 2026-12-13 12:07:54 UTC e encerrada às 13:45:51 UTC. Em Brasília: 09:07:54–10:45:51 de 13/12/2026.
- Com ajustes: `job-dcfkvvl6e07s73d49mag`, criada em 2026-12-14 02:10:06 UTC e encerrada às 02:52:30 UTC. Em Brasília: 23:10:06–23:52:30 de 13/12/2026.
- Versão da segunda sessão: `1548ee0bfb36959cfa3f4a09527b1b66c85d1aed`.
- Mesmos segmentos e profundidade nas duas: varejo e manipulação, profundidade 3; meta de 1.000 novos, sem busca de e-mails ou enriquecimento de sites no modo nacional.
- A segunda sessão começou em Barreiras/BA e Crato/CE, escolhidas pela cobertura baixa, e terminou após Piripiri/PI e Floriano/PI.

## Conferência no banco

A base passou de **23.335 para 24.357 leads**, diferença de **1.022**, igual ao total de novos informado pelo job. A última gravação desta sessão foi registrada em 2026-12-14 02:52:23 UTC.

## Correções de segurança posteriores

A revisão de segurança foi feita enquanto a sessão já estava em andamento. As alterações de ambiente do navegador, validação de links, preservação de evidências e leitura de progresso não participaram destes números. Foram verificadas separadamente por uma suíte de 139 testes antes da publicação.
