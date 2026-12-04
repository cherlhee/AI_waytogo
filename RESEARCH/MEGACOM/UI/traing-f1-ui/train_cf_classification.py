import argparse
import json
import hashlib
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix

HORIZONS = [10, 30, 60, 120]
TARGETS = [80, 85, 90]
TRAIN_RATIO, VAL_RATIO = .70, .15
SAMPLING_MIN, N_BINS, ALPHA = 5, 8, 20
FEATURE_MAP = dict(oil_temp='io003', load='io028', power='io010', flow_pressure='io044', flow_temp='io045', flow_rate='io046', flow_humidity='io048', current_u='io007', current_v='io008', current_w='io009', voltage_uv='io004', voltage_vw='io005')
FEATURES = list(FEATURE_MAP) + ['temp_rate_5min', 'current_mean', 'current_unbalance_pct', 'voltage_mean_measured']

def read_csv(path):
    for encoding in ['utf-8-sig', 'cp949', 'euc-kr']:
        try:
            for header in [0, 1]:
                df = pd.read_csv(path, encoding=encoding, header=header, low_memory=False)
                df.columns = df.columns.str.strip()
                if 'io003' in df.columns:
                    return df
            raise ValueError('io003 column not found')
        except UnicodeDecodeError:
            continue
    raise ValueError('CSV encoding error')

def prepare_data(df, device_id, start=None, end=None, comcode=None):
    df = df.copy().rename(columns={'_time':'input_time'})
    if 'deviceId' in df:
        df = df[df.deviceId.astype(str).str.strip().str.upper() == device_id.upper()].copy()
    if comcode and 'comcode' in df: df = df[df.comcode.astype(str).str.strip()==comcode].copy()
    raw=df['input_time'].astype(str)
    zoned=raw.str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$',regex=True,case=False)
    dt=pd.to_datetime(raw.where(~zoned),errors='coerce')
    dt.loc[zoned]=pd.to_datetime(raw[zoned],utc=True,errors='coerce').dt.tz_convert('Asia/Seoul').dt.tz_localize(None)
    df['input_time']=dt
    if start: df=df[df.input_time>=pd.Timestamp(start)]
    if end: df=df[df.input_time<pd.Timestamp(end)+pd.Timedelta(days=1)]
    df = df.dropna(subset=['input_time']).sort_values('input_time').drop_duplicates('input_time', keep='last').set_index('input_time')
    if df.empty:
        raise ValueError('No matching device/time data; check CSV device ID')
    for col in FEATURE_MAP.values():
        df[col] = pd.to_numeric(df[col], errors='coerce')
    df = df[list(FEATURE_MAP.values())].rename(columns={v:k for k,v in FEATURE_MAP.items()}).resample('5min').mean()
    df['temp_rate_5min'] = df.oil_temp.diff()/5
    cols = ['current_u','current_v','current_w']
    df['current_mean'] = df[cols].mean(axis=1)
    df['current_unbalance_pct'] = df[cols].sub(df.current_mean, axis=0).abs().max(axis=1)/df.current_mean.replace(0,np.nan)*100
    df['voltage_mean_measured'] = (df.voltage_uv+df.voltage_vw)/2
    df['running'] = (df[cols]>0).all(axis=1)
    return df.replace([np.inf,-np.inf],np.nan)

