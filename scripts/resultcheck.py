#!/usr/bin/env python3
"""Validate result.json evidence without computing or replacing scientific results.

Usage:
  python scripts/resultcheck.py /app/output/result.json [--case /input/case.json] [--strict]
Exit 0 = valid (warnings allowed without --strict); 1 = invalid; 2 = unreadable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import sys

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


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def valid_interval(value) -> bool:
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


def effect_complete(effect) -> bool:
    if not isinstance(effect, dict):
        return False
    return (any(effect.get(key) is not None for key in EFFECT_VALUES)
            and any(valid_interval(effect.get(key)) for key in EFFECT_CIS))


def contract_fields(contract):
    """Read the same common list/properties/direct-mapping forms as analyze_case."""
    fields = []

    def parse(obj, direct=False):
        if isinstance(obj, str):
            fields.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                parse(item)
        elif isinstance(obj, dict):
            for marker in ("name", "field", "key"):
                if marker in obj and isinstance(obj[marker], str) and len(obj) <= 8:
                    fields.append(obj[marker])
                    return
            recognized = False
            for key in ("required", "required_fields"):
                if key in obj:
                    recognized = True
                    parse(obj[key])
            for key in ("fields", "properties"):
                if key in obj:
                    recognized = True
                    if isinstance(obj[key], dict):
                        fields.extend(str(k) for k in obj[key])
                    else:
                        parse(obj[key])
            if direct and not recognized:
                metadata = {"title", "description", "type", "version", "schema", "additionalProperties"}
                for key, value in obj.items():
                    if key not in metadata and isinstance(value, (dict, list, str)):
                        fields.append(str(key))
    parse(contract, direct=True)
    return list(dict.fromkeys(fields))


def validate(path: Path, case_path: Path | None = None):
    errors, warnings = [], []
    try:
        result = json.loads(path.read_text(encoding="utf-8"), parse_constant=reject_constant)
    except Exception as exc:
        return {"status": "unreadable", "errors": [str(exc)], "warnings": []}, 2
    if not isinstance(result, dict):
        return {"status": "invalid", "errors": ["root must be an object"], "warnings": []}, 1

    def check_finite(value, location="root"):
        if isinstance(value, float) and not math.isfinite(value):
            errors.append(f"non-finite numeric value at {location}")
        elif isinstance(value, dict):
            for key, item in value.items():
                check_finite(item, f"{location}.{key}")
        elif isinstance(value, list):
            for index, item in enumerate(value):
                check_finite(item, f"{location}[{index}]")
    check_finite(result)

    for field in REQUIRED:
        if field not in result:
            errors.append(f"missing required field: {field}")
    for field in OBJECT_SECTIONS:
        if field in result and not isinstance(result[field], dict):
            errors.append(f"{field} must be an object")
    for field in ("sources", "uncertainty", "change_records"):
        if field in result and not isinstance(result[field], list):
            errors.append(f"{field} must be an array")
    if not str(result.get("case_id", "")).strip():
        errors.append("case_id is empty")
    status = result.get("status")
    if status not in {"completed", "partial", "failed"}:
        errors.append("status must be completed, partial or failed")
    if status == "completed" and result.get("unresolved_output_contract_fields"):
        errors.append("completed result contains unresolved output-contract fields")
    if status == "completed" and result.get("completion_blockers"):
        errors.append("completed result still contains completion_blockers")
    if status == "partial" and not result.get("uncertainty") and not result.get("completion_blockers"):
        errors.append("partial result must explain its limits")
    if status == "failed" and not result.get("uncertainty"):
        errors.append("failed result must explain the failure")

    quality = result.get("data_quality") if isinstance(result.get("data_quality"), dict) else {}
    for key in ("missing", "outliers", "duplicates"):
        if key not in quality:
            errors.append(f"data_quality missing {key}")
    duplicates = quality.get("duplicates", {})
    if not isinstance(duplicates, dict):
        errors.append("data_quality.duplicates must be an object")
        duplicates = {}
    if all(key in duplicates for key in ("n_rows", "n_unique", "n_duplicate_rows")):
        try:
            if duplicates["n_unique"] + duplicates["n_duplicate_rows"] != duplicates["n_rows"]:
                errors.append("duplicate counts do not reconcile with original rows")
        except TypeError:
            errors.append("duplicate counts must be numeric")

    inference = result.get("inference") if isinstance(result.get("inference"), dict) else {}
    analyses = result.get("analyses", [])
    if analyses and not isinstance(analyses, list):
        errors.append("analyses must be an array")
        analyses = []
    input_info = result.get("input") if isinstance(result.get("input"), dict) else {}
    requires_inference = bool(input_info.get("task_requires_inference", bool(analyses)))

    def check_test(test, label, effect=None):
        if not isinstance(test, dict):
            errors.append(f"{label} must be an object")
            return
        p = test.get("p")
        if p is None:
            if status == "completed" and requires_inference:
                errors.append(f"{label} has null p in a completed inferential result")
            return
        try:
            if not math.isfinite(float(p)) or not 0 <= float(p) <= 1:
                errors.append(f"{label} p outside [0,1] or non-finite")
        except (TypeError, ValueError):
            errors.append(f"{label} p is not numeric")
        if not test.get("method"):
            errors.append(f"{label} reports p without method")
        if test.get("statistic") is None and test.get("r") is None:
            errors.append(f"{label} reports p without a test statistic")
        method = str(test.get("method", "")).lower()
        if any(token in method for token in ("t-test", "anova", "welch t")):
            df_values = [test.get(key) for key in ("df", "df_between", "df_within") if test.get(key) is not None]
            if not df_values:
                errors.append(f"{label} parametric test lacks degrees of freedom")
            else:
                for df in df_values:
                    try:
                        if not math.isfinite(float(df)) or float(df) <= 0:
                            errors.append(f"{label} has invalid degrees of freedom")
                    except (TypeError, ValueError):
                        errors.append(f"{label} degrees of freedom are not numeric")
        selected_effect = effect if effect is not None else test.get("effect", {})
        if not effect_complete(selected_effect):
            errors.append(f"{label} lacks a numeric effect value and a valid ordered finite CI")
        for pair_index, pair in enumerate(test.get("pairwise", []) or []):
            if not isinstance(pair, dict):
                errors.append(f"{label}.pairwise[{pair_index}] must be an object")
                continue
            pair_effect = pair.get("effect_size", {})
            pair_label = f"{label}.pairwise[{pair_index}]"
            if not pair.get("method"):
                errors.append(f"{pair_label} lacks post-hoc method")
            if pair.get("statistic") is None and pair.get("q") is None:
                errors.append(f"{pair_label} lacks post-hoc statistic")
            pair_method = str(pair.get("method", "")).lower()
            if "welch t" in pair_method:
                try:
                    if pair.get("df") is None or float(pair["df"]) <= 0:
                        errors.append(f"{pair_label} lacks valid Welch df")
                except (TypeError, ValueError):
                    errors.append(f"{pair_label} Welch df is not numeric")
            if pair.get("p") is None and pair.get("p_adj") is None:
                errors.append(f"{pair_label} has no raw or adjusted p-value")
            else:
                p_value = pair.get("p_adj", pair.get("p"))
                try:
                    if not 0 <= float(p_value) <= 1:
                        errors.append(f"{pair_label} adjusted p outside [0,1]")
                except (TypeError, ValueError):
                    errors.append(f"{pair_label} adjusted p is not numeric")
            if not effect_complete(pair_effect):
                errors.append(f"{pair_label} lacks pairwise effect and valid CI")

    check_test(inference, "inference", result.get("effect_size", {}))
    for index, analysis in enumerate(analyses):
        if not isinstance(analysis, dict):
            errors.append(f"analyses[{index}] must be an object")
            continue
        check_test(analysis.get("result", {}), f"analyses[{index}].result")
    if status == "completed" and requires_inference and not analyses:
        errors.append("completed inferential task contains no analyses")

    descriptive = result.get("descriptive") if isinstance(result.get("descriptive"), dict) else {}
    if not descriptive and status != "failed":
        warnings.append("descriptive section is empty")
    for name, item in descriptive.items():
        if not isinstance(item, dict) or item.get("kind") == "categorical":
            continue
        n = item.get("n")
        if n is not None and (not isinstance(n, int) or n < 0):
            errors.append(f"invalid n for descriptive variable {name}")
        if n is not None and n >= 2 and item.get("mean_ci95") is None:
            warnings.append(f"mean CI missing for {name}")

    if not result.get("sources"):
        errors.append("sources is empty")
    repro = result.get("reproducibility") if isinstance(result.get("reproducibility"), dict) else {}
    if not repro.get("code"):
        errors.append("reproducibility.code missing")
    if not repro.get("dependencies"):
        errors.append("reproducibility.dependencies missing")
    hashes = repro.get("data_sha256", {})
    if not isinstance(hashes, dict) or not hashes.get("raw"):
        warnings.append("raw data SHA-256 missing")

    base = path.parent
    cleaned = base / "cleaned.csv"
    if not cleaned.is_file():
        warnings.append("cleaned.csv not found beside result.json")
    elif isinstance(hashes, dict) and hashes.get("cleaned") and sha256_file(cleaned) != hashes["cleaned"]:
        errors.append("cleaned.csv SHA-256 does not match result")
    snapshot = repro.get("raw_snapshot")
    if snapshot:
        snapshot_path = base / snapshot
        if not snapshot_path.is_file():
            errors.append("declared raw snapshot is missing")
        elif isinstance(hashes, dict) and hashes.get("raw") and sha256_file(snapshot_path) != hashes["raw"]:
            errors.append("raw snapshot SHA-256 does not match result")
    for key, filename in (("script_sha256", "analyze_case.py"), ("statskit_sha256", "statskit.py")):
        code_file = base / "code" / filename
        if repro.get(key) and not code_file.is_file():
            errors.append(f"declared code file is missing: {filename}")
        elif repro.get(key) and sha256_file(code_file) != repro[key]:
            errors.append(f"{filename} SHA-256 does not match result")
    if not (base / "code").is_dir():
        warnings.append("code directory not found beside result.json")
    figure = repro.get("figure")
    if figure and not (base / figure).is_file():
        errors.append("declared figure is missing")

    if case_path is not None:
        try:
            case = json.loads(case_path.read_text(encoding="utf-8"), parse_constant=reject_constant)
            expected_id = case.get("case_id", case.get("id"))
            if expected_id is not None and str(expected_id) != str(result.get("case_id")):
                errors.append("case_id does not match case.json")
            contract = case.get("output_contract")
            if contract is not None:
                for field in contract_fields(contract):
                    if field not in result or result[field] is None:
                        errors.append(f"output-contract field absent or null: {field}")
        except Exception as exc:
            errors.append(f"case/contract validation failed: {exc}")

    report_status = "invalid" if errors else "valid_with_warnings" if warnings else "valid"
    return {"status": report_status, "errors": errors, "warnings": warnings,
            "case_id": result.get("case_id"), "result_status": status,
            "n_analyses_checked": len(analyses)}, 1 if errors else 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("result")
    parser.add_argument("--case", default=None)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    report, code = validate(Path(args.result), Path(args.case) if args.case else None)
    if args.strict and report.get("warnings"):
        report["status"] = "invalid_strict"
        code = 1
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
