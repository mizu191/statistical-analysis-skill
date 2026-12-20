#!/usr/bin/env python3
"""statskit.py — canonical statistical-analysis reference for the statistical
analysis skill (challenge-c0e1e220).

This module is a *reference implementation*, not a black box. Every function
returns a plain dict (JSON-serialisable) whose keys name the estimator, its
value, and (where relevant) its unit, degrees of freedom, confidence interval,
and the rule used to choose it. The agent should READ and follow SKILL.md, and
may call these functions or re-implement them in its own trace; numbers must be
reproducible either way.

Dependencies: numpy, scipy. Optional: pandas (for DataFrame input); statsmodels
is NOT required (post-hoc uses studentized range from scipy>=1.7 with Holm/
Bonferroni fallback).

All p-values are two-sided unless the design is explicitly one-sided. No value
is ever treated as 0 for missing; missingness is handled explicitly by caller.
"""

from __future__ import annotations

import json
import math
import sys
from typing import Iterable, Optional, Sequence

import numpy as np

try:
    from scipy import stats
    HAVE_SCIPY = True
except Exception:  # pragma: no cover
    stats = None
    HAVE_SCIPY = False


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------

def _arr(x: Sequence[float]) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    return a[~np.isnan(a)]


def _fmt(x: float, k: int = 4) -> float:
    """Round to k significant decimals without float-noise in JSON."""
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return None
    return float(f"{x:.{k}g}")


def mean_ci(a: np.ndarray, conf: float = 0.95) -> dict:
    """Confidence interval for a population mean (t-based)."""
    n = len(a)
    if n < 2:
        return {"n": n, "mean": float(np.mean(a)) if n else None,
                "ci95": None, "note": "n<2, CI undefined"}
    m = float(np.mean(a))
    s = float(np.std(a, ddof=1))
    se = s / math.sqrt(n)
    alpha = 1 - conf
    tcrit = stats.t.ppf(1 - alpha / 2, n - 1) if HAVE_SCIPY else 1.96
    return {"n": n, "mean": _fmt(m), "sd": _fmt(s),
            "ci95": [_fmt(m - tcrit * se), _fmt(m + tcrit * se)],
            "df": n - 1}


def cohens_d_ind(x, y) -> dict:
    """Cohen's d and Hedges' g for two independent samples, with approx. 95% CI."""
    x, y = _arr(x), _arr(y)
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return {"d": None, "note": "group too small"}
    s1, s2 = np.std(x, ddof=1), np.std(y, ddof=1)
    dof = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * s1 ** 2 + (n2 - 1) * s2 ** 2) / dof)
    if sp == 0:
        return {"d": None, "note": "pooled SD is zero; effect size undefined"}
    d = (np.mean(x) - np.mean(y)) / sp
    # Hedges' g bias correction
    g = d * (1 - 3 / (4 * dof - 1))
    # approximate SE (Hedges & Olkin)
    se = math.sqrt((n1 + n2) / (n1 * n2) + d ** 2 / (2 * dof))
    z = 1.959963984540054
    return {"d": _fmt(d), "hedges_g": _fmt(g), "ci95_d": [_fmt(d - z * se), _fmt(d + z * se)],
            "pooled_sd": _fmt(sp), "n1": n1, "n2": n2, "df": dof}


def eta_squared(groups: Sequence[Sequence[float]]) -> dict:
    """eta^2 (and omega^2) for a one-way between-group design."""
    groups = [_arr(g) for g in groups]
    k = len(groups)
    allv = np.concatenate(groups)
    grand = np.mean(allv)
    ss_b = sum(len(g) * (np.mean(g) - grand) ** 2 for g in groups)
    ss_w = sum(float(np.sum((g - np.mean(g)) ** 2)) for g in groups)
    ss_t = ss_b + ss_w
    n = len(allv)
    df_b = k - 1
    df_w = n - k
    ms_w = ss_w / df_w if df_w > 0 else float("nan")
    eta2 = ss_b / ss_t if ss_t > 0 else None
    omega2 = (ss_b - df_b * ms_w) / (ss_t + ms_w) if ss_t > 0 and ms_w > 0 else None
    return {"eta_squared": _fmt(eta2) if eta2 is not None else None,
            "omega_squared": _fmt(omega2) if omega2 is not None else None,
            "ss_between": _fmt(ss_b), "ss_within": _fmt(ss_w), "ss_total": _fmt(ss_t),
            "df_between": df_b, "df_within": df_w, "n": n, "k": k}


