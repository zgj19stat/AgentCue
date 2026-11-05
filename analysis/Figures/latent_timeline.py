"""Render the final Pro timeline from included saved observations and latent fits.
The common panel links publication growth to observed cooperation snapshots.
No model calls, database reads, experiment execution or refitting.
"""
import argparse, bisect
from pathlib import Path as FilePath
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle, FancyArrowPatch, ConnectionPatch, Polygon
from matplotlib.collections import LineCollection
from matplotlib.path import Path
from matplotlib.path import Path as MplPath
from matplotlib.colors import LinearSegmentedColormap
from _plot_style import O,ld,labels,TYPES,FC,FM,LETTERS,INK,GRAY
OUT=O
DATA=ld('common_accumulation.json')['checkpoints']
PURPLE='#62468a'
ANGLES=np.linspace(0,2*np.pi,32,endpoint=False)+np.pi/2
XY=np.c_[np.cos(ANGLES),np.sin(ANGLES)]
LAYOUT={}

def graph(fig, bounds, k, label=True):
    ax = fig.add_axes(bounds)
    A = np.array(DATA[k]['A'])
    pairs = [(i,j) for i in range(32) for j in range(i+1,32) if A[i,j] > 0]
    # The same fixed positions and edge opacity apply to every observed snapshot.
    ax.add_collection(LineCollection([XY[[i,j]] for i,j in pairs],
        linewidths=[.32+.10*min(A[i,j],3) for i,j in pairs],
        colors=PURPLE, alpha=.26, zorder=1))
    active = np.array(DATA[k]['B']).sum(1)>0
    ax.scatter(*XY.T, s=4.0, c=[PURPLE if a else '#e1e5e9' for a in active],
               linewidths=0, zorder=2)
    ax.set(xlim=(-1.1,1.1), ylim=(-1.1,1.1), aspect='equal')
    ax.axis('off')
    if label:
        ax.text(.5,1.12,str(k),transform=ax.transAxes,ha='center',va='bottom',
                fontsize=7.6,color=INK)
    return ax

def curve(fig, bounds, ymax=210):
    ax = fig.add_axes(bounds)
    ks = [r['completed_sessions'] for r in DATA]
    counts = [r['published_works'] for r in DATA]
    ax.fill_between(ks,counts,step='post',color=PURPLE,alpha=.08)
    ax.step(ks,counts,where='post',color=PURPLE,lw=1.45,zorder=3)
    ax.scatter([16,32,64],[DATA[k]['published_works'] for k in (16,32,64)],
               s=15,color=PURPLE,zorder=4)
    ax.set(xlim=(0,68),ylim=(0,ymax),xticks=[0,32,64],yticks=[0,100,200])
    ax.set_xlabel('Valid sessions',fontsize=8.3,labelpad=3)
    ax.set_ylabel('Published works',fontsize=8.3,labelpad=3)
    ax.tick_params(labelsize=7.1,length=2,pad=2)
    ax.grid(axis='y',color='#e9edf0',lw=.6)
    ax.spines['left'].set_bounds(0,200)
    ax.set_axisbelow(True)
    ax.annotate('187',xy=(64,187),xytext=(-2,6),textcoords='offset points',
                ha='right',color=PURPLE,fontweight='bold',fontsize=8.5)
    return ax

