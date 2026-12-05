# Raio-X 360 — Documentação da solução

Hackathon Appmax · TalentIA Lab · 05/12/2026

Legenda:
- **[EM ABERTO]** = o time precisa preencher (depende do código final ou do resultado do lote).
- **[CONFIRMAR]** = decisão planejada; conferir se o código implementou exatamente assim.

---

## 1. O problema

Recebemos 100 URLs de lojas virtuais brasileiras. Para cada uma, a solução precisa entender o negócio, medir potencial e risco, fazer uma análise 360 e colocar o parceiro numa fila ordenada, indicando o squad de CS.

Cada análise responde quatro perguntas, uma por área da Appmax:

| Lente | Pergunta | Gera |
|---|---|---|
| Comercial | Vale perseguir? | Nota de potencial |
| CS | Quem vai cuidar? | Squad justificado |
| Suporte | O que vai dar trabalho? | Pontos de atenção |
| Risco | Dá para confiar? | Alertas com a prova |

Mais dois desafios: fit com o portfólio Appmax e percepção dos usuários.

Entregas às 14h30: solução rodando (URL entra, raio-x sai, sem mexer no código), CSV das 100 URLs e pitch de 10 minutos com 3 URLs ao vivo.

## 2. Equipe e metodologia de trabalho

- **Metodologia:** Double Diamond em 5 horas.
  - Descobrir (9h30–10h00): leitura do kit e da política, 10 URLs abertas à mão, teste das fontes.
  - Definir (10h00–10h30): hipóteses, réguas de nota, regra de squad, contrato de saída.
  - Desenvolver (10h30–13h00): pipeline ponta a ponta às 11h, lote das 100, variações testadas, checkpoint com mentores às 13h.
  - Entregar (13h00–14h30): versão congelada, CSV final, limites escritos, pitch.
- **Por que Double Diamond:** o problema já vinha definido e a banca avalia o caminho; cada fase produz uma parte do que ela pede (hipóteses, critérios, testes, limites).
- **Divisão:** Integrante 1 = coleta; Integrante 2 = IA e regras; Hiel = interface, integração e testes.
- [EM ABERTO] Nomes dos integrantes.
- [EM ABERTO] O que realmente mudou no cronograma em relação ao plano.

