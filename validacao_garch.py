# -*- coding: utf-8 -*-
"""Validação histórica das bandas GARCH (V5.9) — treino, validação e teste final.

Usa o histórico real a partir de INICIO_DADOS_PADRAO (2007, escolha do usuário). Para cada
ORIGEM do passado (primeiro pregão de cada mês), reproduz exatamente o que o
painel teria calculado naquele dia, sem olhar o futuro:
  * histórico de HISTORICO_ANOS anos até a origem (mesmo recorte do download ao vivo);
  * mesma validação do histórico (recortar_historico_continuo, até 5 falhas isoladas);
  * mesmo GARCH(2,2), mesmo reajuste de 5 anos, mesma soma de variâncias por pregão
    (garch_core.calcular_bandas_moveis), para 1, 6 e 12 meses.
Depois compara a banda com o fechamento REAL no último pregão do horizonte.

Métricas (só dados reais; nada é estimado onde falta dado):
  * cobertura: % de horizontes em que o fechamento final ficou dentro de ±1,5σ e ±2σ;
    pelo modelo normal: 86,64% e 95,45%;
  * teste de Kupiec (proporção de violações), com origens NÃO sobrepostas (o próximo
    horizonte só começa depois do fim do anterior), porque horizontes sobrepostos não
    são independentes;
  * fator de calibração: medido SÓ no treino (quantil de |ln(P_final/P_base)|/σ) e
    aplicado, sem mudar, na validação e no teste final;
  * rompimento durante o horizonte (mínima abaixo da banda inferior / máxima acima da
    superior), informativo — o modelo projeta o fim do horizonte, não o caminho.

Blocos por data: Treino (origem e fim do horizonte até 31/12 do ano final do treino),
Validação (idem para o ano final da validação), Teste final (origem depois disso).
Horizontes que atravessam a fronteira entre blocos ficam fora das estatísticas do bloco
("Fronteira"), para um bloco não usar dados do seguinte.

Não altera o painel nem o seu cache.
"""
from __future__ import annotations

import math
import time
from typing import Any, Callable

import numpy as np
import pandas as pd
from scipy.stats import chi2, norm

import garch_core as garch
from validation_core import TZ, calendar, completed_session, local_timestamp, recortar_historico_continuo

PERIODOS = (("MENSAL", "1 mês"), ("SEMESTRAL", "6 meses"), ("ANUAL", "12 meses"))
COBERTURA_TEORICA = {"1,5σ": float(2 * norm.cdf(1.5) - 1), "2σ": float(2 * norm.cdf(2.0) - 1)}
NIVEL_KUPIEC = 0.05
# Abaixo disso o teste de Kupiec tem pouco poder: não há veredito.
MIN_INDEPENDENTES = 20
INICIO_DADOS_PADRAO = 2007
FIM_TREINO_PADRAO = 2014
FIM_VALIDACAO_PADRAO = 2020


# ------------------------------------------------------------------ dados
def baixar_historico_completo(codigo: str, tentativas: int = 3) -> pd.DataFrame:
    """Histórico diário máximo do Yahoo (mesmas colunas e ajustes do download ao vivo).

    A validação do histórico é feita depois, janela por janela, como o painel faria
    em cada data. Aqui só se padroniza índice e colunas.
    """
    import yfinance as yf

    ticker = garch.ticker_yahoo(codigo)
    erros = []
    for n in range(1, tentativas + 1):
        try:
            df = yf.download(ticker, period="max", interval="1d", auto_adjust=False, actions=True,
                             progress=False, threads=False, timeout=30)
            return padronizar_historico(df, codigo)
        except Exception as exc:  # noqa: BLE001 — registrado e repetido
            erros.append(f"{n}/{tentativas}: {type(exc).__name__}: {exc}")
            time.sleep(1.5)
    raise ValueError(f"Yahoo Finance não retornou histórico máximo para {ticker}: " + " | ".join(erros))


