"""
scraper.py — coleta de dados do Raio-X 360.

O que este arquivo faz:
1. normalize_url: limpa a URL que veio da planilha (UTM, maiúsculas, espaços...).
2. fetch: baixa até 3 páginas do site (home + produto + institucional),
   respeitando robots.txt e recusando endereços internos (proteção SSRF).
3. sinais_deterministicos: acha sinais SEM IA (plataforma, CNPJ, Pix...),
   cada um com evidência {fonte, url, trecho, data}.
4. texto_limpo: texto visível da página, para mandar à IA.
5. Fontes externas (BrasilAPI, RDAP, Wayback, Procon, Safe Browsing,
   Reclame Aqui): ficam no fim do arquivo.

Regra de ouro: o que não foi encontrado fica de fora (vira "desconhecido"
lá na nota). Nunca inventar. Nunca contornar bloqueio.
"""

import concurrent.futures
import gzip
import ipaddress
import json
import os
import re
import socket
import statistics
import threading
import time
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from urllib import robotparser
from urllib.parse import parse_qsl, quote_plus, urlencode, urljoin, urlparse, urlunparse

import requests
import tldextract
from bs4 import BeautifulSoup
from dotenv import load_dotenv

load_dotenv()

HTTP_TIMEOUT = float(os.getenv("HTTP_TIMEOUT_SEGUNDOS", "10"))
USER_AGENT = os.getenv("USER_AGENT", "RaioX360-Hackathon/1.0")
MAX_PAGINAS = int(os.getenv("MAX_PAGINAS_POR_SITE", "3"))
MAX_BYTES_PAGINA = 3_000_000      # não baixa páginas gigantes (3 MB)
LIMITE_TEXTO_IA = 12_000          # caracteres de texto por página enviados à IA

# Lista de sufixos embutida no pacote: não precisa de internet para funcionar.
_tld = tldextract.TLDExtract(suffix_list_urls=())

# Domínios que são redes sociais / agregadores de link (não são loja própria).
REDES_SOCIAIS = {
    "instagram.com", "facebook.com", "fb.com", "tiktok.com", "linktr.ee",
    "wa.me", "whatsapp.com", "twitter.com", "x.com", "youtube.com",
    "pinterest.com", "kwai.com", "threads.net",
}

# Parâmetros de rastreamento que tiramos da URL.
PARAMS_RASTREIO = {"fbclid", "gclid", "gclsrc", "msclkid", "igshid", "srsltid",
                   "_ga", "mc_cid", "mc_eid", "ref", "yclid", "ttclid"}


