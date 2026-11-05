"""Durable session failure accounting; ordinary cyberPolicy does not blacklist tasks.

Legacy explicit review/quarantine helpers remain for compatibility tests. The
prepared controller uses atomic SESSION_FAILED closure, without those helpers.
"""
import json
import technical_failure
import time
from pathlib import Path
from common import digest, sha

SCHEMA = '''CREATE TABLE IF NOT EXISTS policy_incidents(
 id TEXT PRIMARY KEY, worker INTEGER, state TEXT, evidence TEXT, evidence_sha256 TEXT,
 decision TEXT, recovery_ticket TEXT, recovery_turn TEXT);
 CREATE TABLE IF NOT EXISTS policy_decisions(id TEXT PRIMARY KEY, payload TEXT);'''
INFLIGHT = {'RESERVED','DISPATCHING','RUNNING'}
CLOSED = {'RESOLVED','RETIRED','SUPERSEDED','QUARANTINED_TERMINAL','SESSION_FAILED'}
SCHEMA += technical_failure.SCHEMA
FAILED_STATES = {'POLICY_BLOCKED','POLICY_FAILED'}

def is_policy_failure(record):
    return record.get('failure_kind')=='cyberPolicy' or record['state'] in FAILED_STATES

def counts(records):
    return {'effective_sessions':sum(r['state']=='COMMITTED' for r in records),
            'reserved_or_running':sum(r['state'] in INFLIGHT for r in records),
            'policy_refusals':sum(is_policy_failure(r) for r in records),
            'technical_failures':sum(r['state']=='TECHNICAL_FAILED' and not is_policy_failure(r) for r in records),
            'policy_preservation_failures':sum(r['state']=='TECHNICAL_FAILED' and is_policy_failure(r) for r in records),
            'attempt_records':len(records),
            'native_turn_attempts':sum(bool(r.get('native_turn_id')) for r in records)}

def occupied(records):
    v=counts(records);return v['effective_sessions']+v['reserved_or_running']

def require_budget(records,target):
    value=occupied(records)
    if value>target:raise RuntimeError('EFFECTIVE_SESSION_RESERVATION_CAP_EXCEEDED')
    return target-value

def reviewed_work(c,wid):
    # Keep the original failed issuer immutable. Only this exact recovered scope
    # acquires public handoff eligibility after its reviewed attempt commits.
    return bool(c.execute("""SELECT 1 FROM policy_incidents p JOIN work_tickets t
      ON t.id=p.recovery_ticket JOIN turns r ON r.id=p.recovery_turn
      WHERE t.work_id=? AND p.state='RESOLVED' AND r.state='COMMITTED'""",(wid,)).fetchone())

def continuation_allowed(c,tid,wid,w):
    return bool(c.execute("""SELECT 1 FROM policy_incidents p JOIN work_tickets t
      ON t.id=p.recovery_ticket WHERE p.state='RESUME_QUEUED' AND p.recovery_turn=?
      AND p.worker=? AND t.work_id=? AND t.state='ACTIVE'""",(tid,w,wid)).fetchone())

def settled_records(records):
    return all(r['state']=='COMMITTED' or (r['state'] in FAILED_STATES and r.get('policy_disposition') in CLOSED) or technical_failure.settled_record(r) for r in records)

def incidents(c):
    return [dict(r) for r in c.execute('SELECT * FROM policy_incidents ORDER BY rowid')]

def pending_review(c):
    return any(r['state']=='PENDING_REVIEW' for r in incidents(c))

def blocked_worker(c,w):
    return any(r['worker']==w and r['state'] not in ('RESOLVED','SUPERSEDED','SESSION_FAILED') for r in incidents(c))

def failed_scope(c,wid):
    """An admitted failed scope stays terminal even if a legacy row says OPEN.

    This is exact work identity, never a task or worker prohibition.
    """
    return technical_failure.failed_scope(c,wid) or any(wid in json.loads(r['evidence']).get('work_ids',[])
               for r in c.execute("SELECT evidence FROM policy_incidents WHERE state='SESSION_FAILED'"))

def blocked_task(c,task):
    if task in quarantined_tasks(c):return True
    return any(task in json.loads(r['evidence'])['tasks'] and r['state'] not in ('RESOLVED','SUPERSEDED','SESSION_FAILED') for r in incidents(c))

