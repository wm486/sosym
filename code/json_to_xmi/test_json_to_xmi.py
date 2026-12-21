"""Executable unit, integration, regression, and filesystem-safety tests.

Run from this directory: python3 -m unittest -v
Only Python's standard library and the included fixtures are required.
"""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

import json_to_xmi as m

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
MISSING = object()


def classifier(name="A", kind="class", **extra):
    return {"id": "cls-" + name, "name": name, "type": kind,
            "attributes": [], "methods": [], **extra}


def model(*classes, relationships=None):
    return {"id": "test-model", "name": "Test Model",
            "classes": list(classes) if classes else [classifier("A"), classifier("B")],
            "relationships": relationships or []}


def relationship(kind="association", source="A", target="B", **extra):
    return {"id": "rel-1", "type": kind, "source": source, "target": target, **extra}


def xml_parts(data, **options):
    result = m.convert_data(data, options=m.Options(**options))
    root = ET.fromstring(result.xml)
    by_id = {e.get(m.XID): e for e in root.iter() if m.XID in e.attrib}
    classes = {e.get("name"): e for e in root.iter() if e.get(m.XTYPE) in m.CLASSIFIER_KINDS}
    parents = {ch: parent for parent in root.iter() for ch in parent}
    return result, root, by_id, classes, parents


def select(root, kind):
    return [e for e in root.iter() if e.get(m.XTYPE) == "uml:" + kind]


def run_cli(*args):
    output, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(output), redirect_stderr(errors):
        try:
            code = m.main([str(arg) for arg in args])
        except SystemExit as exc:
            code = exc.code
    return code, output.getvalue(), errors.getvalue()


