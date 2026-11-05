"""Joint Poisson PGD with a common likelihood average and fixed latent ridge.

f = (L_A + L_B) / (choose(n, 2) + n*m)
    + (0.01/n)*||Z||_F^2 + (0.01/m)*||W||_F^2.
Only Z/W receive ridge, with no extra factor 1/2 or overall normalization.
The caller supplies complete fixed node sets, including zero-count nodes.
Backtracking Armijo and safeguarded BB constrain step length, not parameters.
"""
import time

import numpy as np
from scipy.special import xlogy

OBJECTIVE_VERSION = "joint_poisson_common_pair_mean_latent_ridge_0.01_v1"
RIDGE_STRENGTH = 0.01


class Model:
    def __init__(self,A,B,d=2):
        self.A,self.B,self.d=np.asarray(A,dtype=float),np.asarray(B,dtype=float),d
        self.n,self.m=self.B.shape
        if self.n < 2 or self.m < 1 or self.A.shape != (self.n,self.n):
            raise ValueError("Complete count matrices require at least two workers and one type.")
        self.ij=np.triu_indices(self.n,1)
        self.C_A=len(self.ij[0]); self.C_B=self.n*self.m
        self.C_total=self.C_A+self.C_B
        sizes=[self.n,self.n,self.m,self.n*d,self.m*d]
        self.slices=[];start=0
        for size in sizes:self.slices.append(slice(start,start+size));start+=size
        self.p=start

    def unpack(self,x):
        a,b,g,z,w=[x[s] for s in self.slices]
        return a,b,g,z.reshape(self.n,self.d),w.reshape(self.m,self.d)

    def pack(self,a,b,g,z,w):return np.concatenate([a,b,g,z.ravel(),w.ravel()])

    def project(self,x):
        a,b,g,z,w=self.unpack(x.copy())
        b-=b.mean()
        z-=z.mean(axis=0);w-=w.mean(axis=0)
        return self.pack(a,b,g,z,w)

    def objective_specification(self):
        return dict(version=OBJECTIVE_VERSION,n=self.n,m=self.m,
                    C_A=self.C_A,C_B=self.C_B,C_total=self.C_total,
                    coefficient_L_A=1/self.C_total,coefficient_L_B=1/self.C_total,
                    coefficient_Z=RIDGE_STRENGTH/self.n,
                    coefficient_W=RIDGE_STRENGTH/self.m,
                    node_effect_penalty=0,temporal_penalty=0,
                    extra_half_factor=False,overall_normalization=False,
                    likelihood_normalization="common_pair_count")

    def _quantities(self,x):
        a,b,g,z,w=self.unpack(x)
        ea=a[:,None]+a[None,:]+z@z.T
        eb=b[:,None]+g[None,:]+z@w.T
        if not np.isfinite(x).all() or max(ea[self.ij].max(),eb.max())>700:
            return None
        np.fill_diagonal(ea,-np.inf)
        with np.errstate(over='ignore',under='ignore'):
            ma=np.exp(ea);mb=np.exp(eb)
        L_A=float(np.sum(ma[self.ij]-self.A[self.ij]*ea[self.ij]))
        L_B=float(np.sum(mb-self.B*eb))
        components=dict(L_A=L_A,L_B=L_B,C_A=self.C_A,C_B=self.C_B,C_total=self.C_total,
                        A_contribution=L_A/self.C_total,B_contribution=L_B/self.C_total,
                        joint_likelihood_average=(L_A+L_B)/self.C_total,
                        Z_ridge=float((RIDGE_STRENGTH/self.n)*np.sum(z*z)),
                        W_ridge=float((RIDGE_STRENGTH/self.m)*np.sum(w*w)))
        components['loss']=sum(components[k] for k in ['joint_likelihood_average','Z_ridge','W_ridge'])
        if not np.isfinite(components['loss']):
            return None
        return components,ma,mb,z,w

    def objective_components(self,x):
        quantities=self._quantities(x)
        if quantities is None:
            raise ValueError("Nonfinite objective components.")
        return quantities[0]

    def evaluate(self,x,gradient=True):
        quantities=self._quantities(x)
        if quantities is None:
            return np.inf,None
        components,ma,mb,z,w=quantities
        f=components['loss']
        if not gradient:return f,None
        ra=ma-self.A;np.fill_diagonal(ra,0)
        rb=mb-self.B
        grad=self.pack(ra.sum(1)/self.C_total,
                       rb.sum(1)/self.C_total,
                       rb.sum(0)/self.C_total,
                       (ra@z+rb@w)/self.C_total+(2*RIDGE_STRENGTH/self.n)*z,
                       (rb.T@z)/self.C_total+(2*RIDGE_STRENGTH/self.m)*w)
        return f,self.project(grad)

    def means(self,x):
        a,b,g,z,w=self.unpack(x)
        ea=a[:,None]+a[None,:]+z@z.T;eb=b[:,None]+g[None,:]+z@w.T
        np.fill_diagonal(ea,-np.inf)
        ma=np.exp(ea)
        return ma,np.exp(eb)

    def initial(self,seed):
        r=np.random.default_rng(seed)
        a=np.full(self.n,.5*np.log(max(self.A[self.ij].mean(),.01)))
        row=np.log(np.maximum(self.B.sum(1),.1)); b=row-row.mean()
        g=np.log(np.maximum(self.B.sum(0),.1)/np.exp(b).sum())
        return self.project(self.pack(a,b,g,r.standard_normal((self.n,self.d)),r.standard_normal((self.m,self.d))))

