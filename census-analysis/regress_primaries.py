#!/usr/bin/env python3
"""
Within-district regression of 2026 booth primary vote on 2021 Census characteristics of the booth catchment, with
robustness checks.

Model (one per party group: Greens, Labor, Coalition = Liberal + Nationals, One Nation, Others):

    share(party, booth) = district effect + beta x demographics + error

  - election-day booths with at least 200 formal votes (as in booth_demographics_2021.csv), weighted by formal votes
  - 7 predictors, each standardised across booths (beta = percentage points per standard deviation):
      bachelor degree or higher, log median household income, aged 65+, language other than English at home,
      renting, no religion, unemployed (share of the labour force)
  - district fixed effects (absorb candidates, incumbency and who stood); standard errors clustered by district

Missing shares: the ABC lists each booth's top five candidates and folds the rest into "Others". A party that ran in
the district (VEC first preferences) but isn't listed at a booth polled less than the smallest listed candidate, and
less than "Others". The main model sets it to half of that bound; checks use 0 and the full bound.

Robustness checks (see the report for how each is read):
  overlap (VIFs, swapped predictors, dropping unemployment), squared terms, fractional multinomial logit, Moran's I on
  residuals and Conley spatial standard errors, drop-one-district and metro v. regional, out-of-sample prediction by
  district, unweighted, 400-vote cutoff, dropping growth-area districts, and the missing-share bounds.

Inputs:
  DATA_DIR/vic2026_booth_results_long.csv    ABC booth results (abc-scraper/vic2026_booth_scraper.py)
  DATA_DIR/booth_demographics_2021.csv       booths x Census 2021 (build_encrypted_dashboard.py, Step 10)
  vec-preferences/data/vic2026_dop_counts.csv which parties ran in each district
  census-analysis/data/mb_2021_vic.csv       mesh block points with SA1 codes (metro v. regional)

Writes to --out (default census-analysis/output/regression/, git-ignored because it holds election results):
  coefficients_main.csv, robustness_specs.csv, robustness_summary.csv, drop_one_district.csv, vif.csv,
  morans_i.csv, conley_se.csv, prediction_cv.csv, results.json and charts 1-6 (PNG).

Needs pandas, numpy, scipy, statsmodels and matplotlib.

Usage:
  python3 census-analysis/regress_primaries.py DATA_DIR [--out DIR] [--boot N]
"""
import argparse, json, os
import numpy as np, pandas as pd, matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from scipy.optimize import minimize
from scipy.spatial import cKDTree
import statsmodels.api as sm
from pyproj import Transformer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument('data_dir')
ap.add_argument('--out', default=os.path.join(HERE, 'output', 'regression'))
ap.add_argument('--boot', type=int, default=200, help='district bootstrap draws for the fractional logit (default 200)')
a = ap.parse_args()
O = a.out.rstrip('/') + '/'
os.makedirs(O, exist_ok=True)
rng = np.random.default_rng(2026)

# ---------------------------------------------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------------------------------------------
dem = pd.read_csv(os.path.join(a.data_dir, 'booth_demographics_2021.csv'))
res = pd.read_csv(os.path.join(a.data_dir, 'vic2026_booth_results_long.csv'))
counts = pd.read_csv(os.path.join(REPO, 'vec-preferences', 'data', 'vic2026_dop_counts.csv'))
ran = counts[counts.row_type == 'first_preferences'].groupby('electorate_code').party_code.apply(set)

K = ['electorate_code', 'booth_id']
res = res.merge(dem[K], on=K)
named = res[res.party != 'Others']
others = res[res.party == 'Others'].set_index(K).pct.rename('others')
bound = pd.concat([named.groupby(K).pct.min().rename('min_named'), others], axis=1)
bound['others'] = bound.others.fillna(0)
bound['ub'] = bound[['min_named', 'others']].min(axis=1)   # most an unlisted candidate can have polled

df = dem.merge(res.drop_duplicates(K)[K + ['booth_total_votes']], on=K).merge(bound[['ub']], left_on=K, right_index=True)
miss_log = {}
for p in ['GRN', 'ALP', 'LIB', 'NAT', 'ONP']:
    sh = res[res.party == p].set_index(K).pct.rename(p)
    df = df.merge(sh, left_on=K, right_index=True, how='left')
    stood = df.electorate_code.map(lambda e: p in ran.get(e, set()))
    m = stood & df[p].isna()
    miss_log[p] = int(m.sum())
    df[p + '_miss'] = m
    df.loc[~stood, p] = 0.0                       # didn't stand: a true zero
