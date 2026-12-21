"""Testes V5 (itens 1–3). Somente entradas matemáticas e documentos de protocolo
artificiais explicitamente isolados. Nada aqui é dado de mercado nem alimenta o painel."""
import json
import math

import numpy as np
import pandas as pd
import pytest

import backtest_core as bt
import cache_manager as cm
import confluence_core as core
import gex_core as gex
import zonas_core as zonas


# ---------------------------------------------------------------- item 1: janelas
@pytest.mark.parametrize(
    "periodo,ref,data_ref,inicio,fim,parcial",
    [
        ("MENSAL", "2026-12-17", "2026-12-21", "2026-12-18", "2026-12-31", False),
        ("SEMESTRAL", "2026-12-17", "2026-12-21", "2026-12-18", "2026-12-31", False),
        ("ANUAL", "2026-12-17", "2026-12-21", "2026-12-18", "2026-12-31", False),
        # Base GEX do mês anterior: vencimentos anteriores ao início do período não entram.
        ("MENSAL", "2026-12-30", "2027-01-04", "2027-01-01", "2027-01-31", False),
        # Semestre termina antes do limite ref+180 dias.
        ("SEMESTRAL", "2027-01-05", "2027-01-06", "2027-01-06", "2027-06-30", False),
        # Ano termina depois do limite da base: cobertura parcial, fim = ref + 180 dias.
        ("ANUAL", "2027-01-05", "2027-01-06", "2027-01-06", "2027-07-04", True),
        # 2º semestre a partir de julho: 31/12 fica além de ref+180.
        ("SEMESTRAL", "2027-07-01", "2027-07-02", "2027-07-02", "2027-12-28", True),
    ],
)
def test_janela_periodo(periodo, ref, data_ref, inicio, fim, parcial):
    j = core.janela_gex_periodo(periodo, pd.Timestamp(ref), pd.Timestamp(data_ref))
    assert j["vencimento_inicial"] == pd.Timestamp(inicio)
    assert j["vencimento_final"] == pd.Timestamp(fim)
    assert j["cobertura_parcial"] is parcial
    assert j["janela_vazia"] is False


def test_janela_vazia():
    # Base GEX no último dia do período: não há vencimento futuro dentro do mês.
    j = core.janela_gex_periodo("MENSAL", pd.Timestamp("2026-12-31"), pd.Timestamp("2026-12-31"))
    assert j["janela_vazia"] is True


def test_blocos_v5():
    assert [b["garch_periodo"] for b in core.BLOCOS_CONFLUENCIA] == ["MENSAL", "SEMESTRAL", "ANUAL"]
    assert set(core.NOMES_BLOCOS) == cm.BLOCOS_ESPERADOS