def padronizar_historico(df: pd.DataFrame, codigo: str) -> pd.DataFrame:
    df = garch.achatar_colunas(df)
    if df is None or df.empty:
        raise ValueError("histórico vazio")
    obrig = ["Open", "High", "Low", "Close", "Adj Close"]
    faltam = [c for c in obrig if c not in df.columns]
    if faltam:
        raise ValueError(f"colunas ausentes {faltam}")
    cols = obrig + [c for c in ("Stock Splits", "Dividends", "Capital Gains") if c in df.columns]
    df = df[cols].copy()
    idx = pd.to_datetime(df.index)
    try:
        idx = idx.tz_localize(None)
    except TypeError:
        pass
    df.index = idx
    df = df.sort_index()
    if not garch.eh_cripto(codigo):
        df = df.loc[df.index.normalize() <= completed_session()]
    return df


def recortar_inicio(historico: pd.DataFrame, ano_inicio: int) -> pd.DataFrame:
    """Usa só dados a partir de 1º de janeiro do ano escolhido (nada é preenchido)."""
    return historico.loc[historico.index >= pd.Timestamp(f"{int(ano_inicio)}-01-01")]


def primeira_origem_possivel(historico: pd.DataFrame) -> pd.Timestamp | None:
    """Primeira data com o mínimo de observações que o GARCH exige antes dela."""
    if len(historico) < garch.MIN_OBSERVACOES + 1:
        return None
    return pd.Timestamp(historico.index[garch.MIN_OBSERVACOES]).normalize()


def origens_mensais(historico: pd.DataFrame, inicio: Any = None, fim: Any = None) -> list[pd.Timestamp]:
    """Primeiro pregão B3 de cada mês que existe no histórico (nada é preenchido)."""
    cal = calendar()
    sess = pd.DatetimeIndex(cal.sessions)
    sess = sess.tz_localize(None) if sess.tz is not None else sess
    if inicio is not None:
        sess = sess[sess >= pd.Timestamp(inicio)]
    if fim is not None:
        sess = sess[sess <= pd.Timestamp(fim)]
    presentes = set(pd.DatetimeIndex(historico.index.normalize()))
    primeiros = pd.Series(sess, index=sess).groupby([sess.year, sess.month]).first()
    return [pd.Timestamp(d) for d in primeiros if pd.Timestamp(d) in presentes]


def _ultima_sessao_ate(data: pd.Timestamp) -> pd.Timestamp:
    s = calendar().date_to_session(pd.Timestamp(data).normalize(), direction="previous")
    return pd.Timestamp(s).tz_localize(None) if pd.Timestamp(s).tzinfo else pd.Timestamp(s)


