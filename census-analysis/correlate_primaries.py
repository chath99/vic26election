#!/usr/bin/env python3
"""
Correlation charts: 2021 Census characteristics by booth catchment v. 2026 primary vote for the Greens, Labor, Liberal
and One Nation, at election-day booths.

Inputs:
  DATA_DIR/vic2026_booth_results_long.csv    ABC booth results (abc-scraper/vic2026_booth_scraper.py)
  DATA_DIR/booth_demographics_2021.csv       booths x Census 2021 (written there by build_encrypted_dashboard.py, Step 10)
  census-analysis/data/census_variables.csv  the variable list (labels and units)
  vec-preferences/data/vic2026_dop_counts.csv which parties ran in each district (a party is left out where it didn't run)

Writes to --out (default census-analysis/output/, git-ignored because it holds election results):
  1_heatmap.png               Pearson r for every variable x party: across all booths, and within districts
                              (district averages removed, which strips out candidate and incumbency effects)
  2_profiles.png              each party's primary vote across fifths of six key variables (weighted by formal votes)
  3_scatter.png               each party's two strongest relationships, booth by booth, with binned averages
  correlations.csv            statewide Pearson, within-district Pearson and statewide Spearman for every pair
  booth_demog_primaries.csv   the joined booth table used for all of the above

Needs pandas, numpy, matplotlib and scipy (pip install matplotlib scipy; the dashboard build doesn't need them).

Usage:
  python3 census-analysis/correlate_primaries.py DATA_DIR [--demog PATH] [--out DIR]
"""
import argparse, os
import pandas as pd, numpy as np, matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from scipy import stats

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('data_dir', help='scrape folder holding vic2026_booth_results_long.csv (and booth_demographics_2021.csv)')
ap.add_argument('--demog', help='booth demographics CSV (default: DATA_DIR/booth_demographics_2021.csv)')
ap.add_argument('--out', default=os.path.join(HERE, 'output'), help='output folder (default: census-analysis/output)')
a = ap.parse_args()
O = a.out.rstrip('/') + '/'
os.makedirs(O, exist_ok=True)
dem = pd.read_csv(a.demog or os.path.join(a.data_dir, 'booth_demographics_2021.csv'))
res = pd.read_csv(os.path.join(a.data_dir, 'vic2026_booth_results_long.csv'))
var = pd.read_csv(os.path.join(HERE, 'data', 'census_variables.csv'))
counts = pd.read_csv(os.path.join(REPO, 'vec-preferences', 'data', 'vic2026_dop_counts.csv'))
ran=counts[counts.row_type=='first_preferences'].groupby('electorate_code').party_code.apply(set)
PARTIES=['GRN','ALP','LIB','ONP']; NAMES={'GRN':'Greens','ALP':'Labor','LIB':'Liberal','ONP':'One Nation'}
COL={'GRN':'#10C25B','ALP':'#E13940','LIB':'#1C4F9C','ONP':'#FA8814'}
INK, INK2, GRID = '#191919', '#666666', '#e6e6e6'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.edgecolor':'#bbbbbb','axes.labelcolor':INK2,
                     'xtick.color':INK2,'ytick.color':INK2,'axes.spines.top':False,'axes.spines.right':False})
VARS=list(var.variable); LAB=dict(zip(var.variable,var.label)); UNIT=dict(zip(var.variable,var.unit))
LAB={k:v.replace(' (approx.)','') for k,v in LAB.items()}
df=dem[['electorate_code','electorate','booth_id','booth','persons']+VARS].copy()
for p in PARTIES:
    sh=res[res.party==p][['electorate_code','booth_id','pct']].rename(columns={'pct':p})
    df=df.merge(sh,on=['electorate_code','booth_id'],how='left')
    df.loc[~df.electorate_code.map(lambda e:p in ran.get(e,set())),p]=np.nan   # party didn't run there
tot=res.drop_duplicates(['electorate_code','booth_id'])[['electorate_code','booth_id','booth_total_votes']]
df=df.merge(tot,on=['electorate_code','booth_id'])
for v in VARS:
    if UNIT[v]=='%': df[v]=df[v]*100
