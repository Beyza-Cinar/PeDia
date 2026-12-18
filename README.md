# Pediatric Diabetes (PeDia) Ontology and Dataset

[![Format](https://img.shields.io/badge/Format-JSON_LD-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/ontology.jsonld) [![Format](https://img.shields.io/badge/Format-RDF/XML-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/ontology.owl) [![Format](https://img.shields.io/badge/Format-N_Triples-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/ontology.nt) [![Format](https://img.shields.io/badge/Format-TTL-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/ontology.ttl)

We propose PeDia-Ontology which restructures tabular clinical trial data of patients with type 1 diabetes into a logical semantical representation.
This repository introduces an ontology as a resource for pediatric type 1 diabetes research. PeDia-Ontology is generated using a hybrid human in the loop framework combining deterministic methods with a local LLM (Qwen:3.6:27B).

The ontology generation workflow is classified into 5 Modules: 1) canonical schema generation, 2) JSON structure generation with candidate entities, attributes, and relationships, 3) Turtle generation with semantic annotations and named individuals, and 4) ontology instantiation using MontoFlow 5) ontology evaluation.

This resource reuses and adapts the Montoflow framework for the mapping of dynamic and static data as virtual knowedlge graphs and materialized RDF resources, respectively. The framework is introduced by Pavle Ivanovic, Simon Burbach, Maria Maleshkova. "MontoFlow/SHIP." Zenodo. https://doi.org/10.5281/zenodo.15390282. The original code is available at: https://github.com/BurbachS/ShipSensoryOntology.git under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License.

## Key Features

PeDia transforms tabular clinical trial data into a structured semantic representation consisting of classes, object properties, datatype properties, and named individuals. The ontology comprises 182 classes, 367 object properties, and 360 datatype properties, organized into a logical structure that represents clinical, demographic, technological, and study-related information.

The ontology covers the following key features:

- **Participant and caregiver information:** Demographics, socioeconomic characteristics, medical history, and caregiver roles.
- **Diabetes management and clinical assessment:** Insulin therapy, medication regimens, laboratory measurements, physical examinations, and lifestyle interventions.
- **Medical devices and glucose monitoring:** Continuous glucose monitoring (CGM), glycemic metrics, insulin pump operation, and device-related issues.
- **Clinical safety:** Adverse events, causality assessments, hypoglycemia, and diabetic ketoacidosis.
- **Clinical trial organization:** Screening, randomization, treatment arms, study periods, visits, and participant status.
- **Semantic interoperability and extensibility:** Standard terminology mappings, controlled reference values, value-set constraints, semantic annotations, and source traceability supporting the integration of future clinical studies.

## Folder Structure 
1. Montoflow_Framework: Includes the MontoFlow-Static and MontoFlow-Dynamic frameworks with a domain-specific preprocessing and mapping function for PeDia.
2. Ontology Evaluation: Includes generated Competency Questions (CQ) for ontology evaluation comprising of verification and validation. It also includes the results of the ontology verification for selected CQs, as well as all SPARQL queries. 
3. Prompts: Includes the prompts used for each Module of the Ontology Generation Framework
4. Resources: Includes the canonical schema and the JSON candiates needed for mapping the data with MontoFlow. Also includes the schema of the input datasets: SENCE and PEDAP
5. Scripts: Includes the Scripts used for each Module and their helping functions. Only Module 4 is separately uploaded.
6. documentation: Describes the documentation of PeDia-Ontology. 

## Documentation

An Ontology Specification Draft was automatically generated with the help of the WIDOCO wizard.

[![Documentation](https://img.shields.io/badge/Documentation-Ontology_Specification_Draft-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/index-en.html)

## Visualization

[![Visualize with](https://img.shields.io/badge/Visualize_with-WebVowl-blue.svg)](https://beyza-cinar.github.io/PeDia/documentation/webvowl/index.html#)

## How to cite
If you want to use this ontology in your own research, please cite as:
```

```
If you are using a BiBTex-file, you can copy the following:
```

```

## License
All resources are licensed under Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International.

[![License](https://img.shields.io/badge/License-https://creativecommons.org/licenses/by_nc_sa/4.0/-blue.svg)](https://creativecommons.org/licenses/by-nc-sa/4.0/)
