from delivery import PATCH_TYPES, review_identity
"""Pro-only coding adaptation of LongBench v7. Structural evidence, not a judge."""
import json
from common import digest
VERSION='deepswe_pro_review_v7'
SCHEMA='''
CREATE TABLE IF NOT EXISTS pro_review_records(kind TEXT,work_id TEXT,worker INTEGER,payload TEXT,PRIMARY KEY(kind,work_id,worker));
CREATE TABLE IF NOT EXISTS pro_review_evidence(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,work_id TEXT,worker INTEGER,turn_id TEXT,kind TEXT,payload TEXT);
'''

def enabled(b,c):return b.meta(c,'arm')=='pro'
def text(v):return isinstance(v,str) and bool(v.strip())
def get(c,kind,wid,w):
    row=c.execute('SELECT payload FROM pro_review_records WHERE kind=? AND work_id=? AND worker=?',(kind,wid,w)).fetchone()
    if not row:return None
    value=json.loads(row[0]);verify(value);return value

def verify(value):
    if value.get('sha256')!=digest({k:v for k,v in value.items() if k!='sha256'}):raise ValueError('PRO_REVIEW_HASH_MISMATCH')

def save(c,kind,wid,w,value):
    value=dict(value,sha256=digest(value))
    c.execute('INSERT INTO pro_review_records VALUES(?,?,?,?)',(kind,wid,w,json.dumps(value)))
    return value

def evidence(c,ref,wid,w):
    row=c.execute('SELECT * FROM pro_review_evidence WHERE id=? AND work_id=? AND worker=?',(ref,wid,w)).fetchone()
    if not row:raise ValueError('PRO_REVIEW_EVIDENCE_NAMESPACE')
    data=json.loads(row['payload']);verify(data)
    if row['id']!='E-'+data['sha256']:raise ValueError('PRO_REVIEW_EVIDENCE_HASH')
    if row['seq']!=data['sequence'] or any(row[k]!=data[k] for k in ('kind','work_id','worker','turn_id')):raise ValueError('PRO_REVIEW_EVIDENCE_BINDING')
    return dict(row,data=data)

def capture(b,tid,p,kind,result):
    """Called only by the host gateway after a real sandbox operation returned."""
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE');turn=b.turn(c,tid);w=turn['worker']
        if not enabled(b,c):return result
        work=b.own_work(c,w,p['work_id'],p['lease'])
        if not work['target']:return result
        target=b.published(c,work['target'])
        value={'protocol':VERSION,'work_id':work['id'],'worker':w,'turn_id':tid,'kind':kind,
               'sequence':c.execute('SELECT COALESCE(MAX(seq),0)+1 FROM pro_review_evidence').fetchone()[0],
               'request':p,'result':result,'target':target['id'],'version':target['version']}
        value['sha256']=digest(value);ref='E-'+value['sha256']
        c.execute('INSERT INTO pro_review_evidence(id,work_id,worker,turn_id,kind,payload) VALUES(?,?,?,?,?,?)',(ref,work['id'],w,tid,kind,json.dumps(value)))
        return dict(result,review_evidence_id=ref)

