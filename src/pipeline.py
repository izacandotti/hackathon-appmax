"""
pipeline.py — uma URL entra, um raio-x sai.

analyze_url(url, id_linha) junta scraper + analyzer + scoring e devolve um
dicionário no formato de contract.py. Qualquer erro vira um resultado com
status e motivo: o lote nunca para por causa de uma URL.

Uso na linha de comando (demo de reserva):
    python pipeline.py https://www.loja.com.br
    python pipeline.py https://www.loja.com.br --sem-ia --sem-externas
"""

import concurrent.futures
import html as html_lib
import json
import re
import sys
import traceback

import analyzer
import scoring
import scraper
from contract import (CAMPOS, DESCONHECIDO, STATUS_ERRO_ANALISE, STATUS_INVALIDA,
                      STATUS_OK, STATUS_REDE_SOCIAL, resultado_erro, resultado_vazio)


# ---------------------------------------------------------------------------
# Juntar sinais do site, da IA e das fontes externas num só dicionário
# ---------------------------------------------------------------------------

def _ev_ia(sinal, data):
    """Evidência de um sinal da IA (trecho já conferido no analyzer)."""
    return {"fonte": "site (extraído pela IA)", "url": sinal.get("url") or "",
            "trecho": str(sinal.get("evidencia") or "")[:200], "data": data}


def _verdadeiro(valor):
    return valor not in (None, "", "desconhecido", False, [], {}, "false")


def montar_sinais(det, ia, externos):
    """
    det: sinais determinísticos (combinados); ia: saída de analyzer.extract_signals;
    externos: sinais das fontes externas (já no formato {valor, evidencias}).
    Regra: sinal determinístico vale primeiro; a IA completa o que faltou.
    """
    s = {k: dict(v) for k, v in det.items()}
    dados = ia.get("dados", {}) if ia.get("status_ia") == "ok" else {}
    data = ia.get("data", "")

    def da_ia(campo_ia, nome, converter=lambda v: v, sobrescrever=False):
        sinal = dados.get(campo_ia)
        if not isinstance(sinal, dict) or not sinal.get("evidencia") or not _verdadeiro(sinal.get("valor")):
            return
        if nome in s and not sobrescrever:
            return
        valor = converter(sinal["valor"])
        if valor is None:
            return
        s[nome] = {"valor": valor, "evidencias": [_ev_ia(sinal, data)]}

    def inteiro(v):
        try:
            return int(float(str(v).replace("%", "").replace("x", "").strip()))
        except ValueError:
            return None

    def _faixa_preco(v):
        if not isinstance(v, dict):
            return None
        convertido = {}
        for k in ("min", "mediana", "max"):
            val = v.get(k)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                convertido[k] = round(float(val), 2)
        return convertido if convertido else None

    da_ia("nome_loja", "nome_loja")
    da_ia("segmento", "segmento")
    da_ia("categorias_produtos", "categorias", lambda v: v if isinstance(v, list) else [str(v)])
    da_ia("produto_fisico_ou_digital", "fisico_digital",
          lambda v: str(v).strip().lower() if str(v).strip().lower() in ("fisico", "digital", "misto") else None)
    da_ia("publico_alvo", "publico_alvo")
    da_ia("faixa_preco", "precos", _faixa_preco)
    da_ia("parcelamento_max", "parcelamento_max", inteiro)
    da_ia("desconto_pix", "desconto_pix", inteiro)
    da_ia("tem_planos_ou_clube", "planos_clube")
    da_ia("vende_whatsapp_redes", "vende_redes")
    da_ia("marketplace_multivendedor", "marketplace")
    da_ia("lojas_fisicas", "lojas_fisicas")
    da_ia("prazo_entrega", "prazo_entrega")
    da_ia("sinais_dropshipping", "dropshipping")
    # políticas retornadas pela IA complementam o que o scraper achou
    pol_ia = dados.get("politicas")
    if isinstance(pol_ia, dict) and pol_ia.get("evidencia") and isinstance(pol_ia.get("valor"), dict):
        extras = {k: True for k, v in pol_ia["valor"].items() if v is True}
        if extras:
            if "politicas" in s and isinstance(s["politicas"].get("valor"), dict):
                s["politicas"]["valor"] = {**extras, **s["politicas"]["valor"]}
                if len(s["politicas"]["evidencias"]) < 3:
                    s["politicas"]["evidencias"] = list(s["politicas"]["evidencias"]) + [_ev_ia(pol_ia, data)]
            else:
                s["politicas"] = {"valor": extras, "evidencias": [_ev_ia(pol_ia, data)]}
    da_ia("categoria_risco", "categoria_risco", sobrescrever=True)
    # categoria_risco guarda também id_politica, vende (sim|nao|incerto) e item_isolado
    if "categoria_risco" in s and isinstance(dados.get("categoria_risco"), dict):
        cr = dados["categoria_risco"]
        s["categoria_risco"]["valor"] = {
            "valor": str(cr.get("valor", "")).strip().lower(),
            "id_politica": cr.get("id_politica"),
            "vende": str(cr.get("vende") or "sim").strip().lower(),
            "item_isolado": cr.get("item_isolado"),
        }
    # listas (cada item com trecho conferido)
    for campo, nome in (("sinais_suspeitos", "sinais_suspeitos"), ("duvidas_suporte_esperadas", "duvidas_suporte")):
        itens = dados.get(campo) or []
        if itens:
            valor = [i.get("tipo") or i.get("tema") for i in itens] if nome == "sinais_suspeitos" else itens
            s[nome] = {"valor": valor, "evidencias": [_ev_ia(i, data) for i in itens]}
    if dados and "sinais_suspeitos" not in s:
        s["sinais_suspeitos"] = {"valor": [], "evidencias": []}  # IA olhou e não achou nada

    s.update(externos)
    # Se pesquisa pública (Wikipedia/DuckDuckGo) identificar que é marketplace e o site não sinalizou, propaga
    ctx_web = (externos.get("contexto_web") or {}).get("valor") if isinstance(externos.get("contexto_web"), dict) else None
    if isinstance(ctx_web, dict) and ctx_web.get("eh_marketplace") and "marketplace" not in s:
        s["marketplace"] = {
            "valor": True,
            "evidencias": list((externos.get("contexto_web") or {}).get("evidencias") or []),
        }
    return s


