# JSON to UML XMI converter

`json_to_xmi.py` implements the supplied JSON-to-XMI specification in
`SPECIFICATION.md`. It converts one file or a directory of files into
self-contained UML semantic models, following the clean-XMI structure in the
provided Cameo export.

**This does not generate saved Cameo diagram views or layout. An actual Cameo
import has not been tested.** Generated files are reparsed and checked against
the normalized input before they are committed to disk.

## Requirements and installation

Python 3.11 or later is the target. The converter and tests use only the Python
standard library: no `pip install`, network connection, Cameo installation, or
API key is required. The converter is a single standalone file; it does not
load the fixtures or specification at runtime.

Extract the ZIP, open a terminal in its `json_to_xmi` directory, and check:

```bash
python3 --version
python3 json_to_xmi.py --help
```

The delivered execution was performed with CPython 3.13.5 on Linux. Both source
files were also parsed using Python 3.11 grammar rules. That grammar check is
not a substitute for running the suite under Python 3.11. macOS, Windows, and
other Python versions were not runtime-tested in this environment.

## Quick start

Convert the original fixture into a new output location:

```bash
python3 json_to_xmi.py --input fixtures/1.json --output converted/1.xmi.xml
```

Convert a particular file from your own collection:

```bash
python3 json_to_xmi.py --input /path/to/model.json --output /path/to/model.xmi.xml
```

Convert immediate JSON children of a directory:

```bash
python3 json_to_xmi.py --source-dir ./json_models --target-dir ./xmi_models
```

Convert recursively and preserve relative subdirectories:

```bash
python3 json_to_xmi.py --source-dir ./json_models --target-dir ./xmi_models --recursive
```

Replace existing outputs only when explicitly authorized:

```bash
python3 json_to_xmi.py --source-dir ./json_models --target-dir ./xmi_models --recursive --overwrite
```

Convert the expanded demonstration, which exercises every relationship kind:

```bash
python3 json_to_xmi.py --input fixtures/expanded.json --output converted/expanded.xmi.xml
```

This example intentionally produces three warnings: `Money` and
`Map<String, Order>` are preserved as local opaque DataTypes, and `repository`
is preserved as a comment rather than an applied stereotype. These warnings
are expected, not conversion failures.

The package already contains `1.generated.xmi.xml` and
`expanded.generated.xmi.xml`. Use a new output path as above, or explicitly
use `--overwrite` to regenerate those existing files. Do not write over
`fixtures/1.reference.xmi.xml`.

## Command-line options

| Option | Meaning / default |
|---|---|
| `--input FILE --output FILE` | Exactly one input and output file. |
| `--source-dir DIR --target-dir DIR` | One independent output per eligible JSON file. |
| `--recursive` | Traverse subdirectories; directory mode only. |
| `--overwrite` | Permit replacing existing outputs; otherwise they are failures. |
| `--fail-fast` | Stop after the first file failure; directory mode only. |
| `--verbose` | Include error tracebacks. |
| `--unknown-type datatype\|error` | Default `datatype`: create a local opaque DataType with a warning. |
| `--stereotype-policy comment\|error` | Default `comment`: preserve the label as an annotation, with a warning. |
| `--whole-end source\|target` | Default `source`: this endpoint is the whole for every aggregation/composition. |
| `--many-lower-bound N` | Nonnegative lower bound for the exact cardinality token `n`; default `0`. |

Select exactly one complete input/output mode. Mixed modes, incomplete pairs,
invalid option values, and directory-only options in file mode are usage errors.

## Input contract

Use valid UTF-8 JSON, with or without a leading BOM. The schema sketch in the
specification is descriptive notation, not literal JSON: comments, trailing
commas, bare `none`, duplicate keys, NaN, and Infinity are rejected.

Required fields:

| Object | Required | Optional |
|---|---|---|
| Model | `id`, `name`, `classes`, `relationships` | None. |
| Classifier | `id`, `name`, `type`, `attributes`, `methods` | `stereotype`. |
| Attribute | `name` | `type`, `visibility`. |
| Method | `name`, `parameters` | `returnType`, `visibility`. |
| Parameter | `name` | `type`. |
| Relationship | `id`, `type`, `source`, `target` | `name`, `direction`, `source_cardinality`, `target_cardinality`. |