df.to_csv(O+'booth_demog_primaries.csv',index=False)

def corr(within):
    out=pd.DataFrame(index=VARS,columns=PARTIES,dtype=float); n={}
    for p in PARTIES:
        d=df[[p,'electorate_code']+VARS].dropna(subset=[p]); n[p]=len(d)
        if within:
            d=d.copy(); g=d.groupby('electorate_code')
            for c in [p]+VARS: d[c]=d[c]-g[c].transform('mean')
        for v in VARS:
            x=d[[v,p]].dropna(); out.loc[v,p]=stats.pearsonr(x[v],x[p])[0]
    return out,n
R,N=corr(False); RW,_=corr(True)
RS=pd.DataFrame({p:[stats.spearmanr(*df[[v,p]].dropna().T.values)[0] for v in VARS] for p in PARTIES},index=VARS)
pd.concat({'statewide_pearson':R,'within_district_pearson':RW,'statewide_spearman':RS},axis=1).round(3).to_csv(O+'correlations.csv')
print('n booths',N); print(R.round(2)); print(RW.round(2))

# ---- 1. heatmap: statewide and within-district -----------------------------------------------------------------
order=R.sort_values('GRN').index[::-1]
cmap=LinearSegmentedColormap.from_list('div',['#5b3cc4','#a897ea','#efefef','#d9a35f','#8a4f0d'])
fig,axs=plt.subplots(1,2,figsize=(12,9.2),gridspec_kw={'wspace':0.08})
for ax,M,t in zip(axs,[R,RW],['Across all booths','Within districts (district averages removed)']):
    m=M.loc[order,PARTIES].values
    ax.imshow(m,cmap=cmap,vmin=-0.9,vmax=0.9,aspect='auto')
    for i in range(m.shape[0]):
        for j in range(m.shape[1]):
            ax.text(j,i,f'{m[i,j]:+.2f}',ha='center',va='center',fontsize=9,color='white' if abs(m[i,j])>0.6 else INK)
    ax.set_xticks(range(4)); ax.set_xticklabels([NAMES[p] for p in PARTIES],fontsize=10,color=INK); ax.xaxis.tick_top()
    ax.set_yticks(range(len(order))); ax.set_yticklabels([LAB[v] for v in order] if ax is axs[0] else [],color=INK)
    ax.set_xticks(np.arange(-.5,4),minor=True); ax.set_yticks(np.arange(-.5,len(order)),minor=True)
    ax.grid(which='minor',color='white',linewidth=2); ax.tick_params(which='both',length=0)
    for s in ax.spines.values(): s.set_visible(False)
    ax.set_title(t,fontsize=11,color=INK,pad=28,loc='left')
fig.suptitle('Correlation between 2021 Census characteristics and 2026 primary vote, by booth catchment',x=0.01,ha='left',fontsize=14,color=INK,weight='bold',y=0.995)
fig.text(0.01,0.955,'Pearson r. Brown: the party does better where there is more of this; violet: worse. Election-day booths only; '
         f'n = {N["GRN"]:,} booths (Liberal {N["LIB"]:,}: did not run in Nationals seats).',fontsize=9.5,color=INK2)
cax=fig.add_axes([0.93,0.3,0.012,0.4]); cb=fig.colorbar(plt.cm.ScalarMappable(cmap=cmap,norm=plt.Normalize(-0.9,0.9)),cax=cax)
cb.outline.set_visible(False); cb.ax.tick_params(colors=INK2,labelsize=8.5); cb.set_label('r',color=INK2)
fig.savefig(O+'1_heatmap.png',dpi=200,bbox_inches='tight',facecolor='white'); plt.close(fig)

