from threshold_policy import select_threshold, report
"""MEGACOM future threshold classifier, compatible with Training GUI CLI."""
import argparse, json, os, re
from pathlib import Path
from datetime import datetime
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from sklearn.metrics import precision_recall_fscore_support

ROOT = Path(__file__).resolve().parent
RAW = ['io003','io028','io010','io044','io045','io046','io048','io007','io008','io009','io004','io005']
DERIVED = ['temp_rise_5min','current_avg','voltage_avg','current_unbalance']

def log(s): print(s, flush=True)

def read_csv_auto(csv_path):
    for encoding in ('utf-8-sig', 'cp949', 'euc-kr'):
        try:
            sample = pd.read_csv(csv_path, encoding=encoding, nrows=2, dtype=str)
            fields = {str(v).strip().lower() for v in sample.iloc[0]} if len(sample) else set()
            header = int('io003' in fields and bool(fields & {'_time', 'input_time', 'timestamp', 'datetime'}))
            df = pd.read_csv(csv_path, encoding=encoding, header=header, low_memory=False)
        except UnicodeDecodeError:
            log(f'Encoding failed: {encoding}')
            continue
        log(f'CSV encoding: {encoding}')
        log(f'CSV header: {header}')
        log(f'CSV rows: {len(df):,}')
        log(f'CSV columns: {len(df.columns)}')
        return df
    raise ValueError('Unsupported CSV encoding (UTF-8, CP949, EUC-KR)')


def normalize_csv(df, a):
    mapping = {
        'custcd':'comcode', 'gatewaycd':'deviceid', 'device_id':'deviceid',
        '거래처코드':'comcode', '게이트웨이코드':'deviceid', '시간':'input_time',
        '오일온도[℃]':'io003', '장비번호':'deviceid', '토출압력[bar]':'io001', '시스템압력[bar]':'io002',
        '오일온도':'io003', 'u-v전압[v]':'io004', 'v-w전압[v]':'io005',
        'u전류[a]':'io007', 'v전류[a]':'io008', 'w전류[a]':'io009',
        '유효전력[kw]':'io010', '부하율[%]':'io028', '주파수[hz]':'io029',
        '유량계압력':'io044', '유량계온도':'io045', '유량계유량':'io046',
        '유량계총유량':'io047', '유량계습도':'io048',
        '측정시간':'input_time', '측정일시':'input_time', '수집일시':'input_time',
        'datetime':'input_time', 'timestamp':'input_time', '_time':'input_time'
    }
    df = df.rename(columns={c: mapping.get(re.sub(r'\s+', '', c).lower(), c) for c in df})
    if df.columns.duplicated().any():
        raise ValueError('Duplicate columns after CSV mapping')
    unnamed = [c for c in df if c.startswith('unnamed:')]
    log('CSV first rows: '+df.iloc[:5,:4].to_string(index=False))
    def strings(c): return df[c].astype('string').str.strip()
    date_pattern = r'\d{4}[-/.]\d{1,2}[-/.]\d{1,2}'
    time_pattern = r'\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?'
    def matches(c, pattern):
        v = strings(c).dropna().head(200)
        return len(v)>0 and v.str.fullmatch(pattern).mean() >= .95
    if 'input_time' not in df:
        if a.csv_time_column:
            df['input_time'] = strings(a.csv_time_column)
            if a.csv_clock_column:
                df['input_time'] += ' '+strings(a.csv_clock_column)
        else:
            full = [c for c in unnamed if matches(c, date_pattern+r'[ T]'+time_pattern)]
            dates = [c for c in unnamed if matches(c,date_pattern)]
            clocks = [c for c in unnamed if matches(c,time_pattern)]
            if len(full)==1:
                df['input_time']=strings(full[0]); log('Timestamp column: '+full[0])
            elif not full and len(dates)==1 and len(clocks)==1:
                df['input_time']=strings(dates[0])+' '+strings(clocks[0]); log('Timestamp columns: '+dates[0]+' + '+clocks[0])
            else:
                raise ValueError('Cannot identify timestamp safely. Check CSV first rows; use --csv-time-column and optionally --csv-clock-column.')
    # Convert explicit UTC/offset timestamps to Korean local time; preserve naive local timestamps.
    values = df['input_time'].astype('string').str.strip()
    zoned = values.str.contains(r'(?:Z|[+-]\d{2}:?\d{2})$', case=False, regex=True, na=False)
    parsed = pd.to_datetime(values.where(~zoned), errors='coerce')
    if zoned.any():
        parsed.loc[zoned] = pd.to_datetime(values.loc[zoned], errors='coerce', utc=True).dt.tz_convert('Asia/Seoul').dt.tz_localize(None)
        log('Timezone: UTC/offset timestamps converted to Asia/Seoul')
    df['input_time'] = parsed
    if 'deviceid' in df:
        ids = strings('deviceid').str.upper()
        df['deviceid'] = ids
        log('CSV device IDs: '+str(ids.dropna().unique()[:20].tolist()))
        if a.csv_device_value is not None:
            df=df.loc[ids==a.csv_device_value].copy()
            df['deviceid']=a.device_id
        elif not (ids==a.device_id).any():
            raise ValueError('CSV device ID differs from selected ID. Confirm mapping and use --csv-device-value; no automatic numeric mapping.')
    elif 'device_id' not in df:
        raise ValueError('CSV has no device ID column')
    if 'comcode' in df:
        df['comcode'] = strings('comcode').str.upper()
    if 'io001' in df and 'deviceid' in df:
        if (strings('io001').str.upper() == df['deviceid']).fillna(False).any():
            raise ValueError('Shifted CSV fields detected: device ID in io001; correct source CSV')
    log('Converted columns: '+str(df.columns.tolist()))
    return df


