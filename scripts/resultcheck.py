#!/usr/bin/env python3
"""Independent structural, numerical, plan-coverage and artifact validator.

python scripts/resultcheck.py /app/output/result.json \
  --case /input/case.json --plan /app/output/analysis_plan.json --strict
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path

REQUIRED = ("case_id", "status", "summary", "data_quality", "descriptive", "assumptions",
            "inference", "effect_size", "confidence_intervals", "interpretation", "sources",
            "uncertainty", "change_records", "reproducibility")
OBJECT_SECTIONS = ("input", "summary", "data_quality", "descriptive", "assumptions", "inference",
                   "effect_size", "confidence_intervals", "reproducibility")
EFFECT_VALUES = ("d", "hedges_g", "cohens_dz", "rank_biserial_r", "eta_squared",
                 "omega_squared", "eta_squared_H", "value", "r")
EFFECT_CIS = ("ci95", "ci95_d", "ci95_hedges_g", "ci95_eta_squared", "bootstrap_ci95")


def reject_constant(value):
    raise ValueError(f"non-standard JSON numeric constant: {value}")


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def valid_interval(value):
    if isinstance(value, dict):
        if "ci" in value:
            return valid_interval(value["ci"])
        return any(valid_interval(v) for v in value.values() if isinstance(v, (dict, list)))
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            lo, hi = float(value[0]), float(value[1])
            return math.isfinite(lo) and math.isfinite(hi) and lo <= hi
        except (TypeError, ValueError):
            return False
    return False


def effect_complete(effect):
    return isinstance(effect, dict) and any(effect.get(k) is not None for k in EFFECT_VALUES) and any(
        valid_interval(effect.get(k)) for k in EFFECT_CIS)


def contract_fields(contract):
    fields = []
    def parse(obj, direct=False):
        if isinstance(obj, str): fields.append(obj)
        elif isinstance(obj, list):
            for item in obj: parse(item)
        elif isinstance(obj, dict):
            for marker in ("name", "field", "key"):
                if isinstance(obj.get(marker), str) and len(obj) <= 8:
                    fields.append(obj[marker]); return
            recognized = False
            for key in ("required", "required_fields"):
                if key in obj: parse(obj[key]); recognized = True
            for key in ("fields", "properties"):
                if key in obj:
                    recognized = True
                    if isinstance(obj[key], dict): fields.extend(map(str, obj[key]))
                    else: parse(obj[key])
            if direct and not recognized:
                for key, value in obj.items():
                    if key not in {"title", "description", "type", "version", "schema", "additionalProperties"} and isinstance(value, (dict, list, str)):
                        fields.append(str(key))
    parse(contract, True)
    return list(dict.fromkeys(fields))


def planned_specs(plan):
    specs = []
    for index, spec in enumerate(plan.get("analyses", [])):
        design, base = spec.get("design"), spec.get("id", f"analysis_{index+1}")
        if design == "independent":
            outcomes = spec.get("outcomes") or ([spec["outcome"]] if spec.get("outcome") else [])
            for outcome in outcomes:
                specs.append({**spec, "id": base if len(outcomes) == 1 else f"{base}:{outcome}", "outcome": outcome})
        elif design in {"paired", "correlation", "categorical"}:
            pairs = spec.get("pairs") or ([{"x": spec["x"], "y": spec["y"]}] if spec.get("x") and spec.get("y") else [])
            for i, pair in enumerate(pairs):
                specs.append({**spec, **pair, "id": pair.get("id", base if len(pairs) == 1 else f"{base}:{i+1}")})
        elif design == "descriptive":
            specs.append({**spec, "id": base})
    return specs


def planned_ids(plan):
    return [spec["id"] for spec in planned_specs(plan)]


def safe_name(value):
    import re
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def figure_filename(analysis_id):
    prefix = safe_name(analysis_id)[:48] or "analysis"
    digest = hashlib.sha256(analysis_id.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}.png"


def validate(path: Path, case_path=None, plan_path=None):
    errors, warnings = [], []
    try:
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
    except Exception as exc:
        return {"status": "unreadable", "errors": [str(exc)], "warnings": []}, 2
    if not isinstance(result, dict):
        return {"status": "invalid", "errors": ["root must be an object"], "warnings": []}, 1

    def finite(value, location="root"):
        if isinstance(value, float) and not math.isfinite(value): errors.append(f"non-finite value at {location}")
        elif isinstance(value, dict):
            for key, item in value.items(): finite(item, f"{location}.{key}")
        elif isinstance(value, list):
            for i, item in enumerate(value): finite(item, f"{location}[{i}]")
    finite(result)
    for field in REQUIRED:
        if field not in result: errors.append(f"missing required field: {field}")
    for field in OBJECT_SECTIONS:
        if field in result and not isinstance(result[field], dict): errors.append(f"{field} must be an object")
    for field in ("sources", "uncertainty", "change_records"):
        if field in result and not isinstance(result[field], list): errors.append(f"{field} must be an array")
    if not str(result.get("case_id", "")).strip(): errors.append("case_id is empty")
    status = result.get("status")
    if status not in {"completed", "partial", "failed"}: errors.append("invalid status")
    coverage = result.get("plan_coverage", {}) if isinstance(result.get("plan_coverage"), dict) else {}
    if status == "completed":
        for key in ("unresolved_output_contract_fields", "completion_blockers"):
            if result.get(key): errors.append(f"completed result contains {key}")
        if coverage.get("failed") or coverage.get("pending_ids") or coverage.get("figure_failures") or coverage.get("sensitivity_issues"):
            errors.append("completed result has failed/pending/figure-failure coverage entries")
    if status in {"partial", "failed"} and not result.get("uncertainty") and not coverage.get("failed"):
        errors.append("partial/failed result lacks an explanation")

    quality = result.get("data_quality") if isinstance(result.get("data_quality"), dict) else {}
    for key in ("missing", "outliers", "duplicates"):
        if key not in quality: errors.append(f"data_quality missing {key}")
    duplicates = quality.get("duplicates", {})
    if isinstance(duplicates, dict) and all(k in duplicates for k in ("n_rows", "n_unique", "n_duplicate_rows")):
        try:
            if duplicates["n_unique"] + duplicates["n_duplicate_rows"] != duplicates["n_rows"]:
                errors.append("duplicate arithmetic does not reconcile")
        except TypeError: errors.append("duplicate counts must be numeric")

    analyses = result.get("analyses", [])
    if not isinstance(analyses, list): errors.append("analyses must be an array"); analyses = []
    inferential = [a for a in analyses if isinstance(a, dict) and a.get("design") != "descriptive"]

    def check_test(test, label, effect=None, required=True):
        if not isinstance(test, dict): errors.append(f"{label} must be an object"); return
        p = test.get("p")
        if p is None:
            if required and status == "completed": errors.append(f"{label} has null p in completed inferential result")
            return
        try:
            if not math.isfinite(float(p)) or not 0 <= float(p) <= 1: errors.append(f"{label} invalid p")
        except (TypeError, ValueError): errors.append(f"{label} p is not numeric")
        if not test.get("method"): errors.append(f"{label} lacks method")
        if test.get("statistic") is None and test.get("r") is None: errors.append(f"{label} lacks statistic")
        method = str(test.get("method", "")).lower()
        if any(token in method for token in ("t-test", "anova", "welch t", "chi-square")):
            dfs = [test.get(k) for k in ("df", "df_between", "df_within") if test.get(k) is not None]
            if not dfs: errors.append(f"{label} lacks degrees of freedom")
            for df in dfs:
                try:
                    if not math.isfinite(float(df)) or float(df) <= 0: errors.append(f"{label} invalid df")
                except (TypeError, ValueError): errors.append(f"{label} nonnumeric df")
        selected = effect if effect is not None else test.get("effect", {})
        if not effect_complete(selected): errors.append(f"{label} lacks effect value/valid CI")
        for i, pair in enumerate(test.get("pairwise", []) or []):
            pair_label = f"{label}.pairwise[{i}]"
            if not isinstance(pair, dict): errors.append(f"{pair_label} must be object"); continue
            if not pair.get("method"): errors.append(f"{pair_label} lacks method")
            if pair.get("statistic") is None and pair.get("q") is None: errors.append(f"{pair_label} lacks statistic")
            if "welch t" in str(pair.get("method", "")).lower():
                try:
                    if pair.get("df") is None or float(pair["df"]) <= 0: errors.append(f"{pair_label} invalid Welch df")
                except (TypeError, ValueError): errors.append(f"{pair_label} nonnumeric Welch df")
            p_value = pair.get("p_adj", pair.get("p"))
            try:
                if p_value is None or not 0 <= float(p_value) <= 1: errors.append(f"{pair_label} invalid adjusted p")
            except (TypeError, ValueError): errors.append(f"{pair_label} nonnumeric adjusted p")
            if not effect_complete(pair.get("effect_size", {})): errors.append(f"{pair_label} lacks pair effect/CI")

    for i, analysis in enumerate(analyses):
        if not isinstance(analysis, dict): errors.append(f"analyses[{i}] must be object"); continue
        check_test(analysis.get("result", {}), f"analyses[{i}].result", required=analysis.get("design") != "descriptive")
    primary_effect = result.get("effect_size", {})
    check_test(result.get("inference", {}), "inference", primary_effect, required=bool(inferential))
    if status == "completed" and coverage and isinstance(duplicates, dict) and duplicates.get("n_duplicate_rows", 0) > 0:
        disclosed_changes = set(coverage.get("sensitivity_changes", []) and [v.get("id") for v in coverage["sensitivity_changes"]])
        for analysis in inferential:
            sensitivity = analysis.get("duplicate_sensitivity")
            if not isinstance(sensitivity, dict) or sensitivity.get("error") or not isinstance(sensitivity.get("comparison"), dict):
                errors.append(f"completed duplicate-containing result lacks sensitivity comparison for {analysis.get('id')}")
                continue
            if sensitivity["comparison"].get("significance_changed"):
                if analysis.get("id") not in disclosed_changes or "显著性反转" not in analysis.get("interpretation", ""):
                    errors.append(f"undisclosed sensitivity significance reversal for {analysis.get('id')}")
    if status == "completed" and coverage and not analyses: errors.append("completed result has no planned analyses")

    expected_ids, expected_specs, expected_plan_hash = None, [], None
    if plan_path is not None:
        try:
            plan = json.loads(Path(plan_path).read_text(encoding="utf-8"), parse_constant=reject_constant)
            expected_specs = planned_specs(plan)
            expected_ids = [spec["id"] for spec in expected_specs]
            expected_plan_hash = sha256_file(Path(plan_path))
            if len(expected_ids) != len(set(expected_ids)): errors.append("analysis plan IDs are not unique")
            if set(expected_ids) != set(coverage.get("planned_ids", [])): errors.append("planned_ids do not match analysis plan")
            actual_ids = [a.get("id") for a in analyses if isinstance(a, dict)]
            if len(actual_ids) != len(set(actual_ids)): errors.append("actual analysis IDs are not unique")
            if not set(actual_ids).issubset(set(expected_ids)): errors.append("actual analyses contain IDs absent from plan")
            completed_ids = coverage.get("completed_ids", [])
            failed_ids = list(coverage.get("failed", {})) if isinstance(coverage.get("failed"), dict) else []
            pending_ids = coverage.get("pending_ids", [])
            if len(completed_ids) != len(set(completed_ids)): errors.append("completed_ids are not unique")
            partitions = [set(completed_ids), set(failed_ids), set(pending_ids)]
            if partitions[0] & partitions[1] or partitions[0] & partitions[2] or partitions[1] & partitions[2]:
                errors.append("completed/failed/pending analysis IDs overlap")
            if set.union(*partitions) != set(expected_ids): errors.append("analysis status partitions do not cover the plan")
            if not set(completed_ids).issubset(set(actual_ids)): errors.append("completed analysis lacks an actual analysis object")
            if status == "completed" and set(actual_ids) != set(expected_ids): errors.append("actual analyses do not cover every planned ID")
            actual_by_id = {a.get("id"): a for a in analyses if isinstance(a, dict)}
            for spec in expected_specs:
                actual = actual_by_id.get(spec["id"])
                if actual is None: continue
                if actual.get("design") != spec.get("design"): errors.append(f"design mismatch for {spec['id']}")
                if spec.get("design") == "independent":
                    if actual.get("group_by") != spec.get("group") or actual.get("outcome") != spec.get("outcome"):
                        errors.append(f"group/outcome mapping mismatch for {spec['id']}")
                elif spec.get("design") in {"paired", "correlation", "categorical"}:
                    if actual.get("x") != spec.get("x") or actual.get("y") != spec.get("y"):
                        errors.append(f"x/y mapping mismatch for {spec['id']}")
                elif spec.get("design") == "descriptive" and spec.get("columns") is not None:
                    if actual.get("columns") != spec.get("columns"): errors.append(f"column mapping mismatch for {spec['id']}")
                if spec.get("levels") is not None and [str(v) for v in actual.get("levels", [])] != [str(v) for v in spec["levels"]]:
                    errors.append(f"level mapping mismatch for {spec['id']}")
        except Exception as exc: errors.append(f"plan validation failed: {exc}")
    if expected_ids is None and status == "completed" and coverage.get("pending_ids"):
        errors.append("completed result has pending IDs")

    descriptive = result.get("descriptive") if isinstance(result.get("descriptive"), dict) else {}
    if not descriptive and status != "failed": warnings.append("descriptive section is empty")
    for name, item in descriptive.items():
        if not isinstance(item, dict) or item.get("kind") == "categorical": continue
        n = item.get("n")
        if n is not None and (not isinstance(n, int) or n < 0): errors.append(f"invalid descriptive n for {name}")
        if n is not None and n >= 2 and item.get("mean_ci95") is None: warnings.append(f"mean CI missing for {name}")
    if not result.get("sources"): errors.append("sources is empty")
    repro = result.get("reproducibility") if isinstance(result.get("reproducibility"), dict) else {}
    if not repro.get("code"): errors.append("reproducibility.code missing")
    if not repro.get("dependencies"): errors.append("reproducibility.dependencies missing")
    if expected_plan_hash and repro.get("plan_sha256") != expected_plan_hash: errors.append("analysis plan hash mismatch")
    hashes = repro.get("data_sha256", {})
    base = path.parent
    cleaned = base / "cleaned.csv"
    if not cleaned.is_file(): warnings.append("cleaned.csv missing")
    elif isinstance(hashes, dict) and hashes.get("cleaned") and sha256_file(cleaned) != hashes["cleaned"]:
        errors.append("cleaned.csv hash mismatch")
    snapshot = repro.get("raw_snapshot")
    if snapshot:
        if not (base / snapshot).is_file(): errors.append("raw snapshot missing")
        elif isinstance(hashes, dict) and hashes.get("raw") and sha256_file(base / snapshot) != hashes["raw"]:
            errors.append("raw snapshot hash mismatch")
    for key, filename in (("script_sha256", "analyze_case.py"), ("statskit_sha256", "statskit.py")):
        code_file = base / "code" / filename
        if repro.get(key) and not code_file.is_file(): errors.append(f"declared code missing: {filename}")
        elif repro.get(key) and sha256_file(code_file) != repro[key]: errors.append(f"code hash mismatch: {filename}")
    artifacts = result.get("artifacts", {}) if isinstance(result.get("artifacts"), dict) else {}
    if status == "completed" and coverage:
        for table in ("descriptive.csv", "inference.csv", "posthoc.csv"):
            if not (base / "tables" / table).is_file(): errors.append(f"required table missing: {table}")
        figures = artifacts.get("figures", [])
        figure_ids = expected_ids if expected_ids is not None else [a.get("id", "") for a in analyses]
        for analysis_id in figure_ids:
            expected = f"figures/{figure_filename(analysis_id)}"
            if expected not in figures or not (base / expected).is_file(): errors.append(f"analysis figure missing: {expected}")
        if not (base / "report.md").is_file(): errors.append("report.md missing")
    if case_path is not None:
        try:
            case = json.loads(Path(case_path).read_text(encoding="utf-8"), parse_constant=reject_constant)
            expected_id = case.get("case_id", case.get("id"))
            if expected_id is not None and str(expected_id) != str(result.get("case_id")): errors.append("case_id mismatch")
            contract = case.get("output_contract")
            if contract is not None:
                for field in contract_fields(contract):
                    if field not in result or result[field] is None: errors.append(f"contract field absent/null: {field}")
        except Exception as exc: errors.append(f"case/contract validation failed: {exc}")
    report_status = "invalid" if errors else "valid_with_warnings" if warnings else "valid"
    return {"status": report_status, "errors": errors, "warnings": warnings, "case_id": result.get("case_id"),
            "result_status": status, "n_analyses_checked": len(analyses), "n_plan_items": len(expected_ids or [])}, 1 if errors else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("result")
    parser.add_argument("--case", default=None)
    parser.add_argument("--plan", default=None)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    report, code = validate(Path(args.result), Path(args.case) if args.case else None, Path(args.plan) if args.plan else None)
    if args.strict and report.get("warnings"):
        report["status"] = "invalid_strict"; code = 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
