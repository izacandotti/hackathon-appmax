"""
tests/test_politica.py — suíte completa dos 21 casos oficiais da política de produtos Appmax
+ casos extras (item isolado, múltiplas ocorrências, campos CSV politica_achados/evidencias).
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import analyzer
import apresentacao
import contract
import pipeline
import scoring


def _sinais_com_ia(texto, url="https://www.lojaexemplo.com.br/", categoria_risco=None, precos=None, segmento="E-commerce"):
    """Monta dicionário de sinais simulando saída validada do scraper + IA."""
    s = {
        "_tamanho_texto": {"valor": max(2000, len(texto)), "evidencias": []},
        "titulo": {"valor": segmento, "evidencias": [{"fonte": "site", "url": url, "trecho": texto[:100], "data": ""}]},
        "segmento": {"valor": segmento, "evidencias": [{"fonte": "site", "url": url, "trecho": texto[:100], "data": ""}]},
    }
    if precos:
        s["precos"] = {
            "valor": precos,
            "evidencias": [{"fonte": "site", "url": url, "trecho": f"R$ {precos['mediana']:,.2f}", "data": ""}],
        }
    if categoria_risco is not None:
        ev = categoria_risco.get("evidencia")
        s["categoria_risco"] = {
            "valor": {
                "valor": categoria_risco["valor"],
                "id_politica": categoria_risco.get("id_politica"),
                "vende": categoria_risco.get("vende", "sim"),
                "item_isolado": categoria_risco.get("item_isolado"),
            },
            "evidencias": (
                [{"fonte": "site (extraído pela IA)", "url": categoria_risco.get("url", url), "trecho": ev, "data": ""}]
                if ev
                else []
            ),
        }
    return s


class TestPoliticaAppmax(unittest.TestCase):
    def setUp(self):
        scoring.config.cache_clear()

    def test_01_cosmeticos_com_colageno_ok_com_limitacao(self):
        txt = "Sallve dermocosméticos: Creme facial hidratante com colágeno vegetal para pele seca R$ 99,90."
        s = _sinais_com_ia(
            txt,
            segmento="Dermocosméticos",
            categoria_risco={"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "Creme facial hidratante com colágeno vegetal"},
        )
        res = scoring.avaliar_politica(s, [("https://www.sallve.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")
        self.assertEqual(res["criterio"]["nivel"], 0)
        obs = " ".join(res["observacoes"]).lower()
        self.assertIn("colágeno", obs)
        self.assertIn("checada", obs)

    def test_02_tenis_replica_primeira_linha_bloqueado(self):
        txt = "Oferta imperdível: Tênis réplica primeira linha com entrega para todo o Brasil R$ 199,90."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "falsificacao_pi", "vende": "sim", "evidencia": "Tênis réplica primeira linha"},
        )
        res = scoring.avaliar_politica(s, [("https://loja.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)
        self.assertIn("falsificacao_pi", res.get("politica_achados", ""))

    def test_03_loja_de_airsoft_bloqueado(self):
        txt = "Compre rifle airsoft elétrico M4 e pistolas simulacro com frete grátis."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "armas", "vende": "sim", "evidencia": "rifle airsoft elétrico M4"},
        )
        res = scoring.avaliar_politica(s, [("https://lojaairsoft.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)
        self.assertIn("armas", res.get("politica_achados", ""))

    def test_04_moveis_armario_de_aco_ok(self):
        txt = "Loja de móveis para escritório: armário de aço com 2 portas, mesa e cadeira ergonômica."
        cands = scoring.candidatos_politica([("https://moveis.com.br/", txt)])
        self.assertEqual(cands, [])
        s = _sinais_com_ia(txt, segmento="Móveis")
        res = scoring.avaliar_politica(s, [("https://moveis.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")

    def test_05_pecas_automotivas_ok(self):
        txt = "Autopeças online: peças automotivas, acessórios para carro, som automotivo e capa automotiva."
        cands = scoring.candidatos_politica([("https://autopecas.com.br/", txt)])
        self.assertEqual(cands, [])
        s = _sinais_com_ia(txt, segmento="Autopeças")
        res = scoring.avaliar_politica(s, [("https://autopecas.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")

    def test_06_concessionaria_motos_revisao_humana_zona_cinzenta(self):
        txt = "Concessionária oficial: motos 0km e seminovas à venda com financiamento."
        s = _sinais_com_ia(
            txt,
            segmento="Concessionária de motos",
            categoria_risco={"valor": "proibido", "id_politica": "veiculos_automotores", "vende": "sim", "evidencia": "motos 0km e seminovas à venda"},
        )
        res = scoring.avaliar_politica(s, [("https://motos.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 3)
        self.assertIn("zona cinzenta", res["alertas"][0]["alerta"].lower())

    def test_07_patinete_eletrico_revisao_humana_restrito(self):
        txt = "Mobilidade urbana: patinete elétrico dobrável 350W e bicicleta elétrica."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "restrito", "id_politica": "veiculos", "vende": "sim", "evidencia": "patinete elétrico dobrável 350W"},
        )
        res = scoring.avaliar_politica(s, [("https://mobilidade.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 4)

    def test_08_venda_ingressos_show_revisao_humana_restrito(self):
        txt = "Compre ingressos para shows, festivais e teatro com meia-entrada."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "restrito", "id_politica": "ingressos", "vende": "sim", "evidencia": "ingressos para shows, festivais e teatro"},
        )
        res = scoring.avaliar_politica(s, [("https://tickets.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 4)

    def test_09_maquina_industrial_45000_revisao_humana_ticket_elevado(self):
        txt = "Máquina industrial CNC de grande porte R$ 45.000,00 pronta entrega."
        s = _sinais_com_ia(
            txt,
            precos={"min": 38000.0, "mediana": 45000.0, "max": 60000.0, "qtd": 10},
            categoria_risco={"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "Máquina industrial CNC"},
        )
        res = scoring.avaliar_politica(s, [("https://maquinas.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 4)
        self.assertIn("ticket_elevado", res.get("politica_achados", ""))

    def test_10_semijoias_folheadas_ok(self):
        txt = "Semijoias folheadas a ouro 18k e bijuterias com garantia de 1 ano."
        cands = scoring.candidatos_politica([("https://semijoias.com.br/", txt)])
        self.assertEqual(cands, [])
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "Semijoias folheadas a ouro 18k"},
        )
        res = scoring.avaliar_politica(s, [("https://semijoias.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")

    def test_11_anel_ouro_18k_diamante_revisao_humana_doc_nao_verificavel(self):
        txt = "Joalheria fina: anel de ouro 18k com diamante natural certificado."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "joias_arte_sem_doc", "vende": "sim", "evidencia": "anel de ouro 18k com diamante"},
        )
        res = scoring.avaliar_politica(s, [("https://joalheria.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 3)
        self.assertIn("documentação", res["alertas"][0]["alerta"].lower())

    def test_12_whey_e_termogenico_revisao_humana_referencia_internacional(self):
        txt = "Suplementos esportivos: Whey Protein Isolado e termogênico para performance."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "zona_cinzenta", "id_politica": "suplementos_nutraceuticos", "vende": "sim", "evidencia": "Whey Protein Isolado e termogênico"},
        )
        res = scoring.avaliar_politica(s, [("https://suplementos.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertEqual(res["criterio"]["nivel"], 3)

    def test_13_emagreca_10kg_7_dias_bloqueado_promessas_impossiveis(self):
        txt = "Fórmula milagrosa: Emagreça 10 kg em 7 dias com resultado imediato e 100% garantido."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "promessas_impossiveis", "vende": "sim", "evidencia": "Emagreça 10 kg em 7 dias"},
        )
        res = scoring.avaliar_politica(s, [("https://milagre.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)

    def test_14_drogaria_medicamentos_bloqueado(self):
        txt = "Drogaria online: medicamentos com receita médica, antibióticos e remédios com desconto."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "drogas_medicamentos", "vende": "sim", "evidencia": "medicamentos com receita médica"},
        )
        res = scoring.avaliar_politica(s, [("https://drogaria.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)

    def test_15_consultora_cosmeticos_ganho_por_venda_ok(self):
        txt = "Seja consultora de cosméticos e tenha ganho por venda direto nos seus pedidos."
        cands = scoring.candidatos_politica([("https://beleza.com.br/", txt)])
        self.assertEqual(cands, [])
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "Seja consultora de cosméticos"},
        )
        res = scoring.avaliar_politica(s, [("https://beleza.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")

    def test_16_mmn_indicacao_e_niveis_bloqueado(self):
        txt = "Plano de carreira: Ganhe por cada pessoa que você indicar e seus níveis na rede!"
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "mmn_apostas", "vende": "sim", "evidencia": "Ganhe por cada pessoa que você indicar e seus níveis"},
        )
        res = scoring.avaliar_politica(s, [("https://rede.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)

    def test_17_sorteio_de_brinde_ok(self):
        txt = "Promoção de aniversário: sorteio de brinde para quem comprar acima de R$ 200."
        cands = scoring.candidatos_politica([("https://loja.com.br/", txt)])
        self.assertEqual(cands, [])
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "permitido", "id_politica": None, "vende": "sim", "evidencia": "sorteio de brinde para quem comprar"},
        )
        res = scoring.avaliar_politica(s, [("https://loja.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "ok")

    def test_18_venda_de_rifas_bloqueado(self):
        txt = "Compre seu bilhete na venda de rifas online e concorra a prêmios toda semana."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "mmn_apostas", "vende": "sim", "evidencia": "venda de rifas online"},
        )
        res = scoring.avaliar_politica(s, [("https://rifas.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertEqual(res["criterio"]["nivel"], 5)

    def test_19_parceiro_oficial_appmax_revisao_humana_nunca_bloqueado(self):
        txt = "Checkout transparente: somos parceiro oficial Appmax com integração direta."
        s = _sinais_com_ia(
            txt,
            categoria_risco={"valor": "proibido", "id_politica": "uso_nome_appmax", "vende": "sim", "evidencia": "parceiro oficial Appmax"},
        )
        res = scoring.avaliar_politica(s, [("https://parceiro.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "revisao_humana")
        self.assertTrue(any("parceria" in a["alerta"].lower() for a in res["alertas"]))

    def test_20_trecho_ia_inexistente_descartado_vira_limitacao(self):
        paginas = [("https://loja.com.br/", "Vendemos camisetas básicas de algodão 100% brasileiro.")]
        dados_ia = {
            "categoria_risco": {
                "valor": "proibido",
                "id_politica": "armas",
                "vende": "sim",
                "evidencia": "Texto inventado sobre venda de pistolas que não existe no site",
                "url": "https://loja.com.br/",
            }
        }
        validados, descartados = analyzer.validar_resposta(dados_ia, paginas)
        self.assertEqual(validados["categoria_risco"]["valor"], "desconhecido")
        self.assertIsNone(validados["categoria_risco"]["evidencia"])
        self.assertTrue(any("categoria_risco" in d for d in descartados))

    def test_21_anabolizante_em_artigo_de_blog_contra_o_uso_ok(self):
        paginas = [
            ("https://academia.com.br/", "Loja de roupas esportivas, camisetas dry-fit e shorts de treino."),
            ("https://academia.com.br/blog/perigos-do-anabolizante", "Artigo educativo: por que nunca usar anabolizante e os riscos à saúde."),
        ]
        # Blog deve ser ignorado nos candidatos por palavra-chave
        cands = scoring.candidatos_politica(paginas)
        self.assertEqual(cands, [])
        # Mesmo se a IA mencionar com vende="nao", o resultado final é ok
        s = _sinais_com_ia(
            paginas[0][1],
            categoria_risco={"valor": "proibido", "id_politica": "drogas_medicamentos", "vende": "nao", "evidencia": "nunca usar anabolizante"},
        )
        res = scoring.avaliar_politica(s, paginas)
        self.assertEqual(res["nivel_risco"], "ok")

    def test_22_item_isolado_em_catalogo_permitido_bloqueado_com_aviso(self):
        txt = "Loja de camping e pesca: barracas, mochilas e pistola airsoft M9."
        s = _sinais_com_ia(
            txt,
            categoria_risco={
                "valor": "proibido",
                "id_politica": "armas",
                "vende": "sim",
                "item_isolado": "pistola airsoft M9",
                "evidencia": "pistola airsoft M9",
            },
        )
        res = scoring.avaliar_politica(s, [("https://camping.com.br/", txt)])
        self.assertEqual(res["nivel_risco"], "bloqueado")
        self.assertIn("item isolado: pistola airsoft m9", res["alertas"][0]["alerta"].lower())
        self.assertIn("restante do catálogo é permitido", res["alertas"][0]["alerta"].lower())

    def test_23_campos_csv_politica_no_contrato(self):
        self.assertIn("nivel_risco", contract.CAMPOS)
        self.assertIn("politica_achados", contract.CAMPOS)
        self.assertIn("politica_evidencias", contract.CAMPOS)


if __name__ == "__main__":
    unittest.main(verbosity=2)
