"""Deterministically generate PeDia R2RML over the fixed MontoFlow SQL views.

Input: the existing validated PeDia VirtualizationPlan (not a reference TTL).
The explicit entity-to-view bridge below is the only domain-specific naming
configuration in this module. Property IRIs, classes, datatypes, dataset
applicability and relationship predicates come from the plan. Participant
class assertions use the MontoFlow metadata view, as in the fixed adaptation.

No SQL DDL, raw imports, clinical RDF materialization or LLM calls occur here.
"""
from collections import defaultdict
from pathlib import Path
import json
import re

from rdflib import BNode, Graph, Literal, Namespace, RDF, URIRef
from rdflib.compare import isomorphic

RR = Namespace("http://www.w3.org/ns/r2rml#")
PEDIA = Namespace("https://www.w3id.org/PeDia#")
XSD = Namespace("http://www.w3.org/2001/XMLSchema#")

# Explicit interface to MontoFlow_dynamic_PeDia.py (not a predicate list).
ENTITY_VIEWS = {
    "BasalRateChange": {
        "Basal Rate Change": "basal_rate_changes",
        "Participant": "basal_participant_rows",
        "Insulin Pump Device Specification": "basal_pump_specifications",
    },
    "BolusDelivery": {
        "Insulin Bolus Delivery": "bolus_deliveries",
        "Participant": "bolus_participant_rows",
        "Insulin Pump Device Specification": "bolus_pump_specifications",
    },
    "CGM_Readings": {
        "CGM Calibration Event": "cgm_calibration_events",
        "CGM Glucose Value Reading": "cgm_measurements",
        "Data Source System": "cgm_source_systems",
        "Device Data Upload": "cgm_device_uploads",
        "Participant": "cgm_participant_rows",
        "Study Period": "cgm_study_periods",
        "Study Visit": "cgm_study_visits",
        "Treatment Arm": "cgm_treatment_arms",
    },
    "UserModeChange": {
        "Pump Mode Change": "mode_changes",
        "Participant": "mode_participant_rows",
        "Insulin Pump Device Specification": "mode_pump_specifications",
    },
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def identifier(value):
    """Use bare SQL identifiers only where the fixed view contract permits."""
    value = str(value)
    require(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value),
            f"Unexpected SQL identifier: {value!r}")
    return value


def local_name(iri):
    iri = str(iri)
    require(iri.startswith(str(PEDIA)), f"Unexpected property namespace: {iri}")
    return identifier(iri[len(str(PEDIA)):])


def entity_view(spec):
    return ENTITY_VIEWS[spec.canonical_table][spec.entity_name]


def relationship_view(spec, source, target):
    a, b = entity_view(source), entity_view(target)
    prefix, suffix = a.split("_", 1)
    target_prefix, target_suffix = b.split("_", 1)
    require(prefix == target_prefix, f"Cross-canonical relationship: {spec.view_name}")
    return identifier(f"{prefix}_rel_{local_name(spec.property_iri).lower()}_{suffix}_{target_suffix}")


def sql_query(view, columns, dataset, source_tables=()):
    cols = ", ".join(identifier(c) for c in columns)
    dataset_sql = str(dataset).replace("'", "''")
    sql = f"SELECT {cols} FROM montoflow.{identifier(view)} WHERE dataset = '{dataset_sql}'"
    if source_tables:
        quoted = ", ".join("'" + str(t).replace("'", "''") + "'" for t in sorted(set(source_tables)))
        sql += f" AND source_table IN ({quoted})"
    return sql