# --------------------------------------------------------------------------
# data-quality checks
# --------------------------------------------------------------------------

def missing_report(rows: list, columns: list) -> dict:
    """Count missing per column; never imputes. Caller decides the policy."""
    a = np.asarray(rows, dtype=object)
    n = a.shape[0]
    out = {"n_rows": n, "columns": {}}
    for j, col in enumerate(columns):
        col_vals = a[:, j]
        is_missing = np.array([v is None or (isinstance(v, str) and v.strip() == "")
                               or (isinstance(v, float) and math.isnan(v)) for v in col_vals])
        out["columns"][col] = {"missing": int(is_missing.sum()),
                               "pct": _fmt(100.0 * is_missing.sum() / n) if n else None}
    return out


def iqr_outliers(x: Sequence[float], k: float = 1.5) -> dict:
    """Tukey fence outlier detection; returns flags, NOT a silent removal."""
    a = _arr(x)
    q1, q3 = np.percentile(a, 25), np.percentile(a, 75)
    iqr = q3 - q1
    lo, hi = q1 - k * iqr, q3 + k * iqr
    flags = (a < lo) | (a > hi)
    idx = np.where(flags)[0].tolist()
    return {"q1": _fmt(q1), "q3": _fmt(q3), "iqr": _fmt(iqr),
            "lower_fence": _fmt(lo), "upper_fence": _fmt(hi),
            "n_outliers": int(flags.sum()), "values": [_fmt(float(v)) for v in a[flags]]}


def duplicate_report(rows: list) -> dict:
    """Exact-duplicate rows (full record identical)."""
    seen = {}
    dups = 0
    for r in rows:
        key = json.dumps(list(r), ensure_ascii=False, sort_keys=True)
        seen[key] = seen.get(key, 0) + 1
    n_dup_rows = sum(c - 1 for c in seen.values() if c > 1)
    return {"n_rows": len(rows), "n_unique": len(seen), "n_duplicate_rows": n_dup_rows}


# --------------------------------------------------------------------------
# assumption tests
# --------------------------------------------------------------------------

def normality(x: Sequence[float]) -> dict:
    """Shapiro-Wilk (n<=5000) with skewness/kurtosis; interpret, don't auto-route."""
    a = _arr(x)
    n = len(a)
    out = {"n": n, "skewness": _fmt(float(stats.skew(a))) if HAVE_SCIPY else None,
           "kurtosis_excess": _fmt(float(stats.kurtosis(a, fisher=True))) if HAVE_SCIPY else None}
    if HAVE_SCIPY and n >= 3:
        W, p = stats.shapiro(a)
        out["shapiro_wilk"] = {"W": _fmt(W), "p": _fmt(p)}
        out["normal_at_0.05"] = bool(p > 0.05)
    elif n < 3:
        out["shapiro_wilk"] = None
        out["note"] = "n<3: normality cannot be tested; assume non-normal"
    return out


def variance_homogeneity(groups: Sequence[Sequence[float]]) -> dict:
    """Levene (default, robust) and Bartlett; Levene is preferred for non-normal data."""
    groups = [_arr(g) for g in groups]
    out = {"n_groups": len(groups), "group_n": [len(g) for g in groups],
           "group_var": [_fmt(float(np.var(g, ddof=1))) if len(g) > 1 else None for g in groups]}
    if HAVE_SCIPY and all(len(g) >= 2 for g in groups):
        lev = stats.levene(*groups, center="median")
        out["levene"] = {"statistic": _fmt(lev.statistic), "p": _fmt(lev.pvalue),
                         "homogeneous_at_0.05": bool(lev.pvalue > 0.05)}
        if len(groups) == 2 or all(len(g) >= 2 for g in groups):
            try:
                bar = stats.bartlett(*groups)
                out["bartlett"] = {"statistic": _fmt(bar.statistic), "p": _fmt(bar.pvalue)}
            except Exception:
                out["bartlett"] = None
    return out


# --------------------------------------------------------------------------
# inference
# --------------------------------------------------------------------------

