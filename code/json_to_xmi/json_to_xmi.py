#!/usr/bin/env python3
"""Convert the supplied class-diagram JSON contract into self-contained UML XMI.

Python 3.11+, standard library only. Public APIs: Options, convert_data,
convert_text, convert_file, normalize_model, validate_xmi, and main.
This is a semantic-model converter, not a Cameo diagram/layout generator.
Empty/whitespace-only association cardinalities omit explicit multiplicity
bounds; empty/whitespace-only declared attribute types omit the type reference.
Omitted UML bounds still have effective default values of 1, not unknown values.
Incomplete numeric ranges such as "1.." use an unlimited upper bound; the
trimmed token "many" means "*". Blank member visibility means package.
Triple-dot numeric ranges such as "0...1" normalize to "0..1". Null attribute
types omit the type reference; null member visibility means package.
Relationship stereotypes are always discarded. Member visibility "none"
(case/whitespace-insensitive) means package. Missing relationship endpoints
are added once as UML Classes. Common primitive aliases resolve to canonical
local UML PrimitiveTypes, shared by attributes, parameters, and return values.
Duplicate classifier names of the same kind merge in first-occurrence order,
with attributes keyed by name and methods by ordered input-type signature.
Mixed class/interface inheritance becomes realization, preserving direction.
Numeric ranges ending in x/X (e.g. "1..x") use an unlimited upper bound.
Declared interface attributes use public visibility; explicit nonpublic values
are corrected with a warning. Operation visibility rules remain unchanged.
Input inheritance names are ignored entirely, including before name validation
and model-ID hashing; no relationship-name comments are generated.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
import traceback
from typing import Any, Iterator, Sequence
import xml.etree.ElementTree as ET

SCRIPT_VERSION = "inheritance-name-fix-2"

XMI_NS = "http://www.omg.org/spec/XMI/20131001"
UML_NS = "http://www.omg.org/spec/UML/20131001"
STANDARD_NS = "http://www.omg.org/spec/UML/20131001/StandardProfile"
OUTPUT_SUFFIX = ".xmi"
XID, XTYPE, XREF = (f"{{{XMI_NS}}}{name}" for name in ("id", "type", "idref"))
VISIBILITIES = frozenset(("public", "private", "protected", "package"))
PRIMITIVES = frozenset(("String", "Boolean", "Integer", "Real", "UnlimitedNatural"))
# Dataset conversion conventions, not programming-language equivalence claims.
# Integer widths, floating-point precision, and character length constraints
# are not represented. Exact model classifier names take precedence over aliases.
PRIMITIVE_ALIASES = {
    "boolean": "Boolean", "bool": "Boolean",
    "integer": "Integer", "int": "Integer", "byte": "Integer",
    "short": "Integer", "long": "Integer", "bigint": "Integer",
    "string": "String", "str": "String", "char": "String",
    "character": "String", "text": "String",
    "real": "Real", "float": "Real", "double": "Real",
    "decimal": "Real", "number": "Real", "numeric": "Real",
    "unlimitednatural": "UnlimitedNatural", "unlimited_natural": "UnlimitedNatural",
}
TypeKey = tuple[str, str] | None
OperationKey = tuple[str, tuple[TypeKey, ...]]
ASSOCIATIONS = frozenset(("association", "aggregation", "composition"))
RELATIONSHIPS = ASSOCIATIONS | {"inheritance", "realization", "dependency"}
DIRECTIONS = frozenset(("sourceToTarget", "targetToSource", "none"))
CLASSIFIER_KINDS = frozenset(("uml:Class", "uml:Interface"))
TYPE_KINDS = CLASSIFIER_KINDS | {"uml:PrimitiveType", "uml:DataType"}


class ConversionError(Exception):
    """A user-facing error carrying the input filename and relevant JSON path."""

    def __init__(self, source: str, path: str, message: str) -> None:
        self.source, self.path, self.message = source, path, message
        super().__init__(f"{source}: {path}: {message}")


@dataclass(frozen=True)
class Options:
    unknown_type: str = "datatype"
    stereotype_policy: str = "comment"
    whole_end: str = "source"
    many_lower_bound: int = 0

    def __post_init__(self) -> None:
        for field, choices in (("unknown_type", ("datatype", "error")),
                               ("stereotype_policy", ("comment", "error")),
                               ("whole_end", ("source", "target"))):
            if getattr(self, field) not in choices:
                raise ValueError(f"{field} must be one of {choices}")
        if type(self.many_lower_bound) is not int or self.many_lower_bound < 0:
            raise ValueError("many_lower_bound must be a nonnegative integer")


@dataclass(frozen=True)
class Diagnostic:
    path: str
    message: str


@dataclass(frozen=True)
class Bounds:
    lower: int
    upper: int | None  # None represents unlimited, serialized as '*'.

    @property
    def upper_text(self) -> str:
        return "*" if self.upper is None else str(self.upper)


@dataclass(frozen=True)
class AttributeSpec:
    xid: str
    name: str
    visibility: str
    type_id: str | None


@dataclass(frozen=True)
class ParameterSpec:
    xid: str
    name: str
    type_id: str | None


@dataclass(frozen=True)
class OperationSpec:
    xid: str
    name: str
    visibility: str
    parameters: tuple[ParameterSpec, ...]
    return_type: str | None


@dataclass(frozen=True)
class ClassifierSpec:
    xid: str
    json_id: str
    name: str
    kind: str
    attributes: tuple[AttributeSpec, ...]
    operations: tuple[OperationSpec, ...]
    stereotype: str | None
    json_id_aliases: tuple[str, ...] = ()  # IDs of merged duplicate declarations.


@dataclass(frozen=True)
class TypeSpec:
    xid: str
    name: str
    kind: str


@dataclass(frozen=True)
class EndSpec:
    xid: str
    type_id: str
    owner_id: str
    tag: str
    visibility: str
    bounds: Bounds | None  # None means no explicitly serialized bounds.
    aggregation: str


@dataclass(frozen=True)
class RelationshipSpec:
    xid: str
    json_id: str
    path: str
    kind: str
    name: str | None
    direction: str
    source_id: str
    target_id: str
    client_id: str
    supplier_id: str
    ends: tuple[EndSpec, ...] = ()  # Original source-typed, then target-typed.


@dataclass(frozen=True)
class ModelSpec:
    source: str
    xid: str
    json_id: str
    name: str
    classifiers: tuple[ClassifierSpec, ...]
    types: tuple[TypeSpec, ...]
    relationships: tuple[RelationshipSpec, ...]
    warnings: tuple[Diagnostic, ...]

    @property
    def class_ids_by_name(self) -> dict[str, str]:
        return {c.name: c.xid for c in self.classifiers}

    @property
    def class_ids_by_json_id(self) -> dict[str, str]:
        return {json_id: c.xid for c in self.classifiers
                for json_id in (c.json_id, *c.json_id_aliases)}


@dataclass(frozen=True)
class ConversionResult:
    xml: bytes
    warnings: tuple[Diagnostic, ...]
    counts: dict[str, int]
    model_id: str


def _valid_xml_string(value: str) -> bool:
    return all(c in "\t\n\r" or 0x20 <= ord(c) <= 0xD7FF
               or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF
               for c in value)


def load_json(text: str | bytes, source: str = "<memory>") -> Any:
    """Strict JSON reader: UTF-8/BOM, no duplicate keys or nonfinite constants."""
    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ConversionError(source, "$", f"duplicate object key {key!r}")
            result[key] = value
        return result

    def bad_constant(value: str) -> None:
        raise ConversionError(source, "$", f"nonstandard JSON constant {value!r}")

    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8-sig")
        elif isinstance(text, str):
            text = text.removeprefix("\ufeff")
        else:
            raise ConversionError(source, "$", "JSON input must be str or bytes")
        return json.loads(text, object_pairs_hook=pairs_hook, parse_constant=bad_constant)
    except json.JSONDecodeError as exc:
        raise ConversionError(source, "$", f"invalid JSON at line {exc.lineno}, "
                              f"column {exc.colno}: {exc.msg}") from exc
    except UnicodeDecodeError as exc:
        raise ConversionError(source, "$", f"input is not valid UTF-8: {exc}") from exc
    except (RecursionError, ValueError) as exc:
        raise ConversionError(source, "$", f"cannot decode JSON: {exc}") from exc


class _Reader:
    """Path-aware contract validation without coercion or silent data loss."""

    def __init__(self, source: str) -> None:
        self.source = source

    def error(self, path: str, message: str) -> None:
        raise ConversionError(self.source, path, message)

    def obj(self, value: Any, path: str, required: str, optional: str = "") -> dict[str, Any]:
        if not isinstance(value, dict):
            self.error(path, "expected an object")
        need, allowed = set(required.split()), set((required + " " + optional).split())
        for key in value:
            if not isinstance(key, str):
                self.error(path, "object keys must be strings")
            if not _valid_xml_string(key):
                self.error(path, f"object key {key!r} contains an illegal XML 1.0 character")
            if key not in allowed:
                self.error(f"{path}[{key!r}]", "unknown field")
        for key in sorted(need):
            if key not in value:
                self.error(f"{path}.{key}", "required field is missing")
        return value

    def string(self, value: Any, path: str) -> str:
        if not isinstance(value, str):
            self.error(path, "expected a string")
        if not value.strip():
            self.error(path, "string must not be empty or whitespace-only")
        if not _valid_xml_string(value):
            self.error(path, "string contains a character illegal in XML 1.0")
        return value

    def blankable_string(self, value: Any, path: str) -> str | None:
        """Accept a blank string as unspecified without relaxing type/XML checks.

        Nonblank strings are preserved exactly, including surrounding whitespace.
        Unlike optional_label, JSON null and the literal "none" are not absence
        sentinels here. Callers control those policies separately.
        """
        if not isinstance(value, str):
            self.error(path, "expected a string")
        if not _valid_xml_string(value):
            self.error(path, "string contains a character illegal in XML 1.0")
        return value if value.strip() else None

    def enum(self, value: Any, path: str, choices: frozenset[str] | set[str]) -> str:
        value = self.string(value, path)
        if value not in choices:
            self.error(path, f"expected one of {', '.join(sorted(choices))}; got {value!r}")
        return value

    def attribute_type(self, value: Any, path: str) -> str | None:
        """A null or blank declared-attribute type is unspecified, not a DataType."""
        return None if value is None else self.blankable_string(value, path)

    def feature_visibility(self, value: Any, path: str, *,
                           warnings: list[Diagnostic] | None = None) -> str:
        """Normalize null/blank/'none' to package; keep other enum/XML checks."""
        raw = value
        value = None if value is None else self.blankable_string(value, path)
        if value is None or value.strip().casefold() == "none":
            if warnings is not None:
                label = ("null" if raw is None else "empty or whitespace-only"
                         if value is None else repr(raw))
                warnings.append(Diagnostic(path, f"{label} visibility treated as 'package'"))
            return "package"
        return self.enum(value, path, VISIBILITIES)

    def attribute_visibility(self, value: Any, path: str, *, interface: bool = False,
                             warnings: list[Diagnostic] | None = None) -> str:
        """Correct valid nonpublic interface attributes; keep malformed input checks.

        Normalize before comparing duplicate declarations so two interface
        attributes that both become public do not produce a false conflict.
        Null/blank/none on ordinary classes still means package. Only the final
        public correction is reported for interface attributes, not a misleading
        intermediate package warning. Method/operation policy is separate.
        """
        if not interface:
            return self.feature_visibility(value, path, warnings=warnings)
        effective = self.feature_visibility(value, path)
        if effective != "public" and warnings is not None:
            warnings.append(Diagnostic(path,
                f"interface attribute visibility {value!r} treated as 'public'"))
        return "public"

    def array(self, value: Any, path: str) -> list[Any]:
        if not isinstance(value, list):
            self.error(path, "expected an array")
        return value

    def optional_label(self, value: Any, path: str, *, allow_blank: bool = False) -> str | None:
        if value is None:
            return None
        value = self.blankable_string(value, path) if allow_blank else self.string(value, path)
        return None if value == "none" else value

    def unique(self, value: str, seen: set[str], path: str, label: str) -> None:
        if value in seen:
            self.error(path, f"duplicate {label} {value!r}")
        seen.add(value)

    def bounds(self, value: Any, path: str, many: int, *,
               warnings: list[Diagnostic] | None = None) -> Bounds | None:
        """Blank strings omit bounds; legacy missing/null/'none' defaults remain.

        None here means no lowerValue/upperValue objects, not unlimited (which
        is represented by Bounds.upper=None). UML still derives 1..1 when the
        bound specifications are absent.
        """
        label = self.optional_label(value, path, allow_blank=True)
        if label is None:
            return None if isinstance(value, str) and not value.strip() else Bounds(1, 1)
        # These dataset aliases are intentional. Strip surrounding whitespace
        # for these forms only; do not broaden other cardinality syntax.
        token = label.strip()
        triple_dot = re.fullmatch(r"([0-9]+)\.\.\.([0-9]+|\*)", token)
        unknown_upper = re.fullmatch(r"([0-9]+)\.\.[xX]", token)
        value = ("*" if token == "many" else token + "*"
                 if re.fullmatch(r"[0-9]+\.\.", token) else
                 f"{unknown_upper.group(1)}..*" if unknown_upper else
                 f"{triple_dot.group(1)}..{triple_dot.group(2)}" if triple_dot else label)
        if value != label and warnings is not None:
            warnings.append(Diagnostic(path, f"cardinality {label!r} treated as {value!r}"))
        if value == "n":
            return Bounds(many, None)
        if value == "*":
            return Bounds(0, None)
        match = re.fullmatch(r"([0-9]+)(?:\.\.([0-9]+|\*))?", value)
        if not match:
            self.error(path, f"malformed cardinality {value!r}")
        try:
            lower = int(match.group(1))
            upper = (lower if match.group(2) is None else
                     None if match.group(2) == "*" else int(match.group(2)))
        except ValueError as exc:
            self.error(path, f"cardinality integer cannot be represented: {exc}")
        if upper is not None and upper < lower:
            self.error(path, "upper bound is smaller than lower bound")
        return Bounds(lower, upper)


def _validate_inheritance(relationships: Sequence[RelationshipSpec], reader: _Reader) -> None:
    """Iterative DFS avoids Python recursion limits on long inheritance chains."""
    edges: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for rel in relationships:
        if rel.kind == "inheritance":
            edges[rel.client_id].append((rel.supplier_id, rel.path))
    color: dict[str, int] = {}
    for start in list(edges):
        if color.get(start, 0):
            continue
        color[start] = 1
        stack = [(start, iter(edges.get(start, ())))]
        while stack:
            current, children = stack[-1]
            try:
                target, path = next(children)
            except StopIteration:
                color[current] = 2
                stack.pop()
                continue
            if color.get(target, 0) == 1:
                reader.error(path, "directed inheritance cycle detected")
            if not color.get(target, 0):
                color[target] = 1
                stack.append((target, iter(edges.get(target, ()))))


@dataclass
class _FeatureInput:
    """A copied feature plus source locations for fields filled during a merge."""

    value: dict[str, Any]
    path: str
    field_paths: dict[str, str]

    def field_path(self, key: str) -> str:
        return self.field_paths.get(key, self.path + "." + key)


@dataclass
class _ClassifierInput:
    """One first-seen classifier and the union of its duplicate declarations."""

    value: dict[str, Any]
    path: str
    json_ids: list[str]
    stereotype_path: str
    attributes: dict[str, _FeatureInput]
    operations: dict[OperationKey, _FeatureInput]


def _type_identity(name: str | None, classifier_names: set[str]) -> TypeKey:
    """Return a kind-tagged type key for resolution, merging, and overloads.

    Names of explicit and auto-created classifiers match exactly. Only known
    primitive aliases ignore case and surrounding whitespace; opaque type names
    are preserved. Tags distinguish a class called Integer from primitive int.
    """
    if name is None:
        return None
    if name in classifier_names:
        return ("classifier", name)
    canonical = PRIMITIVE_ALIASES.get(name.strip().casefold())
    return ("primitive", canonical) if canonical is not None else ("datatype", name)


def _merge_classifiers(raw_classes: Sequence[dict[str, Any]], rd: _Reader,
                       warnings: list[Diagnostic],
                       classifier_names: set[str]) -> list[_ClassifierInput]:
    """Merge exact same-name/same-kind records without modifying input objects.

    Attribute types that are missing, null or blank may be filled from a later
    declaration. An explicitly supplied null/blank visibility already means
    package (public for interface attributes); only an omitted visibility may
    be filled. Other conflicting
    explicit values keep the first value and generate path-specific warnings.
    Method parameter names and return types do not distinguish overloads.
    """
    groups: dict[str, _ClassifierInput] = {}

    def merge_field(first: _FeatureInput, later: _FeatureInput, key: str,
                    *, attribute_type: bool = False,
                    interface_attribute: bool = False) -> None:
        old, new = first.value.get(key), later.value.get(key)
        old_path, new_path = first.field_path(key), later.field_path(key)
        if attribute_type:
            old = rd.attribute_type(old, old_path)
            new = rd.attribute_type(new, new_path)
        elif key == "visibility":
            # Null is explicit package (public for interface attributes),
            # not the same as an absent key.
            old = (rd.attribute_visibility(old, old_path, interface=interface_attribute)
                   if key in first.value else None)
            new = (rd.attribute_visibility(new, new_path, interface=interface_attribute)
                   if key in later.value else None)
        if new is None:
            return
        if old is None:
            first.value[key] = later.value[key]
            first.field_paths[key] = new_path
        elif ((key in ("type", "returnType") and
               _type_identity(old, classifier_names) != _type_identity(new, classifier_names))
              or (key not in ("type", "returnType") and old != new)):
            warnings.append(Diagnostic(new_path,
                f"conflicting {key} for merged member {first.value['name']!r}: "
                f"retaining first value {old!r} from {old_path}; ignoring {new!r}"))

    for i, raw in enumerate(raw_classes):
        cp, name = f"$.classes[{i}]", raw["name"]
        group = groups.get(name)
        if group is None:
            group = _ClassifierInput(dict(raw), cp, [raw["id"]], cp + ".stereotype", {}, {})
            groups[name] = group
        else:
            if group.value["type"] != raw["type"]:
                rd.error(cp + ".type", f"cannot merge classifier {name!r}: "
                         f"kind {raw['type']!r} conflicts with {group.value['type']!r} "
                         f"at {group.path}.type")
            group.json_ids.append(raw["id"])
            warnings.append(Diagnostic(cp + ".name",
                f"duplicate classifier name {name!r} merged into {group.path}; "
                "attributes and methods are deduplicated"))
            old = rd.optional_label(group.value.get("stereotype"), group.stereotype_path)
            new = rd.optional_label(raw.get("stereotype"), cp + ".stereotype")
            if old is None and new is not None:
                group.value["stereotype"] = new
                group.stereotype_path = cp + ".stereotype"
            elif old is not None and new is not None and old != new:
                warnings.append(Diagnostic(cp + ".stereotype",
                    f"conflicting stereotype for merged classifier {name!r}: "
                    f"retaining {old!r} from {group.stereotype_path}; ignoring {new!r}"))

        for j, attr in enumerate(raw["attributes"]):
            ap = f"{cp}.attributes[{j}]"
            later = _FeatureInput(dict(attr), ap, {})
            first = group.attributes.get(attr["name"])
            if first is None:
                group.attributes[attr["name"]] = later
            else:
                merge_field(first, later, "type", attribute_type=True)
                merge_field(first, later, "visibility",
                            interface_attribute=raw["type"] == "interface")
        signatures: set[OperationKey] = set()
        for j, op in enumerate(raw["methods"]):
            op_path = f"{cp}.methods[{j}]"
            copied = {**op, "parameters": [dict(p) for p in op["parameters"]]}
            later = _FeatureInput(copied, op_path, {})
            signature = (op["name"], tuple(_type_identity(p.get("type"), classifier_names)
                                          for p in op["parameters"]))
            if signature in signatures:
                rd.error(op_path, "duplicate operation signature after primitive alias resolution "
                         "(return type and parameter names do not distinguish overloads)")
            signatures.add(signature)
            first = group.operations.get(signature)
            if first is None:
                group.operations[signature] = later
            else:
                merge_field(first, later, "returnType")
                merge_field(first, later, "visibility")
                for k, (a, b) in enumerate(zip(first.value["parameters"], op["parameters"])):
                    if a["name"] != b["name"]:
                        warnings.append(Diagnostic(f"{op_path}.parameters[{k}].name",
                            f"conflicting parameter name for merged operation {op['name']!r}: "
                            f"retaining {a['name']!r} from {first.path}.parameters[{k}].name; "
                            f"ignoring {b['name']!r}"))
    return list(groups.values())


def normalize_model(data: Any, options: Options | None = None,
                    source: str = "<memory>") -> ModelSpec:
    """Validate/resolve the model; a supplied source filename sets its name.

    File conversions always supply source and use its basename, including the
    JSON extension, even when the JSON contains a nonblank model name. In-memory
    callers without a filename retain the supplied nonblank JSON name.
    """
    options = options or Options()
    rd = _Reader(source)
    root = rd.obj(data, "$", "id name classes relationships")
    model_json_id = rd.string(root["id"], "$.id")
    warnings: list[Diagnostic] = []
    # Keep schema validation for the original value even though its spelling is
    # not authoritative for file conversions. Other names remain unchanged.
    supplied_name = root["name"]
    if not isinstance(supplied_name, str):
        rd.error("$.name", "expected a string")
    if not _valid_xml_string(supplied_name):
        rd.error("$.name", "string contains a character illegal in XML 1.0")
    filename = Path(source).name
    if filename and not (filename.startswith("<") and filename.endswith(">")):
        model_name = rd.string(filename, "$.name")
        # Always override, including nonblank names. Copy only the root so the
        # caller's object and the source file are never modified. Hashing this
        # effective name makes IDs independent of the discarded JSON name and
        # parent directory, but distinct for different input basenames.
        root = {**root, "name": model_name}
    else:
        if not supplied_name.strip():
            rd.error("$.name", "string must not be empty or whitespace-only when "
                     "no input filename is available; pass source='model.json'")
        model_name = rd.string(supplied_name, "$.name")
    raw_classes = rd.array(root["classes"], "$.classes")
    raw_relationships = rd.array(root["relationships"], "$.relationships")

    # Validate shape first so canonicalization cannot receive unsupported data.
    ids: set[str] = set()
    names: set[str] = set()
    for i, raw in enumerate(raw_classes):
        path = f"$.classes[{i}]"
        c = rd.obj(raw, path, "id name type attributes methods", "stereotype")
        rd.unique(rd.string(c["id"], path + ".id"), ids, path + ".id", "classifier ID")
        names.add(rd.string(c["name"], path + ".name"))
        rd.enum(c["type"], path + ".type", {"class", "interface"})
        rd.optional_label(c.get("stereotype"), path + ".stereotype")
        attr_names: set[str] = set()
        for j, raw_attr in enumerate(rd.array(c["attributes"], path + ".attributes")):
            ap = f"{path}.attributes[{j}]"
            attr = rd.obj(raw_attr, ap, "name", "type visibility")
            rd.unique(rd.string(attr["name"], ap + ".name"), attr_names, ap + ".name", "attribute name")
            if "type" in attr:
                rd.attribute_type(attr["type"], ap + ".type")
            if "visibility" in attr:
                rd.attribute_visibility(attr["visibility"], ap + ".visibility",
                                        interface=c["type"] == "interface", warnings=warnings)
        # Reject ambiguity inside an individual declaration; cross-declaration
        # repetitions are merged below instead of becoming duplicate operations.
        signatures: set[tuple[str, tuple[str | None, ...]]] = set()
        for j, raw_op in enumerate(rd.array(c["methods"], path + ".methods")):
            op_path = f"{path}.methods[{j}]"
            op = rd.obj(raw_op, op_path, "name parameters", "returnType visibility")
            rd.string(op["name"], op_path + ".name")
            if "returnType" in op:
                rd.string(op["returnType"], op_path + ".returnType")
            if "visibility" in op:
                rd.feature_visibility(op["visibility"], op_path + ".visibility", warnings=warnings)
            parameter_names: set[str] = set()
            for k, raw_param in enumerate(rd.array(op["parameters"], op_path + ".parameters")):
                pp = f"{op_path}.parameters[{k}]"
                param = rd.obj(raw_param, pp, "name", "type")
                rd.unique(rd.string(param["name"], pp + ".name"), parameter_names,
                          pp + ".name", "parameter name")
                if "type" in param:
                    rd.string(param["type"], pp + ".type")
            signature = (op["name"], tuple(p.get("type") for p in op["parameters"]))
            if signature in signatures:
                rd.error(op_path, "duplicate operation signature (return type and parameter names do not distinguish overloads)")
            signatures.add(signature)

    # Collect missing endpoints before resolving any feature types or method
    # signatures: a forward feature reference may target an auto-created class.
    missing_classes: dict[str, str] = {}
    rel_ids: set[str] = set()
    validated_relationships: list[dict[str, Any]] = []
    for i, raw in enumerate(raw_relationships):
        path = f"$.relationships[{i}]"
        # Drop the name at the input boundary, BEFORE any relationship
        # validation. The ignored value must never reach string validation,
        # the model-ID digest, or XMI serialization. Use a copy so the caller's
        # data is unchanged. Apply this to the original kind even if a
        # class/interface inheritance later becomes a realization.
        if isinstance(raw, dict) and raw.get("type") == "inheritance":
            raw = {key: value for key, value in raw.items() if key != "name"}
        rel = rd.obj(raw, path, "id type source target",
                     "name direction source_cardinality target_cardinality stereotype")
        rd.unique(rd.string(rel["id"], path + ".id"), rel_ids, path + ".id", "relationship ID")
        rd.enum(rel["type"], path + ".type", RELATIONSHIPS)
        if rel["type"] != "inheritance":
            rd.optional_label(rel.get("name"), path + ".name")
        if "direction" in rel:
            rd.enum(rel["direction"], path + ".direction", DIRECTIONS)
        for endpoint in ("source", "target"):
            name = rd.string(rel[endpoint], path + "." + endpoint)
            if name not in names:
                missing_classes[name] = path + "." + endpoint
                names.add(name)
                warnings.append(Diagnostic(path + "." + endpoint,
                    f"undefined relationship endpoint {name!r}; created UML Class "
                    "with no declared attributes, methods, or stereotypes"))
        for card in ("source_cardinality", "target_cardinality"):
            rd.optional_label(rel.get(card), path + "." + card, allow_blank=True)
        # Discard ALL relationship stereotypes, regardless of their value or
        # JSON type. Do not serialize, annotate, warn about, or hash this field.
        # Classifier stereotypes retain their separate policy. Input is unmodified.
        normalized_rel = {k: v for k, v in rel.items() if k != "stereotype"}
        validated_relationships.append(normalized_rel)
    raw_relationships = validated_relationships
    root = {**root, "relationships": raw_relationships}

    merged_classes = _merge_classifiers(raw_classes, rd, warnings, names)
    # Added classes follow all explicit classes, in first-reference order. JSON
    # IDs are internal bookkeeping only; choose a deterministic unused value.
    used_ids = ids | rel_ids | {model_json_id}
    auto_index = 0
    for name, path in missing_classes.items():
        while True:
            auto_index += 1
            json_id = f"__auto_relationship_class_{auto_index}"
            if json_id not in used_ids:
                break
        used_ids.add(json_id)
        value = {"id": json_id, "name": name, "type": "class",
                 "attributes": [], "methods": []}
        merged_classes.append(_ClassifierInput(value, path, [json_id],
                                               path + ".stereotype", {}, {}))

    canonical = json.dumps(root, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"), allow_nan=False).encode("utf-8")
    prefix = "_m" + hashlib.sha256(canonical).hexdigest()[:32]
    class_ids = {c.value["name"]: f"{prefix}_class_{i}" for i, c in enumerate(merged_classes, 1)}
    class_kinds = {class_ids[c.value["name"]]: "uml:" + c.value["type"].capitalize()
                   for c in merged_classes}
    generated_types: dict[str, TypeSpec] = {}

    def resolve_type(name: str | None, path: str) -> str | None:
        identity = _type_identity(name, names)
        if identity is None:
            return None
        category, resolved_name = identity
        if category == "classifier":
            return class_ids[resolved_name]
        if resolved_name in generated_types:
            return generated_types[resolved_name].xid
        if category == "datatype" and options.unknown_type == "error":
            rd.error(path, f"unresolved explicit type {name!r}")
        kind = "uml:PrimitiveType" if category == "primitive" else "uml:DataType"
        tid = f"{prefix}_type_{len(generated_types) + 1}"
        generated_types[resolved_name] = TypeSpec(tid, resolved_name, kind)
        if kind == "uml:DataType":
            warnings.append(Diagnostic(path, f"unknown type {name!r} preserved as a local opaque DataType"))
        return tid

    def visibility(feature: _FeatureInput, kind: str, default: str, *,
                   attribute: bool = False) -> str:
        vp = feature.field_path("visibility")
        if attribute and kind == "uml:Interface":
            return (rd.attribute_visibility(feature.value["visibility"], vp, interface=True)
                    if "visibility" in feature.value else "public")
        value = (rd.feature_visibility(feature.value["visibility"], vp)
                 if "visibility" in feature.value else
                 "public" if kind == "uml:Interface" else default)
        if kind == "uml:Interface" and value != "public":
            rd.error(vp, "interface-owned features must be public")
        return value

    classes: list[ClassifierSpec] = []
    for merged in merged_classes:
        c, cp = merged.value, merged.path
        cid, kind = class_ids[c["name"]], class_kinds[class_ids[c["name"]]]
        stereotype = rd.optional_label(c.get("stereotype"), merged.stereotype_path)
        if stereotype is not None:
            if options.stereotype_policy == "error":
                rd.error(merged.stereotype_path, "actual stereotype application requires profile-specific information")
            warnings.append(Diagnostic(merged.stereotype_path,
                                       f"stereotype {stereotype!r} preserved as an annotation; not applied as a UML stereotype"))
        attrs: list[AttributeSpec] = []
        for j, feature in enumerate(merged.attributes.values(), 1):
            a, ap = feature.value, feature.path
            type_path = feature.field_path("type")
            type_name = rd.attribute_type(a.get("type"), type_path)
            attrs.append(AttributeSpec(f"{cid}_attribute_{j}", a["name"],
                         visibility(feature, kind, "package", attribute=True),
                         resolve_type(type_name, type_path)))
        ops: list[OperationSpec] = []
        for j, feature in enumerate(merged.operations.values(), 1):
            op = feature.value
            op_path, oid = feature.path, f"{cid}_operation_{j}"
            params = tuple(ParameterSpec(f"{oid}_parameter_{k}", p["name"],
                           resolve_type(p.get("type"), f"{op_path}.parameters[{k - 1}].type"))
                           for k, p in enumerate(op["parameters"], 1))
            return_name = op.get("returnType")
            return_id = None if return_name in (None, "void") else resolve_type(return_name, feature.field_path("returnType"))
            ops.append(OperationSpec(oid, op["name"], visibility(feature, kind, "public"), params, return_id))
        classes.append(ClassifierSpec(cid, c["id"], c["name"], kind, tuple(attrs), tuple(ops),
                                      stereotype, tuple(merged.json_ids[1:])))

    relationships: list[RelationshipSpec] = []
    for i, r in enumerate(raw_relationships, 1):
        path, kind = f"$.relationships[{i - 1}]", r["type"]
        sid, tid = class_ids[r["source"]], class_ids[r["target"]]
        mixed_inheritance = kind == "inheritance" and class_kinds[sid] != class_kinds[tid]
        direction = r.get("direction", "none" if kind in ASSOCIATIONS else "sourceToTarget")
        if kind == "inheritance" and direction == "none":
            # Dataset convention: an inheritance without an arrow still points
            # from its source (specific classifier) to its target (general one).
            # Normalize locally; do not mutate the caller's JSON or affect the
            # navigation rules for associations or other directed relationships.
            direction = "sourceToTarget"
            warnings.append(Diagnostic(
                path + ".direction",
                "inheritance direction 'none' treated as 'sourceToTarget'; "
                f"source {r['source']!r} {'realizes' if mixed_inheritance else 'specializes'} "
                f"target {r['target']!r}"))
        client, supplier = (tid, sid) if direction == "targetToSource" else (sid, tid)
        if mixed_inheritance:
            # Change only the relationship kind. Respect effective direction:
            # Class -> Interface uses the existing InterfaceRealization mapping;
            # Interface -> Class uses the existing generic Realization mapping.
            # Do not reverse endpoints or mutate the original JSON to force an
            # InterfaceRealization. Converted links are not generalization edges.
            kind = "realization"
            client_name, supplier_name = ((r["target"], r["source"])
                                          if direction == "targetToSource" else
                                          (r["source"], r["target"]))
            warnings.append(Diagnostic(path + ".type",
                "mixed class/interface inheritance treated as realization; "
                f"client {client_name!r}, supplier {supplier_name!r}; direction preserved"))
        rid = f"{prefix}_{kind}_{i}"
        ends: tuple[EndSpec, ...] = ()
        if kind in ASSOCIATIONS:
            source_bounds = rd.bounds(r.get("source_cardinality"), path + ".source_cardinality",
                                      options.many_lower_bound, warnings=warnings)
            target_bounds = rd.bounds(r.get("target_cardinality"), path + ".target_cardinality",
                                      options.many_lower_bound, warnings=warnings)
            if kind == "composition":
                whole = source_bounds if options.whole_end == "source" else target_bounds
                # A blank whole-end cardinality stays unencoded. Only supplied
                # bounds can violate this check; UML's omitted-bound default is 1.
                if whole is not None and (whole.upper is None or whole.upper > 1):
                    rd.error(path + f".{options.whole_end}_cardinality",
                             "composition whole-typed end must have an upper bound of at most 1")
            source_owner = rid if direction == "sourceToTarget" else tid
            target_owner = rid if direction == "targetToSource" else sid
            part_end = "target" if options.whole_end == "source" else "source"
            built: list[EndSpec] = []
            for label, type_id, owner, bounds in (("source", sid, source_owner, source_bounds),
                                                  ("target", tid, target_owner, target_bounds)):
                aggregation = "none"
                if kind != "association" and label == part_end:
                    aggregation = "shared" if kind == "aggregation" else "composite"
                built.append(EndSpec(f"{rid}_{label}_end", type_id, owner,
                                     "ownedEnd" if owner == rid else "ownedAttribute",
                                     "public" if class_kinds.get(owner) == "uml:Interface" else "private",
                                     bounds, aggregation))
            ends = tuple(built)
        else:
            if direction == "none":
                rd.error(path + ".direction", f"'none' is ambiguous for directed {kind}")
            for field in ("source_cardinality", "target_cardinality"):
                if rd.optional_label(r.get(field), path + "." + field, allow_blank=True) is not None:
                    rd.error(path + "." + field, f"cardinality is not supported on {kind}")
            if kind == "inheritance":
                if sid == tid:
                    rd.error(path, "self-generalization is not allowed")
        # Keep the name policy explicit here as well. Inspect the input kind,
        # not the potentially corrected kind, so converted realizations stay
        # unnamed. Do not call the label validator for input inheritance.
        relationship_name = (None if r["type"] == "inheritance" else
                             rd.optional_label(r.get("name"), path + ".name"))
        relationships.append(RelationshipSpec(rid, r["id"], path, kind,
                             relationship_name, direction,
                             sid, tid, client, supplier, ends))
    _validate_inheritance(relationships, rd)
    return ModelSpec(source, prefix + "_model", model_json_id, model_name, tuple(classes),
                     tuple(generated_types.values()), tuple(relationships), tuple(warnings))


def _definition(tag: str, kind: str, xid: str, **attributes: str | None) -> ET.Element:
    """Use explicitly declared prefixes; avoid ElementTree's global registry."""
    return ET.Element(tag, {"xmi:type": kind, "xmi:id": xid,
                           **{k: v for k, v in attributes.items() if v is not None}})