def connect_mysql():
    from dotenv import dotenv_values
    import mysql.connector
    path = ROOT / 'mysql_config.env'
    if not path.is_file():
        raise FileNotFoundError(f'Missing DB config: {path}. Copy mysql_config.env from the working Dashboard folder.')
    values = dotenv_values(path, encoding='utf-8-sig')
    def get(*keys, default=None):
        for key in keys:
            value = values.get(key)
            if value is not None and str(value).strip():
                return str(value).strip()
        return default
    cfg = dict(host=get('MYSQL_HOST','DB_HOST'),
               port=int(get('MYSQL_PORT','DB_PORT',default='3307')),
               user=get('MYSQL_USER','DB_USER'),
               password=get('MYSQL_PASSWORD','DB_PASSWORD'),
               database=get('MYSQL_DATABASE','DB_DATABASE','DB_NAME','MYSQL_NAME',default='airpredict'),
               connection_timeout=10)
    if not cfg['host'] or cfg['host'] == '.':
        raise ValueError('Invalid or missing MYSQL_HOST / DB_HOST in mysql_config.env')
    if not cfg['user']:
        raise ValueError('Missing MYSQL_USER / DB_USER in mysql_config.env')
    if cfg['password'] is None:
        raise ValueError('Missing MYSQL_PASSWORD / DB_PASSWORD in mysql_config.env')
    if not 1 <= cfg['port'] <= 65535:
        raise ValueError('Invalid MySQL port')
    log(f'DB config: {path}')
    log(f"MySQL host={cfg['host']} port={cfg['port']} database={cfg['database']}")
    conn = mysql.connector.connect(**cfg)
    log('MySQL connected successfully')
    return conn


