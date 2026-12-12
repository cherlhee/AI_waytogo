import csv, json, math, re
from pathlib import Path

def read_snapshot(dest, logs=()):
    dest=Path(dest); results={}; pred={}; curves={}; settings={}
    classification=(dest/'cf_classification_metrics.csv').exists() or dest.parent.name=='CF_CLASSIFICATION'
    mode='CF Classification Training' if classification else 'CF Regression Training'
    def rows(name):
        with (dest/name).open(encoding='utf-8-sig',newline='') as f:
            yield from csv.DictReader(f)
    for line in logs:
        a=line.split()
        if not a: continue
        try:
            if a[0]==('F1_RESULT' if classification else 'CF_RESULT'):
                results[int(a[1]),int(a[2])]=a[3:10 if classification else 6]
            elif a[0]=='CF_CURVE':
                curves.setdefault((int(a[1]),int(a[2])),[]).append(list(map(float,a[3:5])))
        except (ValueError,IndexError): pass
    if classification:
        if (dest/'cf_classification_metrics.csv').exists():
            for r in rows('cf_classification_metrics.csv'):
                r={k.lower():v for k,v in r.items()}; results[int(r['horizon']),int(r['target'])]=[r.get(k) or 'N/A' for k in ('tp','tn','fp','fn','precision','recall','f1')]
    else:
        if (dest/'metadata.json').exists():
            d=json.loads((dest/'metadata.json').read_text(encoding='utf-8-sig'))
            for r in d.get('metrics',[]):
                results[int(r['horizon']),int(r['target'])]=[r.get(k,'N/A') if r.get('evaluated') else 'N/A' for k in ('precision','recall','f1')]
        for f in dest.glob('prediction_*min.csv'):
            match=re.fullmatch(r'prediction_(\d+)min.csv',f.name)
            if not match: continue
            h=int(match[1]); values=[]
            for r in rows(f.name):
                try:
                    pair=[float(r['actual']),float(r['predicted'])]
                    if all(map(math.isfinite,pair)): values.append(pair)
                except (ValueError,KeyError,TypeError): continue
            if values: pred[h]=values[::max(1,math.ceil(len(values)/500))]
    if not results and not pred: raise ValueError('No saved batch performance or prediction data found.')
    if (dest/'cf_11_model.json').exists():
        d=json.loads((dest/'cf_11_model.json').read_text(encoding='utf-8-sig')); settings={'device_id':d.get('device',d.get('device_id')), 'comcode':d.get('training_comcode'), 'model':'cf classification training' if classification else 'cf'}
    return dict(version=1,mode=mode,settings=settings,results=[[h,t,v] for (h,t),v in results.items()],loss={},pred=pred,curves=[[h,t,v] for (h,t),v in curves.items()])

def find_logs(dest, root):
    for f in Path(root).glob('batch_logs/*/*.log'):
        lines=f.read_text(encoding='utf-8',errors='replace').splitlines()
        for line in lines:
            if line.startswith('Model directory: '):
                p=Path(line.split(': ',1)[1].strip())
                if p.resolve()==dest.resolve(): return lines
    return []

# Batch manifests are authoritative for the run, including failed jobs.
def batch_entries(folder):
    folder=Path(folder)
    manifests=sorted(folder.rglob('results.csv'))
    entries=[]
    for manifest in manifests:
        with manifest.open(encoding='utf-8-sig',newline='') as f:
            for row in csv.DictReader(f):
                if not {'file','status'} <= row.keys(): continue
                row=dict(row); row['folder']=manifest.parent
                log=manifest.parent/Path(row.get('log') or '_missing').name
                lines=log.read_text(encoding='utf-8-sig',errors='replace').splitlines() if log.is_file() else []
                row['lines']=lines
                count=next((re.search(r'Trained models: (\d+)/(\d+)',s) for s in reversed(lines) if re.search(r'Trained models: (\d+)/(\d+)',s)),None)
                if count:
                    n,total=map(int,count.groups()); row['count']=f'{n}/{total}'
                    row['display_status']='COMPLETE' if n==total else 'PARTIAL' if n else 'NO_MODEL'
                else:
                    row['count']='N/A'; row['display_status']='CSV_ERROR' if row['status']=='FAILED' and not row.get('device') else 'TRAINING_ERROR' if row['status']=='FAILED' else row['status']
                row['reason']=row.get('error_message') or next((s for s in reversed(lines) if 'Error:' in s or '[SKIP]' in s),'No detailed log saved' if not lines else '')
                entries.append(row)
    return entries

def snapshot_from_entry(row):
    classification=row.get('mode')!='cf'
    results={}; curves={}; pred={}
    for line in row['lines']:
        a=line.split()
        try:
            if a[0]==('F1_RESULT' if classification else 'CF_RESULT'): results[int(a[1]),int(a[2])]=a[3:10 if classification else 6]
            elif a[0]=='CF_CURVE': curves.setdefault((int(a[1]),int(a[2])),[]).append(list(map(float,a[3:5])))
            elif a[0]=='PRED': pred.setdefault(int(a[1]),[]).append(list(map(float,a[2:4])))
        except (IndexError,ValueError): pass
    if classification:
        for h in (10,30,60,120):
            for t in (80,85,90): results.setdefault((h,t),['N/A']*7)
    return dict(mode='CF Classification Training' if classification else 'CF Regression Training',results=results,curves=curves,pred=pred)
