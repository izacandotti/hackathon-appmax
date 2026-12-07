"""
analyzer.py — extração de sinais com IA (com citação conferida).

A IA só EXTRAI e CLASSIFICA com trecho literal do site. Quem calcula nota,
squad e fila são as regras do scoring.py.

Proteções:
- O conteúdo do site vai só dentro de <conteudo_do_site> (é dado, não instrução).
- Cada trecho citado pela IA é conferido contra o texto que enviamos.
  Trecho que não existe = sinal descartado ("desconhecido").
- Sem chave, erro 429/5xx ou JSON inválido duas vezes: seguimos sem IA
  e o pipeline registra isso nas limitações.
"""

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

from scraper import agora

PASTA_SRC = Path(__file__).resolve().parent
PASTA_RAIZ = PASTA_SRC.parent
load_dotenv(PASTA_RAIZ / ".env")

ARQUIVO_PROMPT = PASTA_SRC / "prompts" / "extracao.md"

_MODELOS_PADRAO = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-4o-mini",
    "google": "gemini-2.5-flash",
}

_PLACEHOLDER_PREFIXES = ("sua-chave", "your-api-key", "changeme", "placeholder", "xxxx")


def _chave_valida(valor: str) -> bool:
    chave = (valor or "").strip()
    if not chave or len(chave) < 12:
        return False
    low = chave.lower()
    if any(low.startswith(p) for p in _PLACEHOLDER_PREFIXES) or low in ("sk-ant-...", "sk-...", "aiza..."):
        return False
    return True


def _chave_google() -> str:
    return (os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip())


def modo_sem_ia() -> bool:
    """Retorna True quando o ambiente força execução 100% sem API key de LLM."""
    flag = os.getenv("MODO_SEM_IA", "").strip().lower()
    if flag in ("1", "true", "sim", "yes", "on"):
        return True
    prov = os.getenv("LLM_PROVIDER", "").strip().lower()
    return prov in ("none", "off", "desligada", "sem_ia")


def provider_ativo() -> str:
    """Resolve o provedor ativo: google (Gemini), openai ou anthropic (com autodetecção se omitido)."""
    prov = os.getenv("LLM_PROVIDER", "").strip().lower()
    if prov in ("google", "gemini", "google-ai-studio", "aistudio"):
        return "google"
    if prov == "openai":
        return "openai"
    if prov == "anthropic":
        return "anthropic"
    # Autodetecção conveniente quando LLM_PROVIDER não foi definido explicitamente
    if _chave_valida(os.getenv("ANTHROPIC_API_KEY", "")):
        return "anthropic"
    if _chave_valida(_chave_google()):
        return "google"
    if _chave_valida(os.getenv("OPENAI_API_KEY", "")):
        return "openai"
    return "anthropic"


def modelo_ativo() -> str:
    """Retorna o modelo ativo para o provedor escolhido."""
    prov = provider_ativo()
    mod = os.getenv("LLM_MODEL", "").strip()
    if not mod:
        return _MODELOS_PADRAO.get(prov, "claude-sonnet-5-5")
    # Evita enviar nome de modelo Claude para Google/OpenAI se o usuário só trocou LLM_PROVIDER
    if prov == "google" and mod.lower().startswith(("claude", "gpt-")):
        return _MODELOS_PADRAO["google"]
    if prov == "openai" and mod.lower().startswith(("claude", "gemini")):
        return _MODELOS_PADRAO["openai"]
    if prov == "anthropic" and mod.lower().startswith(("gemini", "gpt-")):
        return _MODELOS_PADRAO["anthropic"]
    return mod


LLM_PROVIDER = provider_ativo()
LLM_MODEL = modelo_ativo()
LLM_EFFORT = os.getenv("LLM_EFFORT", "low").strip()


def api_key_configurada() -> bool:
    """Verifica se há chave de API configurada (e não placeholder) e o modo sem IA está desligado."""
    if modo_sem_ia():
        return False
    prov = provider_ativo()
    if prov == "google":
        return _chave_valida(_chave_google())
    if prov == "openai":
        return _chave_valida(os.getenv("OPENAI_API_KEY", ""))
    return _chave_valida(os.getenv("ANTHROPIC_API_KEY", ""))

# Limita quantas chamadas de IA rodam ao mesmo tempo (o lote usa várias threads).
SEMAFORO_IA = threading.Semaphore(int(os.getenv("MAX_IA_SIMULTANEAS", "4")))
PASTA_CACHE_IA = PASTA_RAIZ / "cache"
_cache_ia_lock = threading.Lock()