def _fixture_frame(tmp_path):
    """Documentos de protocolo artificiais (mesmo formato do teste de ingestão V4)."""
    ins = tmp_path / "IN.xml"; pr = tmp_path / "PR.xml"; pe = tmp_path / "PE.txt"

    def instrument(i, t, body):
        return f"<Instrm><FinInstrmId><OthrId><Id>{i}</Id></OthrId></FinInstrmId><TckrSymb>{t}</TckrSymb>{body}</Instrm>"

    def opt(i, t, side, k, venc):
        return instrument(i, t, f"<OptnOnEqtsInf><UndrlygInstrmId><OthrId><Id>1</Id></OthrId></UndrlygInstrmId><OptnTp>{side}</OptnTp><OptnStyle>EURO</OptnStyle><ExrcPric>{k}</ExrcPric><XprtnDt>{venc}</XprtnDt><AllcnRndLot>100</AllcnRndLot><PricFctr>1</PricFctr><TradgCcy>BRL</TradgCcy></OptnOnEqtsInf>")

    ins.write_text('<Root xmlns="urn:bvmf.100.02.xsd">'
                   + instrument(1, "ZZZZ3", "<PricFctr>1</PricFctr><TradgCcy>BRL</TradgCcy>")
                   + opt(2, "ZZZZA100", "CALL", 100, "2027-01-15") + opt(3, "ZZZZM100", "PUTT", 100, "2027-01-15")
                   + opt(4, "ZZZZB100", "CALL", 100, "2027-02-19") + opt(5, "ZZZZN100", "PUTT", 100, "2027-02-19")
                   + "</Root>")

    def report(i, s, oi, p):
        return f"<PricRpt><TradDt><Dt>2026-12-17</Dt></TradDt><FinInstrmId><OthrId><Id>{i}</Id></OthrId></FinInstrmId><TckrSymb>{s}</TckrSymb><OpnIntrst>{oi}</OpnIntrst><BestBidPric>{p*.99}</BestBidPric><BestAskPric>{p*1.01}</BestAskPric><LastPric>{p}</LastPric><TradAvrgPric>{p}</TradAvrgPric><TradQty>2</TradQty><FinInstrmQty>10</FinInstrmQty><NtlFinVol>{p*10}</NtlFinVol></PricRpt>"

    pr.write_text('<Root xmlns="urn:bvmf.217.01.xsd">' + report(1, "ZZZZ3", 0, 100)
                  + report(2, "ZZZZA100", 100, 4) + report(3, "ZZZZM100", 100, 4)
                  + report(4, "ZZZZB100", 50, 6) + report(5, "ZZZZN100", 50, 6) + "</Root>")
    pe.write_text("symbol;type;style;date;strike;premium;iv\n"
                  "ZZZZA100;CALL;EURO;20270115;100;4;30\nZZZZM100;PUTT;EURO;20270115;100;4;30\n"
                  "ZZZZB100;CALL;EURO;20270219;100;6;30\nZZZZN100;PUTT;EURO;20270219;100;6;30\n")
    _, options = gex.parse_instruments(ins)
    prices = gex.parse_price_report(pr)
    ref = gex.parse_reference_premium(pe)
    return gex.build_market_base(options, prices, ref, pd.Timestamp("2026-12-17"))


def test_oi_por_vencimento_e_janela(tmp_path, monkeypatch):
    frame = _fixture_frame(tmp_path)
    by_mat = frame.attrs["oi_before_filters_by_maturity"]
    assert by_mat == {"ZZZZ3|2027-01-15": 200.0, "ZZZZ3|2027-02-19": 100.0}
    monkeypatch.setattr(gex, "TAXA_LIVRE_RISCO_ANUAL", .1)
    monkeypatch.setattr(gex, "RISK_FREE_RATE", .1)
    result, _ = gex.compute_iv_gamma_gex(frame)
    monkeypatch.setattr(gex, "gex_series", gex.prepare_panel_data(result))
    monkeypatch.setattr(gex, "metadata", {"oi_before_filters_by_maturity": by_mat})
    gex.invalidate_metrics_cache()
    try:
        # Janela de janeiro: só o vencimento 15/01.
        _, m = gex.get_metrics_window("ZZZZ3", "jan", "2027-01-01", "2027-01-31")
        assert m["maturities"] == ["2027-01-15"]
        assert m["open_interest"] == 200
        assert m["quality"]["oi_before_filters"] == 200
        assert m["quality"]["oi_retained_pct"] == pytest.approx(100.0)
        assert m["quality"]["eligible"] is True
        # Janela cumulativa até fevereiro: os dois vencimentos.
        _, m2 = gex.get_metrics_window("ZZZZ3", "fev", "2026-12-18", "2027-02-28")
        assert m2["maturities"] == ["2027-01-15", "2027-02-19"]
        assert m2["open_interest"] == 300 and m2["quality"]["oi_before_filters"] == 300
        # Janela de dezembro: sem vencimentos → sem métricas (nada inventado).
        _, m3 = gex.get_metrics_window("ZZZZ3", "dez", "2026-12-18", "2026-12-31")
        assert m3 is None
        # Sem metadado por vencimento: cobertura não calculável → não elegível.
        monkeypatch.setattr(gex, "metadata", {})
        gex.invalidate_metrics_cache()
        _, m4 = gex.get_metrics_window("ZZZZ3", "jan", "2027-01-01", "2027-01-31")
        assert m4["quality"]["oi_before_filters"] is None and m4["quality"]["eligible"] is False
    finally:
        gex.invalidate_metrics_cache()