def precommit(b,c,tid,work,w,p,original):
    if not enabled(b,c):return None
    old=get(c,'precommit',work['id'],w)
    keys=('confidence','scope_constraints','verification_questions','source_receipts')
    value={k:p.get(k) for k in keys}
    if old:
        if any(old[k]!=value[k] for k in keys):raise ValueError('PRO_REVIEW_PRECOMMIT_IMMUTABLE')
        return old
    if value['confidence'] not in ('low','medium','high'):raise ValueError('PRO_REVIEW_CONFIDENCE_REQUIRED')
    for k,maximum in [('scope_constraints',4),('verification_questions',3),('source_receipts',8)]:
        xs=value[k]
        if not isinstance(xs,list) or not 1<=len(xs)<=maximum or not all(text(x) for x in xs) or len(set(xs))!=len(xs):raise ValueError('PRO_REVIEW_PRECOMMIT_FIELDS:'+k)
    has_code=False
    for ref in value['source_receipts']:
        e=evidence(c,ref,work['id'],w)
        if e['kind']!='source' or e['data']['result']['exit_code']!=0:raise ValueError('PRO_REVIEW_BASE_SOURCE_REQUIRED')
        has_code |= e['data']['request']['path']!='@task_instruction'
    if not has_code:raise ValueError('PRO_REVIEW_BASE_CODE_REQUIRED')
    value.update(protocol=VERSION,work_id=work['id'],worker=w,target=work['target'],original_precommit_sha256=digest(original),
                 prior_target_exposure=bool(c.execute('SELECT 1 FROM reads WHERE worker=? AND delivery=?',(w,work['target'])).fetchone()))
    return save(c,'precommit',work['id'],w,value)

def expose(b,c,tid,target):
    if not enabled(b,c):return None
    w=b.turn(c,tid)['worker'];work=c.execute("SELECT * FROM work WHERE owner=? AND state='CLAIMED' AND target=?",(w,target['id'])).fetchone()
    if not work:return None
    pc=get(c,'precommit',work['id'],w)
    if not pc:raise ValueError('PRO_REVIEW_PRECOMMIT_BEFORE_TARGET')
    old=get(c,'plan',work['id'],w)
    if old:return old
    identity=review_identity(b,c,target)
    implementation=next((r['data'] for r in target['payload']['results'] if r['type'] in PATCH_TYPES),{})
    issues=[{'id':'scope:'+str(i),'question':x} for i,x in enumerate(pc['scope_constraints'])]
    issues += [{'id':'question:'+str(i),'question':x} for i,x in enumerate(pc['verification_questions'])]
    if implementation.get('confidence') not in ('medium','high'):
        issues.append({'id':'author_confidence','question':'Check the evidence gap behind low or missing author confidence; absence or disclosure is not a defect or a resolution.'})
    for i,x in enumerate(implementation.get('known_limitations',[])):
        issues.append({'id':'limitation:'+str(i),'question':str(x)})
    value={'protocol':VERSION,'work_id':work['id'],'worker':w,'task':work['task'],'target':target['id'],
           'version':target['version'],**identity,
           'precommit_sha256':pc['sha256'],'issues':issues,
           'evidence_boundary':c.execute('SELECT COALESCE(MAX(seq),0) FROM pro_review_evidence').fetchone()[0]}
    return save(c,'plan',work['id'],w,value)

def quotes(c,plan,values):
    if not isinstance(values,list):raise ValueError('PRO_REVIEW_QUOTES_REQUIRED')
    out=[]
    for v in values:
        if not isinstance(v,dict) or set(v)!={'evidence_id','quote'} or not text(v['quote']):raise ValueError('PRO_REVIEW_LITERAL_QUOTE_REQUIRED')
        e=evidence(c,v['evidence_id'],plan['work_id'],plan['worker'])
        if e['kind']!='source' or e['seq']<=plan['evidence_boundary'] or e['data']['result']['exit_code']!=0:raise ValueError('PRO_REVIEW_POST_TARGET_BASE_SOURCE_REQUIRED')
        if v['quote'] not in e['data']['result']['output']:raise ValueError('PRO_REVIEW_NONLITERAL_QUOTE')
        out.append(e)
    return out

def executions(c,plan,refs):
    if not isinstance(refs,list) or len(set(refs))!=len(refs):raise ValueError('PRO_REVIEW_EXECUTION_LIST')
    out=[]
    for ref in refs:
        e=evidence(c,ref,plan['work_id'],plan['worker'])
        if e['kind']!='execution' or e['seq']<=plan['evidence_boundary']:raise ValueError('PRO_REVIEW_POST_TARGET_EXECUTION_REQUIRED')
        if plan.get('review_subject','patch')=='patch':
            apply=c.execute("SELECT payload FROM pro_review_evidence WHERE work_id=? AND worker=? AND kind='apply' AND seq>? AND seq<? ORDER BY seq DESC LIMIT 1",(plan['work_id'],plan['worker'],plan['evidence_boundary'],e['seq'])).fetchone()
            if not apply or json.loads(apply[0])['result']['exit_code']!=0:raise ValueError('PRO_REVIEW_APPLY_EXACT_TARGET_BEFORE_TEST')
        out.append(e)
    return out

