# Integração do Crawl4AI no PharmaLeads

Plano de referência elaborado após o deploy `1548ee0`. A implementação do adaptador e do piloto pareado está descrita em [CRAWL4AI_PILOTO.md](CRAWL4AI_PILOTO.md). As etapas de interface e promoção de filiais permanecem posteriores à avaliação do piloto.

## Recomendação

Usar a biblioteca Python do Crawl4AI como alternativa ao navegador do enriquecimento de sites, mantendo o Gosom na descoberta de estabelecimentos e o estágio HTTP/BeautifulSoup nas páginas simples. Começar com um piloto de 200 domínios, em um job derivado exclusivamente do serviço PharmaLeads já autorizado. O ganho deve ser medido contra o enriquecimento existente, que já utiliza Playwright.

O principal benefício esperado é obter mais contatos e evidências por lead. A descoberta de empresas adicionais exigirá uma segunda etapa, dedicada a páginas de unidades e outras fontes selecionadas. A biblioteca hospedada por nós não fornece automaticamente uma busca web global: essa é uma capacidade separada da oferta Cloud.

## Estrutura atual verificada

| Componente | Arquivo | Comportamento atual |
| --- | --- | --- |
| Interface principal | `apps/web/src/main.tsx`, `App.tsx`, `components/leads/LeadsView.tsx` | Consulta a base e gerencia CRM. O componente antigo `HostedDashboard.tsx` contém controles de coleta, mas não é o ponto de entrada atual. |
| API de coleta | `api/collector.mjs` | Autentica o usuário no projeto Supabase exclusivo e encaminha pedidos ao coletor. |
| Supervisor | `pharmaleads/render_service.py`, `render_jobs.py`, `render_one_off.py` | Executa rodadas em One-Off Jobs de 2 GB; o serviço web de 512 MB supervisiona. |
| Descoberta | `pharmaleads/cloud_job.py` | Gosom -> CSV -> SQLite -> sincronização no Supabase. |
| Enriquecimento | `pharmaleads/enriquecedor.py` | HTTP/BeautifulSoup; fallback para Playwright. Produz `ContatoSite`. |
| Seleção e gravação | `pharmaleads/banco.py` | Prioriza candidatos sem e-mail; mescla contatos, guarda evidências e cria pendências de sincronização. |
| Cobertura nacional | `api/cobertura.mjs` | Define `enriquecer_sites=false` para preservar o rendimento da descoberta. |
| Cron | `pharmaleads/scraper_cron.py` | Enriquecimento HTTP estático, até 40 sites inéditos por cidade, com cache durante a sessão. |
| WhatsApp | `pharmaleads/whatsapp_check.py` | Consome links publicados como candidatos; a confirmação depende de provedor próprio. |
| Imagem | `Dockerfile.render`, `requirements-scraper.txt` | Já instala Playwright/Chromium, psycopg e BeautifulSoup. Não declara Crawl4AI. |

## Limitações que a integração precisa resolver

1. O enriquecimento atual visita a página inicial e, no máximo, uma página de contato. Isso deixa de fora páginas de unidades, atendimento e contatos adicionais.
2. Quando o HTTP encontra e-mail **ou** WhatsApp, o navegador não é tentado. Um site com e-mail, mas sem WhatsApp, pode ser considerado suficiente cedo demais.
3. `cloud_job.py` seleciona `banco.ultimas_chaves_novas`: o fluxo não percorre sistematicamente toda a carteira antiga com contatos faltantes.
4. A coleta nacional desativa o enriquecimento. Apenas instalar a biblioteca não muda esse comportamento.
5. A evidência de site tem data e contatos, mas não uma origem detalhada por página e por campo. Na análise inicial, `registrar_enriquecimento` substituía esse objeto; a correção decorrente desta revisão mescla evidências e preserva o WhatsApp principal existente. A origem específica de cada campo permanece parte da proposta do piloto.
6. O cache do cron dura somente a sessão. Domínios compartilhados por várias filiais podem ser visitados novamente em jobs posteriores.

## Fluxo proposto

```mermaid
flowchart TD
    A[Gosom encontra estabelecimentos] --> B[Importação e deduplicação]
    B --> C[Base PharmaLeads]
    C --> D[Fila de sites com contatos faltantes]
    D --> E[HTTP e BeautifulSoup]
    E --> F{Faltam campos desejados?}
    F -->|Sim| G[Crawl4AI: páginas selecionadas do domínio]
    F -->|Não| H[Mesclar contatos e evidências]
    G --> H
    H --> C
    G --> I[Candidatos de filiais]
    I --> J[Validar identidade e deduplicar]
    J --> C
```

A descoberta deve continuar gravando leads imediatamente. O enriquecimento roda em job separado, depois da coleta ou em uma janela própria, no mesmo serviço autorizado. Não colocar dois navegadores concorrendo no web service de 512 MB. A etapa de filiais é posterior ao piloto e não deve inserir empresas automaticamente apenas por aparecerem em um link.

## Alterações propostas por arquivo

