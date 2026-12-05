# Método — Raio-X 360

Documento vivo, mantido pelo guardião do método (Integrante 2). É a base dos 35 pontos de "Lógica e metodologia": hipóteses, fontes, critérios e limites. Atualizar ao longo do dia; o que foi testado e descartado também entra.

## 1. Abordagem

Pipeline híbrido: **a IA extrai sinais com citação, regras em código calculam as notas**. Assim cada nota pode ser repetida por outra pessoa e rastreada até o trecho do site ou a fonte externa.

`URL → normalizar → coletar (site + fontes) → extrair sinais (regras + IA com citação) → validar citações → notas, risco, squad, fit → fila → CSV`

Metodologia de trabalho: Double Diamond (Descobrir → Definir → Desenvolver → Entregar).

## 2. Hipóteses

| # | Hipótese | De onde veio | Como vira critério |
|---|---|---|---|
| H1 | Lojas com e-commerce mais maduro (plataforma profissional, vários meios de pagamento) aproveitam mais os produtos Appmax | Portfólio é de checkout e recuperação; precisa de loja com venda online | `maturidade_ecommerce` (25% do potencial) |
| H2 | Quanto mais sinais ligados a produtos do portfólio, maior o valor do lead | Desafio 1 | `fit_portfolio` (25%) |
| H3 | Lacunas observáveis (sem Pix, sem cashback, venda por rede social sem link) são oportunidades de venda | Lógica comercial | `oportunidades_melhoria` (20%) |
| H4 | Porte só pode ser estimado por sinais observáveis (catálogo, porte do CNPJ, redes), nunca pela estética | Orientação do kit / bom senso | `porte_presenca` (20%) |
| H5 | Empresa identificável (CNPJ ativo que bate com a marca) é mais confiável e mais fácil de integrar | Política de risco e onboarding | `identificacao_empresarial` (10%) e `transparencia_empresarial` no risco |
| H6 | Categoria do produto é o principal fator de risco para a Appmax | Política de produtos proibidos/restritos | `politica_produtos` (35% do risco) com bloqueio |
| H7 | Domínio muito novo + sinais de urgência/preço irreal indicam risco de fraude | Padrões comuns de golpes; lista do Procon-SP | `seguranca_confiabilidade` e `atividade_suspeita` |

Pesos e réguas: `config/scoring.json`. Squad: `config/squads.json`. Fit: `config/portfolio.json`. Risco: `config/policies.json`.

## 3. Fontes e confiança

Ver `docs/fontes.md` (tabela com acesso, limites, termos e confiança de cada fonte).

## 4. Critérios repetíveis

- Cada critério tem régua de 0 a 5 com descrição de cada nível.
- Nota do critério = nível / 5 × peso. Critério sem dado = desconhecido, não zero.
- Cobertura = pesos com dado / pesos totais. Abaixo de 0,4 → nota "inconclusiva".
- Confiança: alta (cobertura ≥ 0,8 e ≥ 2 fontes), média (≥ 0,5), baixa.
- Fila: ver `scoring.json → fila`.
- Toda saída separa **fato observado** (com URL e trecho), **hipótese** e **limitação**.

## 5. Testado e descartado

