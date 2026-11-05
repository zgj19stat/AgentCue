"""Concrete open or directed work tickets. Reserve only before dispatch; no timed wake.
Tickets are structural demand, never proof of semantic usefulness or competence.
"""
import hashlib,json,uuid
from demand import solution_participation_questions


def packed(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def digest(x):return hashlib.sha256(packed(x).encode()).hexdigest()
SCHEMA='''CREATE TABLE IF NOT EXISTS work_tickets(
 id TEXT PRIMARY KEY,issuer INTEGER,recipient INTEGER,kind TEXT,created_call TEXT,
 created REAL,spec TEXT,fingerprint TEXT,state TEXT,consumed_call TEXT,closure TEXT);
CREATE TABLE IF NOT EXISTS ticket_events(id INTEGER PRIMARY KEY,at REAL,kind TEXT,ticket TEXT,call_id TEXT,data TEXT);
CREATE TABLE IF NOT EXISTS worker_plans(call_id TEXT PRIMARY KEY,worker INTEGER,continuation TEXT,mode TEXT);
'''

def event(board,c,kind,ticket,call,data):
    c.execute('INSERT INTO ticket_events(at,kind,ticket,call_id,data) VALUES(?,?,?,?,?)',(board.now(c),kind,ticket,call,packed(data)))

def words(x,name):
    if not isinstance(x,str) or not x.strip() or len(x)>4000:raise ValueError('TICKET_TEXT_REQUIRED:'+name)
    return x

def review_done(c,target,version,recipient=None):
    setting=c.execute("SELECT value FROM meta WHERE key='quality_backlog'").fetchone()
    multi=bool(setting and json.loads(setting[0]))
    if not multi:return bool(c.execute("SELECT 1 FROM answer_checks WHERE target_attempt=? AND target_version=? AND verdict IN ('PASS','FAIL')",(target,version)).fetchone())
    if recipient is not None and c.execute("SELECT 1 FROM reviews WHERE target_attempt=? AND target_version=? AND reviewer=?",(target,version,recipient)).fetchone():return True
    n=c.execute("SELECT COUNT(DISTINCT r.reviewer) FROM reviews r JOIN answer_checks a ON a.id=r.id WHERE a.target_attempt=? AND a.target_version=? AND a.verdict IN ('PASS','FAIL')",(target,version)).fetchone()[0]
    return n >= (2 if multi else 1)

def live_entry(c,entry,recipient,for_issue=False):
    """No semantic oracle. Recheck exact unresolved task/version and active claim."""
    row=c.execute("SELECT value FROM meta WHERE key='quarantined_artifacts'").fetchone()
    quarantined=set(json.loads(row[0])) if row else set()
    if entry['kind']=='task':
        t=c.execute('SELECT * FROM tasks WHERE id=?',(entry['task_id'],)).fetchone()
        if not t or t['question']!=entry['question']:return False
        if t['state'] not in ('OPEN','FAIL') and not (for_issue and t['state']=='CLAIMED' and t['owner']==recipient):return False
        spec=json.loads(t['specification'])
        import answer_closure
        if answer_closure.stale(c,t):return False
        if answer_closure.enabled(c) and spec.get('purpose')=='first_answer' and not any(c.execute('SELECT 1 FROM attempts WHERE id=? AND worker!=?',(v['id'],recipient)).fetchone() for v in entry['inputs']):return False
        if entry['function']!=t['operation']:return False
        if spec.get('purpose')=='first_answer' and c.execute('SELECT 1 FROM finals WHERE question=?',(t['question'],)).fetchone():return False
        if c.execute("SELECT 1 FROM tasks WHERE question=? AND state='CLAIMED' AND owner!=? AND operation=?",(t['question'],recipient,entry['function'])).fetchone():return False
        for v in entry['inputs']:
            a=c.execute("SELECT version,state FROM attempts WHERE id=?",(v['id'],)).fetchone()
            if v['id'] in quarantined or not a or a['state']!='PUBLISHED' or a['version']!=v['version']:return False
        return True
    t=c.execute('SELECT * FROM finals WHERE question=?',(entry['question'],)).fetchone()
    if entry['target_attempt'] in quarantined or not t or t['attempt_id']!=entry['target_attempt'] or t['version']!=entry['target_version']:return False
    if entry['question'] in solution_participation_questions(c,recipient):return False
    a=c.execute('SELECT worker FROM attempts WHERE id=?',(t['attempt_id'],)).fetchone()
    if not a or a['worker']==recipient:return False
    if not entry.get('challenge') and review_done(c,t['attempt_id'],t['version'],recipient):return False
    for row in c.execute("SELECT specification FROM tasks WHERE question=? AND state='CLAIMED'",(entry['question'],)):
        spec=json.loads(row[0])
        if spec.get('purpose')=='review' and spec.get('target_attempt')==t['attempt_id']:return False
    return True

def scope_key(e):
    return ('task',e['question'],e['function']) if e['kind']=='task' else ('review',e['question'],e['target_attempt'],e['target_version'])

def validate_spec(board,c,spec,recipient,kind):
    if not isinstance(spec,dict) or set(spec)!={'entries','reason','partner_basis','expected_output','singleton_exception','summary_use'}:raise ValueError('TICKET_SPEC_FIELDS')
    for k in ['reason','partner_basis','expected_output']:words(spec[k],k)
    board.check_summary_choice(c,spec['summary_use'],worker=board.w)
    if kind=='continuation':
        evidence=c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind IN ('source','source_excerpt','search','artifact') LIMIT 1",(board.call,)).fetchone()
        attempted=any(json.loads(x[0]).get('call_id')==board.call for x in c.execute("SELECT payload FROM events WHERE kind IN ('ACT_START','DELIVERY')"))
        if not evidence and not attempted:raise ValueError('CONTINUATION_REQUIRES_RECORDED_WORK')

    es=spec['entries']
    if not isinstance(es,list) or not 1<=len(es)<=3:raise ValueError('TICKET_BATCH_1_TO_3')
    for e in es:
        if not isinstance(e,dict) or e.get('question') not in board.items:raise ValueError('TICKET_QUESTION')
        if e.get('kind')=='task':
            if set(e)!={'kind','question','task_id','function','inputs'} or not isinstance(e['task_id'],str):raise ValueError('TICKET_TASK_FIELDS')
            if e['function'] not in ['extract','compare','inference']:raise ValueError('REVIEW_REQUIRES_EXACT_FINAL')
            if not isinstance(e['inputs'],list):raise ValueError('TICKET_INPUTS')
            task=c.execute('SELECT specification FROM tasks WHERE id=?',(e['task_id'],)).fetchone()
            if not task:raise ValueError('TICKET_TASK_MISSING')
            expected=json.loads(task[0]).get('inputs') or []
            for v in e['inputs']:
                if not isinstance(v,dict) or set(v)!={'id','version'} or not isinstance(v['id'],str) or type(v['version']) is not int:raise ValueError('TICKET_INPUT_VERSION')
                a=board.published(c,v['id'])
                if a['version']!=v['version']:raise ValueError('TICKET_STALE_INPUT')
                if a['worker']!=board.w:board.require_read(c,a)
            if sorted(v['id'] for v in e['inputs'])!=sorted(expected):raise ValueError('TICKET_INPUT_TASK_MISMATCH')
        elif e.get('kind')=='review':
            if set(e)!={'kind','question','function','target_attempt','target_version','challenge'} or e['function']!='review' or not isinstance(e['target_attempt'],str) or type(e['target_version']) is not int:raise ValueError('TICKET_REVIEW_FIELDS')
        else:raise ValueError('TICKET_ENTRY_KIND')
        if e['kind']=='review' and e['challenge'] is not None:words(e['challenge'],'challenge')
        candidates=range(1,33) if recipient is None else [recipient]
        if not any(live_entry(c,e,w,for_issue=True) for w in candidates):raise ValueError('TICKET_NOT_EXECUTABLE')
    if len({e['question'] for e in es})!=len(es) or len({e['function'] for e in es})!=1:raise ValueError('TICKET_DISTINCT_QUESTIONS_SAME_FUNCTION')
    if recipient is None and not any(all(live_entry(c,e,w,for_issue=True) for e in es) for w in range(1,33)):raise ValueError('NO_ELIGIBLE_BATCH_RECIPIENT')
    ex=spec['singleton_exception']
    if es[0]['function']=='review' and len(es)==1:
        if not isinstance(ex,dict) or set(ex)!={'kind','reason'} or ex['kind'] not in ['urgent','tail','other_work_blocked']:raise ValueError('SINGLE_REVIEW_REQUIRES_EXCEPTION')
        words(ex['reason'],'singleton_exception')
        if ex['kind']=='tail' and c.execute('SELECT COUNT(*) FROM finals').fetchone()[0]!=len(board.items):raise ValueError('NOT_REVIEW_TAIL')
    elif ex is not None:raise ValueError('UNNEEDED_SINGLETON_EXCEPTION')
    # Pending offers deduplicate requests, but confer no exclusive responsibility.
    keys={scope_key(e) for e in es}
    for t in c.execute("SELECT * FROM tasks WHERE state='CLAIMED'"):
        if claimed_scope(c,t) in keys and not (kind=='continuation' and t['owner']==recipient and any(e.get('task_id')==t['id'] for e in es)):raise ValueError('GAP_ALREADY_BEING_WORKED')
    for row in c.execute("SELECT * FROM work_tickets WHERE state IN ('PENDING','RESERVED','ACTIVE')"):
        if kind=='continuation' and row['state']=='ACTIVE' and row['recipient']==recipient and row['consumed_call']==board.call:continue
        if any(scope_key(e) in keys for e in protected_entries(c,row)):raise ValueError('TICKET_SCOPE_ALREADY_OFFERED')
    fp=demand_fingerprint(spec,recipient)
    if recipient is not None and declined_unchanged(c,spec,recipient):raise ValueError('UNCHANGED_REJECTED_DEMAND')
    return fp


def demand_fingerprint(spec,worker):
    return digest({'recipient':worker,'scopes':sorted(scope_key(e) for e in spec['entries']),
                   'inputs':sorted((v['id'],v['version']) for e in spec['entries'] for v in e.get('inputs',[])),
                   'challenges':[e.get('challenge') for e in spec['entries']]})

def declined_unchanged(c,spec,worker):
    fp=demand_fingerprint(spec,worker)
    return any(demand_fingerprint(json.loads(r['spec']),worker)==fp for r in c.execute(
        "SELECT spec FROM work_tickets WHERE recipient=? AND state IN ('REJECTED','CLOSED_NO_DELIVERY')",(worker,)))

def obsolete_reason(c,e,recipient):
    """Permanent scope invalidation; a temporary claim does not release ownership."""
    q=c.execute("SELECT value FROM meta WHERE key='quarantined_artifacts'").fetchone()
    quarantined=set(json.loads(q[0])) if q else set()
    if e['kind']=='task':
        t=c.execute('SELECT * FROM tasks WHERE id=?',(e['task_id'],)).fetchone()
        if not t or t['state'] not in ('OPEN','FAIL','CLAIMED'):return 'task_closed'
        spec=json.loads(t['specification'])
        import answer_closure
        if answer_closure.stale(c,t):return 'resolution_state_changed'
        if spec.get('purpose')=='first_answer' and c.execute('SELECT 1 FROM finals WHERE question=?',(e['question'],)).fetchone():return 'answer_already_submitted'
        for v in e['inputs']:
            a=c.execute('SELECT state,version FROM attempts WHERE id=?',(v['id'],)).fetchone()
            if v['id'] in quarantined or not a or a['state']!='PUBLISHED' or a['version']!=v['version']:return 'input_invalidated'
    else:
        t=c.execute('SELECT * FROM finals WHERE question=?',(e['question'],)).fetchone()
        if not t or (t['attempt_id'],t['version'])!=(e['target_attempt'],e['target_version']):return 'final_version_changed'
        if e['target_attempt'] in quarantined:return 'target_quarantined'
        if recipient is not None and e['question'] in solution_participation_questions(c,recipient):return 'recipient_participated'
        a=c.execute('SELECT worker FROM attempts WHERE id=?',(e['target_attempt'],)).fetchone()
        if not a or (recipient is not None and a['worker']==recipient):return 'recipient_is_author'
        if not e.get('challenge') and review_done(c,e['target_attempt'],e['target_version']):return 'already_reviewed'
    return None

def protected_entries(c,row):
    issuer=c.execute('SELECT state FROM calls WHERE id=?',(row['created_call'],)).fetchone()
    if not issuer or issuer['state'] not in ('RUNNING','COMMITTED'):return []
    released={tuple(x) for ev in c.execute("SELECT data FROM ticket_events WHERE ticket=? AND kind='responsibility_release'",(row['id'],)) for x in json.loads(ev[0])['scopes']}
    es=[e for e in json.loads(row['spec'])['entries'] if scope_key(e) not in released and not obsolete_reason(c,e,row['recipient'])]
    if row['state']=='PENDING' and row['issuer'] is not None:
        delivered=set()
        for done in c.execute("SELECT e.payload,t.operation FROM events e JOIN tasks t ON t.id=json_extract(e.payload,'$.task_id') WHERE e.kind='DELIVERY' AND e.at>?",(row['created'],)):
            data=json.loads(done[0]);delivered.add(('task',data['question'],done[1]))
        es=[e for e in es if scope_key(e) not in delivered]

    spec=json.loads(row['spec'])
    if row['state']=='PENDING' and es and es[0]['function']=='review' and len(es)==1 and spec['singleton_exception'] is None:return []
    return es

def refresh(board,c):
    """Cancel stale offers and release obsolete reservations without waking a model. Caller owns transaction."""
    for row in c.execute("SELECT * FROM work_tickets WHERE state IN ('PENDING','RESERVED','ACTIVE')").fetchall():
        remaining={scope_key(e) for e in protected_entries(c,row)}
        released={tuple(x) for ev in c.execute("SELECT data FROM ticket_events WHERE ticket=? AND kind='responsibility_release'",(row['id'],)) for x in json.loads(ev[0])['scopes']}
        newly={scope_key(e) for e in json.loads(row['spec'])['entries']}-remaining-released
        if newly:event(board,c,'responsibility_release',row['id'],board.call,{'scopes':sorted(newly),'reason':'scope_invalid_or_issuer_failed_or_batch_below_minimum'})
        if row['state']=='PENDING' and not remaining:
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='responsibility_invalidated' WHERE id=?",(row['id'],))
            event(board,c,'cancel',row['id'],board.call,{'reason':'responsibility_invalidated'})

def holds(c):
    for row in c.execute("SELECT * FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')"):
        for e in protected_entries(c,row):yield row,e

def responsibility_metadata(c,question=None):
    return [{'ticket_id':row['id'],'recipient':row['recipient'],'state':row['state'],
             'scope':list(scope_key(e)),'question':e['question'],'function':e['function'],
             'issuer_committed':c.execute('SELECT state FROM calls WHERE id=?',(row['created_call'],)).fetchone()[0]=='COMMITTED'} for row,e in holds(c)
            if question is None or e['question']==question]

def claimed_scope(c,t):
    if t['operation']!='review':return ('task',t['question'],t['operation'])
    spec=json.loads(t['specification']);a=c.execute('SELECT version FROM attempts WHERE id=?',(spec.get('target_attempt'),)).fetchone()
    return ('review',t['question'],spec.get('target_attempt'),a[0] if a else None)

def guard_propose(board,c,p):
    if not board.meta(c,'invitation_dispatch',False):return
    expected=p.get('expected_types')
    if not isinstance(expected,list) or not expected:return
    if expected[0]=='review':
        a=c.execute('SELECT version FROM attempts WHERE id=?',(p.get('target_attempt'),)).fetchone() if isinstance(p.get('target_attempt'),str) else None
        key=('review',p.get('question'),p.get('target_attempt'),a[0] if a else None)
    else:key=('task',p.get('question'),expected[0])
    for row,e in holds(c):
        if scope_key(e)==key:raise ValueError('RESPONSIBILITY_ALREADY_HELD:'+row['id'])
    for t in c.execute("SELECT * FROM tasks WHERE state='CLAIMED'"):
        if claimed_scope(c,t)==key:raise ValueError('DUPLICATE_ACTIVE_GAP')

def coordinate(board,c,p):
    """Charged action, also callable inside FINISH's transaction after publication.
No ticket is dispatchable until its issuing work turn COMMITs.
"""
    if not board.meta(c,'invitation_dispatch',False):raise ValueError('INVITATION_PROTOCOL_DISABLED')
    if not isinstance(p,dict) or set(p)!={'continuation','invitations'}:raise ValueError('COORDINATION_FIELDS')
    refresh(board,c)
    offers=p['invitations']
    if not isinstance(offers,list) or len(offers)>3:raise ValueError('AT_MOST_THREE_TARGETED_INVITATIONS')
    continuation=p['continuation']
    # Replanning is atomic: invalid new plan rolls back old cancellation too.
    for row in c.execute("SELECT id FROM work_tickets WHERE issuer=? AND recipient=? AND kind='continuation' AND state='PENDING'",(board.w,board.w)).fetchall():
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure='replanned' WHERE id=?",(row['id'],));event(board,c,'cancel',row['id'],board.call,{'reason':'replanned'})
    result={'continuation':None,'invitations':[]}
    entries=[]
    if continuation is not None:entries.append((board.w,'continuation',continuation))
    for o in offers:
        if not isinstance(o,dict) or set(o)!={'recipient','spec'} or (o['recipient'] is not None and (type(o['recipient']) is not int or not 1<=o['recipient']<=32 or o['recipient']==board.w)):raise ValueError('INVITATION_DISTINCT_RECIPIENT')
        if o['recipient'] is not None and any(x[0]==o['recipient'] for x in entries):raise ValueError('DUPLICATE_INVITATION_RECIPIENT')
        entries.append((o['recipient'],'open' if o['recipient'] is None else 'invitation',o['spec']))
    for recipient,kind,spec in entries:
        if c.execute("SELECT COUNT(*) FROM work_tickets WHERE recipient=? AND state='PENDING'",(recipient,)).fetchone()[0]>=3:raise ValueError('RECIPIENT_QUEUE_FULL')
        fp=validate_spec(board,c,spec,recipient,kind);tid='I-'+uuid.uuid4().hex
        c.execute('INSERT INTO work_tickets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(tid,board.w,recipient,kind,board.call,board.now(c),packed(spec),fp,'PENDING',None,None))
        event(board,c,'offer',tid,board.call,{'issuer':board.w,'recipient':recipient,'kind':kind,'spec_sha256':digest(spec),'responsibility_scopes':sorted(scope_key(e) for e in spec['entries']),'responsibility_from':'reserve'})
        board.event(c,'WORK_OFFER',{'from':board.w,'to':recipient,'ticket_id':tid,'kind':kind})
        if kind=='continuation':result['continuation']=tid
        else:result['invitations'].append(tid)
    c.execute('INSERT OR REPLACE INTO worker_plans VALUES(?,?,?,?)',(board.call,board.w,result['continuation'],'continue' if continuation else 'sleep'))
    return result

def eligible_tickets(board,c,worker=None):
    out=[]
    occupied={scope_key(e) for row,e in holds(c)}
    for r in c.execute("SELECT t.* FROM work_tickets t JOIN calls c ON c.id=t.created_call WHERE t.state='PENDING' AND c.state='COMMITTED' ORDER BY t.created,t.id"):
        if worker is not None and r['recipient'] not in (None,worker):continue
        spec=json.loads(r['spec']); candidates=[worker] if worker is not None else ([r['recipient']] if r['recipient'] is not None else list(range(1,33)))
        by_worker={}
        for w in candidates:
            if declined_unchanged(c,spec,w):continue
            live=[e for e in protected_entries(c,r) if scope_key(e) not in occupied and live_entry(c,e,w)]
            if not live or (live[0]['function']=='review' and len(live)==1 and spec['singleton_exception'] is None):continue
            by_worker[w]=live
        if by_worker:out.append(dict(r,live_entries=next(iter(by_worker.values())),eligible_entries=by_worker))
    return out

class InvitationAdmission:
    """API-compatible trace holder. The board is authoritative for ticket state."""
    def __init__(self):self.parked={w:0 for w in range(1,33)};self.history=[];self.review_inflight=set();self.review_offers=set()
    def complete(self,worker,final,event_id):
        self.parked[worker]=event_id;self.history.append({'action':'park','worker':worker,'reason':final['continuation_assessment']['stop_reason']})
    def plan(self,workers,snapshot,busy=(),required=()):
        tickets={};reasons={};workers=set(workers)-set(busy)-set(required)
        # One concrete offer -> one selected worker, never a broadcast wake.
        # Open work uses recorded dispatch load, not a fitted competence score.
        loads=snapshot.get('worker_starts',{})
        for r in sorted(snapshot['tickets'],key=lambda r:(r['kind']=='open',r['created'],r['id'])):
            candidates=(set(r['eligible_entries']) & workers)-set(tickets)
            if not candidates:continue
            w=min(candidates,key=lambda w:(loads.get(w,0),w))
            tickets[w]=r;reasons[w]=r['kind']
        return {'eligible':set(tickets)|set(required),'reasons':reasons,'tickets':tickets}
    def dispatched(self,worker,plan,call):
        r=plan['tickets'].get(worker);self.history.append({'action':'dispatch','worker':worker,'call_id':call,'ticket_id':r['id'] if r else None,'reason':r['kind'] if r else 'initial_exploration'})
    def export(self):return {'protocol':'open_work_v2','parked':self.parked,'events':self.history}
    @classmethod
    def restore(cls,value):
        obj=cls();obj.parked={int(k):v for k,v in value['parked'].items()};obj.history=value['events'];return obj

def snapshot(board,c):
    return {'tickets':eligible_tickets(board,c),'worker_starts':{r[0]:r[1] for r in c.execute("SELECT worker,COUNT(*) FROM calls GROUP BY worker")}}

def reserve(board,c,worker,ticket_id,call):
    candidates=eligible_tickets(board,c,worker)
    r=next((x for x in candidates if x['id']==ticket_id),None)
    if not r:return None
    # Do not duplicate an active/reserved scope (including another ticket).
    live=r['eligible_entries'][worker]
    keys={scope_key(e) for e in live}
    for other,e in holds(c):
        if other['id']!=ticket_id and scope_key(e) in keys:return None
    c.execute("UPDATE work_tickets SET state='RESERVED',consumed_call=?,recipient=? WHERE id=? AND state='PENDING'",(call,worker,ticket_id))
    data={'worker':worker,'ticket_id':ticket_id,'issuer':r['issuer'],'kind':r['kind'],'entries':live,'spec_sha256':digest(json.loads(r['spec']))}
    event(board,c,'reserve',ticket_id,call,data);return data

def activate(board,c,record):
    aid=record.get('admission_ticket')
    if not aid:return True
    row=c.execute('SELECT * FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
    if not row or row['state']!='RESERVED' or row['consumed_call']!=record['id']:raise RuntimeError('TICKET_RESERVATION_BINDING')
    spec=json.loads(row['spec']);protected={scope_key(e) for e in protected_entries(c,row)}
    live=[e for e in aid['entries'] if scope_key(e) in protected and live_entry(c,e,record['worker'])]
    if not live or (live[0]['function']=='review' and len(live)==1 and spec['singleton_exception'] is None):
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure='stale_before_model_start' WHERE id=?",(row['id'],));event(board,c,'cancel_before_model',row['id'],record['id'],{});return False
    aid['entries']=live
    c.execute("UPDATE work_tickets SET state='ACTIVE' WHERE id=?",(row['id'],));event(board,c,'activate',row['id'],record['id'],aid);return True

def close(board,c,record,final=None):
    state='COMMITTED' if final is not None else 'TECHNICAL_FAILED'
    aid=record.get('admission_ticket')
    if aid:
        row=c.execute('SELECT state FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
        if row and row['state']=='ACTIVE':
            deliveries=[json.loads(x[0]) for x in c.execute("SELECT payload FROM events WHERE kind='DELIVERY'")]
            delivered=[]
            admitted_scopes={scope_key(e) for e in aid['entries']}
            for x in deliveries:
                if x.get('call_id')!=record['id']:continue
                task=c.execute('SELECT * FROM tasks WHERE id=?',(x['task_id'],)).fetchone()
                if task and claimed_scope(c,task) in admitted_scopes:delivered.append(x)
            terminal='CLOSED_DELIVERED' if delivered else 'CLOSED_NO_DELIVERY'
            if state!='COMMITTED':terminal='FAILED'
            c.execute('UPDATE work_tickets SET state=?,closure=? WHERE id=?',(terminal,packed({'accepted_works':len(delivered),'not_semantic_usefulness':True}),aid['ticket_id']))
            event(board,c,'close',aid['ticket_id'],record['id'],{'state':terminal,'accepted_works':len(delivered)})
    # Final prose never grants admission. Yield cancels own pending continuation.
    if final is None or final['continuation_assessment']['stop_reason'] in ['yield_to_team','available_work_blocked','no_supported_useful_work','unrecoverable_tool_failure'] or not final['useful_work_remaining']:
        query="SELECT id FROM work_tickets WHERE created_call=? AND state='PENDING'"+('' if final is None else " AND kind='continuation'")
        for row in c.execute(query,(record['id'],)).fetchall():
            c.execute("UPDATE work_tickets SET state='CANCELLED',closure='issuer_failed_or_sleep' WHERE id=?",(row['id'],));event(board,c,'cancel',row['id'],record['id'],{})

def read_ticket(board,c,p):
    words(p.get('ticket_id'),'ticket_id')
    r=c.execute('SELECT * FROM work_tickets WHERE id=?',(p.get('ticket_id'),)).fetchone()
    if not r:raise ValueError('NOT_TICKET_RECIPIENT')
    issuer=c.execute('SELECT state FROM calls WHERE id=?',(r['created_call'],)).fetchone()
    if r['recipient']!=board.w and not (r['state']=='PENDING' and issuer and issuer[0]=='COMMITTED'):raise ValueError('NOT_TICKET_RECIPIENT')
    board.read(c,'work_ticket',r['id']);return dict(r,spec=json.loads(r['spec']))

def decline(board,c,p):
    words(p.get('ticket_id'),'ticket_id')
    words(p.get('reason'),'decline_reason')
    r=c.execute('SELECT * FROM work_tickets WHERE id=?',(p.get('ticket_id'),)).fetchone()
    if not r or r['recipient']!=board.w or r['state'] not in ['PENDING','ACTIVE'] or (r['state']=='ACTIVE' and r['consumed_call']!=board.call):raise ValueError('TICKET_NOT_DECLINABLE')
    if r['state']=='ACTIVE':
        tasks={e.get('task_id') for e in json.loads(r['spec'])['entries'] if e['kind']=='task'}
        reviews={scope_key(e) for e in json.loads(r['spec'])['entries'] if e['kind']=='review'}
        for task in c.execute("SELECT * FROM tasks WHERE owner=? AND state='CLAIMED'",(board.w,)).fetchall():
            if task['id'] in tasks or claimed_scope(c,task) in reviews:
                c.execute("UPDATE attempts SET state='INTERRUPTED',finished=? WHERE task_id=? AND state='STARTED'",(board.now(c),task['id']))
                c.execute("UPDATE tasks SET state='OPEN',owner=NULL,lease=NULL,expires=NULL WHERE id=?",(task['id'],))
                board.event(c,'UNFINISHED_SESSION',{'worker':board.w,'task_id':task['id'],'reason':'invitation_declined'})
    c.execute("UPDATE work_tickets SET state='REJECTED',closure=? WHERE id=?",(p['reason'],r['id']));event(board,c,'decline',r['id'],board.call,{'reason':p['reason']});return {'declined':r['id']}

def guard_claim(board,c,action,p):
    if not board.meta(c,'invitation_dispatch',False):return
    if action=='begin_review' and p.get('question') in solution_participation_questions(c,board.w):raise ValueError('REVIEW_REQUIRES_NONPARTICIPANT')
    if action=='claim':
        task=c.execute('SELECT * FROM tasks WHERE id=?',(p.get('task_id'),)).fetchone()
        if task and task['operation']=='review' and board.meta(c,'source_first_review',False):
            target=json.loads(task['specification']).get('target_attempt')
            if c.execute('SELECT 1 FROM finals WHERE question=? AND attempt_id=?',(task['question'],target)).fetchone():raise ValueError('REVIEW_REQUIRES_BEGIN_REVIEW')
        key=claimed_scope(c,task) if task else None
    else:
        target=c.execute('SELECT * FROM finals WHERE question=?',(p.get('question'),)).fetchone()
        key=('review',p.get('question'),target['attempt_id'],target['version']) if target else None
    for row,e in holds(c):
        if scope_key(e)!=key:continue
        if row['recipient']!=board.w:raise ValueError('WORK_RESERVED_FOR_INVITEE:'+row['id'])
        issuer=c.execute('SELECT state FROM calls WHERE id=?',(row['created_call'],)).fetchone()
        if issuer['state']!='COMMITTED' and row['created_call']!=board.call:raise ValueError('HANDOFF_NOT_COMMITTED')
    for claimed in c.execute("SELECT * FROM tasks WHERE state='CLAIMED' AND owner!=?",(board.w,)):
        if claimed_scope(c,claimed)==key:raise ValueError('DUPLICATE_ACTIVE_GAP')
    bound=board.meta(c,'admission_'+board.call)
    if not bound:raise ValueError('MISSING_HOST_ADMISSION')
    if bound.get('reason')=='initial_exploration':return
    # Active turns may take further concrete open work. Pending directed invitations
    # are recommendations too: another already-running worker may claim the scope.
    for row in c.execute("SELECT t.* FROM work_tickets t JOIN calls c ON c.id=t.created_call WHERE t.state IN ('PENDING','ACTIVE') AND (c.state='COMMITTED' OR t.created_call=?)",(board.call,)):
        if row['state']=='ACTIVE' and row['consumed_call']!=board.call:continue
        for e in protected_entries(c,row):
            if scope_key(e)==key and live_entry(c,e,board.w,for_issue=True):return
    if action=='claim' and task:
        own=any(json.loads(r[0]).get('task_id')==task['id'] for r in c.execute("SELECT payload FROM events WHERE kind='PROPOSE'") if json.loads(r[0]).get('call_id')==board.call)
        if own:return
    raise ValueError('CLAIM_REQUIRES_CONCRETE_OPEN_OR_OWN_WORK')



def audit_dispatch(c,records,cancelled,arm):
    """Reconstruct authority from immutable ticket events and issuing call outcomes."""
    ids={r['id'] for r in records};cancelled_ids={r['id'] for r in cancelled}
    assert not ids & cancelled_ids,'CANCELLED_COUNTED_AS_WORK'
    assert all(not r.get('turn_id') and not r.get('started') for r in cancelled),'CANCEL_AFTER_MODEL_START'
    events=[dict(r,data=json.loads(r['data'])) for r in c.execute('SELECT * FROM ticket_events ORDER BY id')]
    owners={}
    for ev in events:
        tid=ev['ticket']; data=ev['data']
        if ev['kind']=='reserve':
            for entry in data['entries']:
                key=scope_key(entry)
                assert key not in owners,'OVERLAPPING_DISPATCH_RESERVATIONS'
                owners[key]=tid
        elif ev['kind']=='responsibility_release':
            for key in data['scopes']:
                if owners.get(tuple(key))==tid:owners.pop(tuple(key))
        elif ev['kind'] in ('close','decline','cancel','cancel_before_model'):
            owners={key:value for key,value in owners.items() if value!=tid}
    assert not owners,'UNRELEASED_HISTORICAL_RESERVATION'
    for r in records:
        aid=r.get('admission_ticket')
        if not aid:
            assert arm=='common' and r['first_activation'] and r['admission_reason']=='initial_exploration','UNSUPPORTED_FREE_START'
            continue
        ticket=c.execute('SELECT * FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
        assert ticket and ticket['recipient']==r['worker'] and ticket['consumed_call']==r['id'],'TICKET_TURN_BINDING'
        offer=[e for e in events if e['ticket']==ticket['id'] and e['kind']=='offer']
        assert len(offer)==1 and offer[0]['call_id']==ticket['created_call'],'OFFER_BINDING'
        assert offer[0]['data']['responsibility_from']=='reserve' and offer[0]['data']['responsibility_scopes']==[list(x) for x in sorted(scope_key(e) for e in json.loads(ticket['spec'])['entries'])],'RESPONSIBILITY_BINDING'
        assert offer[0]['data']['spec_sha256']==digest(json.loads(ticket['spec'])),'OFFER_SPEC_MUTATED'
        issuer=c.execute('SELECT state,closed FROM calls WHERE id=?',(ticket['created_call'],)).fetchone()
        assert issuer and issuer['state']=='COMMITTED','UNCOMMITTED_ISSUER'
        es=[e for e in events if e['ticket']==ticket['id'] and e['call_id']==r['id']]
        assert sum(e['kind']=='reserve' for e in es)==sum(e['kind']=='activate' for e in es)==1,'TICKET_REPLAY'
        activation=next(e for e in es if e['kind']=='activate')
        assert issuer['closed']<=next(e['at'] for e in es if e['kind']=='reserve')<=activation['at'],'OFFER_CONSUMED_BEFORE_COMMIT'
        assert activation['data']==aid and aid['spec_sha256']==digest(json.loads(ticket['spec'])),'TICKET_ADMISSION_MUTATED'
        assert ticket['state'] in ['CLOSED_DELIVERED','CLOSED_NO_DELIVERY','REJECTED'],'TICKET_NOT_CLOSED'
    active_calls={r['consumed_call'] for r in c.execute("SELECT consumed_call FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')")}
    assert not active_calls,'UNFINISHED_TICKETS'
    owned=[scope_key(e) for row,e in holds(c)]
    assert len(owned)==len(set(owned)),'DUPLICATE_LIVE_RESPONSIBILITY'


def cancel_reserved(board,c,record,reason):
    aid=record.get('admission_ticket')
    if not aid:return
    row=c.execute('SELECT state,consumed_call FROM work_tickets WHERE id=?',(aid['ticket_id'],)).fetchone()
    if row and row['state']=='RESERVED' and row['consumed_call']==record['id']:
        c.execute("UPDATE work_tickets SET state='CANCELLED',closure=? WHERE id=?",(reason,aid['ticket_id']))
        event(board,c,'cancel_before_model',aid['ticket_id'],record['id'],{'reason':reason})