def build_mapping_graphs(plan, datasets=("PEDAP", "SENCE")):
    """Pure generation: return mapping graphs and traceability records.

    This function is independent of DuckDB and does not read existing TTLs.
    Use generate_r2rml_mappings() for the local SQL binding check and export.
    """
    datasets = tuple(sorted(set(datasets)))
    require(bool(datasets), "At least one dataset is required")
    by_view = {s.view_name: s for s in plan.entity_specs}
    require(len(by_view) == len(plan.entity_specs), "Duplicate entity specification names")
    require(set(datasets) <= {s.dataset for s in plan.entity_specs},
            "Requested dataset is not represented in the plan")
    entities = defaultdict(list)
    relationships = defaultdict(list)
    for spec in plan.entity_specs:
        entities[(spec.dataset, entity_view(spec))].append(spec)
    for spec in plan.relationship_specs:
        source, target = by_view[spec.source_view], by_view[spec.target_view]
        require((source.dataset, source.source_table, source.canonical_table) ==
                (target.dataset, target.source_table, target.canonical_table) and
                (spec.dataset, spec.source_table) == (source.dataset, source.source_table),
                f"Inconsistent relationship endpoints: {spec.view_name}")
        require((spec.source_entity, spec.target_entity) == (source.entity_name, target.entity_name),
                f"Inconsistent relationship entity names: {spec.view_name}")
        relationships[(spec.dataset, relationship_view(spec, source, target))].append(spec)

    # Verify a one-to-one naming bridge for the current model.
    expected_entities = {v for group in ENTITY_VIEWS.values() for v in group.values()}
    require(len(expected_entities) == sum(map(len, ENTITY_VIEWS.values())),
            "Duplicate consolidated entity view names")
    require({v for _, v in entities} == expected_entities,
            "The plan and the explicit entity-view bridge differ")

    graphs, audit = {}, []
    for dataset in datasets:
        graph = Graph()
        base = Namespace(f"https://www.w3id.org/PeDia/mapping/montoflow/{dataset}/")
        for prefix, ns in (("rr", RR), ("pedia", PEDIA), ("rdf", RDF), ("xsd", XSD), ("map", base)):
            graph.bind(prefix, ns)

        def add_map(name, view, subject, properties, class_iri=None, sources=()):
            """properties: (column, predicate IRI, datatype IRI or None, is IRI)."""
            tm = base[name]
            require((tm, RDF.type, RR.TriplesMap) not in graph, f"Duplicate map {tm}")
            # Dataset-scoped blank nodes permit a safe combined mapping graph.
            node_id = f"{dataset}_{name}"
            lt, sm = BNode(node_id + "_logical"), BNode(node_id + "_subject")
            cols = [subject] + [p[0] for p in properties]
            require(len(cols) == len(set(cols)), f"Duplicate columns: {name}")
            source_tables = {s["source_table"] for s in sources if "source_table" in s}
            sql = sql_query(view, cols, dataset, source_tables)
            graph.add((tm, RDF.type, RR.TriplesMap))
            graph.add((tm, RR.logicalTable, lt))
            graph.add((lt, RR.sqlQuery, Literal(sql)))
            graph.add((tm, RR.subjectMap, sm))
            graph.add((sm, RR.column, Literal(subject)))
            graph.add((sm, RR.termType, RR.IRI))
            if class_iri:
                graph.add((sm, RR["class"], URIRef(class_iri)))
            for i, (column, predicate, datatype, is_iri) in enumerate(properties):
                pom, om = BNode(f"{node_id}_pom_{i}"), BNode(f"{node_id}_object_{i}")
                graph.add((tm, RR.predicateObjectMap, pom))
                graph.add((pom, RR.predicate, URIRef(predicate)))
                graph.add((pom, RR.objectMap, om))
                graph.add((om, RR.column, Literal(column)))
                if is_iri:
                    require(datatype is None, f"IRI object has datatype: {predicate}")
                    graph.add((om, RR.termType, RR.IRI))
                else:
                    require(datatype is not None, f"Missing literal datatype: {predicate}")
                    graph.add((om, RR.datatype, URIRef(datatype)))
            audit.append(dict(dataset=dataset, mapping=str(tm), view=view,
                              sql=sql, subject_column=subject, class_iri=class_iri,
                              properties=[dict(column=c, predicate=p, datatype=d,
                                               term_type="IRI" if i else "Literal")
                                          for c, p, d, i in properties],
                              sources=list(sources)))

        participant_classes = {str(s.class_iri) for s in plan.entity_specs
                               if s.dataset == dataset and s.entity_name == "Participant"}
        require(len(participant_classes) == 1, f"Missing or conflicting Participant class: {dataset}")
        # Explicit MontoFlow metadata convention: class is supplied by the CSV.
        add_map("Participant_metadata", "participants", "subject_uri",
                [("rdf__type", str(RDF.type), None, True)],
                sources=[{"metadata": "Participant worksheet", "expected_class": next(iter(participant_classes))}])

        for (ds, view), specs in sorted(entities.items()):
            if ds != dataset:
                continue
            classes = {str(s.class_iri) for s in specs}
            identities = {(s.canonical_table, s.entity_name) for s in specs}
            require(len(classes) == len(identities) == 1, f"Incompatible entity consolidation: {view}")
            properties, sources = {}, []
            for spec in sorted(specs, key=lambda s: (s.source_table, s.view_name)):
                for p in spec.properties:
                    column = local_name(p.property_iri)
                    term = (column, str(p.property_iri),
                            None if p.is_object_property else (str(p.datatype_iri) if p.datatype_iri else None),
                            bool(p.is_object_property))
                    require(properties.get(column, term) == term,
                            f"Conflicting property specification: {view}.{column}")
                    properties[column] = term
                    sources.append(dict(source_table=spec.source_table, canonical_table=spec.canonical_table,
                                        entity=spec.entity_name, reference_view=spec.view_name,
                                        reference_column=p.column, column=column, rule_path=p.rule_path))
            # Participant rdf:type is intentionally mapped only via metadata.
            cls = None if specs[0].entity_name == "Participant" else next(iter(classes))
            add_map(view, view, "subject_uri", [properties[c] for c in sorted(properties)], cls, sources)

        for (ds, view), specs in sorted(relationships.items()):
            if ds != dataset:
                continue
            signatures = {(str(s.property_iri), entity_view(by_view[s.source_view]),
                           entity_view(by_view[s.target_view])) for s in specs}
            require(len(signatures) == 1, f"Incompatible relationship consolidation: {view}")
            predicate = next(iter(signatures))[0]
            sources = [dict(source_table=s.source_table, reference_view=s.view_name,
                            source_entity=s.source_entity, target_entity=s.target_entity,
                            source_view=s.source_view, target_view=s.target_view)
                       for s in sorted(specs, key=lambda s: (s.source_table, s.view_name))]
            add_map(view, view, "source_uri", [("target_uri", predicate, None, True)], sources=sources)
        graphs[dataset] = graph
    return graphs, audit