# ---- 2. profiles: vote-weighted primary by quintile of key variables -------------------------------------------
KEY=['pct_bachelor_plus','pct_blue_collar','pct_born_overseas','median_age','pct_renting','pct_no_religion']
fig,axs=plt.subplots(2,3,figsize=(13,8.2),sharey=True,gridspec_kw={'hspace':0.5,'wspace':0.12})
MK={'GRN':'o','ALP':'s','LIB':'D','ONP':'^'}
for ax,v in zip(axs.flat,KEY):
    d=df.dropna(subset=[v]).copy(); d['q']=pd.qcut(d[v],5,labels=False)
    edges=d.groupby('q')[v].agg(['min','max'])
    ends=[]
    for p in PARTIES:
        e=d.dropna(subset=[p]); y=e.groupby('q').apply(lambda g:(g[p]*g.booth_total_votes).sum()/g.booth_total_votes.sum())
        ax.plot(y.index,y.values,color=COL[p],lw=2,marker=MK[p],ms=6,mec='white',mew=1.2,zorder=3); ends.append((y.values[-1],p))
    # direct labels at the right end, nudged apart
    ends.sort(); last=-99
    for val,p in ends:
        yl=max(val,last+2.6); last=yl
        ax.text(4.18,yl,NAMES[p],color=INK,fontsize=8.5,va='center')
        ax.plot([4.02,4.14],[val,yl],color=COL[p],lw=1)
    fmt=(lambda x:f'{x:.0f}%') if UNIT[v]=='%' else (lambda x:f'{x:.0f}')
    ax.set_xticks(range(5)); ax.set_xticklabels([f'{fmt(a)}–\n{fmt(b)}' for a,b in edges.values],fontsize=8)
    ax.set_xlim(-0.3,5.0); ax.set_title(LAB[v]+(' (years)' if v=='median_age' else ''),fontsize=11,color=INK,loc='left')
    ax.grid(axis='y',color=GRID,lw=0.8); ax.set_axisbelow(True); ax.tick_params(length=0)
    ax.set_xlabel('Booth catchments in fifths, lowest to highest',fontsize=8.5)
for ax in axs[:,0]: ax.set_ylabel('Primary vote (%)')
fig.suptitle('Primary vote by fifths of each characteristic',x=0.01,ha='left',fontsize=14,color=INK,weight='bold',y=1.0)
fig.text(0.01,0.955,'Each point: the primary vote across the ~308 booth catchments in that fifth (weighted by formal votes). '
         'Election-day booths, 2026; Census 2021.',fontsize=9.5,color=INK2)
fig.savefig(O+'2_profiles.png',dpi=200,bbox_inches='tight',facecolor='white'); plt.close(fig)

# ---- 3. scatter: each party's two strongest variables (statewide) ----------------------------------------------
fig,axs=plt.subplots(2,4,figsize=(15,7.8),gridspec_kw={'hspace':0.45,'wspace':0.25})
for j,p in enumerate(PARTIES):
    top=R[p].abs().sort_values(ascending=False).index[:2]
    for i,v in enumerate(top):
        ax=axs[i,j]; d=df[[v,p]].dropna()
        ax.scatter(d[v],d[p],s=7,color=COL[p],alpha=0.35,linewidths=0)
        bins=pd.qcut(d[v],20,duplicates='drop'); g=d.groupby(bins,observed=True).agg(x=(v,'mean'),y=(p,'mean')); ax.plot(g.x,g.y,color=INK,lw=1.8)
        ax.text(0.03,0.95,f'r = {R.loc[v,p]:+.2f}',transform=ax.transAxes,fontsize=9.5,color=INK,va='top',weight='bold')
        ax.set_xlabel(LAB[v]+(' (%)' if UNIT[v]=='%' else f' ({UNIT[v]})'),fontsize=9); ax.grid(color=GRID,lw=0.7); ax.set_axisbelow(True)
        ax.tick_params(length=0,labelsize=8.5)
        if i==0: ax.set_title(NAMES[p]+' primary (%)',fontsize=11.5,color=INK,loc='left',weight='bold')
fig.suptitle("Each party's two strongest relationships",x=0.01,ha='left',fontsize=14,color=INK,weight='bold',y=1.0)
fig.text(0.01,0.955,'One dot per election-day booth catchment; black line is the average of each twentieth of booths along the x-axis.',fontsize=9.5,color=INK2)
fig.savefig(O+'3_scatter.png',dpi=200,bbox_inches='tight',facecolor='white'); plt.close(fig)
print(f'Wrote charts and tables to {O}')
