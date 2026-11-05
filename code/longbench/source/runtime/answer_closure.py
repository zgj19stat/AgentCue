"""Public, bounded blocker state and answer completeness. Never reads private labels.
Structural checks do not establish truth, novelty, or calibrated confidence.
"""
import json
from invitations import digest

SCHEMA='''CREATE TABLE IF NOT EXISTS resolution_checks(
 question TEXT, basis TEXT, task TEXT UNIQUE, detail TEXT,
 PRIMARY KEY(question,basis));'''
ANOMALIES={'missing_material','option_ambiguity','option_source_conflict','scope_ambiguity','other'}

def enabled(c):
    r=c.execute("SELECT value FROM meta WHERE key='answer_closure'").fetchone()
    return bool(r and json.loads(r[0]))

def state(c,q):
    f=c.execute('SELECT attempt_id,version FROM finals WHERE question=?',(q,)).fetchone()
    blockers=[]
    for a in c.execute("SELECT a.id,a.version,a.artifact FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE t.question=? AND a.state='PUBLISHED' ORDER BY a.finished,a.id",(q,)):
        v=json.loads(a['artifact']).get('resolution',{})
        if v.get('status')=='blocked':blockers.append({'attempt_id':a['id'],'version':a['version'],**v})
    revision=digest({'final':list(f) if f else None,'blockers':[(x['attempt_id'],x['version']) for x in blockers]})
    return {'revision':revision,'final':dict(f) if f else None,'blockers':blockers,
            'rule':'First-answer tasks must select A/B/C/D, with explicit uncertainty. A blocker is not an answer. One diagnostic per exact public evidence basis; no renamed retries.'}

def evidence_basis(c,q,additional=None):
    # Canonical source coverage, not artifact/task/worker identity. Reposting an
    # inference, a blocker, or the same quotations cannot replenish diagnostics.
    records=set();artifacts=[]
    for a in c.execute("SELECT a.artifact FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE t.question=? AND a.state='PUBLISHED'",(q,)):
        artifacts.append(json.loads(a['artifact']))
    if additional is not None:artifacts.append(additional)
    for art in artifacts:
        for v in art.get('source_quotes',[]):
            records.add(('quote',v['chunk'],' '.join(v['quote'].split())))
        for v in art.get('search_records',[]):
            records.add(('search',v['question'],v['pattern']))
    return digest(sorted(records))

def text(v,label):
    if not isinstance(v,str) or not v.strip():raise ValueError('RESOLUTION_REQUIRED:'+label)

def prepare(board,c,p):
    if not enabled(c):return {}
    q=p['question'];s=state(c,q);fn=p['operation'];check=p.get('resolution_check')
    extra={'resolution_revision':s['revision']}
    if s['blockers'] and fn in ('compare','inference') and p.get('purpose')!='first_answer':
        if not isinstance(check,dict) or set(check)!={'kind','objective','change_condition'}:raise ValueError('BLOCKER_REQUIRES_SPECIFIC_DIAGNOSTIC_OR_FINAL_CHOICE')
        if check['kind'] not in ('source_check','alternative_interpretation'):raise ValueError('RESOLUTION_CHECK_KIND')
        for k in ('objective','change_condition'):text(check[k],k)
        basis=evidence_basis(c,q)
        if c.execute('SELECT 1 FROM resolution_checks WHERE question=? AND basis=?',(q,basis)).fetchone():raise ValueError('UNCHANGED_BLOCKER_DIAGNOSTIC_ALREADY_USED_SELECT_BEST_OPTION')
        extra.update(resolution_check=check,resolution_basis=basis)
    return extra

def register(c,q,task,spec):
    if spec.get('resolution_basis'):
        if evidence_basis(c,q)!=spec['resolution_basis']:raise ValueError('RESOLUTION_EVIDENCE_CHANGED_REASSESS_CHECK')
        if c.execute('SELECT 1 FROM resolution_checks WHERE question=? AND basis=?',(q,spec['resolution_basis'])).fetchone():raise ValueError('UNCHANGED_BLOCKER_DIAGNOSTIC_ALREADY_USED_SELECT_BEST_OPTION')
        c.execute('INSERT INTO resolution_checks VALUES(?,?,?,?)',(q,spec['resolution_basis'],task,json.dumps(spec['resolution_check'])))

def stale(c,t):
    if not enabled(c):return False
    spec=json.loads(t['specification'])
    # Source collection remains useful across answer changes; interpretation tasks
    # must explicitly reassess the current answer/blocker, even if inputs exist.
    return t['operation'] in ('compare','inference') and spec.get('resolution_revision') is not None and spec['resolution_revision']!=state(c,t['question'])['revision']

