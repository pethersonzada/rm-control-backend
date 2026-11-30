# Homologação e produção

O ambiente de homologação serve exclusivamente a dados sintéticos. A demo do frontend usa dados locais no navegador. Para separar o acesso autenticado de homologação e produção, cada ambiente deve ter as seguintes configurações.

| Configuração | Homologação | Produção |
| --- | --- | --- |
| PostgreSQL | Projeto e credencial exclusivos de homologação | Projeto e credencial exclusivos de produção |
| API | Serviço com `DATABASE_URL` de homologação | Serviço com `DATABASE_URL` de produção |
| Firebase | Projeto de homologação e contas sintéticas | Projeto de produção e usuários autorizados |
| CORS | Domínio do frontend de homologação | Domínio do frontend de produção |
| Frontend | URL de API e configuração Firebase de homologação | URL de API e configuração Firebase de produção |

Com aprovação de infraestrutura, provisionar os dois destinos independentes, confirmar a origem das credenciais e executar Alembic apontando para o banco do ambiente selecionado. Validar com conta sintética apenas em homologação. Conferir que a API recusa tokens emitidos pelo outro projeto Firebase, que CORS aceita só os domínios previstos e que as credenciais do banco têm acesso exclusivo a seu destino. CI usa PostgreSQL descartável e não precisa das credenciais hospedadas.

A migração `0009` mantém o e-mail nulo para solicitações anteriores. A fila exibe o e-mail somente quando a pessoa envia um token Firebase que o declara verificado e a API valida a assinatura, o projeto e a expiração. Solicitações antigas podem ser reenviadas para preencher a informação. A alteração de código de loja realoca dados e permissões do mesmo escopo em uma transação, preserva os registros de auditoria e reserva o código anterior. As planilhas novas devem usar o código atual.
