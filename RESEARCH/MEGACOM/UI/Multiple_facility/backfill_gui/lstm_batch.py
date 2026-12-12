"""Historical 60-minute PyTorch inference. Training preprocessing must be verified."""
import argparse
import os
import sys
import time
import faulthandler
import traceback
os.environ.setdefault('OMP_NUM_THREADS','2')
os.environ.setdefault('MKL_NUM_THREADS','2')
import json
from pathlib import Path
from datetime import timedelta
import numpy as np
import pandas as pd
import torch
from torch import nn
from lstm_quality import history_ok, future_states
from batch_common import options, bounds, pairs, read_rows, actual_index, actual_at, existing

MODEL_DIR = Path(__file__).resolve().parent / 'model'
VERSION = '20261208_223552_593290'
RAW = ('io003','io028','io010','io007','io008','io009','io004','io005','io029')
EXCEPTION_COLUMNS = ('io045','io001','io037','io020')

def alarm_masks(df):
    temp = pd.to_numeric(df.io045, errors='coerce')
    command = pd.to_numeric(df.io037, errors='coerce')
    pressure = pd.to_numeric(df.io001, errors='coerce')
    return {
        'temp_error': (temp == 36.75) | (temp >= 100),
        'low_frequency': df.io029 < 25,
        'zero_current': (df[['io007','io008','io009']] == 0).any(axis=1),
        'vsd_pressure': command > pressure,
        'io020_present': df.io020.notna() & df.io020.map(lambda v: str(v).strip() != ''),
    }

FEATURES = ('oil_temp','load','power','current_u','current_v','current_w','voltage_uv','voltage_vw','temp_rate_5min','current_mean','current_unbalance_pct','voltage_mean_measured')

class GlobalLSTM(nn.Module):
    def __init__(self):
        super().__init__()
        self.a = nn.LSTM(12,64,batch_first=True)
        self.b = nn.LSTM(64,32,batch_first=True)
        self.head = nn.Sequential(nn.Identity(),nn.Linear(32,32),nn.ReLU(),nn.Linear(32,4))
    def forward(self,x):
        x,_ = self.a(x)
        x,_ = self.b(x)
        return self.head(x[:,-1,:])

def load_bundle(path):
    meta=json.loads((path/'model_config.json').read_text(encoding='utf-8'))
    s=json.loads((path/'scaler.json').read_text(encoding='utf-8'))
    if tuple(meta['features'])!=FEATURES or meta['sequence_length']!=12 or meta['sampling_min']!=5 or tuple(meta['horizons'])!=(10,30,60,120):
        raise ValueError('Model metadata mismatch')
    mean=np.asarray(s['feature_mean']); scale=np.asarray(s['feature_scale'])
    ym=float(s['target_mean']); ys=float(s['target_scale'])
    if mean.shape!=(12,) or scale.shape!=(12,) or not np.isfinite(np.r_[mean,scale,ym,ys]).all() or min(scale)<=0 or ys<=0: raise ValueError('Invalid scaler')
    model=GlobalLSTM(); model.load_state_dict(torch.load(path/'global_lstm_model.pt',map_location='cpu',weights_only=True),strict=True); model.eval()
    return model,mean,scale,ym,ys

def windows(df, anchors):
    # Assumed training preprocessing: right-closed 5-minute means, temperature difference per 5 minutes.
    # 13 bins are needed for the first temperature difference of 12 input steps.
    times=df['input_time'].to_numpy(dtype='datetime64[ns]')
    raw=df[list(RAW[:8])].to_numpy(float)
    valid=np.isfinite(raw)
    sums=np.vstack([np.zeros(8),np.cumsum(np.where(valid,raw,0),axis=0)])
    counts=np.vstack([np.zeros(8,dtype=int),np.cumsum(valid,axis=0)])
    edges=anchors[:,None]-np.arange(13,-1,-1)[None,:]*np.timedelta64(5,'m')
    ix=np.searchsorted(times,edges,side='right')
    n=np.diff(counts[ix],axis=1); total=np.diff(sums[ix],axis=1)
    v=np.divide(total,n,out=np.full_like(total,np.nan),where=n>0)
    c=v[:,1:,3:6]; mx=c.max(axis=2); mn=c.min(axis=2)
    imbalance=np.divide(mx-mn,mx,out=np.full_like(mx,np.nan),where=mx>0)*100
    return np.concatenate([v[:,1:,:],np.diff(v[:,:,0],axis=1)[...,None],c.mean(axis=2)[...,None],imbalance[...,None],v[:,1:,6:8].mean(axis=2)[...,None]],axis=2)

