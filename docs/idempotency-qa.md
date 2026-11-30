# Aceite de idempotência de importação

Use PostgreSQL descartável ou ambiente local isolado, identidade de teste e ocorrências sintéticas.

1. Gere uma chave exclusiva para a confirmação inicial.
2. Envie um lote válido e registre a resposta e a contagem de registros.
3. Reenvie o mesmo lote com a mesma chave e identidade; confira que não há duplicação.
4. Simule a perda da resposta no cliente e repita o envio preservando a chave.
5. Confira a autorização e a separação de escopo com outra identidade fictícia.

Consulte o contrato vigente antes de avaliar códigos de resposta. Não reutilize credenciais ou dados operacionais. Este documento define casos propostos, não resultados.

[Contrato de confirmação](../README.md)