# Campos que são listas de itens com evidência própria.
CAMPOS_LISTA = ("sinais_suspeitos", "duvidas_suporte_esperadas")


# ---------------------------------------------------------------------------
# Prompt
# ---------------------------------------------------------------------------

def carregar_prompt():
    """
    Lê prompts/extracao.md e separa as partes SYSTEM e USER (modelo).
    A versão do prompt é um hash curto do arquivo: mudou o texto, mudou a versão.
    """
    texto = ARQUIVO_PROMPT.read_text(encoding="utf-8")
    system = texto.split("## SYSTEM", 1)[1].split("## USER (modelo)", 1)[0].strip()
    user = texto.split("## USER (modelo)", 1)[1].split("\n---", 1)[0].strip()
    versao = "extracao-" + hashlib.sha256(texto.encode("utf-8")).hexdigest()[:8]
    return system, user, versao


SYSTEM_PROMPT, USER_MODELO, VERSAO_PROMPT = carregar_prompt()


def montar_mensagem(url_normalizada, paginas_texto, sinais_det):
    """
    Monta a mensagem do usuário. paginas_texto = [(url, texto_limpo), ...].
    Usamos replace (e não format) porque o modelo tem chaves { } do JSON.
    """
    blocos = [f"[PÁGINA: {url}]\n{texto}" for url, texto in paginas_texto]
    # Tira qualquer "</conteudo_do_site>" que o site tenha escrito, para não fechar a tag antes da hora.
    conteudo = "\n\n".join(blocos).replace("</conteudo_do_site>", "")
    resumo_det = {k: v["valor"] for k, v in sinais_det.items() if not k.startswith("_")}
    msg = USER_MODELO.replace("{url_normalizada}", url_normalizada)
    msg = msg.replace("{sinais_deterministicos_json}", json.dumps(resumo_det, ensure_ascii=False))
    msg = msg.replace("{paginas_concatenadas_com_url_de_cada_uma}", conteudo)
    return msg


# ---------------------------------------------------------------------------
# Chamada ao provedor
# ---------------------------------------------------------------------------

class ErroIA(Exception):
    """Erro da IA. temporario=True para 429/5xx/rede (vale tentar de novo)."""

    def __init__(self, motivo, temporario=False):
        super().__init__(motivo)
        self.temporario = temporario


def _chamar_anthropic(mensagens):
    import anthropic
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise ErroIA("sem chave ANTHROPIC_API_KEY no .env")
    cliente = anthropic.Anthropic(max_retries=0)  # nós mesmos controlamos as tentativas
    try:
        # Obs.: os modelos Claude atuais recusam "temperature" (erro 400).
        # A repetibilidade vem do prompt fixo, do effort baixo e da validação dos trechos.
        kwargs = dict(
            model=modelo_ativo(),
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=mensagens,
        )
        if LLM_EFFORT:
            kwargs["output_config"] = {"effort": LLM_EFFORT}
        resp = cliente.messages.create(**kwargs)
    except anthropic.RateLimitError:
        raise ErroIA("limite de requisições da IA (429)", temporario=True)
    except anthropic.APIStatusError as e:
        raise ErroIA(f"erro da API de IA (HTTP {e.status_code})", temporario=e.status_code >= 500)
    except anthropic.APIConnectionError:
        raise ErroIA("falha de conexão com a API de IA", temporario=True)
    if resp.stop_reason == "refusal":
        raise ErroIA("a IA recusou a solicitação (refusal)")
    return "".join(b.text for b in resp.content if b.type == "text")


def _chamar_openai(mensagens):
    """Alternativa simples (precisa de `pip install openai`)."""
    try:
        import openai
    except ImportError:
        raise ErroIA("pacote openai não instalado")
    if not os.getenv("OPENAI_API_KEY"):
        raise ErroIA("sem chave OPENAI_API_KEY no .env")
    cliente = openai.OpenAI(max_retries=0)
    try:
        resp = cliente.chat.completions.create(
            model=modelo_ativo(), temperature=0,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}] + mensagens)
    except openai.RateLimitError:
        raise ErroIA("limite de requisições da IA (429)", temporario=True)
    except openai.APIStatusError as e:
        raise ErroIA(f"erro da API de IA (HTTP {e.status_code})", temporario=e.status_code >= 500)
    except openai.APIConnectionError:
        raise ErroIA("falha de conexão com a API de IA", temporario=True)
    return resp.choices[0].message.content or ""