def ig(model,x,ys):
    z=torch.tensor(x,dtype=torch.float32); total=torch.zeros_like(z)
    for alpha in np.linspace(1/16,1,16):
        v=(z*float(alpha)).detach().requires_grad_(True)
        total+=torch.autograd.grad(model(v)[:,2].sum(),v)[0]
    return dict(zip(FEATURES,(z*total/16).sum(dim=1)[0].detach().numpy().astype(float)*ys))

def schema(conn):
    cur=conn.cursor()
    try:
        cur.execute('SHOW COLUMNS FROM ai_lstm_r'); cols={r[0] for r in cur.fetchall()}
    finally: cur.close()
    col=next((c for c in ('device_id','deviceId') if c in cols),None)
    required=set('comcode input_time current_datetime prediction_horizon_min prediction_target_time oil_temp_current oil_temp_actual prediction_error lstm_prediction lstm_anomaly_score feature_importance feature_contributions model_version created_at'.split())
    if not col or required-cols: raise ValueError(f'Invalid ai_lstm_r schema: {required-cols}')
    return col,'prediction_result' in cols

def evaluate_lstm_temperature(prediction, low, high):
    if prediction is None or low is None or high is None:
        return None, None
    if not np.isfinite([prediction, low, high]).all() or low >= high:
        return None, None
    return (70, 9) if prediction >= high else (40, 5) if prediction >= low else (0, 0)


def limits_902(conn, company, device):
    cur = conn.cursor()
    try:
        cur.execute("SELECT DISTINCT std_low, std_high FROM st_comcode_set WHERE comcode=%s AND deviceId=%s AND std_item=%s LIMIT 2", (company, device, 'IO003'))
        rows = cur.fetchall()
        if len(rows) != 1:
            print(f"902 standards missing or ambiguous: {company}/{device}", flush=True)
            return None, None
        try:
            low, high = map(float, rows[0])
            if np.isfinite([low, high]).all() and low < high:
                return low, high
        except (TypeError, ValueError):
            pass
        print(f"902 standards invalid: {company}/{device}", flush=True)
        return None, None
    finally:
        cur.close()


def update_902(cur, company, device, stamp, prediction, low, high):
    grade, alarm = evaluate_lstm_temperature(prediction, low, high)
    cur.execute("UPDATE ai_analysis SET io902=%s, gradestd_902=%s, grade_902=%s, alarm_902=%s WHERE comcode=%s AND deviceId=%s AND input_time=%s", (prediction, high, grade, alarm, company, device, stamp))
    return cur.rowcount


def save_lstm_alarm(cur, company, device, stamp, prediction, low, high, cooldown):
    if evaluate_lstm_temperature(prediction, low, high)[1] != 9:
        return 0
    item = "IO902"
    # Check both sides of the timestamp for historical backfill.
    cur.execute("SELECT 1 FROM ai_alarm WHERE comcode=%s AND deviceId=%s AND std_item=%s AND alarm_dt=%s LIMIT 1", (company, device, item, stamp))
    if cur.fetchone():
        return 0
    if cooldown > 0:
        delta = timedelta(minutes=cooldown)
        cur.execute("SELECT 1 FROM ai_alarm WHERE comcode=%s AND deviceId=%s AND std_item=%s AND alarm_dt>%s AND alarm_dt<%s LIMIT 1", (company, device, item, stamp-delta, stamp+delta))
        if cur.fetchone():
            return 0
    message = f"LSTM 60분 예측 경고: 예측온도={prediction:.2f}, 기준값={high:.2f}"
    cur.execute("INSERT INTO ai_alarm (alarm_dt,comcode,deviceId,std_item,grade,alarm_cont,remark) VALUES (%s,%s,%s,%s,%s,%s,%s)", (stamp,company,device,item,70,message[:100],"LSTM 배치 분석 경고"))
    return 1


