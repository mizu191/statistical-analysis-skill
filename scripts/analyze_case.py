#!/usr/bin/env python3
"""Run a reproducible statistical evidence package from an actual case input.

Examples (paths are examples, not fixed answers):
  python /skills/weekly-skill/scripts/analyze_case.py \
      --case /input/case.json --input-dir /input --output /app/output
  python /skills/weekly-skill/scripts/analyze_case.py \
      --case /input/case.json --data /input/measurements.csv \
      --group-by treatment --outcome response --output /app/output
  python /skills/weekly-skill/scripts/analyze_case.py \
      --case /input/case.json --data /input/followup.csv \
      --x baseline --y followup --paired --output /app/output

The runner is deterministic and never supplies scientific values from labels or
from the reference data dictionaries. It is a computation draft: the agent must
compare its selected design and fields with task.md and the output contract before
final delivery. Ambiguities and unresolved contract fields are reported, not hidden.
"""
from __future__ import annotations

import argparse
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
GROUP_HINTS = ("group", "group_by", "grouping", "treatment", "species", "class", "cultivar")
OUTCOME_HINTS = ("outcome", "response", "target", "dependent_variable", "measurement")
REQUIRED_FIELDS = ("case_id", "status", "summary", "data_quality", "descriptive",
                   "assumptions", "inference", "effect_size", "confidence_intervals",
                   "interpretation", "sources", "uncertainty", "change_records",
                   "reproducibility")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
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
    value = first_scalar(case, {"case_id"})
    if value is None:
        value = case.get("id") if isinstance(case.get("id"), (str, int)) else None
    return str(value) if value is not None else case_path.stem


def empty_result(case_id: str) -> dict:
    return {"case_id": case_id, "status": "partial",
            "summary": {"main_result": "analysis not yet completed"},
            "data_quality": {"missing": {}, "outliers": {}, "duplicates": {}},
            "descriptive": {}, "assumptions": {},
            "inference": {"method": None, "statistic": None, "df": None, "p": None},
            "effect_size": {"name": None, "value": None, "ci95": None},
            "confidence_intervals": {}, "interpretation": "No result yet.",
            "sources": [], "uncertainty": ["analysis has not completed"],
            "change_records": [], "reproducibility": {}}


def discover_sources(case: dict, case_path: Path, input_dir: Path, task_text: str, exclude_dir: Path | None = None) -> list[Path]:
    candidates: list[Path] = []

    def excluded(path: Path) -> bool:
        if exclude_dir is None:
            return False
        try:
            path.resolve().relative_to(exclude_dir.resolve())
            return True
        except ValueError:
            return False

    for value in recursive_values(case, {"data", "data_path", "data_file", "database", "sqlite", "csv", "file"}):
        if not isinstance(value, str):
            continue
        raw = Path(value)
        if raw.suffix.lower() not in DATA_SUFFIXES:
            continue
        possibilities = [raw] if raw.is_absolute() else [case_path.parent / raw, input_dir / raw]
        existing = [p for p in possibilities if p.is_file()]
        if not existing:
            raise FileNotFoundError(f"case-declared data source not found: {value}")
        for path in existing:
            if path not in candidates and not excluded(path):
                candidates.append(path)
    if input_dir.is_dir():
        for path in sorted(input_dir.rglob("*")):
            if path.is_file() and path.suffix.lower() in DATA_SUFFIXES and path not in candidates and not excluded(path):
                candidates.append(path)
    return [p for p in candidates if p.resolve() != case_path.resolve()]


def select_source(sources: list[Path], explicit: str | None, case: dict, task_text: str):
    if explicit:
        path = Path(explicit).resolve()
        if not path.is_file():
            raise FileNotFoundError(f"data file not found: {path}")
        return path, []
    if not sources:
        raise FileNotFoundError("no CSV/TSV/SQLite data source found; pass --data explicitly")
    if len(sources) == 1:
        return sources[0], []
    context = (json.dumps(case, ensure_ascii=False) + "\n" + task_text).lower()
    mentioned = [p for p in sources if p.name.lower() in context or str(p).lower() in context]
    if len(mentioned) == 1:
        return mentioned[0], [f"Selected the uniquely referenced data source {mentioned[0]} from {len(sources)} candidates."]
    raise ValueError("ambiguous data sources; pass --data explicitly. Candidates=" + str([str(p) for p in sources]))


def read_sqlite(path: Path, table: str | None = None, query: str | None = None):
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        if not tables:
            raise ValueError("SQLite database contains no user tables")
        counts = []
        for name in tables:
            quoted_name = name.replace('"', '""')
            count = connection.execute(f'SELECT COUNT(*) FROM "{quoted_name}"').fetchone()[0]
            counts.append((name, count))
        if query:
            if not re.match(r"^\s*(SELECT|WITH)\b", query, flags=re.IGNORECASE):
                raise ValueError("only read-only SELECT/WITH queries are accepted")
            sql = query
            table = None
        else:
            if table is None:
                if len(tables) != 1:
                    raise ValueError(f"ambiguous SQLite tables {tables}; pass --table or --query explicitly")
                table = tables[0]
            if table not in tables:
                raise ValueError(f"SQLite table not found: {table}; available={tables}")
            quoted_table = table.replace('"', '""')
            column_rows = connection.execute(f'PRAGMA table_info("{quoted_table}")').fetchall()
            quoted_columns = ", ".join('"' + str(r[1]).replace('"', '""') + '"' for r in column_rows)
            sql = f'SELECT {quoted_columns} FROM "{quoted_table}"'
        cursor = connection.execute(sql)
        columns = [d[0] for d in cursor.description]
        rows = [list(r) for r in cursor.fetchall()]
        notes = [f"SQLite tables and row counts: {counts}; executed explicit read-only query."]
        return columns, rows, notes, {"table": table, "tables": counts, "query": sql}
    finally:
        connection.close()


def read_delimited(path: Path, encoding: str | None = None, delimiter: str | None = None,
                   has_header: bool = True):
    raw = path.read_bytes()
    text, used_encoding = None, encoding
    errors = []
    candidates = (encoding,) if encoding else ("utf-8-sig", "utf-8", "gb18030")
    for candidate in candidates:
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
    records = []
    for row in reader:
        if row == []:  # physical blank line; ',,,' remains an all-missing observation
            continue
        records.append((row, reader.line_num))
    if not records:
        raise ValueError("delimited data source is empty")
    if has_header:
        header = [str(v).strip() for v in records[0][0]]
        data_records = records[1:]
    else:
        header = [f"column_{i + 1}" for i in range(len(records[0][0]))]
        data_records = records
    seen, columns = {}, []
    for i, name in enumerate(header):
        name = name or f"column_{i + 1}"
        seen[name] = seen.get(name, 0) + 1
        columns.append(name if seen[name] == 1 else f"{name}__{seen[name]}")
    rows, malformed = [], []
    width = len(columns)
    for row, source_line in data_records:
        if len(row) != width:
            malformed.append({"source_line": source_line, "n_fields": len(row), "expected": width,
                              "raw": row, "disposition": "quarantined; never padded or truncated"})
        else:
            rows.append(row)
    notes = [f"Read encoding={used_encoding}, delimiter={delimiter!r}, has_header={has_header}."]
    if malformed:
        notes.append(f"{len(malformed)} malformed rows were quarantined and excluded from inference; result must remain partial.")
    detail = {"encoding": used_encoding, "delimiter": delimiter, "has_header": has_header,
              "malformed_rows": malformed, "n_data_records": len(data_records),
              "n_valid_records": len(rows), "n_quarantined_records": len(malformed)}
    return columns, rows, notes, detail


