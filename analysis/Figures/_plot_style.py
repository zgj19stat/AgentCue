"""Shared styling and saved-input access for the final manuscript figures."""
import json, pathlib, bisect, math, hashlib
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle, FancyArrowPatch, PathPatch
from matplotlib.path import Path
from matplotlib.colors import LinearSegmentedColormap

O=pathlib.Path(__file__).resolve().parent
def ld(n):return json.loads((O/'data'/n).read_text())
ARMS=['pro','base','history']
COL={'base':'#216f91','pro':'#b44938','history':'#ad792c'}
NAMES={'base':'AgentCue Base','pro':'AgentCue Pro','history':'History only'}
MARK={'base':'o','pro':'D','history':'s'}
LS={'base':'-','pro':'-','history':'--'}
INK='#172c40';GRAY='#9ba8b1'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10.5,'pdf.fonttype':42,
 'ps.fonttype':42,'axes.spines.top':False,'axes.spines.right':False,
 'axes.labelcolor':INK,'text.color':INK,'xtick.color':INK,'ytick.color':INK,
 'axes.edgecolor':INK,'axes.linewidth':.8,'savefig.facecolor':'white'})


TYPES=['extract','compare','inference','review']
FC=['#007cb3','#e38900','#00a375','#d81b60'];FM=['s','^','D','x'];LETTERS=['E','C','I','R']

def labels(ax,z):
 # Move labels, never the latent positions; deterministic point/label clearance.
 occupied=[]
 for j,(x,y) in enumerate(z):
  candidates=[]
  for radius in [.18,.25,.34,.43]:
   for angle in range(0,360,30):
    xx=x+radius*math.cos(math.radians(angle));yy=y+radius*math.sin(math.radians(angle))
    if not(-1.25<xx<1.25 and -1.25<yy<1.25):continue
    overlap=sum(max(0,.32-abs(xx-a))*max(0,.26-abs(yy-b)) for a,b in occupied)
    clear=min(np.linalg.norm(np.array([xx,yy])-p) for p in z)
    candidates.append((radius+100*overlap+.035/max(clear,.01),xx,yy))
  _,xx,yy=min(candidates);occupied.append((xx,yy));ax.annotate(LETTERS[j],xy=(x,y),xytext=(xx,yy),ha='center',va='center',fontsize=8.3,color=FC[j],weight='bold',bbox={'fc':'white','ec':'none','pad':.3,'alpha':.9},arrowprops={'arrowstyle':'-','lw':.45,'color':FC[j]},zorder=8)
