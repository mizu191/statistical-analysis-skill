#!/usr/bin/env python3
"""Reusable, deterministic statistical routines for the statistical-analysis skill.

Every inferential result identifies the method, statistic, degrees of freedom where
applicable, two-sided p-value, effect size and interval (or an explicit reason why
one is not estimable). Convenience functions omit non-finite observations only
within the declared design; paired observations are always filtered in pairs.

Dependencies: numpy and scipy>=1.10. No statsmodels dependency.
"""
from __future__ import annotations

import json
import math
from typing import Callable, Sequence

import numpy as np

try:
    from scipy import stats
    HAVE_SCIPY = True
except Exception:  # pragma: no cover
    stats = None
    HAVE_SCIPY = False

MISSING_STRINGS = frozenset({"", "na", "n/a", "nan", "null", "none", "missing", "."})
DEFAULT_SEED = 20261220


def _fmt(x, k: int = 6):
    """Round to k significant digits and map non-finite values to None."""
    if x is None:
        return None
    try:
        value = float(x)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    return float(f"{value:.{k}g}")


def _raw_numeric(x) -> np.ndarray:
    try:
        return np.asarray(x, dtype=float).reshape(-1)
    except (TypeError, ValueError) as exc:
        raise ValueError("Expected a one-dimensional numeric sample") from exc


def _arr(x) -> np.ndarray:
    """Independent-sample convenience filter; paired routines do not use this."""
    return _raw_numeric(x)[np.isfinite(_raw_numeric(x))]


def _finite_sample(x) -> tuple[np.ndarray, dict]:
    raw = _raw_numeric(x)
    keep = np.isfinite(raw)
    return raw[keep], {"n_input": int(raw.size), "n_nonfinite_excluded": int((~keep).sum())}


def _normal_at_05(x) -> tuple[bool, dict]:
    return_report = normality(x)
    return bool(return_report.get("normal_at_0.05", False)), return_report


def _magnitude_d(d):
    if d is None:
        return None
    a = abs(float(d))
    return "large" if a >= 0.8 else "medium" if a >= 0.5 else "small" if a >= 0.2 else "very small"


def _holm(pvals):
    """Holm step-down adjusted p-values, with cumulative maximum enforced."""
    p = np.asarray(pvals, dtype=float)
    if p.size == 0:
        return []
    if not np.all(np.isfinite(p)):
        raise ValueError("Holm correction requires finite p-values")
    order = np.argsort(p, kind="stable")
    adjusted = np.empty(p.size, dtype=float)
    running = 0.0
    m = p.size
    for rank, idx in enumerate(order):
        candidate = min(1.0, (m - rank) * float(p[idx]))
        running = max(running, candidate)
        adjusted[idx] = running
    return adjusted.tolist()


def _welch_df(x, y):
    x, y = _raw_numeric(x), _raw_numeric(y)
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return None
    s1, s2 = np.var(x, ddof=1), np.var(y, ddof=1)
    a, b = s1 / n1, s2 / n2
    den = a * a / (n1 - 1) + b * b / (n2 - 1)
    if den == 0:
        return None
    return float((a + b) ** 2 / den)


def _mean_difference_ci(x, y, equal_var: bool, conf: float = 0.95):
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2 or not HAVE_SCIPY:
        return None
    diff = float(np.mean(x) - np.mean(y))
    s1, s2 = np.var(x, ddof=1), np.var(y, ddof=1)
    if equal_var:
        dof = n1 + n2 - 2
        sp2 = ((n1 - 1) * s1 + (n2 - 1) * s2) / dof
        se = math.sqrt(sp2 * (1 / n1 + 1 / n2))
    else:
        dof = _welch_df(x, y)
        if dof is None:
            return None
        se = math.sqrt(s1 / n1 + s2 / n2)
    tcrit = float(stats.t.ppf((1 + conf) / 2, dof))
    return {"estimate": _fmt(diff), "ci": [_fmt(diff - tcrit * se), _fmt(diff + tcrit * se)],
            "df": _fmt(dof), "method": "Student t" if equal_var else "Welch-Satterthwaite t"}


def mean_ci(a, conf: float = 0.95) -> dict:
    """t confidence interval for a population mean; non-finite exclusions reported."""
    a, counts = _finite_sample(a)
    n = len(a)
    if n == 0:
        return {**counts, "n": 0, "mean": None, "ci95": None, "note": "no finite observations"}
    m = float(np.mean(a))
    if n < 2:
        return {**counts, "n": n, "mean": _fmt(m), "ci95": None, "note": "n<2, CI undefined"}
    sd = float(np.std(a, ddof=1))
    se = sd / math.sqrt(n)
    if not HAVE_SCIPY:
        return {**counts, "n": n, "mean": _fmt(m), "sd": _fmt(sd), "ci95": None,
                "df": n - 1, "note": "scipy unavailable; t critical value not computed"}
    tcrit = float(stats.t.ppf((1 + conf) / 2, n - 1))
    return {**counts, "n": n, "mean": _fmt(m), "sd": _fmt(sd),
            "ci95": [_fmt(m - tcrit * se), _fmt(m + tcrit * se)], "df": n - 1,
            "method": "Student t"}


