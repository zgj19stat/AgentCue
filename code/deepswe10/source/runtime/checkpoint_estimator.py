"""Draft fixed-ridge checkpoint estimator. No workers, boards, or launch API.

First checkpoint: five fixed random starts, choose the lowest finite full loss.
Subsequent checkpoints: exactly one start inherited by worker/type identity.
The caller must keep the node sets fixed; no hidden random fallback is allowed.
"""
import numpy as np
from poisson_fit import Model, optimize, OBJECTIVE_VERSION, RIDGE_STRENGTH

FIRST_SEEDS = [42, 43, 44, 45, 46]
PARAMETER_KEYS = ["alpha", "beta", "gamma", "Z", "W"]
FIXED_WORKER_IDS = list(range(1, 33))
FIXED_TYPE_KEYS = ['construction', 'repair', 'component_verification', 'system_integration']


def inherited_initial(model, previous, worker_ids, type_keys):
    old_ids, old_types = previous["worker_ids"], previous["type_keys"]
    if old_ids != worker_ids or old_types != type_keys:
        raise ValueError("Worker and type identities and order must remain fixed; no filtering or remapping.")
    if previous.get("objective_version") != OBJECTIVE_VERSION or previous.get("dimension") != model.d:
        raise ValueError("Predecessor must use the same objective and latent dimension.")
    if previous.get("objective") != model.objective_specification():
        raise ValueError("Predecessor objective coefficients must match exactly.")
    alpha = np.asarray(previous["alpha"])
    beta = np.asarray(previous["beta"])
    gamma = np.asarray(previous["gamma"])
    z = np.asarray(previous["Z"])
    w = np.asarray(previous["W"])
    arrays = [alpha,beta,gamma,z,w]
    shapes = [(model.n,),(model.n,),(model.m,),(model.n,model.d),(model.m,model.d)]
    if any(x.shape != shape or not np.isfinite(x).all() for x,shape in zip(arrays,shapes)):
        raise ValueError("Predecessor parameter shapes or numerical values are invalid.")
    if max(abs(beta.mean()),abs(z.mean(0)).max(),abs(w.mean(0)).max()) > 1e-10:
        raise ValueError("Predecessor must satisfy the centering constraints.")
    return model.project(model.pack(alpha, beta, gamma, z, w))


def fit_counts(A, B, worker_ids, type_keys, completed_calls, previous=None,
               dimension=2, max_iter=20000, gradient_tolerance=1e-5, interval=32, first_checkpoint=32):
    A, B = np.asarray(A, dtype=float), np.asarray(B, dtype=float)
    worker_ids, type_keys = list(worker_ids), list(type_keys)
    n, m = len(worker_ids), len(type_keys)
    if worker_ids != FIXED_WORKER_IDS or type_keys != FIXED_TYPE_KEYS:
        raise ValueError("DeepSWE pilot requires all 32 workers and the four frozen functional types.")
    if len(set(worker_ids)) != n or len(set(type_keys)) != m:
        raise ValueError("Node identities must be unique.")
    if A.shape != (n,n) or B.shape != (n,m) or n < 2 or m < 1:
        raise ValueError("Count matrix dimensions do not match node identities.")
    if not np.isfinite(A).all() or not np.isfinite(B).all() or (A < 0).any() or (B < 0).any():
        raise ValueError("Counts must be finite and nonnegative.")
    if not np.array_equal(A,A.T) or not np.all(np.diag(A) == 0):
        raise ValueError("A must be symmetric with zero diagonal.")
    if first_checkpoint < interval or first_checkpoint % interval or completed_calls < first_checkpoint or completed_calls % interval:
        raise ValueError("Checkpoint must be on the specified completion grid.")
    model = Model(A,B,dimension)
    if completed_calls == first_checkpoint:
        if previous is not None:
            raise ValueError("The first checkpoint must have no predecessor.")
        starts = [(model.initial(seed), {"seed":seed,"initialization":"random"}) for seed in FIRST_SEEDS]
    else:
        if previous is None or previous.get("completed_calls") != completed_calls - interval:
            raise ValueError("The exact preceding checkpoint is required.")
        starts = [(inherited_initial(model,previous,worker_ids,type_keys),
                   {"seed":None,"initialization":"previous_checkpoint","previous_completed_calls":previous["completed_calls"]})]
    fits, diagnostics = [], []
    for x, start_info in starts:
        xx, diagnostic = optimize(model,x,max_iter,gradient_tolerance)
        diagnostic.update(start_info)
        fits.append(xx);diagnostics.append(diagnostic)
    finite = []
    for k,x in enumerate(fits):
        if not np.isfinite(x).all() or not np.isfinite(diagnostics[k]["loss"]):
            continue
        ma,mb = model.means(x)
        if np.isfinite(ma).all() and np.isfinite(mb).all():
            finite.append(k)
    if not finite:
        raise ValueError("No finite estimate; no random retry or fabricated summary.")
    selected = min(finite,key=lambda k:(diagnostics[k]["loss"],k))
    alpha,beta,gamma,z,w = model.unpack(fits[selected])
    ma,mb = model.means(fits[selected])
    return {"kind":"joint_poisson", "completed_calls":completed_calls,
            "worker_ids":worker_ids,"type_keys":type_keys,"dimension":dimension,
            "alpha":alpha.tolist(),"beta":beta.tolist(),"gamma":gamma.tolist(),
            "Z":z.tolist(),"W":w.tolist(),"theta_A":ma.tolist(),"theta_B":mb.tolist(),
            "selected_start":selected,"optimizer":diagnostics,
            "objective_version":OBJECTIVE_VERSION,"objective":model.objective_specification(),
            "objective_components":model.objective_components(fits[selected]),
            "penalty":"latent_ridge","ridge_strength":RIDGE_STRENGTH,"node_effect_penalty":0,
            "temporal_penalty":0,"random_starts":len(FIRST_SEEDS) if completed_calls==first_checkpoint else 0,
            "zero_count_support":{"A_zero_worker_ids":[worker_ids[i] for i in range(n) if A[i].sum()==0],
                                  "B_zero_worker_ids":[worker_ids[i] for i in range(n) if B[i].sum()==0],
                                  "B_zero_type_keys":[type_keys[j] for j in range(m) if B[:,j].sum()==0]},
            "finite_mle_guaranteed":False,
            "meaning":"Fitted expected cumulative counts; not competence or success probabilities."}
