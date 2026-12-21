# Auditoria técnica — GARCH × GEX Confluência V3

**Objeto:** `GRC_GX_Con-main (2).zip`. Inspeção estática dos cinco módulos Python e arquivos auxiliares, compilação, análise de símbolos e testes sintéticos selecionados. Não é certificação de execução em produção. Nenhum código original foi alterado. Os testes não usaram cotações reais. `arch`, `yfinance` e `streamlit` não estavam instalados no ambiente; funções isoladas foram testadas com módulos substitutos somente para permitir importação. O ajuste GARCH, a ingestão B3 real, o deploy e a renderização real não foram executados. As rotinas legadas de HTML/gráfico foram triadas estaticamente, não validadas visualmente nem todas exercitadas.

## Inventário e integridade

| Arquivo | Linhas físicas | SHA-256 coincide com JSON antigo? |
|---|---:|---|
| app.py | 1730 | Não |
| panel_worker.py | 548 | Não |
| gex_core.py | 7175 | Não |
| garch_core.py | 560 | Não |
| confluence_core.py | 764 | Não |
| requirements.txt | 12 | Sim |
| .streamlit/config.toml | 8 | Sim |
| .gitignore | 6 | Sim |
| README.md | 40 | Não |

O JSON é um registro histórico incompatível com o ZIP atual. Não comprova preservação byte a byte nem autoriza afirmar que a versão atual foi validada. Não há suite de testes, arquivos B3 de exemplo, logs de deploy ou cache calculado no ZIP.

## Achados prioritários

1. **Alta — sucesso falso do GARCH:** `confluence_core.py:520–554`, `panel_worker.py:410–435, 491–525`. Três falhas de bandas retornam ok=True e não entram no dicionário global de erros. O cache novo pode substituir um resultado anterior superior. Reproduzido com três exceções simuladas. Solução: status por período, propagar erros, validar número de blocos efetivamente calculados; não chamar cache parcial de completo.
2. **Alta — idade da cotação:** `panel_worker.py:131–297`, `garch_core.py:414–429`, `app.py:83–111, 638–692`. Último valor retornado pode estar defasado e continua sendo chamado atual. Nenhum refresh automático ou TTL. O cache também pode sobreviver por vários dias sem aviso de atraso. Registrar timestamp, sessão e estado de atualidade por ativo; não substituir indisponível por número antigo sem distinção.
3. **Alta — não convergência GARCH:** `garch_core.py:495–537`. Flag armazenada, warnings desativados, bandas calculadas sem exigir convergência. Validar convergência/parametrização/variância, registrar motivo e impedir uso operacional de ajuste inválido.
4. **Alta — sessão B3 insuficientemente validada:** `gex_core.py:430–565, 1140–1873, 2730–2980`. Extensão de arquivo não é prova de esquema, tipo ou data. PriceReport lê data mas não exige coerência com sessão; referência une por ticker sem cruzar strike, vencimento e estilo. Parser com recover=True pode aceitar XML truncado. Falha de parse após seleção não retrocede. Adicionar fixtures reais e validação de esquema, datas, contagens e chaves.
5. **Alta — qualidade/IV com viés de seleção:** `gex_core.py:2590–2650, 3894–4057`. Exige IV B3 válida para aceitar IV de mercado, descarta IV fora de faixa e mede qualidade depois desse descarte. Cobertura de IV tende a 100% por construção; não significa cobertura do OI original. Medir OI e gamma excluídos por motivo, por ativo e horizonte, além da qualidade das sobreviventes.
6. **Alta — taxa e unidades:** `gex_core.py:160, 1841–1854, 2162–2415, 2686–2712`. Taxa fixa 14,15% a.a. sem data/curva; np.busday_count não usa feriados B3; q clipado pode divergir do forward armazenado; multiplicador/OI/fator de preço dependem de contrato e arquivo oficial, não comprovados neste pacote. Não mudar multiplicação arbitrariamente; validar com dados oficiais e testes de unidade.
7. **Alta — concorrência e disponibilidade:** `app.py:119–198`, `panel_worker.py:99–116`, `gex_core.py:250–565`. Worker separado mas UI aguarda stdout; sem timeout global, lock, cancelamento, diretórios por job ou arquivo temporário único. Risco de dois workers apagarem arquivos um do outro. Cache atômico protege contra escrita interrompida isolada, não coordena concorrência.
8. **Alta — risco metodológico:** GARCH mensal/semestral são períodos civis ancorados no último preço anterior; GEX usa DTE móvel exclusivo, ancorado na sessão B3. Em fim do mês há grande diferença de datas terminais. A proximidade matemática não mede probabilidade de reversão, suporte ou resistência observados. Preservar regras existentes e documentar datas; eventual horizonte alinhado deve ser opção nova, testada separadamente.
9. **Média — universo inconsistente com comentários:** 40 ativos B3 em ambos os motores, nenhum BTC no GARCH e nenhum BOVA11 no conjunto. `panel_worker.py:300–323` retorna None para BTC; comentário `gex_core.py:52` promete BOVA11. Universo fixo, não mercado inteiro; confirmar elegibilidade e objetivo antes de adicionar ativos.
10. **Média — legado quebrado:** `gex_core.py:5988–6015, 6331–6804` referencia plt/mticker não definidos; mplfinance import local não declarado. Não é causa demonstrada de falha do app atual, que usa Plotly. Separar legado ou reparar dependências e testes.
11. **Média — rastreabilidade, cache e exportação:** metadados detalhados de B3 construídos em run_full_pipeline não integram payload integral; ZIP CSV contém só 4 tabelas, sem manifesto de fontes, parâmetros, versões, cobertura e erros por bloco. Hashes verificam código, não qualidade dos dados. Cache pickle exige origem confiável; não carregar pickle de terceiros.
12. **Média — portabilidade e manutenção:** import resource é incompatível com Windows nativo; diretório de cache relativo ao projeto, sem política de retenção/persistência; versões por faixa não reproduzem ambiente; não há CI. Import de gex após carregar cache cria diretórios e muda opções pandas/warnings globalmente. `xml_creation_time` lê arquivo inteiro antes de cortar os primeiros 20 kB; cópias de DataFrames e cálculo de flip desnecessário ao conjunto aumentam RAM. Medir antes/depois; não afirmar economia quantificada sem benchmark.
13. **Média — robustez de entrada:** `bsm_price`/`solve_market_iv` tratam tipo desconhecido como PUT; GEX sinaliza todo não CALL negativamente. Fallback spot só testa NaN, não valores zero/negativos. Validar finitude, tipo e positividade; preservar contagem de descartes.
14. **Baixa — apresentação:** radar mostra preço e três diferenças, sem timestamp individual, qualidade ou lado do par na tabela rápida; estrela usa valor não arredondado, podendo mostrar Conf 1,00% com aviso <1%. `dataframe_display` configura coluna textual contendo Preço como número; comportamento real não testado. Anual zero após ultrapassar 2 sigma não é distância física. Exibir significado explícito.