def quarantined_tasks(c):
    """Deny-only restrictions survive independent common forks; never grant retries."""
    from common import config
    tasks=set(config().get('policy_quarantined_tasks',[]))
    row=c.execute("SELECT value FROM meta WHERE key='policy_quarantine_registry'").fetchone()
    if row:
        path=Path(json.loads(row[0]))
        if path.exists():
            data=json.loads(path.read_text())
            if data.get('schema')!='deepswe-deny-only-v1':raise RuntimeError('INVALID_QUARANTINE_REGISTRY')
            tasks.update(data['tasks'])
    return tasks


def quarantine_terminal(b,tid):
    """Retain a refused attempt and deny its full task scope without a retry ticket.

    This is a local abandonment decision, not provider permission. No scope is
    released, no request is rewritten, and no blocked work can be reassigned.
    Ambiguous capture remains pending. Atomic registry publication precedes closure.
    """
    import fcntl
    from common import write
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute('SELECT * FROM policy_incidents WHERE id=?',(tid,)).fetchone()
        if not row or row['state']!='PENDING_REVIEW':return False
        payload=json.loads(row['evidence'])
        tasks=payload['tasks']
        if not tasks or not payload['native_history_verified']:return False
        if c.execute("SELECT 1 FROM journal WHERE turn_id=? AND state!='DONE'",(tid,)).fetchone():
            raise RuntimeError('POLICY_UNKNOWN_EFFECT_NO_RECOVERY')
        registry=b.meta(c,'policy_quarantine_registry')
        if not registry:raise RuntimeError('QUARANTINE_REGISTRY_REQUIRED')
        path=Path(registry);path.parent.mkdir(parents=True,exist_ok=True)
        with path.with_suffix('.lock').open('a+') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            data=json.loads(path.read_text()) if path.exists() else {'schema':'deepswe-deny-only-v1','tasks':[],'incidents':[]}
            data['tasks']=sorted(set(data['tasks'])|set(tasks))
            evidence={'stage':b.meta(c,'arm'),'attempt':tid,'evidence_sha256':row['evidence_sha256'],'tasks':tasks}
            if evidence not in data['incidents']:data['incidents'].append(evidence)
            write(path,data)
        c.execute("UPDATE policy_incidents SET state='QUARANTINED_TERMINAL' WHERE id=?",(tid,))
        b.event(c,'POLICY_TERMINAL_QUARANTINE',{'attempt':tid,'tasks':tasks,'effective_increment':0,'retry_allowed':False})
        return True


def ticket_allowed(c,t,w):
    # Failure of this predicate is a temporary hold, not stale-ticket cancellation.
    if pending_review(c):return False
    recovery=c.execute("SELECT * FROM policy_incidents WHERE recovery_ticket=? AND state='RESUME_QUEUED'",(t['id'],)).fetchone() if 'id' in t.keys() else None
    if recovery and recovery['worker']==w:
        payload=json.loads(recovery['evidence'])
        for task,old in payload['candidates'].items():
            current=c.execute('SELECT * FROM designated WHERE task=?',(task,)).fetchone()
            if (dict(current) if current else None)!=old:return False
        # Same-task complementary recoveries may proceed only after EACH incident
        # has its own exact resume permission. Ordinary work remains held.
        return not any(r['id']!=recovery['id'] and r['state'] not in ('RESOLVED','SUPERSEDED') and
                       (r['worker']==w or (set(json.loads(r['evidence'])['tasks']) & set(payload['tasks']) and r['state']!='RESUME_QUEUED')) for r in incidents(c))
    work=c.execute('SELECT task FROM work WHERE id=?',(t['work_id'],)).fetchone()
    return not blocked_worker(c,w) and bool(work) and not blocked_task(c,work[0])