def test_confluencia_usa_janela(tmp_path, monkeypatch):
    frame = _fixture_frame(tmp_path)
    monkeypatch.setattr(gex, "TAXA_LIVRE_RISCO_ANUAL", .1)
    monkeypatch.setattr(gex, "RISK_FREE_RATE", .1)
    result, _ = gex.compute_iv_gamma_gex(frame)
    monkeypatch.setattr(gex, "gex_series", gex.prepare_panel_data(result))
    monkeypatch.setattr(gex, "metadata", {"oi_before_filters_by_maturity": frame.attrs["oi_before_filters_by_maturity"]})
    monkeypatch.setitem(core.garch.ATIVOS, "ZZZZ3", {"nome": "teste", "setor": "teste", "mercado": "B3", "moeda": "BRL"})
    gex.invalidate_metrics_cache()
    bandas = {"menos_2": 90.0, "menos_15": 95.0, "mais_15": 105.0, "mais_2": 110.0, "sigma": 0.05,
              "periodo_inicio": pd.Timestamp("2027-01-01"), "periodo_fim": pd.Timestamp("2027-01-31")}
    gd = {"preco": 100.0, "intervalo": "test", "momento": pd.NaT,
          "bandas": {"MENSAL": bandas, "SEMESTRAL": None, "ANUAL": None}, "erros": {}, "atr": {"atr": 2.0}}
    try:
        r = core.calcular_confluencia_ativo("ZZZZ3", gd, pd.Timestamp("2026-12-17"), 100.0, "test", pd.NaT,
                                            garch_data_reference=pd.Timestamp("2027-01-04"))
        mensal = r["blocos"][core.NOMES_BLOCOS[0]]
        assert mensal["metrics"]["maturities"] == ["2027-01-15"]
        assert mensal["janela"]["vencimento_inicial"] == pd.Timestamp("2027-01-01")
        assert mensal["motivo_gex_indisponivel"] is None
        for item in mensal["comparacoes_principal"]:
            assert item["GEX vencimento final"] == "2027-01-31"
        # Semestral 1º/2027 cobre os dois vencimentos (cumulativo).
        semestral = r["blocos"][core.NOMES_BLOCOS[1]]
        assert semestral["metrics"]["maturities"] == ["2027-01-15", "2027-02-19"]
        assert r["atr"]["atr"] == 2.0
        assert any(n["tipo"] == "GARCH" for n in r["niveis"])
    finally:
        gex.invalidate_metrics_cache()


# ---------------------------------------------------------------- ATR
def test_atr_exato():
    idx = pd.date_range("2026-01-01", periods=16, freq="D")
    close = pd.Series(np.arange(100.0, 116.0), index=idx)
    df = pd.DataFrame({"Open": close, "High": close + 1.0, "Low": close - 1.0, "Close": close}, index=idx)
    # TR = max(2, |c+1-(c-1)|=2, |c-1-(c-1)|=0) = 2 em todos os dias com close anterior.
    r = core.calcular_atr(df, 14)
    assert r["atr"] == pytest.approx(2.0) and r["atr_data"] == "2026-01-16"
    # Gap: último dia abre muito acima → TR = High − Close anterior.
    df.loc[idx[-1], ["High", "Low", "Close"]] = [130.0, 125.0, 128.0]
    trs = [2.0] * 13 + [130.0 - 114.0]
    assert core.calcular_atr(df, 14)["atr"] == pytest.approx(sum(trs) / 14)
    assert math.isnan(core.calcular_atr(df.iloc[:14], 14)["atr"])
    assert math.isnan(core.calcular_atr(None, 14)["atr"])


