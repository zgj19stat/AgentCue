from demand import material_exposed, reasoning_exposed_questions, solution_participation_questions
"""Source-first current-answer reviews. Enforces order, not mental independence or truth."""
import hashlib
import pro_review
import json
from coverage import BoardRejection


class SourceFirstReview:
    def source_review_enabled(self,c):
        return self.meta(c,'source_first_review',False)

    def review_view(self,c,kind,attempt):
        for row in c.execute('SELECT data FROM views WHERE call_id=? AND kind=? ORDER BY id',(self.call,kind)):
            value=json.loads(row['data'])
            if value['attempt_id']==attempt:return value
        return None

    def save_review_view(self,c,kind,value):
        c.execute('INSERT INTO views(at,worker,call_id,kind,data) VALUES(?,?,?,?,?)',
                  (self.record_time(c),self.w,self.call,kind,json.dumps(value)))

    def active_source_review(self,c):
        row=c.execute("SELECT a.id,t.question FROM attempts a JOIN tasks t ON t.id=a.task_id WHERE a.worker=? AND a.state='STARTED' AND t.state='CLAIMED'",(self.w,)).fetchone()
        if not row:return None
        return self.review_view(c,'review_started',row['id'])

    def review_stage_guard(self,c,action,p):
        if not self.source_review_enabled(c):return
        active=self.active_source_review(c)
        if not active or self.review_view(c,'review_precommit',active['attempt_id']):return
        allowed={'sources','search','read_source','commit_review_judgment','abandon_review'}
        if self.meta(c,'invitation_dispatch',False):allowed.add('decline_ticket')
        if action not in allowed or (action in {'sources','search','read_source'} and p.get('question')!=active['question']):
            raise BoardRejection('Record a source-grounded preliminary judgment before viewing board answers or other work','REVIEW_PRECOMMIT_REQUIRED',{'attempt_id':active['attempt_id'],'allowed_actions':sorted(allowed),'instruction':'Read only this question and original sources. Commit choice or UNRESOLVED with evidence and alternatives, or abandon this review. No additional session is granted.'})

    def record_artifact_exposure(self,c,a):
        if not self.source_review_enabled(c):return
        q=c.execute('SELECT question FROM tasks WHERE id=?',(a['task_id'],)).fetchone()[0]
        self.save_review_view(c,'answer_context_exposure',{'attempt_id':a['id'],'question':q,'version':a['version']})

    def record_broad_exposure(self,c,kind,question=None):
        if self.source_review_enabled(c):self.save_review_view(c,'broad_answer_context',{'kind':kind,'question':question})

    def begin_source_review(self,c,p):
        if not self.source_review_enabled(c):raise ValueError('Source-first review is not enabled')
        if not self.free(c):raise ValueError('Finish active work before beginning another review')
        q=p.get('question')
        if q not in self.items:raise ValueError('Unknown question')
        final=c.execute('SELECT * FROM finals WHERE question=?',(q,)).fetchone()
        if not final:raise ValueError('Source-first review requires a current submitted answer')
        target=self.published(c,final['attempt_id'])
        if target['worker']==self.w:raise ValueError('Review another worker exact published version')
        # Raw source familiarity does not imply prior solution reasoning.
        prior = q in reasoning_exposed_questions(self,c,self.w)
        participated = q in solution_participation_questions(c,self.w)
        reason=p.get('reason')
        if not isinstance(reason,str) or not reason.strip():raise ValueError('State the review need, including why a PASS may merit another check')
        fresh_material = not material_exposed(self,c,self.w,q)
        # Reuse the existing proposal/claim invariants atomically without three round trips.
        import uuid
        tid='T-'+uuid.uuid4().hex
        spec={'description':'Source-first check of current answer','acceptance':'Locked preliminary source judgment followed by exact-answer comparison','inputs':[target['id']],'parent':None,'tags':[],'expected_types':['review'],'purpose':'review','target_attempt':target['id'],'follow_up_reason':reason,'source_first':True}
        c.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,'MultiDoc','review',q,json.dumps(spec),'OPEN',None,None,None,self.now(c)))
        self.event(c,'PROPOSE',{'worker':self.w,'task_id':tid,'question':q,'type_key':'MultiDoc/review'})
        state=self.observe_question(c,q)
        claim=self.claim_task(c,{'task_id':tid,'reason':reason,'question_revision':state['revision'],'follow_up_reason':reason,'summary_use':p.get('summary_use'),'budget_tradeoff':p.get('budget_tradeoff')})
        value=dict(claim,solution_participation_recorded=participated,reviewer_relation=('solution_participant' if participated else 'no_recorded_solution_participation'),fresh_material_at_start=fresh_material,question=q,target_attempt=target['id'],target_version=target['version'],task_id=tid,prior_context_recorded=bool(prior),historical_memory_independence=('informed' if prior else 'no_recorded_answer_exposure'),review_mode=('informed' if prior else 'independent'),started_at=self.record_time(c),source_read_boundary=c.execute('SELECT COALESCE(MAX(rowid),0) FROM reads').fetchone()[0])
        self.save_review_view(c,'review_started',value)
        self.event(c,'REVIEW_SOURCE_FIRST_STARTED',{k:v for k,v in value.items() if k!='lease'})
        return dict(value,question_material=self.items[q],stage='SOURCE_ONLY',next_action='Read original sources, then commit_review_judgment. Target contents and previous review reasons have not been returned by this action.')

    def commit_review_judgment(self,c,p):
        a=p.get('attempt_id');start=self.review_view(c,'review_started',a)
        if not start:raise ValueError('No source-first review bound to this call and attempt')
        old=self.review_view(c,'review_precommit',a)
        judgment=p.get('judgment')
        if old:
            if judgment==old['judgment']:return dict(old,idempotent=True)
            raise ValueError('Preliminary judgment is immutable; explain any later change in the final review')
        active=self.active_source_review(c)
        if not active or active['attempt_id']!=a:raise ValueError('Review is no longer active')
        final=c.execute('SELECT * FROM finals WHERE question=?',(start['question'],)).fetchone()
        if not final or (final['attempt_id'],final['version'])!=(start['target_attempt'],start['target_version']):raise ValueError('Designated answer changed; abandon this review and begin against the current version')
        required=('question_scope','reasoning','option_mapping','strongest_alternative','uncertainty','prior_exposure')
        if not isinstance(judgment,dict) or any(not isinstance(judgment.get(k),str) or not judgment[k].strip() for k in required):raise ValueError('Precommit requires scope, reasoning, option mapping, strongest alternative, uncertainty and prior_exposure')
        if judgment.get('choice') not in ['A','B','C','D','UNRESOLVED']:raise ValueError('Preliminary choice must be A/B/C/D or UNRESOLVED')
        if judgment['prior_exposure'] not in ['none_known','known_prior','uncertain']:raise ValueError('prior_exposure must be none_known, known_prior or uncertain')
        if start['prior_context_recorded'] and judgment['prior_exposure']=='none_known':raise ValueError('Recorded prior context requires known_prior or uncertain disclosure')
        if pro_review.enabled(self,c):pro_review.validate_precommit(judgment)
        quotes=judgment.get('source_quotes',[])
        if not isinstance(quotes,list) or (judgment['choice']!='UNRESOLVED' and not quotes):raise ValueError('A preliminary option requires original-source evidence; use UNRESOLVED if insufficient')
        from board import literal_quote
        chunks={x['id'] for x in self.corpora['MultiDoc']['chunks'] if x['question']==start['question']}
        for quote in quotes:
            if not isinstance(quote,dict) or quote.get('project')!='MultiDoc' or quote.get('chunk') not in chunks or not isinstance(quote.get('quote'),str) or not quote['quote'].strip():raise ValueError('Precommit quote must identify this question source')
            if not c.execute("SELECT 1 FROM reads WHERE call_id=? AND kind='source' AND target=? AND rowid>?",(self.call,'MultiDoc|'+quote['chunk'],start['source_read_boundary'])).fetchone():raise ValueError('Use read_source on the cited chunk after beginning this review; a search hit alone does not verify the entire cited text')
            if literal_quote(quote['quote']) not in literal_quote(self.source_text(quote['chunk'])):raise ValueError('Precommit quote is not literal source text')
        if judgment['prior_exposure']!='none_known':
            start=dict(start,review_mode=('unknown' if judgment['prior_exposure']=='uncertain' else 'informed'),historical_memory_independence='not_certified')
        declared=judgment.get('solution_participation','unreported')
        if declared not in ('none','participated','uncertain','unreported'):raise ValueError('solution_participation must be none, participated or uncertain')
        relation=('solution_participant' if start['solution_participation_recorded'] or declared=='participated' else 'unknown' if declared=='uncertain' else 'nonparticipant' if declared=='none' else 'no_recorded_solution_participation')
        raw=json.dumps(judgment,sort_keys=True,ensure_ascii=False,separators=(',',':'))
        value={'solution_participation_recorded':start['solution_participation_recorded'],'solution_participation_disclosure':declared,'reviewer_relation':relation,'attempt_id':a,'question':start['question'],'target_attempt':start['target_attempt'],'target_version':start['target_version'],'judgment':judgment,'sha256':hashlib.sha256(raw.encode()).hexdigest(),'committed_at':self.record_time(c),'fresh_material_at_start':start.get('fresh_material_at_start',False),'prior_context_recorded':start['prior_context_recorded'],'historical_memory_independence':start['historical_memory_independence'],'review_mode':start['review_mode']}
        self.save_review_view(c,'review_precommit',value);self.event(c,'REVIEW_PRECOMMIT',value)
        return dict(value,next_action={'action':'read_artifact','attempt_id':start['target_attempt']},stage='COMPARE_EXACT_ANSWER')

    def abandon_source_review(self,c,p):
        start=self.active_source_review(c)
        if not start or p.get('attempt_id')!=start['attempt_id'] or not str(p.get('reason') or '').strip():raise ValueError('Abandon your active source-first review with a reason')
        c.execute("UPDATE attempts SET state='ABANDONED',finished=? WHERE id=?",(self.now(c),start['attempt_id']))
        c.execute("UPDATE tasks SET state='CANCELLED',owner=NULL,lease=NULL,expires=NULL WHERE id=?",(start['task_id'],))
        self.event(c,'REVIEW_ABANDONED',{'attempt_id':start['attempt_id'],'question':start['question'],'reason':p['reason']})
        return {'abandoned':True,'counts_as_completed_review':False}

    def validate_source_review(self,c,t,art):
        if not self.source_review_enabled(c):return
        final=c.execute('SELECT * FROM finals WHERE question=?',(t['question'],)).fetchone()
        for r in art['results']:
            if r['kind']!='review':continue
            d=r['data']
            if not final or (d['target'],d['version'])!=(final['attempt_id'],final['version']):continue
            own=c.execute("SELECT id FROM attempts WHERE task_id=? AND worker=? AND state='STARTED'",(t['id'],self.w)).fetchone()
            commit=self.review_view(c,'review_precommit',own['id']) if own else None
            if not commit or (commit['target_attempt'],commit['target_version'])!=(d['target'],d['version']):raise ValueError('Current-answer review requires begin_review and an immutable source-first judgment for this exact attempt/version')
            if pro_review.enabled(self,c):pro_review.validate_finish(self,c,own,commit,d)
            d['review_mode']=commit['review_mode']
            target_art=json.loads(c.execute('SELECT artifact FROM attempts WHERE id=?',(d['target'],)).fetchone()[0])
            if d.get('verdict')=='PASS' and commit['judgment']['choice'] not in ('UNRESOLVED',target_art.get('final_choice')):
                revision=d.get('judgment_revision')
                if not isinstance(revision,dict) or any(not isinstance(revision.get(k),str) or not revision[k].strip() for k in ('changed_premise','source_basis','option_mapping')):
                    raise ValueError('PASS after disagreeing precommit requires judgment_revision with changed_premise, source_basis and option_mapping; trust alone is insufficient')
            if d.get('precommit_sha256')!=commit['sha256'] or not str(d.get('comparison_to_precommit') or '').strip():raise ValueError('Final review must link precommit_sha256 and explain agreement or changed reasoning in comparison_to_precommit')

