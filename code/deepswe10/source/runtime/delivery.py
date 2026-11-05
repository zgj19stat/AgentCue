"""Versioned primary-purpose classification; structural evidence is not a judge."""
import json
OPERATIONS = ['construction', 'repair', 'component_verification', 'system_integration']
RESULT_FORMS = ['behavior', 'analysis', 'design', 'implementation', 'testing', 'integration', 'review']
PATCH_TYPES = ('implementation', 'testing', 'integration')
RULE_VERSION = 'deepswe32-workflows-v2-purpose-boundaries'
FIELDS = {
    'behavior': {'contracts': list},
    'analysis': {'premises': list, 'reasoning': list, 'conclusion': str, 'conditions': str},
    'design': {'alternatives': list, 'decision': str, 'plan': list, 'tradeoffs': list},
    'implementation': {'code_artifact': str, 'requirements_addressed': list, 'known_limitations': list},
    'testing': {'code_artifact': str, 'test_cases': list, 'expected_behaviors': list, 'known_limitations': list},
    'integration': {'code_artifact': str, 'component_deliveries': list, 'interface_contracts': list,
                    'composition_checks': list, 'known_limitations': list},
    'review': {'target': str, 'version': int, 'patch_sha256': str, 'base_commit': str,
               'checks': list, 'findings': str, 'verdict': str},
}


def review_identity(b, c, target):
    """Bind a review to either an exact patch or an immutable public artifact."""
    import json
    from common import digest
    patch = next((r for r in target['payload']['results'] if r['type'] in PATCH_TYPES), None)
    if patch:
        code = json.loads(c.execute('SELECT manifest FROM code WHERE id=?', (patch['data']['code_artifact'],)).fetchone()[0])
        return {'review_subject': 'patch', 'patch_sha256': code['patch_sha256'], 'base_commit': code['base_commit']}
    if not any(r['type'] in ('behavior', 'analysis', 'design') for r in target['payload']['results']):
        raise ValueError('EARLY_REVIEW_REQUIRES_CONTRACT_ANALYSIS_OR_DESIGN')
    return {'review_subject': 'artifact', 'artifact_sha256': digest(target['payload']),
            'base_commit': b.meta(c, 'tasks')[target['task']]['base_commit']}


def validate_results(results):
    """Validate JSON shapes before any artifact lookup or publication effects."""
    if not isinstance(results, list) or not results:
        raise ValueError('At least one standalone result is required')
    kinds = []
    for r in results:
        if not isinstance(r, dict) or r.get('type') not in RESULT_FORMS or r.get('standalone') is not True:
            raise ValueError('Result requires a frozen type and standalone=true')
        kind = r['type']
        if kind in kinds:
            raise ValueError('One result per work/type; supporting checks are evidence')
        if not isinstance(r.get('evidence'), list) or not r['evidence'] or any(not isinstance(x, str) or not x.strip() for x in r['evidence']):
            raise ValueError('Concrete evidence references required')
        data = r.get('data')
        if not isinstance(data, dict):
            raise ValueError('Invalid result data: ' + kind + '; expected object')
        fields = FIELDS[kind]
        if kind == 'review' and data.get('review_subject') == 'artifact':
            if 'patch_sha256' in data:
                raise ValueError('ARTIFACT_REVIEW_IS_NOT_PATCH_CERTIFICATION')
            fields = {k: v for k, v in fields.items() if k != 'patch_sha256'} | {'artifact_sha256': str}
        elif kind == 'review' and data.get('review_subject', 'patch') != 'patch':
            raise ValueError('UNKNOWN_REVIEW_SUBJECT')
        for key, typ in fields.items():
            if type(data.get(key)) is not typ or (not data[key] and key != 'known_limitations'):
                raise ValueError('Invalid result field: ' + kind + '/' + key + '; expected nonempty ' + typ.__name__ + ', received ' + type(data.get(key)).__name__)
        if kind == 'design' and len(data['alternatives']) < 2:
            raise ValueError('Design compares at least two alternatives')
        if kind == 'review' and data['verdict'] not in ('PASS', 'FAIL', 'UNRESOLVED'):
            raise ValueError('Review verdict must be PASS, FAIL or UNRESOLVED')
        kinds.append(kind)
    if sum(k in PATCH_TYPES for k in kinds)>1:
        raise ValueError('One patch-bearing result per delivery; classify its primary independent output')
    for r in results:
        if r['type']=='integration' and (any(not isinstance(x,str) for x in r['data']['component_deliveries']) or len(set(r['data']['component_deliveries']))<2):
            raise ValueError('Integration requires at least two distinct exact published components')
        if r['type']=='integration':
            data=r['data']; components=set(data['component_deliveries']); edges=[]
            for relation in data['interface_contracts']:
                if (not isinstance(relation,dict) or set(relation)!={'from','to','contract','evidence'}
                        or not isinstance(relation.get('from'),str) or not isinstance(relation.get('to'),str)
                        or relation['from'] not in components or relation['to'] not in components
                        or relation['from']==relation['to'] or not isinstance(relation['contract'],str)
                        or not relation['contract'].strip() or not isinstance(relation['evidence'],list)
                        or not relation['evidence'] or any(not isinstance(x,str) or not x.strip() for x in relation['evidence'])):
                    raise ValueError('INTEGRATION_INTERFACE_CONTRACT_REQUIRED')
                edges.append((relation['from'],relation['to']))
            reached={next(iter(components))}
            for _ in components:
                for left,right in edges:
                    if left in reached or right in reached:reached.update((left,right))
            if reached!=components:raise ValueError('INTEGRATION_COMPONENTS_MUST_FORM_ONE_CONNECTED_COMPOSITION')
    return kinds


