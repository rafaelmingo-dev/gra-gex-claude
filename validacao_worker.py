# -*- coding: utf-8 -*-
"""Worker em segundo plano da validação histórica do GARCH (V5.11).

Valida, um ativo por vez, todos os ativos do painel (ou os informados), guardando o resultado
de cada um assim que fica pronto. Ativos validados há menos de VALIDADE_DIAS com os mesmos
parâmetros não são refeitos; ativos com erro são tentados de novo depois de ESPERA_ERRO_HORAS.
Pausa enquanto a atualização principal do painel estiver rodando. No fim, calcula o teste
conjunto (todos os ativos juntos).

Uso: python validacao_worker.py --todos
     python validacao_worker.py --ativos PETR4,VALE3
Grava em .panel_cache/: validacao_status.json, validacao.log e validacao_resultado.pkl.
Não toca no cache do painel.
"""
from __future__ import annotations

import argparse
import json
import os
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
SCHEMA = 2
VALIDADE_DIAS = 30
ESPERA_ERRO_HORAS = 24
PAUSA_ENTRE_ATIVOS_S = 2.0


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


def agora() -> pd.Timestamp:
    return pd.Timestamp.now(tz="America/Sao_Paulo")


def parametros_padrao() -> dict:
    import validacao_garch as vg
    return {"inicio_dados": vg.INICIO_DADOS_PADRAO, "fim_treino": vg.FIM_TREINO_PADRAO, "fim_validacao": vg.FIM_VALIDACAO_PADRAO}


def ler_resultado() -> dict | None:
    """Resultado salvo (arquivo local gerado por este worker); None se ausente ou de outro formato."""
    try:
        with VAL_RESULTADO.open("rb") as f:
            p = pickle.load(f)
    except Exception:
        return None
    return p if isinstance(p, dict) and p.get("schema") == SCHEMA else None


def ativos_do_painel() -> list[str]:
    """Ativos com resultado no cache do painel (a mesma lista das outras abas)."""
    import cache_manager as cm
    try:
        payload = cm.read_cache(CACHE_DIR / "painel_v5.pkl")
    except Exception:
        return []
    return sorted((payload or {}).get("resultados", {}).keys())


def pendentes(ativos: list[str], resultado: dict | None, params: dict, momento: pd.Timestamp | None = None) -> list[str]:
    """Ativos sem validação válida: ausentes, de outros parâmetros, vencidos ou com erro antigo."""
    momento = momento or agora()
    if not resultado or resultado.get("params") != params:
        return list(ativos)
    por = resultado.get("por_ativo", {})
    faltam = []
    for a in ativos:
        r = por.get(a)
        if not r:
            faltam.append(a)
            continue
        quando = pd.Timestamp(r.get("gerado_em"))
        limite = pd.Timedelta(hours=ESPERA_ERRO_HORAS) if r.get("erro") else pd.Timedelta(days=VALIDADE_DIAS)
        if momento - quando > limite:
            faltam.append(a)
    return faltam


def _salvar(resultado: dict) -> None:
    atomic_bytes(VAL_RESULTADO, pickle.dumps(resultado, protocol=pickle.HIGHEST_PROTOCOL))


