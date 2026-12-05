# Fontes de dados — Raio-X 360

Pesquisa feita em 05/12/2026. **Nenhum endpoint abaixo foi testado do ambiente onde este kit foi gerado**. O Integrante 1 deve validar cada um no computador do time nos primeiros minutos do Desenvolver e marcar a coluna "Testado".

Regras gerais (valem para todas as fontes):

- Toda informação usada em nota ou alerta guarda `{fonte, url, trecho, data_coleta}`.
- Fonte bloqueada, fora do ar ou sem resultado → registrar `fonte_indisponivel` ou `sem_resultado` com o motivo. **Nunca contornar bloqueio** (proxy, troca de User-Agent para fingir navegador, captcha) e nunca inventar.
- Ausência de registro não é prova de nada (ex.: não estar no Procon-SP não significa loja confiável).
- Quando duas fontes discordarem, mostrar as duas.
- Cache em disco por chave (URL normalizada, CNPJ ou domínio): cada fonte é consultada no máximo uma vez por lead.
- User-Agent identificável, por exemplo `RaioX360-Hackathon/1.0 (contato: email-do-time)`.

## Resumo

| Fonte | Para que serve | Acesso | Limites e termos | Confiança | Testado |
|---|---|---|---|---|---|
| Site da loja | Catálogo, preços, pagamentos, plataforma, CNPJ, políticas, canais | `GET` da URL normalizada, timeout 10 s, até 3 páginas (home, uma de produto, uma institucional) | Respeitar `robots.txt`; não fazer login; não submeter formulários | Alta para fato observado; baixa para inferência (porte, volume) | [x] |
| BrasilAPI CNPJ | Razão social, situação cadastral, porte, CNAE, abertura, capital social | `GET https://brasilapi.com.br/api/cnpj/v1/{cnpj}` (só dígitos), sem chave | Sem limite documentado: usar ~1 req/s e cache | Alta (espelho da base da Receita), pode estar defasada | [x] |
| CNPJá aberta (reserva) | Mesmo papel da BrasilAPI | `GET https://open.cnpja.com/office/{cnpj}`, sem chave | Responde `429` ao exceder o limite; reduzir ritmo | Alta | [x] |
| Registro.br (RDAP) | Data de registro do domínio .br, titular (quando público), status | `GET https://rdap.registro.br/domain/{dominio}` | Apenas domínios .br (`rdap.registro.br` retornou 403 neste ambiente → fallback automático para Wayback CDX); `https://rdap.org/domain/{dominio}` funciona para `.com` | Alta | [x] |
| Wayback Machine (CDX) | Desde quando o site existe na web; mudanças de ramo | `GET https://web.archive.org/cdx/search/cdx?url={dominio}&output=json&fl=timestamp&limit=1` (captura mais antiga) | Pode ser lento; usado como fallback de idade do domínio quando RDAP indisponível | Média | [x] |
| Procon-SP "Evite esses Sites" | Lista oficial de sites e perfis que não responderam ao Procon | Endpoint JSON público `https://sistemas.procon.sp.gov.br/evitesite/list/evitesite.php?action=list` (URL, razão social, CNPJ/CPF, situação) | Baixado **uma vez** e salvo em `cache/procon_evite.json`, cruzado por domínio e CNPJ | Alta quando há correspondência | [x] |
| Reclame Aqui | Reputação, nota geral, taxa de reclamações resolvidas, índice de resposta, voltaria a fazer negócio | Página pública `https://www.reclameaqui.com.br/empresa/{slug}/` + detecção de selo/link oficial no HTML da loja + conferência manual assistida na tela | **Sem API pública oficial**; bloqueia coleta automatizada (HTTP 403 / Cloudflare). Tentativa simples com circuit-breaker; nunca contornar bloqueio; link clicável e registro manual na interface | Alta quando disponível | [x] |
| Consumidor.gov.br (SENACON) | Taxa oficial de reclamações resolvidas (Índice de Solução %), satisfação com o atendimento (1–5), taxa de resposta (%) e prazo médio (dias) | `POST /pages/empresa/listarPorNome.json` + `GET /pages/empresa/{id}/aba/DIAS/periodo/180/perfil.json` (fallback histórico `TODAS/999`) | Portal público oficial do Ministério da Justiça; validação rigorosa anti-homônimos; cache em disco `cache/consumidor_{dominio}.json` | Alta (dados governamentais oficiais), maior cobertura em médio/grande porte | [x] |
| Google Safe Browsing | Sinalização de malware ou phishing | `POST https://safebrowsing.googleapis.com/v4/threatMatches:find?key=API_KEY` | Exige chave do Google Cloud e é **apenas para uso não comercial** (uso comercial = Web Risk API). Sem chave → registrar "não verificado" | Alta quando acusa | [ ] |
| Redes sociais (Instagram etc.) | — | Não coletar | Exigem login e têm termos restritivos | — | — |

