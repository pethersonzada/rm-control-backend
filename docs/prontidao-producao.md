# Prontidão operacional — auditoria de 14/12/2026

**Estado: homologação; publicação definitiva não autorizada.** Este é um registro parcial verificável, não uma declaração de conformidade integral.

## Baseline
- Frontend main: [f100547](https://github.com/pethersonzada/rm-control-frontend/commit/f100547d2b246ddb5691c3feac51ccfc5ff69c18).
- Backend main: [bc572f3](https://github.com/pethersonzada/rm-control-backend/commit/bc572f3d32462ce82b065b17618b69fa344bfb73).
- [CI frontend](https://github.com/pethersonzada/rm-control-frontend/actions/runs/47376670310): 24 Vitest, 12 E2E demo, 12 E2E auth e 1 integração com PostgreSQL, todos aprovados.
- [CI backend](https://github.com/pethersonzada/rm-control-backend/actions/runs/47175124000): 77 pytest aprovados.
- O backend fixado no workflow frontend (838ea67) tem a mesma árvore Git que bc572f3; atualizar a referência é manutenção de rastreabilidade.
- A integração usa JWT RS256 assinado para QA, PostgreSQL descartável e fixture XLSX de 14–20 MB com 9.300 linhas. Não comprova acesso ao Firebase real.
- [PR FLV #39](https://github.com/pethersonzada/rm-control-frontend/pull/39): suporte CSV e rota revisados no commit cca9ecb; CI nova e importação no aplicativo externo ainda exigem validação.
- Logs de npm: duas vulnerabilidades moderadas no baseline de 04/12; oito (duas altas, seis moderadas) na execução FLV de 11/12. Obter relatório detalhado e corrigir dependências antes de liberar; não inferir pacote afetado apenas pela contagem.

## Pendências por prioridade
- P0: homologar login Firebase real, revogação, segregação, variáveis e origens; validar backup/restauração e prontidão em ambiente isolado; revisar vulnerabilidades de dependências. Backend #8, #11, frontend #7, #15.
- P0: validar modelo institucional real autorizado e mapa de células, versões imutáveis e aprovação por produto; backend #25, #26, frontend #31. Não habilitar PDF antes de comparação visual.
- P1: abertura nativa e fornecedores têm evidência integrada sintética; faltam critérios completos e homologação com responsável. Backend #12, #15; frontend #16, #20.
- P1: recebimento diário tem modelo/rotas, mas fila unificada, indicadores, regras de tempo e cancelamento precisam de aceite. Backend #24; frontend #32.
- P1: ampliar importações reais anonimizadas, confirmação idempotente, snapshots parciais e desempenho; backend #3, #4, #10; frontend #3, #9.
- P1: financeiro/inventário dependem de regras operacionais e contábeis confirmadas; backend #5.
- P2: observabilidade e desempenho; backend #6. PRs frontend #22 e #30 estão divergentes da main; preservar trabalho e comparar critérios antes de qualquer fechamento.

## Infraestrutura consultada
- Vercel: produção no commit f100547 e preview FLV em cca9ecb, registrada READY. READY não prova login ou compatibilidade externa.
- Render: serviço de homologação Free, branch main, deploy live em bc572f3, auto deploy após checks; o startup executa Alembic upgrade head. A autorização de publicação deve incluir a avaliação das migrações.
- Neon: PostgreSQL 17, branch homologacao; retenção reportada de 21.600 segundos (6h). A estratégia de backup precisa de ensaio de restauração e de requisitos de retenção.
- Não foi possível obter respostas dos endpoints públicos /health e /ready pela ferramenta de consulta. Não confundir limitação do acesso com indisponibilidade do serviço.

## Gates de publicação
1. CI das novas branches aprovada, auditoria de dependências revisada e sem falhas críticas conhecidas.
2. Smoke tests com contas sintéticas reais e escopo separado em preview/homologação; verificar /ready e persistência sem expor tokens.
3. Homologar formatos institucionais e FLV com amostras autorizadas ou sintéticas equivalentes; validar Excel/WPS e aplicativo externo.
4. Confirmar backup recuperável, retenção, ponto de restauração e estratégia de migração/rollback. Nunca fazer downgrade destrutivo em banco hospedado.
5. Revisar as alterações, aprovar explicitamente merge e publicação. Após publicação autorizada, comparar SHAs, repetir smoke tests e verificar logs.
6. Não fechar issues nem publicar dados corporativos com base apenas em CI ou build verde.

Nenhum percentual de prontidão operacional deve ser inferido da quantidade de testes. Cada critério de aceite precisa de evidência rastreável.

## Fase 3: RC1 em revisão

A integração da fase 2 foi aprovada nos commits a4356ad (frontend) e d15a876 (backend). As novas revisões acrescentam pré-validação de ZIP, limites de recursos, testes de concorrência e migration 0013, proteção de evidências oficiais e um script de recuperação cifrada. Veja [runbook RC1](rc1-publicacao.md). Resultados finais devem ser conferidos nas CIs das PRs #41 frontend e #30 backend; não confundir aprovação anterior com a revisão nova. Nenhuma migration hospedada, merge ou publicação autorizada.
