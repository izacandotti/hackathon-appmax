"""
app.py — servidor web do Raio-X 360 (Starlette + Uvicorn) com interface Stitch.

Rodar:
    .venv/bin/python app.py
ou:
    .venv/bin/uvicorn app:app --host 127.0.0.1 --port 8501

Integra todo o backend (pipeline.py, scraper.py, analyzer.py, scoring.py, contract.py):
- Entrada por CSV (upload drag-and-drop ou data/URLs.csv do projeto) e URLs avulsas
- Processamento em lote com deduplicação por domínio, progresso ao vivo via SSE e salvamento a cada URL
- Coleta manual assistida (analyze_manual_text) para sites bloqueados (HTTP 403/WAF) ou fora do ar
- Exportação em CSV (contrato CAMPOS), Excel (.xlsx) e JSON completo
- Consulta de método, fontes e configurações do motor de análise
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import queue
import sys
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from io import BytesIO, StringIO
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

import pandas as pd
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

_SRC_DIR = str(Path(__file__).resolve().parent)
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import analyzer
import apresentacao
import scoring
import scraper
from contract import CAMPOS, STATUS_DUPLICADO, STATUS_OK, resultado_erro
from pipeline import analyze_manual_text, analyze_url, aplicar_edicao_manual, aplicar_reclame_aqui_manual

PASTA_BASE = Path(__file__).resolve().parent.parent
PASTA_STATIC = PASTA_BASE / "static"
PASTA_RESULTS = PASTA_BASE / "results"
PASTA_DOCS = PASTA_BASE / "docs"
PASTA_CONFIG = PASTA_BASE / "config"
ARQUIVO_LOTE_CSV = PASTA_RESULTS / "analises.csv"
ARQUIVO_LOTE_JSON = PASTA_RESULTS / "analises_completas.json"


def _encontrar_csv_padrao() -> Path | None:
    """Encontra data/urls.csv ou data/URLs.csv (case-insensitive)."""
    pasta_data = PASTA_BASE / "data"
    if not pasta_data.exists():
        return None
    for nome in ("urls.csv", "URLs.csv"):
        cand = pasta_data / nome
        if cand.exists():
            return cand
    for arq in sorted(pasta_data.glob("*.csv")):
        return arq
    return None


# ---------------------------------------------------------------------------
# Utilitários de CSV, persistência e resumo
# ---------------------------------------------------------------------------

def ler_csv_urls(conteudo_bytes: bytes) -> list[dict[str, str]]:
    """
    Lê CSV (vírgula ou ponto e vírgula) e retorna lista de dicts {id, url_bruta}.
    Aceita colunas 'url_bruta', 'url', 'site', 'link', 'url_original' ou a primeira coluna não-id.
    """
    texto = conteudo_bytes.decode("utf-8-sig", errors="replace").strip()
    if not texto:
        return []
    df = pd.read_csv(StringIO(texto), sep=None, engine="python", dtype=str).fillna("")
    df.columns = [c.strip() for c in df.columns]
    cols_lower = {c.lower(): c for c in df.columns}

    col_url = next(
        (cols_lower[k] for k in ("url_bruta", "url", "site", "link", "url_original") if k in cols_lower),
        None,
    )
    col_id = cols_lower.get("id")

    if col_url is None:
        candidatas = [c for c in df.columns if c != col_id]
        if not candidatas:
            return []
        col_url = candidatas[0]

    linhas: list[dict[str, str]] = []
    for idx, row in df.iterrows():
        url = str(row[col_url]).strip()
        id_linha = str(row[col_id]).strip() if col_id and str(row[col_id]).strip() else str(idx + 1)
        linhas.append({"id": id_linha, "url_bruta": url})
    return linhas


def _serializar_para_csv(resultados: list[dict[str, Any]]) -> pd.DataFrame:
    """Converte resultados para DataFrame no formato exato de contract.CAMPOS."""
    linhas = []
    for r in resultados:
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
    return pd.DataFrame(linhas, columns=CAMPOS)


def _squad_bucket(r: dict[str, Any]) -> str:
    if r.get("status") != STATUS_OK:
        return "Não analisável"
    sq = str(r.get("squad") or "").strip()
    low = sq.lower()
    if "enterprise" in low:
        return "Enterprise"
    if "growth" in low:
        return "Growth"
    if "digital" in low:
        return "Digital"
    if "long tail" in low or "longtail" in low:
        return "Long tail"
    return "Não analisável"


def _url_clicavel(r: dict[str, Any]) -> str:
    norm = str(r.get("url_normalizada") or "").strip()
    if norm.startswith(("http://", "https://")):
        return norm
    orig = str(r.get("url_original") or "").strip()
    if orig.startswith(("http://", "https://")):
        return orig
    if orig and "." in orig and " " not in orig and not orig.startswith("@") and "@" not in orig:
        return "https://" + orig
    return ""


def _resumo_resultados(resultados: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(resultados)
    prontas = sum(1 for r in resultados if r.get("status") == STATUS_OK and r.get("nivel_risco") == "ok")
    revisao = sum(1 for r in resultados if r.get("status") == STATUS_OK and r.get("nivel_risco") == "revisao_humana")
    bloqueadas = sum(1 for r in resultados if r.get("status") == STATUS_OK and r.get("nivel_risco") == "bloqueado")
    nao_analisaveis = sum(1 for r in resultados if r.get("status") != STATUS_OK)

    by_squad = {
        "Enterprise": 0,
        "Growth": 0,
        "Digital": 0,
        "Long tail": 0,
        "Não analisável": 0,
    }
    for r in resultados:
        b = _squad_bucket(r)
        by_squad[b] = by_squad.get(b, 0) + 1

    return {
        "total": total,
        "prontas": prontas,
        "revisao_humana": revisao,
        "bloqueadas": bloqueadas,
        "nao_analisaveis": nao_analisaveis,
        "by_squad": by_squad,
    }


def _col_letter(idx: int) -> str:
    """Converte índice 0-based para letra de coluna Excel (A, B, ..., AA)."""
    out = ""
    n = idx + 1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _sheet_xml(headers: list[str], rows: list[list[Any]]) -> str:
    """Gera XML de uma planilha XLSX válida usando inlineStr e números."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">',
        "<sheetData>",
    ]

    def _row_xml(row_num: int, vals: list[Any], style: int | None = None) -> str:
        cells = []
        s_attr = f' s="{style}"' if style is not None else ""
        for col_idx, val in enumerate(vals):
            ref = f"{_col_letter(col_idx)}{row_num}"
            if val is None or val == "":
                continue
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"{s_attr}><v>{val}</v></c>')
            else:
                txt = xml_escape(str(val))
                cells.append(f'<c r="{ref}" t="inlineStr"{s_attr}><is><t>{txt}</t></is></c>')
        return f'<row r="{row_num}">{"".join(cells)}</row>'

    lines.append(_row_xml(1, headers, style=1))
    for i, row in enumerate(rows, start=2):
        lines.append(_row_xml(i, row))

    lines.append("</sheetData></worksheet>")
    return "".join(lines)