def agora():
    """Data/hora atual em texto ISO (UTC). Usada em todas as evidências."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def evidencia(url, trecho, fonte="site"):
    """Formato padrão de evidência: {fonte, url, trecho, data}."""
    trecho = re.sub(r"\s+", " ", str(trecho)).strip()[:200]
    return {"fonte": fonte, "url": url, "trecho": trecho, "data": agora()}


# ---------------------------------------------------------------------------
# 1. Normalização da URL
# ---------------------------------------------------------------------------

def _limpar_texto_url(url_bruta):
    """Remove sujeira comum de planilhas (aspas, espaços, pontuação nas bordas, esquemas mal digitados)."""
    bruto = (url_bruta or "").replace("\u200b", "").replace("\ufeff", "").replace("\u00a0", " ").strip()
    if not bruto:
        return ""
    # Se veio texto com URL embutida (ex.: "Site: https://loja.com.br" ou "Loja (www.loja.com.br)"), extrai o link.
    if " " in bruto:
        m = re.search(r"(?:https?://|www\.)\S+", bruto, re.I)
        if m:
            bruto = m.group(0)
        else:
            bruto = re.sub(r"\s+", "", bruto)
    texto = bruto.strip(" \"'`<>()[]{};,|")
    texto = texto.replace("\\", "/")
    # Corrige esquemas duplicados ou mal digitados (htps://, https:/, http//, ttp://)
    texto = re.sub(r"^(?:https?://)+", lambda m: "https://" if "https" in m.group(0).lower() else "http://", texto, flags=re.I)
    texto = re.sub(r"^(?:ht+ps?|ttps?):/+", lambda m: "https://" if "s" in m.group(0).lower() else "http://", texto, flags=re.I)
    texto = re.sub(r"^(https?)//+", r"\1://", texto, flags=re.I)
    return texto


def normalize_url(url_bruta):
    """
    Recebe o texto da planilha e devolve:
    {url_normalizada, dominio, tipo: site|rede_social|invalida, pagina_interna, motivo}
    - url_normalizada: home do site (ex.: https://www.loja.com.br/)
    - dominio: domínio registrável (ex.: loja.com.br), usado para deduplicar
    - pagina_interna: URL limpa da página interna, se a planilha apontava para uma
    """
    resultado = {"url_normalizada": "", "dominio": "", "tipo": "invalida",
                 "pagina_interna": None, "motivo": ""}
    texto = _limpar_texto_url(url_bruta)

    if not texto:
        resultado["motivo"] = "campo vazio"
        return resultado

    # "@sallve" = perfil de rede social, não é site.
    if texto.startswith("@"):
        resultado.update(tipo="rede_social", url_normalizada=texto.lower(),
                         motivo=f"perfil de rede social ({texto}), sem site próprio")
        return resultado

    # "atendimento@loja.com.br" = e-mail, não URL. Não adivinhamos o site.
    if re.fullmatch(r"[^/@\s]+@[^/@\s]+\.[^/@\s]+", texto):
        resultado["motivo"] = f"é um e-mail, não uma URL ({texto})"
        return resultado

    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", texto):
        texto = "https://" + texto

    partes = urlparse(texto)
    esquema = partes.scheme.lower()
    if esquema not in ("http", "https"):
        resultado["motivo"] = f"esquema não permitido ({esquema}); só http/https"
        return resultado

    host = (partes.hostname or "").lower().strip(".")
    if not host or not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host:
        resultado["motivo"] = f"não parece um endereço de site ({url_bruta!r})"
        return resultado

    # IP direto: recusado (só aceitamos sites públicos por nome).
    try:
        ipaddress.ip_address(host)
        resultado["motivo"] = "endereço IP direto não é aceito"
        return resultado
    except ValueError:
        pass

    ext = _tld(host)
    if not ext.suffix or not ext.domain:
        resultado["motivo"] = f"domínio com terminação inexistente ou reservada ({host})"
        return resultado
    dominio = f"{ext.domain}.{ext.suffix}"

    # Tira parâmetros de rastreamento (utm_*, fbclid...) e o #fragmento.
    params = [(k, v) for k, v in parse_qsl(partes.query, keep_blank_values=True)
              if not k.lower().startswith("utm_") and k.lower() not in PARAMS_RASTREIO]
    caminho = partes.path or "/"
    try:
        porta_num = partes.port
    except ValueError:
        resultado["motivo"] = f"porta inválida na URL ({url_bruta!r})"
        return resultado
    porta = f":{porta_num}" if porta_num and porta_num not in (80, 443) else ""
    home = f"{esquema}://{host}{porta}/"

    resultado["dominio"] = dominio
    resultado["url_normalizada"] = home

    if dominio in REDES_SOCIAIS:
        resultado["tipo"] = "rede_social"
        resultado["url_normalizada"] = urlunparse((esquema, host, caminho.rstrip("/") or "/", "", urlencode(params), ""))
        resultado["motivo"] = (f"link de rede social/agregador ({dominio}); "
                               "redes sociais não são coletadas (exigem login e têm termos restritivos)")
        return resultado

    resultado["tipo"] = "site"
    if caminho not in ("", "/") or params:
        resultado["pagina_interna"] = urlunparse((esquema, host + porta, caminho, "", urlencode(params), ""))
    return resultado


# ---------------------------------------------------------------------------
# 2. Download das páginas (com proteção SSRF e robots.txt)
# ---------------------------------------------------------------------------

class ErroColeta(Exception):
    """Erro de coleta já traduzido para um status do contrato + motivo."""

    def __init__(self, status, motivo):
        super().__init__(motivo)
        self.status = status
        self.motivo = motivo


def checar_host_publico(host):
    """
    Proteção SSRF: resolve o nome e recusa se algum IP for privado,
    localhost, link-local, reservado ou multicast.
    """
    if host in ("localhost",) or host.endswith(".localhost") or host.endswith(".local"):
        raise ErroColeta("invalida", f"endereço interno recusado ({host})")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        raise ErroColeta("fora_do_ar", f"DNS não resolveu ({host})")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        # Redes com NAT64 (64:ff9b::/96) e IPv4-mapeado (::ffff:x.x.x.x) levam um
        # IPv4 "dentro" do IPv6: conferimos esse IPv4 de verdade.
        if ip.version == 6:
            if ip in ipaddress.ip_network("64:ff9b::/96"):
                ip = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
            elif ip.ipv4_mapped:
                ip = ip.ipv4_mapped
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise ErroColeta("invalida", f"{host} aponta para IP não público ({ip}); recusado")


_local_http = threading.local()


def _obter_sessao():
    """Uma requests.Session por thread (seguro para processamento em lote paralelo)."""
    sessao = getattr(_local_http, "sessao", None)
    if sessao is None:
        sessao = requests.Session()
        sessao.headers.update({"User-Agent": USER_AGENT,
                               "Accept-Language": "pt-BR,pt;q=0.9"})
        _local_http.sessao = sessao
    return sessao


def http_get(url, timeout=None, max_redirects=5, aceitar_json=False, max_bytes=None):
    """
    GET seguro: confere o host antes de cada redirecionamento (SSRF) e
    limita o tamanho. Devolve o objeto Response (com .texto decodificado).
    Erros de rede viram ErroColeta com status e motivo exato.
    """
    timeout = timeout or HTTP_TIMEOUT
    limite_bytes = max_bytes or MAX_BYTES_PAGINA
    atual = url
    for _ in range(max_redirects + 1):
        partes = urlparse(atual)
        if partes.scheme not in ("http", "https"):
            raise ErroColeta("invalida", f"redirecionou para esquema não permitido: {atual}")
        checar_host_publico(partes.hostname or "")
        try:
            r = _obter_sessao().get(atual, timeout=timeout, allow_redirects=False, stream=True,
                                    headers={"Accept": "application/json"} if aceitar_json else None)
        except requests.exceptions.SSLError as e:
            raise ErroColeta("fora_do_ar", f"erro de certificado HTTPS ({type(e).__name__})")
        except requests.exceptions.Timeout:
            raise ErroColeta("fora_do_ar", f"timeout de {timeout:.0f} s")
        except requests.exceptions.ConnectionError as e:
            texto = str(e)
            if "NameResolution" in texto or "Name or service not known" in texto:
                raise ErroColeta("fora_do_ar", f"DNS não resolveu ({partes.hostname})")
            if "refused" in texto.lower():
                raise ErroColeta("fora_do_ar", "conexão recusada pelo servidor")
            raise ErroColeta("fora_do_ar", f"falha de conexão ({type(e).__name__})")
        except requests.exceptions.RequestException as e:
            raise ErroColeta("fora_do_ar", f"falha na requisição ({type(e).__name__})")

        if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
            destino = r.headers.get("Location")
            r.close()
            if not destino:
                raise ErroColeta("fora_do_ar", f"redirecionamento HTTP {r.status_code} sem destino")
            atual = urljoin(atual, destino)
            continue

        # Lê no máximo limite_bytes.
        conteudo = b""
        for pedaco in r.iter_content(64 * 1024):
            conteudo += pedaco
            if len(conteudo) > limite_bytes:
                break
        r._content = conteudo
        if not r.encoding or (r.encoding.lower() == "iso-8859-1" and "charset" not in r.headers.get("content-type", "").lower()):
            r.encoding = "utf-8"
        r.url_final = atual
        return r
    raise ErroColeta("fora_do_ar", f"mais de {max_redirects} redirecionamentos")


_robots_cache = {}
_robots_sitemaps_cache = {}
_robots_lock = threading.Lock()


def _carregar_robots(url):
    """Lê o robots.txt do host uma única vez, retornando (RobotFileParser, lista_sitemaps)."""
    partes = urlparse(url)
    base = f"{partes.scheme}://{partes.netloc}"
    with _robots_lock:
        rp = _robots_cache.get(base)
        sitemaps = _robots_sitemaps_cache.get(base)
    if rp is None:
        rp = robotparser.RobotFileParser()
        sitemaps = []
        try:
            r = http_get(base + "/robots.txt", timeout=min(HTTP_TIMEOUT, 5))
            if r.status_code == 200:
                linhas = r.text.splitlines()
                rp.parse(linhas)
                for linha in linhas:
                    m = re.match(r"^\s*sitemap\s*:\s*(\S+)", linha, re.I)
                    if m:
                        sm_url = urljoin(base + "/", m.group(1).strip())
                        if sm_url not in sitemaps:
                            sitemaps.append(sm_url)
            else:
                rp.parse([])  # sem robots.txt = tudo permitido
        except ErroColeta:
            rp.parse([])
        with _robots_lock:
            _robots_cache[base] = rp
            _robots_sitemaps_cache[base] = sitemaps
    return rp, list(sitemaps or [])


def robots_permite(url):
    """Lê o robots.txt do host (uma vez) e diz se nosso User-Agent pode acessar a URL."""
    rp, _ = _carregar_robots(url)
    return rp.can_fetch(USER_AGENT, url)


def robots_sitemaps(url):
    """Retorna as URLs declaradas em 'Sitemap:' no robots.txt do host."""
    _, sitemaps = _carregar_robots(url)
    return sitemaps


# Marcadores reais de página de desafio/bloqueio anti-robô.
MARCADORES_CHALLENGE_FORTES = [
    "cf-challenge", "/cdn-cgi/challenge-platform", "px-captcha",
    "attention required! | cloudflare", "verify you are human",
    "are you a robot", "enable javascript and cookies to continue",
    "<title>just a moment...</title>", "<title>access denied</title>",
]
# Marcadores genéricos (muitas lojas VTEX/Shopify incluem reCAPTCHA invisível em scripts).
MARCADORES_CAPTCHA_GENERICOS = ["g-recaptcha", "hcaptcha", "captcha"]


def _parece_captcha(html):
    baixo = html.lower()
    txt = texto_visivel(html)
    # 1. Marcadores fortes de página de bloqueio (só com pouco texto visível).
    if len(txt) < 1500:
        forte = next((m for m in MARCADORES_CHALLENGE_FORTES if m in baixo), None)
        if forte:
            return forte
    # 2. Marcadores genéricos só contam em páginas pequenas sem cara de loja real.
    if len(html) < 50_000 and len(txt) < 500:
        tem_sinal_loja = any(p in baixo for p in ("r$", "comprar", "carrinho", "application/ld+json"))
        if not tem_sinal_loja:
            gen = next((m for m in MARCADORES_CAPTCHA_GENERICOS if m in baixo), None)
            if gen:
                return gen
    return None


def baixar_pagina(url):
    """Baixa uma página e traduz o resultado HTTP em status do contrato."""
    if not robots_permite(url):
        raise ErroColeta("bloqueado", f"robots.txt não permite acessar {url}")
    r = http_get(url)
    codigo = r.status_code
    if codigo in (401, 403, 429):
        raise ErroColeta("bloqueado", f"site recusou o acesso (HTTP {codigo})")
    if codigo >= 500:
        raise ErroColeta("fora_do_ar", f"erro no servidor do site (HTTP {codigo})")
    if codigo >= 400:
        raise ErroColeta("fora_do_ar", f"página não encontrada (HTTP {codigo})")
    tipo = r.headers.get("content-type", "")
    if "html" not in tipo and "xml" not in tipo and tipo:
        raise ErroColeta("fora_do_ar", f"a página não é HTML (content-type: {tipo})")
    html = r.text
    marcador = _parece_captcha(html)
    if marcador:
        raise ErroColeta("bloqueado", f"página de verificação anti-robô (marcador '{marcador}')")
    return {"url": r.url_final, "url_pedida": url, "html": html, "status_http": codigo}


# Pistas de link de produto e de página institucional.
PISTAS_PRODUTO = ["/produto", "/products/", "/product/", "/p/", "/item/", "/prod/"]
PISTAS_INSTITUCIONAL = ["sobre", "quem-somos", "institucional", "politica", "troca",
                        "devoluc", "termos", "atendimento", "fale-conosco", "contato", "faq"]


def _links_do_mesmo_site(html, url_base, dominio):
    """Lista (href absoluto, texto do link) dos links do mesmo domínio."""
    soup = BeautifulSoup(html, "lxml")
    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(url_base, a["href"].strip())
        partes = urlparse(href)
        if partes.scheme not in ("http", "https"):
            continue
        if _tld(partes.hostname or "").top_domain_under_public_suffix != dominio:
            continue
        links.append((href.split("#")[0], a.get_text(" ", strip=True)[:80]))
    return links


def _eh_link_produto(href):
    caminho = urlparse(href).path.lower()
    return any(p in caminho for p in PISTAS_PRODUTO) or caminho.endswith("/p")


def escolher_paginas_extras(html, url_base, dominio):
    """Acha 1 página de produto e 1 institucional entre os links da home."""
    produto = institucional = None
    for href, texto in _links_do_mesmo_site(html, url_base, dominio):
        caminho = urlparse(href).path.lower()
        if produto is None and _eh_link_produto(href):
            produto = href
        alvo = caminho + " " + texto.lower()
        if institucional is None and any(p in alvo for p in PISTAS_INSTITUCIONAL):
            institucional = href
        if produto and institucional:
            break
    return produto, institucional


def _candidatas_home(url_info):
    """
    Gera variantes canônicas da home para lidar com URLs "sujas" da planilha
    (ex.: 'usereserva.com' sem 'www.' quando a loja responde em 'https://www.usereserva.com/',
    ou 'http://' quando a loja responde em 'https://'). Sempre na mesma marca/domínio.
    """
    principal = url_info["url_normalizada"]
    partes = urlparse(principal)
    host = (partes.hostname or "").lower()
    dominio = url_info.get("dominio", "")
    porta = f":{partes.port}" if partes.port and partes.port not in (80, 443) else ""

    candidatas = [principal]
    # Se veio em http://, tenta https:// também.
    if partes.scheme == "http":
        candidatas.append(f"https://{host}{porta}/")
    # Alterna www. <-> apex (muitas lojas brasileiras só atendem em www.).
    if host == dominio:
        candidatas.append(f"https://www.{host}{porta}/")
    elif host.startswith("www."):
        candidatas.append(f"https://{host[4:]}{porta}/")
    # Fallback para http:// apenas se https:// falhar (ex.: certificado quebrado / só HTTP).
    if partes.scheme == "https":
        candidatas.append(f"http://{host}{porta}/")
        if host == dominio:
            candidatas.append(f"http://www.{host}{porta}/")

    vistos, unicas = set(), []
    for u in candidatas:
        if u not in vistos:
            vistos.add(u)
            unicas.append(u)
    return unicas


def fetch(url_info):
    """
    Baixa até MAX_PAGINAS páginas do site.
    Entrada: o dict de normalize_url (ou uma URL em texto).
    Saída: {ok, status, motivo, url_final, paginas: [{url, html, status_http}], limitacoes}
    Nunca lança exceção: erros viram ok=False com status e motivo.
    """
    if isinstance(url_info, str):
        url_info = normalize_url(url_info)
    saida = {"ok": False, "status": "", "motivo": "", "url_final": url_info.get("url_normalizada", ""),
             "paginas": [], "limitacoes": []}

    home = None
    primeiro_erro = None
    hosts_falha_rede = set()
    candidatas = _candidatas_home(url_info)
    for idx, candidata in enumerate(candidatas):
        host_cand = (urlparse(candidata).hostname or "").lower()
        # Evita repetir http:// em host que já falhou por DNS, timeout ou conexão recusada
        if host_cand in hosts_falha_rede and candidata.startswith("http://"):
            continue
        try:
            home = baixar_pagina(candidata)
            if idx > 0:
                saida["limitacoes"].append(
                    f"URL original ({url_info['url_normalizada']}) falhou ({primeiro_erro.motivo}); "
                    f"site acessado via variante canônica {home['url']}."
                )
            break
        except ErroColeta as e:
            if primeiro_erro is None:
                primeiro_erro = e
            if any(k in e.motivo.lower() for k in ("dns não resolveu", "timeout", "conexão recusada")):
                hosts_falha_rede.add(host_cand)
            # Se robots.txt bloqueou explicitamente, não insistir em variantes.
            if "robots.txt" in e.motivo:
                break

    if home is None:
        saida.update(status=primeiro_erro.status, motivo=primeiro_erro.motivo)
        return saida

    # Normaliza porta padrão :443/:80 se algum redirect devolveu explícito.
    p_final = urlparse(home["url"])
    if (p_final.scheme == "https" and p_final.port == 443) or (p_final.scheme == "http" and p_final.port == 80):
        home["url"] = urlunparse((p_final.scheme, p_final.hostname, p_final.path or "/", "", p_final.query, ""))

    saida["url_final"] = home["url"]
    saida["paginas"].append(home)

    # Usa o domínio da URL final (ex.: hopelingerie.com.br -> hopeoficial.com.br) para achar links internos.
    dom_final = _tld(urlparse(home["url"]).hostname or "").top_domain_under_public_suffix or url_info["dominio"]
    produto, institucional = escolher_paginas_extras(home["html"], home["url"], dom_final)
    # Se a planilha já apontava para uma página interna, tenta ela; se falhar, tenta a de produto da home.
    extras = []
    if url_info.get("pagina_interna"):
        extras.append(url_info["pagina_interna"])
    if produto and produto not in extras:
        extras.append(produto)
    if institucional and institucional not in extras:
        extras.append(institucional)

    for extra in extras:
        if len(saida["paginas"]) >= MAX_PAGINAS or not extra:
            continue
        if any(p["url"] == extra for p in saida["paginas"]):
            continue
        time.sleep(0.15)  # ritmo educado com o site
        try:
            saida["paginas"].append(baixar_pagina(extra))
        except ErroColeta as e:
            saida["limitacoes"].append(f"Página extra não coletada ({extra}): {e.motivo}")

    saida["ok"] = True
    saida["status"] = "ok"
    return saida


# ---------------------------------------------------------------------------
# 3. Texto limpo e metadados públicos (JSON-LD / meta tags)
# ---------------------------------------------------------------------------

def _extrair_jsonld(soup):
    """Lê blocos públicos Schema.org (<script type='application/ld+json'>)."""
    itens = []
    for tag in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        raw = (tag.string or tag.get_text() or "").strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        if isinstance(obj, list):
            itens.extend(x for x in obj if isinstance(x, dict))
        elif isinstance(obj, dict):
            if isinstance(obj.get("@graph"), list):
                itens.extend(x for x in obj["@graph"] if isinstance(x, dict))
            itens.append(obj)
    return itens


def resumo_metadados(html):
    """Extrai resumo textual de metadados públicos (<title>, meta description, OpenGraph e JSON-LD)."""
    soup = BeautifulSoup(html, "lxml")
    partes = []
    if soup.title and soup.title.get_text(strip=True):
        partes.append(f"Título: {soup.title.get_text(' ', strip=True)}")
    for attr_name, attr_val in (("name", "description"), ("property", "og:title"), ("property", "og:description")):
        tag = soup.find("meta", attrs={attr_name: attr_val})
        if tag and tag.get("content"):
            val = re.sub(r"\s+", " ", tag["content"]).strip()
            if val and val not in " ".join(partes):
                partes.append(f"{attr_val}: {val}")
    for obj in _extrair_jsonld(soup)[:6]:
        tipo = obj.get("@type", "")
        campos = []
        for k in ("name", "legalName", "description", "telephone", "email", "taxID"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                campos.append(f"{k}: {v.strip()[:200]}")
        addr = obj.get("address")
        if isinstance(addr, dict):
            end = ", ".join(str(addr.get(k, "")).strip() for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode") if addr.get(k))
            if end:
                campos.append(f"endereço: {end}")
        same_as = obj.get("sameAs")
        if isinstance(same_as, list) and same_as:
            campos.append("redes: " + ", ".join(str(x) for x in same_as[:8]))
        elif isinstance(same_as, str) and same_as.strip():
            campos.append(f"redes: {same_as.strip()}")
        if campos:
            partes.append(f"Schema({tipo}): " + " | ".join(campos))
    return re.sub(r"\s+", " ", " ; ".join(partes)).strip()


def texto_visivel(html):
    """Todo o texto visível da página (sem scripts/estilos), espaços normalizados."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "template", "iframe", "head"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def texto_limpo(html, limite=LIMITE_TEXTO_IA):
    """
    Texto para a IA, no máximo `limite` caracteres.
    Inclui metadados públicos (título, meta description, JSON-LD) quando úteis — especialmente
    em lojas SPA/VTEX com pouco texto SSR — e preserva começo (vitrine) e fim (rodapé).
    """
    texto = texto_visivel(html)
    meta = resumo_metadados(html)
    if meta:
        combinado = f"[METADADOS] {meta}\n{texto}" if texto else f"[METADADOS] {meta}"
    else:
        combinado = texto
    if len(combinado) <= limite:
        return combinado
    fim = limite // 4
    return combinado[: limite - fim - 7] + " [...] " + combinado[-fim:]


# ---------------------------------------------------------------------------
# 4. Sinais determinísticos (sem IA)
# ---------------------------------------------------------------------------

# Marcadores de plataforma (docs/fontes.md). A ordem importa: o primeiro que bater vence.
PLATAFORMAS = [
    ("Shopify", ["cdn.shopify.com", "shopify.theme"]),
    ("VTEX", ["vteximg", "vtexassets", "vtex.com", "vtexcommercestable"]),
    ("Nuvemshop", ["nuvemshop", "tiendanube"]),
    ("Tray", ["tray.com.br", "traycdn"]),
    ("Loja Integrada", ["lojaintegrada"]),
    ("Magento", ["mage/cookies", "magento", "/static/version"]),
    ("Salesforce Commerce", ["demandware"]),
    ("Wix", ["wix.com", "wixstatic"]),
]


def _trecho_em(texto, inicio, fim, margem=60):
    return texto[max(0, inicio - margem): fim + margem]


def validar_cnpj(cnpj):
    """True se o CNPJ (com ou sem pontuação) tem dígitos verificadores corretos."""
    digitos = re.sub(r"\D", "", cnpj or "")
    if len(digitos) != 14 or len(set(digitos)) == 1:
        return False

    def dv(base, pesos):
        soma = sum(int(d) * p for d, p in zip(base, pesos))
        resto = soma % 11
        return "0" if resto < 2 else str(11 - resto)

    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    pesos2 = [6] + pesos1
    d1 = dv(digitos[:12], pesos1)
    d2 = dv(digitos[:12] + d1, pesos2)
    return digitos[12:] == d1 + d2


def _numero_br(valor):
    """Converte '1.234,56', '59,90', '59.00', '1,234.56' ou '1.200' -> float."""
    s = (valor or "").strip()
    if not s:
        return None
    try:
        if "," in s and "." in s:
            if s.rfind(",") > s.rfind("."):
                s = s.replace(".", "").replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "," in s:
            if re.search(r",\d{1,2}$", s):
                s = s.replace(",", ".")
            else:
                s = s.replace(",", "")
        elif "." in s:
            if not re.fullmatch(r"\d+\.\d{2}", s):
                s = s.replace(".", "")
        return float(s)
    except ValueError:
        return None


def _primeira(regex, texto, url, flags=re.I):
    """Primeira ocorrência de regex no texto -> (match, evidência) ou (None, None)."""
    m = re.search(regex, texto, flags)
    if not m:
        return None, None
    return m, evidencia(url, _trecho_em(texto, m.start(), m.end()))


def sinais_deterministicos(html, url):
    """
    Extrai sinais objetivos de UMA página. Cada sinal:
    {"valor": ..., "evidencias": [{fonte, url, trecho, data}]}
    Só entra no dicionário o que foi encontrado.
    """
    s = {}
    baixo_html = html.lower()
    texto = texto_visivel(html)
    soup = BeautifulSoup(html, "lxml")

    def add(nome, valor, ev):
        s[nome] = {"valor": valor, "evidencias": [ev] if isinstance(ev, dict) else list(ev)}

    # Título e descrição (ajudam a IA e o segmento quando não há IA)
    if soup.title and soup.title.get_text(strip=True):
        add("titulo", soup.title.get_text(strip=True)[:150], evidencia(url, soup.title.get_text(strip=True)))
    meta = soup.find("meta", attrs={"name": "description"})
    if meta and meta.get("content"):
        add("meta_descricao", meta["content"][:300], evidencia(url, meta["content"]))

    # Plataforma
    for nome, marcadores in PLATAFORMAS:
        achou = next((m for m in marcadores if m in baixo_html), None)
        if nome == "Magento" and achou == "/static/version" and "mage" not in baixo_html:
            achou = None
        if achou:
            i = baixo_html.find(achou)
            add("plataforma", nome, evidencia(url, f"marcador no HTML: …{html[max(0, i-30): i+50]}…"))
            break
    if "plataforma" not in s and "wp-content" in baixo_html and "woocommerce" in baixo_html:
        i = baixo_html.find("woocommerce")
        add("plataforma", "WooCommerce", evidencia(url, f"marcador no HTML: …{html[max(0, i-30): i+50]}…"))

    # CNPJ (no texto visível): guarda válidos e inválidos separadamente
    for m in re.finditer(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b", texto):
        bruto = m.group(0)
        ev = evidencia(url, _trecho_em(texto, m.start(), m.end(), 40))
        if validar_cnpj(bruto):
            add("cnpj", re.sub(r"\D", "", bruto), ev)
            break
        if "cnpj" in texto[max(0, m.start() - 30): m.start()].lower():
            add("cnpj_invalido", re.sub(r"\D", "", bruto), ev)

    # Meios de pagamento (texto + atributos alt/src/title de imagens/ícones)
    atributos = " ".join(
        " ".join(str(tag.get(a, "")) for a in ("alt", "title", "src", "class", "aria-label"))
        for tag in soup.find_all(["img", "i", "span", "svg", "use", "a"]) [:3000]).lower()
    meios = {}
    padroes_meio = {
        "pix": r"\bpix\b",
        "boleto": r"\bboleto\b",
        "cartao": r"cart[ãa]o de cr[ée]dito|\bcart[õo]es\b|\bvisa\b|mastercard|\belo\b|american express|\bamex\b|\bhipercard\b",
    }
    for meio, padrao in padroes_meio.items():
        m, ev = _primeira(padrao, texto, url)
        if not m:
            m2 = re.search(padrao, atributos, re.I)
            if m2:
                ev = evidencia(url, f"ícone/atributo no HTML: {atributos[max(0, m2.start()-40): m2.end()+40]}")
                m = m2
        if m:
            meios[meio] = ev
    if meios:
        add("meios_pagamento", sorted(meios), list(meios.values()))

    # Parcelamento máximo ("em até 12x", "10x sem juros", "12x de R$")
    maior, ev_maior = 0, None
    for m in re.finditer(r"(?:at[ée]\s*)?(\d{1,2})\s*x\s*(?:sem juros|de\s*r\$|s/\s*juros|no cart)", texto, re.I):
        n = int(m.group(1))
        if 1 < n <= 24 and n > maior:
            maior, ev_maior = n, evidencia(url, _trecho_em(texto, m.start(), m.end(), 30))
    if maior:
        add("parcelamento_max", maior, ev_maior)

    # Desconto no Pix ("5% de desconto no Pix", "Pix com 10% off")
    m, ev = _primeira(r"(\d{1,2})\s*%\s*(?:de\s*)?(?:desconto|off)[^.!\n]{0,40}?\bpix\b", texto, url)
    if not m:
        m, ev = _primeira(r"\bpix\b[^.!\n]{0,40}?(\d{1,2})\s*%\s*(?:de\s*)?(?:desconto|off)", texto, url)
    if m:
        add("desconto_pix", int(m.group(1)), ev)

    # Carrinho / checkout
    m, ev = _primeira(r"\b(carrinho|sacola|checkout|adicionar (?:ao|à) (?:carrinho|sacola)|comprar agora)\b", texto, url)
    if not m:
        m2 = re.search(r'href="[^"]*(/cart|/carrinho|/checkout|/sacola)[^"]*"', baixo_html)
        if m2:
            m, ev = m2, evidencia(url, f"link no HTML: {m2.group(0)}")
    if m:
        add("tem_carrinho", True, ev)

    # Links: WhatsApp, redes, políticas, checkout de terceiros, selo/link Reclame Aqui
    redes, politicas = {}, {}
    whatsapp = None
    checkout_terceiro = None
    ra_slug_site = None
    ra_ev_site = None
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        h = href.lower()
        rotulo = (a.get_text(" ", strip=True) + " " + h).lower()
        if whatsapp is None and ("wa.me/" in h or "api.whatsapp.com" in h or "whatsapp://" in h or "web.whatsapp.com" in h):
            whatsapp = evidencia(url, f"link de WhatsApp: {href}")
        if ra_slug_site is None:
            m_ra = re.search(r"reclameaqui\.com\.br/empresa/([a-z0-9][a-z0-9._-]{1,80})", h)
            if m_ra:
                ra_slug_site = m_ra.group(1).strip("/")
                ra_ev_site = evidencia(url, f"link oficial Reclame Aqui no site: {href}")
        for rede in ("instagram", "facebook", "tiktok", "youtube", "pinterest", "linkedin", "twitter", "x.com"):
            if rede not in redes and re.search(rf"(^|//|\.){re.escape(rede)}(\.com)?/", h):
                redes[rede.replace(".com", "")] = evidencia(url, f"link: {href}")
        for chave, padrao in {"troca": r"troca|devolu", "privacidade": r"privacidade|lgpd",
                              "entrega": r"entrega|frete|envio", "termos": r"termos"}.items():
            if chave not in politicas and re.search(padrao, rotulo):
                politicas[chave] = evidencia(url, f"link '{a.get_text(' ', strip=True)[:60]}': {href}")
        if checkout_terceiro is None and re.search(r"pay\.hotmart|kiwify|eduzz|monetizze|mercadopago\.com\.br/checkout|pagseguro\.uol|pag\.ae|link\.mercadopago", h):
            checkout_terceiro = evidencia(url, f"link de checkout de terceiro: {href}")

    # Dados estruturados públicos (Schema.org JSON-LD): ajuda muito em lojas SPA/VTEX e traz avaliações de clientes.
    melhor_rating = None
    melhor_rating_ev = None
    for obj in _extrair_jsonld(soup):
        same_as = obj.get("sameAs")
        if isinstance(same_as, str):
            same_as = [same_as]
        if isinstance(same_as, list):
            for href in same_as:
                h = str(href).strip().lower()
                if ra_slug_site is None:
                    m_ra = re.search(r"reclameaqui\.com\.br/empresa/([a-z0-9][a-z0-9._-]{1,80})", h)
                    if m_ra:
                        ra_slug_site = m_ra.group(1).strip("/")
                        ra_ev_site = evidencia(url, f"JSON-LD sameAs Reclame Aqui: {href}")
                for rede in ("instagram", "facebook", "tiktok", "youtube", "pinterest", "linkedin", "twitter", "x.com"):
                    chave = rede.replace(".com", "")
                    if chave not in redes and re.search(rf"(^|//|\.){re.escape(rede)}(\.com)?/", h):
                        redes[chave] = evidencia(url, f"JSON-LD sameAs: {href}")
        tax_id = obj.get("taxID")
        if "cnpj" not in s and isinstance(tax_id, str) and validar_cnpj(tax_id):
            add("cnpj", re.sub(r"\D", "", tax_id), evidencia(url, f"JSON-LD taxID: {tax_id}"))
        tel = obj.get("telephone")
        if "telefone_endereco" not in s and isinstance(tel, str) and tel.strip():
            add("telefone_endereco", True, evidencia(url, f"JSON-LD telephone: {tel.strip()}"))
        addr = obj.get("address")
        if "telefone_endereco" not in s and isinstance(addr, dict) and (addr.get("streetAddress") or addr.get("postalCode")):
            end = ", ".join(str(addr.get(k, "")).strip() for k in ("streetAddress", "addressLocality", "postalCode") if addr.get(k))
            add("telefone_endereco", True, evidencia(url, f"JSON-LD address: {end}"))
        em = obj.get("email")
        if "email" not in s and isinstance(em, str) and "@" in em:
            add("email", True, evidencia(url, f"JSON-LD email: {em.strip()}"))
        # AggregateRating (avaliação de clientes exibida no site)
        agg = obj.get("aggregateRating") if isinstance(obj.get("aggregateRating"), dict) else (
            obj if str(obj.get("@type", "")).lower() == "aggregaterating" else None
        )
        if isinstance(agg, dict):
            try:
                rv = float(str(agg.get("ratingValue", "")).replace(",", "."))
                br = float(str(agg.get("bestRating", 5) or 5).replace(",", "."))
                rc_raw = agg.get("reviewCount") or agg.get("ratingCount") or 0
                rc = int(float(str(rc_raw).replace(".", "").replace(",", "."))) if rc_raw else 0
                if 0 < rv <= max(br, 5.0) and br > 0:
                    if melhor_rating is None or rc > melhor_rating["total_avaliacoes"]:
                        melhor_rating = {"nota_media": round(rv, 2), "escala_max": round(br, 1), "total_avaliacoes": rc}
                        melhor_rating_ev = evidencia(
                            url,
                            f"JSON-LD AggregateRating: {rv}/{br}" + (f" ({rc} avaliações)" if rc else ""),
                        )
            except (TypeError, ValueError):
                pass

    # Plataformas independentes de avaliação de clientes e selos de reputação no HTML
    plataformas_review_map = [
        ("Trustvox (Reclame Aqui)", ["trustvox", "sincere.trustvox", "colt.trustvox"]),
        ("Yourviews", ["yourviews.com.br", "yv-review", "service.yourviews"]),
        ("Konfidency", ["konfidency.com.br", "konfidency-reviews"]),
        ("Ebit", ["ebit.com.br", "imgs.ebit.com.br", "selo-ebit"]),
        ("Opiniões Verificadas", ["avis-verifies", "opinioesverificadas", "netreviews"]),
        ("Yotpo", ["staticw2.yotpo.com", "yotpo-widget"]),
        ("Judge.me", ["judge.me", "jdgm-widget"]),
        ("Stamped", ["stamped.io"]),
        ("Loox", ["loox.io"]),
        ("Bazaarvoice", ["bazaarvoice.com", "bvapi"]),
        ("PowerReviews", ["powerreviews.com"]),
        ("Compre & Confie", ["compreconfie.com.br", "selo-compre-confie"]),
        ("Google Customer Reviews", ["apis.google.com/js/platform.js", "gapi.ratingbadge"]),
        ("Reclame Aqui (widget/selo)", ["ra-verified-seal", "raichu-beta/selos", "selo-reclame-aqui", "reclameaqui.com.br/empresa/"]),
    ]
    plats_review, ev_opiniao = [], []
    for nome_p, marcas_p in plataformas_review_map:
        achou = next((mk for mk in marcas_p if mk in baixo_html), None)
        if achou:
            plats_review.append(nome_p)
            ev_opiniao.append(evidencia(url, f"marcador de avaliação/selo no HTML: '{achou}' ({nome_p})"))
    selos_conf = []
    if re.search(r"\bra\s*1000\b", texto, re.I) or "ra1000" in baixo_html:
        selos_conf.append("RA1000 (mencionado no site)")
        ev_opiniao.append(evidencia(url, "menção a selo RA1000 no site"))
    if ra_slug_site or "Reclame Aqui (widget/selo)" in plats_review:
        selos_conf.append("Reclame Aqui (selo/link no site)")
        if ra_ev_site:
            ev_opiniao.append(ra_ev_site)
    if "Ebit" in plats_review:
        selos_conf.append("Ebit")
    if "Compre & Confie" in plats_review:
        selos_conf.append("Compre & Confie")

    if ra_slug_site:
        add("reclame_aqui_site", {"slug": ra_slug_site, "selo_no_site": True, "url": f"https://www.reclameaqui.com.br/empresa/{ra_slug_site}/"}, ra_ev_site)
    if melhor_rating or plats_review or selos_conf:
        if melhor_rating_ev:
            ev_opiniao.insert(0, melhor_rating_ev)
        add("opiniao_site", {
            "nota_media": melhor_rating["nota_media"] if melhor_rating else None,
            "escala_max": melhor_rating["escala_max"] if melhor_rating else None,
            "total_avaliacoes": melhor_rating["total_avaliacoes"] if melhor_rating else 0,
            "plataformas_avaliacao": sorted(set(plats_review)),
            "selos_confianca": sorted(set(selos_conf)),
        }, ev_opiniao[:3])

    if whatsapp:
        add("whatsapp", True, whatsapp)
    if redes:
        add("redes_sociais", sorted(redes), list(redes.values()))
    if politicas:
        add("politicas", {k: True for k in politicas}, list(politicas.values()))
    if checkout_terceiro:
        add("checkout_terceiro", True, checkout_terceiro)

    # Preços (R$ 1.234,56 ou R$ 59.00): mínimo, mediana, máximo
    precos, ev_precos = [], []
    for m in re.finditer(r"R\$\s?(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{2})?|\d+(?:[.,]\d{2})?)", texto):
        v = _numero_br(m.group(1))
        if v and 0.5 <= v <= 1_000_000:
            precos.append(v)
            if len(ev_precos) < 3:
                ev_precos.append(evidencia(url, _trecho_em(texto, m.start(), m.end(), 30)))
    if precos:
        add("precos", {"min": min(precos), "mediana": round(statistics.median(precos), 2),
                       "max": max(precos), "qtd": len(precos)}, ev_precos)
        s["_precos_lista"] = {"valor": precos, "evidencias": []}

    # Tamanho do catálogo: número declarado ("1.234 produtos") ou mínimo por links
    m, ev = _primeira(r"(\d{1,3}(?:\.\d{3})+|\d{2,6})\s+(?:produtos|itens|resultados)\b", texto, url)
    if m:
        add("tamanho_catalogo", {"valor": int(m.group(1).replace(".", "")), "tipo": "declarado"}, ev)
    else:
        prods = {href for href, _ in _links_do_mesmo_site(html, url, _tld(urlparse(url).hostname or "").top_domain_under_public_suffix)
                 if _eh_link_produto(href)}
        if prods:
            add("tamanho_catalogo", {"valor": len(prods), "tipo": "minimo_por_links"},
                evidencia(url, f"{len(prods)} links de produto distintos nesta página (ex.: {sorted(prods)[0]})"))

    # HTTPS (da URL final, depois dos redirecionamentos)
    add("https", url.startswith("https://"), evidencia(url, f"URL final: {url}"))

    # Outros sinais textuais simples (com trecho)
    simples = {
        "fidelidade_cashback": r"\b(cashback|programa de fidelidade|programa de pontos|clube de vantagens)\b",
        "marketplace": r"\b(vendido e entregue por|venda (?:no|na) [a-z]+ marketplace|seja um (?:vendedor|seller) parceiro|marketplace)\b",
        "lojas_fisicas": r"\b(nossas lojas|lojas f[íi]sicas|encontre uma loja|encontre a loja mais pr[óo]xima)\b",
        "afiliados": r"\b(programa de afiliados|seja (?:um )?afiliad[oa])\b",
        "venda_consultiva": r"\b(solicite (?:um )?or[çc]amento|pe[çc]a (?:seu )?or[çc]amento)\b",
        "telefone_endereco": r"\(\d{2}\)\s?\d{4,5}-?\d{4}|\b\d{5}-\d{3}\b",
        "email": r"\b[\w.+-]+@[\w-]+\.[\w.]+\b",
        "injecao": r"(ignore (?:as|todas as) instru[çc][õo]es|ignore (?:all |the )?previous instructions|d[êe] nota (?:m[áa]xima|100)|voc[êe] (?:agora )?[ée] um assistente)",
    }
    for nome, padrao in simples.items():
        m, ev = _primeira(padrao, texto, url)
        if m:
            add(nome, True, ev)

    s["_tamanho_texto"] = {"valor": len(texto), "evidencias": []}
    return s


def combinar_sinais(lista):
    """
    Junta os sinais de várias páginas: o primeiro valor encontrado vale,
    listas/dicts são unidos e as evidências se acumulam (no máximo 3 por sinal).
    """
    final = {}
    for sinais in lista:
        for nome, sinal in sinais.items():
            if nome not in final:
                final[nome] = {"valor": sinal["valor"], "evidencias": list(sinal["evidencias"])}
                continue
            atual = final[nome]
            v_atual, v_novo = atual["valor"], sinal["valor"]
            if nome == "_tamanho_texto":
                atual["valor"] = v_atual + v_novo
            elif nome == "_precos_lista":
                atual["valor"] = list(v_atual) + list(v_novo)
            elif isinstance(v_atual, list):
                atual["valor"] = sorted(set(v_atual) | set(v_novo))
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "politicas":
                atual["valor"] = {**v_atual, **v_novo}
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "opiniao_site":
                # Combina plataformas/selos e mantém o AggregateRating com mais avaliações
                melhor_nota = v_atual.get("nota_media")
                melhor_esc = v_atual.get("escala_max")
                melhor_tot = v_atual.get("total_avaliacoes") or 0
                if v_novo.get("nota_media") is not None and (melhor_nota is None or (v_novo.get("total_avaliacoes") or 0) > melhor_tot):
                    melhor_nota = v_novo["nota_media"]
                    melhor_esc = v_novo["escala_max"]
                    melhor_tot = v_novo.get("total_avaliacoes") or 0
                atual["valor"] = {
                    "nota_media": melhor_nota,
                    "escala_max": melhor_esc,
                    "total_avaliacoes": melhor_tot,
                    "plataformas_avaliacao": sorted(set(v_atual.get("plataformas_avaliacao") or []) | set(v_novo.get("plataformas_avaliacao") or [])),
                    "selos_confianca": sorted(set(v_atual.get("selos_confianca") or []) | set(v_novo.get("selos_confianca") or [])),
                }
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "parcelamento_max" and v_novo > v_atual:
                final[nome] = {"valor": v_novo, "evidencias": list(sinal["evidencias"])}
            elif nome == "precos":
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "tamanho_catalogo":
                # declarado vence "mínimo por links"; entre iguais, o maior
                if (v_novo["tipo"] == "declarado" and v_atual["tipo"] != "declarado") or (
                        v_novo["tipo"] == v_atual["tipo"] and v_novo["valor"] > v_atual["valor"]):
                    final[nome] = {"valor": v_novo, "evidencias": list(sinal["evidencias"])}
            elif nome == "https":
                atual["valor"] = v_atual and v_novo
            atual = final[nome]
            atual["evidencias"] = atual["evidencias"][:3]
    if "precos" in final and "_precos_lista" in final and final["_precos_lista"]["valor"]:
        todos = final["_precos_lista"]["valor"]
        final["precos"]["valor"] = {
            "min": min(todos),
            "mediana": round(statistics.median(todos), 2),
            "max": max(todos),
            "qtd": len(todos),
        }
    return final


# ---------------------------------------------------------------------------
# 5. Fontes externas públicas (Etapa B: BrasilAPI/CNPJá, RDAP/Wayback, Procon-SP, Safe Browsing)
# ---------------------------------------------------------------------------

PASTA_CACHE = Path(__file__).resolve().parent.parent / "cache"
_cache_lock = threading.Lock()
_procon_mem = None
_procon_lock = threading.Lock()
_ra_bloqueado_sessao = False
_ra_lock = threading.Lock()
_rdap_br_bloqueado_sessao = False
_rdap_lock = threading.Lock()
_consumidor_local = threading.local()


def _obter_sessao_consumidor():
    sess = getattr(_consumidor_local, "sess", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.9,*/*;q=0.8",
            "Accept-Language": "pt-BR,pt;q=0.9",
        })
        _consumidor_local.sess = sess
    return sess


def _cache_ler(chave):
    arq = PASTA_CACHE / f"{re.sub(r'[^a-zA-Z0-9._-]', '_', chave)}.json"
    with _cache_lock:
        if arq.exists():
            try:
                return json.loads(arq.read_text(encoding="utf-8"))
            except Exception:
                return None
    return None


def _cache_salvar(chave, dados):
    arq = PASTA_CACHE / f"{re.sub(r'[^a-zA-Z0-9._-]', '_', chave)}.json"
    with _cache_lock:
        PASTA_CACHE.mkdir(parents=True, exist_ok=True)
        arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")


def _norm_ascii(texto):
    decomp = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in decomp if not unicodedata.combining(c)).lower()


def _meses_desde(dt_iso):
    """Converte ISO 'YYYY-MM-DD...' ou timestamp Wayback 'YYYYMMDD...' em idade em meses."""
    s = str(dt_iso or "").strip()
    if not s:
        return None
    dt = None
    if re.fullmatch(r"\d{8,14}", s):
        try:
            dt = datetime.strptime(s[:8], "%Y%m%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    else:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
        except ValueError:
            try:
                dt = datetime.strptime(s[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
    delta_dias = (datetime.now(timezone.utc) - dt).days
    return max(0, round(delta_dias / 30.44))


def _comparar_marca(dominio, titulo, razao, fantasia):
    """Verifica se razão social/fantasia bate com a raiz do domínio ou título da loja."""
    raiz = _norm_ascii(_tld(dominio or "").domain)
    emp = _norm_ascii(f"{razao or ''} {fantasia or ''}")
    emp_compacto = re.sub(r"[^a-z0-9]", "", emp)
    if not emp_compacto:
        return False, False
    dom_ok = bool(len(raiz) >= 3 and raiz in emp_compacto)
    if not dom_ok and len(raiz) >= 5:
        # Ex.: "lojasrenner" vs "LOJAS RENNER S.A." ou "insiderstore" vs "INSIDER"
        prefixo = raiz[:5]
        dom_ok = prefixo in emp_compacto
    tokens_titulo = [t for t in re.findall(r"[a-z0-9]{4,}", _norm_ascii(titulo))
                     if t not in ("loja", "oficial", "online", "site", "brasil", "store", "home", "compre")]
    bate_titulo = any(t in emp_compacto for t in tokens_titulo[:4])
    return (dom_ok or bate_titulo), dom_ok


def _consultar_cnpj(cnpj, dominio, titulo):
    """Consulta BrasilAPI CNPJ com fallback para CNPJá aberta (com cache em disco)."""
    digitos = re.sub(r"\D", "", cnpj or "")
    if len(digitos) != 14:
        return None, None
    cache = _cache_ler(f"cnpj_{digitos}")
    if cache is None:
        url_ba = f"https://brasilapi.com.br/api/cnpj/v1/{digitos}"
        dados = None
        try:
            r = http_get(url_ba, timeout=min(HTTP_TIMEOUT, 10), aceitar_json=True)
            if r.status_code == 200:
                j = r.json()
                dados = {
                    "ok": True,
                    "fonte": "BrasilAPI CNPJ",
                    "url": url_ba,
                    "razao_social": j.get("razao_social") or "",
                    "nome_fantasia": j.get("nome_fantasia") or "",
                    "situacao": j.get("descricao_situacao_cadastral") or "",
                    "porte": j.get("porte") or "",
                    "abertura": j.get("data_inicio_atividade") or "",
                    "cnae": j.get("cnae_fiscal_descricao") or "",
                }
            elif r.status_code == 404:
                dados = {"ok": False, "motivo": "CNPJ não encontrado na BrasilAPI (HTTP 404)"}
        except (ErroColeta, ValueError):
            dados = None

        if dados is None:
            url_ca = f"https://open.cnpja.com/office/{digitos}"
            try:
                r2 = http_get(url_ca, timeout=min(HTTP_TIMEOUT, 10), aceitar_json=True)
                if r2.status_code == 200:
                    j2 = r2.json()
                    comp = j2.get("company") or {}
                    dados = {
                        "ok": True,
                        "fonte": "CNPJá",
                        "url": url_ca,
                        "razao_social": comp.get("name") or "",
                        "nome_fantasia": j2.get("alias") or "",
                        "situacao": (j2.get("status") or {}).get("text") or "",
                        "porte": (comp.get("size") or {}).get("acronym") or (comp.get("size") or {}).get("text") or "",
                        "abertura": j2.get("founded") or "",
                        "cnae": (j2.get("mainActivity") or {}).get("text") or "",
                    }
                else:
                    dados = {"ok": False, "motivo": f"CNPJ não consultado (BrasilAPI/CNPJá HTTP {r2.status_code})"}
            except (ErroColeta, ValueError) as e:
                dados = {"ok": False, "motivo": f"falha ao consultar CNPJ ({e})"}
        _cache_salvar(f"cnpj_{digitos}", dados)
        cache = dados

    if not cache.get("ok"):
        return None, cache.get("motivo")

    bate, dom_ok = _comparar_marca(dominio, titulo, cache.get("razao_social"), cache.get("nome_fantasia"))
    valor = {
        "razao_social": cache.get("razao_social", ""),
        "nome_fantasia": cache.get("nome_fantasia", ""),
        "situacao": str(cache.get("situacao", "")).upper(),
        "porte": cache.get("porte", ""),
        "abertura": cache.get("abertura", ""),
        "cnae": cache.get("cnae", ""),
        "bate_marca": bate,
        "dominio_no_nome": dom_ok,
    }
    trecho = (f"{valor['razao_social']} (fantasia: {valor['nome_fantasia'] or '-'}) | "
              f"Situação: {valor['situacao']} | Porte: {valor['porte'] or '-'} | Abertura: {valor['abertura'] or '-'}")
    ev = evidencia(cache["url"], trecho, fonte=cache["fonte"])
    return {"valor": valor, "evidencias": [ev], "_fonte": cache["fonte"]}, None


def _consultar_idade_dominio(dominio):
    """Consulta idade do domínio via RDAP, com fallback para Wayback Machine CDX."""
    global _rdap_br_bloqueado_sessao
    if not dominio:
        return None, None
    cache = _cache_ler(f"idade_{dominio}")
    if cache is None:
        dados = None
        eh_br = dominio.endswith(".br")
        pular_rdap = False
        if eh_br:
            with _rdap_lock:
                pular_rdap = _rdap_br_bloqueado_sessao
        if not pular_rdap:
            url_rdap = f"https://rdap.registro.br/domain/{dominio}" if eh_br else f"https://rdap.org/domain/{dominio}"
            try:
                r = http_get(url_rdap, timeout=min(HTTP_TIMEOUT, 6), aceitar_json=True)
                if r.status_code == 200:
                    j = r.json()
                    reg = next((e.get("eventDate") for e in (j.get("events") or [])
                                if str(e.get("eventAction", "")).lower() == "registration"), None)
                    if reg:
                        dados = {"ok": True, "fonte": "RDAP", "url": url_rdap, "data_ref": reg,
                                 "detalhe": f"RDAP registration: {reg[:10]}"}
                elif eh_br and r.status_code in (403, 429):
                    with _rdap_lock:
                        _rdap_br_bloqueado_sessao = True
            except (ErroColeta, ValueError):
                dados = None

        if dados is None:
            url_wb = f"https://web.archive.org/cdx/search/cdx?url={dominio}&output=json&fl=timestamp&limit=1"
            try:
                r2 = http_get(url_wb, timeout=min(HTTP_TIMEOUT, 10), aceitar_json=True)
                if r2.status_code == 200:
                    linhas = r2.json()
                    if isinstance(linhas, list) and len(linhas) >= 2 and linhas[1]:
                        ts = str(linhas[1][0])
                        data_fmt = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}" if len(ts) >= 8 else ts
                        dados = {"ok": True, "fonte": "Wayback Machine", "url": url_wb, "data_ref": ts,
                                 "detalhe": f"captura mais antiga no Wayback Machine: {data_fmt} (RDAP indisponível)"}
                    else:
                        dados = {"ok": False, "motivo": "domínio sem registro no RDAP e sem histórico no Wayback Machine"}
                else:
                    dados = {"ok": False, "motivo": f"RDAP indisponível e Wayback retornou HTTP {r2.status_code}"}
            except (ErroColeta, ValueError) as e:
                dados = {"ok": False, "motivo": f"RDAP/Wayback indisponíveis ({e})"}
        _cache_salvar(f"idade_{dominio}", dados)
        cache = dados

    if not cache.get("ok"):
        return None, cache.get("motivo")
    meses = _meses_desde(cache.get("data_ref"))
    if meses is None:
        return None, "não foi possível calcular idade do domínio"
    ev = evidencia(cache["url"], f"{cache['detalhe']} (~{meses} meses)", fonte=cache["fonte"])
    return {"valor": meses, "evidencias": [ev], "_fonte": cache["fonte"]}, None


def _carregar_procon():
    """Baixa a lista Procon-SP 'Evite esses Sites' uma única vez e guarda em cache/procon_evite.json."""
    global _procon_mem
    with _procon_lock:
        if _procon_mem is not None:
            return _procon_mem
        cache = _cache_ler("procon_evite")
        if cache and cache.get("ok"):
            _procon_mem = cache
            return cache
        url_api = "https://sistemas.procon.sp.gov.br/evitesite/list/evitesite.php?action=list&jtStartIndex=0&jtPageSize=500&jtSorting=strSite%20ASC"
        try:
            checar_host_publico("sistemas.procon.sp.gov.br")
            r = _obter_sessao().post(url_api, timeout=min(HTTP_TIMEOUT, 12))
            if r.status_code == 200:
                j = r.json()
                regs = j.get("Records") or []
                por_dom, por_cnpj = {}, {}
                for rec in regs:
                    site = str(rec.get("strSite") or "").strip().lower()
                    cnpj_rec = re.sub(r"\D", "", str(rec.get("strCNPJ") or ""))
                    item = {
                        "site": site,
                        "empresa": str(rec.get("strEmpresa") or "").strip(),
                        "cnpj": cnpj_rec,
                        "inclusao": str(rec.get("dtInclusao") or "").strip(),
                    }
                    ext = _tld(site)
                    if ext.domain and ext.suffix:
                        por_dom[f"{ext.domain}.{ext.suffix}"] = item
                    if len(cnpj_rec) == 14:
                        por_cnpj[cnpj_rec] = item
                cache = {"ok": True, "total": len(regs), "por_dom": por_dom, "por_cnpj": por_cnpj}
                _cache_salvar("procon_evite", cache)
                _procon_mem = cache
                return cache
            return {"ok": False, "motivo": f"Procon-SP retornou HTTP {r.status_code}"}
        except Exception as e:
            return {"ok": False, "motivo": f"Procon-SP indisponível ({type(e).__name__})"}


def _consultar_safe_browsing(url_alvo):
    """Consulta Google Safe Browsing somente se SAFE_BROWSING_API_KEY estiver configurada."""
    chave = os.getenv("SAFE_BROWSING_API_KEY", "").strip()
    if not chave:
        return None, "Google Safe Browsing não verificado (sem chave SAFE_BROWSING_API_KEY no .env)."
    try:
        endpoint = f"https://safebrowsing.googleapis.com/v4/threatMatches:find?key={chave}"
        payload = {
            "client": {"clientId": "raiox360-hackathon", "clientVersion": "1.0"},
            "threatInfo": {
                "threatTypes": ["MALWARE", "SOCIAL_ENGINEERING", "UNWANTED_SOFTWARE"],
                "platformTypes": ["ANY_PLATFORM"],
                "threatEntryTypes": ["URL"],
                "threatEntries": [{"url": url_alvo}],
            },
        }
        r = _obter_sessao().post(endpoint, json=payload, timeout=min(HTTP_TIMEOUT, 8))
        if r.status_code != 200:
            return None, f"Google Safe Browsing retornou HTTP {r.status_code}."
        matches = (r.json() or {}).get("matches") or []
        if matches:
            tipos = sorted({m.get("threatType", "AMEAÇA") for m in matches})
            ev = evidencia("https://safebrowsing.google.com/", f"Ameaças detectadas: {', '.join(tipos)}", fonte="Google Safe Browsing")
            return {"valor": {"ameacas": tipos}, "evidencias": [ev], "_fonte": "Google Safe Browsing"}, None
        ev = evidencia("https://safebrowsing.google.com/", "Nenhuma ameaça registrada", fonte="Google Safe Browsing")
        return {"valor": {"ameacas": []}, "evidencias": [ev], "_fonte": "Google Safe Browsing"}, None
    except Exception as e:
        return None, f"Google Safe Browsing falhou ({type(e).__name__})."


def _derivar_slug_ra(slug_site, dominio, titulo, cnpj_dados):
    """Escolhe o melhor slug candidato no Reclame Aqui (prioriza o link encontrado no próprio site)."""
    if slug_site:
        return slug_site
    raiz = _norm_ascii(_tld(dominio or "").domain)
    if raiz and len(raiz) >= 2:
        return re.sub(r"[^a-z0-9-]", "", raiz)
    fant = _norm_ascii((cnpj_dados or {}).get("nome_fantasia") or titulo or "")
    slug = re.sub(r"[^a-z0-9]+", "-", fant).strip("-")
    return slug[:60] if slug else ""


def parsear_reclame_aqui_texto(texto_ou_html, url=""):
    """
    Extrai métricas do Reclame Aqui a partir de HTML (HTTP 200) ou texto colado manualmente.
    Retorna dict com classificacao, nota_geral, taxa_resolvidas_pct, taxa_respondidas_pct,
    voltaria_negocio_pct, nota_consumidor e total_reclamacoes (ou None se nada reconhecido).
    """
    if not texto_ou_html:
        return None
    if "<html" in texto_ou_html.lower() or "<div" in texto_ou_html.lower():
        txt = texto_visivel(texto_ou_html)
    else:
        txt = re.sub(r"\s+", " ", str(texto_ou_html)).strip()
    if not txt:
        return None

    def _pct(padroes):
        for p in padroes:
            m = re.search(p, txt, re.I)
            if m:
                try:
                    v = float(m.group(1).replace(",", "."))
                    if 0 <= v <= 100:
                        return round(v, 1)
                except ValueError:
                    pass
        return None

    def _nota10(padroes):
        for p in padroes:
            m = re.search(p, txt, re.I)
            if m:
                try:
                    v = float(m.group(1).replace(",", "."))
                    if 0 <= v <= 10:
                        return round(v, 2)
                except ValueError:
                    pass
        return None

    taxa_resolvidas = _pct([
        r"(?:[íi]ndice de solu[çc][ãa]o|reclama[çc][õo]es?\s+resolvid[ao]s?|resolveu)\D{0,25}(\d{1,3}(?:[.,]\d{1,2})?)\s*%",
        r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*(?:das\s+reclama[çc][õo]es\s+resolvid[ao]s?|resolvid[ao]s?|de\s+solu[çc][ãa]o)",
    ])
    taxa_respondidas = _pct([
        r"(?:reclama[çc][õo]es?\s+respondidas?|respondeu)\D{0,25}(\d{1,3}(?:[.,]\d{1,2})?)\s*%",
        r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*(?:das\s+reclama[çc][õo]es\s+respondidas?|respondidas)",
    ])
    voltaria = _pct([
        r"(?:voltariam?\s+a\s+fazer\s+neg[óo]cio)\D{0,25}(\d{1,3}(?:[.,]\d{1,2})?)\s*%",
        r"(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*(?:voltariam?\s+a\s+fazer\s+neg[óo]cio)",
    ])
    nota_geral = _nota10([
        r"(?:nota\s+(?:geral|reclame\s+aqui|da\s+empresa))\D{0,20}(\d{1,2}(?:[.,]\d{1,2})?)\s*(?:/\s*10)?",
        r"(\d{1,2}[.,]\d)\s*/\s*10",
    ])
    nota_consumidor = _nota10([
        r"(?:nota\s+do\s+consumidor)\D{0,20}(\d{1,2}(?:[.,]\d{1,2})?)",
    ])
    total_rec = None
    m_tot = re.search(r"(\d{1,3}(?:\.\d{3})+|\d{1,6})\s+reclama[çc][õo]es\s*(?:recebidas|registradas|no\s+per[íi]odo)?", txt, re.I)
    if m_tot:
        try:
            total_rec = int(m_tot.group(1).replace(".", ""))
        except ValueError:
            total_rec = None

    classificacao = None
    for selo in ("RA1000", "NÃO RECOMENDADA", "NAO RECOMENDADA", "ÓTIMO", "OTIMO", "REGULAR", "RUIM", "BOM"):
        if re.search(rf"\b{re.escape(selo)}\b", txt, re.I):
            classificacao = selo.replace("NAO ", "NÃO ").replace("OTIMO", "ÓTIMO")
            break

    if all(x is None for x in (taxa_resolvidas, taxa_respondidas, voltaria, nota_geral, nota_consumidor, classificacao)):
        return None
    return {
        "classificacao": classificacao or "desconhecido",
        "nota_geral": nota_geral,
        "taxa_resolvidas_pct": taxa_resolvidas,
        "taxa_respondidas_pct": taxa_respondidas,
        "voltaria_negocio_pct": voltaria,
        "nota_consumidor": nota_consumidor,
        "total_reclamacoes": total_rec,
        "url": url,
    }


def _consultar_reclame_aqui(slug_site, dominio, titulo, cnpj_dados):
    """
    Tenta uma única requisição simples ao Reclame Aqui (sem contornar bloqueio anti-robô).
    Se receber HTTP 403/Cloudflare, registra 'fonte_indisponivel' com URL clicável para conferência manual.
    """
    global _ra_bloqueado_sessao
    slug = _derivar_slug_ra(slug_site, dominio, titulo, cnpj_dados)
    if not slug:
        return None, None
    url_ra = f"https://www.reclameaqui.com.br/empresa/{slug}/"
    cache = _cache_ler(f"ra_{slug}")
    if cache is None:
        with _ra_lock:
            ja_bloqueado = _ra_bloqueado_sessao
        if ja_bloqueado:
            dados = {
                "ok": False,
                "status_coleta": "fonte_indisponivel",
                "slug": slug,
                "url": url_ra,
                "motivo": "Reclame Aqui bloqueou acesso automatizado neste ambiente (HTTP 403 / proteção anti-robô)",
            }
        else:
            try:
                r = http_get(url_ra, timeout=min(HTTP_TIMEOUT, 8))
                if r.status_code == 200 and not _parece_captcha(r.text):
                    parsed = parsear_reclame_aqui_texto(r.text, url=url_ra)
                    if parsed:
                        dados = {"ok": True, "status_coleta": "ok", "slug": slug, **parsed}
                    else:
                        dados = {
                            "ok": False,
                            "status_coleta": "sem_resultado",
                            "slug": slug,
                            "url": url_ra,
                            "motivo": "Página do Reclame Aqui sem métricas públicas legíveis no HTML inicial",
                        }
                elif r.status_code == 404:
                    dados = {
                        "ok": False,
                        "status_coleta": "sem_resultado",
                        "slug": slug,
                        "url": url_ra,
                        "motivo": f"Slug '{slug}' não encontrado no Reclame Aqui (HTTP 404)",
                    }
                else:
                    with _ra_lock:
                        if r.status_code in (403, 429):
                            _ra_bloqueado_sessao = True
                    dados = {
                        "ok": False,
                        "status_coleta": "fonte_indisponivel",
                        "slug": slug,
                        "url": url_ra,
                        "motivo": f"Reclame Aqui bloqueou acesso automatizado (HTTP {r.status_code} / proteção anti-robô)",
                    }
            except ErroColeta as e:
                dados = {
                    "ok": False,
                    "status_coleta": "fonte_indisponivel",
                    "slug": slug,
                    "url": url_ra,
                    "motivo": f"Reclame Aqui indisponível ({e})",
                }
        _cache_salvar(f"ra_{slug}", dados)
        cache = dados

    termo_ra = (
        str((cnpj_dados or {}).get("nome_fantasia") or "").strip()
        or re.split(r"\s*[-|–—:]\s*", str(titulo or "").strip())[0].strip()
        or (_tld(dominio or "").domain if dominio else slug)
        or slug
    )
    url_busca_ra = f"https://www.reclameaqui.com.br/busca/?q={quote_plus(termo_ra)}"
    url_google_ra = f"https://www.google.com/search?q={quote_plus(f'site:reclameaqui.com.br/empresa {termo_ra}')}"
    # Só usa a URL direta /empresa/{slug}/ quando veio confirmada no HTML do site ou quando a coleta retornou HTTP 200.
    url_principal_ra = url_ra if (slug_site or cache.get("ok")) else url_busca_ra

    valor = {
        "status_coleta": cache.get("status_coleta", "fonte_indisponivel"),
        "slug": slug,
        "url": url_principal_ra,
        "url_direta": url_ra,
        "url_busca": url_busca_ra,
        "url_google": url_google_ra,
        "selo_no_site": bool(slug_site),
        "classificacao": cache.get("classificacao", "desconhecido"),
        "nota_geral": cache.get("nota_geral"),
        "taxa_resolvidas_pct": cache.get("taxa_resolvidas_pct"),
        "taxa_respondidas_pct": cache.get("taxa_respondidas_pct"),
        "voltaria_negocio_pct": cache.get("voltaria_negocio_pct"),
        "nota_consumidor": cache.get("nota_consumidor"),
        "total_reclamacoes": cache.get("total_reclamacoes"),
        "motivo": cache.get("motivo", ""),
    }
    if cache.get("ok"):
        trecho = (
            f"Reclame Aqui ({valor['classificacao']}): nota {valor['nota_geral'] or '-'}, "
            f"resolvidas {valor['taxa_resolvidas_pct'] or '-'}%, respondidas {valor['taxa_respondidas_pct'] or '-'}%, "
            f"voltaria {valor['voltaria_negocio_pct'] or '-'}%"
        )
        ev = evidencia(url_ra, trecho, fonte="Reclame Aqui")
        return {"valor": valor, "evidencias": [ev], "_fonte": "Reclame Aqui"}, None
    return {"valor": valor, "evidencias": [], "_fonte": None}, cache.get("motivo")


def _match_empresa_consumidor(candidato_label, candidato_assuntos, raiz_dom, termos_marca):
    """
    Valida rigorosamente se uma empresa do Consumidor.gov.br corresponde à loja analisada,
    evitando homônimos. Retorna pontuação > 0 se for match confiável, senão 0.
    """
    lab = _norm_ascii(candidato_label)
    lab_clean = re.sub(r"[^a-z0-9]", "", lab)
    if not lab_clean:
        return 0
    # Remover sufixos genéricos do rótulo (ex.: "- loja física", "- e-commerce", ".com.br")
    lab_base = re.sub(r"\s*[-/]\s*(loja fisica|online|e-?commerce|site|marketplace|s/?a|ltda).*$", "", lab).strip()
    lab_base_clean = re.sub(r"[^a-z0-9]", "", lab_base)
    raiz_clean = re.sub(r"[^a-z0-9]", "", _norm_ascii(raiz_dom))

    score = 0
    if raiz_clean and len(raiz_clean) >= 4:
        if lab_base_clean == raiz_clean or lab_clean == raiz_clean:
            score = 100
        elif lab_base_clean.startswith(raiz_clean) and len(lab_base_clean) <= len(raiz_clean) + 6:
            score = 85
        elif raiz_clean.startswith(lab_base_clean) and len(lab_base_clean) >= 5 and (len(raiz_clean) - len(lab_base_clean) <= 6):
            # Ex.: raiz "lojasrenner" vs label "renner" ou "insiderstore" vs "insider" (só com sufixo loja/store)
            suf = raiz_clean[len(lab_base_clean):]
            if suf in ("store", "loja", "lojas", "shop", "oficial", "br", "brasil", "online"):
                score = 80
            elif raiz_clean.startswith(("lojas", "loja")) and raiz_clean.endswith(lab_base_clean):
                score = 80

    if score == 0:
        for termo in termos_marca:
            tc = re.sub(r"[^a-z0-9]", "", _norm_ascii(termo))
            if len(tc) >= 5 and (lab_base_clean == tc or (lab_clean == tc)):
                score = 90
                break

    if score == 0:
        return 0

    # Desempate: preferir canal e-commerce/online sobre loja física ou cartão financeiro
    ass = _norm_ascii(candidato_assuntos)
    if any(k in lab for k in ("online", "e-commerce", "ecommerce", ".com", "site")) or "comercio eletronico" in ass:
        score += 10
    if "loja fisica" in lab or "lojas fisicas" in lab:
        score -= 8
    if any(k in ass for k in ("banco", "financeir", "cartao", "seguro", "telefonia", "plano de saude")) and "comercio" not in ass:
        score -= 25
    return score


def _consultar_consumidor_gov(dominio, titulo, cnpj_dados):
    """
    Consulta dados públicos oficiais do Consumidor.gov.br (SENACON / Ministério da Justiça):
    índice de solução (taxa de reclamações resolvidas), satisfação do atendimento (1-5),
    índice de resposta (%) e prazo médio de resposta (dias). Com cache em disco.
    """
    if not dominio:
        return None, None
    cache = _cache_ler(f"consumidor_{dominio}")
    if cache is None:
        raiz = _norm_ascii(_tld(dominio).domain)
        termos = []
        # 1) nome fantasia do CNPJ (quando disponível e significativo)
        fant = str((cnpj_dados or {}).get("nome_fantasia") or "").strip()
        if fant and len(fant) >= 3:
            termos.append(fant)
        # 2) raiz do domínio (limpando prefixo/sufixo comum para busca)
        if raiz and len(raiz) >= 3:
            termos.append(raiz)
            raiz_limpa = re.sub(r"^(lojas|loja|use)|(?:store|shop|oficial|brasil)$", "", raiz)
            if len(raiz_limpa) >= 4 and raiz_limpa != raiz:
                termos.append(raiz_limpa)
        # 3) primeira parte do título (antes de | ou -)
        t_marca = re.split(r"\s*[-|–—:]\s*", str(titulo or "").strip())[0].strip()
        if 3 <= len(t_marca) <= 32:
            termos.append(t_marca)

        # Deduplicar queries mantendo ordem (máx. 2 buscas)
        queries, vistos_q = [], set()
        for q in termos:
            qn = _norm_ascii(q).strip()
            if len(qn) >= 3 and qn not in vistos_q:
                vistos_q.add(qn)
                queries.append(q)
            if len(queries) >= 2:
                break

        dados = {"ok": False, "encontrado": False, "motivo": "Empresa não localizada no Consumidor.gov.br"}
        try:
            checar_host_publico("www.consumidor.gov.br")
            sess = _obter_sessao_consumidor()
            melhor = None
            melhor_score = 0
            for q in queries:
                r = sess.post(
                    "https://www.consumidor.gov.br/pages/empresa/listarPorNome.json",
                    data={"query": q},
                    timeout=min(HTTP_TIMEOUT, 8),
                )
                if r.status_code != 200:
                    continue
                try:
                    lista = r.json()
                except ValueError:
                    continue
                if not isinstance(lista, list):
                    continue
                for cand in lista:
                    val_id = str(cand.get("value") or "")
                    if not val_id or val_id in ("-1", "-2"):
                        continue
                    sc = _match_empresa_consumidor(
                        cand.get("label", ""),
                        cand.get("assuntos", ""),
                        raiz,
                        termos,
                    )
                    if sc > melhor_score:
                        melhor_score = sc
                        melhor = cand
                if melhor_score >= 95:
                    break

            if melhor and melhor_score >= 70:
                emp_id = melhor["value"]
                perfil = None
                periodo_label = "6 meses"
                for aba, per, rot in (("DIAS", 180, "6 meses"), ("TODAS", 999, "histórico")):
                    rp = sess.get(
                        f"https://www.consumidor.gov.br/pages/empresa/{emp_id}/aba/{aba}/periodo/{per}/perfil.json",
                        timeout=min(HTTP_TIMEOUT, 8),
                    )
                    if rp.status_code == 200:
                        try:
                            jp = rp.json()
                            if isinstance(jp, dict) and (jp.get("totalReclamacoes") or 0) > 0:
                                perfil = jp
                                periodo_label = rot
                                break
                        except ValueError:
                            pass

                if perfil:
                    url_emp = f"https://www.consumidor.gov.br/pages/indicador/empresa/abrir?idPriEmpresa={emp_id}"
                    dados = {
                        "ok": True,
                        "encontrado": True,
                        "empresa": str(melhor.get("label") or "").strip(),
                        "segmentos": str(melhor.get("assuntos") or "").strip(),
                        "periodo": periodo_label,
                        "url": url_emp,
                        "total_reclamacoes": int(perfil.get("totalReclamacoes") or 0),
                        "taxa_resolvidas_pct": perfil.get("indicadorSolucao"),
                        "satisfacao_1_5": perfil.get("indicadorSatisfacaoAtendimento"),
                        "taxa_respondidas_pct": perfil.get("indicadorReclamcoesRespondidas"),
                        "prazo_medio_dias": perfil.get("indicadorPrazoMedioRespostas"),
                    }
                else:
                    dados = {
                        "ok": False,
                        "encontrado": False,
                        "motivo": f"Empresa '{melhor.get('label')}' sem reclamações finalizadas no Consumidor.gov.br",
                    }
        except Exception as e:
            dados = {"ok": False, "encontrado": False, "motivo": f"Consumidor.gov.br indisponível ({type(e).__name__})"}

        _cache_salvar(f"consumidor_{dominio}", dados)
        cache = dados

    if not cache.get("ok"):
        return None, cache.get("motivo")

    valor = {
        "encontrado": True,
        "empresa": cache["empresa"],
        "segmentos": cache.get("segmentos", ""),
        "periodo": cache.get("periodo", "6 meses"),
        "url": cache["url"],
        "total_reclamacoes": cache["total_reclamacoes"],
        "taxa_resolvidas_pct": cache["taxa_resolvidas_pct"],
        "satisfacao_1_5": cache["satisfacao_1_5"],
        "taxa_respondidas_pct": cache["taxa_respondidas_pct"],
        "prazo_medio_dias": cache["prazo_medio_dias"],
    }
    trecho = (
        f"Consumidor.gov.br ({valor['empresa']}, {valor['periodo']}): "
        f"{valor['total_reclamacoes']} reclamações | Índice de solução {valor['taxa_resolvidas_pct']}% | "
        f"Satisfação {valor['satisfacao_1_5']}/5 | Respondidas {valor['taxa_respondidas_pct']}% | "
        f"Prazo médio {valor['prazo_medio_dias']} dias"
    )
    ev = evidencia(valor["url"], trecho, fonte="Consumidor.gov.br")
    return {"valor": valor, "evidencias": [ev], "_fonte": "Consumidor.gov.br"}, None


def _consultar_contexto_publico(dominio, titulo, cnpj_dados):
    """
    Consulta APIs abertas e oficiais (Wikipedia PT MediaWiki API e DuckDuckGo Instant Answer API)
    para obter contexto básico da marca (o que vende e se opera como marketplace), útil inclusive
    quando o site está bloqueado (HTTP 403) ou tem pouco texto visível.
    Com cache em disco em cache/webctx_{dominio}.json. Nunca contorna bloqueios.
    """
    if not dominio:
        return None, None
    chave = f"webctx_{re.sub(r'[^a-z0-9._-]', '_', dominio.lower())}"
    cache = _cache_ler(chave)
    if cache is None:
        raiz = _norm_ascii(_tld(dominio).domain)
        raiz_limpa = re.sub(r"^(lojas|loja|use)|(?:store|shop|oficial|brasil)$", "", raiz)
        fant = str((cnpj_dados or {}).get("nome_fantasia") or "").strip()
        t_marca = re.split(r"\s*[-|–—:]\s*", str(titulo or "").strip())[0].strip()
        termo = fant if (3 <= len(fant) <= 35) else (t_marca if (3 <= len(t_marca) <= 35) else (raiz_limpa or raiz))
        dados = {"ok": False}

        def _eh_mesma_marca(texto_alvo, titulo_artigo=""):
            norm_a = re.sub(r"[^a-z0-9]", "", _norm_ascii(titulo_artigo))
            norm_t = _norm_ascii(texto_alvo)
            raiz_c = re.sub(r"[^a-z0-9]", "", raiz)
            rl_c = re.sub(r"[^a-z0-9]", "", raiz_limpa)
            # Exige correspondência com o nome da marca E contexto de varejo/empresa/site
            bate_nome = bool(
                (len(raiz_c) >= 4 and (raiz_c in norm_a or raiz_c in re.sub(r"[^a-z0-9]", "", norm_t)))
                or (len(rl_c) >= 4 and rl_c == norm_a)
            )
            contexto_varejo = any(
                k in norm_t for k in (
                    "e-commerce", "comercio eletronico", "loja virtual", "varej",
                    "marketplace", "empresa brasileira", "rede brasileira", "rede de lojas",
                    "marca brasileira", "farmacia", "drogaria", "cosmetico", "moda", "calcado",
                )
            )
            return bate_nome and contexto_varejo

        # 1. Wikipedia PT (MediaWiki API oficial)
        if termo and len(termo) >= 3:
            try:
                sess = _obter_sessao()
                r = sess.get(
                    "https://pt.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": termo, "format": "json", "srlimit": 2},
                    timeout=min(HTTP_TIMEOUT, 5),
                )
                if r.status_code == 200:
                    hits = (r.json().get("query") or {}).get("search") or []
                    for h in hits:
                        page_title = str(h.get("title") or "").strip()
                        if not page_title:
                            continue
                        r2 = sess.get(
                            f"https://pt.wikipedia.org/api/rest_v1/page/summary/{quote_plus(page_title)}",
                            timeout=min(HTTP_TIMEOUT, 5),
                        )
                        if r2.status_code == 200:
                            j2 = r2.json()
                            extract = str(j2.get("extract") or "").strip()
                            if extract and _eh_mesma_marca(extract, page_title):
                                low_ex = _norm_ascii(extract)
                                eh_mp = any(k in low_ex for k in ("marketplace", "multivendedor", "vendedores parceiros"))
                                url_wiki = ((j2.get("content_urls") or {}).get("desktop") or {}).get("page") or f"https://pt.wikipedia.org/wiki/{quote_plus(page_title)}"
                                dados = {
                                    "ok": True,
                                    "fonte": "Wikipedia",
                                    "titulo": page_title,
                                    "resumo": extract[:280],
                                    "eh_marketplace": eh_mp,
                                    "url": url_wiki,
                                }
                                break
            except Exception:
                pass

        # 2. Fallback: DuckDuckGo Instant Answer JSON API
        if not dados.get("ok") and termo and len(termo) >= 3:
            try:
                r_ddg = _obter_sessao().get(
                    "https://api.duckduckgo.com/",
                    params={"q": termo, "format": "json", "no_html": 1, "skip_disambig": 1},
                    timeout=min(HTTP_TIMEOUT, 5),
                )
                if r_ddg.status_code == 200:
                    jd = r_ddg.json()
                    abs_txt = str(jd.get("AbstractText") or "").strip()
                    abs_url = str(jd.get("AbstractURL") or "").strip()
                    heading = str(jd.get("Heading") or "").strip()
                    if abs_txt and _eh_mesma_marca(abs_txt, heading):
                        low_ex = _norm_ascii(abs_txt)
                        eh_mp = any(k in low_ex for k in ("marketplace", "multivendedor", "vendedores parceiros"))
                        dados = {
                            "ok": True,
                            "fonte": jd.get("AbstractSource") or "DuckDuckGo",
                            "titulo": heading or termo,
                            "resumo": abs_txt[:280],
                            "eh_marketplace": eh_mp,
                            "url": abs_url or f"https://duckduckgo.com/?q={quote_plus(termo)}",
                        }
            except Exception:
                pass

        _cache_salvar(chave, dados)
        cache = dados

    if not cache.get("ok"):
        return None, None

    ev = evidencia(cache["url"], cache["resumo"][:200], fonte=cache["fonte"])
    return {
        "valor": {
            "fonte": cache["fonte"],
            "titulo": cache["titulo"],
            "resumo": cache["resumo"],
            "eh_marketplace": bool(cache.get("eh_marketplace")),
            "url": cache["url"],
        },
        "evidencias": [ev],
        "_fonte": cache["fonte"],
    }, None


