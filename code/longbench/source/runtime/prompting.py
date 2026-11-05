"""Benchmark instruction composition and host turn message; no model-side role assignment."""
import hashlib,json
from pathlib import Path
CONDITIONS={'common':'Common_warmup','base':'Base','pro':'Pro','history':'History'}
PHASES={'common':'common_warmup','base':'history_summary','pro':'history_summary','history':'history_only'}
def instruction(root,arm,worker):
    root=Path(root)
    if arm not in CONDITIONS or type(worker) is not int or not 1<=worker<=32:raise ValueError('INVALID_PROMPT_IDENTITY')
    return (f'You are worker {worker} in a 32-worker Multi-Doc QA team. You have one persistent conversation.\n\n'
            +(root/'prompts'/(CONDITIONS[arm]+'.txt')).read_text()+'\n'
            +(root/'worker_instruction.md').read_text()+'\n'+(root/'runtime/board_interface.md').read_text())
def developer(root):return (Path(root)/'prompts/Developer.txt').read_text().strip()
def turn_message(root,arm,turn_id,latest_event,marker,first,events,coordination=None):
    template=(Path(root)/'prompts/Work_turn.template.txt').read_text()
    values={'TURN_ID':turn_id,'PHASE':PHASES[arm],
       'SUMMARY_GATE':'Read the complete current summary once in this work turn before choosing work.' if arm in ('base','pro') else 'No fitted summary.',
       'LATEST_EVENT':str(latest_event),'COORDINATION_METADATA':json.dumps(coordination),
       'FIRST_TURN_MARKER_OR_CONTINUE_MESSAGE':f'Your first-turn marker is {marker}.' if first else 'Continue in your existing conversation; earlier work and methods remain your context.',
       'METADATA_ONLY_EVENTS':json.dumps(events)}
    for key,value in values.items():template=template.replace('{{'+key+'}}',value)
    return template

def validate_final(value):
    required={'summary','published_attempts','useful_work_remaining','continuation_assessment','continuity_proof'}
    if not isinstance(value,dict) or set(value)!=required:raise ValueError('FINAL_SCHEMA_FIELDS')
    if not isinstance(value['summary'],str) or not isinstance(value['continuity_proof'],str):raise ValueError('FINAL_SCHEMA_STRING')
    if type(value['useful_work_remaining']) is not bool:raise ValueError('FINAL_SCHEMA_BOOLEAN')
    if not isinstance(value['published_attempts'],list) or not all(isinstance(x,str) for x in value['published_attempts']):raise ValueError('FINAL_SCHEMA_ATTEMPTS')
    a=value['continuation_assessment'];keys={'stop_reason','remaining_actions','unsubmitted_questions','next_opportunity_or_blocker','reason'}
    if not isinstance(a,dict) or set(a)!=keys:raise ValueError('FINAL_SCHEMA_ASSESSMENT')
    if a['stop_reason'] not in ['action_budget','time_budget','available_work_blocked','no_supported_useful_work','yield_to_team','unrecoverable_tool_failure']:raise ValueError('FINAL_SCHEMA_STOP_REASON')
    for k in ['remaining_actions','unsubmitted_questions']:
        if a[k] is not None and type(a[k]) is not int:raise ValueError('FINAL_SCHEMA_COUNT')
    if not all(isinstance(a[k],str) for k in ['next_opportunity_or_blocker','reason']):raise ValueError('FINAL_SCHEMA_REASON')
    return value