def compare_two(x, y, paired: bool = False) -> dict:
    """Two-sample comparison with matched effect size and CI.

    Selection rule (see SKILL.md §Inference):
      normal + equal var -> Student t (pooled)
      normal + unequal var -> Welch t
      non-normal -> Mann-Whitney U (with rank-biserial correlation)
    """
    x, y = _arr(x), _arr(y)
    out = {"n1": len(x), "n2": len(y),
           "mean1": _fmt(float(np.mean(x))), "mean2": _fmt(float(np.mean(y))),
           "sd1": _fmt(float(np.std(x, ddof=1))), "sd2": _fmt(float(np.std(y, ddof=1)))}
    if not HAVE_SCIPY:
        return {**out, "error": "scipy unavailable"}

    norm1 = stats.shapiro(x).pvalue if len(x) >= 3 else 0.0
    norm2 = stats.shapiro(y).pvalue if len(y) >= 3 else 0.0
    lev = stats.levene(x, y, center="median")
    out["shapiro_p"] = [_fmt(norm1), _fmt(norm2)]
    out["levene_p"] = _fmt(lev.pvalue)
    out["assumption"] = {"normal": bool(norm1 > 0.05 and norm2 > 0.05),
                         "equal_var": bool(lev.pvalue > 0.05)}

    if paired:
        t = stats.ttest_rel(x, y)
        d = (np.mean(x) - np.mean(y)) / np.std(x - y, ddof=1) if len(x) > 1 else None
        out["method"] = "paired t-test"
        out.update({"statistic": _fmt(t.statistic), "p": _fmt(t.pvalue), "df": len(x) - 1,
                    "cohens_dz": _fmt(d) if d is not None else None})
        return out

    if norm1 > 0.05 and norm2 > 0.05 and lev.pvalue > 0.05:
        t = stats.ttest_ind(x, y, equal_var=True)
        out["method"] = "Student's t-test (equal variances)"
        out.update({"statistic": _fmt(t.statistic), "p": _fmt(t.pvalue), "df": len(x) + len(y) - 2})
        out["effect"] = cohens_d_ind(x, y)
        out["mean_diff_ci95"] = _welch_ci(x, y, equal_var=True)
    elif norm1 > 0.05 and norm2 > 0.05:
        t = stats.ttest_ind(x, y, equal_var=False)
        out["method"] = "Welch's t-test (unequal variances)"
        out.update({"statistic": _fmt(t.statistic), "p": _fmt(t.pvalue),
                    "df": _fmt(float(_welch_df(x, y)))})
        out["effect"] = cohens_d_ind(x, y)
        out["mean_diff_ci95"] = _welch_ci(x, y, equal_var=False)
    else:
        u = stats.mannwhitneyu(x, y, alternative="two-sided")
        # rank-biserial correlation r = 1 - 2U/(n1*n2)
        r = 1 - 2 * u.statistic / (len(x) * len(y))
        out["method"] = "Mann-Whitney U (Wilcoxon rank-sum)"
        out.update({"statistic": _fmt(u.statistic), "p": _fmt(u.pvalue)})
        out["effect"] = {"rank_biserial_r": _fmt(r),
                         "median1": _fmt(float(np.median(x))), "median2": _fmt(float(np.median(y)))}
        out["mean_diff_ci95"] = None  # CI on the median difference is not reported here
    return out


def _welch_df(x, y):
    s1, s2 = np.var(x, ddof=1), np.var(y, ddof=1)
    n1, n2 = len(x), len(y)
    num = (s1 / n1 + s2 / n2) ** 2
    den = (s1 / n1) ** 2 / (n1 - 1) + (s2 / n2) ** 2 / (n2 - 1)
    return num / den if den > 0 else float("inf")


def _welch_ci(x, y, equal_var: bool):
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return None
    diff = float(np.mean(x) - np.mean(y))
    s1, s2 = np.var(x, ddof=1), np.var(y, ddof=1)
    if equal_var:
        dof = n1 + n2 - 2
        sp = math.sqrt(((n1 - 1) * s1 + (n2 - 1) * s2) / dof)
        se = sp * math.sqrt(1 / n1 + 1 / n2)
    else:
        dof = _welch_df(x, y)
        se = math.sqrt(s1 / n1 + s2 / n2)
    tcrit = stats.t.ppf(0.975, dof)
    return [_fmt(diff - tcrit * se), _fmt(diff + tcrit * se)]


