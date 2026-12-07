"""
apresentacao.py — camada pura de apresentação em linguagem natural para o Raio-X 360.

Transforma um dicionário de resultado (formato contract.py / pipeline.py) em um
"modelo de tela" organizado pelas 3 lentes do desafio:
  - COMERCIAL ("Vale perseguir?")
  - SUPORTE   ("O que vai dar trabalho?")
  - RISCO     ("Dá para confiar?")
"""

from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import quote_plus, urlparse

# ---------------------------------------------------------------------------
# Dicionário de tradução de chaves internas -> português natural
# ---------------------------------------------------------------------------

ROTULOS: dict[str, str] = {
    # Sinais de portfólio (config/portfolio.json)
    "vende_online": "vende online",
    "plataforma_integravel": "plataforma com integração pronta",
    "aceita_cartao": "aceita cartão de crédito",
    "categoria_visada_fraude": "categoria com maior exposição a fraude",
    "ticket_alto": "ticket médio alto",
    "tem_carrinho": "tem carrinho e checkout",
    "catalogo_grande": "catálogo amplo",
    "checkout_varias_etapas": "checkout em várias etapas",
    "parcelamento_longo": "parcelamento longo",
    "aceita_pix": "aceita Pix",
    "desconto_pix": "oferece desconto no Pix",
    "produto_recompra": "produtos de recompra",
    "ticket_baixo_medio": "ticket médio acessível",
    "sem_programa_fidelidade": "sem programa de cashback ou fidelidade hoje",
    "tem_planos_ou_clube": "oferece planos, clube ou assinatura",
    "produto_digital": "produto ou serviço digital",
    "produto_fisico_entregue": "entrega produto físico",
    "prazo_entrega_longo": "prazo de entrega longo",
    "vende_whatsapp_redes": "vende por WhatsApp ou redes sociais",
    "venda_consultiva": "venda consultiva",
    "checkout_terceiro": "usa checkout de terceiros",
    "marketplace_multivendedor": "opera como marketplace multivendedor",
    "afiliados_ou_parceiros": "tem programa de afiliados ou parceiros",
    "loja_nova_ou_pouco_conhecida": "loja recente no ar",
    # Critérios de scoring (config/scoring.json)
    "maturidade_ecommerce": "maturidade do e-commerce",
    "fit_portfolio": "aderência ao portfólio Appmax",
    "porte_presenca": "porte e presença digital",
    "oportunidades_melhoria": "oportunidades de melhoria",
    "identificacao_empresarial": "identificação da empresa",
    "politica_produtos": "política de produtos",
    "reputacao": "reputação externa",
    "transparencia_empresarial": "transparência empresarial",
    "seguranca_confiabilidade": "segurança e confiabilidade",
    "atividade_suspeita": "sinais de atividade suspeita",
    # Campos extraídos pela IA
    "publico_alvo": "público-alvo",
    "nome_loja": "nome da loja",
    "segmento": "segmento",
    "categorias_produtos": "categorias de produtos",
    "produto_fisico_ou_digital": "tipo de produto",
    "faixa_preco": "faixa de preço",
    "parcelamento_max": "parcelamento máximo",
    "desconto_pix_ia": "desconto no Pix",
    "lojas_fisicas": "lojas físicas",
    "prazo_entrega": "prazo de entrega",
    "sinais_dropshipping": "sinais de dropshipping",
    "categoria_risco": "categoria de risco",
    "sinais_suspeitos": "sinais suspeitos",
    "duvidas_suporte_esperadas": "dúvidas esperadas de suporte",
    # Políticas (config/policies.json)
    "suplementos_nutraceuticos": "suplemento ou nutracêutico",
    "drogas_medicamentos": "medicamento ou substância controlada",
    "armas": "arma ou item restrito",
    "falsificacao_pi": "réplica ou falsificação",
    "conteudo_sexual": "conteúdo adulto explícito",
    "joias_arte_sem_doc": "joias ou obras sem documentação",
    "veiculos_automotores": "veículo automotor",
    "veiculos_contradicao": "veículo",
    "mmn_apostas": "apostas, loterias ou marketing multinível",
    "servicos_financeiros": "serviço financeiro restrito",
    "promessas_impossiveis": "promessa de resultado impossível",
    "uso_nome_appmax": "uso do nome Appmax",
    "ticket_elevado": "ticket elevado",
    "ingressos": "ingressos ou eventos",
    "produtos_adultos": "produto adulto",
    "marcas_famosas": "marca famosa com indício de falsificação",
    "tipo_produto_desconhecido": "tipo de produto não identificado",
    "marketplace_catalogo_terceiros": "marketplace com catálogo de terceiros",
    "contexto_web": "pesquisa pública na internet",
}

_REDES_ROTULOS = {
    "instagram": "Instagram",
    "facebook": "Facebook",
    "tiktok": "TikTok",
    "youtube": "YouTube",
    "pinterest": "Pinterest",
    "linkedin": "LinkedIn",
    "twitter": "X/Twitter",
    "x": "X/Twitter",
}

_PORTE_PALAVRAS = {
    "DEMAIS": "grande porte",
    "MEDIO": "médio porte",
    "EPP": "pequeno porte (EPP)",
    "ME": "microempresa (ME)",
    "MEI": "microempreendedor individual (MEI)",
}

_PLATAFORMAS_NOMES = {
    "shopify": "Shopify",
    "vtex": "VTEX",
    "nuvemshop": "Nuvemshop",
    "tray": "Tray",
    "lojaintegrada": "Loja Integrada",
    "magento": "Magento",
    "woocommerce": "WooCommerce",
    "salesforce": "Salesforce Commerce",
    "wix": "Wix",
}

_NAVEGACAO_PADROES = (
    "pular para o conteúdo",
    "ir para o conteúdo",
    "ver todos ver todos",
    "conta meus endereços sair",
    "buscando sugestões",
    "menu principal",
    "minha conta meus pedidos",
)


def rotulo(chave: str) -> str:
    """Traduz uma chave interna (snake_case) para português natural."""
    k = str(chave or "").strip()
    if not k:
        return ""
    if k in ROTULOS:
        return ROTULOS[k]
    if k.lower() in ROTULOS:
        return ROTULOS[k.lower()]
    return k.replace("_", " ").strip()


def _fmt_brl(valor) -> str:
    try:
        v = float(valor)
        inteiro, dec = f"{v:,.2f}".split(".")
        return f"R$ {inteiro.replace(',', '.')},{dec}"
    except (TypeError, ValueError):
        return ""


def _juntar_lista_pt(itens: list[str]) -> str:
    limpos = [str(x).strip() for x in itens if str(x or "").strip()]
    if not limpos:
        return ""
    if len(limpos) == 1:
        return limpos[0]
    return ", ".join(limpos[:-1]) + " e " + limpos[-1]


