```
You are a senior Python engineer and UML/XMI serialization specialist.

TASK

Generate a complete, runnable Python script named json_to_xmi.py that converts JSON descriptions of UML class diagrams into UTF-8 XMI XML files suitable for evaluation and import into Cameo/MagicDraw.

The primary deliverable is the reusable Python converter, not merely a converted example, pseudocode, or an implementation plan. Support both single-file conversion and source-directory-to-target-directory conversion. Implement the entire input contract and mapping policies below.

1. INPUTS, AUTHORITY, AND SCOPE

Read the supplied 1.json and 1.xmi.xml before implementing the converter. The JSON supplies model content; the Cameo export supplies examples of XML serialization structure. They are not identical models. Preserve JSON names exactly, including Customer, Order Line, and Customer.ratings; do not copy the reference's spelling differences or model name.

The expanded input contract below supersedes the earlier prompt's restrictions to classes, untyped attributes, empty methods, associations, and inheritance. The implementation must also support interfaces, typed attributes, operations, parameters, realization, aggregation, composition, dependency, and the stated stereotype-preservation policy.

Policies introduced here are explicit conversion conventions, not information inferred from missing JSON fields or features demonstrated by the example export. Do not copy the export's identifiers, author details, timestamps, or exporter identity.

Produce the UML semantic model underlying a class diagram. Saved Cameo diagram views, layout, coordinates, and presentation elements are outside scope. Do not claim successful Cameo import unless an actual import test was performed.

The finished script must run independently of the example files and without network access, a Cameo installation, or an LLM/API call.

2. REQUIRED DELIVERABLES

Provide:
- json_to_xmi.py: the complete executable converter.
- test_json_to_xmi.py: automated tests using unittest, plus necessary fixtures.
- README.md: installation, commands, schema interpretation, mapping policies, diagnostics, limitations, and testing instructions.
- 1.generated.xmi.xml: conversion of the supplied example when execution is available, without overwriting 1.xmi.xml.

Use Python 3.11 or later and the standard library only. Use argparse, pathlib, json, an XML library such as xml.etree.ElementTree, and appropriate standard-library utilities. No third-party packages should be needed.

3. COMMAND-LINE INTERFACE

Implement these invocations:

Single file:
python3 json_to_xmi.py --input 1.json --output 1.generated.xmi.xml

Directory, immediate children only:
python3 json_to_xmi.py --source-dir ./json_models --target-dir ./xmi_models

Directory, recursive:
python3 json_to_xmi.py --source-dir ./json_models --target-dir ./xmi_models --recursive

Additional options:
--overwrite                  Explicitly allow replacing existing outputs.
--fail-fast                  Stop a directory run after its first file failure.
--verbose                    Include detailed diagnostics and stack traces.
--unknown-type datatype|error Default: datatype.
--stereotype-policy comment|error
                             Default: comment.
--whole-end source|target     Default: source; applies to aggregation/composition.
--many-lower-bound N          Nonnegative integer; default: 0, for token "n".

Require exactly one mode. --input requires --output; --source-dir requires --target-dir. Reject mixed modes, incomplete pairs, and directory-only options in file mode. Provide useful --help text.

Directory behavior:
- Discover files whose suffix is .json, case-insensitively. Do not recurse unless requested. Process a fixed, sorted list of relative paths.
- Generate one independent XMI file per JSON file, never a merged model.
- Replace only the final JSON suffix with .xmi.xml. For example, a.model.json becomes a.model.xmi.xml.
- In recursive mode, preserve relative subdirectories. Source a/model.json and b/model.json must produce different target paths.
- Exclude the target subtree when it lies inside the source. When source and target are equal, still discover source JSON files normally; outputs are not JSON inputs.
- Do not traverse directory symlinks. Skip discovered symlinked JSON files with a diagnostic. Reject symlinked output destinations and output paths escaping the intended target root.
- Preflight output collisions, including case-folded relative-path collisions for portability. Do not arbitrarily select a winner.
- Continue after individual failures by default. Report each outcome and a final summary of discovered, converted, failed, skipped, and unprocessed files as applicable. Define these categories clearly and do not count failed files as converted.
- Report an empty input directory explicitly; treat a run with no eligible JSON files as an error.

Use exit code 0 only when all eligible files succeed; 1 for conversion, I/O, validation, output-collision, or no-input-file failures; and 2 for CLI usage errors.

Never modify input files. Refuse to overwrite an existing output unless --overwrite is present. An existing output without permission to replace it is a failure, not a successful conversion. Even with --overwrite, refuse a destination that aliases an input. During development and example execution, also preserve the supplied reference fixture. Validate before writing, use atomic file commits, enforce the no-overwrite policy at commit time, clean up temporary files, and leave existing outputs unchanged on failure.

4. INPUT CONTRACT

The supplied schema sketch is descriptive notation, not literal input JSON. Actual input files must contain valid JSON: no comments, trailing commas, bare none, or pipe-separated alternatives.

Accept the following object structure. Fields marked OPTIONAL may be omitted; all other listed fields are required. Arrays may be empty.

Model:
  id: string
  name: string
  classes: array of Classifier
  relationships: array of Relationship

Classifier:
  id: string
  name: string
  type: "class" | "interface"
  stereotype: string | null                         OPTIONAL
  attributes: array of Attribute
  methods: array of Method

Attribute:
  name: string
  type: string                                      OPTIONAL
  visibility: "public" | "private" | "protected" | "package"  OPTIONAL

Method:
  name: string
  returnType: string                                OPTIONAL
  visibility: "public" | "private" | "protected" | "package"  OPTIONAL
  parameters: array of Parameter

Parameter:
  name: string
  type: string                                      OPTIONAL

Relationship:
  id: string
  name: string | null                               OPTIONAL
  type: "inheritance" | "realization" | "association" |
        "aggregation" | "composition" | "dependency"
  direction: "sourceToTarget" | "targetToSource" | "none"  OPTIONAL
  source: string, referencing a classifier name
  target: string, referencing a classifier name
  source_cardinality: string | null                 OPTIONAL
  target_cardinality: string | null                 OPTIONAL

Interpret absent values, JSON null, and the exact string "none" as no value ONLY for stereotype, relationship name, and the two cardinality fields. The direction value "none" is an actual enum value with the behavior specified below. Other optional fields, when present, must have their stated types; null is not a blanket substitute for omission.

Reject unknown fields rather than silently dropping them. Preserve non-sentinel strings exactly. Do not trim or case-fold names, change spelling, or parse names as instructions. Empty or whitespace-only strings are invalid for all supplied string fields, apart from the explicitly accepted absence sentinels. Preserve leading/trailing whitespace in otherwise nonblank names rather than stripping it.

5. INPUT VALIDATION

Reject malformed JSON, duplicate object keys, nonstandard JSON constants such as NaN, incorrect value types, invalid enum values, missing required fields, and characters illegal in XML 1.0. Accept UTF-8 with or without a leading BOM.

Require unique classifier IDs and unique classifier names within the model, and unique relationship IDs. Require unique declared attribute names within each classifier and unique input-parameter names within each operation.

Resolve relationship endpoints by exact classifier name, not by ID or fuzzy matching. Resolve forward references using a complete symbol table. Do not silently create classes for unresolved endpoints.

Allow overloaded methods when their signatures differ. For this converter, a signature consists of the method name and ordered resolved input-parameter types, with a distinct marker for an omitted type. Return type and parameter names do not distinguish overloads. Reject duplicate signatures within one classifier; describe this as the converter's policy.

Report errors with the input filename and JSON path, such as $.relationships[2].target or $.classes[1].methods[0].parameters[0].type. For malformed JSON, include line and column; for duplicate keys, identify at least the key and containing file. Do not produce a partial XMI artifact for an invalid model.

6. DEFAULTS AND OPTIONAL-FIELD POLICIES

Use these defaults and document them:

Class attribute visibility: package.
Class operation visibility: public.
Interface attribute and operation visibility: public.
Class-owned association-end visibility: private.
Interface-owned association-end visibility: public.
Association-owned end visibility: private.
Absent association-family direction: none.
Absent inheritance/realization/dependency direction: sourceToTarget.
Absent/null/"none" association-end cardinality: 1..1.
"n" cardinality: --many-lower-bound through *, default 0..*.
Whole endpoint for aggregation/composition: --whole-end, default source.
Unknown explicit type: --unknown-type, default local opaque DataType.
Nonempty stereotype string: --stereotype-policy, default annotation comment.

Require public visibility for interface-owned declared features. Reject an explicit private, protected, or package visibility on such a feature; do not silently change it. Do not copy special visibility settings from the reference export.

7. XMI DOCUMENT AND IDENTIFIERS

Write an XML declaration specifying UTF-8 and an xmi:XMI root with:
xmlns:xmi="http://www.omg.org/spec/XMI/20131001"
xmlns:uml="http://www.omg.org/spec/UML/20131001"
xmlns:StandardProfile="http://www.omg.org/spec/UML/20131001/StandardProfile"

Declare prefixes used in QName-valued xmi:type attributes even when no element tag otherwise forces the declaration. Avoid duplicate namespace declarations.

Create exactly one uml:Model with xmi:type="uml:Model", a unique xmi:id, and the JSON model name. All generated references must be local to that document; do not require external type libraries or profile files.

Place classifiers directly in the model in JSON order; place generated type declarations next in deterministic order; then place model-level relationships in their relative JSON order. Nested generalizations and interface realizations remain inside their owning classifiers. Keep declared features and generated relationship properties in stable, documented order.

Use the reference's element forms where applicable: packagedElement, ownedAttribute, generalization, memberEnd, lowerValue, and upperValue. Extend with standard UML containment elements such as ownedOperation, ownedParameter, interfaceRealization, ownedEnd, and ownedComment as needed.

Assign deterministic, XML-safe, document-unique IDs. Use a model-specific prefix derived from a stable digest of canonical JSON, followed by unambiguous kind-and-position suffixes. Canonicalization must preserve array order and make object-key ordering irrelevant. IDs and output bytes must not depend on filesystem paths, timestamps, random values, or Python's randomized hash().

Keep mappings from original JSON IDs/names to generated IDs. Assign IDs to every defined UML object, including parameters, comments, and multiplicity values. Reference-only elements use xmi:idref and do not define duplicate objects. Relationship positions refer to the complete relationships array.

Do not add vendor extensions, arbitrary XML attributes, fake diagram elements, copied exporter documentation, or actual stereotype applications under this contract. The StandardProfile namespace declaration alone does not apply a profile.

8. TYPE RESOLUTION

Resolve explicitly supplied attribute, parameter, and non-void return types as follows:

1. An exact classifier-name match refers to that model Class or Interface, including forward references.
2. Otherwise, exact names String, Boolean, Integer, Real, and UnlimitedNatural create/reuse local uml:PrimitiveType definitions.
3. Otherwise, --unknown-type datatype creates/reuses an opaque local uml:DataType with the exact supplied name and issues a diagnostic. --unknown-type error rejects the unresolved type.

These local primitives are self-contained definitions, not references to the canonical OMG primitive-type library. Create each distinct type definition once and only when used. Do not introduce undocumented aliases, silently normalize type spellings, or infer types from attribute names.

Treat generic, collection, qualified, or array-like type strings as opaque names unless they match a declared classifier. Do not infer packages, generic bindings, association ends, or multiplicities from them.

Omit the UML type reference when the JSON type is absent. The exact returnType token "void" is reserved to mean no return parameter; it is not a generated Void datatype. This special rule applies only to returnType.

9. CLASSIFIERS, ATTRIBUTES, AND OPERATIONS

Map type="class" to packagedElement with xmi:type="uml:Class" and type="interface" to xmi:type="uml:Interface". Preserve names and do not infer abstractness, static features, constructors, or accessors.

Map each declared attribute to an ownedAttribute with xmi:type="uml:Property", its own ID, exact name, effective visibility, and a resolved type reference when provided. Preserve only locally declared attributes; do not duplicate inherited features. A subclass may explicitly declare an attribute with the same name as an ancestor's attribute.

Map each methods entry to ownedOperation with xmi:type="uml:Operation", its own ID, exact name, and effective visibility. The JSON methods array supplies operation signatures, not executable UML method behaviors; do not invent Activity or OpaqueBehavior objects.

For each parameters entry, create an ownedParameter with xmi:type="uml:Parameter", its own ID, exact name, direction="in", and a resolved type when present. Preserve parameter order.

For a supplied returnType other than "void", append exactly one unnamed ownedParameter with direction="return" and the resolved type. For absent returnType or "void", emit no return parameter. Do not encode returnType as an invented XML attribute on Operation or emit derived operation-type attributes as a substitute for the return parameter.

10. RELATIONSHIP DIRECTION AND NAMES

For inheritance, realization, and dependency, define directed endpoints A and B:
- sourceToTarget: A = source, B = target.
- targetToSource: A = target, B = source.
- Missing direction: use sourceToTarget.
- Explicit direction="none": reject as ambiguous for these directed relationships.

For association, aggregation, and composition, direction controls navigability only. Do not swap the original source/target identities or their cardinalities when direction changes.

Preserve nonempty relationship names on Association, Dependency, Realization, or InterfaceRealization objects. Generalization is not a NamedElement: preserve a supplied inheritance name as an owned UML Comment attached to that Generalization, with body beginning "json.relationship.name: " followed by the exact name and an annotatedElement reference to that Generalization. Do not add an unsupported name attribute to Generalization. Document this representation.

11. ASSOCIATION ENDS AND NAVIGABILITY

Association, aggregation, and composition each produce one uml:Association and exactly two distinct uml:Property ends.

For original source S and target T:
- E_source is typed by S and uses source_cardinality.
- E_target is typed by T and uses target_cardinality.

The end's type and cardinality stay paired, regardless of which element owns the property. In particular, a property owned by S and typed by T uses target_cardinality, NOT source_cardinality.

Implement this ownership table:

Direction             E_source owner        E_target owner
none / omitted        T                     S
sourceToTarget        Association           S
targetToSource        T                     Association

A classifier-owned end is an ownedAttribute of the opposite endpoint classifier and is navigable. An association-owned end is an ownedEnd and, under this mapping, is non-navigable: do not include it in navigableOwnedEnd. Do not emit nonstandard isNavigable or navigability XML attributes.

The choice that "none" means bidirectional navigation is an explicit compatibility policy matching the example's two classifier-owned ends, not a universal interpretation of a diagram without arrows.

Give both ends unique IDs, appropriate visibility, type references, and association references back to their Association. Do not invent role names. Append generated classifier-owned properties after declared attributes. Serialize each property definition exactly once, never both as ownedAttribute and ownedEnd.

Each Association has exactly two memberEnd child references, first E_target and then E_source, using xmi:idref. Do not confuse references with property definitions.

Preserve separate relationship records even when they connect the same classifiers. Self-associations still require two distinct end objects. Interface-owned association properties must be public.

12. MULTIPLICITIES

For association-family relationships, normalize cardinalities as follows:

Absent / null / "none" -> 1..1
"n"                    -> --many-lower-bound .. *
"*"                    -> 0..*
"k"                    -> k..k, for a nonnegative integer k
"a..b"                 -> a..b, for nonnegative integers a and b
"a..*"                 -> a..*, for a nonnegative integer a

Thus "1", "0..1", "0..*", and "1..*" are supported. Pattern letters above are not literal accepted input tokens. Reject negative values, malformed strings, non-string numeric values, and finite upper bounds below the lower bound. Do not guess missing bounds in malformed ranges.

Write both bounds explicitly on every association end:
<lowerValue xmi:type="uml:LiteralInteger" xmi:id="UNIQUE_LOWER_ID" value="LOWER"/>
<upperValue xmi:type="uml:LiteralUnlimitedNatural" xmi:id="UNIQUE_UPPER_ID" value="UPPER"/>

Use value="*" for unlimited upper bounds, never "n". These explicit integer lower bounds intentionally normalize the example export's different lower-value encoding.

Inheritance, realization, and dependency do not use association-end cardinalities. Allow their cardinality fields only when absent/null/"none"; reject substantive values instead of dropping them.

13. AGGREGATION AND COMPOSITION

The schema has no whole/part field. Use --whole-end source by default: source is whole, target is part. --whole-end target reverses that convention for the entire invocation. This option is independent of navigability direction. Explain that a mixed-convention dataset must be normalized before conversion.

Represent these relationships as uml:Association, not fictitious uml:Aggregation or uml:Composition metaclasses.

On the PART-TYPED property, set aggregation="shared" for aggregation and aggregation="composite" for composition. On the other property set aggregation="none". Ordinary association ends also use aggregation="none". Do not set non-none aggregation on both ends.

Example: whole Order contains part Order Line. The property typed by Order Line carries aggregation="composite", even though the diagram's diamond is displayed beside Order. When navigable from Order, this property is owned by Order.

For composition, require the upper multiplicity of the WHOLE-TYPED end to be at most 1. Reject a whole-end upper bound of * or a finite value greater than 1; do not silently repair it. Do not incorrectly impose this restriction on the part-typed property's upper bound.

Do not reject recursive composition solely because the classifier-level graph has a cycle: classifier relationships alone do not establish an invalid instance-level containment cycle.

14. INHERITANCE, REALIZATION, AND DEPENDENCY

Inheritance:
A is the specific classifier; B is the general classifier. Create a generalization child inside A with xmi:type="uml:Generalization", its own ID, and general equal to B's ID. Support class-to-class and interface-to-interface inheritance. Reject mixed class/interface inheritance, self-generalization, and directed inheritance cycles. Do not silently reinterpret inheritance as realization. Preserve valid multiple inheritance.

Realization:
A is the realizing client; B is the supplier/specification. When A is a Class and B is an Interface, create interfaceRealization inside A with xmi:type="uml:InterfaceRealization", its own ID, contract=B_ID, client=A_ID, and supplier=B_ID. Ownership supplies the implementing classifier.

For other classifier-kind combinations, create a model-level packagedElement with xmi:type="uml:Realization", client=A_ID, and supplier=B_ID. Do not force an Interface to own an InterfaceRealization or silently change the requested relationship kind.

Dependency:
Create a model-level packagedElement with xmi:type="uml:Dependency", its own ID, client=A_ID, and supplier=B_ID. Preserve its optional name. Do not create association properties or multiplicity objects for it.

15. STEREOTYPE PRESERVATION

A free-text stereotype name does not identify a profile, namespace, stereotype definition, or applicable base metaclass. Do not pretend that adding stereotype="..." or a made-up XML namespace applies a real UML stereotype.

Implement --stereotype-policy comment as the default. For each nonempty, non-sentinel stereotype value, create a UML ownedComment inside its classifier with a unique ID, body beginning "json.stereotype: " followed by the exact supplied string, and an annotatedElement child referencing the classifier. Emit a warning that the stereotype label was preserved as an annotation, not applied as a UML stereotype.

With --stereotype-policy error, reject every substantive stereotype value and explain that real application requires profile-specific information not included in this schema. Missing/null/"none" values create no comment and no error.

Do not automatically interpret words such as interface, entity, or block as metaclasses or predefined profile applications. Actual profile-aware stereotype application is outside this implementation contract.

16. IMPLEMENTATION STRUCTURE AND OUTPUT VALIDATION

Use readable, typed functions, docstrings, and focused helpers. Separate CLI parsing, discovery, strict JSON loading, validation/normalization, symbol-table and type construction, relationship mapping, XML serialization, output validation, and atomic writing. Expose an importable conversion API and protect CLI execution with if __name__ == "__main__".

Keep model state local to each conversion; do not leak type registries or IDs across files. Process directory inputs one at a time rather than retaining all model trees. Do not use eval, exec, shell commands derived from input, or manual string concatenation to construct XML.

Before committing an output, reparse the generated XML and verify:
- Correct root/model structure, namespaces, encoding, and preservation of strings after XML decoding.
- Unique xmi:id values and resolution of all local references to appropriate element kinds, including type, association, memberEnd, general, contract, client, supplier, and annotatedElement references. Do not mistake xmi:type QNames for model-object references.
- One classifier per JSON classifier, one declared property per attribute, one operation per method, correct input/return parameter counts, and effective visibility.
- One UML relationship per JSON relationship under its specified mapping.
- Exactly two distinct, reciprocally linked member ends per Association, with correct types, owners, navigation, multiplicities, and aggregation values.
- Correct ownership and direction of generalizations and interface realizations, and correct dependency/realization clients and suppliers.
- Preserved relationship names and stereotype labels according to their explicit representations.
- No unexplained extra elements, unresolved references, duplicate definitions, placeholder IDs, truncated content, or silently omitted supported data.

These are structural and mapping checks, not proof of full UML metamodel conformance or successful Cameo import. State that distinction in the README and execution summary. Provide manual Cameo import-and-inspection steps without inventing version-specific menu paths.

17. AUTOMATED TESTS AND REGRESSION FIXTURES

Provide executable unittest tests, not just a testing checklist. Cover successful and failing cases for every supported classifier and relationship kind, every direction policy, optional-field defaults, and CLI mode.

Include tests for typed/untyped attributes, typed/untyped parameters, forward references, overloaded operations, return parameters, void, interface visibility, generated primitive/DataType reuse, unknown-type errors, and both stereotype policies.

Exercise association-end ownership and multiplicities independently, reversed navigability, self-associations, aggregation/composition whole-end overrides, incorrect composite whole multiplicity, inheritance cycles, mixed-kind inheritance errors, class-to-interface realization, generic realization, dependencies, named inheritance comments, and prohibited cardinalities on non-associations.

Test invalid/duplicate JSON keys, missing fields, wrong value types, unknown fields, unresolved endpoints, XML escaping, non-ASCII names, XML-illegal characters, duplicate IDs/names/signatures, and deterministic byte-for-byte output across repeated runs and different paths.

Use temporary directories for tests of file mode, flat/recursive directory conversion, repeated basenames in different subdirectories, output naming/collisions, existing-output protection, explicit overwrite, failed conversions preserving existing files, target-subtree exclusion, batch continuation, fail-fast behavior, empty directories, and exit codes. Tests must not depend on Cameo, network access, or files outside their documented fixtures.

For the supplied 1.json with default policies, verify:
Model: Unnamed System.
Classes: Order, Customer, Order Line, Corporate, Personal.
Declared attributes: 15; all package visibility.
Association-end properties: 4; all classifier-owned in this fixture.
Total ownedAttribute elements: 19.
Associations: 2. Generalizations: 2. Interfaces: 0. Operations: 0.
No generated type definitions or stereotype comments.

Expected association-end properties:
Owner       Property type  Multiplicity
Order       Customer       1..1
Customer    Order          0..*
Order       Order Line     0..*
Order Line  Order          1..1

Corporate and Personal specialize Customer. Preserve the exact JSON spellings rather than reproducing reference-export typos. Compare model semantics and required serialization patterns, not reference-file IDs or byte-for-byte XML formatting.

18. DELIVERY AND EXECUTION

Deliver complete source files with no TODOs, stubs, ellipses, or unimplemented advertised options. Include exact commands to run both conversion modes and:
python3 -m unittest -v

When execution tools are available, run the test suite and convert the supplied example. Report the actual test results, artifact paths, warnings, and any checks that could not be performed. Do not claim tests passed merely because test code was written, and do not claim Cameo import was tested unless it actually was.

When file creation is available, provide the converter, tests/fixtures, README, and generated example as downloadable artifacts. Otherwise, provide their complete contents in separate filename-labeled code blocks. The reusable Python implementation remains the primary deliverable.

Now inspect the supplied examples, implement this specification, run the available validations, and deliver the Python converter and supporting artifacts.

```