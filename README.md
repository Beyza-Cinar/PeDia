# Pediatric Diabetes (PeDia) Ontology and Dataset

We propose PeDia-Ontology which restructures tabular clinical trial data of patients with type 1 diabetes into a logical semantical representation.
This repository introduces an ontology as a resource for pediatric type 1 diabetes research. PeDia-Ontology is generated using a hybrid human in the loop framework combining deterministic methods with a local LLM (Qwen:3.6:27B).

The ontology generation workflow is classified into 5 Modules: 1) canonical schema generation, 2) JSON structure generation with candidate entities, attributes, and relationships, 3) Turtle generation with semantic annotations and named individuals, and 4) ontology instantiation using MontoFlow 5) ontology evaluation.

This resource reuses and adapts the Montoflow framework for the mapping of dynamic and static data as virtual knowedlge graphs and materialized RDF resources, respectively. The framework is introduced by Pavle Ivanovic, Simon Burbach, Maria Maleshkova. "MontoFlow/SHIP." Zenodo. https://doi.org/10.5281/zenodo.15390282. The original code is available at: https://github.com/BurbachS/ShipSensoryOntology.git under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International License. 

## Ontology Website 

PeDia-Ontology is available at: https://beyza-cinar.github.io/PeDia/documentation/ontology.ttl

## Folder Structure 
1. Montoflow_Framework: Includes the MontoFlow-Static and MontoFlow-Dynamic frameworks with a domain-specific preprocessing and mapping function for PeDia.
2. Ontology Evaluation: Includes generated Competency Questions (CQ) for ontology evaluation comprising of verification and validation. It also includes the results of the ontology verification for selected CQs, as well as all SPARQL queries. 
3. Prompts: Includes the prompts used for each Module of the Ontology Generation Framework
4. Resources: Includes the canonical schema and the JSON candiates needed for mapping the data with MontoFlow. Also includes the schema of the input datasets: SENCE and PEDAP
5. Scripts: Includes the Scripts used for each Module and their helping functions. Only Module 4 is separately uploaded.
6. documentation: Describes the documentation of PeDia-Ontology. 