def sync_902(conn, col, company, device, day, end, batch_size, low, high, save_alarm=False):
    # Revalidate historical predictions using the same eligibility rules as inference.
    rows=read_rows(conn,company,device,day-timedelta(minutes=65),end+timedelta(minutes=60,seconds=6),RAW+EXCEPTION_COLUMNS)
    cur=conn.cursor()
    try:
        cur.execute(f"SELECT input_time,lstm_prediction FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time >= %s AND input_time < %s AND prediction_horizon_min=60 AND lstm_prediction IS NOT NULL ORDER BY input_time",(company,device,day,end))
        predictions=cur.fetchall()
        cur.execute("SELECT input_time FROM ai_analysis WHERE comcode=%s AND deviceId=%s AND input_time >= %s AND input_time < %s",(company,device,day,end))
        matches={pd.Timestamp(t) for (t,) in cur.fetchall()}
        allowed=set()
        if rows:
            df=pd.DataFrame(rows);df['input_time']=pd.to_datetime(df.input_time);df=df.sort_values('input_time').drop_duplicates('input_time',keep='last')
            for c in RAW:df[c]=pd.to_numeric(df[c],errors='coerce')
            eligible=df[(df.input_time>=day)&(df.input_time<end)]
            masks=alarm_masks(eligible)
            for mask in masks.values():eligible=eligible.loc[~mask.reindex(eligible.index)]
            eligible=eligible[(eligible.io029>=25)&(eligible[['io007','io008','io009']]>0).all(axis=1)&np.isfinite(eligible[list(RAW)]).all(axis=1)]
            anchors=eligible.input_time.to_numpy(dtype='datetime64[ns]')
            good=history_ok(df,anchors)&(future_states(df,anchors)!='stop_transition')
            allowed=set(eligible.input_time.iloc[np.flatnonzero(good)])
        changed=matched=missing=excluded=invalid=alarms=0
        cooldown=0
        if save_alarm:
            from rule_batch import get_alarm_cooldown
            cooldown=get_alarm_cooldown(cur)
        for t,y in predictions:
            stamp=pd.Timestamp(t)
            if stamp not in allowed:excluded+=1;continue
            if not np.isfinite(float(y)):invalid+=1;continue
            if stamp not in matches:missing+=1;continue
            matched+=1
            changed+=update_902(cur,company,device,t,float(y),low,high)
            if save_alarm:alarms+=save_lstm_alarm(cur,company,device,t,float(y),low,high,cooldown)
            if matched%batch_size==0:conn.commit()
        conn.commit()
        print(f'902 SYNC {company}/{device} {day} predictions={len(predictions)} matched={matched} changed={changed} missing_analysis={missing} excluded={excluded} invalid={invalid} alarms_inserted={alarms} standards_valid={low is not None and high is not None}',flush=True)
    except BaseException:conn.rollback();raise
    finally:cur.close()