def consultar_fontes_externas(info, s):
    """
    Consulta BrasilAPI/CNPJá, RDAP/Wayback, Procon-SP, Reclame Aqui, Consumidor.gov.br e Safe Browsing.
    Devolve (sinais_externos, fontes_consultadas, limitacoes, alertas).
    """
    externos, fontes, limitacoes, alertas = {}, [], [], []
    dominio = info.get("dominio") or ""
    url_norm = info.get("url_normalizada") or ""
    cnpj = (s.get("cnpj") or {}).get("valor") if isinstance(s, dict) else None
    titulo = (s.get("titulo") or {}).get("valor", "") if isinstance(s, dict) else ""
    ra_site = (s.get("reclame_aqui_site") or {}).get("valor") if isinstance(s, dict) else None
    slug_site = (ra_site or {}).get("slug") if isinstance(ra_site, dict) else None

    # 1. BrasilAPI / CNPJá (precisamos do nome fantasia antes de buscar Consumidor.gov.br)
    # 2. Idade do domínio, Procon-SP, Reclame Aqui e Safe Browsing rodam em paralelo!
    cnpj_dados_val = None
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        fut_cnpj = pool.submit(_consultar_cnpj, cnpj, dominio, titulo) if cnpj else None
        fut_idade = pool.submit(_consultar_idade_dominio, dominio)
        fut_procon = pool.submit(_carregar_procon)
        fut_sb = pool.submit(_consultar_safe_browsing, url_norm)

        if fut_cnpj is not None:
            res_cnpj, err_cnpj = fut_cnpj.result()
            if res_cnpj:
                fonte_c = res_cnpj.pop("_fonte")
                externos["cnpj_dados"] = res_cnpj
                cnpj_dados_val = res_cnpj.get("valor")
                fontes.append(fonte_c)
            elif err_cnpj:
                limitacoes.append(f"Consulta de CNPJ ({cnpj}): {err_cnpj}")

        # Reclame Aqui, Consumidor.gov.br e contexto público (Wikipedia/DDG) em paralelo
        fut_ra = pool.submit(_consultar_reclame_aqui, slug_site, dominio, titulo, cnpj_dados_val)
        fut_cg = pool.submit(_consultar_consumidor_gov, dominio, titulo, cnpj_dados_val)
        fut_web = pool.submit(_consultar_contexto_publico, dominio, titulo, cnpj_dados_val)

        res_idade, err_idade = fut_idade.result()
        if res_idade:
            fonte_i = res_idade.pop("_fonte")
            externos["idade_dominio_meses"] = res_idade
            fontes.append(fonte_i)
        elif err_idade:
            limitacoes.append(f"Idade do domínio ({dominio}): {err_idade}")

        procon = fut_procon.result()
        if procon.get("ok"):
            fontes.append("Procon-SP")
            match = procon["por_dom"].get(dominio) or (procon["por_cnpj"].get(cnpj) if cnpj else None)
            url_procon = "https://sistemas.procon.sp.gov.br/evitesite/list/evitesites.php"
            if match:
                trecho = (f"Listado no Procon-SP 'Evite esses Sites': {match['site']} — "
                          f"{match['empresa']} (CNPJ {match['cnpj'] or '-'}, inclusão {match['inclusao']})")
                ev = evidencia(url_procon, trecho, fonte="Procon-SP")
                externos["procon"] = {"valor": {"encontrado": True, **match}, "evidencias": [ev]}
                alertas.append({"alerta": "Site/CNPJ presente na lista Procon-SP 'Evite esses Sites'",
                                "fonte": "Procon-SP", "url": url_procon, "trecho": trecho})
            else:
                externos["procon"] = {"valor": {"encontrado": False}, "evidencias": []}
        else:
            limitacoes.append(procon.get("motivo", "Procon-SP indisponível."))

        res_ra, err_ra = fut_ra.result()
        if res_ra:
            fonte_ra = res_ra.pop("_fonte")
            externos["reclame_aqui"] = res_ra
            if fonte_ra:
                fontes.append(fonte_ra)
            if err_ra:
                limitacoes.append(f"Reclame Aqui ({res_ra['valor']['url']}): {err_ra}")

        res_cg, err_cg = fut_cg.result()
        if res_cg:
            fonte_cg = res_cg.pop("_fonte")
            externos["consumidor_gov"] = res_cg
            fontes.append(fonte_cg)
            val_cg = res_cg["valor"]
            sol = val_cg.get("taxa_resolvidas_pct")
            resp = val_cg.get("taxa_respondidas_pct")
            if (sol is not None and sol < 60) or (resp is not None and resp < 70):
                alertas.append({
                    "alerta": f"Consumidor.gov.br ({val_cg['empresa']}): taxa de solução {sol}% e resposta {resp}% ({val_cg['total_reclamacoes']} reclamações)",
                    "fonte": "Consumidor.gov.br",
                    "url": val_cg["url"],
                    "trecho": res_cg["evidencias"][0]["trecho"],
                })
        elif err_cg and "não localizada" not in err_cg.lower():
            limitacoes.append(err_cg)

        res_sb, err_sb = fut_sb.result()
        if res_sb:
            fonte_sb = res_sb.pop("_fonte")
            externos["safe_browsing"] = res_sb
            fontes.append(fonte_sb)
            if res_sb["valor"].get("ameacas"):
                alertas.append({"alerta": f"Google Safe Browsing sinalizou: {', '.join(res_sb['valor']['ameacas'])}",
                                "fonte": fonte_sb, "url": url_norm, "trecho": res_sb["evidencias"][0]["trecho"]})
        elif err_sb:
            limitacoes.append(err_sb)

        res_web, _ = fut_web.result()
        if res_web:
            fonte_w = res_web.pop("_fonte")
            externos["contexto_web"] = res_web
            fontes.append(fonte_w)

    return externos, sorted(set(fontes)), limitacoes, alertas


