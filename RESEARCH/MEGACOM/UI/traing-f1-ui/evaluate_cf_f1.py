"""Evaluate frozen CF temperature models at individual future target times; no training."""
import argparse, json
from pathlib import Path
from datetime import datetime
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
H=(10,30,60,120)
COLS=dict(oil_temp='io003',load='io028',power='io010',flow_pressure='io044',flow_temp='io045',flow_rate='io046',flow_humidity='io048',current_u='io007',current_v='io008',current_w='io009',voltage_uv='io004',voltage_vw='io005')
def log(s): print(s,flush=True)
def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('csv-path','model-path','device-id','start-date','end-date'): p.add_argument('--'+k,required=True)
    p.add_argument('--comcode',default='C00088'); p.add_argument('--horizons',default='10,30,60,120'); p.add_argument('--thresholds',default='80,85,90'); p.add_argument('--csv-device-value'); p.add_argument('--sample-minutes',type=float,default=5)
    a=p.parse_args(); hs=sorted(set(map(int,a.horizons.split(',')))); ts=sorted(set(map(int,a.thresholds.split(','))))
    if not hs or not set(hs)<=set(H) or not set(ts)<={80,85,90} or a.sample_minutes<=0: raise ValueError('Invalid evaluation settings')
    # Read original export, including the optional descriptive header.
    for enc in ('utf-8-sig','cp949','euc-kr'):
        try:
            d=pd.read_csv(a.csv_path,encoding=enc,low_memory=False)
            if len(d) and str(d.iloc[0,0]).strip().lower()=='_time': d=pd.read_csv(a.csv_path,encoding=enc,header=1,low_memory=False)
            break
        except UnicodeDecodeError: continue
    else: raise ValueError('Unsupported CSV encoding')
    d.columns=d.columns.str.strip().str.lower(); d=d.rename(columns={'_time':'input_time','device_id':'deviceid'})
    ids=d.deviceid.astype(str).str.strip().str.upper(); d=d[ids==(a.csv_device_value or a.device_id).upper()].copy()
    if 'comcode' in d: d=d[d.comcode.astype(str).str.strip()==a.comcode]
    s=d.input_time.astype(str); zoned=s.str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$',regex=True,case=False)
    dt=pd.to_datetime(s.where(~zoned),errors='coerce'); dt.loc[zoned]=pd.to_datetime(s[zoned],utc=True,errors='coerce').dt.tz_convert('Asia/Seoul').dt.tz_localize(None)
    d['input_time']=dt; start=pd.Timestamp(a.start_date); end=pd.Timestamp(a.end_date)+pd.Timedelta(days=1)
    d=d[(dt>=start)&(dt<end)].sort_values('input_time').drop_duplicates('input_time',keep='last').set_index('input_time')
    if d.empty: raise ValueError('No matching CSV rows; check device ID and evaluation dates')
    m=json.loads(Path(a.model_path).read_text(encoding='utf-8-sig'))['models']; needed=hs
    for h in needed:
        if f'{h}min' not in m: raise ValueError(f'Missing temperature model {h}min')
    f=pd.DataFrame({k:pd.to_numeric(d[v],errors='coerce') if v in d else np.nan for k,v in COLS.items()},index=d.index)
    time=d.index.to_numpy(dtype="datetime64[ns]").astype("int64")/1e9; temp=f.oil_temp.to_numpy(); cur=f[['current_u','current_v','current_w']]; f['current_mean']=cur.mean(axis=1); f['current_unbalance_pct']=cur.sub(f.current_mean,axis=0).abs().max(axis=1)/f.current_mean*100; f['voltage_mean_measured']=(f.voltage_uv+f.voltage_vw)/2
    past=np.searchsorted(time,time-300,side='right')-1; safe=np.maximum(past,0); valid=(past>=0)&(time-300-time[safe]<=90); f['temp_rate_5min']=np.where(valid,(temp-temp[safe])/5,np.nan)
    valid=(cur>0).all(axis=1).to_numpy(); preds={}
    for h in needed:
        model=m[f'{h}min']; centers=np.asarray(model['temperature_centers_c']); dist=np.zeros((len(d),len(centers))); ok=valid.copy()
        for name in model['features']:
            x=f[name].to_numpy(); ok &= np.isfinite(x); edges=[e for e in model['edges'][name][1:-1] if e is not None]; idx=np.searchsorted(edges,x,side='right'); dist+=np.asarray(model['rates'][name])[idx]*model['weights'][name]
        total=dist.sum(axis=1); preds[h]=np.where(ok&(total>0),np.round((dist@centers)/np.where(total>0,total,1),2),np.nan)
    log('PROGRESS 30'); out=ROOT/'evaluation_results'/a.device_id/'CF_F1'/datetime.now().strftime('%Y%m%d_%H%M%S_%f'); out.mkdir(parents=True)
    results=[]; details=[]
    # Match the original temperature trainer: nearest observation within 90 seconds.
    # For finer sampling, cap tolerance at half the configured sampling interval.
    tolerance=min(90.0,a.sample_minutes*30)
    log(f'Point F1: target-time matching tolerance={tolerance:g} seconds')
    for n,h in enumerate(hs):
        target=time+h*60
        ix=np.searchsorted(time,target,side='left')
        left=np.clip(ix-1,0,len(time)-1); right=np.clip(ix,0,len(time)-1)
        chosen=np.where(abs(time[left]-target)<=abs(time[right]-target),left,right)
        ok=(abs(time[chosen]-target)<=tolerance)&(target<=time[-1])&(time[chosen]>time)
        actual=np.where(ok,temp[chosen],np.nan)
        predicted=preds[h]
        keep=np.isfinite(actual)&np.isfinite(predicted)
        log(f'{h} min: valid={keep.sum()} excluded={len(d)-keep.sum()}')
        if not keep.any(): raise ValueError(f'No valid target-time pairs for {h} min')
        for t in ts:
            y=actual[keep]>=t; z=predicted[keep]>=t; tp=int((y&z).sum()); tn=int((~y&~z).sum()); fp=int((~y&z).sum()); fn=int((y&~z).sum()); pr=tp/(tp+fp) if tp+fp else 0.; rc=tp/(tp+fn) if tp+fn else None; f1=2*tp/(2*tp+fp+fn) if tp+fn else None
            vals=[pr,rc,f1]; results.append([h,t,tp,tn,fp,fn,*vals,int(keep.sum())]); log('F1_RESULT '+ ' '.join(map(str,[h,t,tp,tn,fp,fn]))+' '+' '.join('N/A' if v is None else f'{v:.6f}' for v in vals))
            details.append(pd.DataFrame(dict(input_time=d.index[keep],horizon_min=h,target_c=t,target_time=d.index[keep]+pd.Timedelta(minutes=h),actual_time=d.index[chosen[keep]],actual_temperature=actual[keep],predicted_temperature=predicted[keep],actual=y.astype(int),predicted=z.astype(int))))
        for i in np.flatnonzero(keep)[::max(1,int(keep.sum()/500))]: log(f'PRED {h} {actual[i]} {predicted[i]}')
        log(f'PROGRESS {30+int(65*(n+1)/len(hs))}')
    pd.DataFrame(results,columns='horizon_min target_c TP TN FP FN precision recall f1 samples'.split()).to_csv(out/'cf_f1_result.csv',index=False,encoding='utf-8-sig',na_rep='N/A'); pd.concat(details).to_csv(out/'cf_f1_detail.csv',index=False,encoding='utf-8-sig'); (out/'evaluation_settings.json').write_text(json.dumps(dict(vars(a),evaluation_type="point_f1",target_tolerance_seconds=tolerance),indent=2,ensure_ascii=False),encoding='utf-8'); log('Model directory: '+str(out)); log('PROGRESS 100')
if __name__=='__main__': main()
