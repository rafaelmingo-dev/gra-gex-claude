# -*- coding: utf-8 -*-
from __future__ import annotations

import gc
import hashlib
import html
import io
import os
import pickle
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from cache_manager import CACHE_SCHEMA, hashes, read_cache, worker_running, write_status, read_status, log_tail, LOG_PATH
from validation_core import quote_valid, session_lag, BASE_MAX_SESSIONS, completed_session
import time
MODULE_DIR = Path(__file__).resolve().parent
CACHE_DIR = MODULE_DIR / ".panel_cache"
CACHE_FILE = CACHE_DIR / "painel_v5.pkl"
WORKER_FILE = MODULE_DIR / "panel_worker.py"

BANDAS_COMPARADAS = [
    ("-2σ", "menos_2"),
    ("-1,5σ", "menos_15"),
    ("+1,5σ", "mais_15"),
    ("+2σ", "mais_2"),
]

st.set_page_config(
    page_title="GARCH × GEX — Confluência V5",
    page_icon="📡",
    layout="wide",
)

st.markdown(
    """
<style>
    .block-container {padding-top: 1.0rem; padding-bottom: 2rem; max-width: 1700px;}
    header[data-testid="stHeader"] {height: 0rem;}
    div[data-testid="stToolbar"] {visibility: hidden;}
    .v3-sub {font-size:.94rem; opacity:.78; margin-top:-.35rem; margin-bottom:.8rem;}
    .v3-note {padding:.65rem .8rem; border:1px solid rgba(128,128,128,.25); border-radius:.55rem;}
    .v3-status {padding:.70rem .85rem; border:1px solid rgba(128,128,128,.25); border-radius:.55rem; margin:.25rem 0 .8rem 0;}
</style>
""",
    unsafe_allow_html=True,
)

if "ativo_detalhe" not in st.session_state:
    st.session_state.ativo_detalhe = None


# ======================================================================================
# CACHE / WORKER
# ======================================================================================

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def current_core_hashes():
    return hashes(MODULE_DIR)


def carregar_cache():
    if not CACHE_FILE.exists():
        return None, "CACHE_AUSENTE"

    try:
        payload = read_cache(CACHE_FILE)
    except Exception as exc:
        return None, f"CACHE_ILEGÍVEL: {type(exc).__name__}: {exc}"

    if not isinstance(payload, dict):
        return None, "CACHE_INVÁLIDO"

    if payload.get("cache_schema") != CACHE_SCHEMA:
        return None, "CACHE_INCOMPATÍVEL_COM_ESTA_VERSÃO"

    try:
        hashes_atuais = current_core_hashes()
    except Exception as exc:
        return None, f"ERRO_AO_VALIDAR_CORES: {type(exc).__name__}: {exc}"

    if payload.get("core_hashes") != hashes_atuais:
        return None, "CACHE_DE_OUTRA_VERSÃO_DOS_MOTORES"

    resultados = payload.get("resultados")
    if not isinstance(resultados, dict) or not resultados:
        return None, "CACHE_SEM_RESULTADOS"

    return payload, None


@st.cache_resource
def _processos_worker():
    """Guarda os Popen deste servidor para colher o código de saída (evita zumbis)."""
    return {}


def iniciar_worker(force_gex: bool, quotes_only: bool = False):
    """V5.3: inicia o worker em segundo plano, desligado da sessão do navegador.

    O progresso vai para .panel_cache/worker.log e o estado para worker_status.json.
    Fechar/recarregar a página não interrompe o cálculo; um segundo clique não
    dispara outro processo enquanto o primeiro segura o lock.
    """
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    if worker_running():
        return False, "Já existe uma atualização em andamento."
    cmd = [sys.executable, str(WORKER_FILE), "--output", str(CACHE_FILE)]
    if force_gex:
        cmd.append("--force-gex")
    if quotes_only:
        cmd.append("--quotes-only")
    env = os.environ.copy()
    env.update({
        "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg", "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "NUMEXPR_NUM_THREADS": "1",
        "MALLOC_ARENA_MAX": "2",
    })
    inicio = pd.Timestamp.now(tz="America/Sao_Paulo").isoformat()
    write_status(estado="executando", inicio=inicio, tipo="cotacoes" if quotes_only else "completa")
    try:
        log_file = open(LOG_PATH, "w", encoding="utf-8")
        process = subprocess.Popen(
            cmd, cwd=str(MODULE_DIR), stdout=log_file, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, env=env, start_new_session=True,
        )
        log_file.close()
    except Exception as exc:
        write_status(estado="erro", inicio=inicio, erro=f"Falha ao iniciar: {type(exc).__name__}: {exc}")
        return False, f"{type(exc).__name__}: {exc}"
    _processos_worker()[process.pid] = process
    if read_status().get("estado") == "executando":  # não sobrescreve um fim já registrado pelo worker
        write_status(estado="executando", inicio=inicio, tipo="cotacoes" if quotes_only else "completa", pid=process.pid)
    # Dá ao worker tempo de adquirir o lock antes do próximo rerun.
    for _ in range(20):
        if worker_running() or process.poll() is not None:
            break
        time.sleep(0.25)
    return True, None


def colher_processos():
    """Colhe processos encerrados; detecta morte sem status final (ex.: falta de memória)."""
    procs = _processos_worker()
    for pid, proc in list(procs.items()):
        code = proc.poll()
        if code is None:
            continue
        del procs[pid]
        estado = read_status()
        if estado.get("estado") == "executando":
            if code == -9:
                motivo = "processo encerrado à força pelo sistema (sinal 9); causa provável: falta de memória"
            elif code < 0:
                motivo = f"processo encerrado pelo sinal {-code}"
            else:
                motivo = f"processo terminou com código {code} sem registrar resultado"
            write_status(estado="erro", inicio=estado.get("inicio"),
                         fim=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat(), erro=motivo)


def cancelar_worker():
    """Encerra o grupo do worker pelo PID registrado (funciona mesmo após reinício da página)."""
    estado = read_status()
    pid = estado.get("pid")
    write_status(estado="erro", inicio=estado.get("inicio"),
                 fim=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat(), erro="atualização cancelada pelo usuário")
    alvos = {int(pid)} if pid else set()
    alvos |= {p for p, proc in _processos_worker().items() if proc.poll() is None}
    for alvo in alvos:
        try:
            os.killpg(alvo, 15)
        except Exception:
            try:
                os.kill(alvo, 15)
            except Exception:
                pass


@st.fragment(run_every=5)
def acompanhar_worker():
    """Atualiza só este bloco a cada 5 s; quando o worker termina, recarrega a página."""
    colher_processos()
    if not worker_running():
        st.rerun(scope="app")
    estado = read_status()
    tipo = "das cotações" if estado.get("tipo") == "cotacoes" else "completa (B3, GEX, GARCH e zonas)"
    st.info(
        f"⏳ Atualização {tipo} em andamento desde {fmt_momento(estado.get('inicio'))}. "
        "Pode fechar ou bloquear a tela: o cálculo continua no servidor. "
        "Este quadro se atualiza sozinho a cada 5 segundos."
    )
    try:
        idade = time.time() - LOG_PATH.stat().st_mtime
        decorrido = (pd.Timestamp.now(tz="America/Sao_Paulo") - pd.Timestamp(estado.get("inicio"))).total_seconds() if estado.get("inicio") else None
        st.caption(
            (f"Tempo decorrido: {int(decorrido // 60)} min {int(decorrido % 60):02d} s • " if decorrido is not None else "")
            + f"Última linha do log há {int(idade)} s (o processo escreve pelo menos uma por minuto; "
            "acima de 2 min sem linha nova indica processo parado)."
        )
    except Exception:
        pass
    st.code(log_tail(25) or "Iniciando...", language="text")
    if st.button("Cancelar atualização", key="cancelar_worker"):
        cancelar_worker()
        time.sleep(1)
        st.rerun(scope="app")


def painel_execucao():
    """Mostra a atualização em andamento (auto-atualiza) ou o erro da última.

    Enquanto houver worker rodando, a página para aqui (st.stop) depois de
    agendar o próximo refresh; nenhum botão pode iniciar outro processo."""
    colher_processos()
    estado = read_status()
    if worker_running():
        acompanhar_worker()
        st.stop()
    if estado.get("estado") == "executando":
        # Status "executando" sem lock e sem processo neste servidor: o worker morreu
        # sem registrar fim (reinício do app ou encerramento pelo sistema).
        write_status(estado="erro", inicio=estado.get("inicio"),
                     fim=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat(),
                     erro="a atualização foi interrompida antes de terminar (reinício do app ou falta de memória)")
        estado = read_status()
    if estado.get("estado") == "erro" and st.session_state.get("_erro_visto") != estado.get("fim"):
        st.error(f"A última atualização não terminou: {estado.get('erro') or 'erro não informado'}. "
                 "O último cache válido, se existir, foi preservado.")
        with st.expander("Log da última atualização", expanded=True):
            st.code(log_tail(60), language="text")
        if st.button("Ocultar aviso", key="ocultar_erro"):
            st.session_state["_erro_visto"] = estado.get("fim")
            st.rerun()


# ======================================================================================
# FORMATAÇÃO
# ======================================================================================

def fmt_num(v, casas=2, vazio="—"):
    try:
        x = float(v)
        if not np.isfinite(x):
            return vazio
        return f"{x:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return vazio


def fmt_pct(v, casas=2, vazio="—"):
    t = fmt_num(v, casas, vazio)
    return t if t == vazio else f"{t}%"


def fmt_gamma(v):
    try:
        x = float(v)
        if not np.isfinite(x):
            return "—"
        a = abs(x)
        if a >= 1_000_000_000:
            return f"{x/1_000_000_000:.2f} bi"
        if a >= 1_000_000:
            return f"{x/1_000_000:.2f} mi"
        if a >= 1_000:
            return f"{x/1_000:.2f} mil"
        return f"{x:.2f}"
    except Exception:
        return "—"


def fmt_momento(v, vazio="N/D"):
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return vazio
        if ts.tzinfo is not None:
            ts = ts.tz_convert("America/Sao_Paulo").tz_localize(None)
        return ts.strftime("%d/%m/%Y %H:%M")
    except Exception:
        return vazio


def fmt_data(v, vazio="N/D"):
    try:
        ts = pd.Timestamp(v)
        if pd.isna(ts):
            return vazio
        return ts.strftime("%d/%m/%Y")
    except Exception:
        return vazio


ROTULO_RADAR = {
    "Mensal × GEX 1 mês": "Mensal · 1 mês",
    "Semestral × GEX 6 meses": "Semestral · 6 meses",
    "Anual × GEX 12 meses": "Anual · 12 meses",
}


def dataframe_display(df):
    formatos = {}

    for col in df.columns:
        # Percentuais têm prioridade: nomes como "Dist Preço→Zona %" também
        # contêm a palavra Preço e não podem ser formatados como valor em R$.
        if "%" in col:
            formatos[col] = st.column_config.NumberColumn(format="%.2f%%")
        elif "Preço" in col or col == "Spot GEX":
            formatos[col] = st.column_config.NumberColumn(format="%.2f")

    st.dataframe(
        df,
        width="stretch",
        hide_index=True,
        column_config=formatos,
        height=min(820, 38 * (len(df) + 1)),
    )


# ======================================================================================
# CABEÇALHO
# ======================================================================================