## Testes realizados

- Compilação Python dos cinco módulos: 5/5.
- 16 verificações sintéticas positivas: IV roundtrip call/put (2), gamma por diferença finita call/put (2), bordas das quatro faixas DTE (4), distância e posição da zona dentro/abaixo/acima/ausente (4), separação dos lados e mínimo em W1 e W2/W3 (4).
- Reproduções negativas: três falhas de bandas ainda resultam em ok=True; tipo de opção UNKNOWN retorna preço de put; extração de cotação de 2020 retorna valor sem rejeição. Estes são cenários artificiais, não observações do mercado.
- Análise de símbolos: plt e mticker indefinidos nas funções de gráfico legado listadas abaixo.
- Não foi executado backtest; não há comprovação de poder preditivo, estabilidade de ajustes reais, disponibilidade dos 40 ativos na B3/Yahoo, completude do OI ou limites de RAM do Cloud.

## Mapa de funções e pontos de revisão

A numeração corresponde exatamente aos arquivos extraídos. Funções internas aparecem após a função que as contém. As notas são revisão estática e triagem, não declaração de que cada ramo foi testado.

### garch_core.py

| Linhas | Função | Revisão |
|---|---|---|
| 282–283 | `agora_local` | Data corrente de São Paulo sem fuso no objeto final; explicitar convenção nas saídas. |
| 285–286 | `eh_cripto` | Classificação depende de ATIVOS; BTC ausente, logo caminho cripto não acessível pelo worker. |
| 288–294 | `ticker_yahoo` | Anexa .SA para B3; validar mapeamento, mudanças de ticker e existência na fonte. |
| 296–300 | `achatar_colunas` | Assume primeiro nível do MultiIndex; validar os dois formatos suportados pela fonte. |
| 302–309 | `normalizar_timestamp` | Converte timestamps com fuso; timestamps ingênuos mantidos sem origem explícita. |
| 311–412 | `baixar_historico_diario` | Quatro tentativas da mesma fonte; valida OHLC e número de linhas, não atualidade, duplicatas, preços positivos ou integridade cronológica. |
| 324–355 | `validar` | Valida OHLC, histórico mínimo e ordenação; sem deduplicação/atualidade. |
| 357–366 | `download_periodo` | Download diário por período; retry usa mesmo endpoint. |
| 368–374 | `ticker_history` | Fallback pela interface Ticker, mesma fonte. |
| 376–386 | `download_datas` | Fallback com datas explícitas. |
| 414–429 | `baixar_preco_mais_recente` | 1m, 5m e fechamento diário; sem limite de idade nem verificação explícita de positividade/finiteza na função. |
| 431–446 | `inicio_periodo` | Início de mês/semestre/ano civil; não é janela móvel. |
| 448–459 | `fim_periodo` | Fim civil correspondente; coerente com âncora do período. |
| 461–471 | `rotulo_periodo` | Rótulo do período civil; não implica horizonte móvel. |
| 473–483 | `sessoes_b3_no_periodo` | BVMF, fallback silencioso dias de semana sem feriados; registrar fallback. |
| 485–488 | `dias_corridos_no_periodo` | Contagem inclusiva de dias; aplicável à cripto se habilitada. |
| 490–493 | `horizonte_periodo` | Escolhe calendário pelo mercado cadastrado. |
| 495–518 | `obter_ajuste_garch` | Treina antes da abertura do período; GARCH(2,2), média constante, normal; flag de convergência armazenada, mas não rejeitada. Chave do cache não inclui conteúdo histórico. |
| 520–537 | `calcular_bandas_periodo` | Soma variâncias previstas, transforma em bandas exp(±k sigma); sem média prevista, sem validação de convergência, sem ajuste explícito da âncora por eventos societários; previsão integral do período. |
| 539–560 | `analisar_status` | Classifica posição/distância; zero fora de ±2σ significa alerta de ultrapassagem, não distância geométrica; não valida entrada diretamente. |

