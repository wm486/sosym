#!/usr/bin/env python3
"""Convert JSON class-diagram descriptions into PlantUML .puml files.

Python 3.9+; standard library only. Input JSON files are never modified.
Existing .puml outputs are replaced only after successful conversion.
File conversions always use the input JSON filename, including its
extension, as the title, regardless of the diagram name in the JSON.
For direct calls, default_title overrides the diagram name; without it,
the diagram name or diagram ID is used as before.
Missing, null, blank, or "none" member visibility omits the visibility marker.
Nonempty relationship endpoints absent from the classes array are declared
once as empty classes; the input JSON is not changed.
Same-named classifiers are merged in first-appearance order. Attributes
are unique by name; methods by name and ordered parameter types, retaining
overloads. Missing metadata is filled from later copies; conflicting
nonempty metadata keeps the first value and produces a warning.

Relationship convention:
  * sourceToTarget: source -> target.
  * targetToSource: target -> source, without swapping cardinalities.
  * Aggregation/composition: the whole is the source, except when direction
    is targetToSource, in which case the whole is the target.
  * Missing/null/"none" direction: associations and whole-part relationships
    have no navigability arrow; inheritance, realization and dependency
    default to source -> target because their direction is significant.
"""

import argparse
import json
import os
import sys
import tempfile
import warnings
from pathlib import Path
from typing import Any, Optional

VISIBILITY = {"": "", "public": "+", "private": "-",
              "protected": "#", "package": "~"}
DIRECTIONS = ("sourceToTarget", "targetToSource", "none")
# Each tuple follows the order in DIRECTIONS.
ARROWS = {
    "inheritance": ("--|>", "<|--", "--|>"),
    "realization": ("..|>", "<|..", "..|>"),
    "association": ("-->", "<--", "--"),
    "aggregation": ("o-->", "<--o", "o--"),
    "composition": ("*-->", "<--*", "*--"),
    "dependency": ("..>", "<..", "..>"),
}


class ValidationError(ValueError):
    """An input does not match the supported diagram structure."""


class MergeWarning(UserWarning):
    """Conflicting metadata was resolved with the first-nonempty policy."""


def text(value: Any, where: str, *, required: bool = False,
         none_is_absent: bool = False) -> str:
    """Validate strings; only designated fields treat 'none' as absent."""
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ValidationError(f"{where}: expected a string")
    value = value.strip()
    if required and not value:
        raise ValidationError(f"{where}: cannot be empty")
    if none_is_absent and value.lower() == "none":
        return ""
    return value


def obj(value: Any, where: str) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{where}: expected an object")
    return value


def array(value: Any, where: str) -> list:
    if not isinstance(value, list):
        raise ValidationError(f"{where}: expected an array")
    return value


def literal(value: str) -> str:
    """Flatten newlines and escape syntax/formatting characters as Unicode.

    These are PlantUML character escapes, not JSON or HTML escapes.
    Dots remain readable, including in multiplicities such as 0..1.
    """
    protected = set('"\\{}<>[]!$%&~_#*+-=/|\'()')
    return "".join(
        f"<U+{ord(ch):04X}>" if ch in protected else ch
        for ch in " ".join(value.split())
    )


def quoted(value: str) -> str:
    return '"' + literal(value) + '"'


def visibility_name(member: dict, where: str) -> str:
    """Treat missing, null, blank, or 'none' visibility as unspecified."""
    value = text(
        member.get("visibility"),
        f"{where}.visibility",
        none_is_absent=True,
    )
    if value not in VISIBILITY:
        raise ValidationError(f"{where}.visibility: unknown value {value!r}")
    return value


def visibility(member: dict, where: str) -> str:
    """Return the marker for a validated visibility value."""
    return VISIBILITY[visibility_name(member, where)]


def typed_name(member: dict, where: str) -> str:
    name = text(member.get("name"), f"{where}.name", required=True)
    kind = text(member.get("type"), f"{where}.type")
    return literal(name) + (f" : {literal(kind)}" if kind else "")


