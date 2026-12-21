"""Mathematical inputs and test-only fixtures. Not market data; never consumed by app."""
from types import SimpleNamespace
from pathlib import Path
import math
import io
import zipfile
import numpy as np
import pandas as pd
import pytest
import gex_core as gex
import garch_core as garch
import confluence_core as core
import validation_core as v
import market_data
import cache_manager as cm
import panel_worker as worker
import backtest_core as bt

@pytest.mark.parametrize('side',['CALL','PUT'])
def test_iv_recovery(side):
    s,k,t,r,q,vol=100,105,.5,.10,.02,.30
    price=gex.bsm_price(s,k,t,r,q,vol,side)
    assert gex.solve_market_iv(price,s,k,t,r,q,side)==pytest.approx(vol,abs=1e-6)

@pytest.mark.parametrize('side',['CALL','PUT'])
def test_gamma_derivative(side):
    s,k,t,r,q,vol=100,105,.5,.10,.02,.30
    h=.01
    f=lambda x:gex.bsm_price(x,k,t,r,q,vol,side)
    assert gex.bsm_gamma(s,k,t,r,q,vol)==pytest.approx((f(s+h)-2*f(s)+f(s-h))/h**2,rel=1e-6)

def test_unknown_option_type():
    assert math.isnan(gex.bsm_price(100,100,.5,.1,.02,.3,'UNKNOWN'))
    assert math.isnan(gex.solve_market_iv(10,100,100,.5,.1,.02,'UNKNOWN'))

@pytest.mark.parametrize('h,expected',[('30 dias',[1,30]),('60 dias',[31,60]),('90 dias',[61,90]),('180 dias',[91,180])])
def test_horizons(h,expected):
    f=pd.DataFrame({'calendar_days':[0,1,30,31,60,61,90,91,180,181]})
    assert gex.filter_horizon(f,h).calendar_days.tolist()==expected

@pytest.mark.parametrize('price,dist,inside',[(10,0,True),(9,0,True),(8,12.5,False),(12,100/12,False),(np.nan,np.nan,False)])
def test_zone(price,dist,inside):
    z=core.metricas_zona_v3(price,9,11,10)
    assert z['Preço atual dentro da zona']==inside
    if math.isnan(dist): assert math.isnan(z['Dist Preço→Zona %'])
    else: assert z['Dist Preço→Zona %']==pytest.approx(dist)
    assert z['Largura zona %']==20


def wall(rank,strike):
    return {'rank':rank,'strike':strike,'gamma_1pct':1,'share_pct':20,'distance_pct':1}

@pytest.mark.parametrize('ranks', [{1},{2,3}])
def test_direction_and_ranks(ranks):
    m={'spot':100,'call_walls':[wall(i,100+i) for i in range(1,4)],'put_walls':[wall(i,100-i) for i in range(1,4)],'quality':{'eligible':True}}
    b={'menos_2':96,'menos_15':98,'mais_15':102,'mais_2':104}
    _,c=core.comparar_bandas_regioes_v3('TEST',core.BLOCOS_CONFLUENCIA[0],b,m,100,100,'test only',pd.NaT,'TEST',ranks)
    assert len(c)==4*len(ranks)
    for i in c:
        assert i['Rank Wall'] in ranks
        assert i['Banda GARCH'].startswith('+' if i['Wall/Região GEX'].startswith('Call') else '-')
        assert i['Diferença Wall↔Banda %']==pytest.approx(abs(i['Nível banda']-i['Nível Wall/Região']))
    m['quality']['eligible']=False
    assert core.comparar_bandas_regioes_v3('TEST',core.BLOCOS_CONFLUENCIA[0],b,m,100,100,'test only',pd.NaT,'TEST',ranks)==([],[])


def test_refresh_preserves_structure():
    m={'spot':100,'call_walls':[wall(1,102)],'put_walls':[],'quality':{'eligible':True}}
    b={'mais_15':103,'mais_2':104}
    regions, comps=core.comparar_bandas_regioes_v3('TEST',core.BLOCOS_CONFLUENCIA[0],b,m,100,100,'test',pd.NaT,'TEST',{1})
    item=core.melhor_comparacao_v3(comps)
    r={'Preço GARCH':100,'Spot GEX':100,'blocos':{'x':{'regioes_principal':regions,'comparacoes_principal':comps,'principal':item}}}
    before=item['Diferença Wall↔Banda %']
    core.atualizar_preco_resultado(r,{'preco':102.5,'fonte':'test','momento':pd.NaT})
    assert r['blocos']['x']['principal']['Diferença Wall↔Banda %']==before
    assert r['blocos']['x']['principal']['Dist Preço→Zona %']==0
    assert r['Preço GARCH']==r['Spot GEX']==100
    core.atualizar_preco_resultado(r,{})
    assert math.isnan(r['blocos']['x']['principal']['Dist Preço→Zona %'])


