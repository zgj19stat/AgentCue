"""Question facts and atomic conflict checks; no semantic ranking or allocation."""
import hashlib,json

class BoardRejection(ValueError):
    def __init__(self, message, code, recovery):
        super().__init__(message)
        self.code, self.recovery = code, recovery

class Coverage:
    def coverage_priority(self,c):
        submitted={r['question'] for r in c.execute('SELECT question FROM finals')}
        published={r['question'] for r in c.execute("SELECT DISTINCT t.question FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.state='PUBLISHED'")}
        pending=set(self.items)-submitted
        budget=self.meta(c,'session_budget',{})
        completed=budget.get('completed_effective_sessions',0)
        maximum=self.meta(c,'planned_effective_sessions',256)
        remaining=max(0,maximum-completed)
        rate=len(submitted)/completed if completed else None
        needed=len(pending)/remaining if remaining else None
        shortfall=bool(pending and (not remaining or (rate is not None and needed>rate)))
        return {'rule':'coverage_pressure_and_rechallenge_v1','active':bool(pending),
                'enforcement':'autonomous_choice_no_fixed_allocation',
                'total':len(self.items),'submitted':len(submitted),'unsubmitted':len(pending),
                'unsubmitted_with_artifacts':len(pending & published),
                'unsubmitted_without_artifacts':len(pending-published),
                'completed_effective_sessions':completed,'remaining_effective_sessions_including_active':remaining,
                'observed_submissions_per_completed_session':rate,
                'required_submissions_per_remaining_session':needed,
                'coverage_shortfall_at_observed_pace':shortfall,
                'coverage_complete':not pending,'budget_exhausted':remaining==0,
                'default_work_priority':'advance_unsubmitted' if pending else 'review_and_correction',
                'review_candidates_are_mandatory':False,
                'meaning':'Coverage is the first team completion objective. Rates are descriptive, not forecasts or assigned quotas; remaining includes running/reserved sessions and is not their unused action budget. Review and concrete corrections remain selectable. No fabricated answer or automatic answer designation.'}

    def coverage_status(self,c,p):
        offset=p.get('offset',0)
        if type(offset) is not int or offset<0:raise ValueError('Nonnegative integer offset required')
        pending=[q for q in self.items if not c.execute('SELECT 1 FROM finals WHERE question=?',(q,)).fetchone()]
        rows=[]
        for q in pending[offset:offset+12]:
            state=self.question_state(c,q)
            rows.append({'question':q,'question_text':self.items[q]['question'],
                         'stage':state['stage'],'revision':state['revision'],
                         'artifacts':[{k:a[k] for k in ('id','worker','version','types')} for a in state['artifacts']],
                         'answer_candidate_ids':[a['id'] for a in state['artifacts'] if a['final_choice']],
                         'active_work':state['active_work']})
        self.read(c,'coverage_status',str(offset))
        return {'pressure':self.coverage_priority(c),'total_pending':len(pending),'questions':rows,
                'next_offset':offset+12 if offset+12<len(pending) else None,
                'meaning':'Every unsubmitted question is reachable by pagination; candidate presence is not evidence sufficiency. Choose coverage, a critical correction or review yourself.'}

    def coverage_opportunities(self,c):
        """Bounded, rotated question facts; no readiness prediction or assignment."""
        submitted={r['question'] for r in c.execute('SELECT question FROM finals')}
        published={};active={}
        for row in c.execute("SELECT t.question,a.id,a.worker,a.version,a.artifact FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.state='PUBLISHED' AND t.question NOT IN (SELECT question FROM finals) ORDER BY a.finished DESC,a.id"):
            art=json.loads(row['artifact'])
            published.setdefault(row['question'],[]).append({
                'id':row['id'],'worker':row['worker'],'version':row['version'],
                'types':art['classification']['types'],
                'has_final_choice':bool(art.get('final_choice'))})
        for row in c.execute("SELECT question,id,owner,specification FROM tasks WHERE state='CLAIMED' AND question NOT IN (SELECT question FROM finals) ORDER BY created,id"):
            active.setdefault(row['question'],[]).append({
                'task_id':row['id'],'worker':row['owner'],
                'purpose':json.loads(row['specification']).get('purpose')})
        groups={'with_published_artifacts':[],'without_published_artifacts':[]}
        for qid,q in self.items.items():
            if qid in submitted:continue
            artifacts=published.get(qid,[]);claims=active.get(qid,[])
            entry={'question':qid,'question_preview':q['question'][:160],
                   'published_artifact_count':len(artifacts),
                   'published_synthesis_count':sum(a['has_final_choice'] for a in artifacts),
                   'recent_artifacts':artifacts[:3],
                   'active_work_count':len(claims),
                   'active_answer_integration_count':sum(a['purpose'] in ['first_answer','correction'] for a in claims)}
            groups['with_published_artifacts' if artifacts else 'without_published_artifacts'].append(entry)
        out={}
        for name,rows in groups.items():
            offset=((self.w-1)*6)%len(rows) if rows else 0
            rotated=rows[offset:]+rows[:offset]
            rotated.sort(key=lambda x:x['active_answer_integration_count']>0)
            out[name]={'count':len(rows),'without_active_answer_integration_count':sum(x['active_answer_integration_count']==0 for x in rows),'examples':rotated[:6]}
        out['meaning']='Unsubmitted question facts, at most six examples per group rotated by worker ID, with no active answer integration shown first. All questions remain selectable. Published artifacts remain visible after their tasks close. No evidence-sufficiency judgment or role assignment; inspect question_status for complete exact versions and current claims.'
        return out

    def question_state(self,c,qid):
        if qid not in self.items:raise ValueError('Unknown question')
        final=c.execute('SELECT * FROM finals WHERE question=?',(qid,)).fetchone()
        pubs=[dict(a) for a in c.execute("SELECT attempts.id,attempts.worker,attempts.version,attempts.finished,attempts.artifact FROM attempts JOIN tasks ON tasks.id=attempts.task_id WHERE tasks.question=? AND attempts.state='PUBLISHED' ORDER BY attempts.finished,attempts.id",(qid,))]
        artifacts=[]
        for a in pubs:
            art=json.loads(a.pop('artifact'));a.update(types=art['classification']['types'],final_choice=art.get('final_choice'))
            artifacts.append(a)
        reviews=[dict(a) for a in c.execute('SELECT reviews.id,reviews.target_attempt,reviews.target_version,reviews.verdict FROM reviews JOIN attempts ON attempts.id=reviews.target_attempt JOIN tasks ON tasks.id=attempts.task_id WHERE tasks.question=? ORDER BY reviews.at,reviews.id',(qid,))]
        active=[dict(t) for t in c.execute("SELECT id,operation,owner,specification FROM tasks WHERE question=? AND state='CLAIMED'",(qid,))]
        for t in active:
            spec=json.loads(t.pop('specification'));t.update(purpose=spec.get('purpose'),target_attempt=spec.get('target_attempt'))
        facts={'final':dict(final) if final else None,'artifacts':artifacts,'reviews':reviews}
        revision=hashlib.sha256(json.dumps(facts,sort_keys=True).encode()).hexdigest()[:24]
        # Presence of evidence is observable; sufficiency and correctness are not.
        stage='submitted' if final else ('unsubmitted_with_artifacts' if artifacts else 'unsubmitted_without_artifacts')
        integrations=[x for x in active if x['purpose'] in ['first_answer','correction']]
        from invitations import responsibility_metadata
        held=responsibility_metadata(c,qid) if self.meta(c,'invitation_dispatch',False) else []
        import answer_closure
        resolution={'resolution_state':answer_closure.state(c,qid)} if answer_closure.enabled(c) else {}
        if resolution:
            # Status exposes identifiers only. Read blocker content through the
            # existing artifact path, which records exposure and review guards.
            resolution['resolution_state']['blockers']=[{k:b[k] for k in ('attempt_id','version','kind')} for b in resolution['resolution_state']['blockers']]
            resolution['resolution_state']['blocker_content_access']='read_artifact records exposure; active source-first review must precommit first'
        return dict(**resolution,question=qid,stage=stage,revision=revision,**facts,active_work=active,held_responsibilities=held,
                    active_answer_integrations=integrations,
                    first_answer_claim_possible_now=not final and not integrations,
                    evidence_sufficiency='worker_judgment_required',meaning='Submitted does not mean correct or requiring correction. Artifact presence does not certify readiness.')

    def observe_question(self,c,qid,selection=None):
        state=self.question_state(c,qid)
        c.execute('INSERT INTO views(at,worker,call_id,kind,data) VALUES(?,?,?,?,?)',(self.record_time(c),self.w,self.call,'question_status',json.dumps(state)))
        self.read(c,'question_status',qid)
        if self.meta(c,'source_first_review',False):
            state['artifacts']=[dict(a,final_choice=None,answer_choice_hidden=True) for a in state['artifacts']]
        state['coverage_priority']=self.coverage_priority(c)
        return state

    def coverage_proposal(self,c,p):
        purpose=p.get('purpose');ops=p['expected_types'];qid=p['question']
        if purpose not in ['evidence','first_answer','review','correction']:raise ValueError('Declare purpose: evidence, first_answer, review or correction')
        if purpose=='first_answer' and 'inference' not in ops:raise ValueError('First answer must include inference')
        if purpose=='first_answer' and c.execute('SELECT 1 FROM finals WHERE question=?',(qid,)).fetchone():raise ValueError('Question already has an answer; propose a specific correction if needed')
        if 'review' in ops and purpose!='review':raise ValueError('Review must declare review purpose and exact target')
        if purpose=='review':
            if 'review' not in ops:raise ValueError('Review purpose must include review type')
            target=self.published(c,p.get('target_attempt'))
            task=c.execute('SELECT question FROM tasks WHERE id=?',(target['task_id'],)).fetchone()
            if task['question']!=qid or target['id'] not in p.get('inputs',[]):raise ValueError('Review target must be an input on this question')
            final=c.execute('SELECT attempt_id FROM finals WHERE question=?',(qid,)).fetchone()
            if final and json.loads(target['artifact']).get('final_choice') and final['attempt_id']!=target['id']:raise ValueError('Review targets an outdated answer')
        if purpose=='correction' and not str(p.get('follow_up_reason') or '').strip():raise ValueError('State the concrete error, conflict or expected quality benefit')

    def coverage_claim(self,c,t,p):
        state=self.question_state(c,t['question']);revision=p.get('question_revision')
        seen=c.execute("SELECT data FROM views WHERE call_id=? AND kind='question_status' ORDER BY id DESC",(self.call,)).fetchall()
        if revision!=state['revision'] or not any(json.loads(x['data']).get('question')==t['question'] and json.loads(x['data']).get('revision')==revision for x in seen):
            raise BoardRejection('Refresh question_status and pass its current revision before claiming','STALE_QUESTION_REVISION',{'next_action':{'action':'question_status','question':t['question']},'instruction':'Use its current revision immediately before CLAIM. A concurrent publication may invalidate an earlier read.'})
        spec=json.loads(t['specification']);purpose=spec.get('purpose');reason=str(p.get('follow_up_reason') or spec.get('follow_up_reason') or '').strip()
        if self.meta(c,'source_first_review',False):
            if purpose=='review' and state['final'] and spec.get('target_attempt')==state['final']['attempt_id'] and not spec.get('source_first'):
                raise ValueError('Use begin_review for a current-answer check before reading answer-bearing context')
            if state['final'] and self.coverage_priority(c)['unsubmitted'] and not str(p.get('budget_tradeoff') or '').strip():
                raise ValueError('Explain budget_tradeoff for submitted-question work while coverage remains incomplete; choice remains yours')
        if purpose=='first_answer' and state['final']:raise ValueError('First-answer task is superseded; inspect current answer')
        first_check = purpose=='review' and state['final'] and spec.get('target_attempt')==state['final']['attempt_id'] and not any(x['target_attempt']==spec.get('target_attempt') for x in state['reviews'])
        if state['final'] and not reason and not first_check:raise ValueError('State a concrete reason for follow-up work; a first independent current-answer check is allowed without a known error')
        for other in state['active_work']:
            if other['id']==t['id']:continue
            if purpose in ['first_answer','correction'] and other['purpose'] in ['first_answer','correction']:
                raise BoardRejection('Another answer integration for this question is active; choose other useful work','ACTIVE_ANSWER_INTEGRATION',{'question':t['question'],'blocking_task_id':other['id'],'blocking_worker':other['owner'],'instruction':'Do not repeatedly claim another synthesis on this question. Choose useful complementary work or another current question; current state is not a permanent assignment.'})
            if purpose=='review' and other['purpose']=='review' and other['target_attempt']==spec.get('target_attempt'):
                raise ValueError('Exact review target is already being reviewed')
        if purpose=='review':
            target=spec['target_attempt']
            if any(x['target_attempt']==target for x in state['reviews']) and not reason:raise ValueError('Exact target already reviewed; explain a new substantive reason')
            target_art=next(x for x in state['artifacts'] if x['id']==target)
            if target_art['final_choice'] and state['final'] and state['final']['attempt_id']!=target:
                raise ValueError('Review targets an outdated answer; inspect the designated version')
        self.event(c,'COVERAGE_CHOICE',{'worker':self.w,'task_id':t['id'],'question':t['question'],'stage':state['stage'],'question_revision':revision,'purpose':purpose,'follow_up_reason':reason,'budget_tradeoff':p.get('budget_tradeoff'),'coverage_pressure':self.coverage_priority(c)})

    def retire_first_answers(self,c,qid):
        rows=c.execute("SELECT id,specification FROM tasks WHERE question=? AND state IN ('OPEN','FAIL')",(qid,)).fetchall()
        retired=[]
        for row in rows:
            if json.loads(row['specification']).get('purpose')=='first_answer':
                c.execute("UPDATE tasks SET state='SUPERSEDED',owner=NULL WHERE id=?",(row['id'],));retired.append(row['id'])
        if retired:self.event(c,'TASKS_SUPERSEDED',{'question':qid,'task_ids':retired,'reason':'A first answer is now designated; correction needs a new explicit task'})

    def retire_obsolete_reviews(self,c,qid):
        final=c.execute('SELECT attempt_id FROM finals WHERE question=?',(qid,)).fetchone()
        if not final:return
        retired=[]
        for t in c.execute("SELECT id,specification FROM tasks WHERE question=? AND state IN ('OPEN','FAIL')",(qid,)).fetchall():
            spec=json.loads(t['specification'])
            if spec.get('purpose')!='review':continue
            a=c.execute('SELECT artifact FROM attempts WHERE id=?',(spec.get('target_attempt'),)).fetchone()
            if a and json.loads(a['artifact']).get('final_choice') and spec['target_attempt']!=final['attempt_id']:
                c.execute("UPDATE tasks SET state='SUPERSEDED',owner=NULL WHERE id=?",(t['id'],));retired.append(t['id'])
        if retired:self.event(c,'TASKS_SUPERSEDED',{'question':qid,'task_ids':retired,'reason':'Review target is no longer the designated answer'})