def _comment(owner: ET.Element, xid: str, body: str, target_id: str) -> None:
    comment = _definition("ownedComment", "uml:Comment", xid, body=body)
    ET.SubElement(comment, "annotatedElement", {"xmi:idref": target_id})
    owner.append(comment)


def _is_interface_realization(rel: RelationshipSpec,
                              classes: dict[str, ClassifierSpec]) -> bool:
    return (rel.kind == "realization" and classes[rel.client_id].kind == "uml:Class"
            and classes[rel.supplier_id].kind == "uml:Interface")


def _end_element(end: EndSpec, association_id: str) -> ET.Element:
    prop = _definition(end.tag, "uml:Property", end.xid, visibility=end.visibility,
                       type=end.type_id, association=association_id, aggregation=end.aggregation)
    if end.bounds is not None:
        prop.append(_definition("lowerValue", "uml:LiteralInteger", end.xid + "_lower",
                                value=str(end.bounds.lower)))
        prop.append(_definition("upperValue", "uml:LiteralUnlimitedNatural", end.xid + "_upper",
                                value=end.bounds.upper_text))
    return prop


def serialize_model(spec: ModelSpec) -> bytes:
    """Serialize a validated model, in documented deterministic containment order."""
    root = ET.Element("xmi:XMI", {"xmlns:xmi": XMI_NS, "xmlns:uml": UML_NS,
                                  "xmlns:StandardProfile": STANDARD_NS})
    model = _definition("uml:Model", "uml:Model", spec.xid, name=spec.name)
    root.append(model)
    classes = {c.xid: c for c in spec.classifiers}
    elements: dict[str, ET.Element] = {}
    for c in spec.classifiers:
        node = _definition("packagedElement", c.kind, c.xid, name=c.name)
        elements[c.xid] = node
        model.append(node)
        if c.stereotype is not None:
            _comment(node, c.xid + "_stereotype", "json.stereotype: " + c.stereotype, c.xid)

    # Nested relationships precede attributes, as in the reference export.
    for rel in spec.relationships:
        if rel.kind == "inheritance":
            node = _definition("generalization", "uml:Generalization", rel.xid,
                               general=rel.supplier_id)
            elements[rel.client_id].append(node)
        elif _is_interface_realization(rel, classes):
            elements[rel.client_id].append(_definition(
                "interfaceRealization", "uml:InterfaceRealization", rel.xid,
                name=rel.name, contract=rel.supplier_id, client=rel.client_id,
                supplier=rel.supplier_id))

    for c in spec.classifiers:
        for attr in c.attributes:
            elements[c.xid].append(_definition("ownedAttribute", "uml:Property", attr.xid,
                                    name=attr.name, visibility=attr.visibility, type=attr.type_id))
    for rel in spec.relationships:
        for end in rel.ends:
            if end.tag == "ownedAttribute":
                elements[end.owner_id].append(_end_element(end, rel.xid))
    for c in spec.classifiers:
        for op in c.operations:
            node = _definition("ownedOperation", "uml:Operation", op.xid,
                               name=op.name, visibility=op.visibility)
            for param in op.parameters:
                node.append(_definition("ownedParameter", "uml:Parameter", param.xid,
                                        name=param.name, direction="in", type=param.type_id))
            if op.return_type is not None:
                node.append(_definition("ownedParameter", "uml:Parameter", op.xid + "_return",
                                        direction="return", type=op.return_type))
            elements[c.xid].append(node)
    for typ in spec.types:
        model.append(_definition("packagedElement", typ.kind, typ.xid, name=typ.name))
    for rel in spec.relationships:
        if rel.kind in ASSOCIATIONS:
            node = _definition("packagedElement", "uml:Association", rel.xid, name=rel.name)
            for end in reversed(rel.ends):  # Target-typed reference first.
                ET.SubElement(node, "memberEnd", {"xmi:idref": end.xid})
            for end in rel.ends:
                if end.tag == "ownedEnd":
                    node.append(_end_element(end, rel.xid))
            model.append(node)
        elif rel.kind == "dependency" or (rel.kind == "realization"
                                           and not _is_interface_realization(rel, classes)):
            kind = "uml:Dependency" if rel.kind == "dependency" else "uml:Realization"
            model.append(_definition("packagedElement", kind, rel.xid, name=rel.name,
                                     client=rel.client_id, supplier=rel.supplier_id))
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True) + b"\n"


