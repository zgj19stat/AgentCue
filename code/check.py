"""Offline import, scheduler, prompt, and shared-board checks for the method components."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
CHECK = r'''
import importlib, json, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / 'runtime'))
for source in sorted((root / 'runtime').glob('*.py')):
    compile(source.read_text(), str(source), 'exec')
    importlib.import_module(source.stem)
from scheduler import ActivationQueue
q = ActivationQueue(workers=32, interval=10, seed=42)
q.resume(0)
w, fresh = q.choose(set(), 0, remaining_slots=32)
assert fresh and 1 <= w <= 32
q.mark_started(w, 0)
import prompting
if root.parent.name == 'longbench':
    assert prompting.instruction(root, 'pro', 1)
else:
    assert prompting.instruction('pro', 1)
    from board import Board
    tasks = json.loads((root / 'public/tasks.json').read_text())
    with tempfile.TemporaryDirectory() as tmp:
        board = Board(tmp, tasks=tasks, arm='common')
        with board.connect() as connection:
            assert board.meta(connection, 'arm') == 'common'
print(root.parent.name + ': PASS')
'''

for benchmark in ('longbench', 'fate-h', 'deepswe10'):
    subprocess.run([sys.executable, '-B', '-c', CHECK, str(ROOT / benchmark / 'source')], check=True)
