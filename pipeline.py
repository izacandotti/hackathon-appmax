"""
pipeline.py — uma URL entra, um raio-x sai.

analyze_url(url, id_linha) junta scraper + analyzer + scoring e devolve um
dicionário no formato de contract.py. Qualquer erro vira um resultado com
status e motivo: o lote nunca para por causa de uma URL.

Uso na linha de comando (demo de reserva):
    python pipeline.py https://www.loja.com.br
    python pipeline.py https://www.loja.com.br --sem-ia --sem-externas
"""

import html as html_lib
import json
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
    # categoria_risco guarda também o id da política
    if "categoria_risco" in s and isinstance(dados.get("categoria_risco"), dict):
        cr = dados["categoria_risco"]
        s["categoria_risco"]["valor"] = {"valor": str(cr.get("valor", "")).strip().lower(),
                                         "id_politica": cr.get("id_politica")}
    # listas (cada item com trecho conferido)
    for campo, nome in (("sinais_suspeitos", "sinais_suspeitos"), ("duvidas_suporte_esperadas", "duvidas_suporte")):
        itens = dados.get(campo) or []
        if itens:
            valor = [i.get("tipo") or i.get("tema") for i in itens] if nome == "sinais_suspeitos" else itens
            s[nome] = {"valor": valor, "evidencias": [_ev_ia(i, data) for i in itens]}
    if dados and "sinais_suspeitos" not in s:
        s["sinais_suspeitos"] = {"valor": [], "evidencias": []}  # IA olhou e não achou nada

    s.update(externos)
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
            if externos.get("reputacao_resumo"):
                r["reputacao"] = externos["reputacao_resumo"]["valor"]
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

    # 4. Fontes externas
    externos, fontes_ext, lim_ext, alertas_ext = ({}, [], ["Fontes externas desligadas nesta execução."], [])
    if usar_externas:
        externos, fontes_ext, lim_ext, alertas_ext = coletar_externos(info, det)
    limitacoes += lim_ext
    alertas += alertas_ext

    # 5. IA
    if usar_ia:
        ia = analyzer.extract_signals(r["url_normalizada"], textos_ia, det)
    else:
        ia = {"status_ia": "desligada", "motivo": "IA desligada nesta execução", "dados": {},
              "descartados": [], "alertas_injecao": [], "modelo": "", "versao_prompt": analyzer.VERSAO_PROMPT}
    ia_ok = ia["status_ia"] == "ok"
    if not ia_ok:
        limitacoes.append(f"Sem IA ({ia['motivo']}): análise só com sinais determinísticos; "
                          "segmento e categoria de risco não interpretados; confiança limitada a 'baixa'.")
    for d in ia.get("descartados", []):
        limitacoes.append(f"Citação da IA descartada (não existe no texto coletado): {d}")
    for a in ia.get("alertas_injecao", []):
        alertas.append({"alerta": f"Tentativa de instrução à IA detectada: {a}", "fonte": "site (IA)",
                        "url": info["url_normalizada"], "trecho": str(a)[:200]})

    # 6. Regras
    s = montar_sinais(det, ia, externos)
    politica = scoring.avaliar_politica(s, textos_completos)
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
        "squad": squad,
        "justificativa_squad": justificativa,
        "produtos_ordenados": fit,
        "pontos_suporte": scoring.pontos_suporte(s),
        "alertas": alertas,
        "reputacao": externos.get("reputacao_resumo", {}).get("valor", DESCONHECIDO) if externos else DESCONHECIDO,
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
