# Raio-X 360 — Documentação da solução

Hackathon Appmax · TalentIA Lab · 05/12/2026

---

## 1. O problema

Recebemos 100 URLs de lojas virtuais brasileiras (`data/urls.csv`). Para cada uma, a solução precisa entender o negócio, medir potencial e risco, fazer uma análise 360 e colocar o parceiro numa fila ordenada, indicando o squad de CS.

Cada análise responde quatro perguntas, uma por área da Appmax:

| Lente | Pergunta | Gera |
|---|---|---|
| Comercial | Vale perseguir? | Nota de potencial (0–100) + top produtos Appmax |
| CS | Quem vai cuidar? | Squad sugerido com justificativa rastreável |
| Suporte | O que vai dar trabalho? | Pontos de atenção (Fato vs. Hipótese) |
| Risco | Dá para confiar? | Nível de risco (`ok` / `revisao_humana` / `bloqueado`), nota (0–100) e alertas com prova |

Mais dois desafios integrados:
- **Desafio 1:** Fit com o portfólio Appmax (12 produtos) + ranking dos melhores leads por produto.
- **Desafio 2:** Percepção dos usuários (Consumidor.gov.br, Reclame Aqui, Procon-SP e avaliações/selos no site).

Entregas às 14h30: solução rodando em interface web (URL entra, raio-x sai, sem mexer no código), CSV das 100 URLs (`results/analises.csv`) e pitch de 10 minutos com 3 URLs ao vivo.

---

## 2. Equipe e metodologia de trabalho

- **Metodologia:** Double Diamond em 5 horas.
  - **Descobrir (9h30–10h00):** leitura do kit e da política de produtos, validação manual de URLs da planilha, testes de endpoints públicos (BrasilAPI, RDAP, Wayback, Procon-SP, Consumidor.gov.br, Reclame Aqui).
  - **Definir (10h00–10h30):** hipóteses, réguas de nota 0–5, árvore de roteamento de squad, matriz de fit de portfólio e contrato de saída (`contract.py`).
  - **Desenvolver (10h30–13h00):** pipeline ponta a ponta, otimização de performance (execução paralela em lote + externas/IA em paralelo + streaming em tempo real via SSE + cache de IA em disco), processamento das 100 URLs, seleção de 30 leads limítrofes para verificação *ground truth* (`results/amostra_30_ground_truth.csv`), refino da interface para linguagem natural (3 cards: Comercial, Suporte, Risco) e implementação completa da política oficial de produtos da Appmax.
  - **Entregar (13h00–14h30):** versão congelada com 29 testes automatizados passando, CSV final validado, documentação fechada e ensaio do pitch.
- **Por que Double Diamond:** o problema já vinha definido e a banca avalia o caminho metodológico; cada fase produz um entregável auditável (hipóteses, critérios repetíveis, experimentos descartados e limites conhecidos).
- **Divisão de papéis:**
  - Coleta e fontes externas: `[preencher nome]`
  - IA, regras de pontuação/risco e documentação do método: `[preencher nome]`
  - Interface, integração e testes: Hiel `[completar sobrenome/demais integrantes]`

---

## 3. Como rodar

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                              # preencher ANTHROPIC_API_KEY (e opcionalmente SAFE_BROWSING_API_KEY)

# Interface web completa (Starlette + Uvicorn, http://localhost:8501)
.venv/bin/uvicorn app:app --host 127.0.0.1 --port 8501

# Execução em lote (data/URLs.csv -> results/analises.csv e results/analises_completas.json)
.venv/bin/python batch.py
.venv/bin/python batch.py data/URLs.csv --workers 4

# Análise de uma URL no terminal (plano B da demo)
.venv/bin/python pipeline.py https://www.sallve.com.br/