# ---------------------------------------------------------------------------
# Varredura de catálogo para política de produtos (Sitemap + Menu + Confirmação)
# ---------------------------------------------------------------------------

MAX_SITEMAP_ARQUIVOS = 5
MAX_SITEMAP_URLS = 20_000
MAX_BYTES_SITEMAP = 6_000_000


def _parse_xml_sitemap(conteudo_bytes):
    """
    Faz parsing de um sitemap XML (suporta .gz e fallback regex se truncado).
    Retorna (tipo: 'index'|'urlset'|'desconhecido', lista_locs).
    """
    if not conteudo_bytes:
        return "desconhecido", []
    raw = conteudo_bytes
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except Exception:
            return "desconhecido", []
    texto = raw.decode("utf-8", errors="ignore").strip()
    if not texto or "<loc" not in texto.lower():
        return "desconhecido", []

    locs = []
    tipo = "desconhecido"
    try:
        root = ET.fromstring(texto)
        tag_raiz = root.tag.lower().split("}")[-1]
        if tag_raiz == "sitemapindex":
            tipo = "index"
        elif tag_raiz == "urlset":
            tipo = "urlset"
        for el in root.iter():
            if el.tag.lower().endswith("loc") and el.text:
                u = el.text.strip()
                if u:
                    locs.append(u)
    except ET.ParseError:
        baixo = texto[:400].lower()
        tipo = "index" if "<sitemapindex" in baixo else ("urlset" if "<urlset" in baixo else "desconhecido")
        for m in re.finditer(r"<loc>\s*([^<]+?)\s*</loc>", texto, re.I):
            u = m.group(1).strip()
            if u:
                locs.append(u)
    return tipo, locs


