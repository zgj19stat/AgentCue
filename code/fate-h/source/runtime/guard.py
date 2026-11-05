"""Keep generated scoring artifacts inside the configured package workspace."""
from pathlib import Path
from common import ROOT


def require_output_root(path):
    path = Path(path).resolve()
    allowed = (ROOT / 'validation').resolve()
    if allowed not in path.parents:
        raise ValueError('Output must be inside the package validation directory')
    return path