# ---------------------------------------------------------------- item 2: zonas
def _nivel(tipo, lado, rotulo, nivel, periodo="MENSAL", rank=None):
    return {"tipo": tipo, "lado": lado, "rotulo": rotulo, "nivel": nivel, "periodo": periodo, "rank": rank, "bloco": "x"}


def _ativo(niveis, preco=100.0, atr=1.0, spot=100.0):
    return {"Ativo": "TEST", "Spot GEX": spot, "Preço atual": preco, "atr": {"atr": atr}, "niveis": niveis}


def test_zona_exige_garch_e_wall_do_mesmo_lado():
    niveis = [
        _nivel("GARCH", "inferior", "GARCH Mensal -1,5σ", 95.0),
        _nivel("WALL", "inferior", "Put W1 (Mês)", 95.5, rank=1),
        _nivel("GARCH", "superior", "GARCH Mensal +1,5σ", 105.0),
        _nivel("WALL", "inferior", "Put W2 (Mês)", 105.2, rank=2),  # Put perto de banda superior: inválido
        _nivel("GARCH", "superior", "GARCH Semestral +2σ", 120.0, "SEMESTRAL"),  # sem Wall: não é zona
    ]
    z = zonas.construir_zonas_ativo(_ativo(niveis), 1.0)
    assert len(z) == 1
    assert z[0]["Zona inferior"] == 95.0 and z[0]["Zona superior"] == 95.5
    assert z[0]["Fontes"] == 2 and z[0]["Tem W1"] is True


def test_largura_maxima_e_periodos():
    niveis = [
        _nivel("GARCH", "superior", "GARCH Mensal +2σ", 110.0),
        _nivel("WALL", "superior", "Call W1 (Mês)", 110.4, rank=1),
        _nivel("GARCH", "superior", "GARCH Semestral +1,5σ", 110.9, "SEMESTRAL"),
        _nivel("WALL", "superior", "Call W2 (Semestre)", 111.2, "SEMESTRAL", rank=2),  # 1,2% da 1ª: nova zona
        _nivel("GARCH", "superior", "GARCH Anual +1,5σ", 111.5, "ANUAL"),
    ]
    z = zonas.construir_zonas_ativo(_ativo(niveis), 1.0)
    assert len(z) == 2
    a, b = sorted(z, key=lambda x: x["Zona inferior"])
    assert (a["Zona inferior"], a["Zona superior"]) == (110.0, 110.9)
    assert a["Períodos GARCH distintos"] == 2 and a["Largura zona % Spot"] == pytest.approx(0.9)
    assert (b["Zona inferior"], b["Zona superior"]) == (111.2, 111.5)
    for zona in z:
        assert zona["Largura zona % Spot"] <= 1.0 + 1e-9


def test_flip_entra_mas_nao_abre_zona():
    niveis = [
        _nivel("GARCH", "inferior", "GARCH Mensal -2σ", 90.0),
        _nivel("WALL", "inferior", "Put W1 (Mês)", 90.3, rank=1),
        _nivel("FLIP", "neutro", "Gamma Flip (Mês)", 90.6),
        _nivel("FLIP", "neutro", "Gamma Flip (Ano)", 99.0, "ANUAL"),
    ]
    z = zonas.construir_zonas_ativo(_ativo(niveis), 1.0)
    assert len(z) == 1 and z[0]["Tem Gamma Flip"] is True and z[0]["Fontes"] == 3
    assert z[0]["Zona superior"] == 90.6


def test_sem_spot_sem_zona():
    assert zonas.construir_zonas_ativo(_ativo([_nivel("GARCH", "inferior", "g", 90.0)], spot=float("nan"))) == []


# ---------------------------------------------------------------- item 3: preço, ATR, R/R
def _duas_zonas():
    return [
        _nivel("GARCH", "inferior", "GARCH Mensal -1,5σ", 95.0),
        _nivel("WALL", "inferior", "Put W1 (Mês)", 95.5, rank=1),
        _nivel("GARCH", "superior", "GARCH Mensal +1,5σ", 105.0),
        _nivel("WALL", "superior", "Call W1 (Mês)", 105.6, rank=1),
    ]