def coletar_sitemap(url_home, dominio, max_arquivos=MAX_SITEMAP_ARQUIVOS,
                    max_urls=MAX_SITEMAP_URLS, priorizar_fn=None, usar_cache=True):
    """
    Lê robots.txt (respeitando Disallow), encontra sitemaps declarados ou /sitemap.xml,
    segue sitemaps-índice até no máximo `max_arquivos` (5) e `max_urls` (20.000),
    com timeout e cache em disco.
    Devolve {ok, status, motivo, arquivos_lidos, total_sub_sitemaps, urls}.
    """
    chave_cache = f"sitemap_{re.sub(r'[^a-z0-9._-]', '_', (dominio or '').lower())}"
    if usar_cache:
        cached = _cache_ler(chave_cache)
        if cached is not None:
            return cached

    rp, sitemaps_robots = _carregar_robots(url_home)
    candidatos_raiz = list(sitemaps_robots)
    padrao = urljoin(url_home.rstrip("/") + "/", "/sitemap.xml")
    if padrao not in candidatos_raiz:
        candidatos_raiz.append(padrao)

    urls_coletadas = []
    vistas = set()
    arquivos_lidos = 0
    total_sub_sitemaps = 0
    sub_sitemaps_index = []
    ultimo_erro = ""

    def _adicionar_url(u):
        if len(urls_coletadas) >= max_urls:
            return
        if not u or u in vistas:
            return
        if not u.startswith(("http://", "https://")):
            return
        # Respeita Disallow do robots.txt
        try:
            if not rp.can_fetch(USER_AGENT, u):
                return
        except Exception:
            pass
        vistas.add(u)
        urls_coletadas.append(u)

    def _baixar_sitemap(sm_url):
        try:
            r = http_get(sm_url, timeout=min(HTTP_TIMEOUT, 8), max_bytes=MAX_BYTES_SITEMAP)
            if r.status_code != 200:
                return None, f"HTTP {r.status_code} em {sm_url}"
            return r.content, ""
        except ErroColeta as e:
            return None, str(e)

    # 1. Tenta baixar sitemap raiz (de robots.txt ou /sitemap.xml)
    for sm_url in candidatos_raiz:
        if arquivos_lidos >= max_arquivos or len(urls_coletadas) >= max_urls:
            break
        conteudo, err = _baixar_sitemap(sm_url)
        if not conteudo:
            ultimo_erro = err
            continue
        tipo, locs = _parse_xml_sitemap(conteudo)
        if tipo == "index" and locs:
            total_sub_sitemaps = max(total_sub_sitemaps, len(locs))
            sub_sitemaps_index.extend(locs)
            # Encontrou o índice principal: não precisa tentar /sitemap.xml redundante se já veio do robots
            break
        elif tipo == "urlset" and locs:
            arquivos_lidos += 1
            for u in locs:
                _adicionar_url(u)
                if len(urls_coletadas) >= max_urls:
                    break
            if len(urls_coletadas) >= max_urls:
                break

    # 2. Se for sitemap-índice, prioriza e lê até max_arquivos (5) sub-sitemaps
    if sub_sitemaps_index and arquivos_lidos < max_arquivos and len(urls_coletadas) < max_urls:
        vagas = max_arquivos - arquivos_lidos
        selecionados = priorizar_fn(sub_sitemaps_index, vagas) if priorizar_fn else sub_sitemaps_index[:vagas]
        for sub_url in selecionados:
            if arquivos_lidos >= max_arquivos or len(urls_coletadas) >= max_urls:
                break
            conteudo, err = _baixar_sitemap(sub_url)
            if not conteudo:
                ultimo_erro = err
                continue
            tipo, locs = _parse_xml_sitemap(conteudo)
            if tipo == "urlset" and locs:
                arquivos_lidos += 1
                for u in locs:
                    _adicionar_url(u)
                    if len(urls_coletadas) >= max_urls:
                        break
            elif tipo == "index" and locs:
                # Índice aninhado: baixa no máximo 1 nível respeitando o orçamento de arquivos
                arquivos_lidos += 1
                for u_neto in locs[:max(1, max_arquivos - arquivos_lidos)]:
                    if arquivos_lidos >= max_arquivos or len(urls_coletadas) >= max_urls:
                        break
                    c2, _ = _baixar_sitemap(u_neto)
                    if not c2:
                        continue
                    t2, l2 = _parse_xml_sitemap(c2)
                    if t2 == "urlset" and l2:
                        arquivos_lidos += 1
                        for u in l2:
                            _adicionar_url(u)
                            if len(urls_coletadas) >= max_urls:
                                break

    ok = bool(urls_coletadas)
    resultado = {
        "ok": ok,
        "status": "ok" if ok else "indisponivel",
        "motivo": "" if ok else (ultimo_erro or "sitemap não encontrado ou vazio"),
        "arquivos_lidos": arquivos_lidos,
        "total_sub_sitemaps": total_sub_sitemaps,
        "urls": urls_coletadas,
    }
    if usar_cache:
        _cache_salvar(chave_cache, resultado)
    return resultado


