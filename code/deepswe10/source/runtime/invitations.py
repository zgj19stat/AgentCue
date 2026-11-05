"""Coding adaptation of LongBench v6 concrete work tickets.

Workers decide decomposition and partners. The host only validates, binds and
delivers a ready offer. An offer reserves nothing until dispatch. No idle wake.
"""
import json
import recovery
import workflows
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
              (kind,ticket,tid,json.dumps(dict(data,observed_unix=b.clock()))))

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
        if d['task']!=task or d['version']!=ref['version']:raise ValueError('INPUT_TASK_VERSION_MISMATCH')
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
    if target:
        import public_review_inventory
        gap=p.get('verification_gap')
        if strict:words(gap,'verification_gap: concrete uncovered obligation, counterexample or interface condition')
        public_review_inventory.guard_new_scope(b,c,target,gap,issuer_turn=tid)
        spec['verification_gap']=gap
        # Published nonpatch artifacts and never-designated patches are component
        # targets. Only an ever-designated patch is a candidate review.
        designated=any(json.loads(x[0]).get('delivery')==target for x in c.execute("SELECT payload FROM events WHERE kind='CANDIDATE_DESIGNATED'"))
        spec['review_binding']='candidate' if designated else 'component'
    spec['work_type']=p.get('work_type','component_verification' if target else None)
    if spec['work_type'] is not None:
        from delivery import OPERATIONS
        if spec['work_type'] not in OPERATIONS:raise ValueError('Unknown work_type')
        if target and spec['work_type'] != 'component_verification':
            raise ValueError('Independent review requires verification regardless of component/candidate binding')
    spec['scope_mode']=p.get('scope_mode','review' if target else 'write')
    if spec['scope_mode'] not in ('read','write','test','review','integrate'):
        raise ValueError('Unknown scope_mode')
    if target and spec['scope_mode']!='review':raise ValueError('Review target requires review scope_mode')
    units=p.get('scope_units',[spec['scope_key']])
    if not isinstance(units,list) or not units or any(not isinstance(u,str) or not u.strip() or u.strip() in ('*','all',p['task']) for u in units):
        raise ValueError('CONCRETE_SCOPE_UNITS_REQUIRED: component/interface/output IDs, never whole task')
    spec['scope_units']=sorted(set(' '.join(u.casefold().split()) for u in units))
    spec['scope_units_explicit']='scope_units' in p
    spec['parallel_to']=p.get('parallel_to',[])
    if not isinstance(spec['parallel_to'],list) or any(not isinstance(i,str) for i in spec['parallel_to']):raise ValueError('PARALLEL_WORK_ID_LIST_REQUIRED')
    for ref in spec['parallel_to']:
        existing=c.execute('SELECT task FROM work WHERE id=?',(ref,)).fetchone()
        if not existing or existing[0]!=p['task']:raise ValueError('PARALLEL_SCOPE_SAME_TASK_REQUIRED')
    spec['parent_work']=p.get('parent_work')
    spec['basis']=p.get('basis',[])
    if not isinstance(spec['basis'],list) or any(not isinstance(ref,str) for ref in spec['basis']):raise ValueError('PUBLIC_BASIS_ID_LIST_REQUIRED')
    if any(b.published(c,ref)['task']!=p['task'] for ref in spec['basis']):raise ValueError('BASIS_TASK_MISMATCH')
    inputs_ready(b,c,spec['inputs'],p['task'],b.turn(c,tid)['worker'])
    if strict and spec['work_type']=='repair':
        from delivery import validate_repair_basis
        validate_repair_basis(b,c,[b.published(c,r['id']) for r in spec['inputs']],p['task'],allow_pending_turn=tid)
    if spec['parent_work']:
        parent=c.execute('SELECT * FROM work WHERE id=?',(spec['parent_work'],)).fetchone()
        if not parent or parent['task']!=p['task']:raise ValueError('PARENT_TASK_MISMATCH')
    for row in c.execute('SELECT w.id,s.spec FROM work w JOIN work_specs s ON s.work_id=w.id WHERE w.task=?',(p['task'],)):
        previous=json.loads(row['spec'])
        if recovery.failed_scope(c,row['id']) and (
                previous.get('scope_mode')==spec.get('scope_mode') and
                previous.get('scope_units')==spec.get('scope_units') and
                sorted(previous.get('inputs',[]),key=lambda x:(x['id'],x['version']))==sorted(spec.get('inputs',[]),key=lambda x:(x['id'],x['version'])) and
                ' '.join(previous.get('expected_output','').casefold().split())==' '.join(spec['expected_output'].casefold().split())):
            raise ValueError('FAILED_ORIGINAL_SCOPE_NO_RENAME_RETRY')
        if previous['scope_key']==spec['scope_key']:
            raise ValueError('OUTPUT_SCOPE_EXISTS: reuse or reopen '+row['id'])
    c.execute('INSERT INTO work_specs VALUES(?,?)',(wid,json.dumps(spec)))