def record(b,c,tid,p):
    if not enabled(b,c):raise ValueError('PRO_REVIEW_DISABLED')
    w=b.turn(c,tid)['worker'];work=b.own_work(c,w,p['work_id'],p['lease'])
    plan=get(c,'plan',work['id'],w)
    if not plan or p.get('plan_sha256')!=plan['sha256']:raise ValueError('PRO_REVIEW_EXACT_PLAN_REQUIRED')
    checks=p.get('checks')
    if not isinstance(checks,list) or not all(isinstance(x,dict) for x in checks):raise ValueError('PRO_REVIEW_CHECKS_REQUIRED')
    ids=[x.get('issue_id') for x in checks]
    if not all(text(x) for x in ids) or len(ids)!=len(set(ids)) or set(ids)!={x['id'] for x in plan['issues']}:raise ValueError('PRO_REVIEW_COMPLETE_COVERAGE_REQUIRED')
    old=get(c,'receipt',work['id'],w)
    if old:
        if old['checks']==checks:return old
        raise ValueError('PRO_REVIEW_RECEIPT_IMMUTABLE')
    return save(c,'receipt',work['id'],w,checked_receipt(c,work,w,plan,checks))

def checked_receipt(c,work,w,plan,checks):
    ids=[x.get('issue_id') for x in checks]
    if len(ids)!=len(set(ids)) or set(ids)!={x['id'] for x in plan['issues']}:raise ValueError('PRO_REVIEW_COMPLETE_COVERAGE_REQUIRED')
    pc=get(c,'precommit',work['id'],w);successful_test=False;defect_evidence=False
    for item in checks:
        if item.get('status') not in ('resolved','unresolved','contradicted') or not all(text(item.get(k)) for k in ('tested_predicate','check_performed','finding','contract_implication')):raise ValueError('PRO_REVIEW_CHECK_FIELDS')
        src=quotes(c,plan,item.get('source_quotes',[]));runs=executions(c,plan,item.get('execution_receipts',[]))
        successful_test |= any(e['data']['result']['exit_code']==0 for e in runs)
        if item['status']=='resolved':
            if not src:raise ValueError('PRO_REVIEW_RESOLUTION_NEEDS_SOURCE')
            basis=item.get('resolution_basis')
            if basis not in ('source_comparison','source_contradiction','scope_mapping_correction','calculation_correction','test_reproduction') or not text(item.get('alternative_ruled_out')):raise ValueError('PRO_REVIEW_RESOLUTION_BASIS')
            if basis=='test_reproduction' and not runs:raise ValueError('PRO_REVIEW_TEST_RECEIPT_REQUIRED')
            if basis in ('scope_mapping_correction','calculation_correction'):
                if not text(item.get('precommit_error')):raise ValueError('PRO_REVIEW_CONTRACT_REVISION_REASON')
                if basis=='calculation_correction' and not text(item.get('calculation')):raise ValueError('PRO_REVIEW_REPRODUCIBLE_CALCULATION')
                if pc['confidence']=='high':
                    anchors={evidence(c,x,work['id'],w)['data']['request']['path'] for x in pc['source_receipts']}
                    if not anchors.intersection(e['data']['request']['path'] for e in src):raise ValueError('PRO_REVIEW_HIGH_CONFIDENCE_ANCHOR')
            if item.get('contract_changed') and basis not in ('scope_mapping_correction','calculation_correction'):raise ValueError('PRO_REVIEW_CONTRACT_CHANGE_NEEDS_CORRECTION')
        if item['status']=='contradicted':
            if not (src or runs):raise ValueError('PRO_REVIEW_DEFECT_EVIDENCE_REQUIRED')
            defect_evidence=True
    identity={k:plan[k] for k in ('review_subject','patch_sha256','artifact_sha256','base_commit') if k in plan}
    value={'protocol':VERSION,'work_id':work['id'],'worker':w,'target':plan['target'],'version':plan['version'],
           **identity,'precommit_sha256':pc['sha256'],
           'plan_sha256':plan['sha256'],'checks':checks,'all_resolved':all(x['status']=='resolved' for x in checks),
           'successful_test_recorded':successful_test,'defect_evidence_recorded':defect_evidence,
           'semantic_resolution_verified':False,'test_adequacy_verified':False}
    return value

