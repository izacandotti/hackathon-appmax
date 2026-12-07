#!/usr/bin/env python3
"""
testar_sem_api_key.py — Testa o Raio-X 360 ponta a ponta SEM nenhuma API key.

Modos de uso:
  1) Teste completo offline (suíte unitária + pipeline sintético + API HTTP):
       python tests/testar_sem_api_key.py

  2) Testar uma URL real ao vivo sem API key (scraping + fontes públicas + scoring):
       python tests/testar_sem_api_key.py --url https://www.sallve.com.br

  3) Testar uma URL real sem API key e sem fontes externas:
       python tests/testar_sem_api_key.py --url https://www.sallve.com.br --sem-externas
"""

from __future__ import annotations

import argparse
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

# Garante que o teste rode 100% sem API key, mesmo que exista um .env local.
os.environ["MODO_SEM_IA"] = "1"
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["OPENAI_API_KEY"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GOOGLE_API_KEY"] = ""

RAIZ = Path(__file__).resolve().parent.parent
SRC = RAIZ / "src"
for _p in (str(SRC), str(RAIZ)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import analyzer  # noqa: E402
import app as web_app  # noqa: E402
import apresentacao  # noqa: E402
import pipeline  # noqa: E402
import scoring  # noqa: E402
import scraper  # noqa: E402


def _lojas_sinteticas() -> list[dict]:
    """Quatro lojas realistas em memória para smoke test 100% offline."""
    return [
        {
            "id": "demo-1",
            "url": "https://www.botanicacosmeticos.com.br",
            # Sem IA, o segmento não é inferido automaticamente -> vai para revisao_humana
            # (regra: tipo de produto não identificado) e vira "ok" após confirmação manual.
            "esperado_risco": "revisao_humana",
            "esperado_id_politica": "tipo_produto_desconhecido",
            "html": """
            <html lang="pt-BR"><head><title>Botânica Cosméticos — Loja Oficial</title></head>
            <body>
              <header>
                <nav>
                  <a href="/skincare">Skincare</a>
                  <a href="/hidratantes">Hidratantes</a>
                  <a href="/sobre">Sobre nós</a>
                  <a href="/trocas">Trocas e devoluções</a>
                  <a href="/privacidade">Política de Privacidade</a>
                </nav>
              </header>
              <main>
                <h1>Botânica Cosméticos Naturais</h1>
                <p>Loja oficial de cosméticos e skincare vegano. Compre online no carrinho.</p>
                <p>Hidratante Facial R$ 89,90 · Sérum Vitamina C R$ 119,90 · Protetor Solar R$ 79,90</p>
                <p>Parcele em até 6x sem juros no cartão ou 5% de desconto no Pix.</p>
                <p>Assine o Clube Botânica e receba todo mês com desconto.</p>
                <a href="https://wa.me/5511999998888">Atendimento WhatsApp</a>
                <a href="https://instagram.com/botanicacosmeticos">Instagram</a>
              </main>
              <footer>
                <p>Botânica Cosméticos Ltda · CNPJ 11.222.333/0001-81 · São Paulo/SP</p>
                <p>Powered by Shopify</p>
              </footer>
            </body></html>
            """,
            "sitemap_urls": [
                "https://www.botanicacosmeticos.com.br/skincare/hidratante-facial",
                "https://www.botanicacosmeticos.com.br/skincare/serum-vitamina-c",
            ],
        },
        {
            "id": "demo-2",
            "url": "https://www.esportesurbanos.com.br",
            "esperado_risco": "revisao_humana",
            "esperado_id_politica": "veiculos",
            "html": """
            <html lang="pt-BR"><head><title>Esportes Urbanos — Tênis e Mobilidade</title></head>
            <body>
              <header>
                <nav>
                  <a href="/tenis">Tênis</a>
                  <a href="/patinete-eletrico">Patinete Elétrico</a>
                  <a href="/trocas">Trocas</a>
                  <a href="/privacidade">Privacidade</a>
                </nav>
              </header>
              <main>
                <h1>Esportes Urbanos</h1>
                <p>Loja esportiva com tênis de corrida R$ 399,00 e acessórios esportivos R$ 129,00.</p>
                <p>Adicione ao carrinho. 10x sem juros ou Pix com 5% OFF.</p>
              </main>
              <footer>
                <p>Esportes Urbanos Comércio Ltda · CNPJ 11.222.333/0001-81</p>
                <p>VTEX</p>
              </footer>
            </body></html>
            """,
            "sitemap_urls": [
                "https://www.esportesurbanos.com.br/tenis/corrida-pro",
                "https://www.esportesurbanos.com.br/mobilidade/patinete-eletrico-dobravel",
            ],
        },
        {
            "id": "demo-3",
            "url": "https://www.importadosprimeiralinha.com.br",
            # Sem IA contextual, candidato a proibido vai para revisao_humana (evita falso positivo)
            "esperado_risco": "revisao_humana",
            "esperado_id_politica": "falsificacao_pi",
            "html": """
            <html lang="pt-BR"><head><title>Importados Primeira Linha</title></head>
            <body>
              <main>
                <h1>Tênis Réplica Primeira Linha Importados</h1>
                <p>Vendemos réplica primeira linha dos modelos mais desejados. R$ 249,90 no Pix.</p>
                <p>Adicione ao carrinho e compre agora com envio para todo o Brasil.</p>
              </main>
            </body></html>
            """,
            "sitemap_urls": [],
        },
        {
            "id": "demo-4",
            "url": "https://www.lojagenex.com.br",
            "esperado_risco": "revisao_humana",
            "esperado_id_politica": "tipo_produto_desconhecido",
            "html": """
            <html lang="pt-BR"><head><title>Genex</title></head>
            <body>
              <main>
                <h1>Bem-vindo à Genex</h1>
                <p>Entre em contato para saber mais sobre nossas soluções e atendimento exclusivo.</p>
                <p>Atendimento comercial em horário comercial de segunda a sexta.</p>
              </main>
            </body></html>
            """,
            "sitemap_urls": [],
        },
    ]


def rodar_suite_unitaria() -> bool:
    print("=" * 72)
    print("1/3  Executando suíte unitária (sem API key)")
    print("=" * 72)
    suite = unittest.defaultTestLoader.discover(str(RAIZ / "tests"), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    return result.wasSuccessful()


def rodar_smoke_pipeline_offline() -> list[dict]:
    print("\n" + "=" * 72)
    print("2/3  Smoke test ponta a ponta do pipeline (100% offline e sem API key)")
    print("=" * 72)

    assert analyzer.modo_sem_ia() is True, "MODO_SEM_IA deveria estar ativo"
    assert analyzer.api_key_configurada() is False, "api_key_configurada() deveria ser False"

    resultados = []
    for caso in _lojas_sinteticas():
        url = caso["url"]
        info = scraper.normalize_url(url)
        paginas = [{"url": info["url_normalizada"], "html": caso["html"], "status_http": 200}]
        fake_sm = {
            "ok": bool(caso["sitemap_urls"]),
            "status": "ok" if caso["sitemap_urls"] else "indisponivel",
            "motivo": "" if caso["sitemap_urls"] else "sem sitemap no fixture offline",
            "arquivos_lidos": 1 if caso["sitemap_urls"] else 0,
            "total_sub_sitemaps": 0,
            "urls": caso["sitemap_urls"],
        }
        with patch.object(scraper, "coletar_sitemap", return_value=fake_sm), patch.object(
            scraper, "baixar_pagina_confirmacao", return_value={"ok": False, "motivo": "offline"}
        ):
            r = pipeline._analisar_paginas(
                url,
                caso["id"],
                info,
                info["url_normalizada"],
                paginas,
                [],
                usar_ia=False,
                usar_externas=False,
                fonte_site="site",
            )
        assert r["status"] == "ok", f"Esperado status ok para {url}, veio {r['status']}"
        assert r["status_ia"] == "desligada", f"IA deveria estar desligada, veio {r['status_ia']}"
        if r["nivel_risco"] != caso["esperado_risco"]:
            raise AssertionError(
                f"{url}: esperado nivel_risco={caso['esperado_risco']!r}, obtido={r['nivel_risco']!r}"
            )
        ids_pol = {a.get("id_politica") for a in (r.get("alertas") or [])}
        if caso.get("esperado_id_politica") and caso["esperado_id_politica"] not in ids_pol:
            raise AssertionError(
                f"{url}: esperado alerta id_politica={caso['esperado_id_politica']!r}, obtido={ids_pol!r}"
            )

        # Valida geração de apresentação em linguagem natural
        apres = apresentacao.modelo_painel(r)
        assert apres.get("analisavel") is True and apres.get("resumo"), f"Apresentação incompleta para {url}"
        resultados.append(r)

    # Valida ordenação de fila + edição manual do card (confirmação de produto libera para "ok")
    fila = scoring.prioridade_fila(resultados)
    assert len(fila) == 4
    editado = pipeline.aplicar_edicao_manual(
        resultados[0],
        {
            "nome_loja": "Botânica Cosméticos",
            "segmento": "Cosméticos e skincare",
            "tipo_produto_manual": "skincare",
            "observacoes_analista": "Validado no teste offline sem API key.",
        },
    )
    assert editado["nome_loja"] == "Botânica Cosméticos"
    assert editado["sinais_resumo"].get("segmento") == "Cosméticos e skincare"
    assert editado["nivel_risco"] == "ok", f"Após confirmar produto permitido, esperado ok, veio {editado['nivel_risco']}"

    print(f"{'ID':<8} {'Domínio':<32} {'Pot.':>5} {'Risco':>5} {'Nível':<15} {'Squad':<12}")
    print("-" * 80)
    for r in fila:
        print(
            f"{str(r['id']):<8} {str(r['dominio']):<32} {str(r['potencial']):>5} "
            f"{str(r['risco']):>5} {str(r['nivel_risco']):<15} {str(r['squad']):<12}"
        )
    print("OK: 4/4 lojas sintéticas + apresentação + fila + edição manual validadas.")
    return fila


def rodar_smoke_api_http(resultados_demo: list[dict]) -> None:
    print("\n" + "=" * 72)
    print("3/3  Smoke test das rotas HTTP do servidor web (sem alterar disco)")
    print("=" * 72)

    from starlette.testclient import TestClient

    client = TestClient(web_app.app)

    r_home = client.get("/")
    assert r_home.status_code == 200 and "Raio-X 360" in r_home.text

    r_state = client.get("/api/state")
    assert r_state.status_code == 200
    st = r_state.json()
    assert st["config"]["api_key_configured"] is False
    assert st["config"]["modo_sem_ia"] is True
    assert st["config"]["usar_ia_default"] is False

    r_docs = client.get("/api/docs")
    assert r_docs.status_code == 200 and "configs" in r_docs.json()

    r_rank_pot = client.get("/api/ranking-potencial")
    assert r_rank_pot.status_code == 200 and "leads" in r_rank_pot.json()

    r_rank_prod = client.get("/api/ranking")
    assert r_rank_prod.status_code == 200 and "produtos" in r_rank_prod.json()

    rotas_ok = ["/", "/api/state", "/api/docs", "/api/ranking-potencial", "/api/ranking"]
    if st.get("results"):
        primeiro = st["results"][0]
        r_apres = client.get(
            "/api/lead/apresentacao",
            params={"id": str(primeiro.get("id", "")), "url_original": str(primeiro.get("url_original", ""))},
        )
        assert r_apres.status_code == 200 and "resumo" in r_apres.json()
        rotas_ok.append("/api/lead/apresentacao")

    print(f"OK: {', '.join(rotas_ok)} responderam HTTP 200 (modo sem API key confirmado).")


def testar_url_real(url: str, usar_externas: bool) -> int:
    print("=" * 72)
    print(f"Análise ao vivo SEM API key: {url}")
    print(f"Fontes externas públicas: {'ativadas' if usar_externas else 'desligadas'}")
    print("=" * 72)
    r = pipeline.analyze_url(url, id_linha="teste-cli", usar_ia=False, usar_externas=usar_externas)
    print(f"Status:       {r.get('status')} {('(' + r.get('motivo_erro', '') + ')') if r.get('status') != 'ok' else ''}")
    print(f"Loja:         {r.get('nome_loja') or r.get('dominio')}")
    print(f"URL final:    {r.get('url_normalizada')}")
    print(f"Potencial:    {r.get('potencial')} | Risco: {r.get('risco')} ({r.get('nivel_risco')})")
    cob = r.get("cobertura")
    cob_txt = f"{round(cob * 100)}%" if isinstance(cob, (int, float)) and cob <= 1 else f"{cob}%"
    print(f"Squad:        {r.get('squad')} | Confiança: {r.get('confianca')} | Cobertura: {cob_txt}")
    print(f"IA:           {r.get('status_ia')} (nenhuma API key utilizada)")
    if r.get("alertas"):
        print("Alertas:")
        for a in r["alertas"][:5]:
            print(f"  - {a.get('alerta')}")
    if r.get("limitacoes"):
        print("Limitações:")
        for lim in r["limitacoes"][:5]:
            print(f"  - {lim}")
    return 0 if r.get("status") in ("ok", "bloqueado", "fora_do_ar", "rede_social") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Testa o Raio-X 360 sem precisar de API key.")
    parser.add_argument("--url", help="Analisa uma URL real ao vivo sem API key (ex.: https://www.sallve.com.br)")
    parser.add_argument("--sem-externas", action="store_true", help="Desliga fontes externas públicas no modo --url")
    args = parser.parse_args()

    if args.url:
        return testar_url_real(args.url, usar_externas=not args.sem_externas)

    ok_tests = rodar_suite_unitaria()
    if not ok_tests:
        print("\nFALHA: um ou mais testes unitários falharam.")
        return 1

    resultados_demo = rodar_smoke_pipeline_offline()
    rodar_smoke_api_http(resultados_demo)
    print("\nSUCESSO: todos os testes sem API key passaram!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
