# Risco residual do OCR na RC1

**Data da revisão:** 28/12/2026  
**Status:** bloqueio de publicação por auditoria de dependências.

## Dependência e evidência

- `Pillow==13.0.0` permanece fixado em `requirements.txt`.
- O `pip-audit -r requirements-dev.txt` sinaliza `CVE-2026-137940`, sem versão de correção informada pelo scanner nesta data.
- A versão mais recente publicada no repositório oficial Pillow consultado nesta revisão era `13.0.0`. Não substituir por versão inexistente, nem ignorar a CVE para tornar a CI verde.
- Evidência: [CI backend 52293375449](https://github.com/pethersonzada/rm-control-backend/actions/runs/52293375449), [issue #31](https://github.com/pethersonzada/rm-control-backend/issues/31).

## Superfície de ataque verificada no código

`app/services/ocr.py` usa `PIL.Image` para normalizar capturas antes de chamar o Tesseract local. A abertura restringe o formato a PNG, JPEG e WebP; imagens acima de 6 milhões de pixels e arquivos com múltiplos quadros são rejeitados. A conversão para RGB e a ampliação para OCR ocorrem somente após essas verificações. Não há chamada direta a `PIL.ImageMath` nesse módulo. A limitação de formato e a ausência dessa chamada **reduzem o alcance do vetor conhecido**, mas não demonstram imunidade a toda exploração indireta da biblioteca.

Os testes `tests/test_ocr_boundary.py` cobrem PNG/JPEG/WebP, rejeição de TIFF/BMP/GIF, dimensões acima do limite e Tesseract ausente. São testes sintéticos, sem imagem corporativa e sem serviço OCR real. A suíte de backend passou com **118 testes, 1 ignorado** na execução citada; a auditoria permaneceu reprovada.

## Condições de desbloqueio

1. Confirmar o alcance da CVE e a versão corrigida oficialmente publicada, incluindo distribuição compatível com o runtime do Render.
2. Atualizar dependência e executar `pip-audit` sem `--ignore-vuln`, exceções ou desativação de OCR.
3. Reexecutar testes de imagem, suíte completa, migração/rollback e restauração cifrada; revalidar o frontend com SHA exato do backend.
4. Registrar aprovação humana de homologação com imagens autorizadas e do plano de publicação. Não alterar Render, Neon, Firebase nem `main` antes da autorização.

**Decisão atual:** manter PR em rascunho e impedir publicação da RC1. O risco residual permanece aberto na issue #31.
