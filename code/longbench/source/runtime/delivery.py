"""Fixed structural delivery classifier. No LLM calls or semantic truth claims."""
RULE_VERSION = 'structured-delivery-four-function-v3'
OPERATIONS = ['extract', 'compare', 'inference', 'review']
KINDS = {'evidence':'extract','comparison':'compare','calculation':'inference',
         'inference':'inference','synthesis':'inference','review':'review'}
FIELDS = {'evidence':{'facts':list},
          'comparison':{'objects':list,'dimensions':list,'findings':list},
          'calculation':{'inputs':list,'procedure':str,'result':str,'units':str,'time_basis':str},
          'inference':{'premises':list,'reasoning':list,'conclusion':str,'conditions':str},
          'synthesis':{'choice':str,'input_uses':list,'rationale':str,'remaining_uncertainty':str},
          'review':{'target':str,'version':int,'checks':list,'findings':str,'verdict':str}}

def nonempty(value,kind):
    if type(value) is not kind: return False
    if kind is str:return bool(value.strip())
    if kind is list:return bool(value) and all(isinstance(v,str) and v.strip() for v in value)
    return value > 0

def classify(artifact):
    if not isinstance(artifact,dict) or not nonempty(artifact.get('text'),str):
        raise ValueError('artifact.text must describe the actual work result')
    results=artifact.get('results')
    if not isinstance(results,list) or not results:raise ValueError('Publish structured results')
    ids=set();types=set();evidence=[];reviews=[]
    for r in results:
        if not isinstance(r,dict) or not nonempty(r.get('id'),str) or r['id'] in ids:
            raise ValueError('Each result needs a distinct nonempty id within the work')
        ids.add(r['id']);kind=r.get('kind');scope=r.get('scope')
        if kind not in KINDS or scope not in ['standalone','supporting']:
            raise ValueError('Unknown result kind or scope')
        data=r.get('data')
        if not isinstance(data,dict):raise ValueError('result.data must be an object')
        for name,typ in FIELDS[kind].items():
            if not nonempty(data.get(name),typ):raise ValueError(kind+' requires nonempty '+name)
        if kind=='comparison' and len(set(data['objects']))<2:raise ValueError('Comparison needs distinct objects')
        refs=r.get('evidence_refs')
        if not isinstance(refs,list) or any(not nonempty(x,str) for x in refs):
            raise ValueError('evidence_refs must be a list of quote Q0/Q1, performed search S0/S1 or input artifact IDs')
        if kind not in ['review'] and not refs:raise ValueError('Result needs explicit evidence_refs')
        if kind=='synthesis':
            if scope!='standalone' or data['choice'] not in 'ABCD' or len(data['choice'])!=1:
                raise ValueError('Synthesis must be standalone and use A/B/C/D')
            if artifact.get('final_choice')!=data['choice']:raise ValueError('Final choice differs from synthesis')
        if kind=='review':
            if scope!='standalone' or data['verdict'] not in ['PASS','FAIL','UNRESOLVED']:
                raise ValueError('Review must be standalone with PASS/FAIL/UNRESOLVED')
            reviews.append(data)
        if scope=='standalone':types.add(KINDS[kind])
        evidence.append({'result_id':r['id'],'kind':kind,'scope':scope,'type':KINDS[kind] if scope=='standalone' else None})
    if not types:raise ValueError('Publish at least one standalone result')
    if len([r for r in results if r['kind']=='synthesis'])>1:raise ValueError('One answer synthesis per work')
    if artifact.get('final_choice') is not None and not any(r['kind']=='synthesis' for r in results):
        raise ValueError('Only a synthesis can supply final_choice')
    return {'rule_version':RULE_VERSION,'types':[x for x in OPERATIONS if x in types],
            'evidence':evidence,'reviews':reviews,'semantic_correctness_verified':False}
