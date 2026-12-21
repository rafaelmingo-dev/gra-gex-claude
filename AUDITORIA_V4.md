# Auditoria de entrega — Confluência V4

**18/12/2026. Status: revisão de código com testes offline aprovados; homologação de mercado e produção pendentes.** Base: ZIP GRC_GX_Con-main (2)(1).zip, idêntico ao ZIP auditado anteriormente. Nenhum arquivo original foi alterado; esta é uma cópia independente.

## 1. Evidências e escopo

A auditoria V3 está em `AUDITORIA_ORIGINAL_V3.md`. O manifesto antigo não corresponde ao conteúdo Python atual e fica apenas como registro histórico. Para a V4, `inventario_funcoes.csv` é inventário AST de funções de produção com linhas de início/fim, hash da definição normalizada, correspondência V3 e indicação de alteração; não implica execução individual de cada ramo. `V3_para_V4.diff` é a diferença linha a linha de todos os arquivos Python originais, requisitos e README. O manifesto raiz registra hashes SHA-256, quantidades e resultados efetivos. A revisão nesta entrega usa os achados V3, a inspeção do código modificado, testes unitários e uma integração com documentos de protocolo artificiais. Não é correto declarar que todas as funções/ramos foram executados.

## 2. Correções, decisões e impacto

