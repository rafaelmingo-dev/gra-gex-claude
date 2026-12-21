# Changelog

## V5 — 21/12/2026

### Item 1 — GEX alinhado ao período GARCH
- `confluence_core.py`: `BLOCOS_CONFLUENCIA` passa a ser Mensal, Semestral e Anual × GEX com vencimento dentro do período. Nova `janela_gex_periodo()` calcula `[vencimento_inicial, vencimento_final]`, `cobertura_parcial` e `janela_vazia`.
- `gex_core.py`: novas `filter_asset_window()`, `oi_before_filters_window()` e `get_metrics_window()`. Walls, gamma, Flip e qualidade continuam nas mesmas funções da V4 (`calculate_metrics`, `select_distinct_walls` etc. sem alteração).
- `gex_core.build_market_base()`: grava também `oi_before_filters_by_maturity` (mesmo denominador da V4, agrupado por vencimento); `run_full_pipeline()` o leva ao metadado.
- O bloco Anual agora participa da confluência; 30D/90D/180D e o GEX 60D saem do painel conjunto (funções legadas preservadas no `gex_core`).
- Cada comparação traz `GEX vencimento inicial/final` e `GEX cobertura parcial do período`; cada bloco traz `motivo_gex_indisponivel`.
- `backtest_core.archive_snapshot()`: horizonte = mínimo entre fim do período GARCH e fim da janela GEX (antes usava DTE fixo por horizonte legado).
- `cache_manager.py`: `CACHE_SCHEMA = 6`, novos nomes de bloco, `zonas_core.py` incluído nos hashes. Caches V4 são rejeitados e exigem atualização completa.

### Item 2 — Zonas entre períodos
- Novo `zonas_core.py`: agrupa níveis do mesmo lado com largura máxima = tolerância × Spot GEX; exige banda GARCH + Wall; Gamma Flip só entra em zona existente.
- `confluence_core.niveis_estruturais_ativo()`: lista os níveis já calculados (nada é criado), ignora GEX não elegível e conta janelas GEX idênticas uma única vez.

### Item 3 — Ranking pelo preço, ATR e risco/retorno
- `confluence_core.calcular_atr()`: ATR14 (média simples do True Range) sobre o OHLC diário já validado.
- `zonas_core.avaliar_zonas_preco()`: papel da zona (suporte/resistência/dentro), distância em % e em ATR, largura em ATR, entrada/stop/alvo/retorno-risco de referência.
- `app.py`: nova aba "Zonas de interesse" com tolerância, folga do stop e filtro de distância ajustáveis; CSV das zonas.

### Outras alterações
- `app.py`: tabelas e seletor de blocos genéricos sobre `BLOCOS_CONFLUENCIA`; janela e motivo exibidos no detalhe; auditoria com vencimentos, janela, cobertura parcial e ATR14; `use_container_width` (descontinuado) trocado por `width="stretch"`.
- `requirements.txt`: `streamlit>=1.50,<2.0` (necessário para `width="stretch"`).
- `panel_worker.py`: passa `garch_data_reference` à confluência.
- Testes: 41 da V4 mantidos (um ajustado ao nome de bloco) + 23 novos em `tests/test_v5.py`.
