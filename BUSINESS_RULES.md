# Regras de persistência

Um código pode se repetir entre lojas. Identifique chamados por organização, loja e código; associe detalhes por carga, CD, loja e motivo. Totais vêm do documento e valores ausentes são nulos. O status final do chamado não classifica produtos. Capturas transcritas exigem revisão. Datas de inclusão não provam a cronologia de alterações. Atualizações automáticas exigem evidência posterior ou registros novos válidos.

O catálogo lê somente a aba BASE DADOS visível. A confirmação valida novamente o conteúdo e o snapshot. Ausências não inativam produtos. Recebimentos usam chave de criação, versão na edição, histórico individual e vínculo opcional a um chamado da mesma loja.

## Precedência de evidências (RC1)

O status oficial confirmado é a referência para detectar regressões de situação vindas de importação; o acompanhamento interno é independente. Uma planilha histórica sem evidência cronológica não substitui status oficial confirmado. A data de inclusão não prova a data de uma mudança. Divergências entre origens, PLU/embalagem ambíguos, quantidades diferentes e decisões contraditórias exigem revisão; reenvios preservam decisões por produto quando a quantidade não muda. Ausências não significam zero, exclusão ou reprovação. A confirmação revalida snapshots e a transação de importação é atômica. Não inferir aprovação de item a partir do status do chamado.

Recebimentos não podem indicar conclusão com situação aguardando ou não recebido. Reabertura de situação terminal exige justificativa auditada; horários podem ser omitidos (inclusive registros históricos), e não se presume que a conferência termine no mesmo dia.
