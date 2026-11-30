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

A fila de acesso autenticada ainda guarda apenas o UID. Para aprovar por e-mail verificado, persistir o e-mail confirmado presente no token Firebase depois da verificação de assinatura, audiência, projeto e expiração. As solicitações antigas sem metadados devem poder reenviar a solicitação para completá-los. O Render aplica Alembic na inicialização, então essa migração depende de aprovação de alteração no banco hospedado.