### confluence_core.py

| Linhas | Função | Revisão |
|---|---|---|
| 59–81 | `validar_configuracao` | Confirma os três blocos e bandas permitidas; não é teste end-to-end. |
| 87–92 | `numero_seguro` | Converte valores finitos; não exige positividade. |
| 95–119 | `lista_walls` | Extrai ranks e lados sem recalcular; rank malformado pode causar exceção. |
| 122–126 | `tolerancia_call_put_v3` | Lê tolerância do GEX; ramo legado de agrupamento. |
| 132–143 | `copiar_dados_wall_v3` | Normalização dos campos; pressupõe chaves obrigatórias. |
| 146–168 | `construir_regiao_single_v3` | Conserva gamma e participação separados por lado. |
| 171–210 | `construir_regiao_call_put_v3` | Agrupa mesmo rank e strike próximo; não usado na seleção direcional corrente. |
| 213–247 | `construir_regioes_gex_v3` | Caminho legado de agrupamento; manter separado da regra vigente. |
| 250–280 | `construir_regioes_direcionais_v3` | Usa cada wall individualmente; ordena por rank/lado. |
| 274–278 | `chave` | Chave de ordenação/desempate da função externa. |
| 283–293 | `bandas_direcionais_para_regiao_v3` | Put para bandas inferiores, Call para superiores; depende de prefixo textual. |
| 296–381 | `metricas_zona_v3` | Fórmulas consistentes nos exemplos sintéticos; posição desconhecida guarda False mais N/D, não confundir com fora. |
| 384–477 | `comparar_bandas_regioes_v3` | Normaliza diferença pelo spot; usa preço independente na distância; não exige qualidade mínima/validade do ajuste. |
| 480–496 | `melhor_comparacao_v3` | Menor diferença percentual; desempate por rank, compartilhamento e texto; não considera qualidade ou proximidade do mercado. |
| 488–495 | `chave` | Chave de ordenação/desempate da função externa. |
| 499–517 | `resultado_anual_garch` | Leitura anual resumida; não conserva objeto completo de bandas nem explica erro em caso de falha. |
| 520–554 | `calcular_garch_ativo` | ERRO confirmado: ok=True incondicional mesmo com três períodos inválidos; erros internos não propagados pelo worker. |
| 557–564 | `linha_vazia` | Estrutura auxiliar para linha sem dados; não valida completude. |
| 567–658 | `calcular_confluencia_ativo` | Separa três preços e horizontes; mantém métricas completas em memória; resultados podem ser todos N/D e ainda contar como sucesso. |
| 661–664 | `formatar_par` | Formata par selecionado; retorna SEM DADOS quando vazio. |
| 667–716 | `linha_radar` | Organiza métricas; ordenação pelo mínimo dentre três horizontes, não probabilidade. |
| 719–724 | `dataframe_radar` | Ordenação determinística por menor diferença e ativo. |
| 727–749 | `dataframe_detalhes` | Exporta melhor par da camada ou linha vazia; camada inválida cai na secundária. |
| 752–764 | `dataframe_todas_comparacoes` | Exporta todas as combinações disponíveis; não inclui as rejeitadas nem causa da ausência. |

