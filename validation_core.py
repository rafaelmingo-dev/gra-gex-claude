"""Validity policies. Thresholds are operational choices, not market observations."""
from functools import lru_cache
import math
import pandas as pd
import numpy as np
import exchange_calendars as xcals

TZ = 'America/Sao_Paulo'
QUOTE_MAX_MINUTES = 30  # includes potential vendor latency
BASE_MAX_SESSIONS = 2  # after latest completed session
MIN_OI_COVERAGE = 0.50  # conservative eligibility policy, not calibrated
MAX_REL_SPREAD = 0.50

# V5.5: janelas móveis de até 12 meses + vencimentos de até 366 dias exigem
# sessões além do padrão da biblioteca (~1 ano à frente). As sessões futuras são
# geradas pelas regras de feriado da própria exchange_calendars.
CALENDARIO_DIAS_A_FRENTE = 800
# V5.9: calendário com início fixo em 2007 (o padrão da biblioteca é "20 anos atrás",
# que andaria com a data de hoje); necessário para a validação histórica do GARCH
# desde 2007. Não altera nenhuma sessão do período já coberto.
CALENDARIO_INICIO = '2007-01-01'


@lru_cache(maxsize=4)
def _calendar_until(end_iso):
    return xcals.get_calendar('BVMF', start=CALENDARIO_INICIO, end=end_iso)


def calendar():
    end = (pd.Timestamp.now(tz=TZ).tz_localize(None).normalize() + pd.Timedelta(days=CALENDARIO_DIAS_A_FRENTE))
    return _calendar_until(end.date().isoformat())

def local_timestamp(value):
    t = pd.Timestamp(value)
    if pd.isna(t):
        raise ValueError('timestamp ausente')
    return t.tz_localize(TZ) if t.tzinfo is None else t.tz_convert(TZ)

def completed_session(now=None):
    now = local_timestamp(now if now is not None else pd.Timestamp.now(tz=TZ))
    d = now.tz_localize(None).normalize()
    c = calendar()
    s = c.date_to_session(d, direction='previous')
    if c.session_close(s) > now:
        s = c.previous_session(s)
    return pd.Timestamp(s).tz_localize(None).normalize()

def session_lag(date, now=None):
    d = pd.Timestamp(date).tz_localize(None).normalize()
    last = completed_session(now)
    if d > last or not calendar().is_session(d):
        raise ValueError('data não corresponde a sessão concluída')
    return len(calendar().sessions_in_range(d, last)) - 1

def quote_valid(price, timestamp, now=None):
    try:
        p = float(price)
        t = local_timestamp(timestamp)
        n = local_timestamp(now if now is not None else pd.Timestamp.now(tz=TZ))
        if not math.isfinite(p) or p <= 0 or t > n:
            return False
        d = n.tz_localize(None).normalize()
        c = calendar()
        if c.is_session(d) and c.session_open(d) <= n < c.session_close(d):
            return t.tz_localize(None).normalize() == d and (n-t).total_seconds() <= QUOTE_MAX_MINUTES*60 and t >= c.session_open(d)
        s = completed_session(n)
        close = c.session_close(s)
        return t.tz_localize(None).normalize() == s and 0 <= (close-t).total_seconds() <= QUOTE_MAX_MINUTES*60
    except (ValueError, TypeError, OverflowError, KeyError):
        return False

def validate_fit(fit):
    if getattr(fit, 'convergence_flag', None) != 0:
        raise ValueError('GARCH não convergiu')
    p = fit.params
    vals = np.asarray(p, dtype=float)
    if not np.isfinite(vals).all():
        raise ValueError('parâmetros GARCH não finitos')
    names = ['omega','alpha[1]','alpha[2]','beta[1]','beta[2]']
    v = [float(p[k]) for k in names]
    if v[0] <= 0 or min(v[1:]) < 0 or sum(v[1:]) >= 1:
        raise ValueError(
            'GARCH sem variância positiva estacionária '
            f'(ω={v[0]:.6g}; persistência α1+α2+β1+β2={sum(v[1:]):.6f}; precisa ser < 1)'
        )