| Área | Implementação | Evidência/limitação |
|---|---|---|
| GARCH falha total | `calcular_garch_ativo` só retorna ok quando existe banda; erro parcial explícito | Testes total e parcial |
| Ajuste GARCH | flag de convergência 0, parâmetros finitos, omega>0, coeficientes não negativos, soma alpha+beta<1; variância acumulada positiva; bandas positivas | Testes do validador; ajuste arch real não executado |
| Histórico | pregões concluídos, sem datas duplicadas/lacunas, OHLC positivo coerente, Adj Close completo, base anterior ao período, fonte/hash derivado do DataFrame, parâmetros e amostra de treino | Testes offline; Yahoo pode faltar pregões, excluirá ativos. Não é hash do HTTP bruto |
| Eventos | ações da fonte; split/grupamento bloqueia banda do período; dividendos registrados, bandas nominais preservadas | Não equivale a reconciliar todo evento societário B3. Bonificações/subscrições intradiárias podem não estar refletidas no Yahoo |
| BTC | cadastro explícito, somente anual, USD e calendário contínuo | Fluxo unitário, coleta/ajuste real pendentes |
| GEX fonte | três arquivos da mesma data de download; preço PR pela tag TradDt/Dt; XML sem recover/entidades; preço por símbolo/strike/estilo/tipo/vencimento no PE; conflitos de ID não escolhidos silenciosamente | Layout real IN/PR/PE, namespace, formato e data interna PE ainda não comprovados. Se layout mudou, falha fechada; não tenta outra data se erro após seleção/extracão |
| ZIP | limites 1 GiB download, 3 GiB extração por arquivo fonte incluindo aninhados, 1000 entradas, profundidade 5, basename sem travessia, colisões rejeitadas; leitura de cabeçalho de 20KB limitada | Testes ZIP; limites operacionais não medidos com tamanho real. Cache bruto de um arquivo válido pode ser substituído por ZIP semanticamente incompatível; cache painel permanece protegido |
| Data GEX | somente sessão concluída, máximo 2 pregões de atraso, SHA-256 dos arquivos compactados | Calendário BVMF de biblioteca, não validação independente oficial de todo calendário |
| Juros | BCB SGS 1178, último valor não posterior à data da base e com até 2 pregões de atraso, conversão para taxa contínua, sem fallback numérico | Documentação oficial; acesso HTTP real bloqueado. Selic plana não curva DI |
| Tempo até vencimento | sessões BVMF após o fechamento da data-base até vencimento inclusive / 252 | Mudança deliberada em relação a np.busday_count sem feriados; pode alterar IV/Gamma/Walls |
| Tipos e unidades | CALL/PUT/PUTT; AMER/EURO; moeda BRL e PricFctr=1 de opção e subjacente. OpnIntrst é quantidade de contratos; AllcnRndLot é lote de alocação, não multiplicador. GEX mantém unidade nativa como proxy, CtrctMltplr capturado quando presente | Catálogo B3 confirma conceitos; multiplicador financeiro de cada série não validado empiricamente; outros fatores são excluídos, não convertidos por adivinhação |
| Preços | midpoint spread relativo <=50%, bid/ask válidos, last/média somente com negócios informados; referência B3 reconciliada; preço spot sem zeros | Limiar explícito de engenharia, não calibrado. A base EOD não contém feed ao vivo; o horário individual do negócio não está disponível no parser |
| IV | IV referência em faixa original; IV de mercado aceita conforme tolerâncias anteriores; mid europeu com IV referência inválida pode utilizar IV calculada válida | Testes BSM/IV. Não significa IV de opção americana exata |
| Forward | após clamp q, forward recalculado para coerência; fallback mediana ou hipótese q=0 rotulada | Hipótese q=0 não é dado observado; sem curva por vencimento nem dividendos previstos oficiais |
| Gamma/Flip | Gamma BSM permanece; desconhecido rejeitado; gamma finito; Flip em blocos de 2048, mesma fórmula; zero total sem raiz identificável | Testes derivação e caso zero; não benchmark real |
| Cobertura | OI informado antes de filtros por ativo/horizonte, percentual retido após IV/Gamma; mínimo 50%; auditoria de ausências e filtros | Métrica não inclui OI que não foi reportado; qualidade anterior preservada como qualidade dos sobreviventes, não score de confluência |
| Universo | descoberto por IDs de opções ligados a tickers à vista; sem teto fixo. BOVA11/IVVB11 entram se houver séries e histórico elegíveis | Não confirma presença atual de nenhum ativo. Regex de ticker limita universo a ações, ETFs, units e BDRs convencionais; outros mercados excluídos. Sem classificação setorial inventada |
| Preços independentes | timestamp/freshness <=30 min durante pregão; último fechamento dentro de 30 min fora de pregão; sem fallback para spot ou GARCH; refresh manual e revalidação por minuto | 30 min é tolerância operacional de latência, não garantia de feed ao vivo; pode rejeitar ativos ilíquidos; app Streamlit não executado aqui |
| Cache | schema 5, hashes dos motores, arquivo temp exclusivo e substituição atômica, lock global worker, rejeita base regressiva/perda de bloco na mesma referência, preserva cópia imediatamente anterior para base nova | Cache local confiável em pickle (não abrir arquivos externos); lock não se estende a ferramentas legadas chamadas diretamente. Falha no snapshot/limpeza não invalida painel já gravado |
| Worker | timeout interface 3600 s estrutural/300 s cotações, encerramento do subprocesso, fila de logs, portabilidade resource opcional, retenção raw/work 15 dias | Sem benchmark Cloud/Windows, fila pode omitir logs em excesso, UI ainda aguarda processo; expansão pode elevar RAM e tempo |
| UI | aba auditoria, botão atualizar preço, alertas de preço desabilitados quando base ou preço vencidos, hashes e funil | Renderização real não validada; GARCH puro é leitura registrada na atualização estrutural, não feed ao vivo. Leituras estruturais antigas são históricas |
| Backtest | coleta prospectiva, primeira observação válida diária, horizonte fixo completo após publicação e antes do fim de banda/faixa GEX, OHLC real, comparações pareadas, exclusões | Sem snapshots reais no ZIP, sem estatísticas. Não há recuperação de cadeia histórica nem teste de superioridade ajustado por distância ou dependência de amostras |
| Legado | imports Matplotlib sob demanda; dev requirements para mplfinance | Funções gráficas legadas inspecionadas mas não renderizadas. Mantidas para compatibilidade |

## 3. Regras preservadas

