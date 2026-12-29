# -*- coding: utf-8 -*-
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

import garch_core as garch
import gex_core as gex

# ======================================================================================
# GARCH × GEX — NÚCLEO DO PAINEL V5
# ======================================================================================
# V5.5 (alteração solicitada): janelas MÓVEIS a partir da data-base do GEX.
#   Mensal    = data-base até +1 mês   (banda GARCH e vencimentos GEX)
#   Semestral = data-base até +6 meses
#   Anual     = data-base até +12 meses (GEX limitado a MAX_DIAS_ATE_VENCIMENTO;
#               cobertura parcial sinalizada)
# A banda é centrada no fechamento da data-base, com o GARCH ajustado até ela.
#
# Regras preservadas da V3/V4:
# Principal   = somente W1
# Secundária  = somente W2/W3
# Confluência inferior = Put W1/W2/W3 × bandas inferiores (-1,5σ / -2σ)
# Confluência superior = Call W1/W2/W3 × bandas superiores (+1,5σ / +2σ)
# Combinações cruzadas Call×banda inferior e Put×banda superior são inválidas.
# Confluência % = |Wall − Banda| / Spot GEX × 100.
# Sem score composto. Sem sinal de compra/venda.
# ======================================================================================

BANDAS_COMPARADAS = [
    ("-2σ", "menos_2"),
    ("-1,5σ", "menos_15"),
    ("+1,5σ", "mais_15"),
    ("+2σ", "mais_2"),
]

BANDAS_INFERIORES = (
    ("-1,5σ", "menos_15"),
    ("-2σ", "menos_2"),
)

BANDAS_SUPERIORES = (
    ("+1,5σ", "mais_15"),
    ("+2σ", "mais_2"),
)

BLOCOS_CONFLUENCIA = [
    {"bloco": "Mensal × GEX 1 mês", "garch_periodo": "MENSAL", "gex_horizonte": "Vencimentos da data-base até +1 mês", "curto": "1M"},
    {"bloco": "Semestral × GEX 6 meses", "garch_periodo": "SEMESTRAL", "gex_horizonte": "Vencimentos da data-base até +6 meses", "curto": "6M"},
    {"bloco": "Anual × GEX 12 meses", "garch_periodo": "ANUAL", "gex_horizonte": "Vencimentos da data-base até +12 meses", "curto": "12M"},
]
NOMES_BLOCOS = tuple(b["bloco"] for b in BLOCOS_CONFLUENCIA)

INCLUIR_BTC_ANUAL = True


def validar_configuracao() -> None:
    esperado = [
        ("Mensal × GEX 1 mês", "MENSAL"),
        ("Semestral × GEX 6 meses", "SEMESTRAL"),
        ("Anual × GEX 12 meses", "ANUAL"),
    ]
    atual = [(b["bloco"], b["garch_periodo"]) for b in BLOCOS_CONFLUENCIA]
    if atual != esperado:
        raise RuntimeError("Configuração GARCH × GEX foi alterada indevidamente.")

    if BANDAS_INFERIORES != (
        ("-1,5σ", "menos_15"),
        ("-2σ", "menos_2"),
    ):
        raise RuntimeError("Bandas inferiores direcionais foram alteradas indevidamente.")

    if BANDAS_SUPERIORES != (
        ("+1,5σ", "mais_15"),
        ("+2σ", "mais_2"),
    ):
        raise RuntimeError("Bandas superiores direcionais foram alteradas indevidamente.")


validar_configuracao()


def janela_gex_periodo(garch_periodo: str, gex_reference_date: Any, garch_data_reference: Any = None) -> dict[str, Any]:
    """V5.5 — janela MÓVEL: da data-base do GEX até data-base + 1, 6 ou 12 meses.

    Mesmas datas da banda GARCH móvel (garch.fim_horizonte_movel). O fim é limitado
    ao horizonte máximo da base GEX; se o horizonte passar dele, cobertura_parcial=True.
    `garch_data_reference` fica só por compatibilidade de assinatura.
    """
    ref = pd.Timestamp(gex_reference_date).normalize()
    fim_periodo = garch.fim_horizonte_movel(garch_periodo, ref)
    limite_base = ref + pd.Timedelta(days=int(gex.MAX_DIAS_ATE_VENCIMENTO))
    venc_inicio = ref + pd.Timedelta(days=1)
    venc_fim = min(fim_periodo, limite_base)
    return {
        "periodo": str(garch_periodo).upper(),
        "periodo_inicio": ref,
        "periodo_fim": fim_periodo,
        "gex_data_base": ref,
        "vencimento_inicial": venc_inicio,
        "vencimento_final": venc_fim,
        "limite_base_gex": limite_base,
        "cobertura_parcial": bool(fim_periodo > limite_base),
        "janela_vazia": bool(venc_fim < venc_inicio),
    }


