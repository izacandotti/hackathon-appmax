# Raio-X 360 — Hackathon Appmax · TalentIA Lab

> **Análise de URs para identificação de possíveis leads compatíveis com a AppMax.**

Solução desenvolvida para o **Hackathon Appmax · TalentIA Lab** capaz de receber URLs de lojas brasileiras — limpas, com parâmetros/ruído, páginas internas, duplicadas, perfis de redes sociais ou sites fora do ar — e gerar automaticamente uma **Análise auditável**, com notas de **Potencial** e **Risco**, **alertas**, **fit com o portfólio Appmax**, **squad de CS que mais se adequa** e **fila priorizada de prospecção**.

---

## 1. Contexto do Hackathon

A Appmax é uma plataforma de pagamentos para e-commerce e negócios digitais. No dia a dia da prospecção, o time recebe centenas de URLs de potenciais parceiros em formatos heterogêneos e precisa responder rapidamente **quatro perguntas**, uma para cada área da empresa:

| Lente | Pergunta | O que analisa | O que o sistema gera |
|---|---|---|---|
| **Comercial** | *Vale perseguir?* | O que vende, para quem, faixa de preço, tamanho estimado e presença digital | **Nota de potencial (0–100)** |
| **CS** | *Quem vai cuidar?* | Segmento, porte, plataforma, complexidade e produto físico/digital | **Squad justificado** (`Enterprise`, `Growth`, `Digital` ou `Long tail`) |
| **Suporte** | *O que vai dar trabalho?* | Integração, volume estimado, perfil do cliente final e dúvidas recorrentes | **Pontos de atenção** |
| **Risco** | *Dá para confiar?* | Política de produtos Appmax (proibidos/restritos/zona cinzenta), reputação, dados cadastrais e sinais suspeitos | **Alertas com embasamento** (fonte, URL e trecho) |

---

## 2. Os Dois Desafios do Kit

Além do Raio-X 360 e da fila das 100 lojas, o kit propõe dois desafios abertos — ambos implementados diretamente no sistema:

### Desafio 1 — Fit com o portfólio Appmax
> *“Quais leads têm mais fit com cada produto da Appmax, e por quê?”*

- **Base:** os 10 produtos do portfólio Appmax (*Pagamentos — cartão, Pix e boleto*, *Antifraude com IA*, *Recuperação de carrinho abandonado*, *Recuperação de negados no cartão*, *Recuperação de Pix*, *Store Credits / cashback*, *Assinaturas*, *Recuperação de chargeback*, *Checkout e link de pagamento*, e *Antecipação, split e Compra Protegida*).
- **Como o sistema resolve:** regras explícitas em [`config/portfolio.json`](config/portfolio.json) conectam sinais observáveis no site (ex.: plataforma integrável, carrinho ativo, oferta de Pix/parcelamento, recompra/cosméticos, planos/clube, venda via WhatsApp/redes, marketplace) à pontuação de cada produto.
- **Entregas na interface:**
  - Na ficha de cada loja, os produtos Appmax aparecem em ordem de fit;
  - Na aba **Leads x Produtos**, cada produto da AppMax lista o ranking das lojas que se beneficiariam com ele.

### Desafio 2 — Percepção dos usuários
> *“Que abordagem você usaria para medir a percepção dos usuários sobre um lead?”*

