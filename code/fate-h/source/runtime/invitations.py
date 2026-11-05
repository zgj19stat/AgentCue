"""FATE adaptation of LongBench v7 concrete work tickets.

Workers decide decomposition and partners. The host only validates, binds and
delivers a ready offer. An offer reserves nothing until dispatch. No idle wake.
"""
import json
import recovery
import task_boundaries
import secrets
from common import digest

SCHEMA = '''
CREATE TABLE IF NOT EXISTS work_specs(work_id TEXT PRIMARY KEY,spec TEXT);
CREATE TABLE IF NOT EXISTS work_tickets(
 id TEXT PRIMARY KEY,issuer INTEGER,recipient INTEGER,kind TEXT,work_id TEXT,
 created_turn TEXT,spec TEXT,fingerprint TEXT,state TEXT,consumed_turn TEXT,closure TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS one_bound_scope ON work_tickets(work_id)
 WHERE state IN ('RESERVED','ACTIVE');
CREATE TABLE IF NOT EXISTS ticket_events(id INTEGER PRIMARY KEY,kind TEXT,ticket TEXT,turn_id TEXT,payload TEXT);
'''

def event(b,c,kind,ticket,tid,data):
    c.execute('INSERT INTO ticket_events(kind,ticket,turn_id,payload) VALUES(?,?,?,?)',
              (kind,ticket,tid,json.dumps(data)))

def words(value,name):
    if not isinstance(value,str) or not value.strip():raise ValueError('TICKET_REQUIRED:'+name)

def work_spec(c,wid):
    row=c.execute('SELECT spec FROM work_specs WHERE work_id=?',(wid,)).fetchone()
    return json.loads(row[0]) if row else {}

def inputs_ready(b,c,refs,task,reader=None):
    if not isinstance(refs,list):raise ValueError('EXACT_INPUT_LIST_REQUIRED')
    if len({r.get('id') for r in refs})!=len(refs):raise ValueError('DISTINCT_INPUTS_REQUIRED')
    for ref in refs:
        if set(ref)!={'id','version'}:raise ValueError('EXACT_INPUT_VERSION_REQUIRED')
        d=b.published(c,ref['id'])
        if d['version']!=ref['version']:raise ValueError('INPUT_VERSION_MISMATCH')
        if reader is not None and d['worker']!=reader and not c.execute(
            'SELECT 1 FROM reads WHERE worker=? AND delivery=? AND version=?',
            (reader,d['id'],d['version'])).fetchone():raise ValueError('READ_INPUT_BEFORE_HANDOFF')

def register_scope(b,c,tid,p,wid):
    # Claim exclusivity is a concrete output, never a whole benchmark task.
    fields=('scope_key','expected_output','interfaces','inputs')
    strict=b.meta(c,'ticket_dispatch',False)
    if strict:
        for k in fields[:3]:words(p.get(k),k)
        if 'inputs' not in p:raise ValueError('EXACT_INPUT_LIST_REQUIRED')
    spec={k:p.get(k) for k in fields}
    spec['scope_key']=' '.join((spec['scope_key'] or p['description']).casefold().split())
    spec['expected_output']=spec['expected_output'] or p['acceptance']
    spec['interfaces']=spec['interfaces'] or 'Legacy unit fixture scope'
    spec['inputs']=spec['inputs'] if spec['inputs'] is not None else []
    target=p.get('review_target')
    function=p.get('main_function')
    if b.meta(c,'functional_coordination',False) and function not in ('retrieve','derive','integrate','verify'):
        raise ValueError('MAIN_FUNCTION_REQUIRED: choose retrieve, derive, integrate or verify for this concrete output')
    if function is not None:
        if function not in ('retrieve','derive','integrate','verify'):raise ValueError('UNKNOWN_MAIN_FUNCTION')
        if target and function!='verify':raise ValueError('INDEPENDENT_REVIEW_IS_VERIFY_FUNCTION')
        if function=='verify' and not target and not spec['inputs']:
            raise ValueError('VERIFY_REQUIRES_REVIEW_TARGET_OR_EXACT_REPAIR_INPUT')
        spec['main_function']=function
    if target:
        # Only work that has never been submitted is a component review.
        designated=any(json.loads(x[0]).get('delivery')==target for x in c.execute("SELECT payload FROM events WHERE kind='CANDIDATE_DESIGNATED'"))
        spec['review_binding']='candidate' if designated else 'component'
    spec['parent_work']=p.get('parent_work')
    spec['basis']=p.get('basis',[])
    if not isinstance(spec['basis'],list) or any(not isinstance(ref,str) for ref in spec['basis']):raise ValueError('PUBLIC_BASIS_ID_LIST_REQUIRED')
    if any(b.published(c,ref)['task']!=p['task'] for ref in spec['basis']):raise ValueError('BASIS_TASK_MISMATCH')
    inputs_ready(b,c,spec['inputs'],p['task'],b.turn(c,tid)['worker'])
    if function=='integrate' and b.meta(c,'functional_coordination',False):
        if not any(task_boundaries.ready_component(c,b.published(c,x['id'])) for x in spec['inputs']):
            raise ValueError('INTEGRATE_INPUT_NOT_READY: cite a callable published component or exact reusable declaration; a missing local proof belongs to derive, direct library adaptation to retrieve')
    if spec['parent_work']:
        parent=c.execute('SELECT * FROM work WHERE id=?',(spec['parent_work'],)).fetchone()
        if not parent or parent['task']!=p['task']:raise ValueError('PARENT_TASK_MISMATCH')
    for row in c.execute('SELECT w.id,s.spec FROM work w JOIN work_specs s ON s.work_id=w.id WHERE w.task=?',(p['task'],)):
        if json.loads(row['spec'])['scope_key']==spec['scope_key']:
            raise ValueError('OUTPUT_SCOPE_EXISTS: reuse or reopen '+row['id'])
    c.execute('INSERT INTO work_specs VALUES(?,?)',(wid,json.dumps(spec)))

