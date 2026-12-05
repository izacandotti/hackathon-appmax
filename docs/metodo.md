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