# ------------------------------------------------------------------ avaliação
def avaliar_origem(codigo: str, historico: pd.DataFrame, origem: pd.Timestamp,
                   ajustes_cache: dict, bandas_cache: dict) -> list[dict[str, Any]]:
    """Bandas que o painel teria publicado na origem e o que aconteceu depois."""
    origem = pd.Timestamp(origem).normalize()
    inicio = origem - pd.DateOffset(years=garch.HISTORICO_ANOS)
    janela = historico.loc[(historico.index.normalize() > inicio) & (historico.index.normalize() <= origem)]
    agora = local_timestamp(origem + pd.Timedelta(hours=20))  # depois do fechamento da origem
    limpo, qualidade = recortar_historico_continuo(janela, crypto=garch.eh_cripto(codigo), now=agora)
    if len(limpo) < garch.MIN_OBSERVACOES:
        raise ValueError(f"histórico insuficiente na origem: {len(limpo)} observações")
    ultima = historico.index.normalize().max()
    linhas = []
    for tipo, rotulo in PERIODOS:
        b = garch.calcular_bandas_moveis(codigo, limpo, tipo, origem, ajustes_cache, bandas_cache, guardar_amostra_mc=True)
        mc = b.get("mc") or {}
        amostra_mc = mc.pop("_amostra_log", None)  # só em memória; não vai para o resultado
        final = _ultima_sessao_ate(b["periodo_fim"])
        base = {"Ativo": codigo, "Origem": origem, "Horizonte": rotulo, "tipo": tipo, "Fim do horizonte": final,
                "Preço base": b["preco_base"], "σ do horizonte": b["sigma"],
                "−2σ": b["menos_2"], "−1,5σ": b["menos_15"], "+1,5σ": b["mais_15"], "+2σ": b["mais_2"],
                "Treino GARCH (anos)": b.get("treino_anos"), "Falhas Yahoo na janela": qualidade.get("sessoes_ausentes_ou_invalidas"),
                "Situação": "ok"}
        if final > ultima:
            base["Situação"] = "horizonte ainda aberto"
            linhas.append(base)
            continue
        linha_final = historico.loc[historico.index.normalize() == final]
        if linha_final.empty or not np.isfinite(float(linha_final["Close"].iloc[-1])):
            base["Situação"] = "sem fechamento real no fim do horizonte"
            linhas.append(base)
            continue
        pf = float(linha_final["Close"].iloc[-1])
        caminho = historico.loc[(historico.index.normalize() > origem) & (historico.index.normalize() <= final)]
        minimo = float(caminho["Low"].min()) if len(caminho) else float("nan")
        maximo = float(caminho["High"].max()) if len(caminho) else float("nan")
        z = math.log(pf / b["preco_base"]) / b["sigma"]
        base.update({
            "Preço final": pf, "z (ln retorno ÷ σ)": z,
            "Dentro ±1,5σ": b["menos_15"] <= pf <= b["mais_15"], "Dentro ±2σ": b["menos_2"] <= pf <= b["mais_2"],
            "Abaixo −1,5σ": pf < b["menos_15"], "Acima +1,5σ": pf > b["mais_15"],
            "Abaixo −2σ": pf < b["menos_2"], "Acima +2σ": pf > b["mais_2"],
            "Mínima furou −1,5σ": minimo < b["menos_15"], "Máxima furou +1,5σ": maximo > b["mais_15"],
            "Mínima furou −2σ": minimo < b["menos_2"], "Máxima furou +2σ": maximo > b["mais_2"],
            "Splits no horizonte": int(caminho["Stock Splits"].fillna(0).ne(0).sum()) if "Stock Splits" in caminho else 0,
        })
        if amostra_mc is not None and "faixa_15" in mc:
            lr = math.log(pf / b["preco_base"])
            n_mc = len(amostra_mc)
            # posição do preço real na distribuição simulada (PIT), com correção de continuidade
            u = (np.searchsorted(amostra_mc, lr, side="right") - 0.5) / n_mc
            u = min(max(u, 0.5 / n_mc), 1 - 0.5 / n_mc)
            base.update({
                "MC faixa 86,6% inf": mc["faixa_15"][0], "MC faixa 86,6% sup": mc["faixa_15"][1],
                "MC faixa 95,4% inf": mc["faixa_2"][0], "MC faixa 95,4% sup": mc["faixa_2"][1],
                "MC mediana": mc["mediana"],
                "MC dentro 86,6%": mc["faixa_15"][0] <= pf <= mc["faixa_15"][1],
                "MC dentro 95,4%": mc["faixa_2"][0] <= pf <= mc["faixa_2"][1],
                "MC z (PIT)": float(norm.ppf(u)),
            })
        elif mc.get("erro"):
            base["MC erro"] = mc["erro"]
        linhas.append(base)
    return linhas


