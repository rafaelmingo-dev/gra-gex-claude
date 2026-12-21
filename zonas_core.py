# -*- coding: utf-8 -*-
"""Zonas de interesse V5 (itens 2 e 3).

Item 2 — Clusters: agrupa, por lado, todos os níveis estruturais já calculados
(bandas GARCH Mensal/Semestral/Anual, Call/Put W1–W3 de cada janela e Gamma Flip)
que ficam a no máximo `tolerancia_pct` (normalizada pelo Spot GEX, mesma régua da
Confluência %) uns dos outros. Uma zona só é "de confluência" quando contém ao
menos uma banda GARCH e uma Wall do MESMO lado (Call × superior, Put × inferior).

Item 3 — Leitura operacional: ordena pela distância do Preço atual até a zona,
mostra a largura da zona em % e em ATR, e um risco/retorno geométrico:
  entrada = borda da zona mais próxima do preço (ou o próprio preço, se dentro);
  stop    = borda oposta da zona ± `stop_atr_mult` × ATR;
  alvo    = centro da zona de confluência mais próxima do lado oposto ao preço.

Sem score composto e sem sinal de compra/venda. Parâmetros são políticas
ajustáveis na interface, não estimativas estatísticas. Nenhum nível é criado:
se faltar dado, o campo fica NaN/N/D.
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

# Mesmo limiar visual "⭐ CONF <1%" já usado no Radar W1 da V4.
TOLERANCIA_PADRAO_PCT = 1.0
# Folga do stop além da borda da zona, em múltiplos do ATR.
STOP_ATR_MULT_PADRAO = 0.5


def _num(x: Any) -> float:
    try:
        v = float(x)
        return v if math.isfinite(v) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def _agrupar_lado(niveis: list[dict], flips: list[dict], spot: float, tolerancia_pct: float, lado: str) -> list[dict]:
    """Agrupa níveis ordenados: uma zona nunca excede `tolerancia_pct` do Spot GEX de largura.

    Algoritmo determinístico: percorre níveis em ordem crescente; o nível entra na
    zona aberta se (nível − mínimo da zona) / Spot × 100 ≤ tolerância; senão abre
    nova zona. Gamma Flip não abre zona: entra apenas em zona existente compatível
    com a mesma regra de largura.
    """
    limite = tolerancia_pct / 100.0 * spot
    ordenados = sorted(niveis, key=lambda n: (n["nivel"], n["rotulo"]))
    grupos: list[list[dict]] = []
    for n in ordenados:
        if grupos and n["nivel"] - grupos[-1][0]["nivel"] <= limite + 1e-12:
            grupos[-1].append(n)
        else:
            grupos.append([n])

    zonas = []
    for g in grupos:
        tem_garch = any(x["tipo"] == "GARCH" for x in g)
        tem_wall = any(x["tipo"] == "WALL" for x in g)
        if not (tem_garch and tem_wall):
            continue
        membros = list(g)
        lo = min(x["nivel"] for x in membros)
        hi = max(x["nivel"] for x in membros)
        for f in flips:
            if max(hi, f["nivel"]) - min(lo, f["nivel"]) <= limite + 1e-12:
                membros.append(f)
                lo, hi = min(lo, f["nivel"]), max(hi, f["nivel"])
        zonas.append({"lado_estrutura": lado, "membros": membros, "inferior": lo, "superior": hi})
    return zonas


def construir_zonas_ativo(ativo_resultado: dict[str, Any], tolerancia_pct: float = TOLERANCIA_PADRAO_PCT) -> list[dict[str, Any]]:
    """Zonas estruturais (independentes do preço) de um ativo."""
    spot = _num(ativo_resultado.get("Spot GEX"))
    if not (math.isfinite(spot) and spot > 0) or not (math.isfinite(tolerancia_pct) and tolerancia_pct > 0):
        return []
    niveis = [n for n in (ativo_resultado.get("niveis") or []) if math.isfinite(_num(n.get("nivel"))) and _num(n.get("nivel")) > 0]
    flips = [n for n in niveis if n["tipo"] == "FLIP"]
    zonas = []
    for lado in ("inferior", "superior"):
        candidatos = [n for n in niveis if n["lado"] == lado and n["tipo"] in ("GARCH", "WALL")]
        zonas.extend(_agrupar_lado(candidatos, flips, spot, tolerancia_pct, lado))

    saida = []
    for z in zonas:
        m = z["membros"]
        garch_m = [x for x in m if x["tipo"] == "GARCH"]
        walls_m = [x for x in m if x["tipo"] == "WALL"]
        flips_m = [x for x in m if x["tipo"] == "FLIP"]
        periodos_garch = sorted({x["periodo"] for x in garch_m})
        periodos_gex = sorted({x["periodo"] for x in walls_m})
        largura = z["superior"] - z["inferior"]
        saida.append({
            "Ativo": ativo_resultado.get("Ativo"),
            "Lado da estrutura": "Put × bandas inferiores" if z["lado_estrutura"] == "inferior" else "Call × bandas superiores",
            "lado_estrutura": z["lado_estrutura"],
            "Zona inferior": float(z["inferior"]),
            "Zona superior": float(z["superior"]),
            "Centro da zona": float((z["inferior"] + z["superior"]) / 2.0),
            "Largura zona R$": float(largura),
            "Largura zona % Spot": float(largura / spot * 100.0),
            "Fontes": len(m),
            "Bandas GARCH": len(garch_m),
            "Períodos GARCH distintos": len(periodos_garch),
            "Walls": len(walls_m),
            "Janelas GEX distintas": len(periodos_gex),
            "Tem W1": any(x.get("rank") == 1 for x in walls_m),
            "Tem Gamma Flip": bool(flips_m),
            "Componentes": " + ".join(x["rotulo"] for x in sorted(m, key=lambda y: y["nivel"])),
            "Spot GEX": spot,
            "Tolerância %": float(tolerancia_pct),
        })
    return saida


def _alvo_oposto(zona: dict, zonas: list[dict], preco: float) -> tuple[float, str]:
    """Centro da zona de confluência mais próxima do outro lado do preço."""
    if zona["Zona superior"] < preco or (zona["Zona inferior"] <= preco <= zona["Zona superior"] and zona["lado_estrutura"] == "inferior"):
        candidatas = [z for z in zonas if z is not zona and z["Zona inferior"] > preco]
        if not candidatas:
            return float("nan"), "Sem zona de confluência acima do preço"
        alvo = min(candidatas, key=lambda z: z["Zona inferior"])
    else:
        candidatas = [z for z in zonas if z is not zona and z["Zona superior"] < preco]
        if not candidatas:
            return float("nan"), "Sem zona de confluência abaixo do preço"
        alvo = max(candidatas, key=lambda z: z["Zona superior"])
    return alvo["Centro da zona"], alvo["Componentes"]


def avaliar_zonas_preco(zonas: list[dict], preco_atual: Any, atr: Any, stop_atr_mult: float = STOP_ATR_MULT_PADRAO) -> list[dict]:
    """Acrescenta métricas que dependem do Preço atual e do ATR (item 3)."""
    preco = _num(preco_atual)
    atr = _num(atr)
    saida = []
    for z in zonas:
        r = dict(z)
        lo, hi, centro = z["Zona inferior"], z["Zona superior"], z["Centro da zona"]
        r["ATR"] = atr
        r["Largura zona em ATR"] = (hi - lo) / atr if math.isfinite(atr) and atr > 0 else float("nan")
        r["Preço atual"] = preco
        for k in ("Papel da zona", "Dist Preço→Zona R$", "Dist Preço→Zona %", "Dist Preço→Zona em ATR",
                  "Entrada ref.", "Stop ref.", "Alvo ref.", "Alvo (zona oposta)", "Risco R$", "Retorno R$", "Retorno/Risco"):
            r[k] = float("nan") if k not in ("Papel da zona", "Alvo (zona oposta)") else "N/D"
        if not (math.isfinite(preco) and preco > 0):
            saida.append(r)
            continue

        if lo <= preco <= hi:
            dist = 0.0
            papel = "PREÇO DENTRO DA ZONA"
            entrada = preco
            compra = z["lado_estrutura"] == "inferior"
        elif hi < preco:
            dist = preco - hi
            papel = "SUPORTE (zona abaixo do preço)"
            entrada = hi
            compra = True
        else:
            dist = lo - preco
            papel = "RESISTÊNCIA (zona acima do preço)"
            entrada = lo
            compra = False

        r["Papel da zona"] = papel
        r["Dist Preço→Zona R$"] = float(dist)
        r["Dist Preço→Zona %"] = float(dist / preco * 100.0)
        r["Dist Preço→Zona em ATR"] = float(dist / atr) if math.isfinite(atr) and atr > 0 else float("nan")
        r["Entrada ref."] = float(entrada)

        if math.isfinite(atr) and atr > 0 and math.isfinite(stop_atr_mult) and stop_atr_mult >= 0:
            stop = lo - stop_atr_mult * atr if compra else hi + stop_atr_mult * atr
            r["Stop ref."] = float(stop)
            risco = (entrada - stop) if compra else (stop - entrada)
            r["Risco R$"] = float(risco)
        alvo, nome_alvo = _alvo_oposto(z, zonas, preco)
        r["Alvo (zona oposta)"] = nome_alvo
        if math.isfinite(alvo):
            r["Alvo ref."] = float(alvo)
            retorno = (alvo - entrada) if compra else (entrada - alvo)
            r["Retorno R$"] = float(retorno)
            risco = r["Risco R$"]
            if math.isfinite(risco) and risco > 0 and retorno > 0:
                r["Retorno/Risco"] = float(retorno / risco)
        saida.append(r)
    return saida


def dataframe_zonas(resultados: dict[str, dict[str, Any]], tolerancia_pct: float = TOLERANCIA_PADRAO_PCT,
                    stop_atr_mult: float = STOP_ATR_MULT_PADRAO) -> pd.DataFrame:
    """Tabela de zonas de todos os ativos, ordenada pela distância do preço (item 3)."""
    linhas = []
    for res in resultados.values():
        zonas = construir_zonas_ativo(res, tolerancia_pct)
        atr = (res.get("atr") or {}).get("atr", float("nan"))
        linhas.extend(avaliar_zonas_preco(zonas, res.get("Preço atual"), atr, stop_atr_mult))
    df = pd.DataFrame(linhas)
    if df.empty:
        return df
    df = df.drop(columns=["lado_estrutura"], errors="ignore")
    df = df.sort_values(
        ["Dist Preço→Zona %", "Fontes", "Ativo", "Zona inferior"],
        ascending=[True, False, True, True],
        na_position="last",
    ).reset_index(drop=True)
    return df