NUMBER_RE = re.compile(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*([^\s].*)?$")
THOUSANDS_RE = re.compile(r"^([+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([^\s].*)?$")


def is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in S.MISSING_STRINGS
    try:
        return bool(np.isnan(value))
    except TypeError:
        return False


def apply_missing_policy(columns, rows, case):
    """Apply case-declared missing sentinels, including numeric codes such as -999."""
    policies = list(recursive_values(case, {"missing_values", "missing_sentinels", "na_values"}))
    normalized = [list(row) for row in rows]
    report = {}
    for j, column in enumerate(columns):
        tokens = []
        for policy in policies:
            if isinstance(policy, dict) and column in policy:
                declared = policy[column]
                tokens.extend(declared if isinstance(declared, list) else [declared])
            elif isinstance(policy, list):
                tokens.extend(policy)
            elif not isinstance(policy, dict):
                tokens.append(policy)
        indices = []
        for i, row in enumerate(rows):
            raw_value = row[j]
            matched = False
            for token in tokens:
                if raw_value is None:
                    continue
                if str(raw_value).strip().casefold() == str(token).strip().casefold():
                    matched = True
                else:
                    try:
                        matched = float(raw_value) == float(token)
                    except (TypeError, ValueError):
                        pass
                if matched:
                    break
            if matched:
                normalized[i][j] = None
                indices.append(i)
        if indices:
            report[column] = {"tokens": [str(t) for t in tokens], "n_replaced_with_missing": len(indices),
                              "row_indices_0based": indices}
    for row in normalized:
        for j, value in enumerate(row):
            if is_missing(value):
                row[j] = None
    return normalized, report


def parse_number(value):
    if isinstance(value, (int, float, np.number)) and not isinstance(value, bool):
        number = float(value)
        return (number, "") if math.isfinite(number) else (None, None)
    if is_missing(value):
        return None, None
    text = str(value).strip()
    match = THOUSANDS_RE.match(text) or NUMBER_RE.match(text)
    if not match:
        return None, False
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None, False
    return (number, (match.group(2) or "").strip()) if math.isfinite(number) else (None, None)


def make_unique(values):
    return len(set(values)) if values else 0


def infer_columns(columns, rows):
    """Infer numeric columns with explicit conversion and unit evidence."""
    typed = [[None] * len(columns) for _ in rows]
    metadata = {}
    conversion_errors = {}
    for j, column in enumerate(columns):
        original = [row[j] for row in rows]
        observed = [v for v in original if not is_missing(v)]
        parsed = [parse_number(v) for v in observed]
        successes = [p for p in parsed if p[1] is not False and p[0] is not None]
        numeric = len(observed) >= 3 and len(successes) / len(observed) >= 0.8
        errors = []
        if numeric:
            suffixes = sorted({p[1] for p in successes if p[1]})
            if len(suffixes) > 1:
                raise ValueError(f"mixed unit suffixes in column '{column}': {suffixes}; "
                                 "explicit conversion to a common unit is required before analysis")
            for i, value in enumerate(original):
                number, suffix = parse_number(value)
                if is_missing(value):
                    typed[i][j] = None
                elif suffix is False or number is None:
                    typed[i][j] = None
                    errors.append({"row_0based": i, "raw": str(value)})
                else:
                    typed[i][j] = number
            metadata[column] = {"kind": "numeric", "unit_suffixes": suffixes,
                                "unit_status": "parsed from values" if suffixes else "not present in values",
                                "n_observed_original": len(observed), "n_numeric_parsed": len(successes),
                                "n_conversion_failures": len(errors)}
        else:
            for i, value in enumerate(original):
                typed[i][j] = None if is_missing(value) else value
            values = [str(v) for v in observed]
            metadata[column] = {"kind": "categorical", "n_observed_original": len(observed),
                                "n_unique": make_unique(values), "examples": sorted(set(values))[:10]}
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


def numeric_arrays(columns, typed, metadata):
    arrays = {}
    for j, column in enumerate(columns):
        if metadata[column]["kind"] == "numeric":
            arrays[column] = np.array([np.nan if row[j] is None else float(row[j]) for row in typed], dtype=float)
    return arrays


def categorical_groups(columns, typed, metadata, arrays):
    groups = {}
    for j, column in enumerate(columns):
        values = [row[j] for row in typed]
        nonmissing = [v for v in values if v is not None]
        if not nonmissing:
            continue
        # Numeric class labels remain grouping candidates despite numeric storage.
        if metadata[column]["kind"] == "categorical":
            keys = [str(v) for v in nonmissing]
        elif column in arrays:
            finite = arrays[column][np.isfinite(arrays[column])]
            if len(finite) < 6 or not np.all(np.equal(finite, np.round(finite))):
                continue
            keys = [str(v) for v in nonmissing]
        else:
            continue
        unique = sorted(set(keys))
        if not (2 <= len(unique) <= 6):
            continue
        counts = {key: keys.count(key) for key in unique}
        if min(counts.values()) >= 3 and max(counts.values()) < 0.95 * len(keys):
            groups[column] = {"levels": unique, "counts": counts}
    return groups


def choose_group(group_candidates, explicit, columns):
    if explicit:
        if explicit not in columns:
            raise ValueError(f"group-by column not found: {explicit}")
        return explicit, "explicit CLI argument"
    if not group_candidates:
        return None, "no eligible grouping column detected"
    for hint in GROUP_HINTS:
        for column in group_candidates:
            if hint in column.lower():
                return column, f"column-name hint '{hint}'; confirm against task"
    selected = sorted(group_candidates, key=lambda c: (len(group_candidates[c]["levels"]), columns.index(c)))[0]
    return selected, "lowest-cardinality eligible candidate; confirm against task"


def choose_outcome(numeric_columns, group, explicit, case):
    if explicit:
        if explicit not in numeric_columns:
            raise ValueError(f"outcome must be a numeric column: {explicit}")
        return explicit, "explicit CLI argument"
    hinted = first_scalar(case, set(OUTCOME_HINTS))
    if hinted in numeric_columns:
        return hinted, "case metadata"
    eligible = [c for c in numeric_columns if c != group]
    if not eligible:
        return None, "no numeric outcome available"
    return eligible[-1], "last numeric column fallback; confirm against task"


def collect_units(case, columns, metadata):
    units = {column: "" for column in columns}

    def visit(obj):
        if isinstance(obj, dict):
            name = next((obj[k] for k in ("name", "field", "column", "variable")
                         if k in obj and isinstance(obj[k], str)), None)
            if name in units and isinstance(obj.get("unit"), (str, int, float)):
                units[name] = str(obj["unit"])
            for key, value in obj.items():
                if key == "units" and isinstance(value, dict):
                    for column, unit in value.items():
                        if column in units and isinstance(unit, (str, int, float)):
                            units[column] = str(unit)
                visit(value)
        elif isinstance(obj, list):
            for value in obj:
                visit(value)
    visit(case)
    for column in columns:
        suffixes = metadata[column].get("unit_suffixes", [])
        value_unit = suffixes[0] if len(suffixes) == 1 else ""
        if units[column] and value_unit and units[column].strip().casefold() != value_unit.strip().casefold():
            raise ValueError(f"unit conflict for '{column}': dictionary={units[column]!r}, values={value_unit!r}; "
                             "explicit conversion is required")
        if not units[column] and value_unit:
            units[column] = value_unit
        match = re.search(r"[\[(]([^)\]]+)[)\]]", column)
        if not units[column] and match:
            units[column] = match.group(1).strip()
    return units


def descriptive_results(columns, typed, metadata, arrays, units):
    output = {}
    for j, column in enumerate(columns):
        if metadata[column]["kind"] == "numeric":
            output[column] = S.describe(arrays[column], name=column, unit=units.get(column, ""))
        else:
            values = [str(row[j]) for row in typed if row[j] is not None]
            counts = {value: values.count(value) for value in sorted(set(values))}
            n = len(values)
            output[column] = {"variable": column, "kind": "categorical", "n_nonmissing": n,
                              "n_unique": len(counts),
                              "levels": [{"value": key, "count": count,
                                          "pct_nonmissing": S._fmt(100 * count / n) if n else None}
                                         for key, count in counts.items()]}
    return output


def effect_brief(effect):
    if not isinstance(effect, dict) or not effect:
        return "未估计"
    parts = []
    for key in ("d", "hedges_g", "cohens_dz", "rank_biserial_r", "eta_squared", "omega_squared",
                "eta_squared_H", "value", "r"):
        if effect.get(key) is not None:
            parts.append(f"{key}={effect[key]}")
    ci = effect.get("ci95")
    if isinstance(ci, dict) and ci.get("ci") is not None:
        parts.append(f"95% CI={ci['ci']} ({ci.get('method', 'method stated')})")
    elif isinstance(ci, list):
        parts.append(f"95% CI={ci}")
    elif effect.get("ci95_d") is not None:
        parts.append(f"d 的 95% CI={effect['ci95_d']} ({effect.get('ci_method', 'approximate')})")
    elif effect.get("ci95_eta_squared") is not None:
        parts.append(f"eta squared 的 95% CI={effect['ci95_eta_squared']}")
    return "; ".join(parts) if parts else "详见 effect_size"


def analysis_interpretation(result, outcome, group, unit, groups=None):
    method = result.get("method")
    p = result.get("p")
    display_p = result.get("p_family_adjusted", p)
    if not method or p is None:
        return f"{outcome}: 未能进行有效推断（{result.get('error', '统计量不可估计')}）；仅报告可计算结果。"
    significant = result.get("family_significant_0.05", result.get("significant_0.05"))
    if significant is None:
        significant = float(display_p) < 0.05
    evidence = "证据支持组间/变量间存在统计关联或差异" if significant else "现有数据未提供足够证据判定存在差异或关联"
    effect = result.get("effect", {})
    effect_text = effect_brief(effect)
    ci = result.get("mean_diff_ci95")
    ci_text = f"；位置差估计与区间={json.dumps(ci, ensure_ascii=False)}" if ci else "；区间口径见 effect/confidence_intervals，不能解释为个体取值范围"
    n_text = f"；各组 n={groups}" if groups else ""
    return (f"{outcome}（单位：{unit or '未确认'}）采用 {method}，统计量={result.get('statistic')}，"
            f"df={result.get('df', result.get('df_between'))}，p={p}，"
            + (f"跨结局/预测变量 Holm 校正 p={display_p}，" if display_p != p else "")
            + f"{evidence}{n_text}。"
            f"效应量={effect_text}{ci_text}。统计显著不自动等同于实际意义；实际意义需领域阈值，"
            "并受数据清洗、异常值、独立性和分布假设限制。")


def run_analyses(columns, typed, metadata, arrays, units, case, args, uncertainty, progress_callback=None):
    numeric_columns = [c for c in columns if metadata[c]["kind"] == "numeric"]
    group_candidates = categorical_groups(columns, typed, metadata, arrays)
    case_group = first_scalar(case, {"group_by", "grouping_variable", "group_column"})
    selected_group_arg = args.group_by or case_group
    group, group_reason = choose_group(group_candidates, selected_group_arg, columns)
    if case_group and not args.group_by and group == case_group:
        group_reason = "case metadata"
    outcome, outcome_reason = choose_outcome(numeric_columns, group, args.outcome, case)
    if group_reason.startswith(("column-name", "lowest")):
        uncertainty.append(f"Grouping inference: {group_reason}; selected={group}")
    if outcome_reason.endswith("confirm against task"):
        uncertainty.append(f"Outcome inference: {outcome_reason}; selected={outcome}")
    analyses = []
    if args.paired:
        if not args.x or not args.y:
            raise ValueError("--paired requires --x and --y numeric columns")
        if args.x not in numeric_columns or args.y not in numeric_columns:
            raise ValueError("paired --x/--y columns must be numeric")
        unit_x, unit_y = units.get(args.x, ""), units.get(args.y, "")
        if unit_x and unit_y and unit_x.strip().casefold() != unit_y.strip().casefold():
            raise ValueError(f"paired columns have incompatible units: {args.x}={unit_x}, {args.y}={unit_y}")
        result = S.compare_two(arrays[args.x], arrays[args.y], paired=True,
                               bootstrap_iterations=args.bootstrap)
        interpretation = analysis_interpretation(result, f"{args.x} - {args.y}", None, unit_x or unit_y)
        analyses.append({"design": "paired", "x": args.x, "y": args.y, "result": result,
                         "unit": unit_x or unit_y, "x_unit": unit_x, "y_unit": unit_y,
                         "interpretation": interpretation})
        if progress_callback:
            progress_callback(analyses)
        return analyses, {"group": None, "outcome": None, "selection": "explicit paired columns"}

    if group:
        # Analyze only the task-selected outcome. A fallback outcome is singular and explicitly disclosed.
        candidates = [outcome] if outcome in numeric_columns and outcome != group else []
        if not candidates:
            return [], {"group": group, "outcome": outcome, "selection": group_reason + "; " + outcome_reason}
        group_index = columns.index(group)
        raw_labels = [row[group_index] for row in typed]
        levels = sorted({str(v) for v in raw_labels if v is not None})
        for current_outcome in candidates:
            groups, kept_counts, original_counts = [], {}, {}
            for level in levels:
                original_counts[level] = sum(1 for label in raw_labels if label is not None and str(label) == level)
                values = [arrays[current_outcome][i] for i, label in enumerate(raw_labels)
                          if label is not None and str(label) == level and np.isfinite(arrays[current_outcome][i])]
                groups.append(np.asarray(values, dtype=float))
                kept_counts[level] = len(values)
            if len(groups) == 2:
                result = S.compare_two(groups[0], groups[1], bootstrap_iterations=args.bootstrap)
            elif len(groups) >= 3:
                result = S.compare_many(groups, levels, bootstrap_iterations=args.bootstrap)
            else:
                continue
            result["analysis_filtering"] = {
                "group_missing_excluded": int(sum(label is None for label in raw_labels)),
                "original_group_n": original_counts, "analyzed_group_n": kept_counts,
                "outcome_missing_or_nonfinite_excluded_per_group": {
                    level: original_counts[level] - kept_counts[level] for level in levels}}
            result["confidence_intervals_detail"] = {
                "group_means": {level: S.mean_ci(values) for level, values in zip(levels, groups)},
                "pairwise_mean_differences": [p for p in result.get("pairwise", [])
                                               if p.get("ci95") is not None or p.get("mean_diff_ci95") is not None],
                "note": "Group mean intervals are descriptive; pairwise interval/multiplicity methods are stated per comparison."}
            interpretation = analysis_interpretation(result, current_outcome, group,
                                                     units.get(current_outcome, ""), kept_counts)
            analyses.append({"design": "independent_groups", "group_by": group,
                             "outcome": current_outcome, "unit": units.get(current_outcome, ""),
                             "levels": levels, "group_n": kept_counts,
                             "result": result, "interpretation": interpretation})
            if progress_callback:
                progress_callback(analyses)
        return analyses, {"group": group, "outcome": outcome, "selection": group_reason + "; " + outcome_reason}

    # Ungrouped data: correlate predictors with an explicit or last-numeric outcome.
    if args.x and args.y:
        pairs = [(args.x, args.y)]
    elif outcome:
        pairs = [(c, outcome) for c in numeric_columns if c != outcome]
    else:
        pairs = []
    for x_name, y_name in pairs:
        if x_name not in numeric_columns or y_name not in numeric_columns:
            uncertainty.append(f"Skipped nonnumeric correlation columns: {x_name}, {y_name}")
            continue
        result = S.pearson_or_spearman(arrays[x_name], arrays[y_name])
        analyses.append({"design": "correlation", "x": x_name, "y": y_name,
                         "x_unit": units.get(x_name, ""), "y_unit": units.get(y_name, ""),
                         "result": result, "interpretation": ""})
        if progress_callback:
            progress_callback(analyses)
    if len(analyses) > 1:
        valid = [i for i, analysis in enumerate(analyses) if analysis["result"].get("p_exact") is not None]
        adjusted = S._holm([analyses[i]["result"]["p_exact"] for i in valid])
        for index, adjusted_p in zip(valid, adjusted):
            result = analyses[index]["result"]
            result["p_family_adjusted"] = S._fmt(adjusted_p)
            result["family_significant_0.05"] = bool(adjusted_p < 0.05)
            result["multiplicity_family"] = {"method": "Holm across predictor-outcome correlations",
                                             "n_tests": len(valid)}
    for analysis in analyses:
        analysis["interpretation"] = analysis_interpretation(
            analysis["result"], f"{analysis['x']} vs {analysis['y']}", None, units.get(analysis["y"], ""))
    if progress_callback and analyses:
        progress_callback(analyses)
    return analyses, {"group": None, "outcome": outcome, "selection": outcome_reason}


def contract_fields(contract):
    fields = []

    def parse(obj, direct_mapping=False):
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
                    value = obj[key]
                    if isinstance(value, dict):
                        fields.extend(str(k) for k in value)
                    else:
                        parse(value)
            if direct_mapping and not recognized:
                metadata = {"title", "description", "type", "version", "schema", "additionalProperties"}
                for key, value in obj.items():
                    if key not in metadata and isinstance(value, (dict, list, str)):
                        fields.append(str(key))
    parse(contract, direct_mapping=True)
    return list(dict.fromkeys(fields))


def apply_contract(result, case):
    contracts = [case["output_contract"]] if "output_contract" in case else list(recursive_values(case, {"output_contract"}))
    unresolved = []
    for contract in contracts:
        for field in contract_fields(contract):
            value = result.get(field)
            empty_required_object = field in {"summary", "descriptive", "inference", "effect_size", "reproducibility"} and not value
            if value is None or empty_required_object:
                result[field] = None
                unresolved.append(field)
    if unresolved:
        result.setdefault("uncertainty", []).append(
            "Output-contract fields absent, null, or empty were marked unresolved and require agent completion: "
            + ", ".join(sorted(set(unresolved))))
        if result.get("status") != "failed":
            result["status"] = "partial"
        result["unresolved_output_contract_fields"] = sorted(set(unresolved))
    return result


def create_figure(path: Path, analysis: dict, typed, columns, arrays):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        return f"matplotlib unavailable: {exc}"
    result = analysis["result"]
    fig, ax = plt.subplots(figsize=(8, 5), dpi=140)
    if analysis["design"] == "independent_groups":
        group, outcome = analysis["group_by"], analysis["outcome"]
        group_index = columns.index(group)
        labels = [row[group_index] for row in typed]
        data = []
        for level in analysis["levels"]:
            data.append(np.array([arrays[outcome][i] for i, label in enumerate(labels)
                                  if label is not None and str(label) == level and np.isfinite(arrays[outcome][i])]))
        ax.boxplot(data, showmeans=True)
        ax.set_xticks(range(1, len(data) + 1))
        ax.set_xticklabels([f"{level}\nn={len(values)}" for level, values in zip(analysis["levels"], data)])
        rng = np.random.default_rng(S.DEFAULT_SEED)
        for i, values in enumerate(data, start=1):
            jitter = rng.uniform(-0.06, 0.06, len(values))
            ax.scatter(np.full(len(values), i) + jitter, values, s=9, alpha=0.35, color="black")
        ax.set_xlabel(group)
        outcome_unit = analysis.get("unit", "")
        ax.set_ylabel(f"{outcome} ({outcome_unit})" if outcome_unit else outcome)
        ax.set_title(f"{outcome} by {group}")
    else:
        x_name = analysis.get("x")
        y_name = analysis.get("y")
        if x_name not in arrays or y_name not in arrays:
            plt.close(fig)
            return "figure skipped: x/y not numeric arrays"
        x, y = arrays[x_name], arrays[y_name]
        keep = np.isfinite(x) & np.isfinite(y)
        ax.scatter(x[keep], y[keep], s=18, alpha=0.65)
        x_unit, y_unit = analysis.get("x_unit", ""), analysis.get("y_unit", "")
        ax.set_xlabel(f"{x_name} ({x_unit})" if x_unit else x_name)
        ax.set_ylabel(f"{y_name} ({y_unit})" if y_unit else y_name)
        ax.set_title(f"{x_name} vs {y_name} (n={int(keep.sum())})")
    ax.grid(alpha=0.2)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
    return None


def copy_code(output: Path):
    for source in (Path(__file__).resolve(), SCRIPT_DIR / "statskit.py"):
        target = output / "code" / source.name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)


