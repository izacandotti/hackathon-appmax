"""
scoring.py — notas, risco, squad, fit e fila do Raio-X 360.

TODA regra de negócio vem de config/*.json (pesos, réguas, palavras, limiares).
Aqui só está o "como aplicar" cada régua aos sinais observados.

Formato dos sinais (montado no pipeline.py):
    sinais = {"nome_do_sinal": {"valor": ..., "evidencias": [{fonte, url, trecho, data}]}}
Sinal ausente do dicionário = não observado / desconhecido.

Regra de ouro: critério sem dado = "desconhecido" (nível None), não zero.
"""

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlparse

PASTA_CONFIG = Path(__file__).resolve().parent.parent / "config"


@lru_cache(maxsize=None)
def config(nome):
    """Lê config/<nome>.json uma única vez."""
    with open(PASTA_CONFIG / f"{nome}.json", encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Atalhos para ler sinais
# ---------------------------------------------------------------------------

def V(s, nome, padrao=None):
    """Valor do sinal, ou `padrao` se não foi observado."""
    sinal = s.get(nome)
    return padrao if sinal is None else sinal.get("valor", padrao)


def E(s, *nomes):
    """Evidências somadas de um ou mais sinais."""
    ev = []
    for nome in nomes:
        ev += (s.get(nome) or {}).get("evidencias", [])
    return ev


def texto_suficiente(s):
    """Só dá para usar a AUSÊNCIA de um sinal se o site mostrou texto suficiente."""
    return V(s, "_tamanho_texto", 0) >= config("scoring")["limiares"]["texto_minimo_para_ausencia"]


def criterio(nivel, motivo, evidencias=()):
    """Resultado padrão de um critério. nivel=None significa desconhecido."""
    return {"nivel": nivel, "motivo": motivo, "evidencias": list(evidencias)[:4]}


def _sem_acentos_1para1(texto):
    """Remove acentos preservando 1 caractere por caractere (mantém índices do texto original)."""
    saida = []
    for ch in texto or "":
        decomp = unicodedata.normalize("NFKD", ch)
        base = next((c for c in decomp if not unicodedata.combining(c)), ch)
        saida.append(base.lower())
    return "".join(saida)


def _contem_algum(texto, palavras):
    norm = _sem_acentos_1para1(texto)
    return [p for p in palavras
            if re.search(rf"(?<!\w){re.escape(_sem_acentos_1para1(p.strip()))}(?!\w)", norm)]


def texto_categorias(s):
    """Texto com segmento + categorias (+ título/descrição) para buscar palavras de categoria."""
    partes = [V(s, "segmento", ""), " ".join(V(s, "categorias", []) or []),
              V(s, "titulo", ""), V(s, "meta_descricao", "")]
    return " ".join(str(p) for p in partes if p)


# ---------------------------------------------------------------------------
# Sinais derivados (usados no fit, no squad e nas réguas)
# ---------------------------------------------------------------------------

def sinais_derivados(s):
    """
    Converte sinais observados nos sinais booleanos do portfolio.json.
    Devolve {nome: [evidências]} só para os sinais VERDADEIROS (com evidência).
    """
    lim = config("portfolio")["limiares"]
    produtos = {p["id"]: p for p in config("portfolio")["produtos"]}
    meios = V(s, "meios_pagamento", []) or []
    precos = V(s, "precos") or {}
    mediana = precos.get("mediana")
    catalogo = (V(s, "tamanho_catalogo") or {}).get("valor")
    texto_cat = texto_categorias(s)
    d = {}

    def marca(nome, condicao, evidencias):
        if condicao and evidencias:
            d[nome] = list(evidencias)[:3]

    marca("vende_online", V(s, "tem_carrinho") or meios, E(s, "tem_carrinho", "meios_pagamento"))
    marca("plataforma_integravel", V(s, "plataforma"), E(s, "plataforma"))
    marca("aceita_cartao", "cartao" in meios, [e for e in E(s, "meios_pagamento") if re.search(r"cart|visa|master|elo|amex|hiper", e["trecho"], re.I)] or E(s, "meios_pagamento"))
    marca("aceita_pix", "pix" in meios, [e for e in E(s, "meios_pagamento") if "pix" in e["trecho"].lower()] or E(s, "meios_pagamento"))
    marca("desconto_pix", V(s, "desconto_pix"), E(s, "desconto_pix"))
    marca("tem_carrinho", V(s, "tem_carrinho"), E(s, "tem_carrinho"))
    marca("parcelamento_longo", (V(s, "parcelamento_max") or 0) >= lim["parcelamento_longo_min"], E(s, "parcelamento_max"))
    marca("ticket_alto", mediana is not None and mediana >= lim["ticket_alto_mediana"], E(s, "precos"))
    marca("ticket_baixo_medio", mediana is not None and mediana < lim["ticket_baixo_medio_mediana_max"], E(s, "precos"))
    marca("catalogo_grande", catalogo is not None and catalogo >= lim["catalogo_grande_min"], E(s, "tamanho_catalogo"))

    visadas = _contem_algum(texto_cat, produtos["antifraude"]["categorias_visadas"])
    marca("categoria_visada_fraude", visadas, E(s, "segmento", "categorias", "titulo", "meta_descricao"))
    recompra = _contem_algum(texto_cat, produtos["store_credits"]["categorias_recompra"])
    marca("produto_recompra", recompra, E(s, "segmento", "categorias", "titulo", "meta_descricao"))
    marca("sem_programa_fidelidade", not V(s, "fidelidade_cashback") and texto_suficiente(s),
          [{"fonte": "site", "url": (E(s, "https") or [{}])[0].get("url", ""), "trecho": "nenhuma menção a cashback/fidelidade no texto coletado", "data": (E(s, "https") or [{}])[0].get("data", "")}])
    marca("tem_planos_ou_clube", V(s, "planos_clube"), E(s, "planos_clube"))
    fd = V(s, "fisico_digital")
    marca("produto_digital", fd in ("digital", "misto"), E(s, "fisico_digital"))
    marca("produto_fisico_entregue", fd in ("fisico", "misto") or (V(s, "politicas") or {}).get("entrega"),
          E(s, "fisico_digital") or E(s, "politicas"))
    dias = _dias_entrega(V(s, "prazo_entrega"))
    marca("prazo_entrega_longo", (dias and dias >= lim["prazo_entrega_longo_dias"]) or V(s, "dropshipping"),
          E(s, "prazo_entrega", "dropshipping"))
    # Link de WhatsApp sozinho é canal de atendimento; só conta como venda se a IA
    # confirmou com trecho, ou se há WhatsApp e nenhum carrinho.
    marca("vende_whatsapp_redes", V(s, "vende_redes") or (V(s, "whatsapp") and not V(s, "tem_carrinho")),
          E(s, "vende_redes", "whatsapp"))
    marca("venda_consultiva", V(s, "venda_consultiva"), E(s, "venda_consultiva"))
    marca("checkout_terceiro", V(s, "checkout_terceiro"), E(s, "checkout_terceiro"))
    marca("marketplace_multivendedor", V(s, "marketplace"), E(s, "marketplace"))
    marca("afiliados_ou_parceiros", V(s, "afiliados"), E(s, "afiliados"))
    idade = V(s, "idade_dominio_meses")
    marca("loja_nova_ou_pouco_conhecida", idade is not None and idade < lim["loja_nova_meses"], E(s, "idade_dominio_meses"))
    return d


def _dias_entrega(texto):
    """'até 20 dias úteis' -> 20. Pega o maior número seguido de 'dia'."""
    numeros = [int(n) for n in re.findall(r"(\d{1,3})\s*dias?", str(texto or ""), re.I)]
    return max(numeros) if numeros else None


# ---------------------------------------------------------------------------
# Fit de portfólio (Desafio 1)
# ---------------------------------------------------------------------------

def fit_portfolio(s, derivados=None):
    """
    Soma os pontos de cada produto conforme portfolio.json.
    Devolve lista ordenada [{produto, id, pontos, sinais, limitacao}],
    empate = ordem do arquivo. 'sinais' lista "sinal: trecho (url)".
    """
    derivados = derivados if derivados is not None else sinais_derivados(s)
    saida = []
    for ordem, prod in enumerate(config("portfolio")["produtos"]):
        pontos, sinais_txt = 0, []
        for sinal, peso in prod["sinais"].items():
            if sinal in derivados:
                pontos += peso
                ev = derivados[sinal][0]
                sinais_txt.append(f"{sinal} (+{peso}): \"{ev['trecho'][:90]}\" [{ev['fonte']}: {ev['url']}]")
        saida.append({"produto": prod["nome"], "id": prod["id"], "pontos": pontos,
                      "sinais": sinais_txt, "limitacao": prod["limitacao"], "_ordem": ordem})
    saida.sort(key=lambda p: (-p["pontos"], p["_ordem"]))
    for p in saida:
        p.pop("_ordem")
    return [p for p in saida if p["pontos"] > 0]


# ---------------------------------------------------------------------------
# Política de produtos (proibido / restrito / zona cinzenta / ref. internacional)
# ---------------------------------------------------------------------------

_ROTAS_IGNORADAS_POLITICA = (
    "/blog", "/artigo", "/artigos", "/post/", "/posts/", "/noticias",
    "/materias", "/guia/", "/dicas/", "/como-tomar", "/como-usar",
    "/politica-de-privacidade", "/privacidade", "/termos-de-uso", "/termos", "/lgpd",
)

_ROTULOS_CURTOS_POLITICA = {
    "drogas_medicamentos": "medicamento ou substância controlada",
    "armas": "arma ou item bélico",
    "falsificacao_pi": "réplica ou falsificação",
    "conteudo_sexual": "conteúdo sexual explícito",
    "odio_violencia": "conteúdo de ódio ou violência",
    "joias_arte_sem_doc": "joias ou arte sem documentação",
    "partes_corpo_transgenicos": "item proibido de origem animal/transgênico",
    "dados_fraude": "venda de dados ou fraude",
    "veiculos_automotores": "veículo automotor",
    "veiculos_contradicao": "veículo automotor",
    "mmn_apostas": "pirâmide, aposta ou rifa",
    "servicos_financeiros": "serviço financeiro restrito",
    "promessas_impossiveis": "promessa impossível",
    "uso_nome_appmax": "uso indevido do nome Appmax",
    "ticket_elevado": "ticket elevado",
    "ingressos": "venda de ingressos",
    "veiculos": "veículo elétrico",
    "itens_taticos": "item tático ambíguo",
    "suplementos_nutraceuticos": "suplemento",
    "produtos_adultos": "produto adulto",
    "marcas_famosas": "marca famosa sem autorização",
    "materiais_perigosos": "material perigoso",
}


def _eh_url_ignorada_politica(url):
    """Ignora URLs de blog, artigos educativos e páginas puramente jurídicas nos candidatos."""
    u = str(url or "").lower()
    return any(rota in u for rota in _ROTAS_IGNORADAS_POLITICA)


def _limpar_texto_politica(texto):
    """Remove trechos típicos de rodapé jurídico repetitivo antes da busca por palavra-chave."""
    t = str(texto or "")
    t = re.sub(r"todos os direitos reservados[^.\n]{0,120}", " ", t, flags=re.I)
    return t


def _todos_grupos_politica():
    """Retorna lista de (nivel_efetivo, grupo_dict, eh_ref_internacional) de config/policies.json."""
    pol = config("policies")
    grupos = []
    for g in pol.get("proibidos", []):
        grupos.append(("proibido", g, False))
    for g in pol.get("restritos", []):
        grupos.append(("restrito", g, False))
    for g in pol.get("zona_cinzenta", []):
        grupos.append(("zona_cinzenta", g, False))
    for g in pol.get("referencia_internacional", []):
        grupos.append((g.get("nivel", "zona_cinzenta"), g, True))
    return grupos


def _mapa_regras_politica():
    """Mapeia id_politica -> (nivel, grupo, eh_ref_internacional)."""
    return {g["id"]: (niv, g, ref_int) for niv, g, ref_int in _todos_grupos_politica()}


def _contexto_tem_excecao(norm_texto, inicio, fim, excecoes):
    """True se alguma expressão de exceção aparecer na janela de ±100 chars ao redor da ocorrência."""
    if not excecoes:
        return False
    janela = norm_texto[max(0, inicio - 100): fim + 100]
    for exc in excecoes:
        e_norm = _sem_acentos_1para1(exc.strip())
        if not e_norm:
            continue
        if re.search(rf"(?<!\w){re.escape(e_norm)}(?!\w)", janela):
            return True
    return False


def _url_curta_catalogo(url):
    """'https://www.netshoes.com.br/p/patinete-eletrico-...' -> 'netshoes.com.br/p/patinete-eletrico-...'"""
    u = str(url or "").strip()
    u = re.sub(r"^https?://", "", u, flags=re.I)
    u = re.sub(r"^www\.", "", u, flags=re.I)
    return u[:160]


def extrair_segmentos_url(url):
    """
    Extrai os segmentos de caminho (e termos de busca em query como q= ou tipo-de-produto=)
    de uma URL, sem acento e em minúsculas, separados por espaço para busca por fronteira.
    """
    partes = urlparse(str(url or "").strip())
    caminho = unquote(partes.path or "")
    pedacos = [seg for seg in caminho.split("/") if seg]
    if partes.query:
        for k, v in parse_qsl(partes.query, keep_blank_values=False):
            if k.lower() in ("q", "busca", "search", "categoria", "category", "tipo-de-produto", "departamento"):
                pedacos.append(unquote(v))
    texto_bruto = " / ".join(pedacos)
    texto_norm = _sem_acentos_1para1(texto_bruto)
    texto_tokens = re.sub(r"[-_+./?&=%]+", " ", texto_norm)
    texto_tokens = re.sub(r"\s+", " ", texto_tokens).strip()
    return texto_bruto, texto_tokens


def buscar_politica_em_url(url, texto_link=""):
    """
    Procura palavras de config/policies.json (respeitando excecoes) nos segmentos de caminho
    da URL (e opcionalmente no texto de um link de menu), sem acento e em minúsculas.
    Retorna lista de achados ordenados por especificidade (frases maiores primeiro).
    """
    if _eh_url_ignorada_politica(url):
        return []
    _, seg_tokens = extrair_segmentos_url(url)
    txt_norm = _sem_acentos_1para1(texto_link or "")
    txt_tokens = re.sub(r"[^a-z0-9]+", " ", txt_norm).strip()
    combinado = f"{seg_tokens} {txt_tokens}".strip()
    if not combinado:
        return []

    achados = []
    for nivel, grupo, eh_ref_int in _todos_grupos_politica():
        excecoes = grupo.get("excecoes") or []
        if any(
            re.search(rf"(?<!\w){re.escape(_sem_acentos_1para1(exc.strip()))}(?!\w)", combinado)
            for exc in excecoes if exc and exc.strip()
        ):
            continue
        melhor = None
        for palavra in grupo.get("palavras", []):
            p = palavra.strip()
            if not p:
                continue
            p_norm = _sem_acentos_1para1(p)
            p_tokens = re.sub(r"[^a-z0-9]+", " ", p_norm).strip()
            if not p_tokens:
                continue
            if re.search(rf"(?<!\w){re.escape(p_tokens)}(?!\w)", combinado):
                esp = len(p_tokens.split())
                if melhor is None or esp > melhor["especificidade"]:
                    melhor = {
                        "nivel": nivel,
                        "id": grupo["id"],
                        "palavra": p,
                        "url": url,
                        "descricao": grupo.get("descricao", ""),
                        "referencia_internacional": eh_ref_int,
                        "especificidade": esp,
                    }
        if melhor:
            achados.append(melhor)
    return achados


def priorizar_subsitemaps(urls_subsitemaps, max_arquivos=5):
    """
    Dado um sitemap-índice com muitos arquivos, seleciona até `max_arquivos` (5),
    priorizando sub-sitemaps cujo caminho já indica categoria da política
    (no máximo 1 por id_politica primeiro: restrito/proibido/zona_cinzenta) e
    completando com sub-sitemaps gerais de catálogo (ignorando blog/artigos).
    """
    validos = [u for u in (urls_subsitemaps or []) if not _eh_url_ignorada_politica(u)]
    if len(validos) <= max_arquivos:
        return validos

    prio_ordem = {"restrito": 0, "proibido": 1, "zona_cinzenta": 2}
    por_id = {}
    gerais = []
    for u in validos:
        hits = buscar_politica_em_url(u)
        if hits:
            hits.sort(key=lambda h: (prio_ordem.get(h["nivel"], 3), -h["especificidade"]))
            h0 = hits[0]
            if h0["id"] not in por_id:
                por_id[h0["id"]] = (prio_ordem.get(h0["nivel"], 3), u)
            else:
                gerais.append(u)
        else:
            gerais.append(u)

    selecionados = [u for _, u in sorted(por_id.values(), key=lambda x: x[0])][:max_arquivos]
    if len(selecionados) < max_arquivos:
        for u in gerais:
            if u not in selecionados:
                selecionados.append(u)
                if len(selecionados) >= max_arquivos:
                    break
    return selecionados


def candidatos_catalogo_politica(links_menu, urls_sitemap, total_urls_catalogo=None, total_sub_sitemaps=0):
    """
    Varre todos os links da home/menu e URLs do sitemap contra config/policies.json.
    Agrupa por id_politica, escolhe a URL mais específica de cada indício e calcula
    se trata de 'item isolado no catálogo' (fração pequena do catálogo).
    Devolve dict {id_politica: {...}}.
    """
    agregado = {}

    def _registrar(url, texto_link, origem):
        hits = buscar_politica_em_url(url, texto_link=texto_link)
        for h in hits:
            rid = h["id"]
            # Pontuação de representatividade da URL escolhida para evidência/confirmação:
            # prefere termo mais específico (ex. 'patinete elétrico' > 'patinete'), sitemap e URL sem query de busca
            tem_query = "?" in str(url)
            eh_produto_ou_cat = 1 if not tem_query else 0
            eh_sitemap = 1 if origem == "sitemap" else 0
            score_url = (h["especificidade"], eh_produto_ou_cat, eh_sitemap)

            atual = agregado.get(rid)
            if atual is None:
                agregado[rid] = {
                    "id": rid,
                    "nivel": h["nivel"],
                    "palavra": h["palavra"],
                    "url": url,
                    "origem": origem,
                    "texto_link": texto_link or "",
                    "descricao": h["descricao"],
                    "referencia_internacional": h["referencia_internacional"],
                    "urls_match": {url},
                    "origens": {origem},
                    "_score_url": score_url,
                }
            else:
                atual["urls_match"].add(url)
                atual["origens"].add(origem)
                if score_url > atual["_score_url"]:
                    atual.update(
                        palavra=h["palavra"],
                        url=url,
                        origem=origem,
                        texto_link=texto_link or "",
                        _score_url=score_url,
                    )

    for link in (links_menu or []):
        href = link.get("href") if isinstance(link, dict) else str(link)
        txt = link.get("texto", "") if isinstance(link, dict) else ""
        if href:
            _registrar(href, txt, "menu")

    for u in (urls_sitemap or []):
        if u:
            _registrar(u, "", "sitemap")

    total_base = total_urls_catalogo if total_urls_catalogo is not None else max(len(urls_sitemap or []), len(links_menu or []), 1)
    resultado = {}
    for rid, item in agregado.items():
        qtd = len(item["urls_match"])
        fracao = round(qtd / max(total_base, 1), 4)
        # Item isolado: fração pequena do catálogo (< 15% quando há catálogo relevante,
        # ou loja departamental com >= 10 sub-sitemaps onde o item é nicho pontual).
        eh_isolado = bool((total_base >= 20 and fracao < 0.15) or (total_sub_sitemaps >= 10 and fracao < 0.35))
        url_curta = _url_curta_catalogo(item["url"])
        resultado[rid] = {
            "id": rid,
            "nivel": item["nivel"],
            "palavra": item["palavra"],
            "url": item["url"],
            "origem": item["origem"],
            "origens": sorted(item["origens"]),
            "texto_link": item["texto_link"],
            "descricao": item["descricao"],
            "referencia_internacional": item["referencia_internacional"],
            "qtd_urls_match": qtd,
            "total_urls_base": total_base,
            "fracao_catalogo": fracao,
            "eh_item_isolado": eh_isolado,
            "trecho_catalogo": f"URL do catálogo: {url_curta}",
        }
    return resultado


def _fmt_int_br(n):
    return f"{int(n):,}".replace(",", ".")


def montar_cobertura_politica(num_paginas_home=1, num_links_menu=0, info_sitemap=None):
    """
    Monta o objeto padronizado `politica_cobertura` com texto em linguagem natural
    informando exatamente onde a política foi verificada (home, menu e sitemap com N URLs).
    """
    sm = info_sitemap or {}
    sm_ok = bool(sm.get("ok"))
    sm_urls = int(sm.get("urls_count") if "urls_count" in sm else len(sm.get("urls") or []))
    sm_arqs = int(sm.get("arquivos_lidos") or 0)
    sm_subs = int(sm.get("total_sub_sitemaps") or 0)
    sm_motivo = str(sm.get("motivo") or "")

    fontes = ["home"]
    if num_links_menu > 0:
        fontes.append("menu")
    if sm_ok and sm_urls > 0:
        fontes.append("sitemap")

    parcial = not (sm_ok and sm_urls > 0)
    if sm_ok and sm_urls > 0:
        partes_txt = "home, menu e sitemap" if num_links_menu > 0 else "home e sitemap"
        texto = f"Política verificada em: {partes_txt} ({_fmt_int_br(sm_urls)} URLs)"
        resumo_curto = f"{partes_txt} ({_fmt_int_br(sm_urls)} URLs)"
    else:
        partes_txt = "home e menu" if num_links_menu > 0 else "home"
        texto = f"Política verificada em: {partes_txt} (catálogo verificado só parcialmente)"
        resumo_curto = f"{partes_txt} — catálogo verificado só parcialmente"

    return {
        "fontes": fontes,
        "home_paginas": int(num_paginas_home or 0),
        "menu_links": int(num_links_menu or 0),
        "sitemap_status": "ok" if (sm_ok and sm_urls > 0) else "indisponivel",
        "sitemap_arquivos": sm_arqs,
        "sitemap_total_sub_sitemaps": sm_subs,
        "sitemap_urls": sm_urls,
        "parcial": parcial,
        "motivo_sitemap": sm_motivo,
        "texto": texto,
        "resumo_curto": resumo_curto,
    }


def candidatos_politica(paginas_texto):
    """
    Etapas 1 e 2 do fluxo de política:
    - Regex com fronteira de palavra (\\b), sem acento e em minúsculas;
    - Ignora páginas de blog/artigo/jurídico e rodapé jurídico;
    - Descarta ocorrências cujo contexto contenha uma exceção cadastrada em policies.json.
    A palavra-chave SOZINHA nunca bloqueia; só gera candidatos.
    Devolve [{nivel, id, palavra, url, trecho, descricao, referencia_internacional}].
    """
    grupos = _todos_grupos_politica()
    paginas_validas = []
    for url, texto in paginas_texto:
        if _eh_url_ignorada_politica(url):
            continue
        limpo = _limpar_texto_politica(texto)
        paginas_validas.append((url, limpo, _sem_acentos_1para1(limpo)))

    achados = []
    vistos = set()
    for nivel, grupo, eh_ref_int in grupos:
        excecoes = grupo.get("excecoes") or []
        for palavra in grupo.get("palavras", []):
            p = palavra.strip()
            if not p:
                continue
            regex = re.compile(rf"(?<!\w){re.escape(_sem_acentos_1para1(p))}(?!\w)")
            encontrou_palavra = False
            for url, texto, norm in paginas_validas:
                for m in regex.finditer(norm):
                    if _contexto_tem_excecao(norm, m.start(), m.end(), excecoes):
                        continue
                    trecho = re.sub(r"\s+", " ", texto[max(0, m.start() - 60): m.end() + 60]).strip()
                    chave = (grupo["id"], p.lower())
                    if chave not in vistos:
                        vistos.add(chave)
                        achados.append({
                            "nivel": nivel,
                            "id": grupo["id"],
                            "palavra": p,
                            "url": url,
                            "trecho": trecho,
                            "descricao": grupo.get("descricao", ""),
                            "referencia_internacional": eh_ref_int,
                        })
                    encontrou_palavra = True
                    break
                if encontrou_palavra:
                    break
    return achados


def _limite_ticket_elevado():
    """Lê ticket_elevado_limite do policies.json (hipótese do time: R$ 10.000)."""
    pol = config("policies")
    if isinstance(pol.get("ticket_elevado_limite"), (int, float)):
        return float(pol["ticket_elevado_limite"])
    for g in pol.get("restritos", []):
        if g["id"] == "ticket_elevado":
            m = re.search(r"R\$\s*([\d.]+)", g.get("regra", ""))
            if m:
                return float(m.group(1).replace(".", ""))
    return 10000.0


def avaliar_politica(s, paginas_texto, achados_catalogo=None, politica_cobertura=None):
    """
    Fluxo completo de política de produtos Appmax:
    1. Candidatos por palavra-chave (com fronteira \\b, sem acento, ignorando blog/rodapé).
    2. Exclusão de falsos positivos conhecidos (excecoes do policies.json).
    3. Classificação validada pela IA (categoria_risco + vende + item_isolado + trecho literal).
    4. Achados da varredura de catálogo (menu + sitemap + confirmação de até 1 página por id):
       - Página baixada + IA com trecho literal -> classifica (pode bloquear se proibido+vende=sim).
       - Sem página baixada -> evidência pela própria URL do catálogo, SEMPRE revisao_humana, nunca bloqueado.
       - Fração pequena do catálogo -> alerta destaca "item isolado no catálogo: <item>".
    5. Se houver mais de um achado, vale o mais grave (bloqueado > restrito > zona_cinzenta > ok).
    6. Candidatos descartados pela IA viram limitação legível; sitemap ausente gera limitação de cobertura parcial.
    Devolve {nivel_risco, criterio, alertas, candidatos, observacoes, politica_achados,
             politica_evidencias, politica_cobertura}.
    """
    candidatos = candidatos_politica(paginas_texto)
    regras_mapa = _mapa_regras_politica()

    cat = V(s, "categoria_risco") or {}
    cat_valor = str(cat.get("valor") or "").strip().lower() if isinstance(cat, dict) else ""
    cat_id = str(cat.get("id_politica") or "").strip() if isinstance(cat, dict) and cat.get("id_politica") else None
    vende_raw = str(cat.get("vende") or "sim").strip().lower() if isinstance(cat, dict) else "sim"
    vende = "nao" if vende_raw in ("nao", "não", "false", "no") else ("incerto" if vende_raw in ("incerto", "duvida", "dúvida", "desconhecido") else "sim")
    item_isolado = str(cat.get("item_isolado") or "").strip() if isinstance(cat, dict) and cat.get("item_isolado") else ""
    ev_cat = E(s, "categoria_risco")

    achados = []  # [{nivel_risco, nivel_criterio, id, frase, ev}]
    obs = []

    def add_achado(nivel_risco, nivel_criterio, regra_id, frase, ev):
        achados.append({
            "nivel_risco": nivel_risco,
            "nivel_criterio": nivel_criterio,
            "id": regra_id or "politica",
            "frase": frase,
            "ev": ev or {"fonte": "site", "url": "", "trecho": ""},
        })

    def _desc_regra(rid):
        if rid and rid in regras_mapa:
            return regras_mapa[rid][1].get("descricao", rid)
        return _ROTULOS_CURTOS_POLITICA.get(rid or "", "item da política")

    # 3 e 4. Avaliar classificação validada pela IA (exige ev_cat literal)
    if cat_valor in ("proibido", "restrito", "zona_cinzenta") and ev_cat:
        ev0 = ev_cat[0]
        regra_info = regras_mapa.get(cat_id) if cat_id else None
        eh_ref_int = bool(regra_info and regra_info[2])
        regra_dict = regra_info[1] if regra_info else {}
        desc = _desc_regra(cat_id)

        if vende == "nao":
            # Loja apenas cita o tema (ex.: artigo de blog contra anabolizantes), não vende.
            obs.append(f"Menção relacionada a '{_ROTULOS_CURTOS_POLITICA.get(cat_id or '', 'item sensível')}' encontrada, mas a loja não vende este item.")
        elif cat_id == "uso_nome_appmax" or regra_dict.get("nunca_bloquear_auto"):
            add_achado(
                "revisao_humana", 3, "uso_nome_appmax",
                "Revisão humana: uso do nome Appmax — confirmar se a parceria existe.",
                ev0,
            )
        elif cat_id in ("veiculos_automotores", "veiculos_contradicao") or regra_dict.get("tratar_como_zona_cinzenta_contradicao"):
            add_achado(
                "revisao_humana", 3, cat_id or "veiculos_automotores",
                "Revisão humana: vende veículos automotores (o kit lista veículos como proibidos e como restritos; tratado como zona cinzenta).",
                ev0,
            )
        elif cat_id == "joias_arte_sem_doc" or regra_dict.get("tratar_como_zona_cinzenta_por_doc"):
            add_achado(
                "revisao_humana", 3, "joias_arte_sem_doc",
                "Revisão humana: joias, pedras preciosas ou arte; não dá para verificar a documentação de origem e fiscal pelo site.",
                ev0,
            )
        elif eh_ref_int:
            desc_limpa = re.sub(r"\s*\(referência internacional[^)]*\)", "", desc, flags=re.I).strip()
            add_achado(
                "revisao_humana", 3, cat_id,
                f"Revisão humana: {desc_limpa} (referência internacional; para lojas brasileiras, tratado como zona cinzenta).",
                ev0,
            )
        elif cat_valor == "proibido":
            if vende == "incerto":
                add_achado(
                    "revisao_humana", 3, cat_id or "proibido_incerto",
                    f"Revisão humana: possível item proibido ({desc}), mas o site não permite confirmar se a loja vende.",
                    ev0,
                )
            elif item_isolado:
                add_achado(
                    "bloqueado", 5, cat_id or "proibido",
                    f"Bloqueado: item isolado: {item_isolado}; o restante do catálogo é permitido (política: {desc}).",
                    ev0,
                )
            else:
                add_achado(
                    "bloqueado", 5, cat_id or "proibido",
                    f"Bloqueado: vende item proibido (política: {desc}).",
                    ev0,
                )
        elif cat_valor == "restrito":
            add_achado(
                "revisao_humana", 4, cat_id or "restrito",
                f"Revisão humana: categoria restrita ({desc}) — só com análise prévia.",
                ev0,
            )
        else:  # zona_cinzenta
            add_achado(
                "revisao_humana", 3, cat_id or "zona_cinzenta",
                f"Revisão humana: zona cinzenta ({desc}) — conferir manualmente.",
                ev0,
            )

    elif cat_valor == "permitido" and ev_cat:
        # Registra candidatos descartados pela IA em linguagem legível, sem afetar a nota
        for c in candidatos[:6]:
            if c["id"] == "uso_nome_appmax":
                continue  # Appmax tem checagem própria abaixo
            rot_curto = _ROTULOS_CURTOS_POLITICA.get(c["id"], "item da política")
            obs.append(f"A palavra '{c['palavra']}' foi checada e não indica {rot_curto} proibido.")

    else:
        # Sem classificação válida da IA: palavras-chave NUNCA bloqueiam -> no máximo revisao_humana
        for c in candidatos[:5]:
            ev_c = {"fonte": "site", "url": c["url"], "trecho": c["trecho"], "data": ""}
            if c["id"] == "uso_nome_appmax":
                add_achado(
                    "revisao_humana", 3, "uso_nome_appmax",
                    "Revisão humana: uso do nome Appmax — confirmar se a parceria existe.",
                    ev_c,
                )
            elif c["id"] == "joias_arte_sem_doc":
                add_achado(
                    "revisao_humana", 3, "joias_arte_sem_doc",
                    "Revisão humana: joias, pedras preciosas ou arte; não dá para verificar a documentação de origem e fiscal pelo site.",
                    ev_c,
                )
            elif c["id"] in ("veiculos_automotores", "veiculos_contradicao"):
                add_achado(
                    "revisao_humana", 3, c["id"],
                    "Revisão humana: possível venda de veículos automotores (o kit lista como proibidos e restritos; tratado como zona cinzenta).",
                    ev_c,
                )
            elif c["nivel"] == "restrito":
                add_achado(
                    "revisao_humana", 4, c["id"],
                    f"Revisão humana: possível categoria restrita ({c['descricao']}) pela palavra '{c['palavra']}' — confirmar manualmente.",
                    ev_c,
                )
            else:
                add_achado(
                    "revisao_humana", 3, c["id"],
                    f"Revisão humana: candidato a {c['nivel'].replace('_', ' ')} ({c['descricao']}) pela palavra '{c['palavra']}' — confirmar manualmente.",
                    ev_c,
                )

    # Checagem garantida de menção à Appmax mesmo quando IA classificou outra categoria
    ids_ja_achados = {a["id"] for a in achados}
    if "uso_nome_appmax" not in ids_ja_achados:
        cand_appmax = next((c for c in candidatos if c["id"] == "uso_nome_appmax"), None)
        if cand_appmax:
            add_achado(
                "revisao_humana", 3, "uso_nome_appmax",
                "Revisão humana: uso do nome Appmax — confirmar se a parceria existe.",
                {"fonte": "site", "url": cand_appmax["url"], "trecho": cand_appmax["trecho"], "data": ""},
            )

    # Ticket elevado (restrito por regra de preço mediano — hipótese do time em policies.json)
    limite = _limite_ticket_elevado()
    mediana = (V(s, "precos") or {}).get("mediana")
    if limite and mediana and mediana > limite and "ticket_elevado" not in ids_ja_achados:
        ev_p = (E(s, "precos") or [{"fonte": "site", "url": "", "trecho": f"mediana R$ {mediana:,.2f}"}])[0]
        add_achado(
            "revisao_humana", 4, "ticket_elevado",
            f"Revisão humana: ticket elevado (preço mediano R$ {mediana:,.2f}, acima do limite de R$ {limite:,.0f}; hipótese do time).",
            ev_p,
        )

    # 4b. Achados vindos da varredura de catálogo (menu + sitemap + página de confirmação)
    ids_ja_achados = {a["id"] for a in achados}
    ids_ja_checados_home = {c["id"] for c in candidatos}
    for item_cat in (achados_catalogo or []):
        rid = str(item_cat.get("id") or "").strip()
        if not rid or rid in ids_ja_achados:
            continue
        regra_info = regras_mapa.get(rid)
        eh_ref_int = bool(regra_info and regra_info[2])
        regra_dict = regra_info[1] if regra_info else {}
        nivel_regra = item_cat.get("nivel") or (regra_info[0] if regra_info else "zona_cinzenta")
        desc = _desc_regra(rid)
        eh_isolado = bool(item_cat.get("eh_item_isolado"))
        confirm = item_cat.get("confirmacao_ia") or {}
        pagina_ok = bool(item_cat.get("pagina_baixada"))
        nome_item = (confirm.get("item_nome") or item_cat.get("palavra") or _ROTULOS_CURTOS_POLITICA.get(rid, "item")).strip()
        prefixo_isolado = f"item isolado no catálogo: {nome_item}" if eh_isolado else nome_item

        # Se a página de confirmação foi baixada e a IA devolveu trecho literal validado
        if pagina_ok and confirm.get("status") == "ok" and confirm.get("evidencia"):
            c_val = str(confirm.get("categoria_risco") or "").strip().lower()
            c_vende_raw = str(confirm.get("vende") or "incerto").strip().lower()
            c_vende = "nao" if c_vende_raw in ("nao", "não", "false", "no") else ("sim" if c_vende_raw in ("sim", "true", "yes") else "incerto")
            ev_conf = {
                "fonte": "site (extraído pela IA)",
                "url": confirm.get("url") or item_cat.get("url") or "",
                "trecho": confirm.get("evidencia") or "",
                "data": "",
            }
            if c_val == "permitido" or c_vende == "nao":
                obs.append(f"Indício '{nome_item}' no catálogo foi verificado na página e não indica item proibido ou restrito.")
                continue
            if rid == "uso_nome_appmax" or regra_dict.get("nunca_bloquear_auto"):
                add_achado("revisao_humana", 3, "uso_nome_appmax",
                           "Revisão humana: uso do nome Appmax no catálogo — confirmar se a parceria existe.", ev_conf)
            elif rid in ("veiculos_automotores", "veiculos_contradicao") or regra_dict.get("tratar_como_zona_cinzenta_contradicao"):
                add_achado("revisao_humana", 3, rid,
                           f"Revisão humana: {prefixo_isolado} ({desc}; tratado como zona cinzenta pela contradição do kit).", ev_conf)
            elif rid == "joias_arte_sem_doc" or regra_dict.get("tratar_como_zona_cinzenta_por_doc"):
                add_achado("revisao_humana", 3, rid,
                           f"Revisão humana: {prefixo_isolado} — não dá para verificar a documentação fiscal pelo site.", ev_conf)
            elif eh_ref_int:
                add_achado("revisao_humana", 3, rid,
                           f"Revisão humana: {prefixo_isolado} ({desc} — referência internacional; zona cinzenta no Brasil).", ev_conf)
            elif c_val == "proibido" and c_vende == "sim":
                if eh_isolado:
                    add_achado("bloqueado", 5, rid,
                               f"Bloqueado: item isolado no catálogo: {nome_item}; o restante do catálogo é permitido (política: {desc}).", ev_conf)
                else:
                    add_achado("bloqueado", 5, rid,
                               f"Bloqueado: vende item proibido no catálogo ({desc}).", ev_conf)
            elif c_val == "restrito":
                add_achado("revisao_humana", 4, rid,
                           f"Revisão humana: {prefixo_isolado} ({desc}) — exige análise prévia.", ev_conf)
            else:
                add_achado("revisao_humana", 3, rid,
                           f"Revisão humana: {prefixo_isolado} ({desc}) — confirmar manualmente.", ev_conf)
            ids_ja_achados.add(rid)
            continue

        # Se a IA descartou a citação da página de confirmação, registra limitação e cai no achado de URL (revisao_humana)
        if pagina_ok and confirm.get("status") == "descartado" and confirm.get("motivo"):
            obs.append(f"Citação da IA descartada na confirmação de catálogo: {confirm['motivo']}")

        # Se este mesmo id já estava na home e foi liberado como 'permitido' pela IA principal, não re-alerta só por URL
        if rid in ids_ja_checados_home and cat_valor == "permitido" and ev_cat and not pagina_ok:
            continue

        # Sem página baixada (ou sem confirmação válida): achado vale pela própria URL do catálogo,
        # nível SEMPRE revisao_humana, NUNCA bloqueado.
        origem_fonte = item_cat.get("origem") or "sitemap"
        ev_url = {
            "fonte": origem_fonte,
            "url": item_cat.get("url") or "",
            "trecho": item_cat.get("trecho_catalogo") or f"URL do catálogo: {_url_curta_catalogo(item_cat.get('url'))}",
            "data": "",
        }
        nivel_crit = 4 if (nivel_regra == "restrito" and not eh_ref_int) else 3
        if eh_isolado:
            frase_url = f"Revisão humana: item isolado no catálogo: {nome_item} ({desc}) — confirmar manualmente."
        else:
            frase_url = f"Revisão humana: indício de {nome_item} no catálogo ({desc}) — confirmar manualmente."
        add_achado("revisao_humana", nivel_crit, rid, frase_url, ev_url)
        ids_ja_achados.add(rid)

    # Cobertura parcial (sitemap não existe ou falhou) -> registrar limitação explícita
    cob_pol = politica_cobertura if isinstance(politica_cobertura, dict) else {}
    if cob_pol.get("parcial"):
        motivo_sm = cob_pol.get("motivo_sitemap") or "sitemap não encontrado ou indisponível"
        obs.append(f"Catálogo verificado só parcialmente ({motivo_sm}).")

    # 4c. Marketplace (catálogo de terceiros com maior probabilidade de produtos restritos/proibidos)
    if V(s, "marketplace") and "marketplace_catalogo_terceiros" not in ids_ja_achados:
        ev_mp = (E(s, "marketplace") or E(s, "contexto_web") or [{"fonte": "site", "url": "", "trecho": "operação de marketplace identificada"}])[0]
        add_achado(
            "revisao_humana", 3, "marketplace_catalogo_terceiros",
            "Revisão humana: loja opera como marketplace (catálogo de terceiros com maior probabilidade de conter produtos restritos ou proibidos) — conferir manualmente.",
            ev_mp,
        )
        ids_ja_achados.add("marketplace_catalogo_terceiros")

    # 4d. Regra obrigatória: sempre encaminhar para revisão humana quando não conseguir identificar o tipo do produto
    seg_val = str(V(s, "segmento") or "").strip()
    if seg_val.lower() in ("", "desconhecido", "nao identificado", "não identificado"):
        seg_val = ""
    cats_val = [c for c in (V(s, "categorias") or []) if str(c or "").strip().lower() not in ("", "desconhecido")]
    tem_tipo_produto = bool(seg_val or cats_val)
    cat_desconhecida = cat_valor == "desconhecido"
    if not achados and (not tem_tipo_produto or cat_desconhecida):
        ev_ind = (E(s, "titulo") or E(s, "https") or [{"fonte": "site", "url": "", "trecho": "Tipo de produto não identificado na coleta"}])[0]
        add_achado(
            "revisao_humana", 3, "tipo_produto_desconhecido",
            "Revisão humana: não foi possível identificar o tipo de produto vendido no site — conferir manualmente.",
            ev_ind,
        )
        ids_ja_achados.add("tipo_produto_desconhecido")

    # 5. Regra final: se houver mais de um achado, vale o mais grave
    alertas = []
    if achados:
        achados.sort(key=lambda a: (2 if a["nivel_risco"] == "bloqueado" else 1, a["nivel_criterio"]), reverse=True)
        pior = achados[0]
        nivel_risco = pior["nivel_risco"]
        evs_crit = [a["ev"] for a in achados[:4] if a.get("ev")]
        crit = criterio(pior["nivel_criterio"], pior["frase"], evs_crit)
        for a in achados:
            ev = a["ev"]
            alertas.append({
                "alerta": a["frase"],
                "fonte": ev.get("fonte", "site"),
                "url": ev.get("url", ""),
                "trecho": ev.get("trecho", ""),
                "id_politica": a["id"],
            })
        politica_achados = " | ".join(f"{a['id']}: {a['frase']}" for a in achados)
        politica_evidencias = " | ".join(
            f"\"{a['ev'].get('trecho', '')[:160]}\" ({a['ev'].get('url', '')})"
            for a in achados
            if a["ev"].get("trecho") or a["ev"].get("url")
        )
    else:
        nivel_risco = "ok"
        politica_achados = ""
        politica_evidencias = ""
        if cat_valor == "permitido" and ev_cat:
            visadas = _contem_algum(texto_categorias(s), ["eletrônicos", "eletronicos", "celulares", "celular", "games", "informática"])
            nivel = 2 if visadas else 0
            crit = criterio(
                nivel,
                "categoria permitida (IA, trecho conferido)" + (f"; histórico de contestação: {', '.join(visadas)}" if visadas else ""),
                ev_cat,
            )
        elif cat_valor in ("proibido", "restrito", "zona_cinzenta") and vende == "nao":
            crit = criterio(0, "menção encontrada mas loja não vende o item", ev_cat)
        elif texto_suficiente(s):
            crit = criterio(0, "nenhuma palavra-chave da política encontrada", E(s, "titulo"))
        else:
            crit = criterio(None, "texto insuficiente para avaliar a categoria de produto")

    return {
        "nivel_risco": nivel_risco,
        "criterio": crit,
        "alertas": alertas,
        "candidatos": candidatos,
        "observacoes": obs,
        "politica_achados": politica_achados,
        "politica_evidencias": politica_evidencias,
        "politica_cobertura": cob_pol,
    }


# ---------------------------------------------------------------------------
# Réguas 0-5 de cada critério
# ---------------------------------------------------------------------------

def _qtd_produtos_com_fit(fit):
    minimo = config("portfolio")["limiares"]["pontos_minimos_para_fit"]
    return [p for p in fit if p["pontos"] >= minimo]


def nivel_por_criterio(s, fit, politica):
    """Aplica as réguas de scoring.json. Devolve {"potencial": {...}, "risco": {...}}."""
    lim = config("scoring")["limiares"]
    lim_sq = config("squads")["limiares"]
    cat = lim["catalogo"]
    meios = V(s, "meios_pagamento", []) or []
    plataforma = V(s, "plataforma")
    politicas = V(s, "politicas") or {}
    catalogo = (V(s, "tamanho_catalogo") or {}).get("valor")
    redes = V(s, "redes_sociais", []) or []
    suficiente = texto_suficiente(s)
    cnpj_dados = V(s, "cnpj_dados") or {}
    pot, ris = {}, {}

    # --- maturidade_ecommerce
    profissional = plataforma in lim_sq["plataformas_profissionais"] + lim_sq["plataformas_robustas"]
    ev = E(s, "plataforma", "tem_carrinho", "meios_pagamento", "politicas")
    if plataforma in lim_sq["plataformas_robustas"] and len(meios) >= 3:
        pot["maturidade_ecommerce"] = criterio(5, f"plataforma robusta ({plataforma}) + {len(meios)} meios de pagamento", ev)
    elif profissional and len(meios) >= 3 and politicas.get("troca") and politicas.get("privacidade"):
        pot["maturidade_ecommerce"] = criterio(4, f"{plataforma} + cartão, Pix e boleto + políticas", ev)
    elif V(s, "tem_carrinho") and len(meios) >= 2:
        pot["maturidade_ecommerce"] = criterio(3, f"carrinho + {len(meios)} meios ({', '.join(meios)})" + (f" em {plataforma}" if plataforma else ", plataforma não identificada"), ev)
    elif V(s, "tem_carrinho") and meios:
        pot["maturidade_ecommerce"] = criterio(2, f"carrinho + 1 meio de pagamento ({meios[0]})", ev)
    elif V(s, "whatsapp") and not V(s, "tem_carrinho"):
        pot["maturidade_ecommerce"] = criterio(1, "venda por WhatsApp/rede, sem carrinho observado", E(s, "whatsapp"))
    elif V(s, "tem_carrinho") or plataforma:
        pot["maturidade_ecommerce"] = criterio(2, "loja com carrinho/plataforma, meios de pagamento não identificados", ev)
    elif suficiente:
        pot["maturidade_ecommerce"] = criterio(0, "nenhum carrinho nem meio de pagamento no texto coletado")
    else:
        pot["maturidade_ecommerce"] = criterio(None, "pouco texto coletado (site pode depender de JavaScript)")

    # --- fit_portfolio
    com_fit = _qtd_produtos_com_fit(fit)
    n = len(com_fit)
    ids = {p["id"] for p in com_fit}
    if n == 0:
        nivel = 0
    elif n == 1:
        nivel = 1
    elif n == 2:
        nivel = 2
    elif n <= 4:
        nivel = 3
    elif n <= 6:
        nivel = 4
    else:
        nivel = 5
    if n == 0 and not suficiente:
        pot["fit_portfolio"] = criterio(None, "texto insuficiente para avaliar fit")
    else:
        pot["fit_portfolio"] = criterio(nivel, f"{n} produto(s) com fit: " + ", ".join(p["produto"] for p in com_fit),
                                        [{"fonte": "regras", "url": "config/portfolio.json", "trecho": p["sinais"][0][:200], "data": ""} for p in com_fit[:3] if p["sinais"]])

    # --- porte_presenca (só sinais observáveis; nunca pela estética)
    porte_demais = str(cnpj_dados.get("porte", "")).upper().startswith("DEMAIS")
    ev = E(s, "tamanho_catalogo", "redes_sociais", "marketplace", "lojas_fisicas", "cnpj_dados")
    if (catalogo and catalogo > cat["muito_grande"]) or V(s, "marketplace"):
        pot["porte_presenca"] = criterio(5, f"catálogo {catalogo} > {cat['muito_grande']}" if catalogo and catalogo > cat["muito_grande"] else "marketplace próprio", ev)
    elif (catalogo and catalogo >= cat["grande"]) or porte_demais or V(s, "lojas_fisicas"):
        motivo = []
        if catalogo and catalogo >= cat["grande"]:
            motivo.append(f"catálogo {catalogo}")
        if porte_demais:
            motivo.append("porte CNPJ 'DEMAIS'")
        if V(s, "lojas_fisicas"):
            motivo.append("lojas físicas mencionadas")
        pot["porte_presenca"] = criterio(4, ", ".join(motivo), ev)
    elif catalogo and catalogo >= cat["medio"] and redes:
        pot["porte_presenca"] = criterio(3, f"catálogo {catalogo} + redes ({', '.join(redes)})", ev)
    elif (catalogo and catalogo >= cat["pequeno"]) or redes:
        pot["porte_presenca"] = criterio(2, (f"catálogo ≥ {catalogo}" if catalogo else "") + (f" redes linkadas: {', '.join(redes)}" if redes else ""), ev)
    elif catalogo is not None:
        pot["porte_presenca"] = criterio(1, f"catálogo pequeno ({catalogo}) e sem redes", ev)
    else:
        pot["porte_presenca"] = criterio(None, "catálogo, redes e porte não observados")
    if catalogo is not None and (V(s, "tamanho_catalogo") or {}).get("tipo") == "minimo_por_links":
        pot["porte_presenca"]["motivo"] += " (catálogo = mínimo estimado por links na página, não o total)"

    # --- oportunidades_melhoria (lacunas observáveis)
    lacunas, ev_lac = [], []
    if meios:  # só usamos ausência se vimos pelo menos algum meio de pagamento
        for meio, nome in (("pix", "sem Pix"), ("boleto", "sem boleto")):
            if meio not in meios:
                lacunas.append(nome)
        if "cartao" in meios and not V(s, "parcelamento_max"):
            lacunas.append("sem parcelamento visível")
        ev_lac += E(s, "meios_pagamento")[:1]
    if suficiente and not V(s, "fidelidade_cashback"):
        lacunas.append("sem cashback/fidelidade")
    if V(s, "vende_redes") and not V(s, "tem_carrinho"):
        lacunas.append("venda por rede social sem link de pagamento")
        ev_lac += E(s, "vende_redes")[:1]
    if V(s, "checkout_terceiro"):
        lacunas.append("checkout de terceiro")
        ev_lac += E(s, "checkout_terceiro")[:1]
    deriv = sinais_derivados(s)
    if "produto_recompra" in deriv and "tem_planos_ou_clube" not in deriv:
        lacunas.append("sem recorrência apesar de produto de recompra")
    if lacunas or suficiente:
        pot["oportunidades_melhoria"] = criterio(min(5, len(lacunas)), f"{len(lacunas)} lacuna(s): " + (", ".join(lacunas) or "nenhuma"), ev_lac)
    else:
        pot["oportunidades_melhoria"] = criterio(None, "texto insuficiente para observar lacunas")

    # --- identificacao_empresarial e transparencia_empresarial
    cnpj = V(s, "cnpj")
    ev_id = E(s, "cnpj", "cnpj_dados")
    situacao = str(cnpj_dados.get("situacao", "")).upper()
    bate = cnpj_dados.get("bate_marca")
    if cnpj and situacao == "ATIVA":
        if bate and cnpj_dados.get("dominio_no_nome"):
            pot["identificacao_empresarial"] = criterio(5, "CNPJ ativo, nome bate com a marca e domínio", ev_id)
        else:
            pot["identificacao_empresarial"] = criterio(4, "CNPJ ativo na base pública", ev_id)
        if bate is False:
            ris["transparencia_empresarial"] = criterio(2, f"CNPJ ativo, mas razão social ({cnpj_dados.get('razao_social')}) não bate com a marca", ev_id)
        elif politicas.get("troca") and politicas.get("privacidade"):
            ris["transparencia_empresarial"] = criterio(0, "CNPJ ativo, nome bate e políticas completas", ev_id + E(s, "politicas"))
        else:
            ris["transparencia_empresarial"] = criterio(1, "CNPJ ativo, mas políticas incompletas no que foi coletado", ev_id)
    elif cnpj and situacao:
        pot["identificacao_empresarial"] = criterio(3, f"CNPJ no site, situação {situacao}", ev_id)
        ris["transparencia_empresarial"] = criterio(4, f"CNPJ com situação {situacao}", ev_id)
    elif cnpj:
        pot["identificacao_empresarial"] = criterio(3, "CNPJ válido no site (não consultado ou não encontrado na base)", ev_id)
        ris["transparencia_empresarial"] = criterio(1, "CNPJ válido no site, situação não verificada", ev_id)
    elif V(s, "cnpj_invalido"):
        pot["identificacao_empresarial"] = criterio(2, "número de CNPJ no site com dígitos inválidos", E(s, "cnpj_invalido"))
        ris["transparencia_empresarial"] = criterio(5, "CNPJ inválido (dígitos verificadores não conferem)", E(s, "cnpj_invalido"))
    elif suficiente:
        if V(s, "telefone_endereco"):
            pot["identificacao_empresarial"] = criterio(2, "telefone/endereço sem CNPJ", E(s, "telefone_endereco"))
        elif V(s, "email"):
            pot["identificacao_empresarial"] = criterio(1, "só e-mail/formulário", E(s, "email"))
        else:
            pot["identificacao_empresarial"] = criterio(0, "nenhuma identificação no texto coletado")
        ris["transparencia_empresarial"] = criterio(3, "sem CNPJ no texto coletado do site")
    else:
        pot["identificacao_empresarial"] = criterio(None, "texto insuficiente para procurar identificação")
        ris["transparencia_empresarial"] = criterio(None, "texto insuficiente para procurar CNPJ")

    # --- politica_produtos
    ris["politica_produtos"] = politica["criterio"]

    # --- reputacao (Procon-SP + Reclame Aqui + Consumidor.gov.br com foco em taxa de resolução e satisfação)
    procon = V(s, "procon") or {}
    ra = V(s, "reclame_aqui") or {}
    cg = V(s, "consumidor_gov") or {}
    ra_tem_dados = ra.get("status_coleta") in ("ok", "manual") and (
        ra.get("taxa_resolvidas_pct") is not None
        or ra.get("nota_geral") is not None
        or (ra.get("classificacao") and ra.get("classificacao") != "desconhecido")
    )
    if procon.get("encontrado"):
        ris["reputacao"] = criterio(5, "presente na lista Procon-SP 'Evite esses Sites'", E(s, "procon"))
    elif ra_tem_dados:
        sol = _num(ra.get("taxa_resolvidas_pct"))
        resp = _num(ra.get("taxa_respondidas_pct"))
        cls_ra = str(ra.get("classificacao") or "").upper()
        if cls_ra in ("RUIM", "NÃO RECOMENDADA", "NAO RECOMENDADA") or (sol is not None and sol < 50):
            nivel = 4
        elif (sol is not None and sol < 65) or (resp is not None and resp < 70):
            nivel = 3
        elif sol is not None and sol < 75:
            nivel = 2
        elif (sol is not None and sol >= 85) or cls_ra in ("RA1000", "ÓTIMO", "OTIMO"):
            nivel = 0
        elif (sol is not None and sol >= 75) or cls_ra in ("BOM", "REGULAR"):
            nivel = 1
        else:
            nivel = None
        detalhes = []
        if cls_ra and cls_ra != "DESCONHECIDO":
            detalhes.append(cls_ra)
        if sol is not None:
            detalhes.append(f"resolvidas {sol}%")
        if resp is not None:
            detalhes.append(f"respondidas {resp}%")
        if ra.get("nota_geral") is not None:
            detalhes.append(f"nota {ra['nota_geral']}/10")
        ris["reputacao"] = criterio(
            nivel,
            f"Reclame Aqui ({', '.join(detalhes)})" if detalhes else "Reclame Aqui sem índice suficiente",
            E(s, "reclame_aqui"),
        )
    elif cg.get("encontrado") and (cg.get("total_reclamacoes") or 0) >= 5:
        sol = _num(cg.get("taxa_resolvidas_pct"))
        sat = _num(cg.get("satisfacao_1_5"))
        resp = _num(cg.get("taxa_respondidas_pct"))
        if sol is not None:
            if sol < 45 or (sat is not None and sat < 1.8 and sol < 60):
                nivel = 4
            elif sol < 60 or (resp is not None and resp < 65):
                nivel = 3
            elif sol < 75 or (resp is not None and resp < 80):
                nivel = 2
            elif sol >= 85 and (sat is None or sat >= 2.8) and (resp is None or resp >= 90):
                nivel = 0
            else:
                nivel = 1
            ris["reputacao"] = criterio(
                nivel,
                f"Consumidor.gov.br ({cg.get('empresa')}, {cg.get('periodo')}): "
                f"taxa de solução {sol}%, satisfação {sat}/5, respondidas {resp}% ({cg.get('total_reclamacoes')} reclamações)",
                E(s, "consumidor_gov"),
            )
        else:
            ris["reputacao"] = criterio(None, "Consumidor.gov.br sem taxa de solução publicada", E(s, "consumidor_gov"))
    else:
        ris["reputacao"] = criterio(None, "reputação externa não verificada (Reclame Aqui indisponível e sem registro no Consumidor.gov.br/Procon-SP)")

    # --- seguranca_confiabilidade
    idade = V(s, "idade_dominio_meses")
    lim_idade = lim["idade_dominio_meses"]
    sb = V(s, "safe_browsing") or {}
    if sb.get("ameacas"):
        ris["seguranca_confiabilidade"] = criterio(5, "sinalizado pelo Google Safe Browsing", E(s, "safe_browsing"))
    elif V(s, "https") is False:
        ris["seguranca_confiabilidade"] = criterio(4, "site sem HTTPS", E(s, "https"))
    elif idade is not None and idade < lim_idade["nova"]:
        ris["seguranca_confiabilidade"] = criterio(4, f"domínio com {idade} meses (< {lim_idade['nova']})", E(s, "idade_dominio_meses"))
    elif idade is not None and idade < lim_idade["madura"]:
        ris["seguranca_confiabilidade"] = criterio(2, f"domínio com {idade} meses", E(s, "idade_dominio_meses"))
    elif idade is not None and V(s, "https"):
        ris["seguranca_confiabilidade"] = criterio(0, f"HTTPS e domínio com {idade} meses", E(s, "https", "idade_dominio_meses"))
    else:
        ris["seguranca_confiabilidade"] = criterio(None, "idade do domínio não verificada")

    # --- atividade_suspeita
    suspeitos = list(V(s, "sinais_suspeitos", []) or [])
    ev_susp = E(s, "sinais_suspeitos")
    if meios == ["pix"] and texto_suficiente(s):
        suspeitos.append("só pagamento por Pix")
        ev_susp += E(s, "meios_pagamento")[:1]
    appmax = [c for c in politica["candidatos"] if c["id"] == "uso_nome_appmax"]
    if appmax:
        suspeitos.append("menciona o nome Appmax (verificar parceria)")
        ev_susp.append({"fonte": "site", "url": appmax[0]["url"], "trecho": appmax[0]["trecho"], "data": ""})
    if V(s, "sinais_suspeitos") is None and not texto_suficiente(s) and not suspeitos:
        ris["atividade_suspeita"] = criterio(None, "texto insuficiente")
    else:
        n = len(suspeitos)
        nivel = 0 if n == 0 else 2 if n == 1 else 4 if n == 2 else 5
        ris["atividade_suspeita"] = criterio(nivel, f"{n} sinal(is): " + (", ".join(map(str, suspeitos)) or "nenhum"), ev_susp)

    return {"potencial": pot, "risco": ris}


# ---------------------------------------------------------------------------
# Notas, cobertura e confiança
# ---------------------------------------------------------------------------

def _nota(criterios, bloco):
    """(nível/5) × peso, normalizado pelos pesos com dado. Devolve (nota, pesos_com_dado, pesos_total)."""
    pesos = {nome: c["peso"] for nome, c in config("scoring")[bloco]["criterios"].items()}
    total = sum(pesos.values())
    com_dado = {n: p for n, p in pesos.items() if criterios.get(n, {}).get("nivel") is not None}
    soma = sum(criterios[n]["nivel"] / 5 * p for n, p in com_dado.items())
    peso_dado = sum(com_dado.values())
    nota = round(100 * soma / peso_dado) if peso_dado else None
    return nota, peso_dado, total


def calcular_potencial(niveis):
    return _nota(niveis["potencial"], "potencial")


def calcular_risco(niveis):
    return _nota(niveis["risco"], "risco")


def cobertura_confianca(niveis, fontes, ia_ok):
    """
    Cobertura = pesos com dado / pesos totais (potencial + risco).
    Confiança conforme scoring.json; sem IA, no máximo 'baixa' (regra do time).
    """
    cfg = config("scoring")["cobertura_confianca"]
    _, dado_p, total_p = calcular_potencial(niveis)
    _, dado_r, total_r = calcular_risco(niveis)
    cobertura = round((dado_p + dado_r) / (total_p + total_r), 2)
    fontes_indep = {f for f in fontes if f not in ("regras", "")}
    if cobertura >= 0.8 and len(fontes_indep) >= 2:
        confianca = "alta"
    elif cobertura >= 0.5:
        confianca = "media"
    else:
        confianca = "baixa"
    if not ia_ok:
        confianca = "baixa"
    return cobertura, confianca, cfg["nota_conclusiva_minima"]


def notas_finais(niveis):
    """Notas com a regra 'inconclusiva' aplicada por bloco."""
    minimo = config("scoring")["cobertura_confianca"]["nota_conclusiva_minima"]
    saida = {}
    for bloco, funcao in (("potencial", calcular_potencial), ("risco", calcular_risco)):
        nota, dado, total = funcao(niveis)
        saida[bloco] = nota if nota is not None and dado / total >= minimo else "inconclusiva"
    return saida


# ---------------------------------------------------------------------------
# Squad de CS
# ---------------------------------------------------------------------------

def _fmt_ev(ev):
    if not ev:
        return ""
    e = ev[0]
    return f" — \"{e['trecho'][:80]}\" [{e['fonte']}: {e['url']}]"


def rotear_squad(s, cobertura):
    """Árvore de squads.json, na ordem. Devolve (squad, justificativa)."""
    cfg = config("squads")
    lim = cfg["limiares"]
    arvore = {r["squad"]: r for r in cfg["arvore"]}
    catalogo = (V(s, "tamanho_catalogo") or {}).get("valor")
    tipo_cat = (V(s, "tamanho_catalogo") or {}).get("tipo")
    plataforma = V(s, "plataforma")
    meios = V(s, "meios_pagamento", []) or []
    cnpj_dados = V(s, "cnpj_dados") or {}

    # Regra 1: Digital
    fd = V(s, "fisico_digital")
    palavras_digital = _contem_algum(texto_categorias(s), arvore["Digital"]["sinais"])
    digital = []
    if fd == "digital":
        digital.append("produto digital" + _fmt_ev(E(s, "fisico_digital")))
    if V(s, "planos_clube") and fd in ("digital", "misto"):
        digital.append("planos/clube/assinatura" + _fmt_ev(E(s, "planos_clube")))
    if palavras_digital and fd in ("digital", "misto"):
        digital.append(f"palavras de produto digital: {', '.join(palavras_digital)}" + _fmt_ev(E(s, "segmento")))

    # Regra 2: Enterprise
    ent = []
    if plataforma in lim["plataformas_robustas"]:
        ent.append(f"plataforma robusta: {plataforma}" + _fmt_ev(E(s, "plataforma")))
    if catalogo and catalogo > lim["catalogo_enterprise_min"]:
        ent.append(f"catálogo {catalogo} > {lim['catalogo_enterprise_min']}" + _fmt_ev(E(s, "tamanho_catalogo")))
    if V(s, "marketplace"):
        ent.append("marketplace/multivendedor" + _fmt_ev(E(s, "marketplace")))
    if str(cnpj_dados.get("porte", "")).upper().startswith("DEMAIS"):
        ent.append("porte CNPJ 'DEMAIS'" + _fmt_ev(E(s, "cnpj_dados")))
    if V(s, "lojas_fisicas"):
        ent.append("lojas físicas/presença declarada" + _fmt_ev(E(s, "lojas_fisicas")))

    # Regra 3: Growth
    gro = []
    if plataforma in lim["plataformas_profissionais"]:
        gro.append(f"plataforma profissional: {plataforma}" + _fmt_ev(E(s, "plataforma")))
    a, b = lim["catalogo_growth"]
    if catalogo and a <= catalogo <= b:
        gro.append(f"catálogo {'≥ ' if tipo_cat == 'minimo_por_links' else ''}{catalogo} (entre {a} e {b})" + _fmt_ev(E(s, "tamanho_catalogo")))
    if {"cartao", "pix", "boleto"} <= set(meios):
        gro.append("3 meios de pagamento (cartão, Pix, boleto)" + _fmt_ev(E(s, "meios_pagamento")))
    if V(s, "redes_sociais"):
        gro.append(f"redes sociais linkadas: {', '.join(V(s, 'redes_sociais'))}" + _fmt_ev(E(s, "redes_sociais")))
    idade = V(s, "idade_dominio_meses")
    if idade is not None and idade > lim["idade_dominio_growth_meses"]:
        gro.append(f"domínio com {idade} meses" + _fmt_ev(E(s, "idade_dominio_meses")))

    def lista(sinais):
        return "; ".join(sinais) if sinais else "nenhum"

    if cobertura < lim["cobertura_minima"]:
        return "Long tail", (f"Long tail PROVISÓRIO (cobertura {cobertura:.0%} < {lim['cobertura_minima']:.0%}): "
                             f"reavaliar após onboarding. Sinais enterprise: {lista(ent)}. Sinais growth: {lista(gro)}.")
    if digital:
        nota = " Atenção: operação física grande (sinais enterprise) — Digital com nota de atenção." if len(ent) >= 2 else ""
        return "Digital", f"Regra 1 (Digital): {lista(digital)}.{nota}"
    if len(ent) >= 2:
        return "Enterprise", f"Regra 2 (Enterprise, ≥2 sinais): {lista(ent)}. Sinais growth: {lista(gro)}."
    if len(gro) >= 2:
        entre = (f"Entre dois squads: Enterprise e Growth (1 sinal enterprise a menos que o necessário). "
                 if len(ent) == 1 else "")
        return "Growth", f"{entre}Regra 3 (Growth, ≥2 sinais): {lista(gro)}. Sinais enterprise: {lista(ent)}."
    entre = ""
    if len(gro) == 1:
        entre = "Entre dois squads: Growth e Long tail (1 sinal growth a menos que o necessário). "
    elif len(ent) == 1:
        entre = "Entre dois squads: Enterprise e Long tail (1 sinal enterprise, sem growth suficiente). "
    return "Long tail", f"{entre}Regra 4 (Long tail: nenhuma regra anterior atendida). Sinais enterprise: {lista(ent)}. Sinais growth: {lista(gro)}."


# ---------------------------------------------------------------------------
# Pontos de atenção de suporte (fato x hipótese)
# ---------------------------------------------------------------------------

def _ev_txt(ev):
    return f"\"{ev[0]['trecho'][:120]}\" ({ev[0]['url']})" if ev else ""


def pontos_suporte(s):
    """Lista [{ponto, tipo: fato|hipotese, evidencia}]."""
    pts = []

    def add(ponto, tipo, ev):
        pts.append({"ponto": ponto, "tipo": tipo, "evidencia": _ev_txt(ev) if isinstance(ev, list) else ev})

    plataforma = V(s, "plataforma")
    if plataforma:
        add(f"Integração com {plataforma} (usar app/plugin da plataforma)", "fato", E(s, "plataforma"))
    else:
        add("Plataforma não identificada: integração pode exigir API/checkout próprio", "hipotese", "nenhum marcador de plataforma conhecido no HTML")

    cat = V(s, "tamanho_catalogo") or {}
    if cat.get("tipo") == "declarado":
        add(f"Volume aparente: {cat['valor']} produtos declarados no site", "fato", E(s, "tamanho_catalogo"))
    elif cat:
        add(f"Volume aparente: pelo menos {cat['valor']} produtos (estimado por links)", "hipotese", E(s, "tamanho_catalogo"))

    canais = []
    if V(s, "whatsapp"):
        canais.append("WhatsApp")
    canais += V(s, "redes_sociais", []) or []
    if canais:
        add(f"Canais de atendimento/venda: {', '.join(canais)}", "fato", E(s, "whatsapp", "redes_sociais"))

    if V(s, "prazo_entrega"):
        add(f"Prazo de entrega informado: {V(s, 'prazo_entrega')}", "fato", E(s, "prazo_entrega"))
    if V(s, "dropshipping"):
        add("Sinais de dropshipping: esperar dúvidas sobre rastreio e prazo", "hipotese", E(s, "dropshipping"))
    if V(s, "parcelamento_max"):
        add(f"Parcelamento em até {V(s, 'parcelamento_max')}x: dúvidas sobre juros/limite e recusas no cartão", "hipotese", E(s, "parcelamento_max"))
    if V(s, "desconto_pix"):
        add(f"Desconto de {V(s, 'desconto_pix')}% no Pix: dúvidas sobre expiração do QR code", "hipotese", E(s, "desconto_pix"))
    for d in V(s, "duvidas_suporte", []) or []:
        if isinstance(d, dict):
            add(f"Dúvida esperada: {d.get('tema')} — {d.get('por_que', '')}", "hipotese",
                f"\"{str(d.get('evidencia'))[:120]}\" ({d.get('url')})")

    # Sinais de opinião do cliente / pós-venda (Reclame Aqui e Consumidor.gov.br)
    ra = V(s, "reclame_aqui") or {}
    cg = V(s, "consumidor_gov") or {}
    if ra.get("status_coleta") in ("ok", "manual") and _num(ra.get("taxa_resolvidas_pct")) is not None:
        sol_ra = _num(ra.get("taxa_resolvidas_pct"))
        if sol_ra < 75:
            add(f"Reclame Aqui com taxa de resolução baixa ({sol_ra}%): atenção redobrada para chargeback e suporte", "fato", E(s, "reclame_aqui"))
        elif sol_ra >= 85:
            add(f"Reclame Aqui com boa taxa de resolução ({sol_ra}%)", "fato", E(s, "reclame_aqui"))
    elif cg.get("encontrado") and _num(cg.get("taxa_resolvidas_pct")) is not None:
        sol_cg = _num(cg.get("taxa_resolvidas_pct"))
        sat_cg = _num(cg.get("satisfacao_1_5"))
        prazo_cg = _num(cg.get("prazo_medio_dias"))
        if sol_cg < 75 or (sat_cg is not None and sat_cg < 2.5):
            add(
                f"Pós-venda sob pressão no Consumidor.gov.br: {sol_cg}% resolvidas, satisfação {sat_cg}/5 ({cg.get('total_reclamacoes')} reclamações)",
                "fato",
                E(s, "consumidor_gov"),
            )
        elif prazo_cg is not None and prazo_cg > 7.5:
            add(
                f"Prazo médio de resposta elevado no Consumidor.gov.br ({prazo_cg} dias; solução {sol_cg}%)",
                "fato",
                E(s, "consumidor_gov"),
            )
        elif sol_cg >= 85:
            add(
                f"Boa resolução no Consumidor.gov.br: {sol_cg}% resolvidas em média de {prazo_cg} dias ({cg.get('total_reclamacoes')} reclamações)",
                "fato",
                E(s, "consumidor_gov"),
            )
    return pts


def resumo_reputacao_opiniao(s):
    """
    Consolida Reclame Aqui, Consumidor.gov.br, Procon-SP e avaliações do próprio site
    em um bloco estruturado de métricas de opinião do cliente.
    """
    procon = V(s, "procon") or {}
    ra = V(s, "reclame_aqui") or {}
    cg = V(s, "consumidor_gov") or {}
    op_site = V(s, "opiniao_site") or {}

    ra_ok = ra.get("status_coleta") in ("ok", "manual") and (
        _num(ra.get("taxa_resolvidas_pct")) is not None or _num(ra.get("nota_geral")) is not None
    )
    cg_ok = bool(cg.get("encontrado") and (cg.get("total_reclamacoes") or 0) > 0)

    taxa_resolvidas = None
    fonte_resolvidas = "indisponível"
    taxa_resposta = None
    prazo_dias = None
    volume = None
    score_sat = None
    origem_sat = "indisponível"
    observacoes = []

    if ra_ok:
        taxa_resolvidas = _num(ra.get("taxa_resolvidas_pct"))
        taxa_resposta = _num(ra.get("taxa_respondidas_pct"))
        fonte_resolvidas = "Reclame Aqui" + (" (manual)" if ra.get("status_coleta") == "manual" else "")
        volume = ra.get("total_reclamacoes")
        partes, pesos = [], []
        if _num(ra.get("nota_geral")) is not None:
            partes.append(_num(ra["nota_geral"]) * 10 * 0.35)
            pesos.append(0.35)
        if taxa_resolvidas is not None:
            partes.append(taxa_resolvidas * 0.35)
            pesos.append(0.35)
        if _num(ra.get("voltaria_negocio_pct")) is not None:
            partes.append(_num(ra["voltaria_negocio_pct"]) * 0.20)
            pesos.append(0.20)
        if taxa_resposta is not None:
            partes.append(taxa_resposta * 0.10)
            pesos.append(0.10)
        if pesos:
            score_sat = round(sum(partes) / sum(pesos))
            origem_sat = fonte_resolvidas
    elif cg_ok:
        taxa_resolvidas = _num(cg.get("taxa_resolvidas_pct"))
        taxa_resposta = _num(cg.get("taxa_respondidas_pct"))
        prazo_dias = _num(cg.get("prazo_medio_dias"))
        fonte_resolvidas = "Consumidor.gov.br"
        volume = cg.get("total_reclamacoes")
        sat_1_5 = _num(cg.get("satisfacao_1_5"))
        partes, pesos = [], []
        if taxa_resolvidas is not None:
            partes.append(taxa_resolvidas * 0.45)
            pesos.append(0.45)
        if sat_1_5 is not None:
            sat_norm = max(0.0, min(100.0, ((sat_1_5 - 1.0) / 4.0) * 100.0))
            partes.append(sat_norm * 0.35)
            pesos.append(0.35)
        if taxa_resposta is not None:
            partes.append(taxa_resposta * 0.20)
            pesos.append(0.20)
        if pesos:
            score_sat = round(sum(partes) / sum(pesos))
            origem_sat = "Consumidor.gov.br (SENACON)"
        if ra.get("status_coleta") == "fonte_indisponivel":
            observacoes.append("Reclame Aqui bloqueou coleta automatizada (HTTP 403); taxa de reclamações resolvidas obtida via Consumidor.gov.br.")
    else:
        if ra.get("status_coleta") == "fonte_indisponivel":
            observacoes.append("Reclame Aqui bloqueou coleta automatizada (HTTP 403); conferir manualmente pelo link.")
        if _num(op_site.get("nota_media")) is not None and _num(op_site.get("escala_max")):
            score_sat = round((_num(op_site["nota_media"]) / _num(op_site["escala_max"])) * 100)
            origem_sat = "Avaliações no próprio site (possível viés positivo)"
            volume = op_site.get("total_avaliacoes") or None
            observacoes.append("Índice baseado apenas em avaliações exibidas no próprio site (sem confirmação externa no RA/Consumidor.gov.br).")

    if procon.get("encontrado"):
        observacoes.insert(0, f"ALERTA: presente no Procon-SP 'Evite esses Sites' ({procon.get('empresa') or procon.get('site')}).")
        if score_sat is not None:
            score_sat = min(score_sat, 20)
        else:
            score_sat = 10
            origem_sat = "Procon-SP 'Evite esses Sites'"

    if score_sat is None:
        sentimento = "desconhecido"
    elif score_sat >= 80:
        sentimento = "excelente"
    elif score_sat >= 65:
        sentimento = "bom"
    elif score_sat >= 50:
        sentimento = "regular"
    elif score_sat >= 35:
        sentimento = "ruim"
    else:
        sentimento = "critico"

    if op_site.get("plataformas_avaliacao"):
        observacoes.append(f"Plataformas/selos de opinião no site: {', '.join(op_site['plataformas_avaliacao'])}.")

    return {
        "reclame_aqui": ra if ra else {"status_coleta": "nao_consultado"},
        "consumidor_gov": cg if cg else {"encontrado": False},
        "opiniao_site": op_site if op_site else {},
        "procon_sp": procon if procon else {"encontrado": False},
        "metricas_opiniao_cliente": {
            "taxa_reclamacoes_resolvidas_pct": taxa_resolvidas,
            "fonte_taxa_resolvidas": fonte_resolvidas,
            "taxa_resposta_pct": taxa_resposta,
            "prazo_medio_resposta_dias": prazo_dias,
            "satisfacao_cliente_0_100": score_sat,
            "origem_satisfacao": origem_sat,
            "sentimento_classificacao": sentimento,
            "total_avaliacoes_ou_reclamacoes": volume,
            "observacoes": observacoes,
        },
    }


# ---------------------------------------------------------------------------
# Fila de prioridade
# ---------------------------------------------------------------------------

def _num(v):
    return v if isinstance(v, (int, float)) else None


def quadrante(r):
    """A (pot≥60, risco<40) > B (pot≥60, risco≥40) > C (pot<60, risco<40) > D (resto / inconclusivo)."""
    pot, ris = _num(r.get("potencial")), _num(r.get("risco"))
    if pot is None or ris is None:
        return "D"
    if pot >= 60:
        return "A" if ris < 40 else "B"
    return "C" if ris < 40 else "D"


def prioridade(r):
    pot, ris = _num(r.get("potencial")), _num(r.get("risco"))
    if pot is None:
        return 0.0
    fator = config("scoring")["fila"]["fator_confianca"].get(r.get("confianca"), 0.75)
    return round(pot * (1 - (ris or 0) / 100) * fator, 2)


def _id_ordem(v):
    try:
        return (0, int(v))
    except (TypeError, ValueError):
        return (1, str(v))


def prioridade_fila(resultados):
    """
    Ordena conforme scoring.json → fila e preenche posicao_fila (1 = primeiro).
    1) status ok antes dos não analisáveis; 2) bloqueados no fim dos analisáveis;
    3) revisão humana mantém posição pelo quadrante; 4) quadrante; 5) prioridade;
    6) maior cobertura, depois menor id.
    """
    def chave(r):
        ok = r.get("status") == "ok"
        bloqueado = r.get("nivel_risco") == "bloqueado"
        grupo = 0 if ok and not bloqueado else 1 if ok else 2
        cob = _num(r.get("cobertura")) or 0
        return (grupo, quadrante(r), -prioridade(r), -cob, _id_ordem(r.get("id")))

    ordenados = sorted(resultados, key=chave)
    for i, r in enumerate(ordenados, start=1):
        r["posicao_fila"] = i
        r["quadrante"] = quadrante(r)
        r["prioridade"] = prioridade(r)
    return ordenados


# ---------------------------------------------------------------------------
# Ranking de Compatibilidade por Produto (Desafio 1)
# ---------------------------------------------------------------------------

_PRODUTO_META_UI = {
    "pagamentos": {
        "nome_curto": "Pagamentos",
        "descricao": "Processamento completo com cartão, Pix e boleto em checkout de alta conversão. Base para qualquer loja com venda online ativa.",
    },
    "antifraude": {
        "nome_curto": "Antifraude com IA",
        "descricao": "Análise transacional em tempo real para reduzir fraudes sem derrubar aprovação. Ganha mais quem vende no cartão em categorias visadas ou ticket alto.",
    },
    "recuperacao_carrinho": {
        "nome_curto": "Carrinho abandonado",
        "descricao": "Disparos automatizados para retomar compradores que abandonaram o checkout. Ideal para lojas com carrinho ativo e catálogo amplo.",
    },
    "recuperacao_negados": {
        "nome_curto": "Negados no cartão",
        "descricao": "Reprocessamento inteligente e alternativas de pagamento quando o cartão é recusado. Forte impacto em vendas parceladas e ticket elevado.",
    },
    "recuperacao_pix": {
        "nome_curto": "Recuperação de Pix",
        "descricao": "Reenvia um Pix atualizado para quem gerou o código e não pagou. Ganha mais quem vende muito por Pix ou incentiva com desconto.",
    },
    "store_credits": {
        "nome_curto": "Store Credits",
        "descricao": "Cashback nativo para estimular a recompra na própria loja. Mais aderente a categorias recorrentes sem programa de fidelidade visível.",
    },
    "assinaturas": {
        "nome_curto": "Assinaturas",
        "descricao": "Cobrança recorrente automatizada para clubes, planos mensais e produtos digitais ou de reposição frequente.",
    },
    "recuperacao_chargeback": {
        "nome_curto": "Chargeback",
        "descricao": "Gestão e contestação de disputas em compras entregues no cartão, especialmente em categorias visadas ou prazos mais longos.",
    },
    "checkout_link": {
        "nome_curto": "Checkout e link",
        "descricao": "Links de pagamento rápidos para fechar vendas direto no WhatsApp, redes sociais ou atendimento consultivo.",
    },
    "antecipacao": {
        "nome_curto": "Antecipação",
        "descricao": "Recebimento antecipado de vendas parceladas no cartão para reforçar capital de giro em lojas com parcelamento longo ou ticket alto.",
    },
    "split": {
        "nome_curto": "Split",
        "descricao": "Divisão automática de pagamentos entre múltiplos vendedores, parceiros ou afiliados diretamente no fluxo financeiro.",
    },
}

_SINAL_ROTULOS = {
    "vende_online": "Venda online ativa",
    "plataforma_integravel": "Plataforma integrável",
    "aceita_cartao": "Aceita cartão",
    "categoria_visada_fraude": "Categoria visada",
    "ticket_alto": "Ticket alto",
    "tem_carrinho": "Carrinho no site",
    "catalogo_grande": "Catálogo amplo",
    "checkout_varias_etapas": "Checkout multi-etapa",
    "parcelamento_longo": "Parcelamento longo",
    "aceita_pix": "Pix disponível",
    "desconto_pix": "Desconto no Pix",
    "produto_recompra": "Produto de recompra",
    "ticket_baixo_medio": "Ticket baixo/médio",
    "sem_programa_fidelidade": "Sem programa de fidelidade",
    "tem_planos_ou_clube": "Planos ou clube",
    "produto_digital": "Produto digital",
    "produto_fisico_entregue": "Produto físico entregue",
    "prazo_entrega_longo": "Prazo de entrega longo",
    "vende_whatsapp_redes": "Venda via WhatsApp/redes",
    "venda_consultiva": "Venda consultiva",
    "checkout_terceiro": "Checkout de terceiro",
    "marketplace_multivendedor": "Marketplace multivendedor",
    "afiliados_ou_parceiros": "Afiliados ou parceiros",
    "loja_nova_ou_pouco_conhecida": "Loja nova",
}

_PRODUTOS_EXCLUIDOS_RANKING = {
    "compra_protegida": "Compra Protegida fora do ranking: requisitos de elegibilidade não confirmados.",
}


def _parsear_sinal_fit(sinal_str):
    """Extrai chave, rótulo legível, pontos e trecho curto de uma string de sinal do fit_portfolio."""
    txt = str(sinal_str or "").strip()
    m = re.match(r"^([a-z0-9_]+)\s*\(\+(\d+)\)\s*:\s*\"(.*?)\"\s*(?:\[(.*)\])?$", txt, re.S)
    if not m:
        return {"chave": "", "rotulo": txt[:55], "pontos": 0, "trecho": "", "chip": txt[:55]}
    chave, pts, trecho, fonte = m.group(1), int(m.group(2)), m.group(3).strip(), (m.group(4) or "").strip()
    rotulo = _SINAL_ROTULOS.get(chave, chave.replace("_", " ").capitalize())

    # Montar chip curto e editorial (ex.: "“10% OFF no Pix”" quando há citação específica limpa)
    chip = rotulo
    if chave == "desconto_pix":
        m_pct = re.search(
            r"(?:\d{1,2}\s*%\s*(?:de\s*desconto|off)\s*(?:no|com|em|via)?\s*pix|pix\s*(?:com\s*)?\d{1,2}\s*%\s*(?:de\s*desconto|off)?)",
            trecho,
            re.I,
        )
        if m_pct:
            chip = f"“{re.sub(r'\s+', ' ', m_pct.group(0)).strip()}”"
    elif chave == "parcelamento_longo":
        m_parc = re.search(r"(?:at[ée]\s*)?\d{1,2}\s*x(?:\s*sem juros)?", trecho, re.I)
        if m_parc:
            chip = f"“{re.sub(r'\s+', '', m_parc.group(0)).replace('x', 'x ').strip()}”"
    elif chave == "plataforma_integravel":
        plat_map = {
            "vtex": "VTEX", "shopify": "Shopify", "nuvemshop": "Nuvemshop", "tray": "Tray",
            "magento": "Magento", "woocommerce": "WooCommerce", "loja integrada": "Loja Integrada",
            "salesforce": "Salesforce Commerce", "wix": "Wix",
        }
        m_plat = re.search(r"(vtex|shopify|nuvemshop|tray|magento|woocommerce|loja integrada|salesforce|wix)", trecho, re.I)
        if m_plat:
            chip = f"Plataforma {plat_map.get(m_plat.group(1).lower(), m_plat.group(1))}"

    return {
        "chave": chave,
        "rotulo": rotulo,
        "pontos": pts,
        "trecho": trecho[:180],
        "fonte": fonte,
        "chip": chip,
    }


def ranking_por_produto(resultados):
    """
    Constrói o Ranking de Compatibilidade por Produto (Desafio 1) a partir de config/portfolio.json.
    Entram apenas leads com status == 'ok', nivel_risco != 'bloqueado' e pontos >= pontos_minimos_para_fit.
    Ordenação por produto: maior pontuação de fit, desempate por maior potencial geral, menor risco e posição na fila.
    """
    port = config("portfolio")
    min_pts = int(port.get("limiares", {}).get("pontos_minimos_para_fit", 2))
    elegiveis = [
        r for r in resultados
        if r.get("status") == "ok" and r.get("nivel_risco") != "bloqueado"
    ]

    produtos_out = []
    excluidos = []
    for ordem_idx, p_cfg in enumerate(port.get("produtos", [])):
        pid = p_cfg["id"]
        if pid in _PRODUTOS_EXCLUIDOS_RANKING:
            excluidos.append({
                "id": pid,
                "nome": p_cfg["nome"],
                "motivo": _PRODUTOS_EXCLUIDOS_RANKING[pid],
            })
            continue

        max_pts = sum(int(v) for v in (p_cfg.get("sinais") or {}).values())
        meta = _PRODUTO_META_UI.get(pid, {})
        sinais_regra = [
            {
                "chave": k,
                "rotulo": _SINAL_ROTULOS.get(k, k.replace("_", " ").capitalize()),
                "pontos": int(v),
            }
            for k, v in (p_cfg.get("sinais") or {}).items()
        ]

        leads = []
        for r in elegiveis:
            match = None
            for pr in (r.get("produtos_ordenados") or []):
                if pr.get("id") == pid or pr.get("produto") == p_cfg["nome"]:
                    match = pr
                    break
            if not match:
                continue
            pts = int(match.get("pontos") or 0)
            if pts < min_pts:
                continue
            sinais_det = [_parsear_sinal_fit(s) for s in (match.get("sinais") or [])]
            pot = _num(r.get("potencial"))
            ris = _num(r.get("risco"))
            leads.append({
                "id": r.get("id"),
                "posicao_fila": r.get("posicao_fila"),
                "nome_loja": r.get("nome_loja") if r.get("nome_loja") not in (None, "", "desconhecido") else r.get("dominio", ""),
                "dominio": r.get("dominio", ""),
                "url_original": r.get("url_original", ""),
                "url_normalizada": r.get("url_normalizada", ""),
                "squad": r.get("squad", ""),
                "potencial": r.get("potencial"),
                "risco": r.get("risco"),
                "nivel_risco": r.get("nivel_risco", "ok"),
                "pontos": pts,
                "max_pontos": max_pts,
                "fit_pct": round((pts / max_pts) * 100) if max_pts else 0,
                "sinais": sinais_det,
                "_sort": (-pts, -(pot if pot is not None else -1), ris if ris is not None else 999, r.get("posicao_fila") or 999999),
            })

        leads.sort(key=lambda x: x["_sort"])
        for pos, ld in enumerate(leads, start=1):
            ld.pop("_sort", None)
            ld["posicao_produto"] = pos

        produtos_out.append({
            "id": pid,
            "nome": p_cfg["nome"],
            "nome_curto": meta.get("nome_curto", p_cfg["nome"]),
            "descricao": meta.get("descricao", p_cfg.get("evidencia_minima", "")),
            "evidencia_minima": p_cfg.get("evidencia_minima", ""),
            "limitacao": p_cfg.get("limitacao", ""),
            "max_pontos": max_pts,
            "sinais_regra": sinais_regra,
            "total_leads": len(leads),
            "leads": leads,
            "_ordem": ordem_idx,
        })

    produtos_out.sort(key=lambda p: (-p["total_leads"], p["_ordem"]))
    max_leads = max((p["total_leads"] for p in produtos_out), default=1) or 1
    for p in produtos_out:
        p.pop("_ordem", None)
        p["bar_pct"] = round((p["total_leads"] / max_leads) * 100) if p["total_leads"] > 0 else 0

    return {
        "total_elegiveis": len(elegiveis),
        "pontos_minimos_para_fit": min_pts,
        "produtos": produtos_out,
        "excluidos": excluidos,
    }
