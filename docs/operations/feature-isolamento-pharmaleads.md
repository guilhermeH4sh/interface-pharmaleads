# Isolamento da coleta PharmaLeads

Data: 01/12/2026. Repositório: `guilhermeH4sh/interface-pharmaleads`, branch `main`.

## Objetivo

Restringir os destinos e as operações do coletor ao PharmaLeads, reduzindo o risco
de acesso acidental a serviços e bancos de outros projetos. As regras obrigatórias
para futuras intervenções estão em `AGENTS.md`.

## Recursos autorizados

| Recurso | Identificação |
| --- | --- |
| Banco Supabase | `zofekhywrxlgziqcfeml` |
| Dados de leads | `public.pharmaleads` |
| Controle e progresso | `pharmaleads_ops.control`, `pharmaleads_ops.city_progress` |
| Coletor Render | `srv-dbpeenom7kps73amrt80` |
| Cron Render | `crn-dbt381psrm7s73a3lk1g` |
| Ambiente Render compartilhado somente entre os recursos PharmaLeads confirmados | `evm-dc79ou7lot8c7390dovg` |

## Fluxo de coleta

O cron dispara às 10h, 16h e 22h UTC (07h, 13h e 19h em Brasília). O processo
`pharmaleads.cron_dispatch` cria um One-Off Job de 2 GB derivado do coletor
autorizado e acompanha seu resultado. O serviço web permanece no plano de 512 MB.

Cada job executa `pharmaleads.scraper_cron`: até nove cidades, um navegador,
profundidade 1, dois minutos por cidade e prazo total de 15 minutos. O encerramento
dos subprocessos pode acrescentar alguns segundos. As 27 UFs são divididas em três
grupos; as cidades avançam em ordem alfabética dentro de cada UF pelo checkpoint.
Cidades concluídas são ignoradas; a fila não reinicia automaticamente ao acabar.

O Gosom gera CSV, importado em SQLite temporário. O executor grava lotes de até 50
no banco dedicado, com pausa de cinco segundos. A trava advisory evita sobreposição
entre execuções desse executor; caminhos legados não participam da mesma trava.

## Correções desta entrega

| Problema | Proteção implementada |
| --- | --- |
| Script de teste selecionava serviço por nome | Consulta direta ao ID autorizado e validação do nome/tipo |
| Cliente Render aceitava caminhos genéricos | Lista permitida de endpoints e métodos; caminhos com travessia são recusados antes da rede |
| Logs podiam receber recurso sem comprovação de vínculo | Consulta do job no endpoint do serviço autorizado antes de buscar seus logs |
| Enriquecimento visitava sites sem validar DNS | DNS público obrigatório para todas as respostas; bloqueio de IPs privados/reservados, credenciais na URL e portas diferentes de 80/443 |
| Redirecionamentos e subrecursos sem inspeção | Interceptação de requisições HTTP pelo contexto Playwright; somente GET/HEAD, service workers bloqueados |
| SQL destrutivo sem identificação do destino | Exige controle do projeto dedicado e ausência de outras tabelas em public; falha sem essa comprovação |
| Migração histórica manipulava pg_cron | Removidas chamadas a cron.job/cron.unschedule do arquivo versionado |

O cliente REST continua recusando outros hosts Supabase. A conexão PostgreSQL usa
role exclusiva, TLS verify-full e CA do Supabase. O Gosom recebe um ambiente reduzido
sem senha do banco e sem chave do Render.

## Configuração e operação

Somente nomes das variáveis; valores secretos devem permanecer no painel:

- No cron: `RENDER_API_KEY`, `CRON_DISPATCH_ENABLED`, `CRON_DISPATCH_TEST`.
- No coletor: `CRON_DATABASE_PASSWORD`; as variáveis de autenticação legadas
  `SUPABASE_AUTH_MODE`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_EMAIL`,
  `SUPABASE_PASSWORD`, `SUPABASE_USER_ID` e `RENDER_COLLECTOR_TOKEN` atendem o painel.
- O job herda as variáveis do serviço base. A chave do cron não entra no comando.

Para desligar os próximos disparos, definir `CRON_DISPATCH_ENABLED=false` somente
no cron PharmaLeads e publicar a configuração. Para interromper a coleta em curso,
desabilitar `pharmaleads_ops.control.enabled` somente no banco dedicado. Cancelar
um job específico apenas dentro do serviço autorizado, quando necessário.

## Validação

- 103 testes Python passaram antes desta publicação, incluindo quatro testes de
  fronteiras: outros recursos Render, injeção de caminho, vínculo dos logs e DNS.
- Sintaxe PowerShell validada pelo parser; `git diff --check` aprovado.
- O teste real anterior desta agenda em Votorantim/SP concluiu uma cidade em cerca
  de 82 segundos, com 31 inserções e cinco atualizações no banco dedicado. Esse
  teste antecede as novas proteções; não é uma validação integral desta versão.
- Nenhuma migração SQL é executada pelo deploy. Alterar uma migração já aplicada
  não altera a função existente no banco; sua eventual atualização exige entrega
  SQL separada e revisada, exclusivamente no PharmaLeads.

## Limitações e responsabilidade de infraestrutura

Estas proteções não demonstram isolamento absoluto. Confirmar no painel o escopo
efetivo da API key, a ausência de grupos de variáveis compartilhados com outros
projetos e as permissões reais de cada credencial. O código não reduz permissões
concedidas pelo provedor. O workspace pode compartilhar faturamento e limites.

A validação DNS ocorre antes da requisição do navegador; não fixa o IP utilizado
pela conexão e, isoladamente, não elimina DNS rebinding. Um controle de saída na
rede é necessário para uma garantia forte contra acesso a redes privadas. Os
testes de política não substituem teste de navegador e rede em produção.

Não há autorização para alterar Luna Backend, Luna_Whatsapp, SaaS-CentrusAI ou
qualquer recurso de outro projeto. Não executar migrações históricas para ativar
esta feature, não reiniciar recursos externos e não compartilhar novas chaves.