def main():
    p=argparse.ArgumentParser(); options(p); p.add_argument('--explain-every',type=int,default=12); p.add_argument('--model-dir',type=Path,default=MODEL_DIR); p.add_argument('--self-test',action='store_true'); p.add_argument('--sync-902-only',action='store_true'); p.add_argument('--save-alarm',action='store_true'); a=p.parse_args(); lo,hi=bounds(p,a)
    if a.explain_every<0: p.error('Invalid explain interval')
    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    if not a.sync_902_only or a.self_test:model,mean,scale,ym,ys=load_bundle(a.model_dir)
    if a.self_test:
        with torch.no_grad(): y=model(torch.zeros(2,12,12))
        assert y.shape==(2,4) and torch.isfinite(y).all()
        print('Synthetic 60min prediction:',(y[:,2]*ys+ym).tolist()); print('IG:',ig(model,np.ones((1,12,12),dtype=np.float32),ys)); return
    import mysql.connector
    from config import DB_CONFIG
    settings=dict(DB_CONFIG); settings['autocommit']=False
    conn=mysql.connector.connect(**settings)
    try:
        check=conn.cursor()
        try:
            check.execute("SELECT TABLE_NAME,ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN ('ai_lstm_r','ai_analysis','ai_alarm')")
            engines=dict(check.fetchall())
            if any(str(engines.get(t)).upper()!='INNODB' for t in (('ai_lstm_r','ai_analysis','ai_alarm') if a.save_alarm else ('ai_lstm_r','ai_analysis'))):raise RuntimeError('Overwrite requires InnoDB tables')
        finally:check.close()
        conn.rollback()
        col,has_result=schema(conn)
        for company,device in pairs(a.comcode,a.device_id):
            day=lo; count=0
            low,high=limits_902(conn,company,device)
            print(f"START {company}/{device}",flush=True)
            while day<hi:
                started=time.monotonic(); before=count
                end=min(day+timedelta(days=1),hi)
                if a.sync_902_only:
                    sync_902(conn,col,company,device,day,end,a.batch_size,low,high,a.save_alarm);day=end;continue
                print(f"READ {company}/{device} {day}",flush=True)
                rows=read_rows(conn,company,device,day-timedelta(minutes=65),end+timedelta(minutes=60,seconds=6),RAW+EXCEPTION_COLUMNS)
                if not rows: print("No source rows",flush=True); day=end; continue
                for r in rows:r['_time']=pd.Timestamp(r['input_time']).to_pydatetime()
                idx=actual_index(rows); done=existing(conn,'ai_lstm_r',col,company,device,day,end)
                df=pd.DataFrame(rows); df['input_time']=pd.to_datetime(df['input_time']); df=df.sort_values('input_time').drop_duplicates('input_time',keep='last')
                for c in RAW:df[c]=pd.to_numeric(df[c],errors='coerce')
                eligible=df[(df.input_time>=day)&(df.input_time<end)]
                source=len(eligible)
                masks=alarm_masks(eligible)
                stop_mask=masks['low_frequency'] | masks['zero_current']
                other_mask=masks['temp_error'] | masks['vsd_pressure'] | masks['io020_present']
                stopped=int(stop_mask.sum())
                alarm_excluded=int((other_mask & ~stop_mask).sum())
                print('ALARM EXCEPTIONS (overlapping reasons): '+ ' '.join(f'{k}={int(v.sum())}' for k,v in masks.items()),flush=True)
                eligible=eligible[~(stop_mask | other_mask)]
                eligible=eligible[(eligible.io029>=25)&(eligible[['io007','io008','io009']]>0).all(axis=1)&np.isfinite(eligible[list(RAW)]).all(axis=1)]
                invalid_anchor=source-stopped-alarm_excluded-len(eligible); before_existing=len(eligible)
                print(f"source={source} stopped={stopped} alarm_excluded={alarm_excluded} invalid_anchor={invalid_anchor} existing={sum(h==60 for t,h in done)} candidates={len(eligible)}",flush=True)
                future = future_states(df, eligible.input_time.to_numpy(dtype="datetime64[ns]"))
                transition_excluded = int((future == "stop_transition").sum())
                eligible = eligible.iloc[np.flatnonzero(future != "stop_transition")]
                print(f"stop_transition_excluded={transition_excluded} remaining_candidates={len(eligible)} (historical future-state filter)",flush=True)
                cur=conn.cursor(); skipped=0; history_excluded=0; written=set()
                try:
                    for start in range(0,len(eligible),a.batch_size):
                        part=eligible.iloc[start:start+a.batch_size]
                        good=history_ok(df,part.input_time.to_numpy(dtype="datetime64[ns]")); history_excluded+=int((~good).sum()); part=part.iloc[np.flatnonzero(good)]
                        if part.empty:continue
                        x=windows(df,part.input_time.to_numpy(dtype='datetime64[ns]')); ok=np.isfinite(x).all(axis=(1,2)); skipped+=int((~ok).sum()); part=part.iloc[np.flatnonzero(ok)]; x=((x[ok]-mean)/scale).astype('float32')
                        if not len(x):continue
                        with torch.inference_mode(): pred=model(torch.from_numpy(x))[:,2].numpy()*ys+ym
                        for j,(_,r) in enumerate(part.iterrows()):
                            t=r.input_time.to_pydatetime(); target=t+timedelta(minutes=60); actual=actual_at(idx,target,5); y=round(float(pred[j]),2)
                            if not np.isfinite(y):skipped+=1;continue
                            attrs=ig(model,x[j:j+1],ys) if a.explain_every and count%a.explain_every==0 else None
                            importance=json.dumps([{'feature':k,'importance':abs(v)} for k,v in sorted(attrs.items(),key=lambda kv:abs(kv[1]),reverse=True)],allow_nan=False) if attrs else None
                            contrib=json.dumps({'method':'integrated_gradients','unit':'C','values':attrs},allow_nan=False) if attrs else None
                            vals=(target,round(float(r.io003),2),actual,None if actual is None else round(y-actual,2),y,importance,contrib,VERSION)
                            key=(company,device,t)
                            cur.execute(f"SELECT 1 FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time=%s AND prediction_horizon_min=60 FOR UPDATE",key)
                            found=cur.fetchall()
                            if len(found)>1:raise RuntimeError(f"Duplicate LSTM key: {key}")
                            if found:
                                cur.execute(f"UPDATE ai_lstm_r SET current_datetime=NOW(3), prediction_target_time=%s,oil_temp_current=%s,oil_temp_actual=%s,prediction_error=%s,lstm_prediction=%s,lstm_anomaly_score=NULL,feature_importance=%s,feature_contributions=%s,model_version=%s WHERE comcode=%s AND `{col}`=%s AND input_time=%s AND prediction_horizon_min=60",vals+key)
                            else:
                                cur.execute(f'''INSERT INTO ai_lstm_r (comcode,`{col}`,input_time,current_datetime,prediction_horizon_min,prediction_target_time,oil_temp_current,oil_temp_actual,prediction_error,lstm_prediction,lstm_anomaly_score,feature_importance,feature_contributions,model_version,created_at) VALUES (%s,%s,%s,NOW(3),60,%s,%s,%s,%s,%s,NULL,%s,%s,%s,NOW(3))''',(company,device,t,target,round(float(r.io003),2),actual,None if actual is None else round(y-actual,2),y,importance,contrib,VERSION))
                            written.add(t); count+=1
                        conn.commit()
                    # Invalidate old predictions not produced by this successful pass.
                    for t,h in done:
                        if h!=60 or t in written:continue
                        cur.execute(f"UPDATE ai_lstm_r SET lstm_prediction=NULL,oil_temp_actual=NULL,prediction_error=NULL,lstm_anomaly_score=NULL,feature_importance=NULL,feature_contributions=NULL WHERE comcode=%s AND `{col}`=%s AND input_time=%s AND prediction_horizon_min=60",(company,device,t))
                    cur.execute("UPDATE ai_analysis SET io902=NULL,gradestd_902=NULL,grade_902=NULL,alarm_902=NULL WHERE comcode=%s AND deviceId=%s AND input_time >= %s AND input_time < %s",(company,device,day,end))
                    conn.commit()
                    sync_902(conn,col,company,device,day,end,a.batch_size,low,high,a.save_alarm)
                    cur.execute(f"SELECT COUNT(prediction_error), AVG(ABS(prediction_error)), SQRT(AVG(POW(prediction_error,2))) FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time >= %s AND input_time < %s AND prediction_horizon_min=60",(company,device,day,end))
                    n,mae,rmse=cur.fetchone();conn.commit()
                    print(f'[{company}/{device}] {day} new={count-before} total={count} history_excluded={history_excluded} stop_transition_excluded={transition_excluded} invalid_windows={skipped} evaluated={n} MAE={mae} RMSE={rmse} elapsed={time.monotonic()-started:.1f}s',flush=True)
                except BaseException:conn.rollback();raise
                finally:cur.close()
                day=end
            cur=conn.cursor()
            try:
                cur.execute(f"SELECT COUNT(prediction_error), COALESCE(SUM(ABS(prediction_error)),0), COALESCE(SUM(POW(prediction_error,2)),0) FROM ai_lstm_r WHERE comcode=%s AND `{col}`=%s AND input_time >= %s AND input_time < %s AND prediction_horizon_min=60",(company,device,lo,hi))
                n,sa,ss=cur.fetchone()
                print(f"METRIC_TOTAL {int(n)} {float(sa)} {float(ss)}",flush=True)
            finally:cur.close()
    finally:conn.close()
if __name__=='__main__':
    with open(Path(__file__).resolve().parent/'lstm_error.log','a',encoding='utf-8') as log:
        print(f"START {time.strftime('%Y-%m-%d %H:%M:%S')} {sys.argv}",file=log,flush=True)
        faulthandler.enable(file=log,all_threads=True)
        try:main()
        except Exception:
            traceback.print_exc(file=log);log.flush();raise
        finally:faulthandler.disable()
