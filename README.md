# GARCH × GEX — Confluência V5

Painel Streamlit que procura **zonas de interesse** (possíveis suportes e resistências) onde as bandas de volatilidade GARCH(2,2) e as Walls de gamma (GEX) das opções da B3 ficam em níveis de preço próximos.

**Estado: código revisado e testado offline; homologação com dados reais pendente.** O painel não contém cotações nem resultados fabricados e não traz cache inicial. Os testes em `tests/` usam só números matemáticos e documentos de protocolo artificiais, isolados do app. Testes aprovados não equivalem a fonte real aprovada.

## O que mudou na V5

1. **GEX alinhado ao período da banda GARCH.** Cada bloco usa todas as opções cujo vencimento cai dentro do mesmo período civil da banda:
   - **Mensal**: vencimentos até o último dia do mês;
   - **Semestral**: vencimentos até 30/06 ou 31/12;
   - **Anual**: vencimentos até 31/12, limitado ao horizonte máximo da base GEX (180 dias). Quando o período passa desse limite, o painel marca **cobertura parcial**.

   A janela é cumulativa e nunca inclui vencimentos anteriores ao início do período. As faixas fixas 30D/90D/180D e o GEX 60D saíram da confluência. A cobertura de OI agora é medida por vencimento dentro da janela.
2. **Zonas entre períodos (aba "Zonas de interesse").** Bandas GARCH de qualquer período, Walls W1–W3 de cada janela e Gamma Flip do mesmo lado são agrupados quando ficam a até X% do Spot GEX (padrão 1%, ajustável). Uma zona só existe se tiver ao menos **uma banda GARCH e uma Wall do mesmo lado** (Call × bandas superiores, Put × bandas inferiores). Janelas GEX idênticas (por exemplo, em dezembro, mês, semestre e ano terminam todos em 31/12) contam como uma única fonte.
3. **Leitura pelo preço.** As zonas são ordenadas pela distância do Preço atual. Para cada zona o painel mostra a largura em % e em ATR14 e um risco/retorno de referência: entrada na borda mais próxima, stop na borda oposta ± folga × ATR14, alvo no centro da zona de confluência mais próxima do outro lado do preço.

Detalhes, achados da auditoria e limitações estão em `docs/ANALISE_V5.md` e `CHANGELOG.md`.

## Como usar (Python 3.11 ou 3.12)

```bash
python -m pip install -r requirements.txt
streamlit run app.py
```

Na primeira abertura, clique **Preparar painel agora**. Depois:
- **Atualizar painel**: renova B3, GARCH, GEX e eventos;
- **Atualizar somente cotações**: renova só a distância do preço às zonas, sem recalcular bandas e Walls.

Depois de um novo fechamento diário, de uma mudança de mês ou de base vencida, é preciso a atualização completa. Não é feed em tempo real. Sem dados válidos, o painel mostra N/D e não inventa resultado. A primeira execução precisa de internet.

### Validação sem interface (recomendado antes do primeiro uso)

```bash
python validate_live.py --output .panel_cache/painel_v5.pkl
```

Executa o pipeline real (B3, BCB SGS 1178, Yahoo Finance) e termina com código diferente de zero se não conseguir calcular. Revise o resultado, principalmente o layout dos arquivos B3 e as janelas por período.

### GitHub e Streamlit Community Cloud

1. Crie um repositório e envie **o conteúdo desta pasta** (não o ZIP). O `.gitignore` já exclui `.panel_cache/`, caches e ambientes virtuais.
2. No Streamlit Community Cloud: *New app* → escolha o repositório → **Main file path:** `app.py` → em *Advanced settings* selecione **Python 3.12**.
3. O cálculo pesado roda num subprocesso com lock. No Cloud, o cache e os snapshots ficam em disco local e podem sumir em reinícios. Para histórico durável, copie `.panel_cache/snapshots/` para outro armazenamento.
4. Não publique arquivos pickle recebidos de terceiros: o cache é local e confiável apenas para a própria instância.

### Testes

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q tests
```

## Metodologia

- **GARCH(2,2)** com retornos logarítmicos ajustados (10 anos de histórico diário). Bandas ±1,5σ e ±2σ ancoradas no último fechamento antes do início do período civil. O ajuste exige convergência e variância estacionária. BTC-USD só no GARCH anual, em USD.
- **GEX**: IV e gamma Black-Scholes-Merton por série; Selic realizada (BCB SGS 1178) convertida em taxa contínua, curva plana; carry por paridade put-call. W1 = principal; W2/W3 = secundárias.
- **Confluência % = |Wall − Banda| ÷ Spot GEX × 100.** A distância de mercado usa uma cotação independente (Yahoo, até 30 min de atraso), normalizada pelo próprio preço.
- Spot GEX, Preço GARCH e Preço atual são três referências separadas.
- **Sem score composto e sem sinal de compra/venda.** Gamma Walls como suporte/resistência são uma hipótese: o GEX Calls−Puts é um proxy e não representa a posição real dos dealers. Use as zonas como pontos de atenção e confirme no preço.

## Parâmetros ajustáveis (políticas, não estimativas)

| Parâmetro | Padrão | Onde |
|---|---|---|
| Tolerância da zona | 1% do Spot GEX | aba Zonas / `zonas_core.TOLERANCIA_PADRAO_PCT` |
| Folga do stop | 0,5 × ATR14 | aba Zonas / `zonas_core.STOP_ATR_MULT_PADRAO` |
| ATR | 14 pregões, média simples do True Range | `confluence_core.ATR_PERIODOS` |
| Cobertura mínima de OI | 50% | `validation_core.MIN_OI_COVERAGE` |
| Horizonte máximo da base GEX | 180 dias | `gex_core.MAX_DIAS_ATE_VENCIMENTO` |
| Validade da cotação | 30 min | `validation_core.QUOTE_MAX_MINUTES` |

## Backtest prospectivo

A cada atualização estrutural bem-sucedida, a primeira observação válida do dia é gravada em `.panel_cache/snapshots/`. Na V5, o horizonte de cada observação termina no menor entre o fim do período GARCH e o último vencimento da janela GEX.

```bash
python backtest_core.py --snapshots .panel_cache/snapshots --sessions 10 --out backtest_results.csv
```

Sem snapshots reais não há estatística. As taxas são descritivas, não probabilidade preditiva comprovada.
