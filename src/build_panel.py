"""研报事件收益面板；股票与所有基准使用完全相同的起止日期。

默认输入新版元数据，输出 v2/alpha_panel.csv；旧面板在 pre_step2 快照中。
日级研报 t0 固定为 available_date 后首个交易日，停牌另存实际建仓日。
"""
from __future__ import annotations
import argparse
import json
import numpy as np
import pandas as pd
from pipeline_v2 import RAW_DIR,PROCESSED_DIR,V2,json_write

HORIZONS=[5,20,60]
MAX_T0_DELAY=5
MAX_TH_DELAY=10
INDUSTRY_INDEX='931865'
MARKET_INDEX='000300'


def build_panel(reports,prices,index):
    reports=reports.copy();prices=prices.copy();index=index.copy()
    for frame in (prices,index):frame['trade_date']=pd.to_datetime(frame['trade_date'])
    if prices.duplicated(['stock_code','trade_date']).any():raise ValueError('Duplicate stock prices')
    if index.duplicated(['index_code','trade_date']).any():raise ValueError('Duplicate index prices')
    calendar=pd.DatetimeIndex(sorted(index.loc[index.index_code==INDUSTRY_INDEX,'trade_date'].unique()))
    close=prices.pivot(index='trade_date',columns='stock_code',values='close').reindex(calendar)
    close=close.where(close>0)
    benchmarks={code:index[index.index_code==code].set_index('trade_date')['close'].reindex(calendar).to_numpy(dtype=float)
                for code in (INDUSTRY_INDEX,MARKET_INDEX,'801081')}
    arrays={code:close[code].to_numpy(dtype=float) for code in close}
    rows=[];n=len(calendar)
    for rep in reports.to_dict('records'):
        row=dict(rep);date_col='available_date' if rep.get('available_date') else 'publish_date'
        pub=pd.to_datetime(rep[date_col],errors='coerce');row['price_source']='existing_baostock_forward_adjusted'
        row['event_status']='missing_price'
        for h in HORIZONS:
            for key in ('ret','alpha','ind_ret','mkt_ret','alpha_mkt','sw_ret','alpha_sw'):row[f'{key}_{h}']=np.nan
            row[f't{h}_date']='';row[f't{h}_delay']=np.nan
        if pd.isna(pub):row['event_status']='invalid_available_date';rows.append(row);continue
        i0=int(calendar.searchsorted(pub,side='right'))
        if i0>=n:row['event_status']='outside_calendar';rows.append(row);continue
        row['calendar_t0_date']=calendar[i0].date().isoformat()
        series=arrays.get(str(rep['stock_code']).zfill(6))
        if series is None:rows.append(row);continue
        j0=next((j for j in range(i0,min(i0+MAX_T0_DELAY+1,n)) if np.isfinite(series[j])),None)
        if j0 is None:row['event_status']='no_entry_within_delay';rows.append(row);continue
        row.update(t0_date=calendar[j0].date().isoformat(),t0_delay=j0-i0,event_status='ok')
        for h in HORIZONS:
            planned=j0+h
            if planned>=n:continue
            end=next((j for j in range(planned,min(planned+MAX_TH_DELAY+1,n)) if np.isfinite(series[j])),None)
            if end is None:continue
            ret=series[end]/series[j0]-1
            row.update({f'ret_{h}':ret,f't{h}_date':calendar[end].date().isoformat(),f't{h}_delay':end-planned,
                        f't{h}_planned_date':calendar[planned].date().isoformat()})
            for code,prefix,alpha in [(INDUSTRY_INDEX,'ind_ret','alpha'),(MARKET_INDEX,'mkt_ret','alpha_mkt'),('801081','sw_ret','alpha_sw')]:
                b=benchmarks[code]
                if np.isfinite(b[j0]) and np.isfinite(b[end]) and b[j0]>0:
                    br=b[end]/b[j0]-1
                    row[f'{prefix}_{h}']=br;row[f'{alpha}_{h}']=ret-br
                    row[f'{prefix}_{h}_start_date']=row['t0_date'];row[f'{prefix}_{h}_end_date']=row[f't{h}_date']
        rows.append(row)
    return pd.DataFrame(rows).sort_values(['available_date' if 'available_date' in reports else 'publish_date','report_id']).reset_index(drop=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata',default=str(RAW_DIR/'reports_metadata_v2.csv'))
    parser.add_argument('--outdir',default=str(V2));args=parser.parse_args()
    reports=pd.read_csv(args.metadata,dtype={'stock_code':str},keep_default_na=False)
    px=pd.read_csv(PROCESSED_DIR/'stock_prices.csv',dtype={'stock_code':str})
    ix=pd.read_csv(PROCESSED_DIR/'industry_index.csv',dtype={'index_code':str})
    out=__import__('pathlib').Path(args.outdir);out.mkdir(parents=True,exist_ok=True)
    panel=build_panel(reports,px,ix)
    temp=out/'alpha_panel.csv.tmp';panel.to_csv(temp,index=False,encoding='utf-8-sig');temp.replace(out/'alpha_panel.csv')
    summary=dict(reports=len(panel),with_t0=int(panel.t0_date.notna().sum()),event_status=panel.event_status.value_counts().to_dict(),
                 horizon_coverage={f'alpha_{h}':int(panel[f'alpha_{h}'].notna().sum()) for h in HORIZONS},
                 delayed_endpoints={str(h):int((panel[f't{h}_delay']>0).sum()) for h in HORIZONS},
                 source='Existing BaoStock and original CSI/SW index files only; no FTShare prices',
                 aligned_benchmarks=True)
    json_write(out/'panel_summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