def fingerprint(b,c,work,spec):
    ws=work_spec(c,work['id'])
    return digest({'task':work['task'],'scope':ws.get('scope_key',work['description'].strip().casefold()),
                   'target':work['target'],'inputs':sorted(spec['inputs'],key=lambda ref:(ref['id'],ref['version'])),
                   'evidence':b.meta(c,'reopen_evidence_'+work['id'])})

def valid_for(b,c,t,w,check_issuer=True):
    if t['recipient'] not in (None,w):return False
    if t['kind'] in ('open','invitation') and t['issuer']==w:return False
    if check_issuer and t['created_turn']:
        row=c.execute('SELECT state FROM turns WHERE id=?',(t['created_turn'],)).fetchone()
        if not row or row['state'] not in ('COMMITTED','INVALID'):return False
    work=c.execute('SELECT * FROM work WHERE id=?',(t['work_id'],)).fetchone()
    if not work or work['recipient'] not in (None,w):return False
    if c.execute('SELECT 1 FROM solved WHERE task=?',(work['task'],)).fetchone():return False
    ws=work_spec(c,work['id'])
    if ws.get('inventory_kind'):
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
        retained_review=t['kind']=='continuation' and work['target'] and work['state']=='CLAIMED' and work['owner']==w
        if (candidate[0] if candidate else None)!=ws.get('candidate_delivery') and not retained_review:return False
        if t['kind']=='host' and task_boundaries.obsolete_repair(b,c,ws):return False
        if t['kind']=='host' and ws['inventory_kind'].startswith('repair-') and repair_covered(b,c,work['task'],ws['inventory_kind'][len('repair-'):],offered_only=True):return False
        if ws['inventory_kind']=='initial' and c.execute('SELECT 1 FROM deliveries WHERE task=?',(work['task'],)).fetchone():return False
    if 'fingerprint' in t.keys() and t['fingerprint']!=fingerprint(b,c,work,json.loads(t['spec'])):return False
    if work['state']!='OPEN' and not (t['kind']=='continuation' and work['state']=='CLAIMED' and work['owner']==w):return False
    if w in b.meta(c,'excluded_'+work['id'],[]):return False
    if work['target']:
        if w in b.published(c,work['target'])['lineage']:return False
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
        if ws.get('review_binding')!='component' and candidate and candidate[0]!=work['target'] and not (t['kind']=='continuation' and work['state']=='CLAIMED' and work['owner']==w):return False
    try:inputs_ready(b,c,json.loads(t['spec'])['inputs'],work['task'])
    except (ValueError,KeyError,TypeError):return False
    return True