def capture(b,record,error,history_verified,workspace_rows,*,session_failure=False,provider_evidence=None):
    """Close a known failed attempt without deleting any already public effects."""
    tid=record['id'];w=record['worker']
    if provider_evidence is not None:
        import policy_transport as P
        if not session_failure:raise RuntimeError('POLICY_SESSION_FAILURE_REQUIRED')
        P.verify(b.root.parent/'turns'/tid,record,provider_evidence)
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        previous=c.execute('SELECT * FROM policy_incidents WHERE id=?',(tid,)).fetchone()
        if previous:
            # A repeated persistence callback is not another attempt or another release.
            if session_failure and previous['state']=='SESSION_FAILED':
                saved=json.loads(previous['evidence'])
                if saved['native_turn_id']!=record['native_turn_id'] or previous['worker']!=w:
                    raise RuntimeError('POLICY_CAPTURE_IDENTITY_MISMATCH')
                return previous['evidence_sha256']
            raise RuntimeError('POLICY_CAPTURE_ALREADY_EXISTS')
        turn=c.execute('SELECT worker,state FROM turns WHERE id=?',(tid,)).fetchone()
        if not turn or turn['worker']!=w or turn['state']!='RUNNING':
            raise RuntimeError('POLICY_CAPTURE_ACTIVE_TURN_REQUIRED')
        if c.execute("SELECT 1 FROM journal WHERE turn_id=? AND state!='DONE'",(tid,)).fetchone():raise RuntimeError('POLICY_UNKNOWN_EFFECT_NO_RECOVERY')
        if not history_verified or any(x['state']!='SAVED' for x in workspace_rows):raise RuntimeError('POLICY_UNVERIFIED_NATIVE_OR_WORKSPACE')
        held=[dict(x) for x in c.execute("SELECT * FROM work WHERE owner=? AND state='CLAIMED'",(w,))]
        aid=record.get('admission_ticket');work_ids={x['id'] for x in held}
        if aid:work_ids.add(aid['work_id'])
        if not work_ids:
            work_ids.update(x[0] for x in c.execute("SELECT id FROM work WHERE issuer_turn=? AND state='OPEN'",(tid,)))
        tasks={x['task'] for x in held}
        tasks.update(x[0] for x in c.execute('SELECT DISTINCT task FROM work WHERE issuer_turn=?',(tid,)))
        for event in c.execute("SELECT payload FROM events WHERE kind='SOURCE_READ'"):
            v=json.loads(event[0])
            if v.get('turn_id')==tid and v.get('task'):tasks.add(v['task'])
        for wid in work_ids:
            row=c.execute('SELECT task FROM work WHERE id=?',(wid,)).fetchone()
            if row:tasks.add(row[0])
        operations=[dict(x) for x in c.execute('SELECT * FROM journal WHERE turn_id=? ORDER BY rowid',(tid,))]
        for op in operations:
            try:
                req=json.loads(json.loads(op['request']).get('raw','{}'))
                if req.get('task') in b.meta(c,'tasks'):tasks.add(req['task'])
                if req.get('work_id'):
                    row=c.execute('SELECT task FROM work WHERE id=?',(req['work_id'],)).fetchone()
                    if row:tasks.add(row[0])
            except (ValueError,TypeError,AttributeError):pass
        payload={'attempt':tid,'worker':w,'arm':b.meta(c,'arm'),'native_turn_id':record['native_turn_id'],
                 'tasks':sorted(tasks),'held_work':held,'work_ids':sorted(work_ids),
                 'candidates':{t:dict(r) if (r:=c.execute('SELECT * FROM designated WHERE task=?',(t,)).fetchone()) else None for t in tasks},
                 'journal_sha256':digest(operations),'journal_calls':len(operations),'workspace_rows':workspace_rows,
                 'native_history_verified':True,'draining_turns':[x[0] for x in c.execute("SELECT id FROM turns WHERE state='RUNNING' AND id!=?",(tid,))],'error':error,'created_unix':time.time()}
        if provider_evidence is not None:
            payload['provider_policy_evidence']=provider_evidence
            payload['provider_policy_identity']={k:record[k] for k in ('id','worker','native_thread_id','prior_native_turn_ids','native_turn_id')}
        h=digest(payload)
        disposition='SESSION_FAILED' if session_failure else 'PENDING_REVIEW'
        failure_state='POLICY_FAILED' if session_failure else 'POLICY_BLOCKED'
        c.execute("INSERT INTO policy_incidents VALUES(?,?,?,?,?,NULL,NULL,NULL)",(tid,w,disposition,json.dumps(payload),h))
        c.execute("UPDATE turns SET state=? WHERE id=? AND state='RUNNING'",(failure_state,tid))
        # Close only this attempt's unfinished scope. Peer leases and public effects stay.
        c.execute("UPDATE work SET state=? WHERE owner=? AND state='CLAIMED'",(failure_state,w))
        if session_failure:
            # Admission precedes claim. A refusal before the first tool call must
            # close the admitted scope too, or another worker can reoffer it.
            if aid:
                c.execute("UPDATE work SET state='POLICY_FAILED',owner=NULL,lease=NULL WHERE id=? AND state IN ('OPEN','BLOCKED')",(aid['work_id'],))
                c.execute("UPDATE work_tickets SET state='CANCELLED',closure='failed_original_scope' WHERE work_id=? AND state='PENDING'",(aid['work_id'],))
            # Failed-turn offers never became public. Do not leave orphan OPEN inventory.
            c.execute("UPDATE work SET state='CANCELLED_FAILED_ISSUER' WHERE issuer_turn=? AND state='OPEN'",(tid,))
        import invitations
        invitations.close(b,c,tid,'policy_blocked',technical=True)
        b.event(c,failure_state,{'turn_id':tid,'worker':w,'incident_sha256':h,'tasks':sorted(tasks),'effective_increment':0,
                                'disposition':disposition,'task_restriction_added':False if session_failure else None})
        for old in list(c.execute("SELECT id FROM policy_incidents WHERE recovery_turn=?",(tid,))):
            c.execute("UPDATE policy_incidents SET state='SUPERSEDED' WHERE id=?",(old[0],))
        return h