def future_max_temperature(df,horizon):
    future = pd.concat([df.oil_temp.shift(-i) for i in range(1,horizon//SAMPLING_MIN+1)],axis=1)
    return future.max(axis=1).where(future.notna().all(axis=1))

def split_data(df,horizon):
    t=df.index
    b1,b2=t[int(len(t)*TRAIN_RATIO)],t[int(len(t)*(TRAIN_RATIO+VAL_RATIO))]
    end=t+pd.Timedelta(minutes=horizon)
    return (t<b1)&(end<b1), (t>=b1)&(t<b2)&(end<b2), (t>=b2)&(end<=t[-1])

def fit_rules(X,y):
    prior=float(y.mean()); edges={}; rates={}
    for i,f in enumerate(FEATURES):
        v=X[:,i]; e=np.unique(np.quantile(v,np.arange(1,N_BINS)/N_BINS)); b=np.searchsorted(e,v,side='right')
        edges[f]=[None]+e.tolist()+[None]
        rates[f]=[float((y[b==j].sum()+ALPHA*prior)/((b==j).sum()+ALPHA)) for j in range(len(e)+1)]
    return prior,edges,rates

def evidence_matrix(X,edges,rates):
    return np.column_stack([np.asarray(rates[f])[np.searchsorted(edges[f][1:-1],X[:,i],side='right')] for i,f in enumerate(FEATURES)])

def fit_weights(E,y):
    n=E.shape[1]; initial=np.ones(n)/n
    result=minimize(lambda w: np.mean((E@w-y)**2),initial,method='SLSQP',bounds=[(0,1)]*n,constraints=[{'type':'eq','fun':lambda w:w.sum()-1}],options={'maxiter':300})
    if result.success:
        w=np.maximum(result.x,0); return w/w.sum()
    print('[WARNING] Weight optimization failed; using equal weights',flush=True)
    return initial

def optimize_threshold(scores,y):
    if len(np.unique(y))<2: return .30,None
    best=.30; best_f1=-1
    for threshold in np.arange(.01,1,.01):
        f=f1_score(y,scores>=threshold,zero_division=0)
        if f>best_f1: best,best_f1=float(threshold),float(f)
    return best,best_f1

def evaluate(y,scores,threshold):
    p=scores>=threshold
    tn,fp,fn,tp=confusion_matrix(y,p,labels=[0,1]).ravel()
    return dict(TP=int(tp),TN=int(tn),FP=int(fp),FN=int(fn),Precision=float(precision_score(y,p,zero_division=0)),Recall=float(recall_score(y,p,zero_division=0)) if y.sum() else None,F1=float(f1_score(y,p,zero_division=0)) if y.sum() else None)

def train_model(df,horizon,target):
    future=future_max_temperature(df,horizon)
    valid=df[FEATURES].notna().all(axis=1)&future.notna()&df.running
    y=(future>=target).astype(int)
    masks=[m&valid for m in split_data(df,horizon)]
    X_train,X_val,X_test=[df.loc[m,FEATURES].to_numpy() for m in masks]
    y_train,y_val,y_test=[y.loc[m].to_numpy() for m in masks]
    print(f'\nCF MODEL: {horizon} min / {target} C',flush=True)
    for name,ys in zip(['Training','Validation','Test'],[y_train,y_val,y_test]):
        print(f'{name}: {len(ys):,} Positive={ys.sum():,}',flush=True)
    if min(map(len,[y_train,y_val,y_test]))==0 or len(np.unique(y_train))<2:
        print('[SKIP] Insufficient data or one training class',flush=True); return None,None
    prior,edges,rates=fit_rules(X_train,y_train)
    weights=fit_weights(evidence_matrix(X_train,edges,rates),y_train)
    val_scores=evidence_matrix(X_val,edges,rates)@weights
    threshold,val_f1=optimize_threshold(val_scores,y_val)
    if val_f1 is not None:
        for th in np.arange(.01,1,.01): print(f'CF_CURVE {horizon} {target} {th:.2f} {f1_score(y_val,val_scores>=th,zero_division=0):.6f}',flush=True)
    if val_f1 is None: print('[WARNING] Threshold not validated',flush=True)
    metrics=evaluate(y_test,evidence_matrix(X_test,edges,rates)@weights,threshold)
    metrics.update(Horizon=horizon,Target=target,Threshold=threshold,Train_Positive=int(y_train.sum()),Val_Positive=int(y_val.sum()),Test_Positive=int(y_test.sum()),Validation_F1=val_f1)
    print(metrics,flush=True)
    model=dict(horizon_min=horizon,target_c=target,features=FEATURES,prior=prior,edges=edges,rates=rates,weights=dict(zip(FEATURES,map(float,weights))),threshold=threshold)
    return model,metrics

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--csv-path',required=True)
    parser.add_argument('--device-id',default='R00012')
    parser.add_argument('--start-date'); parser.add_argument('--end-date'); parser.add_argument('--comcode')
    parser.add_argument('--horizons',default='10,30,60,120'); parser.add_argument('--thresholds',default='80,85,90')
    parser.add_argument('--features'); parser.add_argument('--humidity-mode',default='actual')
    args=parser.parse_args()
    global FEATURES
    if args.features:
        selected=set(args.features.split(',')); FEATURES=[f for f in FEATURES if FEATURE_MAP.get(f,f) in selected or {'temp_rate_5min':'temp_rise_5min','current_mean':'current_avg','current_unbalance_pct':'current_unbalance','voltage_mean_measured':'voltage_avg'}.get(f) in selected]
    if args.humidity_mode!='actual': FEATURES=[f for f in FEATURES if f!='flow_humidity']
    if not FEATURES: raise ValueError('No features selected')
    hs=sorted(set(map(int,args.horizons.split(',')))); ts=sorted(set(map(int,args.thresholds.split(','))))
    if not hs or not ts or not set(hs)<=set(HORIZONS) or not set(ts)<=set(TARGETS): raise ValueError('Invalid horizons or targets')
    df=prepare_data(read_csv(args.csv_path),args.device_id,args.start_date,args.end_date,args.comcode)
    if len(df)<100: raise ValueError('Insufficient training data')
    models={}; results=[]; total=len(hs)*len(ts); completed=0
    for h in hs:
        for target in ts:
            model,metrics=train_model(df,h,target)
            if model is not None:
                models[f'{h}min_{target}c']=model; results.append(metrics)
                print('F1_RESULT '+ ' '.join(str(metrics[k]) if metrics[k] is not None else 'N/A' for k in ['Horizon','Target','TP','TN','FP','FN','Precision','Recall','F1']),flush=True)
            else:
                print(f'F1_RESULT {h} {target} '+ ' '.join(['N/A']*7),flush=True)
            completed+=1
            print(f'PROGRESS {int(completed/total*100)}',flush=True)
    output=Path('models')/args.device_id/'CF_CLASSIFICATION'/pd.Timestamp.now().strftime('%Y%m%d_%H%M%S_%f')
    output.mkdir(parents=True,exist_ok=True)
    data=dict(training_csv_sha256=hashlib.sha256(Path(args.csv_path).read_bytes()).hexdigest(), training_start_date=args.start_date, training_end_date=args.end_date, training_comcode=args.comcode, test_start=str(df.index[int(len(df)*(.70+.15))]), grid_rows=len(df), device=args.device_id,model_type='empirical_weighted_CF',label_type='future_window_max',sampling_min=SAMPLING_MIN,feature_count=len(FEATURES),split='70:15:15',complete=len(models)==total,models=models)
    with (output/'cf_11_model.json').open('w',encoding='utf-8') as f: json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
    pd.DataFrame(results).to_csv(output/'cf_classification_metrics.csv',index=False,encoding='utf-8-sig')
    print('Model directory: '+str(output.resolve()),flush=True)
    print(f'Trained models: {len(models)}/{total}\nSaved: {output}\nPROGRESS 100',flush=True)

if __name__=='__main__': main()
