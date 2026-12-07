"""
tests/test_apresentacao.py — testes da camada de apresentação em linguagem natural.

Cobre:
1. Sallve (caso real) gera frases esperadas sem chaves internas ("_", "(+", "Regra 2", "marcador no HTML:", URLs cruas).
2. Lead com público-alvo descartado mostra "Não identificado no site."
3. Lead bloqueado por categoria mostra o alerta com prova no card Risco.
4. Lead não analisável mostra apenas status e motivo em uma frase clara.
5. limpar_trecho não corta palavra, não começa no meio de palavra, limpa HTML/menus e respeita o limite.
6. Endpoint HTTP /api/lead/apresentacao funciona para analisáveis e não analisáveis.
"""

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

import apresentacao
from contract import STATUS_BLOQUEADO, STATUS_DUPLICADO, STATUS_FORA_DO_AR, STATUS_INVALIDA, STATUS_REDE_SOCIAL, resultado_erro


def _carregar_resultados():
    arq = ROOT / "results" / "analises_completas.json"
    dados = json.loads(arq.read_text(encoding="utf-8"))
    return {str(r["id"]): r for r in dados}


def _textos_visiveis_painel(modelo):
    """Coleta todos os textos principais visíveis ao usuário (fora de URLs/IDs técnicos)."""
    partes = []
    res = modelo["resumo"]
    partes.append(res.get("frase_resumo", ""))
    if not modelo["analisavel"]:
        partes.extend(modelo.get("extras_externos", []))
        partes.extend(modelo.get("limitacoes", []))
        return "\n".join(partes)

    for card_k in ("comercial", "suporte", "risco"):
        c = modelo[card_k]
        if c.get("veredito"):
            partes.append(c["veredito"])
        for l in c.get("linhas", []):
            partes.append(l["rotulo"])
            partes.append(l["texto"])
            if l.get("nota_pequena"):
                partes.append(l["nota_pequena"])
            for ch in l.get("chips", []):
                partes.append(ch["nome"])
                partes.append(ch["trecho"])
        if card_k == "comercial":
            for p in c.get("top_produtos", []) + c.get("todos_produtos", []):
                partes.append(p["produto"])
                partes.append(p["porque"])
                partes.append(p.get("limitacao", ""))
            partes.append(c["squad"]["texto"])
        if card_k == "suporte":
            for pt in c.get("pontos_atencao", []):
                partes.append(pt["titulo"])
                partes.append(pt["texto"])
                for ch in pt.get("chips", []):
                    partes.append(ch["trecho"])
        if card_k == "risco":
            for al in c.get("alertas", []):
                partes.append(al["texto"])
                for ch in al.get("chips", []):
                    partes.append(ch["trecho"])
    partes.extend(modelo.get("limitacoes", []))
    return "\n".join(p for p in partes if p)