st.title("GARCH × GEX — CONFLUÊNCIA V5")
st.markdown(
    '<div class="v3-sub">Zonas de interesse • Radar W1 • Walls W2/W3 • GARCH × GEX em janelas móveis de 1, 6 e 12 meses a partir da data-base</div>',
    unsafe_allow_html=True,
)

# V5.3: estado da execução em segundo plano (antes de qualquer botão).
painel_execucao()

payload, cache_error = carregar_cache()

# Quando já existe cache válido, a atualização fica em uma linha própria,
# com botão primário e largura suficiente para permanecer visível no tablet.
# A lógica continua igual: o clique chama o worker com force_gex=True.
atualizar = False
atualizar_precos = False
if payload is not None:
    col_atualizar, col_ultima_atualizacao = st.columns([2, 5])

    with col_atualizar:
        atualizar = st.button(
            "🔄 ATUALIZAR PAINEL",
            type="primary",
            width="stretch",
            key="atualizar_painel",
        )

    with col_ultima_atualizacao:
        atualizar_precos = st.button("Atualizar somente cotações", key="atualizar_precos")
        st.caption(
            f"Última atualização do painel: "
            f"{fmt_momento(payload.get('generated_at'))}"
        )

# O app abre sem disparar o pipeline pesado.
if payload is None:
    st.warning(
        "O painel ainda não possui um cache calculado compatível nesta instância. "
        "A página abriu sem processar a B3 para evitar o travamento do Streamlit Cloud."
    )

    if cache_error not in (None, "CACHE_AUSENTE"):
        st.caption(f"Estado do cache: {cache_error}")

    st.markdown(
        """
<div class="v3-status">
<b>Primeira execução:</b> clique em <b>Preparar painel agora</b>.
O cálculo pesado será feito em um processo separado, com leitura B3 filtrada para os ativos monitorados. O resultado final só substitui
o cache depois que todas as etapas terminarem.
</div>
""",
        unsafe_allow_html=True,
    )

    if st.button("▶ Preparar painel agora", type="primary"):
        ok, mensagem = iniciar_worker(force_gex=False)
        if not ok and mensagem:
            st.warning(mensagem)
        st.rerun()

    st.stop()

if atualizar or atualizar_precos:
    ok, mensagem = iniciar_worker(force_gex=atualizar, quotes_only=atualizar_precos and not atualizar)
    if not ok and mensagem:
        st.warning(mensagem)
    st.rerun()


# ======================================================================================
# RESULTADOS PRONTOS
# ======================================================================================

resultados = payload["resultados"]
btc = payload.get("btc")
erros_worker = payload.get("erros", {})

# Importados somente depois que o cache final existe.
import confluence_core as core
import garch_core as garch
import plotly.graph_objects as go

# Revalidar a idade na abertura/rerun; não apresentar cotação antiga como atual.
try:
    base_stale = pd.Timestamp(payload.get('history_completed_session', '1900-01-01')) < completed_session() or session_lag(payload['gex_reference_date']) > BASE_MAX_SESSIONS
except Exception:
    base_stale = True
if base_stale:
    st.error('Base estrutural defasada ou período GARCH encerrado. Níveis históricos somente para consulta; alertas de preço desativados.')
for res in resultados.values():
    if base_stale or not quote_valid(res.get('Preço atual'),res.get('Momento preço atual')):
        res['Última cotação registrada'] = res.get('Preço atual')
        res['Horário última cotação registrada'] = res.get('Momento preço atual')
        core.atualizar_preco_resultado(res, {'fonte':'N/D — cotação vencida ou base defasada'})
# Timer apenas invalida a leitura vencida. Não faz download automático.
@st.fragment(run_every=60)
def monitor_validade():
    try:
        stale_now = pd.Timestamp(payload.get('history_completed_session','1900-01-01')) < completed_session() or session_lag(payload['gex_reference_date']) > BASE_MAX_SESSIONS
    except Exception:
        stale_now = True
    expired = any(np.isfinite(core.numero_seguro(r.get('Preço atual'))) and not quote_valid(r.get('Preço atual'),r.get('Momento preço atual')) for r in resultados.values())
    if (stale_now and not base_stale) or expired:
        st.rerun()
    st.caption('Validade reavaliada a cada minuto enquanto a sessão está ativa; atualização de cotações é manual.')
monitor_validade()
gc.collect()


# ======================================================================================
# TABELAS / GRÁFICOS / DETALHES
# ======================================================================================

def bandas_garch_do_periodo(ativo_res, periodo):
    """Obtém as bandas GARCH já calculadas e armazenadas no payload, sem recalcular o modelo."""
    periodo = str(periodo).upper()
    for cfg in core.BLOCOS_CONFLUENCIA:
        if cfg["garch_periodo"] == periodo:
            bloco = ativo_res.get("blocos", {}).get(cfg["bloco"], {})
            return bloco.get("bandas")
    return None


def leitura_garch_puro(ativo_res, periodo):
    """Replica apenas a leitura de Banda/Distância/Status do GARCH original sobre bandas já prontas."""
    periodo = str(periodo).upper()

    if periodo == "ANUAL":
        anual = ativo_res.get("anual")
        if not anual:
            return {
                "banda": "SEM DADOS",
                "dist_pct": np.nan,
                "status": "SEM DADOS",
            }
        return {
            "banda": anual.get("rotulo", "SEM DADOS"),
            "dist_pct": core.numero_seguro(anual.get("dist_pct")),
            "status": anual.get("status", "SEM DADOS"),
        }

    preco = core.numero_seguro(ativo_res.get("Preço GARCH"))
    bandas = bandas_garch_do_periodo(ativo_res, periodo)

    if not bandas or not np.isfinite(preco) or preco <= 0:
        return {
            "banda": "SEM DADOS",
            "dist_pct": np.nan,
            "status": "SEM DADOS",
        }

    try:
        status, proxima, distancia, _prioridade = garch.analisar_status(
            preco,
            bandas,
        )
    except Exception as exc:
        print(
            f"[V3 APP] Falha ao ler GARCH puro {periodo}: "
            f"{type(exc).__name__}: {exc}",
            flush=True,
        )
        return {
            "banda": "SEM DADOS",
            "dist_pct": np.nan,
            "status": "SEM DADOS",
        }

    return {
        "banda": proxima,
        "dist_pct": core.numero_seguro(distancia),
        "status": status,
    }


def adicionar_leituras_garch(df, resultados):
    """Adiciona GARCH puro Mensal/Semestral ao radar sem alterar confluências nem o cache."""
    if df.empty or "Ativo" not in df.columns:
        return df

    saida = df.copy()
    mapa = {}

    for ativo, ativo_res in resultados.items():
        mapa[ativo] = {
            "MENSAL": leitura_garch_puro(ativo_res, "MENSAL"),
            "SEMESTRAL": leitura_garch_puro(ativo_res, "SEMESTRAL"),
            "ANUAL": leitura_garch_puro(ativo_res, "ANUAL"),
        }

    for periodo, rotulo in (
        ("MENSAL", "Mensal"),
        ("SEMESTRAL", "Semestral"),
        ("ANUAL", "Anual"),
    ):
        saida[f"{rotulo} · Banda"] = saida["Ativo"].map(
            lambda ativo: mapa.get(ativo, {}).get(periodo, {}).get("banda", "SEM DADOS")
        )
        saida[f"{rotulo} · Dist %"] = saida["Ativo"].map(
            lambda ativo: mapa.get(ativo, {}).get(periodo, {}).get("dist_pct", np.nan)
        )
        saida[f"{rotulo} · Status"] = saida["Ativo"].map(
            lambda ativo: mapa.get(ativo, {}).get(periodo, {}).get("status", "SEM DADOS")
        )

    return saida


def tabela_principal(resultados):
    df = adicionar_leituras_garch(
        core.dataframe_radar(resultados),
        resultados,
    )

    if df.empty:
        return df

    cols = ["Ativo", "Empresa", "Preço atual", "Preço GARCH", "Spot GEX"]
    for cfg, rotulo in zip(core.BLOCOS_CONFLUENCIA, ("Mensal", "Semestral", "Anual")):
        c = cfg["curto"]
        cols += [f"{rotulo} · Banda", f"{rotulo} · Dist %", f"{rotulo} · Status",
                 f"{c} · Principal", f"{c} · Confluência %", f"{c} · Dist Preço→Zona %", f"{c} · Qualidade"]

    return df[[c for c in cols if c in df.columns]]


def _texto_garch_resumido(leitura):
    """Resume a leitura do GARCH puro para uma célula compacta, sem mudar a regra original."""
    if not leitura:
        return "N/D"

    status = str(leitura.get("status", "SEM DADOS") or "SEM DADOS")
    banda = str(leitura.get("banda", "SEM DADOS") or "SEM DADOS")
    dist = core.numero_seguro(leitura.get("dist_pct"))

    if status == "SEM DADOS" or banda == "SEM DADOS":
        return "N/D"

    dist_txt = fmt_pct(dist) if np.isfinite(dist) else "—"

    # O status NORMAL não traz a banda no próprio texto; nos demais estados
    # (PRÓXIMO/ACIMA/ABAIXO), o status original já identifica a região.
    if "NORMAL" in status.upper():
        return f"{status} · banda {banda} · {dist_txt}"

    return f"{status} · {dist_txt}"


def tabela_garch_puro(resultados):
    """Visão separada do GARCH puro Mensal/Semestral/Anual.

    Essa tabela não participa da confluência. Ela apenas reapresenta a leitura
    original Banda/Distância/Status já calculada para cada ativo.
    """
    rows = []
    ordem = core.dataframe_radar(resultados)
    ativos_ordenados = (
        ordem["Ativo"].tolist()
        if not ordem.empty and "Ativo" in ordem.columns
        else list(resultados.keys())
    )

    for ativo in ativos_ordenados:
        ativo_res = resultados[ativo]
        rows.append(
            {
                "Ativo": ativo,
                "Preço GARCH": core.numero_seguro(ativo_res.get("Preço GARCH")),
                "Mensal": _texto_garch_resumido(
                    leitura_garch_puro(ativo_res, "MENSAL")
                ),
                "Semestral": _texto_garch_resumido(
                    leitura_garch_puro(ativo_res, "SEMESTRAL")
                ),
                "Anual": _texto_garch_resumido(
                    leitura_garch_puro(ativo_res, "ANUAL")
                ),
            }
        )

    return pd.DataFrame(rows)


def _alerta_posicao_estrutura_w1(ativo_res, bloco_nome):
    """Gera alerta somente com a Principal W1 que produziu a Conf % da célula.

    A Principal já foi filtrada pelo confluence_core:
    - Put W1 × banda inferior;
    - Call W1 × banda superior.

    Isso impede misturar, na mesma célula, uma Conf % de Call W1 com um
    aviso calculado a partir de outra Put W1.
    """
    if not isinstance(ativo_res, dict):
        return ""

    bloco = ativo_res.get("blocos", {}).get(bloco_nome)
    if not isinstance(bloco, dict):
        return ""

    principal = bloco.get("principal")
    if not isinstance(principal, dict):
        return ""

    preco_atual = core.numero_seguro(ativo_res.get("Preço atual"))
    nivel_wall = core.numero_seguro(principal.get("Nível Wall/Região"))
    nivel_banda = core.numero_seguro(principal.get("Nível banda"))

    if not (
        np.isfinite(preco_atual)
        and preco_atual > 0
        and np.isfinite(nivel_wall)
        and np.isfinite(nivel_banda)
    ):
        return ""

    wall = str(principal.get("Wall/Região GEX", "") or "").strip()
    banda = str(principal.get("Banda GARCH", "") or "").strip()

    if wall.startswith("Put W1") and banda in {"-1,5σ", "-2σ"}:
        if preco_atual < nivel_wall and preco_atual < nivel_banda:
            return f"🔻 ABAIXO PUT W1 E {banda}"
        return ""

    if wall.startswith("Call W1") and banda in {"+1,5σ", "+2σ"}:
        if preco_atual > nivel_wall and preco_atual > nivel_banda:
            return f"🔺 ACIMA CALL W1 E {banda}"
        return ""

    return ""