def environment_record():
    versions = {"python": platform.python_version(), "platform": platform.platform(),
                "numpy": np.__version__}
    try:
        versions["scipy"] = importlib.metadata.version("scipy")
    except importlib.metadata.PackageNotFoundError:
        versions["scipy"] = "unavailable"
    try:
        versions["matplotlib"] = importlib.metadata.version("matplotlib")
    except importlib.metadata.PackageNotFoundError:
        versions["matplotlib"] = "unavailable"
    return versions


def _legacy_run_before_strict_audit(args):
    case_path = Path(args.case).resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    case = json.loads(case_path.read_text(encoding="utf-8")) if case_path.is_file() else {}
    case_id = case_identifier(case, case_path)
    preliminary = empty_result(case_id)
    preliminary["sources"] = [str(case_path)]
    write_json(output / "result.json", preliminary)  # honest recoverable artifact before computation

    task_path = Path(args.task).resolve() if args.task else case_path.parent / "task.md"
    task_text = task_path.read_text(encoding="utf-8") if task_path.is_file() else ""
    data_path = Path(args.data).resolve() if args.data else None
    if data_path is None:
        sources = discover_sources(case, case_path, Path(args.input_dir).resolve(), task_text, exclude_dir=output)
        data_path, notes = select_source(sources, None, case, task_text)
    else:
        if not data_path.is_file():
            raise FileNotFoundError(data_path)
        notes = []
    if data_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        columns, raw_rows, load_notes, source_detail = read_sqlite(data_path)
    else:
        columns, raw_rows, load_notes, source_detail = read_delimited(data_path)
    notes.extend(load_notes)

    original_missing = S.missing_report(raw_rows, columns)
    typed, metadata, conversion_errors = infer_columns(columns, raw_rows)
    original_duplicates = S.duplicate_report(raw_rows)
    kept_indices, removed_indices = deduplicate_rows(raw_rows)
    clean_raw = [raw_rows[i] for i in kept_indices]
    clean_typed = [typed[i] for i in kept_indices]
    arrays = numeric_arrays(columns, clean_typed, metadata)
    units = collect_units(case, columns, metadata)
    descriptive = descriptive_results(columns, clean_typed, metadata, arrays, units)
    outliers = {column: S.iqr_outliers(array) for column, array in arrays.items()}
    uncertainty = list(notes)
    if removed_indices:
        uncertainty.append("Exact duplicate rows were treated as duplicate records and first occurrences retained. "
                           "If repeated measurements can legitimately be identical and no record ID exists, confirm "
                           "deduplication with the data dictionary and provide a raw-row sensitivity analysis.")
    if conversion_errors:
        uncertainty.append("Some observed values failed numeric conversion and were excluded from numeric analyses; "
                           f"details in data_quality.conversion_errors: {list(conversion_errors)}")
    for column, info in metadata.items():
        if info.get("kind") == "numeric" and not units.get(column):
            uncertainty.append(f"Unit not confirmed for numeric column '{column}'.")

    analyses, selection = run_analyses(columns, clean_typed, metadata, arrays, units, case, args, uncertainty)
    primary = analyses[0] if analyses else None
    primary_result = primary["result"] if primary else {}
    result = empty_result(case_id)
    result.update({
        "status": "completed" if primary_result.get("p") is not None or not analyses else "partial",
        "input": {"case_path": str(case_path), "task_path": str(task_path) if task_path.is_file() else None,
                  "data_source": str(data_path), "source_detail": source_detail,
                  "columns": columns, "column_metadata": metadata, "units": units,
                  "n_rows_original": len(raw_rows), "n_rows_after_deduplication": len(clean_raw),
                  "analysis_selection": selection},
        "summary": {"main_result": primary["interpretation"] if primary else "descriptive statistics only; no eligible inferential design detected",
                    "n_rows_original": len(raw_rows), "n_rows_analyzed_after_deduplication": len(clean_raw),
                    "n_exact_duplicate_rows_removed": len(removed_indices),
                    "n_missing_cells_original": sum(v["missing"] for v in original_missing["columns"].values()),
                    "n_analyses": len(analyses)},
        "data_quality": {"missing": original_missing, "outliers": outliers,
                         "duplicates": {**original_duplicates, "n_after": len(clean_raw),
                                        "removed_row_indices_0based": removed_indices},
                         "conversion_errors": conversion_errors},
        "descriptive": descriptive,
        "assumptions": primary_result.get("assumption", primary_result.get("normality", {})) if primary else {},
        "inference": primary_result if primary else {"method": None, "p": None,
                         "note": "no eligible inferential design detected; inspect task or provide --group-by/--outcome/--x/--y"},
        "effect_size": primary_result.get("effect", {}) if primary else {"name": None, "value": None, "ci95": None},
        "confidence_intervals": {"mean_difference": primary_result.get("mean_diff_ci95"),
                                 "detail": primary_result.get("confidence_intervals_detail"),
                                 "effect_size": primary_result.get("effect", {}).get("ci95")} if primary else {},
        "interpretation": "\n".join(a["interpretation"] for a in analyses) if analyses else "仅完成描述统计；请依据任务指定比较或关联设计。",
        "analyses": analyses,
        "sources": [str(case_path), str(data_path)] + ([str(task_path)] if task_path.is_file() else []),
        "uncertainty": uncertainty,
        "change_records": [
            {"step": "exact full-row deduplication", "reason": "avoid inflated sample size",
             "n_affected": len(removed_indices), "rows": removed_indices},
            {"step": "numeric conversion and missing sentinels", "reason": "preserve typed missingness; never replace missing with zero",
             "n_affected": sum(len(v) for v in conversion_errors.values()), "details": conversion_errors},
            {"step": "per-analysis complete-case filtering", "reason": "use finite values required by each design",
             "n_affected": None, "details": "see n in each descriptive/inference result"},
            {"step": "outlier screening only", "reason": "Tukey flags are not automatic deletion", "n_affected": 0}
        ],
        "reproducibility": {"code": "code/analyze_case.py and code/statskit.py",
                            "script_sha256": sha256_file(Path(__file__).resolve()),
                            "statskit_sha256": sha256_file(SCRIPT_DIR / "statskit.py"),
                            "dependencies": environment_record(), "random_seed": S.DEFAULT_SEED,
                            "data_sha256": {"raw": sha256_file(data_path)},
                            "command": " ".join(sys.argv), "deterministic": True}
    })
    result = apply_contract(result, case)

    clean_path = output / "cleaned.csv"
    with clean_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(clean_typed)
    result["reproducibility"]["data_sha256"]["cleaned"] = sha256_file(clean_path)
    if primary:
        figure_note = create_figure(output / "primary_analysis.png", primary, clean_typed, columns, arrays)
        if figure_note:
            result["uncertainty"].append(figure_note)
        else:
            result["reproducibility"]["figure"] = "primary_analysis.png"
    copy_code(output)
    write_json(output / "cleaning_rules.json", {"change_records": result["change_records"],
                                                "column_metadata": metadata})
    write_json(output / "result.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", default="/input/case.json")
    parser.add_argument("--task", default=None)
    parser.add_argument("--input-dir", default="/input")
    parser.add_argument("--data", default=None)
    parser.add_argument("--output", default="/app/output")
    parser.add_argument("--group-by", default=None)
    parser.add_argument("--outcome", default=None)
    parser.add_argument("--x", default=None)
    parser.add_argument("--y", default=None)
    parser.add_argument("--table", default=None)
    parser.add_argument("--query", default=None)
    parser.add_argument("--encoding", default=None)
    parser.add_argument("--delimiter", default=None)
    parser.add_argument("--no-header", action="store_true")
    parser.add_argument("--paired", action="store_true")
    parser.add_argument("--bootstrap", type=int, default=200)
    args = parser.parse_args()
    output = Path(args.output).resolve()
    try:
        result = run(args)
        write_json(output / "run_log.json", {"status": result["status"], "case_id": result["case_id"],
                                             "n_analyses": len(result.get("analyses", [])),
                                             "completion_blockers": result.get("completion_blockers", []),
                                             "uncertainty_count": len(result.get("uncertainty", []))})
        print(json.dumps({"status": result["status"], "case_id": result["case_id"],
                          "output": str(output / "result.json"),
                          "n_analyses": len(result.get("analyses", []))}, ensure_ascii=False))
        return 0
    except Exception as exc:
        output.mkdir(parents=True, exist_ok=True)
        case, case_id = {}, "unknown"
        try:
            case_path = Path(args.case)
            case = json.loads(case_path.read_text(encoding="utf-8"))
            case_id = case_identifier(case, case_path)
        except Exception:
            pass
        existing = None
        try:
            existing = json.loads((output / "result.json").read_text(encoding="utf-8"))
        except Exception:
            pass
        had_work = bool(existing and (existing.get("analyses") or existing.get("descriptive"))
                        and existing.get("reproducibility", {}).get("invocation_id") == invocation_id(args))
        failure = existing if had_work else empty_result(case_id)
        failure["status"] = "partial" if had_work else "failed"
        failure.setdefault("summary", {})["main_result"] = (
            "partial numerical results retained; a later step failed" if had_work else
            "analysis failed; no statistical result claimed")
        failure.setdefault("uncertainty", []).append(f"{type(exc).__name__}: {exc}")
        failure["reproducibility"] = {**failure.get("reproducibility", {}),
                                      "dependencies": environment_record(), "command_argv": sys.argv}
        failure = apply_contract(failure, case)
        write_json(output / "result.json", failure)
        write_json(output / "run_log.json", {"status": failure["status"], "error": str(exc),
                                             "traceback": traceback.format_exc(),
                                             "partial_results_preserved": had_work})
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def task_requires_inference(task_text: str, case: dict) -> bool:
    text = (task_text + "\n" + json.dumps(case, ensure_ascii=False)).lower()
    keywords = ("组间", "差异", "比较", "检验", "显著", "方差分析", "相关", "关联", "效应量",
                "置信区间", "infer", "compare", "difference", "anova", "t-test", "correlat",
                "significan", "effect size", "confidence interval")
    return any(keyword in text for keyword in keywords)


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


