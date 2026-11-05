"""Host-owned private Docker workspaces; bounded execution, durable uncertain effects."""
import base64
import contextlib
import concurrent.futures
import fcntl
import hashlib
import json
import re
import shlex
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from common import config, digest, write


class Capacity:
    def __init__(self, count):
        self.count=count;self.active=0;self.peak=0;self.waiting=[];self.cv=threading.Condition()

    @contextlib.contextmanager
    def slot(self, deadline):
        ticket=object(); start=time.monotonic()
        with self.cv:
            self.waiting.append(ticket)
            while self.waiting[0] is not ticket or self.active>=self.count:
                left=deadline-time.time()
                if left<=0:
                    self.waiting.remove(ticket);self.cv.notify_all();raise TimeoutError('QUEUE_DEADLINE')
                self.cv.wait(min(left,.25))
            self.waiting.pop(0);self.active+=1;self.peak=max(self.peak,self.active);self.cv.notify_all()
        try: yield time.monotonic()-start
        finally:
            with self.cv:self.active-=1;self.cv.notify_all()


class Workspaces:
    def __init__(self, root, tasks, *, capacity=16):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.tasks=tasks;self.capacity=Capacity(capacity);self.cfg=config()
        (self.root/'patches').mkdir(exist_ok=True)
        with self.connect() as c:
            c.execute('CREATE TABLE IF NOT EXISTS snapshots(key TEXT,generation INTEGER,container TEXT,state TEXT,image TEXT,PRIMARY KEY(key,generation))')
            c.execute('CREATE TABLE IF NOT EXISTS imports(key TEXT,delivery TEXT,PRIMARY KEY(key,delivery))')
            c.execute('CREATE TABLE IF NOT EXISTS workspaces(key TEXT PRIMARY KEY,worker INTEGER,task TEXT,context TEXT,image TEXT,container TEXT,state TEXT,generation INTEGER)')

    def connect(self):
        c=sqlite3.connect(self.root/'workspaces.sqlite',timeout=60);c.row_factory=sqlite3.Row;return c

    def call(self,*args,timeout=90):
        p=subprocess.run(['docker',*args],capture_output=True,timeout=timeout)
        if p.returncode:raise RuntimeError('DOCKER_FAILURE:'+p.stderr.decode(errors='replace')[:4000])
        return p.stdout.decode().strip()

    def key(self,worker,task,context='main'):
        if type(worker) is not int or not 1<=worker<=32 or task not in self.tasks or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',context):raise ValueError('Private workspace identity required')
        return digest([worker,task,context])

    def execute(self,worker,task,command,deadline,*,timeout=300,context='main',patch=None):
        key=self.key(worker,task,context)
        if type(timeout) is not int or not 1<=timeout<=900:raise ValueError('Command timeout must be 1..900 seconds')
        if not isinstance(command,str) or not 0<len(command)<=100000:raise ValueError('Invalid command')
        # Reject non-transportable argv before any workspace or Docker effect.
        # A pre-exec ValueError after BUSY would otherwise poison the workspace.
        if '\x00' in command:raise ValueError('Command contains NUL; use a textual escape or encode binary data inside the command')
        try:command_bytes=command.encode('utf-8')
        except UnicodeEncodeError as exc:raise ValueError('Command must be valid UTF-8 text') from exc
        if len(command_bytes)>100000:raise ValueError('Command exceeds 100000 UTF-8 bytes')
        if time.time()>=deadline:raise TimeoutError('WORK_TURN_TIMEOUT')
        with (self.root/(key+'.lock')).open('a') as lock:
            # Controller serializes each worker. This lock also excludes a second process.
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.capacity.slot(deadline) as queue_wait:
                with self.connect() as c:
                    c.execute('BEGIN IMMEDIATE')
                    if c.execute("SELECT 1 FROM workspaces WHERE state='UNKNOWN'").fetchone():raise RuntimeError('UNKNOWN_WORKSPACE_NO_REPLAY')
                    row=c.execute('SELECT * FROM workspaces WHERE key=?',(key,)).fetchone()
                    if row and row['state']!='SAVED':raise RuntimeError('UNCERTAIN_OR_BUSY_WORKSPACE_NO_REPLAY')
                    name=row['container'] if row and row['container'] else 'dsw32-'+uuid.uuid4().hex[:20]
                    image=row['image'] if row else self.tasks[task]['image']
                    c.execute('INSERT OR REPLACE INTO workspaces VALUES(?,?,?,?,?,?,?,?)',(key,worker,task,context,image,name,'BUSY',(row['generation']+1 if row else 1)))
                output_id=uuid.uuid4().hex;output=self.root/(output_id+'.out'); started=time.monotonic()
                try:
                    if row and row['container']:
                        info=json.loads(self.call('inspect',name))[0]
                        if info['State']['Running']:raise RuntimeError('Unexpected live container')
                        self.call('start',name)
                    else:
                        self.call('image','inspect',image)
                        self.call('run','--detach','--init','--name',name,'--pull','never','--platform','linux/amd64',
                            '--network','none','--cpus','2','--memory','8192m','--pids-limit','256','--cap-drop','ALL',
                            '--security-opt','no-new-privileges','--entrypoint','/bin/sh',image,'-c','exec sleep infinity')
                        if row is None:
                            if self.call('exec',name,'git','-C','/app','rev-parse','HEAD')!=self.tasks[task]['base_commit']:raise RuntimeError('Frozen base mismatch')
                        else:
                            # A sealed common image deliberately contains its worker's new commits and drafts.
                            self.call('exec',name,'git','-C','/app','merge-base','--is-ancestor',self.tasks[task]['base_commit'],'HEAD')
                    info=json.loads(self.call('inspect',name))[0]
                    if info['Mounts'] or info['HostConfig']['NetworkMode']!='none':raise RuntimeError('Unexpected mount/network')
                    if patch is not None:
                        with tempfile.TemporaryDirectory(dir=self.root) as td:
                            path=Path(td)/'published.patch';path.write_bytes(patch);self.call('cp',str(path),name+':/tmp/published.patch')
                    remaining=deadline-time.time()
                    if remaining<=0:raise TimeoutError('WORK_TURN_TIMEOUT_BEFORE_COMMAND')
                    bounded=min(timeout,remaining)
                    with output.open('wb') as f:
                        p=subprocess.run(['docker','exec','-w','/app',name,'timeout','--signal=TERM','--kill-after=5',str(bounded),'/bin/bash','-lc',command],stdout=f,stderr=subprocess.STDOUT,timeout=bounded+20)
                    # Always stop all descendants. A stopped container preserves private untracked files.
                    self.call('stop','--time','1',name)
                    if json.loads(self.call('inspect',name))[0]['State']['Running']:raise RuntimeError('Sandbox did not stop')
                    with self.connect() as c:c.execute("UPDATE workspaces SET state='SAVED' WHERE key=?",(key,))
                    raw=output.read_bytes();result={'output_id':output_id,'exit_code':p.returncode,'output':raw[:65536].decode(errors='replace'),'total_bytes':len(raw),'truncated':len(raw)>65536,'queue_wait_seconds':queue_wait,'execution_seconds':time.monotonic()-started,'context':context}
                    write(self.root/(output_id+'.json'),{'worker':worker,'task':task,'context':context,'result':result})
                    return result
                except BaseException:
                    try:self.call('stop','--time','1',name)
                    except Exception:pass
                    with self.connect() as c:c.execute("UPDATE workspaces SET state='UNKNOWN' WHERE key=?",(key,))
                    raise

    def output(self,worker,task,output_id,offset=0):
        if not isinstance(output_id,str) or not re.fullmatch('[0-9a-f]{32}',output_id) or type(offset) is not int or offset<0:raise ValueError('Invalid output reference')
        receipt=self.root/(output_id+'.json');output=self.root/(output_id+'.out')
        try:raw_receipt=receipt.read_text()
        except FileNotFoundError as exc:
            # An unknown handle is a rejected read, not an uncertain command.
            # An orphaned output is different: retain the storage-failure guard.
            if output.exists():raise RuntimeError('OUTPUT_RECEIPT_MISSING_NO_REPLAY') from exc
            raise ValueError('Unknown output reference in this stage; use an output_id returned by a successful coding call') from exc
        except UnicodeDecodeError as exc:raise RuntimeError('OUTPUT_RECEIPT_INVALID_NO_REPLAY') from exc
        try:m=json.loads(raw_receipt)
        except json.JSONDecodeError as exc:raise RuntimeError('OUTPUT_RECEIPT_INVALID_NO_REPLAY') from exc
        if (not isinstance(m,dict) or type(m.get('worker')) is not int or not isinstance(m.get('task'),str)
                or not isinstance(m.get('result'),dict) or m['result'].get('output_id')!=output_id):
            raise RuntimeError('OUTPUT_RECEIPT_IDENTITY_INVALID_NO_REPLAY')
        if m['worker']!=worker or m['task']!=task:raise ValueError('Private output namespace mismatch')
        raw=output.read_bytes()
        if offset>len(raw):raise ValueError('Output offset outside data')
        return {'output':raw[offset:offset+65536].decode(errors='replace'),'next_offset':offset+65536 if offset+65536<len(raw) else None}

    def capture(self,worker,task,deadline,context='main'):
        base=self.tasks[task]['base_commit']
        # Host creates the manifest from committed Git objects. Worker text is never a patch source.
        script="import base64,json,subprocess;g=lambda *x:subprocess.check_output(['git',*x]);b="+repr(base)+";subprocess.run(['git','merge-base','--is-ancestor',b,'HEAD'],check=True);print(json.dumps({'base_commit':b,'commit':g('rev-parse','HEAD').decode().strip(),'tree':g('rev-parse','HEAD^{tree}').decode().strip(),'patch':base64.b64encode(g('diff','--binary',b,'HEAD')).decode(),'changed_files':g('diff','--name-only',b,'HEAD').decode().splitlines()}))"
        result=self.execute(worker,task,'python3 -c '+shlex.quote(script),deadline,context=context)
        if result['exit_code']!=0:raise ValueError('Commit capture failed; inspect command output')
        data=json.loads((self.root/(result['output_id']+'.out')).read_text());patch=base64.b64decode(data.pop('patch'))
        if not patch:raise ValueError('Empty committed patch is not implementation')
        h=hashlib.sha256(patch).hexdigest();path=self.root/'patches'/(h+'.patch')
        if path.exists() and path.read_bytes()!=patch:raise RuntimeError('Immutable patch changed')
        if not path.exists():path.write_bytes(patch)
        with self.connect() as c:inputs=[x[0] for x in c.execute('SELECT delivery FROM imports WHERE key=?',(self.key(worker,task,context),))]
        return dict(data,worker=worker,task=task,patch_sha256=h,capture_output_id=result['output_id'],applied_inputs=inputs)

    def patch_bytes(self,manifest):
        h=manifest['patch_sha256']
        if not re.fullmatch('[0-9a-f]{64}',h):raise ValueError('Invalid patch digest')
        raw=(self.root/'patches'/(h+'.patch')).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=h:raise RuntimeError('Patch hash mismatch')
        return raw

    def apply(self,worker,task,manifest,deadline,context='main'):
        if manifest['task']!=task or manifest['base_commit']!=self.tasks[task]['base_commit']:raise ValueError('Patch namespace mismatch')
        result=self.execute(worker,task,'git apply --check --binary /tmp/published.patch && git apply --binary /tmp/published.patch',deadline,context=context,patch=self.patch_bytes(manifest))
        if result['exit_code']==0 and manifest.get('source_delivery'):
            with self.connect() as c:c.execute('INSERT OR IGNORE INTO imports VALUES(?,?)',(self.key(worker,task,context),manifest['source_delivery']))
        return result

    def snapshot_one(self,row):
        if row['state']!='SAVED':raise RuntimeError('Cannot snapshot uncertain private workspace')
        image=row['image']
        if row['container']:
            if json.loads(self.call('inspect',row['container']))[0]['State']['Running']:raise RuntimeError('Cannot snapshot live workspace')
            with self.connect() as c:
                c.execute('BEGIN IMMEDIATE')
                old=c.execute('SELECT * FROM snapshots WHERE key=? AND generation=?',(row['key'],row['generation'])).fetchone()
                if old and (old['state']!='DONE' or old['container']!=row['container']):raise RuntimeError('UNKNOWN_SNAPSHOT_NO_REPLAY')
                if not old:c.execute("INSERT INTO snapshots VALUES(?,?,?,'UNKNOWN',NULL)",(row['key'],row['generation'],row['container']))
            if old:image=old['image']
            else:
                # The durable UNKNOWN marker precedes Docker. Timeout cannot trigger a duplicate commit.
                image=self.call('commit',row['container'],timeout=self.cfg['workspace_snapshot_timeout_seconds'])
                if not re.fullmatch('sha256:[0-9a-f]{64}',image):raise RuntimeError('INVALID_SNAPSHOT_IMAGE')
                with self.connect() as c:
                    c.execute("UPDATE snapshots SET state='DONE',image=? WHERE key=? AND generation=?",(image,row['key'],row['generation']))
                    c.execute('UPDATE workspaces SET image=? WHERE key=?',(image,row['key']))
        with self.connect() as c:inputs=[x[0] for x in c.execute('SELECT delivery FROM imports WHERE key=?',(row['key'],))]
        return dict(row,image=image,container=None,applied_inputs=inputs)

    def snapshot(self,*,for_fork=True):
        with self.connect() as c:
            rows=[dict(r) for r in c.execute('SELECT * FROM workspaces ORDER BY key')]
            if any(r['state']!='SAVED' for r in rows):raise RuntimeError('Cannot snapshot uncertain private workspace')
            if c.execute("SELECT 1 FROM snapshots WHERE state!='DONE'").fetchone():raise RuntimeError('UNKNOWN_SNAPSHOT_NO_REPLAY')
        if not for_fork:
            # Terminal branches never serve as parents. Keep original stopped
            # containers and durable patches; a Docker commit adds no scoring data.
            names=[r['container'] for r in rows if r['container']]
            if names:
                info=json.loads(self.call('inspect',*names))
                if any(x['State']['Running'] for x in info):raise RuntimeError('Cannot archive live workspace')
            patches={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((self.root/'patches').glob('*.patch'))}
            return {'schema':'terminal-workspace-retention-v1','fork_allowed':False,'docker_commits':0,
                    'workspace_rows':rows,'patches':patches,'retained_in_place':True}
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.cfg['workspace_snapshot_concurrency']) as pool:
            # map preserves deterministic manifest order while draining already issued commits on failure.
            return list(pool.map(self.snapshot_one,rows))

    def restore(self,manifest):
        with self.connect() as c:
            if c.execute('SELECT COUNT(*) FROM workspaces').fetchone()[0]:raise ValueError('Fork requires fresh workspace registry')
            for row in manifest:
                if row['state']!='SAVED' or row['container'] is not None:raise ValueError('Immutable saved fork images required')
                if row['key']!=self.key(row['worker'],row['task'],row['context']):raise ValueError('Snapshot namespace identity mismatch')
                if not re.fullmatch('sha256:[0-9a-f]{64}',row['image']):raise ValueError('Mutable private snapshot forbidden')
                c.execute('INSERT INTO workspaces VALUES(?,?,?,?,?,?,?,?)',tuple(row[k] for k in ('key','worker','task','context','image','container','state','generation')))
                for ref in row.get('applied_inputs',[]):c.execute('INSERT OR IGNORE INTO imports VALUES(?,?)',(row['key'],ref))

    def cleanup_fixture(self):
        # Only exact names owned by this fresh acceptance namespace; no global prune.
        with self.connect() as c:names=[r[0] for r in c.execute('SELECT container FROM workspaces WHERE container IS NOT NULL')]
        for name in names:self.call('rm','-f',name)
