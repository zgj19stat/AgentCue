from delivery import PATCH_TYPES
"""Researcher-only export of exact sealed candidates; never reads hidden test contents."""
import json
import recovery
from pathlib import Path
from common import write
from board import Board
from workspaces import Workspaces


def export(stage,destination):
    stage=Path(stage);out=Path(destination);out.mkdir(parents=True,exist_ok=False)
    board=Board(stage/'board')
    with board.connect() as c:
        if not board.meta(c,'frozen'):raise ValueError('Only sealed stages may be exported')
        recovery.require_settled(board)
        if c.execute("SELECT 1 FROM turns WHERE state NOT IN ('COMMITTED','POLICY_BLOCKED','POLICY_FAILED','TECHNICAL_FAILED')").fetchone() or c.execute("SELECT 1 FROM journal WHERE state!='DONE'").fetchone():raise ValueError('Unresolved execution cannot be graded')
        tasks=board.meta(c,'tasks');spaces=Workspaces(stage/'workspaces',tasks);rows=[]
        for task in tasks:
            candidate=c.execute('SELECT * FROM designated WHERE task=?',(task,)).fetchone()
            if not candidate:
                rows.append({'task_id':task,'state':'NO_CANDIDATE','resolved':False});continue
            delivery=board.published(c,candidate['delivery'])
            code=next(r['data']['code_artifact'] for r in delivery['payload']['results'] if r['type'] in PATCH_TYPES)
            manifest=json.loads(c.execute('SELECT manifest FROM code WHERE id=?',(code,)).fetchone()[0])
            patch=spaces.patch_bytes(manifest)
            if manifest['patch_sha256']!=candidate['patch']:raise ValueError('Candidate patch hash changed')
            d=out/task;d.mkdir();(d/'model.patch').write_bytes(patch)
            reviews=[]
            for r in c.execute('SELECT payload FROM deliveries'):
                for result in json.loads(r[0])['results']:
                    v=result['data']
                    if result['type']=='review' and v['target']==delivery['id'] and v['version']==delivery['version'] and v['patch_sha256']==manifest['patch_sha256'] and v['base_commit']==manifest['base_commit']:reviews.append(v)
            rows.append({'task_id':task,'state':'EXPORTED_NOT_EVALUATED','candidate':dict(candidate),'manifest':manifest,'patch_path':str(d/'model.patch'),'reviews_of_this_exact_patch':reviews})
        write(out/'evaluation_input.json',{'state':'SEALED_EXPORT_NOT_EVALUATED','tasks':rows,'external_model_requests':0,'official_verifier':'Use the existing server researcher-only DeepSWE/Pier verifier on these exact patches after separate run completion; no feedback to workers.'})
    return rows
