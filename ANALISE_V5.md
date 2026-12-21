# Análise e entrega V5 — 21/12/2026

## 1. Escopo e evidências

- Base: `GARCH_GEX_Confluencia_V4_1.zip` (V4). Nenhum arquivo original foi alterado; a V5 é uma cópia independente.
- Leitura estática de todos os módulos de produção: `app.py`, `confluence_core.py`, `garch_core.py`, `gex_core.py` (ingestão, forward/carry, IV, gamma, Walls, Flip, qualidade, pipeline), `panel_worker.py`, `cache_manager.py`, `backtest_core.py`, `validation_core.py`, `market_data.py`, `universe_core.py`, `validate_live.py` e testes.
- Ambiente de verificação: Python 3.13, arch 8.0.0, yfinance 0.2.66, streamlit 1.68.0, numpy 2.5.3; testes repetidos com pandas 3.0.5 e pandas 2.3.3 (a versão que o `requirements.txt` instala).
- **Rede externa bloqueada nesta sessão** (B3, BCB e Yahoo responderam HTTP 403 no proxy). Portanto **nenhum dado real de mercado foi baixado, calculado ou incluído**, e o pipeline real (`validate_live.py`) **não** foi executado aqui. Nenhum número de mercado aparece nesta entrega.
- Resultados efetivos: `pytest` → **64 passed** (41 da V4, um deles ajustado ao novo nome de bloco, + 23 novos). Renderização do `app.py` com `streamlit.testing.AppTest` sobre um cache **artificial e descartável** (não incluído no pacote): seis abas, troca dos três blocos e alteração da tolerância **sem exceções**.

## 2. Achados da auditoria (com local no código V5)

### Corrigidos na V5

| # | Achado | Local V4 | Efeito | Correção V5 |
|---|---|---|---|---|
| A1 | GEX com faixas exclusivas de DTE (1–30, 61–90, 91–180) pareadas a períodos civis: o bloco "Semestral × 90D" ignorava os vencimentos dos primeiros 60 dias e o semestre nunca coincidia com a janela GEX. | `confluence_core.BLOCOS_CONFLUENCIA`; `gex_core.HORIZON_DTE_RANGES` | Confluência entre prazos diferentes | Janela por vencimento dentro do período (`janela_gex_periodo`, `get_metrics_window`) |
| A2 | GARCH Anual sem contraparte GEX. | `confluence_core` V4 | Banda anual fora da busca de zonas | Bloco Anual × GEX até 31/12, com cobertura parcial sinalizada |
| A3 | Denominador de cobertura de OI só existia para os baldes legados (`dte_bucket`). | `gex_core.build_market_base` | Impossível validar cobertura de janelas novas | `oi_before_filters_by_maturity` (mesmo filtro, por vencimento) |
| A4 | Backtest prospectivo usava DTE fixo indexado pelo horizonte legado (`DTE_MAX['30 dias']` etc.). | `backtest_core.archive_snapshot` | Quebraria com os novos blocos | Horizonte = mín(fim do período GARCH, último vencimento da janela) |
| A5 | Validação do cache com nomes de bloco fixos da V4. | `cache_manager.validate_payload` | Rejeitaria cache V5 | `BLOCOS_ESPERADOS` V5 e `CACHE_SCHEMA = 6` |
| A6 | `use_container_width` descontinuado pelo Streamlit (aviso com prazo 31/12/2025 no 1.68). | `app.py` (5 ocorrências) | Risco de quebra em versão futura | `width="stretch"`; `streamlit>=1.50` |
| A7 | Encontrado no smoke test da própria V5: em dezembro, mês/semestre/ano têm a mesma janela GEX e a mesma Wall seria contada três vezes como fontes. | `niveis_estruturais_ativo` (V5 inicial) | Contagem de fontes inflada | Janelas idênticas viram uma fonte com rótulo combinado (`Call W1 (Mês=Semestre=Ano)`); teste dedicado |

### Mantidos e documentados (não alterados por serem fora do escopo dos itens 1–3 ou por exigirem dado real)

