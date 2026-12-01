# Regras obrigatórias do PharmaLeads

## Isolamento absoluto

- Alterar APENAS o PharmaLeads, neste repositório: `guilhermeH4sh/interface-pharmaleads`.
- É proibido alterar, publicar, reiniciar, suspender, disparar tarefas ou modificar configurações de qualquer outro projeto, banco ou instância do Render, incluindo Luna Backend, Luna_Whatsapp e SaaS-CentrusAI.
- O único banco autorizado é o projeto Supabase `zofekhywrxlgziqcfeml` (PharmaLeads).
- O serviço Render autorizado é `srv-dbpeenom7kps73amrt80` (pharmaleads-collector), com jobs derivados exclusivamente dele.
- O cron autorizado é `crn-dbt381psrm7s73a3lk1g`; seu vínculo com o ambiente PharmaLeads `evm-dc79ou7lot8c7390dovg` foi confirmado. Revalidar esse vínculo antes de operações remotas.
- Antes de alterar ou ativar qualquer cron ou recurso adicional, comprovar que pertence ao projeto e ambiente PharmaLeads. Nome semelhante ou mesmo workspace não comprovam isolamento.
- Se o vínculo ao PharmaLeads não puder ser comprovado, parar a ação sobre esse recurso e informar o bloqueio. Nunca usar outro projeto como alternativa.
- Não modificar grupos de variáveis compartilhados, credenciais, configurações de workspace ou recursos que possam afetar outras instâncias.
- Não executar cargas, migrações, manutenção ou agendamentos em bancos de outros projetos.
- Não expor segredos em logs, respostas, arquivos versionados ou comandos de jobs.

## Fluxo de trabalho

Siga a skill `fluxo-centrus`: respostas enxutas e comparação com `origin/main` antes de alterar arquivos. Preserve alterações locais existentes. O fluxo `commit1` só roda quando o usuário escrever literalmente `commit1`.