def validate_xmi(xml: bytes, spec: ModelSpec) -> dict[str, int]:
    """Reparse and check every definition, attribute, reference, and child order.

    Validation is against the normalized input, not a second serialization or
    byte comparison. It is not full UML conformance validation or a Cameo test.
    """
    def fail(message: str) -> None:
        raise ConversionError(spec.source, "$output", message)

    if not re.match(br"<\?xml\s+version=['\"]1\.0['\"]\s+encoding=['\"]UTF-8['\"]\s*\?>", xml):
        fail("missing XML 1.0 / UTF-8 declaration")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        fail("DTD and entity declarations are not allowed")
    try:
        xml.decode("utf-8", errors="strict")
        root = ET.fromstring(xml)
        namespaces = [entry for _, entry in ET.iterparse(io.BytesIO(xml), events=("start-ns",))]
    except (ET.ParseError, UnicodeError, ValueError) as exc:
        fail(f"generated XML is not well-formed UTF-8 XML: {exc}")
    if namespaces != [("xmi", XMI_NS), ("uml", UML_NS), ("StandardProfile", STANDARD_NS)]:
        fail("unexpected, missing, or redeclared namespaces")
    if root.tag != f"{{{XMI_NS}}}XMI" or root.attrib:
        fail("unexpected XMI root or root attributes")
    if len(root) != 1 or root[0].tag != f"{{{UML_NS}}}Model":
        fail("document must have exactly one UML Model")

    parent = {child: owner for owner in root.iter() for child in owner}
    objects: dict[str, ET.Element] = {}
    for node in root.iter():
        if node.text and node.text.strip() or node.tail and node.tail.strip():
            fail("unexpected XML text content")
        xid = node.get(XID)
        if xid is not None:
            if not re.fullmatch(r"_[A-Za-z0-9_]+", xid) or xid in objects:
                fail(f"invalid or duplicate xmi:id {xid!r}")
            objects[xid] = node
        elif node is not root:
            if (node.tag not in ("memberEnd", "annotatedElement") or
                    set(node.attrib) != {XREF} or len(node)):
                fail(f"unexpected non-definition element {node.tag!r}")

    allowed_refs = {"type": TYPE_KINDS, "association": {"uml:Association"},
                    "general": CLASSIFIER_KINDS, "contract": {"uml:Interface"},
                    "client": CLASSIFIER_KINDS, "supplier": CLASSIFIER_KINDS}
    for node in root.iter():
        for attr, kinds in allowed_refs.items():
            target = node.get(attr)
            if target is not None:
                if target not in objects or objects[target].get(XTYPE) not in kinds:
                    fail(f"unresolved or wrong-kind {attr} reference {target!r}")
        if XREF in node.attrib:
            target = node.get(XREF)
            if target not in objects:
                fail(f"unresolved xmi:idref {target!r}")
            if node.tag == "memberEnd" and objects[target].get(XTYPE) != "uml:Property":
                fail("memberEnd must reference a Property")

    checked: set[str] = set()
    children: dict[str | None, list[tuple[str, ...]]] = defaultdict(list)

    def expect(xid: str, tag: str, kind: str, owner: str | None,
               **attributes: str | None) -> None:
        if xid in checked:
            fail(f"internal duplicate expectation for {xid}")
        node = objects.get(xid)
        expected = {XID: xid, XTYPE: kind, **{k: v for k, v in attributes.items() if v is not None}}
        if node is None or node.tag != tag or node.attrib != expected:
            fail(f"definition mismatch for {xid}: expected {tag} with {expected!r}")
        actual_parent = parent.get(node)
        if actual_parent is None or (actual_parent is not root if owner is None
                                     else actual_parent.get(XID) != owner):
            fail(f"incorrect owner for {xid}")
        checked.add(xid)
        children[owner].append(("definition", xid))

    def reference(owner: str, tag: str, target: str) -> None:
        children[owner].append(("reference", tag, target))

    def comment(owner: str, xid: str, body: str) -> None:
        expect(xid, "ownedComment", "uml:Comment", owner, body=body)
        reference(xid, "annotatedElement", owner)

    def end_expected(rel: RelationshipSpec, end: EndSpec) -> None:
        expect(end.xid, end.tag, "uml:Property", end.owner_id, visibility=end.visibility,
               type=end.type_id, association=rel.xid, aggregation=end.aggregation)
        if end.bounds is not None:
            expect(end.xid + "_lower", "lowerValue", "uml:LiteralInteger", end.xid,
                   value=str(end.bounds.lower))
            expect(end.xid + "_upper", "upperValue", "uml:LiteralUnlimitedNatural", end.xid,
                   value=end.bounds.upper_text)

    expect(spec.xid, f"{{{UML_NS}}}Model", "uml:Model", None, name=spec.name)
    classes = {c.xid: c for c in spec.classifiers}
    for c in spec.classifiers:
        expect(c.xid, "packagedElement", c.kind, spec.xid, name=c.name)
        if c.stereotype is not None:
            comment(c.xid, c.xid + "_stereotype", "json.stereotype: " + c.stereotype)
    for rel in spec.relationships:
        if rel.kind == "inheritance":
            expect(rel.xid, "generalization", "uml:Generalization", rel.client_id,
                   general=rel.supplier_id)
        elif _is_interface_realization(rel, classes):
            expect(rel.xid, "interfaceRealization", "uml:InterfaceRealization", rel.client_id,
                   name=rel.name, contract=rel.supplier_id, client=rel.client_id,
                   supplier=rel.supplier_id)
    for c in spec.classifiers:
        for a in c.attributes:
            expect(a.xid, "ownedAttribute", "uml:Property", c.xid,
                   name=a.name, visibility=a.visibility, type=a.type_id)
    for rel in spec.relationships:
        for end in rel.ends:
            if end.tag == "ownedAttribute":
                end_expected(rel, end)
    for c in spec.classifiers:
        for op in c.operations:
            expect(op.xid, "ownedOperation", "uml:Operation", c.xid,
                   name=op.name, visibility=op.visibility)
            for p in op.parameters:
                expect(p.xid, "ownedParameter", "uml:Parameter", op.xid,
                       name=p.name, direction="in", type=p.type_id)
            if op.return_type is not None:
                expect(op.xid + "_return", "ownedParameter", "uml:Parameter", op.xid,
                       direction="return", type=op.return_type)
    for t in spec.types:
        expect(t.xid, "packagedElement", t.kind, spec.xid, name=t.name)
    for rel in spec.relationships:
        if rel.kind in ASSOCIATIONS:
            expect(rel.xid, "packagedElement", "uml:Association", spec.xid, name=rel.name)
            reference(rel.xid, "memberEnd", rel.ends[1].xid)
            reference(rel.xid, "memberEnd", rel.ends[0].xid)
            for end in rel.ends:
                if end.tag == "ownedEnd":
                    end_expected(rel, end)
        elif rel.kind == "dependency" or (rel.kind == "realization"
                                           and not _is_interface_realization(rel, classes)):
            kind = "uml:Dependency" if rel.kind == "dependency" else "uml:Realization"
            expect(rel.xid, "packagedElement", kind, spec.xid, name=rel.name,
                   client=rel.client_id, supplier=rel.supplier_id)
    if checked != set(objects):
        fail(f"unexpected UML objects: {sorted(set(objects) - checked)!r}")
    for owner, node in [(None, root), *objects.items()]:
        actual = [("definition", ch.get(XID)) if XID in ch.attrib else
                  ("reference", ch.tag, ch.get(XREF)) for ch in node]
        if actual != children.get(owner, []):
            fail(f"unexpected children, order, or references under {owner or 'XMI root'}")

    counts = {"classes": 0, "interfaces": 0, "declared_attributes": 0,
              "association_end_properties": 0, "owned_attributes": 0, "associations": 0,
              "generalizations": 0, "interface_realizations": 0, "realizations": 0,
              "dependencies": 0, "operations": 0, "input_parameters": 0,
              "return_parameters": 0, "types": 0, "comments": 0}
    kind_counts = {"uml:Class": "classes", "uml:Interface": "interfaces",
                   "uml:Association": "associations", "uml:Generalization": "generalizations",
                   "uml:InterfaceRealization": "interface_realizations", "uml:Realization": "realizations",
                   "uml:Dependency": "dependencies", "uml:Operation": "operations", "uml:Comment": "comments"}
    for node in objects.values():
        kind = node.get(XTYPE)
        if kind in kind_counts:
            counts[kind_counts[kind]] += 1
        if kind in ("uml:PrimitiveType", "uml:DataType"):
            counts["types"] += 1
        if kind == "uml:Property":
            counts["association_end_properties" if "association" in node.attrib else "declared_attributes"] += 1
            if node.tag == "ownedAttribute":
                counts["owned_attributes"] += 1
        if kind == "uml:Parameter":
            counts["return_parameters" if node.get("direction") == "return" else "input_parameters"] += 1
    return counts