P = ['GRN', 'ALP', 'COA', 'ONP', 'OTH']
NAMES = {'GRN': 'Greens', 'ALP': 'Labor', 'COA': 'Coalition', 'ONP': 'One Nation', 'OTH': 'Others'}
COL = {'GRN': '#10C25B', 'ALP': '#E13940', 'COA': '#1C4F9C', 'ONP': '#FA8814', 'OTH': '#8C8C8C'}


def outcomes(d, mode):
    """Party-group shares with unlisted-but-standing parties set to 0 ('low'), half the bound ('mid') or the bound."""
    f = {'low': 0.0, 'mid': 0.5, 'high': 1.0}[mode]
    s = {}
    for p in ['GRN', 'ALP', 'LIB', 'NAT', 'ONP']:
        s[p] = d[p].where(~d[p + '_miss'], f * d.ub)
    y = pd.DataFrame({'GRN': s['GRN'], 'ALP': s['ALP'], 'COA': s['LIB'] + s['NAT'], 'ONP': s['ONP']})
    y['OTH'] = 100 - y.sum(axis=1)
    return y


df['log_income'] = np.log(df.median_hh_income_weekly)
for v in [c for c in df.columns if c.startswith('pct_') and not c.endswith(('_num', '_den'))]:
    df[v] = df[v] * 100
BASE = ['pct_bachelor_plus', 'log_income', 'pct_age_65_plus', 'pct_non_english_home', 'pct_renting',
        'pct_no_religion', 'pct_unemployed']
LAB = {'pct_bachelor_plus': 'Bachelor degree+', 'log_income': 'Household income (log)', 'pct_age_65_plus': 'Aged 65+',
       'pct_non_english_home': 'Non-English at home', 'pct_renting': 'Renting', 'pct_no_religion': 'No religion',
       'pct_unemployed': 'Unemployed', 'pct_blue_collar': 'Blue-collar', 'log_rent': 'Median rent (log)',
       'pct_born_overseas': 'Born overseas'}
df['log_rent'] = np.log(df.median_rent_weekly)
ALLX = BASE + ['pct_blue_collar', 'log_rent', 'pct_born_overseas']
assert df[ALLX].notna().all().all(), df[ALLX].isna().sum()
SD = {v: df[v].std() for v in ALLX}
MEAN = {v: df[v].mean() for v in ALLX}
for v in ALLX:
    df['z_' + v] = (df[v] - MEAN[v]) / SD[v]

# Metro v. regional: SA4 of the mesh block nearest each booth (Greater Melbourne = SA4 206-214); a district is metro
# if most of its booths are
mb = pd.read_csv(os.path.join(HERE, 'data', 'mb_2021_vic.csv'), dtype={'SA1_CODE_2021': str}).dropna(subset=['x'])
tr = Transformer.from_crs('EPSG:4326', 'EPSG:7899', always_xy=True)
df['gx'], df['gy'] = tr.transform(df.lon.values, df.lat.values)
_, idx = cKDTree(mb[['x', 'y']].values).query(df[['gx', 'gy']].values)
df['metro_booth'] = mb.SA1_CODE_2021.str[:3].astype(int).iloc[idx].between(206, 214).values
df['metro'] = df.groupby('electorate_code').metro_booth.transform('mean') > 0.5

# Growth-area districts (2021 Census likely stale by 2026): districts covering the outer-suburban growth fronts of
# Wyndham, Melton, Hume, Whittlesea, Casey and Cardinia, and Armstrong Creek (Geelong). A proxy: no post-2021
# population series was reachable from the build environment.
GROWTH = ['Werribee', 'Point Cook', 'Tarneit', 'Laverton', 'Melton', 'Kororoit', 'Sunbury', 'Greenvale', 'Kalkallo',
          'Yan Yean', 'Cranbourne', 'Pakenham', 'Berwick', 'Narre Warren South', 'South Barwon']
df['growth'] = df.electorate.isin(GROWTH)


# ---------------------------------------------------------------------------------------------------------------
# Estimators
# ---------------------------------------------------------------------------------------------------------------
def demean(M, g, w):
    """Weighted within-group demeaning of the columns of M."""
    M = pd.DataFrame(M)
    wm = (M.mul(w, axis=0)).groupby(g).transform('sum').div(pd.Series(w, index=M.index).groupby(g).transform('sum'), axis=0)
    return M - wm


def fe_ols(d, xs, y, w=None, fe=True):
    """WLS with district fixed effects (by demeaning) and district-clustered SEs. Returns coef, se, fit."""
    w = d.booth_total_votes.values.astype(float) if w is None else w
    X = d[xs]
    if fe:
        Xd, yd = demean(X, d.electorate_code.values, w), demean(y.to_frame(), d.electorate_code.values, w).iloc[:, 0]
    else:
        Xd, yd = sm.add_constant(X), y
    fit = sm.WLS(yd.values, Xd.values, weights=w).fit(cov_type='cluster', cov_kwds={'groups': pd.factorize(d.electorate_code)[0]})
    names = list(Xd.columns)
    return pd.Series(fit.params, names), pd.Series(fit.bse, names), fit, Xd, yd, w


