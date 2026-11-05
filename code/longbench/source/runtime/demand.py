"""Descriptive demand and event-driven admission. Never assigns a functional role.

No answer text, choices, rationales, fitted parameters or answer key enter this packet.
Historical activity is not capacity. A wake is permission to reconsider, not a task claim.
"""
import collections
import json

FUNCTIONS = ('extract', 'compare', 'inference', 'review')
YIELD_REASONS = {'available_work_blocked', 'no_supported_useful_work', 'yield_to_team'}


def exposed_questions(board, c, worker):
    source_questions = {x['id']:x['question'] for x in board.corpora['MultiDoc']['chunks']}
    exposed = set()
    for r in c.execute('SELECT kind,target FROM reads WHERE worker=?', (worker,)):
        kind, target = r['kind'], r['target']
        if kind in ('source', 'source_excerpt'):
            q = source_questions.get(target.split('|', 1)[-1])
            if q: exposed.add(q)
        elif kind == 'search':
            parts=target.split('|',2)
            if len(parts)>1: exposed.add(parts[1])
        elif kind == 'artifact':
            row=c.execute('SELECT t.question FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.id=?',(target.rsplit('|',1)[0],)).fetchone()
            if row: exposed.add(row[0])
    exposed.update(r[0] for r in c.execute('SELECT t.question FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.worker=?',(worker,)))
    for r in c.execute("SELECT data FROM views WHERE worker=? AND kind IN ('broad_answer_context','answer_context_exposure','review_precommit')",(worker,)):
        q=json.loads(r['data']).get('question')
        if q is None: return set(board.items)
        exposed.add(q)
    return exposed


def material_exposed(board,c,worker,question):
    return question in exposed_questions(board,c,worker)


def reasoning_exposed_questions(board,c,worker):
    """Descriptive exposure audit only. Seeing content does not bar review."""
    exposed={r[0] for r in c.execute("SELECT t.question FROM reads r JOIN attempts a ON r.target=(a.id||'|'||a.version) JOIN tasks t ON t.id=a.task_id WHERE r.worker=? AND r.kind='artifact'",(worker,))}
    exposed.update(r[0] for r in c.execute("SELECT t.question FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.worker=? AND a.state='PUBLISHED'",(worker,)))
    for r in c.execute("SELECT data FROM views WHERE worker=? AND kind IN ('broad_answer_context','answer_context_exposure','review_precommit')",(worker,)):
        q=json.loads(r['data']).get('question')
        if q is None:return set(board.items)
        exposed.add(q)
    return exposed


def solution_participation_questions(c,worker):
    """Participation in producing/comparing/correcting solutions, never mere reads.

    A question-level rule conservatively carries solver participation across answer
    versions and common forks. Extraction-only and review-only work are distinct.
    Private/unrecorded reasoning still requires the worker's disclosure.
    """
    out=set()
    for r in c.execute('SELECT t.question,t.specification,a.artifact FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.worker=?',(worker,)):
        spec=json.loads(r['specification']);art=json.loads(r['artifact']) if r['artifact'] else {}
        if spec.get('purpose')=='review':continue
        declared=set(spec.get('expected_types',[]));delivered=set(art.get('classification',{}).get('types',[]))
        if spec.get('purpose') in ('first_answer','correction') or (declared|delivered)&{'compare','inference'} or art.get('final_choice') is not None:
            out.add(r['question'])
    return out


def material_event_id(c):
    # Only changes that can create useful work wake a parked worker. Ordinary reads,
    # declarations, summary publications, call completion and repeated PASS do not.
    material = []
    for row in c.execute("SELECT id,kind,payload FROM events WHERE kind IN ('DELIVERY','DESIGNATE_FINAL','REVIEW','PROPOSE','REVIEW_ABANDONED','REOPEN','UNFINISHED_SESSION') ORDER BY id"):
        value = json.loads(row['payload'])
        if row['kind'] == 'DELIVERY' and set(value.get('types', [])) <= {'review'}:
            continue
        if row['kind'] == 'REVIEW' and value.get('verdict') not in ('FAIL', 'UNRESOLVED'):
            continue
        if row['kind']=='PROPOSE' and value.get('type_key','').endswith('/review'):
            continue
        material.append(row['id'])
    return max(material,default=0)


