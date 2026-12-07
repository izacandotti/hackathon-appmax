"""
Contrato de integração do Raio-X 360.

Este arquivo é o "acordo" entre os três integrantes:
- Integrante 1 (scraper.py) e Integrante 2 (analyzer.py, scoring.py) precisam,
  juntos, devolver um dicionário com exatamente estes campos.
- Hiel (app.py, batch.py) usa estes campos para mostrar na tela e gerar o CSV.

Enquanto os módulos reais não ficam prontos, `analyze_url_stub` devolve um
exemplo fixo. Assim a interface e o lote podem ser feitos desde já.

Regra de ouro: dado que não foi encontrado = "desconhecido". Nunca inventar.
"""

from datetime import datetime, timezone

# Status possíveis de uma linha. Use sempre um destes textos.
STATUS_OK = "ok"
STATUS_FORA_DO_AR = "fora_do_ar"        # timeout, DNS, erro 5xx
STATUS_REDE_SOCIAL = "rede_social"      # instagram.com/..., facebook.com/...
STATUS_DUPLICADO = "duplicado"          # mesmo domínio já analisado em outra linha
STATUS_BLOQUEADO = "bloqueado"          # site recusou acesso (403, captcha)
STATUS_INVALIDA = "invalida"            # texto que não é URL
STATUS_ERRO_ANALISE = "erro_analise"    # falha inesperada no nosso código

STATUS_VALIDOS = {
    STATUS_OK, STATUS_FORA_DO_AR, STATUS_REDE_SOCIAL, STATUS_DUPLICADO,
    STATUS_BLOQUEADO, STATUS_INVALIDA, STATUS_ERRO_ANALISE,
}

DESCONHECIDO = "desconhecido"

# Campos obrigatórios do resultado (ordem = ordem das colunas no CSV final).
CAMPOS = [
    "id", "url_original", "url_normalizada", "status", "motivo_erro",
    "segmento", "potencial", "risco", "cobertura", "confianca",
    "nivel_risco",            # ok | revisao_humana | bloqueado
    "politica_achados",       # "id: frase | id: frase"
    "politica_evidencias",    # "trecho (url) | trecho (url)"
    "politica_cobertura",     # dict: fontes verificadas (home, menu, sitemap com N URLs)
    "squad", "justificativa_squad",
    "produtos_ordenados",     # lista: [{"produto", "pontos", "sinais"}]
    "pontos_suporte",         # lista: [{"ponto", "tipo": "fato|hipotese", "evidencia"}]
    "alertas",                # lista: [{"alerta", "fonte", "url", "trecho"}]
    "reputacao",              # dict ou "desconhecido"
    "evidencias",             # lista: [{"fonte", "url", "trecho", "data"}]
    "limitacoes",             # lista de textos
    "posicao_fila",           # preenchida pelo batch, depois de ordenar todos
    "versao_prompt", "data_analise",
]


def resultado_vazio(id_linha, url_original):
    """Cria um resultado com todos os campos, já marcados como desconhecidos."""
    r = {campo: DESCONHECIDO for campo in CAMPOS}
    r.update({
        "id": id_linha,
        "url_original": url_original,
        "motivo_erro": "",
        "politica_achados": "",
        "politica_evidencias": "",
        "politica_cobertura": {},
        "produtos_ordenados": [],
        "pontos_suporte": [],
        "alertas": [],
        "evidencias": [],
        "limitacoes": [],
        "posicao_fila": None,
        "versao_prompt": "v1",
        "data_analise": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })
    return r


def resultado_erro(id_linha, url_original, status, motivo):
    """Resultado para URL que não dá para analisar: diz o que houve e por quê."""
    assert status in STATUS_VALIDOS and status != STATUS_OK
    r = resultado_vazio(id_linha, url_original)
    r["status"] = status
    r["motivo_erro"] = motivo
    r["limitacoes"] = [f"Não foi possível analisar: {motivo}"]
    return r


def analyze_url_stub(url, id_linha=None):
    """
    Versão FALSA de analyze_url, só para Hiel construir a tela e o lote.
    Os dados abaixo são um exemplo inventado de formato, NÃO uma análise real.
    Trocar pela função real às 11h.
    """
    r = resultado_vazio(id_linha, url)
    r.update({
        "url_normalizada": "lojaexemplo.com.br",
        "status": STATUS_OK,
        "segmento": "Moda feminina (EXEMPLO)",
        "potencial": 72,
        "risco": 18,
        "cobertura": 0.8,
        "confianca": "alta",
        "nivel_risco": "ok",
        "squad": "Growth",
        "justificativa_squad": "Regra 3 (Growth): plataforma Shopify + Pix, cartão e boleto + Instagram linkado. (EXEMPLO)",
        "produtos_ordenados": [
            {"produto": "Recuperação de Pix", "pontos": 4, "sinais": ["aceita_pix", "desconto_pix"]},
            {"produto": "Recuperação de carrinho abandonado", "pontos": 3, "sinais": ["tem_carrinho", "catalogo_grande"]},
        ],
        "pontos_suporte": [
            {"ponto": "Integração Shopify", "tipo": "fato", "evidencia": "cdn.shopify.com no HTML"},
            {"ponto": "Dúvidas sobre troca de tamanho", "tipo": "hipotese", "evidencia": "Política de trocas em 30 dias"},
        ],
        "alertas": [],
        "reputacao": DESCONHECIDO,
        "evidencias": [
            {"fonte": "site", "url": "https://lojaexemplo.com.br", "trecho": "5% de desconto no Pix", "data": r["data_analise"]},
        ],
        "limitacoes": ["Exemplo fixo gerado pelo stub; não é análise real."],
    })
    return r