def validate_history(df, *, crypto=False, now=None, ausencias_permitidas=None):
    now = local_timestamp(now if now is not None else pd.Timestamp.now(tz=TZ))
    if df.empty or df.index.has_duplicates or df.index.normalize().has_duplicates or df.index.hasnans:
        raise ValueError('histórico vazio ou datas duplicadas/inválidas')
    if not df.index.is_monotonic_increasing:
        raise ValueError('histórico fora de ordem')
    cols = ['Open','High','Low','Close'] + (['Adj Close'] if 'Adj Close' in df else [])
    vals = df[cols].to_numpy(dtype=float)
    if not np.isfinite(vals).all() or (vals <= 0).any():
        raise ValueError('OHLC/Adj Close inválido')
    if ((df.High < df[['Open','Close','Low']].max(axis=1)) | (df.Low > df[['Open','Close','High']].min(axis=1))).any():
        raise ValueError('OHLC inconsistente')
    if crypto:
        last = now.tz_convert('UTC').tz_localize(None).normalize() - pd.Timedelta(days=1)
        expected = pd.date_range(df.index[0].normalize(), last, freq='D')
    else:
        last = completed_session(now)
        expected = calendar().sessions_in_range(df.index[0].normalize(), last)
    if len(expected) == 0 or df.index[-1].normalize() < last:
        raise ValueError('histórico diário defasado')
    missing = expected.difference(df.index.normalize())
    if ausencias_permitidas is not None and len(missing):
        missing = missing.difference(pd.DatetimeIndex(ausencias_permitidas))
    if len(missing):
        raise ValueError(f'histórico com {len(missing)} sessão(ões)/dia(s) ausente(s)')
    if len(df.index.normalize().difference(expected)):
        raise ValueError('histórico contém sessão não concluída ou inválida')
    return df


# V5.8: até este número de sessões ausentes/inválidas em todo o histórico, o histórico
# NÃO é cortado; só os retornos que atravessam essas sessões são descartados.
MAX_FALHAS_ISOLADAS = 5
COLUNA_RETORNO_VALIDO = '_retorno_valido'