| # | Achado | Local V5 | Observação |
|---|---|---|---|
| B1 | Se a cotação intradiária do Yahoo for inválida, o Preço GARCH cai para o último fechamento diário com rótulo `1d`. | `garch_core.py:447–449` | Visível em "Fonte preço GARCH". Não afeta Confluência % nem as zonas (que usam bandas e Preço atual independente). |
| B2 | Resolução de IV linha a linha com `pilot.loc[index]`. | `gex_core.py:2610` | Desempenho, não correção. Vetorizar fica para uma etapa posterior. |
| B3 | Forward por paridade usa só pares Call/Put **europeus** com prêmio de referência. | `gex_core.py:2265` | Se a maioria das séries de um ativo for americana, sobram poucos pares e o carry cai para mediana do ativo ou para a hipótese q=0. Isso só pode ser confirmado com os arquivos reais; a aba Auditoria mostra "OI com hipótese q=0 %". |
| B4 | IV de mercado aceita sem IV de referência apenas em mid europeu. | `gex_core.py:2703` | Regra herdada; sem alteração. |
| B5 | Avisos `DeprecationWarning` de timedelta genérico do numpy 2.5. | origem em pandas/exchange_calendars | Só aviso; `numpy<3` no requirements. |

## 3. Consequências reais da regra pedida (não são bugs)

- **Bloco Mensal na segunda metade do mês.** O vencimento mensal de opções de ações na B3 costuma ocorrer antes do fim do mês. Depois dele, a janela "até o fim do mês" pode conter só séries semanais, poucas séries ou nenhuma. O painel não completa com vencimentos do mês seguinte: mostra `motivo_gex_indisponivel` e o bloco fica sem confluência. (Hoje, 21/12/2026, a janela mensal termina em 31/12.)
- **Dezembro** (e junho para o semestral): mês, semestre e ano podem ter a mesma janela GEX. As bandas GARCH continuam diferentes; as Walls são as mesmas e contam uma vez nas zonas.
- **Cobertura parcial.** A base GEX só tem vencimentos até 180 dias. O Anual sempre que o fim do ano estiver além disso, e o 2º semestre logo no início de julho, ficam com cobertura parcial, sinalizada no detalhe e na auditoria.
- **Base GEX do mês anterior** (ex.: primeiro pregão do mês com base do último dia útil anterior): vencimentos anteriores ao início do período não entram.

## 4. Itens 2 e 3 — regras exatas

- Lados: inferior = bandas −1,5σ/−2σ + Put W1–W3; superior = bandas +1,5σ/+2σ + Call W1–W3. Gamma Flip não tem lado e só entra numa zona já formada que continue dentro da tolerância.
- Agrupamento: níveis ordenados; um nível entra na zona aberta se `(nível − mínimo da zona) / Spot GEX × 100 ≤ tolerância`. A largura de uma zona nunca excede a tolerância.
- Zona válida: ≥ 1 banda GARCH **e** ≥ 1 Wall, só de bloco com GEX elegível.
- Ordenação: `Dist Preço→Zona %` crescente, depois `Fontes` decrescente.
- Risco/retorno de referência:
  - zona abaixo do preço (suporte) ou preço dentro de zona inferior: entrada = topo da zona (ou preço), stop = base − folga × ATR14, alvo = centro da zona de confluência mais próxima acima do preço;
  - zona acima do preço (resistência) ou preço dentro de zona superior: entrada = base da zona (ou preço), stop = topo + folga × ATR14, alvo = centro da zona mais próxima abaixo do preço;
  - sem preço válido, sem ATR ou sem zona oposta, os campos ficam vazios. Nada é preenchido por estimativa.
- ATR14: média simples do True Range dos últimos 14 pregões do OHLC diário do Yahoo já validado pelo `validate_history` (sem lacunas). Exige 15 observações.

## 5. Aceitação pendente antes de uso operacional

1. Executar `python validate_live.py` com internet em Python 3.12 e conferir, para alguns ativos: vencimentos listados em cada janela, OI antes/depois e elegibilidade, Walls e bandas.
2. Repetir a homologação de layout B3 (IN/PR/PE) e de unidade do OI já pendente desde a V4.
3. Rodar o app localmente (Windows) e no Streamlit Cloud: primeira atualização, atualização de cotações, reinício.
4. Acumular snapshots e avaliar as zonas contra zonas de controle à mesma distância do preço antes de atribuir qualquer vantagem preditiva.
