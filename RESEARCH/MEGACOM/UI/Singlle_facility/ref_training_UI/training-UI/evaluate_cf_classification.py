import argparse,json,hashlib
from pathlib import Path
import pandas as pd
from train_cf_classification import read_csv,prepare_data,future_max_temperature,evaluate,split_data
import numpy as np

def main():
    p=argparse.ArgumentParser()
    for k in ('csv-path','model-path','device-id','start-date','end-date'): p.add_argument('--'+k,required=True)
    p.add_argument('--comcode'); p.add_argument('--csv-device-value'); p.add_argument('--sample-minutes',type=float,default=5); p.add_argument('--horizons',default='10,30,60,120'); p.add_argument('--thresholds',default='80,85,90'); p.add_argument('--evaluation-scope',choices=['test15','full'],default='test15'); a=p.parse_args()
    if a.sample_minutes!=5: raise ValueError('Classification evaluation requires 5-minute sampling')
    data=json.loads(Path(a.model_path).read_text(encoding='utf-8-sig'))
    if data.get('label_type')!='future_window_max': raise ValueError('Model window label type not verified; use a newly trained window CF model')
    df=prepare_data(read_csv(a.csv_path),a.csv_device_value or a.device_id,a.start_date,a.end_date,a.comcode)
    if a.evaluation_scope=='test15':
        if data.get('split')!='70:15:15': raise ValueError('Model split is not verified as 70:15:15')
        if data.get('training_csv_sha256'):
            if hashlib.sha256(Path(a.csv_path).read_bytes()).hexdigest()!=data['training_csv_sha256']: raise ValueError('Use the original training CSV for Test 15%')
            if len(df)!=data['grid_rows'] or str(df.index[int(len(df)*(.70+.15))])!=data['test_start']: raise ValueError('Training split mismatch; check device and dates')
        else: print('[WARNING] Legacy model: original CSV identity and split boundary cannot be independently verified.',flush=True)
        print(f'Test 15% starts: {df.index[int(len(df)*(.70+.15))]}',flush=True)
    else: print('Full CSV evaluation: independent data required',flush=True)
    pairs=[(h,t) for h in map(int,a.horizons.split(',')) for t in map(int,a.thresholds.split(','))]; rows=[]
    for i,(h,t) in enumerate(pairs):
        m=data['models'].get(f'{h}min_{t}c'); future=future_max_temperature(df,h)
        if m:
            valid=df[m['features']].notna().all(axis=1)&df.running&future.notna()
            if a.evaluation_scope=='test15': valid &= split_data(df,h)[2]
            x=df.loc[valid]; y=(future[valid]>=t).astype(int).to_numpy()
            if len(y):
                scores=sum(np.asarray(m['rates'][f])[np.searchsorted(m['edges'][f][1:-1],x[f],side='right')]*m['weights'][f] for f in m['features']); r=evaluate(y,scores,m['threshold']); rows.append(dict(Horizon=h,Target=t,Threshold=m['threshold'],**r)); vals=[r[k] for k in ('TP','TN','FP','FN','Precision','Recall','F1')]
            else: vals=[None]*7
        else: vals=[None]*7
        print(f'F1_RESULT {h} {t} '+' '.join('N/A' if v is None else str(v) for v in vals),flush=True); print(f'PROGRESS {int(100*(i+1)/len(pairs))}',flush=True)
    out=Path('evaluation_results')/a.device_id/'CF_CLASSIFICATION'/pd.Timestamp.now().strftime('%Y%m%d_%H%M%S_%f'); out.mkdir(parents=True); pd.DataFrame(rows).to_csv(out/'cf_classification_metrics.csv',index=False,encoding='utf-8-sig'); (out/'evaluation_settings.json').write_text(json.dumps(vars(a),ensure_ascii=False,indent=2),encoding='utf-8'); print('Model directory: '+str(out.resolve()),flush=True)
if __name__=='__main__': main()
