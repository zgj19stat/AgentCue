"""Observable review coverage and evidence links, never semantic correctness."""
import json

class Quality:
    def quality_status(self, c, offset=0, include_all=False):
        groups={'unsubmitted':[], 'current_answer_unchecked':[], 'open_findings':[], 'pass_challenge_candidates':[]}
        checked=0; passed=0; question_rows=[]
        for qid in self.items:
            final=c.execute('SELECT * FROM finals WHERE question=?',(qid,)).fetchone()
            checks=[dict(r) for r in c.execute('SELECT * FROM answer_checks WHERE question=? ORDER BY at,id',(qid,))]
            resolved={rid for r in checks for rid in json.loads(r['resolves'])}
            issues=[r for r in checks if r['verdict'] in ('FAIL','UNRESOLVED') and r['id'] not in resolved]
            base={'question':qid,'final':dict(final) if final else None}
            current=[]
            if final:
                author=c.execute('SELECT worker FROM attempts WHERE id=?',(final['attempt_id'],)).fetchone()
                base['answer_author']=author['worker'] if author else None
            if not final:groups['unsubmitted'].append(base)
            else:
                current=[r for r in checks if r['target_attempt']==final['attempt_id'] and r['target_version']==final['version'] and r['verdict'] in ('PASS','FAIL')]
                checked+=bool(current)
                passed+=bool(current and current[-1]['verdict']=='PASS')
                if not current:groups['current_answer_unchecked'].append(base)
                elif current[-1]['verdict']=='PASS':
                    reviews=[dict(x) for x in c.execute('SELECT reviewer FROM reviews WHERE target_attempt=? AND target_version=?',(final['attempt_id'],final['version']))]
                    active=c.execute("SELECT COUNT(*) FROM tasks WHERE question=? AND state='CLAIMED' AND operation='review'",(qid,)).fetchone()[0]
                    groups['pass_challenge_candidates'].append(dict(base,last_check_at=current[-1]['at'],
                        completed_checks=len(current),reviewer_ids=sorted({x['reviewer'] for x in reviews}),
                        active_review_count=active,pass_is_correctness=False,
                        challenge_basis='Re-derive from original sources, test a different interpretation, or inspect omitted option constraints; a known error is not required.'))
            if issues:groups['open_findings'].append(dict(base,findings=[{k:r[k] for k in ('id','work_id','target_attempt','target_version','verdict')} for r in issues]))
            question_rows.append(dict(base,completed_current_checks=len(current),open_finding_ids=[r['id'] for r in issues]))
        groups['pass_challenge_candidates'].sort(key=lambda x:(x['active_review_count']>0,x['last_check_at']))
        pools={}
        for k,rows in groups.items():
            start=(((getattr(self,'w',1)-1)*6)+offset)%len(rows) if rows else 0
            pools[k]={'count':len(rows),'examples':(rows[start:]+rows[:start])[:6]}
        result={'total':len(self.items),'submitted':len(self.items)-len(groups['unsubmitted']),
                'current_answer_checked':checked,'current_answer_latest_PASS':passed,
                'pools':pools,'meaning':'Distinct questions; PASS/FAIL checks require a current exact answer and read source quotation. UNRESOLVED is not a completed check. Findings may overlap unchecked answers. Resolution is an evidenced worker claim, not truth certification. PASS is never a terminal quality state: all current PASS answers remain challenge candidates without knowing benchmark truth. Candidate presence is not suspicion of error. All pools remain selectable; offset rotates examples.'}
        if include_all:result['questions']=question_rows
        return result

    def validate_answer_checks(self,c,t,art):
        final=c.execute('SELECT * FROM finals WHERE question=?',(t['question'],)).fetchone()
        for r in art['results']:
            if r['kind']!='review':continue
            d=r['data'];check=d.get('answer_check')
            current=final and d['target']==final['attempt_id'] and d['version']==final['version']
            if current and check is None:raise ValueError('Current-answer review requires answer_check criteria; use UNRESOLVED for incomplete checking')
            if check is None:
                if d.get('resolves_review_ids'):raise ValueError('Only a current-answer check can resolve findings')
                continue
            if not current:raise ValueError('answer_check must target the current designated exact version')
            fields=('question_scope','decisive_evidence','option_mapping','strongest_alternative')
            if not isinstance(check,dict) or any(not isinstance(check.get(k),str) or not check[k].strip() for k in fields):raise ValueError('answer_check requires all four substantive criterion notes')
            if d['verdict'] in ('PASS','FAIL') and not any('Q'+str(i) in r['evidence_refs'] for i in range(len(art.get('source_quotes',[])))):raise ValueError('Completed answer check requires an actually read source quote cited by this review result')
            resolves=d.get('resolves_review_ids',[])
            if not isinstance(resolves,list) or any(not isinstance(x,str) for x in resolves) or len(set(resolves))!=len(resolves):raise ValueError('Distinct review IDs required')
            if resolves and (d['verdict']=='UNRESOLVED' or not isinstance(d.get('resolution_reason'),str) or not d['resolution_reason'].strip()):raise ValueError('Resolving findings requires completed check and explicit evidence-based reason')
            for rid in resolves:
                issue=c.execute('SELECT * FROM answer_checks WHERE id=?',(rid,)).fetchone()
                if not issue or issue['question']!=t['question'] or issue['verdict'] not in ('FAIL','UNRESOLVED'):raise ValueError('Resolve an existing finding on this question')
                if issue['work_id'] not in art.get('inputs',[]):raise ValueError('Resolution must actually read and use the prior review work as an input')

    def store_answer_check(self,c,rid,r,qid,work_id):
        if 'answer_check' not in r:return
        c.execute('INSERT INTO answer_checks VALUES(?,?,?,?,?,?,?,?,?)',
            (rid,qid,r['target'],r['version'],work_id,r['verdict'],json.dumps(r.get('resolves_review_ids',[])),json.dumps(r),self.now(c)))