def convert_data(data: Any, *, options: Options | None = None,
                 source: str = "<memory>") -> ConversionResult:
    """Convert without mutation; source=filename sets the UML model name."""
    spec = normalize_model(data, options, source)
    xml = serialize_model(spec)
    return ConversionResult(xml, spec.warnings, validate_xmi(xml, spec), spec.xid)


def convert_text(text: str | bytes, *, options: Options | None = None,
                 source: str = "<memory>") -> ConversionResult:
    """Convert JSON text/bytes; source=filename sets the UML model name."""
    return convert_data(load_json(text, source), options=options, source=source)


def _absolute(path: str | Path) -> Path:
    """Normalize dot segments without silently following output symlinks."""
    return Path(os.path.abspath(os.fspath(path)))


def _check_target_root(root: Path) -> None:
    if root.is_symlink():
        raise OSError(f"target root is a symlink: {root}")
    if root.exists() and not root.is_dir():
        raise OSError(f"target root is not a directory: {root}")


def _protected_inodes(paths: Sequence[Path]) -> set[tuple[int, int]]:
    result: set[tuple[int, int]] = set()
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError:
            continue
        result.add((info.st_dev, info.st_ino))
    return result


def _check_existing_output(destination: Path, *, overwrite: bool,
                           protected: Sequence[Path], parent_fd: int | None = None) -> None:
    """Check symlinks, file kinds, input aliases, and overwrite permission."""
    if destination.is_symlink():
        raise OSError(f"symlinked output destination is not allowed: {destination}")
    resolved_destination = destination.resolve(strict=False)
    for path in protected:
        if resolved_destination == path.resolve(strict=False):
            raise OSError(f"destination aliases an input: {path}")
    try:
        info = (os.stat(destination.name, dir_fd=parent_fd, follow_symlinks=False)
                if parent_fd is not None else destination.lstat())
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode):
        raise OSError(f"symlinked output destination is not allowed: {destination}")
    if not stat.S_ISREG(info.st_mode):
        raise OSError(f"output destination is not a regular file: {destination}")
    if (info.st_dev, info.st_ino) in _protected_inodes(protected):
        raise OSError(f"destination is a hard-link alias of an input: {destination}")
    if not overwrite:
        raise FileExistsError(f"output exists (use --overwrite to replace it): {destination}")