def effect_complete(effect: dict) -> bool:
    if not isinstance(effect, dict):
        return False
    has_value = any(effect.get(key) is not None for key in
                    ("d", "hedges_g", "cohens_dz", "rank_biserial_r", "eta_squared",
                     "omega_squared", "eta_squared_H", "value", "r"))
    has_ci = any(valid_interval(effect.get(key)) for key in
                 ("ci95", "ci95_d", "ci95_hedges_g", "ci95_eta_squared", "bootstrap_ci95"))
    return has_value and has_ci


def effect_ci_record(effect: dict):
    """Map the estimator-specific effect interval without silently mixing d and g."""
    if not isinstance(effect, dict):
        return None
    for key in ("ci95", "ci95_d", "ci95_hedges_g", "ci95_eta_squared", "bootstrap_ci95"):
        value = effect.get(key)
        if valid_interval(value):
            estimator = {"ci95_d": "d", "ci95_hedges_g": "hedges_g",
                         "ci95_eta_squared": "eta_squared"}.get(key, effect.get("name"))
            return {"source_field": key, "estimator": estimator, "ci": value,
                    "method": effect.get("ci_method") or (value.get("method") if isinstance(value, dict) else None)}
    return None


def invocation_id(args) -> str:
    """Deterministic run identity prevents recovery of another case's checkpoint."""
    case_path = Path(args.case).resolve()
    payload = {"case_path": str(case_path), "output": str(Path(args.output).resolve()),
               "data": str(Path(args.data).resolve()) if args.data else None,
               "task": str(Path(args.task).resolve()) if args.task else None,
               "case_sha256": sha256_file(case_path) if case_path.is_file() else None}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def canonical_command(args) -> list[str]:
    command = ["python", str(Path(__file__).resolve()), "--case", str(Path(args.case).resolve()),
               "--input-dir", str(Path(args.input_dir).resolve()), "--output", str(Path(args.output).resolve()),
               "--bootstrap", str(args.bootstrap)]
    for name, flag in (("task", "--task"), ("data", "--data"), ("group_by", "--group-by"),
                       ("outcome", "--outcome"), ("x", "--x"), ("y", "--y"),
                       ("table", "--table"), ("query", "--query"), ("encoding", "--encoding"),
                       ("delimiter", "--delimiter")):
        value = getattr(args, name, None)
        if value is not None:
            command.extend([flag, str(value)])
    if getattr(args, "paired", False):
        command.append("--paired")
    if getattr(args, "no_header", False):
        command.append("--no-header")
    return command