def load(a):
    start = pd.Timestamp(a.start_date); end = pd.Timestamp(a.end_date)+pd.Timedelta(days=1)
    if a.source == 'csv':
        df = read_csv_auto(a.csv_path)
        df.columns = df.columns.str.strip().str.lower()
        log(f"CSV column names: {df.columns.tolist()}")
        df = normalize_csv(df, a)
    else:
        conn = connect_mysql()
        try:
            cur=conn.cursor(dictionary=True)
            cur.execute('SELECT input_time, '+','.join(RAW)+' FROM ai_data WHERE comcode=%s AND deviceId=%s AND input_time >= %s AND input_time < %s ORDER BY input_time',(a.comcode,a.device_id,start.to_pydatetime(),end.to_pydatetime()))
            df=pd.DataFrame(cur.fetchall(), columns=cur.column_names); cur.close()
        finally: conn.close()
        df.columns=df.columns.str.lower()
    for col,val in [('comcode',a.comcode),('deviceid',a.device_id),('device_id',a.device_id)]:
        if col in df: df=df[df[col].astype(str).str.strip()==val]
    if 'input_time' not in df: raise ValueError('CSV requires input_time column')
    df['input_time']=pd.to_datetime(df['input_time'],errors='coerce')
    log(f"Invalid timestamps: {df.input_time.isna().sum():,}")
    if df.input_time.notna().any(): log(f"CSV/data time range: {df.input_time.min()} ~ {df.input_time.max()}")
    df=df[(df.input_time>=start)&(df.input_time<end)].copy()
    log(f'Raw rows: {len(df):,}')
    if df.empty: raise ValueError('No data for selected company, device and date range')
    return df

def prepare(df, features, mode):
    required=set(features)&set(RAW); required.update(['io003','io007','io008','io009'])
    if 'voltage_avg' in features: required.update(['io004','io005'])
    if mode=='exclude': required.discard('io048')
    missing=required-set(df.columns)
    if missing: raise ValueError(f'Missing columns: {sorted(missing)}')
    cols=sorted(required)
    for c in cols: df[c]=pd.to_numeric(df[c],errors='coerce')
    df=df.sort_values('input_time').drop_duplicates('input_time',keep='last')
    # Remove stopped/invalid current readings; preserve time gaps in resampling.
    df=df[(df[['io007','io008','io009']]>0).all(axis=1)]
    if df.empty: raise ValueError('No running data after current filter')
    m=df.set_index('input_time')[cols].resample('1min').mean()
    m['temp_rise_5min']=m.io003-m.io003.shift(5)
    currents=m[['io007','io008','io009']]
    m['current_avg']=currents.mean(axis=1,skipna=False)
    m['current_unbalance']=100*(currents.max(axis=1)-currents.min(axis=1))/currents.max(axis=1)
    if 'io004' in m and 'io005' in m: m['voltage_avg']=m[['io004','io005']].mean(axis=1,skipna=False)
    return m.replace([np.inf,-np.inf],np.nan)


NAMES=dict(zip(RAW+DERIVED,['oil_temp','load','power','flow_pressure','flow_temp','flow_rate','flow_humidity','current_u','current_v','current_w','voltage_uv','voltage_vw','temp_rate_5min','current_mean','voltage_mean_measured','current_unbalance_pct']))

def weights_fit(A,y):
    n=A.shape[1]; G=A.T@A/len(y); b=A.T@y/len(y)
    r=minimize(lambda w: float(w@G@w-2*b@w),np.ones(n)/n,jac=lambda w:2*(G@w-b),bounds=[(0,1)]*n,constraints=[{'type':'eq','fun':lambda w:w.sum()-1,'jac':lambda w:np.ones(n)}],method='SLSQP',options={'ftol':1e-12,'maxiter':500})
    if not r.success: raise RuntimeError(r.message)
    w=np.maximum(r.x,0); return w/w.sum()