def test_risco_retorno_suporte_e_resistencia():
    df = zonas.dataframe_zonas({"TEST": _ativo(_duas_zonas(), preco=100.0, atr=1.0)}, 1.0, 0.5)
    assert len(df) == 2
    sup = df[df["Papel da zona"].str.startswith("SUPORTE")].iloc[0]
    res = df[df["Papel da zona"].str.startswith("RESISTÊNCIA")].iloc[0]
    # Suporte 95,0–95,5: entrada 95,5; stop 95,0 − 0,5 = 94,5; alvo = centro da resistência 105,3.
    assert sup["Entrada ref."] == 95.5 and sup["Stop ref."] == pytest.approx(94.5)
    assert sup["Alvo ref."] == pytest.approx(105.3)
    assert sup["Retorno/Risco"] == pytest.approx((105.3 - 95.5) / 1.0)
    assert sup["Dist Preço→Zona %"] == pytest.approx(4.5) and sup["Dist Preço→Zona em ATR"] == pytest.approx(4.5)
    assert sup["Largura zona em ATR"] == pytest.approx(0.5)
    # Resistência 105,0–105,6: entrada 105,0; stop 105,6 + 0,5 = 106,1; alvo = centro do suporte 95,25.
    assert res["Entrada ref."] == 105.0 and res["Stop ref."] == pytest.approx(106.1)
    assert res["Retorno/Risco"] == pytest.approx((105.0 - 95.25) / 1.1)
    # Ordenação pela distância do preço: 105,0 está a 5%, suporte a 4,5%.
    assert df.iloc[0]["Papel da zona"].startswith("SUPORTE")


def test_preco_dentro_e_sem_dados():
    df = zonas.dataframe_zonas({"TEST": _ativo(_duas_zonas(), preco=95.2, atr=1.0)}, 1.0, 0.5)
    dentro = df[df["Papel da zona"] == "PREÇO DENTRO DA ZONA"].iloc[0]
    assert dentro["Dist Preço→Zona %"] == 0 and dentro["Entrada ref."] == 95.2
    # Sem preço válido: nenhuma métrica dependente de preço é preenchida.
    df2 = zonas.dataframe_zonas({"TEST": _ativo(_duas_zonas(), preco=float("nan"), atr=1.0)}, 1.0, 0.5)
    assert df2["Dist Preço→Zona %"].isna().all() and (df2["Papel da zona"] == "N/D").all()
    # Sem ATR: stop e R/R vazios, alvo ainda geométrico.
    df3 = zonas.dataframe_zonas({"TEST": _ativo(_duas_zonas(), preco=100.0, atr=float("nan"))}, 1.0, 0.5)
    assert df3["Stop ref."].isna().all() and df3["Retorno/Risco"].isna().all() and df3["Alvo ref."].notna().all()


def test_sem_zona_oposta():
    niveis = _duas_zonas()[:2]
    df = zonas.dataframe_zonas({"TEST": _ativo(niveis, preco=100.0, atr=1.0)}, 1.0, 0.5)
    assert math.isnan(df.iloc[0]["Alvo ref."]) and df.iloc[0]["Alvo (zona oposta)"].startswith("Sem zona")


# ---------------------------------------------------------------- níveis estruturais
def test_niveis_ignoram_gex_inelegivel():
    m = {"spot": 100, "call_walls": [{"rank": 1, "strike": 105, "gamma_1pct": 1, "share_pct": 10, "distance_pct": 5}],
         "put_walls": [], "gamma_flip": 99.0, "quality": {"eligible": False}}
    b = {"menos_2": 90.0, "menos_15": 95.0, "mais_15": 105.0, "mais_2": 110.0, "sigma": 0.05}
    res = {"blocos": {core.NOMES_BLOCOS[0]: {"bandas": b, "metrics": m}}}
    n = core.niveis_estruturais_ativo(res)
    assert {x["tipo"] for x in n} == {"GARCH"} and len(n) == 4
    m["quality"]["eligible"] = True
    n = core.niveis_estruturais_ativo(res)
    assert sum(x["tipo"] == "WALL" for x in n) == 1 and sum(x["tipo"] == "FLIP" for x in n) == 1


