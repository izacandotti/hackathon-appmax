"""
tests/test_novas_regras.py — testa as 4 melhorias solicitadas:
1. Revisão manual obrigatória quando não consegue identificar o tipo do produto.
2. Alerta de revisão humana para marketplaces + pesquisa pública (Wikipedia/DuckDuckGo).
3. Links seguros do Reclame Aqui (busca oficial + Google quando slug não foi confirmado no site).
4. Edição manual de informações extraídas e adição de dados extras após geração do card.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import apresentacao
import pipeline
import scoring


class TestNovasRegras(unittest.TestCase):

    def test_1_tipo_produto_desconhecido_sempre_revisao_humana(self):
        # Caso A: sem IA / categoria_risco desconhecida
        s_sem_ia = {
            "_tamanho_texto": {"valor": 2500, "evidencias": []},
            "titulo": {"valor": "Loja X", "evidencias": [{"fonte": "site", "url": "https://lojax.com.br/", "trecho": "Loja X", "data": ""}]},
        }
        pol = scoring.avaliar_politica(s_sem_ia, [("https://lojax.com.br/", "Bem-vindo à Loja X, frete grátis.")])
        self.assertEqual(pol["nivel_risco"], "revisao_humana")
        self.assertTrue(any("tipo de produto" in a["alerta"].lower() for a in pol["alertas"]))

        # Caso B: categoria_risco permitida, mas segmento = desconhecido e sem categorias
        s_sem_seg = {
            "_tamanho_texto": {"valor": 2500, "evidencias": []},
            "segmento": {"valor": "desconhecido", "evidencias": []},
            "categoria_risco": {
                "valor": {"valor": "permitido", "id_politica": None, "vende": "sim", "item_isolado": None},
                "evidencias": [{"fonte": "site", "url": "https://lojax.com.br/", "trecho": "Loja X", "data": ""}],
            },
        }
        pol2 = scoring.avaliar_politica(s_sem_seg, [("https://lojax.com.br/", "Bem-vindo à Loja X.")])
        self.assertEqual(pol2["nivel_risco"], "revisao_humana")

    def test_2_marketplace_sinalizado_para_revisao_humana(self):
        ev = [{"fonte": "site", "url": "https://megamkt.com.br/", "trecho": "Vendido e entregue por parceiros", "data": ""}]
        s = {
            "_tamanho_texto": {"valor": 3000, "evidencias": []},
            "segmento": {"valor": "Varejo generalista", "evidencias": ev},
            "marketplace": {"valor": True, "evidencias": ev},
            "categoria_risco": {
                "valor": {"valor": "permitido", "id_politica": None, "vende": "sim", "item_isolado": None},
                "evidencias": ev,
            },
        }
        pol = scoring.avaliar_politica(s, [("https://megamkt.com.br/", "Vendido e entregue por parceiros.")])
        self.assertEqual(pol["nivel_risco"], "revisao_humana")
        self.assertTrue(any("marketplace" in a["alerta"].lower() for a in pol["alertas"]))

    def test_3_reclame_aqui_evita_404_quando_slug_nao_confirmado(self):
        # Sem selo no site: deve gerar busca no Reclame Aqui + Google (nunca /empresa/chutado)
        reg_nao_conf = {
            "id": "28",
            "status": "ok",
            "nome_loja": "Sallve",
            "dominio": "sallve.com.br",
            "url_normalizada": "https://www.sallve.com.br/",
            "segmento": "Dermocosméticos",
            "risco": 0,
            "nivel_risco": "ok",
            "alertas": [],
            "limitacoes": [],
            "evidencias": [],
            "sinais_resumo": {"categoria_risco": {"valor": "permitido"}},
            "reputacao": {
                "reclame_aqui": {
                    "status_coleta": "fonte_indisponivel",
                    "slug": "sallve",
                    "url": "https://www.reclameaqui.com.br/empresa/sallve/",
                    "selo_no_site": False,
                },
            },
        }
        card = apresentacao.card_risco(reg_nao_conf)
        linha_rep = next(l for l in card["linhas"] if l["rotulo"] == "Reputação")
        urls = [a["url"] for a in linha_rep["links_acao"]]
        self.assertTrue(any("reclameaqui.com.br/busca/?q=" in u for u in urls), f"URLs: {urls}")
        self.assertTrue(any("google.com/search?q=site%3Areclameaqui.com.br" in u for u in urls), f"URLs: {urls}")

        # Com selo confirmado no site: usa URL direta + busca
        reg_conf = dict(reg_nao_conf)
        reg_conf["reputacao"] = {
            "reclame_aqui": {
                "status_coleta": "fonte_indisponivel",
                "slug": "insider-store",
                "url": "https://www.reclameaqui.com.br/empresa/insider-store/",
                "selo_no_site": True,
            },
        }
        card2 = apresentacao.card_risco(reg_conf)
        linha_rep2 = next(l for l in card2["linhas"] if l["rotulo"] == "Reputação")
        urls2 = [a["url"] for a in linha_rep2["links_acao"]]
        self.assertIn("https://www.reclameaqui.com.br/empresa/insider-store/", urls2)

    def test_4_edicao_manual_do_card_recalcula_notas_e_salva_observacoes(self):
        # Simula um card gerado após coleta manual sem IA (tipo de produto inicialmente desconhecido -> revisao_humana)
        card_inicial = {
            "id": "6",
            "status": "ok",
            "url_original": "https://www.colcci.com.br/",
            "url_normalizada": "https://www.colcci.com.br/",
            "dominio": "colcci.com.br",
            "nome_loja": "Colcci",
            "segmento": "desconhecido",
            "potencial": 35,
            "risco": 30,
            "cobertura": 0.5,
            "confianca": "baixa",
            "nivel_risco": "revisao_humana",
            "squad": "Long tail",
            "alertas": [],
            "limitacoes": [],
            "evidencias": [],
            "reputacao": {},
            "sinais_resumo": {},
        }
        editado = pipeline.aplicar_edicao_manual(card_inicial, {
            "nome_loja": "Colcci Oficial",
            "segmento": "Moda feminina e masculina",
            "publico_alvo": "Jovens e adultos urbanos",
            "plataforma": "VTEX",
            "preco_min": 149.90,
            "preco_max": 899.90,
            "parcelamento_max": 10,
            "meios_pagamento": ["cartao", "pix", "boleto"],
            "lojas_fisicas": True,
            "marketplace": False,
            "categoria_risco": "permitido",
            "notas_adicionais": "Confirmado pelo analista: marca de moda consolidada com lojas em shoppings.",
        })
        self.assertEqual(editado["nome_loja"], "Colcci Oficial")
        self.assertEqual(editado["segmento"], "Moda feminina e masculina")
        self.assertEqual(editado["nivel_risco"], "ok")
        self.assertEqual(editado["squad"], "Enterprise")  # VTEX + lojas físicas
        self.assertTrue(editado["editado_manualmente"])
        self.assertIn("shoppings", editado["notas_adicionais"])
        self.assertGreater(editado["potencial"], 35)

        painel = apresentacao.modelo_painel(editado)
        self.assertEqual(painel["notas_adicionais"], editado["notas_adicionais"])
        self.assertTrue(painel["editado_manualmente"])

    def test_5_categorias_manual_vao_para_card_e_apresentacao(self):
        base = {
            "id": "99",
            "url_original": "https://www.lojaexemplo.com.br",
            "url_normalizada": "https://www.lojaexemplo.com.br/",
            "dominio": "lojaexemplo.com.br",
            "status": "ok",
            "nome_loja": "Loja Exemplo",
            "segmento": "desconhecido",
            "potencial": 40,
            "risco": 45,
            "nivel_risco": "revisao_humana",
            "squad": "Long tail",
            "sinais_resumo": {
                "tem_carrinho": True,
                "https": True,
                "categoria_risco": {"valor": "desconhecido", "id_politica": None, "vende": "sim"},
            },
            "evidencias": [],
            "reputacao": {},
            "limitacoes": [],
            "alertas": [],
        }

        editado = pipeline.aplicar_edicao_manual(base, {
            "categorias": "Skincare, Protetor solar, Hidratantes",
        })
        self.assertEqual(
            editado["sinais_resumo"].get("categorias"),
            ["Skincare", "Protetor solar", "Hidratantes"],
        )
        self.assertNotEqual(editado["segmento"], "desconhecido")
        self.assertEqual(editado["nivel_risco"], "ok")

        painel = apresentacao.modelo_painel(editado)
        self.assertEqual(painel["resumo"]["categorias"], ["Skincare", "Protetor solar", "Hidratantes"])
        linha_vende = next(l for l in painel["comercial"]["linhas"] if l["rotulo"] == "O que vende")
        self.assertIn("Skincare", linha_vende["texto"])
        self.assertIn("Protetor solar", linha_vende["texto"])
        linha_cat_risco = next(l for l in painel["risco"]["linhas"] if l["rotulo"] == "Categoria do produto")
        self.assertIn("Skincare", linha_cat_risco["texto"])

        # Se o analista adicionar uma categoria restrita, a política captura automaticamente
        editado_restrito = pipeline.aplicar_edicao_manual(base, {
            "categorias": "Tênis esportivo, Patinete elétrico",
        })
        self.assertEqual(editado_restrito["nivel_risco"], "revisao_humana")

    def test_6_provedor_google_gemini_ai_studio(self):
        import json
        import os
        import tempfile
        from unittest.mock import MagicMock, patch
        import analyzer

        env_google = {
            "MODO_SEM_IA": "0",
            "LLM_PROVIDER": "google",
            "LLM_MODEL": "",
            "GEMINI_API_KEY": "AIzaSyTestKeyValida1234567890",
            "GOOGLE_API_KEY": "",
            "ANTHROPIC_API_KEY": "",
            "OPENAI_API_KEY": "",
        }
        with tempfile.TemporaryDirectory() as tmpdir, patch.object(analyzer, "PASTA_CACHE_IA", Path(tmpdir)), patch.dict(os.environ, env_google, clear=False):
            self.assertEqual(analyzer.provider_ativo(), "google")
            self.assertEqual(analyzer.modelo_ativo(), "gemini-2.5-flash")
            self.assertTrue(analyzer.api_key_configurada())

            # Simula resposta da API REST do Google Gemini com trecho literal válido
            fake_json = {
                "nome_loja": {"valor": "Botânica Demo", "evidencia": "Botânica Demo Cosméticos"},
                "segmento": {"valor": "Cosméticos naturais", "evidencia": "cosméticos naturais e veganos"},
                "categorias_produtos": {"valor": ["Skincare", "Hidratantes"], "evidencia": "Skincare e Hidratantes"},
                "categoria_risco": {"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "cosméticos naturais e veganos"},
            }
            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.json.return_value = {
                "candidates": [{
                    "finishReason": "STOP",
                    "content": {"parts": [{"text": json.dumps(fake_json, ensure_ascii=False)}]},
                }]
            }
            with patch.object(analyzer.requests, "post", return_value=fake_resp) as mock_post:
                texto = "Botânica Demo Cosméticos — loja de cosméticos naturais e veganos: Skincare e Hidratantes."
                saida = analyzer.extract_signals(
                    "https://www.botanicademo-gemini-test.com.br/",
                    [("https://www.botanicademo-gemini-test.com.br/", texto)],
                    {},
                )
                self.assertEqual(saida["status_ia"], "ok")
                self.assertEqual(saida["modelo"], "google:gemini-2.5-flash")
                self.assertEqual(saida["dados"]["segmento"]["valor"], "Cosméticos naturais")
                # Confirma header seguro x-goog-api-key e endpoint oficial
                called_url = mock_post.call_args.args[0]
                called_headers = mock_post.call_args.kwargs["headers"]
                self.assertIn("generativelanguage.googleapis.com", called_url)
                self.assertIn("gemini-2.5-flash:generateContent", called_url)
                self.assertEqual(called_headers.get("x-goog-api-key"), "AIzaSyTestKeyValida1234567890")

        # Autodetecção quando LLM_PROVIDER não é informado mas GOOGLE_API_KEY está presente
        env_auto = {
            "MODO_SEM_IA": "0",
            "LLM_PROVIDER": "",
            "LLM_MODEL": "",
            "GEMINI_API_KEY": "",
            "GOOGLE_API_KEY": "AIzaSyAutoDetectKey1234567890",
            "ANTHROPIC_API_KEY": "",
            "OPENAI_API_KEY": "",
        }
        with patch.dict(os.environ, env_auto, clear=False):
            self.assertEqual(analyzer.provider_ativo(), "google")
            self.assertEqual(analyzer.modelo_ativo(), "gemini-2.5-flash")
            self.assertTrue(analyzer.api_key_configurada())


if __name__ == "__main__":
    unittest.main(verbosity=2)
