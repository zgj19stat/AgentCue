from demand import worker_packet, demand_snapshot, material_event_id
import invitations
import answer_closure
import pro_review
"""LongBench-v2 Multi-Doc QA shared queue. Records choices and source use; performs no semantic allocation."""
import argparse
import json
import os
import re
import sqlite3
import time
import uuid
import hashlib
from delivery import classify, OPERATIONS, RULE_VERSION
from pathlib import Path
from coverage import Coverage, BoardRejection
from quality import Quality
from review_protocol import SourceFirstReview
from local_compute import parameter_payload, parameter_digest


def dumps(x):
    return json.dumps(x, ensure_ascii=False)


QUOTE_MATCH_RULE = 'whitespace_and_seven_pdf_ligatures_v1'
LIGATURES = str.maketrans({'ﬀ':'ff','ﬁ':'fi','ﬂ':'fl','ﬃ':'ffi','ﬄ':'ffl','ﬅ':'st','ﬆ':'st'})


def request_offset(value):
    try:return max(0,int(value))
    except (ValueError,TypeError,OverflowError) as exc:
        raise ValueError('Finite integer-compatible offset required') from exc


def literal_quote(text):
    # Only typographic ligatures and whitespace; no paraphrase, punctuation,
    # hyphen deletion, case folding, fuzzy matching or cross-chunk substitution.
    return re.sub(r'\s+', ' ', text.translate(LIGATURES)).strip()