def url_curta(url: str) -> str:
    """Mostra só domínio + caminho curto (ex.: sallve.com.br/pages/sobre), sem protocolo nem query."""
    raw = str(url or "").strip()
    if not raw or raw == "desconhecido":
        return ""
    if not re.match(r"^https?://", raw, re.I):
        if "." in raw and " " not in raw:
            raw = "https://" + raw
        else:
            return ""
    try:
        p = urlparse(raw)
        host = (p.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (p.path or "").rstrip("/")
        if not path or path == "/":
            return host
        if len(path) > 30:
            partes = [seg for seg in path.split("/") if seg]
            if partes:
                curto = "/" + partes[0]
                if len(partes) > 1 and len(curto) + len(partes[1]) + 1 <= 28:
                    curto += "/" + partes[1]
                path = curto
            else:
                path = path[:28]
        return f"{host}{path}"
    except Exception:
        return ""


def _url_segura(url: str) -> str:
    raw = str(url or "").strip()
    if re.match(r"^https?://", raw, re.I):
        return raw
    if raw and "." in raw and " " not in raw and "@" not in raw:
        return "https://" + raw
    return ""


def _cortar_palavra(texto: str, limite: int = 120) -> str:
    """Corta texto respeitando fronteira de palavra e o limite de caracteres."""
    t = re.sub(r"\s+", " ", str(texto or "")).strip()
    if len(t) <= limite:
        return t
    recorte = t[: max(1, limite - 1)]
    # Evita cortar no meio da palavra
    if " " in recorte:
        recorte = recorte.rsplit(" ", 1)[0]
    recorte = recorte.rstrip(" ,;:-–—/(")
    return recorte + "…"


def _parece_menu_navegacao(texto: str) -> bool:
    low = texto.lower()
    if any(p in low for p in _NAVEGACAO_PADROES):
        return True
    palavras = re.findall(r"[a-zà-ú]{3,}", low)
    if len(palavras) >= 8:
        unicas = len(set(palavras))
        if unicas / len(palavras) < 0.62:
            return True
        # Muitas palavras soltas curtas sem pontuação típica de frase
        if "." not in texto and "," not in texto and "!" not in texto and "?" not in texto:
            palavras_menu = {"corpo", "rosto", "olhos", "lábios", "ofertas", "feminino", "masculino",
                             "infantil", "outlet", "novidades", "kits", "todos", "ver", "home", "sobre",
                             "contato", "carrinho", "sacola", "entrar", "conta", "buscar"}
            hits = sum(1 for w in palavras if w in palavras_menu)
            if hits >= 4:
                return True
    return False


def _detectar_plataforma_no_texto(t: str) -> str | None:
    low = t.lower()
    for chave, nome in _PLATAFORMAS_NOMES.items():
        if chave in low:
            return nome
    return None


def limpar_trecho(t: str, contexto: str | None = None, limite: int = 120) -> str:
    """
    Limpa trechos crus de HTML/evidências para exibição amigável ao time comercial:
    - remove prefixos técnicos ('marcador no HTML:', 'link:', 'ícone/atributo no HTML:', etc.);
    - remove URLs inteiras no meio do texto;
    - substitui blocos repetitivos de menu de navegação por frase clara;
    - nunca começa no meio de uma palavra e nunca corta no meio de uma palavra.
    """
    bruto = re.sub(r"\s+", " ", str(t or "")).strip()
    if not bruto:
        return contexto or ""
    low = bruto.lower()

    # 1. Prefixos técnicos de HTML / marcador
    if low.startswith("marcador no html:") or low.startswith("marcador de avaliação/selo no html:"):
        plat = _detectar_plataforma_no_texto(bruto)
        if plat:
            return _cortar_palavra(f"Site carrega arquivos da {plat}.", limite)
        m_par = re.search(r"\(([^()]{2,40})\)\s*$", bruto)
        if m_par:
            return _cortar_palavra(f"Site exibe selo ou avaliações da {m_par.group(1)}.", limite)
        return _cortar_palavra(contexto or "Marcador técnico identificado no código do site.", limite)

    if low.startswith("ícone/atributo no html:") or low.startswith("icone/atributo no html:"):
        bandeiras = []
        for b_key, b_nome in (("visa", "Visa"), ("mastercard", "Mastercard"), ("elo", "Elo"),
                              ("amex", "Amex"), ("pix", "Pix"), ("boleto", "Boleto")):
            if b_key in low:
                bandeiras.append(b_nome)
        if bandeiras:
            return _cortar_palavra(f"Ícones de pagamento encontrados no site ({_juntar_lista_pt(bandeiras)}).", limite)
        return _cortar_palavra("Ícones de meios de pagamento identificados no site.", limite)

    if low.startswith("link de whatsapp:"):
        return "Botão ou link de atendimento por WhatsApp encontrado no site."

    if low.startswith("link de checkout de terceiro:"):
        return "Link de checkout externo identificado no site."

    if low.startswith("link oficial reclame aqui no site:"):
        return "Link oficial para o perfil no Reclame Aqui encontrado no site."

    if low.startswith("link '"):
        m_lnk = re.match(r"link\s+'([^']+)'\s*:", bruto, re.I)
        if m_lnk:
            nome_sec = m_lnk.group(1).strip()
            return _cortar_palavra(f"O site tem a seção '{nome_sec}'.", limite)

    if low.startswith("link:") or low.startswith("json-ld sameas:"):
        for k, nome in _REDES_ROTULOS.items():
            if k in low:
                return f"Perfil oficial no {nome} linkado no site."
        return "Link oficial encontrado no site."

    if low.startswith("url do catálogo:"):
        return bruto if len(bruto) <= limite else bruto[: max(1, limite - 1)] + "…"

    if low.startswith("url final:"):
        if "https://" in low:
            return "Site acessível com conexão segura (HTTPS)."
        return "Site respondeu sem conexão segura (sem HTTPS)."

    if re.match(r"^\d+\s+links de produto distintos", low):
        m_n = re.match(r"^(\d+)", low)
        n = m_n.group(1) if m_n else ""
        return f"Pelo menos {n} links distintos de produto identificados na página inicial."

    if "captura mais antiga no wayback machine:" in low:
        m_ano = re.search(r"(\d{4})-\d{2}-\d{2}", bruto)
        m_mes = re.search(r"~(\d+)\s*mes", low)
        if m_ano:
            anos = max(1, round(int(m_mes.group(1)) / 12)) if m_mes else None
            suf = f" (cerca de {anos} {'ano' if anos == 1 else 'anos'})" if anos else ""
            return f"Site registrado no Wayback Machine desde {m_ano.group(1)}{suf}."

    if low.startswith("rdap registration:"):
        m_ano = re.search(r"(\d{4})-\d{2}-\d{2}", bruto)
        m_mes = re.search(r"~(\d+)\s*mes", low)
        if m_ano:
            anos = max(1, round(int(m_mes.group(1)) / 12)) if m_mes else None
            suf = f" (cerca de {anos} {'ano' if anos == 1 else 'anos'})" if anos else ""
            return f"Domínio registrado desde {m_ano.group(1)}{suf}."

    if low.startswith("nenhuma menção a cashback"):
        return "Não há menção a cashback ou programa de fidelidade nas páginas coletadas."

    if low.startswith("json-ld "):
        bruto = re.sub(r"^json-ld\s+[a-z0-9_]+:\s*", "", bruto, flags=re.I)

    # 2. Se for bloco cru de HTML (<div, href=...)
    if "<" in bruto and ("/>" in bruto or "href=" in low or "rel=" in low or "</" in bruto):
        plat = _detectar_plataforma_no_texto(bruto)
        if plat:
            return f"Site carrega arquivos da {plat}."
        return _cortar_palavra(contexto or "Trecho técnico identificado no código do site.", limite)

    # 3. Remover URLs inteiras no meio do texto
    limpo = re.sub(r"https?://\S+", "", bruto).strip()
    limpo = re.sub(r"\s+", " ", limpo).strip()

    # 4. Remover fragmento truncado no início (ex.: "…el='preconnect'" ou palavra cortada começando por "…"/"...")
    if limpo.startswith(("…", "...")):
        limpo = limpo.lstrip(".… ")
        if " " in limpo:
            limpo = limpo.split(" ", 1)[1].strip()

    # Se começa com fragmento muito curto sem sentido antes de espaço (ex.: "e a gente no WhatsApp..." ou "l Sobre...")
    if re.match(r"^[a-zà-ú]{1,2}\s+[a-zà-ú]{1,3}\s+", limpo):
        # Mantém se começar com preposição/artigo natural? Melhor: se houver frase capitalizada logo depois, começar nela.
        m_cap = re.search(r"(?<=\s)([A-ZÀ-Ú][a-zà-ú]{2,})", limpo[:35])
        if m_cap:
            limpo = limpo[m_cap.start():].strip()

    # 5. Menu de navegação repetido
    if _parece_menu_navegacao(limpo):
        if "encontre uma loja" in low or "nossas lojas" in low or "lojas físicas" in low:
            return "O site tem a seção 'Encontre uma loja'."
        if "carrinho" in low or "sacola" in low:
            return "Carrinho de compras ativo identificado no site."
        if "devolu" in low or "troca" in low:
            return "O site tem página dedicada de trocas e devoluções."
        if contexto:
            return _cortar_palavra(contexto, limite)

    return _cortar_palavra(limpo or contexto or "", limite)


def _nome_fonte_curto(fonte: str, url: str = "") -> str:
    f = str(fonte or "").strip().lower()
    u = str(url or "").lower()
    if "brasilapi" in f or "brasilapi.com.br" in u:
        return "BrasilAPI"
    if "cnpja" in f or "cnpjá" in f:
        return "CNPJá"
    if "wayback" in f or "web.archive.org" in u:
        return "Wayback"
    if "rdap" in f or "registro.br" in u:
        return "Registro.br" if ".br" in u or "registro.br" in u else "RDAP"
    if "consumidor.gov" in f or "consumidor.gov.br" in u:
        return "Consumidor.gov"
    if "reclame aqui" in f or "reclameaqui.com.br" in u:
        return "Reclame Aqui"
    if "procon" in f:
        return "Procon-SP"
    if "safe browsing" in f:
        return "Safe Browsing"
    if "wikipedia" in f or "wikipedia.org" in u:
        return "Wikipedia"
    if "duckduckgo" in f or "duckduckgo.com" in u:
        return "DuckDuckGo"
    if "revisão manual" in f or "analista" in f or "edicao manual" in f or "edição manual" in f:
        return "Revisão manual"
    if "sitemap" in f:
        return "Sitemap"
    if f == "menu":
        return "Menu"
    if "site" in f or u.startswith(("http://", "https://")):
        return "Site"
    return "Regras"


def chip_fonte(evidencia: dict | None, contexto: str | None = None) -> dict | None:
    """Converte uma evidência bruta em chip de fonte clicável com trecho limpo e URL curta."""
    if not isinstance(evidencia, dict):
        return None
    url = _url_segura(evidencia.get("url", ""))
    fonte_curta = _nome_fonte_curto(evidencia.get("fonte", ""), url)
    trecho = limpar_trecho(evidencia.get("trecho", ""), contexto=contexto)
    if not trecho and not url:
        return None
    data_raw = str(evidencia.get("data") or "")
    data_fmt = ""
    if data_raw:
        try:
            dt = datetime.fromisoformat(data_raw.replace("Z", "+00:00"))
            data_fmt = dt.strftime("%d/%m/%Y")
        except ValueError:
            data_fmt = data_raw[:10]
    return {
        "nome": fonte_curta,
        "trecho": trecho,
        "url": url,
        "url_curta": url_curta(url),
        "data": data_fmt,
    }


def _dedup_chips(chips: list[dict | None]) -> list[dict]:
    saida, vistos = [], set()
    for ch in chips:
        if not ch:
            continue
        chave = ch["nome"]
        if chave not in vistos:
            vistos.add(chave)
            saida.append(ch)
    return saida


def _ev_por_criterio(r: dict, bloco: str, nome: str) -> list[dict]:
    c = (r.get("criterios") or {}).get(bloco, {}).get(nome) or {}
    return list(c.get("evidencias") or [])


def _ev_por_fonte(r: dict, prefixo_fonte: str) -> dict | None:
    for ev in (r.get("evidencias") or []):
        if prefixo_fonte.lower() in str(ev.get("fonte", "")).lower():
            return ev
    return None


def _buscar_evidencia_site(r: dict, palavras: tuple[str, ...]) -> dict | None:
    for ev in (r.get("evidencias") or []):
        if "site" in str(ev.get("fonte", "")).lower():
            txt = str(ev.get("trecho", "")).lower()
            if any(p in txt for p in palavras):
                return ev
    return None


def _porte_legivel(porte: str) -> str:
    p = str(porte or "").strip().upper()
    for k, label in _PORTE_PALAVRAS.items():
        if p.startswith(k):
            return label
    return p.lower() if p else ""


def _idade_em_anos_texto(meses, ev_idade: dict | None = None) -> str:
    if not isinstance(meses, (int, float)) or meses is None:
        return ""
    ano = None
    if ev_idade:
        m = re.search(r"(\d{4})-\d{2}-\d{2}", str(ev_idade.get("trecho", "")))
        if m:
            ano = m.group(1)
    if meses < 12:
        m_int = int(meses)
        base = f"há {m_int} {'mês' if m_int == 1 else 'meses'}"
        return f"no ar desde {ano} ({base})" if ano else f"site no ar {base}"
    anos = max(1, round(meses / 12))
    unidade = "ano" if anos == 1 else "anos"
    if ano:
        return f"no ar desde {ano} (cerca de {anos} {unidade})"
    return f"cerca de {anos} {unidade} no ar"


def _nivel_risco_texto(r: dict) -> str:
    nivel = r.get("nivel_risco")
    ris = r.get("risco")
    if nivel == "bloqueado":
        return "bloqueado pela política"
    if nivel == "revisao_humana":
        return "revisão humana"
    if ris == "inconclusiva":
        return "inconclusivo"
    if isinstance(ris, (int, float)):
        if ris < 40:
            return "risco baixo"
        if ris < 65:
            return "risco moderado"
        return "risco alto"
    return "não avaliado"


def _confianca_texto(conf: str) -> str:
    return {"alta": "alta", "media": "média", "baixa": "baixa"}.get(str(conf or "").lower(), "indefinida")


def _parsear_sinal_produto(sinal_str: str) -> dict:
    txt = str(sinal_str or "").strip()
    m = re.match(r"^([a-z0-9_]+)\s*\(\+(\d+)\)\s*:\s*\"(.*?)\"\s*(?:\[([^:\]]+):\s*(.*?)\])?$", txt, re.S)
    if not m:
        return {"chave": "", "rotulo": limpar_trecho(txt, limite=80), "pontos": 0, "chip": None}
    chave, pts, trecho, fonte, url = m.group(1), int(m.group(2)), m.group(3), m.group(4) or "site", m.group(5) or ""
    rot = rotulo(chave)
    ch = chip_fonte({"fonte": fonte, "url": url, "trecho": trecho}, contexto=rot.capitalize())
    return {"chave": chave, "rotulo": rot, "pontos": pts, "chip": ch}


def _frase_fit_produto(p: dict) -> tuple[str, list[dict]]:
    """Gera UMA frase em linguagem natural explicando por que o produto tem fit com a loja."""
    sinais = [_parsear_sinal_produto(s) for s in (p.get("sinais") or [])]
    rotulos = [s["rotulo"] for s in sinais if s["rotulo"]]
    chips = _dedup_chips([s["chip"] for s in sinais if s.get("chip")])
    if not rotulos:
        return "Sinais gerais observados no site.", chips
    frase = _juntar_lista_pt(rotulos)
    frase = frase[0].upper() + frase[1:] + "."
    return frase, chips


def _explicar_squad_natural(r: dict) -> tuple[str, list[dict]]:
    """Gera frase em linguagem natural para o squad sugerido (sem 'Regra 2' nem '≥2 sinais')."""
    s = r.get("sinais_resumo") or {}
    squad = str(r.get("squad") or "Long tail")
    cobertura = r.get("cobertura") or 0
    cnpj_dados = s.get("cnpj_dados") or {}
    plataforma = s.get("plataforma")
    redes = s.get("redes_sociais") or []
    idade = s.get("idade_dominio_meses")
    cat = s.get("tamanho_catalogo") or {}
    meios = s.get("meios_pagamento") or []

    chips: list[dict | None] = []

    motivos_ent = []
    if plataforma in ("VTEX", "Magento", "Salesforce Commerce", "SAP"):
        motivos_ent.append(f"plataforma robusta ({plataforma})")
    if cat.get("valor") and cat["valor"] > 2000:
        motivos_ent.append(f"catálogo amplo ({cat['valor']} produtos)")
    if s.get("marketplace"):
        motivos_ent.append("operação de marketplace")
    if str(cnpj_dados.get("porte", "")).upper().startswith("DEMAIS"):
        motivos_ent.append("empresa de grande porte (CNPJ)")
        ev_c = _ev_por_fonte(r, "BrasilAPI") or _ev_por_fonte(r, "CNPJ")
        if ev_c:
            chips.append(chip_fonte(ev_c))
    if s.get("lojas_fisicas"):
        motivos_ent.append("presença em lojas físicas")
        ev_lf = _buscar_evidencia_site(r, ("loja", "farmácia", "quiosque", "encontre"))
        if ev_lf:
            chips.append(chip_fonte(ev_lf, contexto="O site indica presença em lojas físicas."))

    motivos_gro = []
    if plataforma in ("Shopify", "Nuvemshop", "Tray", "Loja Integrada", "WooCommerce"):
        motivos_gro.append(plataforma)
    if cat.get("valor") and 100 <= cat["valor"] <= 2000:
        motivos_gro.append(f"catálogo com {cat['valor']} produtos")
    if {"cartao", "pix", "boleto"} <= set(meios):
        motivos_gro.append("cartão, Pix e boleto")
    if redes:
        motivos_gro.append(f"{len(redes)} {'rede social' if len(redes) == 1 else 'redes sociais'}")
    if isinstance(idade, (int, float)) and idade > 24:
        anos = max(1, round(idade / 12))
        motivos_gro.append(f"cerca de {anos} anos de site")

    motivos_dig = []
    if s.get("fisico_digital") == "digital":
        motivos_dig.append("oferta principal de produto ou serviço digital")
    if s.get("planos_clube") and s.get("fisico_digital") in ("digital", "misto"):
        motivos_dig.append("planos ou assinatura recorrente")

    just_raw = str(r.get("justificativa_squad") or "")

    if isinstance(cobertura, (int, float)) and cobertura < 0.4:
        texto = f"{squad} (provisório) — poucos dados coletados até agora ({round(cobertura * 100)}% de cobertura); vale reavaliar no contato inicial."
        return texto, _dedup_chips(chips)

    if squad == "Digital":
        base = _juntar_lista_pt(motivos_dig) or "oferta de produto digital ou recorrência"
        texto = f"Digital — {base}."
        if len(motivos_ent) >= 2:
            texto += f" Atenção: também tem perfil de grande operação física ({_juntar_lista_pt(motivos_ent)})."
        return texto, _dedup_chips(chips)

    if squad == "Enterprise":
        base = _juntar_lista_pt(motivos_ent) or "porte e estrutura de operação maior"
        texto = f"Enterprise — {base}."
        if motivos_gro:
            texto += f" Também tem sinais de Growth: {_juntar_lista_pt(motivos_gro)}."
        return texto, _dedup_chips(chips)

    if squad == "Growth":
        base = _juntar_lista_pt(motivos_gro) or "operação em expansão com estrutura profissional"
        texto = f"Growth — {base}."
        if "Entre dois squads" in just_raw and motivos_ent:
            texto += f" Está na fronteira com Enterprise por ter {_juntar_lista_pt(motivos_ent)}."
        return texto, _dedup_chips(chips)

    # Long tail
    extras = motivos_gro or motivos_ent
    if extras:
        texto = f"Long tail — estrutura ainda enxuta nos sinais observados (tem {_juntar_lista_pt(extras)}, mas abaixo dos critérios de Growth/Enterprise)."
    else:
        texto = "Long tail — operação enxuta ou com poucos sinais de escala visíveis no site."
    return texto, _dedup_chips(chips)


# ---------------------------------------------------------------------------
# Funções públicas exigidas pela especificação
# ---------------------------------------------------------------------------

def resumo(r: dict) -> dict:
    """Cabeçalho (resumo em 2 linhas + 3 números grandes) montado por template."""
    nome = r.get("nome_loja")
    if not nome or str(nome).lower() == "desconhecido":
        dom = str(r.get("dominio") or "").strip()
        nome = dom.split(".")[0].capitalize() if dom and dom != "desconhecido" else (url_curta(r.get("url_original", "")) or f"Lead {r.get('id')}")

    url = _url_segura(r.get("url_normalizada") or r.get("url_original") or "")
    dom_curto = url_curta(url) or str(r.get("dominio") or r.get("url_original") or "")

    status = r.get("status")
    if status != "ok":
        motivos_amigaveis = {
            "bloqueado": "O site recusou o acesso automatizado (bloqueio HTTP 403 ou verificação anti-robô).",
            "fora_do_ar": "O site não respondeu dentro do tempo limite ou está fora do ar no momento.",
            "rede_social": "O endereço informado é um perfil de rede social, fora do escopo da análise automática de loja.",
            "duplicado": "Este domínio já foi analisado em outra linha da planilha.",
            "invalida": "O endereço informado é inválido ou aponta para um destino indisponível para coleta pública.",
            "erro_analise": "Ocorreu uma falha inesperada durante o processamento desta URL.",
        }
        motivo_det = str(r.get("motivo_erro") or "").strip()
        frase_status = motivos_amigaveis.get(status, "Não foi possível analisar esta URL automaticamente.")
        if status == "duplicado" and motivo_det:
            m_id = re.search(r"id=(\S+)", motivo_det)
            if m_id:
                frase_status = f"Este domínio já foi analisado na linha {m_id.group(1)} da planilha."
        return {
            "analisavel": False,
            "nome": nome,
            "url": url,
            "dominio": dom_curto,
            "status": status,
            "frase_resumo": frase_status,
            "motivo_curto": motivo_det or frase_status,
            "metricas": None,
        }

    s = r.get("sinais_resumo") or {}
    seg = str(r.get("segmento") or "").strip()
    if seg.lower() == "desconhecido":
        seg = ""
    # Limpa parênteses de "(interpretação...)" no resumo
    seg_curto = re.sub(r"\s*\([^)]*interpreta[^)]*\)\s*", "", seg, flags=re.I).strip(" -–—.")
    seg_curto = re.sub(r"\s*[-–—]\s*interpretação.*$", "", seg_curto, flags=re.I).strip()
    cats = [str(c).strip() for c in (s.get("categorias") or []) if str(c).strip() and str(c).strip().lower() != "desconhecido"]

    partes_l1 = []
    if seg_curto:
        # Capitaliza primeira letra preservando siglas
        seg_ini = seg_curto[0].upper() + seg_curto[1:]
        partes_l1.append(seg_ini)
    elif cats:
        cats_txt = ", ".join(cats[:4])
        partes_l1.append(cats_txt[0].upper() + cats_txt[1:])
    else:
        partes_l1.append("Loja online")

    detalhes_l1 = []
    plat = s.get("plataforma")
    if plat:
        detalhes_l1.append(f"loja própria em {plat}")
    cnpj_dados = s.get("cnpj_dados") or {}
    if str(cnpj_dados.get("situacao", "")).upper() == "ATIVA":
        porte_txt = _porte_legivel(cnpj_dados.get("porte", ""))
        detalhes_l1.append(f"CNPJ ativo{f' de {porte_txt}' if porte_txt else ''}")
    redes = s.get("redes_sociais") or []
    if redes:
        detalhes_l1.append(f"presença em {len(redes)} {'rede social' if len(redes) == 1 else 'redes sociais'}")

    if detalhes_l1:
        linha1 = f"{partes_l1[0]} com {_juntar_lista_pt(detalhes_l1)}."
    else:
        linha1 = f"{partes_l1[0]} analisada a partir das páginas públicas."

    pot = r.get("potencial")
    pot_txt = f"Potencial {pot}" if isinstance(pot, (int, float)) else "Potencial inconclusivo"
    ris_txt = _nivel_risco_texto(r)
    ris_txt = ris_txt[0].upper() + ris_txt[1:]
    conf_txt = _confianca_texto(r.get("confianca"))
    squad = r.get("squad") or "Long tail"
    linha2 = f"Sugestão: squad {squad}. {pot_txt} · {ris_txt} · Confiança {conf_txt}."

    cob_pct = round(float(r.get("cobertura") or 0) * 100)
    return {
        "analisavel": True,
        "nome": nome,
        "url": url,
        "dominio": dom_curto,
        "status": "ok",
        "linha1": linha1,
        "linha2": linha2,
        "categorias": cats,
        "frase_resumo": f"{linha1} {linha2}",
        "metricas": {
            "potencial": pot if isinstance(pot, (int, float)) else "Inconclusivo",
            "quadrante": r.get("quadrante", ""),
            "risco": r.get("risco") if isinstance(r.get("risco"), (int, float)) else "Inconclusivo",
            "risco_texto": _nivel_risco_texto(r),
            "confianca": conf_txt.capitalize(),
            "cobertura_pct": cob_pct,
        },
    }


def card_comercial(r: dict) -> dict:
    """Card COMERCIAL — 'Vale perseguir?' com veredito, 5 linhas fixas, top 3 produtos e squad."""
    s = r.get("sinais_resumo") or {}
    pot = r.get("potencial")
    ris = r.get("risco")
    quad = r.get("quadrante")
    nivel_risco = r.get("nivel_risco")

    # Veredito
    if nivel_risco == "bloqueado":
        veredito = "Não perseguir: categoria bloqueada pela política da Appmax."
    elif not isinstance(pot, (int, float)):
        veredito = "Ainda inconclusivo: não coletamos dados suficientes para estimar o potencial."
    elif quad == "A" and nivel_risco == "ok":
        veredito = f"Sim, vale perseguir: potencial {pot} de 100."
    elif quad == "A" and nivel_risco == "revisao_humana":
        veredito = f"Sim, com revisão: potencial {pot} de 100, mas pede checagem de risco."
    elif quad == "B":
        veredito = f"Com cautela: potencial {pot} de 100, mas risco elevado ({ris} de 100)."
    elif quad == "C":
        veredito = f"Prioridade secundária: potencial {pot} de 100 e risco baixo."
    else:
        veredito = f"Ainda não: potencial {pot} de 100 e risco {ris} de 100."

    # Evidências auxiliares
    ev_site_geral = _ev_por_fonte(r, "site")
    ev_cnpj = _ev_por_fonte(r, "BrasilAPI") or _ev_por_fonte(r, "CNPJ")
    ev_idade = _ev_por_fonte(r, "Wayback") or _ev_por_fonte(r, "RDAP")
    ev_porte = _ev_por_criterio(r, "potencial", "porte_presenca")
    ev_mat = _ev_por_criterio(r, "potencial", "maturidade_ecommerce")

    # 1. O que vende
    seg = str(r.get("segmento") or "").strip()
    if seg.lower() == "desconhecido":
        seg = ""
    seg = re.sub(r"\s*\([^)]*interpreta[^)]*\)\s*", "", seg, flags=re.I).strip(" -–—.")
    seg = re.sub(r"\s*[-–—]\s*interpretação.*$", "", seg, flags=re.I).strip()
    cats = [str(c).strip() for c in (s.get("categorias") or []) if str(c).strip() and str(c).strip().lower() != "desconhecido"]
    if seg and cats:
        if seg.lower() == ", ".join(cats[:4]).lower() or seg.lower() == ", ".join(cats).lower():
            o_que_vende = f"{', '.join(cats[:8])}."
        else:
            o_que_vende = f"{seg} — {', '.join(cats[:8])}."
    elif seg:
        o_que_vende = f"{seg}."
    elif cats:
        o_que_vende = f"Vende {', '.join(cats[:8])}."
    else:
        o_que_vende = "Não identificado nas páginas coletadas."
    ev_manual_prod = next(
        (
            e for e in (r.get("evidencias") or [])
            if "analista" in str(e.get("fonte", "")).lower()
            and any(k in str(e.get("trecho", "")).lower() for k in ("categoria", "segmento"))
        ),
        None,
    )
    ev_seg = ev_manual_prod or _buscar_evidencia_site(r, ("marca", "loja", "produtos", "cosmét", "moda")) or ev_site_geral
    chips_vende = _dedup_chips([chip_fonte(ev_seg)]) if (seg or cats) else []

    # 2. Para quem
    pub = str(s.get("publico_alvo") or "").strip()
    if pub and pub.lower() != "desconhecido":
        para_quem = pub if pub.endswith(".") else f"{pub}."
        chips_pub = _dedup_chips([chip_fonte(ev_site_geral)])
    else:
        para_quem = "Não identificado no site."
        chips_pub = []

    # 3. Faixa de preço
    precos = s.get("precos") or {}
    parc = s.get("parcelamento_max")
    desc_pix = s.get("desconto_pix")
    partes_preco = []
    if precos.get("min") is not None and precos.get("max") is not None:
        p_min, p_med, p_max = precos.get("min"), precos.get("mediana"), precos.get("max")
        if p_med is not None and p_min < 15 and p_med >= 40:
            partes_preco.append(f"Preços em torno de {_fmt_brl(p_med)} (faixa de {_fmt_brl(p_min)} a {_fmt_brl(p_max)})")
        else:
            partes_preco.append(f"Produtos de {_fmt_brl(p_min)} a {_fmt_brl(p_max)}")
            if p_med is not None and p_min != p_max:
                partes_preco[-1] += f" (mediana {_fmt_brl(p_med)})"
    if parc:
        partes_preco.append(f"parcelamento em até {parc}x")
    if desc_pix:
        partes_preco.append(f"{desc_pix}% de desconto no Pix")
    if partes_preco:
        faixa_preco = "; ".join(partes_preco) + "."
        faixa_preco = faixa_preco[0].upper() + faixa_preco[1:]
        ev_preco = _buscar_evidencia_site(r, ("r$", "parcel", "pix")) or ev_site_geral
        chips_preco = _dedup_chips([chip_fonte(ev_preco)])
    else:
        faixa_preco = "Preços não identificados nas páginas coletadas."
        chips_preco = []

    # 4. Tamanho estimado
    cat = s.get("tamanho_catalogo") or {}
    cnpj_dados = s.get("cnpj_dados") or {}
    partes_tam = []
    chips_tam: list[dict | None] = []
    if cat.get("valor"):
        n_prod = int(cat["valor"])
        s_prod = "produto" if n_prod == 1 else "produtos"
        s_vis = "visível" if n_prod == 1 else "visíveis"
        s_dec = "declarado" if n_prod == 1 else "declarados"
        if cat.get("tipo") == "declarado":
            partes_tam.append(f"{n_prod} {s_prod} {s_dec} no site")
        else:
            partes_tam.append(f"pelo menos {n_prod} {s_prod} {s_vis}")
        ev_cat = next((e for e in ev_porte if "produto" in str(e.get("trecho", "")).lower()), None)
        if ev_cat:
            chips_tam.append(chip_fonte(ev_cat))
    porte_txt = _porte_legivel(cnpj_dados.get("porte", ""))
    if porte_txt:
        partes_tam.append(f"CNPJ de {porte_txt}")
        if ev_cnpj:
            chips_tam.append(chip_fonte(ev_cnpj))
    canais_extra = []
    # Verifica se há menção concreta a farmácias/quiosques/marketplaces nas dúvidas ou evidências
    texto_duv = " ".join(str(d.get("evidencia", "")) for d in (s.get("duvidas_suporte") or [])).lower()
    if "farmácia" in texto_duv and "quiosque" in texto_duv:
        canais_extra.append("também vende em farmácias, quiosques e marketplaces")
    elif s.get("marketplace"):
        canais_extra.append("opera marketplace próprio")
    elif s.get("lojas_fisicas"):
        canais_extra.append("também tem lojas físicas")
    if canais_extra:
        partes_tam.extend(canais_extra)
        ev_lf = _buscar_evidencia_site(r, ("encontre uma loja", "nossas lojas", "farmácia", "marketplace"))
        if ev_lf:
            chips_tam.append(chip_fonte(ev_lf, contexto="O site indica presença em lojas físicas ou outros canais."))
    if partes_tam:
        tamanho_txt = _juntar_lista_pt(partes_tam)
        tamanho_txt = tamanho_txt[0].upper() + tamanho_txt[1:] + "."
    else:
        tamanho_txt = "Não foi possível estimar o porte com os dados coletados."

    # 5. Presença digital
    partes_dig = []
    chips_dig: list[dict | None] = []
    plat = s.get("plataforma")
    if plat:
        partes_dig.append(f"loja em {plat}")
        ev_plat = next((e for e in ev_mat if plat.lower() in str(e.get("trecho", "")).lower()), None) or ev_site_geral
        if ev_plat:
            chips_dig.append(chip_fonte(ev_plat, contexto=f"Site carrega arquivos da {plat}."))
    redes = s.get("redes_sociais") or []
    if redes:
        nomes_redes = [_REDES_ROTULOS.get(rd.lower(), rd.capitalize()) for rd in redes]
        if len(nomes_redes) <= 3:
            partes_dig.append(f"redes sociais ({_juntar_lista_pt(nomes_redes)})")
        else:
            partes_dig.append(f"{len(nomes_redes)} redes sociais ({', '.join(nomes_redes[:3])} e mais {len(nomes_redes) - 3})")
        ev_rd = _buscar_evidencia_site(r, ("instagram", "facebook", "tiktok", "twitter", "linkedin"))
        if ev_rd:
            chips_dig.append(chip_fonte(ev_rd))
    idade_txt = _idade_em_anos_texto(s.get("idade_dominio_meses"), ev_idade)
    if idade_txt:
        partes_dig.append(f"site {idade_txt}")
        if ev_idade:
            chips_dig.append(chip_fonte(ev_idade))
    if partes_dig:
        presenca_txt = _juntar_lista_pt(partes_dig)
        presenca_txt = presenca_txt[0].upper() + presenca_txt[1:] + "."
    else:
        presenca_txt = "Plataforma, redes e idade do domínio não identificados."

    linhas = [
        {"rotulo": "O que vende", "texto": o_que_vende, "chips": chips_vende},
        {"rotulo": "Para quem", "texto": para_quem, "chips": chips_pub},
        {"rotulo": "Faixa de preço", "texto": faixa_preco, "chips": chips_preco},
        {"rotulo": "Tamanho estimado", "texto": tamanho_txt, "chips": _dedup_chips(chips_tam)},
        {"rotulo": "Presença digital", "texto": presenca_txt, "chips": _dedup_chips(chips_dig)},
    ]

    # Produtos Appmax com mais fit (top 3 em linguagem natural + lista completa para expander)
    prods_raw = list(r.get("produtos_ordenados") or [])
    todos_produtos = []
    for p in prods_raw:
        porque, chips_p = _frase_fit_produto(p)
        sinais_trad = [_parsear_sinal_produto(si) for si in (p.get("sinais") or [])]
        todos_produtos.append({
            "id": p.get("id", ""),
            "produto": p.get("produto", ""),
            "pontos": p.get("pontos", 0),
            "porque": porque,
            "sinais_traduzidos": [st["rotulo"] for st in sinais_trad if st["rotulo"]],
            "limitacao": p.get("limitacao", ""),
            "chips": chips_p,
        })

    # Prioriza os 3 produtos mais diferenciadores (deixa Pagamentos genérico no expander se houver 3+ especializados)
    especializados = [p for p in todos_produtos if p["id"] != "pagamentos"]
    top_produtos = especializados[:3] if len(especializados) >= 3 else todos_produtos[:3]

    squad_texto, squad_chips = _explicar_squad_natural(r)

    return {
        "lente": "COMERCIAL",
        "pergunta": "Vale perseguir?",
        "veredito": veredito,
        "linhas": linhas,
        "top_produtos": top_produtos,
        "todos_produtos": todos_produtos,
        "squad": {
            "nome": r.get("squad") or "Long tail",
            "texto": squad_texto,
            "chips": squad_chips,
        },
    }


def card_suporte(r: dict) -> dict:
    """Card SUPORTE — 'O que vai dar trabalho?' com linhas fixas e pontos de atenção concisos."""
    s = r.get("sinais_resumo") or {}
    ev_site = _ev_por_fonte(r, "site")
    ev_mat = _ev_por_criterio(r, "potencial", "maturidade_ecommerce")
    ev_porte = _ev_por_criterio(r, "potencial", "porte_presenca")

    # 1. Integração
    plat = s.get("plataforma")
    if plat:
        ev_p = next((e for e in ev_mat if plat.lower() in str(e.get("trecho", "")).lower()), None) or ev_site
        integ_linha = {
            "rotulo": "Integração",
            "texto": f"Loja em {plat}: dá para usar o app ou plugin nativo da plataforma.",
            "tipo": "fato",
            "chips": _dedup_chips([chip_fonte(ev_p, contexto=f"Site carrega arquivos da {plat}.")]),
        }
    else:
        integ_linha = {
            "rotulo": "Integração",
            "texto": "Plataforma não identificada: integração pode exigir API ou checkout próprio.",
            "tipo": "hipotese",
            "chips": [],
        }

    # 2. Volume de pedidos (sempre Hipótese)
    cat = s.get("tamanho_catalogo") or {}
    if cat.get("valor"):
        n_prod = int(cat["valor"])
        s_prod = "produto" if n_prod == 1 else "produtos"
        s_vis = "visível" if n_prod == 1 else "visíveis"
        s_dec = "declarado" if n_prod == 1 else "declarados"
        if cat.get("tipo") == "declarado":
            vol_txt = f"{n_prod} {s_prod} {s_dec} no site (volume real de pedidos não conhecido)."
        else:
            vol_txt = f"Pelo menos {n_prod} {s_prod} {s_vis} à venda (estimativa por links da página)."
        ev_cat = next((e for e in ev_porte if "produto" in str(e.get("trecho", "")).lower()), None) or ev_site
        vol_chips = _dedup_chips([chip_fonte(ev_cat)])
    else:
        vol_txt = "Não conseguimos estimar o volume pelas páginas coletadas."
        vol_chips = []
    vol_linha = {
        "rotulo": "Volume de pedidos",
        "texto": vol_txt,
        "tipo": "hipotese",
        "chips": vol_chips,
    }

    # 3. Perfil do cliente final
    pub = str(s.get("publico_alvo") or "").strip()
    if pub and pub.lower() != "desconhecido":
        perfil_linha = {
            "rotulo": "Perfil do cliente final",
            "texto": pub if pub.endswith(".") else f"{pub}.",
            "tipo": "fato",
            "chips": _dedup_chips([chip_fonte(ev_site)]),
        }
    else:
        perfil_linha = {
            "rotulo": "Perfil do cliente final",
            "texto": "Não identificado no site.",
            "tipo": "hipotese",
            "chips": [],
        }

    # 4. Canais de atendimento
    canais = []
    chips_canais: list[dict | None] = []
    if s.get("whatsapp"):
        canais.append("WhatsApp")
        ev_w = _buscar_evidencia_site(r, ("whatsapp", "wa.me"))
        if ev_w:
            chips_canais.append(chip_fonte(ev_w))
    redes = s.get("redes_sociais") or []
    if redes:
        nomes_r = [_REDES_ROTULOS.get(rd.lower(), rd.capitalize()) for rd in redes]
        canais.append(f"{len(nomes_r)} redes sociais ({', '.join(nomes_r[:3])}{'…' if len(nomes_r) > 3 else ''})" if len(nomes_r) > 3 else _juntar_lista_pt(nomes_r))
        ev_rd = _buscar_evidencia_site(r, ("instagram", "facebook", "tiktok", "twitter"))
        if ev_rd:
            chips_canais.append(chip_fonte(ev_rd))
    if canais:
        canais_linha = {
            "rotulo": "Canais de atendimento",
            "texto": f"{_juntar_lista_pt(canais)}." if len(canais) > 1 else f"{canais[0]}.",
            "tipo": "fato",
            "chips": _dedup_chips(chips_canais),
        }
    else:
        canais_linha = {
            "rotulo": "Canais de atendimento",
            "texto": "Nenhum canal de atendimento identificado nas páginas coletadas.",
            "tipo": "hipotese",
            "chips": [],
        }

    # Pontos de atenção (curtos, 1 frase simples; explicação longa vai para o detalhe da prova)
    pontos = []
    if s.get("parcelamento_max"):
        ev_parc = _buscar_evidencia_site(r, (f"{s['parcelamento_max']}x", "parcel")) or ev_site
        pontos.append({
            "tipo": "hipotese",
            "titulo": f"Parcelamento em até {s['parcelamento_max']}x",
            "texto": "Pode gerar dúvidas sobre limite, juros e recusas no cartão.",
            "detalhe": "",
            "chips": _dedup_chips([chip_fonte(ev_parc)]),
        })
    if s.get("desconto_pix"):
        ev_pix = _buscar_evidencia_site(r, ("pix", "%")) or ev_site
        pontos.append({
            "tipo": "hipotese",
            "titulo": f"Desconto de {s['desconto_pix']}% no Pix",
            "texto": "Pode gerar dúvidas sobre validade e expiração do código Pix.",
            "detalhe": "",
            "chips": _dedup_chips([chip_fonte(ev_pix)]),
        })
    if s.get("prazo_entrega") and str(s.get("prazo_entrega")).lower() != "desconhecido":
        pontos.append({
            "tipo": "fato",
            "titulo": "Prazo de entrega",
            "texto": f"Prazo informado no site: {s['prazo_entrega']}.",
            "detalhe": "",
            "chips": _dedup_chips([chip_fonte(ev_site)]),
        })
    if s.get("dropshipping"):
        pontos.append({
            "tipo": "hipotese",
            "titulo": "Possível operação de dropshipping",
            "texto": "Esperar mais chamados sobre rastreio e atraso na entrega.",
            "detalhe": "",
            "chips": _dedup_chips([chip_fonte(ev_site)]),
        })

    # Dúvidas esperadas (extraídas pela IA)
    for d in (s.get("duvidas_suporte") or []):
        if not isinstance(d, dict) or not d.get("tema"):
            continue
        tema = str(d.get("tema")).strip()
        por_que = str(d.get("por_que") or "").strip()
        ev_raw = {"fonte": "site", "url": d.get("url") or r.get("url_normalizada", ""), "trecho": d.get("evidencia") or ""}
        # Uma frase curta e direta no card principal; explicação completa vai no detalhe do chip
        curta = por_que.split(".")[0].strip() if por_que else f"Tema observado no site ({tema.lower()})"
        curta = re.sub(
            r",\s*(?:o que (?:indica|pode gerar|gera)|indicando|que geram|tema comum).*$",
            "",
            curta,
            flags=re.I,
        ).strip(" ,;:-")
        if len(curta) > 95:
            curta = _cortar_palavra(curta, 95)
        elif not curta.endswith((".", "…")):
            curta += "."
        pontos.append({
            "tipo": "hipotese",
            "titulo": tema,
            "texto": curta,
            "detalhe": por_que,
            "chips": _dedup_chips([chip_fonte(ev_raw, contexto=por_que or tema)]),
        })

    # Pós-venda / Consumidor.gov ou Reclame Aqui
    rep = r.get("reputacao") if isinstance(r.get("reputacao"), dict) else {}
    cg = rep.get("consumidor_gov") or {}
    if cg.get("encontrado") and cg.get("taxa_resolvidas_pct") is not None:
        sol = cg["taxa_resolvidas_pct"]
        prazo = cg.get("prazo_medio_dias")
        ev_cg = _ev_por_fonte(r, "Consumidor.gov") or {"fonte": "Consumidor.gov.br", "url": cg.get("url", ""), "trecho": f"{sol}% resolvidas em média de {prazo} dias"}
        if sol < 75 or (cg.get("satisfacao_1_5") is not None and cg["satisfacao_1_5"] < 2.5):
            pontos.append({
                "tipo": "fato",
                "titulo": "Pós-venda sob pressão",
                "texto": f"No Consumidor.gov, resolve {sol}% das reclamações (satisfação {cg.get('satisfacao_1_5')}/5).",
                "detalhe": "",
                "chips": _dedup_chips([chip_fonte(ev_cg)]),
            })
        elif prazo is not None and prazo > 7.5:
            pontos.append({
                "tipo": "fato",
                "titulo": "Tempo de resposta alto",
                "texto": f"Prazo médio de {prazo} dias para responder no Consumidor.gov.",
                "detalhe": "",
                "chips": _dedup_chips([chip_fonte(ev_cg)]),
            })

    return {
        "lente": "SUPORTE",
        "pergunta": "O que vai dar trabalho?",
        "linhas": [integ_linha, vol_linha, perfil_linha, canais_linha],
        "pontos_atencao": pontos,
    }


def _traduzir_alerta(a: dict) -> dict:
    """Reescreve texto de alerta técnico em português natural + chip de prova."""
    raw = str(a.get("alerta") or "").strip()
    # Ex.: "Risco em transparencia_empresarial (nível 3/5): sem CNPJ no texto coletado do site"
    m = re.match(r"^Risco em ([a-z0-9_]+)\s*\(nível\s*\d/5\)\s*:\s*(.*)$", raw, re.I)
    if m:
        crit = rotulo(m.group(1))
        det = m.group(2).strip()
        det = re.sub(r"^\d+\s+sinal\(is\):\s*", "", det)
        texto = f"Atenção em {crit}: {det}." if det and not det.endswith(".") else f"Atenção em {crit}: {det}"
    elif raw.startswith("Categoria PROIBIDA"):
        texto = "Categoria proibida pela política da Appmax confirmada no site."
    elif raw.startswith("Categoria restrita"):
        texto = "Categoria restrita: exige análise prévia antes da aprovação."
    elif raw.startswith("Zona cinzenta"):
        texto = "Categoria em zona cinzenta da política: precisa de revisão humana."
    else:
        texto = raw if raw.endswith(".") else f"{raw}."

    # Limpa qualquer chave snake_case remanescente dentro de alertas (ex.: sinais suspeitos da IA ou zona_cinzenta)
    texto = re.sub(r"\b[a-zà-ú0-9]+(?:_[a-zà-ú0-9]+)+\b", lambda match: rotulo(match.group(0)), texto)

    ch = chip_fonte({"fonte": a.get("fonte", ""), "url": a.get("url", ""), "trecho": a.get("trecho", "")}, contexto=texto)
    return {"texto": texto, "chips": [ch] if ch else []}


def card_risco(r: dict) -> dict:
    """Card RISCO — 'Dá para confiar?' com veredito, 4 linhas fixas e alertas com prova."""
    s = r.get("sinais_resumo") or {}
    ris = r.get("risco")
    nivel_risco = r.get("nivel_risco")
    alertas_trad = [_traduzir_alerta(a) for a in (r.get("alertas") or [])]

    # Veredito
    if nivel_risco == "bloqueado":
        veredito = "Bloqueado pela política: categoria proibida identificada no site."
    elif nivel_risco == "revisao_humana":
        motivo_p = alertas_trad[0]["texto"] if alertas_trad else "exige revisão manual da política."
        motivo_p = re.sub(r"^revisão humana\s*:\s*", "", motivo_p, flags=re.I).strip()
        veredito = f"Revisão humana necessária: {motivo_p[0].lower() + motivo_p[1:]}" if motivo_p else "Revisão humana necessária."
    elif not isinstance(ris, (int, float)):
        veredito = "Risco inconclusivo: poucos dados disponíveis para avaliar."
    elif ris < 40 and not alertas_trad:
        veredito = "Risco baixo: nenhum alerta encontrado."
    elif ris < 40:
        veredito = f"Risco baixo ({ris} de 100), com {len(alertas_trad)} {'ponto' if len(alertas_trad) == 1 else 'pontos'} para conferir."
    else:
        veredito = f"Risco elevado ({ris} de 100): confira os alertas antes de avançar."

    # Cobertura da política de produtos (home, menu, sitemap com N URLs)
    cob_pol = r.get("politica_cobertura") if isinstance(r.get("politica_cobertura"), dict) else {}
    cob_pol_texto = str(cob_pol.get("texto") or "").strip()
    cob_pol_resumo = str(cob_pol.get("resumo_curto") or "").strip()
    if not cob_pol_texto:
        cob_pol_texto = "Política verificada em: home (catálogo verificado só parcialmente)"
        cob_pol_resumo = "home — catálogo verificado só parcialmente"
    elif not cob_pol_resumo:
        cob_pol_resumo = cob_pol_texto.replace("Política verificada em:", "").strip()

    # 1. Categoria do produto (+ nota se houve palavra candidata checada e liberada)
    cat_r = s.get("categoria_risco") or {}
    val_cat = str(cat_r.get("valor") or "").lower()
    seg = str(r.get("segmento") or "").strip()
    if seg.lower() == "desconhecido":
        seg = ""
    seg = re.sub(r"\s*\([^)]*interpreta[^)]*\)\s*", "", seg, flags=re.I).strip(" -–—.")
    seg = re.sub(r"\s*[-–—]\s*interpretação.*$", "", seg, flags=re.I).strip()
    cats_prod = [str(c).strip() for c in (s.get("categorias") or []) if str(c).strip() and str(c).strip().lower() != "desconhecido"]
    if seg and cats_prod and seg.lower() not in (", ".join(cats_prod[:4]).lower(), ", ".join(cats_prod).lower()):
        prod_desc = f"{seg} ({', '.join(cats_prod[:5])})"
    elif seg:
        prod_desc = seg
    elif cats_prod:
        prod_desc = ", ".join(cats_prod[:5])
    else:
        prod_desc = ""

    rot_cat_map = {
        "permitido": "categoria permitida",
        "zona_cinzenta": "categoria em zona cinzenta (revisão humana)",
        "restrito": "categoria restrita (exige análise prévia)",
        "proibido": "categoria proibida pela política da Appmax",
    }
    if val_cat in rot_cat_map:
        if val_cat == "permitido" and r.get("nivel_risco") == "ok":
            # Nunca afirma "nenhum produto restrito" sem informar a cobertura verificada
            cat_txt = (
                f"Categoria permitida: {prod_desc}. Nenhum produto proibido ou restrito encontrado em {cob_pol_resumo}."
                if prod_desc else f"Categoria permitida. Nenhum produto proibido ou restrito encontrado em {cob_pol_resumo}."
            )
        else:
            cat_txt = f"{prod_desc}: {rot_cat_map[val_cat]}." if prod_desc else f"{rot_cat_map[val_cat].capitalize()}."
    elif prod_desc and r.get("nivel_risco") == "ok":
        cat_txt = f"{prod_desc}: nenhum produto proibido ou restrito encontrado em {cob_pol_resumo}."
    else:
        cat_txt = f"{prod_desc}: enquadramento na política não confirmado." if prod_desc else "Categoria do produto não identificada."

    notas_palavra = []
    for lim in (r.get("limitacoes") or []):
        t_lim = str(lim).strip()
        if t_lim.startswith("A palavra '") and "foi checada" in t_lim:
            notas_palavra.append(t_lim)
            continue
        m_pal = re.search(r"Palavras candidatas da política encontradas, mas a IA classificou como permitido:\s*(.+)$", t_lim)
        if m_pal:
            itens_p = re.findall(r"'([^']+)'\s*\(([^)]+)\)", m_pal.group(1))
            if itens_p:
                notas_palavra.extend(f"A palavra '{pal}' foi checada e não indica {rotulo(pol)} proibido." for pal, pol in itens_p[:2])
    nota_palavra = " ".join(dict.fromkeys(notas_palavra))
    ev_pol = _ev_por_criterio(r, "risco", "politica_produtos")
    chips_cat = _dedup_chips([chip_fonte(ev_pol[0])]) if ev_pol else []

    # 2. Reputação (Reclame Aqui + Consumidor.gov + Procon-SP + Avaliações no site)
    rep = r.get("reputacao") if isinstance(r.get("reputacao"), dict) else {}
    ra = rep.get("reclame_aqui") or {}
    cg = rep.get("consumidor_gov") or {}
    procon = rep.get("procon_sp") or {}
    op_site = rep.get("opiniao_site") or {}

    partes_rep = []
    chips_rep: list[dict | None] = []
    nao_verificado = []
    link_ra_manual = None
    links_ra_acao: list[dict] = []

    nome_busca_ra = str(r.get("nome_loja") or "").strip()
    if not nome_busca_ra or nome_busca_ra.lower() == "desconhecido":
        dom_ra = str(r.get("dominio") or "").strip()
        nome_busca_ra = dom_ra.split(".")[0] if dom_ra and dom_ra != "desconhecido" else str(ra.get("slug") or "")
    url_busca_ra = ra.get("url_busca") or (
        f"https://www.reclameaqui.com.br/busca/?q={quote_plus(nome_busca_ra)}" if nome_busca_ra else "https://www.reclameaqui.com.br/"
    )
    url_google_ra = ra.get("url_google") or (
        f"https://www.google.com/search?q={quote_plus(f'site:reclameaqui.com.br/empresa {nome_busca_ra}')}" if nome_busca_ra else ""
    )

    if procon.get("encontrado"):
        partes_rep.append("Consta na lista 'Evite esses Sites' do Procon-SP.")
        ev_pr = _ev_por_fonte(r, "Procon")
        if ev_pr:
            chips_rep.append(chip_fonte(ev_pr))

    if ra.get("status_coleta") in ("ok", "manual"):
        ra_det = []
        if ra.get("classificacao") and ra["classificacao"] != "desconhecido":
            ra_det.append(ra["classificacao"])
        if ra.get("nota_geral") is not None:
            ra_det.append(f"nota {ra['nota_geral']}/10")
        if ra.get("taxa_resolvidas_pct") is not None:
            ra_det.append(f"{ra['taxa_resolvidas_pct']}% resolvidas")
        if ra.get("voltaria_negocio_pct") is not None:
            ra_det.append(f"{ra['voltaria_negocio_pct']}% voltariam a comprar")
        partes_rep.append(f"Reclame Aqui ({', '.join(ra_det)}).")
        ev_ra = _ev_por_fonte(r, "Reclame Aqui") or {"fonte": "Reclame Aqui", "url": ra.get("url", ""), "trecho": ", ".join(ra_det)}
        chips_rep.append(chip_fonte(ev_ra))
    else:
        partes_rep.append("Não conseguimos ler o Reclame Aqui automaticamente (acesso bloqueado).")
        nao_verificado.append("reputação no Reclame Aqui")
        if ra.get("selo_no_site") and ra.get("url"):
            # Link oficial confirmado no HTML da loja
            link_ra_manual = {"rotulo": "Abrir Reclame Aqui ↗", "url": _url_segura(ra.get("url_direta") or ra["url"])}
            links_ra_acao = [
                link_ra_manual,
                {"rotulo": "Buscar no Reclame Aqui ↗", "url": _url_segura(url_busca_ra)},
            ]
        else:
            # Slug não confirmado no site: evita 404 abrindo busca oficial do Reclame Aqui + busca direta no Google
            link_ra_manual = {"rotulo": "Buscar no Reclame Aqui ↗", "url": _url_segura(url_busca_ra)}
            links_ra_acao = [link_ra_manual]
            if url_google_ra:
                links_ra_acao.append({"rotulo": "Encontrar página exata (Google) ↗", "url": _url_segura(url_google_ra)})

    if cg.get("encontrado") and (cg.get("total_reclamacoes") or 0) > 0:
        partes_rep.append(
            f"No Consumidor.gov: {cg.get('taxa_resolvidas_pct')}% resolvidas "
            f"({cg.get('total_reclamacoes')} reclamações, satisfação {cg.get('satisfacao_1_5')}/5)."
        )
        ev_cg = _ev_por_fonte(r, "Consumidor.gov") or {"fonte": "Consumidor.gov.br", "url": cg.get("url", ""), "trecho": f"{cg.get('taxa_resolvidas_pct')}% resolvidas"}
        chips_rep.append(chip_fonte(ev_cg))
    else:
        partes_rep.append("Sem reclamações finalizadas encontradas no Consumidor.gov.")

    if op_site.get("nota_media") is not None:
        partes_rep.append(f"No próprio site exibe nota {op_site['nota_media']}/{op_site.get('escala_max') or 5}.")
    elif op_site.get("plataformas_avaliacao"):
        partes_rep.append(f"Usa {', '.join(op_site['plataformas_avaliacao'][:2])} no site.")

    rep_txt = " ".join(partes_rep)

    # 3. Dados da empresa
    cnpj_dados = s.get("cnpj_dados") or {}
    cnpj = s.get("cnpj")
    ev_cnpj = _ev_por_fonte(r, "BrasilAPI") or _ev_por_fonte(r, "CNPJ")
    chips_emp: list[dict | None] = []
    if cnpj and cnpj_dados.get("razao_social"):
        sit = str(cnpj_dados.get("situacao", "")).lower()
        sit_txt = "CNPJ ativo" if sit == "ativa" else f"CNPJ com situação {sit}"
        razao = str(cnpj_dados.get("razao_social")).strip().rstrip(".")
        porte_txt = _porte_legivel(cnpj_dados.get("porte", ""))
        emp_txt = f"{sit_txt}, {razao}{f', {porte_txt}' if porte_txt else ''}."
        if cnpj_dados.get("bate_marca") is False:
            emp_txt += " A razão social não bate diretamente com o nome da loja."
        if ev_cnpj:
            chips_emp.append(chip_fonte(ev_cnpj))
    elif cnpj:
        emp_txt = "CNPJ encontrado no site, mas sem confirmação na base pública."
    elif s.get("cnpj_invalido"):
        emp_txt = "Número de CNPJ exibido no site com dígitos verificadores inválidos."
    else:
        emp_txt = "Nenhum CNPJ identificado nas páginas coletadas."

    # 4. Sinais de fraude
    suspeitos = s.get("sinais_suspeitos") or []
    sb = s.get("safe_browsing") or {}
    sb_nao_verif = any("safe browsing não verificado" in str(l).lower() for l in (r.get("limitacoes") or []))
    if sb.get("ameacas"):
        fraude_txt = f"Google Safe Browsing sinalizou ameaças ({', '.join(sb['ameacas'])})."
    elif suspeitos:
        fraude_txt = f"Sinais encontrados: {_juntar_lista_pt([rotulo(str(x)) for x in suspeitos[:4]])}."
    else:
        fraude_txt = "Nenhum sinal encontrado."
    if sb_nao_verif:
        fraude_txt += " Safe Browsing não verificado."
        nao_verificado.append("Google Safe Browsing")
    ev_susp = _ev_por_criterio(r, "risco", "atividade_suspeita")
    chips_fraude = _dedup_chips([chip_fonte(ev_susp[0])]) if ev_susp else []

    if cob_pol.get("parcial") or not cob_pol:
        nao_verificado.append("catálogo completo (sitemap indisponível)")

    linhas = [
        {"rotulo": "Categoria do produto", "texto": cat_txt, "nota_pequena": nota_palavra, "chips": chips_cat},
        {"rotulo": "Reputação", "texto": rep_txt, "link_acao": link_ra_manual, "links_acao": links_ra_acao, "chips": _dedup_chips(chips_rep)},
        {"rotulo": "Dados da empresa", "texto": emp_txt, "chips": _dedup_chips(chips_emp)},
        {"rotulo": "Sinais de fraude", "texto": fraude_txt, "chips": chips_fraude},
        {"rotulo": "Cobertura da política", "texto": f"{cob_pol_texto}.", "chips": []},
    ]

    return {
        "lente": "RISCO",
        "pergunta": "Dá para confiar?",
        "veredito": veredito,
        "linhas": linhas,
        "alertas": alertas_trad,
        "nao_verificado": nao_verificado,
        "politica_cobertura": cob_pol_texto,
    }


def limitacoes(r: dict) -> list[str]:
    """Limitações em linguagem simples, sem duplicatas e sem jargão técnico."""
    saida, vistos = [], set()

    def _add(frase: str):
        f = frase.strip()
        chave = f.lower()
        if f and chave not in vistos:
            vistos.add(chave)
            saida.append(f)

    for raw in (r.get("limitacoes") or []):
        t = str(raw or "").strip()
        low = t.lower()
        # Itens puramente técnicos vão para o expander "Detalhes técnicos"
        if low.startswith("citação da ia descartada"):
            continue
        if low.startswith("página extra não coletada"):
            continue
        if low.startswith("critérios de "):
            continue
        if low.startswith("palavras candidatas da política"):
            continue
        if low.startswith("a palavra '") and "foi checada" in low:
            _add(t)
            continue
        if "catálogo verificado só parcialmente" in low:
            _add("Catálogo verificado só parcialmente (sitemap indisponível ou não encontrado).")
            continue
        if low.startswith("reclame aqui ("):
            _add("Reclame Aqui não pôde ser consultado automaticamente (acesso bloqueado pelo site).")
            continue
        if "safe browsing não verificado" in low:
            _add("Google Safe Browsing não foi verificado (sem chave configurada).")
            continue
        if "sem reclamações finalizadas no consumidor.gov" in low:
            _add("Não encontramos reclamações finalizadas para esta empresa no Consumidor.gov.")
            continue
        if low.startswith("fit de produtos = hipótese"):
            _add("As sugestões de produtos Appmax são hipóteses baseadas em sinais públicos; não conhecemos volume, abandono, recusa ou fraude reais.")
            continue
        if "pouco texto visível no html" in low:
            _add("O site depende bastante de JavaScript, então parte das informações pode não ter ficado visível na coleta automática.")
            continue
        if low.startswith("sem ia ("):
            _add("Esta análise rodou sem IA; apenas sinais automáticos do site e bases públicas foram usados.")
            continue
        # Remove URLs longas caso sobrem em alguma limitação
        limpa = re.sub(r"\s*\(https?://[^)]+\)", "", t).strip()
        _add(limpa)

    return saida


def detalhes_tecnicos(r: dict) -> dict:
    """Agrupa dados técnicos para o expander 'Detalhes técnicos' no rodapé."""
    citacoes_descartadas = []
    paginas_erro = []
    criterios_fora = []

    for raw in (r.get("limitacoes") or []):
        t = str(raw or "").strip()
        if t.startswith("Citação da IA descartada"):
            # Traduz o nome do campo descartado
            m = re.search(r":\s*([a-z0-9_]+)\s*:\s*(.*)$", t)
            if m:
                campo = rotulo(m.group(1))
                citacoes_descartadas.append(f"{campo.capitalize()}: trecho citado pela IA não foi encontrado literalmente no site.")
            else:
                citacoes_descartadas.append(t)
        elif t.startswith("Página extra não coletada"):
            m = re.search(r"\((https?://[^)]+)\):\s*(.*)$", t)
            if m:
                paginas_erro.append({"url": m.group(1), "url_curta": url_curta(m.group(1)), "motivo": m.group(2).strip()})
            else:
                paginas_erro.append({"url": "", "url_curta": "", "motivo": t})
        elif t.startswith("Critérios de "):
            m = re.match(r"^Critérios de (\w+) sem dado.*?:\s*(.+)$", t)
            if m:
                bloco = m.group(1)
                nomes = [rotulo(x.strip()) for x in m.group(2).split(",") if x.strip()]
                criterios_fora.append(f"{bloco.capitalize()}: {', '.join(nomes)}.")

    criterios_tabela = []
    if isinstance(r.get("criterios"), dict):
        for bloco, itens in r["criterios"].items():
            if not isinstance(itens, dict):
                continue
            for nome, c in itens.items():
                motivo_limpo = str(c.get("motivo") or "")
                for k, v in ROTULOS.items():
                    if "_" in k and k in motivo_limpo:
                        motivo_limpo = motivo_limpo.replace(k, v)
                ev0 = (c.get("evidencias") or [None])[0]
                criterios_tabela.append({
                    "bloco": bloco.capitalize(),
                    "criterio": rotulo(nome).capitalize(),
                    "nivel": "Sem dado" if c.get("nivel") is None else f"{c['nivel']}/5",
                    "motivo": motivo_limpo,
                    "trecho": limpar_trecho(ev0.get("trecho", "")) if isinstance(ev0, dict) else "",
                })

    evidencias_tabela = []
    for ev in (r.get("evidencias") or []):
        ch = chip_fonte(ev)
        if ch:
            evidencias_tabela.append(ch)

    return {
        "citacoes_descartadas": citacoes_descartadas,
        "paginas_nao_coletadas": paginas_erro,
        "criterios_fora_nota": criterios_fora,
        "criterios_tabela": criterios_tabela,
        "evidencias_tabela": evidencias_tabela,
        "modelo_ia": r.get("modelo_ia", ""),
        "versao_prompt": r.get("versao_prompt", ""),
    }


def modelo_painel(r: dict) -> dict:
    """Monta o modelo completo de tela para um lead (analisável ou não analisável)."""
    cab = resumo(r)
    if not cab["analisavel"]:
        rep = r.get("reputacao") if isinstance(r.get("reputacao"), dict) else {}
        cg = rep.get("consumidor_gov") or {}
        procon = rep.get("procon_sp") or {}
        extras_externos = []
        if procon.get("encontrado"):
            extras_externos.append("Alerta externo: consta na lista 'Evite esses Sites' do Procon-SP.")
        if cg.get("encontrado") and (cg.get("total_reclamacoes") or 0) > 0:
            extras_externos.append(
                f"Consumidor.gov ({cg.get('empresa')}): {cg.get('taxa_resolvidas_pct')}% de reclamações resolvidas "
                f"({cg.get('total_reclamacoes')} reclamações, satisfação {cg.get('satisfacao_1_5')}/5)."
            )
        ctx_web = (r.get("sinais_resumo") or {}).get("contexto_web") or r.get("contexto_web") or {}
        if isinstance(ctx_web, dict) and ctx_web.get("resumo"):
            mp_nota = " (opera como marketplace — alta probabilidade de catálogo de terceiros/restritos)" if ctx_web.get("eh_marketplace") else ""
            extras_externos.append(f"Pesquisa pública ({ctx_web.get('fonte', 'Web')}): {ctx_web['resumo']}{mp_nota}")
        return {
            "analisavel": False,
            "resumo": cab,
            "extras_externos": extras_externos,
            "limitacoes": limitacoes(r),
            "detalhes_tecnicos": detalhes_tecnicos(r),
        }

    return {
        "analisavel": True,
        "resumo": cab,
        "comercial": card_comercial(r),
        "suporte": card_suporte(r),
        "risco": card_risco(r),
        "notas_adicionais": str(r.get("notas_adicionais") or "").strip(),
        "editado_manualmente": bool(r.get("editado_manualmente")),
        "limitacoes": limitacoes(r),
        "detalhes_tecnicos": detalhes_tecnicos(r),
    }