def zcols(xs):
    return ['z_' + v for v in xs]


def run_spec(d, xs, mode='mid', w=None, fe=True, extra=None):
    """Coefficients (pp per SD) for every party; extra columns (e.g. squares) are included but not reported."""
    Y = outcomes(d, mode)
    cols = zcols(xs) + (extra or [])
    out = {}
    for p in P:
        b, s, *_ = fe_ols(d, cols, Y[p], w=w, fe=fe)
        out[p] = (b[zcols(xs)].rename(lambda c: c[2:]), s[zcols(xs)].rename(lambda c: c[2:]))
    return out


# --- Main model ---------------------------------------------------------------------------------------------------
Y = outcomes(df, 'mid')
main, fits = {}, {}
for p in P:
    b, s, fit, Xd, yd, w = fe_ols(df, zcols(BASE), Y[p])
    main[p] = pd.DataFrame({'coef': b.values, 'se': s.values}, index=BASE)
    main[p]['lo'], main[p]['hi'] = main[p].coef - 1.96 * main[p].se, main[p].coef + 1.96 * main[p].se
    main[p]['p'] = fit.pvalues
    fits[p] = (fit, Xd, yd, w)
    main[p]['within_r2'] = 1 - (w * fit.resid ** 2).sum() / (w * yd ** 2).sum()
coef = pd.concat(main, names=['party', 'variable']).reset_index()
coef.to_csv(O + 'coefficients_main.csv', index=False)
sumcheck = sum(main[p].coef for p in P)
print('coefficients sum to zero across parties (max abs):', float(sumcheck.abs().max()))
# within-district SD of each predictor, in SDs (to scale the coefficients to typical within-seat differences)
wsd = {v: float(np.sqrt(np.average(demean(df[['z_' + v]], df.electorate_code.values, df.booth_total_votes.values.astype(float)).iloc[:, 0] ** 2,
                                     weights=df.booth_total_votes))) for v in BASE}

# --- 1. Overlap: VIFs (within-district, weighted) ---------------------------------------------------------------
def vifs(xs):
    w = df.booth_total_votes.values.astype(float)
    Xd = demean(df[zcols(xs)], df.electorate_code.values, w) * np.sqrt(w)[:, None]
    C = np.corrcoef(Xd.values.T)
    return pd.Series(np.diag(np.linalg.inv(C)), xs)
vif = pd.DataFrame({'main': vifs(BASE), 'pooled_no_fe': pd.Series(
    np.diag(np.linalg.inv(np.corrcoef(df[zcols(BASE)].values.T))), BASE)})
vif.to_csv(O + 'vif.csv')
print(vif.round(2))

# --- Specifications -----------------------------------------------------------------------------------------------
def swap(old, new):
    return [new if v == old else v for v in BASE]

SPECS = {}
SPECS['No unemployment'] = run_spec(df, [v for v in BASE if v != 'pct_unemployed'])
SPECS['Blue-collar for education'] = run_spec(df, swap('pct_bachelor_plus', 'pct_blue_collar'))
SPECS['Rent for income'] = run_spec(df, swap('log_income', 'log_rent'))
SPECS['Born overseas for language'] = run_spec(df, swap('pct_non_english_home', 'pct_born_overseas'))
for v in BASE:
    df['sq_' + v] = df['z_' + v] ** 2
SPECS['Squared terms'] = run_spec(df, BASE, extra=['sq_' + v for v in BASE])
sq = []
for p in P:
    b, s_, fit, *_ = fe_ols(df, zcols(BASE) + ['sq_' + v for v in BASE], outcomes(df, 'mid')[p])
    for v in BASE:
        sq.append({'party': p, 'variable': v, 'linear': b['z_' + v], 'squared': b['sq_' + v], 'se_squared': s_['sq_' + v],
                   'p_squared': fit.pvalues[list(b.index).index('sq_' + v)]})
pd.DataFrame(sq).to_csv(O + 'squared_terms.csv', index=False)
SPECS['Unweighted'] = run_spec(df, BASE, w=np.ones(len(df)))
SPECS['400+ votes only'] = run_spec(df[df.booth_total_votes >= 400].reset_index(drop=True), BASE)
SPECS['Drop growth areas'] = run_spec(df[~df.growth].reset_index(drop=True), BASE)
SPECS['Missing shares = 0'] = run_spec(df, BASE, mode='low')
SPECS['Missing shares = max'] = run_spec(df, BASE, mode='high')
SUBGROUPS = {'Metro only': run_spec(df[df.metro].reset_index(drop=True), BASE),
             'Regional only': run_spec(df[~df.metro].reset_index(drop=True), BASE)}
