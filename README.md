# Empirical Evaluation of Translating Hand-Drawn UML Class Diagram Sketches into UML Models

This repository contains the dataset, prompts, evaluation scripts, intermediate representations, generated models, and research paper associated with an empirical experiment investigating the automated translation of hand-drawn sketches of **UML Class Diagrams** into formal **UML models** using Multimodal Large Language Models (MM-LLMs).

---

## Repository Structure

```text
.
├── code/           # Python scripts for evaluation (TP, FP, FN) and model transformations (PlantUML, XMI)
├── json/           # Ground-truth and MM-LLM-generated JSON representations of the UML class diagrams
├── plantuml/       # PlantUML (.puml) files generated from the JSON representations
├── xmi/            # XMI (.puml) files generated from the JSON representations
├── resources/      # Original dataset of hand-drawn UML class diagram sketches and experiment prompts
└── README.md       # Repository overview and documentation