Arrays must actually be JSON arrays and may be empty. Classifier `type` is
exactly `class` or `interface`. Relationship `type` is exactly `inheritance`,
`realization`, `association`, `aggregation`, `composition`, or `dependency`.
Visibility is exactly `public`, `private`, `protected`, or `package`.

Only `stereotype`, relationship `name`, and cardinality fields accept JSON
`null` or the exact string `"none"` as absence. Omission also means absence for
these fields. Other optional fields cannot be supplied as null. The direction
value `"none"` has its own navigability meaning, described below.

Unknown fields are errors. Non-sentinel strings are preserved exactly, including
case, spelling, spaces, and Unicode. Empty or whitespace-only strings and XML
1.0-illegal characters are rejected. There is no fuzzy name matching, whitespace
trimming, case folding, or inferred class creation.

Classifier IDs and names must be unique within the model; relationship IDs must
be unique among relationships. Attribute names must be unique within their
owner. Input-parameter names must be unique within their operation. Model IDs,
classifier IDs, and relationship IDs are separate input namespaces; generated
XMI IDs are unique across the entire output document.

For operation overloads, the signature is the name plus the ordered **resolved
input-parameter types**, with a distinct marker for an omitted type. Parameter
names and return type do not distinguish overloads. Duplicate signatures are
rejected; this is the converter's explicit policy.

`fixtures/expanded.json` is a complete valid example of the extended format.

## UML mapping policies

### Classifiers and features

Classifiers become `uml:Class` or `uml:Interface`. Attributes become
`ownedAttribute` Properties. Methods become `ownedOperation` Operations, not
executable behaviors. Input parameters preserve their order and use
`direction="in"`.

A supplied non-`void` return type creates one unnamed Parameter with
`direction="return"`. An absent return type or the exact token `void` creates
no return parameter. The token `void` has no special behavior for attribute
or input-parameter types.

Class attributes default to package visibility; class operations default to
public visibility. Interface features default to public, and an explicit
nonpublic interface feature is rejected rather than rewritten. Attributes
are serialized only where declared; inherited features are not copied, and
explicit subclass redeclarations remain present.

No types are inferred from names such as `price`, `date`, or `prepaid`. No
constructors, getters, setters, abstractness, static flags, constraints, or
additional domain elements are invented.

### Types

Explicit types are resolved in this order:

1. Exact name of a declared classifier, including forward references.
2. Exact built-in names `String`, `Boolean`, `Integer`, `Real`, and
   `UnlimitedNatural`, represented as local PrimitiveType definitions.
3. Other names become reusable local opaque DataTypes with one warning per
   distinct name, or fail under `--unknown-type error`.

The generated primitive definitions are self-contained, not references to an
external OMG or tool-specific primitive-type library. A classifier named
`String` takes precedence over the primitive name. Generics, arrays, and
qualified names such as `List<A>`, `Integer[]`, and `x.y.Type` remain opaque
names; they do not introduce packages or multiplicities. Omitted types produce
no UML type reference.

### Association family and navigability

Associations, aggregations, and compositions each create one Association and
two distinct Property ends. An end's cardinality belongs to the classifier
that **types** the end, not necessarily the classifier that owns it.

With original source `S` and target `T`:

| Direction | Source-typed end: owner | Target-typed end: owner |
|---|---|---|
| Absent or `none` | `T` | `S` |
| `sourceToTarget` | Association | `S` |
| `targetToSource` | `T` | Association |

A classifier-owned end is an `ownedAttribute` and navigable. An
Association-owned end is an `ownedEnd` and non-navigable under this mapping.
The converter does not emit a made-up `isNavigable` attribute or include these
owned ends in `navigableOwnedEnd`.

The source-typed end always uses `source_cardinality`; the target-typed end
always uses `target_cardinality`, even when direction is reversed. Class-owned
ends are private; interface-owned ends are public; association-owned ends are
private. Ends are unnamed because this contract has no role-name fields.

