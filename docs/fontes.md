# Fontes de dados — Raio-X 360


| Fonte | Para que serviu | Acesso utilizado | Cobertura real observada | Confiança |
|---|---|---|---|---|
| **Site da loja (HTML, menu e sitemap)** | Plataforma, preços, Pix, parcelamento, carrinho, CNPJ, políticas, canais, widgets de avaliação e varredura de política de produtos | `GET` na URL normalizada (até 3 páginas) + links do menu + `robots.txt` e sitemaps (até 5 arquivos / 20.000 URLs) | **75 lojas** analisadas (`685` evidências do site; `35` com sinais de avaliação no site) + coleta/edição manual assistida | Alta para fato observado; baixa para inferência |
| **BrasilAPI CNPJ** | Razão social, nome fantasia, situação cadastral, porte, CNAE, data de abertura, capital social e UF | `GET https://brasilapi.com.br/api/cnpj/v1/{cnpj}` (sem chave, cache em `cache/cnpj_*.json`) | **50 CNPJs únicos** consultados (**53 registros** enriquecidos, 100% via BrasilAPI) | Alta (espelho da Receita Federal) |
| **Wayback Machine (CDX API)** | Idade estimada da loja na web (data da captura mais antiga), cobrindo domínios `.br` e demais extensões | `GET https://web.archive.org/cdx/search/cdx?url={dominio}&output=json&fl=timestamp&limit=1` | **80 domínios** com data histórica recuperada (`79` evidências no lote) | Média |
| **RDAP (`rdap.org` para `.com`)** | Data oficial de registro (`registration`) de domínios internacionais (`.com`) | `GET https://rdap.org/domain/{dominio}` (cache em `cache/idade_*.json`) | **11 domínios `.com`** com data oficial de criação | Alta |
| **Consumidor.gov.br (SENACON)** | Taxa oficial de reclamações resolvidas (%), satisfação (1–5), taxa de resposta (%) e prazo médio (dias) | `POST /pages/empresa/listarPorNome.json` + `GET /pages/empresa/{id}/aba/DIAS/periodo/180/perfil.json` (fallback `TODAS/999`) | **21 empresas** identificadas e validadas com filtro anti-homônimos (em 94 consultadas) | Alta (dados governamentais oficiais) |
| **Procon-SP ("Evite esses Sites")** | Alerta de risco para sites/empresas que não responderam ao Procon-SP | `GET https://sistemas.procon.sp.gov.br/evitesite/list/evitesite.php?action=list` (cache único em `cache/procon_evite.json`) | Lista oficial com **83 registros** (81 domínios / 71 CNPJs) e **6 correspondências** no lote | Alta quando há correspondência |
| **Wikipedia PT (API REST pública)** | Contexto público da marca e confirmação de operação como marketplace (ex.: Mercado Livre, Netshoes) | `GET https://pt.wikipedia.org/api/rest_v1/page/summary/{termo}` (cache em `cache/webctx_*.json`) | Enriquecimento ativo para marcas conhecidas (fallback auxiliar de contexto) | Média (somente contexto, nunca substitui prova do site) |

---

## Detalhes por fonte

### 1. Site da loja (HTML, menu e sitemap)
Sinais extraídos de forma determinística (sem IA), direto do HTML público:

| Sinal | Como é detectado |
|---|---|
| **Plataforma** | Marcadores no HTML: `cdn.shopify.com` / `Shopify.theme` (Shopify), `vtex` / `vteximg` (VTEX), `nuvemshop` / `tiendanube` (Nuvemshop), `tray.com.br` (Tray), `lojaintegrada` (Loja Integrada), `wp-content` + `woocommerce` (WooCommerce), `Magento` / `mage/` (Magento), `wix.com` (Wix) |
| **CNPJ** | Expressão regular no rodapé/institucional com validação matemática dos dígitos verificadores antes de consultar a BrasilAPI |
| **Meios de pagamento** | Termos e marcadores de Pix, boleto, cartão, parcelamento máximo (`até Nx`) e desconto no Pix |
| **Carrinho / checkout** | Links ou botões de carrinho, `cart`, `checkout` e `comprar` |
| **Canais** | Links `wa.me` / `api.whatsapp.com` e perfis em Instagram, Facebook, TikTok, YouTube etc. |
| **Políticas** | Links para trocas/devoluções, privacidade, termos de uso e envio/entrega |
| **Preços** | Valores em `R$` no HTML (mínimo, mediana e máximo) |
| **Avaliações no site** | Detecção de widgets auditáveis (Judge.me, Trustvox, Yotpo, Konfidency, Opinion Box) e dados estruturados `AggregateRating` |
| **Catálogo (política de produtos)** | Varredura dos links do menu da home + `robots.txt` (respeitando `Disallow`) e sitemaps (`sitemap.xml`, até 5 arquivos e 20.000 URLs) |

Quando a IA está habilitada (`ANTHROPIC_API_KEY` ou `OPENAI_API_KEY`), ela complementa apenas a interpretação de texto livre (segmento, categorias, público-alvo, físico/digital e classificação contextual de política), sempre com conferência literal do trecho citado no texto coletado.

Para lojas que bloqueiam coleta automatizada (HTTP 403/WAF), a interface oferece **coleta e edição manual assistida**: o analista cola o texto copiado do navegador e pode ajustar/incluir segmento, categorias de produtos, CNPJ, preços, pagamentos e observações, com recálculo imediato das notas.

### 2. BrasilAPI CNPJ
- **Entrada:** CNPJ válido (apenas dígitos) extraído do site ou informado na revisão manual.
- **Campos utilizados:** `razao_social`, `nome_fantasia`, `descricao_situacao_cadastral`, `data_inicio_atividade`, `porte`, `cnae_fiscal_descricao`, `capital_social`, `municipio` e `uf`.
- **Conferência:** a razão social/nome fantasia é comparada com a marca/domínio do site para identificar divergências de transparência.

### 3. Wayback Machine (CDX API) e RDAP (`rdap.org`)
- Consultados pelo domínio registrável (ex.: `sallve.com.br`, `amaro.com`).
- **RDAP (`rdap.org`):** usado para domínios `.com`, retornando a data oficial do evento `registration`.
- **Wayback Machine (CDX):** retorna o `timestamp` da captura mais antiga registrada na web — foi a fonte efetiva de idade de domínio para os sites `.br` (80 domínios).
- Domínio com menos de 6 meses entra como sinal de atenção no critério de segurança e confiabilidade.

### 4. Consumidor.gov.br (SENACON)
- Busca da empresa por nome (`listarPorNome.json`) seguida dos indicadores dos últimos 180 dias (`DIAS/periodo/180/perfil.json`), com fallback para o histórico completo (`TODAS/999`).
- Aplica filtro anti-homônimos comparando nome fantasia/razão social antes de associar os indicadores ao lead.
- Resultados cacheados em `cache/consumidor_{dominio}.json`.

### 5. Procon-SP ("Evite esses Sites")
- Lista oficial baixada via JSON público uma única vez e salva em `cache/procon_evite.json` (83 registros).
- Cruzamento por domínio e por CNPJ; correspondência gera alerta crítico de reputação com link para a lista oficial.

### 6. Wikipedia PT (API REST pública)
- Usada como fonte auxiliar de contexto público para empresas conhecidas (com cache em `cache/webctx_*.json`), especialmente útil para confirmar se a loja opera como marketplace quando o próprio site bloqueia ou não informa explicitamente.

---

## Nota sobre Reclame Aqui (conferência manual assistida)

O Reclame Aqui bloqueia as tentativas de coleta automatizada via Cloudflare (HTTP 403). Por isso, ele **não** atua como scraper automático no projeto: o que funcionou e está entregue na interface é a detecção de selo/link oficial no HTML da loja, atalhos diretos para a busca oficial no Reclame Aqui e um formulário opcional na ficha da loja para o analista registrar os indicadores após conferência manual.