### panel_worker.py

| Linhas | Função | Revisão |
|---|---|---|
| 22–26 | `mem_max_mb` | Métrica RSS pico com unidade Linux; import resource impede execução em Windows nativo. |
| 29–38 | `mem_current_mb` | Leitura /proc Linux; N/D fora desse ambiente. |
| 41–46 | `mem_text` | Formata RSS e pico; diagnóstico útil, não impõe limite. |
| 49–50 | `log` | Flush imediato, visível no app. |
| 53–58 | `sha256_file` | Hash por blocos; correto para integridade de bytes. |
| 61–70 | `core_hashes` | Cobre quatro arquivos, não app, configuração ou versões resolvidas. |
| 73–96 | `instalar_runtime_gex_sem_copia` | Instala estado sem duplicar preparação; não carrega COTAHIST, intencional. |
| 99–116 | `salvar_pickle_atomico` | fsync e replace; valida schema mínimo apenas; .part compartilhado, risco concorrente e pickle só para cache confiável. |
| 119–128 | `_normalizar_momento_mercado` | Converte fuso conhecido; mantém timestamp ingênuo sem validar a idade. |
| 131–161 | `_serie_close_de_download` | Trata dois arranjos MultiIndex; não ordena/valida atualidade das cotações. |
| 164–297 | `buscar_precos_atuais` | 1m, fallback 5m, individual; não substitui pelos outros preços; ausência de TTL e latência não controlada. |
| 300–323 | `calcular_btc_anual` | Inacessível na prática: BTC não está em ATIVOS; erro em período pode passar silenciosamente. |
| 326–538 | `main` | Pipeline sequencial; aceita resultados parciais, não valida quantidade de blocos utilizáveis; omite erros de banda e metadados B3 detalhados; sem lock. |

### app.py