def _texto_confluencia_radar(conf_pct, dist_preco_pct, alerta_estrutura=""):
    """Texto operacional de uma célula do Radar W1.

    Conf = distância Banda GARCH ↔ W1, normalizada pelo Spot GEX.
    Dist. zona = distância do Preço atual independente até a zona Banda↔W1.
    O alvo aparece somente quando o Preço atual está dentro da zona.
    """
    conf = core.numero_seguro(conf_pct)
    dist_preco = core.numero_seguro(dist_preco_pct)
    alerta_estrutura = str(alerta_estrutura or "").strip()

    if not np.isfinite(conf):
        return "N/D"

    conf_txt = fmt_pct(conf, 3 if 0.995 <= conf < 1 else 2)
    partes = [f"Conf {conf_txt}"]

    # Limiar solicitado apenas como aviso visual. A fórmula e a ordenação
    # da Confluência % permanecem exatamente as mesmas.
    if float(conf) < 1.0:
        partes.append("⭐ CONF <1%")

    if np.isfinite(dist_preco):
        if np.isclose(dist_preco, 0.0, atol=1e-12, rtol=0.0):
            partes.append("🎯 PREÇO DENTRO DA ZONA")
        else:
            partes.append(f"Dist. zona {fmt_pct(dist_preco)}")
    else:
        partes.append("Dist. zona N/D")

    if alerta_estrutura:
        partes.append(alerta_estrutura)

    return " · ".join(partes)


def tabela_radar_w1(resultados):
    """Radar operacional enxuto: Ativo, Preço atual e os três horizontes W1.

    A tabela técnica completa continua preservada em tabela_principal().
    """
    base = core.dataframe_radar(resultados)

    if base.empty:
        return base, base

    visual = pd.DataFrame(index=base.index)
    visual["Ativo"] = base["Ativo"]
    visual["Preço atual"] = pd.to_numeric(base["Preço atual"], errors="coerce")

    mapa = tuple((ROTULO_RADAR[cfg["bloco"]], cfg["curto"], cfg["bloco"]) for cfg in core.BLOCOS_CONFLUENCIA)

    metricas = pd.DataFrame(index=base.index)

    for coluna_visual, prefixo, bloco_nome in mapa:
        conf_col = f"{prefixo} · Confluência %"
        preco_col = f"{prefixo} · Dist Preço→Zona %"

        conf = (
            pd.to_numeric(base[conf_col], errors="coerce")
            if conf_col in base.columns
            else pd.Series(np.nan, index=base.index, dtype=float)
        )
        dist_preco = (
            pd.to_numeric(base[preco_col], errors="coerce")
            if preco_col in base.columns
            else pd.Series(np.nan, index=base.index, dtype=float)
        )

        alertas_estrutura = [
            _alerta_posicao_estrutura_w1(
                resultados.get(str(ativo), {}),
                bloco_nome,
            )
            for ativo in base["Ativo"]
        ]

        visual[coluna_visual] = [
            _texto_confluencia_radar(c, d, alerta)
            for c, d, alerta in zip(conf, dist_preco, alertas_estrutura)
        ]

        metricas[f"{coluna_visual} · conf"] = conf
        metricas[f"{coluna_visual} · preco"] = dist_preco
        metricas[f"{coluna_visual} · alerta"] = alertas_estrutura

    return visual, metricas


def _css_confluencia_radar(conf, alerta_estrutura=""):
    """Destaque visual contínuo da Conf %, com contorno só no alerta estrutural.

    O fundo verde continua dependendo exclusivamente da Confluência %, sem
    faixas, classes ou novo score. O contorno amarelo não representa mais
    Preço dentro da zona: ele aparece somente quando a mesma célula possui
    aviso estrutural 🔻 ABAIXO... ou 🔺 ACIMA....
    """
    conf = core.numero_seguro(conf)
    alerta_estrutura = str(alerta_estrutura or "").strip()

    if not np.isfinite(conf):
        return "color: rgba(245,247,250,0.45);"

    # Transformação monotônica apenas visual. Valores muito distantes perdem
    # rapidamente o fundo verde; não há cortes, classes ou novo score.
    distancia = max(float(conf), 0.0)
    intensidade = 1.0 / (1.0 + distancia)
    alpha = 0.02 + 0.58 * intensidade
    peso = int(round(600 + 200 * intensidade))

    css = (
        "background-color: rgba(46, 204, 113, "
        f"{alpha:.3f}); color: #F5F7FA; font-weight: {peso};"
    )

    # O amarelo destaca somente os avisos direcionais já calculados pela
    # _alerta_posicao_estrutura_w1(). 🎯 PREÇO DENTRO DA ZONA e ⭐ CONF <1%
    # permanecem apenas como informação textual.
    if alerta_estrutura.startswith("🔻") or alerta_estrutura.startswith("🔺"):
        css += " box-shadow: inset 0 0 0 2px rgba(247,201,72,0.95);"

    return css


def dataframe_radar_w1(resultados):
    """Renderiza o Radar W1 completo, responsivo e sem scroll horizontal.

    Mantém exatamente os textos, métricas e destaques já calculados. A única
    mudança é de apresentação: usa uma tabela HTML com largura fixa de 100%,
    quebra automática de linha e altura variável por célula, evitando corte,
    sobreposição de colunas e necessidade de rolagem horizontal no tablet.
    """
    visual, metricas = tabela_radar_w1(resultados)

    if visual.empty:
        st.info("SEM DADOS no Radar W1.")
        return

    colunas_horizonte = tuple(ROTULO_RADAR[cfg["bloco"]] for cfg in core.BLOCOS_CONFLUENCIA)

    linhas_html = []

    for idx, row in visual.iterrows():
        ativo = html.escape(str(row.get("Ativo", "")))
        preco_atual = fmt_num(row.get("Preço atual"))

        celulas_horizonte = []

        for coluna in colunas_horizonte:
            texto = html.escape(str(row.get(coluna, "N/D")))
            conf = metricas.loc[idx, f"{coluna} · conf"]
            alerta_estrutura = metricas.loc[idx, f"{coluna} · alerta"]
            estilo = _css_confluencia_radar(conf, alerta_estrutura)

            celulas_horizonte.append(
                f'<td class="radar-v3-horizonte" style="{estilo}">{texto}</td>'
            )

        linhas_html.append(
            "<tr>"
            f'<td class="radar-v3-ativo">{ativo}</td>'
            f'<td class="radar-v3-preco">{html.escape(preco_atual)}</td>'
            + "".join(celulas_horizonte)
            + "</tr>"
        )

    tabela_html = f"""
    <div class="radar-v3-wrap">
      <table class="radar-v3-table">
        <colgroup>
          <col class="radar-v3-col-ativo">
          <col class="radar-v3-col-preco">
          <col class="radar-v3-col-horizonte">
          <col class="radar-v3-col-horizonte">
          <col class="radar-v3-col-horizonte">
        </colgroup>
        <thead>
          <tr>
            <th>Ativo</th>
            <th>Preço atual</th>
            {''.join(f'<th>{html.escape(c)}</th>' for c in colunas_horizonte)}
          </tr>
        </thead>
        <tbody>
          {''.join(linhas_html)}
        </tbody>
      </table>
    </div>

    <style>
      .radar-v3-wrap {{
        width: 100%;
        max-width: 100%;
        overflow: visible;
        margin: 0;
        padding: 0;
      }}

      .radar-v3-table {{
        width: 100%;
        max-width: 100%;
        table-layout: fixed;
        border-collapse: collapse;
        border-spacing: 0;
        background: #0E1117;
        color: #F5F7FA;
        font-size: clamp(0.72rem, 1.05vw, 0.92rem);
        line-height: 1.32;
      }}

      .radar-v3-table th,
      .radar-v3-table td {{
        border: 1px solid rgba(128, 128, 128, 0.24);
        padding: 0.54rem 0.58rem;
        vertical-align: middle;
        white-space: normal !important;
        overflow: visible !important;
        text-overflow: clip !important;
        overflow-wrap: anywhere;
        word-break: normal;
        height: auto !important;
      }}

      .radar-v3-table th {{
        background: #1B1F27;
        color: rgba(245,247,250,0.74);
        text-align: left;
        font-weight: 500;
      }}

      .radar-v3-col-ativo {{
        width: 7%;
      }}

      .radar-v3-col-preco {{
        width: 9%;
      }}

      .radar-v3-col-horizonte {{
        width: 28%;
      }}

      .radar-v3-ativo {{
        font-weight: 500;
      }}

      .radar-v3-preco {{
        text-align: right;
        font-variant-numeric: tabular-nums;
        white-space: nowrap !important;
      }}

      .radar-v3-horizonte {{
        text-align: left;
      }}

      @media (max-width: 1100px) {{
        .radar-v3-table {{
          font-size: 0.76rem;
          line-height: 1.28;
        }}

        .radar-v3-table th,
        .radar-v3-table td {{
          padding: 0.46rem 0.42rem;
        }}

        .radar-v3-col-ativo {{
          width: 7%;
        }}

        .radar-v3-col-preco {{
          width: 10%;
        }}

        .radar-v3-col-horizonte {{
          width: 27.67%;
        }}
      }}

      @media (max-width: 800px) {{
        .radar-v3-table {{
          font-size: 0.68rem;
          line-height: 1.24;
        }}

        .radar-v3-table th,
        .radar-v3-table td {{
          padding: 0.38rem 0.34rem;
        }}
      }}
    </style>
    """

    st.markdown(
        tabela_html,
        unsafe_allow_html=True,
    )


def tabela_secundaria(resultados):
    df = core.dataframe_radar(resultados)

    if df.empty:
        return df

    cols = [
        "Ativo", "Empresa", "Preço atual", "Preço GARCH", "Spot GEX",
    ] + [f"{cfg['curto']} · {sufixo}" for cfg in core.BLOCOS_CONFLUENCIA for sufixo in ("Secundária", "Sec %")]

    return df[[c for c in cols if c in df.columns]]