def draw_common(fig, bounds):
    # The first column now uses the free space left by the relocated c64 arrow.
    # This is a detail of sessions 0--64, with no new fit or estimated quantities.
    cb = [.085, .549, .174, .195]
    ax = curve(fig, cb, ymax=355)
    ax.set_xlabel('')
    ax.set_xticks([0,16,32,64])
    ax.tick_params(axis='x',labelsize=7.8)
    ax.set_ylabel('Published works',fontsize=9.0,labelpad=3)
    diameter = .052
    gh = diameter*fig.get_figwidth()/fig.get_figheight()
    for k,px,py in [(16,13,205),(32,36,245),(64,59,282)]:
        center = fig.transFigure.inverted().transform(ax.transData.transform((px,py)))
        g = graph(fig,[center[0]-diameter/2,center[1]-gh/2,diameter,gh],k)
        fig.add_artist(ConnectionPatch(xyA=(k,DATA[k]['published_works']),
            coordsA=ax.transData,xyB=(.5,0),coordsB=g.transAxes,
            color=PURPLE,alpha=.42,lw=.6,linestyle=(0,(2,2)),zorder=1))
    # A light zoom band joins the detail directly to the corresponding rail segment.
    xmin,xmax,rail=.085,.956,.482
    end=xmin+(xmax-xmin)*64/256
    detail_end=cb[0]+cb[2]*64/68
    vertices=[(xmin,rail+.004),(end,rail+.004),(detail_end,cb[1]),(cb[0],cb[1])]
    fig.add_artist(Polygon(vertices,closed=True,transform=fig.transFigure,
        facecolor=PURPLE,edgecolor='none',alpha=.055,zorder=-10))
    for lo,hi in [(vertices[0],vertices[3]),(vertices[1],vertices[2])]:
        fig.add_artist(Line2D([lo[0],hi[0]],[lo[1],hi[1]],transform=fig.transFigure,
            color=PURPLE,alpha=.24,lw=.6,linestyle=(0,(2,2)),zorder=-9))
    LAYOUT.update(detail_bounds=cb,common_axis_segment=[0,64],zoom_vertices=vertices,
                  title_removed=True,graph_checkpoints=[16,32,64])

def save(fig):
    arrows=[a for a in fig.artists if type(a) is FancyArrowPatch]
    assert len(arrows)==7
    old=arrows[0]
    color=old.get_edgecolor()
    old.remove()
    # The c64 arrow alone leaves its scatter panel on the right. It stays inside
    # the first gutter and reaches c64 below the detail, clear of the c96 arrow.
    dest=.085+(.956-.085)*64/256
    verts=[(.240,.815),(.269,.815),(.269,.798),(.269,.550),
           (.269,.520),(dest,.516),(dest,.490)]
    codes=[MplPath.MOVETO,MplPath.LINETO,MplPath.CURVE3,MplPath.CURVE3,
           MplPath.CURVE4,MplPath.CURVE4,MplPath.CURVE4]
    fig.add_artist(FancyArrowPatch(path=MplPath(verts,codes),transform=fig.transFigure,
        arrowstyle='-|>',mutation_scale=8,lw=.9,color=color))
    LAYOUT['t1_arrow_vertices']=verts
    LAYOUT['other_six_arrows_unchanged']=True
    fig.savefig(OUT/'latent_timeline.pdf',bbox_inches='tight',pad_inches=.08)
    plt.close(fig)

