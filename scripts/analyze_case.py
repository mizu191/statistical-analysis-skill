#!/usr/bin/env python3
"""Plan-driven statistical workflow: Agent supplies semantics; this script computes evidence.

Required invocation:
  python scripts/analyze_case.py --case /input/case.json \
    --plan /app/work/analysis_plan.json --task /input/task.md --output /app/output

The plan explicitly lists every independent, paired, correlation, categorical or
purely descriptive analysis. No outcome/group is selected from column-name hints.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import csv
import hashlib
import importlib.metadata
import io
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import sys
import traceback
from typing import Any
import warnings

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import statskit as S

DATA_SUFFIXES = {".csv", ".tsv", ".db", ".sqlite", ".sqlite3"}
NUMBER_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\s].*)?$")
THOUSANDS_RE = re.compile(r"^([+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([^\s].*)?$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def recursive_values(obj: Any, keys: set[str]):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower() in keys:
                yield value
            yield from recursive_values(value, keys)
    elif isinstance(obj, list):
        for value in obj:
            yield from recursive_values(value, keys)


def first_scalar(case: dict, aliases: set[str]):
    for value in recursive_values(case, aliases):
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return None


def case_identifier(case: dict, case_path: Path) -> str:
    value = first_scalar(case, {"case_id"}) or case.get("id")
    return str(value) if value is not None else case_path.stem


def empty_result(case_id: str) -> dict:
    return {"case_id": case_id, "status": "partial", "input": {}, "summary": {},
            "data_quality": {"missing": {}, "outliers": {}, "duplicates": {}},
            "descriptive": {}, "assumptions": {}, "inference": {"method": None, "p": None},
            "effect_size": {}, "confidence_intervals": {}, "interpretation": "", "analyses": [],
            "sources": [], "uncertainty": [], "change_records": [], "reproducibility": {}}


def is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in S.MISSING_STRINGS
    try:
        return bool(np.isnan(value))
    except TypeError:
        return False


def parse_number(value):
    if isinstance(value, (int, float, np.number)) and not isinstance(value, bool):
        number = float(value)
        return (number, "") if math.isfinite(number) else (None, None)
    if is_missing(value):
        return None, None
    match = THOUSANDS_RE.match(str(value).strip()) or NUMBER_RE.match(str(value).strip())
    if not match:
        return None, False
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None, False
    return (number, (match.group(2) or "").strip()) if math.isfinite(number) else (None, None)


def read_delimited(path: Path, encoding=None, delimiter=None, has_header=True):
    raw = path.read_bytes()
    errors, text, used_encoding = [], None, encoding
    for candidate in ((encoding,) if encoding else ("utf-8-sig", "utf-8", "gb18030")):
        try:
            text, used_encoding = raw.decode(candidate), candidate
            break
        except UnicodeDecodeError as exc:
            errors.append(str(exc))
    if text is None:
        raise UnicodeError(f"cannot decode {path}: {errors}")
    if delimiter is None:
        if path.suffix.lower() == ".tsv":
            delimiter = "\t"
        else:
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",\t;|").delimiter
            except csv.Error:
                delimiter = ","
    if delimiter == "\\t":
        delimiter = "\t"
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    records = [(row, reader.line_num) for row in reader if row]
    if not records:
        raise ValueError("delimited source is empty")
    header = [str(v).strip() for v in records[0][0]] if has_header else [f"column_{i+1}" for i in range(len(records[0][0]))]
    data_records = records[1:] if has_header else records
    seen, columns = {}, []
    for i, name in enumerate(header):
        name = name or f"column_{i+1}"
        seen[name] = seen.get(name, 0) + 1
        columns.append(name if seen[name] == 1 else f"{name}__{seen[name]}")
    rows, malformed = [], []
    for row, line in data_records:
        if len(row) == len(columns):
            rows.append(row)
        else:
            malformed.append({"source_line": line, "expected_fields": len(columns),
                              "actual_fields": len(row), "raw": row, "disposition": "quarantined"})
    return columns, rows, {"encoding": used_encoding, "delimiter": delimiter, "has_header": has_header,
                           "n_data_records": len(data_records), "n_valid_records": len(rows),
                           "n_quarantined_records": len(malformed), "malformed_rows": malformed}


def read_sqlite(path: Path, table=None, query=None):
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        if not tables:
            raise ValueError("SQLite database contains no user tables")
        if query:
            if not re.match(r"^\s*(SELECT|WITH)\b", query, re.I):
                raise ValueError("only SELECT/WITH queries are accepted")
            sql, table = query, None
        else:
            if table is None:
                if len(tables) != 1:
                    raise ValueError(f"plan.data.table is required; available tables={tables}")
                table = tables[0]
            if table not in tables:
                raise ValueError(f"table {table!r} not found; available={tables}")
            quoted_table = table.replace('"', '""')
            info = connection.execute(f'PRAGMA table_info("{quoted_table}")').fetchall()
            selected = ", ".join('"' + str(r[1]).replace('"', '""') + '"' for r in info)
            sql = f'SELECT {selected} FROM "{quoted_table}"'
        cursor = connection.execute(sql)
        columns = [d[0] for d in cursor.description]
        if len(columns) != len(set(columns)):
            raise ValueError("SQL query returns duplicate column names; rename them with AS")
        rows = [list(r) for r in cursor.fetchall()]
        return columns, rows, {"table": table, "tables": tables, "query": sql,
                               "n_data_records": len(rows), "n_valid_records": len(rows),
                               "n_quarantined_records": 0, "malformed_rows": []}
    finally:
        connection.close()


def resolve_data_path(case: dict, case_path: Path, plan: dict, plan_path: Path) -> Path:
    declared = plan.get("data", {}).get("path") or first_scalar(case, {"data_path", "data_file", "database", "sqlite", "csv"})
    if not declared:
        raise ValueError("analysis plan must declare data.path")
    path = Path(declared)
    if not path.is_absolute():
        options = [plan_path.parent / path, case_path.parent / path, Path("/input") / path]
        path = next((p for p in options if p.is_file()), options[0])
    path = path.resolve()
    if not path.is_file() or path.suffix.lower() not in DATA_SUFFIXES:
        raise FileNotFoundError(f"declared data source not found or unsupported: {path}")
    return path


def apply_missing_policy(columns, rows, case, plan):
    policies = list(recursive_values(case, {"missing_values", "missing_sentinels", "na_values"}))
    declared_plan = plan.get("columns", {}).get("missing_sentinels", {})
    if declared_plan:
        policies.append(declared_plan)
    normalized = [list(row) for row in rows]
    report = {}
    for j, column in enumerate(columns):
        tokens = []
        for policy in policies:
            if isinstance(policy, dict) and column in policy:
                value = policy[column]
                tokens.extend(value if isinstance(value, list) else [value])
            elif isinstance(policy, list):
                tokens.extend(policy)
            elif not isinstance(policy, dict):
                tokens.append(policy)
        indices = []
        for i, row in enumerate(rows):
            raw = row[j]
            matched = False
            for token in tokens:
                if raw is not None and str(raw).strip().casefold() == str(token).strip().casefold():
                    matched = True
                else:
                    try:
                        matched = raw is not None and float(raw) == float(token)
                    except (TypeError, ValueError):
                        pass
                if matched:
                    break
            if matched:
                normalized[i][j] = None
                indices.append(i)
        if indices:
            report[column] = {"tokens": [str(t) for t in tokens], "n_replaced": len(indices), "rows": indices}
    for row in normalized:
        for j, value in enumerate(row):
            if is_missing(value):
                row[j] = None
    return normalized, report


def apply_unit_conversions(columns, rows, plan):
    conversions = plan.get("columns", {}).get("unit_conversions", {})
    records = {}
    for column, rule in conversions.items():
        if column not in columns:
            raise ValueError(f"unit-conversion column not found: {column}")
        j = columns.index(column)
        target, factors = rule["target"], rule["factors"]
        count = 0
        for i, row in enumerate(rows):
            if is_missing(row[j]):
                continue
            number, suffix = parse_number(row[j])
            if number is None:
                continue
            suffix = suffix or rule.get("default_unit", target)
            if suffix not in factors:
                raise ValueError(f"no unit factor for {column}: {suffix!r}")
            row[j] = number * float(factors[suffix])
            count += 1
        records[column] = {"target": target, "factors": factors, "n_converted": count}
    return records


def infer_columns(columns, rows, plan):
    forced_numeric = set(plan.get("columns", {}).get("numeric", []))
    forced_categorical = set(plan.get("columns", {}).get("categorical", []))
    typed = [[None] * len(columns) for _ in rows]
    metadata, conversion_errors = {}, {}
    for j, column in enumerate(columns):
        original = [row[j] for row in rows]
        observed = [v for v in original if not is_missing(v)]
        parsed = [parse_number(v) for v in observed]
        successes = [p for p in parsed if p[1] is not False and p[0] is not None]
        numeric = column in forced_numeric or (column not in forced_categorical and len(observed) >= 3
                                               and len(successes) / max(1, len(observed)) >= 0.8)
        errors = []
        if numeric:
            suffixes = sorted({p[1] for p in successes if p[1]})
            if len(suffixes) > 1:
                raise ValueError(f"mixed units in {column}: {suffixes}; declare unit_conversions in the plan")
            for i, value in enumerate(original):
                number, suffix = parse_number(value)
                if is_missing(value):
                    typed[i][j] = None
                elif number is not None:
                    typed[i][j] = number
                else:
                    typed[i][j] = None
                    errors.append({"row": i, "value": value})
            metadata[column] = {"kind": "numeric", "unit_suffixes": suffixes}
        else:
            for i, value in enumerate(original):
                typed[i][j] = None if is_missing(value) else str(value).strip()
            metadata[column] = {"kind": "categorical", "n_unique": len({row[j] for row in typed if row[j] is not None})}
        if errors:
            conversion_errors[column] = errors
    return typed, metadata, conversion_errors


def deduplicate_rows(rows):
    seen, kept, removed = set(), [], []
    for i, row in enumerate(rows):
        key = json.dumps(row, ensure_ascii=False, default=str)
        if key in seen:
            removed.append(i)
        else:
            seen.add(key)
            kept.append(i)
    return kept, removed


def collect_units(case, columns, metadata, plan):
    units = {column: "" for column in columns}
    for dictionary in recursive_values(case, {"units"}):
        if isinstance(dictionary, dict):
            for key, value in dictionary.items():
                if key in units and isinstance(value, (str, int, float)):
                    units[key] = str(value)
    for key, value in plan.get("columns", {}).get("units", {}).items():
        if key in units:
            units[key] = str(value)
    for column, rule in plan.get("columns", {}).get("unit_conversions", {}).items():
        if column in units:
            units[column] = rule["target"]
    for column in columns:
        suffixes = metadata[column].get("unit_suffixes", [])
        if not units[column] and len(suffixes) == 1:
            units[column] = suffixes[0]
    return units


def expand_plan(plan: dict) -> list[dict]:
    expanded = []
    for spec_index, spec in enumerate(plan.get("analyses", [])):
        design = spec.get("design")
        if spec.get("adjust") not in {None, "none", "holm"}:
            raise ValueError(f"adjust must be 'holm' or 'none' in {spec.get('id', spec_index+1)}")
        base_id = spec.get("id", f"analysis_{spec_index+1}")
        if design == "independent":
            outcomes = spec.get("outcomes") or ([spec["outcome"]] if spec.get("outcome") else [])
            for outcome in outcomes:
                item = {**spec, "id": base_id if len(outcomes) == 1 else f"{base_id}:{outcome}", "outcome": outcome,
                        "family_id": base_id}
                expanded.append(item)
        elif design in {"paired", "correlation", "categorical"}:
            pairs = spec.get("pairs") or ([{"x": spec["x"], "y": spec["y"]}] if spec.get("x") and spec.get("y") else [])
            for pair_index, pair in enumerate(pairs):
                item = {**spec, **pair, "id": pair.get("id", base_id if len(pairs) == 1 else f"{base_id}:{pair_index+1}"),
                        "family_id": base_id}
                expanded.append(item)
        elif design == "descriptive":
            expanded.append({**spec, "id": base_id})
        else:
            raise ValueError(f"unsupported design {design!r} in {base_id}")
    ids = [item["id"] for item in expanded]
    if not expanded:
        raise ValueError("analysis plan contains no analyses")
    if len(ids) != len(set(ids)):
        raise ValueError("analysis IDs must be unique")
    return expanded


def arrays_for(columns, typed, metadata):
    return {column: np.array([np.nan if row[j] is None else float(row[j]) for row in typed], dtype=float)
            for j, column in enumerate(columns) if metadata[column]["kind"] == "numeric"}


def column_values(columns, typed, name):
    j = columns.index(name)
    return [row[j] for row in typed]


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
    if not isinstance(effect, dict):
        return False
    value = any(effect.get(k) is not None for k in ("d", "hedges_g", "cohens_dz", "rank_biserial_r",
                                                     "eta_squared", "omega_squared", "eta_squared_H", "value", "r"))
    interval = any(valid_interval(effect.get(k)) for k in ("ci95", "ci95_d", "ci95_hedges_g",
                                                            "ci95_eta_squared", "bootstrap_ci95"))
    return value and interval


def effect_summary(effect):
    if not isinstance(effect, dict):
        return {"name": None, "value": None, "ci95": None}
    key = next((k for k in ("d", "cohens_dz", "rank_biserial_r", "eta_squared_H", "eta_squared", "value", "r")
                if effect.get(k) is not None), None)
    ci_key = next((k for k in ("ci95", "ci95_d", "ci95_eta_squared", "bootstrap_ci95") if valid_interval(effect.get(k))), None)
    ci = effect.get(ci_key) if ci_key else None
    if isinstance(ci, dict) and "ci" in ci:
        ci = ci["ci"]
    return {"name": effect.get("name", key), "value": effect.get(key), "source_field": key,
            "ci95": ci, "ci_source_field": ci_key, "method": effect.get("ci_method"),
            "direction": effect.get("direction")}


def label_key(value, kind):
    if value is None or is_missing(value):
        return None
    if kind == "numeric":
        number, suffix = parse_number(value)
        if number is not None and not suffix:
            return ("numeric", float(number))
    return ("text", str(value).strip())


def execute_item(item, columns, typed, metadata, arrays, units, bootstrap):
    design, analysis_id = item["design"], item["id"]
    if design == "independent":
        group, outcome = item.get("group"), item.get("outcome")
        if group not in columns or outcome not in arrays:
            raise ValueError(f"{analysis_id}: invalid group/outcome {group}/{outcome}")
        labels = column_values(columns, typed, group)
        kind = metadata[group]["kind"]
        keys = [label_key(value, kind) for value in labels]
        if item.get("levels"):
            levels = list(item["levels"])
            level_keys = [label_key(value, kind) for value in levels]
            if len(set(level_keys)) != len(level_keys):
                raise ValueError(f"{analysis_id}: duplicate normalized levels are not allowed")
        else:
            observed = {}
            for value, key in zip(labels, keys):
                if key is not None:
                    observed.setdefault(key, value)
            level_keys = sorted(observed, key=lambda key: str(key))
            levels = [observed[key] for key in level_keys]
        groups, group_n, group_descriptive = [], {}, {}
        for level, level_key in zip(levels, level_keys):
            values = np.array([arrays[outcome][i] for i, key in enumerate(keys)
                               if key is not None and key == level_key and np.isfinite(arrays[outcome][i])], dtype=float)
            if len(values) == 0:
                raise ValueError(f"{analysis_id}: planned level {level!r} has no finite observations")
            groups.append(values)
            group_n[str(level)] = len(values)
            group_descriptive[str(level)] = S.describe(values, name=outcome, unit=units.get(outcome, ""))
        if len(groups) == 2:
            result = S.compare_two(groups[0], groups[1], bootstrap_iterations=bootstrap)
        elif len(groups) >= 3:
            result = S.compare_many(groups, [str(v) for v in levels], bootstrap_iterations=bootstrap)
        else:
            raise ValueError(f"{analysis_id}: fewer than two observed groups")
        result["analysis_filtering"] = {"group_missing_excluded": sum(v is None for v in labels),
                                        "other_levels_excluded": sum(key is not None and key not in set(level_keys) for key in keys),
                                        "group_n": group_n}
        return {"id": analysis_id, "design": design, "group_by": group, "outcome": outcome,
                "unit": units.get(outcome, ""), "levels": [str(v) for v in levels], "group_n": group_n,
                "descriptive_by_group": group_descriptive, "result": result}
    if design == "paired":
        x, y = item.get("x"), item.get("y")
        if x not in arrays or y not in arrays:
            raise ValueError(f"{analysis_id}: paired columns must be numeric")
        ux, uy = units.get(x, ""), units.get(y, "")
        if bool(ux) != bool(uy):
            raise ValueError(f"{analysis_id}: only one paired unit is known; confirm both or convert explicitly")
        if ux and uy and ux.casefold() != uy.casefold():
            raise ValueError(f"{analysis_id}: paired units differ ({ux}, {uy}); declare conversion")
        if not ux and not uy and not item.get("units_compatible", False):
            raise ValueError(f"{analysis_id}: set units or units_compatible=true after checking the data dictionary")
        result = S.compare_two(arrays[x], arrays[y], paired=True, bootstrap_iterations=bootstrap)
        return {"id": analysis_id, "design": design, "x": x, "y": y, "x_unit": ux, "y_unit": uy, "result": result}
    if design == "correlation":
        x, y = item.get("x"), item.get("y")
        if x not in arrays or y not in arrays:
            raise ValueError(f"{analysis_id}: correlation columns must be numeric")
        result = S.pearson_or_spearman(arrays[x], arrays[y])
        return {"id": analysis_id, "design": design, "x": x, "y": y,
                "x_unit": units.get(x, ""), "y_unit": units.get(y, ""), "result": result}
    if design == "categorical":
        x, y = item.get("x"), item.get("y")
        if x not in columns or y not in columns:
            raise ValueError(f"{analysis_id}: categorical columns not found")
        result = S.categorical_association(column_values(columns, typed, x), column_values(columns, typed, y),
                                           bootstrap_iterations=bootstrap)
        return {"id": analysis_id, "design": design, "x": x, "y": y, "result": result}
    if design == "descriptive":
        selected = item.get("columns") or columns
        unknown = [c for c in selected if c not in columns]
        if unknown:
            raise ValueError(f"{analysis_id}: unknown columns {unknown}")
        return {"id": analysis_id, "design": design, "columns": selected,
                "result": {"method": "descriptive only", "p": None, "effect": {}}}
    raise ValueError(f"unsupported design {design}")


def interpretation(analysis):
    result, design = analysis["result"], analysis["design"]
    if design == "descriptive":
        return f"{analysis['id']}: 已完成指定字段的描述统计，不执行推断检验。"
    effect = effect_summary(result.get("effect", {}))
    p_display = result.get("p_family_adjusted", result.get("p"))
    if result.get("p") is None:
        return f"{analysis['id']}: {result.get('error', '推断不可估计')}；仅保留可计算结果。"
    evidence = "证据支持存在差异或关联" if result.get("family_significant_0.05", result.get("significant_0.05", float(p_display) < 0.05)) else "现有数据未提供足够证据判定存在差异或关联"
    variables = analysis.get("outcome") or f"{analysis.get('x')} vs {analysis.get('y')}"
    if analysis.get("outcome") and analysis.get("unit"):
        variables += f" ({analysis['unit']})"
    statistic = result.get("statistic") if result.get("statistic") is not None else result.get("r")
    statistic_label = "r/rho" if design == "correlation" else "统计量"
    if result.get("df_between") is not None:
        df_display = f"({result.get('df_between')}, {result.get('df_within')})"
    else:
        df_display = result.get("df")
    if design == "paired":
        n_detail = f"，有效配对 n={result.get('n_pairs')}"
    elif design == "correlation":
        n_detail = f"，完整对 n={result.get('n')}"
    elif design == "categorical":
        n_detail = f"，完整分类对 n={result.get('n_complete')}"
    else:
        n_detail = f"，各组 n={analysis.get('group_n')}"
    return (f"{analysis['id']}（{variables}）：采用 {result.get('method')}，{statistic_label}={statistic}，"
            f"df={df_display}{n_detail}，p={result.get('p')}，"
            + (f"族校正 p={p_display}，" if p_display != result.get("p") else "")
            + f"{evidence}；效应量 {effect['name']}={effect['value']}，95% CI={effect['ci95']}。"
            "统计证据不自动等于实际重要，解释受设计、缺失、异常值和分布假设限制。")


def apply_multiplicity(plan, items, analyses):
    for spec_index, spec in enumerate(plan.get("analyses", [])):
        design = spec.get("design")
        if design == "descriptive" or spec.get("adjust") == "none" or (design != "correlation" and spec.get("adjust") != "holm"):
            continue
        family_id = spec.get("id", f"analysis_{spec_index+1}")
        members = [a for a in analyses if next(item for item in items if item["id"] == a["id"]).get("family_id") == family_id
                   and a["result"].get("p_exact") is not None]
        if len(members) > 1:
            adjusted = S._holm([a["result"]["p_exact"] for a in members])
            for analysis, adjusted_p in zip(members, adjusted):
                analysis["result"]["p_family_adjusted"] = S._fmt(adjusted_p)
                analysis["result"]["family_significant_0.05"] = bool(adjusted_p < 0.05)
                analysis["result"]["multiplicity_family"] = {"method": "Holm", "n_tests": len(members)}
                analysis["interpretation"] = interpretation(analysis)


def contract_fields(contract):
    fields = []
    def parse(obj, direct=False):
        if isinstance(obj, str):
            fields.append(obj)
        elif isinstance(obj, list):
            for item in obj:
                parse(item)
        elif isinstance(obj, dict):
            for marker in ("name", "field", "key"):
                if isinstance(obj.get(marker), str) and len(obj) <= 8:
                    fields.append(obj[marker]); return
            recognized = False
            for key in ("required", "required_fields"):
                if key in obj:
                    parse(obj[key]); recognized = True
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


def apply_contract(result, case, plan):
    reserved = set(empty_result("").keys()) | {"artifacts", "plan_coverage"}
    for key, value in plan.get("report_fields", {}).items():
        if key in reserved:
            raise ValueError(f"report_fields cannot override reserved result field: {key}")
        result[key] = value
    result.pop("unresolved_output_contract_fields", None)
    contract = case.get("output_contract")
    unresolved = []
    if contract is not None:
        for field in contract_fields(contract):
            value = result.get(field)
            if value is None or (field in {"summary", "descriptive", "inference", "effect_size", "reproducibility"} and not value):
                result[field] = None
                unresolved.append(field)
    if unresolved:
        result["unresolved_output_contract_fields"] = sorted(set(unresolved))
        result["status"] = "partial"
    return result


def create_figure(path: Path, analysis, columns, typed, arrays):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(7.2, 4.8), dpi=140)
    design, result = analysis["design"], analysis["result"]
    if design == "independent":
        labels = column_values(columns, typed, analysis["group_by"])
        values = [np.array([arrays[analysis["outcome"]][i] for i, label in enumerate(labels)
                            if label is not None and str(label) == level and np.isfinite(arrays[analysis["outcome"]][i])])
                  for level in analysis["levels"]]
        ax.boxplot(values, showmeans=True)
        ax.set_xticks(range(1, len(values) + 1))
        ax.set_xticklabels([f"{v}\nn={len(x)}" for v, x in zip(analysis["levels"], values)])
        unit = analysis.get("unit")
        ax.set_ylabel(f"{analysis['outcome']} ({unit})" if unit else analysis["outcome"])
        ax.set_xlabel(analysis["group_by"])
    elif design in {"correlation", "paired"}:
        x, y = arrays[analysis["x"]], arrays[analysis["y"]]
        keep = np.isfinite(x) & np.isfinite(y)
        ax.scatter(x[keep], y[keep], s=16, alpha=0.6)
        if design == "paired" and keep.any():
            lo, hi = min(x[keep].min(), y[keep].min()), max(x[keep].max(), y[keep].max())
            ax.plot([lo, hi], [lo, hi], "k--", linewidth=1, label="identity")
            ax.legend()
        ax.set_xlabel(f"{analysis['x']} ({analysis.get('x_unit')})" if analysis.get("x_unit") else analysis["x"])
        ax.set_ylabel(f"{analysis['y']} ({analysis.get('y_unit')})" if analysis.get("y_unit") else analysis["y"])
    elif design == "categorical":
        contingency = result.get("contingency")
        if contingency:
            counts = np.asarray(contingency["counts"])
            image = ax.imshow(counts, cmap="Blues")
            for i in range(counts.shape[0]):
                for j in range(counts.shape[1]):
                    ax.text(j, i, str(counts[i, j]), ha="center", va="center")
            ax.set_xticks(range(len(contingency["y_levels"])), contingency["y_levels"])
            ax.set_yticks(range(len(contingency["x_levels"])), contingency["x_levels"])
            ax.set_xlabel(analysis["y"]); ax.set_ylabel(analysis["x"])
            fig.colorbar(image, ax=ax, label="count")
    else:
        numeric = [c for c in analysis.get("columns", []) if c in arrays]
        if numeric:
            values = arrays[numeric[0]]
            ax.hist(values[np.isfinite(values)], bins="auto")
            ax.set_xlabel(numeric[0]); ax.set_ylabel("frequency")
        elif analysis.get("columns"):
            selected = analysis["columns"][0]
            values = [v for v in column_values(columns, typed, selected) if v is not None]
            counts = Counter(values)
            common = counts.most_common(30)
            ax.bar(range(len(common)), [count for _, count in common])
            ax.set_xticks(range(len(common)))
            ax.set_xticklabels([str(value) for value, _ in common], rotation=45, ha="right")
            ax.set_xlabel(selected + (" (top 30 levels)" if len(counts) > 30 else "")); ax.set_ylabel("count")
    ax.set_title(analysis["id"])
    ax.grid(alpha=0.15)
    fig.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value)


def figure_filename(analysis_id: str) -> str:
    prefix = safe_name(analysis_id)[:48] or "analysis"
    digest = hashlib.sha256(analysis_id.encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}.png"


def write_tables(output: Path, analyses, descriptive):
    table_dir = output / "tables"
    table_dir.mkdir(exist_ok=True)
    with (table_dir / "descriptive.csv").open("w", encoding="utf-8", newline="") as handle:
        fields = ["analysis_id", "outcome", "group", "kind", "level", "level_count", "n",
                  "mean", "sd", "median", "q1", "q3", "min", "max", "unit"]
        writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
        for column, desc in descriptive.items():
            if desc.get("kind") == "categorical":
                for level in desc.get("levels", []):
                    writer.writerow({"analysis_id": "__global__", "outcome": column, "group": "__all__", "kind": "categorical",
                                     "level": level.get("value"), "level_count": level.get("count"), "n": desc.get("n_nonmissing")})
            else:
                writer.writerow({"analysis_id": "__global__", "outcome": column, "group": "__all__",
                                 **{key: desc.get(key) for key in fields[3:]}})
        for analysis in analyses:
            for level, desc in analysis.get("descriptive_by_group", {}).items():
                writer.writerow({"analysis_id": analysis["id"], "outcome": analysis.get("outcome"), "group": level,
                                 **{key: desc.get(key) for key in fields[3:]}})
    with (table_dir / "inference.csv").open("w", encoding="utf-8", newline="") as handle:
        fields = ["analysis_id", "design", "variables", "method", "statistic", "df", "p", "p_adjusted",
                  "effect_name", "effect_value", "ci_low", "ci_high"]
        writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
        for analysis in analyses:
            result = analysis["result"]; effect = effect_summary(result.get("effect", {})); ci = effect.get("ci95") or [None, None]
            writer.writerow({"analysis_id": analysis["id"], "design": analysis["design"],
                             "variables": (analysis.get("outcome") or ", ".join(analysis.get("columns", []))
                                           if analysis["design"] in {"independent", "descriptive"}
                                           else f"{analysis.get('x')} vs {analysis.get('y')}"),
                             "method": result.get("method"), "statistic": result.get("statistic") if result.get("statistic") is not None else result.get("r"),
                             "df": result.get("df", result.get("df_between")), "p": result.get("p"),
                             "p_adjusted": result.get("p_family_adjusted"), "effect_name": effect.get("name"),
                             "effect_value": effect.get("value"), "ci_low": ci[0], "ci_high": ci[1]})
    with (table_dir / "posthoc.csv").open("w", encoding="utf-8", newline="") as handle:
        fields = ["analysis_id", "pair", "method", "statistic", "df", "p_raw", "p_adjusted", "effect", "effect_ci"]
        writer = csv.DictWriter(handle, fieldnames=fields); writer.writeheader()
        for analysis in analyses:
            for pair in analysis["result"].get("pairwise", []) or []:
                effect = effect_summary(pair.get("effect_size", {}))
                writer.writerow({"analysis_id": analysis["id"], "pair": pair.get("pair"), "method": pair.get("method"),
                                 "statistic": pair.get("statistic", pair.get("q")), "df": pair.get("df"),
                                 "p_raw": pair.get("p_raw", pair.get("p")), "p_adjusted": pair.get("p_adj", pair.get("p")),
                                 "effect": effect.get("value"), "effect_ci": json.dumps(effect.get("ci95"), ensure_ascii=False)})


def invocation_id(args) -> str:
    payload = {"case": str(Path(args.case).resolve()), "plan": str(Path(args.plan).resolve()),
               "output": str(Path(args.output).resolve())}
    for key in ("case", "plan"):
        path = Path(payload[key])
        payload[key + "_sha256"] = sha256_file(path) if path.is_file() else None
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def environment_record():
    versions = {"python": platform.python_version(), "platform": platform.platform(), "numpy": np.__version__}
    for package in ("scipy", "matplotlib"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = "unavailable"
    return versions


def run(args):
    case_path, plan_path = Path(args.case).resolve(), Path(args.plan).resolve()
    output = Path(args.output).resolve(); output.mkdir(parents=True, exist_ok=True)
    run_id = invocation_id(args)
    preliminary = empty_result("unknown")
    preliminary["reproducibility"] = {"invocation_id": run_id}
    preliminary["uncertainty"] = ["invocation started; inputs not yet validated"]
    write_json(output / "result.json", preliminary)
    for name in ("cleaned.csv", "cleaning_rules.json", "analysis_plan.json", "report.md", "run_log.json",
                 "raw_snapshot.csv", "raw_snapshot.tsv", "raw_snapshot.db", "raw_snapshot.sqlite", "raw_snapshot.sqlite3"):
        target = output / name
        if target.is_file():
            target.unlink()
    for folder, suffix in (("figures", ".png"), ("tables", ".csv")):
        directory = output / folder
        if directory.is_dir():
            for target in directory.iterdir():
                if target.is_file() and target.suffix == suffix:
                    target.unlink()
    if not case_path.is_file() or not plan_path.is_file():
        raise FileNotFoundError("case.json and analysis_plan.json are both required")
    case = json.loads(case_path.read_text(encoding="utf-8"))
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    task_path = Path(args.task).resolve() if args.task else case_path.parent / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
    case_id = case_identifier(case, case_path)
    items = expand_plan(plan)
    data_path = resolve_data_path(case, case_path, plan, plan_path)
    data_spec = plan.get("data", {})
    if data_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        columns, raw_rows, source_detail = read_sqlite(data_path, data_spec.get("table") or first_scalar(case, {"table_name"}),
                                                       data_spec.get("query") or first_scalar(case, {"sql_query"}))
    else:
        columns, raw_rows, source_detail = read_delimited(data_path, data_spec.get("encoding"), data_spec.get("delimiter"),
                                                          not data_spec.get("no_header", False))
    normalized, custom_missing = apply_missing_policy(columns, raw_rows, case, plan)
    conversions = apply_unit_conversions(columns, normalized, plan)
    typed_all, metadata, conversion_errors = infer_columns(columns, normalized, plan)
    duplicates = S.duplicate_report(raw_rows)
    kept, removed = deduplicate_rows(raw_rows) if plan.get("cleaning", {}).get("deduplicate", True) else (list(range(len(raw_rows))), [])
    typed = [typed_all[i] for i in kept]
    arrays = arrays_for(columns, typed, metadata)
    units = collect_units(case, columns, metadata, plan)
    descriptive = {}
    for j, column in enumerate(columns):
        if metadata[column]["kind"] == "numeric":
            descriptive[column] = S.describe(arrays[column], name=column, unit=units.get(column, ""))
        else:
            values = [row[j] for row in typed if row[j] is not None]
            counts = dict(sorted(Counter(values).items()))
            descriptive[column] = {"kind": "categorical", "n_nonmissing": len(values), "n_unique": len(counts),
                                   "levels": [{"value": key, "count": count} for key, count in list(counts.items())[:100]],
                                   "n_levels_omitted_from_display": max(0, len(counts) - 100)}
    outliers = {column: S.iqr_outliers(array) for column, array in arrays.items()}
    uncertainty = []
    for column, detail in descriptive.items():
        if detail.get("n_levels_omitted_from_display", 0):
            uncertainty.append(f"{column}: only 100 of {detail['n_unique']} category frequencies are displayed")
    if not task_text:
        uncertainty.append("task.md was not found; plan coverage is checked against the supplied plan only")
    if source_detail["n_quarantined_records"]:
        uncertainty.append(f"{source_detail['n_quarantined_records']} malformed rows were quarantined with source-line evidence")
    if conversion_errors:
        uncertainty.append(f"numeric conversion failures were excluded and recorded for {list(conversion_errors)}")
    for column, detail in S.missing_report(normalized, columns)["columns"].items():
        if detail["pct"] is not None and detail["pct"] > 20:
            uncertainty.append(f"{column} missingness is {detail['pct']}%; interpret complete-case results cautiously")
    for column in columns:
        if metadata[column]["kind"] == "numeric" and not units.get(column):
            uncertainty.append(f"unit not confirmed for {column}; numeric scale is reported without invented units")
    if removed:
        uncertainty.append(f"removed {len(removed)} raw exact duplicate rows; duplicate sensitivity is retained for every inferential analysis")
    quality = {"missing": S.missing_report(normalized, columns), "outliers": outliers,
               "duplicates": {**duplicates, "n_after": len(typed), "removed_rows": removed},
               "custom_missing_policy": custom_missing, "conversion_errors": conversion_errors,
               "quarantined_rows": source_detail["malformed_rows"]}
    changes = [{"step": "missing normalization", "n_affected": sum(v["missing"] for v in quality["missing"]["columns"].values()),
                "details": custom_missing},
               {"step": "explicit unit conversion", "n_affected": sum(v["n_converted"] for v in conversions.values()), "details": conversions},
               {"step": "raw exact-row deduplication", "n_affected": len(removed), "rows": removed},
               {"step": "malformed-row quarantine", "n_affected": len(source_detail["malformed_rows"]), "details": source_detail["malformed_rows"]},
               {"step": "outlier screening", "n_affected": 0, "note": "primary analyses retain outliers"}]
    repro = {"invocation_id": run_id, "code": "code/analyze_case.py and code/statskit.py",
             "script_sha256": sha256_file(Path(__file__).resolve()), "statskit_sha256": sha256_file(SCRIPT_DIR / "statskit.py"),
             "plan_sha256": sha256_file(plan_path), "input_sha256": {"case": sha256_file(case_path),
             "task": sha256_file(task_path) if task_path.is_file() else None},
             "data_sha256": {"raw": sha256_file(data_path)}, "dependencies": environment_record(),
             "random_seed": S.DEFAULT_SEED, "command_argv": ["python", str(Path(__file__).resolve()),
             "--case", str(case_path), "--plan", str(plan_path), "--task", str(task_path), "--output", str(output)]}
    planned_ids = [item["id"] for item in items]
    analyses, failures, sensitivity_issues, sensitivity_changes = [], {}, [], []

    def assemble(status="partial"):
        result = empty_result(case_id)
        primary = next((a for a in analyses if a["design"] != "descriptive"), analyses[0] if analyses else None)
        primary_result = primary["result"] if primary else {}
        result.update({"status": status,
            "input": {"case_path": str(case_path), "task_path": str(task_path) if task_path.is_file() else None,
                      "plan_path": str(plan_path), "data_source": str(data_path), "source_detail": source_detail,
                      "columns": columns, "column_metadata": metadata, "units": units,
                      "n_rows_original": len(raw_rows), "n_rows_analyzed_after_deduplication": len(typed)},
            "summary": {"main_result": interpretation(primary) if primary else "analysis not yet completed",
                        "n_rows_original": len(raw_rows), "n_rows_after_deduplication": len(typed),
                        "n_exact_duplicates_removed": len(removed), "n_analyses_planned": len(items),
                        "n_analyses_completed": sum(a["id"] not in failures for a in analyses), "n_analyses_failed": len(failures),
                        "key_findings": [a["interpretation"] for a in analyses]},
            "data_quality": quality, "descriptive": descriptive,
            "assumptions": primary_result.get("assumption", primary_result.get("normality", {})) if primary else {},
            "inference": primary_result, "effect_size": primary_result.get("effect", {}) if primary else {},
            "confidence_intervals": {"mean_difference": primary_result.get("mean_diff_ci95"),
                                     "effect_size": effect_summary(primary_result.get("effect", {}))},
            "interpretation": "\n".join(interpretation(a) for a in analyses), "analyses": analyses,
            "plan_coverage": {"planned_ids": planned_ids, "completed_ids": [a["id"] for a in analyses if a["id"] not in failures],
                              "pending_ids": [i for i in planned_ids if i not in {a["id"] for a in analyses} and i not in failures],
                              "failed": failures, "sensitivity_issues": sensitivity_issues,
                              "sensitivity_changes": sensitivity_changes},
            "sources": [str(case_path), str(plan_path), str(data_path)] + ([str(task_path)] if task_path.is_file() else []),
            "uncertainty": uncertainty, "change_records": changes, "reproducibility": repro})
        return apply_contract(result, case, plan)

    bootstrap = args.bootstrap if args.bootstrap is not None else int(plan.get("bootstrap", 200))
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        for item in items:
            try:
                analysis = execute_item(item, columns, typed, metadata, arrays, units, bootstrap)
                analysis["interpretation"] = interpretation(analysis)
                analyses.append(analysis)
            except Exception as exc:
                failures[item["id"]] = f"{type(exc).__name__}: {exc}"
            write_json(output / "result.json", assemble())
        apply_multiplicity(plan, items, analyses)
        # Raw-row duplicate sensitivity uses the same resampling and multiplicity workflow.
        if removed:
            raw_arrays = arrays_for(columns, typed_all, metadata)
            raw_analyses = []
            for item in items:
                if item["design"] == "descriptive":
                    continue
                try:
                    raw_analysis = execute_item(item, columns, typed_all, metadata, raw_arrays, units, bootstrap)
                    raw_analysis["interpretation"] = interpretation(raw_analysis)
                    raw_analyses.append(raw_analysis)
                except Exception as exc:
                    issue = {"id": item["id"], "error": f"{type(exc).__name__}: {exc}"}
                    sensitivity_issues.append(issue)
                    uncertainty.append(f"duplicate sensitivity failed: {issue}")
            apply_multiplicity(plan, items, raw_analyses)
            raw_by_id = {analysis["id"]: analysis for analysis in raw_analyses}
            for analysis in analyses:
                if analysis["design"] == "descriptive":
                    continue
                raw_analysis = raw_by_id.get(analysis["id"])
                if raw_analysis is None:
                    analysis["duplicate_sensitivity"] = {"id": analysis["id"], "error": "not estimable"}
                    continue
                primary_result, raw_result = analysis["result"], raw_analysis["result"]
                primary_sig = primary_result.get("family_significant_0.05", primary_result.get("significant_0.05"))
                raw_sig = raw_result.get("family_significant_0.05", raw_result.get("significant_0.05"))
                primary_effect = effect_summary(primary_result.get("effect", {})).get("value")
                raw_effect = effect_summary(raw_result.get("effect", {})).get("value")
                comparison = {"method_changed": primary_result.get("method") != raw_result.get("method"),
                              "significance_changed": primary_sig != raw_sig,
                              "primary_significant_0.05": primary_sig, "duplicates_retained_significant_0.05": raw_sig,
                              "effect_delta_deduplicated_minus_retained": (primary_effect - raw_effect)
                              if isinstance(primary_effect, (int, float)) and isinstance(raw_effect, (int, float)) else None}
                analysis["duplicate_sensitivity"] = {"id": analysis["id"], "deduplicated": primary_result,
                                                     "duplicates_retained": raw_result, "comparison": comparison}
                if comparison["significance_changed"]:
                    change = {"id": analysis["id"], "reason": "significance reversed after duplicate handling",
                              "comparison": comparison}
                    sensitivity_changes.append(change)
                    uncertainty.append(f"duplicate sensitivity changed significance for {analysis['id']}; both estimands are reported")
                    analysis["interpretation"] += " 去重敏感性出现显著性反转，当前结论需同时保留两种样本口径。"
                elif comparison["method_changed"]:
                    uncertainty.append(f"duplicate sensitivity changed test method for {analysis['id']}")
    for message in sorted({str(w.message) for w in caught}):
        uncertainty.append("Runtime warning: " + message)
    numerical_failures = dict(failures)
    for analysis in analyses:
        if analysis["design"] != "descriptive" and (analysis["result"].get("p") is None
                                                    or not effect_complete(analysis["result"].get("effect", {}))):
            numerical_failures[analysis["id"]] = analysis["result"].get("error", "missing valid p/effect/CI")
    if numerical_failures:
        failures = numerical_failures
    result = assemble("partial" if failures or sensitivity_issues else "completed")
    # Snapshot inputs and persist numerical evidence before figures.
    shutil.copyfile(data_path, output / ("raw_snapshot" + data_path.suffix.lower()))
    shutil.copyfile(plan_path, output / "analysis_plan.json")
    (output / "input_snapshot").mkdir(exist_ok=True)
    shutil.copyfile(case_path, output / "input_snapshot" / "case.json")
    if task_path.is_file(): shutil.copyfile(task_path, output / "input_snapshot" / "task.md")
    with (output / "cleaned.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle); writer.writerow(columns); writer.writerows(typed)
    result["reproducibility"]["data_sha256"]["cleaned"] = sha256_file(output / "cleaned.csv")
    result["reproducibility"]["raw_snapshot"] = "raw_snapshot" + data_path.suffix.lower()
    (output / "code").mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).resolve(), output / "code" / "analyze_case.py")
    shutil.copyfile(SCRIPT_DIR / "statskit.py", output / "code" / "statskit.py")
    write_json(output / "cleaning_rules.json", {"change_records": changes, "metadata": metadata, "units": units})
    write_tables(output, analyses, descriptive)
    write_json(output / "result.json", result)
    figure_errors = {}
    figures = []
    for analysis in analyses:
        path = output / "figures" / figure_filename(analysis["id"])
        try:
            create_figure(path, analysis, columns, typed, arrays)
            figures.append(path.relative_to(output).as_posix())
        except Exception as exc:
            figure_errors[analysis["id"]] = str(exc)
    result["artifacts"] = {"cleaned": "cleaned.csv", "tables": ["tables/descriptive.csv", "tables/inference.csv", "tables/posthoc.csv"],
                           "figures": figures, "report": "report.md", "plan": "analysis_plan.json"}
    if figure_errors:
        result["plan_coverage"]["figure_failures"] = figure_errors
        result["uncertainty"].append("figure generation failed: " + json.dumps(figure_errors, ensure_ascii=False))
    result["status"] = "partial" if failures or sensitivity_issues or figure_errors else "completed"
    result["interpretation"] = "\n".join(a["interpretation"] for a in analyses)
    if analyses:
        result["summary"]["main_result"] = analyses[0]["interpretation"]
        result["summary"]["key_findings"] = [a["interpretation"] for a in analyses]
    result = apply_contract(result, case, plan)
    # Checkpoint the final numerical/artifact status before optional report rendering.
    write_json(output / "result.json", result)
    write_json(output / "run_log.json", {"status": result["status"], "planned": len(items),
                                         "completed": result["summary"]["n_analyses_completed"],
                                         "failures": failures, "figure_failures": figure_errors,
                                         "sensitivity_issues": sensitivity_issues, "sensitivity_changes": sensitivity_changes,
                                         "warnings": [str(w.message) for w in caught]})
    report_lines = ["# Statistical analysis report", "", f"Case: {case_id}", f"Status: {result['status']}", "",
                    "## Planned analyses", ""]
    report_lines += [f"- {analysis['id']}: {analysis['interpretation']}" for analysis in analyses]
    if failures:
        report_lines += ["", "## Failures", ""] + [f"- {key}: {value}" for key, value in failures.items()]
    report_lines += ["", "## Limitations", ""] + [f"- {item}" for item in result["uncertainty"]]
    (output / "report.md").write_text("\n".join(report_lines) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--plan", default="/app/work/analysis_plan.json")
    parser.add_argument("--task", default=None)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--bootstrap", type=int, default=None)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    try:
        result = run(args)
        print(json.dumps({"status": result["status"], "case_id": result["case_id"],
                          "planned": result["summary"]["n_analyses_planned"],
                          "completed": result["summary"]["n_analyses_completed"],
                          "output": str(output / "result.json")}, ensure_ascii=False))
        return 0
    except Exception as exc:
        output.mkdir(parents=True, exist_ok=True)
        case_id = "unknown"
        try:
            case_id = case_identifier(json.loads(Path(args.case).read_text(encoding="utf-8")), Path(args.case))
        except Exception:
            pass
        existing = None
        try:
            existing = json.loads((output / "result.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        had_work = bool(existing and existing.get("analyses") and existing.get("reproducibility", {}).get("invocation_id") == invocation_id(args))
        failure = existing if had_work else empty_result(case_id)
        failure["status"] = "partial" if had_work else "failed"
        failure.setdefault("uncertainty", []).append(f"{type(exc).__name__}: {exc}")
        failure.setdefault("summary", {})["main_result"] = "partial results retained; later step failed" if had_work else "analysis failed; no result claimed"
        write_json(output / "result.json", failure)
        write_json(output / "run_log.json", {"status": failure["status"], "error": str(exc), "traceback": traceback.format_exc()})
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