def grafico_niveis(ativo_res, bloco_nome):
    """Mapa vertical dos níveis, incluindo Preço atual, Spot GEX e Preço GARCH."""
    bloco = ativo_res["blocos"][bloco_nome]
    preco_atual = core.numero_seguro(ativo_res.get("Preço atual"))
    spot = core.numero_seguro(ativo_res.get("Spot GEX"))
    preco_garch = core.numero_seguro(ativo_res.get("Preço GARCH"))
    momento_preco_atual = ativo_res.get("Momento preço atual", pd.NaT)
    fonte_preco_atual = str(ativo_res.get("Fonte preço atual", "N/D") or "N/D")
    bandas = bloco.get("bandas") or {}
    p = bloco.get("principal")
    s = bloco.get("secundaria")

    # Paleta explícita para não depender do tema automático do Plotly/Streamlit.
    cor_fundo = "#0E1117"
    cor_texto = "#F5F7FA"
    cor_grid = "rgba(255,255,255,0.10)"
    cor_garch = "#D0D7DE"
    cor_principal = "#FFB000"
    cor_secundaria = "#B388FF"
    cor_spot = "#4CC9F0"
    cor_preco_atual = "#FFFFFF"
    cor_preco_garch = "#2DE2A6"

    fig = go.Figure()
    niveis_validos = []

    # Quatro bandas do GARCH do período selecionado.
    for rotulo, chave in BANDAS_COMPARADAS:
        nivel = core.numero_seguro(bandas.get(chave))
        if not np.isfinite(nivel):
            continue

        niveis_validos.append(nivel)

        fig.add_shape(
            type="line",
            xref="paper",
            yref="y",
            x0=0.08,
            x1=0.92,
            y0=nivel,
            y1=nivel,
            line=dict(
                color=cor_garch,
                width=2,
                dash="dot",
            ),
            opacity=0.82,
            layer="below",
        )

        fig.add_annotation(
            x=0.98,
            xref="paper",
            y=nivel,
            yref="y",
            text=f"GARCH {rotulo} · {fmt_num(nivel)}",
            showarrow=False,
            xanchor="right",
            yanchor="bottom",
            font=dict(color=cor_garch, size=12),
            bgcolor="rgba(14,17,23,0.88)",
            borderpad=2,
        )

    principal_nivel = np.nan
    secundaria_nivel = np.nan

    if p:
        principal_nivel = core.numero_seguro(p.get("Nível Wall/Região"))
        if np.isfinite(principal_nivel):
            niveis_validos.append(principal_nivel)
            fig.add_shape(
                type="line",
                xref="paper",
                yref="y",
                x0=0.06,
                x1=0.94,
                y0=principal_nivel,
                y1=principal_nivel,
                line=dict(color=cor_principal, width=4),
                layer="above",
            )

    if s:
        secundaria_nivel = core.numero_seguro(s.get("Nível Wall/Região"))
        if np.isfinite(secundaria_nivel):
            niveis_validos.append(secundaria_nivel)
            fig.add_shape(
                type="line",
                xref="paper",
                yref="y",
                x0=0.06,
                x1=0.94,
                y0=secundaria_nivel,
                y1=secundaria_nivel,
                line=dict(color=cor_secundaria, width=3, dash="dash"),
                layer="above",
            )

    if np.isfinite(spot):
        niveis_validos.append(spot)
        fig.add_trace(
            go.Scatter(
                x=[0.30],
                y=[spot],
                mode="markers",
                name="Spot GEX",
                marker=dict(
                    size=14,
                    color=cor_spot,
                    line=dict(color=cor_fundo, width=2),
                ),
                hovertemplate=f"Spot GEX: {fmt_num(spot)}<extra></extra>",
            )
        )

    if np.isfinite(preco_atual):
        niveis_validos.append(preco_atual)
        hover_atual = (
            f"Preço atual: {fmt_num(preco_atual)}"
            f"<br>Fonte: {fonte_preco_atual}"
            f"<br>Momento: {fmt_momento(momento_preco_atual)}"
            "<extra></extra>"
        )
        fig.add_trace(
            go.Scatter(
                x=[0.50],
                y=[preco_atual],
                mode="markers",
                name="Preço atual",
                marker=dict(
                    size=17,
                    symbol="star",
                    color=cor_preco_atual,
                    line=dict(color=cor_fundo, width=2),
                ),
                hovertemplate=hover_atual,
            )
        )

    if np.isfinite(preco_garch):
        niveis_validos.append(preco_garch)
        fig.add_trace(
            go.Scatter(
                x=[0.70],
                y=[preco_garch],
                mode="markers",
                name="Preço GARCH",
                marker=dict(
                    size=13,
                    symbol="diamond",
                    color=cor_preco_garch,
                    line=dict(color=cor_fundo, width=2),
                ),
                hovertemplate=f"Preço GARCH: {fmt_num(preco_garch)}<extra></extra>",
            )
        )

    # Enquadramento vertical somente com os níveis realmente existentes.
    if niveis_validos:
        minimo = float(min(niveis_validos))
        maximo = float(max(niveis_validos))
        amplitude = maximo - minimo
        referencia = max(abs(minimo), abs(maximo), 1.0)
        margem = max(amplitude * 0.08, referencia * 0.015)
        if amplitude <= 0:
            margem = max(referencia * 0.03, 0.50)
        faixa_y = [minimo - margem, maximo + margem]
    else:
        faixa_y = None

    amplitude_rotulos = (
        float(max(niveis_validos) - min(niveis_validos))
        if len(niveis_validos) >= 2
        else 0.0
    )
    limiar_proximidade = max(amplitude_rotulos * 0.035, 0.05)

    principal_shift = 0
    secundaria_shift = 0
    if (
        np.isfinite(principal_nivel)
        and np.isfinite(secundaria_nivel)
        and abs(principal_nivel - secundaria_nivel) <= limiar_proximidade
    ):
        principal_shift = 14
        secundaria_shift = -14

    if np.isfinite(principal_nivel):
        fig.add_annotation(
            x=0.02,
            xref="paper",
            y=principal_nivel,
            yref="y",
            text=f"Principal {p['Wall/Região GEX']} · {fmt_num(principal_nivel)}",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
            yshift=principal_shift,
            font=dict(color=cor_principal, size=12),
            bgcolor="rgba(14,17,23,0.92)",
            bordercolor=cor_principal,
            borderwidth=1,
            borderpad=3,
        )

    if np.isfinite(secundaria_nivel):
        fig.add_annotation(
            x=0.02,
            xref="paper",
            y=secundaria_nivel,
            yref="y",
            text=f"Secundária {s['Wall/Região GEX']} · {fmt_num(secundaria_nivel)}",
            showarrow=False,
            xanchor="left",
            yanchor="middle",
            yshift=secundaria_shift,
            font=dict(color=cor_secundaria, size=12),
            bgcolor="rgba(14,17,23,0.92)",
            bordercolor=cor_secundaria,
            borderwidth=1,
            borderpad=3,
        )

    # X distintos reduzem sobreposição mesmo quando os três preços são muito próximos.
    if np.isfinite(spot):
        fig.add_annotation(
            x=0.30,
            y=spot,
            text=f"Spot GEX · {fmt_num(spot)}",
            showarrow=False,
            yshift=-20,
            font=dict(color=cor_spot, size=12),
            bgcolor="rgba(14,17,23,0.88)",
            borderpad=2,
        )

    if np.isfinite(preco_atual):
        fig.add_annotation(
            x=0.50,
            y=preco_atual,
            text=f"Preço atual · {fmt_num(preco_atual)}",
            showarrow=False,
            yshift=24,
            font=dict(color=cor_preco_atual, size=12),
            bgcolor="rgba(14,17,23,0.88)",
            borderpad=2,
        )

    if np.isfinite(preco_garch):
        fig.add_annotation(
            x=0.70,
            y=preco_garch,
            text=f"Preço GARCH · {fmt_num(preco_garch)}",
            showarrow=False,
            yshift=-20,
            font=dict(color=cor_preco_garch, size=12),
            bgcolor="rgba(14,17,23,0.88)",
            borderpad=2,
        )

    fig.update_xaxes(
        visible=False,
        range=[0.0, 1.0],
        fixedrange=True,
    )

    fig.update_yaxes(
        title="Preço",
        range=faixa_y,
        gridcolor=cor_grid,
        gridwidth=1,
        zeroline=False,
        tickfont=dict(color=cor_texto, size=12),
        title_font=dict(color=cor_texto, size=13),
        automargin=True,
    )

    fig.update_layout(
        title=dict(
            text=f"{ativo_res['Ativo']} — {bloco_nome}",
            font=dict(color=cor_texto, size=18),
            x=0.01,
            xanchor="left",
        ),
        height=540,
        margin=dict(l=60, r=28, t=65, b=25),
        paper_bgcolor=cor_fundo,
        plot_bgcolor=cor_fundo,
        font=dict(color=cor_texto),
        showlegend=False,
        hovermode="closest",
    )

    return fig


def render_item(titulo, item):
    st.markdown(f"#### {titulo}")

    if not item:
        st.info("SEM DADOS para este bloco.")
        return

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Confluência GARCH × GEX",
        fmt_pct(item["Diferença Wall↔Banda %"], 3),
    )

    c2.metric(
        "Distância do preço atual à zona",
        fmt_pct(item.get("Dist Preço→Zona %"), 3),
    )

    c3.metric(
        "Qualidade GEX",
        f"{fmt_num(item['Qualidade GEX'],1)} · {item['Classe qualidade']}",
    )

    c4.metric(
        "Wall / Região",
        item["Wall/Região GEX"],
    )

    st.markdown(
        f"""
<div class="v3-note">
<b>{item['Banda GARCH']}</b> em <b>{fmt_num(item['Nível banda'])}</b>
&nbsp; × &nbsp;
<b>{item['Wall/Região GEX']}</b> em <b>{fmt_num(item['Nível Wall/Região'])}</b><br>
Preço atual: <b>{fmt_num(item.get('Preço atual'))}</b>
&nbsp; | &nbsp; Zona: <b>{fmt_num(item['Zona inferior'])}</b> a <b>{fmt_num(item['Zona superior'])}</b>
&nbsp; | &nbsp; Centro: <b>{fmt_num(item['Centro da zona'])}</b>
&nbsp; | &nbsp; {item.get('Posição da zona vs Preço', 'SEM DADOS')}
</div>
""",
        unsafe_allow_html=True,
    )

    d1, d2, d3, d4 = st.columns(4)

    d1.metric(
        "Participação Call",
        fmt_pct(item.get("Participação Call %")),
    )

    d2.metric(
        "Participação Put",
        fmt_pct(item.get("Participação Put %")),
    )

    d3.metric(
        "Gross Gamma Call",
        fmt_gamma(item.get("Gross Gamma Call")),
    )

    d4.metric(
        "Gross Gamma Put",
        fmt_gamma(item.get("Gross Gamma Put")),
    )


def gerar_zip_csv(resultados):
    principal = core.dataframe_detalhes(
        resultados,
        "PRINCIPAL W1",
    )

    secundaria = core.dataframe_detalhes(
        resultados,
        "SECUNDÁRIA W2/W3",
    )

    todas = core.dataframe_todas_comparacoes(
        resultados,
    )

    radar = adicionar_leituras_garch(
        core.dataframe_radar(resultados),
        resultados,
    )

    buffer = io.BytesIO()

    with zipfile.ZipFile(
        buffer,
        "w",
        zipfile.ZIP_DEFLATED,
    ) as z:
        z.writestr(
            "radar_v5.csv",
            radar.to_csv(index=False).encode("utf-8-sig"),
        )

        z.writestr(
            "principal_w1.csv",
            principal.to_csv(index=False).encode("utf-8-sig"),
        )

        z.writestr(
            "secundaria_w2_w3.csv",
            secundaria.to_csv(index=False).encode("utf-8-sig"),
        )

        z.writestr(
            "todas_comparacoes.csv",
            todas.to_csv(index=False).encode("utf-8-sig"),
        )

    return buffer.getvalue()


# ======================================================================================
# STATUS DA BASE
# ======================================================================================

gex_date = pd.Timestamp(payload["gex_reference_date"])
generated_at = pd.Timestamp(payload["generated_at"])