def demand_snapshot(board, c):
    historical = {f: set() for f in FUNCTIONS}
    recent = {f: set() for f in FUNCTIONS}
    deliveries = [json.loads(r[0]) for r in c.execute("SELECT payload FROM events WHERE kind='DELIVERY' ORDER BY id")]
    for d in deliveries:
        for f in d['types']:
            historical[f].add(d['worker'])
    # A bounded event window is descriptive and has the same definition in all arms.
    for d in deliveries[-64:]:
        for f in d['types']:
            recent[f].add(d['worker'])
    active = {f: set() for f in FUNCTIONS}
    open_counts = collections.Counter()
    active_review_targets = set()
    active_questions = set()
    for row in c.execute("SELECT question,specification,state,owner FROM tasks WHERE state IN ('OPEN','FAIL','CLAIMED')"):
        spec = json.loads(row['specification'])
        if row['state'] == 'CLAIMED':
            active_questions.add(row['question'])
            for f in spec.get('expected_types', []):
                if f in active and row['owner'] is not None:
                    active[f].add(row['owner'])
            if spec.get('purpose') == 'review':
                active_review_targets.add(spec.get('target_attempt'))
        else:
            for f in spec.get('expected_types', []):
                open_counts[f] += 1
    final_rows = list(c.execute('SELECT f.question,f.attempt_id,f.version,a.worker FROM finals f JOIN attempts a ON a.id=f.attempt_id ORDER BY f.at,f.question'))
    submitted = {r['question'] for r in final_rows}
    pending = set(board.items) - submitted
    unchecked = []
    for row in final_rows:
        from invitations import review_done
        checked = review_done(c,row['attempt_id'],row['version'])
        if not checked and row['attempt_id'] not in active_review_targets:
            unchecked.append({'question': row['question'], 'target_attempt': row['attempt_id'], 'target_version': row['version'], 'author': row['worker']})
    return {'coverage': {'total':len(board.items), 'submitted':len(submitted), 'unsubmitted':len(pending),
                         'unsubmitted_with_active_work':len(pending & active_questions),
                         'unsubmitted_without_active_work':len(pending - active_questions)},
            'functions': {f:{'historical_distinct_workers':len(historical[f]),
                              'recent_64_delivery_distinct_workers':len(recent[f]),
                              'active_claim_workers':len(active[f]), 'open_declared_tasks':open_counts[f]}
                          for f in FUNCTIONS},
            'unchecked_available_final_versions':unchecked,
            'material_event_id':material_event_id(c),
            'counts_meaning':'Descriptive counts, not capacity, ability, correctness, role quotas or proof that coverage is staffed sufficiently.'}