Each Association references both end definitions with `memberEnd` children,
target-typed first, without duplicating the definitions. Self-associations
still have two distinct ends, and parallel relationship records remain separate.

Treating `none` as bidirectional navigation is an explicit compatibility policy
from the supplied specification, not an inference from every arrowless diagram.

### Multiplicity

| Input | Lower | Upper |
|---|---:|---:|
| Absent, null, or `none` | 1 | 1 |
| `n` | `--many-lower-bound` (default 0) | `*` |
| `*` | 0 | `*` |
| A nonnegative integer string `k` | k | k |
| A range string `a..b` | a | b |
| A range string `a..*` | a | `*` |

Whitespace around bounds, non-string numbers, negative bounds, malformed ranges,
and finite upper bounds below lower bounds are errors. Leading zeros in valid
integer strings are normalized in the output. Bounds use ASCII decimal digits.
All association ends have an explicit LiteralInteger lower bound and an explicit
LiteralUnlimitedNatural upper bound, including 1..1 ends. Unlimited is serialized
as `*`, never `n`.

Non-association relationships reject substantive cardinalities rather than
ignoring them. Their cardinality fields may only be absent, null, or `none`.

### Aggregation and composition

`--whole-end source` means the original source is the whole and target the part;
`--whole-end target` reverses that convention. This is independent of direction
and applies to the entire invocation. Mixed whole/part conventions must be
normalized or processed in separate invocations.

The **part-typed** Property receives `aggregation="shared"` for aggregation
or `aggregation="composite"` for composition. The other end receives `none`.
For composition, the **whole-typed** end's upper multiplicity must be at most 1.
The part end may have an unlimited upper bound. Invalid whole multiplicities are
rejected, not silently repaired.

For example, when Order contains Order Line, the Order-Line-typed property is
the composite property, while the Order-typed end is restricted to upper <= 1.
Classifier-level recursive composition is not rejected merely for having a
cycle; the input does not describe an instance-level containment graph.

### Directed relationships

Inheritance, realization, and dependency default to `sourceToTarget`.
`targetToSource` reverses their client/specific and supplier/general endpoints.
An explicit `none` direction is rejected as ambiguous.

Inheritance becomes a Generalization inside the subclass. Class-to-class and
interface-to-interface inheritance are supported. Self-generalization,
mixed-kind inheritance, and inheritance cycles are rejected; valid multiple
inheritance is retained.

Class-to-interface realization becomes an InterfaceRealization inside the
implementing class, with local contract, client, and supplier references. Other
classifier-kind combinations use a model-level Realization. Dependencies use
model-level Dependency elements. These relationships create no association-end
properties or multiplicity objects.

Association, Dependency, Realization, and InterfaceRealization names are
preserved on those objects. A named inheritance relationship instead receives
an owned Comment whose body starts with `json.relationship.name: ` and whose
annotatedElement references the Generalization. No invalid Generalization
`name` attribute is introduced.

### Stereotypes

The default `--stereotype-policy comment` creates an owned Comment with body
`json.stereotype: LABEL` and a local annotatedElement reference to its
classifier. A warning explicitly says the label was not applied as a stereotype.
`--stereotype-policy error` rejects substantive labels. Absence/null/`none` is
accepted under either policy.

A free-text label does not identify a profile, namespace, stereotype definition,
or applicable base metaclass. No actual UML profile application is generated.
Words such as `interface`, `entity`, and `block` do not change the classifier's
metaclass.

## Determinism and serialization

The root declares the exact XMI/UML/StandardProfile namespaces specified by the
reference export. There is one Model, no vendor extensions, no copied author
metadata, no claimed MagicDraw exporter identity, and no external references.

The ID prefix is `_m` followed by the first 128 bits of SHA-256 of canonical
input JSON. Canonicalization sorts object keys, preserves array order and string
values, and uses compact UTF-8 JSON. Kind-and-position suffixes make definitions
unique within the document. Positions use the full relationships array.

