# Complemento de contatos por site

O enriquecimento atual continua como padrão. Após uma coleta manual bem-sucedida ou um cron com cidades processadas, o mesmo One-Off Job de 2 GB executa um complemento Crawl4AI. O web service e o processo do agendador não abrem navegadores. O piloto comparativo permanece separado e não dispara promoção automática.

O complemento tem orçamento próprio de 180 segundos e até cinco domínios por execução, um de cada vez. A descoberta mantém seu prazo integral; o supervisor do cron reserva tempo adicional para o complemento. Não começa um subprocesso sem ao menos 85 segundos disponíveis. Interrupções e kill switch impedem iniciar a etapa; falha adicional não invalida leads já coletados. `SITE_COMPLEMENT_ENABLED=false` desativa somente o complemento.

A seleção lê a carteira existente, prioriza domínios com e-mail ou evidência de WhatsApp faltantes e agrupa as URLs por domínio. `dados_brutos.site_complemento` registra URL, mecanismo, versão, execução, data e situação. Um domínio já visitado fica fora da seleção por 30 dias, inclusive para outros representantes da mesma rede; resultados com erro podem ser retomados após três dias. Mudança na URL invalida o checkpoint. A etapa não repete o navegador legado: o pipeline Crawl4AI reaproveita HTTP e tenta preencher campos ausentes.

## Escrita e deduplicação

- Somente o lead com a chave selecionada é atualizado. Não cria empresas nem replica o contato para todas as filiais do domínio.
- Um valor só entra quando está no resultado extraído e possui evidência de página do domínio vinculado ao cadastro. Se a URL do cadastro mudou, a promoção é ignorada.
- E-mails passam pelo filtro público/IANA e comparação sem diferença de caixa. Links WhatsApp são deduplicados pelo número, preservando o link principal existente.
- Acrescenta evidências por página e preserva CRM, CNPJ, telefones, confirmações de WhatsApp e demais metadados. Contatos de site são evidências publicadas, não contas confirmadas ou identidades validadas de uma filial.
- A função REST `pharmaleads_merge_site_contacts` grava somente e-mails, WhatsApp, metadados mesclados e score. Usa comparação otimista dos valores lidos, por corpo JSON, sem URLs enormes. Um conflito exige releitura e nova mesclagem. A função é `SECURITY INVOKER`, sem acesso anônimo, e respeita a RLS já existente.
- A promoção do mesmo piloto reaproveita sua identidade e data do checkpoint; repetições não acrescentam contatos/evidências duplicados.

## Promoção de piloto

Simulação, sem alterar contatos:

```powershell
python -m pharmaleads.complementar_sites --pilot UUID
```

Aplicação após revisar a simulação:

```powershell
python -m pharmaleads.complementar_sites --pilot UUID --apply
```

As duas operações usam exclusivamente o banco configurado e validado pelo cliente PharmaLeads. Somente pilotos completos são elegíveis. Para auditoria operacional, salvar backup privado antes da aplicação e comparar os campos depois. O resumo `PHARMALEADS_CONTACT_PROMOTION` contabiliza adições por cadastro; um contato corporativo compartilhado não é necessariamente um valor novo global.

O resumo `PHARMALEADS_SITE_COMPLEMENT` registra sites, adições, erros e duração sem expor contatos ou credenciais.

## Aplicação do piloto em 14/12/2026

O piloto `79fe7319-d047-47a3-bc71-daa41a2eee7c` teve seus 200 cadastros conferidos com backup privado antes/depois. Foram enriquecidos 37 leads, com 28 adições de e-mail e 50 de links WhatsApp por cadastro. Contra toda a base anterior, os valores únicos novos efetivamente incorporados foram 20 e-mails e 29 números. A exigência de evidência no mesmo domínio excluiu alguns resultados brutos do experimento.

A repetição da promoção retornou 200 cadastros inalterados, zero e-mails e zero links adicionais. A base permaneceu com 24.560 leads; CRM, CNPJ, telefones, estados e confirmações anteriores foram preservados. A flag `tem_email_publico` foi recalculada pelo trigger existente e conferida. Nenhuma conta foi marcada automaticamente como WhatsApp confirmado.

Validação: 177 testes Python aprovados (um teste de Chromium ignorado no ambiente base, já validado separadamente na integração do piloto). A função de gravação foi testada dentro de transação revertida, incluindo recusa de uma leitura obsoleta. Não foi detectado novo aviso de segurança para a função; avisos preexistentes sobre outras configurações não foram alterados nesta entrega.
