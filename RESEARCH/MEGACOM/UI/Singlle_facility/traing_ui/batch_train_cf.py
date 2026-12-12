import argparse, csv, hashlib, subprocess, sys, re, json
from batch_results_io import read_snapshot
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parent

def identify(path):
    for enc in ('utf-8-sig','cp949','euc-kr'):
        try:
            with path.open(encoding=enc, newline='') as f:
                rows=csv.reader(f)
                for _ in range(2):
                    header=[x.strip().lower() for x in next(rows)]
                    if 'io003' in header:
                        ci=next(header.index(x) for x in ('custcd','comcode') if x in header)
                        di=next(header.index(x) for x in ('gatewaycd','deviceid','device_id') if x in header)
                        row=next(rows)
                        pair=(row[ci].strip().upper(),row[di].strip().upper())
                        if not all(re.fullmatch(r'[A-Z0-9]+',x) for x in pair): raise ValueError('Invalid company/device ID')
                        return pair
        except UnicodeError: continue
    raise ValueError('Unrecognized CSV header')

def main():
    p=argparse.ArgumentParser(); p.add_argument('--dataset',default=str(ROOT/'dataset')); p.add_argument('--start-date',default='2025-12-01'); p.add_argument('--end-date',default='2026-12-04'); p.add_argument('--mode',choices=['cf','classification','both'],default='cf'); p.add_argument('--scan-only',action='store_true'); a=p.parse_args()
    files=sorted(Path(a.dataset).glob('*.csv')); modes=['cf','classification'] if a.mode=='both' else [a.mode]
    scripts={'cf':ROOT/'train_cf.py','classification':ROOT/'train_cf_classification.py'}
    if not files: raise SystemExit('No CSV files found')
    if not a.scan_only:
        for mode in modes:
            if not scripts[mode].is_file(): raise SystemExit(f'Missing {scripts[mode]}')
    stamp=datetime.now().strftime('%Y%m%d_%H%M%S_%f'); out=ROOT/'batch_logs'/stamp; out.mkdir(parents=True)
    seen=set(); failed=0
    with (out/'results.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.writer(f); w.writerow(['file','company','device','mode','status','returncode','log'])
        for i,path in enumerate(files,1):
            print(f'[{i}/{len(files)}] {path.name}',flush=True)
            try:
                company,device=identify(path); h=hashlib.sha256()
                with path.open('rb') as src:
                    for chunk in iter(lambda:src.read(1024*1024),b''): h.update(chunk)
                digest=h.hexdigest()
                if digest in seen:
                    w.writerow([path.name,company,device,'','DUPLICATE','','']); f.flush(); continue
                seen.add(digest)
                for mode in modes:
                    if a.scan_only:
                        w.writerow([path.name,company,device,mode,'SCANNED','','']); continue
                    log=out/f'{i:03d}_{company}_{device}_{mode}.log'
                    cmd=[sys.executable,'-u',str(scripts[mode]),'--csv-path',str(path.resolve()),'--comcode',company,'--device-id',device,'--start-date',a.start_date,'--end-date',a.end_date,'--horizons','10,30,60,120','--thresholds','80,85,90','--humidity-mode','exclude']
                    with log.open('w',encoding='utf-8') as lf:
                        r=subprocess.run(cmd,cwd=ROOT,stdout=lf,stderr=subprocess.STDOUT)
                    if r.returncode==0:
                        try:
                            lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
                            dest=Path(next(x.split(': ',1)[1] for x in reversed(lines) if x.startswith('Model directory: ')))
                            if not dest.is_absolute(): dest=ROOT/dest
                            snapshot=read_snapshot(dest,lines)
                            snapshot['settings'].update(comcode=company,device_id=device,csv_path=str(path.resolve()),start_date=a.start_date,end_date=a.end_date)
                            (dest/'ui_results.json').write_text(json.dumps(snapshot,ensure_ascii=False,indent=2),encoding='utf-8')
                            (dest/'training_log.txt').write_text('\n'.join(lines),encoding='utf-8')
                        except Exception as e:
                            print(f'UI export failed: {e}',flush=True)
                            w.writerow([path.name,company,device,mode,'UI_EXPORT_FAILED',r.returncode,log.name]); f.flush(); failed+=1; continue
                    status='FINISHED_REVIEW_MODELS' if r.returncode==0 else 'FAILED'; failed+=int(r.returncode!=0)
                    print(f'  {company}/{device} {mode}: {status}',flush=True); w.writerow([path.name,company,device,mode,status,r.returncode,log.name]); f.flush()
            except Exception as e:
                failed+=1; print(f'  ERROR: {e}',flush=True); w.writerow([path.name,'','','','FAILED','','']); f.flush()
    print(f'Report: {out / "results.csv"}',flush=True); return int(failed>0)

if __name__=='__main__': sys.exit(main())