def gerar_xlsx_bytes(resultados: list[dict[str, Any]]) -> bytes:
    """Gera arquivo Excel (.xlsx) válido em memória sem dependências externas."""
    resumo_headers = [
        "Fila", "ID", "Loja", "URL", "Status", "Quadrante", "Squad",
        "Potencial", "Risco", "Nível de risco", "Confiança", "Cobertura (%)",
        "Taxa resolvidas (%)", "Fonte resolução", "Satisfação (0-100)", "Opinião cliente",
        "Segmento", "Produtos com fit", "Observação",
    ]
    resumo_rows = []
    for r in resultados:
        ok = r.get("status") == STATUS_OK
        loja = r.get("nome_loja")
        if not loja or loja == "desconhecido":
            loja = r.get("dominio") or "—"
        prods = " · ".join(p.get("produto", "") for p in (r.get("produtos_ordenados") or [])[:4]) if ok else "—"
        cob = round(float(r.get("cobertura") or 0) * 100) if ok else ""
        obs = r.get("motivo_erro") or ("Revisão humana" if r.get("nivel_risco") == "revisao_humana" else ("Bloqueado pela política" if r.get("nivel_risco") == "bloqueado" else ""))
        rep = r.get("reputacao") if isinstance(r.get("reputacao"), dict) else {}
        mop = rep.get("metricas_opiniao_cliente") if isinstance(rep.get("metricas_opiniao_cliente"), dict) else {}
        resumo_rows.append([
            r.get("posicao_fila") if r.get("posicao_fila") is not None else "",
            r.get("id", ""),
            loja if ok else "—",
            _url_clicavel(r) or r.get("url_original", ""),
            r.get("status", ""),
            r.get("quadrante", "") if ok else "",
            r.get("squad", "") if ok else "Não analisável",
            r.get("potencial") if ok and isinstance(r.get("potencial"), (int, float)) else "",
            r.get("risco") if ok and isinstance(r.get("risco"), (int, float)) else "",
            r.get("nivel_risco", "") if ok else "",
            r.get("confianca", "") if ok else "",
            cob,
            mop.get("taxa_reclamacoes_resolvidas_pct") if mop.get("taxa_reclamacoes_resolvidas_pct") is not None else "",
            mop.get("fonte_taxa_resolvidas", ""),
            mop.get("satisfacao_cliente_0_100") if mop.get("satisfacao_cliente_0_100") is not None else "",
            mop.get("sentimento_classificacao", ""),
            r.get("segmento", "") if ok else "",
            prods,
            obs,
        ])

    df_contrato = _serializar_para_csv(resultados)
    contrato_rows = df_contrato.values.tolist()

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/worksheets/sheet2.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            "<sheets>"
            '<sheet name="Resumo Raio-X 360" sheetId="1" r:id="rId1"/>'
            '<sheet name="Contrato Completo" sheetId="2" r:id="rId2"/>'
            "</sheets></workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>'
            '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/styles.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Inter"/></font><font><b/><sz val="11"/><name val="Inter"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            "</styleSheet>",
        )
        zf.writestr("xl/worksheets/sheet1.xml", _sheet_xml(resumo_headers, resumo_rows))
        zf.writestr("xl/worksheets/sheet2.xml", _sheet_xml(CAMPOS, contrato_rows))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Gerenciador de estado e jobs em background (thread-safe)
# ---------------------------------------------------------------------------