def apply_decision(b,decision,*,stage_root,manifest_sha256):
    """Trusted operator input only; never exposed as a worker tool.

    evidence_file is a local saved review/permission record. No networking or
    fake provider verification is performed here; a reviewer is accountable for
    its contents. Hash binding prevents accidental approval of another incident.
    """
    required={'decision_id','incident_id','incident_sha256','stage_root','manifest_sha256','action',
              'reviewed_by','provider_reference','evidence_file','evidence_sha256','restriction_scope',
              'unrelated_work_allowed','blocked_work_allowed'}
    if not isinstance(decision,dict) or set(decision)!=required:raise ValueError('EXACT_POLICY_DECISION_FIELDS_REQUIRED')
    if decision['stage_root']!=str(Path(stage_root).resolve()) or decision['manifest_sha256']!=manifest_sha256:raise ValueError('POLICY_DECISION_BINDING')
    if decision['action'] not in ('isolate','resume','retire'):raise ValueError('POLICY_DECISION_ACTION')
    if not all(isinstance(decision[k],str) and decision[k].strip() for k in ('decision_id','incident_id','incident_sha256','stage_root','manifest_sha256','reviewed_by','provider_reference','evidence_file','evidence_sha256')):raise ValueError('POLICY_REVIEW_AUTHORITY_REQUIRED')
    if decision['restriction_scope'] not in ('request','task') or decision['unrelated_work_allowed'] is not True:raise ValueError('POLICY_SCOPE_UNCONFIRMED')
    if type(decision['blocked_work_allowed']) is not bool:raise ValueError('POLICY_PERMISSION_BOOLEAN')
    if decision['action']=='resume' and decision['blocked_work_allowed'] is not True:raise ValueError('POLICY_RESUME_PERMISSION_REQUIRED')
    evidence=Path(decision['evidence_file'])
    if not evidence.is_absolute() or not evidence.is_file() or sha(evidence)!=decision['evidence_sha256']:raise ValueError('POLICY_PERMISSION_EVIDENCE_MISMATCH')
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        previous=c.execute('SELECT payload FROM policy_decisions WHERE id=?',(decision['decision_id'],)).fetchone()
        if previous:
            if json.loads(previous[0])!=decision:raise ValueError('IMMUTABLE_POLICY_DECISION')
            return {'already_applied':True}
        row=c.execute('SELECT * FROM policy_incidents WHERE id=?',(decision['incident_id'],)).fetchone()
        if not row or row['evidence_sha256']!=decision['incident_sha256']:raise ValueError('POLICY_INCIDENT_MISMATCH')
        if row['state'] not in ('PENDING_REVIEW','ISOLATED') and not (row['state']=='RESUME_QUEUED' and decision['action']=='retire'):raise ValueError('POLICY_DECISION_ALREADY_CONSUMED')
        p=json.loads(row['evidence'])
        if not p['tasks']:raise ValueError('POLICY_TASK_SCOPE_UNKNOWN')
        if c.execute("SELECT 1 FROM turns WHERE state='RUNNING'").fetchone():raise ValueError('POLICY_DECISION_REQUIRES_DRAIN')
        if c.execute("SELECT 1 FROM journal WHERE state!='DONE'").fetchone():raise ValueError('POLICY_UNKNOWN_EFFECT_NO_RECOVERY')
        ticket=None;state={'isolate':'ISOLATED','retire':'RETIRED','resume':'RESUME_QUEUED'}[decision['action']]
        if state=='RESUME_QUEUED':
            # Only unfinished owned/admitted work can be resumed. A completed publication
            # cannot be published twice, and an unbound first activation is not recreated.
            unfinished=[dict(x) for wid in p['work_ids'] for x in c.execute("SELECT * FROM work WHERE id=? AND state IN ('OPEN','POLICY_BLOCKED')",(wid,))]
            if len(unfinished)!=1:raise ValueError('EXACT_UNFINISHED_RECOVERY_SCOPE_REQUIRED')
            work=unfinished[0]
            if work['recipient'] not in (None,row['worker']):raise ValueError('POLICY_RECOVERY_RECIPIENT_MISMATCH')
            current=c.execute('SELECT * FROM designated WHERE task=?',(work['task'],)).fetchone()
            if (dict(current) if current else None)!=p['candidates'][work['task']]:raise ValueError('POLICY_RECOVERY_CANDIDATE_CHANGED')
            if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)).fetchone():raise ValueError('POLICY_RECOVERY_SCOPE_ALREADY_OFFERED')
            import invitations
            ws=invitations.work_spec(c,work['id'])
            spec={'work_id':work['id'],'inputs':ws.get('inputs',[]),'reason':'Resume reviewed interrupted work; do not replay prior effects',
                  'partner_basis':'Same original worker and native history','expected_output':work['acceptance'],
                  'summary_use':{'status':'unavailable','reason':'Operator recovery receipt, not a worker choice'}}
            invitations.inputs_ready(b,c,spec['inputs'],work['task'])
            if work['target'] and row['worker'] in b.published(c,work['target'])['lineage']:raise ValueError('RECOVERY_REVIEWER_NOT_INDEPENDENT')
            c.execute("UPDATE work SET state='OPEN',owner=NULL,lease=NULL,recipient=? WHERE id=?",(row['worker'],work['id']))
            ticket='REC-'+digest([row['id'],decision['decision_id']])[:24]
            c.execute("INSERT INTO work_tickets VALUES(?,NULL,?,'recovery',?,NULL,?,?,'PENDING',NULL,NULL)",
                      (ticket,row['worker'],work['id'],json.dumps(spec),invitations.fingerprint(b,c,work,spec)))
            invitations.event(b,c,'offer',ticket,None,{'incident':row['id'],'decision_id':decision['decision_id']})
        if state=='RETIRED' and row['recovery_ticket']:
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='recovery_retired_by_operator' WHERE id=? AND state='PENDING'",(row['recovery_ticket'],))
        c.execute('INSERT INTO policy_decisions VALUES(?,?)',(decision['decision_id'],json.dumps(decision)))
        c.execute('UPDATE policy_incidents SET state=?,decision=?,recovery_ticket=? WHERE id=?',(state,json.dumps(decision),ticket,row['id']))
        b.event(c,'POLICY_DECISION',{'incident':row['id'],'state':state,'decision_id':decision['decision_id'],'ticket':ticket})
        return {'state':state,'ticket':ticket}