@contextmanager
def _output_parent(destination: Path, root: Path) -> Iterator[int | None]:
    """Open a confined parent directory, using no-follow directory FDs on POSIX.

    The root's ancestors are trusted; aliases in those ancestors are resolved by
    the OS. The root itself and every descendant output directory must not be a
    symlink. On non-POSIX platforms checks are path-based (see README limits).
    """
    try:
        relative = destination.relative_to(root)
    except ValueError as exc:
        raise OSError(f"output escapes target root {root}: {destination}") from exc
    if not relative.parts:
        raise OSError("output must name a file below the target root")
    _check_target_root(root)
    root.mkdir(parents=True, exist_ok=True)
    _check_target_root(root)
    if os.name == "posix" and hasattr(os, "O_NOFOLLOW") and hasattr(os, "O_DIRECTORY"):
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open(root, flags)
        try:
            for part in relative.parts[:-1]:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
                next_fd = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = next_fd
            yield fd
        finally:
            os.close(fd)
    else:
        # Atomic commit is still exclusive; ancestor race protection is weaker.
        current = root
        resolved_root = root.resolve()
        for part in relative.parts[:-1]:
            current = current / part
            if current.is_symlink():
                raise OSError(f"symlinked output directory is not allowed: {current}")
            current.mkdir(exist_ok=True)
            if current.is_symlink() or not current.resolve().is_relative_to(resolved_root):
                raise OSError(f"output directory escapes target root: {current}")
        yield None


