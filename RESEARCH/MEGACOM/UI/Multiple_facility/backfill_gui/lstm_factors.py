"""Read-only sampled IG analysis of existing predictions, using current model and quality rules."""
import argparse,json
from datetime import timedelta
import numpy as np
import pandas as pd
import torch
from lstm_batch import (FEATURES,RAW,EXCEPTION_COLUMNS,VERSION,MODEL_DIR,load_bundle,alarm_masks,windows,ig,history_ok,schema)
from batch_common import options,bounds,pairs,read_rows
from lstm_quality import future_states

LABELS=['Oil temperature','Load','Power','U current','V current','W current','UV voltage','VW voltage','5 min temperature change','Mean current','Current imbalance','Mean voltage']

def aggregate(records):
    result={}
    for name,keys in [('Factor overall',[]),('Factor daily',['day']),('Factor company',['company']),('Factor device',['company','device']),('Factor device / day',['day','company','device']),('Factor hourly',['day','hour']),('Factor high temperature',['company','device'])]:
        groups={}
        for r in records:
            if name=='Factor high temperature':
                if not r['high_sample']:continue
            elif not r['regular_sample']:continue
            key=tuple(r[k] for k in keys)
            groups.setdefault(key,[]).append(r['attrs'])
        output=[]
        for key,values in groups.items():
            a=np.asarray(values); absolute=np.abs(a).mean(axis=0); total=absolute.sum()
            for rank,j in enumerate(np.argsort(-absolute),1):
                output.append(dict(zip(keys,key),rank=rank,feature=FEATURES[j],label=LABELS[j],samples=len(a),importance_pct=round(float(100*absolute[j]/total),3) if total else None,mean_abs_C=round(float(absolute[j]),4),mean_signed_C=round(float(a[:,j].mean()),4),mean_positive_C=round(float(np.maximum(a[:,j],0).mean()),4),mean_negative_C=round(float(np.minimum(a[:,j],0).mean()),4)))
        result[name]=output
    return result

def main():
    p=argparse.ArgumentParser();options(p);p.add_argument('--every',type=int,default=100);p.add_argument('--high',type=float,default=90);a=p.parse_args();lo,hi=bounds(p,a)
    if a.every<1 or not np.isfinite(a.high):p.error('Invalid sampling or threshold')
    torch.set_num_threads(2);torch.set_num_interop_threads(1)
    model,mean,scale,ym,ys=load_bundle(MODEL_DIR)
    import mysql.connector
    from config import DB_CONFIG
    settings=dict(DB_CONFIG);settings['autocommit']=False
    conn=mysql.connector.connect(**settings);records=[];coverage=[]
    try:
        conn.start_transaction(readonly=True);col,_=schema(conn)
        for company,device in pairs(a.comcode,a.device_id):
            day=lo
            while day<hi:
                end=min(day+timedelta(days=1),hi);cur=conn.cursor()
                try:
                    cur.execute(f'SELECT input_time,lstm_prediction FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time >= %s AND input_time < %s AND prediction_horizon_min=60 AND model_version=%s AND lstm_prediction IS NOT NULL ORDER BY input_time',(company,device,day,end,VERSION));preds=cur.fetchall()
                finally:cur.close()
                selected=preds[::a.every]; high=[r for r in preds if float(r[1])>=a.high][::a.every]; regular_times=set(t for t,_ in selected); high_times=set(t for t,_ in high); selected=dict(selected+high)
                rows=read_rows(conn,company,device,day-timedelta(minutes=65),end+timedelta(minutes=60,seconds=6),RAW+EXCEPTION_COLUMNS) if selected else []
                n=0;mismatch=0;transition_excluded=0
                if rows:
                    df=pd.DataFrame(rows);df['input_time']=pd.to_datetime(df.input_time);df=df.sort_values('input_time').drop_duplicates('input_time',keep='last')
                    for c in RAW:df[c]=pd.to_numeric(df[c],errors='coerce')
                    part=df[df.input_time.isin(selected)]
                    masks=alarm_masks(part);bad=np.logical_or.reduce(list(masks.values()))
                    part=part[~bad];part=part[(part.io029>=25)&(part[['io007','io008','io009']]>0).all(axis=1)&np.isfinite(part[list(RAW)]).all(axis=1)]
                    future=future_states(df,part.input_time.to_numpy(dtype="datetime64[ns]"))
                    transition_excluded=int((future=="stop_transition").sum())
                    part=part.iloc[np.flatnonzero(future!="stop_transition")]
                    for start in range(0,len(part),a.batch_size):
                        q=part.iloc[start:start+a.batch_size];q=q.iloc[np.flatnonzero(history_ok(df,q.input_time.to_numpy(dtype='datetime64[ns]')))];
                        if q.empty:continue
                        x=windows(df,q.input_time.to_numpy(dtype='datetime64[ns]'));ok=np.isfinite(x).all(axis=(1,2));q=q.iloc[np.flatnonzero(ok)];x=((x[ok]-mean)/scale).astype('float32')
                        if not len(x):continue
                        with torch.inference_mode(): y=model(torch.from_numpy(x))[:,2].numpy()*ys+ym
                        for j,t in enumerate(q.input_time):
                            saved=float(selected[t.to_pydatetime()]);
                            if not np.isfinite(y[j]) or abs(float(y[j])-saved)>0.02:mismatch+=1;continue
                            attrs=ig(model,x[j:j+1],ys)
                            if not np.isfinite(list(attrs.values())).all():continue
                            records.append(dict(day=str(day.date()),hour=t.strftime('%H:00'),company=company,device=device,high_sample=t.to_pydatetime() in high_times,regular_sample=t.to_pydatetime() in regular_times,attrs=list(attrs.values())));n+=1
                coverage.append(dict(day=str(day.date()),company=company,device=device,predictions=len(preds),sampled=len(selected),analyzed=n,prediction_mismatch=mismatch,stop_transition_excluded=transition_excluded,other_excluded=len(selected)-n-mismatch-transition_excluded,interval=a.every,high_threshold_C=a.high))
                day=end
        result=aggregate(records);result['Factor coverage']=coverage;print(json.dumps(result,allow_nan=False))
    finally:conn.rollback();conn.close()
if __name__=='__main__':main()