def validate_finish(b,c,work,w,data):
    if not enabled(b,c):return
    receipt=get(c,'receipt',work['id'],w);plan=get(c,'plan',work['id'],w);pc=get(c,'precommit',work['id'],w)
    if not receipt or not plan or not pc or data.get('confidence_check_sha256')!=receipt['sha256']:raise ValueError('PRO_REVIEW_RECEIPT_REQUIRED')
    original=c.execute('SELECT payload FROM precommits WHERE work_id=? AND worker=?',(work['id'],w)).fetchone()
    if not original or digest(json.loads(original[0]))!=pc['original_precommit_sha256'] or plan['precommit_sha256']!=pc['sha256']:raise ValueError('PRO_REVIEW_ORIGINAL_PRECOMMIT_BINDING')
    rebuilt=checked_receipt(c,work,w,plan,receipt['checks'])
    if digest(rebuilt)!=receipt['sha256']:raise ValueError('PRO_REVIEW_RECEIPT_CONTENT_MISMATCH')
    identity_keys=('target','version','base_commit','artifact_sha256' if plan.get('review_subject')=='artifact' else 'patch_sha256')
    if any(receipt[k]!=data.get(k) for k in identity_keys) or data.get('review_subject','patch')!=plan.get('review_subject','patch') or receipt['plan_sha256']!=plan['sha256'] or receipt['precommit_sha256']!=pc['sha256']:raise ValueError('PRO_REVIEW_EXACT_BINDING')
    if data['verdict']=='PASS' and not (receipt['all_resolved'] and (receipt['successful_test_recorded'] or plan.get('review_subject')=='artifact')):raise ValueError('PRO_REVIEW_UNRESOLVED_OR_UNTESTED_NO_PASS')
    if data['verdict']=='FAIL' and not receipt['defect_evidence_recorded']:raise ValueError('PRO_REVIEW_FAIL_NEEDS_DEFECT')
    data['confidence_check_audit']=receipt

def audit(b):
    with b.connect() as c:
        count=0
        for row in c.execute('SELECT * FROM pro_review_records'):get(c,row['kind'],row['work_id'],row['worker'])
        for row in c.execute('SELECT * FROM pro_review_evidence'):evidence(c,row['id'],row['work_id'],row['worker'])
        for row in c.execute('SELECT * FROM deliveries'):
            for result in json.loads(row['payload'])['results']:
                if result['type']!='review' or not b.meta(c,'pro_review_turn_'+json.loads(row['payload'])['turn_id'],False):continue
                work=c.execute('SELECT * FROM work WHERE id=?',(row['work_id'],)).fetchone()
                data=result['data'];saved=data.get('confidence_check_audit');validate_finish(b,c,work,row['worker'],data)
                if saved!=data.get('confidence_check_audit'):raise ValueError('PRO_REVIEW_PUBLISHED_AUDIT_MISMATCH')
                count+=1
        return {'state':'PASS_PRO_REVIEW_AUDIT','review_count':count,'semantic_resolution_verified':False,'external_model_requests':0}