def fingerprint(b,c,work,spec):
    ws=work_spec(c,work['id'])
    return digest({'task':work['task'],'scope':ws.get('scope_key',work['description'].strip().casefold()),
                   'target':work['target'],'inputs':sorted(spec['inputs'],key=lambda ref:(ref['id'],ref['version'])),
                   'evidence':b.meta(c,'reopen_evidence_'+work['id'])})

def valid_for(b,c,t,w,check_issuer=True):
    if recovery.failed_scope(c,t['work_id']):return False
    if t['recipient'] not in (None,w):return False
    if t['kind'] in ('open','invitation') and t['issuer']==w:return False
    if check_issuer and t['created_turn']:
        row=c.execute('SELECT state FROM turns WHERE id=?',(t['created_turn'],)).fetchone()
        if not row or row['state']!='COMMITTED':return False
    work=c.execute('SELECT * FROM work WHERE id=?',(t['work_id'],)).fetchone()
    if not work or work['recipient'] not in (None,w):return False
    ws=work_spec(c,work['id'])
    if ws.get('inventory_kind'):
        import public_review_inventory
        if ws['inventory_kind']==public_review_inventory.KIND:
            if not public_review_inventory.valid(b,c,work,ws,t,w):return False
        else:
            candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
            retained_review=t['kind']=='continuation' and work['target'] and work['state']=='CLAIMED' and work['owner']==w
            if (candidate[0] if candidate else None)!=ws.get('candidate_delivery') and not retained_review:return False
            if ws['inventory_kind']=='initial' and c.execute('SELECT 1 FROM deliveries WHERE task=?',(work['task'],)).fetchone():return False
    if 'fingerprint' in t.keys() and t['fingerprint']!=fingerprint(b,c,work,json.loads(t['spec'])):return False
    if work['state']!='OPEN' and not (t['kind']=='continuation' and work['state']=='CLAIMED' and work['owner']==w):return False
    if w in b.meta(c,'excluded_'+work['id'],[]):return False
    if work['target']:
        import public_review_inventory
        source=b.published(c,work['target'])
        planning_own=(not check_issuer and t['created_turn'] and source['payload'].get('turn_id')==t['created_turn']
                      and source['worker']==t['issuer'])
        if not planning_own and not public_review_inventory.source_ready(b,c,source,fail_unknown=True):return False
        if w in b.published(c,work['target'])['lineage']:return False
        candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
        if ws.get('review_binding')!='component' and candidate and candidate[0]!=work['target'] and not (t['kind']=='continuation' and work['state']=='CLAIMED' and work['owner']==w):return False
    try:
        refs=json.loads(t['spec'])['inputs']
        inputs_ready(b,c,refs,work['task'])
        if ws.get('work_type')=='repair' or ws.get('inventory_kind','').startswith('repair-'):
            from delivery import validate_repair_basis
            validate_repair_basis(b,c,[b.published(c,r['id']) for r in refs],work['task'],
                                  allow_pending_turn=t['created_turn'] if not check_issuer else None)
    except (ValueError,KeyError,TypeError):return False
    return True