st.caption(
    f"Base GEX: fechamento B3 {gex_date.strftime('%d/%m/%Y')} • "
    f"Painel calculado em {generated_at.strftime('%d/%m/%Y %H:%M')} • "
    f"Confluência = distância entre Banda GARCH e Wall/Região GEX."
)

if erros_worker:
    st.warning(
        f"{len(erros_worker)} ativo(s) tiveram erro parcial na última atualização. "
        "Os demais resultados válidos foram preservados."
    )
    with st.expander("Ver erro(s) parcial(is) da última atualização", expanded=False):
        for ativo_erro, mensagem_erro in erros_worker.items():
            st.code(f"{ativo_erro}: {mensagem_erro}", language="text")


# ======================================================================================
# ABAS
# ======================================================================================

tab0, tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    [
        "Zonas de interesse",
        "Radar W1",
        "Walls W2/W3",
        "Detalhar ativo",
        "Como funciona",
        "Auditoria dos dados",
        "Validação GARCH",
    ]
)


with tab0:
    import zonas_core as zonas

    def _preco_referencia(res):
        """Preço para as zonas: cotação ao vivo válida; fora dela, o último preço real
        obtido no cálculo (Preço GARCH), com a origem indicada. Nada é estimado."""
        vivo = core.numero_seguro(res.get("Preço atual"))
        if np.isfinite(vivo) and vivo > 0:
            return vivo, f"ao vivo {fmt_momento(res.get('Momento preço atual'))[-5:]}"
        ultimo = core.numero_seguro(res.get("Preço GARCH"))
        if np.isfinite(ultimo) and ultimo > 0:
            return ultimo, f"último fechamento {fmt_data(res.get('Momento preço GARCH'))}"
        return np.nan, "N/D"

    def _encurtar(texto):
        trocas = (("GARCH Mensal", "GARCH 1M"), ("GARCH Semestral", "GARCH 6M"), ("GARCH Anual", "GARCH 12M"),
                  ("Gamma Flip", "Flip"), (" + ", " · "))
        for a, b in trocas:
            texto = str(texto).replace(a, b)
        return texto

    def _tipo_zona(papel, lado):
        papel = str(papel)
        put = "Put" in str(lado)
        if papel.startswith("OPORTUNIDADE"):
            return "✅⬇️ Oportunidade: rompeu Put Wall + banda inferior" if put else "✅⬆️ Oportunidade: rompeu Call Wall + banda superior"
        if papel == "NA ZONA":
            return "🎯 Na zona (Put)" if put else "🎯 Na zona (Call)"
        if papel.startswith("AGUARDANDO"):
            return "⏳ Aguardando (zona Put abaixo)" if put else "⏳ Aguardando (zona Call acima)"
        return "N/D"

    st.subheader("Zonas de interesse")
    st.caption(
        "Zona = Wall GEX e banda GARCH do MESMO período e do mesmo lado, juntas "
        "(1 mês × banda Mensal, 6 meses × Semestral, 12 meses × Anual; Put com banda inferior, Call com superior). "
        "✅ Oportunidade = preço rompeu para baixo a Put Wall e a banda inferior do período, "
        "ou para cima a Call Wall e a banda superior do período. "
        "Ordem: oportunidades, preço na zona, depois as demais pela distância. Não é ordem de compra/venda."
    )
    z1, z2, z3 = st.columns(3)
    tolerancia = z1.number_input(
        "Largura máx. da zona (% do preço)", min_value=0.05, max_value=10.0,
        value=float(zonas.TOLERANCIA_PADRAO_PCT), step=0.05, format="%.2f", key="zona_tol",
        help="Níveis a até esta distância entre si formam uma zona (medida pelo Spot GEX).",
    )
    dist_max = z2.number_input(
        "Mostrar zonas a até X% do preço (0 = todas)", min_value=0.0, max_value=100.0,
        value=0.0, step=0.5, format="%.1f", key="zona_dist",
    )
    stop_mult = z3.number_input(
        "Folga do stop (× ATR14)", min_value=0.0, max_value=5.0,
        value=float(zonas.STOP_ATR_MULT_PADRAO), step=0.1, format="%.1f", key="zona_stop",
        help="Usado só na tabela de detalhes (entrada/stop/alvo). Política ajustável, não calibrada.",
    )

    resultados_zona, fonte_preco = {}, {}
    for _ativo, _res in resultados.items():
        _p, _f = _preco_referencia(_res)
        _copia = dict(_res)
        _copia["Preço atual"] = _p
        resultados_zona[_ativo] = _copia
        fonte_preco[_ativo] = _f

    df_zonas = zonas.dataframe_zonas(resultados_zona, tolerancia, stop_mult)
    if df_zonas.empty:
        st.info(
            "Nenhuma zona: não há banda GARCH e Wall GEX do mesmo lado dentro da largura escolhida. "
            "Aumente a largura máxima para ver confluências mais folgadas."
        )
    else:
        if dist_max > 0:
            df_zonas = df_zonas[pd.to_numeric(df_zonas["Dist Preço→Zona %"], errors="coerce").le(dist_max)]
        ativos_sel = st.multiselect("Filtrar ativos", sorted(df_zonas["Ativo"].dropna().unique()), key="zona_ativos")
        if ativos_sel:
            df_zonas = df_zonas[df_zonas["Ativo"].isin(ativos_sel)]

        cadastro_b3 = (payload.get("gex_metadata") or {}).get("asset_registry") or {}

        def _o_que_e(ativo):
            info = cadastro_b3.get(ativo)
            if not info:
                return "N/D (recalcule o painel)" if not cadastro_b3 else "N/D no cadastro B3"
            empresa = info.get("empresa") or "nome N/D"
            return f"{info.get('tipo', 'N/D')} · {empresa}"

        rapida = pd.DataFrame({
            "Ativo": df_zonas["Ativo"],
            "O que é (cadastro B3)": [_o_que_e(a) for a in df_zonas["Ativo"]],
            "Preço": [fmt_num(v) for v in df_zonas["Preço atual"]],
            "Zona": [f"{_tipo_zona(p, l)}" for p, l in zip(df_zonas["Papel da zona"], df_zonas["Lado da estrutura"])],
            "Período": df_zonas["Período"],
            "Faixa (R$)": [f"{fmt_num(a)} – {fmt_num(b)}" for a, b in zip(df_zonas["Zona inferior"], df_zonas["Zona superior"])],
            "Distância": [
                (f"passou {fmt_pct(v)}" if str(pz).startswith("OPORTUNIDADE") else fmt_pct(v))
                for v, pz in zip(df_zonas["Dist Preço→Zona %"], df_zonas["Papel da zona"])
            ],
            "Força": [f"{int(n)} fontes" + (" · W1" if w1 else "") for n, w1 in zip(df_zonas["Fontes"], df_zonas["Tem W1"])],
            "Composição": [_encurtar(c) for c in df_zonas["Componentes"]],
        })
        st.caption(f"{len(rapida)} zona(s). Preço: cotação ao vivo quando válida; fora do pregão, o último preço disponível (ver detalhes).")
        st.dataframe(rapida, width="stretch", hide_index=True, height=min(820, 38 * (len(rapida) + 1)))

        with st.expander("Detalhes: entrada, stop, alvo e risco/retorno de referência", expanded=False):
            det = pd.DataFrame({
                "Ativo": df_zonas["Ativo"],
                "Faixa (R$)": [f"{fmt_num(a)} – {fmt_num(b)}" for a, b in zip(df_zonas["Zona inferior"], df_zonas["Zona superior"])],
                "Preço usado": [f"{fmt_num(p)} ({fonte_preco.get(a, 'N/D')})" for a, p in zip(df_zonas["Ativo"], df_zonas["Preço atual"])],
                "Entrada": [fmt_num(v) for v in df_zonas["Entrada ref."]],
                "Stop": [fmt_num(v) for v in df_zonas["Stop ref."]],
                "Alvo": [fmt_num(v) for v in df_zonas["Alvo ref."]],
                "Retorno/Risco": [fmt_num(v) for v in df_zonas["Retorno/Risco"]],
                "Alvo vem de": [_encurtar(v) for v in df_zonas["Alvo (zona oposta)"]],
            })
            st.dataframe(det, width="stretch", hide_index=True, height=min(820, 38 * (len(det) + 1)))
            st.caption(
                "Entrada = borda da zona mais próxima do preço (ou o preço, se já está dentro). "
                "Stop = borda oposta ± folga × ATR14 (média simples do True Range de 14 pregões). "
                "Alvo = centro da zona de confluência mais próxima do outro lado do preço. Geometria, não previsão."
            )
        st.download_button(
            "Baixar zonas (CSV completo)", df_zonas.to_csv(index=False).encode("utf-8-sig"),
            "zonas_interesse_v5.csv", "text/csv", key="zona_csv",
        )

    def _posicao_garch(preco, b):
        """Posição do preço em relação às bandas de um horizonte (só comparação, sem estimar)."""
        niveis = {
            "−2σ": core.numero_seguro(b.get("menos_2")), "−1,5σ": core.numero_seguro(b.get("menos_15")),
            "+1,5σ": core.numero_seguro(b.get("mais_15")), "+2σ": core.numero_seguro(b.get("mais_2")),
        }
        if not np.isfinite(preco) or preco <= 0 or not all(np.isfinite(v) for v in niveis.values()):
            return "N/D", "N/D"
        m2, m15, p15, p2 = niveis["−2σ"], niveis["−1,5σ"], niveis["+1,5σ"], niveis["+2σ"]
        if preco < m2:
            pos = "⬇️ Abaixo de −2σ"
        elif preco < m15:
            pos = "🟢 Entre −2σ e −1,5σ"
        elif preco <= p15:
            pos = "⚪ Dentro (−1,5σ a +1,5σ)"
        elif preco <= p2:
            pos = "🔴 Entre +1,5σ e +2σ"
        else:
            pos = "⬆️ Acima de +2σ"
        nome, nivel = min(niveis.items(), key=lambda kv: abs(kv[1] - preco))
        dist = (nivel - preco) / preco * 100.0
        lado = "acima do preço" if dist > 0 else ("abaixo do preço" if dist < 0 else "no preço")
        return pos, f"{nome} ({fmt_num(nivel)}) · {fmt_pct(abs(dist))} {lado}"

    with st.expander("Bandas GARCH por ativo — onde o preço está em cada horizonte", expanded=False):
        st.caption(
            "Para cada ativo e horizonte (1, 6 e 12 meses a partir da data-base): o preço usado "
            "(ao vivo ou último fechamento), em que faixa ele está em relação às bandas e qual banda "
            "está mais perto, com a distância. Só GARCH; não mede confluência com GEX. "
            "Monte Carlo: 2.000 simulações com os choques reais do próprio ativo (mesmo ajuste GARCH(2,2), sem tendência), "
            "faixas com a mesma probabilidade das bandas. É informação extra: as zonas continuam usando as bandas ±kσ."
        )
        linhas_b = []
        for _ativo, _res in resultados.items():
            _p, _f = _preco_referencia(_res)
            for _per, _rot in (("MENSAL", "1 mês"), ("SEMESTRAL", "6 meses"), ("ANUAL", "12 meses")):
                _b = bandas_garch_do_periodo(_res, _per)
                if not _b:
                    continue
                _pos, _prox = _posicao_garch(_p, _b)
                linhas_b.append({
                    "Ativo": _ativo, "Horizonte": _rot,
                    "Preço": f"{fmt_num(_p)} ({_f})",
                    "Posição do preço": _pos,
                    "Banda mais próxima": _prox,
                    "−2σ": fmt_num(_b.get("menos_2")), "−1,5σ": fmt_num(_b.get("menos_15")),
                    "+1,5σ": fmt_num(_b.get("mais_15")), "+2σ": fmt_num(_b.get("mais_2")),
                    "Base": f"{fmt_num(_b.get('preco_base'))} ({fmt_data(_b.get('periodo_inicio'))})",
                    "Até": fmt_data(_b.get("periodo_fim")),
                    "σ do horizonte": fmt_pct(_b.get("vol_pct")),
                    "Monte Carlo 86,6% (≈ ±1,5σ)": (f"{fmt_num((_b.get('mc') or {}).get('faixa_15', (None, None))[0])} – "
                                                    f"{fmt_num((_b.get('mc') or {}).get('faixa_15', (None, None))[1])}") if (_b.get('mc') or {}).get('faixa_15') else "N/D",
                    "Monte Carlo 95,4% (≈ ±2σ)": (f"{fmt_num(_b['mc']['faixa_2'][0])} – {fmt_num(_b['mc']['faixa_2'][1])}") if (_b.get('mc') or {}).get('faixa_2') else "N/D",
                    "Monte Carlo mediana": fmt_num((_b.get('mc') or {}).get('mediana')) if (_b.get('mc') or {}).get('mediana') else "N/D",
                    "Treino GARCH(2,2)": f"{_b.get('treino_anos', 10)} anos" + (" (10 anos rejeitado)" if _b.get("motivo_reajuste") else ""),
                })
        if linhas_b:
            df_b = pd.DataFrame(linhas_b)
            ativos_b = st.multiselect("Filtrar ativos (bandas)", sorted(df_b["Ativo"].unique()), key="banda_ativos")
            if ativos_b:
                df_b = df_b[df_b["Ativo"].isin(ativos_b)]
            if st.checkbox("Mostrar só horizontes com preço fora da faixa ±1,5σ", key="banda_fora"):
                df_b = df_b[~df_b["Posição do preço"].str.startswith(("⚪", "N/D"))]
            st.dataframe(df_b, width="stretch", hide_index=True, height=min(820, 38 * (len(df_b) + 1)))
        else:
            st.info("Nenhuma banda GARCH válida no cache.")


