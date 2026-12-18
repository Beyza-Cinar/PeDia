from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import quote

import pandas as pd
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS, OWL, XSD

EX = Namespace("https://www.w3id.org/PeDia#")
RES = Namespace("https://www.w3id.org/PeDia/resource/")


# -----------------------------------------------------------------------------
# Reporting
# -----------------------------------------------------------------------------

@dataclass
class MappingReport:
    rows_seen: int = 0
    canonical_views_seen: int = 0
    individuals_created: int = 0
    datatype_assertions: int = 0
    object_assertions: int = 0
    structural_individuals_created: int = 0
    semantic_types_added: int = 0
    visit_crosswalks_registered: int = 0
    visit_identity_conflicts: list[dict[str, Any]] = field(default_factory=list)
    ambiguous_visit_fallbacks: list[dict[str, Any]] = field(default_factory=list)
    skipped_partial_dates: list[dict[str, Any]] = field(default_factory=list)
    unresolved_grouped_attributes: list[dict[str, Any]] = field(default_factory=list)
    incomplete_expanded_records: list[dict[str, Any]] = field(default_factory=list)
    conversion_errors: list[dict[str, Any]] = field(default_factory=list)
    unresolved_controlled_values: list[dict[str, Any]] = field(default_factory=list)
    invalid_enumerated_literals: list[dict[str, Any]] = field(default_factory=list)
    ambiguous_relationships: list[dict[str, Any]] = field(default_factory=list)
    suppressed_relationship_candidates: dict[str, int] = field(default_factory=dict)
    missing_ontology_paths: list[str] = field(default_factory=list)
    unmapped_source_tables: list[tuple[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows_seen": self.rows_seen,
            "canonical_views_seen": self.canonical_views_seen,
            "individuals_created": self.individuals_created,
            "datatype_assertions": self.datatype_assertions,
            "object_assertions": self.object_assertions,
            "structural_individuals_created": self.structural_individuals_created,
            "semantic_types_added": self.semantic_types_added,
            "visit_crosswalks_registered": self.visit_crosswalks_registered,
            "visit_identity_conflicts": self.visit_identity_conflicts,
            "ambiguous_visit_fallbacks": self.ambiguous_visit_fallbacks,
            "skipped_partial_dates": self.skipped_partial_dates,
            "unresolved_grouped_attributes": self.unresolved_grouped_attributes,
            "incomplete_expanded_records": self.incomplete_expanded_records,
            "conversion_errors": self.conversion_errors,
            "unresolved_controlled_values": self.unresolved_controlled_values,
            "invalid_enumerated_literals": self.invalid_enumerated_literals,
            "ambiguous_relationships": self.ambiguous_relationships,
            "suppressed_relationship_candidates": self.suppressed_relationship_candidates,
            "missing_ontology_paths": sorted(set(self.missing_ontology_paths)),
            "unmapped_source_tables": sorted(set(self.unmapped_source_tables)),
        }


# -----------------------------------------------------------------------------

from mapping_preprocessing import (
    ATTRIBUTE_NAME_TRANSFORMS,
    ATTRIBUTE_TRANSFORMS,
    WIDE_TO_LONG_ENTITY_KEYS,
    basal_schedule_time_from_column,
    is_active_flag,
    is_missing,
    normalize_bool,
    normalize_entity_key,
    parse_date,
    parse_datetime,
    parse_time,
    safe_text,
)

def literal_for(value: Any, datatype: URIRef | None) -> Literal:
    """Convert a Python/source value to a lexically valid RDF literal."""
    if datatype is None or datatype == RDFS.Literal:
        return Literal(value)

    if datatype == XSD.string:
        return Literal(safe_text(value), datatype=XSD.string)
    if datatype == XSD.boolean:
        return Literal(normalize_bool(value), datatype=XSD.boolean)
    if datatype in {XSD.integer, XSD.int, XSD.long, XSD.short,
                    XSD.nonNegativeInteger, XSD.positiveInteger,
                    XSD.nonPositiveInteger, XSD.negativeInteger,
                    XSD.unsignedInt, XSD.unsignedLong,
                    XSD.unsignedShort, XSD.unsignedByte}:
        f = float(value)
        if not f.is_integer():
            raise ValueError(f"Non-integral value for {datatype}: {value!r}")
        return Literal(int(f), datatype=datatype)
    if datatype == XSD.decimal:
        try:
            return Literal(Decimal(str(value)), datatype=XSD.decimal)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid decimal: {value!r}") from exc
    if datatype in {XSD.float, XSD.double}:
        return Literal(float(value), datatype=datatype)
    if datatype == XSD.date:
        return Literal(parse_date(value).isoformat(), datatype=XSD.date)
    if datatype == XSD.dateTime:
        return Literal(parse_datetime(value).isoformat(), datatype=XSD.dateTime)
    if datatype == XSD.time:
        return Literal(parse_time(value).isoformat(), datatype=XSD.time)
    if datatype == XSD.gYearMonth:
        return Literal(safe_text(value), datatype=XSD.gYearMonth)
    if datatype == XSD.gYear:
        return Literal(safe_text(value), datatype=XSD.gYear)

    # Other XSD datatypes are preserved as typed lexical values.
    return Literal(safe_text(value), datatype=datatype)


# -----------------------------------------------------------------------------
# Ontology index
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class ObjectPropertySpec:
    iri: URIRef
    domains: tuple[URIRef, ...]
    ranges: tuple[URIRef, ...]
    source_paths: tuple[str, ...]

    def parsed_source_paths(self) -> list[tuple[str, str, str]]:
        result = []
        for path in self.source_paths:
            parts = path.split(".", 2)
            if len(parts) == 3:
                result.append((parts[0], parts[1], parts[2]))
        return result


class OntologyIndex:
    def __init__(self, ontology_graph: Graph):
        self.graph = ontology_graph

        self.entity_to_class: dict[str, URIRef] = {
            str(source): cls
            for cls, source in ontology_graph.subject_objects(EX.sourceEntityName)
            if isinstance(cls, URIRef)
        }

        # Relationship paths can legitimately refer to an ontology class by its
        # conceptual label even when sourceEntityName names a more specific
        # source-facing entity (for example Continuous Glucose Monitor
        # Measurement vs. CGM Glucose Value Reading). Add only unambiguous exact
        # rdfs:label aliases, without overriding explicit sourceEntityName keys.
        label_classes: dict[str, set[URIRef]] = {}
        for cls in ontology_graph.subjects(RDF.type, OWL.Class):
            if not isinstance(cls, URIRef):
                continue
            for label in ontology_graph.objects(cls, RDFS.label):
                label_classes.setdefault(str(label), set()).add(cls)
        for label, classes in label_classes.items():
            if len(classes) == 1:
                self.entity_to_class.setdefault(label, next(iter(classes)))

        # sourceAttributePath is also intentionally attached to controlled
        # NamedIndividuals.  Only ontology properties belong in this index.
        datatype_props = set(ontology_graph.subjects(RDF.type, OWL.DatatypeProperty))
        object_props = set(ontology_graph.subjects(RDF.type, OWL.ObjectProperty))
        attribute_props = datatype_props | object_props

        self.attribute_to_property: dict[str, URIRef] = {}
        self.attribute_property_kind: dict[str, str] = {}
        for prop in attribute_props:
            for path_node in ontology_graph.objects(prop, EX.sourceAttributePath):
                path = str(path_node)
                existing = self.attribute_to_property.get(path)
                if existing is not None and existing != prop:
                    raise ValueError(
                        f"Duplicate ontology properties for sourceAttributePath {path!r}: "
                        f"{existing} and {prop}"
                    )
                self.attribute_to_property[path] = prop
                self.attribute_property_kind[path] = (
                    "object" if prop in object_props else "datatype"
                )

        # Resolve datatype ranges. For datatype owl:oneOf ranges that do not
        # also declare an explicit XSD datatype (for example the CGM comparator),
        # infer the literal datatype from the enumeration; plain literals are
        # represented as xsd:string.
        self.attribute_range: dict[str, URIRef | None] = {}
        self.attribute_allowed_literals: dict[str, frozenset[str]] = {}
        for path, prop in self.attribute_to_property.items():
            ranges = list(ontology_graph.objects(prop, RDFS.range))
            if prop not in datatype_props:
                self.attribute_range[path] = None
                continue

            explicit_ranges = [r for r in ranges if isinstance(r, URIRef)]
            datatype: URIRef | None = explicit_ranges[0] if explicit_ranges else None
            allowed_literals: list[Literal] = []

            for range_node in ranges:
                members = self._one_of_members(range_node)
                if members and all(isinstance(x, Literal) for x in members):
                    literal_members = [x for x in members if isinstance(x, Literal)]
                    allowed_literals.extend(literal_members)
                    if datatype is None:
                        member_datatypes = {x.datatype for x in literal_members if x.datatype}
                        datatype = (
                            next(iter(member_datatypes))
                            if len(member_datatypes) == 1
                            else XSD.string
                        )

            self.attribute_range[path] = datatype
            if allowed_literals:
                self.attribute_allowed_literals[path] = frozenset(
                    str(x) for x in allowed_literals
                )

        # Controlled object-valued attributes resolve source values to existing
        # ontology NamedIndividuals. Keep exact source lexical values: any new or
        # unexpected value is reported rather than silently minting a new URI.
        self.controlled_individuals: dict[str, dict[str, URIRef]] = {}
        self.controlled_value_ambiguities: dict[str, set[str]] = {}
        object_attribute_paths = {
            path
            for path, kind in self.attribute_property_kind.items()
            if kind == "object"
        }
        for individual in ontology_graph.subjects(RDF.type, OWL.NamedIndividual):
            if not isinstance(individual, URIRef):
                continue
            values = list(ontology_graph.objects(individual, EX.sourceValue))
            if not values:
                continue
            for path_node in ontology_graph.objects(individual, EX.sourceAttributePath):
                path = str(path_node)
                if path not in object_attribute_paths:
                    continue
                mapping = self.controlled_individuals.setdefault(path, {})
                for value in values:
                    key = str(value).strip()
                    existing = mapping.get(key)
                    if existing is not None and existing != individual:
                        self.controlled_value_ambiguities.setdefault(path, set()).add(key)
                        mapping.pop(key, None)
                    elif key not in self.controlled_value_ambiguities.get(path, set()):
                        mapping[key] = individual

        self.object_properties: list[ObjectPropertySpec] = []
        for prop in object_props:
            self.object_properties.append(
                ObjectPropertySpec(
                    iri=prop,
                    domains=tuple(ontology_graph.objects(prop, RDFS.domain)),
                    ranges=tuple(ontology_graph.objects(prop, RDFS.range)),
                    source_paths=tuple(
                        str(x) for x in ontology_graph.objects(prop, EX.sourceRelationshipPath)
                    ),
                )
            )

        self.parents: dict[URIRef, set[URIRef]] = {}
        for child, parent in ontology_graph.subject_objects(RDFS.subClassOf):
            if isinstance(child, URIRef) and isinstance(parent, URIRef):
                self.parents.setdefault(child, set()).add(parent)

        self._ancestor_cache: dict[URIRef, set[URIRef]] = {}

    def _one_of_members(self, range_node: Any) -> list[Any]:
        """Return members of an owl:oneOf RDF list, or [] when absent."""
        head = self.graph.value(range_node, OWL.oneOf)
        if head is None:
            return []
        result: list[Any] = []
        seen: set[Any] = set()
        node = head
        while node is not None and node != RDF.nil:
            if node in seen:
                raise ValueError("Cyclic RDF list encountered in owl:oneOf")
            seen.add(node)
            first = self.graph.value(node, RDF.first)
            if first is None:
                break
            result.append(first)
            node = self.graph.value(node, RDF.rest)
        return result

    def is_object_attribute(self, path: str) -> bool:
        return self.attribute_property_kind.get(path) == "object"

    def resolve_controlled_individual(self, path: str, value: Any) -> URIRef | None:
        return self.controlled_individuals.get(path, {}).get(safe_text(value))

    def ancestors(self, cls: URIRef) -> set[URIRef]:
        if cls in self._ancestor_cache:
            return self._ancestor_cache[cls]
        result: set[URIRef] = set()
        stack = list(self.parents.get(cls, set()))
        while stack:
            parent = stack.pop()
            if parent in result:
                continue
            result.add(parent)
            stack.extend(self.parents.get(parent, set()))
        self._ancestor_cache[cls] = result
        return result

    def class_matches(self, actual: URIRef, expected: URIRef) -> bool:
        return actual == expected or expected in self.ancestors(actual)


# -----------------------------------------------------------------------------
# Canonical schema index
# -----------------------------------------------------------------------------

@dataclass
class CanonicalView:
    canonical_table: str
    rename_map: dict[str, str]        # raw source column -> canonical column
    contextual_values: dict[str, Any]
    canonical_columns: set[str]


class CanonicalSchemaIndex:
    def __init__(self, canonical_schema: dict[str, Any]):
        self.entities = {
            x["canonical_table"]: x
            for x in canonical_schema["canonical_entities"]
        }
        self.source_views: dict[tuple[str, str], list[CanonicalView]] = {}

        for entity in canonical_schema["canonical_entities"]:
            canonical_table = entity["canonical_table"]

            source_pairs: set[tuple[str, str]] = set()
            for dataset, tables in entity.get("source_tables", {}).items():
                for table in tables:
                    source_pairs.add((dataset.upper(), table))

            canonical_columns = {
                c["canonical_column"] for c in entity.get("canonical_columns", [])
            }
            canonical_columns |= {
                c["canonical_attribute"] for c in entity.get("contextual_attributes", [])
            }

            for dataset, source_table in source_pairs:
                rename_map: dict[str, str] = {}
                for col in entity.get("canonical_columns", []):
                    canonical_col = col["canonical_column"]
                    for src in col.get("source_columns", []):
                        if (
                            src.get("dataset", "").upper() == dataset
                            and src.get("table") == source_table
                        ):
                            rename_map[src["column"]] = canonical_col

                contextual_values: dict[str, Any] = {}
                for ctx in entity.get("contextual_attributes", []):
                    value = ctx.get("default_value")
                    for assignment in ctx.get("assignments", []):
                        if (
                            assignment.get("dataset", "").upper() == dataset
                            and assignment.get("table") == source_table
                        ):
                            value = assignment.get("value")
                            break
                    contextual_values[ctx["canonical_attribute"]] = value

                view = CanonicalView(
                    canonical_table=canonical_table,
                    rename_map=rename_map,
                    contextual_values=contextual_values,
                    canonical_columns=canonical_columns,
                )
                self.source_views.setdefault((dataset, source_table), []).append(view)

    def canonicalize_row(
        self,
        raw_row: pd.Series,
        view: CanonicalView,
    ) -> dict[str, Any]:
        row: dict[str, Any] = {}
        for raw_col, canonical_col in view.rename_map.items():
            if raw_col in raw_row.index:
                row[canonical_col] = raw_row[raw_col]
        row.update(view.contextual_values)
        return row


# -----------------------------------------------------------------------------
# Conceptual attribute rules
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class AttributeRule:
    canonical_table: str
    entity_name: str
    attribute_name: str
    path: str
    property_iri: URIRef
    datatype: URIRef | None
    is_object_property: bool
    source_columns: tuple[str, ...]


class ConceptualSchemaIndex:

    def __init__(
        self,
        conceptual_schema: list[dict[str, Any]],
        canonical_index: CanonicalSchemaIndex,
        ontology: OntologyIndex,
        report: MappingReport,
    ):
        self.rules_by_table: dict[str, list[AttributeRule]] = {}
        self.rules_by_entity_table: dict[tuple[str, str], list[AttributeRule]] = {}

        for entity in conceptual_schema:
            entity_name = entity["entity_name"]
            for attr in entity.get("conceptual_attributes", []):
                attribute_name = attr["attribute_name"]
                path = f"{entity_name}.{attribute_name}"
                prop = ontology.attribute_to_property.get(path)
                if prop is None:
                    report.missing_ontology_paths.append(path)
                    continue

                declared_sources = attr.get("source_attributes") or [attribute_name]
                for canonical_table in attr.get("source_entities", []):
                    canonical_entity = canonical_index.entities.get(canonical_table)
                    if canonical_entity is None:
                        continue

                    available = {
                        c["canonical_column"]
                        for c in canonical_entity.get("canonical_columns", [])
                    }
                    available |= {
                        c["canonical_attribute"]
                        for c in canonical_entity.get("contextual_attributes", [])
                    }
                    source_columns = tuple(x for x in declared_sources if x in available)
                    if not source_columns:
                        continue

                    rule = AttributeRule(
                        canonical_table=canonical_table,
                        entity_name=entity_name,
                        attribute_name=attribute_name,
                        path=path,
                        property_iri=prop,
                        datatype=ontology.attribute_range.get(path),
                        is_object_property=ontology.is_object_attribute(path),
                        source_columns=source_columns,
                    )
                    self._add_rule(rule)

        # Compatibility layer for the hand-corrected ontology. This lets the
        # mapper work with either the previous conceptual JSON or a manually
        # corrected JSON, without inventing ontology semantics. Rules are only
        # added when the exact sourceAttributePath exists in the ontology.
        self._ensure_derived_rule(
            canonical_index, ontology,
            canonical_table="Medication",
            entity_name="Medication Treatment Timeline",
            attribute_name="MedicationStartTimingCategory",
            source_columns=("MedStartTrtCat",),
        )

    def _add_rule(self, rule: AttributeRule) -> None:
        key = (rule.canonical_table, rule.entity_name)
        existing = self.rules_by_entity_table.get(key, [])
        if any(x.path == rule.path for x in existing):
            return
        self.rules_by_table.setdefault(rule.canonical_table, []).append(rule)
        self.rules_by_entity_table.setdefault(key, []).append(rule)

    def _ensure_derived_rule(
        self,
        canonical_index: CanonicalSchemaIndex,
        ontology: OntologyIndex,
        *,
        canonical_table: str,
        entity_name: str,
        attribute_name: str,
        source_columns: tuple[str, ...],
    ) -> None:
        path = f"{entity_name}.{attribute_name}"
        prop = ontology.attribute_to_property.get(path)
        if prop is None:
            return

        canonical_entity = canonical_index.entities.get(canonical_table)
        if canonical_entity is None:
            return

        available = {
            c["canonical_column"]
            for c in canonical_entity.get("canonical_columns", [])
        }
        available |= {
            c["canonical_attribute"]
            for c in canonical_entity.get("contextual_attributes", [])
        }
        usable = tuple(c for c in source_columns if c in available)
        if not usable:
            return

        self._add_rule(AttributeRule(
            canonical_table=canonical_table,
            entity_name=entity_name,
            attribute_name=attribute_name,
            path=path,
            property_iri=prop,
            datatype=ontology.attribute_range.get(path),
            is_object_property=ontology.is_object_attribute(path),
            source_columns=usable,
        ))


# -----------------------------------------------------------------------------
# Identity resolution
# -----------------------------------------------------------------------------

IDENTITY_CANDIDATES: dict[str, list[tuple[str, ...]]] = {
    normalize_entity_key("Participant"): [("PtID",)],
    # Study Visit identity is authoritative only when the explicit source
    # visit identifier is present. PtID + Visit is descriptive/fallback
    # crosswalk information and must never be treated as an explicit key,
    # because labels such as "Unscheduled" can legitimately repeat.
    normalize_entity_key("Study Visit"): [
        ("ParentLoginVisitID",),
    ],
    # Adverse event references use the verified general-event crosswalk below.
    # BolusID is a pump-log identifier, not a unique delivery-record key.
    normalize_entity_key("Device Identification"): [("SourceDeviceID",), ("DevSerialNumber",)],
    # A source record that evidences diabetes can be represented as the
    # conceptual "Diabetes" entity.  The ontology maps that sourceEntityName
    # to the specific :Type1Diabetes class. PtID provides a stable identity
    # across the MedicalCondition and Screening records for that participant.
    normalize_entity_key("Diabetes"): [("PtID",)],
}


class IdentityResolver:
    def __init__(self, resource_ns: Namespace = RES):
        self.resource_ns = resource_ns
        # One entry per source record, including duplicates: only one target
        # record with the same participant can establish shared event identity.
        self.adverse_event_by_parent: dict[tuple[str, str], list[tuple[str | None, URIRef]]] = {}
        self.study_visit_by_parent_id: dict[tuple[str, str], URIRef] = {}
        self.study_visit_by_label: dict[tuple[str, str, str], URIRef] = {}
        # A label fallback is disabled as soon as the same
        # (dataset, PtID, Visit) is observed with more than one explicit
        # ParentLoginVisitID. This prevents repeated labels such as
        # "Unscheduled" from collapsing distinct visits.
        self.ambiguous_study_visit_labels: dict[
            tuple[str, str, str], set[URIRef]
        ] = {}

    @staticmethod
    def _visit_label(value: Any) -> str:
        return re.sub(r"\s+", " ", safe_text(value)).strip().lower()

    def _study_visit_uri_from_parent(self, dataset: str, parent_id: Any) -> URIRef:
        dataset_suffix = dataset.strip().upper()
        scoped_key = f"{safe_text(parent_id)}_{dataset_suffix}"
        return URIRef(
            str(self.resource_ns)
            + quote("Study Visit", safe="")
            + "/"
            + quote(scoped_key, safe="")
        )

    def register_study_visit_crosswalk(
        self, canonical_row: dict[str, Any], dataset: str
    ) -> tuple[bool, dict[str, Any] | None]:
        """Register a label-to-ID bridge without allowing label collisions.

        ParentLoginVisitID is the authoritative visit identity. PtID + Visit
        is retained only as a fallback bridge for rows where the explicit
        visit ID is absent. If one label points to multiple explicit visit
        IDs, that fallback key is permanently disabled.
        """
        parent_id = canonical_row.get("ParentLoginVisitID")
        ptid = canonical_row.get("PtID")
        visit = canonical_row.get("Visit")
        if is_missing(visit):
            visit = canonical_row.get("visit")
        if is_missing(parent_id) or is_missing(ptid) or is_missing(visit):
            return False, None

        ds = dataset.strip().upper()
        parent_key = (ds, safe_text(parent_id))
        label_key = (ds, safe_text(ptid), self._visit_label(visit))
        canonical_uri = self._study_visit_uri_from_parent(dataset, parent_id)

        # The explicit ID always registers and always resolves to itself.
        self.study_visit_by_parent_id[parent_key] = canonical_uri

        # Once ambiguous, a label key can never be used for merging again.
        ambiguous = self.ambiguous_study_visit_labels.get(label_key)
        if ambiguous is not None:
            ambiguous.add(canonical_uri)
            return True, None

        existing = self.study_visit_by_label.get(label_key)
        if existing is None:
            self.study_visit_by_label[label_key] = canonical_uri
            return True, None

        if existing == canonical_uri:
            return True, None

        # Same PtID + Visit label points to distinct explicit visit IDs.
        # This is not an identity conflict: it proves that the label is not
        # unique. Disable this fallback and keep the explicit IDs separate.
        self.study_visit_by_label.pop(label_key, None)
        self.ambiguous_study_visit_labels[label_key] = {existing, canonical_uri}
        return True, {
            "dataset": ds,
            "ptid": safe_text(ptid),
            "visit": safe_text(visit),
            "visit_uris": sorted([str(existing), str(canonical_uri)]),
            "action": "PtID+Visit fallback disabled; ParentLoginVisitID remains authoritative",
        }

    def resolve_study_visit_uri(
        self, canonical_row: dict[str, Any], dataset: str
    ) -> URIRef | None:
        ds = dataset.strip().upper()
        parent_id = canonical_row.get("ParentLoginVisitID")
        if not is_missing(parent_id):
            # Explicit source identity is authoritative even if this row was
            # not encountered during crosswalk pre-registration.
            return self._study_visit_uri_from_parent(dataset, parent_id)

        ptid = canonical_row.get("PtID")
        visit = canonical_row.get("Visit")
        if is_missing(visit):
            visit = canonical_row.get("visit")
        if not is_missing(ptid) and not is_missing(visit):
            label_key = (ds, safe_text(ptid), self._visit_label(visit))
            if label_key in self.ambiguous_study_visit_labels:
                return None
            return self.study_visit_by_label.get(label_key)
        return None

    def resolve_adverse_event_uri(
        self, canonical_row: dict[str, Any], dataset: str
    ) -> URIRef | None:
        ref = canonical_row.get("ParentLoginIDAdvEvent")
        pt = canonical_row.get("PtID")
        if is_missing(ref) or is_missing(pt):
            return None
        matches = self.adverse_event_by_parent.get(
            (dataset.strip().upper(), safe_text(ref)), []
        )
        if len(matches) == 1 and matches[0][0] == safe_text(pt):
            return matches[0][1]
        return None

    def has_explicit_identity(
        self,
        entity_name: str,
        canonical_row: dict[str, Any],
    ) -> bool:
        """Return True only when a configured identity key is present.

        This is used for relationship anchors such as Participant and
        StudyVisit.  It deliberately does not use the row-scoped fallback,
        because an anchor must not be invented without a real source key.
        """
        for columns in IDENTITY_CANDIDATES.get(normalize_entity_key(entity_name), []):
            values = [canonical_row.get(c) for c in columns]
            if values and all(not is_missing(v) for v in values):
                return True
        return False

    def make_uri(
        self,
        entity_name: str,
        canonical_row: dict[str, Any],
        dataset: str,
        source_table: str,
        canonical_table: str,
        row_index: Any,
        suffix: str | None = None,
    ) -> URIRef:
        # Every RDF resource identifier is visibly source-scoped.  The final
        # identifier segment always ends in _PEDAP or _SENCE (or the upper-case
        # dataset token supplied by the caller).  The original source ID itself
        # is never modified in the source/canonical data; only the RDF URI is.
        dataset_suffix = dataset.strip().upper()

        # MealExerciseLog has one source record per logged session. Its
        # superclass attributes (session date/type) and meal/exercise attributes
        # describe that same record, not independently identified individuals.
        # Reuse the Lifestyle Log source-record IRI while preserving the original
        # class assertions in _map_canonical_row. A combined meal/exercise session
        # can retain both recorded subclass types on the same record; do not
        # synthesize a subclass or an absent attribute from the session type.
        if (
            canonical_table == "MealExerciseLog"
            and suffix is None
            and entity_name in {"Meal Log Entry", "Exercise Log Entry"}
        ):
            entity_name = "Lifestyle Log"

        # A HbA1cTest row denotes one test event/status record. Keep the
        # existing HbA1c Measurement IRI for the inherited laboratory draw
        # date and the HbA1c-specific attributes of that same record.
        # STASampleResult remains independent: no cross-table matching or
        # new central-lab result provenance is inferred here.
        if (
            canonical_table == "HbA1cTest"
            and suffix is None
            and entity_name == "Laboratory Measurement"
        ):
            entity_name = "HbA1c Measurement"

        # VisitClinicalData pump settings share a documented source line
        # index (1-10). The CHO ratio and correction factor are subclasses
        # of the configuration for that line, not separately identified
        # records. Reuse the existing configuration segment IRI. Retain
        # the original explicit types and values; do not infer missing
        # time components, ratios or correction factors.
        if (
            canonical_table == "VisitClinicalData"
            and entity_name in {
                "Insulin Bolus Pump CHO Ratio",
                "Insulin Bolus Pump Correction Factor",
            }
            and suffix is not None
            and re.fullmatch(r"line-(?:[1-9]|10)", suffix)
        ):
            entity_name = "Insulin Bolus Pump Configuration"
            suffix = "segment-" + suffix[len("line-"):]

        if normalize_entity_key(entity_name) == normalize_entity_key("Study Visit") and suffix is None:
            resolved_visit = self.resolve_study_visit_uri(canonical_row, dataset)
            if resolved_visit is not None:
                return resolved_visit
            # No explicit ParentLoginVisitID and no unique crosswalk bridge:
            # do not fall back to PtID + Visit, because repeated visit labels
            # are not identities. Continue to the normal row-scoped fallback
            # below so distinct source rows remain distinct.

        # Keep existing general-event IRIs. Verified PEDAP specialized event
        # references resolve to the actual general record, not its login ID
        # interpreted as a RecID. Unresolved specialized records stay separate.
        if (
            suffix is None and dataset_suffix == "PEDAP"
            and source_table in {"PEDAPDiabDKAEvent", "PEDAPDiabHypoEvent", "PEDAPDeviceIssue"}
            and entity_name in {"Adverse Event", "Diabetic Ketoacidosis Event", "Hypoglycemic Event"}
            and canonical_table != "AdverseEvent"
        ):
            resolved_event = self.resolve_adverse_event_uri(canonical_row, dataset)
            if resolved_event is not None:
                return resolved_event
            # The specialized record itself still denotes an adverse event.
            # Keep its recorded reference attribute on that row's event IRI,
            # rather than inventing a second general event when the reference
            # cannot be resolved. Preserve the specialized fallback identity.
            if entity_name == "Adverse Event":
                entity_name = {
                    "PEDAPDiabDKAEvent": "Diabetic Ketoacidosis Event",
                    "PEDAPDiabHypoEvent": "Hypoglycemic Event",
                }.get(source_table, entity_name)

        # RecID is table-local. Keep the existing identity for general events.
        if (
            normalize_entity_key(entity_name) == normalize_entity_key("Adverse Event")
            and canonical_table == "AdverseEvent"
            and not is_missing(canonical_row.get("RecID"))
        ):
            key = safe_text(canonical_row.get("RecID"))
            if suffix:
                return URIRef(
                    str(self.resource_ns)
                    + quote(entity_name, safe="")
                    + "/"
                    + quote(key, safe="")
                    + "/"
                    + quote(f"{suffix}_{dataset_suffix}", safe="")
                )
            return URIRef(
                str(self.resource_ns)
                + quote(entity_name, safe="")
                + "/"
                + quote(f"{key}_{dataset_suffix}", safe="")
            )

        for columns in IDENTITY_CANDIDATES.get(normalize_entity_key(entity_name), []):
            values = [canonical_row.get(c) for c in columns]
            if all(not is_missing(v) for v in values):
                key = "|".join(safe_text(v) for v in values)
                if suffix:
                    # Example: .../Participant/123/segment-1_PEDAP
                    return URIRef(
                        str(self.resource_ns)
                        + quote(entity_name, safe="")
                        + "/"
                        + quote(key, safe="")
                        + "/"
                        + quote(f"{suffix}_{dataset_suffix}", safe="")
                    )
                # Example: .../Participant/123_PEDAP
                return URIRef(
                    str(self.resource_ns)
                    + quote(entity_name, safe="")
                    + "/"
                    + quote(f"{key}_{dataset_suffix}", safe="")
                )

        # Default row-scoped identity. RecID is preferred where available.
        rec_id = canonical_row.get("RecID")
        if is_missing(rec_id):
            row_token = str(row_index)
        else:
            row_token = safe_text(rec_id)

        # Preserve the static DeviceUploads IRI for the documented reference
        # from SENCE.DeviceCGM. Do not copy or alter the source record itself.
        identity_table = source_table
        if (
            entity_name == "Device Data Upload" and dataset_suffix == "SENCE"
            and source_table == "DeviceCGM" and canonical_table == "CGM_Readings"
            and suffix == "upload-context"
            and not is_missing(canonical_row.get("ParentNDeviceUploadsID"))
        ):
            identity_table = "DeviceUploads"
            row_token = safe_text(canonical_row["ParentNDeviceUploadsID"])
        if entity_name == "Insulin Bolus Delivery":
            # RecID is reused in the bolus source. The verified source row
            # index identifies the record without merging clinical values.
            row_token = "row:" + str(row_index)
        raw = f"{dataset}|{identity_table}|{row_token}|{entity_name}"
        digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        base = (
            str(self.resource_ns)
            + quote(entity_name, safe="")
            + "/"
            + digest
        )
        if suffix:
            # Example: .../<hash>/time-0030_SENCE
            return URIRef(base + "/" + quote(f"{suffix}_{dataset_suffix}", safe=""))
        # Example: .../<hash>_SENCE
        return URIRef(base + f"_{dataset_suffix}")


# -----------------------------------------------------------------------------
# properties on that core entity happen to be empty.  This preserves the old
# mapper's row-grain semantics without instantiating grouping superclasses.
ROW_GRAIN_CORE_ENTITY_BY_CANONICAL_TABLE: dict[str, tuple[str, ...]] = {
    "DeviceIssue": ("Device Issue",),
    "AdverseEvent": ("Adverse Event",),
    "HypoglycemiaEvent": ("Hypoglycemic Event",),
    "DiabeticKetoacidosisEvent": ("Diabetic Ketoacidosis Event",),
    "Medication": ("Medication",),
    "HbA1cTest": ("HbA1c Measurement",),
}


# -----------------------------------------------------------------------------
# Main mapper
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class RowInstance:
    entity_name: str
    class_iri: URIRef
    subject: URIRef


class PropertyMatrixBackend:
    """Subject-oriented assertion store for direct Property Matrix population."""

    def __init__(self):
        self.records: dict[URIRef, dict[URIRef, set[Any]]] = {}
        self._assertion_count = 0

    def add(self, triple):
        subject, predicate, obj = triple
        objects = self.records.setdefault(subject, {}).setdefault(predicate, set())
        if obj not in objects:
            objects.add(obj)
            self._assertion_count += 1
        return self

    def __contains__(self, triple):
        subject, predicate, obj = triple
        return obj in self.records.get(subject, {}).get(predicate, ())

    def __len__(self):
        return self._assertion_count


class OntologyDataMapper:
    def __init__(
        self,
        canonical_schema: dict[str, Any],
        conceptual_schema: list[dict[str, Any]],
        ontology_graph: Graph,
        *,
        partial_date_policy: str = "skip",
    ):
        if partial_date_policy not in {"skip", "first_day"}:
            raise ValueError("partial_date_policy must be 'skip' or 'first_day'")

        self.partial_date_policy = partial_date_policy
        self.report = MappingReport()
        self.ontology = OntologyIndex(ontology_graph)
        self.canonical = CanonicalSchemaIndex(canonical_schema)
        self.conceptual = ConceptualSchemaIndex(
            conceptual_schema,
            self.canonical,
            self.ontology,
            self.report,
        )
        self.identity = IdentityResolver()
        self._active_identity_context: dict[str, Any] = {}
        self._diabetes_participants: set[tuple[str, str]] = set()

    @classmethod
    def from_files(
        cls,
        canonical_schema_path: str | Path,
        conceptual_schema_path: str | Path,
        ontology_path: str | Path,
        **kwargs: Any,
    ) -> "OntologyDataMapper":
        with open(canonical_schema_path, encoding="utf-8") as f:
            canonical_schema = json.load(f)
        with open(conceptual_schema_path, encoding="utf-8") as f:
            conceptual_schema = json.load(f)
        ontology_graph = Graph()
        ontology_graph.parse(str(ontology_path), format="turtle")
        return cls(canonical_schema, conceptual_schema, ontology_graph, **kwargs)

    def _rules_for_entity(
        self,
        canonical_table: str,
        entity_name: str,
    ) -> dict[str, AttributeRule]:
        """Return conceptual attribute rules keyed by attribute name."""
        return {
            rule.attribute_name: rule
            for rule in self.conceptual.rules_by_entity_table.get(
                (canonical_table, entity_name), []
            )
        }

    def _identity_row(self, canonical_row: dict[str, Any]) -> dict[str, Any]:
        merged = dict(self._active_identity_context)
        merged.update({k: v for k, v in canonical_row.items() if not is_missing(v)})
        return merged

    def _prepare_identity_crosswalks(
        self, tables: dict[tuple[str, str], pd.DataFrame]
    ) -> None:
        """Pre-register Study Visit aliases from rows carrying both ID forms."""
        for (dataset_raw, source_table), df in tables.items():
            dataset = dataset_raw.upper()
            views = self.canonical.source_views.get((dataset, source_table), [])
            bridge_views = []
            for view in views:
                mapped = set(view.rename_map.values())
                if (
                    "PtID" in mapped
                    and "ParentLoginVisitID" in mapped
                    and ("Visit" in mapped or "visit" in mapped)
                ):
                    bridge_views.append(view)
            if not bridge_views:
                continue

            for _, raw_row in df.iterrows():
                for view in bridge_views:
                    canonical_row = self.canonical.canonicalize_row(raw_row, view)
                    registered, ambiguity = self.identity.register_study_visit_crosswalk(
                        canonical_row, dataset
                    )
                    if registered:
                        self.report.visit_crosswalks_registered += 1
                    if ambiguity is not None:
                        self.report.ambiguous_visit_fallbacks.append(ambiguity)

    @staticmethod
    def _screening_diabetes_evidence(row: dict[str, Any]) -> bool:
        return (
            any(not is_missing(row.get(k)) for k in ("DiagDt", "DiagAge"))
            or any(is_active_flag(row.get(k)) for k in ("DiagDtUnk", "DiagAgeUnk"))
        )

    def _prepare_source_evidence(self, tables: dict[tuple[str, str], pd.DataFrame]) -> None:
        """Index source-backed diabetes evidence and verified PEDAP AE keys.

        ParentLoginID is the canonical name of PEDAPAdvEvent.ParentLogInID.
        The source diagnostics established that ParentLoginIDAdvEvent points
        to this field, not to the general record's RecID. Keep every candidate
        row so duplicates cannot be mistaken for a unique target.
        """
        self._diabetes_participants.clear()
        self.identity.adverse_event_by_parent.clear()
        for (dataset_raw, source_table), df in tables.items():
            dataset = dataset_raw.strip().upper()
            views = [v for v in self.canonical.source_views.get((dataset, source_table), [])
                     if v.canonical_table in {"Screening", "MedicalCondition", "AdverseEvent"}]
            for view in views:
                for row_index, raw in df.iterrows():
                    row = self.canonical.canonicalize_row(raw, view)
                    pt = row.get("PtID")
                    if view.canonical_table == "AdverseEvent":
                        parent = row.get("ParentLoginID")
                        if dataset == "PEDAP" and source_table == "PEDAPAdvEvent" and not is_missing(parent):
                            subject = self.identity.make_uri(
                                "Adverse Event", row, dataset, source_table,
                                "AdverseEvent", row_index,
                            )
                            self.identity.adverse_event_by_parent.setdefault(
                                (dataset, safe_text(parent)), []
                            ).append((None if is_missing(pt) else safe_text(pt), subject))
                    elif not is_missing(pt) and (
                        (view.canonical_table == "Screening" and self._screening_diabetes_evidence(row))
                        or self._is_type1_diabetes_record(view.canonical_table, "Medical Condition", row)
                    ):
                        self._diabetes_participants.add((dataset, safe_text(pt)))

    def _materialize_row_grain_core_instances(
        self,
        graph: Graph | PropertyMatrixBackend,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
        source_table: str,
        row_index: Any,
        existing_instances: list[RowInstance],
    ) -> list[RowInstance]:
        """Create evidence-backed core instances from canonical row grain."""
        created: list[RowInstance] = []
        existing_names = {x.entity_name for x in existing_instances}
        for entity_name in ROW_GRAIN_CORE_ENTITY_BY_CANONICAL_TABLE.get(
            canonical_table, ()
        ):
            if entity_name in existing_names:
                continue
            class_iri = self.ontology.entity_to_class.get(entity_name)
            if class_iri is None:
                continue
            subject = self.identity.make_uri(
                entity_name,
                self._identity_row(canonical_row),
                dataset,
                source_table,
                canonical_table,
                row_index,
            )
            was_new = (subject, RDF.type, class_iri) not in graph
            graph.add((subject, RDF.type, class_iri))
            if was_new:
                self.report.individuals_created += 1
                self.report.structural_individuals_created += 1
            created.append(RowInstance(entity_name, class_iri, subject))
            existing_names.add(entity_name)
        return created

    def _apply_semantic_row_typing(
        self,
        graph: Graph | PropertyMatrixBackend,
        canonical_row: dict[str, Any],
        canonical_table: str,
        instances: list[RowInstance],
    ) -> list[RowInstance]:
        """Apply safe source-value-driven subclass typing from the old mapper."""
        if canonical_table != "STASampleResult":
            return []
        result_name = canonical_row.get("ResultName")
        if is_missing(result_name):
            return []
        name = safe_text(result_name).strip().lower()
        if not (
            name in {"glyhb", "hba1c", "a1c"}
            or "hba1c" in name
            or "hemoglobin a1c" in name
            or "glycated hemoglobin" in name
        ):
            return []

        lab_class = self.ontology.entity_to_class.get("Laboratory Measurement")
        hba1c_class = self.ontology.entity_to_class.get("HbA1c Measurement")
        if lab_class is None or hba1c_class is None:
            return []

        added: list[RowInstance] = []
        for inst in instances:
            if not self.ontology.class_matches(inst.class_iri, lab_class):
                continue
            if (inst.subject, RDF.type, hba1c_class) not in graph:
                graph.add((inst.subject, RDF.type, hba1c_class))
                self.report.semantic_types_added += 1
            added.append(RowInstance("HbA1c Measurement", hba1c_class, inst.subject))
        return added

    def _term_for_rule(
        self,
        value: Any,
        rule: AttributeRule,
        *,
        canonical_table: str,
    ) -> tuple[Any, bool] | None:
        """Convert one conceptual value to an RDF term.

        Returns (term, is_object_assertion). Controlled object attributes are
        resolved only to ontology NamedIndividuals; datatype owl:oneOf values
        are validated against the ontology enumeration.
        """
        if rule.is_object_property:
            target = self.ontology.resolve_controlled_individual(rule.path, value)
            if target is None:
                self.report.unresolved_controlled_values.append({
                    "canonical_table": canonical_table,
                    "path": rule.path,
                    "value": safe_text(value),
                    "known_values": sorted(
                        self.ontology.controlled_individuals.get(rule.path, {}).keys()
                    ),
                    "ambiguous_values": sorted(
                        self.ontology.controlled_value_ambiguities.get(rule.path, set())
                    ),
                })
                return None
            return target, True

        allowed = self.ontology.attribute_allowed_literals.get(rule.path)
        if allowed is not None and safe_text(value) not in allowed:
            self.report.invalid_enumerated_literals.append({
                "canonical_table": canonical_table,
                "path": rule.path,
                "value": safe_text(value),
                "allowed_values": sorted(allowed),
            })
            return None

        try:
            return literal_for(value, rule.datatype), False
        except Exception as exc:
            self.report.conversion_errors.append({
                "canonical_table": canonical_table,
                "path": rule.path,
                "value": repr(value),
                "datatype": str(rule.datatype) if rule.datatype else None,
                "error": str(exc),
            })
            return None

    def _create_expanded_instance(
        self,
        graph: Graph | PropertyMatrixBackend,
        *,
        entity_name: str,
        class_iri: URIRef,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
        source_table: str,
        row_index: Any,
        suffix: str,
        attribute_values: dict[str, Any],
    ) -> RowInstance | None:
        """Materialize one wide-to-long child instance and its attributes."""
        rules = self._rules_for_entity(canonical_table, entity_name)
        assertions: list[tuple[URIRef, Any, bool]] = []

        for attribute_name, value in attribute_values.items():
            if is_missing(value):
                continue
            rule = rules.get(attribute_name)
            if rule is None:
                continue
            converted = self._term_for_rule(
                value, rule, canonical_table=canonical_table
            )
            if converted is None:
                continue
            term, is_object = converted
            assertions.append((rule.property_iri, term, is_object))

        if not assertions:
            return None

        subject = self.identity.make_uri(
            entity_name,
            self._identity_row(canonical_row),
            dataset,
            source_table,
            canonical_table,
            row_index,
            suffix=suffix,
        )
        was_new = (subject, RDF.type, class_iri) not in graph
        graph.add((subject, RDF.type, class_iri))
        if was_new:
            self.report.individuals_created += 1

        for prop, term, is_object in assertions:
            before = len(graph)
            graph.add((subject, prop, term))
            if len(graph) > before:
                if is_object:
                    self.report.object_assertions += 1
                else:
                    self.report.datatype_assertions += 1

        return RowInstance(entity_name, class_iri, subject)

    def _map_medication_medical_conditions(
        self,
        graph: Graph | PropertyMatrixBackend,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
        source_table: str,
        row_index: Any,
        entity_name: str,
        class_iri: URIRef,
    ) -> list[RowInstance]:
        """
        Expand MedicalCondition1 / MedicalCondition2 from a Medication row
        into separate Medical Condition RDF individuals.

        MedicalCondition1 pairs with PreExist1.
        MedicalCondition2 pairs with PreExist2.
        """
        instances: list[RowInstance] = []

        for idx in (1, 2):

            condition = canonical_row.get(
                f"MedicalCondition{idx}"
            )

            preexisting_id = canonical_row.get(
                f"PreExist{idx}"
            )

            if (
                is_missing(condition)
                and is_missing(preexisting_id)
            ):
                continue

            attributes: dict[str, Any] = {}

            if not is_missing(condition):
                attributes["MedicalCondition"] = condition

            if not is_missing(preexisting_id):
                attributes[
                    "Pre-existing Condition Identifier"
                ] = preexisting_id

            inst = self._create_expanded_instance(
                graph,
                entity_name=entity_name,
                class_iri=class_iri,
                canonical_row=canonical_row,
                canonical_table=canonical_table,
                dataset=dataset,
                source_table=source_table,
                row_index=row_index,
                suffix=f"medical-condition-{idx}",
                attribute_values=attributes,
            )

            if inst is not None:
                instances.append(inst)

        return instances

    def _map_wide_to_long_entity(
        self,
        graph: Graph | PropertyMatrixBackend,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
        source_table: str,
        row_index: Any,
        entity_name: str,
        class_iri: URIRef,
    ) -> list[RowInstance]:
        """Expand known numbered/time-coded source columns into RDF instances."""
        instances: list[RowInstance] = []

        if normalize_entity_key(entity_name) == normalize_entity_key("Insulin Bolus Pump CHO Ratio"):
            for idx in range(1, 11):
                value = canonical_row.get(f"CHORatio{idx}")
                if is_missing(value):
                    continue
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"line-{idx}",
                    attribute_values={
                        "CHO_Ratio_Index": idx,
                        "CHO_Ratio_Value": value,
                    },
                )
                if inst is not None:
                    instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Insulin Bolus Pump Correction Factor"):
            for idx in range(1, 11):
                value = canonical_row.get(f"CorrFactor{idx}")
                if is_missing(value):
                    continue
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"line-{idx}",
                    attribute_values={
                        "correction_factor_line_index": idx,
                        "correction_factor_value": value,
                    },
                )
                if inst is not None:
                    instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Basal Rate Schedule"):
            # Each populated InsBasalHHMM source column represents one
            # schedule point/interval.  The HHMM suffix is the clock time and
            # the cell value is the basal rate.  They must be asserted on the
            # same RDF individual so their pairing is explicit.
            for column, value in canonical_row.items():
                match = re.fullmatch(r"InsBasal(\d{4})", column)
                if match is None or is_missing(value):
                    continue

                token = match.group(1)
                try:
                    interval_start = basal_schedule_time_from_column(column)
                except Exception as exc:
                    time_rule = self._rules_for_entity(
                        canonical_table, entity_name
                    ).get("time_interval_start")
                    self.report.conversion_errors.append({
                        "canonical_table": canonical_table,
                        "path": "Basal Rate Schedule.time_interval_start",
                        "value": column,
                        "datatype": (
                            str(time_rule.datatype)
                            if time_rule is not None and time_rule.datatype is not None
                            else str(XSD.time)
                        ),
                        "error": str(exc),
                    })
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"time-{token}",
                    attribute_values={
                        # Cell value = basal rate; source-column suffix = time.
                        "basal_rate_value": value,
                        "time_interval_start": interval_start,
                    },
                )
                if inst is not None:
                    instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Insulin Bolus Pump Configuration"):
            rules = self._rules_for_entity(canonical_table, entity_name)

            def choose_rule_name(candidates: tuple[str, ...]) -> str | None:
                return next((name for name in candidates if name in rules), None)

            for idx in range(1, 11):
                start_hr = canonical_row.get(f"InsBolusStart{idx}Hr")
                start_min = canonical_row.get(f"InsBolusStart{idx}Min")
                end_hr = canonical_row.get(f"InsBolusEnd{idx}Hr")
                end_min = canonical_row.get(f"InsBolusEnd{idx}Min")

                if all(is_missing(v) for v in (start_hr, start_min, end_hr, end_min)):
                    continue

                attribute_values: dict[str, Any] = {}

                index_name = choose_rule_name((
                    "bolus_line_index", "bolus_range_index", "line_number"
                ))
                if index_name is not None:
                    attribute_values[index_name] = idx

                # Hour and minute are modeled independently in the ontology.
                # Map every populated component directly; never infer missing values.
                for name, value in (
                    (choose_rule_name(("bolus_time_range_start_hour", "start_hour")), start_hr),
                    (choose_rule_name(("bolus_time_range_start_minute", "start_minute")), start_min),
                    (choose_rule_name(("bolus_time_range_end_hour", "end_hour")), end_hr),
                    (choose_rule_name(("bolus_time_range_end_minute", "end_minute")), end_min),
                ):
                    if name is not None and not is_missing(value):
                        attribute_values[name] = value

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"segment-{idx}",
                    attribute_values=attribute_values,
                )
                if inst is not None:
                    instances.append(inst)
            return instances

        # Blood Pressure Measurement is intentionally NOT expanded here.
        # One source row creates one blood-pressure individual.  The explicit
        # SystolicBloodPressureValue / DiastolicBloodPressureValue transforms
        # above map BldPrSys and BldPrDia to separate datatype properties on
        # that same individual.

        if normalize_entity_key(entity_name) == normalize_entity_key("Blood Gas and Electrolyte Panel"):

            measurements = (
                ("pH", "pH", "pHUnk", "pHSample"),
                ("HCO3", "HCO3", "HCO3Unk", None),
                ("BUN", "BUN", "BUNUnk", None),
            )

            for parameter, value_col, unknown_col, sample_col in measurements:

                value = canonical_row.get(value_col)
                unknown = is_active_flag(
                    canonical_row.get(unknown_col)
                )

                if is_missing(value) and not unknown:
                    continue

                attributes = {
                    "lab_result_type": parameter,
                    "lab_result_unknown_flag": unknown,
                }

                if not is_missing(value):
                    attributes["lab_result_value"] = value

                if sample_col is not None:
                    sample = canonical_row.get(sample_col)
                    if not is_missing(sample):
                        attributes["pHSample"] = sample

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"blood-gas-{parameter.lower()}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)

            return instances

        # ---------------------------------------------------------
        # DKA history / screening counts (ported from the old mapper)
        # ---------------------------------------------------------
        if normalize_entity_key(entity_name) == normalize_entity_key("Diabetic Ketoacidosis Event History"):
            # A since-last-visit response is a direct row-level assertion.
            since_last_visit = canonical_row.get("DKASinceLastVis")
            if not is_missing(since_last_visit):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="dka-since-last-visit",
                    attribute_values={"DKASinceLastVis": since_last_visit},
                )
                if inst is not None:
                    instances.append(inst)

            # Each source count must stay paired with the timeframe encoded by
            # that source field.  Putting all counts and all timeframe labels on
            # one RDF individual would lose the pairing.
            count_metrics = (
                ("DKANumEverB", "Ever"),
                ("DKANumLast12Months", "Last 12 months"),
                ("DKALast12MonthsB", "Last 12 months"),
            )
            for column, timeframe in count_metrics:
                value = canonical_row.get(column)
                if is_missing(value):
                    continue
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"dka-history-{column}",
                    attribute_values={
                        "DKAEventCount": value,
                        "DKAEventTimeframe": timeframe,
                    },
                )
                if inst is not None:
                    instances.append(inst)

            # These source fields are categorical recency values, not exact
            # calendar dates; preserve them as supplied by the ontology range.
            for column in ("DKAMostRecent", "DKAMostRecentB"):
                value = canonical_row.get(column)
                if is_missing(value):
                    continue
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"dka-timing-{column}",
                    attribute_values={"DKAMostRecentEventDate": value},
                )
                if inst is not None:
                    instances.append(inst)

            return instances

                # ---------------------------------------------------------
        # Total insulin dosage metrics
        # ---------------------------------------------------------
        if entity_name == "TotalInsulinDosageMetrics":

            metrics = (
                (
                    "UnitsInsTotal",
                    "UnitsInsUnk",
                    "Total Daily Units",
                ),
                (
                    "UnitsInsBasilOrLongAct",
                    "UnitsInsBasilOrLongActUnk",
                    "Basal/Long-Acting Units",
                ),
                (
                    "NumPumpBolusOrShortAct",
                    "NumPumpBolusOrShortActUnk",
                    "Bolus/Injections/Inhaled Doses Per Day",
                ),
            )

            for value_col, unknown_col, qualifier in metrics:

                value = canonical_row.get(value_col)
                unknown = is_active_flag(
                    canonical_row.get(unknown_col)
                )

                # Nothing recorded for this metric.
                if is_missing(value) and not unknown:
                    continue

                attributes = {
                    "DosageTypeQualifier": qualifier,
                    "InsulinDosageUnknownStatus": unknown,
                }

                if unknown:
                    # A value and "unknown" at the same time is contradictory.
                    if not is_missing(value):
                        self.report.incomplete_expanded_records.append({
                            "dataset": dataset,
                            "source_table": source_table,
                            "canonical_table": canonical_table,
                            "row_index": str(row_index),
                            "entity": entity_name,
                            "source_column": value_col,
                            "issue": "value_present_and_marked_unknown",
                            "value": safe_text(value),
                        })
                else:
                    attributes["InsulinDosageValue"] = value

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"dosage-{value_col}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        # ---------------------------------------------------------
        # Insulin pump therapy metrics
        # ---------------------------------------------------------
        if entity_name == "InsulinPumpTherapyMetrics":

            # These are ordinary attributes of the same conceptual
            # entity and must not disappear just because the entity
            # is handled as wide-to-long.
            shared_attributes = {
                "PumpInsTherapyDt":
                    canonical_row.get("PumpInsTherapyDt"),

                "PumpInsTherapyDtApprox":
                    canonical_row.get("PumpInsTherapyDtApprox"),

                "PumpUse":
                    canonical_row.get("PumpUse"),
            }

            metrics = (
                {
                    "value_col": "InsPumpTotUnits",
                    "fallback_value_col": "PumpTotInsDaily",
                    "unknown_col": "InsPumpTotUnitsUnk",
                    "na_col": "PumpTotInsDailyNA",
                    "metric_type": "Total Daily Insulin",
                },
                {
                    "value_col": "InsPumpBasalUnits",
                    "fallback_value_col": "PumpTotBasalPreced7Days",
                    "unknown_col": "InsPumpBasalUnitsUnk",
                    "na_col": "PumpTotBasalPreced7DaysNA",
                    "metric_type": "Basal Insulin",
                },
                {
                    "value_col": "InsPumpBolusNum",
                    "fallback_value_col": None,
                    "unknown_col": "InsPumpBolusNumUnk",
                    "na_col": None,
                    "metric_type": "Bolus Count",
                },
            )

            metric_created = False

            for metric in metrics:

                value = canonical_row.get(metric["value_col"])

                fallback = metric["fallback_value_col"]
                if is_missing(value) and fallback is not None:
                    value = canonical_row.get(fallback)

                unknown = is_active_flag(
                    canonical_row.get(metric["unknown_col"])
                )

                na_col = metric["na_col"]
                not_available = (
                    is_active_flag(canonical_row.get(na_col))
                    if na_col is not None
                    else False
                )

                if (
                    is_missing(value)
                    and not unknown
                    and not not_available
                ):
                    continue

                if unknown and not_available:
                    self.report.incomplete_expanded_records.append({
                        "dataset": dataset,
                        "source_table": source_table,
                        "canonical_table": canonical_table,
                        "row_index": str(row_index),
                        "entity": entity_name,
                        "source_column": metric["value_col"],
                        "issue": "both_unknown_and_not_available",
                    })

                if unknown:
                    status = "unknown"
                elif not_available:
                    status = "not available"
                else:
                    status = "known"

                attributes = {
                    **shared_attributes,
                    "InsulinPumpMetricType":
                        metric["metric_type"],
                    "InsulinPumpMetricValidityStatus":
                        status,
                }

                if status == "known":
                    attributes["InsulinPumpMetricValue"] = value

                elif not is_missing(value):
                    # Preserve the inconsistency in the report instead
                    # of asserting a value that the source marks unavailable.
                    self.report.incomplete_expanded_records.append({
                        "dataset": dataset,
                        "source_table": source_table,
                        "canonical_table": canonical_table,
                        "row_index": str(row_index),
                        "entity": entity_name,
                        "source_column": metric["value_col"],
                        "issue": "value_present_with_invalid_status",
                        "status": status,
                        "value": safe_text(value),
                    })

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"pump-metric-{metric['value_col']}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)
                    metric_created = True

            # Important:
            # InsulinPumpTherapyMetrics also contains direct attributes
            # such as PumpUse or PumpInsTherapyDt. If there were no
            # quantitative metrics, retain those values as one context
            # instance.
            if (
                not metric_created
                and any(
                    not is_missing(v)
                    for v in shared_attributes.values()
                )
            ):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="pump-therapy-context",
                    attribute_values=shared_attributes,
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        # ---------------------------------------------------------
        # DKA event history
        # ---------------------------------------------------------
        if entity_name == "DKAEventHistory":

            # Direct "since last visit" field from the AE/device-problem
            # source must still be retained.
            since_last_visit = canonical_row.get("DKASinceLastVis")

            if not is_missing(since_last_visit):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="dka-since-last-visit",
                    attribute_values={
                        "DKASinceLastVis": since_last_visit,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            count_metrics = (
                ("DKANumEverB", "Ever"),
                ("DKANumLast12Months", "Last 12 months"),
                ("DKALast12MonthsB", "Last 12 months"),
            )

            for column, period in count_metrics:

                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"dka-history-{column}",
                    attribute_values={
                        "DKAEventCount": value,
                        "DKAEventTimePeriod": period,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # These are already categorical timing values in the source.
            for column in (
                "DKAMostRecent",
                "DKAMostRecentB",
            ):
                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"dka-timing-{column}",
                    attribute_values={
                        "DKAMostRecentEventDate": value,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        # ---------------------------------------------------------
        # Severe hypoglycemia history
        # ---------------------------------------------------------
        if entity_name == "SevereHypoglycemiaHistory":

            since_last_visit = canonical_row.get("SHSinceLastVis")

            if not is_missing(since_last_visit):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="sh-since-last-visit",
                    attribute_values={
                        "SHSinceLastVis": since_last_visit,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            count_metrics = (
                (
                    "SHNumEverB",
                    "Severe hypoglycemia events ever",
                ),
                (
                    "SHNumLast12Months",
                    "Severe hypoglycemia events in last 12 months",
                ),
                (
                    "SHLast12MonthsB",
                    "Severe hypoglycemia events in last 12 months",
                ),
                (
                    "SHSeizComa",
                    "Severe hypoglycemia involving seizure/coma",
                ),
                (
                    "SHSeizComaNumB",
                    "Severe hypoglycemia involving seizure/loss of consciousness ever",
                ),
                (
                    "SHSeizComaLast12Months",
                    "Severe hypoglycemia involving seizure/coma in last 12 months",
                ),
                (
                    "SHSeizComaLast12MonthsB",
                    "Severe hypoglycemia involving seizure/loss of consciousness in last 12 months",
                ),
            )

            for column, count_type in count_metrics:

                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"sh-history-{column}",
                    attribute_values={
                        "SevereHypoglycemiaEventCount":
                            value,
                        "SevereHypoglycemiaEventCountType":
                            count_type,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            for column in (
                "SHMostRecent",
                "SHMostRecentB",
            ):
                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"sh-timing-{column}",
                    attribute_values={
                        "SevereHypoglycemiaEventTiming": value,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        # ---------------------------------------------------------
        # Hypoglycemia event management
        # ---------------------------------------------------------
        if entity_name == "HypoglycemiaEventManagement":

            # First preserve the ordinary row-level management fields.
            base_attributes = {
                "HospERTreatLoc":
                    canonical_row.get("HospERTreatLoc"),

                "HospNumDays":
                    canonical_row.get("HospNumDays"),

                "HospNumDaysUnk":
                    canonical_row.get("HospNumDaysUnk"),

                "HospOrER":
                    canonical_row.get("HospOrER"),

                "HypoEventOutcome":
                    canonical_row.get("HypoEventOutcome"),
            }

            if any(
                not is_missing(v)
                for v in base_attributes.values()
            ):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="management-context",
                    attribute_values=base_attributes,
                )

                if inst is not None:
                    instances.append(inst)

            # GlucGiven is different from the checkbox fields:
            # Yes / No / Unknown are all meaningful source values.
            glucagon = canonical_row.get("GlucGiven")

            if not is_missing(glucagon):
                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="intervention-glucagon",
                    attribute_values={
                        "ClinicalInterventionType":
                            "Glucagon given",
                        "InterventionValue":
                            safe_text(glucagon),
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # These are checkbox-style fields.
            interventions = (
                (
                    "HypoAmbulance",
                    "Ambulance called",
                ),
                (
                    "HypoEMT",
                    "EMT assistance",
                ),
                (
                    "HypoHthCareProv",
                    "Healthcare provider evaluation/treatment",
                ),
                (
                    "HypoReqAssist",
                    "Required assistance",
                ),
            )

            for column, intervention_type in interventions:

                if not is_active_flag(
                    canonical_row.get(column)
                ):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"intervention-{column}",
                    attribute_values={
                        "ClinicalInterventionType":
                            intervention_type,
                        "InterventionValue":
                            "Yes",
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # Severity indicators are also category-by-column.
            severity_indicators = (
                (
                    "HypoLossCons",
                    "Loss of consciousness",
                ),
                (
                    "HypoSeizure",
                    "Seizure",
                ),
            )

            for column, severity_type in severity_indicators:

                if not is_active_flag(
                    canonical_row.get(column)
                ):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"severity-{column}",
                    attribute_values={
                        "ClinicalSeverityIndicatorType":
                            severity_type,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        if entity_name == "LongActingInsulinUsageMetrics":

            metrics = (
                (
                    "InsLongActAvgUnits",
                    "InsLongActAvgUnitsUnk",
                    "InsLongActAvgUnitsNA",
                    "Average Daily Units",
                ),
                (
                    "InsLongActInjectNum",
                    "InsLongActInjectNumUnk",
                    "InsLongActInjectNumNA",
                    "Average Injection Frequency",
                ),
            )

            for value_col, unknown_col, na_col, metric_type in metrics:

                value = canonical_row.get(value_col)
                unknown = is_active_flag(canonical_row.get(unknown_col))
                not_available = is_active_flag(canonical_row.get(na_col))

                if is_missing(value) and not unknown and not not_available:
                    continue

                if unknown:
                    status = "Unknown"
                elif not_available:
                    status = "Not available"
                else:
                    status = "Known"

                attributes = {
                    "LongActInsulinMetricType": metric_type,
                    "LongActInsulinMetricAvailabilityStatus": status,
                }

                if status == "Known":
                    attributes["LongActInsulinMetricValue"] = value

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"long-acting-{value_col}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)

            return instances

        if entity_name == "ShortActingInsulinUsageMetrics":

            metrics = (
                (
                    "InsShortActAvgUnits",
                    "InsShortActAvgUnitsUnk",
                    "InsShortActAvgUnitsNA",
                    "Average Daily Units",
                ),
                (
                    "InsShortActInjectNum",
                    "InsShortActInjectNumUnk",
                    "InsShortActInjectNumNA",
                    "Average Injection Frequency",
                ),
            )

            for value_col, unknown_col, na_col, metric_type in metrics:

                value = canonical_row.get(value_col)
                unknown = is_active_flag(canonical_row.get(unknown_col))
                not_available = is_active_flag(canonical_row.get(na_col))

                if is_missing(value) and not unknown and not not_available:
                    continue

                if unknown:
                    status = "Unknown"
                elif not_available:
                    status = "Not available"
                else:
                    status = "Known"

                attributes = {
                    "ShortActInsulinMetricType": metric_type,
                    "ShortActInsulinMetricAvailabilityStatus": status,
                }

                if status == "Known":
                    attributes["ShortActInsulinMetricValue"] = value

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"short-acting-{value_col}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)

            return instances



        if normalize_entity_key(entity_name) == normalize_entity_key("CGM Summary Metric"):
            # This entity is expanded wide-to-long, so its controlled time label
            # must be normalized here before it is resolved to a NamedIndividual.
            time_value = canonical_row.get("time")
            time_rule = self._rules_for_entity(canonical_table, entity_name).get("time")
            if time_rule is not None:
                normalized_time = self._resolve_values(canonical_row, time_rule)
                if len(normalized_time) == 1:
                    time_value = normalized_time[0]
                elif len(normalized_time) > 1:
                    time_value = None
            shared = {"time": time_value}
            direct = {
                **shared,
                "gluMean": canonical_row.get("gluMean"),
                "gluHours": canonical_row.get("gluHours"),
                "gluCV": canonical_row.get("gluCV"),
                "gluInRangeChg": canonical_row.get("gluInRangeChg"),
            }
            if any(not is_missing(v) for k, v in direct.items() if k != "time"):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="summary-core", attribute_values=direct,
                )
                if inst is not None: instances.append(inst)

            families = (
                ({"gluInRange":"70-180 mg/dL", "gluBelow70":"<70 mg/dL", "gluBelow54":"<54 mg/dL", "gluAbove180":">180 mg/dL", "gluAbove250":">250 mg/dL", "gluAbove300":">300 mg/dL", "gluBelow60":"<60 mg/dL"}, "glucose_range_percentage", "range_threshold_definition", "range"),
                ({"gluHBGI":"High Blood Glucose Index", "gluLBGI":"Low Blood Glucose Index"}, "glycemic_index_metric", "index_type", "index"),
                ({"gluHypo54Rate":"Hypoglycemic", "gluHyperRate":"Hyperglycemic"}, "glycemic_event_rate", "event_type", "event-rate"),
                ({"gluAOC70":"Area Over Curve relative to 70 mg/dL", "gluAUC180":"Area Under Curve relative to 180 mg/dL"}, "area_metric_value", "area_metric_type", "area"),
            )
            for mapping, value_attr, type_attr, prefix in families:
                for col, label in mapping.items():
                    value = canonical_row.get(col)
                    if is_missing(value): continue
                    attrs = {**shared, value_attr: value, type_attr: label}
                    inst = self._create_expanded_instance(
                        graph, entity_name=entity_name, class_iri=class_iri,
                        canonical_row=canonical_row, canonical_table=canonical_table,
                        dataset=dataset, source_table=source_table, row_index=row_index,
                        suffix=f"{prefix}-{col}", attribute_values=attrs,
                    )
                    if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("CGM Usage and Configuration"):
            base = {
                "CGMUseLast1MonthUnk": canonical_row.get("CGMUseLast1MonthUnk"),
                "BlindSensIns": canonical_row.get("BlindSensIns"),
            }
            if any(not is_missing(v) for v in base.values()):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="usage-context", attribute_values=base,
                )
                if inst is not None: instances.append(inst)
            metric_labels = {
                "SensUseDays": "Average weekly days of use",
                "CGMUseStat": "Usage status",
                "CGMUseDur": "Duration of use",
                "CGMUseLast1Month": "Days used in last month",
            }
            for col, label in metric_labels.items():
                value = canonical_row.get(col)
                if is_missing(value): continue
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"usage-{col}",
                    attribute_values={"CGMUsageMetric": value, "UsageMetricType": label},
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Device Data Upload"):
            direct_names = ("ParentNDeviceUploadsID", "data_source_type")
            base = {n: canonical_row.get(n) for n in direct_names}
            if any(not is_missing(v) for v in base.values()):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="upload-context", attribute_values=base,
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Device Data Upload Assessment"):
            direct_names = ("DataTrans", "CGMUploaded", "CGMUploadedDt", "DLExpectedNotObtained")
            base = {n: canonical_row.get(n) for n in direct_names}
            if any(not is_missing(v) for v in base.values()):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="upload-assessment", attribute_values=base,
                )
                if inst is not None: instances.append(inst)
            # Keep each transmission metric paired with its own dimension.
            for col, label in (("DataTransDisSum", "Discharge summary"), ("DataTransLocHbA1c", "Local HbA1c")):
                value = canonical_row.get(col)
                if is_missing(value): continue
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"transmission-{col}",
                    attribute_values={"data_transmission_metric": value, "data_transmission_metric_type": label},
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Medical Monitor Clinical Assessment"):
            assessment_labels = {
                "MedicalConditionMM": "Medical condition",
                "MMAERelStdyTrt": "Treatment relationship",
                "MMAESerious": "Seriousness",
                "MMUnexpected": "Unexpectedness",
            }
            for col, label in assessment_labels.items():
                value = canonical_row.get(col)
                if is_missing(value): continue
                attrs = {"MedicalMonitorAssessmentType": label, "MedicalMonitorAssessmentValue": safe_text(value)}
                if col == "MMAERelStdyTrt":
                    attrs["TreatmentRelationshipSpecificity"] = "General assessment"
                    attrs["TreatmentRelationshipAssessment"] = safe_text(value)
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"assessment-{col}", attribute_values=attrs,
                )
                if inst is not None: instances.append(inst)
            high = canonical_row.get("MMAERelStdyTrtHighLvl")
            if not is_missing(high):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="assessment-treatment-specific",
                    attribute_values={"TreatmentRelationshipSpecificity":"Specific component", "TreatmentRelationshipAssessment":safe_text(high)},
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Screening Completion Tasks"):
            labels = {
                "ConfBaseCostAssessPaper": "Baseline Cost Assessment",
                "ConfBasePrimCareRedCap": "Primary Caregiver Questionnaire",
                "BlindSensorComp": "Blinded Sensor",
                "InsSheetVisSchedComp": "Instruction Sheet / Visit Schedule",
                "ITAComp": "Informed Technical Agreement",
            }
            for col, label in labels.items():
                value = canonical_row.get(col)
                if is_missing(value): continue
                try: status = normalize_bool(value)
                except Exception: continue
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"task-{col}",
                    attribute_values={"screening_task_type": label, "screening_task_completion_status": status},
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Study Device Provisioning"):
            devices = (
                ("Receiver", "NewRecProv", "NewRecProvNA"),
                ("Transmitter", "NewTransProv", "NewTransProvNA"),
            )
            for device_type, prov_col, na_col in devices:
                prov = canonical_row.get(prov_col); na = canonical_row.get(na_col)
                if is_missing(prov) and is_missing(na): continue
                if is_active_flag(na): status = "Not applicable"
                elif is_missing(prov): status = "Unknown"
                else:
                    try: status = "Provided" if normalize_bool(prov) else "Not provided"
                    except Exception: status = safe_text(prov)
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"device-{device_type.lower()}",
                    attribute_values={"DeviceType": device_type, "ProvisionStatus": status},
                )
                if inst is not None: instances.append(inst)
            return instances

        if normalize_entity_key(entity_name) == normalize_entity_key("Insulin Product Usage History"):
            insulin_name = canonical_row.get("InsulinName")
            made = False
            for dim, date_col, est_col, unk_col in (
                ("Start", "InsTypeStartDt", "InsTypeStartEstimate", "InsTypeStartUnknown"),
                ("Stop", "InsTypeStopDt", "InsTypeStopEstimate", "InsTypeStopUnknown"),
            ):
                date_value = canonical_row.get(date_col)
                estimated = canonical_row.get(est_col)
                unknown = canonical_row.get(unk_col)
                if all(is_missing(v) for v in (date_value, estimated, unknown)) and not (dim == "Start" and not is_missing(canonical_row.get("InsTypeStart"))):
                    continue
                attrs = {"InsulinName": insulin_name, "TemporalEventDimension": dim}
                if not is_missing(date_value): attrs["TemporalEventDate"] = date_value
                if not is_missing(estimated): attrs["TemporalEventDateIsEstimated"] = estimated
                if not is_missing(unknown): attrs["TemporalEventDateIsUnknown"] = unknown
                if dim == "Start" and not is_missing(canonical_row.get("InsTypeStart")):
                    attrs["TemporalEventDimension"] = f"Start: {safe_text(canonical_row.get('InsTypeStart'))}"
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix=f"temporal-{dim.lower()}", attribute_values=attrs,
                )
                if inst is not None: instances.append(inst); made = True
            if not made and not is_missing(insulin_name):
                inst = self._create_expanded_instance(
                    graph, entity_name=entity_name, class_iri=class_iri,
                    canonical_row=canonical_row, canonical_table=canonical_table,
                    dataset=dataset, source_table=source_table, row_index=row_index,
                    suffix="history-context", attribute_values={"InsulinName": insulin_name},
                )
                if inst is not None: instances.append(inst)
            return instances

        if entity_name == "CausalityAssessment":

            # -----------------------------------------------------
            # Main causality assessments
            # -----------------------------------------------------
            assessments = (
                (
                    "AERelStdyDrugDevice",
                    "Study drug/device",
                ),
                (
                    "AERelStdyProc",
                    "Study procedure",
                ),
                (
                    "AERelStdyTrt",
                    "Study treatment/device",
                ),
            )

            for column, assessment_type in assessments:

                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"causality-{column}",
                    attribute_values={
                        "CausalityAssessmentType":
                            assessment_type,
                        "CausalityAssessmentValue":
                            safe_text(value),
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # -----------------------------------------------------
            # High-level related component
            # -----------------------------------------------------
            specific_components = (
                (
                    "AERelStdyDrugDeviceHighLvl",
                    "Study drug/device",
                ),
                (
                    "AERelStdyTrtHighLvl",
                    "Study treatment/device",
                ),
            )

            for column, assessment_type in specific_components:

                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"causality-component-{column}",
                    attribute_values={
                        "CausalityAssessmentType":
                            assessment_type,
                        "CausalityAssessmentSpecificComponent":
                            safe_text(value),
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # -----------------------------------------------------
            # Uncertain which component caused the event
            # -----------------------------------------------------
            uncertainty_fields = (
                (
                    "AERelStdyDrugDeviceUncertain",
                    "Study drug/device",
                ),
                (
                    "AERelStdyTrtUncertain",
                    "Study treatment/device",
                ),
            )

            for column, assessment_type in uncertainty_fields:

                if not is_active_flag(canonical_row.get(column)):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"causality-uncertain-{column}",
                    attribute_values={
                        "CausalityAssessmentType":
                            assessment_type,
                        "CausalityAssessmentUncertaintyIndicator":
                            True,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            # -----------------------------------------------------
            # Identified specific drug/device/treatment
            # -----------------------------------------------------
            identified_components = (
                (
                    "AERelStdyDrugDeviceWhich",
                    "Study drug/device",
                ),
                (
                    "AERelStdyTrtWhich",
                    "Study treatment/device",
                ),
            )

            for column, assessment_type in identified_components:

                value = canonical_row.get(column)

                if is_missing(value):
                    continue

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"causality-identified-{column}",
                    attribute_values={
                        "CausalityAssessmentType":
                            assessment_type,
                        "CausalityAssessmentIdentifiedComponent":
                            safe_text(value),
                    },
                )

                if inst is not None:
                    instances.append(inst)

            return instances


        if entity_name == "DataTranscriptionSource":

            sources = (
                ("DataTransCRF", "CRF worksheet"),
                ("DataTransEMR", "Electronic medical record (EMR)"),
                ("DataTransPtChart", "Written patient chart"),
                ("DataTransDisSum", "Discharge summary"),
                ("DataTransTestResult", "Test/lab result"),
                ("DataTransVerbalPt", "Verbally from participant"),
                ("DataTransOth", "Other"),
            )

            data_trans = canonical_row.get("DataTrans")
            source_created = False

            for column, source_type in sources:

                if not is_active_flag(canonical_row.get(column)):
                    continue

                attributes = {
                    "TranscriptionSourceType": source_type,
                    "TranscriptionSourceIndicator": True,
                }

                if not is_missing(data_trans):
                    attributes["DataTrans"] = data_trans

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix=f"transcription-source-{column}",
                    attribute_values=attributes,
                )

                if inst is not None:
                    instances.append(inst)
                    source_created = True

            # Preserve the general DataTrans Yes/No answer even when
            # no individual source checkbox was selected.
            if not source_created and not is_missing(data_trans):

                inst = self._create_expanded_instance(
                    graph,
                    entity_name=entity_name,
                    class_iri=class_iri,
                    canonical_row=canonical_row,
                    canonical_table=canonical_table,
                    dataset=dataset,
                    source_table=source_table,
                    row_index=row_index,
                    suffix="transcription-context",
                    attribute_values={
                        "DataTrans": data_trans,
                    },
                )

                if inst is not None:
                    instances.append(inst)

            return instances

        return instances



    
    def _resolve_values(
        self,
        canonical_row: dict[str, Any],
        rule: AttributeRule,
    ) -> list[Any]:
        # These are independent literal values, not aliases or a tuple.
        # AdvEvent now comes from the actual adverse-event report.
        if rule.path in {
            "Adverse Event.AdvEvent",
            "Medication.ReportedAdverseEventName",
        }:
            return [canonical_row[col] for col in rule.source_columns
                    if not is_missing(canonical_row.get(col))]

        transform = ATTRIBUTE_TRANSFORMS.get(rule.path)
        if transform is None:
            transform = ATTRIBUTE_NAME_TRANSFORMS.get(rule.attribute_name)
        if transform is not None:
            return transform(canonical_row, rule, self)

        present = [
            canonical_row.get(c)
            for c in rule.source_columns
            if not is_missing(canonical_row.get(c))
        ]

        if not present:
            return []

        # Safe direct/alias case: exactly one source value is populated.
        if len(present) == 1:
            return present

        # Multiple simultaneously populated source columns may encode a tuple,
        # repeated measurements, one-hot categories, or a wide-to-long structure.
        # Never silently collapse them.
        self.report.unresolved_grouped_attributes.append({
            "canonical_table": rule.canonical_table,
            "path": rule.path,
            "source_columns": list(rule.source_columns),
            "present_values": {
                c: canonical_row.get(c)
                for c in rule.source_columns
                if not is_missing(canonical_row.get(c))
            },
        })
        return []



    @staticmethod
    def _is_type1_diabetes_record(
        canonical_table: str,
        entity_name: str,
        canonical_row: dict[str, Any],
    ) -> bool:
        """Return True only for an explicit source record of type 1 diabetes."""
        if canonical_table != "MedicalCondition" or entity_name != "Medical Condition":
            return False
        value = canonical_row.get("MedicalCondition")
        if is_missing(value):
            return False
        text = re.sub(r"\s+", " ", safe_text(value).strip().lower())
        return bool(re.fullmatch(r"type\s*(?:1|i)\s+diabetes(?:\s+mellitus)?", text))

    def _map_canonical_row(
        self,
        graph: Graph | PropertyMatrixBackend,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
        source_table: str,
        row_index: Any,
    ) -> list[RowInstance]:
        row_instances: list[RowInstance] = []

        # Group attribute rules by conceptual entity.
        entity_names = sorted({
            rule.entity_name
            for rule in self.conceptual.rules_by_table.get(canonical_table, [])
        })

        for entity_name in entity_names:
            class_iri = self.ontology.entity_to_class.get(entity_name)
            if class_iri is None:
                continue

            if entity_name == "Adverse Event" and canonical_table == "DeviceIssue":
                if not self._has_device_issue_ae_reference(canonical_row, dataset):
                    continue

            # Do not create row-scoped Study Visit individuals from
            # analytical CGM records when visit identity is unresolved.
            if (
                canonical_table in {"CGM_Summary_Indices", "CGM_Readings"}
                and normalize_entity_key(entity_name)
                == normalize_entity_key("Study Visit")
            ):
                resolved_visit = self.identity.resolve_study_visit_uri(
                    self._identity_row(canonical_row),
                    dataset,
                )

                if resolved_visit is None:
                    continue

            # A MedicalCondition source row whose recorded condition is
            # explicitly type 1 diabetes is the evidence for a Type1Diabetes
            # individual. Reuse the conceptual Diabetes identity (PtID) so
            # the condition can be linked consistently to its diagnosis event
            # across source tables. Do not infer this merely from Participant.
            effective_entity_name = entity_name
            effective_class_iri = class_iri
            if self._is_type1_diabetes_record(
                canonical_table, entity_name, canonical_row
            ):
                diabetes_class = self.ontology.entity_to_class.get("Diabetes")
                if diabetes_class is not None:
                    effective_entity_name = "Diabetes"
                    effective_class_iri = diabetes_class

            rules = self.conceptual.rules_by_entity_table.get(
                (canonical_table, entity_name), []
            )

            # Medication can contain two independently reported medical
            # conditions in MedicalCondition1 / MedicalCondition2.
            # They must become separate RDF individuals rather than two
            # values on the same Medical Condition individual.
            if (
                canonical_table == "Medication"
                and normalize_entity_key(entity_name)
                == normalize_entity_key("Medical Condition")
            ):
                row_instances.extend(
                    self._map_medication_medical_conditions(
                        graph,
                        canonical_row,
                        canonical_table,
                        dataset,
                        source_table,
                        row_index,
                        entity_name,
                        class_iri,
                    )
                )
                continue

            # Register the renamed expansion locally so the original
            # preprocessing module need not be edited for this change.
            if (normalize_entity_key(entity_name) in WIDE_TO_LONG_ENTITY_KEYS
                or entity_name in {"Device Data Upload", "Device Data Upload Assessment"}):
                row_instances.extend(
                    self._map_wide_to_long_entity(
                        graph,
                        canonical_row,
                        canonical_table,
                        dataset,
                        source_table,
                        row_index,
                        entity_name,
                        class_iri,
                    )
                )
                continue

            assertions: list[tuple[URIRef, Any, bool]] = []
            for rule in rules:
                values = self._resolve_values(canonical_row, rule)
                for value in values:

                    if rule.path == "Participant.IntegratedParticipantId":
                        value = f"{safe_text(value)}_{dataset.strip().upper()}"

                    converted = self._term_for_rule(
                        value, rule, canonical_table=canonical_table
                    )
                    if converted is None:
                        continue
                    term, is_object = converted
                    assertions.append((rule.property_iri, term, is_object))

            if not assertions:
                continue

            subject = self.identity.make_uri(
                effective_entity_name,
                self._identity_row(canonical_row),
                dataset,
                source_table,
                canonical_table,
                row_index,
            )
            was_new = (subject, RDF.type, effective_class_iri) not in graph
            graph.add((subject, RDF.type, effective_class_iri))
            if was_new:
                self.report.individuals_created += 1

            for prop, term, is_object in assertions:
                before = len(graph)
                graph.add((subject, prop, term))
                if len(graph) > before:
                    if is_object:
                        self.report.object_assertions += 1
                    else:
                        self.report.datatype_assertions += 1

            row_instances.append(
                RowInstance(effective_entity_name, effective_class_iri, subject)
            )

        return row_instances

    def _endpoint_candidates(
        self,
        instances: list[RowInstance],
        endpoint_entity: str,
    ) -> list[RowInstance]:
        """Resolve an endpoint to exact-class or subclass instances."""
        endpoint_class = self.ontology.entity_to_class.get(endpoint_entity)
        if endpoint_class is None:
            return [x for x in instances if x.entity_name == endpoint_entity]

        exact = [inst for inst in instances if inst.entity_name == endpoint_entity]
        if exact:
            return exact
        return [
            inst
            for inst in instances
            if self.ontology.class_matches(inst.class_iri, endpoint_class)
        ]

    def _has_device_issue_ae_reference(self, row: dict[str, Any], dataset: str) -> bool:
        ref = row.get("ParentLoginIDAdvEvent")
        pt = row.get("PtID")
        if not is_active_flag(row.get("DevIssueAE")) or is_missing(ref) or is_missing(pt):
            return False
        return self.identity.resolve_adverse_event_uri(row, dataset) is not None

    def _relationship_source_eligible(
        self,
        property_iri: URIRef,
        canonical_row: dict[str, Any],
        canonical_table: str,
        dataset: str,
    ) -> bool:
        """Evidence gates for known false same-row static assertions.

        Endpoint presence is necessary but not sufficient. Unlisted predicates
        retain the existing ontology-driven behavior. These rules do not resolve
        foreign keys or replace the separate virtual mapping implementation.
        """
        tables = set(canonical_table.split("|"))
        row = canonical_row
        present = lambda key: not is_missing(row.get(key))
        event_tables = {"AdverseEvent", "DiabeticKetoacidosisEvent", "HypoglycemiaEvent"}
        if property_iri in {
            EX.isCalibratedByFingerstickGlucoseMeasurement,
            EX.isUsedToCalibrateCGM,
            EX.isDerivedFromFingerstickGlucoseMeasurement,
        }:
            # The current static CRFs do not document calibration provenance.
            # Dedicated calibration evidence is handled in the virtual mapper.
            return False
        if property_iri == EX.associatedWithAdverseEvent:
            # AdvEvent1/2 are labels, not resolved event identities.
            return False
        if property_iri in {
            EX.isAssessedForAssociationWithAdverseEvent,
            EX.assessesRelationshipWithAdverseEvent,
        }:
            return "DeviceIssue" in tables and self._has_device_issue_ae_reference(row, dataset)
        if property_iri in {EX.experiencesAdverseEvent, EX.occursDuringStudyVisit}:
            return bool(tables & event_tables)
        if property_iri == EX.manifestsAsMedicalCondition:
            return "AdverseEvent" in tables and present("MedicalCondition")
        if property_iri == EX.hasDiagnosisOfMedicalCondition:
            return "MedicalCondition" in tables or (
                "Screening" in tables and self._screening_diabetes_evidence(row)
            )
        if property_iri == EX.documentsMedicalCondition:
            return "MedicalCondition" in tables or (
                "AdverseEvent" in tables and present("MedicalCondition")
            )
        if property_iri == EX.treatsMedicalCondition:
            return "Medication" in tables and any(
                present(k) for k in ("MedicalCondition1", "MedicalCondition2")
            )
        if property_iri in {EX.takesMedication, EX.documentsMedication}:
            return "Medication" in tables
        if property_iri in {EX.reportsDeviceIssue, EX.recordsDeviceIssue}:
            return "DeviceIssue" in tables
        if property_iri == EX.determinesParticipantFinalStatus:
            return "ParticipantFinalStatus" in tables and any(present(k) for k in (
                "PtFinalStatusReason", "PreRandFinalStatReas", "PostRandFinalStatReas",
                "WithdrawDt", "DeathDt",
            ))
        if property_iri == EX.assignsTreatmentArm:
            return "ParticipantRoster" in tables and present("RandDt") and present("TrtGroup")
        if property_iri == EX.performedByParticipantForDeviceUpload:
            # Participant identity/ownership alone does not establish upload actor.
            return is_active_flag(row.get("CGMUploaded")) and present("CGMUploadedDt")
        if property_iri in {
            EX.attendsStudyVisit,
            EX.isObtainedDuringStudyVisit,
            EX.isAssociatedWithStudyVisitForGlucose,
        } and tables & {"CGM_Readings", "CGM_Summary_Indices"}:
            # An SAP-assigned visit is an analytical association, not attendance.
            return False
        return True

    def _ensure_relationship_anchor_instances(
        self,
        graph: Graph | PropertyMatrixBackend,
        instances: list[RowInstance],
        canonical_row: dict[str, Any],
        *,
        dataset: str,
        source_table: str,
        canonical_table: str,
        row_index: Any,
    ) -> list[RowInstance]:
        """Create missing identity-backed relationship anchors.

        A measurement row may contain only measurement datatype assertions
        plus identifiers such as PtID and Visit.  In that case Participant
        and StudyVisit still need RDF individuals so object properties can be
        asserted.  Anchors are created only when:

        1. the endpoint participates in an explicit sourceRelationshipPath;
        2. the opposite endpoint is already represented in this row; and
        3. a configured explicit identity key is present in the source row.

        This avoids creating arbitrary row-scoped parent individuals.
        """
        result = list(instances)

        def add_anchor(entity_name: str) -> bool:
            tables = set(canonical_table.split("|"))
            if entity_name == "Adverse Event" and not (
                tables & {"AdverseEvent", "DiabeticKetoacidosisEvent", "HypoglycemiaEvent"}
                or ("DeviceIssue" in tables and self._has_device_issue_ae_reference(canonical_row, dataset))
            ):
                return False
            if entity_name == "Diabetes":
                pt = canonical_row.get("PtID")
                if is_missing(pt) or (dataset.strip().upper(), safe_text(pt)) not in self._diabetes_participants:
                    return False
            class_iri = self.ontology.entity_to_class.get(entity_name)
            if class_iri is None:
                return False
            if entity_name == "Study Visit":
                if self.identity.resolve_study_visit_uri(canonical_row, dataset) is None:
                    return False
            elif entity_name == "Adverse Event":
                if self.identity.resolve_adverse_event_uri(canonical_row, dataset) is None:
                    return False
            elif not self.identity.has_explicit_identity(entity_name, canonical_row):
                return False
            if self._endpoint_candidates(result, entity_name):
                return False

            subject = self.identity.make_uri(
                entity_name,
                self._identity_row(canonical_row),
                dataset,
                source_table,
                canonical_table,
                row_index,
            )
            was_new = (subject, RDF.type, class_iri) not in graph
            graph.add((subject, RDF.type, class_iri))
            if was_new:
                self.report.individuals_created += 1
            result.append(RowInstance(entity_name, class_iri, subject))
            return True

        changed = True
        while changed:
            changed = False
            for spec in self.ontology.object_properties:
                for src_entity, _, tgt_entity in spec.parsed_source_paths():
                    src_present = bool(self._endpoint_candidates(result, src_entity))
                    tgt_present = bool(self._endpoint_candidates(result, tgt_entity))

                    if src_present == tgt_present:
                        continue
                    if not self._relationship_source_eligible(
                        spec.iri, canonical_row, canonical_table, dataset
                    ):
                        continue
                    if src_present:
                        changed = add_anchor(tgt_entity) or changed
                    else:
                        changed = add_anchor(src_entity) or changed

        return result

    def _add_row_object_properties(
        self,
        graph: Graph | PropertyMatrixBackend,
        instances: list[RowInstance],
        *,
        dataset: str,
        source_table: str,
        canonical_table: str,
        row_index: Any,
        canonical_row: dict[str, Any] | None = None,
    ) -> None:
        if not instances:
            return
        row = self._active_identity_context if canonical_row is None else canonical_row

        by_entity: dict[str, list[RowInstance]] = {}
        for inst in instances:
            by_entity.setdefault(inst.entity_name, []).append(inst)

        for spec in self.ontology.object_properties:
            # Do not guess when the final ontology does not provide one clear
            # domain/range signature. The regenerated relationship Turtle can
            # be dropped in later without changing this mapper.
            if len(spec.domains) != 1 or len(spec.ranges) != 1:
                continue

            domain = spec.domains[0]
            range_ = spec.ranges[0]

            # Every assertion must be traceable to an explicit conceptual
            # relationship path. Domain/range alone is not enough evidence.
            for src_entity, relationship_name, tgt_entity in spec.parsed_source_paths():
                src_class = self.ontology.entity_to_class.get(src_entity)
                tgt_class = self.ontology.entity_to_class.get(tgt_entity)
                if src_class is not None and tgt_class is not None:
                    if (
                        self.ontology.class_matches(src_class, tgt_class)
                        or self.ontology.class_matches(tgt_class, src_class)
                    ):
                        # Taxonomy is already represented by rdfs:subClassOf.
                        # Do not invent instance-to-instance links between a
                        # superclass and its subclass.
                        continue
                src_candidates = self._endpoint_candidates(instances, src_entity)
                tgt_candidates = self._endpoint_candidates(instances, tgt_entity)
                if not src_candidates or not tgt_candidates:
                    continue

                pairs: list[tuple[RowInstance, RowInstance]] = []
                for src in src_candidates:
                    for tgt in tgt_candidates:
                        if src.subject == tgt.subject:
                            continue

                        # Respect the final property direction. The LLM was
                        # allowed to reverse the conceptual input direction.
                        if (
                            self.ontology.class_matches(src.class_iri, domain)
                            and self.ontology.class_matches(tgt.class_iri, range_)
                        ):
                            pairs.append((src, tgt))
                        elif (
                            self.ontology.class_matches(tgt.class_iri, domain)
                            and self.ontology.class_matches(src.class_iri, range_)
                        ):
                            pairs.append((tgt, src))

                # Remove duplicate candidate pairs caused by duplicate source
                # relationship annotations.
                unique_pairs = {
                    (d.subject, r.subject): (d, r) for d, r in pairs
                }
                pairs = list(unique_pairs.values())
                if not pairs:
                    continue

                original_count = len(pairs)
                if not self._relationship_source_eligible(spec.iri, row, canonical_table, dataset):
                    pairs = []
                elif spec.iri == EX.treatsMedicalCondition:
                    # Do not turn a bare pre-existing-condition identifier, or
                    # an unrelated Diabetes subclass anchor, into an indication.
                    names = [Literal(safe_text(row[c]), datatype=XSD.string)
                             for c in ("MedicalCondition1", "MedicalCondition2")
                             if not is_missing(row.get(c))]
                    pairs = [(d, r) for d, r in pairs if r.entity_name == "Medical Condition"
                             and any((r.subject, EX.medicalConditionName, name) in graph for name in names)]
                suppressed = original_count - len(pairs)
                if suppressed:
                    key = str(spec.iri)
                    counts = self.report.suppressed_relationship_candidates
                    counts[key] = counts.get(key, 0) + suppressed

                if len(pairs) == 1:
                    d, r = pairs[0]
                    before = len(graph)
                    graph.add((d.subject, spec.iri, r.subject))
                    if len(graph) > before:
                        self.report.object_assertions += 1
                elif len(pairs) > 1:
                    # Wide-to-long expansion can intentionally create many
                    # children for one row-level parent. If exactly one side
                    # is a singleton, all such one-to-many pairs are valid.
                    unique_domains = {d.subject for d, _ in pairs}
                    unique_ranges = {r.subject for _, r in pairs}
                    if len(unique_domains) == 1 or len(unique_ranges) == 1:
                        for d, r in pairs:
                            before = len(graph)
                            graph.add((d.subject, spec.iri, r.subject))
                            if len(graph) > before:
                                self.report.object_assertions += 1
                    else:
                        self.report.ambiguous_relationships.append({
                            "dataset": dataset,
                            "source_table": source_table,
                            "canonical_table": canonical_table,
                            "row_index": str(row_index),
                            "property": str(spec.iri),
                            "source_relationship": f"{src_entity}.{tgt_entity}",
                            "candidate_pairs": [
                                [str(d.subject), str(r.subject)] for d, r in pairs
                            ],
                        })

    def map_tables(
        self,
        tables: dict[tuple[str, str], pd.DataFrame],
        *,
        include_ontology: bool = False,
        output_format: str = "rdf",
    ) -> tuple[Graph | PropertyMatrixBackend, MappingReport]:
        """Map source tables using the existing semantic rules.

        output_format="rdf": existing RDF graph output (default).
        output_format="property_matrix": direct subject-oriented ABox storage.
        The matrix route does not construct an RDF graph for instance data.
        """
        if output_format not in {"rdf", "property_matrix"}:
            raise ValueError("output_format must be 'rdf' or 'property_matrix'")
        if output_format == "property_matrix":
            if include_ontology:
                raise ValueError("Property Matrix output supports ABox only")
            graph = PropertyMatrixBackend()
        else:
            graph = Graph()
            graph.bind("", EX)
            graph.bind("res", RES)
            graph.bind("rdf", RDF)
            graph.bind("rdfs", RDFS)
            graph.bind("owl", OWL)
            graph.bind("xsd", XSD)

            if include_ontology:
                for triple in self.ontology.graph:
                    graph.add(triple)

        # Build deterministic visit-ID bridges. ParentLoginVisitID is the
        # authoritative identity; PtID + Visit is used only when it maps to
        # exactly one explicit visit ID. Repeated labels disable that fallback.
        self._prepare_identity_crosswalks(tables)
        self._prepare_source_evidence(tables)

        for (dataset_raw, source_table), df in tables.items():
            dataset = dataset_raw.upper()
            views = self.canonical.source_views.get((dataset, source_table), [])
            if not views:
                self.report.unmapped_source_tables.append((dataset, source_table))
                continue

            for row_index, raw_row in df.iterrows():
                self.report.rows_seen += 1
                row_instances: list[RowInstance] = []
                row_view_names: list[str] = []
                identity_context: dict[str, Any] = {}

                # A raw source table can feed more than one canonical view.
                # Canonicalize all views first so identity keys discovered in
                # any view can be reused consistently by every entity created
                # from this same raw source row.
                canonical_rows: list[tuple[CanonicalView, dict[str, Any]]] = []
                for view in views:
                    self.report.canonical_views_seen += 1
                    row_view_names.append(view.canonical_table)
                    canonical_row = self.canonical.canonicalize_row(raw_row, view)
                    canonical_rows.append((view, canonical_row))
                    for key, value in canonical_row.items():
                        if not is_missing(value):
                            identity_context[key] = value

                self._active_identity_context = identity_context
                for view, canonical_row in canonical_rows:
                    view_instances = self._map_canonical_row(
                        graph,
                        canonical_row,
                        view.canonical_table,
                        dataset,
                        source_table,
                        row_index,
                    )

                    # Restore only the old row-grain anchors that still denote
                    # real current entities. Grouping superclasses are not
                    # instantiated merely because a subclass exists.
                    view_instances.extend(
                        self._materialize_row_grain_core_instances(
                            graph,
                            canonical_row,
                            view.canonical_table,
                            dataset,
                            source_table,
                            row_index,
                            view_instances,
                        )
                    )
   

                    # Central-lab GLYHB rows are laboratory measurements and can
                    # safely receive the more specific HbA1c Measurement type.
                    view_instances.extend(
                        self._apply_semantic_row_typing(
                            graph, canonical_row, view.canonical_table, view_instances
                        )
                    )

                    row_instances.extend(view_instances)

                # Materialize identity-backed relationship anchors such as
                # Participant and StudyVisit when a child instance exists in
                # this row but the anchor has no datatype assertion of its own.
                row_instances = self._ensure_relationship_anchor_instances(
                    graph,
                    row_instances,
                    identity_context,
                    dataset=dataset,
                    source_table=source_table,
                    canonical_table="|".join(row_view_names),
                    row_index=row_index,
                )

                # Deduplicate instances that may be materialized by multiple
                # canonical views of the same raw row.
                unique_instances = {
                    (x.entity_name, x.class_iri, x.subject): x
                    for x in row_instances
                }

                self._add_row_object_properties(
                    graph,
                    list(unique_instances.values()),
                    dataset=dataset,
                    source_table=source_table,
                    canonical_table="|".join(row_view_names),
                    row_index=row_index,
                    canonical_row=identity_context,
                )
                self._active_identity_context = {}

        return graph, self.report


# -----------------------------------------------------------------------------
# Convenience wrapper
# -----------------------------------------------------------------------------

def map_source_tables_to_ontology(
    tables: dict[tuple[str, str], pd.DataFrame],
    canonical_schema_path: str | Path,
    conceptual_schema_path: str | Path,
    ontology_path: str | Path,
    *,
    output_path: str | Path | None = None,
    report_path: str | Path | None = None,
    include_ontology: bool = False,
    partial_date_policy: str = "skip",
) -> tuple[Graph, MappingReport]:
    mapper = OntologyDataMapper.from_files(
        canonical_schema_path,
        conceptual_schema_path,
        ontology_path,
        partial_date_policy=partial_date_policy,
    )

    graph, report = mapper.map_tables(tables, include_ontology=include_ontology)

    if output_path is not None:
        graph.serialize(destination=str(output_path), format="turtle")

    if report_path is not None:
        Path(report_path).write_text(
            json.dumps(report.as_dict(), indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )

    return graph, report
