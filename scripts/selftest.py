#!/usr/bin/env python3
"""Offline regression tests for statskit.py; contains no fixed-case answers.

Run from the skill directory:  python scripts/selftest.py
Exit 0 means every check passed. Requires numpy and scipy.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from scipy import stats
import statskit as S

PASS = 0
FAIL = 0
MESSAGES = []


def check(name, condition, detail=""):
    global PASS, FAIL
    if condition:
        PASS += 1
    else:
        FAIL += 1
        MESSAGES.append(f"FAIL: {name} {detail}")


def approx(a, b, tol=0.005):
    if a is None or b is None:
        return a is None and b is None
    a, b = float(a), float(b)
    return abs(a - b) <= max(tol, tol * max(abs(a), abs(b)))


# Descriptive arithmetic and explicit missingness.
d = S.describe([1, 2, 3, 4, 5], name="x", unit="mg")
check("describe mean", approx(d["mean"], 3.0), str(d))
check("describe q1", approx(d["q1"], 2.0), str(d))
check("describe iqr", approx(d["iqr"], 2.0), str(d))
check("describe ddof=1", approx(d["sd"], math.sqrt(2.5)), str(d))
check("describe empty", S.describe([])["n"] == 0)
check("describe nonfinite count", S.describe([1, np.nan, np.inf, 2])["n_nonfinite_excluded"] == 2)

# Independent standardized effects (hand-computed values).
e = S.cohens_d_ind([1, 2, 3, 4], [3, 4, 5, 6])
check("Cohen d", approx(e["d"], -1.549193), str(e))
check("Hedges g", approx(e["hedges_g"], -1.347151), str(e))
check("pooled sd", approx(e["pooled_sd"], 1.290994), str(e))
check("zero pooled SD", S.cohens_d_ind([1, 1, 1], [2, 2, 2])["d"] is None)
check("small group handled", S.cohens_d_ind([1], [2, 3])["d"] is None)

eta = S.eta_squared([[1, 2, 3, 4], [3, 4, 5, 6]])
check("eta squared", approx(eta["eta_squared"], 8 / 18), str(eta))
check("omega squared", approx(eta["omega_squared"], 0.3220339), str(eta))
check("eta identity", approx(eta["eta_squared"], 8 / 18), str(eta))

# Independent t-test and CI against scipy.
t = S.compare_two([1, 2, 3, 4], [3, 4, 5, 6], bootstrap_iterations=0)
ref_t = stats.ttest_ind([1, 2, 3, 4], [3, 4, 5, 6], equal_var=True)
check("Student t statistic", approx(t["statistic"], ref_t.statistic), str(t))
check("Student t df", t["df"] == 6, str(t))
check("Student t p", approx(t["p"], ref_t.pvalue), str(t))
check("Student mean-diff CI exists", t["mean_diff_ci95"]["ci"] is not None)

# Tukey-Kramer p-values and intervals against scipy's independent implementation.
g3 = [np.array([1.0, 2.0, 1.5, 2.5]), np.array([10.0, 11.0, 10.5, 11.5]),
      np.array([20.0, 21.0, 20.5, 21.5])]
hsd = S.tukey_hsd(g3, ["a", "b", "c"])
ref_hsd = stats.tukey_hsd(*g3)
check("Tukey three pairs", len(hsd) == 3)
check("Tukey p01", approx(hsd[0]["p"], ref_hsd.pvalue[0, 1], 1e-5), str(hsd[0]))
check("Tukey p02", approx(hsd[1]["p"], ref_hsd.pvalue[0, 2], 1e-5), str(hsd[1]))
check("Tukey p12", approx(hsd[2]["p"], ref_hsd.pvalue[1, 2], 1e-5), str(hsd[2]))
check("Tukey CI01 low", approx(hsd[0]["ci95"][0], ref_hsd.confidence_interval().low[0, 1], 1e-5))
check("Tukey all separated", all(p["significant_0.05"] for p in hsd))

# Multiplicity and rank post-hoc.
check("Holm cumulative maximum", np.allclose(S._holm([0.01, 0.02, 0.03]), [0.03, 0.04, 0.04]), str(S._holm([0.01, 0.02, 0.03])))
check("Holm Bonferroni smallest", approx(S._holm([0.04, 0.02, 0.03])[1], 0.06))
check("Holm bounds", all(0 <= p <= 1 for p in S._holm([0.0, 0.5, 1.0])))
cm = S.compare_many(g3, ["a", "b", "c"])
check("compare_many method", cm.get("method") is not None, str(cm))
check("compare_many eta large", float(cm["effect"]["eta_squared"]) > 0.9, str(cm["effect"]))

# Data-quality screening.
outlier = S.iqr_outliers([1, 2, 3, 4, 100])
check("IQR outlier count", outlier["n_outliers"] == 1, str(outlier))
check("IQR outlier value", outlier["values"] == [100.0], str(outlier))
check("IQR empty", S.iqr_outliers([])["n_outliers"] == 0)
dup = S.duplicate_report([[1, 2], [1, 2], [3, 4]])
check("duplicate extra rows", dup["n_duplicate_rows"] == 1, str(dup))
check("duplicate unique rows", dup["n_unique"] == 2, str(dup))
missing = S.missing_report([["a", ""], ["b", "NA"], [None, "2"]], ["x", "y"])
check("missing None", missing["columns"]["x"]["missing"] == 1, str(missing))
check("missing sentinel", missing["columns"]["y"]["missing"] == 2, str(missing))
check("missing not zero", S.missing_report([[0], [1]], ["x"])["columns"]["x"]["missing"] == 0)

# Paired data: filter pairs jointly and test differences, not original marginals.
rng = np.random.default_rng(42)
before = rng.normal(10, 2, 40)
after = before + rng.normal(-1, 0.8, 40)
paired = S.compare_two(before, after, paired=True)
ref_paired = stats.ttest_rel(before, after)
check("paired normal uses t", paired["method"] == "paired t-test", str(paired))
check("paired t p", approx(paired["p"], ref_paired.pvalue), str(paired))
check("paired df", paired["df"] == 39, str(paired))
paired_missing = S.compare_two([1, 2, np.nan, 4, 5], [2, np.nan, 1, 5, 6], paired=True)
check("paired joint filtering", paired_missing["n_pairs"] == 3 and paired_missing["n_incomplete_pairs_excluded"] == 2, str(paired_missing))
paired_bad_length = S.compare_two([1, 2], [1], paired=True)
check("paired unequal input error", "error" in paired_bad_length)
paired_skew = S.compare_two([10, 12, 9, 11, 13, 12], [9, 10.5, 9.5, 10, 11.5, 11], paired=True)
check("paired nonnormal uses Wilcoxon", paired_skew["method"] == "Wilcoxon signed-rank", str(paired_skew))
paired_zero = S.compare_two([1, 2, 3], [1, 2, 3], paired=True)
check("paired all-zero no fake p", paired_zero["p"] is None and paired_zero["effect"]["cohens_dz"] is None)

# Correlation: complete pairs and constant/length safeguards.
xr = np.arange(1.0, 11.0)
yr = np.array([2.1, 4.0, 6.2, 8.1, 10.0, 12.2, 14.0, 16.1, 18.2, 20.0])
corr = S.pearson_or_spearman(xr, yr)
check("Pearson r", corr["method"] == "Pearson" and float(corr["r"]) > 0.99, str(corr))
check("Pearson CI", corr["effect"]["ci95"] is not None)
corr_missing = S.pearson_or_spearman([1, 2, np.nan, 4, 5], [2, np.nan, 1, 5, 6])
check("correlation joint filtering", corr_missing["n"] == 3 and corr_missing["n_incomplete_pairs_excluded"] == 2, str(corr_missing))
check("correlation unequal input error", "error" in S.pearson_or_spearman([1, 2], [1]))
check("correlation constant error", "error" in S.pearson_or_spearman([1, 1, 1], [1, 2, 3]))

# Degenerate samples and non-parametric effect direction.
check("constant normality no crash", S.normality([1, 1, 1])["normal_at_0.05"] is False)
check("n<3 normality reported", S.normality([1, 2])["shapiro_wilk"] is None)
rank_effect = S.compare_two([8, 9, 10, 11, 100], [1, 2, 3, 4, 5], bootstrap_iterations=0)
check("rank effect positive x>y", float(rank_effect["effect"]["rank_biserial_r"]) > 0, str(rank_effect))
check("rank test no mean CI mislabel", rank_effect["mean_diff_ci95"] is None)
check("zero-variance group no crash", "method" in S.compare_two([5, 5, 5], [1, 2, 3], bootstrap_iterations=0))
check("identical independent groups no crash", "method" in S.compare_two([1, 2, 3, 4], [1, 2, 3, 4], bootstrap_iterations=0))
check("many zero variance no crash", "method" in S.compare_many([[1, 1, 1], [2, 2, 2], [3, 3, 3]]))

# Categorical association, including Fisher with an infinite odds ratio.
cat_x = ["A"] * 20 + ["B"] * 20
cat_y = ["yes"] * 14 + ["no"] * 6 + ["yes"] * 6 + ["no"] * 14
cat = S.categorical_association(cat_x, cat_y, bootstrap_iterations=50)
expected_table = np.array([[6, 14], [14, 6]])
chi_yates = stats.chi2_contingency(expected_table, correction=True)
check("categorical chi-square p matches scipy", abs(cat["p"] - chi_yates.pvalue) < 1e-6)
chi_plain = float(stats.chi2_contingency(expected_table, correction=False)[0])
check("Cramer's V reference", abs(cat["effect"]["value"] - math.sqrt(chi_plain / 40)) < 1e-6)
check("categorical noncentral CI", cat["effect"]["ci95"]["method"].startswith("noncentral chi-square"))
fisher = S.categorical_association(["A"] * 5 + ["B"] * 5, ["no"] * 5 + ["yes"] * 5, bootstrap_iterations=0)
check("Fisher infinite odds ratio safe", fisher["method"] == "Fisher exact" and fisher["odds_ratio"] is None
      and math.isfinite(fisher["statistic"]))
cat_missing = S.categorical_association(["A", None, "B", "A", "B"], ["yes", "no", "no", None, "yes"], bootstrap_iterations=0)
check("categorical joint missing count", cat_missing["n_complete"] == 3 and cat_missing["n_incomplete_excluded"] == 2)
null_cat = S.categorical_association(["A", "A", "B", "B"] * 5, ["yes", "no"] * 10, bootstrap_iterations=0)
check("null Cramer's V CI starts at zero", null_cat["effect"]["value"] == 0 and null_cat["effect"]["ci95"]["ci"][0] == 0)
check("categorical unequal lengths rejected", "equal lengths" in S.categorical_association([1, 2], [1], 0)["error"])
sparse_cat = S.categorical_association(["A"] * 4 + ["B"] * 4 + ["C"] * 4,
                                       ["u", "v", "w"] * 4, bootstrap_iterations=20)
check("sparse RxC uses Monte Carlo", sparse_cat["method"] == "Chi-square Monte Carlo permutation"
      and sparse_cat["monte_carlo"]["iterations"] == 2000)

# All public return objects must be JSON serializable and deterministic.
for name, obj in [("two", t), ("many", cm), ("paired", paired), ("corr", corr)]:
    try:
        json.dumps(obj, allow_nan=False)
        check(f"JSON strict {name}", True)
    except (TypeError, ValueError) as exc:
        check(f"JSON strict {name}", False, str(exc))
check("bootstrap deterministic", S.compare_two([1, 2, 4, 8, 16], [1, 3, 3, 5, 20], bootstrap_iterations=50)["effect"]["ci95"] == S.compare_two([1, 2, 4, 8, 16], [1, 3, 3, 5, 20], bootstrap_iterations=50)["effect"]["ci95"])

print(f"\nselftest: {PASS} passed, {FAIL} failed")
for message in MESSAGES:
    print(message)
sys.exit(0 if FAIL == 0 else 1)