NOFE = run_spec(df, BASE, fe=False)


# --- 3. Fractional multinomial logit (district effects), average marginal effects -------------------------------
def fmnl(d, w):
    """Fractional multinomial logit of the five shares on the z-scored predictors with district effects (Others is
    the base category). Returns average marginal effects in pp per SD, shape (len(BASE), 5)."""
    Yf = outcomes(d, 'mid')[P].values / 100
    Yf = np.clip(Yf, 0, 1); Yf = Yf / Yf.sum(1, keepdims=True)
    X = d[zcols(BASE)].values
    g, _ = pd.factorize(d.electorate_code)
    G, J, Kx = g.max() + 1, len(P) - 1, X.shape[1]
    w = w / w.mean()

    def unpack(th):
        return th[:G * J].reshape(G, J), th[G * J:].reshape(Kx, J)

    def f(th):
        A, B = unpack(th)
        eta = np.column_stack([A[g] + X @ B, np.zeros(len(X))])
        eta -= eta.max(1, keepdims=True)
        lp = eta - np.log(np.exp(eta).sum(1, keepdims=True))
        pr = np.exp(lp)
        ll = -(w[:, None] * Yf * lp).sum()
        r = w[:, None] * (pr - Yf)          # d(-ll)/d eta
        gA = np.zeros((G, J)); np.add.at(gA, g, r[:, :J])
        gB = X.T @ r[:, :J]
        return ll, np.concatenate([gA.ravel(), gB.ravel()])
    th0 = np.zeros(G * J + Kx * J)
    m0 = np.log(np.clip(Yf.mean(0), 1e-6, 1)); th0[:G * J] = np.tile(m0[:J] - m0[J], G)
    r = minimize(f, th0, jac=True, method='L-BFGS-B', options={'maxiter': 5000, 'gtol': 1e-8})
    A, B = unpack(r.x)
    Bf = np.column_stack([B, np.zeros(Kx)])
    eta = np.column_stack([A[g] + X @ B, np.zeros(len(X))])
    pr = np.exp(eta - eta.max(1, keepdims=True)); pr /= pr.sum(1, keepdims=True)
    ame = np.zeros((Kx, len(P)))
    for k in range(Kx):
        dk = pr * (Bf[k][None, :] - (pr * Bf[k][None, :]).sum(1, keepdims=True))
        ame[k] = np.average(dk, axis=0, weights=w) * 100
    return ame, r.success

ame, ok = fmnl(df, df.booth_total_votes.values.astype(float))
print('fractional logit converged:', ok)
codes = df.electorate_code.unique()
boots = []
for bi in range(a.boot):
    pick = rng.choice(codes, len(codes), replace=True)
    d = pd.concat([df[df.electorate_code == c].assign(electorate_code=f'{c}_{i}') for i, c in enumerate(pick)], ignore_index=True)
    boots.append(fmnl(d, d.booth_total_votes.values.astype(float))[0])
boots = np.array(boots)
ame_se = boots.std(0, ddof=1)
SPECS['Fractional logit'] = {p: (pd.Series(ame[:, j], BASE), pd.Series(ame_se[:, j], BASE)) for j, p in enumerate(P)}

# --- 4. Spatial: Moran's I on residuals, Conley SEs ---------------------------------------------------------------
XY = df[['gx', 'gy']].values
tree = cKDTree(XY)
_, nn = tree.query(XY, k=9)
nn = nn[:, 1:]                    # 8 nearest other booths, row-standardised


def moran(e, perms=999):
    e = e - e.mean()
    lag = e[nn].mean(1)
    I = (e * lag).sum() / (e * e).sum()
    sims = np.array([(ep * ep[nn].mean(1)).sum() / (ep * ep).sum() for ep in (rng.permutation(e) for _ in range(perms))])
    return I, (1 + (np.abs(sims) >= abs(I)).sum()) / (perms + 1)


mor = []
for p in P:
    fit, Xd, yd, w = fits[p]
    I0, p0 = moran(yd.values)
    I1, p1 = moran(fit.resid)
    mor.append({'party': p, 'I_within_share': I0, 'p_within_share': p0, 'I_residual': I1, 'p_residual': p1})
mor = pd.DataFrame(mor); mor.to_csv(O + 'morans_i.csv', index=False)
print(mor.round(3))