def cohens_d_ind(x, y) -> dict:
    """Cohen d and Hedges g for independent groups with approximate 95% CIs."""
    x, cx = _finite_sample(x)
    y, cy = _finite_sample(y)
    n1, n2 = len(x), len(y)
    if n1 < 2 or n2 < 2:
        return {"d": None, "hedges_g": None, "ci95_d": None,
                "n1": n1, "n2": n2, "note": "each group needs n>=2"}
    s1, s2 = np.var(x, ddof=1), np.var(y, ddof=1)
    dof = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * s1 + (n2 - 1) * s2) / dof)
    if sp == 0:
        return {"d": None, "hedges_g": None, "ci95_d": None, "pooled_sd": 0.0,
                "n1": n1, "n2": n2, "df": dof,
                "note": "pooled SD is zero; standardized effect is not estimable"}
    d = float((np.mean(x) - np.mean(y)) / sp)
    correction = 1 - 3 / (4 * dof - 1)
    g = d * correction
    se = math.sqrt((n1 + n2) / (n1 * n2) + d * d / (2 * dof))
    z = float(stats.norm.ppf(0.975)) if HAVE_SCIPY else 1.959963984540054
    return {"name": "Cohen's d / Hedges' g", "d": _fmt(d), "hedges_g": _fmt(g),
            "ci95_d": [_fmt(d - z * se), _fmt(d + z * se)],
            "ci95_hedges_g": [_fmt(g - z * se * correction), _fmt(g + z * se * correction)],
            "ci_method": "Hedges-Olkin normal approximation", "pooled_sd": _fmt(sp),
            "direction": "x>y" if d > 0 else "x<y" if d < 0 else "x=y",
            "magnitude": _magnitude_d(d), "n1": n1, "n2": n2, "df": dof,
            "n_nonfinite_excluded": cx["n_nonfinite_excluded"] + cy["n_nonfinite_excluded"]}


def eta_squared(groups: Sequence[Sequence[float]]) -> dict:
    """Classical one-way eta squared and less-biased omega squared."""
    cleaned = [_finite_sample(g)[0] for g in groups]
    k = len(cleaned)
    if k < 2 or any(len(g) == 0 for g in cleaned):
        return {"eta_squared": None, "omega_squared": None,
                "note": "need at least two nonempty groups"}
    allv = np.concatenate(cleaned)
    n = len(allv)
    if n <= k:
        return {"eta_squared": None, "omega_squared": None, "note": "insufficient within-group df"}
    grand = float(np.mean(allv))
    ss_b = float(sum(len(g) * (np.mean(g) - grand) ** 2 for g in cleaned))
    ss_w = float(sum(np.sum((g - np.mean(g)) ** 2) for g in cleaned))
    ss_t = ss_b + ss_w
    df_b, df_w = k - 1, n - k
    ms_w = ss_w / df_w
    eta2 = ss_b / ss_t if ss_t > 0 else None
    omega2 = (ss_b - df_b * ms_w) / (ss_t + ms_w) if ss_t > 0 else None
    return {"name": "eta squared / omega squared", "eta_squared": _fmt(eta2),
            "omega_squared": _fmt(omega2), "ss_between": _fmt(ss_b),
            "ss_within": _fmt(ss_w), "ss_total": _fmt(ss_t),
            "df_between": df_b, "df_within": df_w, "n": n, "k": k,
            "ci95": None, "note": "classical fixed-effects decomposition; CI requires a separate method"}


def _noncentral_f_eta_ci(f_value, df_between, df_within, conf=0.95):
    """CI for classical one-way eta squared via noncentral F (Smithson approach)."""
    if not HAVE_SCIPY or not all(np.isfinite(v) for v in (f_value, df_between, df_within)):
        return None
    if f_value <= 0 or df_between <= 0 or df_within <= 0:
        return None
    from scipy.optimize import brentq
    alpha = 1 - conf
    total_n = df_between + df_within + 1

    def cdf_at(ncp):
        return float(stats.ncf.cdf(f_value, df_between, df_within, ncp))

    def solve(target):
        base = cdf_at(0.0)
        if base < target:
            return 0.0
        upper = max(1.0, float(f_value * df_between))
        for _ in range(80):
            if cdf_at(upper) <= target:
                break
            upper *= 2
            if upper > 1e12:
                return None
        else:
            return None
        try:
            return float(brentq(lambda ncp: cdf_at(ncp) - target, 0.0, upper, maxiter=200))
        except (ValueError, RuntimeError):
            return None

    lower_ncp = solve(1 - alpha / 2)
    upper_ncp = solve(alpha / 2)
    if lower_ncp is None or upper_ncp is None:
        return None

    def scale(ncp):
        return ncp / (ncp + total_n)

    return {"ci": [_fmt(scale(lower_ncp)), _fmt(scale(upper_ncp))],
            "method": "noncentral F inversion", "confidence": conf,
            "noncentrality_ci": [_fmt(lower_ncp), _fmt(upper_ncp)]}