class TestApresentacao(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dados = _carregar_resultados()
        cls.sallve = cls.dados["28"]

    def test_1_sallve_linguagem_natural_sem_chaves_internas(self):
        modelo = apresentacao.modelo_painel(self.sallve)
        self.assertTrue(modelo["analisavel"])

        # Cabeçalho
        res = modelo["resumo"]
        self.assertEqual(res["nome"], "Sallve")
        self.assertIn("Shopify", res["frase_resumo"])
        self.assertIn("Enterprise", res["frase_resumo"])
        self.assertIn("Potencial 78", res["frase_resumo"])

        # Card Comercial
        com = modelo["comercial"]
        self.assertEqual(com["lente"], "COMERCIAL")
        self.assertIn("Sim, vale perseguir", com["veredito"])
        self.assertEqual(len(com["linhas"]), 5)
        self.assertEqual(len(com["top_produtos"]), 3)
        self.assertIn("Enterprise", com["squad"]["texto"])
        self.assertNotIn("Regra 2", com["squad"]["texto"])
        self.assertNotIn("≥2 sinais", com["squad"]["texto"])

        # Card Suporte
        sup = modelo["suporte"]
        self.assertEqual(sup["lente"], "SUPORTE")
        self.assertEqual(len(sup["linhas"]), 4)
        self.assertEqual(sup["linhas"][1]["tipo"], "hipotese")  # Volume sempre Hipótese
        self.assertGreater(len(sup["pontos_atencao"]), 0)

        # Card Risco
        ris = modelo["risco"]
        self.assertEqual(ris["lente"], "RISCO")
        self.assertIn("Risco baixo", ris["veredito"])
        self.assertEqual(ris["alertas"], [])
        self.assertIn("colágeno", ris["linhas"][0]["nota_pequena"].lower())
        self.assertIn("Reclame Aqui", ris["linhas"][1]["texto"])
        self.assertIn("SALLVE COMERCIO DE COSMETICOS LTDA", ris["linhas"][2]["texto"])

        # Limitações sem duplicatas
        lims = modelo["limitacoes"]
        self.assertEqual(len(lims), len({x.lower() for x in lims}))

        # ZERO nomes internos, "(+", prefixos técnicos ou URLs inteiras no texto principal
        texto_total = _textos_visiveis_painel(modelo)
        self.assertNotIn("_", texto_total, f"Encontrou '_' no texto visível: {re.findall(r'\\S*_\\S*', texto_total)}")
        self.assertNotIn("(+", texto_total)
        self.assertNotIn("Regra 2", texto_total)
        self.assertNotIn("marcador no HTML", texto_total)
        self.assertNotIn("https://", texto_total)
        self.assertNotIn("http://", texto_total)

    def test_2_publico_alvo_descartado_mostra_nao_identificado(self):
        # Simula cenário em que a citação de publico_alvo da IA foi descartada
        import copy
        caso = copy.deepcopy(self.sallve)
        caso["sinais_resumo"]["publico_alvo"] = "desconhecido"
        com = apresentacao.card_comercial(caso)
        sup = apresentacao.card_suporte(caso)
        linha_para_quem = next(l for l in com["linhas"] if l["rotulo"] == "Para quem")
        linha_perfil = next(l for l in sup["linhas"] if l["rotulo"] == "Perfil do cliente final")
        self.assertIn("Não identificado", linha_para_quem["texto"])
        self.assertIn("Não identificado", linha_perfil["texto"])

    def test_3_lead_bloqueado_por_categoria_mostra_alerta_com_prova_no_card_risco(self):
        bloqueado_pol = self.dados["22"]  # insectashoes.com -> cassino/apostas (bloqueado pela política)
        self.assertEqual(bloqueado_pol["nivel_risco"], "bloqueado")

        modelo = apresentacao.modelo_painel(bloqueado_pol)
        self.assertTrue(modelo["analisavel"])
        ris = modelo["risco"]
        self.assertIn("Bloqueado pela política", ris["veredito"])
        self.assertGreater(len(ris["alertas"]), 0)
        alerta_cat = ris["alertas"][0]
        self.assertIn("proibida", alerta_cat["texto"].lower())
        self.assertGreater(len(alerta_cat["chips"]), 0)
        self.assertTrue(alerta_cat["chips"][0]["trecho"])

        texto_total = _textos_visiveis_painel(modelo)
        self.assertNotIn("_", texto_total)
        self.assertNotIn("(+", texto_total)

    def test_4_lead_nao_analisavel_mostra_apenas_status_e_motivo_em_uma_frase(self):
        casos = [
            self.dados["19"],  # bloqueado (403)
            self.dados["92"],  # fora_do_ar
            self.dados["86"],  # rede_social
            self.dados["88"],  # duplicado
            self.dados["77"],  # invalida
            resultado_erro("999", "teste.invalid", STATUS_FORA_DO_AR, "timeout de 10 s"),
            resultado_erro("998", "https://site.com", STATUS_BLOQUEADO, "HTTP 403"),
            resultado_erro("997", "@perfil", STATUS_REDE_SOCIAL, "perfil social"),
            resultado_erro("996", "https://dup.com", STATUS_DUPLICADO, "mesmo domínio já analisado na linha id=3 (dup.com)"),
            resultado_erro("995", "email@teste.com", STATUS_INVALIDA, "não é URL"),
        ]
        for lead in casos:
            modelo = apresentacao.modelo_painel(lead)
            self.assertFalse(modelo["analisavel"])
            self.assertNotIn("comercial", modelo)
            self.assertNotIn("suporte", modelo)
            self.assertNotIn("risco", modelo)
            frase = modelo["resumo"]["frase_resumo"]
            self.assertTrue(frase.endswith("."))
            self.assertLess(len(frase), 160)
            self.assertNotIn("https://", frase)

    def test_5_limpar_trecho_nao_corta_palavra_e_respeita_limite(self):
        # Prefixo HTML Shopify
        t1 = apresentacao.limpar_trecho("marcador no HTML: …el='preconnect' href='https://cdn.shopify.com' crossorigin> <link")
        self.assertEqual(t1, "Site carrega arquivos da Shopify.")
        self.assertNotIn("marcador no HTML", t1)
        self.assertNotIn("https://", t1)

        # Menu repetido
        t2 = apresentacao.limpar_trecho("corpo rosto olhos lábios corpo ver todos ver todos ofertas encontre uma loja comprar")
        self.assertEqual(t2, "O site tem a seção 'Encontre uma loja'.")

        # Limite sem cortar palavra no meio
        longo = "A marca brasileira de dermocosméticos oferece entrega rápida para todo o território nacional com frete gratuito acima de cem reais em compras online."
        t3 = apresentacao.limpar_trecho(longo, limite=80)
        self.assertLessEqual(len(t3), 80)
        self.assertTrue(t3.endswith("…"))
        # Palavra anterior à reticência deve existir inteira no texto original
        ultima_palavra = t3[:-1].split()[-1]
        self.assertIn(f" {ultima_palavra} ", f" {longo} ")

        # Não começa no meio de palavra quando vem com reticência inicial
        t4 = apresentacao.limpar_trecho("…ento seguro cartão de crédito ou Pix disponível em todas as compras.")
        self.assertFalse(t4.startswith("…"))
        self.assertTrue(t4.startswith("seguro"))

    def test_6_endpoint_http_apresentacao(self):
        from starlette.testclient import TestClient
        import app as app_mod

        client = TestClient(app_mod.app)
        r_ok = client.get("/api/lead/apresentacao", params={"id": "28"})
        self.assertEqual(r_ok.status_code, 200)
        body = r_ok.json()
        self.assertTrue(body["analisavel"])
        self.assertEqual(body["resumo"]["nome"], "Sallve")

        r_na = client.get("/api/lead/apresentacao", params={"id": "86"})
        self.assertEqual(r_na.status_code, 200)
        body_na = r_na.json()
        self.assertFalse(body_na["analisavel"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