def run(args):
    """Strict audited runner; a completed status requires task-level evidence."""
    case_path = Path(args.case).resolve()
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    run_id = invocation_id(args)
    preliminary = empty_result("unknown")
    preliminary["uncertainty"] = ["invocation started; case has not yet been validated"]
    preliminary["reproducibility"] = {"invocation_id": run_id}
    write_json(output / "result.json", preliminary)
    for stale in ("primary_analysis.png", "cleaned.csv", "cleaning_rules.json", "analysis_checkpoint.json",
                  "raw_snapshot.csv", "raw_snapshot.tsv", "raw_snapshot.db", "raw_snapshot.sqlite", "raw_snapshot.sqlite3"):
        stale_path = output / stale
        if stale_path.is_file():
            stale_path.unlink()
    if not case_path.is_file():
        raise FileNotFoundError(f"case file not found: {case_path}")
    case = json.loads(case_path.read_text(encoding="utf-8"))
    case_id = case_identifier(case, case_path)
    case_id_declared = first_scalar(case, {"case_id"}) is not None or isinstance(case.get("id"), (str, int))
    preliminary = empty_result(case_id)
    preliminary["sources"] = [str(case_path)]
    preliminary["uncertainty"] = ["analysis is in progress"]
    preliminary["reproducibility"] = {"invocation_id": run_id}
    write_json(output / "result.json", preliminary)

    task_path = Path(args.task).resolve() if args.task else case_path.parent / "task.md"
    task_exists = task_path.is_file()
    task_text = task_path.read_text(encoding="utf-8") if task_exists else ""
    notes = [] if task_exists else [f"task.md not found at {task_path}; task completion cannot be fully established"]
    data_path = Path(args.data).resolve() if args.data else None
    if data_path is None:
        sources = discover_sources(case, case_path, Path(args.input_dir).resolve(), task_text, exclude_dir=output)
        data_path, source_notes = select_source(sources, None, case, task_text)
        notes.extend(source_notes)
    elif not data_path.is_file():
        raise FileNotFoundError(data_path)
    if data_path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
        table = getattr(args, "table", None) or first_scalar(case, {"table_name", "sqlite_table"})
        query = getattr(args, "query", None) or first_scalar(case, {"sql_query", "sqlite_query"})
        columns, raw_rows, load_notes, source_detail = read_sqlite(data_path, table=table, query=query)
    else:
        columns, raw_rows, load_notes, source_detail = read_delimited(
            data_path, encoding=getattr(args, "encoding", None), delimiter=getattr(args, "delimiter", None),
            has_header=not getattr(args, "no_header", False))
    notes.extend(load_notes)
    n_source_rows = source_detail.get("n_data_records", len(raw_rows))
    normalized_rows, custom_missing = apply_missing_policy(columns, raw_rows, case)
    n_default_missing = sum(1 for row in raw_rows for value in row if is_missing(value))
    original_missing = S.missing_report(normalized_rows, columns)
    typed, metadata, conversion_errors = infer_columns(columns, normalized_rows)
    original_duplicates = S.duplicate_report(raw_rows)
    kept_indices, removed_indices = deduplicate_rows(raw_rows)
    _, normalized_removed = deduplicate_rows(normalized_rows)
    normalized_only_collisions = sorted(set(normalized_removed) - set(removed_indices))
    clean_raw = [normalized_rows[i] for i in kept_indices]
    clean_typed = [typed[i] for i in kept_indices]
    arrays = numeric_arrays(columns, clean_typed, metadata)
    units = collect_units(case, columns, metadata)
    descriptive = descriptive_results(columns, clean_typed, metadata, arrays, units)
    outliers = {column: S.iqr_outliers(array) for column, array in arrays.items()}
    uncertainty = list(notes)
    blocking_issues = []
    if not task_exists:
        blocking_issues.append("task.md is missing")
    if not case_id_declared:
        blocking_issues.append("case_id was not declared; filename fallback is not sufficient for completion")
        uncertainty.append("case_id is a filename fallback and requires confirmation")
    if source_detail.get("n_quarantined_records", 0):
        blocking_issues.append("malformed rows were quarantined; inspect and repair before completion")
    if conversion_errors:
        blocking_issues.append("numeric conversion failures require confirmation")
        uncertainty.append("Some observed values failed numeric conversion and were excluded from numeric analyses; "
                           f"details in data_quality.conversion_errors: {list(conversion_errors)}")
    high_missing = {column: detail["pct"] for column, detail in original_missing["columns"].items()
                    if detail["pct"] is not None and detail["pct"] > 20}
    if high_missing:
        blocking_issues.append(f"missingness exceeds 20% in {high_missing}; listwise-only inference is not certified complete")
    if normalized_only_collisions:
        uncertainty.append("Rows that collide only after missing-sentinel normalization were retained, not treated as raw exact duplicates: "
                           f"{normalized_only_collisions}")
    if removed_indices:
        uncertainty.append("Exact duplicate rows were treated as duplicate records and first occurrences retained. "
                           "A raw-row sensitivity result is retained because identical measurements need not be duplicate units.")
    for column, info in metadata.items():
        if info.get("kind") == "numeric" and not units.get(column):
            uncertainty.append(f"Unit not confirmed for numeric column '{column}'.")

    quality = {"missing": original_missing, "outliers": outliers,
               "duplicates": {**original_duplicates, "n_after": len(clean_raw),
                              "removed_row_indices_0based": removed_indices,
                              "normalized_only_collision_indices_retained": normalized_only_collisions},
               "conversion_errors": conversion_errors, "custom_missing_policy": custom_missing,
               "quarantined_rows": source_detail.get("malformed_rows", [])}
    change_records = [
        {"step": "default missing token normalization", "reason": "represent NULL, empty and standard text missing tokens consistently",
         "n_affected": n_default_missing, "tokens": sorted(S.MISSING_STRINGS)},
        {"step": "case-declared missing sentinel normalization", "reason": "honor data dictionary; never treat sentinel as measurement",
         "n_affected": sum(v["n_replaced_with_missing"] for v in custom_missing.values()), "details": custom_missing},
        {"step": "exact raw full-row deduplication", "reason": "avoid inflated sample size; sensitivity retained when duplicates exist",
         "n_affected": len(removed_indices), "rows": removed_indices},
        {"step": "normalized-only collision guard", "reason": "different raw missing representations do not become exact duplicates",
         "n_affected": 0, "retained_rows": normalized_only_collisions},
        {"step": "numeric conversion", "reason": "preserve typed missingness; never replace missing with zero",
         "n_affected": sum(len(v) for v in conversion_errors.values()), "details": conversion_errors},
        {"step": "malformed-row quarantine", "reason": "never pad/truncate malformed records into artificial observations",
         "n_affected": source_detail.get("n_quarantined_records", 0), "details": source_detail.get("malformed_rows", [])},
        {"step": "per-analysis complete-case filtering", "reason": "use finite values required by each design",
         "n_affected": None, "details": "see analysis_filtering and group n in each result"},
        {"step": "outlier screening only", "reason": "Tukey flags are not automatic deletion", "n_affected": 0}
    ]
    base_repro = {"code": "code/analyze_case.py and code/statskit.py",
                  "invocation_id": run_id,
                  "script_sha256": sha256_file(Path(__file__).resolve()),
                  "statskit_sha256": sha256_file(SCRIPT_DIR / "statskit.py"),
                  "dependencies": environment_record(), "random_seed": S.DEFAULT_SEED,
                  "input_sha256": {"case": sha256_file(case_path), "task": sha256_file(task_path) if task_exists else None},
                  "data_sha256": {"raw": sha256_file(data_path)},
                  "command_argv": canonical_command(args), "deterministic_numeric": True}

    def checkpoint(current_analyses):
        partial = empty_result(case_id)
        primary_current = current_analyses[0]["result"] if current_analyses else {}
        partial.update({"status": "partial", "data_quality": quality, "descriptive": descriptive,
                        "inference": primary_current or {"method": None, "p": None},
                        "effect_size": primary_current.get("effect", {}) if primary_current else {},
                        "assumptions": primary_current.get("assumption", primary_current.get("normality", {})),
                        "interpretation": "Analysis is still in progress; completed checkpoints are retained.",
                        "analyses": current_analyses,
                        "summary": {"main_result": "partial checkpoint", "n_analyses": len(current_analyses)},
                        "sources": [str(case_path), str(data_path)] + ([str(task_path)] if task_exists else []),
                        "uncertainty": uncertainty + ["partial checkpoint: later analyses/artifacts may be incomplete"],
                        "change_records": change_records, "reproducibility": base_repro})
        partial = apply_contract(partial, case)
        write_json(output / "result.json", partial)
        write_json(output / "analysis_checkpoint.json", {"n_analyses": len(current_analyses)})

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        analyses, selection = run_analyses(columns, clean_typed, metadata, arrays, units, case, args,
                                           uncertainty, progress_callback=checkpoint)
        sensitivity = None
        if removed_indices and analyses:
            raw_arrays = numeric_arrays(columns, typed, metadata)
            sensitivity_args = copy.copy(args)
            sensitivity_args.bootstrap = min(args.bootstrap, 100)
            sensitivity_uncertainty = []
            raw_analyses, _ = run_analyses(columns, typed, metadata, raw_arrays, units, case,
                                           sensitivity_args, sensitivity_uncertainty)
            if raw_analyses:
                def analysis_key(analysis):
                    return json.dumps({key: analysis.get(key) for key in
                                       ("design", "group_by", "outcome", "x", "y")}, sort_keys=True)
                raw_by_key = {analysis_key(analysis): analysis for analysis in raw_analyses}
                pairs = []
                for analysis in analyses:
                    key = analysis_key(analysis)
                    raw_match = raw_by_key.get(key)
                    if raw_match is None:
                        blocking_issues.append(f"duplicate sensitivity missing for {key}")
                        continue
                    pairs.append({"design": analysis.get("design"), "outcome": analysis.get("outcome"),
                                  "x": analysis.get("x"), "y": analysis.get("y"),
                                  "duplicate_candidates_retained": raw_match["result"],
                                  "deduplicated_primary": analysis["result"]})
                sensitivity = {"scope": "all analyses", "pairs": pairs,
                               "note": "Compare n, test, effect and CI for every analysis before interpreting duplicate removal."}
            else:
                blocking_issues.append("duplicate candidates were removed but sensitivity analysis produced no result")
    warning_messages = sorted({str(w.message) for w in caught})
    if warning_messages:
        uncertainty.extend("Runtime warning: " + message for message in warning_messages)
    primary = analyses[0] if analyses else None
    primary_result = primary["result"] if primary else {}
    inference_required = task_requires_inference(task_text, case)
    if not analyses and inference_required:
        blocking_issues.append("task appears to require inference but no eligible inferential analysis was produced")
    for index, analysis in enumerate(analyses):
        current = analysis["result"]
        if current.get("p") is None:
            blocking_issues.append(f"analysis {index} has no valid inferential p-value: {current.get('error', 'not estimable')}")
        elif not effect_complete(current.get("effect", {})):
            blocking_issues.append(f"analysis {index} lacks a finite effect value or valid CI")
    if "fallback" in selection.get("selection", ""):
        blocking_issues.append("outcome was selected by fallback rather than confirmed from the task")
    if selection.get("selection", "").startswith(("column-name", "lowest-cardinality")):
        blocking_issues.append("grouping variable was selected heuristically; pass --group-by or declare it in case metadata")

    result = empty_result(case_id)
    result.update({
        "status": "partial",
        "input": {"case_path": str(case_path), "task_path": str(task_path) if task_exists else None,
                  "data_source": str(data_path), "source_detail": source_detail,
                  "columns": columns, "column_metadata": metadata, "units": units,
                  "n_rows_original_including_quarantined": n_source_rows,
                  "n_rows_valid_for_cleaning": len(normalized_rows), "n_rows_after_deduplication": len(clean_raw),
                  "analysis_selection": selection, "task_requires_inference": inference_required},
        "summary": {"main_result": primary["interpretation"] if primary else "descriptive statistics only; no eligible inferential design detected",
                    "n_rows_original_including_quarantined": n_source_rows,
                    "n_rows_after_deduplication": len(clean_raw),
                    "n_exact_duplicate_rows_removed": len(removed_indices),
                    "n_missing_cells_original": sum(v["missing"] for v in original_missing["columns"].values()),
                    "n_analyses": len(analyses)},
        "data_quality": quality, "descriptive": descriptive,
        "assumptions": primary_result.get("assumption", primary_result.get("normality", {})) if primary else {},
        "inference": primary_result if primary else {"method": None, "p": None,
                         "note": "no eligible inferential design detected; inspect task or provide --group-by/--outcome/--x/--y"},
        "effect_size": primary_result.get("effect", {}) if primary else {"name": None, "value": None, "ci95": None},
        "confidence_intervals": {"mean_difference": primary_result.get("mean_diff_ci95"),
                                 "detail": primary_result.get("confidence_intervals_detail"),
                                 "effect_size": effect_ci_record(primary_result.get("effect", {}))} if primary else {},
        "interpretation": "\n".join(a["interpretation"] for a in analyses) if analyses else "仅完成描述统计；请依据任务指定比较或关联设计。",
        "analyses": analyses, "sensitivity": sensitivity,
        "sources": [str(case_path), str(data_path)] + ([str(task_path)] if task_exists else []),
        "uncertainty": uncertainty, "change_records": change_records,
        "reproducibility": base_repro, "completion_blockers": sorted(set(blocking_issues))
    })

    clean_path = output / "cleaned.csv"
    with clean_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(clean_typed)
    result["reproducibility"]["data_sha256"]["cleaned"] = sha256_file(clean_path)
    snapshot_path = output / ("raw_snapshot" + data_path.suffix.lower())
    if snapshot_path.resolve() != data_path.resolve():
        shutil.copyfile(data_path, snapshot_path)
    result["reproducibility"]["raw_snapshot"] = snapshot_path.name
    snapshot_input = output / "input_snapshot"
    snapshot_input.mkdir(exist_ok=True)
    shutil.copyfile(case_path, snapshot_input / "case.json")
    if task_exists:
        shutil.copyfile(task_path, snapshot_input / "task.md")
    try:
        copy_code(output)
    except Exception as exc:
        blocking_issues.append(f"code evidence copy failed: {exc}")
    write_json(output / "cleaning_rules.json", {"change_records": change_records, "column_metadata": metadata})
    result["completion_blockers"] = sorted(set(blocking_issues))
    result["status"] = "partial" if blocking_issues else "completed"
    result = apply_contract(result, case)
    write_json(output / "result.json", result)

    if primary:
        try:
            figure_note = create_figure(output / "primary_analysis.png", primary, clean_typed, columns, arrays)
        except Exception as exc:
            figure_note = f"figure generation failed: {type(exc).__name__}: {exc}"
        if figure_note:
            result["uncertainty"].append(figure_note)
            result["completion_blockers"] = sorted(set(result.get("completion_blockers", []) + [figure_note]))
            result["status"] = "partial"
        else:
            result["reproducibility"]["figure"] = "primary_analysis.png"
    write_json(output / "result.json", result)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
