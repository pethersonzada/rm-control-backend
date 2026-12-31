# RC1: publicação e recuperação (não autorizada)

## Antes da autorização
- Confirmar as SHAs de head das PRs [backend #30](https://github.com/pethersonzada/rm-control-backend/pull/30) e [frontend #41](https://github.com/pethersonzada/rm-control-frontend/pull/41). A referência de checkout do backend no CI do frontend deve coincidir exatamente. Não promover previews como evidência de Firebase real.
- Verificar todos os jobs, homologar contas e arquivos autorizados, revisar capacidade e janela de recuperação (Neon: 6h informadas). Confirmar as regras financeiras e calendário com o responsável.
- Definir manutenção e pausa de escritas, destino privado de backup, chaves GPG recuperáveis por responsáveis autorizados, conexão TLS verify-full e cliente PostgreSQL 17 ou superior compatível. Configure credenciais por serviço libpq ou arquivo protegido, nunca pelo histórico do shell ou logs.
- Registrar deploys anteriores e confirmar rollback de versão no Render e Vercel. Render publica automaticamente após merge conforme configuração; portanto a integração da main depende de autorização.

## Backup, ensaio e recuperação
Use ambiente de administração privado com dependências Python do backend e GnuPG. Confirme a chave pública por canal independente. Não execute em Actions com dados reais. Nenhum destino externo ou serviço pago está configurado.

```bash
# Conexão de origem via perfil libpq previamente configurado
export PGSERVICE=rm_origem_autorizada
python scripts/recovery.py backup /volume-privado/rc1-AAAAMMDD --recipient FINGERPRINT_PUBLICO_CONFERIDO
# Em outro perfil, banco NOVO e vazio criado pelo responsável
export PGSERVICE=rm_destino_isolado
python scripts/recovery.py restore /volume-privado/rc1-AAAAMMDD --confirm-target rm_rc1_recovery
```

O script gera dump e manifesto cifrados, com SHA-256 do ciphertext, versão Alembic e contagens no mesmo snapshot. Valida o arquivo antes da restauração, exige destino vazio com nome isolado e executa pg_restore em transação única. Não recria proprietário/ACL; o DBA deve validar permissões, usuários e objetos que não pertencem ao banco da aplicação. A contagem não comprova equivalência de todos os valores: verifique amostras autorizadas, integridade dos documentos por SHA-256, totais decimais e consultas de negócio. Não promova destino com falha. Backup deve ficar fora do GitHub e da infraestrutura de origem, com acesso restrito e cópia de chave privada separada. Proposta a aprovar: RPO de até 1h, RTO de até 4h, 7 backups diários e 4 semanais, ajustados ao volume e política corporativa. Sem agendamento ou retenção automática implantada.

## Sequência autorizada
1. Pausar escritas. Confirmar ambiente, snapshot e restauração. A migration 0013 é aditiva; não executar downgrade remoto que apague documentos.
2. No clone backend da revisão aprovada, com DATABASE_URL fornecida por ambiente seguro: `alembic current`, confirmar 0012 (ou 0013 em reexecução), `alembic upgrade 0013`, `alembic current`, `alembic check`. O startup Render executa upgrade head; não deixe duas instâncias migrarem simultaneamente. Se optar por migration prévia, o responsável deve coordenar a janela e impedir corrida de startup.
3. Integrar backend primeiro após autorização. Conferir SHA publicada, logs de inicialização, /health e /ready, CORS, TLS, escopo de loja e leitura de registros históricos.
4. Integrar frontend depois da API pronta. Conferir SHA Vercel, Node 24.x, configuração Firebase e domínio autorizado. Fazer reload de rotas diretas, sem usar dados pessoais.
5. Executar smoke test com usuários de QA e registros sintéticos; verificar cadastro, aprovação, fila, chamados, emissão e download, XLSX, revogação e logout. Monitorar HTTP 4xx/5xx, latência, request-id e disponibilidade durante a janela de observação. Liberar escritas após aceite.
6. Se falhar: manter escritas pausadas, reverter frontend ao deploy anterior e backend ao commit anterior compatível com 0013; confirmar /ready e dados. Não apagar tabelas novas. Se houver corrupção, preservar banco afetado, restaurar backup em destino separado, validar e autorizar troca de conexão. Não sobrescrever origem nem apagar registros novos silenciosamente.

## Firebase
Use projeto de QA autorizado e lojas A/B, administrador, operador A, operador B, conta pendente e conta inativa. Validar cadastro por e-mail, confirmação do e-mail, login por senha e Google, redefinição de senha em caixa de teste, solicitação/aprovação pelo admin, acesso permitido à própria loja e HTTP 403/404 para recursos da outra (listas, ID, histórico, XLSX, templates e documentos). Desativar operador, verificar bloqueio mesmo com token anterior, renovar/expirar sessão, logout e impedir retorno autenticado. Testar refresh após troca de escopo. Registre apenas resultados e request-id, nunca tokens, senhas ou e-mails pessoais. CI usa JWT RS256 sintético e transporte Firebase interceptado; não equivale ao serviço real.

## Limites
5 MB por arquivo; 48 MB descompactados, 16 MB por parte; 30 MB agregados por organização, 20 versões por tipo/loja e 200 documentos (padrões). RM_TEMPLATE_STORAGE_BYTES, RM_TEMPLATE_MAX_VERSIONS e RM_TEMPLATE_MAX_DOCUMENTS permitem ajustes limitados a 100 MB, 50 e 1000. Não alterar sem medir capacidade e aprovar retenção. O limite lógico Neon observado é 1 GB, compartilhado com tabelas, índices e demais dados; 30 MB por organização não é garantia de capacidade global. Não há expurgo automático; PDF continua desabilitado.
