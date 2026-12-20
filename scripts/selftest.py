#!/usr/bin/env python3
"""selftest.py — self-check for skill/scripts/statskit.py.

Run:  python scripts/selftest.py        (from the skill/ directory)
Exit code 0 = all checks pass; 1 = at least one check failed.

The checks verify arithmetic against hand-computed values, known statistical
identities, and edge cases. They do NOT encode answers to any fixed challenge
case; they validate the reusable toolkit itself.
"""
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import numpy as np
import statskit as S

PASS = 0
FAIL = 0
MESSAGES = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        MESSAGES.append(f"FAIL: {name} {detail}")


def approx(a, b, tol=0.005):
    """Relative tolerance: statskit rounds to 4 significant digits via _fmt."""
    if a is None or b is None:
        return a is None and b is None
    a, b = float(a), float(b)
    return abs(a - b) <= max(tol, tol * max(abs(a), abs(b)))


# 1. Cohen's d / Hedges g (hand-computed)
d = S.cohens_d_ind([1, 2, 3, 4], [3, 4, 5, 6])
check("cohens_d value", approx(d["d"], -1.549193), str(d))
check("hedges_g value", approx(d["hedges_g"], -1.347151), str(d))
check("cohens_d pooled_sd", approx(d["pooled_sd"], 1.290994), str(d))

# 2. eta-squared / omega-squared (hand-computed: SSB=8, SSW=10, SST=18)
e = S.eta_squared([[1, 2, 3, 4], [3, 4, 5, 6]])
check("eta_squared", approx(e["eta_squared"], 0.444444), str(e))
check("omega_squared", approx(e["omega_squared"], 0.322034), str(e))

# 3. eta^2 = point-biserial r^2 for two groups (identity)
check("eta2 equals r2 for 2 groups",
      approx(e["eta_squared"], 8.0 / 18.0), str(e))

# 4. Student's t (equal variances): [1,2,3,4] vs [3,4,5,6] -> t = -2.190890, df=6, p=0.070988
t = S.compare_two([1, 2, 3, 4], [3, 4, 5, 6])
check("ttest statistic", approx(t["statistic"], -2.190890), str(t))
check("ttest df", t["df"] == 6, str(t))
check("ttest p", approx(t["p"], 0.070988), str(t))  # two-sided, cross-checked with scipy

# 5. IQR outlier detection
o = S.iqr_outliers([1, 2, 3, 4, 100])
check("iqr n_outliers", o["n_outliers"] == 1, str(o))
check("iqr value", o["values"] == [100.0], str(o))

# 6. duplicate detection
du = S.duplicate_report([[1, 2], [1, 2], [3, 4]])
check("duplicate n_duplicate_rows", du["n_duplicate_rows"] == 1, str(du))
check("duplicate n_unique", du["n_unique"] == 2, str(du))

# 7. missing report
mr = S.missing_report([["a", ""], ["b", "1"], [None, "2"]], ["x", "y"])
check("missing col x", mr["columns"]["x"]["missing"] == 1, str(mr))
check("missing col y", mr["columns"]["y"]["missing"] == 1, str(mr))

# 8. Tukey HSD: 3 well-separated groups should be pairwise significant
g3 = [[1.0, 2.0, 1.5, 2.5], [10.0, 11.0, 10.5, 11.5], [20.0, 21.0, 20.5, 21.5]]
hsd = S.tukey_hsd(g3, ["a", "b", "c"])
check("tukey all significant", all(p["significant_0.05"] for p in hsd), str(hsd))
check("tukey 3 pairs", len(hsd) == 3, str(hsd))

# 9. compare_many routes to ANOVA for normal/equal-var-ish separated groups
cm = S.compare_many(g3, ["a", "b", "c"])
check("compare_many returns method", "method" in cm, str(cm))
check("compare_many effect eta2 near 1", cm["effect"]["eta_squared"] is not None and
      float(cm["effect"]["eta_squared"]) > 0.9, str(cm.get("effect")))

# 10. Holm correction monotonic and bounded
hp = S._holm([0.01, 0.02, 0.03])
check("holm bounded", all(0.0 <= p <= 1.0 for p in hp), str(hp))
check("holm order", hp[0] <= hp[1] <= hp[2], str(hp))

# 11. Welch df for equal variances equals n1+n2-2
wdf = S._welch_df(np.array([1.0, 2, 3, 4]), np.array([3.0, 4, 5, 6]))
check("welch df equal-var case", approx(wdf, 6.0), str(wdf))

# 12. edge cases: both groups zero-variance -> pooled SD zero -> effect size undefined, no crash
d0 = S.cohens_d_ind([1, 1, 1], [2, 2, 2])
check("cohens_d zero-pooled handled", d0["d"] is None, str(d0))

# 13. compare_two on identical groups -> t ~ 0, p ~ 1
tid = S.compare_two([1, 2, 3, 4, 5], [1, 2, 3, 4, 5])
check("identical groups p near 1", tid["p"] is not None and float(tid["p"]) > 0.9, str(tid))

# 14. descriptive stats
ds = S.describe([1, 2, 3, 4, 5], name="x", unit="mg")
check("describe mean", approx(ds["mean"], 3.0), str(ds))
check("describe q1", approx(ds["q1"], 2.0), str(ds))
check("describe iqr", approx(ds["iqr"], 2.0), str(ds))

print(f"\nselftest: {PASS} passed, {FAIL} failed")
for m in MESSAGES:
    print(m)
sys.exit(0 if FAIL == 0 else 1)