- **O que o kit pede para investigar:** onde os clientes falam da loja, do que reclamam e elogiam, se a percepção está melhorando ou piorando e como separar opinião real de avaliação falsa.
- **Como o sistema resolve:** abordagem **multifonte com confirmação de identidade** (CNPJ, domínio e nome da marca) e transparência quando há bloqueio:
  1. **Consumidor.gov.br:** taxa de reclamações resolvidas, satisfação (1–5) e prazo médio de resposta (fonte governamental com CPF verificado — alta resistência a avaliações falsas).
  2. **Procon-SP:** checagem automática na lista oficial *"Evite esses Sites e Perfis Digitais"*.
  3. **Avaliações no próprio site:** detecção de widgets de terceiros auditáveis (Judge.me, Trustvox, Yotpo, Konfidency, Opinion Box) e notas estruturadas (`AggregateRating`), diferenciando prova verificada de depoimento estático.
  4. **Reclame Aqui:** busca pública + atalhos diretos para consulta oficial (evitando 404 por slug incerto) + registro manual assistido de nota, resolução e classificação quando há bloqueio anti-robô.
  5. **Limites explícitos:** quando uma fonte bloqueia ou não possui histórico temporal suficiente para calcular tendência, o sistema registra isso como limitação explícita em vez de inventar um veredito.

---

## 3. Resumo do Funcionamento do Sistema

O sistema separa **coleta**, **interpretação semântica opcional** e **regras de decisão auditáveis** (todas em `config/*.json`):

```text
URL / CSV (100 lojas)
  │
  ├─► 1. Normalização e deduplicação (scraper.py / batch.py)
  │      Limpa ruído (?utm_...), detecta redes sociais, URLs inválidas e domínios duplicados.
  │
  ├─► 2. Coleta paralela (scraper.py)
  │      • Site: home + até 2 páginas internas (HTML, plataforma, preços, Pix, parcelamento,
  │        CNPJ, políticas, carrinho, WhatsApp, redes, widgets de avaliação).
  │      • Varredura de catálogo para política: todos os links do menu + robots.txt/sitemap
  │        (até 5 arquivos / 20.000 URLs com cache), com confirmação controlada (máx. 1 pág./id).
  │      • Fontes externas públicas: BrasilAPI (CNPJ), RDAP/Registro.br, Wayback Machine,
  │        Procon-SP, Consumidor.gov.br e contexto público (Wikipedia/DuckDuckGo).
  │
  ├─► 3. Extração semântica opcional com IA (analyzer.py + prompts/extracao.md)
  │      • Conteúdo do site vai isolado em <conteudo_do_site> (proteção contra prompt injection).
  │      • Toda extração da IA exige trecho literal; trechos inexistentes são descartados.
  │      • 100% opcional: sem API key (ou MODO_SEM_IA=1), o sistema segue no modo determinístico.
  │
  ├─► 4. Motor de regras e pontuação (scoring.py + config/*.json)
  │      • Política de produtos Appmax (proibidos, restritos, zona cinzenta, marketplace e
  │        revisão humana obrigatória quando o tipo de produto não é identificado).
  │      • Potencial (0–100): Maturidade (25%), Fit portfólio (25%), Porte/presença (20%),
  │        Oportunidades de melhoria (20%), Identificação empresarial (10%).
  │      • Risco (0–100): Política de produtos (35%), Reputação (25%), Transparência (20%),
  │        Segurança/confiabilidade (10%), Atividade suspeita (10%).
  │      • Dado ausente = "desconhecido" (fora do denominador; cobertura e confiança informadas).
  │      • Roteamento justificado para o squad de CS e ordenação da fila de prospecção.
  │
  └─► 5. Apresentação em linguagem natural + revisão manual (apresentacao.py + app.py + static/)
         • Interface web com 6 áreas: Análise (cards com mais recentes no topo e Resumo clicável),
           Ranking de Potencial (pódio Top 3 + lista), Fila de Prospecção (ficha nas lentes
           Comercial/Suporte/Risco com chips de prova), Tabela, Leads x Produtos e Critérios e pesos.
         • Coleta manual assistida (colar texto de sites com bloqueio 403/WAF) e edição manual
           de qualquer card (segmento, categorias de produtos, CNPJ, preços, pagamentos e notas)
           com recálculo imediato e exportação em CSV/XLSX/JSON.
```

---

## 4. Instalação

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows (PowerShell): .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

---

## 5. Como testar **SEM** API key