D = np.sqrt(((XY[:, None, :] - XY[None, :, :]) ** 2).sum(-1)) / 1000   # km
con = []
for cut in [5, 10, 25, 50]:
    Kmat = np.clip(1 - D / cut, 0, None)
    for p in P:
        fit, Xd, yd, w = fits[p]
        Xw = Xd.values * w[:, None]
        bread = np.linalg.inv(Xd.values.T @ Xw)
        s = Xd.values * (w * fit.resid)[:, None]
        V = bread @ (s.T @ Kmat @ s) @ bread
        for k, v in enumerate(BASE):
            con.append({'cutoff_km': cut, 'party': p, 'variable': v, 'coef': fit.params[k], 'se_conley': np.sqrt(V[k, k]),
                        'se_cluster': fit.bse[k]})
con = pd.DataFrame(con); con.to_csv(O + 'conley_se.csv', index=False)
del D, Kmat

# --- 5. Drop one district -----------------------------------------------------------------------------------------
drop = []
for c in codes:
    r = run_spec(df[df.electorate_code != c].reset_index(drop=True), BASE)
    for p in P:
        for v in BASE:
            drop.append({'dropped': c, 'party': p, 'variable': v, 'coef': r[p][0][v]})
drop = pd.DataFrame(drop); drop.to_csv(O + 'drop_one_district.csv', index=False)
drng = drop.groupby(['party', 'variable']).coef.agg(['min', 'max'])
dwho = drop.assign(dev=lambda x: (x.coef - x.apply(lambda r: main[r.party].coef[r.variable], axis=1)).abs()) \
    .sort_values('dev').groupby(['party', 'variable']).tail(1).set_index(['party', 'variable']).dropped

# --- 6. Out-of-sample prediction by district ----------------------------------------------------------------------
def cv(xs, extra=None, reps=5, folds=10):
    """R-squared of held-out booths' within-district deviations, district-grouped k-fold, repeated. The
    no-demographics baseline predicts every booth at its district average (deviation 0), so its R-squared is 0."""
    cols = zcols(xs) + (extra or [])
    w = df.booth_total_votes.values.astype(float)
    g = df.electorate_code.values
    Xd = demean(df[cols], g, w).values
    out = {p: [] for p in P}
    for r in range(reps):
        perm = rng.permutation(codes); fold = {c: i % folds for i, c in enumerate(perm)}
        f = df.electorate_code.map(fold).values
        for p in P:
            yd = demean(outcomes(df, 'mid')[[p]], g, w).values[:, 0]
            pred = np.zeros(len(df))
            for k in range(folds):
                tr_, te = f != k, f == k
                b = np.linalg.lstsq(Xd[tr_] * np.sqrt(w[tr_])[:, None], yd[tr_] * np.sqrt(w[tr_]), rcond=None)[0]
                pred[te] = Xd[te] @ b    # demeaning is within district, so held-out districts use only their own X
            out[p].append(1 - (w * (yd - pred) ** 2).sum() / (w * yd ** 2).sum())
    return {p: (np.mean(v), np.std(v)) for p, v in out.items()}

CV = {'7 predictors (main)': cv(BASE), 'Squared terms': cv(BASE, ['sq_' + v for v in BASE]),
      'Education only': cv(['pct_bachelor_plus']), 'No unemployment': cv([v for v in BASE if v != 'pct_unemployed'])}
cvdf = pd.DataFrame([{'model': m, 'party': p, 'r2_mean': v[p][0], 'r2_sd': v[p][1]} for m, v in CV.items() for p in P])
cvdf.to_csv(O + 'prediction_cv.csv', index=False)
print(cvdf.pivot(index='model', columns='party', values='r2_mean').round(3))

# ---------------------------------------------------------------------------------------------------------------
# Robustness verdicts
# ---------------------------------------------------------------------------------------------------------------
rows = []
for name, r in {**SPECS, **SUBGROUPS, 'No district effects': NOFE}.items():
    for p in P:
        b, s = r[p]
        for v in BASE:
            rows.append({'spec': name, 'party': p, 'variable': v, 'coef': b.get(v, np.nan), 'se': s.get(v, np.nan)})