def scope_conflicts(b,c,work):
    ws=work_spec(c,work['id'])
    units=set(ws.get('scope_units',[])); mode=ws.get('scope_mode')
    if not units or mode not in ('write','integrate'):return []
    conflicts=[]
    for other in c.execute("SELECT * FROM work WHERE task=? AND id!=? AND (state='CLAIMED' OR EXISTS (SELECT 1 FROM work_tickets t WHERE t.work_id=work.id AND t.state IN ('RESERVED','ACTIVE')))",(work['task'],work['id'])):
        os=work_spec(c,other['id'])
        if os.get('scope_mode') in ('write','integrate') and units & set(os.get('scope_units',[])):
            conflicts.append(other['id'])
    return conflicts


def available_for(b,c,t,w):
    """Occupancy checks shared by dispatch and private pre-commit feedback."""
    if not recovery.ticket_allowed(c,t,w):return False
    if host_repair_waits(b,c,t):return False
    if scope_conflicts(b,c,c.execute('SELECT * FROM work WHERE id=?',(t['work_id'],)).fetchone()):return False
    if c.execute("SELECT 1 FROM turns WHERE worker=? AND state='RUNNING'",(w,)).fetchone():return False
    held=c.execute("SELECT id FROM work WHERE owner=? AND state='CLAIMED'",(w,)).fetchone()
    if held and not (t['kind']=='continuation' and held[0]==t['work_id']):return False
    return not c.execute("SELECT 1 FROM work_tickets WHERE recipient=? AND fingerprint=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(w,t['fingerprint'])).fetchone()


def ready_for(b,c,t,w):
    """Actual dispatch always requires the issuer's committed session."""
    return valid_for(b,c,dict(t),w) and available_for(b,c,t,w)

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
        if (not owner_turn or owner_turn[0]!='COMMITTED') and not recovery.reviewed_work(c,work['id']) and not (kind=='continuation' and recovery.continuation_allowed(c,tid,work['id'],issuer)):raise ValueError('WORK_NOT_PUBLIC_YET')
    if kind=='continuation':
        if c.execute("SELECT 1 FROM next_work_requests WHERE turn_id=? AND state='PENDING_COMMIT'",(tid,)).fetchone():
            raise ValueError('ONE_NEXT_WORK_CHOICE: an existing offer is already selected')
        held=c.execute("SELECT id FROM work WHERE owner=? AND state='CLAIMED'",(issuer,)).fetchone()
        if held and held[0]!=work['id']:raise ValueError('FINISH_OR_RELEASE_HELD_SCOPE_BEFORE_SWITCHING')
        evidence=any(json.loads(row[0]).get('turn_id')==tid for row in c.execute("SELECT payload FROM events WHERE kind IN ('DELIVERY','SOURCE_READ')"))
        for row in c.execute("SELECT request FROM journal WHERE turn_id=? AND state='DONE'",(tid,)):
            request=json.loads(row[0])
            if request.get('tool')=='coding':evidence=True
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

def plan(b,busy=(),available_workers=None):
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        reconcile(self_board=b,c=c)
        loads={r[0]:r[1] for r in c.execute('SELECT worker,COUNT(*) FROM turns GROUP BY worker')}
        occupied={r[0] for r in c.execute("SELECT recipient FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')")}
        free=(set(range(1,33)) if available_workers is None else set(available_workers))-set(busy)-occupied
        rows=list(c.execute("SELECT rowid,* FROM work_tickets WHERE state='PENDING' ORDER BY CASE WHEN kind IN ('invitation','continuation') THEN 0 ELSE 1 END,rowid"))
        preferred=workflows.preferences(c)
        result={}
        choices={}
        def assign(ticket,seen):
            # A greedy choice can strand the last ticket on its own issuer even
            # though a full matching exists. Reassign only within this plan;
            # existing RESERVED/ACTIVE tickets never move.
            candidates=choices[ticket['id']]
            ordered=[w for w in candidates if w not in result]+[w for w in candidates if w in result]
            for w in ordered:
                if w in seen:continue
                seen.add(w)
                if w not in result or assign(result[w],seen):
                    result[w]=ticket;return True
            return False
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
            choices[t['id']]=sorted(candidates,key=lambda x:((x,t['id']) not in preferred,loads.get(x,0),x))
            assign(t,set())
        return result

def reserve(b,worker,ticket,tid):
    with b.connect() as c:
        c.execute('BEGIN IMMEDIATE')
        row=c.execute("SELECT * FROM work_tickets WHERE id=? AND state='PENDING'",(ticket,)).fetchone()
        if not row or not ready_for(b,c,row,worker):return None
        if c.execute("SELECT 1 FROM work_tickets WHERE state IN ('RESERVED','ACTIVE') AND (work_id=? OR recipient=?)",(row['work_id'],worker)).fetchone():return None
        c.execute("UPDATE work_tickets SET state='RESERVED',recipient=?,consumed_turn=? WHERE id=?",(worker,tid,ticket))
        # A choice is for the next admission only. If matching assigns another
        # eligible offer, do not carry the old preference into later sessions.
        c.execute("UPDATE next_work_requests SET state='SUPERSEDED_BY_ADMISSION' WHERE worker=? AND ticket_id!=? AND state='AVAILABLE'",(worker,ticket))
        c.execute("UPDATE next_work_requests SET state=CASE WHEN worker=? THEN 'FULFILLED' ELSE 'TAKEN_BY_OTHER' END WHERE ticket_id=? AND state='AVAILABLE'",(worker,ticket))
        admission={'ticket_id':ticket,'work_id':row['work_id'],'issuer':row['issuer'],'kind':row['kind'],'spec':json.loads(row['spec'])}
        event(b,c,'reserve',ticket,tid,{'worker':worker,**admission})
        return admission

def activate(b,c,tid,w,ticket):
    row=c.execute("SELECT * FROM work_tickets WHERE id=? AND state='RESERVED' AND consumed_turn=? AND recipient=?",(ticket,tid,w)).fetchone()
    if row and valid_for(b,c,row,w) and (host_repair_waits(b,c,row) or scope_conflicts(b,c,c.execute('SELECT * FROM work WHERE id=?',(row['work_id'],)).fetchone()) or not recovery.ticket_allowed(c,row,w)):
        # An overlap discovered after reservation consumes no session and loses no demand.
        recipient=None if row['kind'] in ('host','open') else row['recipient']
        c.execute("UPDATE work_tickets SET state='PENDING',recipient=?,consumed_turn=NULL WHERE id=?",(recipient,ticket))
        event(b,c,'defer_before_model',ticket,tid,{'reason':'policy_scope_held' if not recovery.ticket_allowed(c,row,w) else 'concrete_scope_temporarily_busy'})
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
    if recovery.failed_scope(c,wid):raise ValueError('FAILED_ORIGINAL_SCOPE_NO_REPLAY')
    proposed=c.execute('SELECT * FROM work WHERE id=?',(wid,)).fetchone()
    if proposed and scope_conflicts(b,c,proposed):raise ValueError('SCOPE_UNIT_BUSY: '+','.join(scope_conflicts(b,c,proposed)))
    ws=work_spec(c,wid)
    if ws.get('inventory_kind','').startswith('repair-') and c.execute("SELECT 1 FROM work WHERE id=? AND state='OPEN'",(wid,)).fetchone() and host_repair_waits(b,c,{'kind':'host','work_id':wid}):raise ValueError('HOST_REPAIR_WAITING_FOR_PEER: inspect list_work availability; execute an independent scope only if justified')
    recovering=admitted(c,tid)
    if not (recovering and recovering['kind']=='recovery') and ws.get('inventory_kind') and c.execute("SELECT 1 FROM work WHERE id=? AND state='OPEN'",(wid,)).fetchone() and not valid_for(b,c,{'work_id':wid,'recipient':None,'issuer':None,'kind':'host','created_turn':None,'spec':json.dumps({'inputs':ws.get('inputs',[])})},w):raise ValueError('STALE_OR_INELIGIBLE_HOST_SCOPE')
    bound=c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(wid,)).fetchone()
    if bound and (bound['recipient']!=w or bound['consumed_turn']!=tid):raise ValueError('WORK_RESERVED_FOR_INVITEE')
    if b.meta(c,'ticket_dispatch',False):
        ticket=admitted(c,tid)
        if ticket and ticket['work_id']!=wid:raise ValueError('EXECUTE_ADMITTED_SCOPE_OR_DECLINE')
        if b.meta(c,'admitted_'+tid) and not ticket:raise ValueError('TICKET_CLOSED_NO_UNRELATED_WORK')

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
            if r['state'] in recovery.FAILED_STATES or recovery.technical_failure.settled_record(r):continue
            if r['state']!='COMMITTED':raise RuntimeError('UNRESOLVED_TURN')
            if r['first_activation']:continue
            aid=r.get('admission_ticket');assert aid,'MISSING_ADMISSION_TICKET'
            t=c.execute('SELECT * FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
            assert t and t['recipient']==r['worker'] and t['consumed_turn']==r['id'],'TICKET_TURN_BINDING'
            assert json.loads(t['spec'])==aid['spec'],'IMMUTABLE_TICKET_SPEC'
            ev=list(c.execute('SELECT kind FROM ticket_events WHERE ticket=? AND turn_id=? ORDER BY id',(t['id'],r['id'])))
            kinds=[x[0] for x in ev];assert kinds.index('reserve')<kinds.index('activate'),'RESERVE_BEFORE_ACTIVATE'
            assert t['state'] in ('CLOSED_DELIVERED','CLOSED_NO_DELIVERY','REJECTED','CONTINUED'),'TICKET_NOT_CLOSED'
            if t['created_turn']:assert c.execute('SELECT state FROM turns WHERE id=?',(t['created_turn'],)).fetchone()[0]=='COMMITTED'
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


def coordination_overview(b,c):
    """Public workload only: helps a productive worker inspect cross-task gaps.

    Reading this snapshot creates no work, invitation, reservation or wake.
    Availability is advisory; normal dispatch revalidates all eligibility.
    """
    running={r[0] for r in c.execute("SELECT worker FROM turns WHERE state='RUNNING'")}
    held={r[0] for r in c.execute("SELECT DISTINCT owner FROM work WHERE state='CLAIMED'")}
    bound={r[0] for r in c.execute("SELECT recipient FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')")}
    tasks={k:{'task':k,'work_states':{},'active_workers':[],'live_ticket_count':0,'candidate':None}
           for k in b.meta(c,'tasks',{})}
    for r in c.execute('SELECT task,state,COUNT(*) FROM work GROUP BY task,state'):
        if r[0] in tasks:tasks[r[0]]['work_states'][r[1]]=r[2]
    for r in c.execute("SELECT DISTINCT task,owner FROM work WHERE state='CLAIMED' ORDER BY owner"):
        if r[0] in tasks and r[1] in running:tasks[r[0]]['active_workers'].append(r[1])
    for r in c.execute("SELECT w.task,COUNT(*) FROM work_tickets t JOIN work w ON w.id=t.work_id WHERE t.state IN ('PENDING','RESERVED','ACTIVE') GROUP BY w.task"):
        if r[0] in tasks:tasks[r[0]]['live_ticket_count']=r[1]
    for r in c.execute('SELECT task,delivery,version FROM designated'):
        if r[0] in tasks:tasks[r[0]]['candidate']={'delivery':r[1],'version':r[2]}
    for task in tasks.values():
        scopes=[]
        for row in c.execute("SELECT * FROM work WHERE task=? AND state IN ('OPEN','CLAIMED','BLOCKED') ORDER BY rowid DESC",(task['task'],)):
            issuer=c.execute('SELECT state FROM turns WHERE id=?',(row['issuer_turn'],)).fetchone() if row['issuer_turn'] else None
            if row['issuer_turn'] and (not issuer or issuer[0]!='COMMITTED') and not recovery.reviewed_work(c,row['id']):continue
            ws=work_spec(c,row['id'])
            scopes.append({'work_id':row['id'],'state':row['state'],'owner':row['owner'],'work_type':ws.get('work_type'),
                'availability':availability(b,c,row),
                'expected_output':ws.get('expected_output',row['description'])[:600],'interfaces':ws.get('interfaces','')[:800],
                'review_target':row['target'],'inputs':ws.get('inputs',[]),'parent_work':ws.get('parent_work'),
                'scope_mode':ws.get('scope_mode'),'scope_units':ws.get('scope_units',[]),'parallel_to':ws.get('parallel_to',[])})
        # Unoffered scopes must not disappear behind a long list of owned scopes.
        scopes.sort(key=lambda x:x['availability']['state']!='open_without_offer')
        task['public_scopes']=scopes[:6];task['more_public_scopes']=len(scopes)>6
        task['unoffered_work_ids']=[x['work_id'] for x in scopes if x['availability']['state']=='open_without_offer']
        task['failed_scope_count']=sum(recovery.failed_scope(c,r[0]) for r in c.execute('SELECT id FROM work WHERE task=?',(task['task'],)))
    available=[w for w in range(1,33) if w not in running|held|bound and not recovery.blocked_worker(c,w)]
    return {'idle_available_workers':available,'tasks':list(tasks.values()),
            'meaning':'Inspect same-task and cross-task gaps early in this productive session and after publishing. A HOST prefix does not mean queued: only live_tickets establishes an offer or binding. open_without_offer has no scheduled worker. Failed original scopes are terminal and cannot be reoffered or renamed for retry. Distinct independent work on the same task remains possible. Do not invent work to fill slots.',
            'ownership_rule':'A claimed repair owns only its declared scope. It does not cover other component, test, verification or integration gaps in this task.',
            'parallel_gap_check':['unimplemented independent component','boundary or regression tests on published inputs','independent review of a published component','composition or end-to-end checks on published components'],
            'automatic_wake':False}


def handoff_status(b,c,tid):
    """Private actionable feedback; never an implicit wake or a new work quota."""
    unoffered=[r[0] for r in c.execute("SELECT id FROM work w WHERE issuer_turn=? AND state='OPEN' AND NOT EXISTS (SELECT 1 FROM work_tickets t WHERE t.work_id=w.id AND t.state IN ('PENDING','RESERVED','ACTIVE'))",(tid,))]
    overview=coordination_overview(b,c)
    # Only established workers can receive an immediate successor session.
    established={r[0] for r in c.execute('SELECT DISTINCT worker FROM turns')}
    idle=set(overview['idle_available_workers']) & established
    offers=[]
    for row in c.execute("SELECT * FROM work_tickets WHERE created_turn=? AND state='PENDING' AND kind IN ('open','invitation')",(tid,)):
        peers=[w for w in sorted(idle) if valid_for(b,c,dict(row),w,False) and available_for(b,c,row,w)]
        if peers:offers.append({'ticket_id':row['id'],'work_id':row['work_id'],'eligible_idle_workers':peers})
    # Merely reading the task statement is not a completed work milestone.
    recorded=bool(c.execute("SELECT 1 FROM events WHERE json_extract(payload,'$.turn_id')=? "
                            "AND kind IN ('DELIVERY','SOURCE_READ') "
                            "AND COALESCE(json_extract(payload,'$.kind'),'')!='public_task' LIMIT 1",(tid,)).fetchone())
    if not recorded:
        for r in c.execute("SELECT request,response FROM journal WHERE turn_id=? AND state='DONE'",(tid,)):
            if json.loads(r['request']).get('tool')!='coding':continue
            native=json.loads(r['response'])
            # Native delivery success also wraps rejected tool inputs. Only a
            # completed business operation can justify this advisory milestone.
            if native.get('success') is not True:continue
            for item in native.get('contentItems',[]):
                if item.get('type')!='inputText':continue
                try:result=json.loads(item['text'])
                except (KeyError,TypeError,ValueError):continue
                if isinstance(result,dict) and result.get('ok') is True:recorded=True
            if recorded:break
    release={'peer_offers_waiting_for_your_commit':offers,'useful_work_recorded':recorded,
             'commit_can_release_peer_work':bool(offers and recorded),'automatic_commit':False,'automatic_wake':False,
             'instruction':'If useful work is complete enough to hand off and these exact independent offers are ready, commit promptly before starting an unrelated long test. Preserve unfinished owned work with one concrete self-continuation, or publish/release it. This hint does not make an uncommitted offer executable, require an invitation quota, or extend a deadline.'}
    return {'unoffered_open_work':unoffered,'meaning':'These proposals cannot wake a peer. If still useful, issue an explicit offer; supersede obsolete work. Do not invent work to fill slots.',
            'coordination_overview':overview,'next_work':workflows.next_work_view(b,c,tid),'release_on_commit':release}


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
        if (not t or t[0]!='COMMITTED') and not recovery.reviewed_work(c,replacement['id']):raise ValueError('REPLACEMENT_NOT_PUBLIC')
    if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(old['id'],)).fetchone():raise ValueError('BOUND_SCOPE_CANNOT_BE_SUPERSEDED')
    c.execute("UPDATE work SET state='SUPERSEDED',owner=NULL,lease=NULL WHERE id=?",(old['id'],))
    c.execute("UPDATE work_tickets SET state='CANCELLED',closure='worker_superseded' WHERE work_id=? AND state='PENDING'",(old['id'],))
    b.event(c,'WORK_SUPERSEDED',{'work_id':old['id'],'replacement_work':replacement['id'],'worker':worker,'turn_id':tid,'reason':p['reason']})
    return {'superseded':old['id'],'replacement_work':replacement['id'],'automatic_wake':False}