| Linhas | Função | Revisão |
|---|---|---|
| 61–66 | `sha256_file` | Mesmo cálculo do worker, por blocos. |
| 69–80 | `current_core_hashes` | Confere código dos motores/worker; não valida dependências efetivas ou conteúdo financeiro. |
| 83–111 | `carregar_cache` | Deserializa pickle antes de verificar schema/hash; verifica presença de resultados, não conteúdo nem idade. |
| 114–116 | `ultimas_linhas` | Janela de logs recente, reduz volume exibido. |
| 119–198 | `executar_worker` | Processo isolado, leitura bloqueante de stdout, sem timeout, lock ou cancelamento explícito; vários clientes podem iniciar workers. |
| 205–212 | `fmt_num` | Formata número finito para pt-BR; NaN vira travessão. |
| 215–217 | `fmt_pct` | Acrescenta símbolo %, pressupõe valor já em pontos percentuais. |
| 220–234 | `fmt_gamma` | Abrevia em mil/mi/bi; separador decimal de saída não segue fmt_num. |
| 237–246 | `fmt_momento` | Converte fuso conhecido e exibe minutos; não informa idade. |
| 249–266 | `dataframe_display` | Heurística por nome; coluna textual como Posição da zona vs Preço recebe NumberColumn, risco de renderização a testar com Streamlit real. |
| 371–388 | `bandas_garch_do_periodo` | Recupera mensal/semestral sem recalcular; anual só possui resumo. |
| 391–440 | `leitura_garch_puro` | Usa preço GARCH, mantém leitura independente; suprime erro em N/D com log. |
| 443–471 | `adicionar_leituras_garch` | Mapeia leitura mensal e semestral às linhas; sem efeito sobre confluência. |
| 474–493 | `tabela_principal` | Seleciona colunas técnicas; não mostra datas de cada preço nem convergência. |
| 496–515 | `_texto_garch_resumido` | Resumo visual do status; pode omitir qual banda é alvo em estados não normais. |
| 518–550 | `tabela_garch_puro` | Mostra três períodos e ordena pela confluência, não por status GARCH. |
| 553–599 | `_alerta_posicao_estrutura_w1` | Alerta usa a mesma W1 selecionada; coerente com regra direcional. |
| 602–635 | `_texto_confluencia_radar` | Estrela para valor bruto <1%; arredondamento pode mostrar 1,00% junto com estrela; alvo quando distância zero. |
| 638–692 | `tabela_radar_w1` | Monta radar enxuto, omite idade, qualidade e lado do par na célula principal. |
| 695–727 | `_css_confluencia_radar` | Intensidade contínua por diferença e contorno por alerta; não é score novo, mas pode sugerir confiança visual. |
| 730–909 | `dataframe_radar_w1` | HTML com escape para ticker/células; layout responsivo definido, não testado em dispositivo. |
| 912–925 | `tabela_secundaria` | Melhor par W2/W3 por bloco, detalhes adicionais em outra tabela. |
| 928–1223 | `grafico_niveis` | Plotly com quatro bandas, duas walls e três preços; não é gráfico temporal; preço/spot gerais do ativo, não necessariamente do bloco; sem teste visual real. |
| 1226–1290 | `render_item` | Exibe métricas e região selecionada; HTML interpola dados internos; tratar escape se entrada externa futura. |
| 1293–1340 | `gerar_zip_csv` | Exporta quatro CSVs de resultados; faltam metadados B3 completos, status por período e dados brutos para reprodução. |

### gex_core.py