def atomic_write(xml: bytes, destination: Path, *, root: Path,
                 protected: Sequence[Path], overwrite: bool = False) -> None:
    """Commit complete bytes atomically; never fall back to an overwriting rename.

    No-overwrite commits use an atomic hard-link creation, which fails if a
    competing writer creates the destination. Filesystems without hard-link
    support fail safely instead of weakening the no-overwrite guarantee.
    """
    destination, root = _absolute(destination), _absolute(root)
    protected = tuple(_absolute(p) for p in protected)
    # Early input-alias check, before making directories.
    if destination.is_symlink():
        raise OSError(f"symlinked output destination is not allowed: {destination}")
    resolved_destination = destination.resolve(strict=False)
    for path in protected:
        if resolved_destination == path.resolve(strict=False):
            raise OSError(f"destination aliases an input: {path}")
    with _output_parent(destination, root) as parent_fd:
        _check_existing_output(destination, overwrite=overwrite, protected=protected, parent_fd=parent_fd)
        temp_name: str | None = None
        temp_path: Path | None = None
        fd: int | None = None
        try:
            if parent_fd is not None:
                for _ in range(20):
                    candidate = f".json_to_xmi_{secrets.token_hex(12)}.tmp"
                    try:
                        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                     0o666, dir_fd=parent_fd)
                    except FileExistsError:
                        continue
                    temp_name = candidate
                    break
                if fd is None:
                    raise OSError("could not create an exclusive temporary output")
            else:
                fd, raw_path = tempfile.mkstemp(prefix=".json_to_xmi_", suffix=".tmp", dir=destination.parent)
                temp_path = Path(raw_path)
            with os.fdopen(fd, "wb") as handle:
                fd = None
                handle.write(xml)
                handle.flush()
                os.fsync(handle.fileno())
            _check_existing_output(destination, overwrite=overwrite, protected=protected, parent_fd=parent_fd)
            if parent_fd is not None:
                if overwrite:
                    os.replace(temp_name, destination.name, src_dir_fd=parent_fd, dst_dir_fd=parent_fd)
                    temp_name = None
                else:
                    os.link(temp_name, destination.name, src_dir_fd=parent_fd,
                            dst_dir_fd=parent_fd, follow_symlinks=False)
                    os.unlink(temp_name, dir_fd=parent_fd)
                    temp_name = None
            elif overwrite:
                os.replace(temp_path, destination)
                temp_path = None
            else:
                os.link(temp_path, destination, follow_symlinks=False)
                temp_path.unlink()
                temp_path = None
        finally:
            if fd is not None:
                os.close(fd)
            if temp_name is not None and parent_fd is not None:
                try:
                    os.unlink(temp_name, dir_fd=parent_fd)
                except FileNotFoundError:
                    pass
            if temp_path is not None:
                try:
                    temp_path.unlink()
                except FileNotFoundError:
                    pass