def dispatch_snapshot(board, c):
    """Read current demand for admission. No answers or semantic risk guesses."""
    s=demand_snapshot(board,c)
    rows=list(c.execute("SELECT id,kind,payload FROM events WHERE kind IN ('DELIVERY','DESIGNATE_FINAL','REVIEW','PROPOSE','REOPEN','UNFINISHED_SESSION') ORDER BY id"))
    finals={}
    for row in rows:
        if row['kind']=='DESIGNATE_FINAL':finals[json.loads(row['payload'])['question']]=row['id']
    general=0
    for row in rows:
        e=json.loads(row['payload']);kind=row['kind'];q=e.get('question')
        if kind=='DESIGNATE_FINAL':continue
        if kind=='REVIEW':
            if e.get('verdict') in ('FAIL','UNRESOLVED'):general=max(general,row['id'])
            continue
        if kind in ('PROPOSE','UNFINISHED_SESSION'):
            task=c.execute('SELECT question,specification,state FROM tasks WHERE id=?',(e.get('task_id'),)).fetchone()
            if not task or task['state'] not in ('OPEN','FAIL'):continue
            q=task['question']
            if json.loads(task['specification']).get('purpose')=='review':continue
        if kind=='DELIVERY':
            if set(e.get('types',[]))<={'review'}:continue
            a=c.execute('SELECT artifact FROM attempts WHERE id=?',(e.get('work_id'),)).fetchone()
            art=json.loads(a[0]) if a and a[0] else {}
            # A just-published final is still the author's submission responsibility.
            # Once its call drains, a missing designation remains useful integration work.
            if art.get('final_choice') is not None and q not in finals:
                live=c.execute("SELECT 1 FROM calls WHERE worker=? AND state='RUNNING'",(e.get('worker'),)).fetchone()
                if live:continue
        # Completed coverage must not wake peers via its older extraction/proposal events.
        if kind!='REOPEN' and q in finals and row['id']<=finals[q]:continue
        general=max(general,row['id'])
    s['general_event_id']=general
    s['review_candidates_by_worker']={}
    for w in range(1,33):
        participated=solution_participation_questions(c,w)
        s['review_candidates_by_worker'][w]=[x for x in s['unchecked_available_final_versions']
            if x['author']!=w and x['question'] not in participated]
    return s


def review_batch_advice(available_count, unsubmitted_count):
    # Advisory metadata only: counts do not establish compatibility or assign work.
    if available_count == 0:
        state = 'no_available_first_review'
    elif available_count >= 2:
        state = 'consider_batch'
    elif unsubmitted_count == 0:
        state = 'consider_singleton_tail'
    else:
        state = 'normally_defer_singleton'
    return {'state': state, 'available_count': available_count,
            'normal_start_minimum': 2, 'preferred_questions_per_turn': [2, 3],
            'hard_gate': False, 'reserves_questions': False,
            'exceptions': ['concrete_urgent_answer_critical_check', 'final_leftover',
                           'all_other_work_blocked_or_team_quiescence'],
            'budget': 'All questions share the existing 40 board actions and 1200 seconds.'}


def worker_packet(board, c, worker, snapshot=None):
    s = snapshot or demand_snapshot(board, c)
    participants = solution_participation_questions(c,worker)
    eligible = [x for x in s['unchecked_available_final_versions']
                if x['author'] != worker and x['question'] not in participants]
    packet={'coverage':s['coverage'], 'functions':s['functions'],
            'nonparticipant_review_count':len(eligible), 'nonparticipant_review_candidates':eligible[:6],
            'review_batch_advice':review_batch_advice(len(eligible),s['coverage']['unsubmitted']),
            'material_event_id':s['material_event_id'], 'counts_meaning':s['counts_meaning'],
            'instruction':'Choose autonomously. Normally choose routine nonparticipant review when at least two suitable available questions permit a batch in the same turn, alongside staffed coverage. A single new answer normally calls for other useful work or yielding, subject to the common singleton exceptions. Prior source or board viewing does not disqualify review; record exposure separately. These are record-based candidates, not certified blind reviewers. No assignment, minimum role count or forced claim. Check actual gaps and active work. If no useful scope remains, yield the next turn rather than invent work.'}

    if board.meta(c,'invitation_dispatch',False):
        from invitations import responsibility_metadata
        packet['held_responsibilities']=responsibility_metadata(c)
        running={row[0] for row in c.execute("SELECT worker FROM calls WHERE state='RUNNING'")}
        pending={w:c.execute("SELECT COUNT(*) FROM work_tickets WHERE recipient=? AND state='PENDING'",(w,)).fetchone()[0] for w in range(1,33)}
        packet['worker_availability']=[{'worker':w,'running_turn':w in running,'pending_tickets':pending[w],
             'note':'Availability is not capability or acceptance.'} for w in range(1,33)]
        packet['own_ticket_ids']=[row[0] for row in c.execute("SELECT id FROM work_tickets WHERE recipient=? AND state IN ('PENDING','RESERVED','ACTIVE')",(worker,))]
        packet['open_offers']=[{'ticket_id':r['id'],'recipient':r['recipient'],'function':json.loads(r['spec'])['entries'][0]['function'],'questions':[e['question'] for e in json.loads(r['spec'])['entries']]} for r in c.execute("SELECT t.* FROM work_tickets t JOIN calls c ON c.id=t.created_call WHERE t.state='PENDING' AND c.state='COMMITTED' ORDER BY t.created,t.id LIMIT 12")]
        packet['instruction']='Complete admitted work; then continue suitable concrete open work and, within remaining budget, help sleeping colleagues find other real tasks. Named or open offers are nonexclusive while pending. Only RESERVED/ACTIVE scopes hold responsibility. No general event or timer wake. No fixed role, invitation quota, or coordination-only turn. Prior exposure is distinct from solution participation.'

    return packet



