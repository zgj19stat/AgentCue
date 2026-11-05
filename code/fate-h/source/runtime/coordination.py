"""Public functional work opportunities and bounded LongBench-v7 coordination.

The inventory supplies concrete options, never assigns a worker a role, reads
latent parameters, invents failures, or changes the session budget.
"""
import json
from collections import Counter
import invitations
import pool_coverage
import task_boundaries
from delivery import OPERATIONS
from common import digest


def committed_artifacts(c):
    return [dict(r, payload=json.loads(r['payload']), lineage=json.loads(r['lineage']))
            for r in c.execute("SELECT d.* FROM deliveries d JOIN turns t ON t.id=json_extract(d.payload,'$.turn_id') WHERE t.state IN ('COMMITTED','INVALID') ORDER BY d.rowid")]


def failure_basis(c, artifact):
    """Only recorded unsuccessful checks or explicit review FAIL create repair supply."""
    for result in artifact['payload']['results']:
        if result['type']=='review' and result['data']['verdict']=='FAIL':
            return 'Published exact-version review reports a specific defect'
        check=result['data'].get('check_id')
        if check:
            row=c.execute('SELECT receipt FROM lean_checks WHERE id=?',(check,)).fetchone()
            if row:
                receipt=json.loads(row[0])
                if not receipt.get('system_error') and not (receipt.get('valid') and receipt.get('complete')):
                    return 'Published candidate has an unsuccessful mathematical Lean check '+check
    return None


def review_candidates(b,c,worker=None):
    solved={r[0] for r in c.execute('SELECT task FROM solved')}
    artifacts=committed_artifacts(c)
    reviewed={x['data']['target'] for d in artifacts for x in d['payload']['results'] if x['type']=='review'}
    candidates=[]
    for d in artifacts:
        types=[x['type'] for x in d['payload']['results']]
        if d['task'] in solved or d['id'] in reviewed or not set(types)&{'retrieve','derive','integrate','repair'}:continue
        if worker is not None and worker in d['lineage']:continue
        candidates.append({'task':d['task'],'target':d['id'],'version':d['version'],
            'author':d['worker'],'types':types,'independent_workers':[w for w in range(1,33) if w not in d['lineage']],
            'purpose':'Check the original theorem, assumptions and interface of this exact unfinished contribution; the target content is not exposed here.'})
    return candidates


def worker_experience(b,c,worker):
    selected=[]
    for row in c.execute("SELECT payload FROM events WHERE kind='WORK_SELECTED' ORDER BY id"):
        e=json.loads(row[0])
        if e.get('worker')==worker and e.get('main_function') in OPERATIONS:
            selected.append({k:e.get(k) for k in ('work_id','task','main_function','turn_id','reason')})
    counts=Counter(x['main_function'] for x in selected)
    return {'recent_choices':selected[-6:],'choice_counts':dict(counts),
            'meaning':'Observed choices, not competence, correctness, a fixed role, or a quota.'}


def packet(b,c,worker):
    candidates=review_candidates(b,c,worker)
    ready={k:[] for k in OPERATIONS};unavailable=Counter()
    current=c.execute("SELECT id FROM turns WHERE worker=? AND state='RUNNING'",(worker,)).fetchone()
    for r in b.visible_work(c,worker):
        if r['state']!='OPEN' or c.execute('SELECT 1 FROM solved WHERE task=?',(r['task'],)).fetchone():continue
        reason=invitations.claim_blocker(b,c,r,worker,current[0] if current else None)
        if reason:unavailable[reason]+=1;continue
        scope=invitations.work_spec(c,r['id']);kind=scope.get('main_function')
        if kind in ready:ready[kind].append({'work_id':r['id'],'task':r['task'],'expected_output':scope['expected_output'],'target':r['target']})
    running={r[0] for r in c.execute("SELECT worker FROM turns WHERE state='RUNNING'")}
    return {'coverage_opportunities':pool_coverage.packet(b,c),
        'ready_count_by_function':{k:len(v) for k,v in ready.items()},
        'ready_meaning':'Claimable by you now under the same scope, input, reservation and admission guards as claim. Counts can be zero while your current scope is held.',
        'visible_but_unavailable_reasons':dict(unavailable),
        'ready_examples_by_function':{k:v[:4] for k,v in ready.items()},
        'nonparticipant_review_count':len(candidates),'nonparticipant_review_candidates':candidates[:6],
        'own_experience':worker_experience(b,c,worker),
        'available_colleagues':[w for w in range(1,33) if w not in running and not c.execute("SELECT 1 FROM work WHERE state='CLAIMED' AND owner=?",(w,)).fetchone()],
        'instruction':'Start with the admitted scope. After completing or explicitly declining it, use remaining budget for compatible concrete work. Prefer your practiced main function across suitable theorems. Review unfinished contributions early, alongside proof work. Make one bounded pass to help available colleagues find real gaps, including gaps beyond your own successor. No role quotas, forced review or coordination-only wake.'}


