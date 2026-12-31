# Migração do controle de versão na importação

Estado: proposta técnica, **não habilitada**. Relacionada às issues #35 e #10.

## Contrato atual verificado

- `POST /imports/preview` compara os registros com o banco e devolve `expected_snapshot` em cada registro: `absent` quando não existe, ou fingerprint SHA-256 quando existe.
- `POST /imports/confirm` aceita `ImportRecord.expected_snapshot = None`; só verifica o fingerprint quando o campo é fornecido. Portanto, clientes que omitem o campo não têm controle otimista de concorrência.
- `Idempotency-Key` identifica reenvios do mesmo lote e é verificada antes da comparação de snapshots. A chave deve ser mantida em tentativas após resposta incerta; um lote diferente exige chave nova.
- O frontend `rm-control-frontend/src/pages/Import.tsx` confirma os registros retornados pela prévia e reutiliza a chave do lote. O serviço `src/services/api.ts` envia a chave no cabeçalho. O fluxo visual já dispõe do snapshot quando a prévia o fornece.
- Os testes de backend ainda fazem confirmações diretas sem prévia para criar massa sintética, testar permissões, importação histórica e reconciliação. Esses testes representam também a compatibilidade que precisa ser tratada antes de qualquer bloqueio global.
- A aprovação de importação `/imports/approvals/confirm` é um fluxo distinto e já possui seu próprio `expected_snapshot`; não deve ser alterada por esta migração sem análise separada.

## Plano de transição proposto

1. Inventariar consumidores externos e integrações administrativas reais. Os dois repositórios conhecidos não demonstram que não existam outros clientes.
2. Definir uma política explícita para importação direta/administrativa, com autorização própria e sem reutilizar implicitamente a ausência de snapshot como privilégio. Não permitir bypass anônimo de versão.
3. Atualizar o contrato para distinguir `expected_snapshot: "absent"` (criação) de SHA-256 (atualização). Campo ausente ou `null` deve produzir erro de validação na confirmação protegida, com instrução de executar nova prévia.
4. Preservar reenvio idempotente: a mesma chave e o mesmo conteúdo devem retornar `replayed=true` após uma gravação concluída, mesmo que o snapshot inicial tenha ficado antigo. Chave reutilizada com payload diferente deve continuar gerando 409.
5. Migrar clientes e testes de criação direta para executar a prévia ou usar um fluxo administrativo explicitamente autorizado. Validar transações, concorrência, escopo de loja e auditoria.
6. Só então ativar a exigência, publicar documentação OpenAPI e executar testes integrados. A RC1 continua sujeita aos bloqueios independentes.

## Critérios de aceite

- Uma confirmação sem snapshot não consegue sobrescrever dados concorrentes.
- Criação após prévia desatualizada e atualização após mudança de status retornam 409, sem gravação parcial.
- Reenvio com mesma chave e payload retorna resultado idempotente sem duplicar auditoria.
- Clientes migrados e fluxos administrativos autorizados têm testes de regressão e documentação.
- Nenhuma mudança é tratada como homologação de XLSX institucional real ou liberação da RC1.