def test_garch_all_fail(monkeypatch):
    monkeypatch.setattr(garch,'baixar_historico_diario',lambda _:None)
    monkeypatch.setattr(garch,'baixar_preco_mais_recente',lambda *_:(10,'1d',pd.Timestamp('2026-12-17')))
    def fail(*args): raise ValueError('test')
    monkeypatch.setattr(garch,'calcular_bandas_periodo',fail)
    assert not core.calcular_garch_ativo('PETR4',pd.Timestamp('2026-12-18'))['ok']
    assert not core.calcular_garch_ativo('BTC-USD',pd.Timestamp('2026-12-18'))['ok']


def test_garch_partial(monkeypatch):
    monkeypatch.setattr(garch,'baixar_historico_diario',lambda _:None)
    monkeypatch.setattr(garch,'baixar_preco_mais_recente',lambda *_:(10,'1d',pd.Timestamp('2026-12-17')))
    def partial(asset,h,p,*args):
        if p=='MENSAL': return {'convergencia':0}
        raise ValueError('test')
    monkeypatch.setattr(garch,'calcular_bandas_periodo',partial)
    r=core.calcular_garch_ativo('PETR4',pd.Timestamp('2026-12-18'))
    assert r['ok'] and r['bandas']['SEMESTRAL'] is None and r['erros']['SEMESTRAL']

@pytest.mark.parametrize('flag,omega,alpha,beta,valid',[(0,.1,.1,.2,True),(1,.1,.1,.2,False),(0,-.1,.1,.2,False),(0,.1,.5,.2,False),(0,.1,np.nan,.2,False)])
def test_convergence(flag,omega,alpha,beta,valid):
    f=SimpleNamespace(convergence_flag=flag,params=pd.Series({'omega':omega,'alpha[1]':alpha,'alpha[2]':alpha,'beta[1]':beta,'beta[2]':beta}))
    if valid: v.validate_fit(f)
    else:
        with pytest.raises(ValueError):v.validate_fit(f)

@pytest.mark.parametrize('stamp,now,valid',[('2026-12-18 14:00','2026-12-18 14:10',True),('2026-12-18 13:00','2026-12-18 14:10',False),('2026-12-17 17:55','2026-12-18 14:10',False),('2026-12-18 17:55','2026-12-19 14:10',True),('2026-12-18 14:15','2026-12-18 14:10',False)])
def test_quote_valid(stamp,now,valid):
    assert v.quote_valid(10,stamp,now)==valid


def test_history_gaps_duplicates():
    dates=v.calendar().sessions_in_range('2026-12-14','2026-12-17')
    f=pd.DataFrame({'Open':10.,'Close':10.,'High':11.,'Low':9.,'Adj Close':10.},index=dates)
    assert len(v.validate_history(f,now='2026-12-18 14:00'))==4
    with pytest.raises(ValueError):v.validate_history(f.drop(dates[1]),now='2026-12-18 14:00')
    with pytest.raises(ValueError):v.validate_history(pd.concat([f,f.iloc[-1:]]),now='2026-12-18 14:00')


def test_b3_calendar():
    assert not v.calendar().is_session('2026-12-25')
    assert v.completed_session('2026-12-18 14:00')==pd.Timestamp('2026-12-17')
    assert v.session_lag('2026-12-16','2026-12-18 14:00')==1


def test_selic_conversion():
    class TestResponse:
        def raise_for_status(self):pass
        def json(self):return [{'data':'17/12/2026','valor':'10.00'},{'data':'18/12/2026','valor':'99.00'}]
    session=SimpleNamespace(get=lambda *a,**k:TestResponse())
    r=market_data.selic_for_date('2026-12-17',session=session)
    assert r['continuous_rate']==pytest.approx(math.log(1.1)) and r['date']=='2026-12-17'