def ready_for(b,c,t,w):
    """Temporary occupancy is a wait, not a reason to destroy a valid offer."""
    if not valid_for(b,c,dict(t),w):return False
    if not recovery.ticket_allowed(c,t,w):return False
    if host_repair_waits(b,c,t):return False
    if c.execute("SELECT 1 FROM turns WHERE worker=? AND state='RUNNING'",(w,)).fetchone():return False
    held=c.execute("SELECT id FROM work WHERE owner=? AND state='CLAIMED'",(w,)).fetchone()
    if held and not (t['kind']=='continuation' and held[0]==t['work_id']):return False
    return not c.execute("SELECT 1 FROM work_tickets WHERE recipient=? AND fingerprint=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(w,t['fingerprint'])).fetchone()

def create(b,c,tid,issuer,recipient,kind,spec):
    required={'work_id','inputs','reason','partner_basis','expected_output','summary_use'}
    if not isinstance(spec,dict) or set(spec)!=required:raise ValueError('TICKET_SPEC_FIELDS')
    for k in ('reason','partner_basis','expected_output'):words(spec[k],k)
    work=c.execute('SELECT * FROM work WHERE id=?',(spec['work_id'],)).fetchone()
    if not work:raise ValueError('TICKET_WORK_MISSING')
    if recipient is not None and (type(recipient) is not int or not 1<=recipient<=32):raise ValueError('UNKNOWN_RECIPIENT')
    if kind=='invitation' and recipient==issuer:raise ValueError('USE_SELF_CONTINUATION')
    if work['issuer_turn'] and work['issuer_turn']!=tid:
        owner_turn=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not owner_turn or owner_turn[0] not in ('COMMITTED','INVALID')) and not recovery.reviewed_work(c,work['id']) and not (kind=='continuation' and recovery.continuation_allowed(c,tid,work['id'],issuer)):raise ValueError('WORK_NOT_PUBLIC_YET')
    if kind=='continuation':
        held=c.execute("SELECT id FROM work WHERE owner=? AND state='CLAIMED'",(issuer,)).fetchone()
        if held and held[0]!=work['id']:raise ValueError('FINISH_OR_RELEASE_HELD_SCOPE_BEFORE_SWITCHING')
        evidence=any(json.loads(row[0]).get('turn_id')==tid for row in c.execute("SELECT payload FROM events WHERE kind IN ('DELIVERY','SOURCE_READ')"))
        for row in c.execute("SELECT request FROM journal WHERE turn_id=? AND state='DONE'",(tid,)):
            request=json.loads(row[0])
            if request.get('tool') in ('search_mathlib','check_lean'):evidence=True
        if not evidence:raise ValueError('CONTINUATION_REQUIRES_RECORDED_WORK')
    if kind=='continuation' and work['state']=='CLAIMED' and work['owner']!=issuer:raise ValueError('CONTINUATION_NOT_OWNED')
    inputs_ready(b,c,spec['inputs'],work['task'],issuer)
    ws=work_spec(c,work['id'])
    if sorted(spec['inputs'],key=lambda r:r['id'])!=sorted(ws.get('inputs',[]),key=lambda r:r['id']):raise ValueError('HANDOFF_INPUT_MISMATCH')
    use=spec['summary_use']
    if not isinstance(use,dict) or use.get('status') not in ('used','considered_not_used','single_option','unavailable'):raise ValueError('SUMMARY_CHOICE_REQUIRED')
    if issuer is not None:
        core=json.loads(b.turn(c,tid)['core'])
        if (core is None)!=(use['status']=='unavailable'):raise ValueError('SUMMARY_AVAILABILITY_MISMATCH')
        if core and use.get('version')!=core['version']:raise ValueError('PINNED_SUMMARY_VERSION_REQUIRED')
        words(use.get('reason'),'summary_use.reason')
    fp=fingerprint(b,c,work,spec)
    candidates=[recipient] if recipient is not None else range(1,33)
    probe={'recipient':recipient,'issuer':issuer,'work_id':work['id'],'kind':kind,'created_turn':tid,'spec':json.dumps(spec)}
    if not any(valid_for(b,c,probe,w,False) for w in candidates):
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
        raise ValueError('TICKET_NOT_EXECUTABLE: '+json.dumps({'work_id':work['id'],'work_state':work['state'],'owner':work['owner'],'review_target':work['target'],'current_candidate':candidate[0] if candidate else None,'review_binding':ws.get('review_binding'),'hint':'Inspect list_work availability and live_tickets. Do not reoffer held, completed or stale work; use a distinct complementary output only if justified.'}))
    if recipient is None and not any(valid_for(b,c,probe,w,False) and not c.execute(
        "SELECT 1 FROM work_tickets WHERE recipient=? AND fingerprint=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(w,fp)).fetchone() for w in candidates):raise ValueError('NO_UNDECLINED_PEER_FOR_OPEN_OFFER')
    for old in c.execute("SELECT * FROM work_tickets WHERE state IN ('PENDING','RESERVED','ACTIVE') AND work_id=?",(work['id'],)):
        if old['state']=='PENDING' and not any(valid_for(b,c,old,x,False) for x in range(1,33)):
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='stale_before_reoffer' WHERE id=?",(old['id'],));event(b,c,'cancel',old['id'],tid,{'reason':'stale_before_reoffer'});continue
        if kind=='continuation' and old['state']=='ACTIVE' and old['consumed_turn']==tid:continue
        raise ValueError('SCOPE_ALREADY_OFFERED_OR_BOUND: '+json.dumps({k:old[k] for k in ('id','kind','state','recipient','work_id')}))
    if recipient is not None and c.execute("SELECT 1 FROM work_tickets WHERE recipient=? AND fingerprint=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(recipient,fp)).fetchone():raise ValueError('UNCHANGED_REJECTED_DEMAND')
    if recipient is not None and c.execute("SELECT COUNT(*) FROM work_tickets WHERE recipient=? AND state='PENDING'",(recipient,)).fetchone()[0]>=3:raise ValueError('RECIPIENT_QUEUE_FULL')
    aid='I-'+secrets.token_hex(12)
    c.execute("INSERT INTO work_tickets VALUES(?,?,?,?,?,?,?,?,'PENDING',NULL,NULL)",(aid,issuer,recipient,kind,work['id'],tid,json.dumps(spec),fp))
    event(b,c,'offer',aid,tid,{'issuer':issuer,'recipient':recipient,'kind':kind,'work_id':work['id'],'spec_sha256':digest(spec)})
    return aid

def coordinate(b,c,tid,p):
    w=b.turn(c,tid)['worker']
    if set(p)!={'action','continuation','invitations'}:raise ValueError('COORDINATION_FIELDS')
    offers=p['invitations']
    if not isinstance(offers,list) or len(offers)>3:raise ValueError('AT_MOST_THREE_INVITATIONS')
    issued=c.execute("SELECT COUNT(*) FROM work_tickets WHERE created_turn=? AND kind IN ('open','invitation')",(tid,)).fetchone()[0]
    if issued+len(offers)>3:raise ValueError('AT_MOST_THREE_INVITATIONS_PER_TURN')
    # Replace only this turn's own pending continuation; failures roll back atomically.
    for row in c.execute("SELECT id FROM work_tickets WHERE issuer=? AND kind='continuation' AND state='PENDING' AND created_turn=?",(w,tid)).fetchall():
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure='replanned' WHERE id=?",(row[0],));event(b,c,'cancel',row[0],tid,{'reason':'replanned'})
    out={'continuation':None,'invitations':[]}
    if p['continuation'] is not None:out['continuation']=create(b,c,tid,w,w,'continuation',p['continuation'])
    recipients=set()
    for offer in offers:
        if not isinstance(offer,dict) or set(offer)!={'recipient','spec'}:raise ValueError('INVITATION_FIELDS')
        recipient=offer['recipient']
        if recipient is not None:
            if recipient==w or recipient in recipients:raise ValueError('DISTINCT_INVITEE_REQUIRED')
            recipients.add(recipient)
        out['invitations'].append(create(b,c,tid,w,recipient,'open' if recipient is None else 'invitation',offer['spec']))
    return out

def host_offer(b,c,wid):
    work=c.execute('SELECT * FROM work WHERE id=?',(wid,)).fetchone()
    spec={'work_id':wid,'inputs':work_spec(c,wid).get('inputs',[]),'reason':work['description'],'partner_basis':'Open eligible worker; no competence ranking',
          'expected_output':work['acceptance'],'summary_use':{'status':'unavailable','reason':'Host inventory has no model decision'}}
    return create(b,c,None,None,None,'host',spec)

def host_offer_possible(b,c,wid):
    """Use the offer validator before committing newly generated public work."""
    probe={'work_id':wid,'kind':'host','recipient':None,'issuer':None,'created_turn':None,
           'spec':json.dumps({'inputs':work_spec(c,wid).get('inputs',[])})}
    return any(valid_for(b,c,probe,w,False) for w in range(1,33))

def claim_blocker(b,c,work,worker,tid=None):
    """Read-only explanation shared by public readiness and actual claim."""
    if work['state']!='OPEN':return 'work_not_open'
    if c.execute('SELECT 1 FROM solved WHERE task=?',(work['task'],)).fetchone():return 'task_solved'
    if recovery.blocked_task(c,work['task']):return 'task_quarantined'
    if work['recipient'] not in (None,worker):return 'different_recipient'
    if worker in b.meta(c,'excluded_'+work['id'],[]):return 'excluded_worker'
    if work['target'] and worker in b.published(c,work['target'])['lineage']:return 'review_lineage_conflict'
    if c.execute("SELECT 1 FROM work WHERE state='CLAIMED' AND owner=?",(worker,)).fetchone():return 'finish_current_work_first'
    if work['issuer_turn'] and work['issuer_turn']!=tid:
        issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not issuer or issuer[0] not in ('COMMITTED','INVALID')) and not recovery.reviewed_work(c,work['id']):return 'issuer_not_public'
    if tid is None:
        return None if any(ready_for(b,c,t,worker) for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state='PENDING'",(work['id'],))) else 'no_dispatchable_ticket'
    try:guard_claim(b,c,tid,worker,work['id'])
    except ValueError as exc:return str(exc).split(':',1)[0]
    return None

def plan(b,busy=(),available_workers=None):
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        reconcile(self_board=b,c=c)
        loads={r[0]:r[1] for r in c.execute('SELECT worker,COUNT(*) FROM turns GROUP BY worker')}
        occupied={r[0] for r in c.execute("SELECT recipient FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')")}
        free=(set(range(1,33)) if available_workers is None else set(available_workers))-set(busy)-occupied
        rows=list(c.execute("SELECT rowid,* FROM work_tickets WHERE state='PENDING' ORDER BY CASE WHEN kind IN ('invitation','continuation') THEN 0 ELSE 1 END,rowid"))
        # Public coverage urgency can outrank optional deepening, but never
        # revokes a RESERVED/ACTIVE lease or assigns a worker a fixed role.
        import pool_coverage
        coverage=pool_coverage.inspect(b,c)
        if coverage['coverage_pressure']:
            def key(t):
                work=c.execute('SELECT task,state FROM work WHERE id=?',(t['work_id'],)).fetchone()
                held=t['kind']=='continuation' and work and work['state']=='CLAIMED'
                level=pool_coverage.priority(coverage,work['task'])[0] if work else 4
                return (0 if held else 1,level,0 if t['kind'] in ('invitation','continuation') else 1,t['rowid'])
            rows.sort(key=key)
        result={}
        for row in rows:
            t=dict(row)
            # Pending work from a currently running issuer is retained, never dispatchable.
            if t['created_turn']:
                state=c.execute('SELECT state FROM turns WHERE id=?',(t['created_turn'],)).fetchone()
                if state and state[0]=='RUNNING':continue
            candidates=[w for w in free if ready_for(b,c,t,w)]
            globally_live=any(valid_for(b,c,t,w) for w in range(1,33))
            if not globally_live:
                c.execute("UPDATE work_tickets SET state='CANCELLED',closure='stale_or_issuer_failed' WHERE id=?",(t['id'],));event(b,c,'cancel',t['id'],None,{'reason':'stale_or_issuer_failed'})
            if not candidates:continue
            w=min(candidates,key=lambda x:(loads.get(x,0),x));result[w]=t;free.remove(w)
        return result

def reserve(b,worker,ticket,tid):
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute("SELECT * FROM work_tickets WHERE id=? AND state='PENDING'",(ticket,)).fetchone()
        if not row or not ready_for(b,c,row,worker):return None
        if c.execute("SELECT 1 FROM work_tickets WHERE state IN ('RESERVED','ACTIVE') AND (work_id=? OR recipient=?)",(row['work_id'],worker)).fetchone():return None
        c.execute("UPDATE work_tickets SET state='RESERVED',recipient=?,consumed_turn=? WHERE id=?",(worker,tid,ticket))
        admission={'ticket_id':ticket,'work_id':row['work_id'],'issuer':row['issuer'],'kind':row['kind'],'spec':json.loads(row['spec'])}
        event(b,c,'reserve',ticket,tid,{'worker':worker,**admission})
        return admission

def activate(b,c,tid,w,ticket):
    row=c.execute("SELECT * FROM work_tickets WHERE id=? AND state='RESERVED' AND consumed_turn=? AND recipient=?",(ticket,tid,w)).fetchone()
    if row and valid_for(b,c,row,w) and (host_repair_waits(b,c,row) or not recovery.ticket_allowed(c,row,w)):
        # An overlap discovered after reservation consumes no session and loses no demand.
        recipient=None if row['kind'] in ('host','open') else row['recipient']
        c.execute("UPDATE work_tickets SET state='PENDING',recipient=?,consumed_turn=NULL WHERE id=?",(recipient,ticket))
        event(b,c,'defer_before_model',ticket,tid,{'reason':'policy_scope_held' if not recovery.ticket_allowed(c,row,w) else 'peer_repair_in_progress'})
        return False
    if not row or not ready_for(b,c,row,w):
        if row:
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='stale_before_model' WHERE id=?",(ticket,))
            event(b,c,'cancel_before_model',ticket,tid,{})
        return False
    c.execute("UPDATE work_tickets SET state='ACTIVE' WHERE id=?",(ticket,))
    recovery.bind(c,ticket,tid)
    event(b,c,'activate',ticket,tid,{'worker':w,'work_id':row['work_id']})
    return True

def admitted(c,tid):
    row=c.execute("SELECT * FROM work_tickets WHERE consumed_turn=? AND state='ACTIVE'",(tid,)).fetchone()
    if not row:return None
    out=dict(row);out['spec']=json.loads(out['spec']);return out

def guard_claim(b,c,tid,w,wid):
    ws=work_spec(c,wid)
    if ws.get('inventory_kind','').startswith('repair-') and c.execute("SELECT 1 FROM work WHERE id=? AND state='OPEN'",(wid,)).fetchone() and host_repair_waits(b,c,{'kind':'host','work_id':wid}):raise ValueError('HOST_REPAIR_WAITING_FOR_PEER: inspect list_work availability; execute an independent scope only if justified')
    recovering=admitted(c,tid)
    if not (recovering and recovering['kind']=='recovery') and ws.get('inventory_kind') and c.execute("SELECT 1 FROM work WHERE id=? AND state='OPEN'",(wid,)).fetchone() and not valid_for(b,c,{'work_id':wid,'recipient':None,'issuer':None,'kind':'host','created_turn':None,'spec':json.dumps({'inputs':ws.get('inputs',[])})},w):raise ValueError('STALE_OR_INELIGIBLE_HOST_SCOPE')
    bound=c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(wid,)).fetchone()
    if bound and (bound['recipient']!=w or bound['consumed_turn']!=tid):raise ValueError('WORK_RESERVED_FOR_INVITEE')
    if b.meta(c,'ticket_dispatch',False):
        ticket=admitted(c,tid)
        if ticket and ticket['work_id']!=wid:raise ValueError('EXECUTE_ADMITTED_SCOPE_OR_DECLINE')
        if ticket:return
        original=b.meta(c,'admitted_'+tid)
        if not original:return  # one initial exploration per persistent worker
        prior=c.execute('SELECT state FROM work_tickets WHERE id=?',(original,)).fetchone()
        if not prior or prior[0] not in ('CLOSED_DELIVERED','REJECTED'):
            raise ValueError('ADMITTED_WORK_NOT_HANDLED')
        work=c.execute('SELECT * FROM work WHERE id=?',(wid,)).fetchone()
        if not work:raise ValueError('UNKNOWN_WORK')
        if c.execute('SELECT 1 FROM solved WHERE task=?',(work['task'],)).fetchone():raise ValueError('TASK_ALREADY_SOLVED')
        if work['issuer_turn']==tid:return
        for row in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state='PENDING'",(wid,)):
            # Pending invitations recommend a recipient; only reservation owns
            # the scope. An already-active worker may perform eligible work.
            candidate=dict(row,recipient=None,issuer=None,kind='host')
            if valid_for(b,c,candidate,w) and not c.execute("SELECT 1 FROM work_tickets WHERE recipient=? AND fingerprint=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(w,row['fingerprint'])).fetchone():return
        raise ValueError('CLAIM_REQUIRES_CONCRETE_OPEN_OR_OWN_WORK')

def published_work(b,c,tid,wid):
    """Finish the entry obligation, not the entire paid worker session."""
    row=c.execute("SELECT * FROM work_tickets WHERE work_id=? AND consumed_turn=? AND state='ACTIVE'",(wid,tid)).fetchone()
    if row:
        c.execute("UPDATE work_tickets SET state='CLOSED_DELIVERED',closure='published_within_turn' WHERE id=?",(row['id'],))
        event(b,c,'close',row['id'],tid,{'state':'CLOSED_DELIVERED','delivered':True,'session_remains_active':True})
    for other in c.execute("SELECT id FROM work_tickets WHERE work_id=? AND state='PENDING'",(wid,)).fetchall():
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure='completed_within_active_session' WHERE id=?",(other['id'],))
        event(b,c,'cancel',other['id'],tid,{'reason':'completed_within_active_session'})

def close(b,c,tid,status,technical=False):
    row=c.execute("SELECT * FROM work_tickets WHERE consumed_turn=? AND state IN ('ACTIVE','RESERVED')",(tid,)).fetchone()
    if row:
        delivered=any(json.loads(r[0])['turn_id']==tid for r in c.execute('SELECT payload FROM deliveries WHERE work_id=?',(row['work_id'],)))
        terminal='FAILED' if technical else ('CLOSED_DELIVERED' if delivered else ('REJECTED' if status=='no_work' else 'CLOSED_NO_DELIVERY'))
        # A concrete continuation is progress in flight, not a rejection fingerprint.
        if not technical and status=='continue' and c.execute("SELECT 1 FROM work_tickets WHERE created_turn=? AND kind='continuation' AND state='PENDING'",(tid,)).fetchone():terminal='CONTINUED'
        c.execute('UPDATE work_tickets SET state=?,closure=? WHERE id=?',(terminal,status,row['id']))
        event(b,c,'close',row['id'],tid,{'state':terminal,'delivered':delivered})
    if technical or status!='continue':
        rows=c.execute("SELECT id FROM work_tickets WHERE created_turn=? AND state='PENDING'"+('' if technical else " AND kind='continuation'"),(tid,)).fetchall()
        for r in rows:
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='issuer_failed_or_no_continuation' WHERE id=?",(r[0],));event(b,c,'cancel',r[0],tid,{})

def decline(b,c,tid,p):
    row=admitted(c,tid)
    if not row or row['id']!=p.get('ticket_id'):raise ValueError('NOT_ACTIVE_TICKET_RECIPIENT')
    words(p.get('reason'),'decline.reason')
    c.execute("UPDATE work SET state='OPEN',owner=NULL,lease=NULL WHERE id=? AND state='CLAIMED' AND owner=?",(row['work_id'],row['recipient']))
    c.execute("UPDATE work_tickets SET state='REJECTED',closure=? WHERE id=?",(p['reason'],row['id']))
    event(b,c,'decline',row['id'],tid,{'reason':p['reason']})
    return {'declined':row['id'],'automatic_reassignment':False}

def dispatch_snapshot(b):
    """Expose unfinished supply separately from dispatchable work at a stop boundary."""
    with b.connect() as c:
        pending=[]
        for row in c.execute("SELECT * FROM work_tickets WHERE state='PENDING'"):
            t=dict(row)
            pending.append({'ticket':t['id'],'work_id':t['work_id'],'recipient':t['recipient'],
                            'valid_workers':[w for w in range(1,33) if valid_for(b,c,t,w)],
                            'ready_workers':[w for w in range(1,33) if ready_for(b,c,t,w)]})
        uncovered=[dict(r) for r in c.execute("SELECT id,task,state,recipient FROM work WHERE state IN ('OPEN','BLOCKED','CLAIMED') AND NOT EXISTS (SELECT 1 FROM work_tickets t WHERE t.work_id=work.id AND t.state IN ('PENDING','RESERVED','ACTIVE'))")]
        return {'pending_tickets':pending,'unfinished_without_live_ticket':uncovered,
                'ready_ticket_count':sum(bool(p['ready_workers']) for p in pending),
                'meaning':'No dispatchable ticket is not the same as no unfinished task.'}

def audit(b,records):
    recovery.require_settled(b)
    with b.connect() as c:
        bound=[]
        for r in records:
            if r['state']=='POLICY_BLOCKED':continue
            if r['state'] not in ('COMMITTED','INVALID'):raise RuntimeError('UNRESOLVED_TURN')
            if r['first_activation']:continue
            aid=r.get('admission_ticket');assert aid,'MISSING_ADMISSION_TICKET'
            t=c.execute('SELECT * FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
            assert t and t['recipient']==r['worker'] and t['consumed_turn']==r['id'],'TICKET_TURN_BINDING'
            assert json.loads(t['spec'])==aid['spec'],'IMMUTABLE_TICKET_SPEC'
            ev=list(c.execute('SELECT kind FROM ticket_events WHERE ticket=? AND turn_id=? ORDER BY id',(t['id'],r['id'])))
            kinds=[x[0] for x in ev];assert kinds.index('reserve')<kinds.index('activate'),'RESERVE_BEFORE_ACTIVATE'
            assert t['state'] in ('CLOSED_DELIVERED','CLOSED_NO_DELIVERY','REJECTED','CONTINUED','FAILED'),'TICKET_NOT_CLOSED'
            if t['created_turn']:assert c.execute('SELECT state FROM turns WHERE id=?',(t['created_turn'],)).fetchone()[0] in ('COMMITTED','INVALID')
            bound.append(t['id'])
        assert len(set(bound))==len(bound),'TICKET_REUSED'
        assert not c.execute("SELECT 1 FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')").fetchone(),'UNDRAINED_TICKETS'
        return {'state':'PASS_TICKET_DISPATCH_AUDIT','bound_turns':len(bound),'first_activations':sum(r['first_activation'] for r in records),'one_ticket_one_turn':True}


def proposal_offer(b,c,tid,worker,wid,offer):
    """A worker may atomically create a scope and its explicit peer invitation."""
    if offer is None:return None
    if not isinstance(offer,dict) or set(offer)!={'recipient','reason','partner_basis','summary_use'}:raise ValueError('PROPOSAL_OFFER_FIELDS')
    issued=c.execute("SELECT COUNT(*) FROM work_tickets WHERE created_turn=? AND kind IN ('open','invitation')",(tid,)).fetchone()[0]
    if issued>=3:raise ValueError('AT_MOST_THREE_INVITATIONS_PER_TURN')
    ws=work_spec(c,wid)
    spec={k:offer[k] for k in ('reason','partner_basis','summary_use')}
    spec.update(work_id=wid,inputs=ws['inputs'],expected_output=ws['expected_output'])
    return create(b,c,tid,worker,offer['recipient'],'open' if offer['recipient'] is None else 'invitation',spec)


def handoff_status(b,c,tid):
    """Private actionable feedback; never an implicit wake or a new work quota."""
    unoffered=[r[0] for r in c.execute("SELECT id FROM work w WHERE issuer_turn=? AND state='OPEN' AND NOT EXISTS (SELECT 1 FROM work_tickets t WHERE t.work_id=w.id AND t.state IN ('PENDING','RESERVED','ACTIVE'))",(tid,))]
    return {'unoffered_open_work':unoffered,'meaning':'These proposals cannot wake a peer. If still useful, issue an explicit offer; supersede obsolete work. Do not invent work to fill slots.'}


def supersede(b,c,tid,p):
    worker=b.turn(c,tid)['worker'];old=c.execute('SELECT * FROM work WHERE id=?',(p['work_id'],)).fetchone()
    replacement=c.execute('SELECT * FROM work WHERE id=?',(p['replacement_work'],)).fetchone()
    words(p.get('reason'),'supersede.reason')
    if not old or not replacement or old['id']==replacement['id'] or old['task']!=replacement['task']:raise ValueError('SAME_TASK_REPLACEMENT_REQUIRED')
    if old['state'] not in ('OPEN','BLOCKED'):raise ValueError('RELEASE_OWN_CLAIM_BEFORE_SUPERSEDING')
    if replacement['state'] not in ('OPEN','CLAIMED','DONE'):raise ValueError('EXECUTABLE_OR_DELIVERED_REPLACEMENT_REQUIRED')
    issuer=c.execute('SELECT worker FROM turns WHERE id=?',(old['issuer_turn'],)).fetchone()
    if not issuer or issuer[0]!=worker:raise ValueError('ONLY_SCOPE_AUTHOR_MAY_SUPERSEDE')
    if replacement['issuer_turn']!=tid and replacement['issuer_turn']:
        t=c.execute('SELECT state FROM turns WHERE id=?',(replacement['issuer_turn'],)).fetchone()
        if (not t or t[0] not in ('COMMITTED','INVALID')) and not recovery.reviewed_work(c,replacement['id']):raise ValueError('REPLACEMENT_NOT_PUBLIC')
    if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(old['id'],)).fetchone():raise ValueError('BOUND_SCOPE_CANNOT_BE_SUPERSEDED')
    c.execute("UPDATE work SET state='SUPERSEDED',owner=NULL,lease=NULL WHERE id=?",(old['id'],))
    c.execute("UPDATE work_tickets SET state='CANCELLED',closure='worker_superseded' WHERE work_id=? AND state='PENDING'",(old['id'],))
    b.event(c,'WORK_SUPERSEDED',{'work_id':old['id'],'replacement_work':replacement['id'],'worker':worker,'turn_id':tid,'reason':p['reason']})
    return {'superseded':old['id'],'replacement_work':replacement['id'],'automatic_wake':False}


def repair_covered(b,c,task,failure,offered_only=False):
    """Defer broad host repair while an executable peer scope consumes that FAIL."""
    for work in c.execute("SELECT * FROM work WHERE task=? AND issuer_turn IS NOT NULL AND target IS NULL AND state IN ('OPEN','CLAIMED')",(task,)):
        ws=work_spec(c,work['id']);refs={r['id'] for r in ws.get('inputs',[])}|set(ws.get('basis',[]))
        if failure not in refs:continue
        issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not issuer or issuer[0] not in ('RUNNING','COMMITTED','INVALID')) and not recovery.reviewed_work(c,work['id']):continue
        if work['state']=='CLAIMED' or (issuer[0]=='RUNNING' and not offered_only):return True
        for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)):
            if any(valid_for(b,c,t,w) for w in range(1,33)):return True
    return False