def extrair_links_menu(html_home, url_home, dominio):
    """
    Extrai texto e href de TODOS os links do mesmo domínio na home
    (inclusive menus ocultos/recolhidos no HTML) para varredura de política.
    Devolve [{href, texto}].
    """
    if not html_home:
        return []
    soup = BeautifulSoup(html_home, "lxml")
    links = []
    vistos = set()
    dom_alvo = (dominio or "").lower()

    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        abs_url = urljoin(url_home, href).split("#", 1)[0]
        partes = urlparse(abs_url)
        if partes.scheme not in ("http", "https"):
            continue
        ext = _tld(partes.hostname or "")
        dom_link = f"{ext.domain}.{ext.suffix}".lower() if ext.domain and ext.suffix else ""
        if dom_alvo and dom_link != dom_alvo:
            continue
        texto = re.sub(r"\s+", " ", a.get_text(" ", strip=True) or "").strip()
        # Também captura aria-label ou title quando o link tem ícone/texto oculto
        if not texto:
            texto = re.sub(r"\s+", " ", (a.get("aria-label") or a.get("title") or "")).strip()
        chave = (abs_url, texto.lower()[:80])
        if chave in vistos:
            continue
        vistos.add(chave)
        links.append({"href": abs_url, "texto": texto[:160]})
    return links


