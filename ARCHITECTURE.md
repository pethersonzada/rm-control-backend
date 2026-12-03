# Arquitetura operacional

FastAPI valida a identidade e a associação a lojas. SQLAlchemy e Alembic mantêm PostgreSQL como fonte central. A API roda no Render. O frontend publicado pela Vercel usa Firebase Auth. SQLite e PostgreSQL descartável atendem aos testes.

0010 inclui a NF de geração. 0011 cria recebimentos diários e auditoria. A cópia institucional só altera o índice de texto de uma célula L existente após cruzar loja, chamado e PLU. O OCR Tesseract roda localmente no contêiner. Nenhum componente consulta o sistema corporativo.