# Suíte de testes automatizados (29 testes: política de produtos + apresentação)
.venv/bin/python -m unittest discover -s tests -p "test_*.py" -v
```

- **Provedor e modelo de IA utilizados:** Anthropic (`LLM_PROVIDER=anthropic`), modelo `claude-sonnet-5-5` com `LLM_EFFORT=low` e prompt versionado por hash SHA-256 (`extracao-d6f3fe86`). Optou-se pelo `sonnet-5-5` após benchmark na loja real `insiderstore.com.br` (12,1 s e 12 campos válidos com citação literal vs. 17,7 s e `categoria_risco = desconhecido` no `haiku-5-5`).
- **Tempo de execução:** ~10–15 s por URL completa (com coleta do site + fontes externas e IA rodando em paralelo em threads separadas); < 1 s quando o cache de IA em disco (`cache/ia_*.json`, indexado por URL + modelo + versão do prompt) é reutilizado. No lote de 100 URLs com 4 workers paralelos e streaming ao vivo (SSE), os leads aparecem na interface conforme ficam prontos em ~4–6 minutos no total.

---

## 4. Arquitetura

Pipeline em seis etapas:

1. **Normalizar** a URL (`scraper.normalize_url`): limpeza de espaços/aspas/esquemas mal digitados, domínio registrável, remoção de parâmetros de rastreamento, detecção de e-mails/redes sociais/IPs.
2. **Coletar** até 3 páginas do site (home + produto + institucional) com proteção SSRF e respeito ao `robots.txt`, e consultar em paralelo as fontes externas (BrasilAPI CNPJ / CNPJá, RDAP / Wayback Machine, Procon-SP, Consumidor.gov.br, Reclame Aqui, Safe Browsing).
3. **Extrair sinais:** regras determinísticas no HTML (plataforma, CNPJ validado por dígito verificador, meios de pagamento, parcelamento, preços, catálogo, carrinho, canais, políticas, selos/avaliações) + IA (`analyzer.py`) em paralelo às fontes externas para interpretação (segmento, categorias, público-alvo, físico/digital, categoria de risco com `vende` e `item_isolado`, dúvidas de suporte), sempre com trecho literal citado. Os candidatos de palavras-chave da política são passados à IA para avaliação contextual.
4. **Validar citações:** `analyzer.validar_resposta` confere cada trecho citado contra o texto visível coletado; qualquer citação inexistente é descartada (`"desconhecido"`) e registrada em `limitacoes`.
5. **Pontuar e rotear:** `scoring.py` calcula política de produtos (fluxo de 6 etapas), fit de portfólio, critérios 0–5, notas de potencial e risco (0–100), cobertura, confiança e squad de CS, tudo dirigido por `config/*.json`.
6. **Fila, apresentação e exportação:** `scoring.prioridade_fila` ordena o lote, `apresentacao.py` traduz todos os achados para linguagem natural (sem chaves internas) em 3 cards (Comercial, Suporte, Risco) com chips clicáveis de prova, e os resultados são salvos em `results/analises_completas.json` e `results/analises.csv`.

```
URL / CSV
  └─► scraper.py (normalizar + até 3 páginas + sinais determinísticos + fontes externas)
        ├─► [paralelo] fontes externas (BrasilAPI, RDAP/Wayback, Procon-SP, Consumidor.gov, Reclame Aqui)
        └─► [paralelo] analyzer.py (Claude Sonnet + validação literal das citações)
              └─► scoring.py (política 6 etapas, fit portfólio, notas 0–100, squad, fila)
                    ├─► apresentacao.py (linguagem natural + chips de prova) ──► app.py + static/ (UI web + SSE)
                    └─► batch.py / contract.py ──► results/analises.csv & results/analises_completas.json
```

**Princípio central:** **a IA extrai com citação; as regras em código decidem.** Assim cada nota é repetível, auditável e rastreável até a fonte.

### Módulos finais do repositório

| Arquivo / Pasta | Papel |
|---|---|
| `scraper.py` | Normalização de URLs, proteção SSRF (com suporte a NAT64), coleta HTTP (`requests` + fallback `www.`/apex), extração determinística de sinais e clientes das fontes externas com cache em disco |
| `analyzer.py` | Integração com Claude (`anthropic`), carregamento de `prompts/extracao.md` com hash de versão, cache de IA em disco, semáforo de concorrência e validação literal de citações |
| `scoring.py` | Avaliação de política de produtos em 6 etapas, matriz de fit de portfólio, cálculo das réguas 0–5, notas normalizadas, cobertura/confiança, roteamento de squad, resumo de reputação e ordenação da fila |
| `pipeline.py` | Orquestração ponta a ponta de uma URL (`analyze_url`, `analyze_manual_text`, `aplicar_reclame_aqui_manual`), executando externas e IA em paralelo |
| `apresentacao.py` | Camada pura em Python (sem IA) que converte o resultado técnico em linguagem natural (Cabeçalho, Card Comercial, Card Suporte, Card Risco, Limitações) com dicionário `ROTULOS` e zero exposição de chaves internas |
| `contract.py` | Esquema canônico do contrato (`CAMPOS`, 24 colunas) e construtores `resultado_vazio` / `resultado_erro` |
| `batch.py` | Processamento paralelo em lote com deduplicação determinística por domínio, pré-aquecimento do Procon-SP e salvamento incremental |
| `app.py` + `static/` (`index.html`, `styles.css`, `app.js`) | Aplicação web Starlette + Uvicorn (substituiu o protótipo Streamlit) com streaming SSE de progresso em tempo real, 7 telas/abas, conferência manual de Reclame Aqui e análise por colagem manual para sites 403 |
| `config/` (`policies.json`, `portfolio.json`, `scoring.json`, `squads.json`) | Todas as regras, pesos, limiares, política oficial de produtos e matriz de fit declarados em JSON auditável |
| `prompts/extracao.md` | Prompt de sistema e usuário versionado por hash SHA-256, contendo a política oficial da Appmax e instruções anti-prompt-injection |
| `docs/` (`metodo.md`, `fontes.md`) | Documentação viva do método (incluindo seção *"Política de produtos: decisões do time"*) e catálogo de fontes |
| `tests/` (`test_politica.py`, `test_apresentacao.py`, `casos_dificeis.md`) | 29 testes unitários automatizados (23 de política + 6 de apresentação/HTTP) e roteiro de casos difíceis |

---

## 5. Tratamento de URLs sujas

### Regras implementadas (`scraper.normalize_url` e `batch.py`)

| Como a URL chega | Tratamento no código | Status |
|---|---|---|
| URL limpa | Usa domínio registrável (`tldextract`) e normaliza home (`https://host/`) | `ok` |
| Maiúsculas, sem esquema, aspas/espaços, `?utm_*` e rastreadores | Limpa texto, minúsculas, adiciona `https://`, remove `utm_*` e `fbclid`, `gclid`, `gclsrc`, `msclkid`, `igshid`, `srsltid`, `_ga`, `mc_cid`, `mc_eid`, `ref`, `yclid`, `ttclid`, além de `#fragmento` | `ok` |
| Página interna (`/produto/123`) | Analisa a home do domínio; a URL limpa da página interna fica em `pagina_interna` e entra na coleta (até 3 páginas) | `ok` |
| Perfil de rede social / agregador / `@arroba` | Não coleta (exige login e termos restritivos): `instagram.com`, `facebook.com`, `fb.com`, `tiktok.com`, `linktr.ee`, `wa.me`, `whatsapp.com`, `twitter.com`, `x.com`, `youtube.com`, `pinterest.com`, `kwai.com`, `threads.net` e handles iniciados por `@` | `rede_social` |
| Sem resposta em 10 s, DNS falha, erro 5xx | Registra o motivo exato (e ainda consulta fontes externas públicas disponíveis) | `fora_do_ar` |
| Mesmo domínio registrável em outra linha | Deduplicado na ordem do CSV pelo `dominio` (`www.marca.com.br` e `marca.com.br` produzem o mesmo `dominio = marca.com.br`); aponta o `id` original | `duplicado` |
| HTTP 403, captcha / WAF | Não contorna (oferece opção na interface para colagem manual do texto pelo usuário) | `bloqueado` |
| E-mail, IP direto/privado, `localhost`, TLD inválido/reservado (`.example`, `.invalid`) | Recusado por proteção SSRF e validação sintática | `invalida` |

- **Subdomínios e domínios fora do `.br`:** `tldextract` extrai o domínio registrável (ex.: `loja.marca.com.br` → `dominio = marca.com.br`, preservando o host original na coleta; domínios `.com`, `.net`, `.org` são aceitos normalmente e consultados via `rdap.org` e Wayback Machine).
- **Linktree e `wa.me`:** classificados explicitamente como `rede_social` (agregador/mensageiro sem loja própria). Encurtadores genéricos só são seguidos até 5 redirecionamentos públicos validados pela checagem SSRF em cada salto.

### Resultado real no lote das 100 URLs

| Status | Quantidade | Exemplos reais da planilha |
|---|---:|---|
| `ok` | **73** | `HTTPS://WWW.MARISA.COM.BR` → `https://www.marisa.com.br/`; `https://www.kalunga.com.br/?utm_source=instagram&utm_medium=bio&utm_campaign=bf26` → `https://www.kalunga.com.br/` |
| `bloqueado` | **10** | `id=6` (`colcci.com.br`), `id=19` (`centauro.com.br`), `id=26` (`boticario.com.br`) — HTTP 403 |
| `fora_do_ar` | **7** | `id=69` (`HTTPS://WWW.BLACKLISTLOJA.COM.BR`), `id=92` (`123multiofertas.com.br`), `id=93` (`acessivelmodasbras.com.br`) — DNS não resolveu |
| `invalida` | **4** | `id=77` (`lustresgenesis.com.br` → IP reservado `203.0.113.250`), `id=87` (`atendimento@insiderstore.com.br` → e-mail), `id=98` (`.example`), `id=99` (`.invalid`) |
| `rede_social` | **3** | `id=84` (`instagram.com/magazineluiza`), `id=85` (`instagram.com/oboticario`), `id=86` (`@sallve`) |
| `duplicado` | **3** | `id=88` (`KABUM.COM.BR/?utm_source=...` → dup de `id=3`), `id=89` (`petz.com.br/cachorro/racao` → dup de `id=39`), `id=90` (`netshoes.com.br/` → dup de `id=11`) |
| **Total** | **100** | Nenhuma linha perdida ou descartada |

---

## 6. Fontes de dados

| Fonte | Para que | Acesso | Confiança | Resultado real no lote (100 URLs) |
|---|---|---|---|---|
| Site da loja | Catálogo, preços, pagamentos, plataforma, CNPJ, políticas, canais, selos | `GET` com timeout 10 s, até 3 páginas, fallback `www.` ↔ apex | Alta para fato; baixa para inferência | **73 lojas** analisadas com sucesso (675 evidências determinísticas + 144 extrações da IA); 10 bloqueadas (403); 7 fora do ar; 3 páginas extras com HTTP 429 |
| BrasilAPI CNPJ (+ CNPJá reserva) | Razão social, situação cadastral, porte, CNAE, abertura | `brasilapi.com.br/api/cnpj/v1/{cnpj}` | Alta | **52 empresas** enriquecidas com dados oficiais da Receita Federal |
| Registro.br / RDAP | Idade do domínio | `rdap.registro.br/domain/{dom}` e `rdap.org/domain/{dom}` | Alta | **10 domínios** resolvidos via RDAP (`.com`/internacionais); `rdap.registro.br` retornou 403 neste ambiente e acionou fallback automático |
| Wayback Machine (CDX) | Desde quando o site existe na web | API CDX (`limit=1`, captura mais antiga) | Média | **77 domínios** com data histórica recuperada (usada como fallback quando RDAP indisponível) |
| Procon-SP ("Evite esses Sites") | Lista oficial de sites que não responderam ao Procon | Endpoint JSON público baixado uma vez em `cache/procon_evite.json` (**83 registros**: 81 domínios, 71 CNPJs) | Alta se houver match | **6 correspondências** encontradas no lote (`id=91` a `id=96`: `novelinhas.tv`, `123multiofertas.com.br`, `acessivelmodasbras.com.br`, `agachecomercial.net`, `cintosbyhi.com.br`, `gelniche.com.br`) |
| Consumidor.gov.br (SENACON) | Índice de solução (%), satisfação (1–5), taxa de resposta (%) e prazo médio (dias) | API pública oficial com filtro anti-homônimos + cache em disco | Alta (dados oficiais) | **21 lojas** com métricas oficiais completas de atendimento nos últimos 6 meses |
| Reclame Aqui | Reputação, nota geral, taxa de resolvidas | Tentativa pública polida + detecção de selo no HTML + conferência manual na UI | Alta quando disponível | **91 tentativas** retornaram HTTP 403 (Cloudflare/anti-robô) → marcado honestamente como `fonte_indisponivel`, sem contornar; selos/widgets detectados no HTML e link clicável + formulário de conferência manual disponíveis na interface |
| Google Safe Browsing | Malware e phishing | Lookup API v4 (exige chave, uso não comercial) | Alta se acusar | Não verificado no lote (sem `SAFE_BROWSING_API_KEY` configurada; registrado explicitamente nas limitações) |

Regras aplicadas sem exceção: nada é contornado; ausência numa lista não prova confiança; fontes que divergem aparecem lado a lado.

---

## 7. Extração de sinais e proteção contra invenção

- **Sinais determinísticos (sem IA):** plataforma por marcadores no HTML (VTEX, Shopify, Nuvemshop, Tray, Loja Integrada, WooCommerce, Magento, Wix, Wake/FBits, Linx, etc.), CNPJ por regex com validação dos dígitos verificadores, meios de pagamento, parcelamento, faixa de preços (`R$`), tamanho mínimo do catálogo, carrinho, links de WhatsApp e redes sociais, políticas, selos/widgets de avaliação e detecção de tentativas de prompt injection.
- **IA (`claude-sonnet-5-5`, `LLM_EFFORT=low`):** segmento, categorias, público-alvo, físico ou digital, `categoria_risco` (`permitido | zona_cinzenta | restrito | proibido`, `id_politica`, `vende`, `item_isolado`), sinais suspeitos e dúvidas de suporte esperadas. O parâmetro `temperature` foi removido porque os modelos Claude atuais retornam erro 400; a repetibilidade vem do prompt fixo versionado, do `effort=low` e da validação literal das citações.
- **Proteção contra prompt injection:** todo o conteúdo coletado do site é enviado exclusivamente dentro de `<conteudo_do_site>...</conteudo_do_site>` (com sanitização contra fechamento prematuro da tag) e instrução explícita de tratá-lo como dado, nunca como comando.
- **Validação literal:** o código confere se cada trecho citado pela IA existe no texto coletado; se não existir, o sinal é descartado e vira `"desconhecido"`.
- **Impacto real da validação no lote de 100 URLs:** **38 citações da IA foram descartadas em 27 URLs** porque o trecho citado não batia literalmente com o texto coletado, evitando alucinações nas notas e na ficha comercial.

---

## 8. Nota de potencial (Comercial)

Nota de 0 a 100 = soma normalizada de `(nível ÷ 5 × peso)` dos cinco critérios, implementados exatamente conforme as réguas 0–5 de `config/scoring.json`:

| Critério | Peso | O que é analisado |
|---|---:|---|
| Maturidade do e-commerce | 25% | Plataforma, carrinho e checkout, meios de pagamento, políticas |
| Fit com o portfólio | 25% | Quantos produtos Appmax têm sinal correspondente no site |
| Porte e presença digital | 20% | Tamanho do catálogo, redes sociais, porte do CNPJ, lojas físicas |
| Oportunidades de melhoria | 20% | Lacunas que um produto Appmax resolve (sem Pix, sem cashback, sem boleto, venda por WhatsApp/social sem link, sem recorrência…) |
| Identificação empresarial | 10% | CNPJ no site, ativo na BrasilAPI, razão social compatível com a marca |

- **Por que esses pesos:** maturidade e fit ligam diretamente a loja ao portfólio Appmax; porte pesa menos por ser estimado via sinais indiretos; oportunidades se sobrepõem parcialmente ao fit; identificação já pesa 20% no risco (evita dupla contagem). Pesos e limiares são hipóteses explícitas do time em JSON.
- **Ausência de dado:** critério sem evidência vira `"desconhecido"` (não zero) e é excluído do denominador; com cobertura abaixo de `0,4`, a nota sai como `"inconclusiva"`. Com menos de `1.500` caracteres visíveis no HTML (sites dependentes de JS), a ausência de sinais não penaliza a loja.
- **Confiança:** `alta` (cobertura ≥ 0,8 e ≥ 2 fontes independentes), `media` (cobertura ≥ 0,5), `baixa` (abaixo disso ou sem IA).

### Distribuição real no lote (73 lojas com `status = ok`)
- **Potencial:** média **62,7** · mínimo **11** · máximo **84**
- **Cobertura média:** **0,86** (86%)
- **Confiança:** **66** alta · **3** média · **4** baixa

---

## 9. Risco e Política de Produtos Appmax

### Níveis de saída (`nivel_risco`)
- **`bloqueado`:** produto proibido **vendido** pela loja (`vende = sim`) com trecho literal validado no site (nível 5/5 no critério `politica_produtos`). Sai da prospecção automática e vai para o fim da fila dos analisáveis.
- **`revisao_humana`:** produto restrito (4/5), zona cinzenta (3/5 — incluindo referência internacional para lojas brasileiras), uso do nome Appmax (nunca bloqueio automático) ou caso ambíguo (`vende = incerto` ou sem IA). Mantém posição na fila com alerta destacado.
- **`ok`:** categoria permitida (0/5, ou 2/5 para eletrônicos por histórico de contestação); segue o cálculo normal da nota de risco.

**Nota de risco (0–100):** política de produtos 35% · reputação 25% · transparência empresarial 20% · segurança e confiabilidade 10% · atividade suspeita 10%.

### Fluxo de decisão de política em 6 etapas (`config/policies.json` + `scoring.py`)
1. **Candidatos por palavra-chave:** regex com fronteira de palavra (`\b`), sem acento e minúsculas, ignorando páginas de blog/artigos/notícias e blocos jurídicos. **Palavra-chave sozinha nunca bloqueia.**
2. **Exclusões (`excecoes`):** filtra falsos positivos conhecidos antes de virar candidato (ex.: *"armário"* para armas, *"semijoia/folheado"* para joias sem doc, *"sorteio de brinde"* para rifas/apostas).
3. **Classificação contextual pela IA:** recebe os 13 IDs `proibidos`, 3 `restritos` (com `ticket_elevado_limite = R$ 10.000`, hipótese do time), 4 itens de `referencia_internacional` (tratados como `zona_cinzenta` no Brasil) e os candidatos detectados, respondendo `categoria_risco`, `id_politica`, `vende` (`sim/nao/incerto`) e `item_isolado`.
4. **Validação literal:** citação que não existe no texto coletado é descartada e vira limitação.
5. **Regra final (mais grave vence):** trata casos especiais documentados em `docs/metodo.md` (ex.: veículos automotores → `zona_cinzenta` pela contradição do kit; menção à Appmax → sempre `revisao_humana`; item isolado proibido em catálogo permitido → `bloqueado` com aviso *"item isolado: [nome]; o restante do catálogo é permitido"*).
6. **Transparência de descartados:** palavras checadas e descartadas viram nota legível nas limitações (ex. na Sallve: *"A palavra 'colágeno' foi checada e não indica suplemento proibido."*).

- **Varredura de catálogo (`sitemap` + `menu` + confirmação):** além da home, o sistema varre todos os links/menus ocultos da home (`scraper.extrair_links_menu`) e o sitemap via `robots.txt` / `/sitemap.xml` (respeitando `Disallow`, até 5 arquivos e 20.000 URLs, com cache em disco). Para cada `id_politica` encontrado, tenta baixar no máximo 1 página de confirmação (respeitando HTTP 429 com espera e desistindo após 1 tentativa); sem página baixada, o achado vale pela própria URL do catálogo (`"URL do catálogo: ..."`), **sempre `revisao_humana`, nunca `bloqueado`**, destacando `"item isolado no catálogo: <item>"` quando representa fração pequena da loja.
- **Premissa corrigida sobre baterias:** o kit oficial **não** proíbe produtos com bateria (`"materiais perigosos"` aparece apenas na referência internacional como zona cinzenta para inflamáveis/químicos industriais).
- **Transparência de cobertura (`politica_cobertura`):** o Card Risco sempre informa *"Política verificada em: home, menu e sitemap (N URLs)"* ou, quando o sitemap falha, registra a limitação *"Catálogo verificado só parcialmente"* — nunca declarando ausência de restritos sem informar a cobertura.
- **Exemplo real de varredura de catálogo — Netshoes (`id=11`):** antes da varredura de catálogo ficava como `ok` (home só exibia tênis/moda). Com a varredura (`Política verificada em: home, menu e sitemap (6.578 URLs)`), o sistema detectou `patinete elétrico` no catálogo e elevou para **`revisao_humana`** com o alerta *"Revisão humana: item isolado no catálogo: patinete elétrico (veículos como motos, carros e patinetes) — confirmar manualmente."* e prova `URL do catálogo: netshoes.com.br/p/patinete-eletrico-bikelete-drop-gox06-250w-preto-EYI-002C-006`, mantendo exatamente o mesmo potencial (79) e squad (Enterprise).

### Resultado real no lote (73 lojas com `status = ok`)
- **Risco (nota 0–100):** média **22,3** · mínimo **0** · máximo **81**
- **Distribuição por `nivel_risco`:** **54** `ok` · **18** `revisao_humana` · **1** `bloqueado`
- **Exemplo real `bloqueado`:** `id=22` (`www.insectashoes.com` redirecionou para `https://www.fveap.org/`, domínio sequestrado exibindo site de **apostas/cassino online — slots**; bloqueado automaticamente com citação literal da página).
- **Exemplos reais `revisao_humana`:**
  - `id=32` (`https://www.maxtitanium.com.br/`) — suplementos/nutracêuticos (`zona_cinzenta`, referência internacional: *"Whey Protein..."*).
  - `id=54` (`https://www.drogaraia.com.br/`) — farmácia/medicamentos (marcado para revisão no lote anterior à nova política; com a política atualizada em `tests/test_politica.py`, drogarias que vendem medicamentos passam a ser classificadas diretamente como `bloqueado`).
  - `id=45` (`https://www.wine.com.br/`) — bebidas alcoólicas / clube de vinhos (sinalizado para análise prévia).

---

## 10. Squad de CS

Árvore de decisão declarada em `config/squads.json`; vence a primeira regra satisfeita:
1. **Digital:** produto digital (`curso`, `mentoria`, `infoproduto`) ou planos/clube/assinatura como oferta principal.
2. **Enterprise:** ≥ 2 sinais entre plataforma robusta (VTEX, Magento, Salesforce, SAP, headless), catálogo > 2.000, marketplace, porte CNPJ `DEMAIS` (grande porte), lojas físicas/presença nacional.
3. **Growth:** ≥ 2 sinais entre plataforma profissional (Shopify, Nuvemshop, Tray, Loja Integrada, WooCommerce), catálogo 100–2.000, 3 meios de pagamento (cartão + Pix + boleto), redes sociais ativas, domínio > 2 anos.
4. **Long tail:** nenhuma das anteriores (com cobertura < 0,4, marcado como provisório).

Se faltar exatamente 1 sinal para o squad acima, a justificativa registra explicitamente **"Entre dois squads: X e Y"**.

### Distribuição real no lote (73 lojas analisáveis)
- **Enterprise:** 30 · **Growth:** 22 · **Digital:** 16 · **Long tail:** 5

### Dois roteamentos reais para justificar à banca
1. **Sallve (`id=28`, `https://www.sallve.com.br/`) → Enterprise.** Dois sinais Enterprise confirmados: porte do CNPJ `DEMAIS` (BrasilAPI — `SALLVE COMERCIO DE COSMETICOS LTDA`) e presença em lojas físicas (farmácias, quiosques e página *"Encontre uma loja"*). Também apresenta sinais de Growth (Shopify, 5 redes sociais, site no ar desde 2019).
2. **Not-Me Shoes (`id=66`, `https://not-me.com.br/`) → Growth *(caso "entre dois squads: Enterprise e Growth")*.** Tem 4 sinais fortes de Growth (plataforma Nuvemshop, catálogo com 1.954 produtos — na faixa 100–2.000 e quase no teto de 2.000 —, 3 redes sociais e site no ar há ~92 meses) e apenas 1 sinal Enterprise (lojas físicas — *"Nossas lojas"*). Por faltar 1 sinal para Enterprise, fica em Growth com sinalização de fronteira para o time de CS avaliar upsell de squad.

---

## 11. Fila ordenada

Critérios de ordenação em `scoring.prioridade_fila` (`config/scoring.json`):
1. Analisáveis (`status = ok`) antes de não analisáveis.
2. Bloqueados (`nivel_risco = bloqueado`) no fim dos analisáveis.
3. Quadrante: **A** (`potencial ≥ 60` e `risco < 40`) → **B** (`potencial ≥ 60` e `risco ≥ 40`) → **C** (`potencial < 60` e `risco < 40`) → **D** (demais).
4. Dentro do quadrante: `prioridade = potencial × (1 − risco ÷ 100) × fator_confianca` (`alta = 1,0`; `media = 0,9`; `baixa = 0,75`).
5. Desempate: maior cobertura, depois menor `id`.

### Top 5 real da fila no lote das 100 URLs

| Posição | ID | Loja | Segmento | Potencial | Risco | Confiança | Squad |
|---:|---:|---|---|---:|---:|---|---|
| **1º** | 28 | `https://www.sallve.com.br/` | Dermocosméticos / skincare | 78 | 0 | Alta | Enterprise |
| **2º** | 12 | `https://www.dafiti.com.br/` | Moda e calçados multimarcas | 78 | 5 | Alta | Enterprise |
| **3º** | 5 | `https://www.marisa.com.br/` | Varejo de moda omnichannel | 78 | 5 | Alta | Enterprise |
| **4º** | 13 | `https://www.amaro.com/` | Moda feminina omnicanal | 70 | 0 | Alta | Enterprise |
| **5º** | 36 | `https://www.tokstok.com.br/` | Móveis e decoração | 70 | 0 | Alta | Enterprise |

---

## 12. Suporte (pontos de atenção)

Cada ponto é marcado como **Fato** (visto no site) ou **Hipótese** (inferido), sempre com chip de fonte e trecho de prova. Cobre: integração (plataforma), volume aparente (sempre como hipótese), perfil do cliente final, canais de atendimento, parcelamento, entrega/dropshipping e dúvidas esperadas.

**Exemplo real (Sallve, `id=28`):**
- **Fato:** loja em Shopify (permite usar o app pronto da plataforma).
- **Fato:** atendimento por WhatsApp e 5 redes sociais.
- **Hipótese:** pelo menos 26 produtos visíveis no catálogo coletado.
- **Hipótese:** dúvidas esperadas sobre rastreio de pedido, trocas/devoluções, parcelamento em até 6x, regras de cupom/frete e escolha de rotina por tipo de pele.

---

## 13. Desafio 1 — Fit com o portfólio

Matriz sinal → produto (`config/portfolio.json`, 12 produtos): cada sinal observado soma pontos para um ou mais produtos, sempre acompanhado da limitação explícita (ex.: *"não conhecemos a taxa de abandono real"*). **Compra Protegida** aparece com pontuação conservadora e aviso explícito de que os requisitos de elegibilidade não constam no kit (*"não prometer"*).

| Sinal | Produto(s) Appmax |
|---|---|
| Pix em destaque ou com desconto | Recuperação de Pix |
| Carrinho e catálogo grande | Recuperação de carrinho abandonado |
| Cartão com parcelamento longo | Recuperação de negados no cartão · Antecipação |
| Produto de recompra, sem programa de fidelidade | Store Credits (cashback) |
| Planos, clube ou curso | Assinaturas |
| Venda por WhatsApp ou Instagram | Checkout e link de pagamento |
| Eletrônicos ou ticket alto, aceita cartão | Antifraude com IA · Recuperação de chargeback |
| Marketplace ou vários vendedores | Split |

### Exemplos reais do lote — Top 3 leads por produto (excluindo bloqueados)
- **Store Credits (cashback)** *(63 leads com fit)*: `id=34` Essential Nutrition (+4), `id=24` Beleza na Web (+4), `id=28` Sallve (+4).
- **Antifraude com IA** *(58 leads com fit)*: `id=44` TerabyteShop (+5), `id=100` Lojas Colombo (+4), `id=10` Zattini (+4).
- **Split** *(14 leads com fit)*: `id=10` Zattini (+4), `id=11` Netshoes (+4), `id=12` Dafiti (+4).
- **Assinaturas** *(47 leads com fit)*: `id=40` Cobasi (+5), `id=53` Drogasil (+5), `id=54` Droga Raia (+5).

---

## 14. Desafio 2 — Percepção dos usuários

Abordagem em três camadas:
1. **Onde falam:** Consumidor.gov.br (API oficial da SENACON), Reclame Aqui (tentativa polida + selo no HTML + conferência manual assistida na tela), Procon-SP ("Evite esses Sites") e avaliações/selos no próprio site (JSON-LD `AggregateRating`, Judge.me, Ebit, Trustvox, Yotpo, etc.). Associação estrita por domínio ou CNPJ/razão social (filtro anti-homônimos).
2. **Métricas de opinião do cliente (`reputacao.metricas_opiniao_cliente`):** taxa de reclamações resolvidas (%), satisfação 0–100 (derivada da nota 1–5 do Consumidor.gov ou nota do site), taxa de resposta (%), prazo médio de resposta (dias) e classificação de sentimento.
3. **Confiabilidade e postura sobre o Reclame Aqui:** o Reclame Aqui não possui API pública oficial e bloqueia requisições automatizadas (HTTP 403 / Cloudflare em 91/91 tentativas). **Decisão final do time:** nunca contornar o bloqueio; quando a coleta automática falha, o campo fica honestamente como `"fonte_indisponivel"` / reputação desconhecida no Reclame Aqui, usamos **Consumidor.gov.br** como fonte oficial complementar de taxa de resolução (**21 lojas cobertas**) + **avaliações/selos no site** (**33 lojas com widgets/selos** e 2 com nota agregada estruturada em JSON-LD) e oferecemos na interface um **link direto clicável + formulário de conferência manual do Reclame Aqui** (`POST /api/reclame-aqui/manual`) que recalcula o risco e a fila imediatamente quando o analista preenche os números observados.

### Retratos reais de percepção no lote (dados oficiais Consumidor.gov.br + site)
- **Zattini (`id=10`, `https://www.zattini.com.br/`):** 60 reclamações finalizadas nos últimos 6 meses no Consumidor.gov.br, **96,7% resolvidas**, **96,7% respondidas**, prazo médio de 8,8 dias e satisfação **4,2/5** (84/100) — [link oficial](https://www.consumidor.gov.br/pages/indicador/empresa/abrir?idPriEmpresa=hta_i6P8sLerT3tvYRPx_eRdf7FEjJxe).
- **Hering (`id=9`, `https://www.hering.com.br/`):** 197 reclamações em 6 meses, **91,9% resolvidas**, **100% respondidas**, prazo médio de 4,8 dias, satisfação **3,6/5** — [link oficial](https://www.consumidor.gov.br/pages/indicador/empresa/abrir?idPriEmpresa=m2E_HZE_7Uk33uNSyMOiQ8hXZdEg-w0S).
- **Lojas Colombo (`id=100`, `https://www.colombo.com.br/`):** 430 reclamações em 6 meses, **68,8% resolvidas** (ponto de atenção), **99,1% respondidas**, prazo médio de 3,1 dias, satisfação **1,7/5** — [link oficial](https://www.consumidor.gov.br/pages/indicador/empresa/abrir?idPriEmpresa=ZFHtpb7NgEL4rn15btV0dhRDmCEotdEa).
- **TerabyteShop (`id=44`, `https://www.terabyteshop.com.br/`):** além dos canais externos, exibe nota agregada no site de **4,7/5** (94 avaliações) + selos **Ebit** e **Reclame Aqui**.

---

## 15. Saída e CSV

Uma linha por `id` da planilha (`results/analises.csv`, 100 linhas, UTF-8), seguindo rigorosamente as **25 colunas** de `contract.CAMPOS`:

`id`, `url_original`, `url_normalizada`, `status`, `motivo_erro`, `segmento`, `potencial`, `risco`, `cobertura`, `confianca`, `nivel_risco`, `politica_achados`, `politica_evidencias`, `politica_cobertura`, `squad`, `justificativa_squad`, `produtos_ordenados`, `pontos_suporte`, `alertas`, `reputacao`, `evidencias`, `limitacoes`, `posicao_fila`, `versao_prompt`, `data_analise`.

- **Arquivos entregues:**
  - `results/analises.csv` — CSV final das 100 URLs pronto para Excel/BI e entrega à banca.
  - `results/analises_completas.json` — versão estruturada completa consumida pela interface web.
  - `results/amostra_30_ground_truth.csv` — amostra estratificada de 30 leads limítrofes (casos de fronteira de risco, squad, bloqueio 403, reputação e baixa cobertura) preparada para auditoria manual *ground truth*.

---

## 16. Interface

Aplicação web própria em **Starlette + Uvicorn** (`app.py` + `static/index.html`, `styles.css`, `app.js`), rodando em `http://localhost:8501`, construída a partir do design **Appmax Raio-X 360** com atualização progressiva em tempo real via Server-Sent Events (SSE) durante lotes:

- **Entrada:** envio de URL avulsa ou upload de CSV, com exibição imediata de cada lead assim que termina (sem esperar o fim do lote inteiro).
- **Análise (Cards por Squad):** visão executiva agrupada por Enterprise, Growth, Digital, Long tail e Não analisáveis.
- **Tabela:** visão consolidada com filtros, busca e exportação direta para CSV e Excel (`.xlsx`).
- **Fila e Painel 360 em Linguagem Natural:** fila priorizada por quadrante (A–D) com painel de detalhe redesenhado (`apresentacao.py`) em **3 cards** — **Comercial ("Vale perseguir?")**, **Suporte ("O que vai dar trabalho?")** e **Risco ("Dá para confiar?")** — sem nenhum nome técnico interno na tela, selos claros de **Fato** vs. **Hipótese**, chips clicáveis de prova (Site, BrasilAPI, Wayback, Registro.br, Consumidor.gov, Reclame Aqui), botão para conferência manual do Reclame Aqui e modo de colagem manual para lojas que retornam HTTP 403.
- **Ranking de Compatibilidade por Produto:** top 10 leads para cada produto Appmax (Desafio 1).
- **Método e Fontes / Configurações:** transparência total de critérios, réguas e parâmetros ativos.

> `[Opcional antes do pitch: anexar prints das telas Entrada, Fila/Painel 360 da Sallve e Ranking por Produto]`

---

## 17. Testes

### Suíte automatizada (37/37 passando) e avaliação de cobertura (6/6 = 100%)
- **`tests/test_politica.py` (23/23 OK):** cobre todos os 21 cenários de fronteira da política oficial de produtos da Appmax (cosméticos com `"colágeno"`, réplica de tênis, airsoft, armário de aço, peças automotivas, motos/veículos automotores, patinete elétrico, ingressos, máquina industrial R$ 45.000, semijoia folheada, anel ouro 18k/diamante, whey/termogênico, promessa milagrosa *"emagreça 10 kg em 7 dias"*, drogaria/medicamentos, consultora por venda vs. MMN, sorteio de brinde vs. rifa, parceiro oficial Appmax nunca bloqueado automaticamente, citação inexistente descartada, anabolizante em artigo de blog), mais teste de `item_isolado` e presença das colunas de política no CSV.
- **`tests/test_cobertura_politica.py` (8/8 OK) + `tests/avaliar_cobertura_politica.py` (6/6 — 100% de acerto):** valida a varredura de catálogo (sitemap + menu + confirmação) nos casos de resposta conhecida — Netshoes (`revisao_humana`, patinete elétrico como item isolado com URL do catálogo), loja de ingressos (`revisao_humana`), loja de airsoft (`bloqueado`), loja de cosméticos (`ok` com cobertura completa informada), site sem sitemap (limitação *"catálogo verificado só parcialmente"*), produtos com bateria (`ok`, sem bloqueio), respeito a `robots.txt` `Disallow` e limites de 5 arquivos/20.000 URLs, e retry único em HTTP 429.
- **`tests/test_apresentacao.py` (6/6 OK):** valida linguagem natural na Sallve (zero `_`, `(+`, `Regra 2`, `marcador no HTML` ou URLs soltas), comportamento quando `publico_alvo` é descartado, exibição de alerta com prova em lead `bloqueado`, exibição enxuta de leads não analisáveis, truncamento limpo de trechos sem cortar palavras e resposta HTTP 200 do endpoint `/api/lead/apresentacao`.
- **Varredura nos 100 leads salvos:** `0` vazamentos de identificadores internos na apresentação de todos os 100 registros.

### Casos difíceis (`tests/casos_dificeis.md`) validados no lote real
Todos os 14 casos do roteiro foram verificados com sucesso (URL limpa, maiúsculas + UTM, página interna, rede social, DNS inexistente, duplicada, texto/e-mail inválido, HTTP 403 sem contorno, citação descartada, prompt injection tratada como dado, categoria proibida bloqueada, suplementos em revisão humana e loja sem CNPJ com alerta de transparência).
- **Teste ao vivo com 3 URLs inéditas antes do pitch:** `[registrar as 3 URLs e resultados no ensaio final antes das 14h30]`

---

## 18. Testado e descartado

| O que testamos | Resultado observado | Decisão final |
|---|---|---|
| `temperature=0` na API Anthropic | Modelos Claude atuais recusam o parâmetro (HTTP 400) | Removido; repetibilidade garantida por prompt fixo versionado, `LLM_EFFORT=low` e validação literal de citações |
| `claude-haiku-5-5` vs. `claude-sonnet-5-5` na loja real `insiderstore.com.br` | `haiku-5-5` demorou 17,7 s e deixou `categoria_risco = desconhecido`; `sonnet-5-5` rodou em 12,1 s com 12 campos válidos e citação literal | Adotado `claude-sonnet-5-5` como padrão (~US$ 3 / 100 sites) |
| Proteção SSRF recusando qualquer IP reservado | Rede com NAT64 (`64:ff9b::/96`) fazia sites públicos serem recusados | Extração e validação do IPv4 embutido no endereço NAT64, mantendo bloqueio total a IPs privados/reservados |
| Link de WhatsApp = "vende por WhatsApp" | Quase toda loja tem botão de atendimento por WhatsApp, inflando artificialmente o fit de Checkout/Link de pagamento | Só conta se a IA confirmar venda por WhatsApp com trecho literal, ou se houver WhatsApp sem carrinho |
| Palavras-chave de `policies.json` bloqueando sem contexto | Falsos positivos como `"colágeno"` em cosméticos, `"diamante"` em café e `"armário"` em móveis | Palavra-chave sozinha nunca bloqueia (só gera candidato filtrado por `\b` e `excecoes`); bloqueio exige `proibido` + `vende = sim` + trecho literal validado |
| Ausência de sinal em site dependente de JavaScript (ex.: KaBuM ~600 chars) | Ausência virava nota baixa injusta | Abaixo de `1.500` caracteres visíveis (`texto_minimo_para_ausencia`), ausência de sinal vira `"desconhecido"` |
| URLs sem `www.` (`usereserva.com`) e marcador genérico `'captcha'` (`hopelingerie.com.br`) | Apex dava 403 enquanto `www.` abria 200; páginas VTEX com script `recaptcha/enterprise.js` caíam em falso bloqueio | Adicionado fallback canônico (`www.` ↔ apex) e distinção entre challenge real de WAF/captcha vs. script reCAPTCHA embutido |
| Interface em Streamlit vs. Starlette + Uvicorn + SSE | Streamlit travava a renderização durante lotes longos e limitava o layout customizado | Migrado para Starlette + Uvicorn com streaming SSE por lead concluído e layout fiel ao design Raio-X 360 |

---

## 19. Limites conhecidos

- Não temos acesso a volume real de vendas, taxa de abandono, recusa ou chargeback: o fit de portfólio e o volume esperado no suporte são sempre marcados como **hipóteses**.
- **Cobertura da checagem de política (catálogo):** a varredura lê o menu completo da home e até **5 arquivos / 20.000 URLs** do sitemap (respeitando `robots.txt`). Lojas gigantes com dezenas de sub-sitemaps (como a Netshoes, com 78 sub-sitemaps) têm priorização por categoria sensível, mas não são varridas em 100% das URLs; quando o sitemap não existe ou falha, o sistema registra explicitamente a limitação *"Catálogo verificado só parcialmente"*.
- **Páginas de confirmação bloqueadas (403/429):** quando um item sensível aparece no sitemap/menu, mas a página do produto/categoria retorna HTTP 403 ou 429 após 1 tentativa (caso da Netshoes), a confirmação com IA não ocorre e o achado fica em **`revisao_humana`** com a URL do catálogo como evidência — nunca bloqueando automaticamente sem página confirmada.
- **Produtos com bateria:** o kit oficial não proíbe produtos com bateria (`materiais perigosos` é referência internacional de zona cinzenta apenas para inflamáveis/químicos industriais); não há bloqueio automático por bateria.
- Sites altamente dependentes de JavaScript (SPA) podem ocultar preços e catálogo do `requests` (coleta sem navegador headless).
- **Reclame Aqui** bloqueia coleta automatizada (HTTP 403 em 100% das tentativas neste ambiente); mitigado com Consumidor.gov.br, selos no site e conferência manual assistida na interface.
- **`rdap.registro.br`** retornou 403 neste ambiente para domínios `.br`; mitigado automaticamente com estimativa via Wayback Machine (77 domínios recuperados).
- Algumas lojas aplicam rate limiting (**HTTP 429**) em páginas secundárias (observado em 3 URLs do lote).
- **Google Safe Browsing** exige chave do Google Cloud e restringe o uso gratuito a fins não comerciais (marcado como *"não verificado"*).
- **Redes sociais** não são coletadas por exigirem login e terem termos restritivos.
- **Domínios redirecionados/sequestrados:** descoberto no lote que uma URL da planilha (`www.insectashoes.com`, `id=22`) redireciona hoje para um site de apostas/cassino (`fveap.org`), reforçando a importância da reavaliação contínua e da conferência de redirecionamentos.
- A lista oficial de produtos proibidos é exemplificativa e os pesos das notas foram calibrados em poucas horas: a ferramenta acelera a triagem, mas não substitui a decisão final de risco/compliance da Appmax.

---

## 20. Segurança

- Chaves de API mantidas exclusivamente no `.env` (fora do Git).
- Conteúdo de sites isolado em `<conteudo_do_site>` e tratado estritamente como dado (proteção contra prompt injection + alertas registrados).
- Proteção SSRF rigorosa: apenas `http`/`https` públicos por nome de domínio; `localhost`, IPs diretos, IPs privados/reservados (inclusive validando o IPv4 dentro de NAT64) e TLDs reservados são recusados (ex.: `id=77` recusado por resolver para `203.0.113.250`).
- Nenhum mecanismo anti-robô é contornado (sem proxy rotativo, sem solver de captcha, sem falsificação de navegador).

---

## 21. Próximos passos

- Calibrar os pesos de potencial e risco com dados históricos reais de conversão, churn e chargeback da Appmax.
- Adicionar coleta opcional via navegador headless para lojas puramente JavaScript (SPA) que hoje têm cobertura reduzida.
- Integrar acesso oficial/parceiro a dados de reputação (Reclame Aqui API corporativa) e Web Risk API (versão comercial do Safe Browsing).
- Incorporar ciclo de feedback dos squads de CS para refinar os limiares da árvore de roteamento.
- Agendar reanálise periódica da base ativa para detectar mudanças de risco (como domínios expirados/sequestrados ou inclusão de itens proibidos).

---

## 22. Perguntas prováveis da banca

| Pergunta | Resposta curta |
|---|---|
| Por que não analisam redes sociais? | O kit traz perfis sociais como formato possível e pede para não quebrar nem inventar. Exigem login e os termos proíbem automação; a linha volta com `status = rede_social` e motivo claro. |
| Por que esses pesos nas notas? | São hipóteses explícitas e configuráveis em `config/scoring.json`: maturidade (25%) e fit (25%) conectam o lead ao portfólio; identificação pesa menos no potencial (10%) porque já pesa 20% no risco. |
| Como garantem que a IA não inventa? | A IA só extrai sinais acompanhados de trecho literal; o código confere se o trecho existe no texto coletado e descarta o que não existe (**38 citações descartadas no lote**). |
| E quando falta dado? | Vira `"desconhecido"`, nunca zero; a nota é normalizada pelos pesos medidos e a cobertura + confiança deixam transparente o quanto foi observado. |
| Como lidam com falsos positivos na política de produtos? | Fluxo de 6 etapas: palavra-chave sozinha nunca bloqueia (ex.: `"colágeno"` na Sallve é checada e descartada como cosmético permitido); bloqueio só ocorre com `proibido` + `vende = sim` + trecho literal validado. |
| Justifiquem dois roteamentos de squad. | 1) **Sallve → Enterprise** (porte CNPJ `DEMAIS` na BrasilAPI + lojas físicas). 2) **Not-Me Shoes → Growth *(entre dois squads: Enterprise e Growth)*** (Nuvemshop, 1.954 produtos, redes e 92 meses de domínio; tem 1 sinal Enterprise — lojas físicas —, faltando 1 para subir). |
| O que acontece com URL suja, bloqueada ou fora do ar? | Normaliza, deduplica ou devolve status e motivo exatos (`duplicado`, `bloqueado`, `fora_do_ar`, `invalida`, `rede_social`); nenhuma das 100 linhas some. Para sites 403, a interface ainda permite colagem manual do texto pelo analista. |