# ---------------------------------------------------------------------------
# Fontes externas (Etapa B)
# ---------------------------------------------------------------------------

def coletar_externos(info, s):
    """Consulta as fontes externas. Devolve (sinais_externos, fontes_consultadas, limitacoes, alertas)."""
    if not hasattr(scraper, "consultar_fontes_externas"):
        return {}, [], ["Fontes externas (CNPJ, idade do domínio, Procon, reputação) ainda não implementadas."], []
    return scraper.consultar_fontes_externas(info, s)


# ---------------------------------------------------------------------------
# Função principal
# ---------------------------------------------------------------------------

def analyze_url(url, id_linha=None, usar_ia=True, usar_externas=True):
    """Analisa uma URL. Nunca lança exceção."""
    try:
        return _analisar(url, id_linha, usar_ia, usar_externas)
    except Exception as e:  # rede de segurança: nada derruba o lote
        r = resultado_erro(id_linha, url, STATUS_ERRO_ANALISE, f"{type(e).__name__}: {e}")
        r["limitacoes"].append("Detalhe técnico: " + traceback.format_exc(limit=3).replace("\n", " | ")[-500:])
        return r



def analyze_manual_text(url, conteudo_manual, id_linha=None, usar_ia=True, usar_externas=True):
    """
    Analisa uma URL usando texto ou HTML copiado manualmente pelo usuário no navegador
    (para sites que retornam bloqueio 403/WAF na coleta automatizada, sem contornar bloqueio).
    Nunca lança exceção.
    """
    try:
        info = scraper.normalize_url(url)
        if info["tipo"] == "invalida":
            return resultado_erro(id_linha, url, STATUS_INVALIDA, info["motivo"])
        if info["tipo"] == "rede_social":
            r = resultado_erro(id_linha, url, STATUS_REDE_SOCIAL, info["motivo"])
            r["url_normalizada"] = info["url_normalizada"]
            return r

        bruto = (conteudo_manual or "").strip()
        if len(bruto) < 40:
            return resultado_erro(id_linha, url, STATUS_ERRO_ANALISE,
                                  "conteúdo manual muito curto (cole o texto completo da página aberta no navegador)")
        parece_html = "<html" in bruto.lower() or "<body" in bruto.lower() or "<div" in bruto.lower()
        html_doc = bruto if parece_html else f"<html><body><main>{html_lib.escape(bruto)}</main></body></html>"
        paginas = [{"url": info["url_normalizada"], "url_pedida": info["url_normalizada"],
                    "html": html_doc, "status_http": 200}]
        limitacoes = [
            "Coleta do site feita manualmente pelo usuário no navegador (site recusou acesso automatizado / HTTP 403)."
        ]
        return _analisar_paginas(url, id_linha, info, info["url_normalizada"], paginas, limitacoes,
                                 usar_ia=usar_ia, usar_externas=usar_externas, fonte_site="site (coleta manual)")
    except Exception as e:
        r = resultado_erro(id_linha, url, STATUS_ERRO_ANALISE, f"{type(e).__name__}: {e}")
        r["limitacoes"].append("Detalhe técnico: " + traceback.format_exc(limit=3).replace("\n", " | ")[-500:])
        return r



def _analisar(url, id_linha, usar_ia, usar_externas):
    # 1. Normalizar
    info = scraper.normalize_url(url)
    if info["tipo"] == "invalida":
        return resultado_erro(id_linha, url, STATUS_INVALIDA, info["motivo"])
    if info["tipo"] == "rede_social":
        r = resultado_erro(id_linha, url, STATUS_REDE_SOCIAL, info["motivo"])
        r["url_normalizada"] = info["url_normalizada"]
        return r


    # 2. Coletar o site
    coleta = scraper.fetch(info)
    if not coleta["ok"]:
        r = resultado_erro(id_linha, url, coleta["status"], coleta["motivo"])
        r["url_normalizada"] = info["url_normalizada"]
        r["dominio"] = info["dominio"]
        # Mesmo com site bloqueado/fora do ar, podemos consultar fontes externas públicas (RDAP/Wayback, Procon-SP)
        # para dar contexto sem inventar notas do site.
        if usar_externas:
            externos, fontes_ext, lim_ext, alertas_ext = coletar_externos(info, {})
            r["alertas"] = alertas_ext
            r["limitacoes"] = list(r["limitacoes"]) + lim_ext
            r["reputacao"] = scoring.resumo_reputacao_opiniao(externos)
            if isinstance(externos.get("contexto_web"), dict):
                r["contexto_web"] = externos["contexto_web"].get("valor") or {}
            evs = []
            for v in externos.values():
                evs.extend(v.get("evidencias", []))
            r["evidencias"] = evs
        return r


    return _analisar_paginas(
        url, id_linha, info, coleta.get("url_final") or info["url_normalizada"],
        coleta["paginas"], list(coleta["limitacoes"]),
        usar_ia=usar_ia, usar_externas=usar_externas, fonte_site="site",
    )


