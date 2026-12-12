"""Operating-state checks shared by inference and read-only statistics."""
import numpy as np
import pandas as pd

STATE_COLUMNS=('io029','io007','io008','io009')

def states(df):
    v=df[list(STATE_COLUMNS)].apply(pd.to_numeric,errors='coerce').to_numpy(float)
    stopped=(v[:,0]<25)|(v[:,1:]==0).any(axis=1)
    running=np.isfinite(v).all(axis=1)&(v[:,0]>=25)&(v[:,1:]>0).all(axis=1)
    return np.where(stopped,'stopped',np.where(running,'running','unknown'))

def history_ok(df,anchors):
    times=df.input_time.to_numpy(dtype='datetime64[ns]')
    bad=np.r_[0,np.cumsum(states(df)!='running')]
    left=np.searchsorted(times,anchors-np.timedelta64(65,'m'),side='right')
    right=np.searchsorted(times,anchors,side='right')
    return (bad[right]-bad[left])==0

def future_states(df,anchors):
    times=df.input_time.to_numpy(dtype='datetime64[ns]'); state=states(df)
    target=anchors+np.timedelta64(60,'m'); i=np.searchsorted(times,target)
    if not len(times):return np.full(len(anchors),'unknown',dtype=object)
    l=np.clip(i-1,0,len(times)-1); r=np.clip(i,0,len(times)-1)
    j=np.where(abs(times[l]-target)<=abs(times[r]-target),l,r)
    matched=abs(times[j]-target)<=np.timedelta64(5,'s')
    start=np.searchsorted(times,anchors,side='left'); end=np.searchsorted(times,np.maximum(target,times[j]),side='right')
    stop=np.r_[0,np.cumsum(state=='stopped')]; unknown=np.r_[0,np.cumsum(state=='unknown')]
    # A known stop anywhere in the forecast interval is a stop transition.
    return np.where((stop[end]-stop[start])>0,'stop_transition',np.where(matched&(state[j]=='running')&((unknown[end]-unknown[start])==0),'running_observed','unknown'))