def bind(c,ticket,tid):
    c.execute("UPDATE policy_incidents SET recovery_turn=? WHERE recovery_ticket=? AND state='RESUME_QUEUED'",(tid,ticket))

def completed(b,c,tid):
    for row in list(c.execute("SELECT id FROM policy_incidents WHERE recovery_turn=? AND state='RESUME_QUEUED'",(tid,))):
        c.execute("UPDATE policy_incidents SET state='RESOLVED' WHERE id=?",(row[0],));b.event(c,'POLICY_RECOVERY_COMPLETED',{'incident':row[0],'turn_id':tid})

def audit(b):
    with b.connect() as c:
        rows=incidents(c)
        for r in rows:
            payload=json.loads(r['evidence'])
            if digest(payload)!=r['evidence_sha256']:raise RuntimeError('POLICY_EVIDENCE_CHANGED')
            if payload.get('provider_policy_evidence') is not None:
                import policy_transport as P
                P.verify(b.root.parent/'turns'/r['id'],payload['provider_policy_identity'],payload['provider_policy_evidence'])
            turn=c.execute('SELECT state FROM turns WHERE id=?',(r['id'],)).fetchone()
            expected='POLICY_FAILED' if r['state']=='SESSION_FAILED' else 'POLICY_BLOCKED'
            if not turn or turn[0]!=expected:raise RuntimeError('POLICY_ATTEMPT_LEDGER_MISMATCH')
        import invitations
        dispatch=[]
        for r in rows:
            if r['state']!='RESUME_QUEUED':continue
            t=c.execute('SELECT * FROM work_tickets WHERE id=?',(r['recovery_ticket'],)).fetchone()
            allowed=bool(t) and ticket_allowed(c,t,r['worker'])
            valid=bool(t) and invitations.valid_for(b,c,t,r['worker'])
            ready=bool(t) and t['state']=='PENDING' and invitations.ready_for(b,c,t,r['worker'])
            reason='ready' if ready else ('in_flight' if t and t['state'] in ('RESERVED','ACTIVE') else
                    'scope_or_review_hold' if not allowed else 'stale_or_closed_ticket' if not valid or not t or t['state']!='PENDING' else 'worker_or_demand_not_ready')
            dispatch.append({'incident':r['id'],'ticket':r['recovery_ticket'],'worker':r['worker'],'ready':ready,'reason':reason})
        return {'recovery_dispatch':dispatch,'incidents':rows,'unresolved':sum(r['state'] not in CLOSED for r in rows),'policy_refusals':len(rows),'automatic_policy_retries':0}

