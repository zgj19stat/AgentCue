"""One-pass, scorer-only structural audit. Semantic adoption remains explicitly unknown."""
import bisect,collections,json,sqlite3
from pathlib import Path
from common import write
from tool_records import response_body, request_body

def extend(root,package,score,output_dir=None):
    root,package=Path(root),Path(package)
    status=json.loads((root/'status.json').read_text());records={r['id']:r for r in status['records']}
    with sqlite3.connect((root/'board/board.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        calls={r['id']:dict(r) for r in c.execute('SELECT * FROM calls')}
        events=[dict(r,payload=json.loads(r['payload'])) for r in c.execute('SELECT * FROM events ORDER BY id')]
        artifacts={r['id']:dict(r,artifact=json.loads(r['artifact'])) for r in c.execute("SELECT attempts.*,tasks.question FROM attempts JOIN tasks ON tasks.id=attempts.task_id WHERE attempts.state='PUBLISHED'")}
        reads=collections.defaultdict(list)
        for r in c.execute("SELECT * FROM reads WHERE kind='artifact'"):reads[(r['call_id'],r['target'])].append(r['at'])
        checks=[dict(r) for r in c.execute('SELECT * FROM answer_checks ORDER BY at,id')]
    closed=sorted(r['closed'] for r in calls.values() if r['state']=='COMMITTED')
    typed=collections.defaultdict(collections.Counter);sequence=collections.defaultdict(list);links=[];deliveries=[]
    for e in events:
        if e['kind']!='DELIVERY':continue
        d=e['payload'];cid=d['call_id'];common=records.get(cid,{}).get('arm')=='common'
        completed=bisect.bisect_right(closed,e['at'])
        period='common' if common else 'post_%03d_%03d'%(64+32*max(0,(completed-64)//32),96+32*max(0,(completed-64)//32))
        for typ in d['types']:typed[(d['worker'],period)][typ]+=1
        row={'worker':d['worker'],'call':cid,'work_id':d['work_id'],'question':artifacts[d['work_id']]['question'],
             'types':d['types'],'period':period,'committed_before_event':completed,'event_id':e['id'],'at':e['at']}
        sequence[d['worker']].append(row);deliveries.append(row)
        for v in d['input_versions']:
            target=v['id']+'|'+str(v['version']);prior=[x for x in reads.get((cid,target),[]) if x<=e['at']]
            assert prior,'ACCEPTED_INPUT_WITHOUT_PRIOR_EXACT_READ'
            source=artifacts[v['id']]
            links.append({'consumer_work':d['work_id'],'input':v['id'],'version':v['version'],'author':v['author'],
                'consumer':d['worker'],'call':cid,'question':row['question'],'input_question':source['question'],
                'input_types':source['artifact']['classification']['types'],'output_types':d['types'],
                'read_at':min(prior),'accepted_at':e['at'],'exact_read_before_acceptance':True,
                'semantic_adoption':'unknown','error_propagation':'unknown'})
    profiles=[]
    for (worker,period),counts in sorted(typed.items()):
        total=sum(counts.values());profiles.append({'worker':worker,'period':period,'type_counts':dict(counts),
            'multilabel_denominator':total,'shares':{k:v/total for k,v in counts.items()},'largest_share':max(counts.values())/total})
    persistence={}
    for w,seq in sequence.items():
        pairs=list(zip(seq,seq[1:]));cross=[(a,b) for a,b in pairs if a['call']!=b['call']]
        persistence[w]={'successive_work_pairs':len(pairs),'type_overlap_pairs':sum(bool(set(a['types'])&set(b['types'])) for a,b in pairs),
            'cross_turn_pairs':len(cross),'cross_turn_type_overlap_pairs':sum(bool(set(a['types'])&set(b['types'])) for a,b in cross),
            'method_retention_and_application':'unknown_until_native_context_and_artifact_semantic_review'}
    coverage=[]
    for db in sorted((root/'checkpoints').glob('board-c*.sqlite')):
        n=int(db.stem.split('-c')[1])
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True) as c:
            coverage.append({'completed':n,'submitted':c.execute('SELECT COUNT(*) FROM finals').fetchone()[0],
                'current_exact_completed_checks':c.execute("SELECT COUNT(DISTINCT finals.question) FROM finals JOIN answer_checks a ON a.question=finals.question AND a.target_attempt=finals.attempt_id AND a.target_version=finals.version WHERE a.verdict IN ('PASS','FAIL')").fetchone()[0]})
    actions=collections.Counter();choices=[];calculations=[];turn_metrics=[]
    for cid,r in records.items():
        directory=root/'turns'/cid
        if not directory.exists():continue
        local_actions=collections.Counter();seen_calculations=set();intents={};choice_by_digest={}
        with (directory/'board_journal.jsonl').open() as journal:
            for line in journal:
                e=json.loads(line)
                if e['kind']=='intent':
                    req=e['request'];body=request_body(req.get('arguments'))
                    action=body.get('action','invalid') if req['tool']=='shared_board' else 'local_compute'
                    if not isinstance(action,str):action='invalid'
                    local_actions[action]+=1;intents[e['sha256']]=(body,req['tool'])
                    if action in ['claim','invite','begin_review','coordinate','decline_ticket'] or (action=='finish' and 'coordination' in body):
                        basis=body.get('decision_basis') or {}
                        if not isinstance(basis,dict):basis={}
                        declared=basis.get('calculation_batches',[])
                        if not isinstance(declared,list) or not all(isinstance(x,str) for x in declared):declared=[]
                        row={'call':cid,'worker':r['worker'],'action':action,'at':e['at'],'request':body,
                            'observed_prior_calculation_batches':sorted(seen_calculations),
                            'declared_batches_observed_before_choice':all(x in seen_calculations for x in declared),
                            'semantic_choice_support':'unknown','counterfactual_alternatives':'unknown','accepted':None}
                        choices.append(row);choice_by_digest[e['sha256']]=row
                elif e['kind']=='result':
                    for content in e['response']['contentItems']:
                        body=response_body(content);result=body.get('result')
                        if e['sha256'] in choice_by_digest:choice_by_digest[e['sha256']]['accepted']=body.get('ok') is True
                        if body['ok'] and intents[e['sha256']][1]=='local_compute' and isinstance(result,dict):
                            batch=result.get('comparison_batch_sha256')
                            if isinstance(batch,str) and batch:
                                seen_calculations.add(batch);calculations.append({'call':cid,'worker':r['worker'],'at':e['at'],'result':result})
                        if body.get('ok') is False:local_actions['rejections']+=1
                else:raise ValueError('UNKNOWN_JOURNAL_RECORD_KIND:'+str(e['kind']))
        actions.update(local_actions)
        answer=json.loads((directory/'answer.json').read_text())
        works=[x for x in deliveries if x['call']==cid]
        turn_metrics.append({'call':cid,'worker':r['worker'],'actions':dict(local_actions),'accepted_works':len(works),
            'distinct_questions':len({x['question'] for x in works}),'continuation_assessment':answer['continuation_assessment'],
            'continuity_marker_recalled':r['continuity_marker_recalled'],'native_compactions_new':r.get('native_compactions',0)})
    resolved={x for r in checks for x in json.loads(r['resolves'])}
    review={'checks':checks,'open_findings':[r for r in checks if r['verdict'] in ['FAIL','UNRESOLVED'] and r['id'] not in resolved],
            'state_counts':dict(collections.Counter(e['kind'] for e in events if e['kind'].startswith('REVIEW_')))}
    out=Path(output_dir) if output_dir is not None else root/'analysis'
    write(out/'coverage_timeline.json',coverage)
    write(out/'organization.json',{'profiles':profiles,'persistence':persistence,'deliveries':deliveries,
        'note':'Compare different workers within each period; team-wide late review is not deep division of labor.'})
    write(out/'accepted_input_chains.json',links)
    write(out/'choices_and_calculations.json',{'choices':choices,'calculations':calculations})
    write(out/'efficiency.json',{'actions':dict(actions),'work_turns':turn_metrics,'continuation_assessment_is_self_report':True})
    write(out/'review_timeline.json',review)
    with sqlite3.connect((root/'board/board.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as c:
        c.row_factory=sqlite3.Row
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='work_tickets'").fetchone():
            tickets=[dict(row,spec=json.loads(row['spec'])) for row in c.execute('SELECT * FROM work_tickets ORDER BY created,id')]
            owned_ids={r['id'] for r in status['records'] if r.get('arm')==root.name}
            write(out/'invitation_flow.json',{'tickets':tickets,
                'new_consumed_origins':dict(collections.Counter('host_public_inventory' if t['issuer'] is None else 'worker_'+t['kind'] for t in tickets if t['consumed_call'] in owned_ids)),
                'host_tasks_are_not_worker_invitations':True,
                'new_issued_states':dict(collections.Counter(t['state'] for t in tickets if t['created_call'] in owned_ids)),
                'new_admission_reasons':dict(collections.Counter(r.get('admission_reason','unknown') for r in status['records'] if r['id'] in owned_ids)),
                'cancelled_before_model':status.get('cancelled_before_model',[]),
                'accepted_deliveries_by_consuming_call':{t['consumed_call']:[d['work_id'] for d in deliveries if d['call']==t['consumed_call']] for t in tickets if t['consumed_call'] in owned_ids},
                'semantic_handoff_suitability':'unknown_requires_task_input_read_adoption_output_review',
                'no_counterfactual_savings_claim':True})
    write(out/'semantic_review_queue.json',{'state':'UNREVIEWED_UNKNOWN','all_stage_choice_attempts':len(choices),
        'all_accepted_input_links':len(links),'instructions':'Review exact input artifact, actual read, substantive adoption and conclusion. Do not infer propagation from graph edges. Review retained task-type methods against later accepted work; concentration and self-report alone are insufficient.'})
