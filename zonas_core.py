# -*- coding: utf-8 -*-
"""Zonas de interesse V5 (itens 2 e 3).

Item 2 — Clusters (regra V5.8, do usuário): uma zona junta, por lado e POR PERÍODO,
banda GARCH e Wall do MESMO período — banda Mensal com Wall da janela de 1 mês,
Semestral com 6 meses, Anual com 12 meses — que ficam a no máximo `tolerancia_pct`
(normalizada pelo Spot GEX) uma da outra. Precisa de ao menos uma banda GARCH e uma
Wall do mesmo lado (Call × superior, Put × inferior). Uma Wall de janela compartilhada
(ex.: "6M=12M", mesmos vencimentos por causa do limite de 180 dias) vale para os dois
períodos. Gamma Flip da mesma janela entra só em zona já existente.

Status pelo preço (regra do usuário, simétrica): no lado Put, oportunidade é o preço
romper para BAIXO da zona (passar da Put Wall e da banda inferior do mesmo período);
no lado Call, é o preço romper para CIMA da zona (passar da Call Wall e da banda
superior do mesmo período).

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


PERIODOS_ZONA = (("MENSAL", "1M", "1 mês"), ("SEMESTRAL", "6M", "6 meses"), ("ANUAL", "12M", "12 meses"))
_CURTO_PARA_PERIODO = {c: p for p, c, _ in PERIODOS_ZONA}
ROTULO_PERIODO = {p: r for p, _, r in PERIODOS_ZONA}


def _periodos_do_nivel(n: dict) -> set[str]:
    """Períodos GARCH a que um nível pertence. Wall/Flip: janelas do rótulo curto ("6M=12M")."""
    per = str(n.get("periodo") or "")
    if per.upper() in ROTULO_PERIODO:
        return {per.upper()}
    return {_CURTO_PARA_PERIODO[c] for c in per.split("=") if c in _CURTO_PARA_PERIODO}


def construir_zonas_ativo(ativo_resultado: dict[str, Any], tolerancia_pct: float = TOLERANCIA_PADRAO_PCT) -> list[dict[str, Any]]:
    """Zonas estruturais (independentes do preço) de um ativo, uma lista por período."""
    spot = _num(ativo_resultado.get("Spot GEX"))
    if not (math.isfinite(spot) and spot > 0) or not (math.isfinite(tolerancia_pct) and tolerancia_pct > 0):
        return []
    niveis = [n for n in (ativo_resultado.get("niveis") or []) if math.isfinite(_num(n.get("nivel"))) and _num(n.get("nivel")) > 0]
    zonas = []
    for periodo, _curto, _rot in PERIODOS_ZONA:
        do_periodo = [n for n in niveis if periodo in _periodos_do_nivel(n)]
        flips = [n for n in do_periodo if n["tipo"] == "FLIP"]
        for lado in ("inferior", "superior"):
            candidatos = [n for n in do_periodo if n["lado"] == lado and n["tipo"] in ("GARCH", "WALL")]
            for z in _agrupar_lado(candidatos, flips, spot, tolerancia_pct, lado):
                z["periodo"] = periodo
                zonas.append(z)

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
            "Período": ROTULO_PERIODO[z["periodo"]],
            "periodo_garch": z["periodo"],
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

        put = z["lado_estrutura"] == "inferior"
        rompeu = False
        if lo <= preco <= hi:
            dist = 0.0
            papel = "NA ZONA"
            entrada = preco
            compra = put
        elif put and preco > hi:
            dist = preco - hi
            papel = "AGUARDANDO (zona Put abaixo do preço)"
            entrada = hi
            compra = True
        elif put:
            # Regra do usuário: preço rompeu para baixo a Put Wall e a banda inferior do período.
            dist = lo - preco
            papel = "OPORTUNIDADE (preço rompeu a zona Put para baixo)"
            entrada = float("nan")
            compra = True
            rompeu = True
        elif preco < lo:
            dist = lo - preco
            papel = "AGUARDANDO (zona Call acima do preço)"
            entrada = lo
            compra = False
        else:
            # Regra do usuário (espelho do lado Put): preço rompeu para cima a Call Wall e a banda superior.
            dist = preco - hi
            papel = "OPORTUNIDADE (preço rompeu a zona Call para cima)"
            entrada = float("nan")
            compra = False
            rompeu = True

        r["Papel da zona"] = papel
        r["Prioridade"] = 0 if papel.startswith("OPORTUNIDADE") else (1 if papel == "NA ZONA" else 2)
        r["Dist Preço→Zona R$"] = float(dist)
        r["Dist Preço→Zona %"] = float(dist / preco * 100.0)
        r["Dist Preço→Zona em ATR"] = float(dist / atr) if math.isfinite(atr) and atr > 0 else float("nan")
        r["Entrada ref."] = float(entrada)
        if rompeu:
            # Preço já passou da zona: entrada/stop/alvo geométricos não se aplicam.
            r["Alvo (zona oposta)"] = "Preço já passou da zona: entrada/stop/alvo não se aplicam"
            saida.append(r)
            continue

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
    df = df.drop(columns=["lado_estrutura", "periodo_garch"], errors="ignore")
    if "Prioridade" not in df.columns:
        df["Prioridade"] = 3
    df["Prioridade"] = pd.to_numeric(df["Prioridade"], errors="coerce").fillna(3)
    # Oportunidades primeiro, depois preço na zona, depois as demais pela distância.
    df = df.sort_values(
        ["Prioridade", "Dist Preço→Zona %", "Fontes", "Ativo", "Zona inferior"],
        ascending=[True, True, False, True, True],
        na_position="last",
    ).reset_index(drop=True)
    return df