def repair_covered(b,c,task,failure,offered_only=False):
    """Defer broad host repair while an executable peer scope consumes that FAIL."""
    for work in c.execute("SELECT * FROM work WHERE task=? AND issuer_turn IS NOT NULL AND target IS NULL AND state IN ('OPEN','CLAIMED')",(task,)):
        ws=work_spec(c,work['id'])
        if ws.get('scope_mode') in ('read','test','review') or ws.get('work_type') in ('construction','component_verification','system_integration'):continue
        refs={r['id'] for r in ws.get('inputs',[])}|set(ws.get('basis',[]))
        if failure not in refs:continue
        issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not issuer or issuer[0] not in ('RUNNING','COMMITTED')) and not recovery.reviewed_work(c,work['id']):continue
        if work['state']=='CLAIMED' or (issuer[0]=='RUNNING' and not offered_only):return True
        for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)):
            if any(valid_for(b,c,t,w) for w in range(1,33)):return True
    return False


def reconcile(self_board,c):
    b=self_board
    # Normalize legacy pre-claim orphan states without generating any new offer.
    for r in list(c.execute("SELECT id FROM work WHERE state IN ('OPEN','BLOCKED')")):
        if recovery.failed_scope(c,r['id']):
            state='TECHNICAL_FAILED' if recovery.technical_failure.failed_scope(c,r['id']) else 'POLICY_FAILED'
            c.execute("UPDATE work SET state=?,owner=NULL,lease=NULL WHERE id=?",(state,r['id']))
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='failed_original_scope' WHERE work_id=? AND state='PENDING'",(r['id'],))
    # Retire only demonstrably obsolete, unbound host inventory. No semantic guess
    # about arbitrary worker scope text and no automatic reoffer of declined work.
    for work in list(c.execute("SELECT * FROM work WHERE state='OPEN' AND issuer_turn IS NULL")):
        if c.execute("SELECT 1 FROM work_tickets WHERE work_id=? AND state IN ('RESERVED','ACTIVE')",(work['id'],)).fetchone():continue
        ws=work_spec(c,work['id']);kind=ws.get('inventory_kind')
        if not kind:continue
        import public_review_inventory
        if kind==public_review_inventory.KIND:
            stale=public_review_inventory.retired(b,c,work,ws)
        else:
            candidate=c.execute('SELECT delivery FROM designated WHERE task=?',(work['task'],)).fetchone()
            stale=(candidate[0] if candidate else None)!=ws.get('candidate_delivery')
            stale=stale or (kind=='initial' and bool(c.execute('SELECT 1 FROM deliveries WHERE task=?',(work['task'],)).fetchone()))
        # Ownership is temporary. Keep exact-failure demand pending so release/blocked
        # work cannot strand an already issued opportunity. Only a stale candidate retires it.
        if not stale:continue
        reason='obsolete_host_inventory'
        c.execute("UPDATE work SET state='SUPERSEDED' WHERE id=?",(work['id'],))
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure=? WHERE work_id=? AND state='PENDING'",(reason,work['id']))
        b.event(c,'HOST_SCOPE_RETIRED',{'work_id':work['id'],'reason':reason})