spec = pd.DataFrame(rows); spec.to_csv(O + 'robustness_specs.csv', index=False)
CORE = list(SPECS)   # all specs except subgroups and the no-district-effects comparison
summ = []
for p in P:
    for v in BASE:
        m = main[p].loc[v]
        s = spec[(spec.party == p) & (spec.variable == v) & spec.spec.isin(CORE)].dropna(subset=['coef'])
        vals = np.concatenate([s.coef.values, drng.loc[(p, v)].values])
        outside = list(s.spec[np.abs(s.coef - m.coef) > abs(m.coef) / 3]) + \
            (['drop-one-district'] if np.any(np.abs(drng.loc[(p, v)].values - m.coef) > abs(m.coef) / 3) else [])
        same = np.all(np.sign(vals) == np.sign(m.coef))
        within = np.all(np.abs(vals - m.coef) <= abs(m.coef) / 3)
        sub = spec[(spec.party == p) & (spec.variable == v) & spec.spec.isin(SUBGROUPS)]
        csub = con[(con.party == p) & (con.variable == v) & (con.cutoff_km == 25)].iloc[0]
        sig = m.p < 0.05 and abs(m.coef / csub.se_conley) > 1.96
        if not sig:
            verdict = 'Not clearly different from zero'
        elif same and within:
            verdict = 'Robust'
        elif same:
            verdict = 'Direction robust, size varies'
        else:
            verdict = 'Fragile'
        summ.append({'party': p, 'variable': v, 'coef': m.coef, 'se_cluster': m.se, 'se_conley25': csub.se_conley,
                     'p': m.p, 'min_core': vals.min(), 'max_core': vals.max(), 'sign_holds': same,
                     'within_third': within, 'metro': sub[sub.spec == 'Metro only'].coef.iloc[0],
                     'regional': sub[sub.spec == 'Regional only'].coef.iloc[0], 'verdict': verdict,
                     'most_influential_district': dwho.loc[(p, v)], 'outside_third': '; '.join(outside)})
summ = pd.DataFrame(summ); summ.to_csv(O + 'robustness_summary.csv', index=False)
print(summ[['party', 'variable', 'coef', 'min_core', 'max_core', 'verdict']].round(2).to_string())

json.dump({'n_booths': len(df), 'n_districts': len(codes), 'n_metro_booths': int(df.metro.sum()),
           'n_growth_booths': int(df.growth.sum()), 'n_400plus': int((df.booth_total_votes >= 400).sum()),
           'missing_listed': miss_log, 'sd': SD, 'mean': MEAN, 'within_sd_in_sds': wsd,
           'within_r2': {p: float(main[p].within_r2.iloc[0]) for p in P}, 'fmnl_converged': bool(ok),
           'boot': a.boot, 'votes_total': int(df.booth_total_votes.sum())},
          open(O + 'results.json', 'w'), indent=1)

# ---------------------------------------------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------------------------------------------
INK, INK2, GRID = '#191919', '#666666', '#e6e6e6'
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10, 'axes.edgecolor': '#bbbbbb', 'axes.labelcolor': INK2,
                     'xtick.color': INK2, 'ytick.color': INK2, 'axes.spines.top': False, 'axes.spines.right': False})
ORDER = BASE[::-1]


def header(fig, title, sub):
    h = fig.get_figheight()
    top = fig.subplotpars.top
    fig.suptitle(title, x=0.01, ha='left', fontsize=14, color=INK, weight='bold', y=top + 1.0 / h)
    fig.text(0.01, top + 0.6 / h, sub, fontsize=9.5, color=INK2)


# 1. main coefficients
fig, axs = plt.subplots(1, 5, figsize=(15, 4.6), sharey=True, gridspec_kw={'wspace': 0.12})
lim = max(abs(coef.lo).max(), abs(coef.hi).max()) * 1.08
for ax, p in zip(axs, P):
    m = main[p].loc[ORDER]
    y = np.arange(len(ORDER))
    ax.axvline(0, color='#999999', lw=1)
    ax.hlines(y, m.lo, m.hi, color=COL[p], lw=2.2)
    ax.scatter(m.coef, y, s=46, color=COL[p], edgecolor='white', zorder=3)
    for yi, (c, lo, hi) in enumerate(zip(m.coef, m.lo, m.hi)):
        ax.text(hi + lim * 0.04 if c >= 0 else lo - lim * 0.04, yi, f'{c:+.1f}', va='center',
                ha='left' if c >= 0 else 'right', fontsize=8.5, color=INK)
    ax.set_xlim(-lim, lim); ax.set_title(NAMES[p], loc='left', color=INK, weight='bold')
    ax.set_yticks(y); ax.set_yticklabels([LAB[v] for v in ORDER], color=INK)
    ax.grid(axis='x', color=GRID); ax.set_axisbelow(True); ax.tick_params(length=0)
    ax.set_xlabel('pp per SD')
header(fig, 'Within-district effect of each characteristic on primary vote',
       'Percentage points per standard deviation, other six held fixed, with 95% intervals (clustered by district). '
       f'{len(df):,} election-day booths, district effects, weighted by votes.')
