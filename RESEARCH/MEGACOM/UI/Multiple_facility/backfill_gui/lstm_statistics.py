"""Read-only 60-minute prediction statistics, grouped by input date."""
import argparse
import json
import numpy as np
import pandas as pd
from batch_common import options, bounds, pairs, read_rows
from lstm_quality import STATE_COLUMNS, future_states
from datetime import timedelta

COLUMNS = ['day','company','device','current','prediction','actual','stamp']
METRICS = ['predictions','actual_count','evaluated','evaluation_pct','mae','rmse','bias','r2','min_abs','max_abs','median_abs','std','p95','within_1_pct','within_3_pct','within_5_pct','avg_current','avg_prediction','avg_actual','equal_device_mae']

def summarize(df):
    n=len(df); valid=df.dropna(subset=['prediction','actual']); e=valid.prediction-valid.actual; a=e.abs(); k=len(e)
    def val(x):
        return round(float(x),3) if pd.notna(x) and np.isfinite(x) else None
    out=dict(predictions=n,actual_count=int(df.actual.count()),evaluated=k,evaluation_pct=val(100*k/n) if n else None)
    out.update({m:None for m in METRICS if m not in out})
    out.update(avg_current=val(df.current.mean()),avg_prediction=val(df.prediction.mean()),avg_actual=val(df.actual.mean()))
    if k:
        sst=((valid.actual-valid.actual.mean())**2).sum()
        out.update(mae=val(a.mean()),rmse=val(np.sqrt((e**2).mean())),bias=val(e.mean()),r2=val(1-(e**2).sum()/sst) if k>1 and sst>0 else None,min_abs=val(a.min()),max_abs=val(a.max()),median_abs=val(a.median()),std=val(e.std(ddof=0)),p95=val(a.quantile(.95)),within_1_pct=val(100*(a<=1).mean()),within_3_pct=val(100*(a<=3).mean()),within_5_pct=val(100*(a<=5).mean()),equal_device_mae=val(valid.assign(abs_error=a).groupby(['company','device']).abs_error.mean().mean()))
    return out

def build(df, selected, days):
    result={}
    for name,keys,groups in [('Daily',['day'],[(d,) for d in days]),('Company / day',['day','company'],[(d,c) for d in days for c in dict.fromkeys(c for c,_ in selected)]),('Device / day',['day','company','device'],[(d,c,s) for d in days for c,s in selected]),('Company / period',['company'],[(c,) for c in dict.fromkeys(c for c,_ in selected)]),('Device / period',['company','device'],selected),('Overall',[],[()])]:
        lookup={}
        if keys:
            for key,g in df.groupby(keys[0] if len(keys)==1 else keys,sort=False):lookup[key if isinstance(key,tuple) else (key,)]=g
        result[name]=[dict(zip(keys,key),**summarize(lookup.get(key,df.iloc[:0]) if keys else df)) for key in groups]
    if 'state' in df:
        result['Operating state']=[dict(state=state,**summarize(df[df.state==state])) for state in ('running_observed','stop_transition','unknown')]
        result['State / device / day']=[dict(day=d,company=c,device=s,state=state,**summarize(g)) for (d,c,s,state),g in df.groupby(['day','company','device','state'])]
    return result

def main():
    p=argparse.ArgumentParser();options(p);a=p.parse_args();lo,hi=bounds(p,a);selected=pairs(a.comcode,a.device_id)
    import mysql.connector
    from config import DB_CONFIG
    settings=dict(DB_CONFIG);settings['autocommit']=False
    conn=mysql.connector.connect(**settings);cur=conn.cursor();frames=[]
    try:
        conn.start_transaction(readonly=True)
        cur.execute('SHOW COLUMNS FROM ai_lstm_r');cols={r[0] for r in cur.fetchall()};col=next((c for c in ('device_id','deviceId') if c in cols),None)
        if not col:raise ValueError('Missing device column')
        for c,d in selected:
            cur.execute(f'SELECT DATE(input_time),comcode,`{col}`,oil_temp_current,lstm_prediction,oil_temp_actual,input_time FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time >= %s AND input_time < %s AND prediction_horizon_min=60',(c,d,lo,hi))
            while True:
                rows=cur.fetchmany(20000)
                if not rows:break
                frames.append(pd.DataFrame(rows,columns=COLUMNS))
        df=pd.concat(frames,ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
        df['day']=df.day.astype(str)
        for c in ('current','prediction','actual'):df[c]=pd.to_numeric(df[c],errors='coerce').replace([np.inf,-np.inf],np.nan)
        df['state']='unknown'
        for (company,device,day),g in df.groupby(['company','device','day']):
            start=pd.Timestamp(day).to_pydatetime()
            rows=read_rows(conn,company,device,start,start+timedelta(days=1,minutes=60,seconds=6),STATE_COLUMNS)
            if rows:
                source=pd.DataFrame(rows);source['input_time']=pd.to_datetime(source.input_time);source=source.sort_values('input_time').drop_duplicates('input_time',keep='last')
                df.loc[g.index,'state']=future_states(source,pd.to_datetime(g.stamp).to_numpy(dtype='datetime64[ns]'))
        days=[str(d.date()) for d in pd.date_range(lo,hi,inclusive='left')]
        print(json.dumps(build(df,selected,days),ensure_ascii=False,allow_nan=False))
    finally:
        cur.close();conn.rollback();conn.close()
if __name__=='__main__':main()