class StateManager:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.results: list[dict[str, Any]] = self._carregar_disco()
        self.job: dict[str, Any] = {
            "active": False,
            "job_id": None,
            "processed": len(self.results),
            "total": len(self.results),
            "current_url": "",
            "current_id": "",
            "in_flight": [],
            "started_at": None,
            "elapsed_s": 0.0,
            "eta_s": None,
            "status": "idle",
            "message": "Última análise concluída" if self.results else "Pronto para iniciar",
            "cancelled": False,
        }
        self._cancel_event = threading.Event()
        self._subscribers: dict[str, list[queue.Queue[dict[str, Any]]]] = {}

    def _carregar_disco(self) -> list[dict[str, Any]]:
        if ARQUIVO_LOTE_JSON.exists():
            try:
                dados = json.loads(ARQUIVO_LOTE_JSON.read_text(encoding="utf-8"))
                if isinstance(dados, list) and dados:
                    return scoring.prioridade_fila([dict(r) for r in dados])
            except Exception:
                pass
        return []

    def _salvar_disco(self, resultados: list[dict[str, Any]]) -> list[dict[str, Any]]:
        ordenados = scoring.prioridade_fila([dict(r) for r in resultados])
        PASTA_RESULTS.mkdir(parents=True, exist_ok=True)
        ARQUIVO_LOTE_JSON.write_text(
            json.dumps(ordenados, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        df_csv = _serializar_para_csv(ordenados)
        df_csv.to_csv(ARQUIVO_LOTE_CSV, index=False, encoding="utf-8")
        return ordenados

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            res = list(self.results)
            job = dict(self.job)
        csv_path = _encontrar_csv_padrao()
        default_csv: dict[str, Any] = {"exists": False, "filename": "", "count": 0, "preview": []}
        if csv_path and csv_path.exists():
            try:
                rows = ler_csv_urls(csv_path.read_bytes())
                default_csv = {
                    "exists": True,
                    "filename": csv_path.name,
                    "path": str(csv_path.relative_to(PASTA_BASE)),
                    "count": len(rows),
                    "preview": rows[:15],
                }
            except Exception:
                pass

        api_key_ok = analyzer.api_key_configurada()
        sem_ia_forcado = analyzer.modo_sem_ia()
        prov_atual = analyzer.provider_ativo()
        mod_atual = analyzer.modelo_ativo()
        return {
            "results": res,
            "summary": _resumo_resultados(res),
            "default_csv": default_csv,
            "job": job,
            "config": {
                "llm_provider": "desligada" if sem_ia_forcado else prov_atual,
                "llm_model": "—" if sem_ia_forcado else mod_atual,
                "llm_effort": "—" if (sem_ia_forcado or prov_atual != "anthropic") else analyzer.LLM_EFFORT,
                "api_key_configured": api_key_ok,
                "modo_sem_ia": sem_ia_forcado,
                "prompt_version": analyzer.VERSAO_PROMPT,
                "usar_ia_default": api_key_ok,
                "usar_externas_default": True,
            },
        }

    def clear_results(self) -> dict[str, Any]:
        with self._lock:
            if self.job["active"]:
                self._cancel_event.set()
            self.results = []
            self.job = {
                "active": False,
                "job_id": None,
                "processed": 0,
                "total": 0,
                "current_url": "",
                "current_id": "",
                "in_flight": [],
                "started_at": None,
                "elapsed_s": 0.0,
                "eta_s": None,
                "status": "idle",
                "message": "Pronto para iniciar",
                "cancelled": False,
            }
            if ARQUIVO_LOTE_JSON.exists():
                ARQUIVO_LOTE_JSON.write_text("[]", encoding="utf-8")
            if ARQUIVO_LOTE_CSV.exists():
                pd.DataFrame(columns=CAMPOS).to_csv(ARQUIVO_LOTE_CSV, index=False, encoding="utf-8")
        return self.get_snapshot()

    def _emit(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        with self._lock:
            subs = list(self._subscribers.get(job_id, []))
        for q in subs:
            q.put({"event": event_type, "data": payload})

    def subscribe(self, job_id: str) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue()
        with self._lock:
            self._subscribers.setdefault(job_id, []).append(q)
        return q

    def unsubscribe(self, job_id: str, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(job_id, [])
            if q in subs:
                subs.remove(q)

    def cancel_job(self) -> bool:
        with self._lock:
            if not self.job["active"]:
                return False
            self._cancel_event.set()
            self.job["cancelled"] = True
            self.job["message"] = "Cancelando após a URL atual..."
            return True

    def start_batch(
        self,
        items: list[dict[str, str]],
        mode: str = "replace",
        usar_ia: bool = True,
        usar_externas: bool = True,
    ) -> dict[str, Any]:
        with self._lock:
            if self.job["active"]:
                raise RuntimeError("Já existe uma análise em andamento. Aguarde ou cancele antes de iniciar outra.")
            job_id = uuid.uuid4().hex[:10]
            self._cancel_event.clear()
            base_results = [] if mode == "replace" else [dict(r) for r in self.results]
            if mode == "replace":
                self.results = []
            self.job = {
                "active": True,
                "job_id": job_id,
                "processed": 0,
                "total": len(items),
                "current_url": items[0]["url_bruta"] if items else "",
                "current_id": items[0]["id"] if items else "",
                "in_flight": [],
                "started_at": time.time(),
                "elapsed_s": 0.0,
                "eta_s": None,
                "status": "running",
                "message": f"Iniciando análise paralela de {len(items)} URL(s)...",
                "cancelled": False,
            }

        t = threading.Thread(
            target=self._run_batch,
            args=(job_id, items, base_results, usar_ia, usar_externas),
            daemon=True,
        )
        t.start()
        return {"job_id": job_id, "total": len(items)}

    def _run_batch(
        self,
        job_id: str,
        items: list[dict[str, str]],
        base_results: list[dict[str, Any]],
        usar_ia: bool,
        usar_externas: bool,
    ) -> None:
        t0 = time.time()
        resultados = list(base_results)
        vistos_dominio: dict[str, str] = {}
        for existing in resultados:
            dom_e = existing.get("dominio")
            if dom_e and dom_e != "desconhecido" and existing.get("status") != STATUS_DUPLICADO:
                vistos_dominio[dom_e] = str(existing.get("id") or "")

        total = len(items)
        max_workers = max(1, min(int(os.getenv("MAX_BATCH_WORKERS", "5")), total))
        processed_count = 0
        in_flight_map: dict[str, dict[str, str]] = {}
        batch_lock = threading.Lock()

        def _timing_fields(proc: int) -> dict[str, Any]:
            elapsed = round(time.time() - t0, 1)
            eta = round((elapsed / proc) * (total - proc), 1) if proc > 0 and proc < total else (0.0 if proc >= total else None)
            return {"elapsed_s": elapsed, "eta_s": eta}

        def _publicar_item(r: dict[str, Any], flight_key: str | None = None) -> None:
            nonlocal processed_count
            with batch_lock:
                if flight_key is not None:
                    in_flight_map.pop(flight_key, None)
                resultados.append(r)
                processed_count += 1
                ordenados = self._salvar_disco(resultados)
                in_fl = list(in_flight_map.values())
                timing = _timing_fields(processed_count)
                with self._lock:
                    self.results = ordenados
                    self.job.update({
                        "processed": processed_count,
                        "in_flight": in_fl,
                        "current_url": in_fl[0]["url_bruta"] if in_fl else "",
                        "current_id": in_fl[0]["id"] if in_fl else "",
                        "message": f"Processadas {processed_count} de {total} URL(s)",
                        **timing,
                    })
                    job_snap = dict(self.job)
            self._emit(
                job_id,
                "item",
                {
                    "job": job_snap,
                    "item": r,
                    "results": ordenados,
                    "summary": _resumo_resultados(ordenados),
                },
            )

        try:
            # Pré-aquecer Procon-SP uma única vez antes das threads
            if usar_externas:
                scraper._carregar_procon()

            # 1. Separar duplicados determinísticos na ordem do CSV (entram na tela de imediato!)
            base_ordem = max([int(r.get("ordem_insercao") or 0) for r in base_results] or [len(base_results)])
            tarefas: list[tuple[str, str, str, str, int]] = []
            for idx, item in enumerate(items, start=1):
                id_linha = str(item.get("id") or idx)
                url_bruta = str(item.get("url_bruta") or "").strip()
                origem_item = str(item.get("origem_entrada") or "csv")
                ordem_item = base_ordem + idx
                info = scraper.normalize_url(url_bruta)
                dom = info.get("dominio")
                if info.get("tipo") == "site" and dom and dom in vistos_dominio:
                    orig_id = vistos_dominio[dom]
                    r_dup = resultado_erro(
                        id_linha,
                        url_bruta,
                        STATUS_DUPLICADO,
                        f"mesmo domínio já analisado na linha id={orig_id} ({dom})",
                    )
                    r_dup["url_normalizada"] = info["url_normalizada"]
                    r_dup["dominio"] = dom
                    r_dup["origem_entrada"] = origem_item
                    r_dup["ordem_insercao"] = ordem_item
                    _publicar_item(r_dup)
                else:
                    if info.get("tipo") == "site" and dom:
                        vistos_dominio[dom] = id_linha
                    tarefas.append((f"{idx}:{id_linha}", id_linha, url_bruta, origem_item, ordem_item))

            # 2. Processar tarefas em paralelo, emitindo cada loja no exato instante em que conclui
            def _worker(fkey: str, id_l: str, url_b: str, orig_e: str, ord_i: int) -> tuple[str, dict[str, Any] | None]:
                if self._cancel_event.is_set():
                    return fkey, None
                with batch_lock:
                    in_flight_map[fkey] = {"id": id_l, "url_bruta": url_b or "(vazio)"}
                    in_fl = list(in_flight_map.values())
                    timing = _timing_fields(processed_count)
                    with self._lock:
                        self.job.update({
                            "in_flight": in_fl,
                            "current_url": in_fl[0]["url_bruta"] if in_fl else "",
                            "current_id": in_fl[0]["id"] if in_fl else "",
                            "message": f"Analisando {len(in_fl)} loja(s) em paralelo ({processed_count}/{total} concluídas)",
                            **timing,
                        })
                        job_snap = dict(self.job)
                self._emit(job_id, "progress", {"job": job_snap})

                res = analyze_url(
                    url_b,
                    id_linha=id_l,
                    usar_ia=usar_ia,
                    usar_externas=usar_externas,
                )
                res["origem_entrada"] = orig_e
                res["ordem_insercao"] = ord_i
                return fkey, res

            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                futuros = []
                for fkey, id_l, url_b, orig_e, ord_i in tarefas:
                    if self._cancel_event.is_set():
                        break
                    futuros.append(pool.submit(_worker, fkey, id_l, url_b, orig_e, ord_i))

                for fut in concurrent.futures.as_completed(futuros):
                    fkey, res = fut.result()
                    if res is None:
                        with batch_lock:
                            in_flight_map.pop(fkey, None)
                        continue
                    _publicar_item(res, flight_key=fkey)

            cancelled = self._cancel_event.is_set()
            timing = _timing_fields(processed_count)
            with self._lock:
                self.job.update({
                    "active": False,
                    "status": "cancelled" if cancelled else "done",
                    "cancelled": cancelled,
                    "in_flight": [],
                    "current_url": "",
                    "message": (
                        f"Análise cancelada ({processed_count} de {total} concluídas)"
                        if cancelled
                        else f"Análise concluída ({processed_count} de {total} em {timing['elapsed_s']:.1f}s)"
                    ),
                    **timing,
                })
                final_snap = {
                    "job": dict(self.job),
                    "results": list(self.results),
                    "summary": _resumo_resultados(self.results),
                }
            self._emit(job_id, "cancelled" if cancelled else "done", final_snap)
        except Exception as exc:
            with self._lock:
                self.job.update({
                    "active": False,
                    "in_flight": [],
                    "status": "error",
                    "message": f"Erro no processamento: {exc}",
                })
                err_snap = {"job": dict(self.job), "error": str(exc)}
            self._emit(job_id, "error", err_snap)

    def analyze_single_now(
        self,
        url_bruta: str,
        usar_ia: bool = True,
        usar_externas: bool = True,
        id_linha: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            existentes = [dict(r) for r in self.results]
        next_id = id_linha or str(
            max(
                [int(r["id"]) for r in existentes if str(r.get("id", "")).isdigit()] or [0]
            )
            + 1
        )
        info = scraper.normalize_url(url_bruta)
        dom = info.get("dominio")
        duplicado_de = None
        if info.get("tipo") == "site" and dom:
            for e in existentes:
                if e.get("dominio") == dom and e.get("status") != STATUS_DUPLICADO:
                    duplicado_de = e
                    break

        if duplicado_de is not None:
            r = resultado_erro(
                next_id,
                url_bruta,
                STATUS_DUPLICADO,
                f"mesmo domínio já analisado na linha id={duplicado_de.get('id')} ({dom})",
            )
            r["url_normalizada"] = info["url_normalizada"]
            r["dominio"] = dom
            r["nome_loja"] = duplicado_de.get("nome_loja", "")
        else:
            r = analyze_url(url_bruta, id_linha=next_id, usar_ia=usar_ia, usar_externas=usar_externas)

        max_ordem = max([int(x.get("ordem_insercao") or 0) for x in existentes] or [len(existentes)])
        r["origem_entrada"] = "manual"
        r["ordem_insercao"] = max_ordem + 1
        existentes.append(r)
        ordenados = self._salvar_disco(existentes)
        with self._lock:
            self.results = ordenados
            if not self.job["active"]:
                self.job.update({
                    "processed": len(ordenados),
                    "total": len(ordenados),
                    "status": "done",
                    "message": "Última análise concluída",
                })
        atualizado = next(
            (x for x in ordenados if str(x.get("id")) == str(r.get("id")) and x.get("url_original") == r.get("url_original")),
            r,
        )
        return {
            "item": atualizado,
            "results": ordenados,
            "summary": _resumo_resultados(ordenados),
            "job": dict(self.job),
        }

    def analyze_manual_entry(
        self,
        id_linha: str,
        url_original: str,
        conteudo_manual: str,
        usar_ia: bool = True,
        usar_externas: bool = True,
        edicao_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        novo = analyze_manual_text(
            url_original,
            conteudo_manual,
            id_linha=id_linha,
            usar_ia=usar_ia,
            usar_externas=usar_externas,
        )
        if edicao_extra and novo.get("status") == STATUS_OK:
            tem_campo = any(
                str(edicao_extra.get(k) or "").strip()
                for k in ("segmento", "categorias", "notas_adicionais")
            )
            if tem_campo:
                novo = aplicar_edicao_manual(novo, edicao_extra)
        with self._lock:
            atuais = [dict(r) for r in self.results]
        substituido = False
        atualizados = []
        for item in atuais:
            if not substituido and str(item.get("id")) == str(id_linha) and item.get("url_original") == url_original:
                if item.get("origem_entrada"):
                    novo["origem_entrada"] = item["origem_entrada"]
                if item.get("ordem_insercao"):
                    novo["ordem_insercao"] = item["ordem_insercao"]
                atualizados.append(novo)
                substituido = True
            else:
                atualizados.append(item)
        if not substituido:
            atualizados.append(novo)

        ordenados = self._salvar_disco(atualizados)
        with self._lock:
            self.results = ordenados
        atualizado = next(
            (x for x in ordenados if str(x.get("id")) == str(id_linha) and x.get("url_original") == url_original),
            novo,
        )
        return {
            "item": atualizado,
            "results": ordenados,
            "summary": _resumo_resultados(ordenados),
        }

    def update_reclame_aqui_manual(self, id_linha: str, url_original: str, dados_ra: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            atuais = [dict(r) for r in self.results]
        alvo = next(
            (item for item in atuais if str(item.get("id")) == str(id_linha) and item.get("url_original") == url_original),
            None,
        )
        if alvo is None:
            raise KeyError("Loja não encontrada no lote atual.")
        atualizado_item = aplicar_reclame_aqui_manual(alvo, dados_ra)
        novos = [
            atualizado_item if (str(item.get("id")) == str(id_linha) and item.get("url_original") == url_original) else item
            for item in atuais
        ]
        ordenados = self._salvar_disco(novos)
        with self._lock:
            self.results = ordenados
        final_item = next(
            (x for x in ordenados if str(x.get("id")) == str(id_linha) and x.get("url_original") == url_original),
            atualizado_item,
        )
        return {
            "item": final_item,
            "results": ordenados,
            "summary": _resumo_resultados(ordenados),
        }

    def update_lead_manual_edit(self, id_linha: str, url_original: str, edicao: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            atuais = [dict(r) for r in self.results]
        alvo = next(
            (item for item in atuais if str(item.get("id")) == str(id_linha) and item.get("url_original") == url_original),
            None,
        )
        if alvo is None:
            raise KeyError("Loja não encontrada no lote atual.")
        atualizado_item = aplicar_edicao_manual(alvo, edicao)
        # Preserva metadados de inserção
        if alvo.get("origem_entrada"):
            atualizado_item["origem_entrada"] = alvo["origem_entrada"]
        if alvo.get("ordem_insercao"):
            atualizado_item["ordem_insercao"] = alvo["ordem_insercao"]
        novos = [
            atualizado_item if (str(item.get("id")) == str(id_linha) and item.get("url_original") == url_original) else item
            for item in atuais
        ]
        ordenados = self._salvar_disco(novos)
        with self._lock:
            self.results = ordenados
        final_item = next(
            (x for x in ordenados if str(x.get("id")) == str(id_linha) and x.get("url_original") == url_original),
            atualizado_item,
        )
        return {
            "item": final_item,
            "results": ordenados,
            "summary": _resumo_resultados(ordenados),
        }


STATE = StateManager()


# ---------------------------------------------------------------------------
# Rotas HTTP & SSE
# ---------------------------------------------------------------------------

async def homepage(_request: Request) -> Response:
    return FileResponse(PASTA_STATIC / "index.html")


async def api_state(_request: Request) -> JSONResponse:
    return JSONResponse(STATE.get_snapshot())


async def api_csv_parse(request: Request) -> JSONResponse:
    ctype = request.headers.get("content-type", "")
    if "multipart/form-data" in ctype:
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            return JSONResponse({"error": "Nenhum arquivo CSV enviado."}, status_code=400)
        conteudo = await upload.read()
        filename = getattr(upload, "filename", "urls.csv") or "urls.csv"
        rows = ler_csv_urls(conteudo)
        if not rows:
            return JSONResponse(
                {"error": "Não encontramos URLs válidas no CSV. Verifique as colunas id e url_bruta."},
                status_code=400,
            )
        return JSONResponse({"filename": filename, "count": len(rows), "rows": rows})

    body = await request.json()
    if body.get("use_default"):
        csv_path = _encontrar_csv_padrao()
        if not csv_path or not csv_path.exists():
            return JSONResponse({"error": "Arquivo data/URLs.csv não encontrado no projeto."}, status_code=404)
        rows = ler_csv_urls(csv_path.read_bytes())
        return JSONResponse({"filename": csv_path.name, "count": len(rows), "rows": rows})

    return JSONResponse({"error": "Requisição inválida."}, status_code=400)


async def api_analyze_batch(request: Request) -> JSONResponse:
    body = await request.json()
    raw_items = body.get("items") or []
    mode = body.get("mode", "replace")
    default_ia = analyzer.api_key_configurada()
    usar_ia = False if analyzer.modo_sem_ia() else bool(body.get("usar_ia", default_ia))
    usar_externas = bool(body.get("usar_externas", True))
    limit = body.get("limit")

    items = []
    for idx, it in enumerate(raw_items, start=1):
        if isinstance(it, str):
            items.append({"id": str(idx), "url_bruta": it.strip()})
        elif isinstance(it, dict):
            items.append({
                "id": str(it.get("id") or idx),
                "url_bruta": str(it.get("url_bruta") or it.get("url") or "").strip(),
            })

    if isinstance(limit, int) and limit > 0:
        items = items[:limit]

    if not items:
        return JSONResponse({"error": "Informe pelo menos uma URL para analisar."}, status_code=400)

    try:
        info = STATE.start_batch(items, mode=mode, usar_ia=usar_ia, usar_externas=usar_externas)
        return JSONResponse(info)
    except RuntimeError as exc:
        return JSONResponse({"error": str(exc)}, status_code=409)


async def api_analyze_stream(request: Request) -> StreamingResponse:
    job_id = request.path_params["job_id"]
    q = STATE.subscribe(job_id)

    async def event_generator():
        try:
            # Envia snapshot inicial imediatamente caso o job já tenha avançado ou terminado
            snap = STATE.get_snapshot()
            yield f"event: snapshot\ndata: {json.dumps(snap, ensure_ascii=False, default=str)}\n\n"
            if not snap["job"]["active"] and snap["job"]["job_id"] == job_id:
                ev_name = snap["job"]["status"] if snap["job"]["status"] in ("done", "cancelled", "error") else "done"
                yield f"event: {ev_name}\ndata: {json.dumps(snap, ensure_ascii=False, default=str)}\n\n"
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.to_thread(q.get, True, 1.0)
                    ev = msg["event"]
                    data = json.dumps(msg["data"], ensure_ascii=False, default=str)
                    yield f"event: {ev}\ndata: {data}\n\n"
                    if ev in ("done", "cancelled", "error"):
                        break
                except queue.Empty:
                    yield ": keep-alive\n\n"
        finally:
            STATE.unsubscribe(job_id, q)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


async def api_analyze_cancel(_request: Request) -> JSONResponse:
    ok = STATE.cancel_job()
    return JSONResponse({"cancelled": ok})


async def api_analyze_single(request: Request) -> JSONResponse:
    body = await request.json()
    url_bruta = str(body.get("url") or "").strip()
    if not url_bruta:
        return JSONResponse({"error": "Informe uma URL para analisar."}, status_code=400)
    default_ia = analyzer.api_key_configurada()
    usar_ia = False if analyzer.modo_sem_ia() else bool(body.get("usar_ia", default_ia))
    usar_externas = bool(body.get("usar_externas", True))
    res = await asyncio.to_thread(STATE.analyze_single_now, url_bruta, usar_ia, usar_externas)
    return JSONResponse(res)


async def api_analyze_manual(request: Request) -> JSONResponse:
    body = await request.json()
    id_linha = str(body.get("id") or "")
    url_original = str(body.get("url_original") or "").strip()
    conteudo = str(body.get("conteudo_manual") or "").strip()
    default_ia = analyzer.api_key_configurada()
    usar_ia = False if analyzer.modo_sem_ia() else bool(body.get("usar_ia", default_ia))
    usar_externas = bool(body.get("usar_externas", True))

    if len(conteudo) < 40:
        return JSONResponse(
            {"error": "Cole pelo menos 40 caracteres do conteúdo visível da página."},
            status_code=400,
        )
    edicao_extra = {}
    if str(body.get("segmento") or "").strip():
        edicao_extra["segmento"] = str(body.get("segmento")).strip()
    if body.get("categorias") not in (None, ""):
        edicao_extra["categorias"] = body.get("categorias")
    if str(body.get("notas_adicionais") or "").strip():
        edicao_extra["notas_adicionais"] = str(body.get("notas_adicionais")).strip()

    res = await asyncio.to_thread(
        STATE.analyze_manual_entry,
        id_linha,
        url_original,
        conteudo,
        usar_ia,
        usar_externas,
        edicao_extra or None,
    )
    return JSONResponse(res)


async def api_reclame_aqui_manual(request: Request) -> JSONResponse:
    body = await request.json()
    id_linha = str(body.get("id") or "")
    url_original = str(body.get("url_original") or "").strip()
    try:
        res = await asyncio.to_thread(STATE.update_reclame_aqui_manual, id_linha, url_original, body)
        return JSONResponse(res)
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


async def api_lead_editar(request: Request) -> JSONResponse:
    body = await request.json()
    id_linha = str(body.get("id") or "")
    url_original = str(body.get("url_original") or "").strip()
    if not id_linha:
        return JSONResponse({"error": "ID da loja é obrigatório."}, status_code=400)
    try:
        res = await asyncio.to_thread(STATE.update_lead_manual_edit, id_linha, url_original, body)
        return JSONResponse(res)
    except KeyError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


async def api_results_clear(_request: Request) -> JSONResponse:
    return JSONResponse(STATE.clear_results())


def _filtrar_export(request: Request) -> list[dict[str, Any]]:
    snap = STATE.get_snapshot()
    dados = snap["results"]
    squad = (request.query_params.get("squad") or "").strip()
    q = (request.query_params.get("q") or "").strip().lower()
    if squad and squad != "all":
        dados = [r for r in dados if _squad_bucket(r) == squad]
    if q:
        dados = [
            r for r in dados
            if q in str(r.get("url_original", "")).lower()
            or q in str(r.get("url_normalizada", "")).lower()
            or q in str(r.get("nome_loja", "")).lower()
            or q in str(r.get("dominio", "")).lower()
            or q in str(r.get("segmento", "")).lower()
        ]
    return dados


async def api_export_csv(request: Request) -> Response:
    dados = _filtrar_export(request)
    csv_bytes = _serializar_para_csv(dados).to_csv(index=False).encode("utf-8-sig")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="raio_x_360_analises.csv"'},
    )


async def api_export_xlsx(request: Request) -> Response:
    dados = _filtrar_export(request)
    xlsx_bytes = gerar_xlsx_bytes(dados)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="raio_x_360_analises.xlsx"'},
    )


async def api_export_json(request: Request) -> Response:
    dados = _filtrar_export(request)
    json_bytes = json.dumps(dados, ensure_ascii=False, indent=2, default=str).encode("utf-8")
    return Response(
        content=json_bytes,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="raio_x_360_completo.json"'},
    )


async def api_ranking(request: Request) -> JSONResponse:
    snap = STATE.get_snapshot()
    ranking = scoring.ranking_por_produto(snap["results"])
    return JSONResponse(ranking)


def _construir_ranking_potencial(
    resultados: list[dict[str, Any]],
    squad: str = "",
    mostrar_bloqueadas: bool = True,
    q: str = "",
) -> dict[str, Any]:
    """
    Constrói o Ranking de Potencial: todas as lojas analisáveis (status == 'ok'),
    ordenadas estritamente da maior para a menor nota de potencial.
    Desempate: menor risco, maior cobertura, menor id.
    Não analisáveis ficam fora; bloqueadas entram marcadas e podem ser filtradas.
    """
    analisaveis_todos = [r for r in resultados if r.get("status") == STATUS_OK]
    nao_analisaveis = len(resultados) - len(analisaveis_todos)
    bloqueadas_total = sum(1 for r in analisaveis_todos if r.get("nivel_risco") == "bloqueado")

    by_squad: dict[str, int] = {"Enterprise": 0, "Growth": 0, "Digital": 0, "Long tail": 0}
    for r in analisaveis_todos:
        b = _squad_bucket(r)
        if b in by_squad:
            by_squad[b] += 1

    def _chave_potencial(r: dict[str, Any]) -> tuple:
        pot = r.get("potencial")
        pot_num = float(pot) if isinstance(pot, (int, float)) else -1.0
        ris = r.get("risco")
        ris_num = float(ris) if isinstance(ris, (int, float)) else 999.0
        cob = float(r.get("cobertura") or 0.0)
        id_s = str(r.get("id") or "")
        id_num = int(id_s) if id_s.isdigit() else 999999
        return (-pot_num, ris_num, -cob, id_num)

    ordenados_pot = sorted(analisaveis_todos, key=_chave_potencial)
    itens = []
    q_low = (q or "").strip().lower()
    for pos_geral, r in enumerate(ordenados_pot, start=1):
        sq_b = _squad_bucket(r)
        eh_bloq = r.get("nivel_risco") == "bloqueado"
        if squad and squad != "all" and sq_b != squad:
            continue
        if not mostrar_bloqueadas and eh_bloq:
            continue
        if q_low:
            hay = " ".join([
                str(r.get("nome_loja", "")),
                str(r.get("dominio", "")),
                str(r.get("url_original", "")),
                str(r.get("url_normalizada", "")),
                str(r.get("segmento", "")),
                sq_b,
            ]).lower()
            if q_low not in hay:
                continue
        nome = r.get("nome_loja")
        if not nome or str(nome).lower() == "desconhecido":
            dom = str(r.get("dominio") or "").strip()
            nome = dom.split(".")[0].capitalize() if dom and dom != "desconhecido" else f"ID {r.get('id')}"
        itens.append({
            "posicao_potencial": len(itens) + 1,
            "posicao_potencial_geral": pos_geral,
            "posicao_fila": r.get("posicao_fila"),
            "id": r.get("id"),
            "nome_loja": nome,
            "dominio": r.get("dominio", ""),
            "url_original": r.get("url_original", ""),
            "url_normalizada": r.get("url_normalizada", ""),
            "url_clicavel": _url_clicavel(r),
            "squad": sq_b,
            "potencial": r.get("potencial"),
            "risco": r.get("risco"),
            "nivel_risco": r.get("nivel_risco", "ok"),
            "bloqueada": eh_bloq,
            "confianca": r.get("confianca", "baixa"),
            "cobertura": r.get("cobertura", 0),
            "segmento": r.get("segmento", ""),
        })

    return {
        "total_analisaveis": len(analisaveis_todos),
        "total_nao_analisaveis": nao_analisaveis,
        "total_bloqueadas": bloqueadas_total,
        "by_squad": by_squad,
        "leads": itens,
    }


async def api_ranking_potencial(request: Request) -> JSONResponse:
    snap = STATE.get_snapshot()
    squad = (request.query_params.get("squad") or "").strip()
    mostrar_bloq = (request.query_params.get("mostrar_bloqueadas") or "true").strip().lower() not in ("false", "0", "no")
    q = (request.query_params.get("q") or "").strip()
    return JSONResponse(_construir_ranking_potencial(snap["results"], squad=squad, mostrar_bloqueadas=mostrar_bloq, q=q))


async def api_ranking_potencial_export(request: Request) -> Response:
    snap = STATE.get_snapshot()
    squad = (request.query_params.get("squad") or "").strip()
    mostrar_bloq = (request.query_params.get("mostrar_bloqueadas") or "true").strip().lower() not in ("false", "0", "no")
    q = (request.query_params.get("q") or "").strip()
    dados = _construir_ranking_potencial(snap["results"], squad=squad, mostrar_bloqueadas=mostrar_bloq, q=q)
    cols = [
        "posicao_potencial", "id", "loja", "url", "squad",
        "potencial", "risco", "nivel_risco", "confianca", "posicao_fila", "segmento",
    ]
    linhas = [
        {
            "posicao_potencial": ld["posicao_potencial"],
            "id": ld["id"],
            "loja": ld["nome_loja"],
            "url": ld["url_clicavel"] or ld["url_original"],
            "squad": ld["squad"],
            "potencial": ld["potencial"],
            "risco": ld["risco"],
            "nivel_risco": ld["nivel_risco"],
            "confianca": ld["confianca"],
            "posicao_fila": ld["posicao_fila"],
            "segmento": ld["segmento"],
        }
        for ld in dados["leads"]
    ]
    csv_bytes = pd.DataFrame(linhas, columns=cols).to_csv(index=False).encode("utf-8-sig")
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="raio_x_360_ranking_potencial.csv"'},
    )


async def api_ranking_export(request: Request) -> Response:
    snap = STATE.get_snapshot()
    ranking = scoring.ranking_por_produto(snap["results"])
    produto_id = (request.query_params.get("produto") or "").strip()
    q = (request.query_params.get("q") or "").strip().lower()

    produtos = ranking["produtos"]
    if produto_id:
        produtos = [p for p in produtos if p["id"] == produto_id]

    linhas = []
    for p in produtos:
        for ld in p["leads"]:
            if q:
                hay = " ".join([
                    str(ld.get("nome_loja", "")),
                    str(ld.get("dominio", "")),
                    str(ld.get("url_original", "")),
                    str(ld.get("squad", "")),
                    str(p.get("nome", "")),
                ]).lower()
                if q not in hay:
                    continue
            sinais_txt = " | ".join(f"{s['rotulo']} (+{s['pontos']})" for s in ld.get("sinais", []))
            evs_txt = " | ".join(s["trecho"] for s in ld.get("sinais", []) if s.get("trecho"))
            linhas.append({
                "posicao_produto": ld["posicao_produto"],
                "produto_id": p["id"],
                "produto": p["nome"],
                "id_loja": ld["id"],
                "posicao_fila_geral": ld["posicao_fila"],
                "loja": ld["nome_loja"],
                "url": ld["url_normalizada"] or ld["url_original"],
                "squad": ld["squad"],
                "potencial": ld["potencial"],
                "risco": ld["risco"],
                "nivel_risco": ld["nivel_risco"],
                "pontos_fit": ld["pontos"],
                "max_pontos_fit": ld["max_pontos"],
                "sinais_observados": sinais_txt,
                "evidencias_trecho": evs_txt,
            })

    cols = [
        "posicao_produto", "produto_id", "produto", "id_loja", "posicao_fila_geral",
        "loja", "url", "squad", "potencial", "risco", "nivel_risco",
        "pontos_fit", "max_pontos_fit", "sinais_observados", "evidencias_trecho",
    ]
    csv_bytes = pd.DataFrame(linhas, columns=cols).to_csv(index=False).encode("utf-8-sig")
    fname = f"raio_x_360_ranking_{produto_id}.csv" if produto_id else "raio_x_360_ranking_produtos.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


async def api_lead_apresentacao(request: Request) -> JSONResponse:
    id_param = (request.query_params.get("id") or "").strip()
    url_param = (request.query_params.get("url_original") or "").strip()
    snap = STATE.get_snapshot()
    alvo = next(
        (
            r for r in snap["results"]
            if str(r.get("id")) == id_param and (not url_param or r.get("url_original") == url_param)
        ),
        None,
    )
    if alvo is None:
        return JSONResponse({"error": "Lead não encontrado."}, status_code=404)
    return JSONResponse(apresentacao.modelo_painel(alvo))


_ROTULOS_CRITERIOS_UI: dict[str, str] = {
    "maturidade_ecommerce": "Maturidade do e-commerce",
    "fit_portfolio": "Fit com o portfólio",
    "porte_presenca": "Porte e presença digital",
    "oportunidades_melhoria": "Oportunidades de melhoria",
    "identificacao_empresarial": "Identificação empresarial",
    "politica_produtos": "Política de produtos",
    "reputacao": "Reputação",
    "transparencia_empresarial": "Transparência empresarial",
    "seguranca_confiabilidade": "Segurança e confiabilidade",
    "atividade_suspeita": "Atividade suspeita",
}

_DESCRICAO_CRITERIO_UI: dict[str, str] = {
    "maturidade_ecommerce": "Plataforma de e-commerce, carrinho/checkout, meios de pagamento e políticas visíveis.",
    "fit_portfolio": "Quantidade de produtos do portfólio Appmax com sinais correspondentes no site.",
    "porte_presenca": "Tamanho do catálogo, redes sociais ativas, porte do CNPJ e lojas físicas.",
    "oportunidades_melhoria": "Lacunas observáveis que produtos Appmax resolvem (sem Pix, boleto, cashback, recorrência).",
    "identificacao_empresarial": "CNPJ no site, situação ativa na base pública e compatibilidade com a marca.",
    "politica_produtos": "Enquadramento do catálogo na política da Appmax (permitido, zona cinzenta, restrito ou proibido).",
    "reputacao": "Índices de solução e reclamações em fontes externas (Consumidor.gov, Reclame Aqui e Procon-SP).",
    "transparencia_empresarial": "Situação cadastral do CNPJ, aderência da razão social à marca e políticas de troca/privacidade.",
    "seguranca_confiabilidade": "Uso de HTTPS, idade do domínio e verificação de ameaças (Safe Browsing).",
    "atividade_suspeita": "Sinais de preço irreal, promessas impossíveis, urgência falsa ou uso indevido do nome Appmax.",
}


def _rotulo_pt(chave: str) -> str:
    if chave in _ROTULOS_CRITERIOS_UI:
        return _ROTULOS_CRITERIOS_UI[chave]
    txt = apresentacao.ROTULOS.get(chave) or apresentacao.rotulo(chave)
    return txt[0].upper() + txt[1:] if txt else chave


def _resumo_regra_squad(regra: dict[str, Any], limiares: dict[str, Any]) -> str:
    """Traduz uma entrada de config/squads.json -> arvore para uma frase clara usando os limiares do JSON."""
    sq = str(regra.get("squad") or "").strip()
    low = sq.lower()
    if low == "digital":
        return "Produto digital (curso, mentoria, e-book ou infoproduto) ou planos, clube e assinatura como oferta principal."
    if low == "enterprise":
        plats = ", ".join(limiares.get("plataformas_robustas") or ["VTEX", "Magento"])
        cat_min = f"{int(limiares.get('catalogo_enterprise_min', 2000)):,}".replace(",", ".")
        return (
            f"Pelo menos 2 sinais entre plataforma robusta ({plats}), catálogo acima de {cat_min} produtos, "
            "marketplace, porte CNPJ 'Demais' ou presença em lojas físicas."
        )
    if low == "growth":
        plats = ", ".join(limiares.get("plataformas_profissionais") or ["Shopify", "Nuvemshop", "Tray"])
        faixa = limiares.get("catalogo_growth") or [100, 2000]
        c_min = f"{int(faixa[0]):,}".replace(",", ".")
        c_max = f"{int(faixa[1]):,}".replace(",", ".")
        anos = max(1, round(int(limiares.get("idade_dominio_growth_meses", 24)) / 12))
        return (
            f"Pelo menos 2 sinais entre plataforma profissional ({plats}), catálogo de {c_min} a {c_max} produtos, "
            f"cartão + Pix + boleto, redes sociais ativas ou domínio com mais de {anos} anos."
        )
    return "Quando nenhuma das regras anteriores se aplica; com pouca cobertura de dados, entra como provisório."


def _resumo_criterio_regua(chave: str, cfg_criterio: dict[str, Any]) -> str:
    """Retorna frase curta de 'O que é analisado' a partir da definição em scoring.json."""
    if chave in _DESCRICAO_CRITERIO_UI:
        return _DESCRICAO_CRITERIO_UI[chave]
    regua = cfg_criterio.get("regua") or {}
    partes = [str(v).strip() for v in regua.values() if str(v).strip()]
    return partes[-1] if partes else "Avaliado na régua de 0 a 5."


async def api_docs(_request: Request) -> JSONResponse:
    configs: dict[str, Any] = {}
    for nome in ("scoring", "squads", "portfolio", "policies"):
        arq = PASTA_CONFIG / f"{nome}.json"
        if arq.exists():
            configs[nome] = json.loads(arq.read_text(encoding="utf-8"))

    sc = configs.get("scoring") or {}
    sq = configs.get("squads") or {}
    pf = configs.get("portfolio") or {}

    potencial = [
        {
            "chave": k,
            "criterio": _rotulo_pt(k),
            "peso": v.get("peso") if isinstance(v, dict) else v,
            "analisado": _resumo_criterio_regua(k, v if isinstance(v, dict) else {}),
        }
        for k, v in (sc.get("potencial", {}).get("criterios") or {}).items()
    ]
    risco = [
        {
            "chave": k,
            "criterio": _rotulo_pt(k),
            "peso": v.get("peso") if isinstance(v, dict) else v,
            "analisado": _resumo_criterio_regua(k, v if isinstance(v, dict) else {}),
        }
        for k, v in (sc.get("risco", {}).get("criterios") or {}).items()
    ]

    lim_sq = sq.get("limiares") or {}
    arvore_sq = sorted(sq.get("arvore") or [], key=lambda x: int(x.get("ordem") or 99))
    squads_lista = [
        {
            "ordem": a.get("ordem"),
            "squad": a.get("squad"),
            "regra": _resumo_regra_squad(a, lim_sq),
        }
        for a in arvore_sq
    ]

    portfolio_lista = [
        {
            "id": p.get("id"),
            "produto": p.get("nome"),
            "sinais": [
                {"rotulo": _rotulo_pt(sk), "pontos": sp}
                for sk, sp in (p.get("sinais") or {}).items()
            ],
            "limitacao": p.get("limitacao") or "",
        }
        for p in (pf.get("produtos") or [])
    ]

    return JSONResponse({
        "configs": configs,
        "criterios_pesos": {
            "potencial": potencial,
            "risco": risco,
            "squads": squads_lista,
            "portfolio": portfolio_lista,
        },
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


routes = [
    Route("/", homepage),
    Route("/api/state", api_state),
    Route("/api/csv/parse", api_csv_parse, methods=["POST"]),
    Route("/api/analyze/batch", api_analyze_batch, methods=["POST"]),
    Route("/api/analyze/stream/{job_id}", api_analyze_stream),
    Route("/api/analyze/cancel", api_analyze_cancel, methods=["POST"]),
    Route("/api/analyze/single", api_analyze_single, methods=["POST"]),
    Route("/api/analyze/manual", api_analyze_manual, methods=["POST"]),
    Route("/api/reclame-aqui/manual", api_reclame_aqui_manual, methods=["POST"]),
    Route("/api/lead/editar", api_lead_editar, methods=["POST"]),
    Route("/api/results/clear", api_results_clear, methods=["POST"]),
    Route("/api/export/csv", api_export_csv),
    Route("/api/export/xlsx", api_export_xlsx),
    Route("/api/export/json", api_export_json),
    Route("/api/ranking", api_ranking),
    Route("/api/ranking/export", api_ranking_export),
    Route("/api/ranking-potencial", api_ranking_potencial),
    Route("/api/ranking-potencial/export", api_ranking_potencial_export),
    Route("/api/lead/apresentacao", api_lead_apresentacao),
    Route("/api/docs", api_docs),
    Mount("/static", app=StaticFiles(directory=str(PASTA_STATIC)), name="static"),
]

PASTA_STATIC.mkdir(parents=True, exist_ok=True)
app = Starlette(debug=False, routes=routes)


if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8501"))
    uvicorn.run(app, host=host, port=port, log_level="info")