## Detalhes por fonte

### Site da loja (Integrante 1)

Sinais que dá para extrair **sem IA** (determinísticos, mais baratos e repetíveis):

| Sinal | Como detectar |
|---|---|
| Plataforma | Marcadores no HTML: `cdn.shopify.com` / `Shopify.theme` (Shopify), `vtex` / `vteximg` (VTEX), `nuvemshop` / `tiendanube` (Nuvemshop), `tray.com.br` (Tray), `lojaintegrada` (Loja Integrada), `wp-content` + `woocommerce` (WooCommerce), `Magento` / `mage/` (Magento), `wix.com` (Wix) |
| CNPJ | Regex `\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}` no rodapé; validar dígitos verificadores antes de consultar a BrasilAPI |
| Meios de pagamento | Palavras e ícones: "pix", "boleto", "cartão", "parcele em até 12x", bandeiras |
| Carrinho/checkout | Links ou botões com "carrinho", "cart", "checkout", "comprar" |
| Canais | Links `wa.me`, `api.whatsapp.com`, `instagram.com`, `facebook.com`, `tiktok.com` |
| Políticas | Links para troca/devolução, privacidade, termos, prazo de entrega |
| Preços | Valores `R$ 1.234,56` no HTML: mínimo, mediana, máximo |

A IA entra depois, só para o que é interpretação (segmento, público, físico ou digital, categoria de risco), sempre devolvendo o trecho de onde tirou.

### BrasilAPI CNPJ (Integrante 1)

- Entrada: CNPJ só com dígitos, encontrado no site. Sem CNPJ no site → `cnpj: desconhecido` (isso já é um sinal de transparência, não um erro).
- Campos úteis na resposta: razão social, nome fantasia, situação cadastral, data de início de atividade, porte, CNAE principal, capital social, município/UF. Conferir os nomes exatos dos campos na primeira resposta real.
- Erro 404 = CNPJ não encontrado; erro de rede ou 5xx → tentar a CNPJá aberta.
- Identificar a empresa corretamente: comparar razão social ou nome fantasia com a marca do site antes de associar dados.

### Registro.br RDAP (Integrante 1)

- Usar o domínio registrável (ex.: `loja.com.br`, não `www.loja.com.br/produto`).
- Em `events`, o evento `registration` traz a data de criação → idade do domínio em meses.
- Domínio com menos de 6 meses é sinal de atenção para risco (hipótese, não prova).

### Procon-SP (Integrante 1)

- Baixar a lista no início do Desenvolver e salvar localmente. Se a página bloquear ou mudar de formato, registrar e seguir sem ela.
- Correspondência por domínio **ou** CNPJ = alerta de risco com link para a lista.

### Reclame Aqui (Integrante 2, para o Desafio 2)

- Sem API oficial. Fluxo sugerido: (1) achar o slug da empresa pelo nome fantasia; (2) uma requisição simples à página pública; (3) se vier conteúdo, extrair nota, índice de resposta, índice de solução e títulos recentes; (4) se vier bloqueio (403, captcha, página vazia), `fonte_indisponivel`.
- Homônimos são comuns: só associar se CNPJ ou domínio baterem.
- Avaliações repetitivas ou só positivas são **indícios para revisão**, nunca acusação.

## O que levar para o pitch

Para cada fonte: por que foi escolhida, quanto confiamos, o que acontece quando falha. Esta tabela já é esse slide.
