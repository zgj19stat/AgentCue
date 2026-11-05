"""LongBench v6 estimator, unchanged objective; fixed 32 x 4 coding counts."""
import json
import sqlite3
import numpy as np
from checkpoint_estimator import fit_counts, FIXED_WORKER_IDS, FIXED_TYPE_KEYS
from delivery import RULE_VERSION


def reconstruct(path):
    A=np.zeros((32,32),dtype=int);B=np.zeros((32,len(FIXED_TYPE_KEYS)),dtype=int);sa=set();sb=set();ledger=[]
    with sqlite3.connect(path) as c:
        cutoff=c.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0]
        for eid,raw in c.execute("SELECT id,payload FROM events WHERE kind='DELIVERY' ORDER BY id"):
            v=json.loads(raw)
            if v['rule_version']!=RULE_VERSION:raise ValueError('Classification version mismatch')
            i=v['worker']-1
            if not 0<=i<32:raise ValueError('Invalid delivery worker')
            for op in v['types']:
                j=FIXED_TYPE_KEYS.index(op);key=(v['work_id'],i,j)
                if key not in sb:B[i,j]+=1;sb.add(key)
            for peer in v['input_authors']:
                k=peer-1
                if not 0<=k<32:raise ValueError('Invalid input author')
                if i==k:continue
                key=(v['work_id'],tuple(sorted((i,k))))
                if key not in sa:A[i,k]+=1;A[k,i]+=1;sa.add(key)
            ledger.append(eid)
    return A,B,cutoff,ledger


def fit_snapshot(path,cfg,completed,previous=None):
    A,B,cutoff,ledger=reconstruct(path)
    m=fit_counts(A,B,FIXED_WORKER_IDS,FIXED_TYPE_KEYS,completed,previous=previous,
        first_checkpoint=64,max_iter=cfg['pgd_iterations'],gradient_tolerance=cfg['gradient_tolerance'])
    m.update(version='joint-c%d'%completed,cutoff_event_id=cutoff,record_scope='cumulative',
        current_coverage={'workers':32,'types':len(FIXED_TYPE_KEYS)},worker_support=[{'worker':i+1,'type_counts':B[i].tolist(),'cooperation_count':int(A[i].sum())} for i in range(32)])
    return {'model':m,'observations':{'A':A.tolist(),'B':B.tolist(),'delivery_events':ledger}}


def public_model(fit):
    m=fit['model']
    keys=('version','kind','completed_calls','worker_ids','type_keys','dimension','alpha','beta','gamma','Z','W','current_coverage','worker_support','cutoff_event_id','record_scope','meaning')
    return {k:m[k] for k in keys}