class DemandAdmission:
    def __init__(self):
        self.parked = {}
        self.history = []
        self.review_inflight = set()
        self.review_offers = set()

    def complete(self, worker, final, event_id):
        self.review_inflight.discard(worker)
        reason = final['continuation_assessment']['stop_reason']
        if reason in YIELD_REASONS or not final['useful_work_remaining']:
            self.parked[worker] = event_id
            self.history.append({'worker':worker,'action':'park','after_material_event':event_id,'reason':reason})
        else:
            self.parked.pop(worker, None)

    def plan(self, workers, snapshot, busy=(), required=()):
        """Pure eligibility calculation; only dispatched() consumes a wake opportunity.

        One review-only reconsideration is in flight at a time. Existing willing
        workers, required first opportunities and general useful work are unaffected.
        """
        workers=set(workers);busy=set(busy);required=set(required)
        reasons={w:'already_willing' for w in workers if w not in self.parked}
        for w in workers & self.parked.keys():
            if snapshot['general_event_id']>self.parked[w]:reasons[w]='new_general_work'
        keys=sorted((x['question'],x['target_attempt'],x['target_version']) for x in snapshot['unchecked_available_final_versions'])
        signature=json.dumps(keys,separators=(',',':'))
        idle=not busy and not required and not reasons
        if keys and not self.review_inflight and signature not in self.review_offers:
            for w in (workers & self.parked.keys())-reasons.keys():
                n=len(snapshot['review_candidates_by_worker'].get(w,[]))
                if n>=2:reasons[w]='review_batch'
                elif n and (snapshot['coverage']['unsubmitted']==0 or idle):
                    reasons[w]='review_singleton_tail' if snapshot['coverage']['unsubmitted']==0 else 'review_singleton_quiescence'
        return {'eligible':set(reasons),'reasons':reasons,'review_signature':signature,
                'material_event_id':snapshot['material_event_id'],'general_event_id':snapshot['general_event_id']}

    def dispatched(self, worker, plan, call_id=None):
        reason=plan['reasons'].get(worker,'required_initial_opportunity')
        if reason.startswith('review_'):
            if self.review_inflight:raise RuntimeError('CONCURRENT_REVIEW_ONLY_WAKE')
            self.review_inflight.add(worker);self.review_offers.add(plan['review_signature'])
        if worker in self.parked:
            before=self.parked.pop(worker)
            self.history.append({'worker':worker,'action':'wake','reason':reason,'call_id':call_id,
                                 'after_material_event':before,'new_material_event':plan['material_event_id'],
                                 'review_signature':plan['review_signature'] if reason.startswith('review_') else None})

    def export(self):
        return {'parked':self.parked,'events':self.history,'review_inflight':sorted(self.review_inflight),
                'review_offers':sorted(self.review_offers)}

    @classmethod
    def restore(cls,value):
        obj=cls();obj.parked={int(k):v for k,v in value['parked'].items()}
        obj.history=value['events'];obj.review_inflight=set(value['review_inflight']);obj.review_offers=set(value['review_offers'])
        return obj