def rules(X,y,fit,val,centers=None):
    edges={}; rates={}; A=[]; B=[]; prior=float(y[fit].mean())
    for name in X:
        x=X[name].to_numpy(); e=np.unique(np.quantile(x[fit],np.arange(1,8)/8)); e=e[(e>x[fit].min()) & (e<=x[fit].max())]; idx=np.searchsorted(e,x,side='right'); k=len(e)+1
        if centers is None:
            counts=np.bincount(idx[fit],minlength=k); hits=np.bincount(idx[fit],weights=y[fit],minlength=k); r=(hits+20*prior)/(counts+20); score=r[idx]
        else:
            labels=np.clip(np.searchsorted(centers+1,y[fit],side='right'),0,len(centers)-1); hist=np.zeros((k,len(centers))); np.add.at(hist,(idx[fit],labels),1); base=np.bincount(labels,minlength=len(centers))/len(labels); r=(hist+20*base)/(hist.sum(axis=1,keepdims=True)+20); score=r[idx]@centers
        edges[name]=[None,*e.tolist(),None]; rates[name]=r.tolist(); A.append(score[val]); B.append(score)
    w=weights_fit(np.column_stack(A),y[val]); return {'features':list(X),'edges':edges,'rates':rates,'weights':dict(zip(X,w.tolist()))},np.column_stack(B)@w