def validate_sql_interface(con, audit):
    """Read-only validation of all selected views and SQL projections."""
    actual = {r[0] for r in con.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE lower(table_schema) = 'montoflow' AND table_type = 'VIEW'
    """).fetchall()}
    expected = {r["view"] for r in audit}
    require(expected <= actual, f"Missing MontoFlow views: {sorted(expected - actual)}")
    for record in audit:
        sql = record["sql"]
        cols = [c[0] for c in con.execute(f"SELECT * FROM ({sql}) AS mapping_check LIMIT 0").description]
        wanted = [record["subject_column"]] + [p["column"] for p in record["properties"]]
        require(cols == wanted, f"SQL projection mismatch: {record['mapping']}: {cols} != {wanted}")
        if record["view"] == "participants":
            cls = record["sources"][0]["expected_class"].replace("'", "''")
            invalid = con.execute(f"SELECT COUNT(*) FROM ({sql}) AS m "
                                  f"WHERE subject_uri IS NULL OR rdf__type IS DISTINCT FROM '{cls}'").fetchone()[0]
            require(invalid == 0, f"Unexpected Participant metadata terms: {record['dataset']}: {invalid}")
    return len(audit)


def generate_r2rml_mappings(plan, con, output_dir="pedia_montoflow_dynamic/generated_mappings",
                            datasets=("PEDAP", "SENCE")):
    """Generate and validate mappings, then export TTL and a rule trace report.

    Use a new directory so the fixed references are preserved for comparison.
    Re-running in that directory replaces only the generated files.
    """
    graphs, audit = build_mapping_graphs(plan, datasets)
    checked = validate_sql_interface(con, audit)
    output = Path(output_dir)
    # Round-trip all graphs before writing any file.
    serialized = {ds: g.serialize(format="turtle") for ds, g in graphs.items()}
    for ds, ttl in serialized.items():
        require(isomorphic(graphs[ds], Graph().parse(data=ttl, format="turtle")),
                f"Turtle serialization changed the graph: {ds}")
    output.mkdir(parents=True, exist_ok=True)
    counts = {}
    for ds, ttl in serialized.items():
        (output / f"mapping_{ds}.ttl").write_text(ttl, encoding="utf-8")
        counts[ds] = len(set(graphs[ds].subjects(RDF.type, RR.TriplesMap)))
    combined = Graph()
    for graph in graphs.values():
        for prefix, namespace in graph.namespaces():
            combined.bind(prefix, namespace)
        for triple in graph:
            combined.add(triple)
    require(len(combined) == sum(map(len, graphs.values())), "Dataset mapping graphs overlap")
    combined_ttl = combined.serialize(format="turtle")
    require(isomorphic(combined, Graph().parse(data=combined_ttl, format="turtle")),
            "Combined mapping Turtle round-trip failed")
    (output / "mapping_combined.ttl").write_text(combined_ttl, encoding="utf-8")
    report = dict(mapping_counts=counts, combined_mapping_count=sum(counts.values()), distinct_views=len({r['view'] for r in audit}),
                  sql_bindings_checked=checked, mappings=audit)
    (output / "r2rml_generation_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return dict(mapping_counts=counts, combined_mapping_count=sum(counts.values()),
                combined_mapping_path=str((output / "mapping_combined.ttl").resolve()), distinct_views=report["distinct_views"],
                sql_bindings_checked=checked, output_dir=str(output.resolve()))