def validar_ativo(codigo: str, historico: pd.DataFrame, origens: list[pd.Timestamp],
                  progresso: Callable[[int, int], None] | None = None) -> pd.DataFrame:
    ajustes, bandas = {}, {}
    linhas = []
    for i, origem in enumerate(origens, start=1):
        try:
            linhas.extend(avaliar_origem(codigo, historico, origem, ajustes, bandas))
        except Exception as exc:  # noqa: BLE001 — cada origem rejeitada é registrada com o motivo
            for _tipo, rotulo in PERIODOS:
                linhas.append({"Ativo": codigo, "Origem": pd.Timestamp(origem), "Horizonte": rotulo, "tipo": _tipo,
                               "Situação": f"rejeitado na origem: {type(exc).__name__}: {exc}"[:300]})
        ajustes.clear()  # cada origem tem o seu ajuste; libera memória
        if progresso:
            progresso(i, len(origens))
    return pd.DataFrame(linhas)


# ------------------------------------------------------------------ blocos e estatísticas
def atribuir_blocos(df: pd.DataFrame, fim_treino: int, fim_validacao: int) -> pd.DataFrame:
    df = df.copy()
    lim_t = pd.Timestamp(f"{int(fim_treino)}-12-31")
    lim_v = pd.Timestamp(f"{int(fim_validacao)}-12-31")
    o = pd.to_datetime(df["Origem"])
    f = pd.to_datetime(df.get("Fim do horizonte"), errors="coerce")
    bloco = np.where(o > lim_v, "Teste final",
             np.where(o > lim_t, np.where(f <= lim_v, "Validação", "Fronteira"),
                      np.where(f <= lim_t, "Treino", "Fronteira")))
    df["Bloco"] = bloco
    return df


def kupiec(n: int, violacoes: int, p: float) -> float:
    """p-valor do teste de proporção de falhas de Kupiec (POF), qui-quadrado com 1 g.l."""
    if n <= 0:
        return float("nan")
    x = int(violacoes)

    def ll(q):
        a = (n - x) * math.log(1 - q) if n - x > 0 else 0.0
        b = x * math.log(q) if x > 0 else 0.0
        return a + b

    phat = x / n
    if phat in (0.0, 1.0):
        lr = -2 * (ll(p) - 0.0)
    else:
        lr = -2 * (ll(p) - ll(phat))
    return float(chi2.sf(max(lr, 0.0), 1))


DEFASAGEM_HAC = {"1 mês": 1, "6 meses": 6, "12 meses": 12}  # meses de sobreposição entre origens mensais
SIMULACOES_NULAS = 2000
LIMIAR_15 = 1.5
LIMIAR_2 = 2.0


def _semente(*partes) -> int:
    """Semente fixa (a mesma em toda execução) a partir de textos."""
    import zlib
    return zlib.crc32("|".join(map(str, partes)).encode("utf-8"))


def _posicoes(origens, fins) -> tuple[np.ndarray, np.ndarray, int]:
    """Posição de cada origem e de cada fim de horizonte no calendário de pregões B3."""
    cal = calendar()
    sess = pd.DatetimeIndex(cal.sessions)
    sess = sess.tz_localize(None) if sess.tz is not None else sess
    o = pd.DatetimeIndex(pd.to_datetime(origens)).normalize()
    f = pd.DatetimeIndex(pd.to_datetime(fins)).normalize()
    # cada data vai ao pregão igual ou anterior (datas antes do calendário: primeiro pregão)
    s = np.clip(sess.searchsorted(o, side="right") - 1, 0, None)
    e = np.clip(sess.searchsorted(f, side="right") - 1, 0, None)
    base = int(s.min())
    return s - base, e - base, int(e.max() - base + 1)


def _z_nulos(s, e, n_dias, ativos_idx, n_ativos, rho, k, rng):
    """z simulados sob H0 (z ~ N(0,1)) com a MESMA sobreposição de datas: cada z é a soma
    normalizada dos choques diários do seu horizonte; ativos correlacionados por um fator
    comum (rho) estimado dos dados."""
    choque_f = rng.standard_normal((k, n_dias + 1), dtype=np.float32)
    daily = rng.standard_normal((k, n_ativos, n_dias + 1), dtype=np.float32)
    daily *= np.float32(math.sqrt(1 - max(rho, 0.0)))
    daily += np.float32(math.sqrt(max(rho, 0.0))) * choque_f[:, None, :]
    daily[:, :, 0] = 0.0
    acum = np.cumsum(daily, axis=2, dtype=np.float32)  # acum[..., i] = soma dos choques 1..i
    tamanho = np.maximum(e - s, 1)
    return (acum[:, ativos_idx, e] - acum[:, ativos_idx, s]) / np.sqrt(tamanho)