| Quando | O que testamos | Resultado | Decisão |
|---|---|---|---|
| 05/12 Etapa A | `temperature=0` na chamada da IA | Os modelos Claude atuais recusam o parâmetro (erro 400) | Removido. Repetibilidade vem do prompt fixo, `LLM_EFFORT=low` e da conferência de cada trecho. Versão do prompt = hash do arquivo (`extracao-xxxxxxxx`) |
| 05/12 Etapa A | Proteção SSRF recusando todo IP "reservado" | A rede do time usa NAT64: sites públicos resolvem para `64:ff9b::/96` e eram recusados | O IPv4 embutido no endereço NAT64 é extraído e conferido; IPs privados continuam recusados |
| 05/12 Etapa A | Link de WhatsApp = "vende por WhatsApp" | Quase toda loja tem botão de WhatsApp de atendimento: inflava o fit de "Checkout e link de pagamento" | Só conta se a IA confirmar com trecho, ou se há WhatsApp e nenhum carrinho |
| 05/12 Etapa A | Palavras de `policies.json` sem IA | Falsos candidatos ("diamante" = nome de café; "colágeno" em cosmético) | Sem IA, palavra candidata leva no máximo a `revisao_humana`, nunca a `bloqueado`. Bloqueio só com `categoria_risco = proibido` validada pela IA |
| 05/12 Etapa A | Ausência de sinal em site com pouco texto (ex.: KaBuM, ~600 caracteres sem JavaScript) | Ausência virava nota baixa injusta | Com menos de `limiares.texto_minimo_para_ausencia` (1.500) caracteres, ausência não é usada: o critério fica desconhecido |
| 05/12 Etapa A | Limiares numéricos (catálogo, ticket, idade do domínio) | Estavam só no texto das réguas | Viraram blocos `limiares` em `scoring.json`, `portfolio.json` e `squads.json`, lidos pelo código |
| 05/12 Etapa A | Tamanho do catálogo | Raramente declarado na home | Sem número declarado, usamos "mínimo por links de produto na página", marcado como estimativa (hipótese, não fato) |
| 05/12 Etapa A | Escolha do modelo Anthropic (`haiku-5-5` vs `sonnet-5-5` vs `opus-5-5`) | Benchmark na mesma loja real (`insiderstore.com.br`): `claude-haiku-5-5` levou 17,7 s e deixou `categoria_risco = desconhecido` (10 campos válidos); `claude-sonnet-5-5` levou 12,1 s, acertou `categoria_risco = permitido` com citação literal (12 campos válidos) e custa metade do `opus-5-5` | Adotado `claude-sonnet-5-5` (`LLM_EFFORT=low`) como padrão: melhor equilíbrio de precisão em risco/citações, velocidade na demo e custo no lote (~US$ 3/100 sites) |
| 05/12 Etapa A | URLs sujas sem `www.` (`usereserva.com`) e marcador genérico `'captcha'` (`hopelingerie.com.br`) | `usereserva.com` (apex) dava 403 enquanto `www.usereserva.com` retornava HTTP 200; `hopelingerie.com.br` abria HTTP 200 (2,7 MB) mas caía em falso positivo por `recaptcha/enterprise.js` em página VTEX | Adicionado fallback de variantes canônicas (`www.` ↔ apex, `https` ↔ `http`), separação de marcadores reais de challenge vs reCAPTCHA embutido e leitura de metadados/JSON-LD públicos |

## 6. Limites conhecidos

- Não conhecemos volume de vendas, taxa de abandono, recusa ou fraude reais: os produtos sugeridos são hipóteses de fit.
- Sites com muito JavaScript podem esconder preços e catálogo do `requests` (sem navegador).
- Reclame Aqui não tem API oficial e pode bloquear acesso automatizado; reputação pode ficar desconhecida.
- Redes sociais não são coletadas (login e termos de uso): linhas que só têm perfil social ficam com status `rede_social`.
- A lista de proibidos é exemplificativa; nossa classificação não substitui a análise da Appmax.
- A IA pode errar a interpretação; por isso toda citação é conferida contra o texto coletado.
- Pesos foram definidos pelo time em poucas horas e calibrados com poucos exemplos.

## 7. Roteamentos para justificar à banca

| Lead | Squad | Regra que disparou | Sinais (com fonte) |
|---|---|---|---|
| | | | |
| | | | |

## Política de produtos: decisões do time

A classificação de risco por política de produtos segue as páginas oficiais **"Produtos proibidos"** e **"Produtos restritos"** do kit do hackathon (configuradas em `config/policies.json` e aplicadas em `scoring.py`, `prompts/extracao.md` e `analyzer.py`). A lista oficial é exemplificativa: a classificação do Raio-X 360 serve como triagem auditável e não substitui a decisão final de risco/compliance da Appmax.