def numero_seguro(valor: Any) -> float:
    try:
        x = float(valor)
        return x if np.isfinite(x) else np.nan
    except Exception:
        return np.nan


def lista_walls(metrics: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Lê Call/Put W1/W2/W3 sem reclassificar o ranking do GEX."""
    if metrics is None:
        return []
    saida: list[dict[str, Any]] = []
    for lado, chave in [("Call", "call_walls"), ("Put", "put_walls")]:
        for wall in metrics.get(chave, []) or []:
            strike = numero_seguro(wall.get("strike"))
            if not np.isfinite(strike):
                continue
            rank = int(wall.get("rank", 9))
            if rank not in (1, 2, 3):
                continue
            saida.append(
                {
                    "lado": lado,
                    "rank": rank,
                    "rotulo": f"{lado} W{rank}",
                    "strike": strike,
                    "gamma_1pct": numero_seguro(wall.get("gamma_1pct")),
                    "share_pct": numero_seguro(wall.get("share_pct")),
                    "dist_spot_pct": numero_seguro(wall.get("distance_pct")),
                }
            )
    return saida


def tolerancia_call_put_v3() -> float:
    valor = getattr(gex, "CONFLUENCIA_WALL_ATOL", None)
    if valor is None:
        raise RuntimeError("CONFLUENCIA_WALL_ATOL não está disponível no motor GEX.")
    return float(valor)


CONFLUENCIA_CALL_PUT_ATOL_V3 = tolerancia_call_put_v3()


def copiar_dados_wall_v3(wall):
    if wall is None:
        return None
    return {
        "lado": str(wall["lado"]),
        "rank": int(wall["rank"]),
        "rotulo": str(wall["rotulo"]),
        "strike": numero_seguro(wall["strike"]),
        "gamma_1pct": numero_seguro(wall["gamma_1pct"]),
        "share_pct": numero_seguro(wall["share_pct"]),
        "dist_spot_pct": numero_seguro(wall["dist_spot_pct"]),
    }


def construir_regiao_single_v3(wall, camada):
    w = copiar_dados_wall_v3(wall)
    if w is None or not np.isfinite(w["strike"]):
        return None
    lado = w["lado"]
    return {
        "Camada": camada,
        "Wall/Região GEX": w["rotulo"],
        "Rank Wall": int(w["rank"]),
        "Call/Put compartilhado": False,
        "Nível Wall/Região": w["strike"],
        "Call Wall": w["rotulo"] if lado == "Call" else "—",
        "Put Wall": w["rotulo"] if lado == "Put" else "—",
        "Nível Call": w["strike"] if lado == "Call" else np.nan,
        "Nível Put": w["strike"] if lado == "Put" else np.nan,
        "Gross Gamma Call": w["gamma_1pct"] if lado == "Call" else np.nan,
        "Gross Gamma Put": w["gamma_1pct"] if lado == "Put" else np.nan,
        "Participação Call %": w["share_pct"] if lado == "Call" else np.nan,
        "Participação Put %": w["share_pct"] if lado == "Put" else np.nan,
        "Gross Gamma Wall": w["gamma_1pct"],
        "Participação Wall %": w["share_pct"],
        "Distância Wall ao Spot %": w["dist_spot_pct"],
    }


def construir_regiao_call_put_v3(call_wall, put_wall, camada):
    call = copiar_dados_wall_v3(call_wall)
    put = copiar_dados_wall_v3(put_wall)
    if call is None or put is None:
        return None
    if call["lado"] != "Call" or put["lado"] != "Put":
        raise RuntimeError("Pareamento Call/Put inválido na V3.")
    if int(call["rank"]) != int(put["rank"]):
        raise RuntimeError("A V3 só agrupa Call/Put do mesmo rank.")
    if not (
        np.isfinite(call["strike"])
        and np.isfinite(put["strike"])
        and np.isclose(
            call["strike"],
            put["strike"],
            atol=CONFLUENCIA_CALL_PUT_ATOL_V3,
            rtol=0.0,
        )
    ):
        return None
    rank = int(call["rank"])
    nivel = float((call["strike"] + put["strike"]) / 2.0)
    return {
        "Camada": camada,
        "Wall/Região GEX": f"Call/Put W{rank}",
        "Rank Wall": rank,
        "Call/Put compartilhado": True,
        "Nível Wall/Região": nivel,
        "Call Wall": call["rotulo"],
        "Put Wall": put["rotulo"],
        "Nível Call": call["strike"],
        "Nível Put": put["strike"],
        "Gross Gamma Call": call["gamma_1pct"],
        "Gross Gamma Put": put["gamma_1pct"],
        "Participação Call %": call["share_pct"],
        "Participação Put %": put["share_pct"],
        "Gross Gamma Wall": np.nan,
        "Participação Wall %": np.nan,
        "Distância Wall ao Spot %": np.nan,
    }


def construir_regioes_gex_v3(metrics, ranks, camada):
    if metrics is None:
        return []
    ranks = {int(r) for r in ranks}
    walls = [
        copiar_dados_wall_v3(w)
        for w in lista_walls(metrics)
        if int(w["rank"]) in ranks
    ]
    walls = [w for w in walls if w is not None]
    regioes = []

    for rank in sorted(ranks):
        calls = [w for w in walls if w["lado"] == "Call" and int(w["rank"]) == rank]
        puts = [w for w in walls if w["lado"] == "Put" and int(w["rank"]) == rank]
        call = calls[0] if calls else None
        put = puts[0] if puts else None

        compartilhada = None
        if call is not None and put is not None:
            compartilhada = construir_regiao_call_put_v3(call, put, camada)

        if compartilhada is not None:
            regioes.append(compartilhada)
        else:
            if call is not None:
                reg = construir_regiao_single_v3(call, camada)
                if reg is not None:
                    regioes.append(reg)
            if put is not None:
                reg = construir_regiao_single_v3(put, camada)
                if reg is not None:
                    regioes.append(reg)

    return regioes


def construir_regioes_direcionais_v3(metrics, ranks, camada):
    """Constrói uma região por Wall, mantendo Call e Put separadas.

    A função original construir_regioes_gex_v3() continua intacta para
    preservar a lógica histórica de Call/Put compartilhada. Porém a nova
    regra de confluência é direcional, então a seleção precisa tratar cada
    lado separadamente:
    - Put -> bandas inferiores;
    - Call -> bandas superiores.
    """
    if metrics is None:
        return []

    ranks = {int(r) for r in ranks}
    regioes = []

    for wall in lista_walls(metrics):
        if int(wall["rank"]) not in ranks:
            continue

        regiao = construir_regiao_single_v3(wall, camada)
        if regiao is not None:
            regioes.append(regiao)

    def chave(regiao):
        rank = int(regiao.get("Rank Wall", 9))
        nome = str(regiao.get("Wall/Região GEX", ""))
        lado_ordem = 0 if nome.startswith("Put ") else 1
        return rank, lado_ordem, nome

    return sorted(regioes, key=chave)


def bandas_direcionais_para_regiao_v3(regiao):
    """Retorna somente as bandas permitidas para o lado da Wall."""
    nome = str(regiao.get("Wall/Região GEX", "") or "")

    if nome.startswith("Put "):
        return BANDAS_INFERIORES

    if nome.startswith("Call "):
        return BANDAS_SUPERIORES

    return ()


def metricas_zona_v3(preco_atual, banda, nivel_gex, spot_gex):
    """Mede a posição do preço atual em relação à zona Banda GARCH ↔ Wall GEX.

    Regras preservadas:
    - a zona continua sendo [min(banda, wall), max(banda, wall)];
    - a largura percentual da zona continua normalizada pelo Spot GEX, como antes;
    - somente as métricas de POSIÇÃO/DISTÂNCIA DO PREÇO passam a usar o Preço atual
      independente, conforme definido para esta versão.
    """
    preco_atual = numero_seguro(preco_atual)
    banda = numero_seguro(banda)
    nivel_gex = numero_seguro(nivel_gex)
    spot_gex = numero_seguro(spot_gex)

    vazio = {
        "Zona inferior": np.nan,
        "Zona superior": np.nan,
        "Centro da zona": np.nan,
        "Largura zona R$": np.nan,
        "Largura zona %": np.nan,
        "Preço atual dentro da zona": False,
        "Dist Preço→Zona R$": np.nan,
        "Dist Preço→Zona %": np.nan,
        "Dist Preço→Centro R$": np.nan,
        "Dist Preço→Centro %": np.nan,
        "Dist Preço→Centro % assinada": np.nan,
        "Posição da zona vs Preço": "SEM DADOS",
    }

    if not (np.isfinite(banda) and np.isfinite(nivel_gex)):
        return vazio

    inferior = float(min(banda, nivel_gex))
    superior = float(max(banda, nivel_gex))
    centro = float((inferior + superior) / 2.0)
    largura = float(superior - inferior)

    largura_pct = (
        float(largura / spot_gex * 100.0)
        if np.isfinite(spot_gex) and spot_gex > 0
        else np.nan
    )

    if not np.isfinite(preco_atual) or preco_atual <= 0:
        vazio.update(
            {
                "Zona inferior": inferior,
                "Zona superior": superior,
                "Centro da zona": centro,
                "Largura zona R$": largura,
                "Largura zona %": largura_pct,
            }
        )
        return vazio

    if inferior <= preco_atual <= superior:
        dentro, dist_zona, posicao = True, 0.0, "PREÇO ATUAL DENTRO DA ZONA"
    elif preco_atual < inferior:
        dentro, dist_zona, posicao = (
            False,
            float(inferior - preco_atual),
            "ZONA ACIMA DO PREÇO ATUAL",
        )
    else:
        dentro, dist_zona, posicao = (
            False,
            float(preco_atual - superior),
            "ZONA ABAIXO DO PREÇO ATUAL",
        )

    dist_centro_assinada = float((centro / preco_atual - 1.0) * 100.0)

    return {
        "Zona inferior": inferior,
        "Zona superior": superior,
        "Centro da zona": centro,
        "Largura zona R$": largura,
        "Largura zona %": largura_pct,
        "Preço atual dentro da zona": dentro,
        "Dist Preço→Zona R$": dist_zona,
        "Dist Preço→Zona %": float(dist_zona / preco_atual * 100.0),
        "Dist Preço→Centro R$": float(abs(centro - preco_atual)),
        "Dist Preço→Centro %": float(abs(dist_centro_assinada)),
        "Dist Preço→Centro % assinada": dist_centro_assinada,
        "Posição da zona vs Preço": posicao,
    }


def comparar_bandas_regioes_v3(
    ativo,
    bloco,
    bandas,
    metrics,
    preco_garch,
    preco_atual,
    fonte_preco_atual,
    momento_preco_atual,
    camada,
    ranks,
):
    """Compara somente os pareamentos direcionais válidos.

    Regras:
    - Put W1/W2/W3 compara somente com -1,5σ e -2σ;
    - Call W1/W2/W3 compara somente com +1,5σ e +2σ;
    - Principal continua somente W1;
    - Secundária continua somente W2/W3;
    - Confluência % continua |Wall-Banda| / Spot GEX × 100;
    - Distância do mercado à zona continua usando somente o Preço atual.
    """
    if bandas is None or metrics is None or metrics.get("quality", {}).get("eligible") is False:
        return [], []

    spot = numero_seguro(metrics.get("spot"))
    if not np.isfinite(spot) or spot <= 0:
        return [], []

    preco_atual = numero_seguro(preco_atual)
    quality = metrics.get("quality") or {}
    quality_score = numero_seguro(quality.get("score"))
    quality_label = str(quality.get("label", "N/D"))

    regioes = construir_regioes_direcionais_v3(
        metrics,
        ranks=ranks,
        camada=camada,
    )
    registros_regiao, comparacoes = [], []

    for regiao in regioes:
        base_regiao = {
            "Ativo": ativo,
            "Bloco": bloco["bloco"],
            "GARCH período": bloco["garch_periodo"],
            "GEX horizonte": bloco["gex_horizonte"],
            "Preço atual": preco_atual,
            "Fonte preço atual": fonte_preco_atual,
            "Momento preço atual": momento_preco_atual,
            "Preço GARCH": numero_seguro(preco_garch),
            "Spot GEX": spot,
            "Camada": camada,
            **regiao,
            "Qualidade GEX": quality_score,
            "Classe qualidade": quality_label,
            "Séries GEX": int(metrics.get("series_count", 0)),
            "Vencimentos GEX": int(metrics.get("expiry_count", 0)),
        }
        registros_regiao.append(base_regiao)
        nivel_gex = numero_seguro(regiao["Nível Wall/Região"])

        bandas_validas = bandas_direcionais_para_regiao_v3(regiao)

        for banda_rotulo, banda_chave in bandas_validas:
            banda_nivel = numero_seguro(bandas.get(banda_chave))
            if not (np.isfinite(banda_nivel) and np.isfinite(nivel_gex)):
                continue

            diferenca_reais = float(abs(nivel_gex - banda_nivel))

            # REGRA V3 PRESERVADA: a proximidade estrutural Banda↔Wall continua
            # normalizada pelo Spot GEX. O Preço atual NÃO entra nesta fórmula.
            diferenca_pct = float(diferenca_reais / spot * 100.0)

            zona = metricas_zona_v3(
                preco_atual,
                banda_nivel,
                nivel_gex,
                spot,
            )

            comparacoes.append(
                {
                    **base_regiao,
                    "Banda GARCH": banda_rotulo,
                    "Nível banda": banda_nivel,
                    "Diferença Wall↔Banda R$": diferenca_reais,
                    "Diferença Wall↔Banda %": diferenca_pct,
                    **zona,
                }
            )

    return registros_regiao, comparacoes


def melhor_comparacao_v3(comparacoes):
    validas = [
        c for c in comparacoes
        if np.isfinite(numero_seguro(c.get("Diferença Wall↔Banda %")))
    ]
    if not validas:
        return None

    def chave(c):
        return (
            numero_seguro(c["Diferença Wall↔Banda %"]),
            int(c.get("Rank Wall", 9)),
            0 if bool(c.get("Call/Put compartilhado", False)) else 1,
            str(c.get("Wall/Região GEX", "")),
            str(c.get("Banda GARCH", "")),
        )
    return sorted(validas, key=chave)[0]


def resultado_anual_garch(preco, bandas):
    """Replica a leitura do GARCH Radar atual para o período ANUAL."""
    preco = numero_seguro(preco)
    if bandas is None or not np.isfinite(preco) or preco <= 0:
        return None
    try:
        status, proxima, distancia, prioridade = garch.analisar_status(preco, bandas)
    except Exception:
        return None
    mapa = {"+2σ": "mais_2", "+1,5σ": "mais_15", "-1,5σ": "menos_15", "-2σ": "menos_2"}
    chave = mapa.get(proxima)
    nivel = numero_seguro(bandas.get(chave)) if chave else np.nan
    return {
        "rotulo": proxima,
        "nivel": nivel,
        "dist_pct": numero_seguro(distancia),
        "status": status,
        "prioridade": prioridade,
    }


ATR_PERIODOS = 14


def calcular_atr(historico: pd.DataFrame, periodos: int = ATR_PERIODOS) -> dict[str, Any]:
    """ATR simples (média aritmética do True Range) dos últimos `periodos` pregões.

    True Range = max(High−Low, |High−Close anterior|, |Low−Close anterior|),
    calculado sobre o OHLC diário já validado (pregões completos, sem lacunas).
    Exige periodos+1 observações; caso contrário retorna NaN (nada é estimado).
    """
    vazio = {"atr": np.nan, "atr_periodos": int(periodos), "atr_data": None, "atr_metodo": "SMA do True Range"}
    if not isinstance(historico, pd.DataFrame) or len(historico) < periodos + 1:
        return vazio
    try:
        high = pd.to_numeric(historico["High"], errors="coerce")
        low = pd.to_numeric(historico["Low"], errors="coerce")
        close = pd.to_numeric(historico["Close"], errors="coerce")
    except KeyError:
        return vazio
    prev = close.shift(1)
    tr = pd.concat([(high - low), (high - prev).abs(), (low - prev).abs()], axis=1).max(axis=1, skipna=False)
    # V5.8: True Range que usaria o fechamento de antes de uma sessão ausente é descartado.
    if "_retorno_valido" in historico.columns:
        tr = tr.loc[historico["_retorno_valido"].astype(bool).to_numpy()]
    ultimos = tr.iloc[-periodos:]
    if len(ultimos) < periodos or not np.all(np.isfinite(ultimos.to_numpy(dtype=float))):
        return vazio
    atr = float(ultimos.mean())
    if not np.isfinite(atr) or atr <= 0:
        return vazio
    return {"atr": atr, "atr_periodos": int(periodos), "atr_data": str(pd.Timestamp(historico.index[-1]).date()), "atr_metodo": "SMA do True Range"}


def calcular_garch_ativo(ativo: str, data_referencia: pd.Timestamp | None = None, origem: Any = None) -> dict[str, Any]:
    """Executa o motor GARCH (bandas móveis V5.5) para um ativo, sem Streamlit.

    origem = data-base das bandas (para ativos B3, a data-base do GEX). Sem origem:
    último pregão concluído (B3) ou o dia anterior em UTC (cripto).
    """
    if data_referencia is None:
        data_referencia = garch.agora_local().normalize()
    if origem is None:
        if garch.eh_cripto(ativo):
            origem = pd.Timestamp.now(tz="UTC").tz_localize(None).normalize() - pd.Timedelta(days=1)
        else:
            from validation_core import completed_session
            origem = completed_session()
    historico = garch.baixar_historico_diario(ativo)
    preco_atual, intervalo, momento = garch.baixar_preco_mais_recente(ativo, historico)

    ajustes_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
    bandas_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
    bandas: dict[str, Any] = {}
    erros: dict[str, Any] = {}

    for periodo in (("ANUAL",) if garch.eh_cripto(ativo) else ("MENSAL", "SEMESTRAL", "ANUAL")):
        try:
            bandas[periodo] = garch.calcular_bandas_moveis(
                ativo,
                historico,
                periodo,
                origem,
                ajustes_cache,
                bandas_cache,
            )
            erros[periodo] = None
        except Exception as exc:
            bandas[periodo] = None
            erros[periodo] = f"{type(exc).__name__}: {exc}"

    return {
        "ok": any(b is not None for b in bandas.values()),
        "historico": {"fonte":"Yahoo Finance OHLC diário", "observacoes":len(historico), "inicio":str(historico.index[0]), "fim":str(historico.index[-1]), "qualidade":dict(historico.attrs.get("qualidade_historico", {})), "sha256_hash_pandas":__import__("hashlib").sha256(pd.util.hash_pandas_object(historico,index=True).to_numpy().tobytes()).hexdigest()} if isinstance(historico,pd.DataFrame) and not historico.empty else {},
        "atr": calcular_atr(historico),
        "preco": float(preco_atual),
        "intervalo": intervalo,
        "momento": momento,
        "bandas": bandas,
        "erros": erros,
    }


def linha_vazia(ativo, bloco, camada):
    return {
        "Ativo": ativo,
        "Bloco": bloco["bloco"],
        "GARCH período": bloco["garch_periodo"],
        "GEX horizonte": bloco["gex_horizonte"],
        "Camada": camada,
    }


def _campos_janela(janela: dict[str, Any]) -> dict[str, Any]:
    return {
        "GEX vencimento inicial": pd.Timestamp(janela["vencimento_inicial"]).date().isoformat(),
        "GEX vencimento final": pd.Timestamp(janela["vencimento_final"]).date().isoformat(),
        "GEX cobertura parcial do período": bool(janela["cobertura_parcial"]),
    }


def niveis_estruturais_ativo(ativo_resultado: dict[str, Any]) -> list[dict[str, Any]]:
    """Lista todos os níveis estruturais válidos do ativo (insumo das zonas, item 2).

    Somente dados já calculados: 4 bandas GARCH de cada período com banda válida,
    Call/Put W1–W3 e Gamma Flip de cada bloco com GEX elegível. Nenhum nível é criado.
    """
    niveis: list[dict[str, Any]] = []
    # Janelas GEX idênticas (ex.: em dezembro, mês/semestre/ano terminam em 31/12)
    # são a MESMA cadeia de opções: suas Walls/Flip entram uma única vez.
    grupos_janela: dict[Any, list[str]] = {}
    primeiro_da_janela: dict[str, bool] = {}
    for bloco_cfg in BLOCOS_CONFLUENCIA:
        j = ((ativo_resultado.get("blocos") or {}).get(bloco_cfg["bloco"]) or {}).get("janela") or {}
        chave = (str(j.get("vencimento_inicial")), str(j.get("vencimento_final"))) if j else bloco_cfg["bloco"]
        primeiro_da_janela[bloco_cfg["bloco"]] = chave not in grupos_janela
        grupos_janela.setdefault(chave, []).append(bloco_cfg["curto"])
    rotulo_janela = {}
    for bloco_cfg in BLOCOS_CONFLUENCIA:
        j = ((ativo_resultado.get("blocos") or {}).get(bloco_cfg["bloco"]) or {}).get("janela") or {}
        chave = (str(j.get("vencimento_inicial")), str(j.get("vencimento_final"))) if j else bloco_cfg["bloco"]
        rotulo_janela[bloco_cfg["bloco"]] = "=".join(grupos_janela[chave])

    for bloco_cfg in BLOCOS_CONFLUENCIA:
        nome = bloco_cfg["bloco"]
        curto = rotulo_janela[nome]
        periodo = bloco_cfg["garch_periodo"]
        bloco = (ativo_resultado.get("blocos") or {}).get(nome) or {}
        bandas = bloco.get("bandas")
        if bandas:
            for rotulo, chave in BANDAS_COMPARADAS:
                nivel = numero_seguro(bandas.get(chave))
                if np.isfinite(nivel) and nivel > 0:
                    niveis.append({
                        "tipo": "GARCH",
                        "lado": "superior" if rotulo.startswith("+") else "inferior",
                        "rotulo": f"GARCH {periodo.capitalize()} {rotulo}",
                        "periodo": periodo,
                        "bloco": nome,
                        "rank": None,
                        "nivel": float(nivel),
                        "sigma_periodo": numero_seguro(bandas.get("sigma")),
                    })
        metrics = bloco.get("metrics")
        if metrics and (metrics.get("quality") or {}).get("eligible") is True and primeiro_da_janela[nome]:
            for wall in lista_walls(metrics):
                niveis.append({
                    "tipo": "WALL",
                    "lado": "superior" if wall["lado"] == "Call" else "inferior",
                    "rotulo": f"{wall['rotulo']} ({curto})",
                    "periodo": curto,
                    "bloco": nome,
                    "rank": int(wall["rank"]),
                    "nivel": float(wall["strike"]),
                    "share_pct": wall.get("share_pct"),
                })
            flip = numero_seguro(metrics.get("gamma_flip"))
            if np.isfinite(flip) and flip > 0:
                niveis.append({
                    "tipo": "FLIP",
                    "lado": "neutro",
                    "rotulo": f"Gamma Flip ({curto})",
                    "periodo": curto,
                    "bloco": nome,
                    "rank": None,
                    "nivel": float(flip),
                })
    return niveis


def calcular_confluencia_ativo(
    ativo: str,
    garch_resultado: dict[str, Any],
    gex_reference_date: pd.Timestamp,
    preco_atual: float = np.nan,
    fonte_preco_atual: str | None = None,
    momento_preco_atual: Any = pd.NaT,
    garch_data_reference: Any = None,
) -> dict[str, Any]:
    """Calcula a V5 de um único ativo B3.

    Três referências de preço ficam deliberadamente separadas:
    - Preço atual: cotação independente usada somente para distância/posição da zona;
    - Preço GARCH: cotação usada pela leitura do motor GARCH;
    - Spot GEX: referência interna da base GEX e denominador da confluência estrutural.
    """
    if garch_data_reference is None:
        garch_data_reference = garch.agora_local().normalize()
    preco_garch = numero_seguro(garch_resultado.get("preco"))
    preco_atual = numero_seguro(preco_atual)

    retorno = {
        "Ativo": ativo,
        "Empresa": garch.ATIVOS[ativo]["nome"],
        "Setor": garch.ATIVOS[ativo]["setor"],
        "Preço atual": preco_atual,
        "Fonte preço atual": fonte_preco_atual or "N/D",
        "Momento preço atual": momento_preco_atual,
        "Preço GARCH": preco_garch,
        "Fonte preço GARCH": garch_resultado.get("intervalo"),
        "Momento preço GARCH": garch_resultado.get("momento", pd.NaT),
        "Data efetiva GEX": pd.Timestamp(gex_reference_date).normalize(),
        "blocos": {},
    }

    janelas = {
        b["bloco"]: janela_gex_periodo(b["garch_periodo"], gex_reference_date, garch_data_reference)
        for b in BLOCOS_CONFLUENCIA
    }
    metricas_bloco = {}
    for b in BLOCOS_CONFLUENCIA:
        j = janelas[b["bloco"]]
        if j["janela_vazia"]:
            metricas_bloco[b["bloco"]] = None
            continue
        _, metricas_bloco[b["bloco"]] = gex.get_metrics_window(
            ativo, b["bloco"], j["vencimento_inicial"], j["vencimento_final"]
        )

    spot_ref = np.nan
    for b in BLOCOS_CONFLUENCIA:
        m = metricas_bloco.get(b["bloco"])
        if m is not None and np.isfinite(numero_seguro(m.get("spot"))):
            spot_ref = numero_seguro(m.get("spot"))
            break

    retorno["Spot GEX"] = spot_ref
    retorno["Preço GARCH × Spot GEX · Dif %"] = (
        float((preco_garch / spot_ref - 1.0) * 100.0)
        if np.isfinite(preco_garch) and np.isfinite(spot_ref) and spot_ref > 0
        else np.nan
    )

    for bloco in BLOCOS_CONFLUENCIA:
        bandas = garch_resultado.get("bandas", {}).get(bloco["garch_periodo"])
        metrics = metricas_bloco.get(bloco["bloco"])
        janela = janelas[bloco["bloco"]]
        campos = _campos_janela(janela)

        regs_p, comps_p = comparar_bandas_regioes_v3(
            ativo, bloco, bandas, metrics, preco_garch, preco_atual,
            fonte_preco_atual, momento_preco_atual, "PRINCIPAL W1", {1},
        )
        regs_s, comps_s = comparar_bandas_regioes_v3(
            ativo, bloco, bandas, metrics, preco_garch, preco_atual,
            fonte_preco_atual, momento_preco_atual, "SECUNDÁRIA W2/W3", {2, 3},
        )
        for item in regs_p + comps_p + regs_s + comps_s:
            item.update(campos)

        if janela["janela_vazia"]:
            motivo_gex = "Sem vencimentos de opções dentro do período (janela vazia)."
        elif metrics is None:
            motivo_gex = "Nenhuma série com IV/Gamma válidos vence dentro do período."
        elif (metrics.get("quality") or {}).get("eligible") is not True:
            motivo_gex = "Cobertura de OI abaixo do mínimo ou sem OI informado na janela."
        else:
            motivo_gex = None

        retorno["blocos"][bloco["bloco"]] = {
            "config": bloco,
            "janela": janela,
            "motivo_gex_indisponivel": motivo_gex,
            "bandas": bandas,
            "metrics": metrics,
            "regioes_principal": regs_p,
            "regioes_secundaria": regs_s,
            "comparacoes_principal": comps_p,
            "comparacoes_secundaria": comps_s,
            "principal": melhor_comparacao_v3(comps_p),
            "secundaria": melhor_comparacao_v3(comps_s),
        }

    retorno["historico_garch"] = garch_resultado.get("historico", {})
    retorno["atr"] = garch_resultado.get("atr") or {"atr": np.nan}
    retorno["bandas_garch"] = garch_resultado.get("bandas", {})
    retorno["erros_garch"] = garch_resultado.get("erros", {})
    retorno["anual"] = resultado_anual_garch(
        preco_garch,
        garch_resultado.get("bandas", {}).get("ANUAL"),
    )
    retorno["niveis"] = niveis_estruturais_ativo(retorno)
    return retorno


def formatar_par(item) -> str:
    if not item:
        return "SEM DADOS"
    return f"{item['Banda GARCH']} × {item['Wall/Região GEX']}"


def linha_radar(ativo_resultado: dict[str, Any]) -> dict[str, Any]:
    """Linha compacta para a tabela principal do Streamlit."""
    row = {
        "Ativo": ativo_resultado["Ativo"],
        "Empresa": ativo_resultado["Empresa"],
        "Preço atual": ativo_resultado.get("Preço atual", np.nan),
        "Preço GARCH": ativo_resultado.get("Preço GARCH", np.nan),
        "Spot GEX": ativo_resultado.get("Spot GEX", np.nan),
    }

    mapa = [(b["curto"], b["bloco"]) for b in BLOCOS_CONFLUENCIA]

    for curto, nome in mapa:
        bloco = ativo_resultado["blocos"].get(nome, {})
        p = bloco.get("principal")
        s = bloco.get("secundaria")

        row[f"{curto} · Principal"] = formatar_par(p)
        row[f"{curto} · Confluência %"] = (
            numero_seguro(p.get("Diferença Wall↔Banda %")) if p else np.nan
        )
        row[f"{curto} · Dist Preço→Zona %"] = (
            numero_seguro(p.get("Dist Preço→Zona %")) if p else np.nan
        )
        row[f"{curto} · Qualidade"] = (
            str(p.get("Classe qualidade", "N/D")) if p else "N/D"
        )
        row[f"{curto} · Secundária"] = formatar_par(s)
        row[f"{curto} · Sec %"] = (
            numero_seguro(s.get("Diferença Wall↔Banda %")) if s else np.nan
        )

    anual = ativo_resultado.get("anual")
    row["Anual · Banda"] = anual["rotulo"] if anual else "SEM DADOS"
    row["Anual · Dist %"] = anual["dist_pct"] if anual else np.nan
    row["Anual · Status"] = anual["status"] if anual else "SEM DADOS"

    # Apenas ordenação relativa do painel: menor principal disponível.
    principais = [row.get(f"{b['curto']} · Confluência %") for b in BLOCOS_CONFLUENCIA]
    principais = [x for x in principais if np.isfinite(numero_seguro(x))]
    row["_ordem_principal"] = min(principais) if principais else np.nan
    return row


def dataframe_radar(resultados: dict[str, dict[str, Any]]) -> pd.DataFrame:
    rows = [linha_radar(r) for r in resultados.values()]
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(["_ordem_principal", "Ativo"], na_position="last").reset_index(drop=True)
    return df


def dataframe_detalhes(resultados: dict[str, dict[str, Any]], camada: str) -> pd.DataFrame:
    rows = []
    chave = "principal" if camada == "PRINCIPAL W1" else "secundaria"
    for ativo_res in resultados.values():
        for nome, bloco in ativo_res["blocos"].items():
            item = bloco.get(chave)
            if item:
                rows.append(item)
            else:
                rows.append(
                    {
                        "Ativo": ativo_res["Ativo"],
                        "Bloco": nome,
                        "Camada": camada,
                    }
                )
    df = pd.DataFrame(rows)
    if not df.empty and "Diferença Wall↔Banda %" in df.columns:
        df = df.sort_values(
            ["Diferença Wall↔Banda %", "Ativo", "Bloco"],
            na_position="last",
        ).reset_index(drop=True)
    return df


def dataframe_todas_comparacoes(resultados: dict[str, dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for ativo_res in resultados.values():
        for bloco in ativo_res["blocos"].values():
            rows.extend(bloco.get("comparacoes_principal", []))
            rows.extend(bloco.get("comparacoes_secundaria", []))
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values(
            ["Camada", "Diferença Wall↔Banda %", "Rank Wall", "Ativo", "Bloco"],
            na_position="last",
        ).reset_index(drop=True)
    return df


def atualizar_preco_resultado(resultado, quote):
    """Update only independent quote and derived zone metrics, preserving structural values."""
    preco = numero_seguro(quote.get('preco'))
    fonte = quote.get('fonte') or 'N/D'
    momento = quote.get('momento', pd.NaT)
    fields = {'Preço atual': preco, 'Fonte preço atual': fonte, 'Momento preço atual': momento}
    resultado.update(fields)
    for bloco in resultado.get('blocos', {}).values():
        for suffix in ('principal','secundaria'):
            for regiao in bloco.get('regioes_'+suffix, []):
                regiao.update(fields)
            comps = bloco.get('comparacoes_'+suffix, [])
            for item in comps:
                item.update(fields)
                item.update(metricas_zona_v3(preco, item['Nível banda'], item['Nível Wall/Região'], item['Spot GEX']))
            bloco[suffix] = melhor_comparacao_v3(comps)
    return resultado