def figure2():
 ss=ld('latent_snapshots.json');ref=np.vstack([ss[-1]['model']['Z'],ss[-1]['model']['W']]);zs=[];errs=[]
 for s in ss:
  m=s['model'];assert m['worker_ids']==list(range(1,33));z=np.vstack([m['Z'],m['W']]);u,_,vt=np.linalg.svd(z.T@ref);zz=z@u@vt;zs.append(zz);errs.append(float(abs(z@z.T-zz@zz.T).max()))
 fig=plt.figure(figsize=(11.7,12.4))
 handles=[Line2D([0],[0],marker='o',linestyle='',color=GRAY,markersize=3.5)]+[Line2D([0],[0],marker=FM[j],linestyle='',color=FC[j],markersize=5) for j in range(4)]
 fig.legend(handles,['Workers']+[f'{t} ({l})' for t,l in zip(TYPES,LETTERS)],ncol=5,loc='upper center',bbox_to_anchor=(.52,1.070),frameon=False,fontsize=10.6,columnspacing=2.3,handletextpad=.45)
 ts=[tuple(.82*v for v in plt.colormaps['viridis'](.09+.80*i/6)[:3]) for i in range(7)]
 # Column 1: c64 and accumulation. Columns 2-4: 96/128, 160/192, 224/256.
 lefts=[.085,.32,.555,.79];width=.155;height=width*11.7/12.4
 panel_positions=[]
 for i,(s,z) in enumerate(zip(ss,zs)):
  col,row=(0,0) if i==0 else (1+(i-1)//2,(i-1)%2);left=lefts[col];bottom=.790 if row==0 else .540
  ax=fig.add_axes([left,bottom,width,height]);panel_positions.append((left,bottom,width,height))
  ax.set_xlim(-1.4,1.4);ax.set_ylim(-1.4,1.4);ax.set_aspect('equal');ax.set_xticks([-1,0,1]);ax.set_yticks([-1,0,1]);ax.tick_params(labelsize=7.5,length=2.5,pad=2)
  ax.scatter(z[:32,0],z[:32,1],s=11,facecolors='#a4adb5',edgecolors='white',linewidths=.25,alpha=.90,zorder=3)
  for j in range(4):ax.scatter(*z[32+j],s=39,marker=FM[j],color=FC[j],linewidths=1.1 if j==3 else .4,edgecolors=None if j==3 else 'white',zorder=6)
  labels(ax,z[32:]);ax.grid(color='#e9edf0',lw=.6);ax.set_axisbelow(True)
  for spine in ax.spines.values():spine.set_visible(True);spine.set_color(ts[i]);spine.set_alpha(.68);spine.set_linewidth(.85)
  ax.set_title(f'$t_{i+1}$  ·  {s["checkpoint"]}',loc='left',size=10.3,pad=7,color=ts[i],weight='bold')
  # Full-scale overview sits above the main panel, so it hides no workers.
  iw=.064;ih=iw*11.7/12.4
  ia=fig.add_axes([left+width-iw+.017,bottom+height+.012,iw,ih]);ia.scatter(z[:32,0],z[:32,1],s=3.6,color=GRAY)
  for j in range(4):ia.scatter(*z[32+j],s=9,marker=FM[j],color=FC[j],linewidths=.6,zorder=5)
  ia.add_patch(Rectangle((-1.4,-1.4),2.8,2.8,fill=False,edgecolor='#5f6d79',lw=.65));ia.set_xlim(-4,4);ia.set_ylim(-4,4);ia.set_xticks([-4,4]);ia.set_yticks([-4,4]);ia.tick_params(labelsize=5.5,length=1.5,pad=1);ia.set_aspect('equal');ia.axhline(0,color='#e9edf0',lw=.4);ia.axvline(0,color='#e9edf0',lw=.4)
  for sp in ia.spines.values():sp.set_visible(True);sp.set_color('#b5bec6');sp.set_linewidth(.5)
 draw_common(fig,(lefts[0],.540,width,height))
 # A single continuous time rail, aligned with the worker lanes.
 xmin,xmax=.085,.956;rail=.482;xf=lambda c:xmin+(xmax-xmin)*c/256
 cmap=LinearSegmentedColormap.from_list('checkpoint_time',[(0,ts[0]),(.25,ts[0])]+[(k/256,ts[i]) for i,k in enumerate(range(96,257,32),1)])
 ra=fig.add_axes([xmin,rail-.003,xmax-xmin,.004]);ra.imshow(np.linspace(0,1,1024)[None,:],aspect='auto',cmap=cmap,extent=(0,256,0,1));ra.set_axis_off()
 for i,(s,pos) in enumerate(zip(ss,panel_positions)):
  left,bottom,w,h=pos;dest=xf(s['checkpoint']);row=0 if i==0 else (i-1)%2
  if row==0:
   # Top panels use the left gutter, clear of lower axes and their ticks.
   gutter=left-.040;start=(left,bottom+.025)
   verts=[start,(gutter,bottom+.025),(gutter,bottom+.005),(gutter,rail+.070),(gutter,rail+.030),(dest,rail+.040),(dest,rail+.008)]
   codes=[Path.MOVETO,Path.LINETO,Path.CURVE3,Path.CURVE3,Path.CURVE4,Path.CURVE4,Path.CURVE4]
  else:
   start=(left+w,bottom+.010);gutter=left+w+.018
   verts=[start,(gutter,bottom+.010),(gutter,rail+.050),(dest,rail+.030),(dest,rail+.008)];codes=[Path.MOVETO,Path.LINETO,Path.CURVE4,Path.CURVE4,Path.CURVE4]
  path=Path(verts,codes);arrow=FancyArrowPatch(path=path,transform=fig.transFigure,arrowstyle='-|>',mutation_scale=8,lw=.9,color=ts[i]);fig.add_artist(arrow)
  fig.add_artist(Line2D([dest],[rail-.001],marker='o',markersize=4.5,color=ts[i],markeredgecolor='white',markeredgewidth=.5,transform=fig.transFigure))
  fig.text(dest,rail-.014,f'$t_{i+1}$',ha='center',va='top',size=9,color=ts[i]);fig.text(dest,rail-.032,str(s['checkpoint']),ha='center',va='top',size=8.5,color=INK)
 fig.text(xmin,rail-.032,'0',ha='center',va='top',size=8.5);fig.text((xmin+xmax)/2,rail-.057,'Valid sessions',ha='center',size=10.5)
 # Accepted task types only. Empty turns remain in the horizontal coordinate.
 ax=fig.add_axes([xmin,.055,xmax-xmin,.332]);tl=ld('timeline.json')
 common=sorted(x['closed'] for x in tl if int(x['call'][1:])<=64);branch=sorted(x['closed'] for x in tl if int(x['call'][1:])>64);rendered=[]
 for r in tl:
  common_turn=int(r['call'][1:])<=64;ends=common if common_turn else branch;off=0 if common_turn else 64
  start=off+bisect.bisect_left(ends,r['opened']);end=off+bisect.bisect_right(ends,r['closed']);types=[t for t in TYPES if t in r['types']]
  if not types:continue
  height=.66/len(types)
  for j,t in enumerate(types):ax.add_patch(Rectangle((start,r['worker']-.33+j*height),end-start,height,facecolor=FC[TYPES.index(t)],edgecolor='none'))
  # Thin white edge separates adjacent sessions without adding a no-delivery class.
  ax.plot([start,start],[r['worker']-.33,r['worker']+.33],color='white',lw=.55)
  rendered.append({'call':r['call'],'start':start,'end':end,'worker':r['worker'],'types':types})
 for k in range(0,257,32):ax.axvline(k,color='#d9dfe4',lw=.5,zorder=0)
 for i,k in enumerate(range(64,257,32)):ax.axvline(k,color=ts[i],ls=(0,(2.5,3)),alpha=.40,lw=.6,zorder=1)
 ax.set_xlim(0,256);ax.set_ylim(32.65,.35);ax.set_yticks(range(1,33),[f'W{k}' for k in range(1,33)]);ax.tick_params(axis='y',length=0,pad=7,labelsize=7.8);ax.set_xticks([])
 for sp in ax.spines.values():sp.set_visible(False)
 ax.text(32,-.55,'Warm-up',ha='center',va='bottom',fontsize=9.8,color='#637380');ax.text(160,-.55,'Pro',ha='center',va='bottom',fontsize=10.2,color=INK)
 save(fig)
 return {'checkpoints':[s['checkpoint'] for s in ss],'display':'fixed central window [-1.4,1.4], full overview [-4,4]','max_inner_product_error':max(errs),'turn_count':len(tl),'turns_with_accepted_delivery':len(rendered),'turns_left_blank':len(tl)-len(rendered),'rendered_intervals':rendered,'coordinate_note':'Endpoint rank among completed sessions, separately within common and branch. Stripes indicate accepted function presence, not duration allocated to each function.'}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=FilePath,default=O)
    OUT=parser.parse_args().output_dir
    OUT.mkdir(parents=True,exist_ok=True)
    figure2()
    print(OUT/'latent_timeline.pdf')
