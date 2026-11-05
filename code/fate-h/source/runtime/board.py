import pro_review
import summary_contract
import recovery
"""Transactional theorem board with typed News, exact artifacts and isolated forks."""
import copy
import invitations
import json
import secrets
import random
import sqlite3
import time
from pathlib import Path
from common import config, digest
from delivery import OPERATIONS, RULE_VERSION, classify
from fate_storage import FateStorage, SCHEMA as FATE_SCHEMA
import shutil

NEWS_KINDS = ('OBSERVED', 'FACT', 'FAIL', 'CLAIM', 'PROOF_SUMMARY')


class Board(FateStorage):
    def __init__(self, root, tasks=None, arm='common', clock=time.time):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.db = self.root / 'board.sqlite'; self.clock = clock; self.cfg = config()
        with self.connect() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS turns(id TEXT PRIMARY KEY,worker INTEGER,state TEXT,deadline REAL,actions INTEGER,core TEXT,news_cursor INTEGER,message_cursor INTEGER);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,kind TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS news(id INTEGER PRIMARY KEY,worker INTEGER,task TEXT,kind TEXT,text TEXT,detail TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,worker INTEGER,recipient INTEGER,text TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS work(id TEXT PRIMARY KEY,task TEXT,description TEXT,acceptance TEXT,state TEXT,owner INTEGER,lease TEXT,issuer_turn TEXT,recipient INTEGER,target TEXT);
            CREATE TABLE IF NOT EXISTS deliveries(id TEXT PRIMARY KEY,work_id TEXT UNIQUE,worker INTEGER,task TEXT,version INTEGER,payload TEXT,lineage TEXT);
            CREATE TABLE IF NOT EXISTS reads(worker INTEGER,delivery TEXT,version INTEGER,PRIMARY KEY(worker,delivery,version));
            CREATE TABLE IF NOT EXISTS code(id TEXT PRIMARY KEY,manifest TEXT);
            CREATE TABLE IF NOT EXISTS designated(task TEXT PRIMARY KEY,delivery TEXT,version INTEGER,patch TEXT,worker INTEGER);
            CREATE TABLE IF NOT EXISTS precommits(work_id TEXT,worker INTEGER,target TEXT,payload TEXT,PRIMARY KEY(work_id,worker));
            CREATE TABLE IF NOT EXISTS journal(call_id TEXT PRIMARY KEY,turn_id TEXT,request TEXT,state TEXT,response TEXT);
            ''')
            c.executescript(invitations.SCHEMA)
            c.executescript(recovery.SCHEMA)
            c.executescript(pro_review.SCHEMA)
            c.executescript(FATE_SCHEMA)
            if self.meta(c, 'arm') is None:
                self.put(c, 'arm', arm); self.put(c, 'frozen', False)
                ordered=copy.deepcopy(tasks or [])
                random.Random(self.cfg['question_order_seed']).shuffle(ordered)
                self.put(c, 'tasks', {t['task_id']:t for t in ordered})

    def connect(self):
        c = sqlite3.connect(self.db, timeout=60); c.row_factory = sqlite3.Row
        return c

    def meta(self, c, key, default=None):
        row = c.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, c, key, value):
        c.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, json.dumps(value)))

    def event(self, c, kind, payload):
        payload=dict(payload,at_unix=self.clock())
        return c.execute('INSERT INTO events(kind,payload) VALUES(?,?)', (kind,json.dumps(payload))).lastrowid

    def begin_turn(self, tid, worker, seconds=None, *, ticket_id=None):
        seconds = self.cfg['cli_timeout_seconds'] if seconds is None else seconds
        if type(worker) is not int or not 1 <= worker <= 32: raise ValueError('Fixed worker roster required')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if self.meta(c, 'frozen') or self.meta(c, 'halted', False): raise ValueError('Sealed or halted stage')
            if c.execute("SELECT 1 FROM turns WHERE worker=? AND state='RUNNING'", (worker,)).fetchone(): raise ValueError('Worker already active')
            if ticket_id is not None:
                if not invitations.activate(self,c,tid,worker,ticket_id):return None
                self.put(c,'admitted_'+tid,ticket_id)
            elif recovery.pending_review(c) or recovery.blocked_worker(c,worker):raise ValueError('POLICY_WORKER_HELD')
            elif self.meta(c,'ticket_dispatch',False) and c.execute('SELECT 1 FROM turns WHERE worker=?',(worker,)).fetchone():
                raise ValueError('CONCRETE_TICKET_REQUIRED_AFTER_FIRST_ACTIVATION')
            arm = self.meta(c, 'arm')
            if pro_review.enabled(self,c):self.put(c,'pro_review_turn_'+tid,True)
            core = self.meta(c, 'latest_summary') if arm in ('base','pro') else None
            if arm in ('base','pro') and core is None: raise ValueError('Summary required before branch startup')
            c.execute('INSERT INTO turns VALUES(?,?,?,?,?,?,0,0)', (tid,worker,'RUNNING',self.clock()+seconds,0,json.dumps(core)))
            self.event(c, 'TURN_STARTED', {'turn_id':tid,'worker':worker,'core_version':core.get('version') if core else None})
            return self.context(c, tid, initial=True)

    def finish_turn(self, tid, state='COMMITTED', final_status='continue'):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if state not in ('COMMITTED','INVALID','TECHNICAL_FAILED'): raise ValueError('Terminal state required')
            row = self.turn(c, tid, deadline=False)
            if state == 'COMMITTED':
                summary_contract.require_read(self,c,tid)
            c.execute('UPDATE turns SET state=? WHERE id=?', (state,tid))
            # A private continuation keeps ownership; pending invitations become eligible only on COMMITTED.
            self.event(c, 'TURN_CLOSED', {'turn_id':tid,'worker':row['worker'],'state':state})
            if state == 'TECHNICAL_FAILED': self.put(c, 'halted', True)
            elif state == 'INVALID':
                if c.execute("SELECT 1 FROM journal WHERE turn_id=? AND state!='DONE'",(tid,)).fetchone():
                    raise RuntimeError('UNKNOWN_TOOL_EFFECT_NO_REPLAY')
                for w in c.execute("SELECT id FROM work WHERE (owner=? AND state='CLAIMED') OR (issuer_turn=? AND state='OPEN')",(row['worker'],tid)).fetchall():
                    self.put(c,'invalid_release_'+w[0],True)
                    self.event(c,'INVALID_WORK_RELEASED',{'turn_id':tid,'worker':row['worker'],'work_id':w[0]})
                c.execute("UPDATE work SET state='OPEN',owner=NULL,lease=NULL,recipient=NULL WHERE owner=? AND state='CLAIMED'",(row['worker'],))
            elif final_status=='blocked':c.execute("UPDATE work SET state='BLOCKED' WHERE owner=? AND state='CLAIMED'",(row['worker'],))
            if state=='COMMITTED' and final_status!='continue':
                if c.execute("SELECT 1 FROM work WHERE owner=? AND state='CLAIMED'",(row['worker'],)).fetchone():
                    raise ValueError('Release, publish or park unfinished work before completed/no_work')
                # Suppress repeated wakeups for an unchanged set of actionable scopes.
                if final_status=='no_work':self.put(c,'declined_'+str(row['worker']),self.frontier(c,row['worker']))
            if self.meta(c,'ticket_dispatch',False) and state=='COMMITTED' and final_status=='continue':
                continuation=c.execute("SELECT * FROM work_tickets WHERE created_turn=? AND kind='continuation' AND state='PENDING'",(tid,)).fetchone()
                held=c.execute("SELECT id FROM work WHERE (owner=? AND state='CLAIMED') OR (issuer_turn=? AND state='OPEN')",(row['worker'],tid)).fetchone()
                if continuation and (not invitations.valid_for(self,c,continuation,row['worker']) or (held and held[0]!=continuation['work_id'])):
                    c.execute("UPDATE work_tickets SET state='CANCELLED',closure='invalid_at_commit' WHERE id=?",(continuation['id'],))
                    invitations.event(self,c,'cancel',continuation['id'],tid,{'reason':'invalid_at_commit'})
                    continuation=None
                if not continuation:
                    c.execute("UPDATE work SET state='BLOCKED' WHERE owner=? AND state='CLAIMED'",(row['worker'],))
                    self.event(c,'CONTINUATION_WITHOUT_TICKET_PARKED',{'turn_id':tid,'worker':row['worker']})
            invitations.close(self,c,tid,final_status,technical=state!='COMMITTED')
            if state=='COMMITTED':recovery.completed(self,c,tid)
            self.event(c,'WORKER_TURN_DECISION',{'turn_id':tid,'worker':row['worker'],'status':final_status,'state':state})

    def turn(self, c, tid, deadline=True):
        row = c.execute('SELECT * FROM turns WHERE id=?', (tid,)).fetchone()
        if not row or row['state'] != 'RUNNING' or self.meta(c, 'frozen'): raise ValueError('No active work turn')
        if deadline and self.clock() >= row['deadline']: raise TimeoutError('WORK_TURN_TIMEOUT')
        return row

    def reserve_call(self, tid, call_id, request):
        raw = json.dumps(request, sort_keys=True)
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE'); self.turn(c, tid)
            old = c.execute('SELECT * FROM journal WHERE call_id=?', (call_id,)).fetchone()
            if old:
                if old['turn_id'] != tid or old['request'] != raw: raise RuntimeError('TOOL_CALL_ID_MISMATCH')
                if old['state'] != 'DONE': raise RuntimeError('UNKNOWN_TOOL_EFFECT_NO_REPLAY')
                return json.loads(old['response'])
            row = self.turn(c, tid)
            if row['actions'] >= self.cfg['max_tool_actions']: raise ValueError('TOOL_ACTION_BUDGET_EXHAUSTED')
            c.execute('INSERT INTO journal VALUES(?,?,?,\'UNKNOWN\',NULL)', (call_id,tid,raw))
            c.execute('UPDATE turns SET actions=actions+1 WHERE id=?', (tid,))
        return None

    def complete_call(self, call_id, response):
        with self.connect() as c:
            c.execute('UPDATE journal SET state=\'DONE\',response=? WHERE call_id=?', (json.dumps(response),call_id))

    def context(self, c, tid, initial=False):
        turn = self.turn(c, tid); w = turn['worker']
        if initial:
            rows = list(c.execute('SELECT id,worker,task,kind,text,at FROM news ORDER BY id DESC LIMIT ?', (self.cfg['context_news_limit'],)))[::-1]
        else:
            # Paginated delivery never silently skips overflow; board_read still shows the recent window.
            rows = list(c.execute('SELECT id,worker,task,kind,text,at FROM news WHERE id>? ORDER BY id LIMIT ?', (turn['news_cursor'],self.cfg['context_news_limit'])))
        direct_key='direct_cursor_'+str(w);global_key='global_cursor_'+str(w)
        direct_cursor=self.meta(c,direct_key,0);global_cursor=self.meta(c,global_key,0)
        msgs=list(c.execute('SELECT * FROM messages WHERE id>? AND recipient=? ORDER BY id LIMIT 32',(direct_cursor,w)))
        if msgs:self.put(c,direct_key,msgs[-1]['id'])
        if initial:
            global_msgs=list(c.execute('SELECT * FROM messages WHERE id>? AND recipient IS NULL ORDER BY id LIMIT 32',(global_cursor,)))
            if global_msgs:self.put(c,global_key,global_msgs[-1]['id'])
            msgs=sorted(msgs+global_msgs,key=lambda x:x['id'])
        nc = max([turn['news_cursor']] + [x['id'] for x in rows])
        c.execute('UPDATE turns SET news_cursor=? WHERE id=?',(nc,tid))
        out = {'news':[dict(x) for x in rows if not recovery.blocked_task(c,x['task'])], 'messages':[dict(x) for x in msgs],
               'remaining_seconds':max(0,turn['deadline']-self.clock()),
               'remaining_actions':max(0,self.cfg['max_tool_actions']-turn['actions']),
               'session_budget':self.meta(c,'session_budget',{}),
               'solved_tasks':[r[0] for r in c.execute('SELECT task FROM solved')],
               'more_direct_messages':bool(c.execute('SELECT 1 FROM messages WHERE id>? AND recipient=?',(self.meta(c,direct_key,0),w)).fetchone()),
               'more_global_messages':bool(c.execute('SELECT 1 FROM messages WHERE id>? AND recipient IS NULL',(self.meta(c,global_key,0),)).fetchone()),
               'news_cursor':nc, 'more_news':bool(c.execute('SELECT 1 FROM news WHERE id>?', (nc,)).fetchone())}
        if initial:
            out['condition']=self.meta(c,'arm')
            out['policy_quarantined_tasks']=sorted(recovery.quarantined_tasks(c)|{t for t in self.meta(c,'tasks') if recovery.blocked_task(c,t)})
            out['policy_rule']='Reconciled session-local failures become INVALID; a new session can continue with preserved history and token charges. Unresolved integrity failures stop the stage. No task is removed and no UNKNOWN request is replayed.'
            core = json.loads(turn['core'])
            out['summary_status'] = {'available':core is not None,
                'version':core.get('version') if core else None,'read_action':'read_core'}
            work=self.selection_context(c,w)
            out['work'] = work[:self.cfg['context_work_limit']]
            out['more_work']=len(work)>len(out['work'])
            out['work_navigation']='gather_context or list_work for the complete public inventory'
            out['news_window']='Recent bounded metadata; use board_read/board_grep for earlier history'
            out['admission_ticket']=invitations.admitted(c,tid)
            out['selection_policy']='Start with the admitted ticket. After completing or explicitly declining it, continue suitable unreserved concrete work within this session. Host inventory and worker offers have distinct origins.' if self.meta(c,'ticket_dispatch',False) else 'Direct board unit fixture'
            if self.meta(c,'functional_coordination',False):
                from coordination import packet
                out['functional_work']=packet(self,c,w)

        return out

    def updates(self, tid):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE'); return dict(self.context(c, tid),handoff_status=invitations.handoff_status(self,c,tid))

    def published(self, c, did):
        row = c.execute('SELECT * FROM deliveries WHERE id=?', (did,)).fetchone()
        if not row: raise ValueError('Unknown published delivery')
        return dict(row, payload=json.loads(row['payload']),lineage=json.loads(row['lineage']))

    def own_work(self, c, worker, wid, lease):
        row = c.execute('SELECT * FROM work WHERE id=?', (wid,)).fetchone()
        if not row or row['state'] != 'CLAIMED' or row['owner'] != worker or row['lease'] != lease: raise ValueError('Active owner and lease required')
        return row

    def visible_work(self, c, worker):
        # Never wake on News, ordinary reads, time passing, or uncommitted invitations.
        rows=[dict(r) for r in c.execute("""SELECT work.* FROM work LEFT JOIN turns ON work.issuer_turn=turns.id
          WHERE (work.state='CLAIMED' AND work.owner=?) OR
          (work.state='OPEN' AND (work.recipient IS NULL OR work.recipient=?) AND
          (work.issuer_turn IS NULL OR turns.state IN ('COMMITTED','INVALID'))) ORDER BY work.rowid""",(worker,worker))]
        recovery_ids={r[0] for r in c.execute("SELECT work_id FROM work_tickets WHERE kind='recovery' AND recipient=? AND state IN ('RESERVED','ACTIVE')",(worker,))}
        recovery_ids.update(r[0] for r in c.execute("SELECT id FROM work WHERE state='OPEN' AND (recipient IS NULL OR recipient=?)",(worker,)) if recovery.reviewed_work(c,r[0]))
        known={r['id'] for r in rows}
        rows.extend(dict(x) for wid in recovery_ids-known for x in c.execute('SELECT * FROM work WHERE id=?',(wid,)))
        return [r for r in rows if r['task'] not in recovery.quarantined_tasks(c) and worker not in self.meta(c,'excluded_'+r['id'],[]) and (not r['target'] or worker not in self.published(c,r['target'])['lineage'])]

    def frontier(self,c,worker):
        # Summary changes, messages and elapsed time are deliberately absent.
        return digest([(r['id'],self.meta(c,'reopen_epoch_'+r['id'],0)) for r in self.visible_work(c,worker)])

    def eligible(self, worker):
        with self.connect() as c:
            rows=self.visible_work(c,worker)
            if any(r['state']=='CLAIMED' for r in rows):return rows
            return [] if self.meta(c,'declined_'+str(worker))==self.frontier(c,worker) else rows

    def selection_context(self,c,worker):
        # Own leases are private; other workers' leases are never exposed.
        return [(dict(r) if r['owner']==worker else {k:v for k,v in r.items() if k!='lease'}) | {'scope':invitations.work_spec(c,r['id'])} for r in self.visible_work(c,worker)]

    def work_page(self,c,p):
        rows=list(c.execute('SELECT rowid,* FROM work WHERE (? IS NULL OR task=?) AND (? IS NULL OR rowid<?) ORDER BY rowid DESC LIMIT 65',
                            (p.get('task'),p.get('task'),p.get('before_rowid'),p.get('before_rowid'))))
        return {'items':[{k:r[k] for k in ('id','task','description','acceptance','state','owner','recipient','target','issuer_turn')} |
                         {'scope':invitations.work_spec(c,r['id']),'availability':invitations.availability(self,c,r)} for r in rows[:64] if not recovery.blocked_task(c,r['task'])],
                'next_before_rowid':rows[63]['rowid'] if len(rows)>64 else None,'metadata_only':True}

    def current_reviews(self,c,task):
        candidate=c.execute('SELECT * FROM designated WHERE task=?',(task,)).fetchone()
        reviews=[]
        if candidate:
            for row in c.execute('SELECT id,payload FROM deliveries WHERE task=? ORDER BY rowid',(task,)):
                for result in json.loads(row['payload'])['results']:
                    if result['type']=='review' and result['data']['target']==candidate['delivery']:
                        reviews.append({'id':row['id'],'verdict':result['data']['verdict']})
        return candidate,reviews

    def delivery_page(self,c,p):
        before=p.get('before_rowid',9223372036854775807)
        if type(before) is not int or before<1:raise ValueError('Positive publication cursor required')
        task=p.get('task');worker=p.get('worker')
        rows=list(c.execute('SELECT rowid,* FROM deliveries WHERE rowid<? AND (? IS NULL OR task=?) AND (? IS NULL OR worker=?) ORDER BY rowid DESC LIMIT 33',(before,task,task,worker,worker)))
        out=[]
        for row in rows[:32]:
            if recovery.blocked_task(c,row['task']):continue
            payload=json.loads(row['payload'])
            out.append({k:row[k] for k in ('rowid','id','work_id','worker','task','version')}|{'types':[r['type'] for r in payload['results']]})
        return {'deliveries':out,'next_before_rowid':rows[31]['rowid'] if len(rows)>32 else None,'metadata_only':True}

    def act(self, tid, p):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE'); turn = self.turn(c, tid); w = turn['worker']; a = p['action']
            if a=='read_core':return summary_contract.read_core(self,c,tid)
            if a in {'propose','claim','coordinate','publish','review_precommit','record_review_checks',
                     'decline_ticket','supersede_work','reopen','release_claim'}:
                summary_contract.require_read(self,c,tid)
            tasks = self.meta(c, 'tasks')
            scope_task=p.get('task')
            if p.get('work_id'):
                scope_row=c.execute('SELECT task FROM work WHERE id=?',(p['work_id'],)).fetchone()
                if scope_row:scope_task=scope_row[0]
            if p.get('delivery_id') or p.get('id'):
                ref=p.get('delivery_id',p.get('id'))
                refrow=c.execute('SELECT task FROM deliveries WHERE id=?',(ref,)).fetchone()
                if refrow:scope_task=refrow[0]
            if scope_task and recovery.blocked_task(c,scope_task):
                admission=invitations.admitted(c,tid)
                if not admission or admission['kind']!='recovery' or not recovery.ticket_allowed(c,admission,w):
                    raise ValueError('POLICY_TASK_HELD: independent reviewed work only')
            if a=='coordinate':return invitations.coordinate(self,c,tid,p)
            if a=='record_review_checks':return pro_review.record(self,c,tid,p)
            if a=='read_pro_review':
                if not pro_review.enabled(self,c):raise ValueError('PRO_REVIEW_DISABLED')
                own=self.own_work(c,w,p['work_id'],p['lease'])
                return {k:pro_review.get(c,k,own['id'],w) for k in ('precommit','plan','receipt')}
            if a=='list_work':return self.work_page(c,p)
            if a=='read_ticket':
                ticket=invitations.admitted(c,tid)
                if not ticket or ticket['id']!=p.get('ticket_id'):raise ValueError('NOT_ACTIVE_TICKET_RECIPIENT')
                return dict(ticket,work_spec=invitations.work_spec(c,ticket['work_id']))
            if a=='decline_ticket':return invitations.decline(self,c,tid,p)
            if a=='supersede_work':return invitations.supersede(self,c,tid,p)
            if a == 'gather_context':
                peer_work=[{k:r[k] for k in ('id','task','description','acceptance','owner','target')} for r in c.execute("SELECT * FROM work WHERE state='CLAIMED' AND owner!=? ORDER BY rowid",(w,))]
                for row in peer_work:row['scope']=invitations.work_spec(c,row['id'])
                offers=[dict(r) for r in c.execute("SELECT id,issuer,recipient,kind,work_id,state FROM work_tickets WHERE state IN ('PENDING','RESERVED','ACTIVE')")]
                running={r[0] for r in c.execute("SELECT worker FROM turns WHERE state='RUNNING'")}
                workers=[{'worker':i,'running':i in running,'owned_scopes':[r[0] for r in c.execute("SELECT id FROM work WHERE owner=? AND state='CLAIMED'",(i,))],'pending_invitations':sum(o['recipient']==i and o['state']=='PENDING' for o in offers)} for i in range(1,33)]
                return dict(self.context(c,tid,True),workers=workers,coordination=offers,active_peer_work=peer_work,scope_inventory=self.work_page(c,{}),publications=self.delivery_page(c,{}),work=self.selection_context(c,w), tasks=[{'task_id':k,'language':v['language']} for k,v in tasks.items() if not recovery.blocked_task(c,k)], candidates=[dict(r) for r in c.execute('SELECT * FROM designated') if not recovery.blocked_task(c,r['task'])])
            if a == 'list_deliveries':return self.delivery_page(c,p)
            if a == 'read_task':
                if p['task'] not in tasks: raise ValueError('Unknown fixed task')
                self.event(c,'SOURCE_READ',{'turn_id':tid,'task':p['task'],'kind':'public_task'})
                eid=self.add_evidence(c,tid,p['task'],'task',{'statement_sha256':tasks[p['task']]['statement_sha256']})
                return dict(tasks[p['task']],source_receipt=eid)
            if a in ('board_read','board_grep'):
                task = p.get('task'); after = p.get('after_id',0)
                if type(after) is not int or after<0: raise ValueError('Nonnegative history cursor required')
                if a=='board_read':
                    rows=list(c.execute('SELECT * FROM news WHERE (? IS NULL OR task=?) ORDER BY id DESC LIMIT 2000',(task,task)))[::-1]
                    return {'entries':[{k:v for k,v in dict(x).items() if k!='detail'} for x in rows if not recovery.blocked_task(c,x['task'])],'window':2000}
                query=p.get('query',''); groups=[x.split('&') for x in query.casefold().split(',')]
                if not query.strip() or len(query)>500: raise ValueError('Nonempty keyword query required')
                rows=[]
                for row in c.execute('SELECT * FROM news WHERE id>? AND (? IS NULL OR task=?) ORDER BY id',(after,task,task)):
                    text=(row['text']+' '+row['detail']).casefold()
                    if any(all(word.strip() in text for word in group) for group in groups): rows.append(dict(row))
                    if len(rows)>2000: break
                return {'entries':[{k:v for k,v in row.items() if k!='detail'} for row in rows[:2000] if not recovery.blocked_task(c,row['task'])], 'next_after_id':rows[1999]['id'] if len(rows)>2000 else None, 'scope':'complete append-only history'}
            if a=='board_unfold':
                row=c.execute('SELECT * FROM news WHERE id=?',(p['id'],)).fetchone()
                if not row: raise ValueError('Unknown News ID')
                if recovery.blocked_task(c,row['task']):raise ValueError('POLICY_TASK_QUARANTINED_NO_RETRY')
                return dict(row)
            if a=='board_write':
                kind=p['kind']; task=p['task']; text=p['text']; detail=p.get('detail','')
                if kind not in NEWS_KINDS or task not in tasks: raise ValueError('Typed task-scoped News required')
                cap=300 if kind=='PATCH_SUMMARY' else 100
                if not isinstance(text,str) or not 0<len(text)<=cap or not isinstance(detail,str) or len(detail)>12000: raise ValueError('News text/detail bounds: text must be 1..'+str(cap)+' characters for '+kind+'; detail must be a string of at most 12000 characters')
                eid=c.execute('INSERT INTO news(worker,task,kind,text,detail,at) VALUES(?,?,?,?,?,?)',(w,task,kind,text,detail,self.clock())).lastrowid
                return {'id':eid,'statistical_delivery':False}
            if a=='message':
                recipient=p.get('recipient'); text=p['text']
                if recipient is not None and (type(recipient) is not int or not 1<=recipient<=32): raise ValueError('Unknown recipient')
                if not isinstance(text,str) or not 0<len(text)<=4000: raise ValueError('Message bound')
                return {'id':c.execute('INSERT INTO messages(worker,recipient,text,at) VALUES(?,?,?,?)',(w,recipient,text,self.clock())).lastrowid}
            if a=='propose':
                if c.execute('SELECT 1 FROM solved WHERE task=?',(p['task'],)).fetchone():raise ValueError('TASK_ALREADY_SOLVED; choose an unsolved task')
                if p['task'] not in tasks or any(not isinstance(p.get(k),str) or not p[k].strip() for k in ('description','acceptance')): raise ValueError('Concrete task, description and acceptance strings required')
                target=p.get('review_target'); recipient=p.get('recipient')
                if recipient is not None and (type(recipient) is not int or not 1<=recipient<=32): raise ValueError('Unknown recipient')
                if target:
                    d=self.published(c,target)
                    if d['task']!=p['task']: raise ValueError('Review namespace mismatch')
                    if not d['payload']['results']: raise ValueError('Review must target published work')
                    permitted={recipient} if recipient is not None else set(range(1,33))
                    if not permitted-set(d['lineage']):raise ValueError('Review invitation has no independent recipient outside target proof lineage')
                signature=digest([p['task'],target,' '.join(p['description'].lower().split()),' '.join(p['acceptance'].lower().split())])
                if self.meta(c,'scope_'+signature):raise ValueError('Duplicate scope; continue existing work or reopen with new evidence')
                wid='W-'+secrets.token_hex(12)
                c.execute('INSERT INTO work VALUES(?,?,?,?,\'OPEN\',NULL,NULL,?,?,?)',(wid,p['task'],p['description'],p['acceptance'],tid,recipient,target))
                invitations.register_scope(self,c,tid,p,wid)
                self.put(c,'scope_'+signature,wid)
                self.event(c,'WORK_PROPOSED',{'work_id':wid,'task':p['task'],'main_function':p.get('main_function'),'worker':w,'turn_id':tid,'basis':p.get('basis',[]),'novelty':p.get('novelty'),'review_target':target})
                ticket=invitations.proposal_offer(self,c,tid,w,wid,p.get('offer'))
                return {'work_id':wid,'dispatch_after_issuer_commits':True,'ticket_id':ticket,
                        'needs_explicit_offer':ticket is None}
            if a=='claim':
                invitations.guard_claim(self,c,tid,w,p['work_id'])
                if not isinstance(p.get('reason'),str) or not p['reason'].strip():raise ValueError('Worker choice reason required')
                if c.execute("SELECT 1 FROM work WHERE owner=? AND state='CLAIMED'",(w,)).fetchone(): raise ValueError('Finish or release current work first')
                row=c.execute('SELECT * FROM work WHERE id=?',(p['work_id'],)).fetchone()
                if not row or row['state']!='OPEN' or row['recipient'] not in (None,w): raise ValueError('Claim conflict')
                if c.execute('SELECT 1 FROM solved WHERE task=?',(row['task'],)).fetchone():raise ValueError('TASK_ALREADY_SOLVED')
                if row['issuer_turn']!=tid and row['id'] not in {x['id'] for x in self.visible_work(c,w)}: raise ValueError('Issuer has not committed')
                if w in self.meta(c,'excluded_'+row['id'],[]) or (row['target'] and w in self.published(c,row['target'])['lineage']): raise ValueError('Candidate contributor cannot independently review')
                visible=[x['id'] for x in self.visible_work(c,w)]
                core=json.loads(turn['core'])
                main_function=invitations.work_spec(c,row['id']).get('main_function')
                self.event(c,'WORK_SELECTED',{'turn_id':tid,'worker':w,'work_id':row['id'],'task':row['task'],'main_function':main_function,'reason':p['reason'],'eligible_work_ids':visible,'self_proposed':row['issuer_turn']==tid,'core_version':core.get('version') if core else None,'selector':'worker'})
                lease=secrets.token_hex(16)
                c.execute("UPDATE work SET state='CLAIMED',owner=?,lease=? WHERE id=?",(w,lease,row['id']))
                note=('Work '+row['id']+': '+row['description'])[:100]
                detail=('Host ownership notice. '+row['description']+' Acceptance: '+row['acceptance'])[:12000]
                c.execute('INSERT INTO news(worker,task,kind,text,detail,at) VALUES(?,?,?,?,?,?)',(w,row['task'],'CLAIM',note,detail,self.clock()))
                return {'work_id':row['id'],'lease':lease,'task':row['task'],'review_target':row['target']}
            if a=='release_claim':
                row=self.own_work(c,w,p['work_id'],p['lease'])
                if not p.get('reason'): raise ValueError('Release reason required')
                c.execute("UPDATE work SET state='OPEN',owner=NULL,lease=NULL WHERE id=?",(row['id'],))
                return {'released':True}
            if a=='reopen':
                row=c.execute('SELECT * FROM work WHERE id=?',(p['work_id'],)).fetchone()
                if not row or row['state']!='BLOCKED' or not p.get('reason') or not p.get('new_evidence'):raise ValueError('Blocked work, new evidence and reason required')
                if c.execute('SELECT 1 FROM solved WHERE task=?',(row['task'],)).fetchone():raise ValueError('TASK_ALREADY_SOLVED')
                c.execute("UPDATE work SET state='OPEN',owner=NULL,lease=NULL,issuer_turn=? WHERE id=?",(tid,row['id']))
                self.put(c,'reopen_evidence_'+row['id'],p['new_evidence'])
                self.put(c,'reopen_epoch_'+row['id'],self.meta(c,'reopen_epoch_'+row['id'],0)+1)
                self.event(c,'WORK_REOPENED',{'work_id':row['id'],'worker':w,'reason':p['reason'],'new_evidence':p['new_evidence']})
                return {'work_id':row['id'],'dispatch_after_issuer_commits':True}
            if a=='read_delivery':
                d=self.published(c,p['id'])
                active=c.execute("SELECT * FROM work WHERE owner=? AND state='CLAIMED'",(w,)).fetchone()
                if active and active['target']==d['id'] and not c.execute('SELECT 1 FROM precommits WHERE work_id=? AND worker=?',(active['id'],w)).fetchone(): raise ValueError('Source-first precommit required before target content')
                plan=pro_review.expose(self,c,tid,d)
                c.execute('INSERT OR IGNORE INTO reads VALUES(?,?,?)',(w,d['id'],d['version']))
                if plan:d=dict(d,pro_review_checks=plan)
                self.event(c,'SOURCE_READ',{'turn_id':tid,'delivery':d['id'],'version':d['version']})
                return d
            if a=='read_review_precommit':
                work=self.own_work(c,w,p['work_id'],p['lease'])
                old=c.execute('SELECT * FROM precommits WHERE work_id=? AND worker=?',(work['id'],w)).fetchone()
                if old is None:return None
                target=self.published(c,old['target'])
                return dict(json.loads(old['payload']),target=old['target'],version=target['version'],immutable=True)
            if a=='review_precommit':
                work=self.own_work(c,w,p['work_id'],p['lease']); target=self.published(c,work['target'])
                if w in target['lineage']: raise ValueError('Candidate contributor cannot review')
                if not p.get('theorem_contract') or not p.get('check_plan') or not p.get('source_evidence'): raise ValueError('Independent source-first contract and test plan required')
                refs=p['source_evidence']
                if not isinstance(refs,list) or not refs:raise ValueError('Actual theorem source receipts required')
                evidence=[self.evidence(c,ref) for ref in refs]
                if any(e['worker']!=w or e['task']!=work['task'] for e in evidence) or not any(
                    e['kind']=='task' and e['turn_id']==tid for e in evidence):
                    raise ValueError('Read original theorem in this review turn before precommit')
                fields=('theorem_contract','check_plan','source_evidence')
                old=c.execute('SELECT * FROM precommits WHERE work_id=? AND worker=?',(work['id'],w)).fetchone()
                if old is not None:
                    payload=json.loads(old['payload'])
                    if any(p[k]!=payload[k] for k in fields):raise ValueError('Review precommit is already fixed for this work and worker; use read_review_precommit. Revisions cannot overwrite it.')
                    extra=pro_review.precommit(self,c,tid,work,w,p,payload)
                    return dict(payload,target=target['id'],version=target['version'],already_recorded=True,immutable=True,**({'pro_precommit':extra} if extra else {}))
                # Earlier published exposure is disclosed; precommit is not claimed to be blind.
                exposure=bool(c.execute('SELECT 1 FROM reads WHERE worker=? AND delivery=?',(w,target['id'])).fetchone())
                payload={k:p[k] for k in fields};payload['previous_target_exposure']=exposure
                extra=pro_review.precommit(self,c,tid,work,w,p,payload)
                c.execute('INSERT INTO precommits VALUES(?,?,?,?)',(work['id'],w,target['id'],json.dumps(payload)))
                return dict(payload,target=target['id'],version=target['version'],already_recorded=False,immutable=True,**({'pro_precommit':extra} if extra else {}))
            if a=='publish': return self.publish(c,tid,w,p)
            raise ValueError('Unknown board action')

    def checkpoint(self, destination):
        with self.connect() as c, sqlite3.connect(destination) as dest: c.backup(dest)

    def seal(self):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            recovery.require_settled(self)
            if c.execute("SELECT 1 FROM turns WHERE state NOT IN ('COMMITTED','INVALID','POLICY_BLOCKED')").fetchone() or c.execute("SELECT 1 FROM journal WHERE state!='DONE'").fetchone(): raise RuntimeError('Cannot seal unresolved turns or effects')
            if c.execute("SELECT 1 FROM work_tickets WHERE state IN ('RESERVED','ACTIVE')").fetchone():raise RuntimeError('Cannot seal bound tickets')
            self.put(c,'frozen',True)
            return {'turns':c.execute("SELECT COUNT(*) FROM turns WHERE state='COMMITTED'").fetchone()[0], 'invalid_turns':c.execute("SELECT COUNT(*) FROM turns WHERE state='INVALID'").fetchone()[0], 'attempts':c.execute('SELECT COUNT(*) FROM turns').fetchone()[0], 'solved':[dict(r) for r in c.execute('SELECT * FROM solved')], 'candidates':[dict(r) for r in c.execute('SELECT * FROM designated')], 'no_candidate':[t for t in self.meta(c,'tasks') if not c.execute('SELECT 1 FROM designated WHERE task=?',(t,)).fetchone()]}

    def fork(self, root, arm):
        if arm not in ('base','pro','history'): raise ValueError('Unknown arm')
        with self.connect() as c:
            if (not self.meta(c,'frozen') or c.execute("SELECT COUNT(*) FROM turns WHERE state='COMMITTED'").fetchone()[0]!=64
                    or c.execute("SELECT 1 FROM turns WHERE state NOT IN ('COMMITTED','INVALID')").fetchone()):
                raise ValueError('Drained common64 VALID boundary required')
        Path(root).mkdir(parents=True,exist_ok=False);self.checkpoint(Path(root)/'board.sqlite')
        if (self.root/'checks').exists():shutil.copytree(self.root/'checks',Path(root)/'checks')
        child=Board(root,clock=self.clock)
        with child.connect() as c:
            child.put(c,'arm',arm);child.put(c,'frozen',False)
            if arm=='history': c.execute("DELETE FROM meta WHERE key='latest_summary'")
        return child
