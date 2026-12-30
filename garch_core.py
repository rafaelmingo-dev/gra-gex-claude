# -*- coding: utf-8 -*-
from __future__ import annotations
import math
import time
import warnings
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo
import numpy as np
import pandas as pd
try:
    import exchange_calendars as xcals
except Exception:
    xcals = None
from validation_core import validate_fit, validate_history, completed_session, quote_valid, recortar_historico_continuo, COLUNA_RETORNO_VALIDO
CAL_B3 = None
ERRO_CALENDARIO_B3 = None
if xcals is not None:
    try:
        from validation_core import calendar as _calendar_b3
        CAL_B3 = _calendar_b3()
    except Exception as erro:
        ERRO_CALENDARIO_B3 = str(erro)
else:
    ERRO_CALENDARIO_B3 = "exchange_calendars não pôde ser importado."

ATIVOS: dict[str, dict[str, str]] =  {
    'PETR4': {
        'nome': 'Petrobras PN',
        'setor': 'Petróleo e Gás',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'VALE3': {
        'nome': 'Vale',
        'setor': 'Mineração',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'ITUB4': {
        'nome': 'Itaú Unibanco',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BBDC4': {
        'nome': 'Bradesco PN',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BBAS3': {
        'nome': 'Banco do Brasil',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'ITSA4': {
        'nome': 'Itaúsa PN',
        'setor': 'Holding',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BBSE3': {
        'nome': 'BB Seguridade',
        'setor': 'Seguros',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CXSE3': {
        'nome': 'Caixa Seguridade',
        'setor': 'Seguros',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'PSSA3': {
        'nome': 'Porto',
        'setor': 'Seguros',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'ABEV3': {
        'nome': 'Ambev',
        'setor': 'Consumo',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'WEGE3': {
        'nome': 'WEG',
        'setor': 'Indústria',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'B3SA3': {
        'nome': 'B3',
        'setor': 'Mercado Financeiro',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BPAC11': {
        'nome': 'BTG Pactual',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'GGBR4': {
        'nome': 'Gerdau PN',
        'setor': 'Siderurgia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CMIG4': {
        'nome': 'Cemig PN',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CPFE3': {
        'nome': 'CPFL Energia',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'EGIE3': {
        'nome': 'Engie Brasil',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'EQTL3': {
        'nome': 'Equatorial Energia',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'SBSP3': {
        'nome': 'Sabesp',
        'setor': 'Saneamento',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CPLE3': {
        'nome': 'Copel ON',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'PRIO3': {
        'nome': 'PRIO',
        'setor': 'Petróleo e Gás',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'IRBR3': {
        'nome': 'IRB Brasil RE',
        'setor': 'Seguros',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'GOAU4': {
        'nome': 'Metalúrgica Gerdau PN',
        'setor': 'Siderurgia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'LEVE3': {
        'nome': 'Mahle Metal Leve',
        'setor': 'Autopeças',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'TAEE11': {
        'nome': 'Taesa Units',
        'setor': 'Energia',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CSAN3': {
        'nome': 'Cosan',
        'setor': 'Energia e Infraestrutura',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'RADL3': {
        'nome': 'RD Saúde',
        'setor': 'Varejo Farmacêutico',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'SANB11': {
        'nome': 'Santander Brasil Units',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BRAP4': {
        'nome': 'Bradespar PN',
        'setor': 'Holding',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'UNIP6': {
        'nome': 'Unipar PNB',
        'setor': 'Química',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'BRSR6': {
        'nome': 'Banrisul PNB',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'CSMG3': {
        'nome': 'Copasa',
        'setor': 'Saneamento',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'VIVT3': {
        'nome': 'Telefônica Brasil',
        'setor': 'Telecomunicações',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'GOLD11': {
        'nome': 'Trend ETF Ouro',
        'setor': 'ETF',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'KEPL3': {
        'nome': 'Kepler Weber',
        'setor': 'Indústria',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'RANI3': {
        'nome': 'Irani',
        'setor': 'Papel e Embalagens',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'INBR32': {
        'nome': 'Inter & Co BDR',
        'setor': 'Bancos',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'MRVE3': {
        'nome': 'MRV',
        'setor': 'Construção Civil',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'PNVL3': {
        'nome': 'Dimed / Panvel',
        'setor': 'Varejo Farmacêutico',
        'mercado': 'B3',
        'moeda': 'BRL'
    },
    'TUPY3': {
        'nome': 'Tupy',
        'setor': 'Indústria',
        'mercado': 'B3',
        'moeda': 'BRL'
    }
}
ATIVOS["BTC-USD"] = {"nome":"Bitcoin", "setor":"Cripto", "mercado":"CRIPTO", "moeda":"USD"}
HISTORICO_ANOS = 10

# V5.8: só quando o GARCH(2,2) com HISTORICO_ANOS é rejeitado (persistência ≥ 1 ou
# não convergiu), o mesmo GARCH(2,2) é reajustado com os retornos dos últimos
# HISTORICO_ANOS_REAJUSTE anos. Se for rejeitado de novo, o ativo continua sem banda.
HISTORICO_ANOS_REAJUSTE = 5

# V5.10: Monte Carlo por simulação histórica filtrada: os choques são os resíduos padronizados
# REAIS do próprio ajuste GARCH(2,2), sorteados com reposição, e a variância segue a recursão
# do modelo com os parâmetros estimados (mesmo método do bootstrap do arch, sem o limite de
# horizonte ≤ 20% da amostra). Sem tendência: a média mu é retirada, como nas bandas ±kσ.
MC_SIMULACOES = 2000
MC_PROB_15 = (0.0668072, 0.9331928)   # mesma probabilidade de ±1,5σ (86,64%)
MC_PROB_2 = (0.0227501, 0.9772499)    # mesma probabilidade de ±2σ (95,45%)
MC_GRADE = tuple(round(0.005 * i, 3) for i in range(1, 200))  # 0,5% … 99,5%

MIN_OBSERVACOES = 500

LIMIAR_PROXIMO_PCT = 1.0

DISTRIBUICAO_GARCH = 'normal'

TIMEZONE_LOCAL = 'America/Sao_Paulo'

PERIODOS_CALCULO = ('MENSAL', 'SEMESTRAL', 'ANUAL')

def agora_local() -> pd.Timestamp:
    return pd.Timestamp.now(tz=TIMEZONE_LOCAL).tz_localize(None)

def eh_cripto(codigo: str) -> bool:
    return ATIVOS.get(codigo, {}).get('mercado', 'B3') == 'CRIPTO'

def ticker_yahoo(codigo: str) -> str:
    codigo = codigo.upper().strip()
    if eh_cripto(codigo):
        return codigo
    if codigo.endswith('.SA') or codigo.endswith('=X'):
        return codigo
    return f'{codigo}.SA'

def achatar_colunas(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = df.columns.get_level_values(0)
    return df

def normalizar_timestamp(ts: Any) -> pd.Timestamp:
    ts = pd.Timestamp(ts)
    if ts.tzinfo is not None:
        try:
            ts = ts.tz_convert(TIMEZONE_LOCAL).tz_localize(None)
        except Exception:
            ts = ts.tz_localize(None)
    return ts

def baixar_historico_diario(codigo: str) -> pd.DataFrame:
    """Baixa o mesmo histórico diário usado pelo GARCH com redundância no Yahoo.

    A mudança é somente de robustez da coleta. Permanecem iguais:
    histórico de 10 anos, intervalo diário, auto_adjust=False, OHLC obrigatório
    e mínimo de observações. Nenhuma fórmula ou parâmetro do GARCH é alterado.
    """
    import yfinance as yf
    ticker = ticker_yahoo(codigo)
    obrigatorias = ['Open', 'High', 'Low', 'Close']
    agora = agora_local().normalize()
    inicio = (agora - pd.DateOffset(years=HISTORICO_ANOS)).strftime('%Y-%m-%d')
    fim = (agora + pd.Timedelta(days=1)).strftime('%Y-%m-%d')

    def validar(df: pd.DataFrame, origem: str) -> pd.DataFrame:
        df = achatar_colunas(df)

        if df.empty:
            raise ValueError(f'{origem}: histórico vazio.')

        faltando = [coluna for coluna in obrigatorias if coluna not in df.columns]
        if faltando:
            raise ValueError(f'{origem}: colunas ausentes {faltando}.')

        colunas = obrigatorias.copy()
        if 'Adj Close' in df.columns:
            colunas.append('Adj Close')
        else:
            raise ValueError(f'{origem}: Adj Close ausente')

        for action in ('Stock Splits', 'Dividends', 'Capital Gains'):
            if action in df.columns:
                colunas.append(action)
        df = df[colunas].copy()
        indice = pd.to_datetime(df.index)

        try:
            indice = indice.tz_localize(None)
        except TypeError:
            pass

        df.index = indice
        df = df.sort_index()
        ultimo = (pd.Timestamp.now(tz='UTC').tz_localize(None).normalize() - pd.Timedelta(days=1)) if eh_cripto(codigo) else completed_session()
        df = df.loc[df.index.normalize() <= ultimo]
        df, qualidade = recortar_historico_continuo(df, crypto=eh_cripto(codigo))
        df.attrs['qualidade_historico'] = qualidade

        if len(df) < MIN_OBSERVACOES:
            raise ValueError(
                f'{origem}: histórico insuficiente para {codigo}: '
                f'{len(df)} observações (mínimo {MIN_OBSERVACOES}; '
                f"recorte: {qualidade.get('modo', 'N/D')}; "
                f"sessões ausentes/inválidas: {qualidade.get('sessoes_ausentes_ou_invalidas', 'N/D')}; "
                f"datas: {', '.join(qualidade.get('datas_falha', [])[:10]) or 'nenhuma'}; "
                f"início original: {qualidade.get('inicio_original', 'N/D')})."
            )

        return df

    def download_periodo() -> pd.DataFrame:
        return yf.download(
            ticker,
            period=f'{HISTORICO_ANOS}y',
            interval='1d',
            auto_adjust=False,
            actions=True,
            progress=False,
            threads=False,
            timeout=20,
        )

    def ticker_history() -> pd.DataFrame:
        return yf.Ticker(ticker).history(
            period=f'{HISTORICO_ANOS}y',
            interval='1d',
            auto_adjust=False,
            actions=True,
            timeout=20,
        )

    def download_datas() -> pd.DataFrame:
        return yf.download(
            ticker,
            start=inicio,
            end=fim,
            interval='1d',
            auto_adjust=False,
            actions=True,
            progress=False,
            threads=False,
            timeout=20,
        )

    tentativas = [
        ('yf.download período', download_periodo),
        ('yf.download período retry', download_periodo),
        ('Ticker.history período', ticker_history),
        ('yf.download datas', download_datas),
    ]

    erros = []

    for numero, (origem, carregar) in enumerate(tentativas, start=1):
        try:
            return validar(carregar(), origem)
        except Exception as exc:
            erros.append(
                f'{numero}/{len(tentativas)} {origem}: '
                f'{type(exc).__name__}: {exc}'
            )
            if numero < len(tentativas):
                time.sleep(1.0)

    raise ValueError(
        f'Yahoo Finance não retornou histórico diário válido para {ticker} '
        f'após {len(tentativas)} tentativas. '
        + ' | '.join(erros)
    )

def baixar_preco_mais_recente(codigo: str, historico: pd.DataFrame) -> tuple[float, str, pd.Timestamp]:
    import yfinance as yf
    ticker = ticker_yahoo(codigo)
    tentativas = [('1d', '1m'), ('5d', '5m')]
    for periodo, intervalo in tentativas:
        try:
            df = yf.download(ticker, period=periodo, interval=intervalo, auto_adjust=False, actions=True, prepost=False, progress=False, threads=False, timeout=15)
            df = achatar_colunas(df)
            if not df.empty and 'Close' in df.columns:
                serie = pd.to_numeric(df['Close'], errors='coerce').dropna()
                if not serie.empty:
                    serie = serie.sort_index()
                    if eh_cripto(codigo):
                        t = pd.Timestamp(serie.index[-1])
                        t = t.tz_localize('UTC') if t.tzinfo is None else t
                        valid = 0 <= (pd.Timestamp.now(tz='UTC')-t).total_seconds() <= 1800 and np.isfinite(serie.iloc[-1]) and serie.iloc[-1] > 0
                    else:
                        valid = quote_valid(serie.iloc[-1], serie.index[-1])
                    if valid:
                        return (float(serie.iloc[-1]), intervalo, normalizar_timestamp(serie.index[-1]))
        except Exception:
            pass
    preco = float(historico['Close'].iloc[-1])
    momento = normalizar_timestamp(historico.index[-1])
    return (preco, '1d', momento)

def inicio_periodo(tipo: str, data: Any=None) -> pd.Timestamp:
    if data is None:
        data = agora_local()
    else:
        data = pd.Timestamp(data)
        if data.tzinfo is not None:
            data = data.tz_localize(None)
    tipo = tipo.upper()
    if tipo == 'MENSAL':
        return pd.Timestamp(year=data.year, month=data.month, day=1)
    if tipo == 'SEMESTRAL':
        mes = 1 if data.month <= 6 else 7
        return pd.Timestamp(year=data.year, month=mes, day=1)
    if tipo == 'ANUAL':
        return pd.Timestamp(year=data.year, month=1, day=1)
    raise ValueError(f'Período desconhecido: {tipo}')

def fim_periodo(tipo: str, inicio: Any) -> pd.Timestamp:
    tipo = tipo.upper()
    inicio = inicio_periodo(tipo, inicio)
    if tipo == 'MENSAL':
        return inicio + pd.offsets.MonthEnd(0)
    if tipo == 'SEMESTRAL':
        if inicio.month == 1:
            return pd.Timestamp(year=inicio.year, month=6, day=30)
        return pd.Timestamp(year=inicio.year, month=12, day=31)
    if tipo == 'ANUAL':
        return pd.Timestamp(year=inicio.year, month=12, day=31)
    raise ValueError(f'Período desconhecido: {tipo}')

def rotulo_periodo(tipo: str, inicio: Any) -> str:
    tipo = tipo.upper()
    inicio = inicio_periodo(tipo, inicio)
    if tipo == 'MENSAL':
        return inicio.strftime('%m/%Y')
    if tipo == 'SEMESTRAL':
        numero = 1 if inicio.month == 1 else 2
        return f'{numero}º semestre/{inicio.year}'
    if tipo == 'ANUAL':
        return str(inicio.year)
    raise ValueError(f'Período desconhecido: {tipo}')

def sessoes_b3_no_periodo(tipo: str, inicio: Any) -> int:
    inicio = inicio_periodo(tipo, inicio).normalize()
    fim = fim_periodo(tipo, inicio).normalize()
    if CAL_B3 is not None:
        try:
            sessoes = CAL_B3.sessions_in_range(inicio, fim)
            if len(sessoes) > 0:
                return int(len(sessoes))
        except Exception:
            pass
    raise ValueError('Calendário BVMF indisponível ou fora da cobertura')

def dias_corridos_no_periodo(tipo: str, inicio: Any) -> int:
    inicio = inicio_periodo(tipo, inicio).normalize()
    fim = fim_periodo(tipo, inicio).normalize()
    return int((fim - inicio).days + 1)

def horizonte_periodo(codigo: str, tipo: str, inicio: Any) -> tuple[int, str]:
    if eh_cripto(codigo):
        return (dias_corridos_no_periodo(tipo, inicio), 'dias')
    return (sessoes_b3_no_periodo(tipo, inicio), 'pregões')

def obter_ajuste_garch(codigo: str, historico: pd.DataFrame, data_corte: Any, ajustes_cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any]:
    data_corte = pd.Timestamp(data_corte).normalize()
    chave = (codigo, data_corte.strftime('%Y-%m-%d'), HISTORICO_ANOS, DISTRIBUICAO_GARCH)
    if chave in ajustes_cache:
        return ajustes_cache[chave]
    treino = historico.loc[historico.index < data_corte].copy()
    if len(treino) < MIN_OBSERVACOES:
        raise ValueError(f"Histórico insuficiente antes de {data_corte.strftime('%d/%m/%Y')}: {len(treino)} observações.")
    raw_close = treino['Close'].astype(float).dropna()
    preco_base = float(raw_close.iloc[-1])
    data_base = raw_close.index[-1]
    esperado = data_corte - pd.Timedelta(days=1) if eh_cripto(codigo) else pd.Timestamp(CAL_B3.date_to_session(data_corte - pd.Timedelta(days=1), direction='previous')).tz_localize(None)
    if data_base.normalize() != esperado.normalize():
        raise ValueError('Fechamento da data-base ausente no histórico Yahoo')
    if 'Adj Close' in treino.columns and treino['Adj Close'].notna().all():
        serie_retorno = treino['Adj Close'].astype(float).dropna()
    else:
        raise ValueError('Série de retornos ajustada ausente/incompleta')
    retornos = 100.0 * np.log(serie_retorno / serie_retorno.shift(1))
    retornos = retornos.replace([np.inf, -np.inf], np.nan).dropna()
    # V5.8: retorno que atravessa uma sessão ausente/inválida não entra no ajuste.
    if COLUNA_RETORNO_VALIDO in treino.columns:
        validos = treino[COLUNA_RETORNO_VALIDO].reindex(retornos.index).fillna(False).astype(bool)
        retornos = retornos.loc[validos.to_numpy()]
    if len(retornos) < MIN_OBSERVACOES:
        raise ValueError(f'Retornos insuficientes para GARCH(2,2): {len(retornos)}.')
    from arch import arch_model

    def _ajustar(serie):
        modelo = arch_model(serie, mean='Constant', vol='GARCH', p=2, o=0, q=2, dist=DISTRIBUICAO_GARCH, rescale=False)
        aj = modelo.fit(disp='off', show_warning=False, options={'maxiter': 1000})
        validate_fit(aj)
        return aj

    treino_anos = HISTORICO_ANOS
    motivo_reajuste = None
    try:
        ajuste = _ajustar(retornos)
    except ValueError as erro_10:
        # Reajuste com 5 anos apenas quando há mais de 5 anos de retornos disponíveis.
        inicio_5 = data_corte - pd.DateOffset(years=HISTORICO_ANOS_REAJUSTE)
        retornos_5 = retornos.loc[retornos.index >= inicio_5]
        if len(retornos_5) >= len(retornos) or len(retornos_5) < MIN_OBSERVACOES:
            raise
        try:
            ajuste = _ajustar(retornos_5)
        except ValueError as erro_5:
            raise ValueError(
                f'{HISTORICO_ANOS} anos: {erro_10} | reajuste {HISTORICO_ANOS_REAJUSTE} anos: {erro_5}'
            ) from erro_5
        retornos = retornos_5
        treino_anos = HISTORICO_ANOS_REAJUSTE
        motivo_reajuste = f'{HISTORICO_ANOS} anos rejeitado: {erro_10}'
    resultado = {'ajuste': ajuste, 'preco_base': preco_base, 'data_base': data_base, 'data_corte': data_corte, 'convergencia': int(ajuste.convergence_flag), 'treino_n': len(retornos), 'treino_inicio': str(retornos.index[0]), 'treino_fim': str(retornos.index[-1]), 'parametros': {str(k):float(v) for k,v in ajuste.params.items()}, 'treino_anos': treino_anos, 'motivo_reajuste': motivo_reajuste}
    ajustes_cache[chave] = resultado
    return resultado

def calcular_bandas_periodo(codigo: str, historico: pd.DataFrame, tipo: str, periodo_inicio: Any, ajustes_cache: dict[tuple[Any, ...], dict[str, Any]], bandas_cache: dict[tuple[Any, ...], dict[str, Any]]) -> dict[str, Any]:
    tipo = tipo.upper()
    periodo_inicio = inicio_periodo(tipo, periodo_inicio)
    chave = (tipo, codigo, periodo_inicio.strftime('%Y-%m-%d'), HISTORICO_ANOS, DISTRIBUICAO_GARCH)
    if chave in bandas_cache:
        return bandas_cache[chave]
    base = obter_ajuste_garch(codigo, historico, periodo_inicio, ajustes_cache)
    horizonte, unidade = horizonte_periodo(codigo, tipo, periodo_inicio)
    previsao = base['ajuste'].forecast(horizon=horizonte, method='analytic', reindex=False)
    variancias = previsao.variance.iloc[-1].to_numpy(dtype=float)
    if len(variancias) != horizonte or not np.all(np.isfinite(variancias)) or np.any(variancias < 0):
        raise ValueError(f'Previsão de variância inválida para {tipo.lower()}.')
    variancia_periodo = float(np.sum(variancias))
    if not np.isfinite(variancia_periodo) or variancia_periodo <= 0:
        raise ValueError("Variância acumulada inválida")
    sigma_periodo = math.sqrt(variancia_periodo) / 100.0
    preco_base = base['preco_base']
    # Close histórico do Yahoo costuma ser ajustado por splits. Não misturar
    # escalas sem reconciliação explícita. Dividendos são informados, mas mantemos
    # as bandas nominais originais (não são previsão de retorno total).
    eventos_periodo = {}
    if not eh_cripto(codigo):
        if 'Stock Splits' not in historico or 'Dividends' not in historico:
            raise ValueError('Eventos societários não informados pela fonte')
        eventos = historico.loc[historico.index >= periodo_inicio]
        for col in ('Stock Splits','Dividends','Capital Gains'):
            if col in eventos:
                eventos_periodo[col] = int(eventos[col].fillna(0).ne(0).sum())
        if eventos_periodo.get('Stock Splits',0):
            raise ValueError('Split/grupamento no período; escala nominal não homologada')
    resultado = {'codigo': codigo, 'tipo': tipo, 'rotulo': rotulo_periodo(tipo, periodo_inicio), 'periodo_inicio': periodo_inicio, 'periodo_fim': fim_periodo(tipo, periodo_inicio), 'data_base': base['data_base'], 'preco_base': preco_base, 'sigma': sigma_periodo, 'vol_pct': sigma_periodo * 100.0, 'menos_2': preco_base * math.exp(-2.0 * sigma_periodo), 'menos_15': preco_base * math.exp(-1.5 * sigma_periodo), 'mais_15': preco_base * math.exp(1.5 * sigma_periodo), 'mais_2': preco_base * math.exp(2.0 * sigma_periodo), 'horizonte': horizonte, 'unidade_horizonte': unidade, 'convergencia': base['convergencia'], 'eventos_periodo': eventos_periodo, 'treino_n':base['treino_n'], 'treino_inicio':base['treino_inicio'], 'treino_fim':base['treino_fim'], 'parametros':base['parametros'], 'treino_anos': base.get('treino_anos', HISTORICO_ANOS), 'motivo_reajuste': base.get('motivo_reajuste')}
    if not all(np.isfinite(resultado[k]) and resultado[k] > 0 for k in ("menos_2","menos_15","mais_15","mais_2")):
        raise ValueError("Bandas não finitas ou não positivas")
    bandas_cache[chave] = resultado
    return resultado

# ======================================================================================
# V5.5 — BANDAS MÓVEIS A PARTIR DA DATA-BASE
# ======================================================================================
# Origem = data-base do GEX (último pregão com IN/PR/PE completos). O GARCH é ajustado
# com os retornos até a origem (inclusive) e a banda é centrada no fechamento dessa data.
# A variância prevista é somada sobre os pregões do dia seguinte à origem até
# origem + N meses (1, 6 ou 12). As mesmas datas definem a janela de vencimentos do GEX.
HORIZONTES_MESES = {'MENSAL': 1, 'SEMESTRAL': 6, 'ANUAL': 12}


def fim_horizonte_movel(tipo: str, origem: Any) -> pd.Timestamp:
    meses = HORIZONTES_MESES[str(tipo).upper()]
    return (normalizar_timestamp(origem).normalize() + pd.DateOffset(months=meses)).normalize()


def horizonte_movel(codigo: str, tipo: str, origem: Any) -> tuple[int, str]:
    origem = normalizar_timestamp(origem).normalize()
    fim = fim_horizonte_movel(tipo, origem)
    if eh_cripto(codigo):
        return (int((fim - origem).days), 'dias')
    if CAL_B3 is None:
        raise ValueError('Calendário BVMF indisponível')
    sessoes = CAL_B3.sessions_in_range(origem + pd.Timedelta(days=1), fim)
    if len(sessoes) == 0:
        raise ValueError('Horizonte sem pregões no calendário BVMF')
    return (int(len(sessoes)), 'pregões')


def _simular_fhs(ajuste: Any, horizonte: int, rng: np.random.Generator) -> np.ndarray:
    """Simulação histórica filtrada do GARCH(2,2): choques = resíduos padronizados REAIS do
    ajuste, sorteados com reposição; variância pela recursão com os parâmetros estimados.
    Retorna o log-retorno acumulado (sem a média mu) de cada simulação."""
    par = ajuste.params
    w = float(par['omega'])
    a = [float(par[f'alpha[{i}]']) for i in (1, 2)]
    b = [float(par[f'beta[{i}]']) for i in (1, 2)]
    resid = np.asarray(ajuste.resid, dtype=float)
    vol = np.asarray(ajuste.conditional_volatility, dtype=float)
    ok = np.isfinite(resid) & np.isfinite(vol) & (vol > 0)
    eta = resid[ok] / vol[ok]
    if eta.size < 100:
        raise ValueError(f'resíduos padronizados insuficientes para o Monte Carlo: {eta.size}')
    e_ult = resid[ok][-2:]            # ε_{t-1}, ε_t (os dois últimos choques reais)
    h_ult = vol[ok][-2:] ** 2         # σ²_{t-1}, σ²_t
    n = MC_SIMULACOES
    e1 = np.full(n, e_ult[-1]); e2 = np.full(n, e_ult[-2])
    h1 = np.full(n, h_ult[-1]); h2 = np.full(n, h_ult[-2])
    acum = np.zeros(n)
    sorteio = rng.integers(0, eta.size, size=(int(horizonte), n))
    for t in range(int(horizonte)):
        h = w + a[0] * e1 ** 2 + a[1] * e2 ** 2 + b[0] * h1 + b[1] * h2
        e = np.sqrt(h) * eta[sorteio[t]]
        acum += e
        e2, e1, h2, h1 = e1, e, h1, h
    return acum / 100.0


def simular_monte_carlo(ajuste: Any, horizonte: int, preco_base: float, semente: int, guardar_amostra: bool = False) -> dict[str, Any]:
    """Distribuição do preço no fim do horizonte por simulação histórica filtrada (sem tendência)."""
    rng = np.random.default_rng(int(semente) % (2**32 - 1))
    log_final = _simular_fhs(ajuste, horizonte, rng)
    if log_final.size != MC_SIMULACOES or not np.all(np.isfinite(log_final)):
        raise ValueError('simulação Monte Carlo inválida')
    q = lambda p: float(np.quantile(log_final, p))
    preco = lambda x: float(preco_base * math.exp(x))
    out = {
        'simulacoes': MC_SIMULACOES, 'semente': int(semente) % (2**32 - 1),
        'faixa_15': (preco(q(MC_PROB_15[0])), preco(q(MC_PROB_15[1]))),
        'faixa_2': (preco(q(MC_PROB_2[0])), preco(q(MC_PROB_2[1]))),
        'mediana': preco(q(0.5)),
        'grade_prob': MC_GRADE,
        'grade_log': tuple(float(x) for x in np.quantile(log_final, MC_GRADE)),
    }
    if guardar_amostra:
        out['_amostra_log'] = np.sort(log_final)
    return out


def calcular_bandas_moveis(codigo: str, historico: pd.DataFrame, tipo: str, origem: Any, ajustes_cache: dict[tuple[Any, ...], dict[str, Any]], bandas_cache: dict[tuple[Any, ...], dict[str, Any]], guardar_amostra_mc: bool = False) -> dict[str, Any]:
    tipo = tipo.upper()
    origem = normalizar_timestamp(origem).normalize()
    fim = fim_horizonte_movel(tipo, origem)
    chave = ('MOVEL', tipo, codigo, origem.strftime('%Y-%m-%d'), HISTORICO_ANOS, DISTRIBUICAO_GARCH)
    if chave in bandas_cache:
        return bandas_cache[chave]
    # data_corte = dia seguinte: o treino inclui o fechamento da origem.
    base = obter_ajuste_garch(codigo, historico, origem + pd.Timedelta(days=1), ajustes_cache)
    horizonte, unidade = horizonte_movel(codigo, tipo, origem)
    previsao = base['ajuste'].forecast(horizon=horizonte, method='analytic', reindex=False)
    variancias = previsao.variance.iloc[-1].to_numpy(dtype=float)
    if len(variancias) != horizonte or not np.all(np.isfinite(variancias)) or np.any(variancias < 0):
        raise ValueError(f'Previsão de variância inválida para {tipo.lower()}.')
    variancia_periodo = float(np.sum(variancias))
    if not np.isfinite(variancia_periodo) or variancia_periodo <= 0:
        raise ValueError("Variância acumulada inválida")
    sigma_periodo = math.sqrt(variancia_periodo) / 100.0
    preco_base = base['preco_base']
    eventos_periodo = {}
    if not eh_cripto(codigo):
        if 'Stock Splits' not in historico or 'Dividends' not in historico:
            raise ValueError('Eventos societários não informados pela fonte')
        # Só importa evento DEPOIS da origem: o preço de hoje seria comparado com
        # uma banda em outra escala nominal.
        eventos = historico.loc[historico.index.normalize() > origem]
        for col in ('Stock Splits', 'Dividends', 'Capital Gains'):
            if col in eventos:
                eventos_periodo[col] = int(eventos[col].fillna(0).ne(0).sum())
        if eventos_periodo.get('Stock Splits', 0):
            raise ValueError('Split/grupamento após a data-base; escala nominal não homologada')
    meses = HORIZONTES_MESES[tipo]
    resultado = {'codigo': codigo, 'tipo': tipo, 'modo': 'movel', 'meses': meses,
                 'rotulo': f"{origem:%d/%m/%Y} + {meses} {'mês' if meses == 1 else 'meses'} (até {fim:%d/%m/%Y})",
                 'periodo_inicio': origem, 'periodo_fim': fim, 'data_base': base['data_base'], 'preco_base': preco_base,
                 'sigma': sigma_periodo, 'vol_pct': sigma_periodo * 100.0,
                 'menos_2': preco_base * math.exp(-2.0 * sigma_periodo), 'menos_15': preco_base * math.exp(-1.5 * sigma_periodo),
                 'mais_15': preco_base * math.exp(1.5 * sigma_periodo), 'mais_2': preco_base * math.exp(2.0 * sigma_periodo),
                 'horizonte': horizonte, 'unidade_horizonte': unidade, 'convergencia': base['convergencia'],
                 'eventos_periodo': eventos_periodo, 'treino_n': base['treino_n'], 'treino_inicio': base['treino_inicio'],
                 'treino_fim': base['treino_fim'], 'parametros': base['parametros'],
                 'treino_anos': base.get('treino_anos', HISTORICO_ANOS), 'motivo_reajuste': base.get('motivo_reajuste')}
    if not all(np.isfinite(resultado[k]) and resultado[k] > 0 for k in ("menos_2", "menos_15", "mais_15", "mais_2")):
        raise ValueError("Bandas não finitas ou não positivas")
    # V5.10: Monte Carlo do mesmo ajuste; falha aqui não invalida as bandas ±kσ.
    try:
        import zlib
        semente = zlib.crc32(f"{codigo}|{tipo}|{origem:%Y-%m-%d}".encode('utf-8'))
        resultado['mc'] = simular_monte_carlo(base['ajuste'], horizonte, preco_base, semente, guardar_amostra_mc)
    except Exception as erro_mc:  # noqa: BLE001 — registrado, sem inventar valor
        resultado['mc'] = {'erro': f'{type(erro_mc).__name__}: {erro_mc}'[:300]}
    bandas_cache[chave] = resultado
    return resultado


def analisar_status(preco: float, bandas: dict[str, Any]) -> tuple[str, str, float, int]:
    if preco >= bandas['mais_2']:
        return ('🚨 ACIMA +2σ', '+2σ', 0.0, 0)
    if preco >= bandas['mais_15']:
        distancia = abs(bandas['mais_2'] / preco - 1.0) * 100.0
        return ('🚨 ACIMA +1,5σ', '+2σ', distancia, 1)
    if preco <= bandas['menos_2']:
        return ('🚨 ABAIXO -2σ', '-2σ', 0.0, 0)
    if preco <= bandas['menos_15']:
        distancia = abs(bandas['menos_2'] / preco - 1.0) * 100.0
        return ('🚨 ABAIXO -1,5σ', '-2σ', distancia, 1)
    distancia_superior = abs(bandas['mais_15'] / preco - 1.0) * 100.0
    distancia_inferior = abs(bandas['menos_15'] / preco - 1.0) * 100.0
    if distancia_superior <= distancia_inferior:
        proxima = '+1,5σ'
        distancia = distancia_superior
    else:
        proxima = '-1,5σ'
        distancia = distancia_inferior
    if distancia <= LIMIAR_PROXIMO_PCT:
        return (f'🟠 PRÓXIMO {proxima}', proxima, distancia, 2)
    return ('🟢 NORMAL', proxima, distancia, 3)
