"""Read-only operation/time calibration from a prepared pilot's actual saved records."""
import json
import recovery
from collections import Counter
from pathlib import Path


def operations(stage):
    stage=Path(stage);rows=[]
    status=json.loads((stage/'status.json').read_text())
    for r in status['records']:
        directory=stage/'turns'/r['id']
        if not directory.exists():continue  # inherited common turns are not billed three more times
        kinds=Counter();queue_wait=0.;execution=0.;rejections=0
        p=directory/'tools.jsonl'
        if p.exists():
            for line in p.read_text().splitlines():
                e=json.loads(line);response=e['response']
                try:request=json.loads(e['request'])
                except (ValueError,TypeError):request={'action':'INVALID_JSON'}
                if not isinstance(request,dict):request={'action':'INVALID_ENVELOPE'}
                kinds[e['tool']+'/'+request.get('action','comparisons')]+=1
                rejections+=not response['ok'];result=response.get('result')
                if isinstance(result,dict):queue_wait+=result.get('queue_wait_seconds',0);execution+=result.get('execution_seconds',0)
        rows.append({'turn':r['id'],'worker':r['worker'],'state':r['state'],'operation_counts':dict(kinds),'operations_total':sum(kinds.values()),
            'elapsed_seconds':r['ended']-r['started'] if r.get('ended') is not None and r.get('started') is not None else None,'queue_wait_seconds':queue_wait,'coding_execution_seconds':execution,
            'effective_session':r['state']=='COMMITTED','policy_refusal':recovery.is_policy_failure(r),'policy_disposition':r.get('policy_disposition'),
            'recovery_of':r.get('recovery_of'),'rejected_operations':rejections,'usage_delta':r.get('usage_delta'),'native_compactions':r.get('native_compactions'),
            'interpretation':'Missing usage is unknown, not zero; fixed work-turn caps do not fix token or shell compute.'})
    return rows