## 3. Como rodar

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # preencher a chave da API de IA
streamlit run app.py        # interface: uma URL ou o CSV
python batch.py             # lote: data/urls.csv -> results/analises.csv
python pipeline.py <url>    # análise de uma URL no terminal (plano B da demo)
```

- [CONFIRMAR] Comandos e nomes de arquivo batem com o repositório final.
- [EM ABERTO] Provedor e modelo de IA usados (o kit cita OpenAI; a organização falou em Anthropic/Claude).
- [EM ABERTO] Tempo médio de análise por URL e tempo total do lote.

## 4. Arquitetura

Pipeline em seis etapas:

1. **Normalizar** a URL (domínio, tipo, limpeza).
2. **Coletar** até 3 páginas do site e fontes externas (CNPJ, domínio, Wayback, Procon-SP, Reclame Aqui, Consumidor.gov).
3. **Extrair sinais:** regras determinísticas no HTML (plataforma, CNPJ, pagamentos, preços, canais) + IA para interpretação (segmento, público, categoria), sempre com trecho citado.
4. **Validar citações:** trecho citado pela IA que não existe no texto coletado é descartado.
5. **Pontuar e rotear:** potencial, risco, squad, fit e suporte, pelas regras dos arquivos `config/*.json`.
6. **Fila e CSV:** ordenação e uma linha por id da planilha.

Princípio: **a IA extrai com citação; as regras em código decidem.** Assim cada nota é repetível e rastreável.

Módulos planejados: `scraper.py`, `analyzer.py`, `scoring.py`, `pipeline.py`, `app.py`, `batch.py`, `desafios.py`, `contract.py`, `config/` (policies, portfolio, squads, scoring), `prompts/extracao.md`.

- [CONFIRMAR] Lista final de módulos e o que cada um faz.
- [EM ABERTO] Diagrama ou print da arquitetura, se quiserem mostrar.

## 5. Tratamento de URLs sujas

Regras planejadas:

| Como a URL chega | Tratamento | Status |
|---|---|---|
| URL limpa | Usa o domínio registrável | ok |
| Maiúsculas, `?utm_source=` e outros rastreadores | Minúsculas, remove parâmetros de rastreamento, acrescenta https:// | ok |
| Página interna (`/produto/123`) | Analisa o domínio; a página interna vira evidência | ok |
| Perfil de rede social | Não coleta (login e termos de uso) | rede_social |
| Sem resposta em 10 s, DNS falha, erro 5xx | Registra o motivo exato | fora_do_ar |
| Mesmo domínio em outra linha | Aponta o id original e reaproveita a análise | duplicado |
| 403, captcha | Não contorna | bloqueado |
| Texto que não é URL, IP privado, localhost | Recusa | invalida |

- [CONFIRMAR] Quais parâmetros exatamente são removidos (só `utm_*` ou também `fbclid`, `gclid`, `ref` etc.).
- [CONFIRMAR] Como a deduplicação funciona: por domínio normalizado? `www.` e sem `www.` contam como o mesmo?
- [CONFIRMAR] O que acontece com subdomínios (`loja.marca.com.br`) e domínios fora do .br.
- [CONFIRMAR] Linktree, wa.me e encurtadores: tratados como rede social ou seguidos?
- [EM ABERTO] Resultado no lote: quantas URLs ficaram em cada status (ok, fora do ar, rede social, duplicado, bloqueado, inválida).
- [EM ABERTO] Exemplos reais de URLs sujas da planilha e como ficaram.

## 6. Fontes de dados

| Fonte | Para que | Acesso | Confiança | Se falhar |
|---|---|---|---|---|
| Site da loja | Catálogo, preços, pagamentos, plataforma, CNPJ, políticas, canais | GET com timeout de 10 s, até 3 páginas | Alta para fato; baixa para inferência | fora_do_ar / bloqueado |
| BrasilAPI CNPJ | Situação, porte, CNAE, abertura | `brasilapi.com.br/api/cnpj/v1/{cnpj}` | Alta | CNPJá aberta (reserva) |
| Registro.br RDAP | Idade do domínio | `rdap.registro.br/domain/{dominio}` | Alta | Wayback como estimativa |
| Wayback Machine | Desde quando o site existe | API CDX | Média | desconhecido |
| Procon-SP | Lista "Evite esses Sites" | Lista baixada uma vez e cruzada por domínio e CNPJ | Alta se houver match | Segue sem a lista |
| Reclame Aqui | Reputação e temas | Página pública | Média (viés negativo) | fonte_indisponivel |
| Consumidor.gov.br | Reclamações formais | Consulta pública | Alta, baixa cobertura | sem_resultado |
| Google Safe Browsing | Malware e phishing | Lookup API v4 (precisa de chave; só uso não comercial) | Alta se acusar | "não verificado" |

Regras: nada é contornado; ausência numa lista não prova confiança; fontes que divergem aparecem lado a lado.

Observado no caso real da Sallve:
- Reclame Aqui bloqueou o acesso automatizado (HTTP 403 / proteção anti-robô).
- Uma página de produto devolveu HTTP 429 (limite de requisições).
- RDAP indisponível; idade do site estimada pela Wayback (captura mais antiga em 2019-05).
- Safe Browsing não verificado por falta de chave.

- [EM ABERTO] Quais fontes funcionaram de fato no lote e com que frequência falharam.
- [EM ABERTO] Se a lista do Procon-SP foi baixada e quantos matches houve.

## 7. Extração de sinais e proteção contra invenção

- Sinais determinísticos (sem IA): plataforma por marcadores no HTML, CNPJ por regex com validação dos dígitos, meios de pagamento, parcelamento, preços, carrinho, links de WhatsApp e redes, políticas.
- IA: segmento, categorias, público-alvo, físico ou digital, categoria de risco, dúvidas esperadas. Temperatura 0, saída em JSON, trecho literal obrigatório.
- Conteúdo do site é tratado como dado, nunca como instrução (proteção contra prompt injection).
- Validação: o código confere se cada trecho citado existe no texto coletado; se não existir, o sinal é descartado e vira "desconhecido".
- Exemplo real (Sallve): a citação da IA para público-alvo foi descartada porque o trecho não existia no texto coletado.
- [EM ABERTO] Quantas citações foram descartadas no lote (indicador de quanto a validação protegeu).

## 8. Nota de potencial (Comercial)

Nota de 0 a 100 = soma de (nível ÷ 5 × peso) dos cinco critérios.

| Critério | Peso | O que é analisado |
|---|---|---|
| Maturidade do e-commerce | 25% | Plataforma, carrinho e checkout, meios de pagamento, políticas |
| Fit com o portfólio | 25% | Quantos produtos Appmax têm sinal correspondente no site |
| Porte e presença digital | 20% | Tamanho do catálogo, redes sociais, porte do CNPJ, lojas físicas |
| Oportunidades de melhoria | 20% | Lacunas que um produto Appmax resolve (sem Pix, sem cashback, venda por rede social sem link…) |
| Identificação empresarial | 10% | CNPJ no site, ativo, razão social igual à marca |

Por que esses pesos: maturidade e fit são o que mais liga a loja ao que a Appmax vende; porte pesa menos porque é estimado por sinais indiretos; oportunidades se sobrepõem em parte ao fit; identificação já pesa 20% no risco (evita contar duas vezes). Pesos são hipóteses do time.

- Sem dado = "desconhecido", não zero; a nota é normalizada pelos pesos com dado.
- Cobertura = pesos com dado ÷ pesos totais. Abaixo de 0,4, nota "inconclusiva".
- Confiança alta só com cobertura de 0,8 ou mais e pelo menos 2 fontes.
- [CONFIRMAR] Réguas de 0 a 5 implementadas como em `config/scoring.json`.
- [EM ABERTO] Distribuição das notas no lote (média, maior, menor).

## 9. Risco

Três níveis, sempre com prova:
- **Bloqueado:** categoria proibida pela política da Appmax com trecho que comprova. Sai da prospecção automática.
- **Revisão humana:** categoria restrita ou zona cinzenta (ingressos, ticket muito alto, veículos, suplementos).
- **OK:** categoria permitida; o risco vira nota de 0 a 100.

Nota de risco: política de produtos 35% · reputação 25% · transparência empresarial 20% · segurança 10% · atividade suspeita 10%.

Palavra-chave só gera candidato; o bloqueio exige trecho confirmado. Exemplo real (Sallve): a palavra "colágeno" apareceu como candidata a suplemento, mas a IA classificou o produto como permitido (cosmético).

Contradição do kit: veículos aparecem como proibidos e como restritos. Decisão: zona cinzenta, com evidência, para revisão humana.

- [EM ABERTO] Quantas lojas bloqueadas e em revisão no lote, com 1 exemplo de cada.

## 10. Squad de CS

Árvore de decisão; vence a primeira regra:
1. **Digital:** infoproduto, curso, assinatura ou clube como oferta principal.
2. **Enterprise:** 2 ou mais sinais entre plataforma robusta (VTEX, Magento), catálogo acima de 2.000, marketplace, porte CNPJ "Demais", presença nacional / lojas físicas.
3. **Growth:** 2 ou mais sinais entre plataforma profissional (Shopify, Nuvemshop, Tray), catálogo de 100 a 2.000, cartão + Pix + boleto, redes ativas, domínio com mais de 2 anos.
4. **Long tail:** nenhuma das anteriores; com pouca cobertura, provisório.

Faltou um sinal para o squad acima: "entre dois squads", com os dois motivos.

Roteamentos para a banca:
- **Exemplo 1 (real): Sallve → Enterprise.** Porte do CNPJ "Demais" (BrasilAPI) e presença em lojas físicas ("encontre uma loja", farmácias, quiosques). Também tem sinais de Growth: Shopify, 5 redes sociais, site no ar desde 2019.
- [EM ABERTO] Exemplo 2: outro lead real, de preferência um caso "entre dois squads".

## 11. Fila ordenada

1. Analisáveis antes de não analisáveis.
2. Bloqueados no fim dos analisáveis.
3. Quadrante: A (potencial ≥ 60 e risco < 40) → B (potencial ≥ 60 e risco ≥ 40) → C (potencial < 60 e risco < 40) → D.
4. Dentro do quadrante: potencial × (1 − risco ÷ 100) × fator de confiança (alta 1,0; média 0,9; baixa 0,75).
5. Empate: maior cobertura, depois menor id.

- [EM ABERTO] Top 5 da fila no lote.

## 12. Suporte (pontos de atenção)

Cada ponto é marcado como **Fato** (visto no site) ou **Hipótese** (inferido), com a prova. Cobre: integração (plataforma), volume aparente, canais de atendimento, parcelamento, prazo de entrega/dropshipping e dúvidas esperadas.

Exemplo real (Sallve):
- Fato: integração com Shopify.
- Fato: atendimento por WhatsApp e 5 redes sociais.
- Hipótese: pelo menos 26 produtos à venda.
- Hipótese: dúvidas sobre parcelamento em 6x, rastreio, trocas, regras de cupom e frete, escolha de rotina por tipo de pele, onde comprar com segurança.

## 13. Desafio 1 — Fit com o portfólio

Matriz sinal → produto (`config/portfolio.json`): cada sinal observado soma pontos para um ou mais produtos.

| Sinal | Produto |
|---|---|
| Pix em destaque ou com desconto | Recuperação de Pix |
| Carrinho e catálogo grande | Recuperação de carrinho abandonado |
| Cartão com parcelamento longo | Negados no cartão · Antecipação |
| Produto de recompra, sem programa de fidelidade | Store Credits (cashback) |
| Planos, clube ou curso | Assinaturas |
| Venda por WhatsApp ou Instagram | Checkout e link de pagamento |
| Eletrônicos ou ticket alto, aceita cartão | Antifraude · Recuperação de chargeback |
| Marketplace ou vários vendedores | Split |

Saídas: produtos em ordem de fit para cada lead e os 10 leads de maior fit para cada produto (página "Ranking de Compatibilidade por Produto" e CSV). Cada produto traz sua limitação (ex.: "não conhecemos a taxa de abandono real"). Compra Protegida fica fora do ranking porque os requisitos de elegibilidade não estão no kit.

Exemplo real (Sallve): Pagamentos (+4), Store Credits (+4: recompra, ticket médio, sem cashback), Antifraude (+2), Recuperação de carrinho (+2).

- [EM ABERTO] Top 3 leads de 2 ou 3 produtos no lote.

## 14. Desafio 2 — Percepção dos usuários

Abordagem em três camadas:
1. **Onde falam:** Reclame Aqui, Consumidor.gov.br e avaliações no próprio site. Só associa quando domínio ou CNPJ batem.
2. **Do que falam:** IA agrupa elogios e reclamações em temas, com citação; tendência = últimos 3 meses × 3 anteriores.
3. **Dá para confiar:** sinais de avaliação suspeita (texto repetido, picos no mesmo dia, só nota máxima) como indício para revisão, nunca como acusação.

Observado (Sallve): Reclame Aqui bloqueou a coleta automática (403); nenhuma reclamação finalizada no Consumidor.gov; o site exibe avaliações via Judge.me e selo do Reclame Aqui.

- [EM ABERTO] Retrato de percepção de pelo menos 1 lead com dados reais (temas, tendência, exemplos com link).
- [EM ABERTO] Decisão final sobre o Reclame Aqui: conferência manual registrada, ou reputação "desconhecida".

## 15. Saída e CSV

Uma linha por id da planilha, com: id, URL original e normalizada, status, motivo do erro, segmento, potencial, risco, cobertura, confiança, nível de risco, squad e justificativa, produtos ordenados, pontos de suporte, alertas, reputação, evidências, limitações, posição na fila, versão do prompt e data.

- [CONFIRMAR] Colunas finais do `results/analises.csv`.
- [EM ABERTO] Link ou caminho do CSV entregue.

## 16. Interface

Telas: Entrada (CSV ou URL), Análise (cards por squad), Tabela exportável (CSV/Excel), Fila com painel de detalhe, Ranking de Compatibilidade por Produto. Cada URL é clicável para conferência manual; cada nota leva à prova.

- [EM ABERTO] Prints da interface real.

## 17. Testes

Casos planejados (`tests/casos_dificeis.md`): URL limpa, com UTM, página interna, rede social, domínio inexistente, timeout, duplicada, texto inválido, 403, IA fora do ar, página com instruções maliciosas, categoria proibida, suplementos, loja sem CNPJ.

- [EM ABERTO] Quais casos passaram e quais falharam.
- [EM ABERTO] Resultado do teste com 3 URLs inéditas antes do pitch.

## 18. Testado e descartado

- [EM ABERTO] O que o time testou e trocou (pesos, prompts, fontes, regras), com o motivo.

## 19. Limites conhecidos

- Não vemos volume de vendas, abandono, recusa ou fraude reais: fit é hipótese de potencial.
- Sites com muito JavaScript podem esconder preços e catálogo (coleta sem navegador).
- Reclame Aqui bloqueia acesso automatizado; reputação pode ficar desconhecida.
- Sites podem limitar requisições (HTTP 429), deixando páginas sem coletar.
- RDAP pode falhar; a idade do site vira estimativa pela Wayback.
- Safe Browsing exige chave e é só para uso não comercial.
- Redes sociais não são coletadas.
- Lista de proibidos é exemplificativa; a classificação não substitui a análise da Appmax.
- Pesos calibrados com poucos exemplos.
- [EM ABERTO] Limites descobertos no lote.

## 20. Segurança

- Chaves só no `.env`, fora do Git; repositório privado.
- Conteúdo de sites tratado como dado (prompt injection).
- Só URLs públicas http/https; IP privado e localhost recusados.
- Nenhum bloqueio contornado (proxy, captcha, falso navegador).

## 21. Próximos passos

- Calibrar pesos com dados reais de conversão da Appmax.
- Navegador headless para sites que dependem de JavaScript.
- Acesso oficial a dados de reputação.
- Feedback do CS para ajustar a regra de squad.
- Reanalisar a fila ao longo do tempo para acompanhar mudança de risco.

## 22. Perguntas prováveis da banca

| Pergunta | Resposta curta |
|---|---|
| Por que não analisam redes sociais? | O kit trata rede social como formato possível e pede para não quebrar nem inventar. Exige login e os termos não permitem automação; a linha volta com status e motivo. |
| Por que esses pesos? | São hipóteses explícitas: maturidade e fit ligam a loja ao portfólio; identificação pesa pouco porque já conta no risco. Estão em arquivo de configuração e podem ser recalibrados. |
| Como garantem que a IA não inventa? | Ela só extrai com trecho citado; o código confere se o trecho existe e descarta o que não existe. |
| E quando falta dado? | Vira "desconhecido", não zero; a cobertura e a confiança mostram quanto foi medido. |
| Justifiquem dois roteamentos de squad. | Sallve → Enterprise (porte Demais + lojas físicas). [EM ABERTO: segundo exemplo] |
| O que acontece com URL suja ou fora do ar? | Normaliza ou devolve status com motivo; nenhuma linha some. |
| [EM ABERTO] Outras perguntas que surgirem no checkpoint com os mentores. | |