def _merge_warning(message: str, diagnostics: Optional[list[str]]) -> None:
    """Collect CLI diagnostics or issue a warning for direct API calls."""
    if diagnostics is None:
        warnings.warn(message, MergeWarning, stacklevel=3)
    else:
        diagnostics.append(message)


def _merge_fields(kept: dict, incoming: dict, fields: tuple[str, ...],
                  subject: str, diagnostics: Optional[list[str]]) -> None:
    """Enrich unspecified fields; warn rather than duplicate conflicting ones.

    All values here have already been validated and normalized. Source
    paths are tracked even when a missing value is filled by a later copy.
    Only these internal records are changed, never the input dictionaries.
    """
    origins = kept.setdefault("_origins", {})
    for field in fields:
        old, new = kept[field], incoming[field]
        location = f"{incoming['_where']}.{field}"
        if not old and new:
            kept[field] = new
            origins[field] = location
        elif old and new and old != new:
            origin = origins.get(field, f"{kept['_where']}.{field}")
            _merge_warning(
                f"{location}: conflicting {field} for {subject}; "
                f"keeping {old!r} from {origin}, ignoring {new!r}",
                diagnostics,
            )


def _merged_classes(classes: list,
                    diagnostics: Optional[list[str]]) -> list[dict]:
    """Validate and merge classifiers without changing their input records.

    Names are case-sensitive after the existing text() whitespace trimming.
    Attribute identity is its name. Method identity is its name plus the
    ordered parameter types (an omitted type is the empty-string marker).
    Parameter names, return types and visibility do not create overloads.
    """
    groups: dict[str, dict] = {}
    id_names: dict[str, str] = {}
    for i, raw in enumerate(classes):
        where = f"classes[{i}]"
        cls = obj(raw, where)
        cid = text(cls.get("id"), f"{where}.id", required=True)
        name = text(cls.get("name"), f"{where}.name", required=True)
        kind = text(cls.get("type"), f"{where}.type", required=True)
        if kind not in ("class", "interface"):
            raise ValidationError(f"{where}.type: unknown value {kind!r}")
        # Repeated records for the same name may reuse their original ID.
        # Reusing an ID for a different name remains an input error.
        if cid in id_names and id_names[cid] != name:
            raise ValidationError(
                f"{where}.id: duplicate ID {cid!r} belongs to "
                f"{id_names[cid]!r}, not {name!r}"
            )
        id_names[cid] = name
        incoming = {
            "name": name, "type": kind,
            "stereotype": text(cls.get("stereotype"), f"{where}.stereotype",
                               none_is_absent=True),
            "_where": where,
        }
        if name not in groups:
            group = dict(incoming)
            group.update(ids={}, attributes={}, methods={})
            groups[name] = group
        else:
            group = groups[name]
            _merge_fields(group, incoming, ("type", "stereotype"),
                          f"classifier {name!r}", diagnostics)
        group["ids"][cid] = None  # Ordered distinct provenance IDs.

        for j, raw_attr in enumerate(array(cls.get("attributes", []),
                                           f"{where}.attributes")):
            path = f"{where}.attributes[{j}]"
            attr = obj(raw_attr, path)
            normalized = {
                "name": text(attr.get("name"), f"{path}.name", required=True),
                "type": text(attr.get("type"), f"{path}.type"),
                "visibility": visibility_name(attr, path),
                "_where": path,
            }
            key = normalized["name"]
            if key not in group["attributes"]:
                group["attributes"][key] = normalized
            else:
                _merge_fields(group["attributes"][key], normalized,
                              ("type", "visibility"),
                              f"attribute {name + '.' + key!r}", diagnostics)

        for j, raw_method in enumerate(array(cls.get("methods", []),
                                             f"{where}.methods")):
            path = f"{where}.methods[{j}]"
            method = obj(raw_method, path)
            method_name = text(method.get("name"), f"{path}.name", required=True)
            params = []
            for k, raw_param in enumerate(array(method.get("parameters", []),
                                                f"{path}.parameters")):
                ppath = f"{path}.parameters[{k}]"
                param = obj(raw_param, ppath)
                params.append({
                    "name": text(param.get("name"), f"{ppath}.name", required=True),
                    "type": text(param.get("type"), f"{ppath}.type"),
                    "_where": ppath,
                })
            normalized = {
                "name": method_name, "parameters": params,
                "returnType": text(method.get("returnType"), f"{path}.returnType"),
                "visibility": visibility_name(method, path),
                "_where": path,
            }
            key = (method_name, tuple(p["type"] for p in params))
            if key not in group["methods"]:
                group["methods"][key] = normalized
            else:
                kept = group["methods"][key]
                subject = f"method {name + '.' + method_name!r} with parameter types {key[1]!r}"
                _merge_fields(kept, normalized, ("returnType", "visibility"),
                              subject, diagnostics)
                for k, (old_param, new_param) in enumerate(zip(kept["parameters"], params)):
                    _merge_fields(old_param, new_param, ("name",),
                                  f"parameter {k} of {subject}", diagnostics)
    return list(groups.values())