def reconcile(self_board,c):
    b=self_board
    # Expired public tickets must not occupy bounded host capacity forever.
    for t in list(c.execute("SELECT * FROM work_tickets WHERE kind='host' AND state='PENDING'")):
        if not any(valid_for(b,c,t,w) for w in range(1,33)):
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='stale_host_inventory' WHERE id=?",(t['id'],))
            event(b,c,'cancel',t['id'],None,{'reason':'stale_host_inventory'})
    # Retire only demonstrably obsolete, unbound host inventory. No semantic guess
    # about arbitrary worker scope text and no automatic reoffer of declined work.
    for work in list(c.execute("SELECT * FROM work WHERE state='OPEN' AND issuer_turn IS NULL")):
        if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(work['id'],)).fetchone():continue
        ws=work_spec(c,work['id']);kind=ws.get('inventory_kind')
        if not kind:continue
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
        stale=(candidate[0] if candidate else None)!=ws.get('candidate_delivery')
        replacements=task_boundaries.obsolete_repair(b,c,ws)
        stale=stale or bool(replacements)
        stale=stale or (kind=='initial' and bool(c.execute('SELECT 1 FROM deliveries WHERE task=?',(work['task'],)).fetchone()))
        # A retired/rejected host offer must not leave an OPEN shell that
        # permanently blocks supply of the same function on this task.
        exhausted=not c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)).fetchone()
        exhausted=exhausted and bool(c.execute("SELECT 1 FROM work_tickets WHERE work_id=?",(work['id'],)).fetchone())
        exhausted=exhausted and not b.meta(c,'invalid_release_'+work['id'],False)
        duplicate=kind.startswith('repair-') and repair_covered(b,c,work['task'],kind[len('repair-'):],offered_only=True)
        if not stale and not duplicate and not exhausted:continue
        reason='obsolete_host_inventory' if stale else ('exhausted_host_offer' if exhausted else 'worker_repair_already_offered')
        c.execute("UPDATE work SET state='SUPERSEDED' WHERE id=?",(work['id'],))
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure=? WHERE work_id=? AND state='PENDING'",(reason,work['id']))
        b.event(c,'HOST_SCOPE_RETIRED',{'work_id':work['id'],'reason':reason,'exact_verified_replacements':replacements})


