# -*- coding: utf-8 -*-
"""Worker em segundo plano da validação histórica do GARCH (V5.9).

Uso: python validacao_worker.py --ativos PETR4,VALE3 --inicio-dados 2007 --fim-treino 2014 --fim-validacao 2020
Grava em .panel_cache/: validacao_status.json, validacao.log e validacao_resultado.pkl.
Não toca no cache do painel.
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
import traceback

import pandas as pd
from filelock import FileLock

from cache_manager import CACHE_DIR, atomic_bytes

VAL_STATUS = CACHE_DIR / "validacao_status.json"
VAL_LOG = CACHE_DIR / "validacao.log"
VAL_LOCK = CACHE_DIR / "validacao.lock"
VAL_RESULTADO = CACHE_DIR / "validacao_resultado.pkl"


def escrever_status(**campos) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    atomic_bytes(VAL_STATUS, json.dumps(campos, ensure_ascii=False, default=str).encode("utf-8"))


def ler_status() -> dict:
    try:
        return json.loads(VAL_STATUS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def validacao_rodando() -> bool:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(VAL_LOCK), timeout=0)
    try:
        lock.acquire(timeout=0)
    except Exception:
        return True
    lock.release()
    return False


def agora() -> str:
    return pd.Timestamp.now(tz="America/Sao_Paulo").isoformat()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ativos", required=True)
    ap.add_argument("--inicio-dados", type=int, default=2007)
    ap.add_argument("--fim-treino", type=int, required=True)
    ap.add_argument("--fim-validacao", type=int, required=True)
    a = ap.parse_args(argv)
    ativos = [x.strip().upper() for x in a.ativos.split(",") if x.strip()]
    if not (2007 <= a.inicio_dados < a.fim_treino < a.fim_validacao):
        print("Anos inválidos: início dos dados (a partir de 2007) < fim do treino < fim da validação.", flush=True)
        return 2

    lock = FileLock(str(VAL_LOCK), timeout=0)
    try:
        lock.acquire(timeout=0)
    except Exception:
        print("Outra validação já está em andamento.", flush=True)
        return 3
    inicio = agora()
    try:
        import validacao_garch as vg

        params = {"ativos": ativos, "inicio_dados": a.inicio_dados, "fim_treino": a.fim_treino, "fim_validacao": a.fim_validacao}
        partes, erros, historicos = [], {}, {}
        for k, ativo in enumerate(ativos, start=1):
            print(f"[{k}/{len(ativos)}] {ativo}: baixando histórico máximo do Yahoo...", flush=True)
            escrever_status(estado="executando", inicio=inicio, pid=_pid(), ativo=ativo, ativo_n=k, ativos_total=len(ativos),
                            origem_n=0, origens_total=0, params=params)
            try:
                hist = vg.recortar_inicio(vg.baixar_historico_completo(ativo), a.inicio_dados)
                if hist.empty:
                    raise ValueError(f"sem dados a partir de {a.inicio_dados}")
                historicos[ativo] = {"inicio": str(hist.index.min().date()), "fim": str(hist.index.max().date()), "linhas": int(len(hist))}
                print(f"    histórico real de {historicos[ativo]['inicio']} a {historicos[ativo]['fim']} ({len(hist)} linhas)", flush=True)
                primeira = vg.primeira_origem_possivel(hist)
                if primeira is None:
                    raise ValueError("histórico menor que o mínimo de observações do GARCH")
                origens = vg.origens_mensais(hist, inicio=primeira)
                ultimo_print = [time.time()]

                def progresso(i, n, ativo=ativo, k=k):
                    if i == n or time.time() - ultimo_print[0] > 20:
                        ultimo_print[0] = time.time()
                        print(f"    {ativo}: origem {i}/{n}", flush=True)
                        escrever_status(estado="executando", inicio=inicio, pid=_pid(), ativo=ativo, ativo_n=k,
                                        ativos_total=len(ativos), origem_n=i, origens_total=n, params=params)

                df = vg.validar_ativo(ativo, hist, origens, progresso)
                partes.append(df)
                ok = int((df["Situação"] == "ok").sum()) if not df.empty else 0
                print(f"    {ativo}: {ok} horizontes avaliados.", flush=True)
            except Exception as exc:  # noqa: BLE001
                erros[ativo] = f"{type(exc).__name__}: {exc}"[:500]
                print(f"    {ativo}: ERRO {erros[ativo]}", flush=True)
        linhas = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
        payload = {"schema": 1, "gerado_em": agora(), "params": params, "linhas": linhas, "erros": erros,
                   "historicos": historicos}
        atomic_bytes(VAL_RESULTADO, pickle.dumps(payload, protocol=pickle.HIGHEST_PROTOCOL))
        escrever_status(estado="concluido", inicio=inicio, fim=agora(), params=params)
        print("VALIDAÇÃO CONCLUÍDA.", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        escrever_status(estado="erro", inicio=inicio, fim=agora(), erro=f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        lock.release()


def _pid() -> int:
    import os
    return os.getpid()


if __name__ == "__main__":
    sys.exit(main())