def optimize(model,x,max_iter=20000,tol=1e-5):
    start=time.time(); x=model.project(x);f,g=model.evaluate(x)
    initial_loss=float(f)
    eta=1.; trace=[];status='iteration_limit';backtracks=0
    armijo_residuals=[]
    if not np.isfinite(f) or g is None or not np.isfinite(g).all():
        return x,dict(status='nonfinite_initial',iterations=0,loss=float(f),
                      projected_gradient_inf=float('inf'),initial_loss=initial_loss,
                      objective_version=OBJECTIVE_VERSION,elapsed_seconds=time.time()-start,
                      accepted_steps=0,max_accepted_armijo_residual=None,trace=[])
    for it in range(max_iter+1):
        gn=float(np.max(np.abs(g)))
        if it%100==0 or gn<=tol or it==max_iter:
            a,b,ga,z,w=model.unpack(x)
            trace.append(dict(iteration=it,loss=f,projected_gradient_inf=gn,
                              Z_rms=float(np.sqrt(np.mean(z*z))) if z.size else 0.,W_rms=float(np.sqrt(np.mean(w*w))) if w.size else 0.,
                              max_abs_parameter=float(np.max(np.abs(x))),
                              alpha_min=float(a.min()),alpha_max=float(a.max()),
                              beta_min=float(b.min()),beta_max=float(b.max()),
                              gamma_min=float(ga.min()),gamma_max=float(ga.max())))
        if gn<=tol:status='gradient_tolerance';break
        if it==max_iter:break
        gg=g@g; step=eta
        for bt in range(70):
            xn=model.project(x-step*g);fn,_=model.evaluate(xn,False)
            if np.isfinite(fn) and fn<=f-1e-4*step*gg:break
            step*=.5
        else:status='line_search_failed';break
        armijo_residuals.append(float(fn-(f-1e-4*step*gg)))
        backtracks+=bt
        fn,gnext=model.evaluate(xn)
        s=xn-x;y=gnext-g;sy=s@y
        if sy>1e-20:
            eta=(s@s)/sy if it%2==0 else sy/(y@y)
            eta=float(np.clip(eta,1e-6,1e4))
        else:eta=min(step*1.5,1e4)
        x,f,g=xn,fn,gnext
    return x,dict(status=status,iterations=it,loss=float(f),initial_loss=initial_loss,
                  objective_version=OBJECTIVE_VERSION,
                  objective_components=model.objective_components(x),
                  projected_gradient_inf=float(np.max(np.abs(g))),
                  elapsed_seconds=time.time()-start,backtracks=backtracks,
                  accepted_steps=len(armijo_residuals),
                  max_accepted_armijo_residual=max(armijo_residuals) if armijo_residuals else None,
                  trace=trace)


def deviance(y,mu):
    return float(2*np.sum(xlogy(y,y/np.maximum(mu,1e-300))-y+mu))


def gradient_check():
    rng=np.random.default_rng(987)
    a=rng.poisson(.6,(6,6));a=np.triu(a,1);a=a+a.T
    b=rng.poisson(2,(6,3));m=Model(a,b);x=m.initial(123)
    f,g=m.evaluate(x); errors=[]
    for _ in range(12):
        v=m.project(rng.normal(size=m.p));v/=np.linalg.norm(v);h=1e-6
        fd=(m.evaluate(x+h*v,False)[0]-m.evaluate(x-h*v,False)[0])/(2*h)
        errors.append(abs(fd-g@v))
    assert max(errors)<1e-7,errors
    return dict(max_directional_gradient_error=max(errors), directions=len(errors))