def peer_repair_blockers(b,c,task):
    """Broad host repair waits behind executable worker scopes citing any same-task FAIL.

    Different FAIL IDs are not asserted equivalent. Worker-authored complementary
    scopes remain parallel, and unrelated host demand is retained for recheck.
    """
    blockers=[]
    for work in c.execute("SELECT * FROM work WHERE task=? AND issuer_turn IS NOT NULL AND target IS NULL AND state IN ('OPEN','CLAIMED')",(task,)):
        issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not issuer or issuer[0] not in ('RUNNING','COMMITTED','INVALID')) and not recovery.reviewed_work(c,work['id']):continue
        ws=work_spec(c,work['id']);refs={x['id'] for x in ws.get('inputs',[])}|set(ws.get('basis',[]))
        if not any(any(x['type']=='review' and x['data']['verdict']=='FAIL' for x in b.published(c,ref)['payload']['results']) for ref in refs):continue
        active=work['state']=='CLAIMED' and c.execute("SELECT 1 FROM turns WHERE worker=? AND state='RUNNING'",(work['owner'],)).fetchone()
        pending=any(any(valid_for(b,c,t,w,False) for w in range(1,33)) for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)))
        if active or pending:blockers.append(work['id'])
    return blockers


def host_repair_waits(b,c,t):
    if t['kind']!='host':return []
    work=c.execute('SELECT * FROM work WHERE id=?',(t['work_id'],)).fetchone()
    if not work or not work_spec(c,work['id']).get('inventory_kind','').startswith('repair-'):return []
    return peer_repair_blockers(b,c,work['task'])


def availability(b,c,work):
    issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone() if work['issuer_turn'] else None
    public=not work['issuer_turn'] or (issuer is not None and issuer[0] in ('COMMITTED','INVALID')) or recovery.reviewed_work(c,work['id'])
    tickets=[{k:t[k] for k in ('id','kind','state','issuer','recipient')} for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],))]
    if not public:state='awaiting_issuer_commit' if issuer and issuer[0]=='RUNNING' else 'issuer_not_committed'
    elif work['state']!='OPEN':state=work['state'].lower()
    elif tickets:state='already_offered_or_bound'
    else:state='open_without_offer'
    waits=host_repair_waits(b,c,{'kind':'host','work_id':work['id']}) if work['issuer_turn'] is None else []
    return {'state':state,'issuer_state':issuer[0] if issuer else None,'public_for_handoff':public,'live_tickets':tickets,'waiting_for_peer_repairs':waits,'snapshot_only':True}