| Arquivo | Alteração |
| --- | --- |
| Novo `pharmaleads/crawl4ai_sites.py` | Adaptador assíncrono com `AsyncWebCrawler`, regras de navegação e conversão de resultados para `ContatoSite`. |
| `pharmaleads/enriquecedor.py` | Selecionar mecanismo por configuração, reutilizar validadores e definir campos desejados; tentar navegador mesmo após sucesso parcial do HTTP quando ainda faltar um campo prioritário. |
| Novo `pharmaleads/enriquecer_carteira.py` | Selecionar carteira existente com site e campos faltantes; processar por domínio, guardar progresso e emitir métricas do piloto. |
| `pharmaleads/banco.py` | Acrescentar origem de cada campo, páginas consultadas, mecanismo e data; mesclar evidências anteriores e contatos novos. |
| `pharmaleads/render_jobs.py`, `render_one_off.py` | Reconhecer o job de enriquecimento e seu progresso, com comando restrito ao mesmo serviço. |
| Dependências e `Dockerfile.render` | Fixar versão estável testada e dependências compatíveis; instalar o navegador depois da resolução final dos pacotes. |
| `api/collector.mjs` | Em uma etapa seguinte, expor operações restritas de iniciar/parar/consultar enriquecimento. |
| `apps/web/src/lib/backend.ts` e interface principal | Mostrar sites processados e contatos adicionais. Não implementar apenas no `HostedDashboard.tsx` antigo. |
| Novos testes | Comparar HTTP e Crawl4AI; validar timeout, interrupção, evidência, deduplicação e isolamento. |

O projeto já oferece `ContatoSite`, `registrar_enriquecimento` e sincronização idempotente; reaproveitá-los evita criar um caminho paralelo de gravação que perca CRM ou verificações.

### Correções decorrentes da revisão

Além do plano, foram corrigidos: herança de credenciais pelo Chromium do enriquecimento, validação de protocolo e autoridade nos links publicados, substituição de evidências anteriores e seleção de eventos antigos na leitura do progresso. As alterações estão cobertas por testes de regressão. Isso não instala o Crawl4AI nem equivale a uma auditoria completa do sistema; a sessão comparativa usou a imagem publicada anteriormente.

## Configuração inicial sugerida para o piloto

- Biblioteca hospedada no próprio PharmaLeads, sem LLM na extração inicial. CSS/links/HTML estruturado e os validadores atuais são suficientes para o primeiro teste.
- Um navegador e uma página ativa por vez no job de 2 GB; aumentar somente depois de medir memória e duração.
- Até cinco páginas por domínio: início, contato, atendimento, sobre e unidades, quando esses links existirem e forem pertinentes.
- Prazo sugerido de 15 segundos por página, orçamento global de 60 segundos por domínio e uma repetição para falhas transitórias. São parâmetros do piloto, sujeitos à medição.
- Usar HTML e links, além do texto, para não perder `mailto:`, `wa.me` e dados estruturados. Não depender somente de Markdown filtrado.
- Cache por URL normalizada, mecanismo e versão de extração; guardar estado persistente de execução no Supabase exclusivo. Arquivos em `/tmp` do Render não são checkpoint durável entre jobs.
- A fila persistente precisa distinguir pendente, em execução com prazo de posse, concluído e falha recuperável. Uma eventual tabela/RPC será criada apenas no projeto Supabase do PharmaLeads, com acesso mínimo para o worker.
- Revalidar domínio, IP público e redirecionamentos; preservar os bloqueios de acesso a redes internas e a métodos de escrita já existentes no Playwright. Confirmar suporte dos hooks da versão escolhida antes de substituir o navegador atual.
- O subprocesso do navegador deve receber apenas o ambiente necessário; a gravação no Supabase permanece no worker externo ao navegador.

Há um cuidado concreto com o Docker: hoje ele instala o Chromium antes de `requirements-scraper.txt`. O Crawl4AI pode atualizar a versão do Playwright durante a instalação. Instalar os pacotes primeiro e o navegador compatível por último evita uma imagem com pacote e revisão de Chromium divergentes.

## Contatos e empresas novas são métricas diferentes

Um novo e-mail ou link de WhatsApp enriquece um lead existente. Não deve aumentar o indicador de novas empresas. Um link público de WhatsApp também não altera automaticamente a situação para confirmado.

Para filiais, exigir nome, endereço/localidade e identificadores próprios quando disponíveis. Telefone e domínio compartilhados de rede não identificam uma filial sozinhos. O CNPJ encontrado no rodapé corporativo não deve ser atribuído a todas as lojas. Candidatos ambíguos devem continuar separados da base principal até a correspondência ser resolvida.

## Como decidir se vale publicar

Comparar o mecanismo atual com a proposta nos mesmos 200 domínios, incluindo páginas estáticas, dinâmicas e redes com filiais. Contabilizar somente o incremento sobre o cadastro inicial:

- leads que ganharam ao menos um e-mail válido novo;
- leads que ganharam link de WhatsApp publicado novo;
- candidatos de filiais e empresas únicas efetivamente validadas;
- páginas por domínio, duração, memória máxima e falhas;
- contatos adicionais por minuto e custo por contato adicional;
- contatos corporativos compartilhados e correspondências incorretas.

Primeiro medir em modo de comparação, sem promover candidatos automaticamente. Depois liberar a escrita para um lote controlado, e só ampliar se houver ganho material sobre HTTP/Playwright e nenhuma perda de dados existentes.

## Referências verificadas

- [Crawl4AI: biblioteca e oferta Cloud](https://docs.crawl4ai.com/).
- [Configuração, extração sem LLM e múltiplas URLs](https://docs.crawl4ai.com/core/quickstart/).
- [Instalação e configuração dos navegadores](https://docs.crawl4ai.com/core/installation/).
- [Dependências e requisito Python do repositório](https://github.com/unclecode/crawl4ai/blob/main/pyproject.toml).

O repositório declara Python >=3.10. A versão efetiva do Python na imagem de produção e a combinação de dependências da versão estável escolhida precisam ser verificadas no build do piloto; o Python instalado na máquina local não comprova a versão do contêiner.