Você **não precisa de nenhuma API key** (`GEMINI_API_KEY`, `ANTHROPIC_API_KEY` ou `OPENAI_API_KEY`) para testar nem para rodar a interface web. Quando não há chave configurada — ou quando `MODO_SEM_IA=1` está ativo — o Raio-X 360 opera automaticamente no **modo determinístico**.

### Opção A — Teste completo automatizado (offline e sem chave)

Executa os 42 testes unitários, roda o pipeline real sobre 4 lojas sintéticas (cosméticos com confirmação manual, patinete restrito no catálogo, candidata a proibida por réplica e loja sem tipo de produto identificável), valida a edição manual de cards e testa as rotas HTTP do servidor sem alterar `results/`:

```bash
python tests/testar_sem_api_key.py
```

Para rodar apenas a suíte unitária:

```bash
MODO_SEM_IA=1 python -m unittest discover -s tests -p "test_*.py" -v
```

### Opção B — Analisar uma URL real no terminal (sem API key)

Faz o scraping real, varre menu/sitemap, consulta fontes públicas gratuitas e calcula todas as notas sem usar IA:

```bash
python tests/testar_sem_api_key.py --url https://www.sallve.com.br
```

Para ver o JSON completo do contrato ou rodar sem fontes externas:

```bash
python src/pipeline.py https://www.sallve.com.br --sem-ia
python tests/testar_sem_api_key.py --url https://www.sallve.com.br --sem-externas
```

### Opção C — Processar um lote do CSV (sem API key)

```bash
python src/batch.py data/URLs.csv --sem-ia --limite 10
```

### Opção D — Abrir e testar toda a interface web (sem API key)

macOS / Linux:

```bash
MODO_SEM_IA=1 uvicorn src.app:app --host 127.0.0.1 --port 8501
```

Windows (PowerShell):

```powershell
$env:MODO_SEM_IA="1"
uvicorn src.app:app --host 127.0.0.1 --port 8501
```