def _chamar_google(mensagens):
    """Chama a API REST oficial do Google Gemini (Google AI Studio) via requests, sem dependências extras."""
    chave = _chave_google()
    if not chave:
        raise ErroIA("sem chave GEMINI_API_KEY (ou GOOGLE_API_KEY) no .env")
    mod = modelo_ativo()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{mod}:generateContent"
    contents = []
    for m in mensagens:
        role = "model" if m.get("role") == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": str(m.get("content") or "")}]})
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "generationConfig": {
            "temperature": 0,
            "responseMimeType": "application/json",
            "maxOutputTokens": 8192,
        },
    }
    try:
        resp = requests.post(
            url,
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": chave,
            },
            json=payload,
            timeout=45,
        )
    except requests.RequestException:
        raise ErroIA("falha de conexão com a API Google Gemini", temporario=True)

    if resp.status_code == 429:
        raise ErroIA("limite de requisições do Google Gemini (429)", temporario=True)
    if resp.status_code >= 500:
        raise ErroIA(f"erro da API Google Gemini (HTTP {resp.status_code})", temporario=True)
    if resp.status_code >= 400:
        detalhe = ""
        try:
            detalhe = resp.json().get("error", {}).get("message", "")
        except Exception:
            detalhe = resp.text[:160]
        raise ErroIA(f"erro da API Google Gemini (HTTP {resp.status_code}: {detalhe})")

    try:
        body = resp.json()
    except ValueError:
        raise ErroIA("resposta inválida (não-JSON) da API Google Gemini")

    cands = body.get("candidates") or []
    if not cands:
        motivo_blq = (body.get("promptFeedback") or {}).get("blockReason")
        raise ErroIA(f"Google Gemini não retornou resposta ({motivo_blq or 'sem candidatos'})")
    cand0 = cands[0]
    if cand0.get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "RECITATION"):
        raise ErroIA(f"Google Gemini recusou a solicitação ({cand0.get('finishReason')})")
    parts = (cand0.get("content") or {}).get("parts") or []
    return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))


def chamar_ia(mensagens):
    """Chama o provedor com backoff curto: até 2 novas tentativas para 429/5xx."""
    prov = provider_ativo()
    if prov == "google":
        funcao = _chamar_google
    elif prov == "openai":
        funcao = _chamar_openai
    else:
        funcao = _chamar_anthropic
    espera = 2
    for tentativa in range(3):
        try:
            with SEMAFORO_IA:
                return funcao(mensagens)
        except ErroIA as e:
            if not e.temporario or tentativa == 2:
                raise
            time.sleep(espera)
            espera *= 2


def extrair_json(texto):
    """Tira cercas ```json e pega do primeiro '{' ao último '}'. Lança ValueError se não for JSON."""
    texto = re.sub(r"^```(?:json)?|```$", "", texto.strip(), flags=re.M).strip()
    inicio, fim = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fim < 0:
        raise ValueError("resposta sem objeto JSON")
    return json.loads(texto[inicio: fim + 1])


# ---------------------------------------------------------------------------
# Validação das citações
# ---------------------------------------------------------------------------

def _normalizar(texto):
    return re.sub(r"\s+", " ", str(texto or "")).strip().lower()


def localizar_trecho(trecho, paginas_texto):
    """
    Devolve a URL da página onde o trecho aparece (tolerando espaços), ou None.
    Se a IA juntou dois trechos reais com '...'/'…'/'[...]', só aceita se TODAS
    as partes (com pelo menos 6 caracteres) existirem literalmente na mesma página.
    """
    alvo = _normalizar(trecho).strip(" .…\"'")
    if len(alvo) < 3:
        return None
    for url, texto in paginas_texto:
        norm = _normalizar(texto)
        if alvo in norm:
            return url
    partes = [p.strip(" .…\"'") for p in re.split(r"\[\.\.\.\]|\.{3,}|…", alvo) if p.strip(" .…\"'")]
    if len(partes) >= 2 and all(len(p) >= 6 for p in partes):
        for url, texto in paginas_texto:
            norm = _normalizar(texto)
            if all(p in norm for p in partes):
                return url
    return None