| Linhas | Função | Revisão |
|---|---|---|
| 220–226 | `current_brazil_date` | Data de São Paulo com fallback local silencioso. |
| 229–235 | `valid_zip_file` | Checa existência, tamanho e assinatura ZIP; não verifica CRC integral ou esquema. |
| 238–247 | `make_session` | Sessão HTTP e cabeçalhos comuns. |
| 250–365 | `download_pregao` | Timeout de conexão/leitura, .part e preservação de ZIP; sem limite total, lock ou tamanho máximo. |
| 368–427 | `extract_recursive` | Extrai por basename e profundidade limitada; sem cota de bytes/arquivos; colisão de nomes possível. |
| 430–455 | `xml_creation_time` | read_bytes carrega arquivo inteiro para ler 20 kB; fallback mtime pode não ser a data real do documento. |
| 458–476 | `choose_latest_xml` | Escolhe extensão e horário, não conteúdo/tipo ou data de negócio. |
| 479–501 | `choose_reference_text` | Escolhe maior TXT/CSV; não confere layout nem sessão. |
| 504–565 | `extract_and_validate_session` | Validação declarada semântica é estrutural por extensão; diretório compartilhado é apagado; conteúdo errado pode ser aceito. |
| 568–578 | `invalidate_semantically_bad_cache` | Remove ZIP rejeitado; erros de remoção silenciosos. |
| 586–696 | `download_cotahist_year` | Download histórico com cache e fallback; fora do fluxo conjunto atual. |
| 699–899 | `parse_cotahist_assets` | Parser de largura fixa para mercado à vista; fora do fluxo atual; sem fixture real testada. |
| 902–1094 | `load_b3_price_history` | Complementa ano anterior e filtra referência; erros parciais tolerados; sessão não fechada explicitamente; fora do worker. |
| 1097–1109 | `child_text` | Helper XML de extração textual. |
| 1113–1131 | `process_memory_mb` | Diagnóstico de memória, não orçamento de memória. |
| 1134–1138 | `memory_text` | Formata diagnóstico de RAM. |
| 1140–1348 | `parse_instruments` | Duas passagens iterparse, filtro IDs/tuplas; recover=True, namespace fixo, deduplicação último registro; sem verificação de schema. |
| 1268–1274 | `opt_text` | Extrai campo de opção no XML; ausente vira None. |
| 1351–1509 | `parse_price_report` | Extrai apenas IDs necessários; recover=True, data lida porém não reconciliada, duplicatas keep=last. |
| 1412–1418 | `value` | Extrai campo PriceReport por namespace. |
| 1512–1601 | `parse_reference_premium` | CSV ; com cabeçalho ignorado, nomes fixos, chunks e filtro; sem conferência de layout e correspondência de strike/estilo/data com cadastro. |
| 1604–1873 | `build_market_base` | Merges com validação cardinalidade; fallback spot apenas NaN; não cruza datas de cotação; não filtra tipo/estilo, fator de preço ou validade de negociação; dias úteis sem feriados. |
| 1880–1913 | `weighted_median` | Mediana ponderada para forward; pressupõe entradas válidas. |
| 1916–1994 | `bsm_price` | BSM com carry; teste sintético OK; qualquer tipo diferente de CALL é tratado como PUT. |
| 1997–2099 | `solve_market_iv` | Brent com limites europeus e bracket; roundtrip sintético OK; tipo inválido herda problema do preço. |
| 2065–2077 | `objective` | Diferença entre preço BSM e prêmio informado, para Brent. |
| 2102–2159 | `bsm_gamma` | Gamma BSM; derivada numérica sintética OK; entradas inválidas geram NaN. |
| 2162–2415 | `estimate_forwards_and_carry` | Paridade de prêmios teóricos EURO, dois pares mínimos; q limitado [-10%,50%]; forward original não recomposto quando q sofre clipping; fallback mediana/zero. |
| 2418–2727 | `compute_iv_gamma_gex` | IV B3 obrigatória para aceitar IV mercado; filtro 5–300%; taxa fixa 14,15%; contrato americano proxy; tipo não CALL assinado como put; OI direto sem comprovação no ZIP; gamma inválido não explicitamente filtrado. |
| 2730–3044 | `run_full_pipeline` | IN/PR/PE até 10 dias de retrocesso; só falhas na seleção de arquivo retrocedem; parser/matemática posteriores não tentam dia anterior; metadados úteis não chegam integralmente ao app. |
| 3052–3151 | `prepare_panel_data` | Normalização sem cópia opcional, não impõe schema completo nem remove não finitos. |
| 3203–3217 | `chart_trading_days_for_horizon` | Número de pregões visual legado; não é DTE. |
| 3220–3239 | `gex_scope_text` | Descreve escopo por faixas exclusivas ou vencimento específico. |
| 3245–3256 | `br_number` | Formatação de números em pt-BR. |
| 3259–3263 | `br_money` | Formatação monetária. |
| 3266–3294 | `compact_brl` | Abrevia valores monetários. |
| 3297–3306 | `br_pct` | Formatação percentual. |
| 3309–3326 | `format_level` | Formata nível e ausência. |
| 3333–3360 | `filter_horizon` | Faixas exclusivas; quatro testes de borda OK; cópias redundantes. |
| 3363–3391 | `filter_asset` | Ativo e horizonte ou vencimento específico; vencimento exato ignora horizonte por design. |
| 3394–3461 | `aggregate_by_strike` | Soma gamma por lado; sum padrão pode virar zero se todos NaN; não valida tipo desconhecido. |
| 3465–3516 | `wall_separation_threshold` | 2× P75 dos gaps em 70–130% do spot; sensível à malha; gap zero se insuficiente. |
| 3519–3722 | `select_distinct_walls` | Picos locais primeiro, completa por concentração; W2/W3 não necessariamente segundo/terceiro maior bruto; definir desempates estáveis. |
| 3632–3680 | `try_add` | Adiciona pico respeitando distância mínima. |
| 3725–3891 | `calculate_flip_curve` | Matriz 201 cenários, raiz mais próxima por interpolação; proxy de sinais, não posição observada; pode consumir memória; não necessário à confluência. |
| 3894–4057 | `calculate_quality` | Score heurístico do GEX apenas; denominador pós-filtro, pode mascarar OI descartado; IV coverage tende 100% por construção. |
| 4061–4085 | `proximity_status` | Classificação de distância no GEX legado; não é classificação de confluência. |
| 4088–4446 | `decision_layer_metrics` | Deriva assimetria, W1 mais próxima e faixa entre walls; não é usado como recomendação pelo núcleo conjunto. |
| 4449–4554 | `calculate_metrics` | Consolida walls, gamma, flip, qualidade; inclui objetos não utilizados pelo radar conjunto. |
| 4564–4566 | `invalidate_metrics_cache` | Limpa memoização por ativo/horizonte. |
| 4569–4594 | `get_metrics` | Cache por ativo/horizonte/vencimento; depende de invalidação ao trocar base. |
| 4597–4800 | `summary_for_horizon` | Tabela de resumo GEX legado, não usada pelo app conjunto. |
| 4631–4642 | `wall_value` | Extrai rank ou NaN. |
| 4808–4818 | `compact_nearest_label` | Abrevia rótulo de nível próximo, legado. |
| 4821–4967 | `summary_multi_horizon` | Resumo legado, inclui BTC sem cadeia GEX; ordenação própria, não usada pelo conjunto. |
| 4977–5150 | `build_export_package` | Exportação GEX legado com séries e metadata; apaga diretório compartilhado, não é o download do app. |
| 5312–5319 | `proximity_badge` | HTML de status de proximidade legado. |
| 5322–5533 | `quick_read_html` | Painel rápido HTML legado; não exercitado no app atual. |
| 5536–5684 | `summary_multi_table_html` | Tabela multi-horizonte HTML legada. |
| 5687–5842 | `cards_html` | Cartões HTML de métricas legadas. |
| 5846–5946 | `walls_detail_html` | Detalhe HTML das paredes legadas. |
| 5853–5883 | `rows_for` | Constrói linhas HTML legadas por lado. |
| 5959–5985 | `axis_brl_formatter` | Formata eixo monetário legado. |
| 5988–6015 | `default_chart_colors` | ERRO: plt não definido no módulo. |
| 6018–6184 | `add_price_level_lines` | Chama default_chart_colors; depende de plt ausente por via indireta. |
| 6189–6328 | `plot_price_with_gex_levels` | Gráfico histórico legado; mplfinance import local, não declarado nas dependências; depende de rotina de cores quebrada. |
| 6331–6507 | `plot_net_gex_by_strike` | ERRO: plt e mticker indefinidos; caminho não usado pelo app. |
| 6510–6654 | `plot_gross_gamma_calls_puts` | ERRO: plt e mticker indefinidos; caminho não usado pelo app. |
| 6657–6763 | `plot_by_expiry` | ERRO: plt e mticker indefinidos; caminho não usado pelo app. |
| 6767–6804 | `matplotlib_figure_to_data_uri` | Conversão figura PNG; plt.close sem import. |
| 6807–6827 | `responsive_png_html` | Encapsula PNG em HTML; depende do conversor legado. |
| 6835–6920 | `series_table_html` | Tabela HTML legada das séries; não executada no conjunto. |
| 6927–6985 | `quality_html` | Exibe score e componentes legados; não mede cobertura anterior ao filtro. |
| 6992–7145 | `methodology_html` | Documentação HTML legada; revisar divergências de universo e taxa. |
| 7153–7166 | `initialize_runtime` | Inicializa base/cópia/histórico e limpa cache; worker usa variante sem cópia. |
| 7169–7175 | `load_complete_bundle` | Pipeline mais COTAHIST; propositalmente não chamado pelo worker. |

## Plano de correção e critérios de aceite

**P0:** sucesso real por ativo/período, validação de sessão e idade, convergência, snapshot e concorrência. Tests: falha total/partial, cache anterior, datas divergentes, XML truncado, atualização simultânea.

**P1:** metodologia e qualidade. Registrar taxa com data/fonte, conferir unidade OI/fator e calendário oficial, medir cobertura anterior aos filtros, preservar regras direcionais e DTE exclusivos; testes de proventos/desdobramentos, vencimento curto, IV ausente, tipo inválido e contrato ajustado.

**P2:** reprodutibilidade e operação. Manifesto de dados e versões, logs, export completo, dependências resolvidas, CI em Python 3.12, teste em Linux/Windows se necessário e benchmark RAM/tempo. Separar código legado e interface ativa.

**P3:** validação econômica fora da amostra sem look-ahead, avaliando estabilidade das walls e frequência de toque/reação nas zonas. Não otimizar parâmetros usando o mesmo período de avaliação.

Não se recomenda reescrever tudo nem alterar os parâmetros matemáticos sem validação específica. O código atual não foi corrigido por esta auditoria.