Acesse [http://localhost:8501](http://localhost:8501). Na interface você já consegue:
- explorar os resultados salvos em `results/analises_completas.json` (abas **Análise**, **Ranking**, **Fila**, **Tabela**, **Leads x Produtos** e **Critérios e pesos**);
- filtrar diretamente pelas categorias clicáveis do **Resumo** ou por squad;
- analisar novas URLs ou subir um CSV com a IA desmarcada automaticamente;
- colar texto de sites bloqueados na **Coleta manual assistida**, editar dados/categorias de produtos no card e recalcular notas/squad;
- exportar relatórios em CSV e Excel (`.xlsx`).

---

## 6. Como testar **COM** API key

Você pode usar uma chave gratuita do **Google AI Studio (Gemini)** — sem precisar instalar nenhum pacote extra — ou uma chave da **Anthropic (Claude)** ou da **OpenAI**. Com a IA ativada, o sistema adiciona extração semântica em texto livre (segmento, categorias de produtos, público-alvo, dúvidas esperadas de suporte e confirmação contextual com trecho literal de itens sensíveis da política).

### 1. Configurar o `.env`

```bash
cp .env.example .env
```

Edite o arquivo `.env` escolhendo **um** dos provedores abaixo:

**Opção 1 — Google AI Studio / Gemini:**
1. Gere uma chave gratuita em [https://aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Preencha no `.env` *(também aceita `GOOGLE_API_KEY` no lugar de `GEMINI_API_KEY`)*:
```env
MODO_SEM_IA=0
LLM_PROVIDER=google
LLM_MODEL=gemini-2.5-flash
GEMINI_API_KEY=...
```

**Opção 2 — Anthropic (Claude):**
```env
MODO_SEM_IA=0
LLM_PROVIDER=anthropic
LLM_MODEL=claude-sonnet-5-5
LLM_EFFORT=low
ANTHROPIC_API_KEY=sk-ant-...
```

**Opção 3 — OpenAI:**
```env
MODO_SEM_IA=0
LLM_PROVIDER=openai
LLM_MODEL=gpt-4o-mini
OPENAI_API_KEY=sk-...
```
*(Se usar OpenAI, instale também `pip install openai`.)*


### 2. Rodar a interface web com IA ativada

```bash
uvicorn src.app:app --host 127.0.0.1 --port 8501
```

Abra [http://localhost:8501](http://localhost:8501):
- Em **Configurações**, o indicador exibirá **Chave configurada** e a opção **Usar IA** ficará ativa por padrão;
- Insira uma ou mais URLs no painel **Nova análise** (ou carregue um CSV) para ver o Raio-X completo em tempo real.

### 3. Testar via terminal com IA ativada

**Uma URL:**
```bash
python src/pipeline.py https://www.sallve.com.br
```

**Lote completo (100 lojas do CSV):**
```bash
python src/batch.py data/URLs.csv --workers 4
```

### Comparativo: sem API key vs. com API key

| Recurso | Sem API key (`MODO_SEM_IA=1`) | Com API key (Google Gemini / Anthropic / OpenAI) |
|---|---|---|
| Coleta do site, plataforma, preços, Pix, parcelamento, CNPJ e políticas | Sim (100% determinístico) | Sim |
| Fontes externas públicas (BrasilAPI, RDAP, Wayback, Procon-SP, Consumidor.gov, Wikipedia/DDG) | Sim | Sim |
| Varredura de política no texto, menu e sitemap | Sim (achados vão para `revisao_humana`) | Sim (+ confirmação contextual com trecho literal) |
| Notas de Potencial e Risco, Squads, Fit de Portfólio e Ranking | Sim (`config/*.json`) | Sim |
| Interface web, coleta/edição manual de cards e exportação CSV/XLSX | Sim | Sim |
| Extração semântica de texto livre (segmento, público-alvo, dúvidas de suporte) | Não (registrado como limitação / `desconhecido`) | Sim (com citação validada) |

---

## 7. Estrutura do repositório

| Arquivo / Pasta | Papel |
|---|---|
| `src/app.py` + `static/` | Servidor web Starlette/Uvicorn (REST + SSE) e interface do Raio-X 360 |
| `src/pipeline.py` | Orquestra `scraper` + `analyzer` + `scoring`, coleta manual assistida e edição manual de cards |
| `src/scraper.py` | Normalização de URLs, coleta HTML, varredura de menu/sitemap, sinais determinísticos e fontes públicas |
| `src/analyzer.py` | Extração opcional via LLM (`src/prompts/extracao.md`), conferência literal de citações e `MODO_SEM_IA` |
| `src/scoring.py` | Política de produtos, notas de Potencial e Risco, cobertura, confiança, squads, fit e fila |
| `src/apresentacao.py` | Geração da leitura em linguagem natural e chips de prova (sem chamadas de IA) |
| `src/batch.py` | Processamento paralelo em lote com deduplicação e salvamento incremental |
| `src/contract.py` | Contrato oficial de campos (`CAMPOS`), status e helpers |
| `src/prompts/` | Prompt estruturado de extração (`extracao.md`) |
| `config/` | Regras editáveis: `policies.json`, `scoring.json`, `squads.json`, `portfolio.json` |
| `data/` | Planilhas de entrada (`URLs.csv`) |
| `results/` | Resultados gerados (`analises_completas.json`, `analises.csv`) |
| `tests/` | Suíte unitária (`test_*.py`) e runner sem API key (`testar_sem_api_key.py`) |
| `docs/` + `documentacao.md` | Documentação detalhada de fontes (`docs/fontes.md`), método (`docs/metodo.md`) e visão geral |

## Princípios da solução

- **Sem alucinações:** dado não encontrado é tratado como `desconhecido` e reduz a cobertura.
- **Embasamento em toda afirmação:** toda nota, squad e alerta traz fonte, URL e trecho verificável.
- **Defesa contra prompt injection:** texto coletado de sites vai isolado como dado, jamais como instrução.