def _bootstrap_multigroup_ci(groups, estimators: dict[str, Callable], iterations=500, seed=DEFAULT_SEED):
    """Deterministic within-group percentile bootstrap for multiple effect estimators."""
    if not iterations:
        return {}
    rng = np.random.default_rng(seed)
    collected = {name: [] for name in estimators}
    for _ in range(iterations):
        resampled = [rng.choice(g, size=len(g), replace=True) for g in groups]
        for name, estimator in estimators.items():
            try:
                value = float(estimator(resampled))
                if math.isfinite(value):
                    collected[name].append(value)
            except Exception:
                continue
    output = {}
    for name, values in collected.items():
        if len(values) >= max(20, iterations // 2):
            lo, hi = np.percentile(values, [2.5, 97.5])
            output[name] = {"ci": [_fmt(lo), _fmt(hi)], "method": "within-group bootstrap percentile",
                            "iterations_requested": iterations, "iterations_valid": len(values), "seed": seed}
        else:
            output[name] = None
    return output


def missing_report(rows: list, columns: list, sentinels=None) -> dict:
    """Count NULL/NaN and declared string sentinels without imputing values."""
    tokens = MISSING_STRINGS if sentinels is None else {str(v).strip().lower() for v in sentinels}
    a = np.asarray(rows, dtype=object)
    if a.ndim == 1:
        a = a.reshape(-1, 1)
    if a.shape[1] != len(columns):
        raise ValueError("columns length does not match rows")
    n = a.shape[0]
    out = {"n_rows": n, "sentinels": sorted(tokens), "columns": {}}
    for j, col in enumerate(columns):
        flags = []
        for value in a[:, j]:
            missing = value is None
            if isinstance(value, str):
                missing = value.strip().lower() in tokens
            else:
                try:
                    missing = missing or bool(np.isnan(value))
                except TypeError:
                    pass
            flags.append(missing)
        count = int(sum(flags))
        out["columns"][str(col)] = {"missing": count, "pct": _fmt(100 * count / n) if n else None,
                                      "row_indices_0based": [i for i, v in enumerate(flags) if v]}
    return out


def iqr_outliers(x, k: float = 1.5) -> dict:
    """Tukey fences; flags observations and never removes them."""
    raw = _raw_numeric(x)
    finite_positions = np.where(np.isfinite(raw))[0]
    a = raw[finite_positions]
    counts = {"n_input": int(raw.size), "n_nonfinite_excluded": int((~np.isfinite(raw)).sum())}
    if len(a) == 0:
        return {**counts, "n": 0, "n_outliers": 0, "values": [], "note": "no finite observations"}
    q1, q3 = np.percentile(a, [25, 75])
    iqr = float(q3 - q1)
    lo, hi = float(q1 - k * iqr), float(q3 + k * iqr)
    flags = (a < lo) | (a > hi)
    return {**counts, "n": len(a), "rule": f"Tukey {k}*IQR", "q1": _fmt(q1), "q3": _fmt(q3),
            "iqr": _fmt(iqr), "lower_fence": _fmt(lo), "upper_fence": _fmt(hi),
            "degenerate_iqr": iqr == 0, "n_outliers": int(flags.sum()),
            "values": [_fmt(v) for v in a[flags]],
            "row_indices_0based": finite_positions[flags].astype(int).tolist(),
            "note": "screening flags, not automatic deletion; indices refer to the supplied array"}


def duplicate_report(rows: list) -> dict:
    """Count extra occurrences of exact full-row duplicates, preserving first occurrence."""
    seen = {}
    for row in rows:
        key = json.dumps(list(row), ensure_ascii=False, sort_keys=True, default=str)
        seen[key] = seen.get(key, 0) + 1
    return {"n_rows": len(rows), "n_unique": len(seen),
            "n_duplicate_rows": int(sum(c - 1 for c in seen.values() if c > 1)),
            "rule": "exact full-row match; first occurrence retained"}


def normality(x) -> dict:
    """Normality diagnostic with safe constant/small-sample handling."""
    a, counts = _finite_sample(x)
    n = len(a)
    out = {**counts, "n": n, "normal_at_0.05": False}
    if n == 0:
        return {**out, "note": "no finite observations"}
    out["skewness"] = _fmt(stats.skew(a)) if HAVE_SCIPY and np.ptp(a) > 0 else None
    out["kurtosis_excess"] = _fmt(stats.kurtosis(a, fisher=True)) if HAVE_SCIPY and np.ptp(a) > 0 else None
    if not HAVE_SCIPY:
        return {**out, "note": "scipy unavailable"}
    if np.ptp(a) == 0:
        return {**out, "test": "Shapiro-Wilk not defined", "shapiro_wilk": None,
                "note": "constant sample: normality cannot be established"}
    if n < 3:
        return {**out, "test": "not run", "shapiro_wilk": None,
                "note": "n<3: normality cannot be tested"}
    if n <= 5000:
        W, p = stats.shapiro(a)
        return {**out, "test": "Shapiro-Wilk", "shapiro_wilk": {"W": _fmt(W), "p": _fmt(p)},
                "p": _fmt(p), "normal_at_0.05": bool(p > 0.05)}
    if n >= 8:
        result = stats.normaltest(a)
        return {**out, "test": "D'Agostino-Pearson", "statistic": _fmt(result.statistic),
                "p": _fmt(result.pvalue), "normal_at_0.05": bool(result.pvalue > 0.05),
                "note": "large sample; inspect skewness, QQ plot and robustness, not p alone"}
    return {**out, "note": "n>5000 and n<8 cannot occur; no test selected"}


def variance_homogeneity(groups) -> dict:
    cleaned = [_finite_sample(g)[0] for g in groups]
    ns = [len(g) for g in cleaned]
    variances = [float(np.var(g, ddof=1)) if len(g) >= 2 else None for g in cleaned]
    finite_vars = [v for v in variances if v is not None]
    positive = [v for v in finite_vars if v > 0]
    ratio = max(finite_vars) / min(positive) if positive and min(positive) > 0 else None
    out = {"n_groups": len(cleaned), "group_n": ns,
           "group_var": [_fmt(v) for v in variances],
           "zero_variance_groups": [i for i, v in enumerate(variances) if v == 0],
           "max_min_variance_ratio": _fmt(ratio),
           "max_min_sd_ratio": _fmt(math.sqrt(ratio)) if ratio is not None else None}
    if not HAVE_SCIPY or any(n < 2 for n in ns):
        out.update({"levene": None, "note": "Levene requires scipy and n>=2 per group"})
        return out
    if all(v == 0 for v in finite_vars):
        out.update({"levene": {"statistic": None, "p": None, "homogeneous_at_0.05": False},
                    "equal_var_decision": False,
                    "note": "all within-group variances are zero; Levene test is not estimable"})
        return out
    lev = stats.levene(*cleaned, center="median")
    p = _fmt(lev.pvalue)
    out["levene"] = {"statistic": _fmt(lev.statistic), "p": p,
                     "homogeneous_at_0.05": bool(lev.pvalue > 0.05)}
    out["equal_var_decision"] = bool(lev.pvalue > 0.05)
    out["bartlett"] = None
    if not out["zero_variance_groups"] and all(n >= 2 for n in ns):
        try:
            bar = stats.bartlett(*cleaned)
            out["bartlett"] = {"statistic": _fmt(bar.statistic), "p": _fmt(bar.pvalue)}
        except Exception as exc:
            out["bartlett_note"] = str(exc)
    return out


def _rank_biserial_independent(x, y) -> dict:
    u = float(stats.mannwhitneyu(x, y, alternative="two-sided").statistic)
    r = 2 * u / (len(x) * len(y)) - 1
    return {"name": "rank-biserial correlation", "rank_biserial_r": _fmt(r),
            "definition": "2*U(x,y)/(n_x*n_y)-1; positive means x tends to exceed y",
            "direction": "x>y" if r > 0 else "x<y" if r < 0 else "no directional tendency"}


def _bootstrap_group_ci(x, y, estimator: Callable, iterations=500, seed=DEFAULT_SEED):
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(iterations):
        xb = rng.choice(x, size=len(x), replace=True)
        yb = rng.choice(y, size=len(y), replace=True)
        try:
            value = float(estimator(xb, yb))
            if math.isfinite(value):
                values.append(value)
        except Exception:
            continue
    if len(values) < max(20, iterations // 2):
        return None
    lo, hi = np.percentile(values, [2.5, 97.5])
    return {"ci": [_fmt(lo), _fmt(hi)], "method": "within-group bootstrap percentile",
            "iterations_requested": iterations, "iterations_valid": len(values), "seed": seed}


def _bootstrap_paired_rank_ci(x, y, iterations=500, seed=DEFAULT_SEED):
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(iterations):
        indices = rng.integers(0, len(x), size=len(x))
        differences = x[indices] - y[indices]
        nonzero = differences[differences != 0]
        if len(nonzero) == 0:
            continue
        ranks = stats.rankdata(np.abs(nonzero))
        plus = float(ranks[nonzero > 0].sum())
        minus = float(ranks[nonzero < 0].sum())
        if plus + minus > 0:
            values.append((plus - minus) / (plus + minus))
    if len(values) < max(20, iterations // 2):
        return None
    lo, hi = np.percentile(values, [2.5, 97.5])
    return {"ci": [_fmt(lo), _fmt(hi)], "method": "paired-resampling bootstrap percentile",
            "iterations_requested": iterations, "iterations_valid": len(values), "seed": seed}


def compare_two(x, y, paired: bool = False, bootstrap_iterations: int = 500) -> dict:
    """Two-sample comparison with design-aware filtering, test, effect and interval."""
    if not HAVE_SCIPY:
        return {"error": "scipy unavailable", "method": None, "p": None}
    raw_x, raw_y = _raw_numeric(x), _raw_numeric(y)
    if paired:
        if raw_x.size != raw_y.size:
            return {"error": "paired samples must have equal lengths before filtering",
                    "method": None, "p": None}
        keep = np.isfinite(raw_x) & np.isfinite(raw_y)
        x, y = raw_x[keep], raw_y[keep]
        n = len(x)
        out = {"design": "paired", "n_input_pairs": int(raw_x.size), "n_pairs": n,
               "n_incomplete_pairs_excluded": int((~keep).sum()),
               "mean_x": _fmt(np.mean(x)) if n else None, "mean_y": _fmt(np.mean(y)) if n else None}
        if n < 3:
            return {**out, "method": None, "p": None,
                    "error": "fewer than three complete pairs; report descriptive differences only"}
        diff = x - y
        normal, normal_report = _normal_at_05(diff)
        out["assumption"] = {"normality_of_differences": normal_report,
                             "variance_homogeneity": "not applicable to paired design"}
        mean_diff = float(np.mean(diff))
        if np.all(diff == 0):
            return {**out, "method": "no test: all paired differences are zero", "statistic": None,
                    "df": n - 1, "p": None,
                    "effect": {"name": "Cohen's dz", "cohens_dz": None, "ci95": None},
                    "mean_diff_ci95": {"estimate": 0.0, "ci": [0.0, 0.0], "df": n - 1},
                    "note": "zero variance; inferential p-value not estimable"}
        if n >= 3 and normal:
            result = stats.ttest_rel(x, y)
            sd_diff = float(np.std(diff, ddof=1))
            dz = mean_diff / sd_diff if sd_diff > 0 else None
            se = sd_diff / math.sqrt(n)
            tcrit = float(stats.t.ppf(0.975, n - 1))
            dz_ci = None
            if dz is not None:
                dz_se = math.sqrt(1 / n + dz * dz / (2 * (n - 1)))
                zcrit = float(stats.norm.ppf(0.975))
                dz_ci = [_fmt(dz - zcrit * dz_se), _fmt(dz + zcrit * dz_se)]
            return {**out, "method": "paired t-test", "statistic": _fmt(result.statistic),
                    "p": _fmt(result.pvalue), "p_exact": float(result.pvalue), "significant_0.05": bool(result.pvalue < 0.05), "df": n - 1,
                    "effect": {"name": "Cohen's dz", "cohens_dz": _fmt(dz), "ci95": dz_ci,
                               "ci_method": "normal approximation for standardized paired effect",
                               "direction": "x>y" if mean_diff > 0 else "x<y"},
                    "mean_diff_ci95": {"estimate": _fmt(mean_diff),
                                       "ci": [_fmt(mean_diff - tcrit * se), _fmt(mean_diff + tcrit * se)],
                                       "df": n - 1, "method": "paired Student t"}}
        try:
            result = stats.wilcoxon(x, y, alternative="two-sided", zero_method="wilcox")
        except ValueError as exc:
            return {**out, "method": "Wilcoxon signed-rank", "p": None, "error": str(exc)}
        nonzero = diff[diff != 0]
        ranks = stats.rankdata(np.abs(nonzero))
        w_plus = float(ranks[nonzero > 0].sum())
        w_minus = float(ranks[nonzero < 0].sum())
        denom = w_plus + w_minus
        r = (w_plus - w_minus) / denom if denom > 0 else 0.0
        paired_effect_ci = _bootstrap_paired_rank_ci(x, y, iterations=bootstrap_iterations) if bootstrap_iterations else None
        return {**out, "method": "Wilcoxon signed-rank", "statistic": _fmt(result.statistic),
                "p": _fmt(result.pvalue), "p_exact": float(result.pvalue), "significant_0.05": bool(result.pvalue < 0.05), "df": None,
                "n_nonzero_differences": int(len(nonzero)), "n_zero_differences": int((diff == 0).sum()),
                "zero_method": "wilcox (zero differences removed)", "p_method": "scipy auto (exact or asymptotic)",
                "effect": {"name": "matched-pairs rank-biserial correlation", "rank_biserial_r": _fmt(r),
                           "ci95": paired_effect_ci,
                           "ci_method": "deterministic bootstrap" if paired_effect_ci is not None else None,
                           "direction": "x>y" if r > 0 else "x<y" if r < 0 else "none"},
                "mean_diff_ci95": None,
                "note": "test addresses distribution of paired differences, not a mean-difference CI"}

    x, cx = _finite_sample(raw_x)
    y, cy = _finite_sample(raw_y)
    out = {"design": "independent", "n1": len(x), "n2": len(y),
           "n_nonfinite_excluded": cx["n_nonfinite_excluded"] + cy["n_nonfinite_excluded"],
           "mean1": _fmt(np.mean(x)) if len(x) else None,
           "mean2": _fmt(np.mean(y)) if len(y) else None,
           "sd1": _fmt(np.std(x, ddof=1)) if len(x) > 1 else None,
           "sd2": _fmt(np.std(y, ddof=1)) if len(y) > 1 else None}
    if len(x) < 2 or len(y) < 2:
        return {**out, "method": None, "p": None, "error": "each independent group needs n>=2"}
    normal_x, report_x = _normal_at_05(x)
    normal_y, report_y = _normal_at_05(y)
    variance = variance_homogeneity([x, y])
    lev_p = variance.get("levene", {}).get("p") if variance.get("levene") else None
    equal_var = bool(variance.get("equal_var_decision", False))
    out["normality"] = {"x": report_x, "y": report_y}
    out["shapiro_p"] = [report_x.get("p"), report_y.get("p")]
    out["levene_p"] = lev_p
    out["assumption"] = {"normal": normal_x and normal_y, "equal_var": equal_var,
                         "variance_detail": variance}
    if normal_x and normal_y:
        result = stats.ttest_ind(x, y, equal_var=equal_var)
        df = len(x) + len(y) - 2 if equal_var else _welch_df(x, y)
        out.update({"method": "Student's t-test (equal variances)" if equal_var else "Welch's t-test (unequal variances)",
                    "statistic": _fmt(result.statistic), "p": _fmt(result.pvalue),
                    "significant_0.05": bool(result.pvalue < 0.05), "df": _fmt(df)})
        out["effect"] = cohens_d_ind(x, y)
        out["mean_diff_ci95"] = _mean_difference_ci(x, y, equal_var)
        return out
    result = stats.mannwhitneyu(x, y, alternative="two-sided")
    effect = _rank_biserial_independent(x, y)
    if bootstrap_iterations:
        estimator = lambda a, b: 2 * stats.mannwhitneyu(a, b, alternative="two-sided").statistic / (len(a) * len(b)) - 1
        effect["ci95"] = _bootstrap_group_ci(x, y, estimator, iterations=bootstrap_iterations)
    else:
        effect["ci95"] = None
    out.update({"method": "Mann-Whitney U (Wilcoxon rank-sum)", "statistic": _fmt(result.statistic),
                "p": _fmt(result.pvalue), "p_exact": float(result.pvalue), "significant_0.05": bool(result.pvalue < 0.05),
                "df": None, "effect": effect,
                "median1": _fmt(np.median(x)), "median2": _fmt(np.median(y)),
                "mean_diff_ci95": None,
                "note": "rank test; do not label a mean-difference CI. Use HL/bootstrap interval if requested."})
    return out


def tukey_hsd(groups, names, alpha: float = 0.05) -> list:
    """Tukey-Kramer HSD with studentized-range p-values and simultaneous CIs."""
    if alpha != 0.05:
        raise ValueError("this reporter currently supports alpha=0.05 only, matching ci95 field names")
    cleaned = [_finite_sample(g)[0] for g in groups]
    k = len(cleaned)
    if not HAVE_SCIPY:
        raise RuntimeError("scipy required for Tukey HSD")
    ns = np.array([len(g) for g in cleaned], dtype=float)
    if k < 2 or np.any(ns < 2):
        raise ValueError("Tukey HSD requires at least two groups with n>=2")
    means = np.array([np.mean(g) for g in cleaned])
    df_w = float(np.sum(ns) - k)
    mse = sum((len(g) - 1) * np.var(g, ddof=1) for g in cleaned) / df_w
    if mse <= 0:
        raise ValueError("Tukey HSD requires positive within-group variance")
    q_crit = float(stats.studentized_range.ppf(1 - alpha, k, df_w))
    pairs = []
    for i in range(k):
        for j in range(i + 1, k):
            diff = float(means[i] - means[j])
            se = math.sqrt((mse / 2.0) * (1.0 / ns[i] + 1.0 / ns[j]))
            hsd = q_crit * se
            q = abs(diff) / se
            p = float(stats.studentized_range.sf(q, k, df_w))
            pairs.append({"pair": f"{names[i]} vs {names[j]}", "method": "Tukey-Kramer HSD",
                          "mean_diff": _fmt(diff), "ci95": [_fmt(diff - hsd), _fmt(diff + hsd)],
                          "hsd": _fmt(hsd), "q": _fmt(q), "p": _fmt(p), "p_adj": _fmt(p),
                          "effect_size": cohens_d_ind(cleaned[i], cleaned[j]),
                          "significant_0.05": bool(p < alpha)})
    return pairs


def _dunn_posthoc(groups, names, correction="holm", bootstrap_iterations=0) -> list:
    """Dunn comparisons after Kruskal-Wallis with corrected p and pair effects."""
    k = len(groups)
    all_values = np.concatenate(groups)
    n_total = len(all_values)
    ranks = stats.rankdata(all_values)
    mean_ranks, offset = [], 0
    for group in groups:
        mean_ranks.append(float(np.mean(ranks[offset:offset + len(group)])))
        offset += len(group)
    _, inverse, counts = np.unique(all_values, return_inverse=True, return_counts=True)
    tie_counts = counts[counts > 1]
    tie_term = float(np.sum(tie_counts ** 3 - tie_counts)) / (12 * (n_total - 1)) if n_total > 1 else 0.0
    base_variance = n_total * (n_total + 1) / 12.0 - tie_term
    pairs, raw_p = [], []
    for i in range(k):
        for j in range(i + 1, k):
            se = math.sqrt(base_variance * (1 / len(groups[i]) + 1 / len(groups[j])))
            z = (mean_ranks[i] - mean_ranks[j]) / se if se > 0 else 0.0
            p = float(2 * stats.norm.sf(abs(z)))
            pairs.append({"pair": f"{names[i]} vs {names[j]}", "method": f"Dunn rank comparison ({correction})",
                          "statistic": _fmt(z), "df": None,
                          "effect_size": _rank_biserial_independent(groups[i], groups[j])})
            if bootstrap_iterations:
                estimator = lambda a, b: 2 * stats.mannwhitneyu(a, b, alternative="two-sided").statistic / (len(a) * len(b)) - 1
                pairs[-1]["effect_size"]["ci95"] = _bootstrap_group_ci(
                    groups[i], groups[j], estimator, iterations=bootstrap_iterations)
            else:
                pairs[-1]["effect_size"]["ci95"] = None
            raw_p.append(p)
    adjusted = _holm(raw_p) if correction == "holm" else [min(1.0, p * len(raw_p)) for p in raw_p]
    for pair, raw, adj in zip(pairs, raw_p, adjusted):
        pair.update({"p_raw": _fmt(raw), "p_adj": _fmt(adj), "significant_0.05": bool(adj < 0.05)})
    return pairs


def compare_many(groups, names=None, posthoc_correction="holm", bootstrap_iterations=0) -> dict:
    """k>=3 independent groups with explicit assumption-driven test selection."""
    if not HAVE_SCIPY:
        return {"error": "scipy unavailable", "method": None, "p": None}
    if posthoc_correction not in {"holm", "bonferroni"}:
        raise ValueError("posthoc_correction must be 'holm' or 'bonferroni' for non-Tukey post-hoc tests")
    cleaned = [_finite_sample(g)[0] for g in groups]
    k = len(cleaned)
    names = names or [f"g{i + 1}" for i in range(k)]
    if len(names) != k:
        raise ValueError("names length must match groups")
    out = {"k": k, "n_per_group": [len(g) for g in cleaned],
           "group_mean": [_fmt(np.mean(g)) if len(g) else None for g in cleaned],
           "group_sd": [_fmt(np.std(g, ddof=1)) if len(g) > 1 else None for g in cleaned]}
    if k < 3:
        return {**out, "error": "compare_many requires k>=3; use compare_two for k==2",
                "method": None, "p": None}
    if any(len(g) < 2 for g in cleaned):
        return {**out, "error": "each group needs n>=2; normality needs n>=3",
                "method": None, "p": None}
    normal_reports = [normality(g) for g in cleaned]
    normal = all(r.get("normal_at_0.05", False) for r in normal_reports)
    variance = variance_homogeneity(cleaned)
    lev_p = variance["levene"]["p"] if variance.get("levene") else None
    equal_var = bool(variance.get("equal_var_decision", False))
    out["assumption"] = {"all_normal": normal, "equal_var": equal_var, "levene_p": lev_p,
                         "normality_per_group": normal_reports, "variance_detail": variance}
    out["effect"] = eta_squared(cleaned)
    if normal and equal_var:
        result = stats.f_oneway(*cleaned)
        out.update({"method": "one-way ANOVA", "statistic": _fmt(result.statistic),
                    "p": _fmt(result.pvalue), "p_exact": float(result.pvalue), "significant_0.05": bool(result.pvalue < 0.05), "df_between": k - 1,
                    "df_within": sum(len(g) for g in cleaned) - k})
    elif normal:
        ns = np.array([len(g) for g in cleaned], dtype=float)
        means = np.array([np.mean(g) for g in cleaned])
        variances = np.array([np.var(g, ddof=1) for g in cleaned])
        if np.any(variances <= 0):
            return {**out, "method": "Welch's ANOVA", "p": None,
                    "error": "Welch ANOVA undefined with a zero-variance group; inspect data or use a rank/robust method"}
        weights = ns / variances
        weighted_mean = float(np.sum(weights * means) / np.sum(weights))
        numerator = float(np.sum(weights * (means - weighted_mean) ** 2) / (k - 1))
        lam = float(np.sum((1 - weights / np.sum(weights)) ** 2 / (ns - 1)))
        if lam <= 0:
            return {**out, "method": "Welch's ANOVA", "p": None, "error": "invalid Welch correction"}
        denominator = 1 + 2 * (k - 2) / (k ** 2 - 1) * lam
        f_value = numerator / denominator
        df2 = (k ** 2 - 1) / (3 * lam)
        p_welch = float(stats.f.sf(f_value, k - 1, df2))
        out.update({"method": "Welch's ANOVA", "statistic": _fmt(f_value),
                    "p": _fmt(p_welch), "p_exact": p_welch, "significant_0.05": bool(p_welch < 0.05), "df_between": k - 1,
                    "df_within": _fmt(df2)})
        out["effect"]["note"] = "classical eta/omega shown descriptively; omnibus test is Welch ANOVA"
    else:
        try:
            result = stats.kruskal(*cleaned)
        except ValueError as exc:
            return {**out, "method": "Kruskal-Wallis H", "p": None, "error": str(exc)}
        n_total = sum(len(g) for g in cleaned)
        eta_h = (result.statistic - k + 1) / (n_total - k) if n_total > k else None
        out.update({"method": "Kruskal-Wallis H", "statistic": _fmt(result.statistic),
                    "p": _fmt(result.pvalue), "p_exact": float(result.pvalue), "significant_0.05": bool(result.pvalue < 0.05), "df": k - 1,
                    "df_between": k - 1, "df_within": n_total - k})
        out["effect"] = {"name": "eta squared based on H", "eta_squared_H": _fmt(eta_h),
                         "formula": "(H-k+1)/(N-k)", "ci95": None}
    # Effect-size uncertainty is tied to the reported estimator and method.
    if out.get("method") == "one-way ANOVA":
        eta_ci = _noncentral_f_eta_ci(float(result.statistic), k - 1,
                                     sum(len(g) for g in cleaned) - k)
        out["effect"]["ci95_eta_squared"] = eta_ci
        out["effect"]["ci95"] = eta_ci
    if bootstrap_iterations:
        if normal:
            estimators = {
                "eta_squared": lambda resampled: eta_squared(resampled)["eta_squared"],
                "omega_squared": lambda resampled: eta_squared(resampled)["omega_squared"],
            }
        else:
            def eta_h_estimator(resampled):
                h = stats.kruskal(*resampled).statistic
                return (h - k + 1) / (sum(len(g) for g in resampled) - k)
            estimators = {"eta_squared_H": eta_h_estimator}
        bootstrap_cis = _bootstrap_multigroup_ci(cleaned, estimators, iterations=bootstrap_iterations)
        out["effect"]["bootstrap_ci95"] = bootstrap_cis
        if out["effect"].get("ci95") is None:
            primary_name = "eta_squared_H" if not normal else "eta_squared"
            out["effect"]["ci95"] = bootstrap_cis.get(primary_name)
    if not normal:
        out["pairwise"] = _dunn_posthoc(cleaned, names, correction=posthoc_correction,
                                        bootstrap_iterations=bootstrap_iterations)
    elif equal_var:
        out["pairwise"] = tukey_hsd(cleaned, names)
    else:
        pairs, raw_p = [], []
        for i in range(k):
            for j in range(i + 1, k):
                result = stats.ttest_ind(cleaned[i], cleaned[j], equal_var=False)
                df = _welch_df(cleaned[i], cleaned[j])
                pairs.append({"pair": f"{names[i]} vs {names[j]}", "method": f"Welch t ({posthoc_correction})",
                              "statistic": _fmt(result.statistic), "df": _fmt(df),
                              "mean_diff_ci95": _mean_difference_ci(cleaned[i], cleaned[j], equal_var=False),
                              "effect_size": cohens_d_ind(cleaned[i], cleaned[j])})
                raw_p.append(float(result.pvalue))
        adjusted = _holm(raw_p) if posthoc_correction == "holm" else [min(1.0, p * len(raw_p)) for p in raw_p]
        for pair, raw, adj in zip(pairs, raw_p, adjusted):
            pair.update({"p_raw": _fmt(raw), "p_adj": _fmt(adj), "significant_0.05": bool(adj < 0.05)})
        out["pairwise"] = pairs
    return out


def categorical_association(x, y, bootstrap_iterations=200) -> dict:
    """Categorical association with sparse-table safeguards and noncentral-chi-square V CI."""
    if not HAVE_SCIPY:
        return {"error": "scipy unavailable", "method": None, "p": None}
    raw_x, raw_y = list(x), list(y)
    if len(raw_x) != len(raw_y):
        return {"error": "categorical inputs must have equal lengths", "method": None, "p": None}
    def present(value):
        if value is None:
            return False
        if isinstance(value, str):
            return value.strip().lower() not in MISSING_STRINGS
        try:
            return not bool(np.isnan(value))
        except TypeError:
            return True
    pairs = [(a, b) for a, b in zip(raw_x, raw_y) if present(a) and present(b)]
    out = {"design": "categorical_association", "n_input": len(raw_x), "n_complete": len(pairs),
           "n_incomplete_excluded": len(raw_x) - len(pairs)}
    if len(pairs) < 3:
        return {**out, "method": None, "p": None, "error": "fewer than three complete categorical pairs"}
    x_levels, y_levels = sorted({str(a) for a, _ in pairs}), sorted({str(b) for _, b in pairs})
    if len(x_levels) < 2 or len(y_levels) < 2:
        return {**out, "method": None, "p": None, "error": "association requires at least two levels per variable"}
    if len(x_levels) > 30 or len(y_levels) > 30:
        return {**out, "method": None, "p": None, "error": "more than 30 levels; aggregate or prespecify categories"}
    x_index, y_index = {v: i for i, v in enumerate(x_levels)}, {v: i for i, v in enumerate(y_levels)}
    table = np.zeros((len(x_levels), len(y_levels)), dtype=int)
    for a, b in pairs:
        table[x_index[str(a)], y_index[str(b)]] += 1
    chi2_raw, _, df_effect, expected = stats.chi2_contingency(table, correction=False)
    sparse = bool(np.any(expected < 1) or np.mean(expected < 5) > 0.2)
    use_fisher = table.shape == (2, 2) and sparse
    monte_carlo = None
    if use_fisher:
        odds_ratio, p_value = stats.fisher_exact(table, alternative="two-sided")
        statistic, statistic_name, method, df = float(chi2_raw), "uncorrected Pearson chi-square (Fisher p)", "Fisher exact", None
    elif sparse:
        rng = np.random.default_rng(DEFAULT_SEED)
        y_values = np.asarray([str(b) for _, b in pairs], dtype=object)
        x_values = [str(a) for a, _ in pairs]
        iterations = max(2000, int(bootstrap_iterations or 0))
        exceed = 0
        with np.errstate(divide="ignore", invalid="ignore"):
            for _ in range(iterations):
                permuted = rng.permutation(y_values)
                boot = np.zeros_like(table)
                for a, b in zip(x_values, permuted):
                    boot[x_index[a], y_index[b]] += 1
                value = float(np.sum((boot - expected) ** 2 / expected))
                exceed += value >= float(chi2_raw) - 1e-12
        p_value = (exceed + 1) / (iterations + 1)
        statistic, statistic_name, method, df = float(chi2_raw), "Pearson chi-square", "Chi-square Monte Carlo permutation", df_effect
        monte_carlo = {"iterations": iterations, "seed": DEFAULT_SEED, "exceedances": int(exceed)}
    else:
        correction = table.shape == (2, 2)
        chi2, p_value, df, expected = stats.chi2_contingency(table, correction=correction)
        statistic, statistic_name = float(chi2), "chi-square"
        method = "Chi-square with Yates correction" if correction else "Chi-square independence"
    denom = len(pairs) * min(table.shape[0] - 1, table.shape[1] - 1)
    cramer_v = math.sqrt(float(chi2_raw) / denom) if denom > 0 else None
    ci = None
    if cramer_v is not None and df_effect > 0:
        observed = float(chi2_raw)
        if observed <= 0:
            ci = {"ci": [0.0, 1.0], "method": "conservative bounded interval; noncentral inversion undefined at zero",
                  "df": df_effect, "noncentrality_ci": None}
        else:
            def solve_ncp(target):
                low, high = 0.0, 1.0
                while stats.ncx2.cdf(observed, df_effect, high) > target and high < 1e10:
                    high *= 2
                for _ in range(80):
                    middle = (low + high) / 2
                    if stats.ncx2.cdf(observed, df_effect, middle) > target:
                        low = middle
                    else:
                        high = middle
                return (low + high) / 2
            lower_ncp = solve_ncp(0.975) if stats.ncx2.cdf(observed, df_effect, 0) > 0.975 else 0.0
            upper_ncp = solve_ncp(0.025)
            lower = min(1.0, math.sqrt(lower_ncp / denom))
            upper = min(1.0, math.sqrt(upper_ncp / denom))
            ci = {"ci": [_fmt(lower), _fmt(upper)], "method": "noncentral chi-square inversion (asymptotic), bounded to [0,1]",
                  "df": df_effect, "noncentrality_ci": [_fmt(lower_ncp), _fmt(upper_ncp)]}
    return {**out, "method": method, "statistic": _fmt(statistic), "statistic_name": statistic_name,
            "odds_ratio": _fmt(odds_ratio) if use_fisher else None,
            "p": _fmt(p_value), "p_exact": float(p_value), "significant_0.05": bool(p_value < 0.05), "df": df,
            "monte_carlo": monte_carlo,
            "contingency": {"x_levels": x_levels, "y_levels": y_levels, "counts": table.tolist(),
                            "expected": expected.tolist(), "min_expected": _fmt(expected.min()), "sparse": sparse},
            "effect": {"name": "Cramer's V", "value": _fmt(cramer_v), "ci95": ci,
                       "ci_method": "noncentral chi-square inversion" if ci else None,
                       "direction": "nonnegative association strength; inspect contingency proportions"},
            "note": "p-value and effect-interval methods may differ; see method, monte_carlo and ci_method"}


def pearson_or_spearman(x, y) -> dict:
    """Correlation after complete-pair filtering, with Fisher-z interval."""
    if not HAVE_SCIPY:
        return {"error": "scipy unavailable", "method": None, "p": None}
    raw_x, raw_y = _raw_numeric(x), _raw_numeric(y)
    if raw_x.size != raw_y.size:
        return {"error": "correlation inputs must have equal lengths", "method": None, "p": None}
    keep = np.isfinite(raw_x) & np.isfinite(raw_y)
    x, y = raw_x[keep], raw_y[keep]
    n = len(x)
    out = {"n_input_pairs": int(raw_x.size), "n": n,
           "n_incomplete_pairs_excluded": int((~keep).sum())}
    if n < 3:
        return {**out, "error": "need at least three complete pairs", "method": None, "p": None}
    if np.ptp(x) == 0 or np.ptp(y) == 0:
        return {**out, "error": "correlation undefined for a constant variable", "method": None, "p": None}
    nx, ny = normality(x), normality(y)
    use_pearson = nx.get("normal_at_0.05", False) and ny.get("normal_at_0.05", False)
    result = stats.pearsonr(x, y) if use_pearson else stats.spearmanr(x, y)
    r = float(result.statistic)
    ci = None
    if n > 3 and abs(r) < 1:
        z = np.arctanh(r)
        half = float(stats.norm.ppf(0.975)) / math.sqrt(n - 3)
        ci = [_fmt(np.tanh(z - half)), _fmt(np.tanh(z + half))]
    return {**out, "method": "Pearson" if use_pearson else "Spearman", "r": _fmt(r),
            "p": _fmt(result.pvalue), "p_exact": float(result.pvalue),
            "significant_0.05": bool(result.pvalue < 0.05), "df": n - 2 if use_pearson else None,
            "effect": {"name": "Pearson r" if use_pearson else "Spearman rho", "value": _fmt(r),
                       "ci95": ci, "ci_method": "Fisher z" if use_pearson else "Fisher z approximation for Spearman",
                       "ci_note": None if ci is not None else "Fisher-z CI requires n>3 and |r|<1; use a dedicated/bootstrap interval otherwise",
                       "direction": "positive" if r > 0 else "negative" if r < 0 else "none"},
            "normal": use_pearson, "normality": {"x": nx, "y": ny}}


def describe(x, name: str = "x", unit: str = "") -> dict:
    """Descriptive statistics; quantiles use NumPy's linear interpolation rule."""
    a, counts = _finite_sample(x)
    n = len(a)
    base = {"variable": name, "kind": "numeric", "unit": unit, **counts, "n": n,
            "quantile_method": "linear", "ddof": 1}
    if n == 0:
        return {**base, "mean": None, "median": None, "sd": None, "min": None,
                "q1": None, "q3": None, "max": None, "iqr": None, "skewness": None,
                "kurtosis_excess": None, "note": "no finite observations"}
    q0, q1, med, q3, q4 = np.percentile(a, [0, 25, 50, 75, 100])
    interval = mean_ci(a)
    return {**base, "mean": _fmt(np.mean(a)), "mean_ci95": interval.get("ci95"),
            "median": _fmt(med),
            "sd": _fmt(np.std(a, ddof=1)) if n > 1 else None, "min": _fmt(q0),
            "q1": _fmt(q1), "q3": _fmt(q3), "max": _fmt(q4), "iqr": _fmt(q3 - q1),
            "skewness": _fmt(stats.skew(a)) if HAVE_SCIPY and n > 2 and np.ptp(a) > 0 else None,
            "kurtosis_excess": _fmt(stats.kurtosis(a, fisher=True)) if HAVE_SCIPY and n > 3 and np.ptp(a) > 0 else None}


if __name__ == "__main__":
    print(json.dumps(compare_two([1, 2, 3, 4], [3, 4, 5, 6]), ensure_ascii=False, indent=2))
    print(json.dumps(compare_many([[1, 2, 3, 4], [3, 4, 5, 6], [5, 6, 7, 8]]),
                     ensure_ascii=False, indent=2))