def compare_many(groups, names=None, posthoc_correction="holm") -> dict:
    """k>=3 independent groups: ANOVA (equal var) / Welch ANOVA / Kruskal-Wallis.

    Returns omnibus test + eta/omega squared + corrected pairwise comparisons.
    """
    groups = [_arr(g) for g in groups]
    k = len(groups)
    names = names or [f"g{i+1}" for i in range(k)]
    out = {"k": k, "n_per_group": [len(g) for g in groups],
           "group_mean": [_fmt(float(np.mean(g))) for g in groups],
           "group_sd": [_fmt(float(np.std(g, ddof=1))) if len(g) > 1 else None for g in groups]}
    if k < 3:
        out["error"] = "compare_many requires k>=3; use compare_two for k==2"
        return out
    if not HAVE_SCIPY:
        return {**out, "error": "scipy unavailable"}

    norm = all(stats.shapiro(g).pvalue > 0.05 for g in groups if len(g) >= 3)
    lev = stats.levene(*groups, center="median")
    sds = np.array([np.std(g, ddof=1) for g in groups])
    var_ratio = float(sds.max() / sds.min()) if sds.min() > 0 else float("inf")
    out["assumption"] = {"all_normal": bool(norm), "equal_var": bool(lev.pvalue > 0.05),
                         "levene_p": _fmt(lev.pvalue),
                         "max_min_sd_ratio": _fmt(var_ratio),
                         "note": "Levene 显著且 max/min SD 比值大时，方差齐性不成立，用 Welch"}

    effect = eta_squared(groups)
    out["effect"] = effect

    if norm and lev.pvalue > 0.05:
        F = stats.f_oneway(*groups)
        out["method"] = "one-way ANOVA"
        out.update({"statistic": _fmt(F.statistic), "p": _fmt(F.pvalue),
                    "df_between": k - 1, "df_within": sum(len(g) for g in groups) - k})
    elif norm:
        # Welch ANOVA (Welch 1951)
        ns = np.array([len(g) for g in groups])
        means = np.array([np.mean(g) for g in groups])
        vars_ = np.array([np.var(g, ddof=1) for g in groups])
        w = ns / vars_
        grand = np.sum(w * means) / np.sum(w)
        num = np.sum(w * (means - grand) ** 2) / (k - 1)
        lam = np.sum((1 - w / np.sum(w)) ** 2 / (ns - 1))
        denom = 1 + 2 * (k - 2) / (k ** 2 - 1) * lam
        Fw = num / denom
        df1 = k - 1
        df2 = (k ** 2 - 1) / (3 * lam) if lam > 0 else float("inf")
        pw = stats.f.sf(Fw, df1, df2)
        out["method"] = "Welch's ANOVA"
        out.update({"statistic": _fmt(Fw), "p": _fmt(pw),
                    "df_between": df1, "df_within": _fmt(float(df2))})
    else:
        H = stats.kruskal(*groups)
        out["method"] = "Kruskal-Wallis H"
        out.update({"statistic": _fmt(H.statistic), "p": _fmt(H.pvalue), "df": k - 1})

    out["pairwise"] = _posthoc(groups, names, correction=posthoc_correction,
                               normal=norm, equal_var=bool(lev.pvalue > 0.05))
    return out


def tukey_hsd(groups, names, alpha: float = 0.05) -> list:
    """Tukey's Honest Significant Difference for one-way ANOVA (equal-var, normal).

    Uses the studentized-range distribution (scipy>=1.7). Returns one dict per pair
    with the mean difference, HSD threshold, q statistic, adjusted p and significance.
    """
    groups = [_arr(g) for g in groups]
    k = len(groups)
    ns = np.array([len(g) for g in groups], dtype=float)
    means = np.array([np.mean(g) for g in groups])
    df_w = float(np.sum(ns) - k)
    # MS_within (pooled within-group variance)
    mse = sum((len(g) - 1) * np.var(g, ddof=1) for g in groups) / df_w if df_w > 0 else 0.0
    q_crit = float(stats.studentized_range.ppf(1 - alpha, k, df_w)) if HAVE_SCIPY else 0.0

    pairs = []
    for i in range(k):
        for j in range(i + 1, k):
            diff = means[i] - means[j]
            # HSD for possibly unequal group sizes (Tukey-Kramer)
            se = math.sqrt((mse / 2.0) * (1.0 / ns[i] + 1.0 / ns[j])) if mse > 0 else 0.0
            hsd = q_crit * se
            q = abs(diff) / se if se > 0 else float("inf")
            p = float(2.0 * (1.0 - stats.studentized_range.cdf(q, k, df_w))) if (HAVE_SCIPY and se > 0) else None
            pairs.append({
                "pair": f"{names[i]} vs {names[j]}",
                "method": "Tukey HSD",
                "mean_diff": _fmt(diff),
                "hsd": _fmt(hsd),
                "q": _fmt(q),
                "p": _fmt(p) if p is not None else None,
                "significant_0.05": bool(abs(diff) > hsd),
            })
    return pairs