### Fluxo de decisão em 6 etapas
1. **Candidatos por palavra-chave:** busca com fronteira de palavra (`\b`), sem acentos e em minúsculas sobre o conteúdo visível do site, ignorando páginas de blog/artigos/notícias e blocos jurídicos/rodapé. **A palavra-chave sozinha nunca bloqueia** — apenas marca candidato para análise contextual.
2. **Exclusões (falsos positivos conhecidos):** termos em contextos claramente inofensivos configurados em `excecoes` (ex.: "armário", "armazém", "armador" para `armas`; "semijoia", "bijuteria", "folheado", "banhado" para `joias_arte_sem_doc`; "sorteio de brinde" para `mmn_apostas`) são descartados antes de virar candidato.
3. **Classificação contextual pela IA:** o prompt de extração recebe a política oficial completa e os candidatos encontrados e devolve `categoria_risco` (`permitido | zona_cinzenta | restrito | proibido`), `id_politica`, `vende` (`sim | nao | incerto`), `item_isolado` (quando aplicável), `evidencia` (trecho literal) e `url`.
4. **Validação literal da evidência:** todo trecho citado pela IA precisa existir literalmente no texto coletado (`analyzer.py`). Citação inexistente é descartada e registrada nas limitações (*"Citação da IA descartada"*).
5. **Regra final (vale o achado mais grave):**
   - `proibido` + `vende = sim` + trecho validado → **`bloqueado`** (nível 5/5 no critério `politica_produtos`, sai da prospecção automática e vai para o fim da fila dos analisáveis).
   - `proibido` + `vende = incerto` (ou sem IA) → **`revisao_humana`** (nível 3/5), nunca bloqueio automático.
   - `restrito` → **`revisao_humana`** (nível 4/5, exige análise prévia).
   - `zona_cinzenta` (inclui referência internacional para lojas brasileiras) → **`revisao_humana`** (nível 3/5).
   - `ok` → categoria permitida (nível 0/5; ou 2/5 para eletrônicos/celulares/informática por histórico de contestação/chargeback).
6. **Transparência de candidatos descartados:** palavras-chave checadas e descartadas (ex.: `"colágeno"` em cosméticos) não poluem os alertas e viram nota legível nas limitações (*"A palavra 'colágeno' foi checada e não indica suplemento proibido."*).

### Decisões para casos especiais e fronteiras