def _analisar_paginas(url, id_linha, info, url_final, paginas, limitacoes, usar_ia, usar_externas, fonte_site="site"):
    r = resultado_vazio(id_linha, url)
    r["url_normalizada"] = url_final
    r["dominio"] = info["dominio"]
    alertas = []

    # 3. Sinais determinísticos + textos
    det = scraper.combinar_sinais([scraper.sinais_deterministicos(p["html"], p["url"]) for p in paginas])
    if fonte_site != "site":
        for v in det.values():
            for ev in v.get("evidencias", []):
                if ev.get("fonte") == "site":
                    ev["fonte"] = fonte_site
    textos_completos = [(p["url"], scraper.texto_visivel(p["html"])) for p in paginas]
    textos_ia = [(p["url"], scraper.texto_limpo(p["html"])) for p in paginas]
    if det.get("_tamanho_texto", {}).get("valor", 0) < scoring.config("scoring")["limiares"]["texto_minimo_para_ausencia"]:
        limitacoes.append("Pouco texto visível no HTML (site provavelmente depende de JavaScript): "
                          "ausência de sinais não foi usada como evidência.")
    if det.get("injecao"):
        ev = det["injecao"]["evidencias"][0]
        alertas.append({"alerta": "Texto no site tenta dar instruções à IA (tratado como dado, sem efeito na nota)",
                        "fonte": fonte_site, "url": ev["url"], "trecho": ev["trecho"]})

    # 4 e 5. Fontes externas + IA + Sitemap (varredura de catálogo para política) em PARALELO
    externos, fontes_ext, lim_ext, alertas_ext = ({}, [], ["Fontes externas desligadas nesta execução."], [])
    ia = {"status_ia": "desligada", "motivo": "IA desligada nesta execução", "dados": {},
          "descartados": [], "alertas_injecao": [], "modelo": "", "versao_prompt": analyzer.VERSAO_PROMPT}
    info_sitemap = {"ok": False, "status": "indisponivel", "motivo": "coleta manual sem sitemap",
                    "arquivos_lidos": 0, "total_sub_sitemaps": 0, "urls": []}

    # Passa os candidatos de política (Etapas 1-2) para a IA avaliar no contexto do catálogo, sem poluir `det`
    cands_pol = scoring.candidatos_politica(textos_completos)
    det_para_ia = dict(det)
    if cands_pol:
        det_para_ia["candidatos_politica"] = {
            "valor": [
                {
                    "id_politica": c["id"],
                    "nivel_regra": c["nivel"],
                    "palavra": c["palavra"],
                    "trecho": c["trecho"][:160],
                }
                for c in cands_pol[:10]
            ]
        }

    coletar_sm = fonte_site == "site"
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        fut_ext = pool.submit(coletar_externos, info, det) if usar_externas else None
        fut_ia = pool.submit(analyzer.extract_signals, r["url_normalizada"], textos_ia, det_para_ia) if usar_ia else None
        fut_sm = (
            pool.submit(
                scraper.coletar_sitemap,
                r["url_normalizada"],
                info["dominio"],
                priorizar_fn=scoring.priorizar_subsitemaps,
            )
            if coletar_sm else None
        )
        if fut_ext is not None:
            externos, fontes_ext, lim_ext, alertas_ext = fut_ext.result()
        if fut_ia is not None:
            ia = fut_ia.result()
        if fut_sm is not None:
            try:
                info_sitemap = fut_sm.result()
            except Exception as e:
                info_sitemap = {"ok": False, "status": "indisponivel", "motivo": str(e),
                                "arquivos_lidos": 0, "total_sub_sitemaps": 0, "urls": []}

    # Varredura de menu (todos os links da home, inclusive ocultos) + sitemap para política de produtos
    links_menu = scraper.extrair_links_menu(paginas[0]["html"], paginas[0]["url"], info["dominio"]) if paginas else []
    politica_cobertura = scoring.montar_cobertura_politica(len(paginas), len(links_menu), info_sitemap)
    cands_catalogo_dict = scoring.candidatos_catalogo_politica(
        links_menu,
        info_sitemap.get("urls") or [],
        total_sub_sitemaps=info_sitemap.get("total_sub_sitemaps") or 0,
    )

    # Confirmação de catálogo: baixa no máximo 1 página de categoria/produto por id_politica com indício
    ids_home_pol = {c["id"] for c in cands_pol}
    cat_ia_home = (ia.get("dados") or {}).get("categoria_risco") or {}
    cat_ia_valor = str(cat_ia_home.get("valor") or "").strip().lower() if isinstance(cat_ia_home, dict) else ""

    prio_nivel = {"restrito": 0, "proibido": 1, "zona_cinzenta": 2}
    cands_cat_lista = sorted(
        cands_catalogo_dict.values(),
        key=lambda c: (prio_nivel.get(c.get("nivel"), 3), -c.get("qtd_urls_match", 0)),
    )
    achados_catalogo = []
    for cand in cands_cat_lista[:6]:
        item = dict(cand)
        item["pagina_baixada"] = False
        item["confirmacao_ia"] = {}
        # Se o mesmo id já foi visto na home e analisado pela IA principal, não precisa baixar página extra
        ja_avaliado_home = (cand["id"] in ids_home_pol and cat_ia_valor in ("permitido", "proibido", "restrito", "zona_cinzenta"))
        if coletar_sm and not ja_avaliado_home:
            pag_conf = scraper.baixar_pagina_confirmacao(cand["url"])
            if pag_conf.get("ok"):
                item["pagina_baixada"] = True
                if usar_ia:
                    item["confirmacao_ia"] = analyzer.confirmar_politica_catalogo(
                        pag_conf["url"], pag_conf["texto"], cand
                    )
        achados_catalogo.append(item)

    limitacoes += lim_ext
    alertas += alertas_ext
    ia_ok = ia["status_ia"] == "ok"
    if not ia_ok:
        limitacoes.append(f"Sem IA ({ia['motivo']}): análise só com sinais determinísticos; "
                          "segmento e categoria de risco não interpretados; confiança limitada a 'baixa'.")
    for d in ia.get("descartados", []):
        limitacoes.append(f"Citação da IA descartada (não existe no texto coletado): {d}")
    for a in ia.get("alertas_injecao", []):
        alertas.append({"alerta": f"Tentativa de instrução à IA detectada: {a}", "fonte": "site (IA)",
                        "url": info["url_normalizada"], "trecho": str(a)[:200]})

    # 6. Regras (det, derivados, fit, potencial e squad permanecem intactos!)
    s = montar_sinais(det, ia, externos)
    politica = scoring.avaliar_politica(
        s, textos_completos,
        achados_catalogo=achados_catalogo,
        politica_cobertura=politica_cobertura,
    )
    derivados = scoring.sinais_derivados(s)
    fit = scoring.fit_portfolio(s, derivados)
    niveis = scoring.nivel_por_criterio(s, fit, politica)
    notas = scoring.notas_finais(niveis)
    fontes = {"site"} | set(fontes_ext)
    cobertura, confianca, _ = scoring.cobertura_confianca(niveis, fontes, ia_ok)
    squad, justificativa = scoring.rotear_squad(s, cobertura)

    # 7. Montar o resultado no formato do contrato
    alertas += politica["alertas"]
    for nome, c in niveis["risco"].items():
        if c["nivel"] is not None and c["nivel"] >= 3 and nome != "politica_produtos":
            ev = (c["evidencias"] or [{}])[0]
            alertas.append({"alerta": f"Risco em {nome} (nível {c['nivel']}/5): {c['motivo']}",
                            "fonte": ev.get("fonte", "regras"), "url": ev.get("url", ""), "trecho": ev.get("trecho", "")})
    limitacoes += politica["observacoes"]
    limitacoes.append("Fit de produtos = hipótese baseada em sinais do site; não conhecemos volume, abandono, recusa ou fraude reais.")
    for bloco in ("potencial", "risco"):
        desconhecidos = [n for n, c in niveis[bloco].items() if c["nivel"] is None]
        if desconhecidos:
            limitacoes.append(f"Critérios de {bloco} sem dado (desconhecido, fora da nota): {', '.join(desconhecidos)}")

    evidencias, vistos = [], set()
    for bloco in ("potencial", "risco"):
        for c in niveis[bloco].values():
            for ev in c["evidencias"]:
                chave = (ev.get("url"), ev.get("trecho"))
                if ev.get("trecho") and chave not in vistos:
                    vistos.add(chave)
                    evidencias.append({"fonte": ev.get("fonte", "site"), "url": ev.get("url", ""),
                                       "trecho": ev.get("trecho", ""), "data": ev.get("data") or r["data_analise"]})

    r.update({
        "status": STATUS_OK,
        "segmento": V_txt(s, "segmento"),
        "potencial": notas["potencial"],
        "risco": notas["risco"],
        "cobertura": cobertura,
        "confianca": confianca,
        "nivel_risco": politica["nivel_risco"],
        "politica_achados": politica.get("politica_achados", ""),
        "politica_evidencias": politica.get("politica_evidencias", ""),
        "politica_cobertura": politica.get("politica_cobertura") or politica_cobertura,
        "squad": squad,
        "justificativa_squad": justificativa,
        "produtos_ordenados": fit,
        "pontos_suporte": scoring.pontos_suporte(s),
        "alertas": alertas,
        "reputacao": scoring.resumo_reputacao_opiniao(s),
        "evidencias": evidencias,
        "limitacoes": limitacoes,
        "versao_prompt": ia.get("versao_prompt", "v1"),
        # campos extras (não vão para o CSV, mas ajudam a tela e a auditoria)
        "criterios": niveis,
        "modelo_ia": ia.get("modelo", ""),
        "status_ia": ia["status_ia"],
        "nome_loja": V_txt(s, "nome_loja") if s.get("nome_loja") else V_txt(s, "titulo"),
        "sinais_resumo": {k: v["valor"] for k, v in s.items() if not k.startswith("_")},
    })
    return r