def _posthoc(groups, names, correction, normal, equal_var):
    k = len(groups)
    # ANOVA (normal + equal var) -> Tukey HSD (the standard post-hoc)
    if normal and equal_var:
        try:
            return tukey_hsd(groups, names)
        except Exception:
            pass  # fall back to Holm-corrected t below

    pairs = []
    raw_p = []
    for i in range(k):
        for j in range(i + 1, k):
            if normal:
                t = stats.ttest_ind(groups[i], groups[j], equal_var=False)
                dof = _welch_df(groups[i], groups[j])
                pairs.append({"pair": f"{names[i]} vs {names[j]}", "method": "welch-t (Holm)",
                              "statistic": _fmt(t.statistic), "df": _fmt(float(dof))})
                raw_p.append(t.pvalue)
            else:
                u = stats.mannwhitneyu(groups[i], groups[j], alternative="two-sided")
                # rank-biserial for direction
                r = 1 - 2 * u.statistic / (len(groups[i]) * len(groups[j]))
                pairs.append({"pair": f"{names[i]} vs {names[j]}", "method": "mannwhitney-u (Holm, Dunn approx.)",
                              "statistic": _fmt(u.statistic), "df": None, "rank_biserial_r": _fmt(r)})
                raw_p.append(u.pvalue)

    if correction == "bonferroni":
        adj = [min(1.0, p * (k * (k - 1) / 2)) for p in raw_p]
    else:
        adj = _holm(raw_p)
    for pair, p, pa in zip(pairs, raw_p, adj):
        pair["p_raw"] = _fmt(p)
        pair["p_adj"] = _fmt(pa)
        pair["significant_0.05"] = bool(pa < 0.05)
    return pairs


def _holm(pvals):
    m = len(pvals)
    order = sorted(range(m), key=lambda i: pvals[i])
    adj = [None] * m
    for rank, idx in enumerate(order):
        adj[idx] = min(1.0, pvals[idx] * (m - rank))
    # enforce monotonicity
    prev = 1.0
    for idx in reversed(order):
        adj[idx] = max(adj[idx], 0.0)
        adj[idx] = min(adj[idx], prev)
        prev = adj[idx]
    return adj


def pearson_or_spearman(x, y) -> dict:
    x, y = _arr(x), _arr(y)
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    out = {"n": n}
    if not HAVE_SCIPY or n < 3:
        return {**out, "error": "need scipy and n>=3"}
    normal = stats.shapiro(x).pvalue > 0.05 and stats.shapiro(y).pvalue > 0.05
    if normal:
        r, p = stats.pearsonr(x, y)
        out["method"] = "Pearson"
    else:
        r, p = stats.spearmanr(x, y)
        out["method"] = "Spearman"
    out.update({"r": _fmt(r), "p": _fmt(p), "normal": bool(normal)})
    return out


def describe(x: Sequence[float], name: str = "x", unit: str = "") -> dict:
    """Descriptive statistics with units and explicit precision."""
    a = _arr(x)
    n = len(a)
    q = np.percentile(a, [0, 25, 50, 75, 100])
    out = {"variable": name, "unit": unit, "n": n, "n_missing_excluded": None,
           "mean": _fmt(float(np.mean(a))), "median": _fmt(float(np.median(a))),
           "sd": _fmt(float(np.std(a, ddof=1))) if n > 1 else None,
           "min": _fmt(q[0]), "q1": _fmt(q[1]), "q3": _fmt(q[3]), "max": _fmt(q[4]),
           "iqr": _fmt(q[3] - q[1])}
    if HAVE_SCIPY:
        out["skewness"] = _fmt(float(stats.skew(a)))
        out["kurtosis_excess"] = _fmt(float(stats.kurtosis(a, fisher=True)))
    return out


if __name__ == "__main__":
    # smoke self-test on a tiny hand-checkable example (illustrative only)
    g1 = [1.0, 2.0, 3.0, 4.0]
    g2 = [3.0, 4.0, 5.0, 6.0]
    print(json.dumps(compare_two(g1, g2), ensure_ascii=False, indent=2))
    print(json.dumps(eta_squared([g1, g2, [5.0, 6.0, 7.0, 8.0]]), ensure_ascii=False, indent=2))
