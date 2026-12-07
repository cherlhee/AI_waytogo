import numpy as np

def select_threshold(scores, y, target):
    y=np.asarray(y,dtype=bool); scores=np.asarray(scores)
    if len(np.unique(y))<2: return None, None, [], 'unvalidated'
    rows=[]
    for q in range(1,100):
        p=scores>=q/100; tp=int((p&y).sum()); recall=tp/int(y.sum()); f1=2*tp/(int(p.sum())+int(y.sum()))
        rows.append((q/100,f1,recall))
    floor={85:.90,90:.95}.get(target,0)
    eligible=[r for r in rows if r[2]>=floor]
    status='max_f1' if not floor else 'recall_met'
    if not eligible:
        status='recall_unmet'; best=max(rows,key=lambda r:(r[2],r[1],r[0]))
    else: best=max(eligible,key=lambda r:(r[1],r[2],r[0]))
    return best[0],best[1],rows,status

def report(h,t,q,f,rows,status):
    for x,v,r in rows: print(f'CF_CURVE {h} {t} {x:.2f} {v:.6f}',flush=True)
    print(f'CF_OPT {h} {t} {q:.2f} {f:.6f} {status}',flush=True)