fig.savefig(O + '1_coefficients.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)

# 2. robustness forest
SHOW = CORE + list(SUBGROUPS)
fig, axs = plt.subplots(1, 5, figsize=(15.5, 6.2), sharey=True, gridspec_kw={'wspace': 0.12})
for ax, p in zip(axs, P):
    for yi, v in enumerate(ORDER):
        lo_, hi_ = drng.loc[(p, v)]
        ax.add_patch(plt.Rectangle((min(lo_, hi_), yi - 0.28), abs(hi_ - lo_), 0.56, color=COL[p], alpha=0.18, lw=0))
        s = spec[(spec.party == p) & (spec.variable == v)]
        core = s[s.spec.isin(CORE)].dropna(subset=['coef'])
        ax.scatter(core.coef, np.full(len(core), yi) + rng.uniform(-0.17, 0.17, len(core)), s=13, color='#555555', alpha=0.7, lw=0, zorder=2)
        for nm, mk in [('Metro only', 'v'), ('Regional only', '^')]:
            ax.scatter(s[s.spec == nm].coef, [yi], marker=mk, s=34, facecolor='white', edgecolor=INK, lw=1, zorder=3)
        m = main[p].coef[v]
        ax.scatter([m], [yi], s=70, color=COL[p], edgecolor='white', zorder=4)
        ax.plot([m - abs(m) / 3, m + abs(m) / 3], [yi + 0.38] * 2, color=COL[p], lw=1.2)
    ax.axvline(0, color='#999999', lw=1)
    ax.set_yticks(range(len(ORDER))); ax.set_yticklabels([LAB[v] for v in ORDER], color=INK)
    ax.set_title(NAMES[p], loc='left', color=INK, weight='bold'); ax.grid(axis='x', color=GRID); ax.set_axisbelow(True)
    ax.tick_params(length=0); ax.set_xlabel('pp per SD')
from matplotlib.lines import Line2D
hand = [Line2D([], [], marker='o', ls='', color='#333333', ms=8, label='Main estimate (party colour)'),
        Line2D([], [], color='#333333', lw=1.2, label='±⅓ of main'),
        plt.Rectangle((0, 0), 1, 1, color='#333333', alpha=0.18, label='Range dropping one district at a time'),
        Line2D([], [], marker='o', ls='', color='#555555', ms=4, label=f'{len(CORE)} alternative specifications'),
        Line2D([], [], marker='v', ls='', mfc='white', mec=INK, ms=6, label='Metro only'),
        Line2D([], [], marker='^', ls='', mfc='white', mec=INK, ms=6, label='Regional only')]
fig.legend(handles=hand, loc='lower center', ncol=6, frameon=False, bbox_to_anchor=(0.5, -0.06), fontsize=9)
header(fig, 'How much each estimate moves across the robustness checks',
       'Each grey dot is one alternative specification (swaps, squares, fractional logit, weights, cutoffs, growth areas, missing-share bounds).')
fig.savefig(O + '2_robustness.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)

# 3. added-variable plots: each party's largest effect
fig, axs = plt.subplots(1, 5, figsize=(15.5, 3.9), gridspec_kw={'wspace': 0.28})
for ax, p in zip(axs, P):
    fit, Xd, yd, w = fits[p]
    k = int(np.argmax(np.abs(fit.params)))
    v = BASE[k]
    others_ = [i for i in range(len(BASE)) if i != k]
    Xo = Xd.values[:, others_]
    def resid(t):
        b = np.linalg.lstsq(Xo * np.sqrt(w)[:, None], t * np.sqrt(w), rcond=None)[0]
        return t - Xo @ b
    xr, yr = resid(Xd.values[:, k]), resid(yd.values)
    ax.scatter(xr, yr, s=np.clip(w / 60, 2, 30), color=COL[p], alpha=0.25, lw=0)
    q = pd.qcut(xr, 20, labels=False, duplicates='drop')
    g = pd.DataFrame({'x': xr, 'y': yr, 'w': w, 'q': q}).groupby('q').apply(
        lambda t: pd.Series({'x': np.average(t.x, weights=t.w), 'y': np.average(t.y, weights=t.w)}))
    ax.plot(g.x, g.y, color=INK, lw=1.8, marker='o', ms=3)
    xs_ = np.linspace(np.percentile(xr, 1), np.percentile(xr, 99), 10)
    ax.plot(xs_, fit.params[k] * xs_, color=INK, lw=1, ls='--')
    ax.set_xlim(np.percentile(xr, 0.5), np.percentile(xr, 99.5)); ax.set_ylim(np.percentile(yr, 0.5), np.percentile(yr, 99.5))
    ax.set_title(f'{NAMES[p]}\n{LAB[v]}', loc='left', color=INK, weight='bold', fontsize=10.5)
    ax.set_xlabel(f'{LAB[v]}, SD (net of others)', fontsize=9); ax.set_ylabel('Primary, pp (net)', fontsize=9)
    ax.grid(color=GRID); ax.set_axisbelow(True); ax.tick_params(length=0)
header(fig, "Each party's largest effect, booth by booth",
       'Both axes net of district effects and the other six predictors. Line: average of each twentieth; dashed: fitted slope. Dot size: votes.')
fig.savefig(O + '3_added_variable.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)

# 4. out-of-sample prediction
fig, ax = plt.subplots(figsize=(10, 4.2))
models = list(CV)
shades = ['#333333', '#7a7a7a', '#b5b5b5', '#d9d9d9']
bw = 0.19
for i, mname in enumerate(models):
    vals = [CV[mname][p][0] for p in P]; err = [CV[mname][p][1] for p in P]
    xpos = np.arange(len(P)) + (i - 1.5) * bw
    ax.bar(xpos, vals, bw * 0.92, color=shades[i], label=mname)
    for x_, v_ in zip(xpos, vals):
        ax.text(x_, v_ + 0.01, f'{v_:.2f}', ha='center', fontsize=7.5, color=INK)
ax.axhline(0, color=INK, lw=1)
ax.set_xticks(range(len(P))); ax.set_xticklabels([NAMES[p] for p in P], color=INK)
ax.set_ylabel('Out-of-sample R²'); ax.grid(axis='y', color=GRID); ax.set_axisbelow(True); ax.tick_params(length=0)
ax.legend(frameon=False, fontsize=9, ncol=4, loc='upper center', bbox_to_anchor=(0.5, -0.1))
header(fig, 'How well demographics predict booth differences in districts the model has not seen',
       'Share of within-district variation explained in held-out districts (10-fold by district, 5 repeats). The no-demographics baseline scores 0.')
fig.savefig(O + '4_prediction.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)

# 5. Spatial: cluster v. Conley SEs
fig, ax = plt.subplots(figsize=(7.5, 4.2))
for cut, mk in zip([5, 10, 25, 50], ['o', 's', 'D', '^']):
    c = con[con.cutoff_km == cut]
    ax.scatter(c.se_cluster, c.se_conley, s=22, marker=mk, label=f'{cut} km', alpha=0.8, color=plt.cm.viridis(cut / 60))
mx = max(con.se_cluster.max(), con.se_conley.max()) * 1.05
ax.plot([0, mx], [0, mx], color='#999999', lw=1, ls='--')
ax.set_xlim(0, mx); ax.set_ylim(0, mx)
ax.set_xlabel('Standard error, clustered by district'); ax.set_ylabel('Standard error, Conley (spatial)')
ax.legend(title='Conley cutoff', frameon=False, fontsize=8.5); ax.grid(color=GRID); ax.set_axisbelow(True)
header(fig, 'Spatial standard errors v. district clustering', 'One point per party x predictor (35). Above the line: spatial errors are wider.')
fig.savefig(O + '5_spatial_se.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)

# 6. Metro v regional
fig, axs = plt.subplots(1, 5, figsize=(15, 4.4), sharey=True, gridspec_kw={'wspace': 0.12})
for ax, p in zip(axs, P):
    y = np.arange(len(ORDER))
    for nm, off, c_ in [('Metro only', 0.16, INK), ('Regional only', -0.16, '#aaaaaa')]:
        b, s = SUBGROUPS[nm][p]
        b, s = b[ORDER], s[ORDER]
        ax.hlines(y + off, b - 1.96 * s, b + 1.96 * s, color=c_, lw=1.8)
        ax.scatter(b, y + off, s=26, color=c_, zorder=3, label=nm.replace(' only', ''))
    ax.scatter(main[p].coef[ORDER], y, s=50, color=COL[p], marker='|', lw=2.5, zorder=4, label='All booths')
    ax.axvline(0, color='#999999', lw=1); ax.set_title(NAMES[p], loc='left', color=INK, weight='bold')
    ax.set_yticks(y); ax.set_yticklabels([LAB[v] for v in ORDER], color=INK); ax.grid(axis='x', color=GRID)
    ax.set_axisbelow(True); ax.tick_params(length=0); ax.set_xlabel('pp per SD')
h_, l_ = axs[0].get_legend_handles_labels()
fig.legend(h_, l_, loc='lower center', ncol=3, frameon=False, bbox_to_anchor=(0.5, -0.08), fontsize=9)
header(fig, 'Metro and regional booths separately',
       f'Greater Melbourne districts ({int(df.metro.sum()):,} booths) v. the rest ({int((~df.metro).sum()):,}), with 95% intervals.')
fig.savefig(O + '6_metro_regional.png', dpi=200, bbox_inches='tight', facecolor='white'); plt.close(fig)
print(f'Wrote tables and charts to {O}')
