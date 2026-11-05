"""Scorer-side fixed-question analysis after a stage has fully drained."""
import collections,json,sqlite3
from pathlib import Path
from common import write

def analyze_stage(root,package,output_dir=None):
    root,package=Path(root),Path(package)
    out=Path(output_dir) if output_dir is not None else root/'analysis'
    key=json.loads((package/'evaluation/answer_key.json').read_text());questions=json.loads((package/'public/items.json').read_text())
    with sqlite3.connect((root/'board/board.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        finals={v['question']:dict(v) for v in c.execute('SELECT finals.*,attempts.artifact FROM finals JOIN attempts ON finals.attempt_id=attempts.id')}
        per=[]
        for q in questions:
            qid=q['_id'];f=finals.get(qid);choice=json.loads(f['artifact']).get('final_choice') if f else None
            expected=key[qid];expected=expected.get('answer',expected.get('choice')) if isinstance(expected,dict) else expected
            checks=[dict(v) for v in c.execute('SELECT * FROM answer_checks WHERE question=? AND target_attempt=? AND target_version=? ORDER BY at,id',(qid,f['attempt_id'],f['version']))] if f else []
            completed=[v for v in checks if v['verdict'] in ['PASS','FAIL']]
            per.append({'question':qid,'submitted':f is not None,'choice':choice,'expected':expected,'correct':choice is not None and choice==expected,
                'current_answer_checked':bool(completed),'last_verdict':completed[-1]['verdict'] if completed else None})
        deliveries=[json.loads(v[0]) for v in c.execute("SELECT payload FROM events WHERE kind='DELIVERY'")]
        precommits=[json.loads(v[0]) for v in c.execute("SELECT data FROM views WHERE kind='review_precommit'")]
        totals=collections.Counter();functions=collections.defaultdict(collections.Counter);timeline=[]
        for d in deliveries:
            for typ in d['types']:functions[d['worker']][typ]+=1
            totals['accepted_deliveries']+=1;totals['with_peer_inputs']+=bool(d['input_authors'])
            timeline.append({k:d.get(k) for k in ['call_id','worker','work_id','types','input_versions','input_authors']})
        summaries=c.execute("SELECT COUNT(*) FROM views WHERE kind='statistical_summary'").fetchone()[0]
        wrong_pass_events=[];correct_precommit_wrong_pass=[]
        pre_by_target={(p['attempt_id'],p['target_attempt'],p['target_version']):p for p in precommits}
        for row in c.execute("SELECT * FROM answer_checks WHERE verdict='PASS'"):
            r=dict(row);art=json.loads(c.execute('SELECT artifact FROM attempts WHERE id=?',(r['target_attempt'],)).fetchone()[0])
            expected=key[r['question']];expected=expected.get('answer',expected.get('choice')) if isinstance(expected,dict) else expected
            if art.get('final_choice')!=expected:
                wrong_pass_events.append(r)
                p=pre_by_target.get((r['work_id'],r['target_attempt'],r['target_version']))
                if p and p['judgment']['choice']==expected:correct_precommit_wrong_pass.append({'check':r,'precommit':p})
        calls=[dict(r) for r in c.execute('SELECT * FROM calls')]
    report={'arm':root.name,'denominator':125,'correct':sum(x['correct'] for x in per),'submitted':sum(x['submitted'] for x in per),
        'accuracy':sum(x['correct'] for x in per)/125,'current_answer_reviewed':sum(x['current_answer_checked'] for x in per),
        'wrong_current_PASS':sum(x['submitted'] and not x['correct'] and x['last_verdict']=='PASS' for x in per),
        'wrong_PASS_events':len(wrong_pass_events),'correct_precommit_to_wrong_PASS_events':len(correct_precommit_wrong_pass),
        'summary_returns':summaries,'board_actions':sum(r['actions'] for r in calls),'delivery_counts':dict(totals),
        'worker_function_counts':dict(functions),'review_modes':dict(collections.Counter(p['review_mode'] for p in precommits)),
        'reviewer_relations_at_precommit':dict(collections.Counter(p.get('reviewer_relation','unknown') for p in precommits)),
        'exposure_by_reviewer_relation_at_precommit':dict(collections.Counter(p.get('reviewer_relation','unknown')+'/'+p['review_mode'] for p in precommits)),
        'participation_note':'Precommit counts, not completed review counts. Nonparticipant and no-recorded-participation are distinct; exposure is not eligibility.',
        'per_question':per,'semantic_error_propagation':'unknown_until_exact_artifact_read_adoption_conclusion_review',
        'specialization_interpretation':'Descriptive functional counts only; same-stage, persistence and semantic method transfer need separate review.'}
    write(out/'score.json',report)
    write(out/'mechanism_evidence.json',{'deliveries':timeline,'wrong_PASS_events':wrong_pass_events,
        'correct_precommit_to_wrong_PASS':correct_precommit_wrong_pass,'precommits':precommits})
    from postrun_analysis import extend
    extend(root,package,report,output_dir=out)
    return report