def validar_resposta(dados, paginas_texto):
    """
    Confere cada trecho citado. Sinal sem trecho válido vira
    {"valor": "desconhecido", "evidencia": None}. Devolve (dados_validados, descartados).
    A URL de cada sinal é corrigida para a página onde o trecho está de fato.
    """
    validados, descartados = {}, []
    for campo, sinal in dados.items():
        if campo == "alertas_injecao":
            validados[campo] = [str(a)[:200] for a in (sinal or [])]
            continue
        if campo in CAMPOS_LISTA:
            itens_ok = []
            for item in sinal or []:
                if not isinstance(item, dict):
                    continue
                url = localizar_trecho(item.get("evidencia"), paginas_texto)
                if url:
                    itens_ok.append({**item, "url": url})
                else:
                    descartados.append(f"{campo}: trecho não encontrado no site ({str(item.get('evidencia'))[:80]!r})")
            validados[campo] = itens_ok
            continue
        if not isinstance(sinal, dict):
            continue
        url = localizar_trecho(sinal.get("evidencia"), paginas_texto)
        if url:
            validados[campo] = {**sinal, "url": url}
        else:
            if sinal.get("evidencia") and sinal.get("valor") not in (None, "", "desconhecido", [], False):
                descartados.append(f"{campo}: trecho não encontrado no site ({str(sinal.get('evidencia'))[:80]!r})")
            validados[campo] = {"valor": "desconhecido", "evidencia": None, "url": None}
    return validados, descartados


# ---------------------------------------------------------------------------
# Função principal
# ---------------------------------------------------------------------------

