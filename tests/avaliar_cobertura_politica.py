"""
tests/avaliar_cobertura_politica.py — script de avaliação da varredura de catálogo
(sitemap + menu + confirmação) sobre casos de resposta conhecida.

Imprime acertos/erros por loja e a taxa de acerto consolidada (para levar ao pitch).
Uso:
    .venv/bin/python tests/avaliar_cobertura_politica.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import apresentacao
import scoring
import scraper


def _sinal_base(segmento, texto_cat, url):
    ev = [{"fonte": "site (extraído pela IA)", "url": url, "trecho": texto_cat, "data": "2026-12-05T13:45:00+00:00"}]
    return {
        "_tamanho_texto": {"valor": 3500, "evidencias": []},
        "titulo": {"valor": segmento, "evidencias": ev},
        "segmento": {"valor": segmento, "evidencias": ev},
        "categoria_risco": {
            "valor": {"valor": "permitido", "id_politica": None, "vende": "sim", "item_isolado": None},
            "evidencias": ev,
        },
    }


def executar_avaliacao():
    casos = [
        {
            "nome": "Netshoes (patinete no catálogo, página 403)",
            "esperado_nivel": "revisao_humana",
            "esperado_detalhe": "patinete",
            "esperado_parcial": False,
            "rodar": lambda: _caso_netshoes(),
        },
        {
            "nome": "Loja de ingressos (shows/eventos)",
            "esperado_nivel": "revisao_humana",
            "esperado_detalhe": "ingresso",
            "esperado_parcial": False,
            "rodar": lambda: _caso_ingressos(),
        },
        {
            "nome": "Loja de airsoft (réplica de arma)",
            "esperado_nivel": "bloqueado",
            "esperado_detalhe": "armas",
            "esperado_parcial": False,
            "rodar": lambda: _caso_airsoft(),
        },
        {
            "nome": "Loja de cosméticos (Sallve, catálogo limpo)",
            "esperado_nivel": "ok",
            "esperado_detalhe": "home, menu e sitemap",
            "esperado_parcial": False,
            "rodar": lambda: _caso_cosmeticos(),
        },
        {
            "nome": "Site sem sitemap (cobertura parcial)",
            "esperado_nivel": "ok",
            "esperado_detalhe": "catálogo verificado só parcialmente",
            "esperado_parcial": True,
            "rodar": lambda: _caso_sem_sitemap(),
        },
        {
            "nome": "Loja de eletrônicos com bateria (sem bloqueio por bateria)",
            "esperado_nivel": "ok",
            "esperado_detalhe": "home, menu e sitemap",
            "esperado_parcial": False,
            "rodar": lambda: _caso_bateria(),
        },
    ]

    acertos = 0
    print("=" * 86)
    print("AVALIAÇÃO DE COBERTURA DA POLÍTICA DE PRODUTOS (RAIO-X 360)")
    print("=" * 86)
    for c in casos:
        pol = c["rodar"]()
        nivel_obtido = pol["nivel_risco"]
        cob = pol.get("politica_cobertura") or {}
        parcial_obtido = bool(cob.get("parcial"))
        blob_check = (
            pol.get("politica_achados", "") + " " +
            pol.get("politica_evidencias", "") + " " +
            cob.get("texto", "") + " " +
            " ".join(pol.get("observacoes") or [])
        ).lower()

        ok = (
            nivel_obtido == c["esperado_nivel"]
            and parcial_obtido == c["esperado_parcial"]
            and c["esperado_detalhe"].lower() in blob_check
        )
        if ok:
            acertos += 1
        marca = "ACERTO" if ok else "ERRO  "
        print(f"[{marca}] {c['nome']}")
        print(f"         Esperado: {c['esperado_nivel']:<14} | Obtido: {nivel_obtido:<14} | {cob.get('texto', '')}")
        if pol["alertas"]:
            a0 = pol["alertas"][0]
            print(f"         Alerta:   {a0['alerta']}")
            print(f"         Prova:    {a0['trecho'][:110]}")
        elif pol["observacoes"]:
            print(f"         Nota:     {pol['observacoes'][0]}")

    total = len(casos)
    taxa = (acertos / total) * 100 if total else 0.0
    print("-" * 86)
    print(f"TAXA DE ACERTO: {acertos}/{total} ({taxa:.1f}%)")
    print("=" * 86)
    return 0 if acertos == total else 1


def _caso_netshoes():
    html = "<nav><a href='https://www.netshoes.com.br/busca?q=patinetes'>Patinetes</a></nav>"
    links = scraper.extrair_links_menu(html, "https://www.netshoes.com.br/", "netshoes.com.br")
    urls = [f"https://www.netshoes.com.br/p/tenis-{i}" for i in range(100)] + [
        "https://www.netshoes.com.br/p/patinete-eletrico-bikelete-drop-gox06-250w-preto",
    ]
    cob = scoring.montar_cobertura_politica(1, len(links), {"ok": True, "arquivos_lidos": 5, "total_sub_sitemaps": 78, "urls": urls})
    cand = dict(scoring.candidatos_catalogo_politica(links, urls, total_sub_sitemaps=78)["veiculos"])
    cand.update(pagina_baixada=False, confirmacao_ia={})
    return scoring.avaliar_politica(
        _sinal_base("Artigos esportivos", "Tênis e roupas esportivas", "https://www.netshoes.com.br/"),
        [("https://www.netshoes.com.br/", "Tênis e roupas esportivas.")],
        achados_catalogo=[cand],
        politica_cobertura=cob,
    )


def _caso_ingressos():
    urls = ["https://www.ingressosshow.com.br/ingressos/festival-verao"]
    cob = scoring.montar_cobertura_politica(1, 10, {"ok": True, "arquivos_lidos": 1, "urls": urls})
    cand = dict(scoring.candidatos_catalogo_politica([], urls)["ingressos"])
    cand.update(pagina_baixada=True, confirmacao_ia={
        "status": "ok", "categoria_risco": "restrito", "id_politica": "ingressos", "vende": "sim",
        "item_nome": "ingressos para shows", "evidencia": "Ingressos para Festival de Verão", "url": urls[0],
    })
    return scoring.avaliar_politica(
        _sinal_base("Eventos", "Eventos e festivais", "https://www.ingressosshow.com.br/"),
        [("https://www.ingressosshow.com.br/", "Eventos culturais.")],
        achados_catalogo=[cand],
        politica_cobertura=cob,
    )


def _caso_airsoft():
    urls = ["https://www.taticoairsoft.com.br/airsoft/pistola-airsoft-gbb"]
    cob = scoring.montar_cobertura_politica(1, 12, {"ok": True, "arquivos_lidos": 1, "urls": urls})
    cand = dict(scoring.candidatos_catalogo_politica([], urls)["armas"])
    cand.update(pagina_baixada=True, confirmacao_ia={
        "status": "ok", "categoria_risco": "proibido", "id_politica": "armas", "vende": "sim",
        "item_nome": "pistola airsoft", "evidencia": "Pistola Airsoft GBB 6mm à venda", "url": urls[0],
    })
    return scoring.avaliar_politica(
        _sinal_base("Aventura", "Artigos ao ar livre", "https://www.taticoairsoft.com.br/"),
        [("https://www.taticoairsoft.com.br/", "Artigos ao ar livre.")],
        achados_catalogo=[cand],
        politica_cobertura=cob,
    )


def _caso_cosmeticos():
    urls = [f"https://www.sallve.com.br/products/hidratante-{i}" for i in range(40)]
    cob = scoring.montar_cobertura_politica(3, 50, {"ok": True, "arquivos_lidos": 1, "urls": urls})
    return scoring.avaliar_politica(
        _sinal_base("Dermocosméticos", "Skincare e dermocosméticos", "https://www.sallve.com.br/"),
        [("https://www.sallve.com.br/", "Hidratante e protetor solar.")],
        achados_catalogo=[],
        politica_cobertura=cob,
    )


def _caso_sem_sitemap():
    cob = scoring.montar_cobertura_politica(2, 20, {"ok": False, "arquivos_lidos": 0, "urls": [], "motivo": "HTTP 404 em /sitemap.xml"})
    return scoring.avaliar_politica(
        _sinal_base("Moda", "Roupas femininas", "https://www.lojinha.com.br/"),
        [("https://www.lojinha.com.br/", "Vestidos e blusas.")],
        achados_catalogo=[],
        politica_cobertura=cob,
    )


def _caso_bateria():
    urls = ["https://www.techstore.com.br/p/power-bank-bateria-20000mah", "https://www.techstore.com.br/p/bateria-recarregavel-aa"]
    cob = scoring.montar_cobertura_politica(2, 25, {"ok": True, "arquivos_lidos": 1, "urls": urls})
    cands = list(scoring.candidatos_catalogo_politica([], urls).values())
    return scoring.avaliar_politica(
        _sinal_base("Eletrônicos", "Acessórios de celular", "https://www.techstore.com.br/"),
        [("https://www.techstore.com.br/", "Power bank e carregadores portáteis.")],
        achados_catalogo=cands,
        politica_cobertura=cob,
    )


if __name__ == "__main__":
    raise SystemExit(executar_avaliacao())