with tab1:
    st.subheader("Radar W1 — visão rápida")

    dataframe_radar_w1(resultados)

    with st.expander(
        "Ver GARCH puro — Mensal / Semestral / Anual",
        expanded=False,
    ):
        st.caption(
            "Esta leitura é somente do GARCH em relação ao Preço GARCH. "
            "Ela não mede confluência com GEX e pode apontar uma banda diferente da banda usada na confluência."
        )
        dataframe_display(
            tabela_garch_puro(resultados)
        )

    with st.expander(
        "Ver tabela técnica completa do Radar W1",
        expanded=False,
    ):
        st.caption(
            "Preserva Banda/Dist/Status do GARCH puro, W1 escolhida, Confluência %, "
            "Distância Preço atual→Zona, Qualidade e os três blocos Mensal/Semestral/Anual."
        )
        dataframe_display(
            tabela_principal(resultados)
        )

    st.download_button(
        "Baixar CSVs do painel V5",
        data=gerar_zip_csv(resultados),
        file_name="garch_gex_painel_v5_dados.zip",
        mime="application/zip",
    )


with tab2:
    st.subheader("Walls secundárias — W2/W3")

    st.caption(
        "W2/W3 permanecem separadas da W1 e não substituem a confluência principal."
    )

    dataframe_display(
        tabela_secundaria(resultados)
    )

    sec = core.dataframe_detalhes(
        resultados,
        "SECUNDÁRIA W2/W3",
    )

    if not sec.empty:
        cols = [
            "Ativo",
            "Bloco",
            "Banda GARCH",
            "Nível banda",
            "Wall/Região GEX",
            "Rank Wall",
            "Diferença Wall↔Banda %",
            "Dist Preço→Zona %",
            "Participação Wall %",
            "Participação Call %",
            "Participação Put %",
            "Gross Gamma Wall",
            "Gross Gamma Call",
            "Gross Gamma Put",
            "Qualidade GEX",
            "Classe qualidade",
            "Séries GEX",
            "Vencimentos GEX",
        ]

        with st.expander(
            "Ver detalhes completos da Secundária W2/W3",
            expanded=False,
        ):
            dataframe_display(
                sec[[c for c in cols if c in sec.columns]]
            )


with tab3:
    st.subheader("Detalhar ativo")

    ativos_lista = list(resultados.keys())
    default_idx = 0

    if st.session_state.ativo_detalhe in ativos_lista:
        default_idx = ativos_lista.index(
            st.session_state.ativo_detalhe
        )

    ativo = st.selectbox(
        "Ativo",
        ativos_lista,
        index=default_idx,
    )

    st.session_state.ativo_detalhe = ativo
    ativo_res = resultados[ativo]

    c1, c2, c3, c4 = st.columns(4)

    c1.metric(
        "Preço atual",
        fmt_num(ativo_res.get("Preço atual")),
    )

    c2.metric(
        "Spot GEX",
        fmt_num(ativo_res.get("Spot GEX")),
    )

    c3.metric(
        "Preço GARCH",
        fmt_num(ativo_res.get("Preço GARCH")),
    )

    c4.metric(
        "Base GEX",
        pd.Timestamp(
            ativo_res["Data efetiva GEX"]
        ).strftime("%d/%m/%Y"),
    )

    st.caption(
        f"Preço atual: {ativo_res.get('Fonte preço atual', 'N/D')} • "
        f"momento {fmt_momento(ativo_res.get('Momento preço atual'))} • "
        f"Dif. Preço GARCH × Spot GEX: "
        f"{fmt_pct(ativo_res.get('Preço GARCH × Spot GEX · Dif %'))}. "
        "Preço atual, Spot GEX e Preço GARCH são referências separadas."
    )

    st.markdown("#### Período exibido no gráfico e nos detalhes")
    st.caption(
        "Troque aqui entre os blocos Mensal, Semestral e Anual. Em cada bloco o GEX usa "
        "somente opções com vencimento dentro do mesmo período da banda GARCH. "
        "O mapa, Principal W1, Secundária W2/W3 e a tabela de combinações abaixo mudam juntos."
    )

    bloco_nome = st.radio(
        "Período / bloco",
        list(core.NOMES_BLOCOS),
        horizontal=True,
        key="bloco_detalhe_periodo",
    )

    bloco = ativo_res["blocos"][bloco_nome]

    janela = bloco.get("janela") or {}
    if janela:
        st.caption(
            f"Horizonte: {fmt_data(janela.get('periodo_inicio'))} a {fmt_data(janela.get('periodo_fim'))} • "
            f"GEX: vencimentos de {fmt_data(janela.get('vencimento_inicial'))} a {fmt_data(janela.get('vencimento_final'))} • "
            f"vencimentos encontrados: {', '.join((bloco.get('metrics') or {}).get('maturities', [])) or 'nenhum'}"
        )
        if janela.get("cobertura_parcial"):
            st.warning(
                "Cobertura parcial: o período GARCH termina depois do horizonte máximo da base GEX "
                f"({fmt_data(janela.get('limite_base_gex'))}). Vencimentos posteriores não existem na base."
            )
    if bloco.get("motivo_gex_indisponivel"):
        st.info(f"GEX deste bloco: {bloco['motivo_gex_indisponivel']}")

    st.markdown("#### Mapa de níveis")
    if (bloco.get("metrics") or {}).get("quality", {}).get("eligible") is not True:
        st.warning("GEX sem cobertura mínima validada: os níveis eventualmente exibidos são diagnósticos, não uma confluência válida.")
    if not bloco.get("bandas"):
        st.warning("Banda GARCH indisponível para este período.")
    st.caption(
        "O gráfico mostra as quatro bandas GARCH do período escolhido, Principal W1, "
        "Secundária W2/W3, Preço atual, Spot GEX e Preço GARCH. "
        "O Preço atual é a referência usada para medir a distância até a zona. "
        "Na confluência inferior, Put W1/W2/W3 compara somente com -1,5σ/-2σ; "
        "na superior, Call W1/W2/W3 compara somente com +1,5σ/+2σ. "
        "Dentro dessas combinações válidas, vence a menor Confluência %."
    )

    st.plotly_chart(
        grafico_niveis(
            ativo_res,
            bloco_nome,
        ),
        width="stretch",
        config={
            "displayModeBar": False,
            "responsive": True,
        },
    )

    render_item(
        "Principal W1",
        bloco.get("principal"),
    )

    st.markdown("---")

    render_item(
        "Secundária W2/W3",
        bloco.get("secundaria"),
    )

    todas = pd.DataFrame(
        bloco.get(
            "comparacoes_principal",
            [],
        )
        + bloco.get(
            "comparacoes_secundaria",
            [],
        )
    )

    if not todas.empty:
        st.markdown(
            "#### Todas as combinações direcionais válidas deste bloco"
        )

        cols = [
            "Camada",
            "Preço atual",
            "Preço GARCH",
            "Spot GEX",
            "Banda GARCH",
            "Nível banda",
            "Wall/Região GEX",
            "Rank Wall",
            "Nível Wall/Região",
            "Diferença Wall↔Banda %",
            "Dist Preço→Zona %",
            "Dist Preço→Centro %",
            "Posição da zona vs Preço",
            "Participação Wall %",
            "Participação Call %",
            "Participação Put %",
            "Gross Gamma Wall",
            "Gross Gamma Call",
            "Gross Gamma Put",
            "Qualidade GEX",
            "Classe qualidade",
            "Séries GEX",
            "Vencimentos GEX",
        ]

        dataframe_display(
            todas[
                [c for c in cols if c in todas.columns]
            ]
        )

    anual = ativo_res.get("anual")

    st.markdown(
        "#### GARCH Anual puro — leitura Banda/Distância/Status (o bloco Anual × GEX está no seletor acima)"
    )

    if anual:
        a1, a2, a3 = st.columns(3)

        a1.metric(
            "Banda",
            anual["rotulo"],
        )

        a2.metric(
            "Nível",
            fmt_num(anual["nivel"]),
        )

        a3.metric(
            "Distância",
            fmt_pct(anual["dist_pct"]),
        )

        st.caption(
            anual["status"]
        )

    else:
        st.info(
            "SEM DADOS no GARCH Anual."
        )