def peer_repair_blockers(b,c,task,failure=None):
    """Only the exact requested failure may hold its broad host investigation.

    Different failures are not presumed overlapping merely because the task matches.
    Explicit shared mutation units are checked separately at every dispatch/claim.
    """
    blockers=[]
    for work in c.execute("SELECT * FROM work WHERE task=? AND issuer_turn IS NOT NULL AND target IS NULL AND state IN ('OPEN','CLAIMED')",(task,)):
        issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone()
        if (not issuer or issuer[0] not in ('RUNNING','COMMITTED')) and not recovery.reviewed_work(c,work['id']):continue
        ws=work_spec(c,work['id'])
        if ws.get('scope_mode') in ('read','test','review') or ws.get('work_type') in ('construction','component_verification','system_integration'):continue
        refs={x['id'] for x in ws.get('inputs',[])}|set(ws.get('basis',[]))
        if failure is not None and failure not in refs:continue
        if not any(any(x['type']=='review' and x['data']['verdict']=='FAIL' for x in b.published(c,ref)['payload']['results']) for ref in refs):continue
        active=work['state']=='CLAIMED' and c.execute("SELECT 1 FROM turns WHERE worker=? AND state='RUNNING'",(work['owner'],)).fetchone()
        pending=any(any(valid_for(b,c,t,w,False) for w in range(1,33)) for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],)))
        if active or pending:blockers.append(work['id'])
    return blockers