def V_txt(s, nome):
    """Valor de um sinal como texto, ou 'desconhecido'."""
    v = scoring.V(s, nome)
    return DESCONHECIDO if v in (None, "") else str(v)


def aplicar_reclame_aqui_manual(registro, dados_ra):
    """
    Aplica métricas do Reclame Aqui conferidas manualmente pelo analista a um resultado existente
    e recalcula reputação, risco, cobertura, confiança, pontos de suporte e alertas.
    """
    r = dict(registro)
    rep = dict(r.get("reputacao") or {}) if isinstance(r.get("reputacao"), dict) else {}
    ra_prev = dict(rep.get("reclame_aqui") or {})

    url_ra = str(dados_ra.get("url") or ra_prev.get("url") or "").strip()
    slug = str(ra_prev.get("slug") or "")
    if not slug and url_ra:
        m = __import__("re").search(r"reclameaqui\.com\.br/empresa/([a-z0-9._-]+)", url_ra, __import__("re").I)
        if m:
            slug = m.group(1)

    texto_colado = str(dados_ra.get("texto_colado") or "").strip()
    parsed = scraper.parsear_reclame_aqui_texto(texto_colado, url=url_ra) if texto_colado else {}
    parsed = parsed or {}

    def _flt(val):
        if val in (None, ""):
            return None
        try:
            return round(float(str(val).replace(",", ".").replace("%", "").strip()), 2)
        except ValueError:
            return None

    def _int(val):
        if val in (None, ""):
            return None
        try:
            return int(float(str(val).replace(".", "").replace(",", ".").strip()))
        except ValueError:
            return None

    ra_novo = {
        **ra_prev,
        "status_coleta": "manual",
        "slug": slug,
        "url": url_ra,
        "classificacao": (str(dados_ra.get("classificacao") or "").strip().upper() or parsed.get("classificacao") or "desconhecido"),
        "nota_geral": _flt(dados_ra.get("nota_geral")) if dados_ra.get("nota_geral") not in (None, "") else parsed.get("nota_geral"),
        "taxa_resolvidas_pct": _flt(dados_ra.get("taxa_resolvidas_pct")) if dados_ra.get("taxa_resolvidas_pct") not in (None, "") else parsed.get("taxa_resolvidas_pct"),
        "taxa_respondidas_pct": _flt(dados_ra.get("taxa_respondidas_pct")) if dados_ra.get("taxa_respondidas_pct") not in (None, "") else parsed.get("taxa_respondidas_pct"),
        "voltaria_negocio_pct": _flt(dados_ra.get("voltaria_negocio_pct")) if dados_ra.get("voltaria_negocio_pct") not in (None, "") else parsed.get("voltaria_negocio_pct"),
        "nota_consumidor": _flt(dados_ra.get("nota_consumidor")) if dados_ra.get("nota_consumidor") not in (None, "") else parsed.get("nota_consumidor"),
        "total_reclamacoes": _int(dados_ra.get("total_reclamacoes")) if dados_ra.get("total_reclamacoes") not in (None, "") else parsed.get("total_reclamacoes"),
        "motivo": "Métricas informadas via conferência manual no Reclame Aqui",
    }

    trecho = (
        f"Reclame Aqui (conferência manual, {ra_novo['classificacao']}): "
        f"nota {ra_novo['nota_geral'] if ra_novo['nota_geral'] is not None else '-'}, "
        f"resolvidas {ra_novo['taxa_resolvidas_pct'] if ra_novo['taxa_resolvidas_pct'] is not None else '-'}%, "
        f"respondidas {ra_novo['taxa_respondidas_pct'] if ra_novo['taxa_respondidas_pct'] is not None else '-'}%, "
        f"voltaria {ra_novo['voltaria_negocio_pct'] if ra_novo['voltaria_negocio_pct'] is not None else '-'}%"
    )
    ev_ra = {"fonte": "Reclame Aqui (manual)", "url": url_ra, "trecho": trecho, "data": scraper.agora()}

    # Monta sinais mínimos para recalcular resumo e critério reputacao
    s_rep = {
        "reclame_aqui": {"valor": ra_novo, "evidencias": [ev_ra]},
        "consumidor_gov": {"valor": rep.get("consumidor_gov") or {}, "evidencias": []},
        "opiniao_site": {"valor": rep.get("opiniao_site") or {}, "evidencias": []},
        "procon": {"valor": rep.get("procon_sp") or {}, "evidencias": []},
    }
    r["reputacao"] = scoring.resumo_reputacao_opiniao(s_rep)

    # Atualiza evidências e limpa limitação antiga de RA indisponível
    evs = [e for e in (r.get("evidencias") or []) if e.get("fonte") != "Reclame Aqui (manual)"]
    evs.insert(0, ev_ra)
    r["evidencias"] = evs
    r["limitacoes"] = [l for l in (r.get("limitacoes") or []) if not str(l).startswith("Reclame Aqui (")]

    # Recalcula critério reputacao + nota de risco + cobertura/confiança quando status == ok
    if r.get("status") == STATUS_OK and isinstance(r.get("criterios"), dict):
        criterios = {bloco: dict(itens) for bloco, itens in r["criterios"].items()}
        procon = rep.get("procon_sp") or {}
        if not procon.get("encontrado"):
            sol = ra_novo.get("taxa_resolvidas_pct")
            resp = ra_novo.get("taxa_respondidas_pct")
            cls_ra = str(ra_novo.get("classificacao") or "").upper()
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
            criterios.setdefault("risco", {})["reputacao"] = scoring.criterio(nivel, trecho, [ev_ra])
            r["criterios"] = criterios
            notas = scoring.notas_finais(criterios)
            r["potencial"] = notas["potencial"]
            r["risco"] = notas["risco"]
            fontes = {"site", "Reclame Aqui"}
            cobertura, confianca, _ = scoring.cobertura_confianca(criterios, fontes, r.get("status_ia") == "ok")
            r["cobertura"] = cobertura
            r["confianca"] = confianca
            if nivel is not None and nivel >= 3:
                alertas = [a for a in (r.get("alertas") or []) if a.get("fonte") != "Reclame Aqui (manual)"]
                alertas.append({"alerta": f"Reputação crítica no Reclame Aqui (nível {nivel}/5): {trecho}",
                                "fonte": "Reclame Aqui (manual)", "url": url_ra, "trecho": trecho})
                r["alertas"] = alertas
    return r



