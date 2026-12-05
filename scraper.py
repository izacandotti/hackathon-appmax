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

import ipaddress
import os
import re
import socket
import statistics
import time
from datetime import datetime, timezone
from urllib import robotparser
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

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
    texto = (url_bruta or "").strip()
    texto = re.sub(r"\s+", "", texto)  # espaços no meio da URL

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
    porta = f":{partes.port}" if partes.port and partes.port not in (80, 443) else ""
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


_sessao = requests.Session()
_sessao.headers.update({"User-Agent": USER_AGENT,
                        "Accept-Language": "pt-BR,pt;q=0.9"})


def http_get(url, timeout=None, max_redirects=5, aceitar_json=False):
    """
    GET seguro: confere o host antes de cada redirecionamento (SSRF) e
    limita o tamanho. Devolve o objeto Response (com .texto decodificado).
    Erros de rede viram ErroColeta com status e motivo exato.
    """
    timeout = timeout or HTTP_TIMEOUT
    atual = url
    for _ in range(max_redirects + 1):
        partes = urlparse(atual)
        if partes.scheme not in ("http", "https"):
            raise ErroColeta("invalida", f"redirecionou para esquema não permitido: {atual}")
        checar_host_publico(partes.hostname or "")
        try:
            r = _sessao.get(atual, timeout=timeout, allow_redirects=False, stream=True,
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

        # Lê no máximo MAX_BYTES_PAGINA.
        conteudo = b""
        for pedaco in r.iter_content(64 * 1024):
            conteudo += pedaco
            if len(conteudo) > MAX_BYTES_PAGINA:
                break
        r._content = conteudo
        if not r.encoding or (r.encoding.lower() == "iso-8859-1" and "charset" not in r.headers.get("content-type", "").lower()):
            r.encoding = "utf-8"
        r.url_final = atual
        return r
    raise ErroColeta("fora_do_ar", f"mais de {max_redirects} redirecionamentos")


_robots_cache = {}


def robots_permite(url):
    """Lê o robots.txt do host (uma vez) e diz se nosso User-Agent pode acessar a URL."""
    partes = urlparse(url)
    base = f"{partes.scheme}://{partes.netloc}"
    if base not in _robots_cache:
        rp = robotparser.RobotFileParser()
        try:
            r = http_get(base + "/robots.txt", timeout=min(HTTP_TIMEOUT, 8))
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            else:
                rp.parse([])  # sem robots.txt = tudo permitido
        except ErroColeta:
            rp.parse([])
        _robots_cache[base] = rp
    return _robots_cache[base].can_fetch(USER_AGENT, url)


# Marcadores de página anti-robô. Só contam se a página tiver pouco texto,
# porque muitos sites legítimos têm reCAPTCHA no formulário de contato.
MARCADORES_CAPTCHA = ["cf-challenge", "challenge-platform", "px-captcha", "g-recaptcha",
                      "hcaptcha", "attention required", "verify you are human",
                      "access denied", "are you a robot", "captcha"]


def _parece_captcha(html):
    baixo = html.lower()
    if not any(m in baixo for m in MARCADORES_CAPTCHA):
        return None
    if len(texto_visivel(html)) < 1500:
        return next(m for m in MARCADORES_CAPTCHA if m in baixo)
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


def fetch(url_info):
    """
    Baixa até MAX_PAGINAS páginas do site.
    Entrada: o dict de normalize_url (ou uma URL em texto).
    Saída: {ok, status, motivo, paginas: [{url, html, status_http}], limitacoes}
    Nunca lança exceção: erros viram ok=False com status e motivo.
    """
    if isinstance(url_info, str):
        url_info = normalize_url(url_info)
    saida = {"ok": False, "status": "", "motivo": "", "paginas": [], "limitacoes": []}
    try:
        home = baixar_pagina(url_info["url_normalizada"])
    except ErroColeta as e:
        # Se a home falhou por HTTPS, não tentamos "dar um jeito": registramos.
        saida.update(status=e.status, motivo=e.motivo)
        return saida
    saida["paginas"].append(home)

    produto, institucional = escolher_paginas_extras(home["html"], home["url"], url_info["dominio"])
    # Se a planilha já apontava para uma página interna, ela ocupa o lugar da de produto.
    if url_info.get("pagina_interna"):
        produto = url_info["pagina_interna"]
    for extra in (produto, institucional):
        if len(saida["paginas"]) >= MAX_PAGINAS or not extra:
            continue
        if any(p["url"] == extra for p in saida["paginas"]):
            continue
        time.sleep(0.5)  # ritmo educado com o site
        try:
            saida["paginas"].append(baixar_pagina(extra))
        except ErroColeta as e:
            saida["limitacoes"].append(f"Página extra não coletada ({extra}): {e.motivo}")

    saida["ok"] = True
    saida["status"] = "ok"
    return saida


# ---------------------------------------------------------------------------
# 3. Texto limpo
# ---------------------------------------------------------------------------

def texto_visivel(html):
    """Todo o texto visível da página (sem scripts/estilos), espaços normalizados."""
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript", "svg", "template", "iframe", "head"]):
        tag.decompose()
    return re.sub(r"\s+", " ", soup.get_text(" ")).strip()


def texto_limpo(html, limite=LIMITE_TEXTO_IA):
    """
    Texto para a IA, no máximo `limite` caracteres.
    Se passar do limite, guarda o começo (vitrine) e o fim (rodapé com CNPJ
    e políticas), porque o rodapé costuma ter as informações de identificação.
    """
    texto = texto_visivel(html)
    if len(texto) <= limite:
        return texto
    fim = limite // 4
    return texto[: limite - fim - 7] + " [...] " + texto[-fim:]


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
    """'1.234,56' -> 1234.56"""
    try:
        return float(valor.replace(".", "").replace(",", "."))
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

    # Links: WhatsApp, redes, políticas, checkout de terceiros
    redes, politicas = {}, {}
    whatsapp = None
    checkout_terceiro = None
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        h = href.lower()
        rotulo = (a.get_text(" ", strip=True) + " " + h).lower()
        if whatsapp is None and ("wa.me/" in h or "api.whatsapp.com" in h or "whatsapp://" in h or "web.whatsapp.com" in h):
            whatsapp = evidencia(url, f"link de WhatsApp: {href}")
        for rede in ("instagram", "facebook", "tiktok", "youtube", "pinterest", "linkedin", "twitter", "x.com"):
            if rede not in redes and re.search(rf"(^|//|\.){re.escape(rede)}(\.com)?/", h):
                redes[rede.replace(".com", "")] = evidencia(url, f"link: {href}")
        for chave, padrao in {"troca": r"troca|devolu", "privacidade": r"privacidade|lgpd",
                              "entrega": r"entrega|frete|envio", "termos": r"termos"}.items():
            if chave not in politicas and re.search(padrao, rotulo):
                politicas[chave] = evidencia(url, f"link '{a.get_text(' ', strip=True)[:60]}': {href}")
        if checkout_terceiro is None and re.search(r"pay\.hotmart|kiwify|eduzz|monetizze|mercadopago\.com\.br/checkout|pagseguro\.uol|pag\.ae|link\.mercadopago", h):
            checkout_terceiro = evidencia(url, f"link de checkout de terceiro: {href}")
    if whatsapp:
        add("whatsapp", True, whatsapp)
    if redes:
        add("redes_sociais", sorted(redes), list(redes.values()))
    if politicas:
        add("politicas", {k: True for k in politicas}, list(politicas.values()))
    if checkout_terceiro:
        add("checkout_terceiro", True, checkout_terceiro)

    # Preços (R$ 1.234,56): mínimo, mediana, máximo
    precos, ev_precos = [], []
    for m in re.finditer(r"R\$\s?(\d{1,3}(?:\.\d{3})*(?:,\d{2})?|\d+(?:,\d{2})?)", texto):
        v = _numero_br(m.group(1))
        if v and 0.5 <= v <= 1_000_000:
            precos.append(v)
            if len(ev_precos) < 3:
                ev_precos.append(evidencia(url, _trecho_em(texto, m.start(), m.end(), 30)))
    if precos:
        add("precos", {"min": min(precos), "mediana": round(statistics.median(precos), 2),
                       "max": max(precos), "qtd": len(precos)}, ev_precos)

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
            elif isinstance(v_atual, list):
                atual["valor"] = sorted(set(v_atual) | set(v_novo))
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "politicas":
                atual["valor"] = {**v_atual, **v_novo}
                atual["evidencias"] += sinal["evidencias"]
            elif nome == "parcelamento_max" and v_novo > v_atual:
                final[nome] = {"valor": v_novo, "evidencias": list(sinal["evidencias"])}
            elif nome == "precos":
                atual["valor"] = {"min": min(v_atual["min"], v_novo["min"]),
                                  "max": max(v_atual["max"], v_novo["max"]),
                                  "mediana": v_atual["mediana"],
                                  "qtd": v_atual["qtd"] + v_novo["qtd"]}
            elif nome == "tamanho_catalogo":
                # declarado vence "mínimo por links"; entre iguais, o maior
                if (v_novo["tipo"] == "declarado" and v_atual["tipo"] != "declarado") or (
                        v_novo["tipo"] == v_atual["tipo"] and v_novo["valor"] > v_atual["valor"]):
                    final[nome] = {"valor": v_novo, "evidencias": list(sinal["evidencias"])}
            elif nome == "https":
                atual["valor"] = v_atual and v_novo
            atual = final[nome]
            atual["evidencias"] = atual["evidencias"][:3]
    return final