Identical JSON content and policies produce identical XML bytes, regardless of
input/output paths, object-key ordering, timestamps, or Python hash seed.
Changing input content changes the model prefix; even explicitly providing a
previously omitted default can change IDs. These are **not stable incremental
merge identities**. Identical models in different files intentionally have the
same generated IDs; blindly merging such outputs is outside this contract.

Containment order is deterministic:

- Model: classifiers in JSON order, generated types in first-use order, then
  model-level relationships in relative JSON relationship order.
- Classifier: optional stereotype comment, nested relationships in relationship
  order, declared attributes, classifier-owned ends in relationship order
  (source-typed then target-typed when both are owned there), then operations.
- Operation: input parameters in JSON order, then the optional return parameter.
- Association: target/source memberEnd references, then owned ends in
  source/target order. Each end contains lowerValue then upperValue.

## Directory behavior and file safety

Discovery uses a fixed sorted list of relative paths. The `.json` suffix is
case-insensitive. Only the final suffix is replaced: `a.model.JSON` becomes
`a.model.xmi.xml`. Recursive conversion preserves relative directories, so
`a/model.json` and `b/model.json` remain separate.

A target subtree inside the source is excluded. When source and target are the
same directory, source JSON is still discovered normally. Directory symlinks
are not followed; symlinked JSON files are reported and skipped. An explicitly
selected source directory may not itself be a symlink. Single-file mode can
read an explicitly selected input file symlink but can never write to an input
alias.

Planned output collisions are checked before any conversion, including
case-folded collisions and file-versus-directory prefix collisions. Every
colliding input is blocked; no winner is selected. Existing output files require
`--overwrite`. Existing input paths, symlink aliases, and hard-link aliases are
protected even with that flag. Batch protection includes all discovered input
files, not only the one currently being converted.

Validation completes before output writing. A temporary file is created beside
the destination, written and fsynced, then committed atomically. Without
`--overwrite`, an exclusive hard-link creation enforces no-clobber behavior even
if another writer creates the destination between checks. There is no unsafe
fallback to an overwriting rename. Filesystems that cannot support this commit
method fail rather than weakening protection. With `--overwrite`, atomic
replacement is used. Temporary files are cleaned up on the tested failure paths.

Output paths must stay below the selected target root. The root itself and
its descendant output directories cannot be symlinks. On POSIX systems with
the required flags, no-follow directory file descriptors protect traversal and
commit below the root. The root's ancestors are trusted; system aliases in those
ancestors are allowed. Non-POSIX fallback checks are path-based and have weaker
protection against concurrent hostile filesystem mutation. Do not run with a
hostile process controlling the input files or target root/its ancestors.

A successful atomic commit is not a complete power-loss durability guarantee.
Failed conversions may create empty output directories, but no partial XMI file
is deliberately published. The test suite exercises parse/validation errors,
write and commit failures, competing writers, symlink destinations, and input
aliases. Concurrent overwrite invocations are not serialized: when explicitly
authorized, the last successful replacement wins.

## Diagnostics, counts, and exit codes

Errors include the input filename and relevant JSON path, for example
`$.classes[1].methods[0].parameters[0].type`. JSON parse errors include line and
column; duplicate-key errors identify the key and file. Model validation stops
at the first error in that input file. Warnings include the relevant JSON path.

Success messages and the batch summary go to stdout. Errors, warnings, skipped
file messages, and verbose tracebacks go to stderr. Directory conversion
continues after file failures unless `--fail-fast` is set.

Batch summary categories:

| Category | Meaning |
|---|---|
| `discovered` | Eligible regular JSON files plus skipped symlinked JSON files. |
| `converted` | Eligible files whose validated XMI was successfully committed. |
| `failed` | Eligible files reached during processing that failed conversion, collision checks, or writing. |
| `skipped` | Discovered symlinked JSON files, not eligible conversion inputs. |
| `unprocessed` | Eligible files not reached after fail-fast. |

The categories satisfy
`discovered = converted + failed + skipped + unprocessed`.
Ignored directory symlinks and non-JSON/non-regular entries do not enter these
file counts. A directory-discovery error is reported as a run-level error with
zero file counts, not as a converted or failed file. A run containing only
skipped files or no eligible JSON files is an error. Warnings alone do not
change the success status.