def recortar_historico_continuo(df, *, crypto=False, now=None, max_falhas=None):
    """V5.3 — usa o trecho contínuo mais recente do histórico, sem inventar dados.

    1) linhas em datas que não são pregão (ou dia, para cripto) são removidas;
    2) linhas com OHLC/Adj Close não finito, ≤ 0 ou inconsistente, e datas repetidas
       com valores diferentes, são tratadas como falha naquela data;
    3) V5.8: com até MAX_FALHAS_ISOLADAS sessões ausentes/inválidas, o histórico é
       mantido e a coluna _retorno_valido marca False na sessão seguinte a cada falha
       (o retorno que atravessa a falha é descartado; nenhum preço é criado);
       acima disso, o histórico é cortado logo após a última sessão ausente/inválida,
       de modo que todos os retornos diários usados sejam de sessões consecutivas reais;
    4) a última sessão concluída precisa estar presente.
    Retorna (df_recortado, info). O resultado passa pela validate_history estrita.
    """
    now = local_timestamp(now if now is not None else pd.Timestamp.now(tz=TZ))
    if df is None or df.empty:
        raise ValueError('histórico vazio')
    df = df.copy()
    df.index = pd.to_datetime(df.index)
    if df.index.hasnans:
        df = df.loc[~df.index.isna()]
    df = df.sort_index()
    cols = ['Open', 'High', 'Low', 'Close'] + (['Adj Close'] if 'Adj Close' in df else [])
    norm = df.index.normalize()
    if crypto:
        last = now.tz_convert('UTC').tz_localize(None).normalize() - pd.Timedelta(days=1)
        expected = pd.date_range(norm[0], last, freq='D')
    else:
        last = completed_session(now)
        expected = calendar().sessions_in_range(norm[0], last)
    expected = pd.DatetimeIndex(expected).tz_localize(None) if getattr(expected, 'tz', None) else pd.DatetimeIndex(expected)
    if len(expected) == 0:
        raise ValueError('histórico sem sessões esperadas')
    in_expected = norm.isin(expected)
    removed_non_session = int((~in_expected).sum())
    df = df.loc[in_expected]
    norm = df.index.normalize()
    vals = df[cols].apply(pd.to_numeric, errors='coerce').to_numpy(dtype=float)
    bad = ~np.isfinite(vals).all(axis=1) | (vals <= 0).any(axis=1)
    hi = df['High'].to_numpy(dtype=float); lo = df['Low'].to_numpy(dtype=float)
    op = df['Open'].to_numpy(dtype=float); cl = df['Close'].to_numpy(dtype=float)
    with np.errstate(invalid='ignore'):
        bad |= (hi < np.fmax(np.fmax(op, cl), lo)) | (lo > np.fmin(np.fmin(op, cl), hi))
    # Datas repetidas: idênticas → uma linha; divergentes → falha naquela data.
    dup_all = norm.duplicated(keep=False)
    bad_dates = set(norm[bad])
    if dup_all.any():
        sub = df.loc[dup_all, cols]
        for d, grp in sub.groupby(norm[dup_all]):
            if len(grp.drop_duplicates()) > 1:
                bad_dates.add(d)
    keep = ~norm.isin(list(bad_dates)) & ~norm.duplicated(keep='first')
    clean = df.loc[keep]
    present = pd.DatetimeIndex(clean.index.normalize())
    missing = expected.difference(present)
    info = {
        'linhas_fora_de_pregao_removidas': removed_non_session,
        'datas_invalidas': len(bad_dates),
        'sessoes_ausentes_ou_invalidas': int(len(missing)),
        'inicio_original': str(expected[0].date()),
    }
    if last not in set(present):
        raise ValueError('histórico diário defasado (última sessão concluída ausente ou inválida)')
    limite = MAX_FALHAS_ISOLADAS if max_falhas is None else int(max_falhas)
    datas_falha = [str(pd.Timestamp(d).date()) for d in missing]
    info['datas_falha'] = datas_falha[:20] + (['...'] if len(datas_falha) > 20 else [])
    permitidas = None
    if len(missing) and len(missing) <= limite:
        # Falhas isoladas: mantém o histórico; descarta só o retorno que atravessa a falha.
        exp_list = list(expected)
        pos = {d: i for i, d in enumerate(exp_list)}
        presentes = set(pd.DatetimeIndex(clean.index.normalize()))
        flags = []
        for d in clean.index.normalize():
            i = pos[d]
            flags.append(i > 0 and exp_list[i - 1] in presentes)
        clean = clean.copy()
        clean[COLUNA_RETORNO_VALIDO] = np.array(flags, dtype=bool)
        permitidas = missing
        info['modo'] = 'falhas isoladas: retornos atravessando a falha descartados'
        info['retornos_descartados'] = int(len(flags) - sum(flags) - (1 if flags and not flags[0] else 0))
        info['ultima_falha'] = str(pd.Timestamp(missing.max()).date())
    elif len(missing):
        corte = missing.max()
        clean = clean.loc[clean.index.normalize() > corte]
        info['ultima_falha'] = str(pd.Timestamp(corte).date())
        info['modo'] = f'corte após a última falha (mais de {limite} falhas)'
    else:
        info['modo'] = 'contínuo'
    info['inicio_efetivo'] = str(clean.index[0].date()) if len(clean) else None
    info['observacoes_usadas'] = int(len(clean))
    if clean.empty:
        raise ValueError('nenhum trecho contínuo válido')
    validate_history(clean, crypto=crypto, now=now, ausencias_permitidas=permitidas)
    return clean, info
