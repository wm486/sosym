#!/usr/bin/env python3
"""
Evaluate MM-LLM-generated UML JSON against ground truth JSON.

Input structure
---------------
Ground truth folder:
    ground_truth/
        1.json
        2.json
        ...

Generated folder:
    predictions/
        1_gpt-5_0.json
        1_gpt-5_1.json
        2_gpt-5_0.json
        2_gemini-2.5_0.json
        ...

Filename convention for predictions:
    <image_id>_<model>_<run>.json

Example:
    1_gpt-5_0.json
        image_id = 1
        model    = gpt-5
        run      = 0

Output
------
Excel columns:
    image_id, model, run,
    classifier_TP, classifier_FP, classifier_FN,
    attributes_TP, attributes_FP, attributes_FN,
    relationships_TP, relationships_FP, relationships_FN,
    multiplicities_TP, multiplicities_FP, multiplicities_FN

Notes
-----
- Classifiers are matched by (normalized name, normalized type).
- Attributes are matched by (normalized owning class, normalized attribute name, normalized type, normalized visibility).
- Methods are matched too, and their counts are merged into the "attributes" bucket,
  because your requested output format has no separate method column.
- Inheritance is direction-insensitive.
- Bi-directional associations and non-directional associations ignore order as requested.
- Relationships that are directed (e.g., realization, dependency) keep direction.
- Cardinalities are evaluated using the same direction rule as the relationship itself.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font


# -----------------------------
# Normalization helpers
# -----------------------------

def norm(value: Any) -> str:
    """Normalize generic values for comparison."""
    if value is None:
        return ""
    return str(value).strip().lower()


def norm_name(value: Any) -> str:
    """
    Normalize names by:
    - lowercasing
    - removing spaces
    - removing underscores

    Example:
        "My Class" -> "myclass"
        "my_class" -> "myclass"
        "MyClass"  -> "myclass"
    """
    if value is None:
        return ""
    s = str(value).strip().lower()
    return re.sub(r"[\s_]+", "", s)


def load_json(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def safe_list(obj: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
    val = obj.get(key, [])
    return val if isinstance(val, list) else []


def counter_metrics(gt: Counter, pred: Counter) -> Tuple[int, int, int]:
    """
    Compute TP, FP, FN for two multisets.
    """
    keys = set(gt) | set(pred)
    tp = fp = fn = 0
    for k in keys:
        g = gt.get(k, 0)
        p = pred.get(k, 0)
        tp += min(g, p)
        fp += max(p - g, 0)
        fn += max(g - p, 0)
    return tp, fp, fn


# -----------------------------
# Classifiers
# -----------------------------

def classifier_key(classifier: Dict[str, Any]) -> Tuple[str, str]:
    return (
        norm_name(classifier.get("name")),
        norm(classifier.get("type")),
    )


def extract_classifiers(data: Dict[str, Any]) -> Counter:
    c = Counter()
    for cls in safe_list(data, "classes"):
        t = norm(cls.get("type"))
        if t in {"class", "interface"}:
            c[classifier_key(cls)] += 1
    return c


# -----------------------------
# Attributes
# -----------------------------

def attribute_key(owner_class_name: str, attr: Dict[str, Any]) -> Tuple[str, str, str, str]:
    return (
        norm_name(owner_class_name),
        norm_name(attr.get("name")),
        norm(attr.get("type")),
        norm(attr.get("visibility")),
    )


def extract_attributes(data: Dict[str, Any]) -> Counter:
    c = Counter()
    for cls in safe_list(data, "classes"):
        owner = cls.get("name", "")
        for attr in safe_list(cls, "attributes"):
            c[attribute_key(owner, attr)] += 1
    return c


# -----------------------------
# Methods
# -----------------------------

def parameter_signature(params: Any) -> Tuple[Tuple[str, str], ...]:
    if not isinstance(params, list):
        return tuple()

    sig = []
    for p in params:
        if not isinstance(p, dict):
            continue
        sig.append((norm_name(p.get("name")), norm(p.get("type"))))
    return tuple(sig)


def method_key(owner_class_name: str, method: Dict[str, Any]) -> Tuple[str, str, str, str, Tuple[Tuple[str, str], ...]]:
    return (
        norm_name(owner_class_name),
        norm_name(method.get("name")),
        norm(method.get("returnType")),
        norm(method.get("visibility")),
        parameter_signature(method.get("parameters")),
    )


def extract_methods(data: Dict[str, Any]) -> Counter:
    c = Counter()
    for cls in safe_list(data, "classes"):
        owner = cls.get("name", "")
        for method in safe_list(cls, "methods"):
            c[method_key(owner, method)] += 1
    return c


# -----------------------------
# Relationships
# -----------------------------

ASSOCIATION_LIKE = {"association", "aggregation", "composition"}
DIRECTIONAL_TYPES = {"realization", "dependency"}
UNDIRECTIONAL_TYPES = {"inheritance"}


def unordered_pair(a: str, b: str) -> Tuple[str, str]:
    x, y = norm_name(a), norm_name(b)
    return (x, y) if x <= y else (y, x)


def relationship_family(rel: Dict[str, Any]) -> Tuple[str, bool]:
    """
    Returns:
        (family_name, direction_sensitive)

    direction_sensitive=True  -> source/target order matters
    direction_sensitive=False -> source/target order ignored
    """
    rel_type = norm(rel.get("type"))
    direction = norm(rel.get("direction"))

    if rel_type in UNDIRECTIONAL_TYPES:
        return rel_type, False

    if rel_type in DIRECTIONAL_TYPES:
        return rel_type, True

    if rel_type in ASSOCIATION_LIKE:
        # If direction is specified, respect it.
        # If no direction is given, treat as non-directional.
        if direction in {"sourcetotarget", "targettosource"}:
            return rel_type, True
        return rel_type, False

    return "", True


def relationship_key(rel: Dict[str, Any], include_cardinality: bool = False) -> Optional[Tuple[Any, ...]]:
    family, direction_sensitive = relationship_family(rel)
    if not family:
        return None

    rel_type = norm(rel.get("type"))
    source = rel.get("source", "")
    target = rel.get("target", "")

    # Inheritance: multiplicities must be ignored
    if rel_type == "inheritance":
        include_cardinality = False
        direction_sensitive = False

    if direction_sensitive:
        s, t = norm_name(source), norm_name(target)
        if not include_cardinality:
            return (family, rel_type, s, t)
        return (
            family, rel_type, s, t,
            norm(rel.get("source_cardinality")),
            norm(rel.get("target_cardinality")),
        )

    a, b = unordered_pair(source, target)
    if not include_cardinality:
        return (family, rel_type, a, b)

    # Cardinalities follow the same order-insensitive rule.
    sc = norm(rel.get("source_cardinality"))
    tc = norm(rel.get("target_cardinality"))

    if a == norm_name(source):
        first_card, second_card = sc, tc
    else:
        first_card, second_card = tc, sc

    return (family, rel_type, a, first_card, b, second_card)


def extract_relationships(data: Dict[str, Any], include_cardinality: bool = False) -> Counter:
    c = Counter()
    for rel in safe_list(data, "relationships"):
        key = relationship_key(rel, include_cardinality=include_cardinality)
        if key is not None:
            c[key] += 1
    return c


# -----------------------------
# Pair evaluation
# -----------------------------

def evaluate_pair(gt_data: Dict[str, Any], pred_data: Dict[str, Any]) -> Dict[str, int]:
    gt_classifiers = extract_classifiers(gt_data)
    pr_classifiers = extract_classifiers(pred_data)

    gt_attrs = extract_attributes(gt_data)
    pr_attrs = extract_attributes(pred_data)

    gt_methods = extract_methods(gt_data)
    pr_methods = extract_methods(pred_data)

    gt_rel = extract_relationships(gt_data, include_cardinality=False)
    pr_rel = extract_relationships(pred_data, include_cardinality=False)

    gt_mul = extract_relationships(gt_data, include_cardinality=True)
    pr_mul = extract_relationships(pred_data, include_cardinality=True)

    cls_tp, cls_fp, cls_fn = counter_metrics(gt_classifiers, pr_classifiers)

    attr_tp, attr_fp, attr_fn = counter_metrics(gt_attrs, pr_attrs)
    method_tp, method_fp, method_fn = counter_metrics(gt_methods, pr_methods)

    rel_tp, rel_fp, rel_fn = counter_metrics(gt_rel, pr_rel)
    mul_tp, mul_fp, mul_fn = counter_metrics(gt_mul, pr_mul)

    return {
        "classifier_TP": cls_tp,
        "classifier_FP": cls_fp,
        "classifier_FN": cls_fn,

        # Attributes + methods merged because the requested output format has only one bucket.
        "attributes_TP": attr_tp + method_tp,
        "attributes_FP": attr_fp + method_fp,
        "attributes_FN": attr_fn + method_fn,

        "relationships_TP": rel_tp,
        "relationships_FP": rel_fp,
        "relationships_FN": rel_fn,

        "multiplicities_TP": mul_tp,
        "multiplicities_FP": mul_fp,
        "multiplicities_FN": mul_fn,
    }


# -----------------------------
# File parsing
# -----------------------------

PRED_FILENAME_RE = re.compile(r"^(?P<image_id>.+)_(?P<model>.+)_(?P<run>[^_]+)\.json$", re.IGNORECASE)


def parse_prediction_filename(pred_path: Path) -> Tuple[str, str, str]:
    """
    Parse filenames like:
        1_gpt-5_0.json

    Returns:
        image_id, model, run
    """
    m = PRED_FILENAME_RE.match(pred_path.name)
    if not m:
        raise ValueError(
            f"Invalid prediction filename: {pred_path.name}. "
            f"Expected format: <image_id>_<model>_<run>.json"
        )

    image_id = m.group("image_id")
    model = m.group("model")
    run = m.group("run")
    return image_id, model, run


def discover_ground_truth_map(gt_dir: Path) -> Dict[str, Path]:
    """
    Map image_id -> ground truth JSON path.
    Assumes one ground-truth JSON per image, named image_id.json.
    """
    gt_map: Dict[str, Path] = {}
    for gt_file in sorted(gt_dir.rglob("*.json")):
        gt_map[gt_file.stem] = gt_file
    return gt_map


# -----------------------------
# Excel writing
# -----------------------------

def write_excel(rows: List[Dict[str, Any]], output_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "metrics"

    headers = [
        "image_id",
        "model",
        "run",
        "classifier_TP",
        "classifier_FP",
        "classifier_FN",
        "attributes_TP",
        "attributes_FP",
        "attributes_FN",
        "relationships_TP",
        "relationships_FP",
        "relationships_FN",
        "multiplicities_TP",
        "multiplicities_FP",
        "multiplicities_FN",
    ]

    ws.append(headers)

    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal="center")

    for row in rows:
        ws.append([
            row["image_id"],
            row["model"],
            row["run"],
            row["classifier_TP"],
            row["classifier_FP"],
            row["classifier_FN"],
            row["attributes_TP"],
            row["attributes_FP"],
            row["attributes_FN"],
            row["relationships_TP"],
            row["relationships_FP"],
            row["relationships_FN"],
            row["multiplicities_TP"],
            row["multiplicities_FP"],
            row["multiplicities_FN"],
        ])

    widths = {
        "A": 16,
        "B": 18,
        "C": 10,
        "D": 14, "E": 14, "F": 14,
        "G": 14, "H": 14, "I": 14,
        "J": 16, "K": 16, "L": 16,
        "M": 18, "N": 18, "O": 18,
    }
    for col, width in widths.items():
        ws.column_dimensions[col].width = width

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(output_path)


# -----------------------------
# Main
# -----------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compute TP / FP / FN for UML reverse-engineering JSON outputs."
    )
    parser.add_argument(
        "--ground_truth_dir",
        required=True,
        type=Path,
        help="Directory containing one ground-truth JSON per image, named <image_id>.json.",
    )
    parser.add_argument(
        "--generated_dir",
        required=True,
        type=Path,
        help="Directory containing prediction JSON files named <image_id>_<model>_<run>.json.",
    )
    parser.add_argument(
        "--output",
        required=True,
        type=Path,
        help="Path to the output Excel workbook.",
    )
    args = parser.parse_args()

    gt_dir: Path = args.ground_truth_dir
    pred_dir: Path = args.generated_dir
    output_xlsx: Path = args.output

    if not gt_dir.exists():
        raise FileNotFoundError(f"Ground-truth directory not found: {gt_dir}")
    if not pred_dir.exists():
        raise FileNotFoundError(f"Prediction directory not found: {pred_dir}")

    gt_map = discover_ground_truth_map(gt_dir)
    rows: List[Dict[str, Any]] = []

    matched = 0
    skipped = 0

    for pred_file in sorted(pred_dir.rglob("*.json")):
        try:
            image_id, model, run = parse_prediction_filename(pred_file)
        except ValueError:
            skipped += 1
            continue

        gt_path = gt_map.get(image_id)
        if gt_path is None:
            skipped += 1
            continue

        gt_data = load_json(gt_path)
        pred_data = load_json(pred_file)

        metrics = evaluate_pair(gt_data, pred_data)
        metrics["image_id"] = gt_data.get("id", image_id)
        metrics["model"] = model
        metrics["run"] = run

        rows.append(metrics)
        matched += 1

    write_excel(rows, output_xlsx)

    print(f"Saved evaluation workbook to: {output_xlsx}")
    print(f"Matched prediction files: {matched}")
    print(f"Skipped prediction files: {skipped}")


if __name__ == "__main__":
    main()