def convert_file(input_path: str | Path, output_path: str | Path, *,
                 options: Options | None = None, overwrite: bool = False,
                 target_root: str | Path | None = None,
                 protected_inputs: Sequence[str | Path] = ()) -> ConversionResult:
    """Convert one file using its input basename as the UML model name."""
    input_path, output_path = _absolute(input_path), _absolute(output_path)
    try:
        if not input_path.is_file():
            raise OSError("input is not a regular file")
        raw = input_path.read_bytes()
    except OSError as exc:
        raise ConversionError(str(input_path), "$", f"cannot read input: {exc}") from exc
    result = convert_text(raw, options=options, source=str(input_path))
    try:
        atomic_write(result.xml, output_path,
                     root=_absolute(target_root) if target_root is not None else output_path.parent,
                     protected=(input_path, *(Path(p) for p in protected_inputs)), overwrite=overwrite)
    except (OSError, RuntimeError) as exc:
        # Python 3.11/3.12 may report symlink-resolution loops as RuntimeError.
        raise ConversionError(str(input_path), "$output", f"cannot write {output_path}: {exc}") from exc
    return result


@dataclass(frozen=True)
class Discovery:
    files: tuple[Path, ...]       # Relative paths of eligible regular files.
    skipped: tuple[Path, ...]     # Relative symlinked .json files.
    notes: tuple[str, ...]        # Directory symlinks and other ignored entries.


def discover_files(source: Path, target: Path, recursive: bool = False) -> Discovery:
    """Return a fixed, sorted snapshot; never follow directory symlinks."""
    source, target = _absolute(source), _absolute(target)
    if source.is_symlink() or not source.is_dir():
        raise OSError(f"source must be a non-symlink directory: {source}")
    _check_target_root(target)
    source_real, target_real = source.resolve(), target.resolve(strict=False)
    exclude = target_real != source_real and target_real.is_relative_to(source_real)
    files: list[Path] = []
    skipped: list[Path] = []
    notes: list[str] = []

    def walk_error(error: OSError) -> None:
        raise error

    for base, dirs, filenames in os.walk(source, followlinks=False, onerror=walk_error):
        here = Path(base)
        kept: list[str] = []
        for dirname in sorted(dirs):
            directory = here / dirname
            if directory.is_symlink():
                if recursive:
                    notes.append(f"not traversing symlinked directory: {directory.relative_to(source)}")
                continue
            if exclude and directory.resolve() == target_real:
                continue
            if recursive:
                kept.append(dirname)
        dirs[:] = kept
        for filename in sorted(filenames):
            path = here / filename
            if path.suffix.lower() != ".json":
                continue
            relative = path.relative_to(source)
            if path.is_symlink():
                skipped.append(relative)
            elif path.is_file():
                files.append(relative)
            else:
                notes.append(f"ignoring non-regular JSON-named entry: {relative}")
    key = lambda p: p.as_posix()
    return Discovery(tuple(sorted(files, key=key)), tuple(sorted(skipped, key=key)), tuple(notes))