def validate(board,c,t,art,classification):
    if not enabled(c):return
    spec=json.loads(t['specification'])
    if stale(c,t):raise ValueError('RESOLUTION_STATE_CHANGED_REFRESH_AND_REASSESS_TASK')
    choice=art.get('final_choice')
    if spec.get('purpose')=='first_answer' and not choice:raise ValueError('FIRST_ANSWER_REQUIRES_BEST_SUPPORTED_CHOICE_WITH_UNCERTAINTY')
    if choice:
        a=art.get('answer_assessment')
        keys={'confidence','material_anomalies','option_assessments','selection_reason','tie_break'}
        if not isinstance(a,dict) or set(a)!=keys:raise ValueError('ANSWER_ASSESSMENT_FIELDS')
        if a['confidence'] not in ('low','medium','high'):raise ValueError('ANSWER_CONFIDENCE')
        if not isinstance(a['material_anomalies'],list) or any(not isinstance(x,str) or x not in ANOMALIES for x in a['material_anomalies']):raise ValueError('ANSWER_MATERIAL_ANOMALIES')
        if a['material_anomalies'] and a['confidence']!='low':raise ValueError('MATERIAL_ANOMALY_REQUIRES_LOW_CONFIDENCE')
        opts=a['option_assessments']
        if not isinstance(opts,dict) or set(opts)!=set('ABCD'):raise ValueError('ASSESS_ALL_FOUR_OPTIONS')
        for label,item in opts.items():
            if not isinstance(item,dict) or set(item)!={'support','reason'} or item['support'] not in ('supported','contradicted','unsupported','mixed'):raise ValueError('OPTION_ASSESSMENT_FORMAT')
            text(item['reason'],label)
        text(a['selection_reason'],'selection_reason')
        if a['tie_break'] not in ('not_needed','option_order_after_evidence_tie'):raise ValueError('ANSWER_TIE_BREAK')
        if a['tie_break']!='not_needed' and a['confidence']!='low':raise ValueError('TIE_REQUIRES_LOW_CONFIDENCE')
    if choice and 'resolution' in art:raise ValueError('ANSWER_USES_ASSESSMENT_NOT_NONANSWER_RESOLUTION')
    if 'resolution' in art or (not choice and 'inference' in classification['types']):
        r=art.get('resolution')
        if not isinstance(r,dict) or r.get('status') not in ('partial','blocked'):raise ValueError('NONANSWER_INFERENCE_REQUIRES_RESOLUTION_STATUS')
        text(r.get('remaining_work'),'remaining_work')
        if r['status']=='blocked':
            if not isinstance(r.get('kind'),str) or r['kind'] not in ANOMALIES:raise ValueError('BLOCKER_KIND')
            for k in ('predicate','checks_performed','change_condition'):text(r.get(k),k)
            # One unresolved blocker publication for the same evidence basis.
            basis=evidence_basis(c,t['question'],additional=art)
            for old in state(c,t['question'])['blockers']:
                if old.get('basis')==basis:raise ValueError('REPEATED_BLOCKER_SELECT_BEST_OPTION')
            r['basis']=basis

def auto_designate(board,c,t,a,art):
    # Explicit worker final_choice + assessment are the submission instruction.
    # Atomic publication and designation avoid losing the final action at budget end.
    if not enabled(c) or not art.get('final_choice'):return False
    old=c.execute('SELECT * FROM finals WHERE question=?',(t['question'],)).fetchone()
    spec=json.loads(t['specification'])
    if old and (spec.get('purpose')!='correction' or not spec.get('follow_up_reason')):raise ValueError('REPLACEMENT_REQUIRES_CORRECTIVE_TASK')
    c.execute('INSERT OR REPLACE INTO finals VALUES(?,?,?,?,?)',(t['question'],a['id'],a['version'],board.w,board.now(c)))
    board.event(c,'DESIGNATE_FINAL',{'worker':board.w,'question':t['question'],'attempt_id':a['id'],'version':a['version'],'submission_mode':'worker_choice_atomic_finish','answer_assessment':art['answer_assessment']})
    board.retire_first_answers(c,t['question']);board.retire_obsolete_reviews(c,t['question'])
    return True

def audit(c,expected=None):
    rows=list(c.execute('SELECT f.question,a.artifact FROM finals f JOIN attempts a ON a.id=f.attempt_id'))
    if expected is not None:assert len(rows)==expected,'ANSWER_COVERAGE_INCOMPLETE'
    for r in rows:
        art=json.loads(r['artifact']);assert art.get('final_choice') in 'ABCD' and len(art['final_choice'])==1
        assert 'answer_assessment' in art,'MISSING_ANSWER_ASSESSMENT'
    return {'blocked_questions':c.execute("SELECT COUNT(DISTINCT t.question) FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.state='PUBLISHED' AND json_extract(a.artifact,'$.resolution.status')='blocked'").fetchone()[0],
            'per_question':[{'question':r['question'],'choice':json.loads(r['artifact'])['final_choice'],'assessment':json.loads(r['artifact'])['answer_assessment']} for r in rows],
            'submitted':len(rows),'low_confidence':sum(json.loads(r['artifact'])['answer_assessment']['confidence']=='low' for r in rows),
            'material_anomalies':sum(bool(json.loads(r['artifact'])['answer_assessment']['material_anomalies']) for r in rows),
            'bounded_diagnostics':c.execute('SELECT COUNT(*) FROM resolution_checks').fetchone()[0],
            'scoring_unchanged':True,'semantic_support_verified':False}