with tab4:
    st.subheader(
        "Como funciona — metodologia preservada da V3"
    )

    st.markdown(
        """
### O que cada aba mostra

- **Radar W1:** triagem principal. Mostra Ativo, Preço atual e os três horizontes de confluência com a Wall principal W1.
- **Walls W2/W3:** contexto secundário. Mostra as Walls de rank 2 e 3, que não substituem a W1.
- **Detalhar ativo:** investigação de um ativo, com Principal W1, Secundária W2/W3, mapa de níveis e todas as combinações do bloco.
- **Como funciona:** regras, metodologia e diagnóstico da atualização.

### Regras preservadas

- **Principal:** somente Call/Put W1.
- **Secundária:** somente W2/W3.
- **Janelas móveis (V5.5), contadas a partir da data-base do GEX (último pregão com arquivos B3 completos):**
  - **Mensal:** data-base até +1 mês; **Semestral:** até +6 meses; **Anual:** até +12 meses.
  - **Banda GARCH:** centrada no fechamento da data-base, com o modelo ajustado até essa data; a variância é somada pelos pregões de cada horizonte.
  - **GEX:** todas as opções que vencem dentro do mesmo horizonte (cumulativo), limitado a 180 dias a partir da data-base; no Semestral e no Anual a cobertura é parcial e sinalizada.
- **GARCH puro Mensal/Semestral/Anual:** Banda, Distância e Status usam a leitura original do GARCH em relação ao Preço GARCH.
- **Confluência inferior:** Put W1/W2/W3 pode ser comparada somente com -1,5σ e -2σ.
- **Confluência superior:** Call W1/W2/W3 pode ser comparada somente com +1,5σ e +2σ.
- **Combinações cruzadas inválidas:** Call × banda inferior e Put × banda superior não participam da seleção.
- **Banda da confluência:** dentro dos pareamentos direcionais válidos da camada, vence a menor Confluência %. Ela pode ser diferente da banda GARCH mais próxima do preço.
- **Zonas de interesse (V5.8):** banda GARCH e Wall do **mesmo período** e do mesmo lado (1 mês × Mensal, 6 meses × Semestral, 12 meses × Anual; Put × bandas inferiores, Call × superiores) a até a tolerância escolhida, medida pelo Spot GEX, formam uma zona; Gamma Flip da mesma janela entra só em zona existente. Status (regra simétrica): ⏳ aguardando (preço ainda não chegou), 🎯 na zona, ✅ oportunidade — preço rompeu para baixo a Put Wall e a banda inferior do período, ou para cima a Call Wall e a banda superior do período. Ordem: oportunidades, na zona, depois distância.
- **Risco/retorno de referência:** entrada na borda da zona mais próxima do preço; stop na borda oposta ± múltiplo do ATR14; alvo no centro da zona de confluência mais próxima do outro lado do preço. É geometria, não previsão.
- **Confluência GARCH × GEX (%):** `|Wall/Região GEX − Banda GARCH| / Spot GEX × 100`.
- **Preço atual:** cotação independente do mercado, usada somente para posição/distância até a zona e para exibição.
- **Spot GEX:** permanece referência interna do GEX e denominador da Confluência %.
- **Preço GARCH:** permanece referência da leitura Banda/Distância/Status do GARCH.
- **Distância do preço atual à zona:** usa uma cotação de mercado independente, capturada na atualização do painel. É a distância desse Preço atual até o intervalo entre Banda e Wall/Região; se o Preço atual estiver dentro do intervalo, é zero. Spot GEX e Preço GARCH não são usados como substitutos.
- **Avisos objetivos do Radar W1:** 🎯 indica Preço atual dentro da zona; 🔻/🔺 usam exclusivamente a Principal W1 que gerou aquela Conf %; ⭐ CONF <1% aparece quando a própria Confluência % já calculada é estritamente menor que 1%. Esses avisos não criam score nem sinal de compra/venda.
- **Call/Put compartilhadas:** a lógica antiga de agrupamento por tolerância permanece preservada no núcleo para compatibilidade, mas a seleção direcional de confluência mantém Call e Put separadas para que cada lado seja comparado somente às bandas permitidas.
- Participações e Gross Gamma de Call/Put compartilhadas **não são somados artificialmente**.
- Não há score composto, nem limiar Forte/Moderada/Fraca, nem sinal de compra/venda.
"""
    )

    st.info(
        "A Confluência GARCH × GEX mede quão próximos os dois níveis estão. "
        "A Distância do preço atual à zona mede onde a cotação independente do mercado está "
        "em relação àquela região. Spot GEX e Preço GARCH permanecem referências próprias dos seus motores."
    )

    st.markdown(
        "#### Arquitetura Cloud"
    )

    st.caption(
        "O cálculo pesado roda somente ao preparar/atualizar o painel e acontece "
        "em um processo separado. O COTAHIST do GEX não é carregado porque não "
        "participa da matemática deste painel conjunto."
    )

    if btc and btc.get("anual"):
        st.markdown(
            "#### Bitcoin — somente GARCH Anual"
        )

        st.write(
            f"Preço: {fmt_num(btc['preco'])} • "
            f"Banda: {btc['anual']['rotulo']} • "
            f"Distância: {fmt_pct(btc['anual']['dist_pct'])} • "
            f"{btc['anual']['status']}"
        )

    worker_info = payload.get(
        "worker_info",
        {},
    )

    if worker_info:
        st.markdown(
            "#### Diagnóstico da última atualização"
        )

        st.json(
            worker_info
        )


with tab5:
    st.subheader('Auditoria dos dados — V5')
    st.caption('Cobertura é proporção do OI informado pelo PriceReport antes dos filtros. OI ausente não pode ser estimado. OpnIntrst é quantidade de contratos; o multiplicador monetário por série ainda exige homologação.')
    st.warning('GEX líquido é proxy Calls−Puts, não exposição observada dos dealers. Selic plana não é curva DI; carry q=0, quando necessário, é hipótese explícita e não dado observado. Na V5.5 banda GARCH e janela GEX usam as mesmas datas (data-base até +1/+6/+12 meses); vencimentos discretos podem terminar alguns dias antes do fim do horizonte.')
    meta = payload.get('gex_metadata', {})
    st.write('Fonte e referência da taxa de juros:')
    st.json(meta.get('risk_free_rate_source', {}))
    st.write('Diagnóstico da unidade do OI (não comprova unidade contratual):')
    st.json(meta.get('oi_diagnostic', {}))
    st.write('IDs repetidos no PriceReport (resolução V5: complementares, ticker do cadastro ou exclusão):')
    st.json(meta.get('price_report_duplicates', {}))
    st.write('Hash dos arquivos B3:')
    st.json(meta.get('source_sha256', {}))
    rows=[]
    for asset,res in resultados.items():
        for block,data in res.get('blocos',{}).items():
            q=(data.get('metrics') or {}).get('quality',{})
            bands=data.get('bandas') or {}
            rows.append({'Ativo':asset,'Bloco':block,'GARCH válido':bool(bands),'GARCH início':str(bands.get('periodo_inicio','N/D')),'GARCH fim':str(bands.get('periodo_fim','N/D')),'Eventos societários':str(bands.get('eventos_periodo',{})),'OI antes':q.get('oi_before_filters'),'OI retido %':q.get('oi_retained_pct'),'OI com hipótese q=0 %':q.get('q_zero_oi_share_pct'),'GEX elegível':q.get('eligible',False),'Qualidade sobreviventes':q.get('label','N/D'),'Confluência disponível':data.get('principal') is not None or data.get('secundaria') is not None,'Cotação válida':quote_valid(res.get('Preço atual'),res.get('Momento preço atual')),'Cotação horário':str(res.get('Momento preço atual')),'Última registrada':res.get('Última cotação registrada'),'Último horário registrado':str(res.get('Horário última cotação registrada','')),'GEX vencimentos':', '.join((data.get('metrics') or {}).get('maturities',[])),'GEX janela':f"{fmt_data((data.get('janela') or {}).get('vencimento_inicial'))} a {fmt_data((data.get('janela') or {}).get('vencimento_final'))}",'Cobertura parcial do período':(data.get('janela') or {}).get('cobertura_parcial'),'Motivo GEX indisponível':data.get('motivo_gex_indisponivel') or '','ATR14':(res.get('atr') or {}).get('atr'),'GARCH treino (anos)':bands.get('treino_anos') if bands else None,'GARCH motivo do reajuste':(bands.get('motivo_reajuste') or '') if bands else '','Histórico Yahoo — recorte':((res.get('historico_garch') or {}).get('qualidade') or {}).get('modo','N/D'),'Histórico Yahoo — sessões com falha':((res.get('historico_garch') or {}).get('qualidade') or {}).get('sessoes_ausentes_ou_invalidas'),'Histórico Yahoo — datas das falhas':', '.join(((res.get('historico_garch') or {}).get('qualidade') or {}).get('datas_falha',[])),'Histórico Yahoo — pregões usados':((res.get('historico_garch') or {}).get('qualidade') or {}).get('observacoes_usadas'),'Erro GARCH':str(res.get('erros_garch',{}).get(data['config']['garch_periodo']) or '')})
    audit=pd.DataFrame(rows)
    st.dataframe(audit, hide_index=True, width="stretch")
    st.download_button('Exportar auditoria CSV',audit.to_csv(index=False).encode('utf-8-sig'),'auditoria_dados_v5.csv','text/csv')
    st.write("Funil de séries por ativo e horizonte (motivos podem se sobrepor):")
    funnel=pd.DataFrame.from_dict(meta.get("universe_audit",{}),orient="index")
    st.dataframe(funnel,width="stretch")
    st.write('Universo descoberto e exclusões:')
    st.json(payload.get('universe',{}))
    st.caption('Backtest prospectivo: snapshots reais em .panel_cache/snapshots (retenção depende do ambiente; Cloud pode apagar disco). Não há estatísticas fabricadas.')


