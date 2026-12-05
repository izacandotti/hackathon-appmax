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

PASTA_CONFIG = Path(__file__).parent / "config"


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
# Política de produtos (proibido / restrito / zona cinzenta)
# ---------------------------------------------------------------------------

def candidatos_politica(paginas_texto):
    """
    Busca as palavras de policies.json com fronteira de palavra.
    Só gera CANDIDATOS (ex.: 'arma' não casa com 'armário').
    Devolve [{nivel, id, palavra, url, trecho}].
    """
    pol = config("policies")
    grupos = [("proibido", g) for g in pol["proibidos"]] + \
             [("restrito", g) for g in pol["restritos"]] + \
             [("zona_cinzenta", g) for g in pol["zona_cinzenta"]]
    paginas_norm = [(url, texto, _sem_acentos_1para1(texto)) for url, texto in paginas_texto]
    achados = []
    for nivel, grupo in grupos:
        for palavra in grupo.get("palavras", []):
            p = palavra.strip()
            if not p:
                continue
            regex = re.compile(rf"(?<!\w){re.escape(_sem_acentos_1para1(p))}(?!\w)")
            for url, texto, norm in paginas_norm:
                m = regex.search(norm)
                if m:
                    trecho = texto[max(0, m.start() - 60): m.end() + 60]
                    achados.append({"nivel": nivel, "id": grupo["id"], "palavra": p, "url": url,
                                    "trecho": re.sub(r"\s+", " ", trecho).strip()})
                    break
    return achados


def _limite_ticket_elevado():
    """Lê o valor de 'preço mediano acima de R$ 10.000' do policies.json."""
    for g in config("policies")["restritos"]:
        if g["id"] == "ticket_elevado":
            m = re.search(r"R\$\s*([\d.]+)", g.get("regra", ""))
            if m:
                return float(m.group(1).replace(".", ""))
    return None