def _estatisticas(z: np.ndarray) -> np.ndarray:
    """[fora de ±1,5, fora de ±2, média de z, variância de z − 1] na última dimensão."""
    return np.stack([(np.abs(z) > LIMIAR_15).mean(axis=-1), (np.abs(z) > LIMIAR_2).mean(axis=-1),
                     z.mean(axis=-1), (z ** 2).mean(axis=-1) - 1], axis=-1)


def teste_simulado(z: np.ndarray, origens, fins, ativos=None, semente: int = 0) -> dict[str, float]:
    """p-valores por simulação sob H0, respeitando a sobreposição dos horizontes (e, com vários
    ativos, a correlação entre eles nas mesmas datas). Tamanho do teste correto por construção."""
    z = np.asarray(z, dtype=float)
    ok = np.isfinite(z)
    z, origens, fins = z[ok], np.asarray(origens)[ok], np.asarray(fins)[ok]
    if len(z) < 3:
        return {"p15": float("nan"), "p2": float("nan"), "pz": float("nan"), "rho": float("nan")}
    ativos = np.asarray(ativos)[ok] if ativos is not None else np.zeros(len(z), dtype=int)
    nomes = list(dict.fromkeys(ativos.tolist()))
    idx = np.array([nomes.index(a) for a in ativos])
    rho = 0.0
    if len(nomes) > 1:
        piv = pd.DataFrame({"a": idx, "o": origens, "z": z}).pivot_table(index="o", columns="a", values="z")
        c = piv.corr(min_periods=10).to_numpy()
        tri = c[np.triu_indices_from(c, 1)]
        tri = tri[np.isfinite(tri)]
        rho = float(np.clip(tri.mean(), 0.0, 0.99)) if len(tri) else 0.0
    s, e, n_dias = _posicoes(origens, fins)
    rng = np.random.default_rng(int(semente) % (2**32 - 1))
    obs = _estatisticas(z)
    # lotes pequenos o bastante para caber na memória do Streamlit (~10 milhões de números por lote)
    lote = int(max(5, min(250, 1e7 // max(1, len(nomes) * (n_dias + 1)))))
    nulos, feitas = [], 0
    while feitas < SIMULACOES_NULAS:
        k = min(lote, SIMULACOES_NULAS - feitas)
        nulos.append(_estatisticas(_z_nulos(s, e, n_dias, idx, len(nomes), rho, k, rng).astype(float)))
        feitas += k
    nulos = np.concatenate(nulos)
    def bicaudal(j, esperado):
        dif_obs = abs(obs[j] - esperado)
        return float((np.abs(nulos[:, j] - esperado) >= dif_obs - 1e-12).mean())
    p15 = bicaudal(0, 1 - COBERTURA_TEORICA["1,5σ"])
    p2 = bicaudal(1, 1 - COBERTURA_TEORICA["2σ"])
    sd_m, sd_v = nulos[:, 2].std(), nulos[:, 3].std()
    q = lambda m, v: (m / sd_m) ** 2 + (v / sd_v) ** 2
    pz = float((q(nulos[:, 2], nulos[:, 3]) >= q(obs[2], obs[3]) - 1e-12).mean())
    return {"p15": p15, "p2": p2, "pz": pz, "rho": rho}


def minimo_para_hac(horizonte: str) -> int:
    return max(MIN_INDEPENDENTES, 4 * DEFASAGEM_HAC.get(horizonte, 1))


def veredito_hac(p15: float, p2: float, pz: float, cob15: float, cob2: float, n: int, horizonte: str) -> str:
    """Leitura curta a partir dos três testes (5%)."""
    if n < minimo_para_hac(horizonte) or not all(math.isfinite(x) for x in (p15, p2, pz)):
        return "⚪ inconclusivo"
    rej15, rej2 = p15 < NIVEL_KUPIEC, p2 < NIVEL_KUPIEC
    if rej15 or rej2:
        baixo = (rej15 and cob15 < COBERTURA_TEORICA["1,5σ"] * 100) or (rej2 and cob2 < COBERTURA_TEORICA["2σ"] * 100)
        alto = (rej15 and cob15 > COBERTURA_TEORICA["1,5σ"] * 100) or (rej2 and cob2 > COBERTURA_TEORICA["2σ"] * 100)
        if baixo and alto:
            return "⚠️ misto"
        return "⚠️ estreitas" if baixo else "⚠️ largas"
    if pz < NIVEL_KUPIEC:
        return "⚠️ formato difere"
    return "✅ confiável"


def _testes_modelo(g: pd.DataFrame, horizonte: str, modelo: str, semente: int = 0) -> dict[str, Any]:
    """Cobertura e testes por simulação (todos os horizontes, sobreposição respeitada)."""
    colz = "z (ln retorno ÷ σ)" if modelo == "normal" else "MC z (PIT)"
    if colz not in g or g[colz].isna().all():
        return {}
    g = g.dropna(subset=[colz]).sort_values("Origem")
    z = g[colz].to_numpy(dtype=float)
    cob15 = float((np.abs(z) <= LIMIAR_15).mean() * 100)
    cob2 = float((np.abs(z) <= LIMIAR_2).mean() * 100)
    t = teste_simulado(z, g["Origem"].to_numpy(), g["Fim do horizonte"].to_numpy(), None, semente)
    return {"n": int(len(g)), "cob15": cob15, "cob2": cob2, "p15": t["p15"], "p2": t["p2"], "pz": t["pz"],
            "veredito": veredito_hac(t["p15"], t["p2"], t["pz"], cob15, cob2, len(g), horizonte)}


def nao_sobrepostas(df: pd.DataFrame) -> pd.DataFrame:
    """Origens em sequência sem sobreposição: a próxima só depois do fim da anterior."""
    escolhidas, fim_ant = [], None
    for idx, row in df.sort_values("Origem").iterrows():
        if fim_ant is None or pd.Timestamp(row["Origem"]) > fim_ant:
            escolhidas.append(idx)
            fim_ant = pd.Timestamp(row["Fim do horizonte"])
    return df.loc[escolhidas]


def _veredito(p_valor: float, cobertura: float, teorica: float, n: int) -> str:
    if n < MIN_INDEPENDENTES or not math.isfinite(p_valor):
        return f"amostra pequena ({n} independentes; teste inconclusivo)"
    if p_valor >= NIVEL_KUPIEC:
        return "consistente com o modelo"
    return "bandas estreitas demais" if cobertura < teorica else "bandas largas demais"


def resumo(df: pd.DataFrame, fim_treino: int, fim_validacao: int) -> pd.DataFrame:
    """Uma linha por Ativo × Horizonte × Bloco, com cobertura, Kupiec e calibração do treino."""
    if df.empty:
        return pd.DataFrame()
    df = atribuir_blocos(df, fim_treino, fim_validacao)
    ok = df[df["Situação"] == "ok"].copy()
    linhas = []
    for (ativo, horizonte), g in ok.groupby(["Ativo", "Horizonte"], sort=False):
        treino = g[g["Bloco"] == "Treino"]
        z_treino = treino["z (ln retorno ÷ σ)"].abs()
        fator = {k: (float(np.quantile(z_treino, COBERTURA_TEORICA[k])) / m if len(z_treino) >= 8 else float("nan"))
                 for k, m in (("1,5σ", 1.5), ("2σ", 2.0))}
        for bloco in ("Treino", "Validação", "Teste final"):
            gb = g[g["Bloco"] == bloco]
            if gb.empty:
                continue
            ind = nao_sobrepostas(gb)
            linha = {"Ativo": ativo, "Horizonte": horizonte, "Bloco": bloco,
                     "Período das origens": f"{pd.Timestamp(gb['Origem'].min()):%m/%Y} – {pd.Timestamp(gb['Origem'].max()):%m/%Y}",
                     "Horizontes avaliados": int(len(gb)), "Horizontes independentes": int(len(ind))}
            for k, col in (("1,5σ", "Dentro ±1,5σ"), ("2σ", "Dentro ±2σ")):
                cob = float(gb[col].mean() * 100)
                viol = int((~ind[col].astype(bool)).sum())
                p = kupiec(len(ind), viol, 1 - COBERTURA_TEORICA[k])
                linha[f"Cobertura ±{k} %"] = cob
                linha[f"Esperado ±{k} %"] = COBERTURA_TEORICA[k] * 100
                linha[f"Kupiec p ±{k}"] = p
                linha[f"Leitura ±{k}"] = _veredito(p, float(ind[col].mean() * 100) if len(ind) else float("nan"), COBERTURA_TEORICA[k] * 100, len(ind))
                f = fator[k]
                mult = 1.5 if k == "1,5σ" else 2.0
                if math.isfinite(f):
                    dentro_cal = gb["z (ln retorno ÷ σ)"].abs() <= f * mult
                    linha[f"Fator calibração ±{k} (do treino)"] = f
                    linha[f"Cobertura calibrada ±{k} %"] = float(dentro_cal.mean() * 100)
                else:
                    linha[f"Fator calibração ±{k} (do treino)"] = float("nan")
                    linha[f"Cobertura calibrada ±{k} %"] = float("nan")
            for modelo, pref in (("normal", ""), ("mc", "MC ")):
                t = _testes_modelo(gb, horizonte, modelo, semente=_semente(ativo, horizonte, bloco, modelo))
                if t:
                    linha[f"{pref}Cobertura (todos) ±1,5σ %"] = t["cob15"]
                    linha[f"{pref}Cobertura (todos) ±2σ %"] = t["cob2"]
                    linha[f"{pref}p ±1,5σ (simulação)"] = t["p15"]
                    linha[f"{pref}p ±2σ (simulação)"] = t["p2"]
                    linha[f"{pref}Teste z p"] = t["pz"]
                    linha[f"{pref}Veredito"] = t["veredito"]
            linha["Fechou abaixo −1,5σ %"] = float(gb["Abaixo −1,5σ"].mean() * 100)
            linha["Fechou acima +1,5σ %"] = float(gb["Acima +1,5σ"].mean() * 100)
            linha["Mínima furou −1,5σ no caminho %"] = float(gb["Mínima furou −1,5σ"].mean() * 100)
            linha["Máxima furou +1,5σ no caminho %"] = float(gb["Máxima furou +1,5σ"].mean() * 100)
            linhas.append(linha)
    return pd.DataFrame(linhas)


def contagem_situacoes(df: pd.DataFrame) -> pd.DataFrame:
    """Quantas origens foram avaliadas, rejeitadas ou ainda estão abertas, por ativo."""
    if df.empty:
        return pd.DataFrame()
    s = df["Situação"].astype(str).str.replace(r":.*", "", regex=True)
    return df.assign(Situação=s).groupby(["Ativo", "Horizonte", "Situação"]).size().rename("Quantidade").reset_index()


def _combinar(vereditos: list[str]) -> str:
    testaveis = [v for v in vereditos if isinstance(v, str) and not v.startswith("⚪")]
    if not testaveis:
        return "⚪ inconclusivo"
    problemas = [v for v in testaveis if not v.startswith("✅")]
    if not problemas:
        return "✅ confiável"
    return problemas[0] if len(set(problemas)) == 1 else "⚠️ misto"


def veredito_ativo(res: pd.DataFrame, horizonte: str = "1 mês", modelo: str = "normal") -> str:
    """Veredito na VALIDAÇÃO e no TESTE FINAL (o treino não entra), pelos testes com correção
    de sobreposição (cobertura ±1,5σ, ±2σ e teste de z)."""
    col = "Veredito" if modelo == "normal" else "MC Veredito"
    g = res[(res["Horizonte"] == horizonte) & (res["Bloco"].isin(["Validação", "Teste final"]))]
    if g.empty or col not in g:
        return "sem dados"
    return _combinar(list(g[col]))


def tabela_resumida(res: pd.DataFrame, modelo: str = "normal") -> pd.DataFrame:
    """Uma linha por ativo: em cada horizonte, veredito + cobertura de ±1,5σ (validação · teste)."""
    if res.empty:
        return pd.DataFrame()
    col_cob = "Cobertura (todos) ±1,5σ %" if modelo == "normal" else "MC Cobertura (todos) ±1,5σ %"
    linhas = []
    for ativo, g in res.groupby("Ativo", sort=False):
        linha = {"Ativo": ativo}
        for hz in ("1 mês", "6 meses", "12 meses"):
            partes = []
            for bloco in ("Validação", "Teste final"):
                v = g[(g["Horizonte"] == hz) & (g["Bloco"] == bloco)].get(col_cob, pd.Series(dtype=float))
                partes.append(f"{v.iloc[0]:.1f}%".replace(".", ",") if len(v) and pd.notna(v.iloc[0]) else "—")
            linha[hz] = f"{veredito_ativo(g, hz, modelo)} · " + " · ".join(partes)
        linhas.append(linha)
    return pd.DataFrame(linhas)


def resumo_conjunto(df: pd.DataFrame, fim_treino: int, fim_validacao: int) -> pd.DataFrame:
    """Todos os ativos juntos: testes por simulação que respeitam a sobreposição dos horizontes
    E a correlação entre ativos nas mesmas datas (crises em comum não contam várias vezes)."""
    if df.empty:
        return pd.DataFrame()
    d = atribuir_blocos(df, fim_treino, fim_validacao)
    d = d[d["Situação"] == "ok"]
    linhas = []
    for hz in ("1 mês", "6 meses", "12 meses"):
        for bloco in ("Validação", "Teste final"):
            g = d[(d["Horizonte"] == hz) & (d["Bloco"] == bloco)]
            if g.empty:
                continue
            linha = {"Horizonte": hz, "Bloco": bloco, "Ativos": int(g["Ativo"].nunique()), "Meses (datas)": int(g["Origem"].nunique())}
            for modelo, pref, colz in (("normal", "", "z (ln retorno ÷ σ)"), ("mc", "MC ", "MC z (PIT)")):
                if colz not in g or g[colz].isna().all():
                    continue
                gg = g.dropna(subset=[colz])
                z = gg[colz].to_numpy(dtype=float)
                t = teste_simulado(z, gg["Origem"].to_numpy(), gg["Fim do horizonte"].to_numpy(), gg["Ativo"].to_numpy(),
                                   semente=_semente('conjunto', hz, bloco, modelo))
                cob15 = float((np.abs(z) <= LIMIAR_15).mean() * 100)
                cob2 = float((np.abs(z) <= LIMIAR_2).mean() * 100)
                linha[f"{pref}Dentro ±1,5σ %"] = cob15
                linha[f"{pref}Dentro ±2σ %"] = cob2
                linha[f"{pref}Veredito"] = veredito_hac(t["p15"], t["p2"], t["pz"], cob15, cob2, int(gg["Origem"].nunique()), hz)
                linha["Correlação entre ativos (estimada)"] = t["rho"]
            linhas.append(linha)
    return pd.DataFrame(linhas)