def test_zip_duplicate(tmp_path):
    z=tmp_path/'archive.zip'
    with zipfile.ZipFile(z,'w') as f:
        f.writestr('a/x.txt','a'); f.writestr('b/x.txt','b')
    with pytest.raises(ValueError):gex.extract_recursive(z,tmp_path/'out')


def test_zip_nested(tmp_path):
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w') as f:f.writestr('a.txt','test')
    z=tmp_path/'archive.zip'
    with zipfile.ZipFile(z,'w') as f:f.writestr('nested.zip',buf.getvalue())
    result=gex.extract_recursive(z,tmp_path/'out')
    assert len(result)==1 and result[0].read_text()=='test'


def test_walls():
    f=pd.DataFrame({'strike':np.arange(90,111),'g':np.array([1,2,3,4,20,4,3,2,1,2,50,2,1,2,3,4,30,4,3,2,1])})
    w=gex.select_distinct_walls(f,'g',100)
    assert [x['strike'] for x in w]==[100,106,94]


def test_flip_zero(monkeypatch):
    monkeypatch.setattr(gex,'RISK_FREE_RATE',.1)
    f=pd.DataFrame({'strike':[100,100],'time_years':[.5,.5],'iv_used':[.3,.3],'q':[.02,.02],'open_interest':[10,10],'option_type_norm':['CALL','PUT'],'selected_spot_price':[100,100]})
    flip,curve=gex.calculate_flip_curve(f)
    assert math.isnan(flip) and (curve.net_gex_proxy_1pct==0).all()


def test_price_extraction():
    idx=pd.to_datetime(['2026-12-18 14:01','2026-12-18 14:00'])
    f=pd.DataFrame({('X.SA','Close'):[11,10],('Y.SA','Close'):[5,4]},index=idx)
    assert worker._serie_close_de_download(f,'X.SA').iloc[-1]==11
    assert worker._serie_close_de_download(f,'Z.SA').empty


def payload(valid=True):
    item={'Spot GEX':100.,'Nível Wall/Região':102.,'Nível banda':103.,'Diferença Wall↔Banda %':1.,'Wall/Região GEX':'Call W1','Banda GARCH':'+1,5σ','Rank Wall':1}
    blocks={x['bloco']:{'principal':dict(item) if valid else None,'bandas':{'mais_15':103},'metrics':{'quality':{'eligible':True}}} for x in core.BLOCOS_CONFLUENCIA}
    return {'cache_schema':cm.CACHE_SCHEMA,'generated_at':'2026-12-18T14:00:00-03:00','gex_reference_date':'2026-12-17','garch_data_reference':'2026-12-18','resultados':{'TEST':{'Ativo':'TEST','blocos':blocks}},'core_hashes':cm.hashes()}


def test_cache_preservation(tmp_path):
    path=tmp_path/'data.pkl'; cm.save_cache(payload(),path); before=path.read_bytes()
    with pytest.raises(ValueError):cm.save_cache(payload(False),path)
    assert path.read_bytes()==before
    cm.save_cache(payload(),path)
    assert path.with_name('data.previous.pkl').read_bytes()==before


def test_backtest_no_lookahead():
    row={'low':9,'high':10,'price':11,'wall_price':9,'band_price':10,'until':'2026-12-31'}
    # mathematical test-only inputs; never archived as market observations
    idx=v.calendar().sessions_in_range('2026-12-21','2026-12-23')
    frame=pd.DataFrame({'Open':[11,10,11],'High':[12,11,12],'Low':[10.5,9.5,10.5],'Close':[11,10,11],'Stock Splits':0.,'Dividends':0.},index=idx)
    pub='2026-12-18T14:00:00-03:00'
    assert bt.evaluate_observation(row,frame,pub,pd.Timestamp('2026-12-22'),3)[0] is None
    x,err=bt.evaluate_observation(row,frame,pub,pd.Timestamp('2026-12-23'),3)
    assert not err and x['touch_zone'] and x['touch_garch'] and not x['touch_gex'] and x['reversal_end_close']