def extract_signals(url, paginas_texto, sinais_det):
    """
    url: URL normalizada; paginas_texto: [(url, texto_limpo)]; sinais_det: sinais do scraper.
    Devolve:
    {status_ia: ok|sem_chave|falha, motivo, modelo, versao_prompt, data,
     dados: {...validados...}, descartados: [...], alertas_injecao: [...]}
    Nunca lança exceção.
    """
    prov_atual = provider_ativo()
    mod_atual = modelo_ativo()
    saida = {"status_ia": "falha", "motivo": "", "modelo": f"{prov_atual}:{mod_atual}",
             "versao_prompt": VERSAO_PROMPT, "data": agora(), "dados": {},
             "descartados": [], "alertas_injecao": []}
    if modo_sem_ia():
        saida["status_ia"] = "desligada"
        saida["motivo"] = "Modo sem IA ativado (MODO_SEM_IA=1)"
        return saida
    if not paginas_texto:
        saida["motivo"] = "sem texto coletado para enviar à IA"
        return saida

    conteudo_msg = montar_mensagem(url, paginas_texto, sinais_det)
    chave_cache = hashlib.sha256(
        f"{prov_atual}|{mod_atual}|{LLM_EFFORT}|{VERSAO_PROMPT}|{url}".encode("utf-8")
    ).hexdigest()[:20]
    arq_cache = PASTA_CACHE_IA / f"ia_{chave_cache}.json"
    with _cache_ia_lock:
        if arq_cache.exists():
            try:
                cached = json.loads(arq_cache.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("status_ia") == "ok":
                    return cached
            except Exception:
                pass

    mensagens = [{"role": "user", "content": conteudo_msg}]
    try:
        resposta = chamar_ia(mensagens)
        try:
            dados = extrair_json(resposta)
        except ValueError:
            # Segunda chance: pedimos só o JSON.
            mensagens += [{"role": "assistant", "content": resposta or "(vazio)"},
                          {"role": "user", "content": "Responda APENAS com o JSON válido no formato pedido, sem texto antes ou depois."}]
            dados = extrair_json(chamar_ia(mensagens))
    except ErroIA as e:
        saida["status_ia"] = "sem_chave" if "sem chave" in str(e) else "falha"
        saida["motivo"] = str(e)
        return saida
    except ValueError as e:
        saida["motivo"] = f"a IA não devolveu JSON válido em 2 tentativas ({e})"
        return saida
    except Exception as e:  # qualquer outra coisa: segue sem IA
        saida["motivo"] = f"erro inesperado na IA ({type(e).__name__}: {e})"
        return saida

    if not isinstance(dados, dict):
        saida["motivo"] = "JSON da IA não é um objeto"
        return saida
    validados, descartados = validar_resposta(dados, paginas_texto)
    saida.update(status_ia="ok", dados=validados, descartados=descartados,
                 alertas_injecao=validados.get("alertas_injecao", []))
    try:
        with _cache_ia_lock:
            PASTA_CACHE_IA.mkdir(parents=True, exist_ok=True)
            arq_cache.write_text(json.dumps(saida, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return saida


def confirmar_politica_catalogo(url_pagina, texto_pagina, candidato):
    """
    Classifica uma página de categoria/produto coletada a partir do sitemap ou menu
    para confirmar um indício de política de produtos (com trecho literal conferido).
    Retorna:
    {status: "ok"|"descartado"|"falha", categoria_risco, id_politica, vende,
     item_nome, evidencia, url, motivo}
    Nunca lança exceção.
    """
    saida = {
        "status": "falha",
        "categoria_risco": "desconhecido",
        "id_politica": candidato.get("id"),
        "vende": "incerto",
        "item_nome": candidato.get("palavra") or "",
        "evidencia": "",
        "url": url_pagina or candidato.get("url") or "",
        "motivo": "",
    }
    if modo_sem_ia():
        saida["motivo"] = "Modo sem IA ativado (MODO_SEM_IA=1)"
        return saida
    if not texto_pagina or len(texto_pagina.strip()) < 40:
        saida["motivo"] = "página de confirmação sem texto útil"
        return saida

    chave = hashlib.sha256(
        f"{provider_ativo()}|{modelo_ativo()}|{LLM_EFFORT}|polcat-v1|{url_pagina}|{candidato.get('id')}".encode("utf-8")
    ).hexdigest()[:20]
    arq_cache = PASTA_CACHE_IA / f"ia_pol_{chave}.json"
    with _cache_ia_lock:
        if arq_cache.exists():
            try:
                cached = json.loads(arq_cache.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and cached.get("status") in ("ok", "descartado"):
                    return cached
            except Exception:
                pass

    conteudo = str(texto_pagina)[:9000].replace("</conteudo_do_site>", "")
    msg_user = (
        "Avalie APENAS se a página abaixo vende de fato um produto enquadrado na política da Appmax.\n"
        f"Indício encontrado no catálogo: id_politica='{candidato.get('id')}', "
        f"nivel_regra='{candidato.get('nivel')}', palavra='{candidato.get('palavra')}', "
        f"descricao='{candidato.get('descricao', '')}'.\n"
        "ATENÇÃO: produtos com bateria NÃO são proibidos. 'Materiais perigosos' é só referência internacional (zona_cinzenta).\n"
        "Veículos como patinete, patinete elétrico, bicicleta elétrica = restrito (id_politica='veiculos').\n"
        "Airsoft / réplica de arma / arma de fogo = proibido (id_politica='armas').\n"
        "Ingressos para shows/eventos = restrito (id_politica='ingressos').\n"
        "Responda APENAS com um JSON válido no formato:\n"
        '{"categoria_risco": "permitido|zona_cinzenta|restrito|proibido", '
        '"id_politica": "id_da_politica_ou_null", '
        '"vende": "sim|nao|incerto", '
        '"item_nome": "nome curto do item encontrado (ex.: patinete elétrico)", '
        '"evidencia": "trecho literal copiado exatamente da página abaixo", '
        f'"url": "{url_pagina}"}}\n\n'
        f"<conteudo_do_site>\n[PÁGINA: {url_pagina}]\n{conteudo}\n</conteudo_do_site>"
    )

    try:
        resp = chamar_ia([{"role": "user", "content": msg_user}])
        dados = extrair_json(resp)
    except Exception as e:
        saida["motivo"] = f"falha na confirmação por IA ({e})"
        return saida

    if not isinstance(dados, dict):
        saida["motivo"] = "resposta da IA não é JSON objeto"
        return saida

    ev = str(dados.get("evidencia") or "").strip()
    if not ev or not _trecho_existe(ev, texto_pagina):
        saida.update(
            status="descartado",
            motivo=f"citação da IA descartada na página de confirmação ({url_pagina})",
        )
        return saida

    saida.update(
        status="ok",
        categoria_risco=str(dados.get("categoria_risco") or "desconhecido").strip().lower(),
        id_politica=dados.get("id_politica") or candidato.get("id"),
        vende=str(dados.get("vende") or "incerto").strip().lower(),
        item_nome=str(dados.get("item_nome") or candidato.get("palavra") or "").strip(),
        evidencia=ev[:200],
        url=url_pagina,
        motivo="",
    )
    try:
        with _cache_ia_lock:
            PASTA_CACHE_IA.mkdir(parents=True, exist_ok=True)
            arq_cache.write_text(json.dumps(saida, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass
    return saida