def validate_publication(p):
    """Reject malformed references before SQL; never coerce objects into IDs."""
    for key in ('work_id', 'lease'):
        if not isinstance(p.get(key), str) or not p[key].strip():
            raise ValueError('Invalid publish field: ' + key + '; expected nonempty str')
    validate_results(p.get('results'))
    refs = p.get('inputs', [])
    if not isinstance(refs, list):
        raise ValueError('Distinct exact input references required: expected list')
    for ref in refs:
        if not isinstance(ref, dict) or not isinstance(ref.get('id'), str) or not ref['id'].strip():
            raise ValueError('Distinct exact input references required: each input needs a string id')
    if p.get('designate') is not None and not isinstance(p['designate'], dict):
        raise ValueError('Invalid publish designate: expected object')


def classify(results, task_type=None):
    kinds = validate_results(results)
    # Forms preserve artifact/review validation; the primary goal is counted once.
    if task_type is None:
        task_type = ('system_integration' if 'integration' in kinds else
                     'component_verification' if set(kinds) & {'review','testing'} else 'construction')
    if task_type not in OPERATIONS:
        raise ValueError('Unknown functional task_type')
    if 'review' in kinds and task_type != 'component_verification':
        raise ValueError('INDEPENDENT_REVIEW_REQUIRES_VERIFICATION_GOAL')
    if 'implementation' in kinds and task_type == 'component_verification':
        raise ValueError('VERIFICATION_CANNOT_PUBLISH_PRODUCTION_IMPLEMENTATION')
    if 'integration' in kinds and task_type != 'system_integration':
        raise ValueError('Integration requires system_integration goal')
    if task_type=='system_integration' and 'integration' not in kinds:
        raise ValueError('SYSTEM_INTEGRATION_REQUIRES_COMPOSED_ARTIFACT')
    if 'testing' in kinds and task_type != 'component_verification':
        raise ValueError('INDEPENDENT_TEST_REQUIRES_VERIFICATION_GOAL')
    return [task_type]


def committed_input(b,c,delivery,allow_pending_turn=None):
    import recovery
    row=c.execute('SELECT state FROM turns WHERE id=?',(delivery['payload'].get('turn_id'),)).fetchone()
    own_pending=(allow_pending_turn is not None and delivery['payload'].get('turn_id')==allow_pending_turn
                 and row and row[0]=='RUNNING' and delivery['worker']==b.turn(c,allow_pending_turn)['worker'])
    if not row or (row[0]!='COMMITTED' and not own_pending) or recovery.failed_scope(c,delivery['work_id']):
        raise ValueError('FUNCTIONAL_BASIS_REQUIRES_COMMITTED_PUBLIC_DELIVERY')


def validate_repair_basis(b,c,inputs,task,allow_pending_turn=None):
    """A repair consumes concrete public failure evidence about an existing output."""
    for source in inputs:
        for result in source['payload']['results']:
            data=result['data']; failure=None
            if result['type']=='review' and data.get('verdict')=='FAIL':
                failure={'target':data['target'],'version':data['version']}
            elif result['type'] in ('analysis','testing') and isinstance(data.get('failure_evidence'),dict):
                candidate=data['failure_evidence']
                if (all(isinstance(candidate.get(k),str) and candidate[k].strip()
                        for k in ('target','expected','observed','reproducer')) and type(candidate.get('version')) is int):
                    failure=candidate
            if failure:
                committed_input(b,c,source,allow_pending_turn)
                target=b.published(c,failure['target']); committed_input(b,c,target,allow_pending_turn)
                if source['task']!=task or target['task']!=task or target['version']!=failure['version']:
                    raise ValueError('REPAIR_FAILURE_TARGET_MISMATCH')
                return
    raise ValueError('REPAIR_REQUIRES_EXACT_PUBLIC_FAILURE_INPUT')


def validate_composition(b,c,result,inputs,task,output_code):
    """Check exact provenance and declared independent boundaries, not semantics."""
    import invitations as I
    seen_hashes=set(); seen_units=set()
    for ref in result['data']['component_deliveries']:
        component=next((d for d in inputs if d['id']==ref),None)
        if component is None:raise ValueError('Integration requires exact read published component inputs')
        if component['task']!=task:raise ValueError('INTEGRATION_COMPONENT_TASK_MISMATCH')
        committed_input(b,c,component)
        production=next((r for r in component['payload']['results'] if r['type'] in ('implementation','integration')),None)
        if not production or not component['payload'].get('production_patch',production['type']=='implementation'):
            raise ValueError('INTEGRATION_REQUIRES_INDEPENDENT_PRODUCTION_COMPONENTS')
        spec=I.work_spec(c,component['work_id']); units=set(spec.get('scope_units',[]))
        code=c.execute('SELECT manifest FROM code WHERE id=?',(production['data']['code_artifact'],)).fetchone()
        identity=json.loads(code[0]) if code else {}
        key=(identity.get('base_commit'),identity.get('patch_sha256'))
        if not units or seen_units & units or key in seen_hashes:
            raise ValueError('INTEGRATION_COMPONENT_BOUNDARIES_OR_CONTENT_NOT_DISTINCT')
        if identity.get('patch_sha256')==output_code.get('patch_sha256'):
            raise ValueError('INTEGRATION_OUTPUT_MUST_DIFFER_FROM_EACH_COMPONENT')
        seen_units.update(units); seen_hashes.add(key)
    if not set(result['data']['component_deliveries']) <= set(output_code.get('applied_inputs',[])):
        raise ValueError('INTEGRATION_REQUIRES_CAPTURED_COMPONENT_IMPORTS')