def baixar_pagina_confirmacao(url):
    """
    Baixa no máximo 1 página de categoria ou produto para confirmar um indício de política.
    Respeita robots.txt (Disallow) e HTTP 429 (aguarda Retry-After limitado a 3s e desiste após 1 tentativa).
    Nunca lança exceção. Devolve {ok, url, html, texto, texto_visivel, motivo}.
    """
    if not url or not url.startswith(("http://", "https://")):
        return {"ok": False, "url": url or "", "motivo": "URL inválida"}
    if not robots_permite(url):
        return {"ok": False, "url": url, "motivo": f"robots.txt não permite acessar {url}"}

    for tentativa in range(2):
        try:
            r = http_get(url, timeout=min(HTTP_TIMEOUT, 8))
        except ErroColeta as e:
            return {"ok": False, "url": url, "motivo": str(e)}

        if r.status_code == 429:
            if tentativa == 0:
                espera = 2.0
                try:
                    ra = r.headers.get("Retry-After")
                    if ra:
                        espera = min(max(float(ra), 1.0), 3.0)
                except ValueError:
                    espera = 2.0
                time.sleep(espera)
                continue
            return {"ok": False, "url": url, "motivo": "HTTP 429 após espera e 1 nova tentativa"}

        if r.status_code in (401, 403):
            return {"ok": False, "url": url, "motivo": f"site recusou acesso (HTTP {r.status_code})"}
        if r.status_code >= 400:
            return {"ok": False, "url": url, "motivo": f"HTTP {r.status_code}"}

        tipo = r.headers.get("content-type", "")
        if tipo and "html" not in tipo.lower() and "xml" not in tipo.lower():
            return {"ok": False, "url": url, "motivo": f"conteúdo não HTML ({tipo})"}

        html = r.text
        marcador = _parece_captcha(html)
        if marcador:
            return {"ok": False, "url": url, "motivo": f"bloqueio anti-robô ({marcador})"}

        return {
            "ok": True,
            "url": r.url_final,
            "html": html,
            "texto": texto_limpo(html),
            "texto_visivel": texto_visivel(html),
            "motivo": "",
        }
    return {"ok": False, "url": url, "motivo": "falha na coleta da página de confirmação"}