def aplicar_edicao_manual(registro, edicao):
    """
    Permite ao analista editar as informações extraídas de um card já gerado
    (inclusive logo após colar o conteúdo copiado do site na revisão manual)
    e adicionar mais informações ou texto extra do site, recalculando potencial,
    risco, política, squad, fit de portfólio, suporte e alertas.
    """
    r = dict(registro)
    url_ref = r.get("url_normalizada") or r.get("url_original") or ""
    dominio = r.get("dominio") or ""
    agora_iso = scraper.agora()

    def _ev_manual(trecho):
        return {
            "fonte": "Revisão manual (analista)",
            "url": url_ref,
            "trecho": str(trecho)[:200],
            "data": agora_iso,
        }

    # Reconstrói sinais `s` a partir do `sinais_resumo` já salvo no registro
    resumo_prev = dict(r.get("sinais_resumo") or {})
    s = {}
    for k, v in resumo_prev.items():
        if v is None or v == "" or v == "desconhecido":
            continue
        s[k] = {"valor": v, "evidencias": [_ev_manual(f"{k}: {str(v)[:140]}")]}
    s.setdefault("_tamanho_texto", {"valor": 3000, "evidencias": []})
    s.setdefault("https", {"valor": str(url_ref).startswith("https://"), "evidencias": [_ev_manual(f"URL final: {url_ref}")]})

    # Re-hidrata sinais de reputação existentes
    rep_prev = r.get("reputacao") if isinstance(r.get("reputacao"), dict) else {}
    if rep_prev.get("reclame_aqui"):
        s["reclame_aqui"] = {"valor": rep_prev["reclame_aqui"], "evidencias": []}
    if rep_prev.get("consumidor_gov"):
        cg_v = rep_prev["consumidor_gov"]
        ev_cg = [{"fonte": "Consumidor.gov.br", "url": cg_v.get("url", ""), "trecho": f"{cg_v.get('taxa_resolvidas_pct')}% resolvidas", "data": agora_iso}] if cg_v.get("encontrado") else []
        s["consumidor_gov"] = {"valor": cg_v, "evidencias": ev_cg}
    if rep_prev.get("procon_sp"):
        s["procon"] = {"valor": rep_prev["procon_sp"], "evidencias": []}
    if rep_prev.get("opiniao_site"):
        s["opiniao_site"] = {"valor": rep_prev["opiniao_site"], "evidencias": []}

    # Se o usuário colou texto adicional do site, extrai sinais determinísticos complementares
    texto_extra = str(edicao.get("texto_extra_site") or "").strip()
    paginas_extra = []
    if len(texto_extra) >= 20:
        parece_html = "<html" in texto_extra.lower() or "<div" in texto_extra.lower() or "<a " in texto_extra.lower()
        html_ex = texto_extra if parece_html else f"<html><body><main>{html_lib.escape(texto_extra)}</main></body></html>"
        det_ex = scraper.sinais_deterministicos(html_ex, url_ref)
        for k, v in det_ex.items():
            if not k.startswith("_") and k not in s:
                s[k] = v
        paginas_extra.append((url_ref, scraper.texto_visivel(html_ex)))

    # Aplica edições explícitas do analista
    nome_edit = str(edicao.get("nome_loja") or "").strip()
    if nome_edit:
        s["nome_loja"] = {"valor": nome_edit, "evidencias": [_ev_manual(f"Nome confirmado pelo analista: {nome_edit}")]}
        r["nome_loja"] = nome_edit

    seg_edit = str(edicao.get("segmento") or "").strip()
    if seg_edit:
        s["segmento"] = {"valor": seg_edit, "evidencias": [_ev_manual(f"Segmento informado pelo analista: {seg_edit}")]}
    elif "segmento" in edicao and edicao.get("segmento") == "":
        s.pop("segmento", None)

    # Categorias de produtos (aceita lista ou texto separado por vírgula / ponto e vírgula / quebra de linha)
    cats_edit: list[str] = []
    if "categorias" in edicao:
        raw_cats = edicao.get("categorias")
        if isinstance(raw_cats, list):
            brutas = [str(c).strip() for c in raw_cats]
        else:
            brutas = [c.strip() for c in re.split(r"[,;\n]+", str(raw_cats or ""))]
        vistas: set[str] = set()
        for c in brutas:
            if not c or c.lower() == "desconhecido":
                continue
            chave_c = c.lower()
            if chave_c not in vistas:
                vistas.add(chave_c)
                cats_edit.append(c)
        if cats_edit:
            s["categorias"] = {
                "valor": cats_edit,
                "evidencias": [_ev_manual(f"Categorias de produtos informadas pelo analista: {', '.join(cats_edit)}")],
            }
        else:
            s.pop("categorias", None)
    else:
        prev_cats = scoring.V(s, "categorias")
        if isinstance(prev_cats, list):
            cats_edit = [str(c).strip() for c in prev_cats if str(c).strip() and str(c).strip().lower() != "desconhecido"]

    pub_edit = str(edicao.get("publico_alvo") or "").strip()
    if pub_edit:
        s["publico_alvo"] = {"valor": pub_edit, "evidencias": [_ev_manual(f"Público-alvo informado pelo analista: {pub_edit}")]}
    elif "publico_alvo" in edicao and edicao.get("publico_alvo") == "":
        s.pop("publico_alvo", None)

    plat_edit = str(edicao.get("plataforma") or "").strip()
    if plat_edit:
        s["plataforma"] = {"valor": plat_edit, "evidencias": [_ev_manual(f"Plataforma informada pelo analista: {plat_edit}")]}
    elif "plataforma" in edicao and edicao.get("plataforma") == "":
        s.pop("plataforma", None)

    # CNPJ: se preenchido ou alterado, valida e consulta BrasilAPI para enriquecer porte/razão social
    if "cnpj" in edicao:
        cnpj_raw = re.sub(r"\D", "", str(edicao.get("cnpj") or ""))
        if len(cnpj_raw) == 14 and scraper.validar_cnpj(cnpj_raw):
            cnpj_antigo = re.sub(r"\D", "", str(resumo_prev.get("cnpj") or ""))
            s["cnpj"] = {"valor": cnpj_raw, "evidencias": [_ev_manual(f"CNPJ informado pelo analista: {cnpj_raw}")]}
            s.pop("cnpj_invalido", None)
            if cnpj_raw != cnpj_antigo or "cnpj_dados" not in s:
                res_cnpj, _ = scraper._consultar_cnpj(cnpj_raw, dominio, nome_edit or r.get("nome_loja", ""))
                if res_cnpj:
                    res_cnpj.pop("_fonte", None)
                    s["cnpj_dados"] = res_cnpj
        elif not cnpj_raw:
            s.pop("cnpj", None)
            s.pop("cnpj_dados", None)

    # Faixa de preço
    def _num_pos(v):
        if v in (None, ""):
            return None
        try:
            f = float(str(v).replace("R$", "").replace(".", "").replace(",", ".").strip()) if "," in str(v) else float(str(v).replace("R$", "").strip())
            return round(f, 2) if f > 0 else None
        except ValueError:
            return None

    p_min = _num_pos(edicao.get("preco_min"))
    p_max = _num_pos(edicao.get("preco_max"))
    if p_min is not None or p_max is not None:
        lo = p_min if p_min is not None else p_max
        hi = p_max if p_max is not None else p_min
        if lo > hi:
            lo, hi = hi, lo
        med = round((lo + hi) / 2.0, 2)
        s["precos"] = {
            "valor": {"min": lo, "mediana": med, "max": hi, "qtd": 2},
            "evidencias": [_ev_manual(f"Faixa de preço informada pelo analista: R$ {lo:.2f} a R$ {hi:.2f}")],
        }

    if edicao.get("parcelamento_max") not in (None, ""):
        try:
            parc = int(float(str(edicao["parcelamento_max"]).replace("x", "").strip()))
            if 1 <= parc <= 24:
                s["parcelamento_max"] = {"valor": parc, "evidencias": [_ev_manual(f"Parcelamento em até {parc}x (analista)")]}
        except ValueError:
            pass

    if isinstance(edicao.get("meios_pagamento"), list):
        meios_ok = [str(m).strip().lower() for m in edicao["meios_pagamento"] if str(m).strip().lower() in ("cartao", "pix", "boleto")]
        if meios_ok:
            s["meios_pagamento"] = {"valor": sorted(set(meios_ok)), "evidencias": [_ev_manual(f"Meios de pagamento (analista): {', '.join(meios_ok)}")]}
            s["tem_carrinho"] = {"valor": True, "evidencias": [_ev_manual("Venda online confirmada na revisão manual")]}

    # Flags booleanas (marketplace, lojas físicas, planos/assinatura)
    for campo_ed, chave_s, rot_ev in (
        ("marketplace", "marketplace", "Opera como marketplace"),
        ("lojas_fisicas", "lojas_fisicas", "Possui lojas físicas / presença nacional"),
        ("tem_planos_ou_clube", "planos_clube", "Oferece planos, clube ou assinatura"),
    ):
        if campo_ed in edicao and edicao[campo_ed] is not None:
            val_b = bool(edicao[campo_ed])
            if val_b:
                s[chave_s] = {"valor": True, "evidencias": [_ev_manual(f"{rot_ev} (confirmado pelo analista)")]}
            else:
                s.pop(chave_s, None)

    # Enquadramento na política de produtos (editável pelo analista)
    cat_risco_ed = str(edicao.get("categoria_risco") or "").strip().lower()
    desc_prod_ed = seg_edit or (", ".join(cats_edit[:4]) if cats_edit else r.get("segmento", ""))
    if cat_risco_ed in ("permitido", "zona_cinzenta", "restrito", "proibido"):
        s["categoria_risco"] = {
            "valor": {
                "valor": cat_risco_ed,
                "id_politica": edicao.get("id_politica") or None,
                "vende": "sim",
                "item_isolado": None,
            },
            "evidencias": [_ev_manual(f"Enquadramento definido pelo analista: {cat_risco_ed} ({desc_prod_ed})")],
        }
    elif seg_edit or cats_edit:
        # Se havia categoria_risco antiga como "desconhecido", limpa para reavaliar com os produtos informados
        cat_prev = scoring.V(s, "categoria_risco")
        if isinstance(cat_prev, dict) and str(cat_prev.get("valor") or "").strip().lower() in ("", "desconhecido"):
            s.pop("categoria_risco", None)
        # Checa também se o segmento/categorias informados contêm termos da política (ex.: patinete, réplica)
        texto_prod_manual = " ".join(x for x in [seg_edit, *cats_edit] if x).strip()
        if texto_prod_manual:
            paginas_extra.append((url_ref, texto_prod_manual))

    # Notas livres adicionais do analista
    notas_ad = str(edicao.get("notas_adicionais") or "").strip()
    r["notas_adicionais"] = notas_ad
    r["editado_manualmente"] = True

    # Recalcula política, fit, critérios, notas, cobertura, confiança, squad e suporte
    politica = scoring.avaliar_politica(
        s,
        paginas_extra,
        politica_cobertura=r.get("politica_cobertura") if isinstance(r.get("politica_cobertura"), dict) else None,
    )
    derivados = scoring.sinais_derivados(s)
    fit = scoring.fit_portfolio(s, derivados)
    niveis = scoring.nivel_por_criterio(s, fit, politica)
    notas = scoring.notas_finais(niveis)
    fontes = {"site", "Revisão manual"}
    if "cnpj_dados" in s:
        fontes.add("BrasilAPI CNPJ")
    if (rep_prev.get("consumidor_gov") or {}).get("encontrado"):
        fontes.add("Consumidor.gov.br")
    cobertura, confianca, _ = scoring.cobertura_confianca(niveis, fontes, True)
    squad, justificativa = scoring.rotear_squad(s, cobertura)

    alertas = list(politica["alertas"])
    for nome, c in niveis["risco"].items():
        if c["nivel"] is not None and c["nivel"] >= 3 and nome != "politica_produtos":
            ev = (c["evidencias"] or [{}])[0]
            alertas.append({
                "alerta": f"Risco em {nome} (nível {c['nivel']}/5): {c['motivo']}",
                "fonte": ev.get("fonte", "regras"),
                "url": ev.get("url", ""),
                "trecho": ev.get("trecho", ""),
            })

    evs = list(r.get("evidencias") or [])
    if cats_edit:
        evs = [e for e in evs if not str(e.get("trecho", "")).startswith("Categorias de produtos informadas pelo analista:")]
        evs.insert(0, _ev_manual(f"Categorias de produtos informadas pelo analista: {', '.join(cats_edit)}"))
    if seg_edit:
        evs = [e for e in evs if not str(e.get("trecho", "")).startswith("Segmento informado pelo analista:")]
        evs.insert(0, _ev_manual(f"Segmento informado pelo analista: {seg_edit}"))
    if notas_ad:
        evs = [e for e in evs if not str(e.get("trecho", "")).startswith("Nota do analista:")]
        evs.insert(0, _ev_manual(f"Nota do analista: {notas_ad}"))

    seg_final = V_txt(s, "segmento")
    if seg_final == DESCONHECIDO and cats_edit:
        seg_final = ", ".join(cats_edit[:4])

    r.update({
        "status": STATUS_OK,
        "segmento": seg_final,
        "potencial": notas["potencial"],
        "risco": notas["risco"],
        "cobertura": cobertura,
        "confianca": confianca,
        "nivel_risco": politica["nivel_risco"],
        "politica_achados": politica.get("politica_achados", ""),
        "politica_evidencias": politica.get("politica_evidencias", ""),
        "squad": squad,
        "justificativa_squad": justificativa,
        "produtos_ordenados": fit,
        "pontos_suporte": scoring.pontos_suporte(s),
        "alertas": alertas,
        "reputacao": scoring.resumo_reputacao_opiniao(s),
        "evidencias": evs,
        "criterios": niveis,
        "sinais_resumo": {k: v["valor"] for k, v in s.items() if not k.startswith("_")},
    })
    return r

