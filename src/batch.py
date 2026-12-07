"""
batch.py — executa o pipeline Raio-X 360 em lote sobre um CSV (padrão: data/URLs.csv).

Recursos:
- Deduplicação determinística por domínio na ordem do CSV (linhas repetidas viram status='duplicado')
- Execução paralela controlada (ThreadPoolExecutor) respeitando o semáforo da IA
- Salvamento incremental em results/analises_completas.json e results/analises.csv a cada conclusão
- Ordenação final pela fila de prioridade (scoring.prioridade_fila)

Uso:
    .venv/bin/python batch.py
    .venv/bin/python batch.py data/URLs.csv --workers 4
    .venv/bin/python batch.py data/URLs.csv --sem-ia
"""

import argparse
import concurrent.futures
import json
import sys
import threading
import time
from io import StringIO
from pathlib import Path

import pandas as pd

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import pipeline
import scoring
import scraper
from contract import CAMPOS, STATUS_DUPLICADO, resultado_erro

PASTA_BASE = Path(__file__).resolve().parent.parent
PASTA_RESULTS = PASTA_BASE / "results"
ARQUIVO_JSON = PASTA_RESULTS / "analises_completas.json"
ARQUIVO_CSV = PASTA_RESULTS / "analises.csv"


def _csv_padrao():
    for nome in ("URLs.csv", "urls.csv"):
        p = PASTA_BASE / "data" / nome
        if p.exists():
            return p
    return PASTA_BASE / "data" / "URLs.csv"


def ler_csv(caminho: Path):
    texto = caminho.read_bytes().decode("utf-8-sig", errors="replace")
    df = pd.read_csv(StringIO(texto), sep=None, engine="python", dtype=str).fillna("")
    df.columns = [c.strip() for c in df.columns]
    cols_lower = {c.lower(): c for c in df.columns}
    col_url = next((cols_lower[k] for k in ("url_bruta", "url", "site", "link", "url_original") if k in cols_lower), None)
    col_id = cols_lower.get("id")
    if col_url is None:
        cands = [c for c in df.columns if c != col_id]
        col_url = cands[0]
    linhas = []
    for idx, row in df.iterrows():
        url = str(row[col_url]).strip()
        id_l = str(row[col_id]).strip() if col_id and str(row[col_id]).strip() else str(idx + 1)
        linhas.append((id_l, url))
    return linhas


def salvar_resultados(resultados):
    ordenados = scoring.prioridade_fila([dict(r) for r in resultados])
    PASTA_RESULTS.mkdir(parents=True, exist_ok=True)
    ARQUIVO_JSON.write_text(json.dumps(ordenados, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    linhas = []
    for r in ordenados:
        linha = {}
        for campo in CAMPOS:
            val = r.get(campo, "")
            if isinstance(val, (list, dict)):
                linha[campo] = json.dumps(val, ensure_ascii=False)
            elif val is None:
                linha[campo] = ""
            else:
                linha[campo] = val
        linhas.append(linha)
    pd.DataFrame(linhas, columns=CAMPOS).to_csv(ARQUIVO_CSV, index=False, encoding="utf-8")
    return ordenados


def rodar_lote(caminho_csv: Path, usar_ia=True, usar_externas=True, workers=4, limite=None):
    t0 = time.time()
    linhas = ler_csv(caminho_csv)
    if limite:
        linhas = linhas[:limite]
    total = len(linhas)
    print(f"[batch] Carregadas {total} linhas de {caminho_csv} | IA={usar_ia} | Externas={usar_externas} | Workers={workers}", flush=True)

    # Pré-aquecer Procon-SP uma única vez antes das threads
    if usar_externas:
        scraper._carregar_procon()

    # Separar tarefas únicas vs duplicados na ordem original do CSV
    primeiros_dom = {}
    tarefas = []
    duplicados = []
    for id_linha, url_bruta in linhas:
        info = scraper.normalize_url(url_bruta)
        dom = info.get("dominio")
        if info.get("tipo") == "site" and dom and dom in primeiros_dom:
            duplicados.append((id_linha, url_bruta, info, primeiros_dom[dom]))
        else:
            if info.get("tipo") == "site" and dom:
                primeiros_dom[dom] = id_linha
            tarefas.append((id_linha, url_bruta))

    print(f"[batch] Únicas para processar: {len(tarefas)} | Duplicadas detectadas: {len(duplicados)}", flush=True)

    resultados_por_id = {}
    lock = threading.Lock()
    concluidas = 0

    def _exec(item):
        id_l, url_b = item
        return id_l, pipeline.analyze_url(url_b, id_linha=id_l, usar_ia=usar_ia, usar_externas=usar_externas)

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futuros = {ex.submit(_exec, it): it for it in tarefas}
        for fut in concurrent.futures.as_completed(futuros):
            id_l, url_b = futuros[fut]
            try:
                _, res = fut.result()
            except Exception as e:
                res = resultado_erro(id_l, url_b, "erro_analise", f"{type(e).__name__}: {e}")
            with lock:
                resultados_por_id[id_l] = res
                concluidas += 1
                rep = res.get("reputacao") if isinstance(res.get("reputacao"), dict) else {}
                mop = rep.get("metricas_opiniao_cliente") or {}
                sol = mop.get("taxa_reclamacoes_resolvidas_pct")
                sol_str = f" | sol={sol}%({mop.get('fonte_taxa_resolvidas','')})" if sol is not None else ""
                print(
                    f"[{concluidas:3d}/{len(tarefas)}] id={id_l:>3} | {res['status']:11} | "
                    f"pot={str(res.get('potencial')):>4} ris={str(res.get('risco')):>4} | "
                    f"sq={str(res.get('squad')):<12} | {url_b[:42]}{sol_str}",
                    flush=True,
                )
                if concluidas % 10 == 0:
                    salvar_resultados(list(resultados_por_id.values()))

    # Montar duplicados com referência ao primeiro ID já analisado
    for id_linha, url_bruta, info, orig_id in duplicados:
        orig = resultados_por_id.get(orig_id, {})
        r_dup = resultado_erro(
            id_linha,
            url_bruta,
            STATUS_DUPLICADO,
            f"mesmo domínio já analisado na linha id={orig_id} ({info['dominio']})",
        )
        r_dup["url_normalizada"] = info["url_normalizada"]
        r_dup["dominio"] = info["dominio"]
        r_dup["nome_loja"] = orig.get("nome_loja", "")
        resultados_por_id[id_linha] = r_dup

    todos = list(resultados_por_id.values())
    ordenados = salvar_resultados(todos)
    dt = time.time() - t0
    print(f"\n[batch] CONCLUÍDO em {dt:.1f}s! {len(ordenados)} registros salvos em {ARQUIVO_JSON} e {ARQUIVO_CSV}", flush=True)
    return ordenados


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("csv", nargs="?", default=str(_csv_padrao()))
    parser.add_argument("--sem-ia", action="store_true")
    parser.add_argument("--sem-externas", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--limite", type=int, default=None)
    args = parser.parse_args()
    rodar_lote(
        Path(args.csv),
        usar_ia=not args.sem_ia,
        usar_externas=not args.sem_externas,
        workers=args.workers,
        limite=args.limite,
    )