def host_repair_waits(b,c,t):
    if t['kind']!='host':return []
    work=c.execute('SELECT * FROM work WHERE id=?',(t['work_id'],)).fetchone()
    if not work or not work_spec(c,work['id']).get('inventory_kind','').startswith('repair-'):return []
    return peer_repair_blockers(b,c,work['task'],work_spec(c,work['id'])['inventory_kind'][len('repair-'):])


def availability(b,c,work):
    issuer=c.execute('SELECT state FROM turns WHERE id=?',(work['issuer_turn'],)).fetchone() if work['issuer_turn'] else None
    public=not work['issuer_turn'] or (issuer is not None and issuer[0]=='COMMITTED') or recovery.reviewed_work(c,work['id'])
    tickets=[{k:t[k] for k in ('id','kind','state','issuer','recipient')} for t in c.execute("SELECT * FROM work_tickets WHERE work_id=? AND state IN ('PENDING','RESERVED','ACTIVE')",(work['id'],))]
    failed=recovery.failed_scope(c,work['id'])
    if failed:state='failed_original_scope_no_replay'
    elif not public:state='awaiting_issuer_commit' if issuer and issuer[0]=='RUNNING' else 'issuer_not_committed'
    elif work['state']!='OPEN':state=work['state'].lower()
    elif tickets:state='already_offered_or_bound'
    else:state='open_without_offer'
    waits=host_repair_waits(b,c,{'kind':'host','work_id':work['id']}) if work['issuer_turn'] is None else []
    return {'state':state,'issuer_state':issuer[0] if issuer else None,'public_for_handoff':public and not failed,'live_tickets':tickets,'waiting_for_peer_repairs':waits,'waiting_for_scope_units':scope_conflicts(b,c,work),'ownership_scope':'concrete_output_only','snapshot_only':True,'is_queued':bool(tickets) and not failed,'may_offer_existing_scope':state=='open_without_offer'}