# ---------------------------------------------------------------------------
# Linha de comando
# ---------------------------------------------------------------------------

def resumo_texto(r):
    """Resumo em português para a demo."""
    linhas = [f"Raio-X 360 — {r['url_original']}",
              f"Status: {r['status']}" + (f" ({r['motivo_erro']})" if r.get("motivo_erro") else "")]
    if r["status"] == STATUS_OK:
        linhas += [
            f"Loja: {r.get('nome_loja', DESCONHECIDO)} | Segmento: {r['segmento']}",
            f"Potencial: {r['potencial']} | Risco: {r['risco']} | Cobertura: {r['cobertura']:.0%} | "
            f"Confiança: {r['confianca']} | Nível de risco: {r['nivel_risco']}",
            f"Squad: {r['squad']} — {r['justificativa_squad']}",
            "Produtos com fit: " + ("; ".join(f"{p['produto']} ({p['pontos']})" for p in r["produtos_ordenados"]) or "nenhum"),
            f"Alertas: {len(r['alertas'])} | Evidências: {len(r['evidencias'])}",
        ]
    linhas.append("Limitações:")
    linhas += [f"  - {l}" for l in r["limitacoes"]]
    return "\n".join(linhas)


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print("Uso: python pipeline.py <url> [--sem-ia] [--sem-externas]")
        sys.exit(1)
    resultado = analyze_url(args[0], id_linha="cli",
                            usar_ia="--sem-ia" not in sys.argv,
                            usar_externas="--sem-externas" not in sys.argv)
    print(json.dumps(resultado, ensure_ascii=False, indent=2, default=str))
    print("\n" + "=" * 70)
    print(resumo_texto(resultado))
    faltando = [c for c in CAMPOS if c not in resultado]
    if faltando:
        print("ATENÇÃO: campos do contrato faltando:", faltando)
