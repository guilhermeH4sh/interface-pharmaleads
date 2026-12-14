# Crawl4AI: implementação e piloto de 200 sites

## Escopo

O piloto compara HTTP/BeautifulSoup + Playwright (legado) com HTTP/BeautifulSoup + Crawl4AI 0.9.6. Os dois usam o mesmo Chromium headless do Playwright 1.66.0. Não usa API Cloud, LLM ou novas instâncias: o job deriva do serviço PharmaLeads existente, no plano de 2 GB usado pelas coletas.

O modo padrão de enriquecimento continua `legacy`. `SITE_ENGINE=crawl4ai` habilita o novo adaptador no fluxo de enriquecimento existente. O piloto chama os dois explicitamente e não precisa mudar variáveis de ambiente do serviço.

## Amostra e comparação

O worker lê exclusivamente a carteira de `public.pharmaleads`, agrupa por domínio normalizado, escolhe um representante com contatos faltantes e ordena a amostra de modo determinístico. Congela 200 domínios e seus contatos anteriores antes da primeira visita. Alterna a ordem dos mecanismos entre sites para reduzir efeitos de aquecimento.

Ambos começam pelo estágio HTTP já existente. O legado mantém sua regra de fallback: ao encontrar e-mail ou WhatsApp, não abre Chromium. O mecanismo novo continua com Crawl4AI quando ainda falta e-mail ou WhatsApp, percorrendo páginas internas de contato, atendimento, sobre e unidades, até cinco visitas no conjunto HTTP/navegador. Portanto o experimento compara as duas estratégias completas, não apenas a troca de biblioteca.

E-mails são filtrados por formato e placeholders; links de WhatsApp são comparados pelo número, para não contar `wa.me` e `api.whatsapp.com` como contatos diferentes. Nenhuma dessas regras confirma entrega de e-mail, titularidade do contato ou conta WhatsApp ativa.

Na avaliação do piloto foi identificada uma lacuna: a imagem antiga não incluía a lista de TLDs que existia apenas em `dados/` na máquina local. O projeto passou a embutir a lista oficial da [IANA](https://data.iana.org/TLD/tlds-alpha-by-domain.txt), versão 2026121400, em `pharmaleads/assets/email-tlds-iana.txt`. A revisão dos resultados deve aplicar a mesma validação aos dois mecanismos, preservando os resultados brutos para auditoria. Um exemplo rejeitado é um telefone seguido de `@clinica.homepet`, que não é e-mail com TLD válido.

## Proteções e checkpoint

- Navegadores executados em subprocessos sem credenciais do Supabase/Render/provedores.
- Apenas GET/HEAD; DNS deve resolver integralmente para IPs públicos. A conexão HTTP é fixada ao IP verificado e o TLS valida o hostname original. Redirecionamentos passam novamente pelo bloqueio de rede.
- WebSockets e registro de service workers bloqueados. Respostas limitadas a 2 MB; sem repasse de cookies, cabeçalhos de autenticação ou variáveis de proxy do serviço.
- Prazo por página de 15 segundos, orçamento de 60 segundos por domínio no pipeline novo, com margem para fechar o navegador; limite externo de 75 segundos por tentativa. Uma repetição é permitida para resultado com erro.
- Um navegador/site por vez. Saída dos subprocessos limitada; conteúdo de páginas não é enviado aos logs do serviço.
- `pharmaleads_site_pilots` guarda manifesto e resumo; `pharmaleads_site_pilot_items` guarda baseline e os dois resultados por domínio.
- As tabelas têm RLS restrita ao usuário já autorizado no PharmaLeads, sem acesso anônimo nem DELETE. Colunas de manifesto/baseline não têm permissão de UPDATE para o cliente autenticado.
- Lease de dez minutos e comparação de token evitam sobrescrever o item de outro worker. Cada mecanismo é salvo antes do seguinte. Ao retomar o mesmo piloto, mecanismos concluídos não são revisitados; um piloto concluído reutiliza o relatório.

O piloto é de comparação: não insere empresas, não altera contatos dos leads, não promove CNPJ de matriz para filial e não muda confirmação de WhatsApp. As evidências permanecem nas tabelas privadas do piloto para revisão.

## Operação

Use a mesma autenticação e o endpoint oficial `POST /api/collector`:

```json
{"action":"start","cobertura":"piloto_sites","limite":200}
```

A API gera um UUID de piloto. Para retomá-lo, informe o mesmo identificador:

```json
{"action":"start","cobertura":"piloto_sites","limite":200,"pilotId":"UUID-DO-PILOTO"}
```

Os locais não são aceitos como sementes deste modo: vêm da carteira existente. Coleta já ativa causa conflito e não é cancelada. A parada usa a ação `stop` já existente. A interface principal não ganhou um botão novo nesta entrega; os tipos e o transporte de backend reconhecem o piloto.

Os logs `PHARMALEADS_JOB_STATE` trazem progresso agregado. O evento final `PHARMALEADS_PILOT_SUMMARY` e a coluna `summary` do piloto trazem, por mecanismo:

- sites acessíveis e sites que ganharam contato;
- novos e-mails e novos números de WhatsApp em relação ao baseline congelado;
- contatos exclusivos do Crawl4AI em relação ao legado;
- duração dos workers, pico observado de memória, visitas de página, erros e repetições.

Os totais de contatos são incrementos por domínio: um endereço corporativo que aparece em domínios diferentes pode representar mais de uma ocorrência. O relatório deve separar essas ocorrências da contagem de valores únicos globais. Tempos incluem inicialização do worker; o tempo total do job também inclui preparação e checkpoint. Memória de workers mortos pelo limite externo pode não ser observada integralmente.

## Validação e publicação

A migração foi criada pelo CLI oficial. A validação inclui testes unitários, teste real de Chromium com HTML/JavaScript simulado, testes da API e build do frontend. O Docker instala pacotes antes do navegador compatível e verifica o import do Crawl4AI no build.

Antes dos 200 sites, validar um item no ambiente publicado. Se o job falhar ou o banco não permitir o checkpoint, corrigir e retomar antes de ampliar. O relatório de 200 sites deve apresentar resultados inclusive quando o ganho for zero ou quando o mecanismo novo perder contatos que o legado encontrou.