def avaliar_politica(s, paginas_texto):
    """
    Decide ok | revisao_humana | bloqueado.
    - Bloqueio SÓ com a categoria 'proibido' validada pela IA (trecho conferido).
    - Sem IA, palavras candidatas levam no máximo a 'revisao_humana'.
    Devolve {nivel_risco, criterio, alertas, candidatos, observacoes}.
    """
    candidatos = candidatos_politica(paginas_texto)
    cat = V(s, "categoria_risco") or {}
    cat_valor = cat.get("valor") if isinstance(cat, dict) else None
    cat_id = cat.get("id_politica") if isinstance(cat, dict) else None
    ev_cat = E(s, "categoria_risco")
    alertas, obs = [], []

    def alerta(texto, ev):
        alertas.append({"alerta": texto, "fonte": ev.get("fonte", "site"), "url": ev.get("url", ""), "trecho": ev.get("trecho", "")})

    # Contradição do kit: veículos são proibidos E restritos -> zona cinzenta.
    ids_veiculo = {"veiculos_automotores", "veiculos"}

    if cat_valor == "proibido" and ev_cat:
        if cat_id in ids_veiculo:
            alerta("Veículos: o kit lista como proibido e como restrito (contradição) → revisão humana", ev_cat[0])
            nivel_risco, crit = "revisao_humana", criterio(4, f"zona cinzenta: veículos ({cat_id})", ev_cat)
        else:
            alerta(f"Categoria PROIBIDA confirmada ({cat_id or 'sem id'})", ev_cat[0])
            nivel_risco, crit = "bloqueado", criterio(5, f"categoria proibida com trecho comprovando ({cat_id})", ev_cat)
    elif cat_valor == "restrito" and ev_cat:
        alerta(f"Categoria restrita ({cat_id or 'sem id'}): exige análise prévia", ev_cat[0])
        nivel_risco, crit = "revisao_humana", criterio(4, f"categoria restrita ({cat_id})", ev_cat)
    elif cat_valor == "zona_cinzenta" and ev_cat:
        alerta(f"Zona cinzenta ({cat_id or 'sem id'}): revisar política", ev_cat[0])
        nivel_risco, crit = "revisao_humana", criterio(3, f"zona cinzenta ({cat_id})", ev_cat)
    elif cat_valor == "permitido" and ev_cat:
        visadas = _contem_algum(texto_categorias(s), ["eletrônicos", "eletronicos", "celulares", "celular", "games", "informática"])
        nivel = 2 if visadas else 0
        nivel_risco = "ok"
        crit = criterio(nivel, "categoria permitida (IA, trecho conferido)" + (f"; histórico de contestação: {', '.join(visadas)}" if visadas else ""), ev_cat)
        if candidatos:
            obs.append("Palavras candidatas da política encontradas, mas a IA classificou como permitido: "
                       + "; ".join(f"'{c['palavra']}' ({c['id']})" for c in candidatos[:6]))
    else:
        # Sem classificação válida da IA: só palavras-chave (candidatos).
        if candidatos:
            nivel_risco = "revisao_humana"
            ev = [{"fonte": "site", "url": c["url"], "trecho": c["trecho"], "data": ""} for c in candidatos[:4]]
            crit = criterio(3, "palavras candidatas da política SEM confirmação da IA → revisão humana: "
                            + ", ".join(f"'{c['palavra']}' ({c['nivel']}/{c['id']})" for c in candidatos[:6]), ev)
            for c in candidatos[:5]:
                alerta(f"Candidato a {c['nivel']} ({c['id']}): palavra '{c['palavra']}' — confirmar manualmente",
                       {"fonte": "site", "url": c["url"], "trecho": c["trecho"]})
        elif texto_suficiente(s):
            nivel_risco = "ok"
            crit = criterio(0, "nenhuma palavra-chave da política encontrada (sem confirmação da IA)", E(s, "titulo"))
        else:
            nivel_risco = "ok"
            crit = criterio(None, "texto insuficiente para avaliar a categoria de produto")

    # Ticket elevado (restrito por regra de preço)
    limite = _limite_ticket_elevado()
    mediana = (V(s, "precos") or {}).get("mediana")
    if limite and mediana and mediana > limite:
        ev = E(s, "precos")[0]
        alerta(f"Ticket elevado: preço mediano R$ {mediana:,.2f} acima de R$ {limite:,.0f} (restrito)", ev)
        if nivel_risco == "ok":
            nivel_risco = "revisao_humana"
            crit = criterio(4, "ticket elevado (restrito)", E(s, "precos"))

    return {"nivel_risco": nivel_risco, "criterio": crit, "alertas": alertas,
            "candidatos": candidatos, "observacoes": obs}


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

    # Montar chip curto e editorial (ex.: "“10% OFF no Pix”" quando há citação específica útil)
    chip = rotulo
    if chave == "desconto_pix":
        m_pct = re.search(r"(\d{1,2}\s*%\s*(?:de\s*desconto|off)[^,.;\n]{0,20}|\bpix[^,.;\n]{0,20}\d{1,2}\s*%)", trecho, re.I)
        if m_pct:
            chip = f"“{m_pct.group(0).strip()}”"
    elif chave == "parcelamento_longo":
        m_parc = re.search(r"(?:at[ée]\s*)?\d{1,2}\s*x(?:\s*sem juros)?", trecho, re.I)
        if m_parc:
            chip = f"“{m_parc.group(0).strip()}”"
    elif chave == "plataforma_integravel":
        m_plat = re.search(r"(VTEX|Shopify|Nuvemshop|Tray|Magento|WooCommerce|Loja Integrada|Salesforce|Wix)", trecho, re.I)
        if m_plat:
            chip = f"Plataforma {m_plat.group(1)}"
    elif chave == "tem_planos_ou_clube":
        curto = re.sub(r"\s+", " ", trecho)[:34].strip(" .,-|")
        if curto:
            chip = f"“{curto}”"
    elif chave == "marketplace_multivendedor":
        curto = re.sub(r"\s+", " ", trecho)[:34].strip(" .,-|")
        if curto and not curto.lower().startswith("ícone"):
            chip = f"“{curto}”"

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