class Board(Coverage, Quality, SourceFirstReview):
    def __init__(self, root, call=None):
        self.root = Path(root)
        self.call = call
        self._action_timestamp = None
        self.last_action_ordinal = None
        self.db = self.root / 'board.sqlite'
        self.items = {q['_id']: q for q in json.loads((self.root / 'items.json').read_text())}
        self.corpora = {name: json.loads((self.root / (name + '.json')).read_text())
                        for name in json.loads((self.root / 'corpora.json').read_text())}
        with self.connect() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT);
            CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,worker INTEGER,state TEXT,
                opened REAL,closed REAL,actions INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project TEXT,operation TEXT,
                question TEXT,specification TEXT,state TEXT,owner INTEGER,lease TEXT,
                expires REAL,created REAL);
            CREATE TABLE IF NOT EXISTS attempts(id TEXT PRIMARY KEY,task_id TEXT,worker INTEGER,
                started REAL,finished REAL,version INTEGER,artifact TEXT,verdict TEXT,state TEXT);
            CREATE TABLE IF NOT EXISTS quality_inventory(scope TEXT PRIMARY KEY,task TEXT,ticket TEXT,detail TEXT);
            CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY,reviewer INTEGER,
                target_attempt TEXT,target_version INTEGER,verdict TEXT,reason TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS answer_checks(id TEXT PRIMARY KEY,question TEXT,
                target_attempt TEXT,target_version INTEGER,work_id TEXT,verdict TEXT,
                resolves TEXT,detail TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,at REAL,kind TEXT,payload TEXT);
            CREATE TABLE IF NOT EXISTS reads(call_id TEXT,worker INTEGER,kind TEXT,target TEXT,at REAL);
            CREATE TABLE IF NOT EXISTS views(id INTEGER PRIMARY KEY,at REAL,worker INTEGER,
                call_id TEXT,kind TEXT,data TEXT);
            CREATE TABLE IF NOT EXISTS finals(question TEXT PRIMARY KEY,attempt_id TEXT,version INTEGER,
                designated_by INTEGER,at REAL);
            ''')
            c.executescript(invitations.SCHEMA)
            c.executescript(answer_closure.SCHEMA)
            if call:
                row = c.execute('SELECT * FROM calls WHERE id=?', (call,)).fetchone()
                if not row or row['state'] != 'RUNNING':
                    raise ValueError('No active bound call identity')
                self.w = row['worker']

    def connect(self):
        from db_access import connection
        return connection(self)

    def meta(self, c, key, default=None):
        row = c.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
        return json.loads(row['value']) if row else default

    def set_meta(self, key, value):
        with self.connect() as c:
            c.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', (key, dumps(value)))

    def now(self, c):
        return time.time() - self.meta(c, 'clock_origin', time.time())

    def event(self, c, kind, payload):
        c.execute('INSERT INTO events(at,kind,payload) VALUES(?,?,?)',
                  (self.record_time(c), kind, dumps(dict(payload, call_id=self.call))))

    def record_time(self, c):
        return self._action_timestamp if self._action_timestamp is not None else self.now(c)

    def read(self, c, kind, target):
        c.execute('INSERT INTO reads VALUES(?,?,?,?,?)',
                  (self.call, self.w, kind, str(target), self.record_time(c)))

    def opportunity(self, c, pairs=(), types=(), kind='choice'):
        # No opportunity sets enter observation construction or fitting.
        return None

    def free(self, c):
        return not c.execute("SELECT 1 FROM tasks WHERE owner=? AND state='CLAIMED'",
                             (self.w,)).fetchone()

    def choice_view(self, c, shown_tasks=None, shown_artifacts=None):
        tasks = [dict(t) for t in c.execute("SELECT * FROM tasks WHERE state IN ('OPEN','FAIL') ORDER BY created")]
        if shown_tasks is None or not self.free(c):
            return tasks
        projects = {t['project'] for t in shown_tasks}
        authors = {a['worker'] for a in shown_artifacts
                   if a['project'] in projects or a['verdict'] is None}
        self.opportunity(c, [(self.w, a) for a in authors],
                         sorted({t['project'] + '/' + t['operation'] for t in shown_tasks}))
        return tasks

    def register_call(self, cid, worker):
        if not 1 <= worker <= 32:
            raise ValueError('Worker IDs are 1..32')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            if c.execute("SELECT 1 FROM calls WHERE worker=? AND state='RUNNING'", (worker,)).fetchone():
                raise ValueError('One active session per logical worker')
            c.execute('INSERT INTO calls(id,worker,state,opened) VALUES(?,?,?,?)',
                      (cid, worker, 'RUNNING', self.now(c)))

    def close_call(self, cid, state):
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            row = c.execute('SELECT worker FROM calls WHERE id=?', (cid,)).fetchone()
            c.execute('UPDATE calls SET state=?,closed=? WHERE id=?', (state, self.now(c), cid))
            if not row:
                return
            for t in c.execute("SELECT * FROM tasks WHERE owner=? AND state='CLAIMED'", (row['worker'],)).fetchall():
                c.execute("UPDATE attempts SET state='INTERRUPTED',finished=? WHERE task_id=? AND state='STARTED'",
                          (self.now(c), t['id']))
                c.execute("UPDATE tasks SET state='OPEN',owner=NULL,lease=NULL,expires=NULL WHERE id=?", (t['id'],))
                self.event(c, 'UNFINISHED_SESSION', {'worker': row['worker'], 'task_id': t['id'], 'closed_call': cid})

    def delivery_status(self, c):
        out = []
        for qid, q in self.items.items():
            f = c.execute('SELECT * FROM finals WHERE question=?', (qid,)).fetchone()
            review = None
            if f:
                review = c.execute('''SELECT * FROM reviews WHERE target_attempt=? AND target_version=?
                    ORDER BY at DESC,rowid DESC LIMIT 1''', (f['attempt_id'], f['version'])).fetchone()
            out.append({'question': qid, 'project': q['project'], 'final': dict(f) if f else None,
                        'review': dict(review) if review else None,
                        'delivered': bool(review and review['verdict'] == 'PASS')})
        return out

    def snapshot(self, c, p):
        all_open = self.choice_view(c)
        project = p.get('project')
        offset = max(0, int(p.get('offset', 0)))
        tasks = [t for t in all_open if (not project or t['project'] == project) and (not p.get('question') or t['question']==p['question'])]
        shown = tasks[offset:offset + self.meta(c, 'snapshot_task_limit', 12)]
        shown_ids = {t['id'] for t in shown}
        for t in shown:
            t['specification'] = json.loads(t['specification'])
            t.pop('lease', None)
        # Recent published artifacts are readable inputs, including pending review.
        artifacts = []
        shown_authors = set()
        for a in c.execute('''SELECT attempts.*,tasks.project,tasks.question,tasks.operation FROM attempts
            JOIN tasks ON tasks.id=attempts.task_id WHERE attempts.state='PUBLISHED'
            AND (? IS NULL OR tasks.question=?) ORDER BY finished DESC LIMIT 200''', (p.get('question'),p.get('question'))):
            if (project and a['project'] != project) or (p.get('question') and a['question'] != p['question']):
                continue
            if a['worker'] in shown_authors and not p.get('question'):
                continue
            shown_authors.add(a['worker'])
            art = json.loads(a['artifact'])
            artifacts.append({'id': a['id'], 'worker': a['worker'], 'project': a['project'],
                              'question': a['question'], 'version': a['version'], 'verdict': a['verdict'],
                              'operation': a['operation'], 'preview': None if self.meta(c,'source_first_review',False) else art['text'][:180],
                              'inputs': art.get('inputs', [])})
            if len(artifacts) == self.meta(c, 'snapshot_artifact_limit', 16):
                break
        self.choice_view(c, shown, artifacts)
        participation, cooperation, outcomes, experience = {}, {}, {}, {}
        for e in c.execute("SELECT payload FROM events WHERE kind='DELIVERY'"):
            v = json.loads(e['payload'])
            for typ in v['types']:
                key = str(v['worker']) + '|MultiDoc/' + typ
                participation[key] = participation.get(key, 0) + 1
            for author in v['input_authors']:
                key = '|'.join(map(str, sorted([v['worker'], author])))
                cooperation[key] = cooperation.get(key, 0) + 1
        for a in c.execute("SELECT worker,verdict FROM attempts WHERE state='PUBLISHED'"):
            key = str(a['worker'])
            out = outcomes.setdefault(key, {'PASS': 0, 'FAIL': 0, 'PENDING': 0})
            out[a['verdict'] or 'PENDING'] += 1
        for r in c.execute("SELECT worker,target,kind,COUNT(*) n,MAX(at) latest FROM reads WHERE kind IN ('source','source_excerpt') GROUP BY worker,target,kind ORDER BY latest"):
            x = experience.setdefault(str(r['worker']), {})
            project_name,chunk=r['target'].split('|',1)
            profile=x.setdefault(project_name,{'full_reads':0,'excerpt_reads':0,'chunks':[]})
            profile['full_reads' if r['kind']=='source' else 'excerpt_reads']+=r['n']
            if chunk in profile['chunks']:profile['chunks'].remove(chunk)
            profile['chunks'].append(chunk)
        for projects in experience.values():
            for profile in projects.values():
                profile['distinct_chunks']=len(profile['chunks']);profile['chunks']=profile['chunks'][-8:]
        material_coverage=[]
        for project_name,corpus in self.corpora.items():
            seen={r['target'].split('|',1)[1] for r in c.execute("SELECT DISTINCT target FROM reads WHERE kind='source' AND target LIKE ?",(project_name+'|%',))}
            material_coverage.append({'project':project_name,'total_chunks':len(corpus['chunks']),
                                      'full_read_chunks':len(seen),'unread_examples':[a['id'] for a in corpus['chunks'] if a['id'] not in seen][:8]})
        workload = [dict(t) for t in c.execute("SELECT id,project,operation,owner FROM tasks WHERE state='CLAIMED'")]
        latest = self.meta(c, 'published_summary', {'kind': 'unavailable', 'version': 'cold-start'}) if self.meta(c,'condition')=='history + summary' else {'kind':'history_only','version':'history-only'}
        condition = self.meta(c, 'condition', 'history only')
        statistics = {'kind': 'history_counts_only'}
        if condition == 'history + summary' and latest.get('kind') == 'joint_poisson':
            statistics = {'kind': 'available_version_only', 'version': latest['version'],
                          'meaning': 'Read the complete summary once, then reuse its cached parameters; snapshot is current state/history only.'}
        self.read(c, 'snapshot', latest['version'])
        self.event(c, 'SUMMARY_RETURN', {'worker': self.w, 'version': latest['version'],
                                       'model_returned': statistics['kind'] == 'joint_poisson',
                                       'returned_task_ids': sorted(shown_ids)})
        invitations=[]
        for e in c.execute("SELECT at,payload FROM events WHERE kind='INVITE' ORDER BY at DESC,id DESC LIMIT 100"):
            invitation=json.loads(e['payload'])
            task=c.execute('SELECT state,owner FROM tasks WHERE id=?',(invitation['task_id'],)).fetchone()
            if task and task['state'] in ['OPEN','FAIL','CLAIMED']:
                invitations.append(dict(invitation,at=e['at'],task_state=task['state'],current_owner=task['owner']))
        return {'worker': self.w, 'phase': self.meta(c, 'phase', 'common'), 'organization_context': 'shared task pool',
                'open_task_count': len(tasks), 'next_offset': offset + len(shown),
                'tasks': shown, 'artifacts': artifacts, 'workload': workload,
                'history_counts': {'participation': {k:v for k,v in participation.items() if k.startswith(str(self.w)+'|')},
                                  'cooperation': {k:v for k,v in cooperation.items() if self.w in list(map(int,k.split('|')))},
                                  'verdicts': {str(self.w):outcomes.get(str(self.w),{})}},
                'source_experience': {str(self.w):experience.get(str(self.w),{})}, 'statistics': statistics,
                'material_coverage':material_coverage,
                'record_coverage':None,
                'invitations': invitations,
                'deliveries': [d for d in self.delivery_status(c) if not p.get('question') or d['question']==p['question']][offset:offset+16],
                'question_directory': self.question_directory(c, {'offset':p.get('question_offset',((self.w-1)*12)%len(self.items))}),
                'submission_progress': self.progress(c)}

    def work_overview(self,c):
        priority=self.coverage_priority(c)
        submitted={r['question'] for r in c.execute('SELECT question FROM finals')}
        tasks=[dict(x) for x in c.execute("SELECT id,question,operation,specification,state,owner FROM tasks WHERE state IN ('OPEN','FAIL','CLAIMED') ORDER BY created")]
        tasks.sort(key=lambda t:(priority['active'] and t['question'] in submitted, json.loads(t['specification']).get('purpose')!='first_answer'))
        ready={op:[] for op in OPERATIONS};active=[]
        for t in tasks:
            spec=json.loads(t.pop('specification'));t['expected_types']=spec['expected_types'];t['purpose']=spec.get('purpose');t['inputs']=spec.get('inputs',[])
            if t['state']=='CLAIMED':active.append(t);continue
            for op in t['expected_types']:ready[op].append(t)
        for rows in ready.values():
            for t in rows:
                blockers=[a['id'] for a in active if a['question']==t['question']
                    and a['purpose'] in ['first_answer','correction']
                    and t['purpose'] in ['first_answer','correction']]
                held=[x for x in invitations.responsibility_metadata(c,t['question']) if (x['function']==t['operation'])] if self.meta(c,'invitation_dispatch',False) else []
                t['held_responsibilities']=held
                t['claimable_now']=not blockers and not any(x['recipient']!=self.w or not x['issuer_committed'] for x in held) and not any(a['question']==t['question'] and a['operation']==t['operation'] and a['owner']!=self.w for a in active)
                t['blocking_answer_integration_ids']=blockers
            rows.sort(key=lambda t:(priority['active'] and t['question'] in submitted,not t['claimable_now']))
        targets=[]
        for a in c.execute("SELECT a.id,a.worker,a.version,a.artifact,t.question FROM attempts a JOIN tasks t ON a.task_id=t.id WHERE a.state='PUBLISHED' ORDER BY (t.question IN (SELECT question FROM finals)),a.finished DESC LIMIT 60"):
            if a['worker']==self.w:continue
            if c.execute('SELECT 1 FROM reviews WHERE target_attempt=? AND target_version=?',(a['id'],a['version'])).fetchone():continue
            art=json.loads(a['artifact']);targets.append({'id':a['id'],'worker':a['worker'],'version':a['version'],'question':a['question'],'types':art['classification']['types'],'preview':None if self.meta(c,'source_first_review',False) else art['text'][:140]})
        targets.sort(key=lambda a:priority['active'] and a['question'] in submitted)
        self.read(c,'work_overview','ready-and-focus')
        return {'coordination':worker_packet(self,c,self.w) if self.meta(c,'demand_aware_dispatch',False) else None,'quality_status':self.quality_status(c),'coverage_priority':priority,'coverage_opportunities':self.coverage_opportunities(c),'ready_work':{op:{'count':len(v),'claimable_now_count':sum(t['claimable_now'] for t in v),'unsubmitted_count':sum(t['question'] not in submitted for t in v),'examples':v[:6], 'blocked_examples':[t for t in v if not t['claimable_now']][:2], 'submitted_examples':[t for t in v if t['question'] in submitted][:2]} for op,v in ready.items()},'active_work':active,'reviewable_versions':targets[:12],
                'submitted_reviewable_versions':[a for a in targets if a['question'] in submitted][:4],
                'focus':[{k:v for k,v in self.meta(c,'focus_'+str(w)).items() if not self.meta(c,'source_first_review',False) or k!='reason'} for w in range(1,33) if self.meta(c,'focus_'+str(w)) is not None],
                'activation':self.meta(c,'activation_state',{}),'questions':self.question_directory(c,{'offset':((self.w-1)*12)%max(1,priority['unsubmitted'] if priority['active'] else len(self.items))}),
                'meaning':'Current state and example candidates only; no role allocation or judgment of evidence sufficiency.'}

    def member_profile(self, c, worker):
        projects = {}
        for r in c.execute("SELECT target,kind,COUNT(*) n FROM reads WHERE worker=? AND kind IN ('source','source_excerpt') GROUP BY target,kind", (worker,)):
            project, chunk = r['target'].split('|', 1)
            x = projects.setdefault(project, {'full_reads':0,'excerpt_reads':0,'chunks':[]})
            x['full_reads' if r['kind']=='source' else 'excerpt_reads'] += r['n']
            if chunk not in x['chunks']: x['chunks'].append(chunk)
        for x in projects.values():
            x['distinct_chunks'] = len(x['chunks']); x['chunks'] = x['chunks'][-8:]
        outcomes = {r['verdict'] or 'PENDING':r['n'] for r in c.execute("SELECT verdict,COUNT(*) n FROM attempts WHERE worker=? AND state='PUBLISHED' GROUP BY verdict", (worker,))}
        return {'worker':worker, 'source_experience':projects, 'validation':outcomes,
                'workload':[dict(r) for r in c.execute("SELECT id,project,operation FROM tasks WHERE owner=? AND state='CLAIMED'", (worker,))]}

    def read_summary(self, c):
        if self.meta(c, 'phase') == 'common_warmup' or self.meta(c, 'condition') != 'history + summary':
            raise ValueError('No statistical summary query in this phase; use current state and history')
        latest = self.meta(c, 'published_summary', {}) if self.meta(c, 'condition') == 'history + summary' else {}
        if latest.get('kind') != 'joint_poisson':
            raise RuntimeError('LATEST_SUMMARY_MISSING: summary branch requires its latest complete fitted summary')
        if latest.get('version') != self.meta(c, 'active_summary_version', latest.get('version')):
            raise RuntimeError('LATEST_SUMMARY_MISSING: published version differs from the active publication')
        try:
            parameters = parameter_payload(latest)
        except (ValueError, TypeError, KeyError) as exc:
            raise RuntimeError('LATEST_SUMMARY_MISSING: incomplete/nonfinite parameter packet: ' + str(exc))
        version = latest['version']
        existing = c.execute("SELECT data FROM views WHERE call_id=? AND kind='statistical_summary' ORDER BY id", (self.call,)).fetchall()
        if existing:
            # The first actual full read pins this call's immutable version.
            # A later background publication cannot invalidate its decisions.
            version = json.loads(existing[0]['data'])['version']
            self.read(c, 'summary_cache_request', version)
            return {'available': True, 'version': version, 'cached_in_this_session': True,
                    'meaning': 'Reuse the complete parameter packet already returned. This repeated board request still costs one action.'}
        digest = parameter_digest(parameters)
        cache = self.root / 'summary_cache' / self.call / (version + '.json')
        cache.parent.mkdir(parents=True, exist_ok=True)
        saved = {'call_id': self.call, 'worker': self.w, 'parameters': parameters}
        if cache.exists():
            if json.loads(cache.read_text()) != saved:
                raise ValueError('Immutable session parameter cache changed')
        else:
            with cache.open('x') as handle:
                handle.write(dumps(saved))
        result = {'available': True, 'version': version, 'parameters': parameters,
                  'parameter_count': 140, 'latent_vector_count': 36,
                  'completed_calls': latest['completed_calls'], 'cutoff_event_id': latest.get('cutoff_event_id'),
                  'interval': {'start': latest.get('start'), 'end': latest.get('end')},
                  'record_scope': latest.get('record_scope'),
                  'support_fields': ['participation_count', 'cooperation_count', 'type_counts_in_type_keys_order'],
                  'worker_support': [[row.get('participation_count'), row.get('cooperation_count'),
                                      [row.get('type_counts', {}).get(op.split('/')[-1]) for op in latest['type_keys']]]
                                     for row in latest['worker_support']],
                  'parameter_sha256': digest,
                  'local_cache': {'version': version, 'parameter_sha256': digest},
                  'cache_rule': 'Reuse this first-read version throughout this session. Background updates serve other sessions; state refreshes, new tasks and changed candidates do not require another statistical read.',
                  'meaning': 'Complete fixed-node fitted cumulative count representation. Zero activity means missing record support, not inability. Worker decides work and partners using current state and evidence.'}
        self.read(c, 'full_summary', version)
        c.execute('INSERT INTO views(at,worker,call_id,kind,data) VALUES(?,?,?,?,?)',
                  (self.record_time(c), self.w, self.call, 'statistical_summary', dumps({'version': version, 'returned': result})))
        self.event(c, 'SUMMARY_RETURN', {'worker': self.w, 'version': version, 'model_returned': True, 'interface': 'full_summary', 'parameter_sha256': result['parameter_sha256']})
        self.event(c, 'SUMMARY_UPDATE_READ', {'worker': self.w, 'version': version, 'interface': 'full_summary'})
        return result

    def check_summary_choice(self, c, choice, task_id=None, worker=None):
        statuses = ['used', 'considered_not_used', 'single_option', 'unavailable']
        if not isinstance(choice, dict) or choice.get('status') not in statuses or not isinstance(choice.get('interpretation'), str) or not choice['interpretation'].strip():
            raise ValueError('State use/non-use with a concrete interpretation')
        latest = self.meta(c, 'published_summary', {}) if self.meta(c, 'condition') == 'history + summary' else {}
        available = latest.get('kind') == 'joint_poisson'
        if self.meta(c, 'phase') == 'history_summary' and not available:
            raise RuntimeError('LATEST_SUMMARY_MISSING: summary-branch choice cannot fall back to unavailable')
        if task_id is not None and not c.execute('SELECT 1 FROM tasks WHERE id=?', (task_id,)).fetchone():
            raise ValueError('Unknown selected task')
        selected_worker = self.w if worker is None else worker
        if type(selected_worker) is not int or not 1 <= selected_worker <= 32:
            raise ValueError('Valid selected worker identity required')
        if choice['status'] == 'unavailable':
            if available:
                raise ValueError('A fitted summary is available: read it once and record considered_not_used with the actual fallback reason')
            if choice.get('version') is not None or choice.get('alternatives', []):
                raise ValueError('Unavailable requires null version and no fitted alternatives')
            return
        if not available:
            raise ValueError('No fitted model summary in this condition; record unavailable')
        views = [json.loads(row['data']) for row in c.execute("SELECT data FROM views WHERE call_id=? AND kind='statistical_summary'", (self.call,))]
        if not views or choice.get('version') != views[0]['version'] or not views[0]['returned'].get('parameters'):
            raise ValueError('Read this complete summary version once in the current session before recording a choice')
        # Alternatives and adopted values are optional descriptive declarations.
        # The selected task and worker are recorded by the actual CLAIM/INVITE.
        alternatives=choice.get('alternatives', [])
        if not isinstance(alternatives,list):
            raise ValueError('Optional alternatives must be a list of descriptive strings or legal identity objects')
        for alternative in alternatives:
            if isinstance(alternative,str) and alternative.strip():
                continue  # Descriptive text only, not a validated comparison or selection.
            valid=isinstance(alternative,dict) and type(alternative.get('worker')) is int and 1<=alternative['worker']<=32
            if valid and 'function' in alternative:
                valid=alternative['function'] in ['MultiDoc/'+op for op in OPERATIONS]
            elif valid:
                valid=isinstance(alternative.get('task_id'),str) and bool(c.execute('SELECT 1 FROM tasks WHERE id=?',(alternative['task_id'],)).fetchone())
            if not valid:
                raise ValueError('Optional alternatives must be descriptive strings or legal task/function and worker identities')

    def act_raw(self, raw):
        request_error = None
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict) or not isinstance(payload.get('action'), str):
                raise ValueError('Board request must be an object with a string action')
        except (ValueError, TypeError) as exc:
            payload = None
            request_error = BoardRejection(str(exc), 'INVALID_BOARD_REQUEST', {
                'instruction': 'Build the payload as a JavaScript object and use JSON.stringify(payload). Correct it in this call; this rejection consumes one board action.'})
        return self.act(payload, request_error=request_error,
                        request_sha256=hashlib.sha256(raw.encode()).hexdigest() if request_error else None)

    def act(self, payload, request_error=None, request_sha256=None):
        budget_charged = False
        self.last_action_ordinal = None
        try:
            # Charge before request validation, including malformed JSON and missing action.
            with self.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                call = c.execute('SELECT * FROM calls WHERE id=?', (self.call,)).fetchone()
                if not call or call['state'] != 'RUNNING':
                    raise ValueError('No active bound call identity')
                if call['actions'] >= self.meta(c, 'max_board_actions', 40):
                    raise BoardRejection('Session board action limit reached', 'BOARD_ACTION_LIMIT',
                                         {'instruction': 'Finish this session without further board calls; no additional action is executed.'})
                c.execute('UPDATE calls SET actions=actions+1 WHERE id=?', (self.call,))
                self.last_action_ordinal = call['actions'] + 1
            budget_charged = True
            if request_error:
                raise request_error
            if not isinstance(payload, dict) or not isinstance(payload.get('action'), str):
                raise ValueError('Board request must be an object with a string action')
            result = self._act(payload)
            ok, error = True, None
        except Exception as exc:
            result, ok, error = None, False, str(exc)
            error_code=getattr(exc,'code',None)
            recovery=getattr(exc,'recovery',None)
            failure_class='protocol' if error.startswith('LATEST_SUMMARY_MISSING:') else ('ordinary' if isinstance(exc,(ValueError,KeyError,TypeError)) else 'technical')
            if recovery is None:
                hints={'Unknown question':'Copy the exact question ID from questions or question_status; do not reconstruct IDs.',
                    'Question already has an answer; propose a specific correction if needed':'Refresh question_status before proposing first_answer. If submitted, choose another unmet need or a concrete correction/review with its reason.',
                    'Optional alternatives must be descriptive strings or legal task/function and worker identities':'Prefer the minimal summary_use with status, version and interpretation; alternatives are optional descriptive records, not selected identities.'}
                if error in hints:recovery={'instruction':hints[error]}
                elif failure_class=='ordinary':
                    recovery={'instruction':'Continue in this same session and original budget. '
                              'Read the relevant current state, correct the request using this reason, '
                              'and verify any uncertain write before retrying it; do not repeat unchanged rejected inputs.'}
            if recovery is None and failure_class in ['technical','protocol']:
                recovery={'instruction':'A terminal board failure occurred. Stop new work; the controller will preserve evidence and drain existing turns. Do not retry this action.'}
            with self.connect() as rejection:
                rejection.execute('BEGIN IMMEDIATE')
                self.event(rejection,'ACTION_REJECTED',{'worker':self.w,'action':payload.get('action') if isinstance(payload,dict) else None,'payload':payload,'reason':error,'failure_class':failure_class,'error_code':error_code,'recovery':recovery,'request_sha256':request_sha256,'budget_charged':budget_charged})
                if failure_class=='protocol':
                    rejection.execute('INSERT OR REPLACE INTO meta VALUES(?,?)', ('protocol_failure', dumps({'kind': error_code or failure_class, 'call_id': self.call, 'reason': error})))
        finally:
            self._action_timestamp = None
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            budget = self.meta(c, 'session_budget')
            if budget is None:
                raise RuntimeError('Missing controller budget')
            latest = self.meta(c, 'published_summary', {}) if self.meta(c,'condition')=='history + summary' else {}
            available = latest.get('kind') == 'joint_poisson'
            header = {'session_budget':budget, 'submission_progress':self.progress(c),'coverage_priority':self.coverage_priority(c),
                      'session_phase':self.meta(c,'phase'),
                      'latest_summary_version':latest.get('version') if available else None,
                      'session_summary_version':next((json.loads(v['data'])['version'] for v in c.execute("SELECT data FROM views WHERE call_id=? AND kind='statistical_summary' ORDER BY id",(self.call,))),None),
                      'summary_health':self.meta(c,'summary_health',{}) if self.meta(c,'condition')=='history + summary' else {}}
            if self.meta(c,'demand_aware_dispatch',False):
                token=material_event_id(c)
                header['material_event_id']=token
                c.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('demand_observed_'+str(self.call),dumps(token)))
            call=c.execute('SELECT actions FROM calls WHERE id=?',(self.call,)).fetchone()
            maximum=self.meta(c,'max_board_actions',40)
            header['session_action_budget']={'maximum':maximum,'used':call['actions'],
                                             'remaining':max(0,maximum-call['actions'])}
            if ok and payload.get('action') in ['finish','designate_final','abandon_review']:
                header['continuation_check']={
                    'after_action':payload['action'],
                    'remaining_actions':max(0,maximum-call['actions']),
                    'worker_has_active_work':not self.free(c),
                    'coverage_complete':header['coverage_priority']['coverage_complete'],
                    'instruction':('If result.designated is true, your answer is already submitted. Do not issue a duplicate designation. ' if answer_closure.enabled(c) else 'If an eligible final answer was just published, designate it first. ')+
                                  'Then use the latest returned state and remaining budget to assess another useful work. '
                                  'Advance uncovered questions first; bounded review or correction follows the shared coverage policy. '
                                  'Continue if feasible; otherwise explain the concrete stop reason in continuation_assessment. '
                                  'No extra board read is required merely to perform this assessment.',
                    'scope':'Decision reminder only; no assigned task, answer content or evidence-sufficiency judgment.'}
        response={'ok':ok,'result':result,'error':error,'shared_context':header}
        if not ok:response.update(failure_class=failure_class,error_code=error_code,recovery=recovery)
        if request_sha256 is not None:response['request_sha256']=request_sha256
        return response

    def progress(self,c):
        rows=self.delivery_status(c)
        return {'total':len(rows),'submitted':sum(r['final'] is not None for r in rows),
                'unsubmitted':sum(r['final'] is None for r in rows),
                'submitted_without_review':sum(r['final'] is not None and r['review'] is None for r in rows),
                'peer_PASS':sum(r['delivered'] for r in rows),
                'meaning':'Peer PASS is not benchmark correctness. Use questions for all IDs and statuses.'}

    def question_directory(self,c,p):
        priority=self.coverage_priority(c)
        requested_status=p.get('status')
        deliveries={x['question']:x for x in self.delivery_status(c)}
        rows=[]
        for q in self.items.values():
            d=deliveries[q['_id']]
            status='unsubmitted' if d['final'] is None else ('peer_PASS' if d['delivered'] else 'awaiting_PASS')
            if p.get('question') and q['_id']!=p['question']:continue
            if p.get('sub_domain') and q['sub_domain']!=p['sub_domain']:continue
            if requested_status and status!=requested_status:continue
            if p.get('query') and p['query'].casefold() not in q['question'].casefold():continue
            extra={}
            if self.meta(c,'coverage_policy',False):
                state=self.question_state(c,q['_id']);extra={'work_stage':state['stage'],'published_artifact_count':len(state['artifacts']),'active_work_count':len(state['active_work'])}
            review=d['review']
            if review and self.meta(c,'source_first_review',False):review={k:v for k,v in review.items() if k!='reason'}
            rows.append(dict(q,status=status,final=d['final'],review=review,**extra))
        if priority['active'] and not requested_status:
            rows.sort(key=lambda row:row['status']!='unsubmitted')
        offset=request_offset(p.get('offset',0)); size=12
        self.read(c,'question_directory',str(offset))
        return {'total_matching':len(rows),'questions':rows[offset:offset+size],
                'next_offset':offset+size if offset+size<len(rows) else None}

    def source_text(self,cid):
        with sqlite3.connect('file:'+str(self.root/'sources.sqlite')+'?mode=ro',uri=True) as c:
            row=c.execute('SELECT text FROM chunks WHERE id=?',(cid,)).fetchone()
        if row is None:raise ValueError('Unknown source chunk')
        return row[0]


    def _act(self, payload):
        p = dict(payload)
        action = p.pop('action')
        for field in ('project','question','task_id','attempt_id','lease'):
            if field in p and p[field] is not None and not isinstance(p[field],str):
                raise ValueError(field+' must be a string identity')
        if 'query' in p and p['query'] is not None and not isinstance(p['query'],str):
            raise ValueError('query must be a string')
        with self.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            self._action_timestamp = self.now(c)
            if self.meta(c,'invitation_dispatch',False):invitations.refresh(self,c)
            self.review_stage_guard(c,action,p)
            if action in ('claim','begin_review'):invitations.guard_claim(self,c,action,p)
            if action == 'coordinate':return invitations.coordinate(self,c,p)
            if action == 'read_ticket':return invitations.read_ticket(self,c,p)
            if action == 'decline_ticket':return invitations.decline(self,c,p)
            if action == 'begin_review':return self.begin_source_review(c,p)
            if action == 'commit_review_judgment':return self.commit_review_judgment(c,p)
            if action == 'record_review_checks' and pro_review.enabled(self,c):return pro_review.record_checks(self,c,p)
            if action == 'abandon_review':return self.abandon_source_review(c,p)
            if action == 'coverage_status':return self.coverage_status(c,p)
            if action == 'demand_status':
                self.read(c,'demand_status','metadata-only')
                return worker_packet(self,c,self.w)
            if action == 'overview':
                return self.work_overview(c)
            if action == 'quality_status':
                offset=p.get('offset',0)
                if type(offset) is not int or offset<0:raise ValueError('Nonnegative integer offset required')
                self.read(c,'quality_status',str(offset))
                return self.quality_status(c,offset)
            if action == 'focus':
                function=p.get('function')
                if function is not None and function not in OPERATIONS:raise ValueError('Unknown functional focus')
                if not isinstance(p.get('reason'),str) or not p['reason'].strip():raise ValueError('Focus requires an experience or demand reason')
                value={'worker':self.w,'function':function,'reason':p['reason'],'at':self.now(c),'nonexclusive':True}
                c.execute('INSERT OR REPLACE INTO meta VALUES(?,?)',('focus_'+str(self.w),dumps(value)))
                self.event(c,'FOCUS',value)
                return value
            if action == 'question_status':
                return self.observe_question(c,p['question'],p)
            if action == 'questions':
                return self.question_directory(c,p)
            if action == 'snapshot':
                self.record_broad_exposure(c,'snapshot')
                return self.snapshot(c, p)
            if action == 'summary':
                return self.read_summary(c)
            if action == 'member_profile':
                worker=p.get('worker')
                if type(worker) is not int or not 1<=worker<=32:raise ValueError('Valid worker identity required')
                self.read(c,'member_profile',str(worker))
                return dict(self.member_profile(c,worker),focus=self.meta(c,'focus_'+str(worker),None))
            if action == 'task_status':
                row=c.execute('SELECT * FROM tasks WHERE id=?',(p.get('task_id'),)).fetchone()
                if row is None:raise ValueError('Unknown task')
                result=dict(row);result['specification']=json.loads(result['specification']);result.pop('lease',None)
                self.record_broad_exposure(c,'task_status',result['question'])
                self.read(c,'task_status',result['id'])
                return result
            if action == 'sources':
                self.read(c,'source_index',p.get('question','all'))
                qid=p.get('question')
                if qid and qid not in self.items:raise ValueError('Unknown question')
                chunks=[x for x in self.corpora['MultiDoc']['chunks'] if not qid or x['question']==qid]
                offset=request_offset(p.get('offset',0))
                return {'project':'MultiDoc','total_chunks':len(chunks),
                        'chunks':chunks[offset:offset+24],
                        'next_offset':offset+24 if offset+24<len(chunks) else None,
                        'question_directory_action':'questions'}
            if action in ['search','read_source']:
                if p.get('project')!='MultiDoc' or p.get('question') not in self.items:
                    raise ValueError('Supply project MultiDoc and an exact question ID')
                src=[x for x in self.corpora['MultiDoc']['chunks'] if x['question']==p['question']]
                if action=='search':
                    pattern=p.get('pattern')
                    recovery={'instruction':'Supply a valid Python regular expression string. Correct the pattern in this same turn and original budget; escape regex metacharacters when searching literal text. This rejection consumes one board action.'}
                    if not isinstance(pattern,str):
                        raise BoardRejection('Search pattern must be a string','INVALID_SEARCH_PATTERN',recovery)
                    try:
                        regex=re.compile(pattern,re.I)
                    except (re.error,OverflowError,RecursionError) as exc:
                        # Only errors caused by compilation of the submitted pattern are
                        # ordinary rejections. Storage and execution errors remain terminal.
                        raise BoardRejection('Invalid search pattern: '+str(exc),'INVALID_SEARCH_PATTERN',recovery) from exc
                    matches=[]
                    for chunk in src:
                        text=self.source_text(chunk['id'])
                        for match in regex.finditer(text):
                            matches.append({'chunk':chunk['id'],'text':text[max(0,match.start()-250):match.end()+500]})
                            if len(matches)>=30:break
                        if len(matches)>=30:break
                    self.read(c,'search','MultiDoc|'+p['question']+'|'+p['pattern'])
                    for cid in sorted({x['chunk'] for x in matches}):self.read(c,'source_excerpt','MultiDoc|'+cid)
                    return matches
                ids=p['chunks']
                if not 1<=len(ids)<=3 or len(ids)!=len(set(ids)):raise ValueError('Read one to three distinct chunk IDs')
                selected=[dict(x,text=self.source_text(x['id'])) for x in src if x['id'] in ids]
                if len(selected)!=len(ids):raise BoardRejection('Chunks must belong to the selected question','INVALID_SOURCE_CHUNK',{'question':p['question'],'invalid_chunks':[x for x in ids if x not in {z['id'] for z in selected}],'next_action':{'action':'sources','question':p['question']},'instruction':'Copy actual returned chunk IDs; numbering need not start at 0000.'})
                for x in selected:self.read(c,'source','MultiDoc|'+x['id'])
                return selected
            if action == 'read_artifact':
                a = self.published(c, p['attempt_id'])
                self.read(c, 'artifact', a['id'] + '|' + str(a['version']))
                self.opportunity(c, [(self.w, a['worker'])], kind='actual_artifact_read')
                self.record_artifact_exposure(c,a)
                value = dict(a, artifact=json.loads(a['artifact']))
                if pro_review.enabled(self,c):
                    plan=pro_review.expose_plan(self,c,a)
                    if plan is not None:value['pro_review_checks']=plan
                return value
            if action == 'propose':
                invitations.guard_propose(self,c,p)
                expected=p.get('expected_types')
                if not isinstance(expected,list) or not expected or len(expected)!=len(set(expected)) or any(x not in OPERATIONS for x in expected):
                    raise ValueError('expected_types must list distinct planned types; delivered types are computed later')
                p['operation']=expected[0]
                if p['project'] not in self.corpora:
                    raise ValueError('Unknown project or operation')
                qid = p.get('question')
                if not qid:raise ValueError('Each work must name one benchmark question; use separate work IDs when batching questions')
                if qid and (not self.meta(c, 'questions_open', False) or qid not in self.items or self.items[qid]['project'] != p['project']):
                    raise ValueError('Question is not open in this project')
                refs=p.get('inputs',[])
                if not isinstance(refs,list) or any(not isinstance(ref,str) for ref in refs):raise ValueError('inputs must list artifact IDs')
                for ref in refs:
                    self.published(c, ref)
                if not p.get('description') or not p.get('acceptance'):
                    raise ValueError('Description and acceptance required')
                if self.meta(c,'coverage_policy',False):self.coverage_proposal(c,p)
                resolution_extra=answer_closure.prepare(self,c,p)
                tid = 'T-' + uuid.uuid4().hex
                spec = {k: p.get(k) for k in ['description','acceptance','inputs','parent','tags','expected_types','purpose','target_attempt','follow_up_reason']}
                spec.update(resolution_extra)
                c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',
                          (tid,p['project'],p['operation'],qid,dumps(spec),'OPEN',None,None,None,self.now(c)))
                self.event(c, 'PROPOSE', {'worker':self.w,'task_id':tid,'question':qid,'type_key':p['project']+'/'+p['operation']})
                return {'task_id':tid,'question_state':self.observe_question(c,qid),
                        'state_reuse':'Use this observed question_state.revision for an immediate CLAIM. '
                                      'No duplicate question_status is needed unless circumstances change; '
                                      'atomic stale-revision and active-claim checks still apply.'}
            if action == 'claim':
                return self.claim_task(c,p)
            if action == 'finish':
                result=self.finish_delivery(c,p)
                if 'coordination' in p:
                    key='finish_coordination_'+p['attempt_id']
                    previous=self.meta(c,key)
                    fingerprint=invitations.digest(p['coordination'])
                    if previous:
                        if previous['sha256']!=fingerprint:raise ValueError('IMMUTABLE_FINISH_COORDINATION')
                        result['coordination']=previous['result']
                    else:
                        if result.get('idempotent'):raise ValueError('LATE_FINISH_COORDINATION_USE_COORDINATE')
                        result['coordination']=invitations.coordinate(self,c,p['coordination'])
                        c.execute('INSERT INTO meta VALUES(?,?)',(key,dumps({'sha256':fingerprint,'result':result['coordination']})))
                return result
            if action == 'review':
                raise ValueError('Publish review as a structured result in finish; no separate review action or duplicate summary count')
            if action == 'designate_final':
                a = self.published(c,p['attempt_id'])
                t = c.execute('SELECT * FROM tasks WHERE id=?',(a['task_id'],)).fetchone()
                qid = p['question']; art = json.loads(a['artifact'])
                if qid not in self.items or t['question']!=qid or 'inference' not in art.get('classification',{}).get('types',[]) or not art.get('final_choice'):
                    raise ValueError('Designate a question-specific inference answer with its final choice')
                if a['worker']!=self.w:
                    self.require_read(c,a)
                if not c.execute('SELECT 1 FROM finals WHERE question=?',(qid,)).fetchone():
                    if self.meta(c,'require_first_answer_peer_input',True) and not art.get('external_input_uses'):raise ValueError('First answer requires a substantive declared use of another worker result')
                if self.meta(c,'coverage_policy',False):
                    old=c.execute('SELECT * FROM finals WHERE question=?',(qid,)).fetchone()
                    if old and old['attempt_id']!=a['id']:
                        spec=json.loads(t['specification'])
                        if spec.get('purpose')!='correction' or not spec.get('follow_up_reason'):raise ValueError('Replacing a final answer requires an explicit corrective task')
                c.execute('INSERT OR REPLACE INTO finals VALUES(?,?,?,?,?)',(qid,a['id'],a['version'],self.w,self.now(c)))
                self.event(c,'DESIGNATE_FINAL',{'worker':self.w,'question':qid,'attempt_id':a['id'],'version':a['version']})
                if self.meta(c,'coverage_policy',False):
                    self.retire_first_answers(c,qid);self.retire_obsolete_reviews(c,qid)
                return {'designated':True,'peer_review_required_for_submission':False}
            if action == 'reopen':
                t = c.execute('SELECT * FROM tasks WHERE id=?',(p['task_id'],)).fetchone()
                if not t or t['state'] in ['CLAIMED','SUPERSEDED'] or not p.get('reason'):
                    raise ValueError('Reopen non-running task with a correction reason')
                c.execute("UPDATE tasks SET state='OPEN',owner=NULL WHERE id=?",(t['id'],))
                self.event(c,'REOPEN',{'worker':self.w,'task_id':t['id'],'reason':p['reason']})
                return {'reopened':True}
            if action == 'invite':
                if self.meta(c,'invitation_dispatch',False):raise ValueError('Use coordinate with an exact work ticket; legacy invite does not authorize a wake')
                if not 1 <= p['worker'] <= 32 or not p.get('reason') or not c.execute('SELECT 1 FROM tasks WHERE id=?',(p['task_id'],)).fetchone():
                    raise ValueError('Existing task, worker and reason required')
                self.check_summary_choice(c,p.get('summary_use'),task_id=p['task_id'],worker=p['worker'])
                busy=bool(c.execute("SELECT 1 FROM tasks WHERE owner=? AND state='CLAIMED'",(p['worker'],)).fetchone())
                self.event(c,'INVITE',{'from':self.w,'to':p['worker'],'task_id':p['task_id'],
                                      'reason':p['reason'],'invited_busy_at_invitation':busy,'summary_use':p['summary_use']})
                return {'invited':p['worker'],'exclusive_assignment':False}
            raise ValueError('Unknown action')

    def claim_task(self,c,p):
        if not self.free(c) or not p.get('reason'):
            raise ValueError('One execution task per worker; choice reason required')
        self.choice_view(c)
        t = c.execute('SELECT * FROM tasks WHERE id=?',(p['task_id'],)).fetchone()
        if not t or t['state'] not in ['OPEN','FAIL']:
            self.event(c, 'CLAIM_CONFLICT', {'worker':self.w,'task_id':p['task_id']})
            return {'claimed':False}
        if answer_closure.stale(c,t):raise ValueError('RESOLUTION_STATE_CHANGED_REFRESH_AND_REASSESS_TASK')
        if self.meta(c,'coverage_policy',False):self.coverage_claim(c,t,p)
        choice = p.get('summary_use')
        latest = self.meta(c, 'published_summary', {})
        self.check_summary_choice(c,choice,task_id=t['id'])
        answer_closure.register(c,t['question'],t['id'],json.loads(t['specification']))
        lease, aid = uuid.uuid4().hex, 'A-'+uuid.uuid4().hex
        now = self.now(c)
        c.execute("UPDATE tasks SET state='CLAIMED',owner=?,lease=?,expires=? WHERE id=?",
                  (self.w,lease,now+1300,t['id']))
        version = c.execute("SELECT COUNT(*) FROM attempts WHERE task_id=? AND state='PUBLISHED'",(t['id'],)).fetchone()[0]+1
        c.execute('INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?,?)',(aid,t['id'],self.w,now,None,version,None,None,'STARTED'))
        g = t['project']+'/'+t['operation']
        self.opportunity(c,types=[g],kind='actual_start')
        self.event(c,'DECISION',{'worker':self.w,'task_id':t['id'],'reason':p['reason'],
                   'partner':p.get('partner'),'summary_use':choice,'summary_version':latest.get('version')})
        self.event(c,'ACT_START',{'worker':self.w,'type_key':g,'attempt_id':aid,'task_id':t['id']})
        return {'claimed':True,'attempt_id':aid,'lease':lease}

    def finish_delivery(self,c,p):
        a=c.execute('SELECT * FROM attempts WHERE id=?',(p['attempt_id'],)).fetchone()
        if not a or a['worker']!=self.w:raise ValueError('Wrong attempt owner')
        t=c.execute('SELECT * FROM tasks WHERE id=?',(a['task_id'],)).fetchone()
        art=dict(p['artifact'])
        if a['state']=='PUBLISHED':
            previous=json.loads(a['artifact'])
            if previous['submitted_payload']==art:
                return {'attempt_id':a['id'],'version':a['version'],'classification':previous['classification'],'idempotent':True}
            raise ValueError('Published work is immutable; reopen for genuine new work, not repeated posting')
        if a['state']!='STARTED' or t['lease']!=p['lease'] or t['expires']<self.now(c):
            raise ValueError('Closed attempt or invalid lease')
        submitted=json.loads(dumps(art));classification=classify(art)
        answer_closure.validate(self,c,t,art,classification)
        refs=art.get('inputs',[])
        if not isinstance(refs,list) or any(not isinstance(ref,str) for ref in refs) or len(refs)!=len(set(refs)):raise ValueError('Distinct input artifact IDs required')
        inputs=[self.published(c,ref) for ref in refs]
        for upstream in inputs:
            self.require_read(c,upstream)
            task=c.execute('SELECT question FROM tasks WHERE id=?',(upstream['task_id'],)).fetchone()
            if task['question']!=t['question']:raise ValueError('Inputs must concern the work question')
        quotes=art.get('source_quotes',[])
        if not isinstance(quotes,list):raise ValueError('source_quotes must be a list')
        for quote_index,q in enumerate(quotes):
            chunks={x['id'] for x in self.corpora['MultiDoc']['chunks'] if x['question']==t['question']}
            if not isinstance(q,dict) or q.get('project')!='MultiDoc' or q.get('chunk') not in chunks or not isinstance(q.get('quote'),str) or not q['quote'].strip():
                raise ValueError('Quotes require this question, chunk and nonempty literal text')
            if not c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind IN ('source','source_excerpt') AND target=?",(self.call,'MultiDoc|'+q['chunk'])).fetchone():
                raise BoardRejection('Read or search the cited source first','SOURCE_NOT_READ_IN_CALL',{'quote_index':quote_index,'next_action':{'action':'read_source','project':'MultiDoc','question':t['question'],'chunks':[q['chunk']]},'instruction':'A peer quotation is not a source read in this call; alternatively support the result with the actually read peer artifact itself.'})
            if literal_quote(q['quote']) not in literal_quote(self.source_text(q['chunk'])):
                raise BoardRejection('Quote is not present in cited source','QUOTE_NOT_LITERAL',{'quote_index':quote_index,'chunk':q['chunk'],'question':t['question'],'match_rule':QUOTE_MATCH_RULE,'instruction':'Use a short contiguous quotation copied from this exact chunk. Do not paraphrase, combine distant sentences, change punctuation or remove PDF hyphens. Check the chunk attached to the returned text.'})
        searches=art.get('search_records',[])
        if not isinstance(searches,list):raise ValueError('search_records must be a list')
        for search in searches:
            if not isinstance(search,dict) or search.get('question')!=t['question'] or not isinstance(search.get('pattern'),str):
                raise ValueError('Search evidence must identify this question and an actual pattern')
            if not c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind='search' AND target=?",(self.call,'MultiDoc|'+t['question']+'|'+search['pattern'])).fetchone():
                raise ValueError('Cited search was not performed in this session')
        allowed=set(refs)|{'Q'+str(j) for j in range(len(quotes))}|{'S'+str(j) for j in range(len(searches))}
        used=set()
        for r in art['results']:
            if not set(r['evidence_refs'])<=allowed:raise ValueError('Unresolved evidence_refs')
            used.update(set(r['evidence_refs'])&set(refs))
        self.validate_source_review(c,t,art)
        self.validate_answer_checks(c,t,art)
        review_rows=[]
        for r in classification['reviews']:
            if r['target'] not in refs:raise ValueError('Review target must be an actual input')
            target=next(x for x in inputs if x['id']==r['target'])
            if target['worker']==self.w or target['version']!=r['version']:
                raise ValueError('Review another worker exact published version')
            if (r['target'],r['version']) in [(x['target'],x['version']) for x in review_rows]:
                raise ValueError('One review per target version within a work')
            review_rows.append(r);used.add(r['target'])
        if set(refs)!=used:raise ValueError('Each listed input must support a result or be its review target')
        uses=art.get('input_uses',{})
        if not isinstance(uses,dict) or set(uses)!=set(refs) or any(not isinstance(v,str) or not v.strip() for v in uses.values()):
            raise ValueError('input_uses must explain how every input contributes')
        external=[x['id'] for x in inputs if x['worker']!=self.w]
        if art.get('final_choice'):
            if self.meta(c,'require_first_answer_peer_input',True) and not external:raise ValueError('An answer must use a published peer result')
            syn=next(r['data'] for r in art['results'] if r['kind']=='synthesis')
            if set(syn['input_uses'])!=set(refs):raise ValueError('Synthesis input_uses must list actual input IDs')
        art.update(submitted_payload=submitted,classification=classification,
                   input_versions=[{'id':x['id'],'version':x['version'],'author':x['worker']} for x in inputs],
                   external_input_uses=external,source_quote_checks=[dict(q,present=True,match_rule=QUOTE_MATCH_RULE) for q in quotes])
        c.execute("UPDATE attempts SET finished=?,artifact=?,state='PUBLISHED' WHERE id=?",(self.now(c),dumps(art),a['id']))
        c.execute("UPDATE tasks SET state='DONE_PENDING',lease=NULL,expires=NULL WHERE id=?",(t['id'],))
        if self.meta(c,'coverage_policy',False):
            spec=json.loads(t['specification'])
            if spec.get('purpose')=='review' and any(r['target']!=spec.get('target_attempt') for r in review_rows):raise ValueError('Delivered review must match declared exact target')
        for r in review_rows:
            rid='R-'+uuid.uuid4().hex
            c.execute('INSERT INTO reviews VALUES(?,?,?,?,?,?,?)',(rid,self.w,r['target'],r['version'],r['verdict'],r['findings'],self.now(c)))
            self.store_answer_check(c,rid,r,t['question'],a['id'])
            c.execute('UPDATE attempts SET verdict=? WHERE id=?',(r['verdict'],r['target']))
            self.event(c,'REVIEW',{'from':next(x['worker'] for x in inputs if x['id']==r['target']),'to':self.w,
                      'attempt_id':r['target'],'version':r['version'],'verdict':r['verdict'],'review_id':rid,'work_id':a['id']})
        authors=sorted({x['worker'] for x in inputs}-{self.w})
        self.event(c,'DELIVERY',{'worker':self.w,'work_id':a['id'],'task_id':t['id'],'question':t['question'],
                   'types':classification['types'],'input_authors':authors,'input_versions':art['input_versions'],
                   'rule_version':RULE_VERSION,'classification_evidence':classification['evidence']})
        self.event(c,'FINISH',{'worker':self.w,'attempt_id':a['id'],'version':a['version'],'question':t['question']})
        for author in authors:
            self.event(c,'HANDOFF',{'from':author,'to':self.w,'attempt_id':a['id'],'work_id':a['id'],
                       'inputs':[x['id'] for x in inputs if x['worker']==author],'question':t['question']})
        designated=answer_closure.auto_designate(self,c,t,a,art)
        return {'attempt_id':a['id'],'version':a['version'],'classification':classification,'idempotent':False,'designated':designated}

    def published(self,c,aid):
        if aid in self.meta(c,'quarantined_artifacts',[]):
            raise BoardRejection('Artifact belongs to a failed or contaminated work turn; do not consume or reuse it','ARTIFACT_QUARANTINED',{'attempt_id':aid})
        a = c.execute("SELECT * FROM attempts WHERE id=? AND state='PUBLISHED'",(aid,)).fetchone()
        if not a:
            raise ValueError('Published artifact required')
        return a

    def require_read(self,c,a):
        if not c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind='artifact' AND target=?",
                         (self.call,a['id']+'|'+str(a['version']))).fetchone():
            raise BoardRejection('Read the exact input artifact version first','INPUT_VERSION_NOT_READ_IN_CALL',{'attempt_id':a['id'],'version':a['version'],'next_action':{'action':'read_artifact','attempt_id':a['id']},'instruction':'Read every listed input in this call, including your own earlier-session artifacts. A title/overview or private memory is not this exact-version read.'})


if __name__=='__main__':
    from tool_journal import Journal
    import sys
    parser=argparse.ArgumentParser(); parser.add_argument('--call'); args=parser.parse_args()
    raw = sys.stdin.read()
    journal = Journal('board', raw, Path(__file__).resolve().parent)
    board = None
    try:
        bound=os.environ.get('EXPERIMENT_CALL_ID')
        if not bound or (args.call and args.call!=bound):
            raise ValueError('Identity is bound by the actual CLI session')
        board = Board(Path(__file__).resolve().parent, bound)
        result = board.act_raw(raw)
    except Exception as exc:
        result = {'ok': False, 'error': str(exc)}
    # Logging failures cannot change a committed tool outcome.
    raise SystemExit(journal.emit(result, getattr(board, 'last_action_ordinal', None),
                                 getattr(board, 'w', None), ensure_ascii=False))