def main():
    p=argparse.ArgumentParser()
    for key,default in [('comcode','C00088'),('device-id','R00012'),('source','csv'),('features',','.join(RAW+DERIVED)),('horizons','10,30,60,120'),('thresholds','80,85,90'),('humidity-mode','actual')]: p.add_argument('--'+key,default=default)
    for key in ['csv-path','start-date','end-date']: p.add_argument('--'+key,required=True)
    for key in ['csv-time-column','csv-clock-column','csv-device-value']: p.add_argument('--'+key)
    p.add_argument('--learning-rate',type=float,default=.001); p.add_argument('--probability-threshold',type=float,default=.30)
    a=p.parse_args(); a.device_id=a.device_id.strip().upper(); a.comcode=a.comcode.strip().upper(); a.source='csv'; fs=list(dict.fromkeys(a.features.split(',')))
    if a.humidity_mode in ('mean','exclude'):
        fs=[f for f in fs if f!='io048']; log('Humidity excluded from CF rules for realtime compatibility (no fixed-value substitution in realtime).')
    if not fs or set(fs)-set(NAMES): raise ValueError('Invalid features')
    hs=list(map(int,a.horizons.split(','))); ts=list(map(int,a.thresholds.split(',')))
    log('PROGRESS 1'); raw=load(a)
    mandatory={'io003','io007','io008','io009'}
    if mandatory-set(raw.columns): raise ValueError(f'Missing mandatory columns: {sorted(mandatory-set(raw.columns))}')
    unavailable=[f for f in fs if (f in RAW and f not in raw) or (f=='voltage_avg' and not {'io004','io005'}.issubset(raw.columns))]
    if unavailable: log(f'Excluded unavailable features: {unavailable}')
    fs=[f for f in fs if f not in unavailable]
    if not fs: raise ValueError('No available selected features')
    raw['io003']=pd.to_numeric(raw.io003,errors='coerce'); truth=raw.sort_values('input_time').drop_duplicates('input_time',keep='last').set_index('input_time').io003.resample('1min').mean()
    m=prepare(raw.copy(),fs,'exclude' if 'io048' not in fs else 'actual'); m=m.reindex(truth.index); m['temp_rise_5min']=(m.io003-truth.shift(5))/5
    c=m[['io007','io008','io009']]; m['current_unbalance']=100*c.sub(c.mean(axis=1),axis=0).abs().max(axis=1)/c.mean(axis=1)
    unavailable=[f for f in fs if not np.isfinite(m[f]).any()]
    if unavailable: log(f'Excluded features without finite values: {unavailable}')
    fs=[f for f in fs if f not in unavailable]
    if not fs: raise ValueError('No usable selected features')
    log(f'Active features: {fs}')
    X=m[fs].rename(columns=NAMES); valid=np.isfinite(X).all(axis=1).to_numpy(); pos=np.arange(len(m)); models={}; temps={}; metrics=[]; centers=np.arange(-4.,116.,2.); done=0
    out=ROOT/'models'/a.device_id/'CF'/datetime.now().strftime('%Y%m%d_%H%M%S_%f'); out.mkdir(parents=True)
    for h in hs:
        ytemp=truth.shift(-h).to_numpy(); good=valid & np.isfinite(ytemp); ids=pos[good]
        if len(ids)<100: log(f'[WARNING] {h}min insufficient data'); continue
        cut1,cut2=ids[int(.7*len(ids))],ids[int(.85*len(ids))]; fit=good&(pos+h<cut1); val=good&(pos>=cut1)&(pos+h<cut2); test=good&(pos>=cut2)
        if min(fit.sum(),val.sum(),test.sum())<20: log(f'[WARNING] {h}min insufficient split'); continue
        model,pred=rules(X,ytemp,fit,val,centers); model.update(horizon_min=h,temperature_edges_c=np.arange(-5.,116.,2.).tolist(),temperature_centers_c=centers.tolist()); temps[f'{h}min']=model
        pd.DataFrame({'input_time':m.index[test],'target_time':m.index[test]+pd.Timedelta(minutes=h),'actual':ytemp[test],'predicted':pred[test]}).to_csv(out/f'prediction_{h}min.csv',index=False,encoding='utf-8-sig')
        err=pred[test]-ytemp[test]; log(f'{h}min temperature MAE={np.abs(err).mean():.4f} RMSE={np.sqrt(np.mean(err**2)):.4f}')
        for i in np.flatnonzero(test)[::max(1,int(test.sum())//500)]: log(f'PRED {h} {ytemp[i]:.4f} {pred[i]:.4f}')
        for t in ts:
            y=(ytemp>=t).astype(float); log(f'===== {h}min / {t}C ====='); log(f'Positive counts fit/validation/test: {int(y[fit].sum())}/{int(y[val].sum())}/{int(y[test].sum())}')
            if len(np.unique(y[fit]))<2:
                log(f'CF_RESULT {h} {t} N/A N/A N/A'); continue
            model,score=rules(X,y,fit,val)
            threshold,vf,curve,status=select_threshold(score[val],y[val],t)
            if threshold is None:
                log(f'CF_RESULT {h} {t} N/A N/A N/A'); continue
            report(h,t,threshold,vf,curve,status)
            model.update(horizon_min=h,target_c=t,prior=float(y[fit].mean()),threshold=float(threshold),validation_f1=vf,threshold_status=status); models[f'{h}min_{t}c']=model
            pd.DataFrame({'input_time':m.index[test],'actual':y[test],'cf_score':score[test],'predicted':(score[test]>=threshold).astype(int)}).to_csv(out/f'cf_{h}min_{t}c_scores.csv',index=False,encoding='utf-8-sig')
            z=score[test]>=threshold; v=y[test]; pr,re,f,_=precision_recall_fscore_support(v,z,average='binary',zero_division=0); evaluated=len(np.unique(v))==2 and len(np.unique(y[val]))==2
            tn=int(((v==0)&~z).sum()); fp=int(((v==0)&z).sum()); log(f'TN={tn} FP={fp} threshold={threshold:.2f}'); metrics.append(dict(horizon=h,target=t,evaluated=evaluated,precision=float(pr),recall=float(re),f1=float(f),tn=tn,fp=fp)); log(f'CF_RESULT {h} {t} {pr:.4f} {re:.4f} {f:.4f}' if evaluated else f'CF_RESULT {h} {t} N/A N/A N/A')
        done+=1; log(f'PROGRESS {min(99,int(99*done/len(hs)))}')
    def save(name,obj): (out/name).write_text(json.dumps(obj,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    save('cf_11_model.json',dict(device=a.device_id,model_type='empirical_weighted_CF',feature_count=len(fs),models=models)); save('cf_11_temperature_model.json',dict(device_id=a.device_id,model_type='empirical_CF_temperature_bins',models=temps)); save('metadata.json',dict(deployment_ready=False,metrics=metrics,label='temperature_at_horizon',complete=len(models)==12 and len(temps)==4)); log(f'Model directory: {out}'); log('[WARNING] Review evaluation before deployment; no automatic deployment.'); log('PROGRESS 100')

if __name__=='__main__': main()