class InputValidationTests(unittest.TestCase):
    def assert_bad(self, data, expected, **options):
        with self.assertRaises(m.ConversionError) as ctx:
            m.convert_data(data, options=m.Options(**options), source="input.json")
        self.assertIn("input.json:", str(ctx.exception))
        self.assertIn(expected, str(ctx.exception))
        return ctx.exception

    def test_empty_model_is_valid(self):
        result = m.convert_data({"id": "empty", "name": "Empty", "classes": [], "relationships": []})
        self.assertEqual(sum(result.counts.values()), 0)

    def test_top_level_wrong_values(self):
        for value in (None, [], "x", 1, True):
            with self.subTest(value=value):
                self.assert_bad(value, "expected an object")

    def test_required_root_fields(self):
        for key in ("id", "name", "classes", "relationships"):
            data = model()
            del data[key]
            with self.subTest(key=key):
                self.assert_bad(data, "$." + key)

    def test_required_classifier_fields(self):
        for key in ("id", "name", "type", "attributes", "methods"):
            data = model()
            del data["classes"][0][key]
            with self.subTest(key=key):
                self.assert_bad(data, "$.classes[0]." + key)

    def test_required_relationship_fields(self):
        for key in ("id", "type", "source", "target"):
            r = relationship()
            del r[key]
            with self.subTest(key=key):
                self.assert_bad(model(relationships=[r]), "$.relationships[0]." + key)

    def test_required_method_and_parameter_fields(self):
        self.assert_bad(model(classifier(methods=[{"name": "f"}])), ".parameters")
        self.assert_bad(model(classifier(methods=[{"parameters": []}])), ".name")
        self.assert_bad(model(classifier(methods=[{"name": "f", "parameters": [{}]}])), ".parameters[0].name")
        self.assert_bad(model(classifier(attributes=[{}])), ".attributes[0].name")

    def test_all_arrays_reject_nonarrays(self):
        for value in (None, {}, "", 1):
            for field in ("classes", "relationships"):
                data = model()
                data[field] = value
                with self.subTest(field=field, value=value):
                    self.assert_bad(data, "expected an array")
            for field in ("attributes", "methods"):
                data = model(classifier(**{field: value}))
                with self.subTest(field=field, value=value):
                    self.assert_bad(data, "expected an array")
            data = model(classifier(methods=[{"name": "f", "parameters": value}]))
            self.assert_bad(data, "expected an array")

    def test_array_entries_must_be_objects(self):
        for where in ("class", "attribute", "method", "parameter", "relationship"):
            data = model()
            if where == "class":
                data["classes"] = [None]
            elif where == "attribute":
                data["classes"][0]["attributes"] = ["name"]
            elif where == "method":
                data["classes"][0]["methods"] = ["f"]
            elif where == "parameter":
                data["classes"][0]["methods"] = [{"name": "f", "parameters": [3]}]
            else:
                data["relationships"] = [None]
            with self.subTest(where=where):
                self.assert_bad(data, "expected an object")

    def test_unknown_fields_rejected_at_all_levels(self):
        for where in ("model", "class", "attribute", "method", "parameter", "relationship"):
            data = model(classifier(attributes=[{"name": "x"}], methods=[{
                "name": "f", "parameters": [{"name": "p"}]}]), classifier("B"), relationships=[relationship()])
            target = {"model": data, "class": data["classes"][0],
                      "attribute": data["classes"][0]["attributes"][0],
                      "method": data["classes"][0]["methods"][0],
                      "parameter": data["classes"][0]["methods"][0]["parameters"][0],
                      "relationship": data["relationships"][0]}[where]
            target["unsupported"] = 3
            with self.subTest(where=where):
                self.assert_bad(data, "unknown field")

    def test_invalid_classifier_and_relationship_kinds(self):
        for kind in ("Class", "enum", "none", None, 4):
            self.assert_bad(model(classifier(kind=kind)), ".type")
        for kind in ("Association", "aggregation | composition", None, True):
            self.assert_bad(model(relationships=[relationship(kind)]), ".type")

    def test_invalid_directions(self):
        for value in (None, "both", "", 0, "sourceToTarget "):
            self.assert_bad(model(relationships=[relationship(direction=value)]), ".direction")

    def test_duplicate_classifier_ids(self):
        self.assert_bad(model(classifier("A"), classifier("B", id="cls-A")), "duplicate classifier ID")

    def test_duplicate_classifier_names(self):
        self.assert_bad(model(classifier("A"), classifier("A", id="other")), "duplicate classifier name")

    def test_duplicate_relationship_ids(self):
        self.assert_bad(model(relationships=[relationship(), relationship()]), "duplicate relationship ID")

    def test_duplicate_attribute_names(self):
        self.assert_bad(model(classifier(attributes=[{"name": "x"}, {"name": "x"}])), "duplicate attribute name")

    def test_duplicate_parameter_names(self):
        op = {"name": "f", "parameters": [{"name": "p"}, {"name": "p", "type": "Integer"}]}
        self.assert_bad(model(classifier(methods=[op])), "duplicate parameter name")

    def test_duplicate_operation_signature_ignores_return_and_parameter_names(self):
        a = {"name": "f", "parameters": [{"name": "p", "type": "String"}], "returnType": "Boolean"}
        b = {"name": "f", "parameters": [{"name": "q", "type": "String"}], "returnType": "Integer"}
        self.assert_bad(model(classifier(methods=[a, b])), "duplicate operation signature")

    def test_duplicate_untyped_signature(self):
        a = {"name": "f", "parameters": [{"name": "a"}]}
        b = {"name": "f", "parameters": [{"name": "b"}]}
        self.assert_bad(model(classifier(methods=[a, b])), "duplicate operation signature")

    def test_names_are_exact_not_ids_or_casefolded(self):
        for endpoint in ("a", "cls-A", " A", "Unknown"):
            with self.subTest(endpoint=endpoint):
                self.assert_bad(model(relationships=[relationship(source=endpoint)]), ".source: unknown classifier")
        self.assert_bad(model(relationships=[relationship(target="b")]), ".target: unknown classifier")

    def test_empty_whitespace_or_wrong_string_type(self):
        for value in ("", " \n\t", None, 1, True, []):
            data = model()
            data["name"] = value
            with self.subTest(value=value):
                self.assert_bad(data, "$.name")

    def test_optional_type_visibility_return_and_direction_reject_null(self):
        for value in (None, 3):
            self.assert_bad(model(classifier(attributes=[{"name": "a", "type": value}])), ".type")
            self.assert_bad(model(classifier(attributes=[{"name": "a", "visibility": value}])), ".visibility")
            self.assert_bad(model(classifier(methods=[{"name": "f", "parameters": [], "returnType": value}])), ".returnType")
            self.assert_bad(model(classifier(methods=[{"name": "f", "parameters": [{"name": "p", "type": value}]}])), ".type")

    def test_null_none_sentinels_only_where_allowed(self):
        for sentinel in (None, "none", MISSING):
            c = classifier()
            r = relationship()
            if sentinel is not MISSING:
                c["stereotype"] = sentinel
                for field in ("name", "source_cardinality", "target_cardinality"):
                    r[field] = sentinel
            result, root, _, _, _ = xml_parts(model(c, classifier("B"), relationships=[r]))
            self.assertEqual(result.counts["comments"], 0)
            self.assertNotIn("name", select(root, "Association")[0].attrib)
            self.assertTrue(all(e.get("value") == "1" for e in root.iter("lowerValue")))
        data = model(classifier(attributes=[{"name": "a", "type": "none"}]))
        self.assertEqual(m.convert_data(data).counts["types"], 1)

    def test_optional_labels_empty_is_invalid(self):
        for value in ("", "  ", 3, False, {}):
            self.assert_bad(model(classifier(stereotype=value)), ".stereotype")
            self.assert_bad(model(relationships=[relationship(name=value)]), ".name")
            self.assert_bad(model(relationships=[relationship(source_cardinality=value)]), ".source_cardinality")

    def test_nonblank_names_preserve_surrounding_whitespace(self):
        data = model(classifier(" A "), classifier("B"), relationships=[relationship(source=" A ")])
        data["name"] = " Model "
        _, root, _, classes, _ = xml_parts(data)
        self.assertIn(" A ", classes)
        self.assertEqual(root[0].get("name"), " Model ")

    def test_xml_illegal_characters_in_every_string_category(self):
        for bad in ("\x00", "\x01", "\x0b", "\ud800", "\ufffe", "\uffff"):
            data = model()
            data["name"] = "bad" + bad
            self.assert_bad(data, "illegal in XML 1.0")
        for field in ("id", "name"):
            data = model()
            data[field] += "\x00"
            self.assert_bad(data, "illegal in XML 1.0")
        self.assert_bad(model(classifier(stereotype="bad\x01")), ".stereotype")
        self.assert_bad(model(classifier(attributes=[{"name": "x", "type": "bad\x01"}])), ".type")
        data = model()
        data["bad\x01"] = "x"
        self.assert_bad(data, "illegal XML 1.0")

    def test_invalid_json_has_line_column(self):
        with self.assertRaisesRegex(m.ConversionError, "input.json.*line 2, column"):
            m.convert_text('{\n"id": }', source="input.json")

    def test_duplicate_json_keys_including_nested_objects(self):
        for raw in ('{"id": "a", "id": "b"}', '{"a": {"name": "x", "name": "y"}}'):
            with self.assertRaisesRegex(m.ConversionError, "input.json.*duplicate object key"):
                m.convert_text(raw, source="input.json")

    def test_nan_infinity_trailing_comma_comments_and_bare_none(self):
        for raw in ('{"id":NaN}', '{"id":Infinity}', '{"id":-Infinity}',
                    '{"id":"x",}', '// comment\n{}', '{"id":none}'):
            with self.subTest(raw=raw), self.assertRaises(m.ConversionError):
                m.convert_text(raw)

    def test_utf8_bom_accepted_and_invalid_utf8_rejected(self):
        text = json.dumps(model())
        expected = m.convert_text(text).xml
        self.assertEqual(m.convert_text(b"\xef\xbb\xbf" + text.encode()).xml, expected)
        self.assertEqual(m.convert_text("\ufeff" + text).xml, expected)
        with self.assertRaisesRegex(m.ConversionError, "valid UTF-8"):
            m.convert_text(b"\xff")

    def test_overloads_by_order_and_missing_type(self):
        signatures = [[None], ["String"], ["Integer"], ["String", "Integer"], ["Integer", "String"]]
        methods = [{"name": "f", "parameters": [dict(name=f"p{i}", **({"type": t} if t else {}))
                                                 for i, t in enumerate(types)]} for types in signatures]
        self.assertEqual(m.convert_data(model(classifier(methods=methods))).counts["operations"], 5)

    def test_all_visibility_values_on_classes(self):
        for vis in m.VISIBILITIES:
            op = {"name": "f", "visibility": vis, "parameters": []}
            c = classifier(attributes=[{"name": "a", "visibility": vis}], methods=[op])
            _, _, _, classes, _ = xml_parts(model(c))
            self.assertEqual(classes["A"].find("ownedAttribute").get("visibility"), vis)
            self.assertEqual(classes["A"].find("ownedOperation").get("visibility"), vis)

    def test_invalid_visibilities(self):
        for vis in ("Public", "internal", "none", "", None):
            self.assert_bad(model(classifier(attributes=[{"name": "a", "visibility": vis}])), ".visibility")
            self.assert_bad(model(classifier(methods=[{"name": "f", "parameters": [], "visibility": vis}])), ".visibility")

    def test_interfaces_reject_nonpublic_features(self):
        for vis in ("private", "protected", "package"):
            self.assert_bad(model(classifier(kind="interface", attributes=[{"name": "a", "visibility": vis}])), "must be public")
            self.assert_bad(model(classifier(kind="interface", methods=[{"name": "f", "parameters": [], "visibility": vis}])), "must be public")

    def test_option_validation(self):
        for kwargs in ({"unknown_type": "guess"}, {"stereotype_policy": "apply"},
                       {"whole_end": "both"}, {"many_lower_bound": -1},
                       {"many_lower_bound": True}, {"many_lower_bound": "1"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                m.Options(**kwargs)


class MappingTests(unittest.TestCase):
    def test_reference_fixture_regression_counts(self):
        result = m.convert_text((FIXTURES / "1.json").read_bytes())
        expected = {"classes": 5, "interfaces": 0, "declared_attributes": 15,
                    "association_end_properties": 4, "owned_attributes": 19,
                    "associations": 2, "generalizations": 2, "operations": 0,
                    "types": 0, "comments": 0}
        for key, value in expected.items():
            self.assertEqual(result.counts[key], value, key)
        self.assertEqual(result.warnings, ())
        root = ET.fromstring(result.xml)
        self.assertEqual(root[0].get("name"), "Unnamed System")
        classes = {c.get("name"): c for c in select(root, "Class")}
        self.assertEqual(list(classes), ["Order", "Customer", "Order Line", "Corporate", "Personal"])
        self.assertIn("ratings", [p.get("name") for p in classes["Customer"].findall("ownedAttribute")])
        for c in classes.values():
            for p in c.findall("ownedAttribute"):
                self.assertEqual(p.get("visibility"), "private" if p.get("association") else "package")
        by_id = {c.get(m.XID): c.get("name") for c in classes.values()}
        ends = []
        for c in classes.values():
            for p in c.findall("ownedAttribute"):
                if "association" in p.attrib:
                    ends.append((c.get("name"), by_id[p.get("type")],
                                 p.find("lowerValue").get("value"), p.find("upperValue").get("value")))
        self.assertCountEqual(ends, [("Order", "Customer", "1", "1"), ("Customer", "Order", "0", "*"),
                                     ("Order", "Order Line", "0", "*"), ("Order Line", "Order", "1", "1")])
        for name in ("Corporate", "Personal"):
            self.assertEqual(classes[name].find("generalization").get("general"), classes["Customer"].get(m.XID))

    def test_reference_serialization_pattern_not_reference_content(self):
        reference = ET.parse(FIXTURES / "1.reference.xmi.xml").getroot()
        self.assertEqual(reference.tag, f"{{{m.XMI_NS}}}XMI")
        for association in select(reference, "Association"):
            self.assertEqual(len(association.findall("memberEnd")), 2)
            self.assertEqual(len(association.findall("ownedEnd")), 0)
        out = m.convert_text((FIXTURES / "1.json").read_bytes()).xml
        self.assertNotIn(b"Customner", out)
        self.assertNotIn(b"Order LIne", out)
        self.assertNotIn(b"MagicDraw Clean XMI Exporter", out)
        self.assertNotIn(b"Author:", out)

    def test_xml_escaping_and_unicode_roundtrip(self):
        name = ' Caf\u00e9 & <\"A\"> \U0001f680\t\r\n'
        c = classifier(name, attributes=[{"name": name}], stereotype=name,
                       methods=[{"name": name, "parameters": [{"name": name}], "returnType": "String"}])
        data = model(c)
        data["name"] = name
        result, root, _, classes, _ = xml_parts(data)
        self.assertEqual(root[0].get("name"), name)
        self.assertEqual(classes[name].find("ownedAttribute").get("name"), name)
        self.assertEqual(classes[name].find("ownedComment").get("body"), "json.stereotype: " + name)
        self.assertIn(b"&amp;", result.xml)
        self.assertIn(b"&lt;", result.xml)

    def test_deterministic_input_key_reordering_and_no_input_mutation(self):
        data = model(classifier(attributes=[{"name": "x", "type": "Thing"}],
                                methods=[{"name": "f", "parameters": [], "returnType": "Boolean"}]))
        before = copy.deepcopy(data)
        def reorder(value):
            if isinstance(value, dict):
                return {k: reorder(value[k]) for k in reversed(list(value))}
            if isinstance(value, list):
                return [reorder(v) for v in value]
            return value
        first = m.convert_data(data, source="/one/input.json")
        second = m.convert_data(reorder(data), source="/two/input.json")
        self.assertEqual(first.xml, second.xml)
        self.assertEqual(data, before)
        self.assertEqual(first.xml, m.convert_data(data).xml)

    def test_array_order_changes_content_digest(self):
        data = model()
        a = m.convert_data(data)
        data["classes"].reverse()
        self.assertNotEqual(a.model_id, m.convert_data(data).model_id)

    def test_models_have_no_shared_type_registry(self):
        a = m.convert_data(model(classifier(attributes=[{"name": "x", "type": "Thing"}])))
        b = m.convert_data(model())
        self.assertEqual(a.counts["types"], 1)
        self.assertEqual(b.counts["types"], 0)
        self.assertEqual(b.warnings, ())

    def test_default_class_and_interface_feature_visibility(self):
        attributes = [{"name": "a"}]
        methods = [{"name": "f", "parameters": []}]
        _, _, _, classes, _ = xml_parts(model(classifier(attributes=attributes, methods=methods),
                                              classifier("I", "interface", attributes=attributes, methods=methods)))
        for name, attr_vis in (("A", "package"), ("I", "public")):
            self.assertEqual(classes[name].find("ownedAttribute").get("visibility"), attr_vis)
            self.assertEqual(classes[name].find("ownedOperation").get("visibility"), "public")

    def test_forward_type_references_and_classifier_priority(self):
        data = model(classifier("A", attributes=[{"name": "x", "type": "String"}, {"name": "y", "type": "I"}]),
                     classifier("String"), classifier("I", "interface"))
        result, _, _, classes, _ = xml_parts(data)
        attrs = classes["A"].findall("ownedAttribute")
        self.assertEqual(attrs[0].get("type"), classes["String"].get(m.XID))
        self.assertEqual(attrs[1].get("type"), classes["I"].get(m.XID))
        self.assertEqual(result.counts["types"], 0)

    def test_all_primitives_and_reuse(self):
        attrs = [{"name": f"x{i}", "type": t} for i, t in enumerate(sorted(m.PRIMITIVES))]
        attrs.append({"name": "repeat", "type": "String"})
        result, root, _, _, _ = xml_parts(model(classifier(attributes=attrs)))
        self.assertEqual(result.counts["types"], 5)
        self.assertEqual(len(select(root, "PrimitiveType")), 5)
        self.assertEqual(result.warnings, ())

    def test_unknown_types_are_opaque_and_warn_once_per_name(self):
        types = ["string", "List<A>", "x.y.Type", "Integer[]", "List<A>"]
        attrs = [{"name": f"x{i}", "type": t} for i, t in enumerate(types)]
        result, root, _, classes, _ = xml_parts(model(classifier(attributes=attrs)))
        self.assertEqual(len(select(root, "DataType")), 4)
        self.assertEqual(len(result.warnings), 4)
        self.assertEqual({e.get("name") for e in select(root, "DataType")}, set(types))
        self.assertEqual(len(classes["A"].findall("ownedAttribute")), len(types))
        self.assertFalse(list(root.iter("upperValue")))

    def test_unknown_type_error_has_exact_path(self):
        data = model(classifier(methods=[{"name": "f", "parameters": [{"name": "p", "type": "Unknown"}]}]))
        with self.assertRaisesRegex(m.ConversionError, r"\$\.classes\[0\]\.methods\[0\]\.parameters\[0\]\.type"):
            m.convert_data(data, options=m.Options(unknown_type="error"))

    def test_unknown_return_type_error(self):
        data = model(classifier(methods=[{"name": "f", "parameters": [], "returnType": "Unknown"}]))
        with self.assertRaisesRegex(m.ConversionError, "returnType"):
            m.convert_data(data, options=m.Options(unknown_type="error"))

    def test_typed_and_untyped_operation_parameters_and_returns(self):
        op = {"name": "f", "parameters": [{"name": "first", "type": "Integer"}, {"name": "second"}], "returnType": "A"}
        result, root, by_id, classes, _ = xml_parts(model(classifier(methods=[op])))
        operation = select(root, "Operation")[0]
        params = operation.findall("ownedParameter")
        self.assertEqual([p.get("direction") for p in params], ["in", "in", "return"])
        self.assertEqual([p.get("name") for p in params], ["first", "second", None])
        self.assertEqual(by_id[params[0].get("type")].get("name"), "Integer")
        self.assertNotIn("type", params[1].attrib)
        self.assertEqual(params[2].get("type"), classes["A"].get(m.XID))
        self.assertNotIn("returnType", operation.attrib)
        self.assertNotIn("type", operation.attrib)
        self.assertEqual(result.counts["input_parameters"], 2)
        self.assertEqual(result.counts["return_parameters"], 1)

    def test_absent_and_void_returns_no_return_parameter(self):
        ops = [{"name": "f", "parameters": []}, {"name": "g", "parameters": [], "returnType": "void"}]
        result, root, _, _, _ = xml_parts(model(classifier(methods=ops), classifier("void")))
        self.assertEqual(result.counts["return_parameters"], 0)
        self.assertFalse(select(root, "DataType"))
        self.assertFalse(select(root, "Parameter"))

    def test_void_attribute_and_input_type_not_special(self):
        data = model(classifier(attributes=[{"name": "a", "type": "void"}],
                                methods=[{"name": "f", "parameters": [{"name": "p", "type": "void"}]}]))
        result, root, _, _, _ = xml_parts(data)
        self.assertEqual(result.counts["types"], 1)
        self.assertEqual(select(root, "DataType")[0].get("name"), "void")

    def test_no_inferred_attributes_or_types_and_locally_redeclared_features(self):
        attrs = [{"name": "price"}, {"name": "prepaid"}, {"name": "date"}]
        data = model(classifier("A", attributes=attrs), classifier("B", attributes=[{"name": "price"}]),
                     relationships=[relationship("inheritance", source="B", target="A")])
        result, _, _, classes, _ = xml_parts(data)
        self.assertEqual(result.counts["declared_attributes"], 4)
        self.assertEqual(result.counts["types"], 0)
        self.assertEqual(result.counts["operations"], 0)
        self.assertEqual(len(classes["B"].findall("ownedAttribute")), 1)

    def test_stereotype_comment_annotation(self):
        result, root, _, classes, parents = xml_parts(model(classifier(stereotype="entity")))
        comment = select(root, "Comment")[0]
        self.assertEqual(parents[comment], classes["A"])
        self.assertEqual(comment.get("body"), "json.stereotype: entity")
        self.assertEqual(comment.find("annotatedElement").get(m.XREF), classes["A"].get(m.XID))
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("not applied", result.warnings[0].message)
        self.assertNotIn("stereotype", classes["A"].attrib)

    def test_stereotype_error_policy(self):
        with self.assertRaisesRegex(m.ConversionError, "profile-specific"):
            m.convert_data(model(classifier(stereotype="block")), options=m.Options(stereotype_policy="error"))
        for sentinel in (None, "none"):
            m.convert_data(model(classifier(stereotype=sentinel)), options=m.Options(stereotype_policy="error"))

    def test_stereotype_labels_do_not_change_metaclass(self):
        for label in ("interface", "entity", "block"):
            result, root, _, _, _ = xml_parts(model(classifier(stereotype=label)))
            self.assertEqual(len(select(root, "Class")), 1)
            self.assertEqual(result.counts["interfaces"], 0)

    def test_association_ownership_direction_matrix_all_classifier_kinds(self):
        for skind in ("class", "interface"):
            for tkind in ("class", "interface"):
                for direction in ("none", "sourceToTarget", "targetToSource", MISSING):
                    with self.subTest(source=skind, target=tkind, direction=direction):
                        opts = {} if direction is MISSING else {"direction": direction}
                        data = model(classifier("A", skind), classifier("B", tkind), relationships=[
                            relationship(source_cardinality="2..4", target_cardinality="0..*", **opts)])
                        _, root, by_id, classes, parents = xml_parts(data)
                        assoc = select(root, "Association")[0]
                        refs = [ref.get(m.XREF) for ref in assoc.findall("memberEnd")]
                        self.assertEqual(len(set(refs)), 2)
                        target_end, source_end = [by_id[ref] for ref in refs]
                        self.assertEqual(source_end.get("type"), classes["A"].get(m.XID))
                        self.assertEqual(target_end.get("type"), classes["B"].get(m.XID))
                        for end, expected_owner, lower, upper in (
                            (source_end, assoc if direction == "sourceToTarget" else classes["B"], "2", "4"),
                            (target_end, assoc if direction == "targetToSource" else classes["A"], "0", "*")):
                            self.assertIs(parents[end], expected_owner)
                            self.assertEqual(end.tag, "ownedEnd" if expected_owner is assoc else "ownedAttribute")
                            self.assertEqual(end.get("visibility"), "public" if expected_owner.get(m.XTYPE) == "uml:Interface" else "private")
                            self.assertEqual(end.get("association"), assoc.get(m.XID))
                            self.assertEqual(end.get("aggregation"), "none")
                            self.assertEqual(end.find("lowerValue").get("value"), lower)
                            self.assertEqual(end.find("lowerValue").get(m.XTYPE), "uml:LiteralInteger")
                            self.assertEqual(end.find("upperValue").get("value"), upper)
                            self.assertNotIn("name", end.attrib)
                        self.assertFalse(list(root.iter("navigableOwnedEnd")))
                        self.assertFalse(any("isNavigable" in n.attrib or "navigability" in n.attrib for n in root.iter()))

    def test_all_cardinality_values_and_defaults(self):
        cases = [(MISSING, "1", "1"), (None, "1", "1"), ("none", "1", "1"),
                 ("1", "1", "1"), ("0", "0", "0"), ("2", "2", "2"),
                 ("0..1", "0", "1"), ("0..*", "0", "*"), ("1..*", "1", "*"),
                 ("n", "0", "*"), ("*", "0", "*"), ("2..5", "2", "5"), ("02..05", "2", "5")]
        for token, lower, upper in cases:
            opts = {} if token is MISSING else {"source_cardinality": token}
            _, root, by_id, _, _ = xml_parts(model(relationships=[relationship(**opts)]))
            end = by_id[select(root, "Association")[0].findall("memberEnd")[1].get(m.XREF)]
            with self.subTest(token=token):
                self.assertEqual(end.find("lowerValue").get("value"), lower)
                self.assertEqual(end.find("upperValue").get("value"), upper)

    def test_many_lower_bound_option_only_affects_n(self):
        _, root, by_id, _, _ = xml_parts(model(relationships=[relationship(source_cardinality="n", target_cardinality="*")]), many_lower_bound=3)
        target_end, source_end = [by_id[r.get(m.XREF)] for r in select(root, "Association")[0].findall("memberEnd")]
        self.assertEqual(source_end.find("lowerValue").get("value"), "3")
        self.assertEqual(target_end.find("lowerValue").get("value"), "0")

    def test_invalid_multiplicities(self):
        for value in ("-1", "1..-2", "4..2", "..1", "1..", "many", "N", "1 .. 2", " 1", "1 ", "1.5", "*..*", 2, False, "", "\u0661"):
            with self.subTest(value=value), self.assertRaises(m.ConversionError):
                m.convert_data(model(relationships=[relationship(source_cardinality=value)]))

    def test_self_association_has_two_distinct_definitions(self):
        for direction in ("none", "sourceToTarget", "targetToSource"):
            result, root, by_id, classes, _ = xml_parts(model(classifier(), relationships=[relationship(target="A", direction=direction)]))
            refs = [e.get(m.XREF) for e in select(root, "Association")[0].findall("memberEnd")]
            self.assertEqual(len(set(refs)), 2)
            self.assertTrue(all(by_id[r].get("type") == classes["A"].get(m.XID) for r in refs))
            self.assertEqual(result.counts["association_end_properties"], 2)

    def test_parallel_associations_remain_distinct(self):
        data = model(relationships=[relationship(id="r1"), relationship(id="r2")])
        result = m.convert_data(data)
        self.assertEqual(result.counts["associations"], 2)
        self.assertEqual(result.counts["association_end_properties"], 4)

    def test_aggregation_composition_whole_and_navigation_matrix(self):
        for kind, aggregate in (("aggregation", "shared"), ("composition", "composite")):
            for whole in ("source", "target"):
                for direction in ("none", "sourceToTarget", "targetToSource"):
                    cards = {"source_cardinality": "0..1" if whole == "source" else "n",
                             "target_cardinality": "0..1" if whole == "target" else "n"}
                    _, root, by_id, classes, _ = xml_parts(model(relationships=[relationship(kind, direction=direction, **cards)]), whole_end=whole)
                    assoc = select(root, "Association")[0]
                    ends = [by_id[ref.get(m.XREF)] for ref in assoc.findall("memberEnd")]
                    part_type = classes["B" if whole == "source" else "A"].get(m.XID)
                    with self.subTest(kind=kind, whole=whole, direction=direction):
                        self.assertEqual(sum(e.get("aggregation") != "none" for e in ends), 1)
                        for end in ends:
                            self.assertEqual(end.get("aggregation"), aggregate if end.get("type") == part_type else "none")

    def test_composition_rejects_only_invalid_whole_upper(self):
        for whole in ("source", "target"):
            for bad in ("n", "*", "0..2", "2"):
                opts = {whole + "_cardinality": bad}
                with self.subTest(whole=whole, value=bad), self.assertRaisesRegex(m.ConversionError, "whole-typed end"):
                    m.convert_data(model(relationships=[relationship("composition", **opts)]), options=m.Options(whole_end=whole))
        m.convert_data(model(relationships=[relationship("aggregation", source_cardinality="n", target_cardinality="n")]))
        m.convert_data(model(relationships=[relationship("composition", source_cardinality="0", target_cardinality="n")]))

    def test_recursive_composition_is_not_rejected_by_classifier_cycle(self):
        data = model(relationships=[relationship("composition", id="r1", target_cardinality="n"),
                                    relationship("composition", id="r2", source="B", target="A", target_cardinality="n")])
        self.assertEqual(m.convert_data(data).counts["associations"], 2)
        data = model(classifier(), relationships=[relationship("composition", target="A", target_cardinality="n")])
        self.assertEqual(m.convert_data(data).counts["associations"], 1)

    def test_inheritance_direction_and_classifier_kind_matrix(self):
        for kind in ("class", "interface"):
            for direction in (MISSING, "sourceToTarget", "targetToSource"):
                opts = {} if direction is MISSING else {"direction": direction}
                _, root, _, classes, parents = xml_parts(model(classifier("A", kind), classifier("B", kind),
                    relationships=[relationship("inheritance", **opts)]))
                gen = select(root, "Generalization")[0]
                subclass, superclass = ("B", "A") if direction == "targetToSource" else ("A", "B")
                self.assertIs(parents[gen], classes[subclass])
                self.assertEqual(gen.get("general"), classes[superclass].get(m.XID))
                self.assertFalse(select(root, "Association"))

    def test_named_inheritance_preserved_as_comment_not_name_attribute(self):
        _, root, _, _, parents = xml_parts(model(relationships=[relationship("inheritance", name="extends & specializes")]))
        gen = select(root, "Generalization")[0]
        comment = gen.find("ownedComment")
        self.assertNotIn("name", gen.attrib)
        self.assertEqual(comment.get("body"), "json.relationship.name: extends & specializes")
        self.assertEqual(comment.find("annotatedElement").get(m.XREF), gen.get(m.XID))
        self.assertIs(parents[comment], gen)

    def test_multiple_inheritance_and_long_chain(self):
        data = model(classifier("A"), classifier("B"), classifier("C"), relationships=[
            relationship("inheritance", id="r1"), relationship("inheritance", id="r2", target="C")])
        self.assertEqual(m.convert_data(data).counts["generalizations"], 2)
        classes = [classifier(f"C{i}") for i in range(1100)]
        rels = [relationship("inheritance", source=f"C{i}", target=f"C{i+1}", id=f"r{i}") for i in range(1099)]
        self.assertEqual(m.convert_data(model(*classes, relationships=rels)).counts["generalizations"], 1099)

    def test_invalid_self_mixed_and_cyclic_inheritance(self):
        bad = [model(relationships=[relationship("inheritance", target="A")]),
               model(classifier("A"), classifier("B", "interface"), relationships=[relationship("inheritance")]),
               model(relationships=[relationship("inheritance", id="r1"),
                                    relationship("inheritance", id="r2", direction="targetToSource")])]
        for data in bad:
            with self.assertRaises(m.ConversionError):
                m.convert_data(data)

    def test_directed_relationships_reject_none(self):
        for kind in ("inheritance", "realization", "dependency"):
            with self.subTest(kind=kind), self.assertRaisesRegex(m.ConversionError, "ambiguous"):
                m.convert_data(model(relationships=[relationship(kind, direction="none")]))

    def test_nonassociation_relationships_reject_real_cardinalities(self):
        for kind in ("inheritance", "realization", "dependency"):
            for field in ("source_cardinality", "target_cardinality"):
                with self.subTest(kind=kind, field=field), self.assertRaisesRegex(m.ConversionError, "not supported"):
                    m.convert_data(model(relationships=[relationship(kind, **{field: "1"})]))
                for sentinel in (None, "none"):
                    m.convert_data(model(relationships=[relationship(kind, **{field: sentinel})]))

    def test_realization_all_kind_and_direction_combinations(self):
        for akind in ("class", "interface"):
            for bkind in ("class", "interface"):
                for direction in (MISSING, "sourceToTarget", "targetToSource"):
                    opts = {} if direction is MISSING else {"direction": direction}
                    _, root, _, classes, parents = xml_parts(model(classifier("A", akind), classifier("B", bkind),
                        relationships=[relationship("realization", name="implements", **opts)]))
                    client, supplier = (classes["B"], classes["A"]) if direction == "targetToSource" else (classes["A"], classes["B"])
                    interface = client.get(m.XTYPE) == "uml:Class" and supplier.get(m.XTYPE) == "uml:Interface"
                    node = select(root, "InterfaceRealization" if interface else "Realization")[0]
                    self.assertEqual(node.get("client"), client.get(m.XID))
                    self.assertEqual(node.get("supplier"), supplier.get(m.XID))
                    self.assertEqual(node.get("name"), "implements")
                    self.assertIs(parents[node], client if interface else root[0])
                    if interface:
                        self.assertEqual(node.get("contract"), supplier.get(m.XID))
                        self.assertEqual(node.tag, "interfaceRealization")
                    else:
                        self.assertNotIn("contract", node.attrib)
                        self.assertEqual(node.tag, "packagedElement")

    def test_dependency_directions_names_and_no_association_ends(self):
        for direction in (MISSING, "sourceToTarget", "targetToSource"):
            opts = {} if direction is MISSING else {"direction": direction}
            result, root, _, classes, parents = xml_parts(model(relationships=[relationship("dependency", name="uses", **opts)]))
            node = select(root, "Dependency")[0]
            client, supplier = ("B", "A") if direction == "targetToSource" else ("A", "B")
            self.assertEqual(node.get("client"), classes[client].get(m.XID))
            self.assertEqual(node.get("supplier"), classes[supplier].get(m.XID))
            self.assertEqual(node.get("name"), "uses")
            self.assertIs(parents[node], root[0])
            self.assertEqual(result.counts["association_end_properties"], 0)

    def test_association_family_names_preserved(self):
        for kind in m.ASSOCIATIONS:
            _, root, _, _, _ = xml_parts(model(relationships=[relationship(kind, name="has <items>")]))
            self.assertEqual(select(root, "Association")[0].get("name"), "has <items>")

    def test_model_and_class_ordering_and_relationship_positions(self):
        data = model(classifier("A", attributes=[{"name": "x", "type": "String"}],
                                methods=[{"name": "f", "parameters": []}]), classifier("B"),
                     relationships=[relationship("dependency", id="r1"), relationship("inheritance", id="r2"),
                                    relationship("association", id="r3")])
        _, root, _, classes, _ = xml_parts(data)
        self.assertEqual([e.get(m.XTYPE) for e in root[0]],
                         ["uml:Class", "uml:Class", "uml:PrimitiveType", "uml:Dependency", "uml:Association"])
        self.assertEqual([e.tag for e in classes["A"]], ["generalization", "ownedAttribute", "ownedAttribute", "ownedOperation"])
        self.assertTrue(select(root, "Association")[0].get(m.XID).endswith("_association_3"))
        self.assertTrue(select(root, "Generalization")[0].get(m.XID).endswith("_inheritance_2"))

    def test_symbol_tables_keep_json_identifiers(self):
        data = model()
        spec = m.normalize_model(data)
        self.assertEqual(spec.class_ids_by_name["A"], spec.class_ids_by_json_id["cls-A"])

    def test_validator_rejects_mutated_multiplicity_unresolved_ref_and_extra_data(self):
        data = model(relationships=[relationship(source_cardinality="n")])
        spec = m.normalize_model(data)
        xml = m.serialize_model(spec)
        changes = [xml.replace(b'value="*"', b'value="9"'),
                   xml.replace(b'xmi:idref="', b'xmi:idref="missing_', 1),
                   xml.replace(b'name="A"', b'name="A" unexpected="yes"', 1),
                   xml.replace(b'value="0"', b'value="0" name="bad"', 1)]
        for changed in changes:
            self.assertNotEqual(changed, xml)
            with self.assertRaises(m.ConversionError):
                m.validate_xmi(changed, spec)

    def test_validator_rejects_duplicates_wrong_owners_names_order_and_namespaces(self):
        data = model(relationships=[relationship()])
        spec = m.normalize_model(data)
        xml = m.serialize_model(spec)
        a, b = [c.xid.encode() for c in spec.classifiers]
        changes = [xml.replace(b, a), xml.replace(b'name="A"', b'name="Z"'),
                   xml.replace(m.UML_NS.encode(), b"http://wrong-namespace"),
                   xml.replace(b'<memberEnd ', b'<ownedEnd '),
                   xml.replace(b"</xmi:XMI>", b"<extra/></xmi:XMI>")]
        for changed in changes:
            with self.assertRaises(m.ConversionError):
                m.validate_xmi(changed, spec)

    def test_validator_checks_wellformedness_encoding_and_dtd(self):
        spec = m.normalize_model(model())
        xml = m.serialize_model(spec)
        for changed in (b"garbage", xml[:-10], xml.replace(b"UTF-8", b"ASCII"),
                        xml.replace(b"<xmi:XMI", b"<!DOCTYPE x []><xmi:XMI")):
            with self.assertRaises(m.ConversionError):
                m.validate_xmi(changed, spec)

    def test_randomized_valid_models(self):
        rng = random.Random(1107)
        for case in range(35):
            count = rng.randrange(1, 9)
            classes = [classifier(f"C{i}", rng.choice(("class", "interface")),
                                  attributes=[{"name": "value", "type": rng.choice(("String", "Custom", f"C{i}"))}],
                                  methods=[{"name": "get", "parameters": [], "returnType": f"C{i}"}])
                       for i in range(count)]
            rels = []
            for r in range(rng.randrange(0, 15)):
                kind = rng.choice(("association", "aggregation", "composition", "dependency", "realization"))
                direction = rng.choice(tuple(m.DIRECTIONS)) if kind in m.ASSOCIATIONS else rng.choice(("sourceToTarget", "targetToSource"))
                rels.append(relationship(kind, source=f"C{rng.randrange(count)}", target=f"C{rng.randrange(count)}",
                                         id=f"r{r}", direction=direction))
            data = model(*classes, relationships=rels)
            first = m.convert_data(data)
            self.assertEqual(first.xml, m.convert_data(copy.deepcopy(data)).xml, case)
            self.assertEqual(first.counts["classes"] + first.counts["interfaces"], count)
            self.assertEqual(first.counts["association_end_properties"], 2 * sum(r["type"] in m.ASSOCIATIONS for r in rels))


    def test_expanded_fixture_all_relationship_families(self):
        result = m.convert_text((FIXTURES / "expanded.json").read_bytes())
        expected = {"classes": 5, "interfaces": 2, "declared_attributes": 7,
                    "association_end_properties": 6, "associations": 3,
                    "generalizations": 2, "interface_realizations": 1,
                    "realizations": 1, "dependencies": 1, "operations": 6,
                    "input_parameters": 3, "return_parameters": 3,
                    "types": 6, "comments": 1}
        for key, value in expected.items():
            self.assertEqual(result.counts[key], value, key)
        self.assertEqual(len(result.warnings), 3)


class FilesystemAndCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.source = self.base / "source"
        self.target = self.base / "target"
        self.source.mkdir()

    def write(self, relative="a.json", data=None, raw=None):
        path = self.source / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw if raw is not None else json.dumps(data or model()).encode("utf-8"))
        return path

    def batch(self, *extra):
        return run_cli("--source-dir", self.source, "--target-dir", self.target, *extra)

    def assert_no_temps(self):
        self.assertEqual(list(self.base.rglob(".json_to_xmi_*.tmp")), [])

    def test_file_mode_creates_parents_and_preserves_input(self):
        source = self.write()
        before = source.read_bytes()
        output = self.target / "nested" / "a.xmi.xml"
        code, text, errors = run_cli("--input", source, "--output", output)
        self.assertEqual(code, 0, errors)
        self.assertIn("CONVERTED", text)
        self.assertEqual(errors, "")
        self.assertTrue(output.is_file())
        self.assertEqual(source.read_bytes(), before)
        self.assert_no_temps()

    def test_file_mode_accepts_bom(self):
        source = self.write(raw=b"\xef\xbb\xbf" + json.dumps(model()).encode())
        output = self.target / "a.xmi.xml"
        self.assertEqual(run_cli("--input", source, "--output", output)[0], 0)

    def test_missing_or_directory_input_is_failure(self):
        for source in (self.source / "missing.json", self.source):
            code, _, errors = run_cli("--input", source, "--output", self.target / "a.xml")
            self.assertEqual(code, 1)
            self.assertIn("cannot read input", errors)
        self.assertFalse(self.target.exists())

    def test_invalid_model_does_not_create_output_or_target_directories(self):
        source = self.write(raw=b"{broken")
        code, _, errors = run_cli("--input", source, "--output", self.target / "new.xml")
        self.assertEqual(code, 1)
        self.assertIn("line 1", errors)
        self.assertFalse(self.target.exists())
        self.assert_no_temps()

    def test_existing_output_refused_without_overwrite(self):
        source = self.write()
        self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.write_bytes(b"ORIGINAL")
        code, _, errors = run_cli("--input", source, "--output", output)
        self.assertEqual(code, 1)
        self.assertIn("--overwrite", errors)
        self.assertEqual(output.read_bytes(), b"ORIGINAL")
        self.assert_no_temps()

    def test_explicit_overwrite_replaces_valid_output_atomically(self):
        source = self.write()
        self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.write_bytes(b"ORIGINAL")
        result = m.convert_file(source, output, overwrite=True)
        self.assertEqual(output.read_bytes(), result.xml)
        self.assert_no_temps()

    def test_invalid_model_leaves_existing_output_unchanged_even_with_overwrite(self):
        source = self.write(raw=b"{}"); self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.write_bytes(b"ORIGINAL")
        code, _, _ = run_cli("--input", source, "--output", output, "--overwrite")
        self.assertEqual(code, 1)
        self.assertEqual(output.read_bytes(), b"ORIGINAL")
        self.assert_no_temps()

    def test_write_failure_cleans_temp_and_preserves_existing_output(self):
        source = self.write(); self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.write_bytes(b"ORIGINAL")
        with mock.patch.object(m.os, "fsync", side_effect=OSError("simulated fsync failure")):
            with self.assertRaisesRegex(m.ConversionError, "simulated fsync failure"):
                m.convert_file(source, output, overwrite=True)
        self.assertEqual(output.read_bytes(), b"ORIGINAL")
        self.assert_no_temps()

    def test_atomic_replace_failure_preserves_existing_output(self):
        source = self.write(); self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.write_bytes(b"ORIGINAL")
        with mock.patch.object(m.os, "replace", side_effect=OSError("simulated commit failure")):
            with self.assertRaisesRegex(m.ConversionError, "simulated commit failure"):
                m.convert_file(source, output, overwrite=True)
        self.assertEqual(output.read_bytes(), b"ORIGINAL")
        self.assert_no_temps()

    def test_no_overwrite_enforced_at_commit_with_competing_writer(self):
        source = self.write()
        output = self.target / "a.xmi.xml"
        original_link = os.link
        def race(src, dst, **kwargs):
            if "dst_dir_fd" in kwargs:
                fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666, dir_fd=kwargs["dst_dir_fd"])
                with os.fdopen(fd, "wb") as handle:
                    handle.write(b"COMPETING WRITER")
            else:
                Path(dst).write_bytes(b"COMPETING WRITER")
            return original_link(src, dst, **kwargs)
        with mock.patch.object(m.os, "link", side_effect=race):
            with self.assertRaises(m.ConversionError):
                m.convert_file(source, output)
        self.assertEqual(output.read_bytes(), b"COMPETING WRITER")
        self.assert_no_temps()

    def test_hardlink_commit_unsupported_fails_safely(self):
        source = self.write()
        output = self.target / "a.xmi.xml"
        with mock.patch.object(m.os, "link", side_effect=OSError("hard links unsupported")):
            with self.assertRaisesRegex(m.ConversionError, "hard links unsupported"):
                m.convert_file(source, output)
        self.assertFalse(output.exists())
        self.assert_no_temps()

    def test_input_alias_refused_even_with_overwrite(self):
        source = self.write()
        before = source.read_bytes()
        for overwrite in (False, True):
            with self.assertRaisesRegex(m.ConversionError, "aliases an input"):
                m.convert_file(source, source, overwrite=overwrite)
        self.assertEqual(source.read_bytes(), before)

    def test_input_hardlink_alias_refused(self):
        source = self.write(); self.target.mkdir()
        output = self.target / "a.xmi.xml"
        os.link(source, output)
        before = source.read_bytes()
        with self.assertRaisesRegex(m.ConversionError, "hard-link alias"):
            m.convert_file(source, output, overwrite=True)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(output.read_bytes(), before)

    def test_protected_other_input_alias_refused_in_batch(self):
        self.write("a.json"); other = self.write("b.json")
        self.target.mkdir()
        os.link(other, self.target / "a.xmi.xml")
        before = other.read_bytes()
        code, text, errors = self.batch("--overwrite")
        self.assertEqual(code, 1)
        self.assertIn("hard-link alias", errors)
        self.assertEqual(other.read_bytes(), before)
        self.assertIn("converted=1 failed=1", text)
        self.assertTrue((self.target / "b.xmi.xml").exists())

    def test_symlinked_final_output_and_broken_symlink_refused(self):
        source = self.write(); self.target.mkdir()
        external = self.base / "external.xml"
        external.write_bytes(b"EXTERNAL")
        output = self.target / "a.xmi.xml"
        for target in (external, self.base / "missing.xml"):
            output.symlink_to(target)
            with self.assertRaises(m.ConversionError):
                m.convert_file(source, output, overwrite=True)
            self.assertTrue(output.is_symlink())
            output.unlink()
        self.assertEqual(external.read_bytes(), b"EXTERNAL")
        self.assertFalse((self.base / "missing.xml").exists())

    def test_symlinked_target_root_refused(self):
        source = self.write()
        external = self.base / "external"
        external.mkdir()
        self.target.symlink_to(external, target_is_directory=True)
        code, _, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("symlink", errors)
        with self.assertRaises(m.ConversionError):
            m.convert_file(source, self.target / "a.xml")
        self.assertEqual(list(external.iterdir()), [])

    def test_symlinked_output_subdirectory_refused(self):
        self.write("sub/a.json")
        self.target.mkdir()
        external = self.base / "external"
        external.mkdir()
        (self.target / "sub").symlink_to(external, target_is_directory=True)
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 1, errors)
        self.assertIn("failed=1", text)
        self.assertEqual(list(external.iterdir()), [])
        self.assert_no_temps()

    def test_output_cannot_escape_explicit_target_root(self):
        source = self.write()
        output = self.base / "escaped.xml"
        with self.assertRaisesRegex(m.ConversionError, "escapes target root"):
            m.convert_file(source, output, target_root=self.target)
        self.assertFalse(output.exists())

    def test_output_directory_or_root_file_is_failure(self):
        source = self.write()
        self.target.mkdir()
        output = self.target / "a.xmi.xml"
        output.mkdir()
        self.assertEqual(run_cli("--input", source, "--output", output, "--overwrite")[0], 1)
        file_root = self.base / "file-root"
        file_root.write_text("x", encoding="utf-8")
        self.assertEqual(run_cli("--source-dir", self.source, "--target-dir", file_root)[0], 1)

    def test_flat_directory_case_insensitive_suffix_and_final_suffix_replacement(self):
        self.write("z.JSON")
        self.write("a.model.json")
        self.write("ignore.txt")
        self.write("nested/no.json")
        code, text, errors = self.batch()
        self.assertEqual(code, 0, errors)
        self.assertEqual({p.name for p in self.target.iterdir()}, {"z.xmi.xml", "a.model.xmi.xml"})
        self.assertIn("discovered=2 converted=2 failed=0", text)
        self.assertLess(text.index("a.model.json"), text.index("z.JSON"))

    def test_recursive_directory_preserves_duplicate_basenames(self):
        self.write("a/model.json")
        self.write("b/model.json")
        self.write("z/deeper/more.JSON")
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 0, errors)
        self.assertTrue((self.target / "a/model.xmi.xml").is_file())
        self.assertTrue((self.target / "b/model.xmi.xml").is_file())
        self.assertTrue((self.target / "z/deeper/more.xmi.xml").is_file())
        self.assertIn("discovered=3 converted=3", text)
        self.assertEqual((self.target / "a/model.xmi.xml").read_bytes(), (self.target / "b/model.xmi.xml").read_bytes())

    def test_recursive_target_subtree_is_excluded(self):
        self.write("a.json")
        self.target = self.source / "generated"
        self.target.mkdir()
        (self.target / "must-not-read.json").write_bytes(b"invalid JSON")
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 0, errors)
        self.assertIn("discovered=1 converted=1", text)
        self.assertEqual((self.target / "must-not-read.json").read_bytes(), b"invalid JSON")
        self.assertFalse((self.target / "must-not-read.xmi.xml").exists())

    def test_source_and_target_equal_discovers_json_normally(self):
        self.write("a.json")
        self.write("sub/b.json")
        self.target = self.source
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 0, errors)
        self.assertIn("discovered=2 converted=2", text)
        self.assertTrue((self.source / "a.xmi.xml").is_file())
        self.assertTrue((self.source / "sub/b.xmi.xml").is_file())
        code, text, _ = self.batch("--recursive", "--overwrite")
        self.assertEqual(code, 0)
        self.assertIn("discovered=2 converted=2", text)

    def test_symlinked_json_file_skipped_and_directory_not_traversed(self):
        source = self.write("a.json")
        (self.source / "linked.json").symlink_to(source)
        external = self.base / "external"
        external.mkdir()
        (external / "bad.json").write_bytes(b"bad")
        (self.source / "linked-dir").symlink_to(external, target_is_directory=True)
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 0, errors)
        self.assertIn("discovered=2 converted=1 failed=0 skipped=1 unprocessed=0", text)
        self.assertIn("symlinked directory", errors)
        self.assertIn("SKIPPED", errors)
        self.assertFalse((self.target / "linked.xmi.xml").exists())
        self.assertFalse((self.target / "linked-dir").exists())

    def test_symlink_source_root_not_traversed(self):
        self.write()
        link = self.base / "source-link"
        link.symlink_to(self.source, target_is_directory=True)
        code, _, errors = run_cli("--source-dir", link, "--target-dir", self.target, "--recursive")
        self.assertEqual(code, 1)
        self.assertIn("non-symlink directory", errors)

    def test_only_symlinked_files_is_no_eligible_inputs_error(self):
        external = self.base / "external.json"
        external.write_text(json.dumps(model()), encoding="utf-8")
        (self.source / "alias.json").symlink_to(external)
        code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("discovered=1 converted=0 failed=0 skipped=1", text)
        self.assertIn("no eligible JSON", errors)

    def test_empty_directory_is_error(self):
        self.write("ignore.txt")
        code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("no eligible JSON", errors)
        self.assertIn("discovered=0 converted=0", text)
        self.assertFalse(self.target.exists())

    def test_missing_source_directory_is_error(self):
        code, _, errors = run_cli("--source-dir", self.base / "missing", "--target-dir", self.target)
        self.assertEqual(code, 1)
        self.assertIn("discovery failed", errors)

    def test_discovery_failure_is_not_silent(self):
        with mock.patch.object(m.os, "walk", side_effect=PermissionError("blocked directory")):
            code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("blocked directory", errors)
        self.assertIn("discovery error", text)

    def test_batch_continues_after_individual_failure(self):
        self.write("a.json", raw=b"bad")
        self.write("b.json")
        code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("discovered=2 converted=1 failed=1 skipped=0 unprocessed=0", text)
        self.assertIn("a.json", errors)
        self.assertFalse((self.target / "a.xmi.xml").exists())
        self.assertTrue((self.target / "b.xmi.xml").exists())

    def test_fail_fast_reports_unprocessed_and_respects_sorted_snapshot(self):
        self.write("z.json")
        self.write("a.json", raw=b"bad")
        self.write("m.json")
        code, text, errors = self.batch("--fail-fast")
        self.assertEqual(code, 1, errors)
        self.assertIn("discovered=3 converted=0 failed=1 skipped=0 unprocessed=2", text)
        self.assertFalse(self.target.exists())

    def test_existing_batch_output_is_failed_not_skipped(self):
        self.write()
        self.target.mkdir()
        (self.target / "a.xmi.xml").write_bytes(b"ORIGINAL")
        code, text, _ = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("converted=0 failed=1 skipped=0", text)
        self.assertEqual((self.target / "a.xmi.xml").read_bytes(), b"ORIGINAL")

    def test_casefold_output_collisions_no_arbitrary_winner(self):
        upper = self.write("A.json")
        lower = self.write("a.JSON")
        if upper.samefile(lower):
            self.skipTest("filesystem cannot create distinct case-fold-colliding names")
        self.write("safe.json")
        code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("output-path collision", errors)
        self.assertIn("converted=1 failed=2", text)
        self.assertFalse((self.target / "A.xmi.xml").exists())
        self.assertFalse((self.target / "a.xmi.xml").exists())
        self.assertTrue((self.target / "safe.xmi.xml").is_file())

    def test_same_base_different_suffix_case_collides(self):
        first = self.write("a.json")
        second = self.write("a.JSON")
        if first.samefile(second):
            self.skipTest("filesystem cannot create distinct suffix-case variants")
        code, text, _ = self.batch("--fail-fast")
        self.assertEqual(code, 1)
        self.assertIn("converted=0 failed=1 skipped=0 unprocessed=1", text)
        self.assertFalse(self.target.exists())

    def test_file_directory_output_prefix_collision(self):
        self.write("a.json")
        self.write("a.xmi.xml/child.json")
        code, text, errors = self.batch("--recursive")
        self.assertEqual(code, 1)
        self.assertIn("output-path collision", errors)
        self.assertIn("converted=0 failed=2", text)
        self.assertFalse(self.target.exists())

    def test_json_file_becomes_symlink_after_discovery(self):
        source = self.write()
        external = self.base / "external.json"
        external.write_text(json.dumps(model()), encoding="utf-8")
        original_discover = m.discover_files
        def discover_then_change(*args, **kwargs):
            result = original_discover(*args, **kwargs)
            source.unlink()
            source.symlink_to(external)
            return result
        with mock.patch.object(m, "discover_files", side_effect=discover_then_change):
            code, text, errors = self.batch()
        self.assertEqual(code, 1)
        self.assertIn("became a symlink", errors)
        self.assertIn("failed=1", text)

    def test_cli_usage_errors_exit_two(self):
        invalid = [[], ["--input", "a.json"], ["--output", "out.xml"],
                   ["--source-dir", "s"], ["--target-dir", "t"],
                   ["--input", "a", "--output", "b", "--source-dir", "s", "--target-dir", "t"],
                   ["--input", "a", "--output", "b", "--recursive"],
                   ["--input", "a", "--output", "b", "--fail-fast"],
                   ["--input", "a", "--output", "b", "--many-lower-bound", "-1"],
                   ["--input", "a", "--output", "b", "--many-lower-bound", "1.5"],
                   ["--input", "a", "--output", "b", "--unknown-type", "guess"],
                   ["--input", "a", "--output", "b", "--stereotype-policy", "apply"],
                   ["--input", "a", "--output", "b", "--whole-end", "both"]]
        for args in invalid:
            with self.subTest(args=args):
                code, _, errors = run_cli(*args)
                self.assertEqual(code, 2)
                self.assertIn("error:", errors)

    def test_help_is_available(self):
        code, text, errors = run_cli("--help")
        self.assertEqual(code, 0)
        self.assertEqual(errors, "")
        for flag in ("--input", "--source-dir", "--recursive", "--overwrite", "--whole-end", "--unknown-type"):
            self.assertIn(flag, text)

    def test_verbose_includes_traceback(self):
        source = self.write(raw=b"bad")
        code, _, errors = run_cli("--input", source, "--output", self.target / "a.xml", "--verbose")
        self.assertEqual(code, 1)
        self.assertIn("Traceback", errors)
        code, _, errors = run_cli("--input", source, "--output", self.target / "a.xml")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", errors)

    def test_cli_policies_warnings_and_strict_errors(self):
        data = model(classifier(stereotype="entity", attributes=[{"name": "a", "type": "Custom"}]))
        source = self.write(data=data)
        output = self.target / "a.xml"
        code, _, errors = run_cli("--input", source, "--output", output)
        self.assertEqual(code, 0)
        self.assertIn("WARNING", errors)
        self.assertIn("not applied", errors)
        self.assertIn("DataType", errors)
        for flag in ("--unknown-type", "--stereotype-policy"):
            output.unlink(missing_ok=True)
            code, _, _ = run_cli("--input", source, "--output", output, flag, "error")
            self.assertEqual(code, 1)
            self.assertFalse(output.exists())

    def test_cli_whole_end_and_many_lower_bound(self):
        data = model(relationships=[relationship("composition", source_cardinality="n", target_cardinality="1")])
        source = self.write(data=data)
        output = self.target / "a.xml"
        code, _, errors = run_cli("--input", source, "--output", output,
                                 "--whole-end", "target", "--many-lower-bound", "2")
        self.assertEqual(code, 0, errors)
        root = ET.parse(output).getroot()
        composite = [p for p in select(root, "Property") if p.get("aggregation") == "composite"][0]
        self.assertEqual(composite.find("lowerValue").get("value"), "2")

    def test_real_subprocess_invocation_exit_codes_and_hashseed_determinism(self):
        source = self.write(data=model(classifier(attributes=[{"name": "a", "type": "String"}])))
        outputs = []
        for seed in ("1", "987654"):
            output = self.target / f"seed-{seed}.xml"
            proc = subprocess.run([sys.executable, str(HERE / "json_to_xmi.py"), "--input", str(source), "--output", str(output)],
                                  capture_output=True, text=True, env={**os.environ, "PYTHONHASHSEED": seed}, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            outputs.append(output.read_bytes())
        self.assertEqual(outputs[0], outputs[1])
        proc = subprocess.run([sys.executable, str(HERE / "json_to_xmi.py")], capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 2)
        proc = subprocess.run([sys.executable, str(HERE / "json_to_xmi.py"), "--input", str(source), "--output", str(output)],
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 1)

    def test_import_has_no_execution_or_console_side_effects(self):
        proc = subprocess.run([sys.executable, "-c", "import json_to_xmi"], cwd=HERE,
                              capture_output=True, text=True, timeout=20)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "")
        self.assertEqual(proc.stderr, "")


if __name__ == "__main__":
    unittest.main()