def to_plantuml(data: Any, *, default_title: str = "",
                diagnostics: Optional[list[str]] = None) -> str:
    """Convert one diagram, with an optional authoritative title.

    The CLI passes the input filename as default_title. The parameter
    name is retained for compatibility, but a nonblank value overrides
    the JSON name. Direct calls without a title retain the name/ID
    fallback. Missing relationship endpoints are declared as classes.
    Same-named classifiers and duplicate members are merged. Pass a list
    as diagnostics to collect conflict messages; otherwise MergeWarning
    is emitted through Python's standard warnings mechanism.
    """
    data = obj(data, "diagram")
    diagram_id = text(data.get("id"), "id", required=True)
    title = (text(default_title, "default_title")
             or text(data.get("name"), "name")
             or diagram_id)
    classes = _merged_classes(array(data.get("classes"), "classes"), diagnostics)
    relationships = array(data.get("relationships", []), "relationships")

    lines = [
        "@startuml",
        f"' Diagram ID: {literal(diagram_id)}",
        f"title {literal(title)}",
        "skinparam classAttributeIconSize 0",
        "hide empty members",
        "",
    ]
    aliases = {}

    # One consecutive alias per merged classifier, avoiding collisions with
    # missing endpoints declared later. Preserve first-appearance order.
    for cls in classes:
        name = cls["name"]
        alias = f"C{len(aliases) + 1}"
        aliases[name] = alias
        declaration = f"{cls['type']} {quoted(name)} as {alias}"
        if cls["stereotype"]:
            declaration += f" <<{literal(cls['stereotype'])}>>"
        for cid in cls["ids"]:
            lines.append(f"' Class ID: {literal(cid)}")
        lines.append(declaration + " {")

        for attr in cls["attributes"].values():
            path = attr["_where"]
            lines.append(f"  {{field}} {visibility(attr, path)}"
                         f"{typed_name(attr, path)}")

        for method in cls["methods"].values():
            path = method["_where"]
            params = [typed_name(p, p["_where"]) for p in method["parameters"]]
            signature = f"{literal(method['name'])}({', '.join(params)})"
            if method["returnType"]:
                signature += f" : {literal(method['returnType'])}"
            lines.append(f"  {{method}} {visibility(method, path)}{signature}")
        lines.extend(["}", ""])

    relationship_ids = set()
    for i, raw in enumerate(relationships):
        where = f"relationships[{i}]"
        rel = obj(raw, where)
        rid = text(rel.get("id"), f"{where}.id", required=True)
        if rid in relationship_ids:
            raise ValidationError(f"{where}.id: duplicate ID {rid!r}")
        relationship_ids.add(rid)
        kind = text(rel.get("type"), f"{where}.type", required=True)
        if kind not in ARROWS:
            raise ValidationError(f"{where}.type: unknown value {kind!r}")
        direction = text(rel.get("direction"), f"{where}.direction",
                         none_is_absent=True) or "none"
        if direction not in DIRECTIONS:
            raise ValidationError(f"{where}.direction: unknown {direction!r}")
        source = text(rel.get("source"), f"{where}.source", required=True)
        target = text(rel.get("target"), f"{where}.target", required=True)
        # Declare a missing endpoint once, even when several relationships
        # reference it. No attributes, methods, or stereotypes are inferred.
        for endpoint in (source, target):
            if endpoint not in aliases:
                alias = f"C{len(aliases) + 1}"
                aliases[endpoint] = alias
                lines.extend([
                    "' Automatically added: referenced by a relationship",
                    f"class {quoted(endpoint)} as {alias} {{",
                    "}",
                    "",
                ])
        sc = text(rel.get("source_cardinality"),
                  f"{where}.source_cardinality", none_is_absent=True)
        tc = text(rel.get("target_cardinality"),
                  f"{where}.target_cardinality", none_is_absent=True)
        label = text(rel.get("name"), f"{where}.name", none_is_absent=True)
        arrow = ARROWS[kind][DIRECTIONS.index(direction)]
        parts = [aliases[source]]
        if sc:
            parts.append(quoted(sc))
        parts.append(arrow)
        if tc:
            parts.append(quoted(tc))
        parts.append(aliases[target])
        line = " ".join(parts)
        if label:
            line += f" : {literal(label)}"
        lines.extend([f"' Relationship ID: {literal(rid)}", line])

    lines.extend(["", "@enduml", ""])
    return "\n".join(lines)