GARCH(2,2), períodos civis e fórmula exponencial, bandas ±1,5σ/±2σ; pareamento mensal×30D, semestral×90D, semestral×180D, anual isolado, GEX 60D fora; W1 exclusiva da principal e W2/W3 da secundária; Call superior, Put inferior; mesmo algoritmo de seleção de Walls; normalização da confluência por spot GEX, distância por preço atual; três preços distintos. A proteção contra cobertura insuficiente e dados inválidos é uma alteração de elegibilidade, não um score ou sinal. A diferença temporal entre períodos civis e DTE continua deliberada: confluência é geométrica, não confirmação de duas previsões de mesmo horizonte.

## 4. Testes e limitações de execução

Executado `python -m compileall -q .` com sucesso. `python -m pytest -q tests` passou em 41 casos até esta revisão. Os testes verificam fórmulas com números matemáticos, falhas de ajuste, bandas, preços, horizontes, Walls, cache, parser e backtest por fixtures de teste explicitamente artificiais, não dados do mercado. Os módulos de núcleo importaram com dependências matemáticas instaladas; `arch`, `yfinance` e `streamlit` não estavam instalados e tentativa de instalar `arch`/`yfinance`/`streamlit` falhou por indisponibilidade de versões no índice acessível. Não houve execução do modelo arch real, do Streamlit, nem do worker online completo. Probes HTTP de B3, SGS e Yahoo falharam por DNS (`NameResolutionError`). Não há resultados reais de mercado incluídos. Nenhum valor de mercado foi inventado.

## 5. Fontes documentais confirmadas

- Banco Central, SGS 1178, Selic anualizada base 252: https://dadosabertos.bcb.gov.br/dataset/1178-taxa-de-juros---selic-anualizada-base-252
- B3, catálogo de preços BVBG.086, p. 16, campo 5.4 (OpnIntrst): https://www.b3.com.br/data/files/16/70/29/9C/6219D710C8F297D7AC094EA8/Catalogo_precos_v1.3.pdf
- B3, glossário cadastro consolidado 2024, pp. 5–7, CtrctMltplr, AllcnRndLot e PricFctr: https://www.b3.com.br/data/files/52/74/1E/14/4BA6D8103152D4C8AC094EA8/Glossario%20InstrumentsConsolidatedFile%202024.pdf
- B3, Pesquisa por pregão: https://www.b3.com.br/pt_br/market-data-e-indices/servicos-de-dados/market-data/historico/boletins-diarios/pesquisa-por-pregao/pesquisa-por-pregao/

## 6. Aceitação pendente antes de uso operacional

1. Instalar dependências em Python 3.12 e repetir testes. Executar `validate_live.py` com acesso à rede. Revisar os arquivos IN/PR/PE reais: namespaces, tags, múltiplos fluxos, duplicidades legítimas, datas internas, layout PE e unidade/fator por instrumento. Validar empiricamente `OpnIntrst`, `CtrctMltplr`, quantidade e prêmio com documentos e amostras B3; não considerar a exposição monetária homologada antes disso.
2. Conferir amostras reais de diferentes ativos e vencimentos contra fonte, incluindo moneyness e cobertura antes/depois, ajustes GARCH convergentes, eventos societários, calendário e taxa SGS. Comparar V3/V4 onde mesmos insumos forem aplicáveis; diferenças de taxa, pregões, filtros e carry são esperadas. Não alegar regressão de valores reais sem executá-la.
3. Rodar interface, primeira atualização, atualização de cotações, reinício, falhas de rede, concorrência e mudanças de sessão, em Windows e Streamlit Cloud. Medir tempo/RSS e memória máxima. Ajustar limites somente com evidência.
4. Construir base histórica real; validar prospectivamente contra bandas e Walls isoladas, ajustando por distância e dependência temporal, com separação fora da amostra. Sem esse passo não existe evidência de vantagem preditiva.

O painel é ferramenta de pesquisa quantitativa, não execução de ordens nem recomendação de investimento. Os números 30 min, 2 pregões, 50% cobertura, 50% spread e limites de timeout/cache foram escolhidos como políticas iniciais conservadoras, não estimados estatisticamente. Devem ser revisados após homologação. A entrega não é certificação de produção.
