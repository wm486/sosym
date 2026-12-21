# Convert JSON files into PlantUML

## Input requirements

Each JSON file must contain one diagram object matching the supplied structure. In particular, it needs top-level `id`, `name`, and `classes` fields. Each class needs `id`, `name`, and `type`, where `type` is `class` or `interface`.

Relationship `source` and `target` values must match class **names**, not class IDs. Names are case-sensitive after surrounding whitespace is trimmed. Class names must be unique, and IDs must be unique within their respective class or relationship collections.

Use valid JSON: double-quoted strings, no comments, and no trailing commas. Omitted `attributes`, `methods`, `parameters`, and `relationships` arrays are treated as empty; explicitly setting an array to `null` is invalid.

## Convert one file

```bash
python3 json_to_plantuml.py json_files/image01_modelA_1.json -o diagrams
```

Output:

```text
diagrams/image01_modelA_1.puml
```

## Convert a directory

```bash
python3 json_to_plantuml.py json_files -o diagrams
```

This processes JSON files directly inside `json_files`. The output directory is created if needed.

## Include subdirectories

```bash
python3 json_to_plantuml.py json_files -o diagrams --recursive
```

The short form is equivalent:

```bash
python3 json_to_plantuml.py json_files -o diagrams -r
```

Relative directory structure is preserved:

```text
Input:   json_files/experiment_a/model.json
Output:  diagrams/experiment_a/model.puml
```

## Write outputs beside their JSON inputs

Omit `-o`:

```bash
python3 json_to_plantuml.py json_files
```

For example, `json_files/model.json` produces `json_files/model.puml`.

With no arguments, the converter processes JSON files directly in the current working directory:

```bash
python3 json_to_plantuml.py
```

## View available options

```bash
python3 json_to_plantuml.py --help
```

| Argument or option | Meaning |
|---|---|
| `input` | One JSON file or a directory. Defaults to the current directory. |
| `-o`, `--output-dir` | Output directory. Omit to write beside each input file. |
| `-r`, `--recursive` | Include subdirectories when the input is a directory. |
| `-h`, `--help` | Display help and exit. |

## Output and error handling

Output filenames use the input filename stem, not the diagram's `name` or `id`. For example, `model.json` becomes `model.puml`.

Existing `.puml` files are replaced only after their corresponding input has been validated and the new output has been written to a temporary file. Invalid inputs are reported individually; processing continues for other files. An old `.puml` output can therefore remain when its JSON input fails validation; check the summary before relying on existing diagrams.

The converter exits with status `0` when all processed files succeed, `1` when one or more per-file conversions fail, and `2` for command-line or preflight errors such as a missing input, no JSON files, or conflicting output filenames.

## Relationship conventions

The converter uses the conventions established in the supplied script:

- `sourceToTarget` points from source to target; `targetToSource` reverses that direction. Cardinalities remain attached to their original endpoints.
- For aggregation and composition, the whole is the source unless direction is `targetToSource`, in which case the whole is the target.
- Missing, `null`, or `"none"` direction leaves associations and whole-part relationships without a navigability arrow. Inheritance, realization, and dependency default to source-to-target.

These are important modeling assumptions because the JSON structure does not separately identify the whole/owner endpoint.

# Render PlantUML source as images (optional)

The converter creates `.puml` source files, **not** SVG, PNG, or PDF images. Rendering is a separate step using PlantUML.

For the commands below, provide a working Java installation and PlantUML JAR. For the default class-diagram layout, also configure Graphviz. Neither Java nor Graphviz is needed merely to run the Python converter.

Render one diagram as SVG:

```bash
java -jar "/path/to/plantuml.jar" \
  -charset UTF-8 \
  -tsvg \
  "diagrams/image01_modelA_1.puml"
```

Render diagrams including subdirectories:

```bash
java -jar "/path/to/plantuml.jar" \
  -charset UTF-8 \
  -tsvg \
  "diagrams/**/*.puml"
```

For PNG output, replace `-tsvg` with `-tpng`.