def output_collisions(files: Sequence[Path]) -> dict[Path, str]:
    """Preflight case-folded file/file and file/directory output collisions."""
    groups: dict[tuple[str, ...], list[Path]] = defaultdict(list)
    for path in files:
        groups[tuple(p.casefold() for p in path.with_suffix(OUTPUT_SUFFIX).parts)].append(path)
    conflicts: dict[Path, set[Path]] = defaultdict(set)
    for key, inputs in groups.items():
        if len(inputs) > 1:
            for p in inputs:
                conflicts[p].update(inputs)
        for depth in range(1, len(key)):
            parents = groups.get(key[:depth], [])
            if parents:
                for p in inputs + parents:
                    conflicts[p].update(inputs + parents)
    return {path: "output-path collision among " + ", ".join(str(p) for p in sorted(peers))
            for path, peers in conflicts.items()}


def _report_success(source: Path, output: Path, result: ConversionResult) -> None:
    counts = result.counts
    print(f"CONVERTED {source} -> {output} "
          f"({counts['classes']} classes, {counts['interfaces']} interfaces, "
          f"{counts['associations']} associations, {counts['operations']} operations)")
    for warning in result.warnings:
        print(f"WARNING {source}: {warning.path}: {warning.message}", file=sys.stderr)


def _report_failure(exc: Exception, verbose: bool) -> None:
    print(f"ERROR {exc}", file=sys.stderr)
    if verbose:
        traceback.print_exc(file=sys.stderr)


def _run_directory(args: argparse.Namespace, options: Options) -> int:
    source, target = _absolute(args.source_dir), _absolute(args.target_dir)
    try:
        found = discover_files(source, target, args.recursive)
    except (OSError, RuntimeError) as exc:
        _report_failure(ConversionError(str(source), "$", f"directory discovery failed: {exc}"), args.verbose)
        print("SUMMARY discovered=0 converted=0 failed=0 skipped=0 unprocessed=0 (discovery error)")
        return 1
    for note in found.notes:
        print(f"WARNING {note}", file=sys.stderr)
    for skipped in found.skipped:
        print(f"SKIPPED {source / skipped}: symlinked JSON file", file=sys.stderr)
    collisions = output_collisions(found.files)
    protected = tuple(source / p for p in found.files) + tuple(source / p for p in found.skipped)
    converted = failed = 0
    for relative in found.files:
        input_path, output_path = source / relative, target / relative.with_suffix(OUTPUT_SUFFIX)
        try:
            if relative in collisions:
                raise ConversionError(str(input_path), "$output", collisions[relative])
            # Reject newly introduced file symlinks after discovery as well.
            if input_path.is_symlink():
                raise ConversionError(str(input_path), "$", "input became a symlink after discovery")
            result = convert_file(input_path, output_path, options=options, overwrite=args.overwrite,
                                  target_root=target, protected_inputs=protected)
        except (ConversionError, OSError, ValueError, RecursionError) as exc:
            failed += 1
            _report_failure(exc, args.verbose)
            if args.fail_fast:
                break
        else:
            converted += 1
            _report_success(input_path, output_path, result)
    unprocessed = len(found.files) - converted - failed
    if not found.files:
        print(f"ERROR {source}: no eligible JSON files found", file=sys.stderr)
    print(f"SUMMARY discovered={len(found.files) + len(found.skipped)} converted={converted} "
          f"failed={failed} skipped={len(found.skipped)} unprocessed={unprocessed}")
    return 0 if found.files and failed == 0 and unprocessed == 0 else 1


class _VersionAction(argparse.Action):
    """Print the loaded build and path verbatim, without argparse line wrapping."""

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace,
                 values: Any, option_string: str | None = None) -> None:
        print(f"{parser.prog} {SCRIPT_VERSION}")
        print(f"script: {Path(__file__).resolve()}")
        parser.exit(0)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=("Convert class-diagram JSON to self-contained UML XMI "
                     "(semantic model, not diagram layout). The model name always "
                     "uses the input JSON filename, including its extension. Blank "
                     "cardinalities omit explicit bounds; blank attribute types "
                     "omit the type reference. Incomplete numeric ranges (1..) "
                     "use an unlimited upper bound, 'many' means '*', blank "
                      "or null member visibility means package, null attribute "
                      "types are unspecified. Relationship stereotypes and input "
                      "inheritance names are ignored; "
                      "visibility 'none' means package. Interface attributes "
                      "are corrected to public. Mixed class/interface inheritance "
                      "becomes realization; numeric ranges ending in x/X use *. "
                      "Missing relationship "
                      "endpoints become UML Classes; common type aliases resolve "
                      "to canonical UML PrimitiveTypes. Triple-dot ranges "
                      "such as 0...1 use two dots. Same-name/same-kind classifier "
                      "declarations are merged without repeating members."),
        epilog="Exit status: 0 all eligible inputs succeeded; 1 conversion/I/O/no-input failure; 2 CLI usage error.")
    parser.add_argument("--version", action=_VersionAction, nargs=0,
                        help="show the converter build and loaded script path, then exit")
    parser.add_argument("--input", type=Path, help="single JSON input file")
    parser.add_argument("--output", type=Path, help="single output file (use .xmi; supplied filename is honored)")
    parser.add_argument("--source-dir", type=Path, help="source directory containing JSON files")
    parser.add_argument("--target-dir", type=Path, help="target directory for generated .xmi files")
    parser.add_argument("--recursive", action="store_true", help="recurse and preserve subdirectories (directory mode only)")
    parser.add_argument("--overwrite", action="store_true", help="explicitly permit replacement of existing outputs")
    parser.add_argument("--fail-fast", action="store_true", help="stop after the first file failure (directory mode only)")
    parser.add_argument("--verbose", action="store_true", help="show detailed diagnostics and tracebacks on errors")
    parser.add_argument("--unknown-type", choices=("datatype", "error"), default="datatype",
                        help="unresolved explicit type policy (default: datatype)")
    parser.add_argument("--stereotype-policy", choices=("comment", "error"), default="comment",
                        help="classifier stereotype-label policy only; relationship stereotypes are always ignored")
    parser.add_argument("--whole-end", choices=("source", "target"), default="source",
                        help="whole endpoint for every aggregation/composition (default: source)")

    def nonnegative(value: str) -> int:
        if not re.fullmatch(r"[0-9]+", value):
            raise argparse.ArgumentTypeError("must be a nonnegative integer")
        try:
            return int(value)
        except ValueError as exc:
            raise argparse.ArgumentTypeError("integer value is too large") from exc

    parser.add_argument("--many-lower-bound", type=nonnegative, default=0, metavar="N",
                        help="lower bound for cardinality token 'n' (default: 0)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; argparse raises SystemExit(2) on usage errors."""
    parser = build_parser()
    args = parser.parse_args(argv)
    file_mode = args.input is not None or args.output is not None
    directory_mode = args.source_dir is not None or args.target_dir is not None
    if file_mode == directory_mode:
        parser.error("select exactly one mode: --input/--output or --source-dir/--target-dir")
    if file_mode and (args.input is None or args.output is None):
        parser.error("single-file mode requires both --input and --output")
    if directory_mode and (args.source_dir is None or args.target_dir is None):
        parser.error("directory mode requires both --source-dir and --target-dir")
    if file_mode and (args.recursive or args.fail_fast):
        parser.error("--recursive and --fail-fast are only available in directory mode")
    options = Options(args.unknown_type, args.stereotype_policy, args.whole_end, args.many_lower_bound)
    if directory_mode:
        return _run_directory(args, options)
    try:
        result = convert_file(args.input, args.output, options=options, overwrite=args.overwrite)
    except (ConversionError, OSError, ValueError, RecursionError) as exc:
        _report_failure(exc, args.verbose)
        return 1
    _report_success(args.input, args.output, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