Exit status 0 means all eligible files succeeded, 1 means a conversion/I/O/
collision/no-input failure, and 2 means CLI usage error. Existing outputs without
overwrite permission are failures, not successful skips. With fail-fast, later
preflight-colliding files are unprocessed rather than counted as attempted
failures; none is permitted to write.

## Importable API

```python
from pathlib import Path
from json_to_xmi import Options, ConversionError, convert_file, convert_text

options = Options(
    unknown_type="datatype",
    stereotype_policy="comment",
    whole_end="source",
    many_lower_bound=0,
)

try:
    result = convert_file(
        Path("fixtures/1.json"),
        Path("converted/1.xmi.xml"),
        options=options,
        overwrite=False,
    )
    print(result.counts)
    for warning in result.warnings:
        print(warning.path, warning.message)
except ConversionError as error:
    print(error)

# Pure in-memory conversion; this does not write a file.
result = convert_text(Path("fixtures/expanded.json").read_bytes(), options=options)
xml_bytes = result.xml
```

`convert_data(decoded_object, options=..., source=...)` accepts an already
decoded object and does not mutate it. Duplicate-key detection is only possible
in the text loader, not after another parser has already discarded duplicates.
`normalize_model(...)` exposes the validated model and JSON-ID/name-to-XMI-ID
maps. `validate_xmi(xml_bytes, model_spec)` reparses and validates output against
that model. All model/type state is local to a conversion.

`convert_file` additionally supports `target_root=...` and
`protected_inputs=(...)` for callers implementing their own directory workflows.
The latter protects additional input files from output aliasing.

## Automated checks and delivered evidence

Run all tests from the package root:

```bash
python3 -m unittest -v
```

The suite includes strict-input errors, all relationship families/directions,
interface rules, overloads, local type reuse, stereotype policies, Unicode/XML
escaping, mutation checks against the output validator, deterministic output,
long inheritance chains, randomized valid models, CLI subprocesses, directory
mode, collisions, symlinks, aliases, and simulated atomic-write failures.
Temporary directories are used for filesystem tests. Case-collision tests may
skip on filesystems that cannot create distinct case-fold-colliding filenames.
The supplied reference fixture is read only.

`test_results.txt` records the actual delivered run.
`execution_report.json` records the tested environment, fixture counts, warning
messages, and the scope of validation. The converter reparses generated XML and
checks every expected definition, attribute, containment relationship, reference,
and ordered child list. It rejects unexplained extra elements and unresolved or
wrong-kind references. This does not prove full UML metamodel conformance or
Cameo compatibility.

The original fixture's expected result is 5 classes, 15 declared attributes,
4 association-end properties, 19 ownedAttribute elements, 2 associations,
2 generalizations, no operations, and no warnings. `Customer`, `Order Line`, and
`Customer.ratings` retain the JSON spellings, rather than the export's typos.

## Manual Cameo evaluation

Use a disposable project or a copy of an existing project. Use the XML/XMI
import capability documented for your installed Cameo version; no
version-specific menu path is assumed here. Import `1.generated.xmi.xml`,
inspect the model browser, and check the five classes, attributes, two
associations, and two subclass relationships.

Inspect the association-end types, multiplicities, ownership/navigation, and
class/feature visibility. The expected original-example ends are:

| Owner | Property type | Multiplicity |
|---|---|---|
| Order | Customer | 1..1 |
| Customer | Order | 0..* |
| Order | Order Line | 0..* |
| Order Line | Order | 1..1 |

Then evaluate `expanded.generated.xmi.xml` for interfaces, operations, return
parameters, all relationship families, and local type definitions. The
`repository` label should be a comment, not an applied stereotype. Create or
populate a class diagram using your tool's normal workflow if a visual diagram
is needed; the imported file itself has no saved presentation layout.

Record the Cameo version and any importer diagnostics. Tool-specific
serialization requirements discovered by an actual import should be handled
as an explicit extension, not represented as already tested compatibility.
