"""Cumulative A/B from accepted DELIVERIES, each work/type and work/author once."""
import json
import sqlite3
import numpy as np
from delivery import OPERATIONS,RULE_VERSION

def reconstruct(path,cutoff=None):
    A=np.zeros((32,32),dtype=int);B=np.zeros((32,len(OPERATIONS)),dtype=int);ledger=[];seen_b=set();seen_a=set()
    with sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True) as c:
        cutoff=c.execute('SELECT COALESCE(MAX(id),0) FROM events').fetchone()[0] if cutoff is None else cutoff
        for eid,payload in c.execute("SELECT id,payload FROM events WHERE kind='DELIVERY' AND id<=? ORDER BY id",(cutoff,)):
            v=json.loads(payload)
            if v['rule_version']!=RULE_VERSION:raise ValueError('Unknown delivery rule version')
            i=v['worker']-1;work=v['work_id'];bs=[];aa=[]
            if not 0<=i<32:raise ValueError('Invalid worker')
            for op in v['types']:
                j=OPERATIONS.index(op);key=(work,i,j)
                if key not in seen_b:B[i,j]+=1;seen_b.add(key);bs.append(j)
            for author in v['input_authors']:
                k=author-1
                if k==i:continue
                if not 0<=k<32:raise ValueError('Invalid author')
                pair=tuple(sorted((i,k)));key=(work,pair)
                if key not in seen_a:A[i,k]+=1;A[k,i]+=1;seen_a.add(key);aa.append([i+1,k+1])
            ledger.append({'event_id':eid,'work_id':work,'worker':i+1,'B_types_added':[OPERATIONS[j] for j in bs],'A_pairs_added':aa})
    ids=np.arange(1,33);js=np.arange(len(OPERATIONS))
    return {'A':A,'B':B,'worker_ids':ids,'type_indices':js,'ledger':ledger,'cutoff_event_id':cutoff}