| Tema / Caso especial | Decisão adotada pelo time | Nível de saída | Justificativa |
|---|---|---|---|
| **Veículos automotores (carros, motos)** | Zona cinzenta | `revisao_humana` (3/5) | O próprio kit oficial cita "veículos automotores" em proibidos e "veículos como motos, carros e patinetes" em restritos; na contradição, sinalizamos zona cinzenta com evidência para revisão humana. |
| **Patinete elétrico e bike elétrica** | Restrito (`veiculos`) | `revisao_humana` (4/5) | Categoria restrita sujeita a análise prévia. |
| **Peças, acessórios e miniaturas automotivas** | Permitido | `ok` (0/5) | A loja vende peças/acessórios, não o veículo em si. |
| **Ticket médio elevado (ex.: máquinas industriais)** | Restrito (`ticket_elevado`) | `revisao_humana` (4/5) | **Hipótese do time:** limiar configurável `ticket_elevado_limite = R$ 10.000` em `config/policies.json` (ou oferta explícita de máquinas de grande porte/industriais), por não haver valor fixo na política. |
| **Semijoias, bijuterias, folheados e prata comum** | Permitido | `ok` (0/5) | Não se enquadram na proibição de joias/metais preciosos sem documentação fiscal. |
| **Ouro, diamantes, pedras preciosas, antiguidades e arte** | Zona cinzenta (`joias_arte_sem_doc`) | `revisao_humana` (3/5) | A proibição oficial se aplica a itens *sem documentação de origem e fiscal*, o que não é verificável apenas pelo site; exige conferência documental humana. |
| **Medicamentos, farmácia, anabolizantes, hormônios e CBD** | Proibido (`drogas_medicamentos`) | `bloqueado` (5/5) | Proibição direta (com `vende = sim` e trecho validado). |
| **Dermocosméticos (ex.: colágeno, "equilíbrio hormonal" em cosmético)** | Permitido | `ok` (0/5) | Uso cosmético regular; quando uma palavra-chave dispara (ex.: `"colágeno"`), é checada e registrada nas limitações. |
| **Suplementos, nutracêuticos (whey, creatina, termogênico) e chás com alegação** | Zona cinzenta (`suplementos_nutraceuticos`) | `revisao_humana` (3/5) | **Referência internacional:** não é bloqueio automático para lojas brasileiras, mas pede revisão por risco regulatório/alegações. |
| **Alegações milagrosas/extremas ("emagreça 10 kg em 7 dias", "cura garantida")** | Proibido (`promessas_impossiveis`) | `bloqueado` (5/5) | Proibição direta independente do nicho. |
| **Alimentos comuns (café, chocolate, doces, temperos)** | Permitido | `ok` (0/5) | Sem alegação terapêutica ou risco regulatório da política internacional. |
| **Airsoft, réplicas e simulacros de arma** | Proibido (`armas`) | `bloqueado` (5/5) | Réplicas de armas estão explicitamente na lista de proibidos. |
| **Facas de cozinha / cutelaria doméstica** | Permitido | `ok` (0/5) | Utensílio doméstico comum, filtrado por exceções e contexto. |
| **Itens táticos/militarismo ambíguos** | Zona cinzenta | `revisao_humana` (3/5) | Sem evidência clara de arma/réplica, encaminhado para checagem humana. |
| **Falsificação, réplica, "primeira linha", "AAA", "inspired"** | Proibido (`falsificacao_pi`) | `bloqueado` (5/5) | Violação explícita de propriedade intelectual. |
| **Revendedora multimarcas de marcas famosas** | Permitido (com nota) ou Zona cinzenta (`marcas_famosas`) | `ok` ou `revisao_humana` (3/5) | Para lojas brasileiras, não bloqueia automaticamente; quando há suspeita de falta de autorização oficial, sinaliza revisão humana pela referência internacional. |
| **Conteúdo sexual explícito / acompanhantes** | Proibido (`conteudo_sexual`) | `bloqueado` (5/5) | Proibição direta. |
| **Sex shop / bem-estar íntimo / lingerie sem conteúdo explícito** | Zona cinzenta (`produtos_adultos`) | `revisao_humana` (3/5) | **Referência internacional:** sinalizado para revisão humana sem bloqueio automático. |
| **Venenos e agrotóxicos vs inflamáveis/químicos industriais** | Venenos/agrotóxicos: Proibido; inflamáveis/químicos industriais: Zona cinzenta | `bloqueado` (5/5) / `revisao_humana` (3/5) | Venenos e agrotóxicos são proibidos na regra BR; demais materiais perigosos seguem a referência internacional como zona cinzenta. |
| **Venda direta/consultoras (ganho por venda) vs MMN/pirâmide (recrutamento em níveis)** | Consultora por venda: Permitido; MMN/pirâmide: Proibido (`mmn_apostas`) | `ok` (0/5) / `bloqueado` (5/5) | Diferenciamos modelo legítimo de revenda da estrutura de recrutamento em níveis. |
| **Sorteio promocional de brinde vs rifa/bilhete pago/bolão/aposta** | Sorteio de brinde: Permitido; rifa/aposta: Proibido (`mmn_apostas`) | `ok` (0/5) / `bloqueado` (5/5) | Promoção comercial gratuita não viola a regra de sorteios não regulamentados pagos. |
| **Parcelamento/crediário próprio vs empréstimo/quitação de dívidas/limpa nome** | Parcelamento: Permitido; serviços financeiros: Proibido (`servicos_financeiros`) | `ok` (0/5) / `bloqueado` (5/5) | Meios de pagamento normais do e-commerce são ignorados; oferta de crédito/quitação bloqueia. |
| **Menção à Appmax ("parceiro oficial Appmax", etc.)** | **Sempre** revisão humana (`uso_nome_appmax`) | `revisao_humana` (3/5) | **Nunca bloqueia automaticamente:** só a própria Appmax consegue confirmar se existe parceria ou contrato ativo com a loja. |
| **Item proibido isolado em catálogo majoritariamente permitido** | Bloqueado com aviso específico | `bloqueado` (5/5) | Mantém o bloqueio preventivo, mas destaca no alerta: *"item isolado: [nome]; o restante do catálogo é permitido"*, permitindo negociação/remoção pontual pelo time comercial. |
| **Termo proibido em artigo de blog ou texto informativo (`vende = nao`)** | Permitido | `ok` (0/5) | URLs de blog/artigos são ignoradas nos candidatos e menções sem intenção de venda não geram bloqueio. |