# ======================================================================================
# V5.9 — VALIDAÇÃO HISTÓRICA DO GARCH (treino, validação, teste final)
# ======================================================================================
with tab6:
    import pickle as _pickle
    import validacao_garch as vg
    from validacao_worker import VAL_LOG, VAL_RESULTADO, ler_status as val_ler_status, \
        escrever_status as val_escrever_status, validacao_rodando

    st.subheader("Validação histórica das bandas GARCH")
    st.caption(
        "Com o histórico real desde o ano escolhido (padrão 2007), para cada mês do passado o painel refaz exatamente o cálculo que teria feito naquele dia "
        "(10 anos de dados até a data, mesma regra de falhas do Yahoo, mesmo GARCH(2,2) e reajuste de 5 anos) "
        "e compara as bandas de 1, 6 e 12 meses com o fechamento REAL no fim de cada horizonte. "
        f"Pelo modelo, o fechamento deveria ficar dentro de ±1,5σ em {vg.COBERTURA_TEORICA['1,5σ']*100:.1f}% "
        f"e dentro de ±2σ em {vg.COBERTURA_TEORICA['2σ']*100:.1f}% dos casos. Só dados reais do Yahoo."
    )

    def _val_log_tail(n=20):
        try:
            return "\n".join(VAL_LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-n:])
        except Exception:
            return ""

    def _val_iniciar(ativos, ini, fim_t, fim_v):
        if validacao_rodando():
            return False, "Já existe uma validação em andamento."
        if worker_running():
            return False, "A atualização principal do painel está rodando; espere ela terminar."
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, str(MODULE_DIR / "validacao_worker.py"), "--ativos", ",".join(ativos),
               "--inicio-dados", str(int(ini)), "--fim-treino", str(int(fim_t)), "--fim-validacao", str(int(fim_v))]
        env = os.environ.copy()
        env.update({"PYTHONUNBUFFERED": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1",
                    "MKL_NUM_THREADS": "1", "MALLOC_ARENA_MAX": "2"})
        val_escrever_status(estado="executando", inicio=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat(),
                            params={"ativos": ativos, "inicio_dados": int(ini), "fim_treino": int(fim_t), "fim_validacao": int(fim_v)})
        log = open(VAL_LOG, "w", encoding="utf-8")
        subprocess.Popen(cmd, cwd=str(MODULE_DIR), stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, env=env, start_new_session=True)
        log.close()
        for _ in range(20):
            if validacao_rodando():
                break
            time.sleep(0.25)
        return True, "Validação iniciada."

    @st.fragment(run_every=5)
    def _val_acompanhar():
        if not validacao_rodando():
            st.rerun(scope="app")
        est = val_ler_status()
        txt = f"⏳ Validação em andamento desde {fmt_momento(est.get('inicio'))}"
        if est.get("ativo"):
            txt += f" — ativo {est.get('ativo_n')}/{est.get('ativos_total')}: {est.get('ativo')}"
            if est.get("origens_total"):
                txt += f", mês {est.get('origem_n')}/{est.get('origens_total')}"
        st.info(txt + ". Pode fechar a tela: o cálculo continua no servidor.")
        st.code(_val_log_tail(15) or "Iniciando...", language="text")
        if st.button("Cancelar validação", key="val_cancelar"):
            pid = est.get("pid")
            try:
                if pid:
                    os.killpg(int(pid), 15)
            except Exception:
                pass
            val_escrever_status(estado="erro", inicio=est.get("inicio"), erro="validação cancelada pelo usuário",
                                fim=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat())
            time.sleep(1)
            st.rerun(scope="app")

    if validacao_rodando():
        _val_acompanhar()
    else:
        est_v = val_ler_status()
        if est_v.get("estado") == "executando":
            val_escrever_status(estado="erro", inicio=est_v.get("inicio"),
                                erro="a validação foi interrompida antes de terminar (reinício do app ou falta de memória)",
                                fim=pd.Timestamp.now(tz="America/Sao_Paulo").isoformat())
            est_v = val_ler_status()
        if est_v.get("estado") == "erro":
            st.warning(f"A última validação não terminou: {est_v.get('erro')}")
            with st.expander("Log da última validação"):
                st.code(_val_log_tail(40), language="text")

        opcoes = sorted(resultados.keys())
        padrao = [a for a in ("PETR4",) if a in opcoes] or opcoes[:1]
        ativos_val = st.multiselect("Ativos para validar", opcoes, default=padrao, key="val_ativos",
                                    help="Cada ativo leva cerca de 1 a 2 minutos (cerca de 215 meses desde 2009).")
        v1, v2, v3 = st.columns(3)
        ini_d = v1.number_input("Início dos dados (ano)", min_value=2007, max_value=2020, value=vg.INICIO_DADOS_PADRAO, step=1, key="val_ini")
        fim_t = v2.number_input("Fim do treino (ano)", min_value=2009, max_value=2023, value=vg.FIM_TREINO_PADRAO, step=1, key="val_fim_t")
        fim_v = v3.number_input("Fim da validação (ano)", min_value=2010, max_value=2025, value=vg.FIM_VALIDACAO_PADRAO, step=1, key="val_fim_v")
        anos_ok = int(ini_d) < int(fim_t) < int(fim_v)
        st.caption(f"Dados a partir de {int(ini_d)}; as primeiras bandas saem cerca de 2 anos depois (o GARCH exige "
                   f"500 pregões antes). Treino: origens até {int(fim_t)} • Validação: {int(fim_t)+1}–{int(fim_v)} • "
                   f"Teste final: {int(fim_v)+1} em diante. Os anos ficam fixos para cada execução: mudar depois de ver "
                   "o resultado exige rodar de novo.")
        if not anos_ok:
            st.error("Os anos precisam seguir: início dos dados < fim do treino < fim da validação.")
        if st.button("▶️ Rodar validação", key="val_rodar", disabled=not ativos_val or not anos_ok):
            ok, msg = _val_iniciar(ativos_val, ini_d, fim_t, fim_v)
            (st.success if ok else st.error)(msg)
            time.sleep(1)
            st.rerun()

        if VAL_RESULTADO.exists():
            try:
                with VAL_RESULTADO.open("rb") as f:
                    val = _pickle.load(f)  # arquivo local gerado pelo próprio validacao_worker
            except Exception as exc:
                val = None
                st.error(f"Resultado da validação ilegível: {exc}")
            if val:
                prm = val["params"]
                st.markdown(f"**Última validação:** {fmt_momento(val.get('gerado_em'))} • ativos: {', '.join(prm['ativos'])} • "
                            f"dados desde {prm.get('inicio_dados', 'N/D')}, treino até {prm['fim_treino']}, "
                            f"validação até {prm['fim_validacao']}, teste final depois.")
                if int(fim_t) != prm["fim_treino"] or int(fim_v) != prm["fim_validacao"] or int(ini_d) != prm.get("inicio_dados", int(ini_d)):
                    st.caption("Os anos escolhidos acima são diferentes dos desta validação; a tabela abaixo usa os anos da execução.")
                for a_err, msg in (val.get("erros") or {}).items():
                    st.error(f"{a_err}: {msg}")
                hist_info = val.get("historicos") or {}
                if hist_info:
                    st.caption("Histórico real usado: " + " • ".join(f"{k} {fmt_data(v['inicio'])} a {fmt_data(v['fim'])}" for k, v in hist_info.items()))
                linhas_v = val.get("linhas")
                res_v = vg.resumo(linhas_v, prm["fim_treino"], prm["fim_validacao"]) if linhas_v is not None and len(linhas_v) else pd.DataFrame()
                if res_v.empty:
                    st.info("Sem horizontes avaliados nesta validação.")
                else:
                    tab_v = pd.DataFrame({
                        "Ativo": res_v["Ativo"], "Horizonte": res_v["Horizonte"], "Bloco": res_v["Bloco"],
                        "Origens": res_v["Período das origens"],
                        "Horizontes (independentes)": [f"{a} ({b})" for a, b in zip(res_v["Horizontes avaliados"], res_v["Horizontes independentes"])],
                        "Dentro ±1,5σ (esperado 86,6%)": [fmt_pct(v, 1) for v in res_v["Cobertura ±1,5σ %"]],
                        "Leitura ±1,5σ": res_v["Leitura ±1,5σ"],
                        "Dentro ±2σ (esperado 95,4%)": [fmt_pct(v, 1) for v in res_v["Cobertura ±2σ %"]],
                        "Leitura ±2σ": res_v["Leitura ±2σ"],
                        "Fechou abaixo −1,5σ": [fmt_pct(v, 1) for v in res_v["Fechou abaixo −1,5σ %"]],
                        "Fechou acima +1,5σ": [fmt_pct(v, 1) for v in res_v["Fechou acima +1,5σ %"]],
                    })
                    st.markdown("**Bandas atuais do painel (±1,5σ e ±2σ)**")
                    r_norm = vg.tabela_resumida(res_v, "normal")
                    st.dataframe(r_norm, width="stretch", hide_index=True, height=min(620, 38 * (len(r_norm) + 1)))
                    st.markdown("**Monte Carlo (choques reais do ativo, mesma probabilidade das bandas)**")
                    r_mc = vg.tabela_resumida(res_v, "mc")
                    st.dataframe(r_mc, width="stretch", hide_index=True, height=min(620, 38 * (len(r_mc) + 1)))
                    st.caption(
                        "Cada célula: veredito · dentro da faixa de 86,6% na validação · no teste final (esperado 86,6%). "
                        "Veredito com testes por simulação que respeitam a sobreposição dos horizontes (todos os meses entram; "
                        "taxa de alarme falso de 5%), na validação e no teste final — o treino não entra. "
                        "✅ confiável • ⚠️ estreitas = fechou fora mais do que o previsto • ⚠️ largas = menos • "
                        "⚠️ formato difere = a distância dos fechamentos não segue o modelo • ⚪ inconclusivo = poucos dados. "
                        "Em 12 meses o teste tem pouco poder: 'confiável' ali significa 'sem evidência contra'."
                    )
                    if linhas_v["Ativo"].nunique() > 1:
                        conj = vg.resumo_conjunto(linhas_v, prm["fim_treino"], prm["fim_validacao"])
                        if not conj.empty:
                            st.markdown("**Todos os ativos juntos** (cada data conta uma vez; a correlação entre ativos entra no teste)")
                            conj_tab = pd.DataFrame({
                                "Horizonte": conj["Horizonte"], "Bloco": conj["Bloco"],
                                "Ativos · meses": [f"{a} · {m}" for a, m in zip(conj["Ativos"], conj["Meses (datas)"])],
                                "Bandas: dentro ±1,5σ": [fmt_pct(v, 1) for v in conj.get("Dentro ±1,5σ %", pd.Series([np.nan] * len(conj)))],
                                "Bandas: veredito": conj.get("Veredito", pd.Series(["—"] * len(conj))),
                                "MC: dentro 86,6%": [fmt_pct(v, 1) for v in conj.get("MC Dentro ±1,5σ %", pd.Series([np.nan] * len(conj)))],
                                "MC: veredito": conj.get("MC Veredito", pd.Series(["—"] * len(conj))),
                            })
                            st.dataframe(conj_tab, width="stretch", hide_index=True)
                    with st.expander("Detalhes por bloco (Kupiec, ±2σ, fechamentos fora da banda)"):
                        st.dataframe(tab_v, width="stretch", hide_index=True, height=min(820, 38 * (len(tab_v) + 1)))
                        st.caption(
                            "Leitura: teste de Kupiec (5%) sobre horizontes que não se sobrepõem. 'Consistente' = a frequência de "
                            "fechamentos fora da banda é compatível com o modelo; 'estreitas demais' = o preço fechou fora mais vezes "
                            "do que o modelo prevê. Com menos de 20 horizontes independentes o teste é inconclusivo."
                        )
                    with st.expander("Calibração (medida só no treino) e rompimentos durante o horizonte"):
                        cal_v = pd.DataFrame({
                            "Ativo": res_v["Ativo"], "Horizonte": res_v["Horizonte"], "Bloco": res_v["Bloco"],
                            "Fator ±1,5σ (treino)": [fmt_num(v, 3) for v in res_v["Fator calibração ±1,5σ (do treino)"]],
                            "Dentro ±1,5σ calibrado": [fmt_pct(v, 1) for v in res_v["Cobertura calibrada ±1,5σ %"]],
                            "Fator ±2σ (treino)": [fmt_num(v, 3) for v in res_v["Fator calibração ±2σ (do treino)"]],
                            "Dentro ±2σ calibrado": [fmt_pct(v, 1) for v in res_v["Cobertura calibrada ±2σ %"]],
                            "Mínima furou −1,5σ no caminho": [fmt_pct(v, 1) for v in res_v["Mínima furou −1,5σ no caminho %"]],
                            "Máxima furou +1,5σ no caminho": [fmt_pct(v, 1) for v in res_v["Máxima furou +1,5σ no caminho %"]],
                        })
                        st.dataframe(cal_v, width="stretch", hide_index=True)
                        st.caption(
                            "Fator de calibração: quanto a banda precisaria ser multiplicada para cobrir exatamente o esperado, "
                            "medido SÓ no treino e aplicado sem mudança na validação e no teste final. Se a cobertura calibrada "
                            "fica perto do esperado fora do treino, o ajuste se sustenta. Nada disso altera as bandas do painel. "
                            "'Furou no caminho' = a mínima (ou máxima) do dia ultrapassou a banda em algum pregão do horizonte; "
                            "o modelo projeta o fechamento no fim do horizonte, então não há percentual teórico para comparar."
                        )
                    with st.expander("Origens avaliadas, rejeitadas e horizontes ainda abertos"):
                        st.dataframe(vg.contagem_situacoes(linhas_v), width="stretch", hide_index=True)
                    st.download_button("Baixar todos os horizontes (CSV)",
                                       vg.atribuir_blocos(linhas_v, prm["fim_treino"], prm["fim_validacao"]).to_csv(index=False).encode("utf-8-sig"),
                                       "validacao_garch_horizontes.csv", "text/csv", key="val_csv")