def _esperar_painel_principal(status: dict) -> None:
    try:
        from cache_manager import worker_running
    except Exception:
        return
    avisou = False
    while worker_running():
        if not avisou:
            print("    pausa: a atualização principal do painel está rodando.", flush=True)
            escrever_status(**dict(status, pausado=True))
            avisou = True
        time.sleep(10)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    grupo = ap.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--todos", action="store_true")
    grupo.add_argument("--ativos")
    ap.add_argument("--forcar", action="store_true", help="refaz mesmo os já válidos")
    a = ap.parse_args(argv)

    lock = FileLock(str(VAL_LOCK), timeout=0)
    try:
        lock.acquire(timeout=0)
    except Exception:
        print("Outra validação já está em andamento.", flush=True)
        return 3
    inicio = agora().isoformat()
    try:
        import validacao_garch as vg

        params = parametros_padrao()
        ativos = ativos_do_painel() if a.todos else [x.strip().upper() for x in a.ativos.split(",") if x.strip()]
        resultado = ler_resultado()
        if not resultado or resultado.get("params") != params:
            resultado = {"schema": SCHEMA, "params": params, "por_ativo": {}, "conjunto": None, "conjunto_em": None}
        fila = list(ativos) if a.forcar else pendentes(ativos, resultado, params)
        print(f"Validação: {len(ativos)} ativos no painel, {len(fila)} a validar agora.", flush=True)
        for k, ativo in enumerate(fila, start=1):
            base_status = dict(estado="executando", inicio=inicio, pid=os.getpid(), ativo=ativo, ativo_n=k,
                               ativos_total=len(fila), origem_n=0, origens_total=0, params=params)
            _esperar_painel_principal(base_status)
            escrever_status(**base_status)
            print(f"[{k}/{len(fila)}] {ativo}: baixando histórico do Yahoo...", flush=True)
            try:
                hist = vg.recortar_inicio(vg.baixar_historico_completo(ativo), params["inicio_dados"])
                if hist.empty:
                    raise ValueError(f"sem dados a partir de {params['inicio_dados']}")
                primeira = vg.primeira_origem_possivel(hist)
                if primeira is None:
                    raise ValueError("histórico menor que o mínimo de observações do GARCH")
                origens = vg.origens_mensais(hist, inicio=primeira)
                ultimo = [time.time()]

                def progresso(i, n, base_status=base_status):
                    if i == n or time.time() - ultimo[0] > 20:
                        ultimo[0] = time.time()
                        escrever_status(**dict(base_status, origem_n=i, origens_total=n))

                linhas = vg.validar_ativo(ativo, hist, origens, progresso)
                res = vg.resumo(linhas, params["fim_treino"], params["fim_validacao"])
                resultado["por_ativo"][ativo] = {
                    "gerado_em": agora().isoformat(), "linhas": linhas, "resumo": res,
                    "historico": {"inicio": str(hist.index.min().date()), "fim": str(hist.index.max().date()), "linhas": int(len(hist))},
                }
                ok = int((linhas["Situação"] == "ok").sum()) if not linhas.empty else 0
                print(f"    {ativo}: {ok} horizontes avaliados (histórico {hist.index.min().date()} a {hist.index.max().date()}).", flush=True)
            except Exception as exc:  # noqa: BLE001 — registrado; tentado de novo depois de ESPERA_ERRO_HORAS
                resultado["por_ativo"][ativo] = {"gerado_em": agora().isoformat(), "erro": f"{type(exc).__name__}: {exc}"[:500]}
                print(f"    {ativo}: ERRO {resultado['por_ativo'][ativo]['erro']}", flush=True)
            _salvar(resultado)  # cada ativo aparece na aba assim que termina
            time.sleep(PAUSA_ENTRE_ATIVOS_S)

        validos = [r["linhas"] for r in resultado["por_ativo"].values() if r.get("linhas") is not None and not r.get("erro")]
        if len(validos) > 1 and (fila or resultado.get("conjunto") is None):
            print("Calculando o teste conjunto (todos os ativos juntos)...", flush=True)
            escrever_status(estado="executando", inicio=inicio, pid=os.getpid(), etapa="teste conjunto", params=params)
            resultado["conjunto"] = vg.resumo_conjunto(pd.concat(validos, ignore_index=True), params["fim_treino"], params["fim_validacao"])
            resultado["conjunto_em"] = agora().isoformat()
            _salvar(resultado)
        escrever_status(estado="concluido", inicio=inicio, fim=agora().isoformat(), params=params,
                        validados=sum(1 for r in resultado["por_ativo"].values() if not r.get("erro")),
                        erros=sum(1 for r in resultado["por_ativo"].values() if r.get("erro")))
        print("VALIDAÇÃO CONCLUÍDA.", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        escrever_status(estado="erro", inicio=inicio, fim=agora().isoformat(), erro=f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        lock.release()


if __name__ == "__main__":
    sys.exit(main())