def replenish(b,c,limit=16):
    if not c.execute("SELECT 1 FROM turns WHERE state IN ('COMMITTED','INVALID')").fetchone():return []
    invitations.reconcile(b,c)
    # Peer continuations/offers do not consume host inventory capacity. Each
    # function can retain at most a quarter of that capacity; these are candidate
    # slots, not worker roles, completion quotas or permission to invent work.
    per_function=max(1,limit//len(OPERATIONS))
    pending=Counter()
    for t in c.execute("SELECT * FROM work_tickets WHERE kind='host' AND state='PENDING'"):
        pending[invitations.work_spec(c,t['work_id']).get('main_function')]+=1
    recovered=[]
    for row in c.execute("SELECT * FROM work WHERE state='OPEN'").fetchall():
        if sum(pending.values())>=limit:break
        if not b.meta(c,'invalid_release_'+row['id'],False):continue
        function=invitations.work_spec(c,row['id']).get('main_function')
        if pending[function]>=per_function:continue
        if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(row['id'],)).fetchone():continue
        if invitations.host_offer_possible(b,c,row['id']):
            invitations.host_offer(b,c,row['id']);pending[function]+=1;recovered.append(row['id'])
            b.put(c,'invalid_release_'+row['id'],False)
    if sum(pending.values())>=limit:return recovered
    tasks=b.meta(c,'tasks');solved={r[0] for r in c.execute('SELECT task FROM solved')}
    artifacts=committed_artifacts(c);by_task={t:[] for t in tasks}
    for d in artifacts:by_task[d['task']].append(d)
    active={(r['task'],json.loads(r['spec']).get('main_function')) for r in c.execute("SELECT w.task,s.spec FROM work w JOIN work_specs s ON s.work_id=w.id WHERE w.state IN ('OPEN','CLAIMED')")}
    # Combining functional nodes must not make an independent review reserve a
    # different concrete repair scope on the same theorem.
    active_repairs={r['task'] for r in c.execute("SELECT w.task,s.spec FROM work w JOIN work_specs s ON s.work_id=w.id WHERE w.state IN ('OPEN','CLAIMED') AND w.target IS NULL")
                    if json.loads(r['spec']).get('main_function')=='verify'}
    occupied_reviews={r[0] for r in c.execute("SELECT target FROM work WHERE target IS NOT NULL AND state IN ('OPEN','CLAIMED','DONE')")}
    choices=[]
    for task in tasks:
        if task in solved:continue
        ds=by_task[task];last=ds[-1] if ds else None
        revision=last['id'] if last else 'initial'
        refs=[{'id':last['id'],'version':last['version']}] if last else []
        for function in ('retrieve','derive'):
            if (task,function) in active:continue
            purpose=('Reuse an exact existing Mathlib or team result and make it callable here: instantiate parameters, check assumptions, align types/representations, and implement routine rewrites or interface adapters. Deliver an executable use or evidenced inapplicability. Directly closing the original target by reuse remains retrieve. A genuinely unproved local proposition belongs to derive; a search log alone is insufficient.' if function=='retrieve' else
                     'Construct and prove a missing specific local proposition, reduction, counterexample or logical bridge. Own its proof obligation through Lean implementation even when a verbal argument already exists. State the exact predicate, assumptions, consumer and remaining obligation. Reuse already callable results; ordinary existing-result adaptation belongs to retrieve. A lemma or target check is allowed and does not decide the function.')
            choices.append((task,function,revision,refs,None,purpose))
        assembled={ref['id'] for d in ds if d['payload'].get('main_function')=='integrate' for ref in d['payload'].get('inputs',[])}
        usable=[d for d in ds if d['id'] not in assembled and task_boundaries.ready_component(c,d)]
        if usable and (task,'integrate') not in active:
            anchor=usable[-1]
            choices.append((task,'integrate',anchor['id'],[{'id':anchor['id'],'version':anchor['version']}],None,
                'Assemble already callable exact components toward the original target or a concrete major branch/interface needed immediately downstream. First state that closure endpoint and check that the input assumptions hold. Record an actual lemma/target check and exact input versions. Do not merely formalize a verbal local proof, repeat an available lemma, or wrap an unproved central premise in more helpers: missing local proof is derive, routine reuse/adaptation is retrieve. Decline this offer if no ready assembly exists. Only verified original-target submission earns a solve.'))
        for d in reversed(ds):
            reason=failure_basis(c,d)
            if reason and task_boundaries.repaired_by(b,c,d):continue
            if reason and task not in active_repairs and not invitations.repair_covered(b,c,task,d['id'],offered_only=True):
                choices.append((task,'verify',d['id'],[{'id':d['id'],'version':d['version']}],None,
                    reason+'. Diagnose and repair that concrete failure, preserving the original target.'))
                break
    for candidate in review_candidates(b,c):
        if candidate['target'] in occupied_reviews:continue
        choices.append((candidate['task'],'verify',candidate['target'],[],candidate['target'],
            'Independently check this exact unfinished contribution against the original theorem: unsupported assumptions, whether its predicate is already available, precise remaining closure obligations, interfaces, logical gaps or failure diagnosis. Read theorem and lock review plan before reading target content.'))
    # Like LongBench v7, diversify offered functional gaps, not worker roles or
    # accepted output counts. The same public rule applies to all three arms.
    counts=Counter(pending)
    coverage=pool_coverage.inspect(b,c)
    made=list(recovered)
    while choices and sum(counts.values())<limit:
        choices.sort(key=lambda x:(pool_coverage.priority(coverage,x[0]),counts[x[1]],
                                  OPERATIONS.index(x[1]),coverage['task_order'][x[0]],x[2]))
        task,function,revision,refs,target,purpose=choices.pop(0)
        if counts[function]>=per_function:continue
        subkind=('review' if target else 'repair') if function=='verify' else function
        key='functional-inventory:'+task+':'+function+':'+subkind+':'+revision
        if b.meta(c,key):continue
        wid='HOST-'+task+'-'+function+'-'+digest(key)[:16]
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(task,)).fetchone()
        kind=('repair-'+revision if subkind=='repair' else 'functional-'+subkind)
        spec={'scope_key':key,'main_function':function,'expected_output':purpose,'interfaces':'Exact theorem and versioned mathematical contribution',
            'inputs':refs,'parent_work':None,'inventory_kind':kind,'candidate_delivery':candidate[0] if candidate else None,
            'basis':[revision] if revision!='initial' else [],'origin':'host_public_inventory','uses_fitted_parameters':False,
            'anchor_delivery':None if revision=='initial' else revision}
        spec['coverage_priority']=list(pool_coverage.priority(coverage,task))
        spec['coverage_pressure_at_offer']=coverage['coverage_pressure']
        if target:spec['review_binding']='component'
        c.execute('SAVEPOINT inventory_candidate')
        try:
            c.execute("INSERT INTO work VALUES(?,?,?,?,'OPEN',NULL,NULL,NULL,NULL,?)",(wid,task,purpose,purpose,target))
            c.execute('INSERT INTO work_specs VALUES(?,?)',(wid,json.dumps(spec)))
            if not invitations.host_offer_possible(b,c,wid):
                c.execute('ROLLBACK TO inventory_candidate');c.execute('RELEASE inventory_candidate')
                continue
            invitations.host_offer(b,c,wid)
        except BaseException:
            c.execute('ROLLBACK TO inventory_candidate');c.execute('RELEASE inventory_candidate')
            raise  # Unexpected faults still halt; no blanket exception hiding.
        c.execute('RELEASE inventory_candidate')
        b.put(c,key,True);counts[function]+=1;made.append(wid)
        b.event(c,'HOST_PUBLIC_INVENTORY',{'work_id':wid,'task':task,'kind':kind,'main_function':function,
            'origin':'host_public_inventory','anchor_delivery':spec['anchor_delivery'],'target':target,
            'coverage_priority':spec['coverage_priority'],'coverage_pressure':coverage['coverage_pressure']})
    return made