def test_ingestion_fixture(tmp_path, monkeypatch):
    """Minimal artificial protocol documents for parser regression, never market observations."""
    ins=tmp_path/'IN.xml'; pr=tmp_path/'PR.xml'; pe=tmp_path/'PE.txt'
    def instrument(i,t,body):
        return f'<Instrm><FinInstrmId><OthrId><Id>{i}</Id></OthrId></FinInstrmId><TckrSymb>{t}</TckrSymb>{body}</Instrm>'
    def opt(i,t,side,k):
        return instrument(i,t,f'<OptnOnEqtsInf><UndrlygInstrmId><OthrId><Id>1</Id></OthrId></UndrlygInstrmId><OptnTp>{side}</OptnTp><OptnStyle>EURO</OptnStyle><ExrcPric>{k}</ExrcPric><XprtnDt>2027-01-15</XprtnDt><AllcnRndLot>100</AllcnRndLot><PricFctr>1</PricFctr><TradgCcy>BRL</TradgCcy></OptnOnEqtsInf>')
    ins.write_text('<Root xmlns="urn:bvmf.100.02.xsd">'+instrument(1,'ZZZZ3','<PricFctr>1</PricFctr><TradgCcy>BRL</TradgCcy>')+opt(2,'ZZZZA100','CALL',100)+opt(3,'ZZZZM100','PUTT',100)+opt(4,'ZZZZA200','UNKNOWN',200)+'</Root>')
    def report(i,s,oi,p):
        return f'<PricRpt><TradDt><Dt>2026-12-17</Dt></TradDt><FinInstrmId><OthrId><Id>{i}</Id></OthrId></FinInstrmId><TckrSymb>{s}</TckrSymb><OpnIntrst>{oi}</OpnIntrst><BestBidPric>{p*.99}</BestBidPric><BestAskPric>{p*1.01}</BestAskPric><LastPric>{p}</LastPric><TradAvrgPric>{p}</TradAvrgPric><TradQty>2</TradQty><FinInstrmQty>10</FinInstrmQty><NtlFinVol>{p*10}</NtlFinVol></PricRpt>'
    pr.write_text('<Root xmlns="urn:bvmf.217.01.xsd">'+report(1,'ZZZZ3',0,100)+report(2,'ZZZZA100',100,4)+report(3,'ZZZZM100',100,4)+report(4,'ZZZZA200',100,4)+'</Root>')
    pe.write_text('symbol;type;style;date;strike;premium;iv\nZZZZA100;CALL;EURO;20270115;100;4;30\nZZZZM100;PUTT;EURO;20270115;100;4;30\nZZZZA200;UNKNOWN;EURO;20270115;200;4;30\n')
    _, options=gex.parse_instruments(ins)
    assert set(options.underlying_ticker)=={'ZZZZ3'}
    prices=gex.parse_price_report(pr)
    ref=gex.parse_reference_premium(pe)
    frame=gex.build_market_base(options,prices,ref,pd.Timestamp('2026-12-17'))
    assert len(frame)==2 and frame.attrs['oi_before_filters']['ZZZZ3|30 dias']==300
    assert frame.attrs['universe_audit']['ZZZZ3|30 dias']['series_type_or_style_unsupported']==1
    monkeypatch.setattr(gex,'TAXA_LIVRE_RISCO_ANUAL',.1)
    monkeypatch.setattr(gex,'RISK_FREE_RATE',.1)
    result,_=gex.compute_iv_gamma_gex(frame)
    assert len(result)==2 and np.isfinite(result.gamma).all()
    assert set(result.option_type_norm)=={'CALL','PUT'}
    monkeypatch.setattr(gex,'gex_series',gex.prepare_panel_data(result))
    monkeypatch.setattr(gex,'metadata',{'oi_before_filters':frame.attrs['oi_before_filters']})
    gex.invalidate_metrics_cache()
    try:
        _,m=gex.get_metrics('ZZZZ3','30 dias')
        assert m['quality']['oi_retained_pct']==pytest.approx(200/300*100) and m['quality']['eligible']
    finally:gex.invalidate_metrics_cache()
    prices.loc[0,'price_date']=pd.Timestamp('2026-12-16')
    with pytest.raises(ValueError):gex.build_market_base(options,prices,ref,pd.Timestamp('2026-12-17'))


def test_cache_rejects_wrong_direction(tmp_path):
    p=payload()
    p['resultados']['TEST']['blocos'][core.NOMES_BLOCOS[0]]['principal']['Banda GARCH']='-1,5σ'
    with pytest.raises(ValueError):cm.save_cache(p,tmp_path/'bad.pkl')