def write_output(path: Path, content: str) -> None:
    """Replace an output only after its full content has been written."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         newline="\n", dir=path.parent,
                                         prefix=".puml-", delete=False) as f:
            tmp = Path(f.name)
            f.write(content)
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", nargs="?", default=".", type=Path,
                        help="One JSON file or a directory (default: current directory)")
    parser.add_argument("-o", "--output-dir", type=Path,
                        help="Output directory; default: beside each input JSON")
    parser.add_argument("-r", "--recursive", action="store_true",
                        help="Also search subdirectories; preserve their structure")
    args = parser.parse_args()
    source = args.input.expanduser().absolute()
    output = args.output_dir.expanduser().absolute() if args.output_dir else None
    if source.is_file():
        if source.suffix.lower() != ".json":
            parser.error("The input file must have a .json extension")
        root, inputs = source.parent, [source]
    elif source.is_dir():
        root = source
        paths = source.rglob("*") if args.recursive else source.iterdir()
        inputs = sorted(p for p in paths if p.is_file() and p.suffix.lower() == ".json")
    else:
        parser.error(f"Input does not exist or is not a file/directory: {source}")
    if not inputs:
        parser.error(f"No JSON files found in {source}")

    succeeded = failed = 0
    # Preflight collisions, e.g. x.json and x.JSON both mapping to x.puml.
    jobs = [(p, ((output / p.relative_to(root)) if output else p).with_suffix(".puml"))
            for p in inputs]
    targets = set()
    for _, destination in jobs:
        key = str(destination).casefold()
        if key in targets:
            parser.error(f"Multiple inputs would write the same output: {destination}")
        targets.add(key)
    for src, dst in jobs:
        try:
            diagnostics: list[str] = []
            with src.open(encoding="utf-8-sig") as f:
                content = to_plantuml(json.load(f), default_title=src.name,
                                      diagnostics=diagnostics)
            write_output(dst, content)
            for message in diagnostics:
                print(f"WARNING: {src}: {message}", file=sys.stderr)
            succeeded += 1
            print(f"OK: {src} -> {dst}")
        except (OSError, ValueError, UnicodeError, RecursionError) as exc:
            failed += 1
            print(f"ERROR: {src}: {exc}", file=sys.stderr)
    print(f"\nConverted: {succeeded}; failed: {failed}; total: {len(inputs)}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
