"""
app.py — tela Streamlit do Raio-X 360.

Rodar:  streamlit run app.py
Aba "Analisar": uma URL -> raio-x completo.
Aba "Lote": mostra results/analises.csv (gerado pelo batch.py) com filtros.
"""

import json
from pathlib import Path

import pandas as pd
import streamlit as st

# Troque para False para usar o exemplo fixo do contract.py (útil se o pipeline quebrar na demo).
USAR_PIPELINE_REAL = True

if USAR_PIPELINE_REAL:
    from pipeline import analyze_url
else:
    from contract import analyze_url_stub as analyze_url

ARQUIVO_LOTE = Path(__file__).parent / "results" / "analises.csv"

st.set_page_config(page_title="Raio-X 360", layout="wide")
st.title("Raio-X 360")
st.caption("Uma URL entra, um raio-x sai. Toda nota e todo alerta têm fonte e trecho; o que não foi encontrado aparece como 'desconhecido'.")

aba_analisar, aba_lote = st.tabs(["Analisar", "Lote"])


def link(url):
    return f"[{url}]({url})" if str(url).startswith("http") else str(url)


def mostrar_resultado(r):
    status = r.get("status")
    if status == "ok":
        st.success(f"Status: ok — {r.get('url_normalizada')}")
    else:
        st.error(f"Status: {status} — {r.get('motivo_erro')}")

    if status == "ok":
        st.markdown(f"**Loja:** {r.get('nome_loja', 'desconhecido')}  |  **Segmento:** {r.get('segmento')}")
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Potencial (0-100)", r.get("potencial"))
        c2.metric("Risco (0-100)", r.get("risco"))
        c3.metric("Confiança", f"{r.get('confianca')} ({float(r.get('cobertura') or 0):.0%} cobertura)")
        nivel = r.get("nivel_risco")
        c4.metric("Nível de risco", {"ok": "ok", "revisao_humana": "revisão humana", "bloqueado": "BLOQUEADO"}.get(nivel, nivel))

        st.subheader(f"Squad: {r.get('squad')}")
        st.write(r.get("justificativa_squad"))

        st.subheader("Produtos Appmax por fit")
        produtos = r.get("produtos_ordenados") or []
        if produtos:
            st.dataframe(pd.DataFrame([{"produto": p["produto"], "pontos": p["pontos"],
                                        "sinais (com trecho)": " | ".join(p["sinais"]),
                                        "limitação": p.get("limitacao", "")} for p in produtos]),
                         width="stretch", hide_index=True)
        else:
            st.write("Nenhum produto com sinal de fit observado.")

        st.subheader("Pontos de atenção de suporte")
        for p in r.get("pontos_suporte") or []:
            rotulo = "FATO" if p["tipo"] == "fato" else "HIPÓTESE"
            st.markdown(f"- **[{rotulo}]** {p['ponto']}  \n  <small>{p['evidencia']}</small>", unsafe_allow_html=False)

        criterios = r.get("criterios")
        if criterios:
            with st.expander("Notas por critério (nível 0-5, motivo e evidência)"):
                linhas = []
                for bloco, itens in criterios.items():
                    for nome, c in itens.items():
                        linhas.append({"bloco": bloco, "critério": nome,
                                       "nível": "desconhecido" if c["nivel"] is None else str(c["nivel"]),
                                       "motivo": c["motivo"],
                                       "evidência": (c["evidencias"][0]["trecho"] if c["evidencias"] else "")})
                st.dataframe(pd.DataFrame(linhas), width="stretch", hide_index=True)

    st.subheader("Alertas")
    alertas = r.get("alertas") or []
    if alertas:
        for a in alertas:
            st.warning(f"{a['alerta']}  \nFonte: {a.get('fonte')} — {link(a.get('url', ''))}  \nTrecho: \"{a.get('trecho', '')}\"")
    else:
        st.write("Nenhum alerta.")

    if r.get("reputacao") not in (None, "desconhecido"):
        st.subheader("Reputação")
        st.json(r["reputacao"])

    with st.expander(f"Evidências ({len(r.get('evidencias') or [])})"):
        for e in r.get("evidencias") or []:
            st.markdown(f"- **{e['fonte']}** — {link(e['url'])} — \"{e['trecho']}\" <small>({e.get('data', '')})</small>", unsafe_allow_html=True)

    st.subheader("Limitações")
    for l in r.get("limitacoes") or []:
        st.markdown(f"- {l}")

    with st.expander("JSON completo"):
        st.code(json.dumps(r, ensure_ascii=False, indent=2, default=str), language="json")


with aba_analisar:
    url = st.text_input("URL da loja", placeholder="https://www.loja.com.br")
    col1, col2 = st.columns(2)
    usar_ia = col1.checkbox("Usar IA (se houver chave no .env)", value=True)
    usar_ext = col2.checkbox("Consultar fontes externas", value=True)
    if st.button("Analisar", type="primary") and url.strip():
        with st.spinner("Coletando e analisando..."):
            if USAR_PIPELINE_REAL:
                resultado = analyze_url(url.strip(), id_linha="demo", usar_ia=usar_ia, usar_externas=usar_ext)
            else:
                resultado = analyze_url(url.strip(), id_linha="demo")
        mostrar_resultado(resultado)


with aba_lote:
    if not ARQUIVO_LOTE.exists():
        st.info("Ainda não há results/analises.csv. Rode `python batch.py` para gerar a fila.")
    else:
        df = pd.read_csv(ARQUIVO_LOTE, dtype=str).fillna("")
        df["_pos"] = pd.to_numeric(df["posicao_fila"], errors="coerce")
        df = df.sort_values("_pos")
        f1, f2, f3 = st.columns(3)
        squads = f1.multiselect("Squad", sorted(x for x in df["squad"].unique() if x))
        niveis = f2.multiselect("Nível de risco", sorted(x for x in df["nivel_risco"].unique() if x))
        status = f3.multiselect("Status", sorted(x for x in df["status"].unique() if x))
        if squads:
            df = df[df["squad"].isin(squads)]
        if niveis:
            df = df[df["nivel_risco"].isin(niveis)]
        if status:
            df = df[df["status"].isin(status)]
        st.write(f"{len(df)} linhas")
        colunas = ["posicao_fila", "id", "url_original", "status", "segmento", "potencial", "risco",
                   "confianca", "nivel_risco", "squad", "produtos_ordenados", "motivo_erro"]
        st.dataframe(df[[c for c in colunas if c in df.columns]], width="stretch", hide_index=True)
