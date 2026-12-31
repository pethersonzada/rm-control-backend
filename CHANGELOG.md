# Changelog

## 0.3.0

- Modo operacional bloqueado por padrão e em Vercel; credenciais individuais, perfis, escopo por organização e loja.
- Persistência relacional PostgreSQL/SQLite com Alembic, transações, página por cursor, idempotência e auditoria de importação e status.
- Parser de clipboard com rejeições explícitas. XLSX multipart com limites, escolha de aba, resumo de rejeições e valores originais em Decimal.
- Prazos opt-in com feriados e data de referência. Conferência por loja e PLU com embalagens preservadas.
- Saúde, prontidão, logs por rota, Docker e CI com PostgreSQL.
- Pendências de aceite: autenticação corporativa com gestão de contas, limites distribuídos em produção, catálogo de unidades validado, regras financeiras aprovadas e mapeamento de formatos históricos homologados.

## 0.3.1

- Verificação de identidade Firebase e autorização persistente por UID.
- Administração de vínculos com escopo por organização e loja, desativação e auditoria.
- Migração 0002 e procedimento auditado de primeiro administrador.
- Limite de leitura XLSX simultânea para o Render Free.

## Em desenvolvimento

- Migrações 0003/0004: lojas, solicitações, chamados nativos e detalhes de auditoria.
- Abertura/edição com revisão, exportação XLSX filtrada e histórico.
- Comparação de prévia com banco, TSV explícito, detalhes avulsos e mapeamento de cabeçalhos XLSX.
- Pendências externas: validar formato real da origem, modelo Excel/WPS, regras financeiras, catálogo de unidades e publicação autenticada.

## Em desenvolvimento: conferências e configurações

- Migrações aditivas 0006–0008: fornecedores conferidos, calendário, valores financeiros e referências de unidades com auditoria.
- Relatório XLSX de fornecedores e totais por conferente, correção e cancelamento com motivo.
- Diagnóstico administrativo local ao processo, sem conteúdo de requisições.
- Regras e valores reais permanecem dependentes de validação do responsável.

## Em revisão: prontidão operacional

- Correlaciona respostas e logs por identificador de requisição gerado no servidor.
- Mantém CORS restrito também em erros inesperados e contabiliza sua latência.
- Restringe a suíte PostgreSQL destrutiva a loopback e adiciona regressão de upgrade de 0011 para 0012 com registros sintéticos preexistentes.

## RC1 (candidata em revisão)

- Validação preventiva de arquivos XLSX e OOXML, testes de emissão concorrente e prévia desatualizada.
- Teste específico da atualização 0012–0013 com dados preexistentes e verificação de constraints.
- Proteção de situação oficial contra regressões de importação e correções auditáveis de recebimentos.

- Corrige limite de corpo HTTP para requisições transmitidas sem Content-Length: resposta 413 consistente, sem 500 por exceção ASGI.
