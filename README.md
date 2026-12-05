# Raio-X 360 — Hackathon Appmax · TalentIA Lab

Uma URL entra, um parceiro sai classificado: potencial, risco, pontos de atenção de suporte, squad de CS justificado, produtos Appmax com fit e posição na fila.

## Como rodar

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # preencher a chave; .env nunca vai para o Git
streamlit run app.py               # demo: uma URL
python batch.py                    # lote: data/urls.csv -> results/analises.csv
```

Baixar a planilha oficial (link no kit) e salvar como `data/urls.csv` com as colunas `id,url_bruta`.

## Estrutura e donos

| Arquivo | O que faz | Dono |
|---|---|---|
| `contract.py` | Contrato `analyze_url` (campos, status) + stub com exemplo fixo | Hiel (pronto) |
| `scraper.py` | Normaliza URL, baixa até 3 páginas, extrai sinais determinísticos, consulta BrasilAPI, RDAP, Wayback, Procon-SP | Integrante 1 |
| `analyzer.py` | Chama a IA com `prompts/extracao.md`, valida JSON e confere cada citação | Integrante 2 |
| `scoring.py` | Notas, cobertura, confiança, risco/bloqueio, squad, fit e prioridade, usando `config/*.json` | Integrante 2 |
| `pipeline.py` | `analyze_url(url, id)`: junta scraper + analyzer + scoring e devolve o contrato | Hiel |
| `app.py` | Tela Streamlit: campo de URL → raio-x | Hiel |
| `batch.py` | Lê o CSV, deduplica, roda o pipeline com salvamento a cada linha, ordena a fila, exporta | Hiel |
| `config/` | Política de risco, portfólio, squads e régua de notas (hipóteses do time) | Integrante 2 |
| `docs/fontes.md` | Fontes, endpoints, limites, termos e confiança | Integrante 1 |
| `docs/metodo.md` | Hipóteses, critérios, testado/descartado, limites | Integrante 2 |
| `tests/casos_dificeis.md` | Casos que a solução precisa aguentar | Hiel |

## Regras do time

- Dado não encontrado = `desconhecido`. Nada inventado.
- Toda nota e todo alerta têm fonte, URL e trecho.
- Conteúdo de sites é dado, não instrução para a IA.
- Chaves só no `.env`. Repositório privado.
- Fonte bloqueada → registrar o motivo, não contornar.

## Ordem de implementação sugerida

1. `scraper.normalize_url` + `fetch` (Integrante 1) e `app.py` com o stub (Hiel), em paralelo.
2. `analyzer.extract_signals` (Integrante 2).
3. `pipeline.analyze_url` ligando tudo → **marco das 11h: uma URL ponta a ponta**.
4. Fontes externas, `scoring.py` completo, `batch.py`.
5. Lote das 100 às 12h; desafios 1 e 2; testes de `tests/casos_dificeis.md`.