def require_settled(b):
    if audit(b)['unresolved']:raise RuntimeError('UNRESOLVED_POLICY_INCIDENT')
    technical_failure.audit(b)


def consumption(records):
    result={}
    for label,predicate in [('effective',lambda r:r['state']=='COMMITTED'),('policy_failed',is_policy_failure),('technical_failed',lambda r:r['state']=='TECHNICAL_FAILED' and not is_policy_failure(r))]:
        rows=[r for r in records if predicate(r)];totals={}
        for r in rows:
            for k,v in (r.get('usage_delta') or {}).items():totals[k]=totals.get(k,0)+v
        result[label]={'attempts':len(rows),'observed_usage_delta_sum':totals,
                       'usage_missing_attempts':sum(r.get('usage_delta') is None for r in rows),
                       'elapsed_seconds_observed':sum(r['ended']-r['started'] for r in rows if r.get('ended') is not None and r.get('started') is not None),
                       'tool_consumption':{key:sum(r.get('tool_consumption',{}).get(key,0) for r in rows) for key in ('logged_calls','rejected_calls','coding_execution_seconds','queue_wait_seconds','malformed_log_lines')},
                       'tool_telemetry_missing_attempts':sum('tool_consumption' not in r for r in rows)}
    return {'groups':result,'currency_cost':None,'currency_status':'provider billing not available',
            'interpretation':'Failed-stream token notifications may be partial. Missing usage is unknown, never zero. This is observed consumption, not a billing invoice.'}


def draining_turn(c,task,tid):
    affected=[r for r in incidents(c) if task in json.loads(r['evidence'])['tasks'] and r['state'] not in ('RESOLVED','SUPERSEDED','SESSION_FAILED')]
    return bool(affected) and all(tid in json.loads(r['evidence']).get('draining_turns',[]) for r in affected)


def record_tools(record,directory):
    p=Path(directory)/'tools.jsonl';v={'logged_calls':0,'rejected_calls':0,'coding_execution_seconds':0.,'queue_wait_seconds':0.,'malformed_log_lines':0}
    if p.exists():
        for line in p.read_text().splitlines():
            try:
                row=json.loads(line);response=row['response'];v['logged_calls']+=1;v['rejected_calls']+=not response['ok']
                result=response.get('result')
                if isinstance(result,dict):
                    v['coding_execution_seconds']+=result.get('execution_seconds',0)
                    v['queue_wait_seconds']+=result.get('queue_wait_seconds',0)
            except (ValueError,KeyError,TypeError):v['malformed_log_lines']+=1
    record['tool_consumption']=v
