"""Render the final answer-progress figure from included saved numerical inputs.
No model calls, database reads, experiment execution or refitting.
"""
import argparse, json
from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Rectangle, FancyArrowPatch
from _plot_style import O, ld, ARMS, COL, NAMES, MARK, LS
OUT=O

def save(fig,name):
    fig.savefig(OUT/(name+'.pdf'),bbox_inches='tight',pad_inches=.08)
    plt.close(fig)

def figure1():
 domains=ld('domains.json');curves=ld('curves.json')
 fig=plt.figure(figsize=(11.7,7.5))
 ax=fig.add_axes([.19,.51,.30,.37]);bx=fig.add_axes([.62,.51,.345,.37])
 fig.legend([Line2D([0],[0],color=COL[a],marker=MARK[a],ls=LS[a],lw=1.8,ms=5) for a in ARMS],
 [NAMES[a] for a in ARMS],loc='upper center',bbox_to_anchor=(.60,.998),ncol=3,frameon=False,fontsize=11.4,handlelength=2.0,columnspacing=2.0)
 fig.text(.035,.917,'(a) Final accuracy by domain',weight='bold',size=14)
 fig.text(.565,.917,'(b) Accuracy over sessions',weight='bold',size=14)
 doms=['Academic','Financial','Governmental','Legal','Multi-news']
 for j,a in enumerate(ARMS):
  vals=[[d['correct']/d['n']*100 for d in domains if d['arm']==a and d['domain']==dom] for dom in doms]
  ax.errorbar([np.mean(v) for v in vals],np.arange(5)+(j-1)*.21,xerr=[np.std(v,ddof=1) for v in vals],
   color=COL[a],marker=MARK[a],ls='none',ms=5.1,capsize=3,elinewidth=1.25,capthick=1.15,zorder=4)
 ax.set_yticks(range(5),[f"{d} ({next(x['n'] for x in domains if x['domain']==d)})" for d in doms]);ax.tick_params(axis='y',length=0,pad=10,labelsize=11)
 ax.set_ylim(4.6,-.6);ax.set_xlim(0,100);ax.set_xticks([0,25,50,75,100]);ax.set_xlabel('Final accuracy (%)',labelpad=8)
 ax.spines['left'].set_visible(False);ax.grid(axis='x',color='#e7ebee',lw=.7);ax.set_axisbelow(True)
 xx=np.arange(64,257,32);stats={}
 for a in ARMS:
  v=np.array([[d['correct']*.8 for d in curves if d['arm']==a and d['checkpoint']==k] for k in xx]);mu=v.mean(1);sd=v.std(1,ddof=1);stats[a]=(mu,sd)
  bx.plot(xx[2:],mu[2:],marker=MARK[a],ms=5,lw=2,color=COL[a],ls=LS[a],zorder=4)
  bx.fill_between(xx[2:],mu[2:]-sd[2:],mu[2:]+sd[2:],color=COL[a],alpha=.10,lw=0)
 bx.set_xlim(125,260);bx.set_ylim(52,62);bx.set_xticks(xx[2:]);bx.set_yticks([52,54,56,58,60,62]);bx.set_ylabel('Answer accuracy (%)',labelpad=7);bx.set_xlabel('Valid sessions',labelpad=8);bx.grid(axis='y',color='#e7ebee',lw=.7)
 # Overview retains all seven observations and includes zero; main panel shows late progress.
 ov=bx.inset_axes([.58,.045,.38,.34]);ov.set_facecolor('white')
 for a,(mu,sd) in stats.items():ov.plot(xx,mu,color=COL[a],ls=LS[a],lw=1.0)
 ov.set_xlim(60,260);ov.set_ylim(0,65);ov.set_xticks([64,256]);ov.set_yticks([0,60]);ov.tick_params(labelsize=7,length=2,pad=1);ov.set_title('Full trajectory',fontsize=8,pad=2)
 ov.add_patch(Rectangle((128,52),128,10,facecolor='#bac3cc',alpha=.18,edgecolor='#677888',linewidth=.6))
 # Compact numerical case. Values and choices come from actual tool receipts.
 fig.text(.035,.398,'(c) A recorded collaborator choice',weight='bold',size=14)
 cx=fig.add_axes([.17,.105,.28,.215]);cx.set_title("W25's candidates for review",fontsize=11.5,pad=13)
 e=ld('summary_selection_case.json');vals=e['values']
 rv={x['worker']:x['fitted_mean_count'] for x in vals if x['kind']=='B' and x.get('function')=='MultiDoc/review'}
 assert abs(rv[29]-.6531929219)<1e-8 and abs(rv[30]-1.4842033907)<1e-8
 cx.barh([1,0],[rv[29],rv[30]],height=.46,color=[COL['pro'],'#bac4cb'])
 for y,w in [(1,29),(0,30)]:cx.text(rv[w]+.035,y,f'{rv[w]:.3f}',va='center',fontsize=11)
 cx.set_yticks([1,0],['W29  ·  available','W30  ·  occupied']);cx.tick_params(axis='y',length=0,pad=8,labelsize=10.7)
 cx.set_xlim(0,1.88);cx.set_ylim(-.65,1.65);cx.set_xticks([0,.5,1,1.5]);cx.set_xlabel('Fitted participation mean in review',fontsize=10.5,labelpad=8);cx.spines['left'].set_visible(False);cx.grid(axis='x',color='#edf0f2',lw=.6);cx.set_axisbelow(True)
 # Three simple node cards: actual named invitation and its two deliveries.
 fx=fig.add_axes([.48,.08,.49,.265]);fx.set_xlim(0,1);fx.set_ylim(0,1);fx.axis('off')
 fx.add_patch(Rectangle((.10,.28),.31,.52,facecolor='white',edgecolor='#a8b2bb',lw=1))
 fx.text(.255,.64,'Invite W29',ha='center',va='center',size=13,weight='bold',color=COL['pro']);fx.text(.255,.43,'2 answers to review',ha='center',size=10.5)
 for y,label,color in [(.63,'PASS',COL['base']),(.23,'UNRESOLVED','#6e7781')]:
  fx.add_patch(Rectangle((.60,y-.10),.38,.25,facecolor='white',edgecolor='#a8b2bb',lw=1));fx.text(.79,y+.025,label,ha='center',va='center',size=11,weight='bold',color=color)
 for start,end in [((.00,.54),(.08,.54)),((.43,.54),(.58,.655)),((.43,.54),(.58,.255))]:fx.add_patch(FancyArrowPatch(start,end,arrowstyle='-|>',mutation_scale=12,color='#71808c',lw=1.2))
 save(fig,'answer_progress')
 return {a:{'mean':stats[a][0].tolist(),'sample_sd':stats[a][1].tolist()} for a in ARMS}

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir',type=Path,default=O)
    OUT=parser.parse_args().output_dir
    OUT.mkdir(parents=True,exist_ok=True)
    figure1()
    print(OUT/'answer_progress.pdf')