# ---------------------------------------------------------------- cache / backtest
def test_cache_rejeita_blocos_v4(tmp_path):
    item = {"Spot GEX": 100., "Nível Wall/Região": 102., "Nível banda": 103., "Diferença Wall↔Banda %": 1.,
            "Wall/Região GEX": "Call W1", "Banda GARCH": "+1,5σ", "Rank Wall": 1}
    blocks = {n: {"principal": dict(item), "bandas": {"mais_15": 103}, "metrics": {"quality": {"eligible": True}}}
              for n in ("Mensal × 30D", "Semestral × 90D", "Semestral × 180D")}
    p = {"cache_schema": cm.CACHE_SCHEMA, "generated_at": "2026-12-18T14:00:00-03:00", "gex_reference_date": "2026-12-17",
         "garch_data_reference": "2026-12-18", "resultados": {"TEST": {"Ativo": "TEST", "blocos": blocks}}, "core_hashes": cm.hashes()}
    with pytest.raises(ValueError):
        cm.save_cache(p, tmp_path / "x.pkl")


def test_snapshot_usa_fim_da_janela(tmp_path):
    item = {"Zona inferior": 102., "Zona superior": 103., "Wall/Região GEX": "Call W1", "Rank Wall": 1, "Banda GARCH": "+1,5σ",
            "Nível Wall/Região": 102., "Nível banda": 103., "Diferença Wall↔Banda %": 1.}
    blocos = {}
    for cfg in core.BLOCOS_CONFLUENCIA:
        blocos[cfg["bloco"]] = {"config": cfg, "bandas": {"periodo_fim": "2026-12-31"},
                                "janela": {"vencimento_final": "2026-12-18"}, "principal": dict(item), "secundaria": None}
    payload = {"generated_at": "2026-12-17T14:00:00-03:00", "gex_reference_date": "2026-12-16", "garch_data_reference": "2026-12-17",
               "core_hashes": {}, "resultados": {"T": {"Preço atual": 100.0, "Momento preço atual": "2026-12-17 13:55", "blocos": blocos}}}
    path = bt.archive_snapshot(payload, tmp_path)
    rows = json.loads(path.read_text())["rows"]
    assert rows and all(r["until"] == "2026-12-18" for r in rows)


def test_janelas_identicas_nao_duplicam_walls():
    m = {"spot": 100, "call_walls": [{"rank": 1, "strike": 105, "gamma_1pct": 1, "share_pct": 10, "distance_pct": 5}],
         "put_walls": [], "gamma_flip": float("nan"), "quality": {"eligible": True}}
    b = {"menos_2": 90.0, "menos_15": 95.0, "mais_15": 105.0, "mais_2": 110.0, "sigma": 0.05}
    dez = {"vencimento_inicial": pd.Timestamp("2026-12-18"), "vencimento_final": pd.Timestamp("2026-12-31")}
    res = {"blocos": {n: {"bandas": b, "metrics": m, "janela": dict(dez)} for n in core.NOMES_BLOCOS}}
    walls = [x for x in core.niveis_estruturais_ativo(res) if x["tipo"] == "WALL"]
    assert len(walls) == 1 and walls[0]["rotulo"] == "Call W1 (Mês=Semestre=Ano)"
    # Janela anual diferente: passa a contar como segunda fonte.
    res["blocos"][core.NOMES_BLOCOS[2]]["janela"]["vencimento_final"] = pd.Timestamp("2027-06-15")
    walls = [x for x in core.niveis_estruturais_ativo(res) if x["tipo"] == "WALL"]
    assert sorted(w["rotulo"] for w in walls) == ["Call W1 (Ano)", "Call W1 (Mês=Semestre)"]