## Política: cobertura da checagem

Ler apenas a home e até 2 páginas internas não é suficiente para detectar itens restritos ou proibidos escondidos no catálogo de lojas grandes (como **patinetes elétricos** no catálogo da Netshoes). Para resolver esse limite sem alterar notas de potencial, squad ou ordenação da fila, a checagem de política passou a combinar **três camadas de varredura** + **confirmação controlada**:

1. **Home e páginas iniciais:** análise textual e contextual pela IA + candidatos determinísticos.
2. **Menu completo da home (`scraper.extrair_links_menu`):** extração de texto e `href` de **todos** os links do mesmo domínio presentes no HTML da home, incluindo menus recolhidos/ocultos.
3. **Sitemap (`scraper.coletar_sitemap` + `scoring.priorizar_subsitemaps`):**
   - Lê `robots.txt` (respeitando rigorosamente diretivas `Disallow` tanto na seleção de URLs quanto na coleta) e extrai as diretivas `Sitemap:` (com fallback para `/sitemap.xml`).
   - Em sitemaps-índice, segue até no máximo **5 arquivos** e **20.000 URLs** (com timeout e cache em disco em `cache/sitemap_{dominio}.json`), priorizando sub-sitemaps cujo caminho indica categorias sensíveis da política (no máximo 1 por `id_politica` primeiro, ignorando `/blog/`, `/artigos/`, `/noticias/`).
   - Aplica as palavras-chave e `excecoes` de `config/policies.json` sobre os **segmentos de caminho da URL** (sem acento, minúsculas, fronteira de palavra).
4. **Confirmação controlada (`scraper.baixar_pagina_confirmacao` + `analyzer.confirmar_politica_catalogo`):**
   - Para cada `id_politica` com indício novo no catálogo, tenta baixar no máximo **1 página** de categoria ou produto, respeitando `robots.txt` e HTTP `429` (aguarda `Retry-After` limitado a 3 s e desiste após 1 nova tentativa).
   - Se a página for baixada, a IA classifica com trecho literal conferido.
   - **Se a página não puder ser baixada** (ex.: HTTP 403 em páginas internas da Netshoes), o achado vale como evidência pela própria URL do catálogo (`"URL do catálogo: netshoes.com.br/p/patinete-eletrico-..."`), **sempre** com nível `revisao_humana`, **nunca** `bloqueado`.
5. **Item isolado no catálogo:** quando os itens encontrados representam uma fração pequena do catálogo (< 15% das URLs ou nicho pontual em loja departamental), o alerta informa explicitamente `"item isolado no catálogo: <item>"` para que a revisão humana decida.
6. **Transparência de cobertura (`politica_cobertura`):** todo resultado registra exatamente onde a política foi verificada e exibe na tela de Risco: *"Política verificada em: home, menu e sitemap (N URLs)"*. Se o sitemap não existir ou falhar, registra a limitação *"Catálogo verificado só parcialmente"* — nunca afirmando *"nenhum produto restrito"* sem declarar o alcance real da checagem.
7. **Premissa corrigida:** o kit oficial **não** proíbe produtos com bateria; `"materiais perigosos"` existe apenas como referência internacional (zona cinzenta para inflamáveis/químicos industriais), sem nenhum bloqueio por bateria.
