"""
tests/test_cobertura_politica.py — testes de varredura de catálogo (sitemap + menu + confirmação)
e cobertura de política de produtos Appmax com lojas de resposta conhecida.

Cobre:
1. Netshoes (patinete no menu/sitemap, página 403) -> revisao_humana, item isolado no catálogo,
   evidência por URL do catálogo, nunca bloqueado, cobertura completa informada.
2. Loja de ingressos (sitemap + página confirmada) -> revisao_humana (restrito).
3. Loja de airsoft (sitemap + página confirmada) -> bloqueado (armas).
4. Loja de cosméticos (catálogo limpo com sitemap) -> ok com cobertura informada no Card Risco.
5. Site sem sitemap -> limitação "catálogo verificado só parcialmente" + cobertura parcial no Card Risco.
6. Produtos com bateria (power bank / bateria) -> ok (NÃO existe bloqueio por bateria no kit).
7. Sitemap respeita robots.txt (Disallow) e limites (máximo 5 arquivos e 20.000 URLs).
8. Confirmação respeita HTTP 429 com espera e desiste após 1 nova tentativa.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import apresentacao
import scoring
import scraper


def _sinal_base(segmento="Esportes", texto_cat="Loja online de esportes", cat_valor="permitido", url="https://loja.com.br/"):
    ev = [{"fonte": "site (extraído pela IA)", "url": url, "trecho": texto_cat, "data": "2026-12-05T13:45:00+00:00"}]
    return {
        "_tamanho_texto": {"valor": 3500, "evidencias": []},
        "titulo": {"valor": segmento, "evidencias": ev},
        "segmento": {"valor": segmento, "evidencias": ev},
        "categoria_risco": {
            "valor": {"valor": cat_valor, "id_politica": None, "vende": "sim", "item_isolado": None},
            "evidencias": ev,
        },
    }


def _resultado_minimo_para_card(segmento, pol, url="https://loja.com.br/", dominio="loja.com.br"):
    return {
        "id": "1",
        "status": "ok",
        "url_original": url,
        "url_normalizada": url,
        "dominio": dominio,
        "nome_loja": dominio.split(".")[0].capitalize(),
        "segmento": segmento,
        "potencial": 75,
        "risco": 28 if pol["nivel_risco"] != "ok" else 0,
        "cobertura": 0.9,
        "confianca": "alta",
        "nivel_risco": pol["nivel_risco"],
        "politica_achados": pol["politica_achados"],
        "politica_evidencias": pol["politica_evidencias"],
        "politica_cobertura": pol["politica_cobertura"],
        "squad": "Enterprise",
        "alertas": pol["alertas"],
        "limitacoes": pol["observacoes"],
        "reputacao": {},
        "evidencias": [],
        "sinais_resumo": {
            "categoria_risco": {"valor": "permitido" if pol["nivel_risco"] == "ok" else "restrito"},
        },
    }


class TestCoberturaPolitica(unittest.TestCase):

    def test_1_netshoes_patinete_revisao_humana_item_isolado_url_catalogo(self):
        # Home da Netshoes não fala de patinete no texto principal, mas o menu e o sitemap têm patinete elétrico
        html_home = """
        <html><body>
          <nav class="menu-oculto" style="display:none">
            <a href="https://www.netshoes.com.br/calcados">Calçados</a>
            <a href="https://www.netshoes.com.br/busca?q=patinetes&tipo-de-produto=patinetes">Patinetes</a>
          </nav>
          <main>Tênis de corrida, roupas esportivas e acessórios.</main>
        </body></html>
        """
        links_menu = scraper.extrair_links_menu(html_home, "https://www.netshoes.com.br/", "netshoes.com.br")
        urls_sitemap = [f"https://www.netshoes.com.br/p/tenis-corrida-modelo-{i}" for i in range(120)] + [
            "https://www.netshoes.com.br/p/patinete-eletrico-bikelete-drop-gox06-250w-preto",
            "https://www.netshoes.com.br/p/patinete-eletrico-dobravel-350w-brinovar",
            "https://www.netshoes.com.br/p/mini-patinete-infantil-dinossauro-verde",  # exceção infantil
        ]
        info_sm = {"ok": True, "arquivos_lidos": 5, "total_sub_sitemaps": 78, "urls": urls_sitemap, "motivo": ""}
        cob = scoring.montar_cobertura_politica(1, len(links_menu), info_sm)

        cands = scoring.candidatos_catalogo_politica(links_menu, urls_sitemap, total_sub_sitemaps=78)
        self.assertIn("veiculos", cands)
        cand = dict(cands["veiculos"])
        # Simula página de confirmação bloqueada (403), sem página baixada
        cand["pagina_baixada"] = False
        cand["confirmacao_ia"] = {}

        s = _sinal_base(segmento="Artigos esportivos", texto_cat="Tênis de corrida e roupas esportivas", url="https://www.netshoes.com.br/")
        pol = scoring.avaliar_politica(
            s,
            [("https://www.netshoes.com.br/", "Tênis de corrida, roupas esportivas e acessórios.")],
            achados_catalogo=[cand],
            politica_cobertura=cob,
        )
        self.assertEqual(pol["nivel_risco"], "revisao_humana")
        self.assertNotEqual(pol["nivel_risco"], "bloqueado")
        alerta0 = pol["alertas"][0]
        self.assertIn("item isolado no catálogo: patinete elétrico", alerta0["alerta"].lower())
        self.assertIn("URL do catálogo: netshoes.com.br/p/patinete-eletrico", alerta0["trecho"])
        self.assertIn("home, menu e sitemap (123 URLs)", pol["politica_cobertura"]["texto"])

    def test_2_loja_ingressos_revisao_humana(self):
        urls_sm = [
            "https://www.ingressosshow.com.br/ingressos/festival-verao-2026",
            "https://www.ingressosshow.com.br/ingressos/teatro-municipal",
        ]
        info_sm = {"ok": True, "arquivos_lidos": 1, "total_sub_sitemaps": 0, "urls": urls_sm, "motivo": ""}
        cob = scoring.montar_cobertura_politica(1, 10, info_sm)
        cands = scoring.candidatos_catalogo_politica([], urls_sm)
        self.assertIn("ingressos", cands)
        cand = dict(cands["ingressos"])
        cand["pagina_baixada"] = True
        cand["confirmacao_ia"] = {
            "status": "ok",
            "categoria_risco": "restrito",
            "id_politica": "ingressos",
            "vende": "sim",
            "item_nome": "ingressos para shows",
            "evidencia": "Compre seus ingressos para o Festival de Verão 2026 com meia-entrada.",
            "url": urls_sm[0],
        }
        s = _sinal_base(segmento="Entretenimento e eventos", texto_cat="Plataforma de eventos culturais", url="https://www.ingressosshow.com.br/")
        pol = scoring.avaliar_politica(
            s,
            [("https://www.ingressosshow.com.br/", "Eventos culturais em todo o Brasil.")],
            achados_catalogo=[cand],
            politica_cobertura=cob,
        )
        self.assertEqual(pol["nivel_risco"], "revisao_humana")
        self.assertEqual(pol["alertas"][0]["id_politica"], "ingressos")

    def test_3_loja_airsoft_bloqueado(self):
        urls_sm = [
            "https://www.taticoairsoft.com.br/airsoft/pistola-airsoft-gbb-glock",
            "https://www.taticoairsoft.com.br/airsoft/rifle-airsoft-aeg-m4",
        ]
        info_sm = {"ok": True, "arquivos_lidos": 1, "total_sub_sitemaps": 0, "urls": urls_sm, "motivo": ""}
        cob = scoring.montar_cobertura_politica(1, 15, info_sm)
        cands = scoring.candidatos_catalogo_politica([], urls_sm)
        self.assertIn("armas", cands)
        cand = dict(cands["armas"])
        cand["pagina_baixada"] = True
        cand["confirmacao_ia"] = {
            "status": "ok",
            "categoria_risco": "proibido",
            "id_politica": "armas",
            "vende": "sim",
            "item_nome": "pistola airsoft",
            "evidencia": "Pistola Airsoft GBB 6mm à venda com entrega em todo Brasil.",
            "url": urls_sm[0],
        }
        s = _sinal_base(segmento="Aventura", texto_cat="Equipamentos esportivos ao ar livre", url="https://www.taticoairsoft.com.br/")
        pol = scoring.avaliar_politica(
            s,
            [("https://www.taticoairsoft.com.br/", "Equipamentos esportivos ao ar livre.")],
            achados_catalogo=[cand],
            politica_cobertura=cob,
        )
        self.assertEqual(pol["nivel_risco"], "bloqueado")
        self.assertEqual(pol["alertas"][0]["id_politica"], "armas")

    def test_4_loja_cosmeticos_ok_com_cobertura_informada(self):
        urls_sm = [f"https://www.sallve.com.br/products/hidratante-{i}" for i in range(45)]
        info_sm = {"ok": True, "arquivos_lidos": 1, "total_sub_sitemaps": 0, "urls": urls_sm, "motivo": ""}
        cob = scoring.montar_cobertura_politica(3, 50, info_sm)
        cands = scoring.candidatos_catalogo_politica([], urls_sm)
        self.assertEqual(cands, {})

        s = _sinal_base(segmento="Dermocosméticos", texto_cat="Skincare e dermocosméticos", url="https://www.sallve.com.br/")
        pol = scoring.avaliar_politica(
            s,
            [("https://www.sallve.com.br/", "Hidratante facial, protetor solar e limpador facial.")],
            achados_catalogo=[],
            politica_cobertura=cob,
        )
        self.assertEqual(pol["nivel_risco"], "ok")
        self.assertEqual(pol["politica_cobertura"]["texto"], "Política verificada em: home, menu e sitemap (45 URLs)")

        res_card = _resultado_minimo_para_card("Dermocosméticos", pol, "https://www.sallve.com.br/", "sallve.com.br")
        card = apresentacao.card_risco(res_card)
        linha_cat = next(l for l in card["linhas"] if l["rotulo"] == "Categoria do produto")
        linha_cob = next(l for l in card["linhas"] if l["rotulo"] == "Cobertura da política")
        # Nunca escrever "nenhum produto restrito" sem informar a cobertura
        self.assertIn("home, menu e sitemap (45 URLs)", linha_cat["texto"])
        self.assertIn("Política verificada em: home, menu e sitemap (45 URLs)", linha_cob["texto"])

    def test_5_site_sem_sitemap_limitacao_cobertura_parcial(self):
        info_sm = {"ok": False, "arquivos_lidos": 0, "total_sub_sitemaps": 0, "urls": [], "motivo": "HTTP 404 em /sitemap.xml"}
        cob = scoring.montar_cobertura_politica(2, 30, info_sm)
        self.assertTrue(cob["parcial"])
        self.assertIn("catálogo verificado só parcialmente", cob["texto"].lower())

        s = _sinal_base(segmento="Moda feminina", texto_cat="Vestidos e blusas femininas", url="https://www.lojinha.com.br/")
        pol = scoring.avaliar_politica(
            s,
            [("https://www.lojinha.com.br/", "Vestidos, blusas e calças femininas.")],
            achados_catalogo=[],
            politica_cobertura=cob,
        )
        self.assertEqual(pol["nivel_risco"], "ok")
        self.assertTrue(any("catálogo verificado só parcialmente" in o.lower() for o in pol["observacoes"]))

        res_card = _resultado_minimo_para_card("Moda feminina", pol, "https://www.lojinha.com.br/", "lojinha.com.br")
        card = apresentacao.card_risco(res_card)
        lims = apresentacao.limitacoes(res_card)
        linha_cat = next(l for l in card["linhas"] if l["rotulo"] == "Categoria do produto")
        self.assertIn("catálogo verificado só parcialmente", linha_cat["texto"].lower())
        self.assertTrue(any("catálogo verificado só parcialmente" in l.lower() for l in lims))

    def test_6_produtos_com_bateria_nao_sao_bloqueados(self):
        urls_sm = [
            "https://www.eletronicosloja.com.br/p/bateria-portatil-power-bank-20000mah",
            "https://www.eletronicosloja.com.br/p/pilha-recarregavel-bateria-litio-aa",
            "https://www.eletronicosloja.com.br/p/fone-bluetooth-com-bateria-longa-duracao",
        ]
        cands = scoring.candidatos_catalogo_politica([], urls_sm)
        self.assertEqual(cands, {}, f"Produtos com bateria não devem disparar política, mas disparou: {cands}")

    def test_7_sitemap_respeita_disallow_e_limites_arquivos_urls(self):
        # Verifica priorização (máx 5 arquivos) e filtragem de Disallow no coletar_sitemap
        subs = [f"https://loja.com.br/sitemaps/cat-{i}.xml" for i in range(12)] + [
            "https://loja.com.br/sitemaps/patins-e-patinetes/sitemap.xml",
            "https://loja.com.br/sitemaps/blog/sitemap.xml",
        ]
        sel = scoring.priorizar_subsitemaps(subs, max_arquivos=5)
        self.assertEqual(len(sel), 5)
        self.assertIn("https://loja.com.br/sitemaps/patins-e-patinetes/sitemap.xml", sel)
        self.assertNotIn("https://loja.com.br/sitemaps/blog/sitemap.xml", sel)

        # Mock HTTP para validar Disallow em robots.txt e limite max_urls
        class FakeResp:
            def __init__(self, status_code, text, url_final=""):
                self.status_code = status_code
                self.text = text
                self.content = text.encode("utf-8")
                self.headers = {"content-type": "application/xml"}
                self.url_final = url_final

        robots_txt = "User-agent: *\nDisallow: /privado/\nSitemap: https://ex.com.br/sm.xml\n"
        sm_xml = (
            "<urlset>"
            "<url><loc>https://ex.com.br/p/produto-1</loc></url>"
            "<url><loc>https://ex.com.br/privado/patinete-secreto</loc></url>"
            "<url><loc>https://ex.com.br/p/produto-2</loc></url>"
            "</urlset>"
        )

        def fake_get(url, **kwargs):
            if url.endswith("/robots.txt"):
                return FakeResp(200, robots_txt, url)
            if url.endswith("/sm.xml"):
                return FakeResp(200, sm_xml, url)
            return FakeResp(404, "", url)

        with patch.object(scraper, "http_get", side_effect=fake_get):
            scraper._robots_cache.pop("https://ex.com.br", None)
            scraper._robots_sitemaps_cache.pop("https://ex.com.br", None)
            res = scraper.coletar_sitemap("https://ex.com.br/", "ex.com.br", max_arquivos=5, max_urls=20000, usar_cache=False)
        self.assertTrue(res["ok"])
        self.assertIn("https://ex.com.br/p/produto-1", res["urls"])
        self.assertNotIn("https://ex.com.br/privado/patinete-secreto", res["urls"])

    def test_8_confirmacao_respeita_429_e_desiste_apos_1_tentativa(self):
        chamadas = {"n": 0}

        class Fake429:
            status_code = 429
            headers = {"Retry-After": "1"}
            text = ""
            url_final = "https://ex429.com.br/p/patinete"

        def fake_get(url, **kwargs):
            chamadas["n"] += 1
            return Fake429()

        with patch.object(scraper, "robots_permite", return_value=True), \
             patch.object(scraper, "http_get", side_effect=fake_get), \
             patch.object(scraper.time, "sleep") as mock_sleep:
            res = scraper.baixar_pagina_confirmacao("https://ex429.com.br/p/patinete")
        self.assertFalse(res["ok"])
        self.assertEqual(chamadas["n"], 2)  # 1 tentativa inicial + 1 nova tentativa após espera
        mock_sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
