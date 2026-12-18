from __future__ import annotations

"""
PeDia high-volume time-series virtualization mapper.

This is the PeDia adaptation of MontoFlow's dynamic/virtual pattern:

    raw relational/time-series data
        -> DuckDB canonical views
        -> DuckDB semantic views
        -> R2RML mapping.ttl
        -> Ontop virtual RDF graph

No time-series RDF file is materialized.

The script reuses the PeDia ontology mapper for attribute and relationship
structure, plus explicit source-specific eligibility for virtual records.  It loads the current canonical schema, conceptual schema,
ontology, ontology_mapper.py and mapping_preprocessing.py, then translates the
same rules into DuckDB SQL + R2RML instead of executing the Python mapper over
millions of rows.

MontoFlow reuse boundary
------------------------
The generic architecture of MontoFlow_dynamic.py is preserved:
  * DuckDB is the relational virtualization store.
  * SQL views expose mapping-ready columns.
  * Ontop/R2RML exposes a virtual knowledge graph.

The original MontoFlow_dynamic.py cannot itself be reused unchanged because it
contains SHIP-specific tables, paths, classes and properties.  PeDia therefore
replaces only that domain-specific configuration while keeping the same
DuckDB -> Ontop virtualization pattern.

Important
---------
This script expects the ten time-series source tables to ALREADY exist in the
DuckDB database, in schemas PEDAP and SENCE, as produced by the previously
validated PeDia DuckDB ingestion step.  It does not re-import raw files.

Expected raw DuckDB tables:
    PEDAP.PEDAPDexcomClarityCGM
    PEDAP.PEDAPDexcomClarityCalibration
    PEDAP.PEDAPOtherCGM
    PEDAP.PEDAPTandemBASALRATECHG
    PEDAP.PEDAPTandemBolusDelivered
    PEDAP.PEDAPTandemCGMDATAGXB
    PEDAP.PEDAPTandemUSERMODECHANGE
    SENCE.DeviceCGM
    SENCE."cgmAnalysis Ext"
    SENCE."cgmAnalysis RCT"

The raw tables must be immutable after URI generation because rowid is the
fallback row token for source tables that do not contain RecID. It matches
pandas row_index only if original ingestion preserved zero-based row order.
Existing CANONICAL views are retained; separate provenance adapters are used.
Unresolved Study Visits are not asserted without an optional crosswalk.
"""

import argparse
import importlib.util
import json
import re
import shutil
import sys
from itertools import combinations
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote

from rdflib import Graph, RDF, URIRef
from rdflib.namespace import XSD


# -----------------------------------------------------------------------------
# Fixed study scope: the ten high-volume/time-series source tables
# -----------------------------------------------------------------------------

TIME_SERIES_SOURCES: tuple[tuple[str, str], ...] = (
    ("PEDAP", "PEDAPDexcomClarityCGM"),
    ("PEDAP", "PEDAPDexcomClarityCalibration"),
    ("PEDAP", "PEDAPOtherCGM"),
    ("PEDAP", "PEDAPTandemBASALRATECHG"),
    ("PEDAP", "PEDAPTandemBolusDelivered"),
    ("PEDAP", "PEDAPTandemCGMDATAGXB"),
    ("PEDAP", "PEDAPTandemUSERMODECHANGE"),
    ("SENCE", "DeviceCGM"),
    ("SENCE", "cgmAnalysis Ext"),
    ("SENCE", "cgmAnalysis RCT"),
)

EXPECTED_CANONICAL_TABLES = {
    "CGM_Readings",
    "BasalRateChange",
    "BolusDelivery",
    "UserModeChange",
}
EXPECTED_TIME_RULE_COUNT = 44
EXPECTED_ENTITY_TEMPLATE_COUNT = 39
EXPECTED_RELATIONSHIP_TEMPLATE_COUNT = 45

EXPECTED_ENTITY_COUNTS_BY_SOURCE = {
    ("PEDAP", "PEDAPDexcomClarityCGM"): 3,
    ("PEDAP", "PEDAPDexcomClarityCalibration"): 3,
    ("PEDAP", "PEDAPOtherCGM"): 4,
    ("PEDAP", "PEDAPTandemBASALRATECHG"): 3,
    ("PEDAP", "PEDAPTandemBolusDelivered"): 3,
    ("PEDAP", "PEDAPTandemCGMDATAGXB"): 3,
    ("PEDAP", "PEDAPTandemUSERMODECHANGE"): 3,
    ("SENCE", "DeviceCGM"): 5,
    ("SENCE", "cgmAnalysis Ext"): 6,
    ("SENCE", "cgmAnalysis RCT"): 6,
}

EXPECTED_RELATIONSHIP_COUNTS_BY_SOURCE = {
    ("PEDAP", "PEDAPDexcomClarityCGM"): 4,
    ("PEDAP", "PEDAPDexcomClarityCalibration"): 1,
    ("PEDAP", "PEDAPOtherCGM"): 5,
    ("PEDAP", "PEDAPTandemBASALRATECHG"): 2,
    ("PEDAP", "PEDAPTandemBolusDelivered"): 2,
    ("PEDAP", "PEDAPTandemCGMDATAGXB"): 4,
    ("PEDAP", "PEDAPTandemUSERMODECHANGE"): 2,
    ("SENCE", "DeviceCGM"): 7,
    ("SENCE", "cgmAnalysis Ext"): 9,
    ("SENCE", "cgmAnalysis RCT"): 9,
}


PEDIA_RESOURCE_NS = "https://www.w3id.org/PeDia/resource/"
R2RML_NS = "http://www.w3.org/ns/r2rml#"

# Only these preprocessing transforms occur in the four current time-series
# canonical tables.  Anything new is rejected rather than silently translated
# incorrectly.
SUPPORTED_TIME_TRANSFORM_PATHS = {
    "Study Period.period",
}
SUPPORTED_TIME_TRANSFORM_ATTRIBUTE_NAMES = {
    "GlucoseValue",
    "GlucoseThreshold",
    "GlucoseComparator",
}

# Same comparator syntax as mapping_preprocessing.py.
GLUCOSE_RE_SQL = r"\s*(<=|>=|<|>)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*"


# -----------------------------------------------------------------------------
# Data classes
# -----------------------------------------------------------------------------

@dataclass(frozen=True)
class PropertySpec:
    column: str
    property_iri: str
    datatype_iri: str | None
    is_object_property: bool
    rule_path: str
    expression: str


@dataclass(frozen=True)
class EntityViewSpec:
    dataset: str
    source_table: str
    canonical_table: str
    entity_name: str
    class_iri: str
    canonical_view: str
    view_name: str
    subject_expression: str
    properties: tuple[PropertySpec, ...]
    join_sql: str = ""
    eligibility_sql: str = "TRUE"
    source_record_is_evidence: bool = False


@dataclass(frozen=True)
class RelationshipSpec:
    dataset: str
    source_table: str
    source_entity: str
    property_iri: str
    target_entity: str
    source_view: str
    target_view: str
    view_name: str


@dataclass
class VirtualizationPlan:
    mapper: Any
    canonical_views: dict[str, str]
    entity_specs: list[EntityViewSpec] = field(default_factory=list)
    relationship_specs: list[RelationshipSpec] = field(default_factory=list)


# -----------------------------------------------------------------------------
# Module loading: use the exact current PeDia mapper/preprocessor
# -----------------------------------------------------------------------------

def _load_module_from_path(module_name: str, path: str | Path):
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {module_name!r} from {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def load_pedia_mapper_module(
    mapper_path: str | Path,
    preprocessing_path: str | Path,
):
    # ontology_mapper imports mapping_preprocessing by this exact module name.
    _load_module_from_path("mapping_preprocessing", preprocessing_path)
    return _load_module_from_path("ontology_mapper", mapper_path)


# -----------------------------------------------------------------------------
# SQL lexical helpers
# -----------------------------------------------------------------------------

def qident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def sql_string(value: Any) -> str:
    if value is None:
        return "NULL"
    return "'" + str(value).replace("'", "''") + "'"


def safe_slug(value: str, max_len: int = 72) -> str:
    slug = re.sub(r"[^A-Za-z0-9]+", "_", value).strip("_").lower()
    if not slug:
        slug = "x"
    if len(slug) <= max_len:
        return slug
    import hashlib
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:8]
    return f"{slug[:max_len-9]}_{digest}"


def sql_text(column_sql: str) -> str:
    """Equivalent of is_missing + safe_text for source strings."""
    return f"NULLIF(regexp_replace(CAST({column_sql} AS VARCHAR), '^\\s+|\\s+$', '', 'g'), '')"


def sql_identity_text(column_sql: str) -> str:
    """Match safe_text for VARCHAR sources; never coerce textual IDs."""
    return sql_text(column_sql)


def sql_bool(column_sql: str) -> str:
    t = sql_text(column_sql)
    return (
        "CASE "
        f"WHEN LOWER({t}) IN ('true','yes','y','1','1.0') THEN TRUE "
        f"WHEN LOWER({t}) IN ('false','no','n','0','0.0') THEN FALSE "
        "ELSE NULL END"
    )


def sql_integer(column_sql: str) -> str:
    t = sql_text(column_sql)
    f = f"TRY_CAST({t} AS DOUBLE)"
    return (
        "CASE "
        f"WHEN {f} IS NOT NULL AND {f} = TRUNC({f}) "
        f"THEN TRY_CAST({f} AS BIGINT) ELSE NULL END"
    )


def sql_decimal(column_sql: str) -> str:
    return f"TRY_CAST({sql_text(column_sql)} AS DECIMAL(38,18))"


def sql_datetime(column_sql: str) -> str:
    t = sql_text(column_sql)
    # The first two formats reproduce the explicit SAS datetime parsing in the
    # PeDia preprocessing module.  The remaining alternatives cover the normal
    # timestamp formats already accepted by the DuckDB mapper.
    return (
        "COALESCE("
        f"try_strptime({t}, '%d%b%Y:%H:%M:%S.%f'),"
        f"try_strptime({t}, '%d%b%Y:%H:%M:%S'),"
        f"try_strptime({t}, '%Y-%m-%d %H:%M:%S.%f'),"
        f"try_strptime({t}, '%Y-%m-%d %H:%M:%S'),"
        f"TRY_CAST({t} AS TIMESTAMP)"
        ")"
    )


def sql_controlled_label(column_sql: str) -> str:
    """SQL version of strip_numeric_label_prefix for Study Period.period."""
    t = sql_text(column_sql)
    return (
        f"NULLIF(TRIM(regexp_replace({t}, "
        "'^[0-9]+\\s*(\\)|-)\\s*', '')), '')"
    )


def sql_case_mapping(value_expr: str, mapping: dict[str, URIRef]) -> str:
    if not mapping:
        return "NULL::VARCHAR"
    parts = ["CASE"]
    for source_value, iri in sorted(mapping.items(), key=lambda x: x[0]):
        parts.append(f"WHEN {value_expr} = {sql_string(source_value)} THEN {sql_string(str(iri))}")
    parts.append("ELSE NULL END")
    return " ".join(parts)


def sql_allowed_literal(value_expr: str, allowed: Iterable[str]) -> str:
    values = sorted(str(x) for x in allowed)
    if not values:
        return "NULL::VARCHAR"
    in_list = ", ".join(sql_string(v) for v in values)
    return f"CASE WHEN {value_expr} IN ({in_list}) THEN {value_expr} ELSE NULL END"


# -----------------------------------------------------------------------------
# Source-specific semantics for the mixed CGM_Readings canonical table.
# These decisions concern actual record type, not OWL class disjointness.
# The raw canonical values and source provenance are never changed.
# -----------------------------------------------------------------------------

CALIBRATION_SOURCES = {
    ("PEDAP", "PEDAPDexcomClarityCalibration"),
    ("PEDAP", "PEDAPOtherCGM"),
    ("SENCE", "DeviceCGM"),
}
SENSOR_SOURCES = {
    ("PEDAP", "PEDAPDexcomClarityCGM"),
    ("PEDAP", "PEDAPOtherCGM"),
    ("PEDAP", "PEDAPTandemCGMDATAGXB"),
    ("SENCE", "DeviceCGM"),
    ("SENCE", "cgmAnalysis Ext"),
    ("SENCE", "cgmAnalysis RCT"),
}


def calibration_eligibility(dataset: str, source_table: str, alias: str = "c") -> str:
    key = (dataset, source_table)
    if key == ("PEDAP", "PEDAPDexcomClarityCalibration"):
        return "TRUE"  # dedicated source table; no synthetic flag or type literal
    if key == ("PEDAP", "PEDAPOtherCGM"):
        return f"({sql_bool(alias + '.' + qident('IsCalibration'))}) IS TRUE"
    if key == ("SENCE", "DeviceCGM"):
        return f"LOWER({sql_text(alias + '.' + qident('RecordType'))}) = 'calibration'"
    return "FALSE"


def sensor_eligibility(dataset: str, source_table: str, alias: str = "c") -> str:
    key = (dataset, source_table)
    if key not in SENSOR_SOURCES:
        return "FALSE"
    if key == ("SENCE", "DeviceCGM"):
        # Explicit record type is itself evidence of a sensor record.
        return f"LOWER({sql_text(alias + '.' + qident('RecordType'))}) = 'cgm'"
    raw = sql_text(f'{alias}.{qident("CGM_Value")}')
    evidence = [f"TRY_CAST({raw} AS DECIMAL(38,18)) IS NOT NULL",
                f"regexp_full_match({raw}, {sql_string(GLUCOSE_RE_SQL)})"]
    if key == ("PEDAP", "PEDAPDexcomClarityCGM"):
        evidence.append(f"UPPER({sql_text(alias + '.' + qident('EventSubType'))}) IN ('HIGH','LOW')")
    if key == ("PEDAP", "PEDAPTandemCGMDATAGXB"):
        evidence.append(f"{sql_integer(alias + '.' + qident('HighLowIndicator'))} IN (0,1,2)")
    check = "(" + " OR ".join(evidence) + ")"
    if key == ("PEDAP", "PEDAPOtherCGM"):
        # Mixed source: absent/unknown flag is not an explicit negative flag.
        return f"({sql_bool(alias + '.' + qident('IsCalibration'))}) IS FALSE AND {check}"
    return check


def virtual_entity_eligibility(dataset, source_table, canonical_table, entity_name):
    """Return (SQL evidence, explicit record evidence), or None to exclude.

    The three calibration-capable sources are handled independently. The
    fingerstick calibration-value rule remains in the ontology for other data,
    but none of these ten sources establishes a fingerstick measurement.
    """
    if canonical_table != "CGM_Readings":
        return "TRUE", False
    key = (dataset, source_table)
    if entity_name == "CGM Calibration Event":
        return (calibration_eligibility(*key), True) if key in CALIBRATION_SOURCES else None
    if entity_name == "CGM Glucose Value Reading":
        return (sensor_eligibility(*key), True) if key in SENSOR_SOURCES else None
    if entity_name == "Fingerstick Glucose Measurement":
        return None
    # Do not create a StudyPeriod individual from the contextual placeholder
    # 'not specified'. Actual analytical phase/period records remain mapped.
    if entity_name == "Study Period" and key not in {
        ("SENCE", "cgmAnalysis Ext"), ("SENCE", "cgmAnalysis RCT")
    }:
        return None
    return "TRUE", False


# The static mapper already gates attendance, calibration provenance, upload
# actor, final status and randomization. These extra virtual exclusions avoid
# turning analytical context into actual participant assignment/visit actions.
VIRTUAL_CGM_CONTEXT_ONLY = {
    "isAssignedToTreatmentArm", "occursInStudyPeriod", "recordsDataSourceSystem",
}


# -----------------------------------------------------------------------------
# Current mapper rule -> DuckDB SQL expression
# -----------------------------------------------------------------------------

def property_expression(mapper: Any, rule: Any, alias: str = "c", *,
                        dataset: str | None = None, source_table: str | None = None) -> str:
    """Translate one current PeDia AttributeRule to DuckDB SQL.

    This translator is intentionally narrow.  It covers every rule currently
    used by CGM_Readings, BasalRateChange, BolusDelivery and UserModeChange and
    raises for an unexpected time-series transformation.
    """
    cols = list(rule.source_columns)
    if not cols:
        raise ValueError(f"Rule has no source columns: {rule.path}")
    if len(cols) != 1:
        raise NotImplementedError(
            f"Time-series rule unexpectedly uses multiple source columns: {rule.path}: {cols}"
        )

    col = f"{alias}.{qident(cols[0])}"
    if rule.path == "Participant.IntegratedParticipantId":
        return (
            f"{sql_identity_text(col)} || '_' || "
            f"UPPER(TRIM({alias}.dataset))"
        )
    if rule.path == "CGM Calibration Event.RecordType":
        # Emit the canonical literal only when it was explicitly recorded.
        return f"CASE WHEN LOWER({sql_text(col)}) = 'calibration' THEN 'Calibration' ELSE NULL END"
    if rule.path == "CGM Calibration Event.IsCalibration":
        return f"CASE WHEN ({sql_bool(col)}) IS TRUE THEN TRUE ELSE NULL END"

    # Attribute-name glucose transforms in mapping_preprocessing.py.
    if rule.attribute_name in SUPPORTED_TIME_TRANSFORM_ATTRIBUTE_NAMES:
        # Preserve numeric source values; parse only explicit comparators.
        raw = sql_text(col)
        is_threshold = f"regexp_full_match({raw}, {sql_string(GLUCOSE_RE_SQL)})"
        if rule.attribute_name == "GlucoseValue":
            return f"CASE WHEN {raw} IS NOT NULL AND NOT {is_threshold} THEN TRY_CAST({raw} AS DECIMAL(38,18)) ELSE NULL END"
        if rule.attribute_name == "GlucoseThreshold":
            extracted = f"regexp_extract({raw}, {sql_string(GLUCOSE_RE_SQL)}, 2)"
            return f"CASE WHEN {is_threshold} THEN TRY_CAST({extracted} AS DECIMAL(38,18)) ELSE NULL END"
        if rule.attribute_name == "GlucoseComparator":
            extracted = f"regexp_extract({raw}, {sql_string(GLUCOSE_RE_SQL)}, 1)"
            allowed = mapper.ontology.attribute_allowed_literals.get(rule.path)
            if allowed is not None:
                return sql_allowed_literal(
                    f"CASE WHEN {is_threshold} THEN {extracted} ELSE NULL END",
                    allowed,
                )
            return f"CASE WHEN {is_threshold} THEN {extracted} ELSE NULL END"

    # Exact-path transform for Study Period.period.
    transformed_text = None
    if rule.path == "Study Period.period":
        transformed_text = sql_controlled_label(col)
    elif rule.path in SUPPORTED_TIME_TRANSFORM_PATHS:
        raise NotImplementedError(f"Unsupported exact-path transform: {rule.path}")

    if rule.is_object_property:
        value_expr = transformed_text or sql_text(col)
        controlled = mapper.ontology.controlled_individuals.get(rule.path, {})
        return sql_case_mapping(value_expr, controlled)

    dt = rule.datatype
    if dt is None:
        expr = transformed_text or sql_text(col)
    elif dt == XSD.string:
        expr = transformed_text or sql_text(col)
    elif dt == XSD.boolean:
        expr = sql_bool(col)
    elif dt in {
        XSD.integer, XSD.int, XSD.long, XSD.short,
        XSD.nonNegativeInteger, XSD.positiveInteger,
        XSD.nonPositiveInteger, XSD.negativeInteger,
        XSD.unsignedInt, XSD.unsignedLong,
        XSD.unsignedShort, XSD.unsignedByte,
    }:
        expr = sql_integer(col)
    elif dt == XSD.decimal:
        expr = sql_decimal(col)
    elif dt in {XSD.float, XSD.double}:
        expr = f"TRY_CAST({sql_text(col)} AS DOUBLE)"
    elif dt == XSD.dateTime:
        expr = sql_datetime(col)
    elif dt == XSD.date:
        expr = f"TRY_CAST({sql_text(col)} AS DATE)"
    elif dt == XSD.time:
        expr = f"TRY_CAST({sql_text(col)} AS TIME)"
    else:
        # Time-series rules currently do not hit this branch, but retaining the
        # lexical form is the same fallback policy used by literal_for().
        expr = transformed_text or sql_text(col)

    allowed = mapper.ontology.attribute_allowed_literals.get(rule.path)
    if allowed is not None:
        expr = sql_allowed_literal(expr, allowed)
    return expr


# -----------------------------------------------------------------------------
# URI expressions: mirror IdentityResolver.make_uri
# -----------------------------------------------------------------------------

def row_token_expression(alias: str = "c") -> str:
    rec = sql_identity_text(f"{alias}.{qident('RecID')}")
    return f"COALESCE({rec}, CAST({alias}.source_row_index AS VARCHAR))"


def row_scoped_uri_expression(
    dataset: str,
    source_table: str,
    entity_name: str,
    *,
    alias: str = "c",
    suffix: str | None = None,
    token_expression: str | None = None,
) -> str:
    token = row_token_expression(alias) if token_expression is None else token_expression
    raw = (
        f"{sql_string(dataset)} || '|' || {sql_string(source_table)} || '|' || "
        f"{token} || '|' || {sql_string(entity_name)}"
    )
    digest = f"SUBSTR(sha1({raw}), 1, 16)"
    entity_segment = quote(entity_name, safe="")
    base = f"{sql_string(PEDIA_RESOURCE_NS + entity_segment + '/')} || {digest}"
    if suffix is not None:
        suffix_segment = quote(f"{suffix}_{dataset}", safe="")
        return f"{base} || {sql_string('/' + suffix_segment)}"
    return f"{base} || {sql_string('_' + dataset)}"


def keyed_uri_expression(
    dataset: str,
    entity_name: str,
    key_expr: str,
) -> str:
    entity_segment = quote(entity_name, safe="")
    # Python uses quote(f"{key}_{dataset}", safe="").  DuckDB url_encode is
    # therefore applied to the complete final identity segment.
    return (
        f"{sql_string(PEDIA_RESOURCE_NS + entity_segment + '/')} || "
        f"url_encode({key_expr} || {sql_string('_' + dataset)})"
    )


def visit_label_expression(column_sql: str) -> str:
    # IdentityResolver._visit_label: collapse whitespace, trim, lowercase.
    t = sql_text(column_sql)
    return f"LOWER(TRIM(regexp_replace({t}, '\\s+', ' ', 'g')))"


def subject_expression(
    entity_name: str,
    dataset: str,
    source_table: str,
    *,
    alias: str = "c",
) -> tuple[str, str]:
    """Return (subject expression, optional JOIN SQL)."""
    if entity_name == "Participant":
        key = sql_identity_text(f"{alias}.{qident('PtID')}")
        return keyed_uri_expression(dataset, entity_name, key), ""

    if entity_name == "Insulin Bolus Delivery":
        # Bolus RecID is reused across participants; use the verified row key.
        token = f"'row:' || CAST({alias}.source_row_index AS VARCHAR)"
        return row_scoped_uri_expression(dataset, source_table, entity_name,
                                         alias=alias, token_expression=token), ""

    if entity_name == "Study Visit":
        # No authoritative ID exists in the ten raw tables. A visit label
        # alone is not an identity. Only an optional unique bridge resolves it.
        ptid_col = f"{alias}.{qident('PtID')}"
        visit_col = f"{alias}.{qident('visit')}"
        join = (
            "LEFT JOIN pedia_visit_crosswalk cw ON "
            f"cw.dataset = {alias}.dataset "
            f"AND cw.ptid = {sql_identity_text(ptid_col)} "
            f"AND cw.visit_label = {visit_label_expression(visit_col)}"
        )
        return "cw.visit_uri", join

    if entity_name == "Device Identification":
        raise NotImplementedError(
            "Device Identification is not a current time-series entity. "
            "If introduced, implement SourceDeviceID/DevSerialNumber identity explicitly."
        )

    if entity_name == "Device Data Upload":
        # The verified SENCE reference is DeviceCGM.ParentNDeviceUploadsID ->
        # DeviceUploads.RecID. Preserve the existing static upload IRI.
        if (dataset, source_table) == ("SENCE", "DeviceCGM"):
            token = sql_identity_text(f"{alias}.{qident('ParentNDeviceUploadsID')}")
            return row_scoped_uri_expression(
                dataset, "DeviceUploads", entity_name, alias=alias,
                suffix="upload-context", token_expression=token,
            ), ""
        return row_scoped_uri_expression(
            dataset, source_table, entity_name, alias=alias, suffix="upload-context"
        ), ""

    return row_scoped_uri_expression(dataset, source_table, entity_name, alias=alias), ""


# -----------------------------------------------------------------------------
# Canonical DuckDB views: source -> canonical columns (all lexical VARCHAR)
# -----------------------------------------------------------------------------

def canonical_view_names() -> dict[str, str]:
    return {
        "CGM_Readings": "pedia_c_cgm_readings",
        "BasalRateChange": "pedia_c_basal_rate_change",
        "BolusDelivery": "pedia_c_bolus_delivery",
        "UserModeChange": "pedia_c_user_mode_change",
    }


def _source_view_for(mapper: Any, dataset: str, source_table: str):
    views = mapper.canonical.source_views.get((dataset, source_table), [])
    if len(views) != 1:
        raise ValueError(
            f"Expected exactly one canonical view for {(dataset, source_table)}, got {len(views)}"
        )
    return views[0]


def build_canonical_view_sql(
    mapper: Any,
) -> tuple[list[str], dict[str, str]]:

    names = canonical_view_names()
    statements = []

    for canonical_table, view_name in names.items():

        canonical_ref = (
            f'{qident("CANONICAL")}.'
            f'{qident(canonical_table)}'
        )

        statements.append(
            f"CREATE OR REPLACE VIEW {qident(view_name)} AS\n"
            f"SELECT * FROM {canonical_ref};"
        )

    return statements, names


# -----------------------------------------------------------------------------
# Entity semantic views
# -----------------------------------------------------------------------------

def build_entity_specs(mapper: Any, canonical_names: dict[str, str]) -> list[EntityViewSpec]:
    specs: list[EntityViewSpec] = []

    for dataset, source_table in TIME_SERIES_SOURCES:
        source_view = _source_view_for(mapper, dataset, source_table)
        canonical_table = source_view.canonical_table
        available = set(source_view.rename_map.values()) | set(source_view.contextual_values.keys())

        entity_names = sorted({
            rule.entity_name
            for rule in mapper.conceptual.rules_by_table.get(canonical_table, [])
        })

        for entity_name in entity_names:
            evidence = virtual_entity_eligibility(dataset, source_table, canonical_table, entity_name)
            if evidence is None:
                continue
            eligibility_sql, source_record_is_evidence = evidence
            rules = mapper.conceptual.rules_by_entity_table.get((canonical_table, entity_name), [])
            applicable = [
                rule for rule in rules
                if any(col in available for col in rule.source_columns)
            ]
            if not applicable:
                continue

            class_iri = mapper.ontology.entity_to_class.get(entity_name)
            if class_iri is None:
                raise ValueError(f"No ontology class for time-series entity {entity_name!r}")

            prop_specs: list[PropertySpec] = []
            for idx, rule in enumerate(applicable):
                # Current time-series rules each use one source column.  If a
                # future schema changes that contract, fail visibly.
                if not any(col in available for col in rule.source_columns):
                    continue
                expr = property_expression(mapper, rule, alias="c", dataset=dataset, source_table=source_table)
                prop_specs.append(PropertySpec(
                    column=f"p{idx:02d}",
                    property_iri=str(rule.property_iri),
                    datatype_iri=str(rule.datatype) if rule.datatype else None,
                    is_object_property=bool(rule.is_object_property),
                    rule_path=rule.path,
                    expression=expr,
                ))

            if not prop_specs:
                continue

            subj_expr, join_sql = subject_expression(
                entity_name, dataset, source_table, alias="c"
            )
            base = f"{dataset}_{source_table}_{entity_name}"
            view_name = "pedia_v_e_" + safe_slug(base, max_len=88)

            specs.append(EntityViewSpec(
                dataset=dataset,
                source_table=source_table,
                canonical_table=canonical_table,
                entity_name=entity_name,
                class_iri=str(class_iri),
                canonical_view=canonical_names[canonical_table],
                view_name=view_name,
                subject_expression=subj_expr,
                properties=tuple(prop_specs),
                join_sql=join_sql,
                eligibility_sql=eligibility_sql,
                source_record_is_evidence=source_record_is_evidence,
            ))

    return specs


def entity_view_sql(spec: EntityViewSpec) -> str:
    cols = [
        "c.dataset AS dataset",
        "c.source_table AS source_table",
        "c.source_row_index AS source_row_index",
        f"{spec.subject_expression} AS subject_uri",
    ]
    cols.extend(f"{p.expression} AS {qident(p.column)}" for p in spec.properties)

    inner = (
        "SELECT\n        " + ",\n        ".join(cols)
        + f"\n    FROM {qident(spec.canonical_view)} AS c\n"
        + (f"    {spec.join_sql}\n" if spec.join_sql else "")
        + f"    WHERE c.dataset = {sql_string(spec.dataset)} "
          f"AND c.source_table = {sql_string(spec.source_table)}"
          f" AND ({spec.eligibility_sql})"
    )
    exists = ("TRUE" if spec.source_record_is_evidence else
              " OR ".join(f"x.{qident(p.column)} IS NOT NULL" for p in spec.properties))

    return (
        f"CREATE OR REPLACE VIEW {qident(spec.view_name)} AS\n"
        "SELECT *\nFROM (\n    " + inner.replace("\n", "\n    ") + "\n) AS x\n"
        f"WHERE x.subject_uri IS NOT NULL AND ({exists});"
    )


# -----------------------------------------------------------------------------
# Relationship templates: derive mechanically from current mapper behavior
# -----------------------------------------------------------------------------

def _source_probe_row(mapper, dataset, source_table):
    view = _source_view_for(mapper, dataset, source_table)
    available = set(view.rename_map.values()) | set(view.contextual_values)
    row = dict(view.contextual_values)
    # Probe source availability, not observed values. These are never written
    # to DuckDB or RDF output. None of the retained virtual relationships has
    # a value-dependent gate beyond the eligible entity-view endpoints.
    for key, value in {
        "PtID": "1", "RecID": "1", "visit": "Week 1", "period": "Baseline",
        "TrtGroup": "BGM", "ParentNDeviceUploadsID": "10",
    }.items():
        if key in available:
            row[key] = value
    return row


def _probe_relationships(mapper, specs, row):
    """Reuse actual mapper's ontology-path, direction and eligibility logic."""
    if not specs:
        return set()
    spec = specs[0]
    # Always use the module that load_pedia_mapper_module actually loaded;
    # never import a separately named, possibly stale mapper from sys.path.
    module = sys.modules[type(mapper).__module__]
    instances = [module.RowInstance(s.entity_name, URIRef(s.class_iri),
                                    URIRef(f"urn:pedia:virtual-probe:{i}"))
                 for i, s in enumerate(specs)]
    names = {x.subject: x.entity_name for x in instances}
    graph = Graph()
    mapper._add_row_object_properties(
        graph, instances, dataset=spec.dataset, source_table=spec.source_table,
        canonical_table=spec.canonical_table, row_index=0, canonical_row=row,
    )
    return {(names[a], str(p), names[b]) for a, p, b in graph
            if not (spec.canonical_table == "CGM_Readings" and
                    str(p).rsplit("#", 1)[-1] in VIRTUAL_CGM_CONTEXT_ONLY)}


def _valid_entity_combinations(specs):
    # Calibration and sensor-record categories are mutually exclusive in the
    # current sources. Explicit source gates are enforced by the SQL views.
    # Probe all feasible endpoint subsets, not one synthetic full source row.
    for count in range(len(specs) + 1):
        for subset in combinations(specs, count):
            names = {s.entity_name for s in subset}
            if {"CGM Calibration Event", "CGM Glucose Value Reading"} <= names:
                continue
            yield list(subset)


def derive_relationship_templates(mapper: Any, entity_specs=None):
    """Return source-specific relationships from eligible virtual endpoints.

    Calibration/fingerstick semantics are not inferred from non-null fields.
    Probe all valid entity subsets and reject a non-monotone endpoint contract
    before translating it to row-provenance SQL joins.
    """
    if entity_specs is None:
        entity_specs = build_entity_specs(mapper, canonical_view_names())
    result = []
    # Probe on a temporary report, so synthetic tests do not pollute mapping
    # diagnostics on the actual mapper object.
    old_report = mapper.report
    mapper.report = type(old_report)()
    try:
        for dataset, source_table in TIME_SERIES_SOURCES:
            specs = [e for e in entity_specs if (e.dataset, e.source_table) == (dataset, source_table)]
            row = _source_probe_row(mapper, dataset, source_table)
            observations = []
            possible = set()
            for subset in _valid_entity_combinations(specs):
                actual = _probe_relationships(mapper, subset, row)
                names = {s.entity_name for s in subset}
                observations.append((names, actual))
                possible.update(actual)
            for names, actual in observations:
                predicted = {r for r in possible if r[0] in names and r[2] in names}
                if actual != predicted:
                    raise ValueError(f"Relationship presence contract changed: {dataset}/{source_table}, {names}")
            result.extend((dataset, source_table, *r) for r in sorted(possible))
    finally:
        mapper.report = old_report
    return result


def build_relationship_specs(mapper: Any, entity_specs: list[EntityViewSpec]) -> list[RelationshipSpec]:
    by_key = {(s.dataset, s.source_table, s.entity_name): s for s in entity_specs}
    result = []
    for dataset, source_table, source_entity, prop_iri, target_entity in derive_relationship_templates(mapper, entity_specs):
        src = by_key[(dataset, source_table, source_entity)]
        tgt = by_key[(dataset, source_table, target_entity)]
        base = f"{dataset}_{source_table}_{source_entity}_{prop_iri}_{target_entity}"
        result.append(RelationshipSpec(
            dataset=dataset, source_table=source_table,
            source_entity=source_entity, property_iri=prop_iri, target_entity=target_entity,
            source_view=src.view_name, target_view=tgt.view_name,
            view_name="pedia_v_r_" + safe_slug(base, max_len=92),
        ))
    return result


def relationship_view_sql(spec: RelationshipSpec) -> str:
    return f"""CREATE OR REPLACE VIEW {qident(spec.view_name)} AS
SELECT DISTINCT
    s.dataset,
    s.source_table,
    s.source_row_index,
    s.subject_uri AS source_uri,
    t.subject_uri AS target_uri
FROM {qident(spec.source_view)} AS s
JOIN {qident(spec.target_view)} AS t
  ON t.dataset = s.dataset
 AND t.source_table = s.source_table
 AND t.source_row_index = s.source_row_index
WHERE s.subject_uri IS NOT NULL
  AND t.subject_uri IS NOT NULL
  AND s.subject_uri <> t.subject_uri;"""


# -----------------------------------------------------------------------------
# Study Visit crosswalk relational helper
# -----------------------------------------------------------------------------

def visit_crosswalk_sql(crosswalk_csv: str | Path | None) -> list[str]:
    """Create the unique Study Visit bridge used by virtual cgmAnalysis rows.

    Optional CSV columns (exact names):
        dataset, PtID, Visit, ParentLoginVisitID

    If omitted, preserve the existing table or create an empty one. Unresolved Study Visit resources and
    relationships are not asserted. This intentionally differs from the static
    mapper's row-scoped fallback; no static mapping run is required.
    """
    if crosswalk_csv is None:
        return ["""CREATE TABLE IF NOT EXISTS pedia_visit_crosswalk AS
SELECT
    NULL::VARCHAR AS dataset,
    NULL::VARCHAR AS ptid,
    NULL::VARCHAR AS visit_label,
    NULL::VARCHAR AS parent_login_visit_id,
    NULL::VARCHAR AS visit_uri
WHERE FALSE;"""]

    path = Path(crosswalk_csv).resolve().as_posix()
    # Build only unambiguous (dataset, PtID, normalized Visit) keys.  This is
    # the SQL equivalent of IdentityResolver.register_study_visit_crosswalk().
    return [f"""CREATE OR REPLACE TABLE pedia_visit_crosswalk AS
WITH raw AS (
    SELECT
        UPPER(TRIM(CAST(dataset AS VARCHAR))) AS dataset,
        {sql_text("PtID")} AS ptid_raw,
        {sql_text("Visit")} AS visit_raw,
        {sql_text("ParentLoginVisitID")} AS parent_raw
    FROM read_csv_auto({sql_string(path)}, HEADER=TRUE, ALL_VARCHAR=TRUE)
), norm AS (
    SELECT
        dataset,
        ptid_raw AS ptid,
        LOWER(TRIM(regexp_replace(visit_raw, '\\s+', ' ', 'g'))) AS visit_label,
        parent_raw AS parent_login_visit_id
    FROM raw
    WHERE dataset IN ('PEDAP', 'SENCE')
      AND ptid_raw IS NOT NULL
      AND visit_raw IS NOT NULL
      AND parent_raw IS NOT NULL
), grouped AS (
    SELECT
        dataset,
        ptid,
        visit_label,
        MIN(parent_login_visit_id) AS parent_login_visit_id,
        COUNT(DISTINCT parent_login_visit_id) AS n_parent_ids
    FROM norm
    GROUP BY dataset, ptid, visit_label
)
SELECT
    dataset,
    ptid,
    visit_label,
    parent_login_visit_id,
    {sql_string(PEDIA_RESOURCE_NS + quote('Study Visit', safe='') + '/')} ||
        url_encode(parent_login_visit_id || '_' || dataset) AS visit_uri
FROM grouped
WHERE n_parent_ids = 1;"""]


# -----------------------------------------------------------------------------
# R2RML generation
# -----------------------------------------------------------------------------

def ttl_iri(iri: str) -> str:
    return f"<{iri}>"


def mapping_ttl(
    entity_specs: list[EntityViewSpec],
    relationship_specs: list[RelationshipSpec],
) -> str:
    lines = [
        f"@prefix rr: <{R2RML_NS}> .",
        "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .",
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .",
        "@prefix map: <https://www.w3id.org/PeDia/mapping/> .",
        "",
        "# Generated PeDia R2RML mapping for Ontop virtualization.",
        "# Time-series rows remain in DuckDB; no RDF data file is created.",
        "",
    ]

    for i, spec in enumerate(entity_specs, start=1):
        map_name = f"map:Entity_{i:03d}_{safe_slug(spec.entity_name, 32)}"
        lines.extend([
            f"# {spec.dataset} / {spec.source_table} / {spec.entity_name}",
            f"{map_name} a rr:TriplesMap ;",
            f"    rr:logicalTable [ rr:tableName {json.dumps(spec.view_name)} ] ;",
            "    rr:subjectMap [",
            "        rr:column \"subject_uri\" ;",
            "        rr:termType rr:IRI ;",
            f"        rr:class {ttl_iri(spec.class_iri)}",
            "    ] ;",
        ])
        for p in spec.properties:
            lines.extend([
                "    rr:predicateObjectMap [",
                f"        rr:predicate {ttl_iri(p.property_iri)} ;",
                "        rr:objectMap [",
                f"            rr:column {json.dumps(p.column)} ;",
            ])
            if p.is_object_property:
                lines.append("            rr:termType rr:IRI")
            elif p.datatype_iri:
                lines.append(f"            rr:datatype {ttl_iri(p.datatype_iri)}")
            lines.extend([
                "        ]",
                "    ] ;",
            ])
        # Remove trailing semicolon by ending with a harmless rdf:type map is
        # unnecessary; Turtle permits the final predicateObjectMap semicolon
        # before '.', but we normalize it for readability.
        lines[-1] = "    ] ."
        lines.append("")

    for i, spec in enumerate(relationship_specs, start=1):
        map_name = f"map:Relationship_{i:03d}_{safe_slug(spec.source_entity, 20)}"
        lines.extend([
            f"# {spec.dataset} / {spec.source_table}: {spec.source_entity} -> {spec.target_entity}",
            f"{map_name} a rr:TriplesMap ;",
            f"    rr:logicalTable [ rr:tableName {json.dumps(spec.view_name)} ] ;",
            "    rr:subjectMap [",
            "        rr:column \"source_uri\" ;",
            "        rr:termType rr:IRI",
            "    ] ;",
            "    rr:predicateObjectMap [",
            f"        rr:predicate {ttl_iri(spec.property_iri)} ;",
            "        rr:objectMap [",
            "            rr:column \"target_uri\" ;",
            "            rr:termType rr:IRI",
            "        ]",
            "    ] .",
            "",
        ])

    return "\n".join(lines).rstrip() + "\n"


# -----------------------------------------------------------------------------
# Plan creation and validation
# -----------------------------------------------------------------------------

def validate_time_transform_contract(mapper_module: Any, mapper: Any) -> None:
    """Fail if a current time-series rule uses a transform not translated here.

    This prevents a future preprocessing edit from silently changing the Python
    mapper while the SQL virtualization layer continues to use stale semantics.
    """
    path_registry = getattr(mapper_module, "ATTRIBUTE_TRANSFORMS", {})
    name_registry = getattr(mapper_module, "ATTRIBUTE_NAME_TRANSFORMS", {})
    unsupported: list[str] = []
    for table in sorted(EXPECTED_CANONICAL_TABLES):
        for rule in mapper.conceptual.rules_by_table.get(table, []):
            if rule.path in path_registry and rule.path not in SUPPORTED_TIME_TRANSFORM_PATHS:
                unsupported.append(f"path transform {rule.path}")
            elif (
                rule.path not in path_registry
                and rule.attribute_name in name_registry
                and rule.attribute_name not in SUPPORTED_TIME_TRANSFORM_ATTRIBUTE_NAMES
            ):
                unsupported.append(
                    f"attribute-name transform {rule.entity_name}.{rule.attribute_name}"
                )
    if unsupported:
        raise RuntimeError(
            "Unsupported preprocessing transform(s) now affect the time-series model:\n- "
            + "\n- ".join(sorted(set(unsupported)))
            + "\nExtend the SQL translator before regenerating Ontop mappings."
        )


def build_plan(mapper: Any, *, strict_current_model: bool = True) -> VirtualizationPlan:
    canonical_sql, canonical_names = build_canonical_view_sql(mapper)
    del canonical_sql  # generated again when writing DDL; names are needed here

    entity_specs = build_entity_specs(mapper, canonical_names)
    relationship_specs = build_relationship_specs(mapper, entity_specs)

    relevant_rules = sum(
        len(mapper.conceptual.rules_by_table.get(table, []))
        for table in EXPECTED_CANONICAL_TABLES
    )

    if strict_current_model:
        checks = {
            "time-series source count": (len(TIME_SERIES_SOURCES), 10),
            "time-series semantic rule count": (relevant_rules, EXPECTED_TIME_RULE_COUNT),
            "source-specific entity template count": (len(entity_specs), EXPECTED_ENTITY_TEMPLATE_COUNT),
            "source-specific relationship template count": (
                len(relationship_specs), EXPECTED_RELATIONSHIP_TEMPLATE_COUNT
            ),
        }
        bad = [f"{name}: got {got}, expected {exp}" for name, (got, exp) in checks.items() if got != exp]
        entity_counts = {
            key: sum(1 for s in entity_specs if (s.dataset, s.source_table) == key)
            for key in TIME_SERIES_SOURCES
        }
        relationship_counts = {
            key: sum(1 for r in relationship_specs if (r.dataset, r.source_table) == key)
            for key in TIME_SERIES_SOURCES
        }
        for key, expected in EXPECTED_ENTITY_COUNTS_BY_SOURCE.items():
            got = entity_counts.get(key, 0)
            if got != expected:
                bad.append(
                    f"entity templates for {key[0]}/{key[1]}: got {got}, expected {expected}"
                )
        for key, expected in EXPECTED_RELATIONSHIP_COUNTS_BY_SOURCE.items():
            got = relationship_counts.get(key, 0)
            if got != expected:
                bad.append(
                    f"relationship templates for {key[0]}/{key[1]}: got {got}, expected {expected}"
                )

        if bad:
            raise RuntimeError(
                "Current PeDia semantic model no longer matches the validated time-series snapshot:\n- "
                + "\n- ".join(bad)
                + "\nReview the changed schema/ontology/mapper before regenerating Ontop mappings."
            )

    view_names = [s.view_name for s in entity_specs + relationship_specs]
    if len(view_names) != len(set(view_names)):
        raise ValueError("Generated semantic view name collision")
    return VirtualizationPlan(
        mapper=mapper,
        canonical_views=canonical_names,
        entity_specs=entity_specs,
        relationship_specs=relationship_specs,
    )


def build_duckdb_statements(
    plan: VirtualizationPlan,
    *,
    visit_crosswalk_csv: str | Path | None = None,
) -> list[str]:
    canonical_statements, _ = build_canonical_view_sql(plan.mapper)
    statements: list[str] = []
    statements.extend(visit_crosswalk_sql(visit_crosswalk_csv))
    statements.extend(canonical_statements)
    statements.extend(entity_view_sql(spec) for spec in plan.entity_specs)
    statements.extend(relationship_view_sql(spec) for spec in plan.relationship_specs)
    return statements


def build_duckdb_ddl(
    plan: VirtualizationPlan,
    *,
    visit_crosswalk_csv: str | Path | None = None,
) -> str:
    statements = build_duckdb_statements(
        plan, visit_crosswalk_csv=visit_crosswalk_csv
    )
    header = (
        "-- Generated PeDia DuckDB semantic views for Ontop virtualization.\n"
        "-- No RDF rows are materialized by this SQL.\n\n"
    )
    return header + "\n\n".join(statements).rstrip() + "\n"


def report_dict(plan: VirtualizationPlan) -> dict[str, Any]:
    mapper = plan.mapper
    source_counts: dict[str, Any] = {}
    for dataset, source_table in TIME_SERIES_SOURCES:
        entities = [
            s.entity_name for s in plan.entity_specs
            if s.dataset == dataset and s.source_table == source_table
        ]
        relationships = [
            {
                "source_entity": r.source_entity,
                "property": r.property_iri,
                "target_entity": r.target_entity,
            }
            for r in plan.relationship_specs
            if r.dataset == dataset and r.source_table == source_table
        ]
        source_counts[f"{dataset}/{source_table}"] = {
            "entity_template_count": len(entities),
            "entities": entities,
            "entity_eligibility": {s.entity_name: s.eligibility_sql for s in plan.entity_specs if (s.dataset, s.source_table) == (dataset, source_table)},
            "relationship_template_count": len(relationships),
            "relationships": relationships,
        }

    relevant_rules = [
        {
            "canonical_table": rule.canonical_table,
            "entity": rule.entity_name,
            "attribute": rule.attribute_name,
            "path": rule.path,
            "property": str(rule.property_iri),
            "datatype": str(rule.datatype) if rule.datatype else None,
            "is_object_property": bool(rule.is_object_property),
            "source_columns": list(rule.source_columns),
        }
        for table in sorted(EXPECTED_CANONICAL_TABLES)
        for rule in mapper.conceptual.rules_by_table.get(table, [])
    ]

    return {
        "time_series_sources": [list(x) for x in TIME_SERIES_SOURCES],
        "canonical_tables": sorted(EXPECTED_CANONICAL_TABLES),
        "canonical_views": plan.canonical_views,
        "semantic_rule_count": len(relevant_rules),
        "emitted_rule_count": len({(e.canonical_table, prop.rule_path) for e in plan.entity_specs for prop in e.properties}),
        "semantic_rules": relevant_rules,
        "entity_template_count": len(plan.entity_specs),
        "relationship_template_count": len(plan.relationship_specs),
        "source_summary": source_counts,
        "notes": {
            "rdf_materialized": False,
            "glucose_numeric_sentinels": "Preserve recorded numerical glucose values for every source, including 39, 401 and 0. Threshold and comparator are extracted only from explicit comparator-coded source values; no threshold is inferred from numeric values or flags.",
            "calibration_event_semantics": "Dedicated PEDAP calibration source, positive IsCalibration in PEDAPOtherCGM, or RecordType=Calibration in SENCE DeviceCGM. No negative or ordinary CGM record becomes a calibration event. CalibrationValue is an event input, not evidence of a fingerstick measurement. SENCE display values are not calibration inputs.",
            "mixed_cgm_record_policy": "Unknown/missing classification flags in mixed sources are not interpreted as negative. The raw rows remain in DuckDB. Dedicated sensor sources require a numeric/threshold value or documented range flag; an explicit SENCE CGM record type is sufficient record evidence.",
            "analytical_context": "Keep assigned reading-to-visit/period/treatment context. Do not assert attendance, actual randomization, visit-generated calibration or other visit actions from analytical CGM rows. No StudyPeriod from 'not specified' placeholder.",
            "verified_identity_changes": "SENCE DeviceCGM upload references use the same IRI as DeviceUploads. Bolus deliveries use dataset, source table and tagged source row index; RecID is not a unique key and BolusID remains a mapped property. Existing data source, study-period and treatment-arm identities are unchanged.",
            "study_visit_bridge": "Optional unique crosswalk only; unresolved Study Visit entities and links are suppressed. Raw visit labels remain in DuckDB. No ordinary tables are imported.",
            "canonical_adapters": "Four pedia_c_* views reference existing CANONICAL views; neither raw tables nor CANONICAL views are modified.",
            "identity_lexical_policy": "VARCHAR identifiers are trimmed but otherwise preserved, matching safe_text on string input.",
            "template_counts": "Counts describe potential mappings, not populated resources. Study Visit views are empty without a bridge.",
        },
    }


# -----------------------------------------------------------------------------
# DuckDB application / validation
# -----------------------------------------------------------------------------

def _import_duckdb():
    try:
        import duckdb  # type: ignore
    except ImportError as exc:
        raise ImportError(
            "duckdb is required to apply the generated views. Install it in the "
            "same Python environment used for your PeDia DuckDB notebook."
        ) from exc
    return duckdb


def validate_raw_tables(con: Any) -> None:
    errors: list[str] = []
    for dataset, source_table in TIME_SERIES_SOURCES:
        ref = f"{qident(dataset)}.{qident(source_table)}"
        try:
            # rowid is required for exact fallback identity where RecID is absent.
            con.execute(f"SELECT rowid FROM {ref} LIMIT 1")
        except Exception as exc:
            errors.append(f"{dataset}/{source_table}: {exc}")
    if errors:
        raise RuntimeError(
            "Required PeDia time-series raw tables/rowid are not available in DuckDB:\n- "
            + "\n- ".join(errors)
        )


def apply_duckdb_statements(duckdb_path: str | Path, statements: list[str], plan: VirtualizationPlan) -> dict[str, Any]:
    duckdb = _import_duckdb()
    db_path = Path(duckdb_path).resolve()
    if not db_path.exists():
        raise FileNotFoundError(
            f"DuckDB database does not exist: {db_path}. Run the validated PeDia "
            "time-series ingestion step first."
        )

    con = duckdb.connect(str(db_path))
    try:
        validate_raw_tables(con)
        con.execute("BEGIN TRANSACTION")
        try:
            for statement in statements:
                con.execute(statement)
            # Bind every generated view before committing any changes.
            canonical_checks = {}
            for view_name in canonical_view_names().values():
                canonical_checks[view_name] = con.execute(
                    f"SELECT * FROM {qident(view_name)} LIMIT 0"
                ).description is not None
            entity_checks = {}
            for spec in plan.entity_specs:
                entity_checks[spec.view_name] = con.execute(
                    f"SELECT * FROM {qident(spec.view_name)} LIMIT 0"
                ).description is not None
            relationship_checks = {}
            for spec in plan.relationship_specs:
                relationship_checks[spec.view_name] = con.execute(
                    f"SELECT * FROM {qident(spec.view_name)} LIMIT 0"
                ).description is not None
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        return {
            "applied": True,
            "database": str(db_path),
            "canonical_views_valid": canonical_checks,
            "entity_views_valid": entity_checks,
            "relationship_views_valid": relationship_checks,
        }
    finally:
        con.close()


# -----------------------------------------------------------------------------
# Main public function
# -----------------------------------------------------------------------------

def prepare_pedia_time_series_virtualization(
    *,
    duckdb_path: str | Path,
    canonical_schema_path: str | Path,
    conceptual_schema_path: str | Path,
    ontology_path: str | Path,
    mapper_path: str | Path,
    preprocessing_path: str | Path,
    output_dir: str | Path = "pedia_virtualization",
    visit_crosswalk_csv: str | Path | None = None,
    apply_to_duckdb: bool = True,
    strict_current_model: bool = True,
) -> dict[str, Any]:
    """Generate and optionally apply the final PeDia virtual time-series mapper.

    Outputs
    -------
    duckdb_virtual_views.sql
        Canonical + semantic + relationship views.
    mapping.ttl
        R2RML mapping consumed by Ontop.
    ontop.properties
        DuckDB JDBC + mapping + ontology paths in the same style used by
        MontoFlow.
    PeDia_Ontology.ttl
        Copy of the ontology used for this generated mapping.
    virtualization_report.json
        Exact rules/entities/relationships generated from the current mapper.

    No RDF data file is generated.
    """
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    mapper_module = load_pedia_mapper_module(mapper_path, preprocessing_path)
    mapper = mapper_module.OntologyDataMapper.from_files(
        canonical_schema_path,
        conceptual_schema_path,
        ontology_path,
    )

    if mapper.report.missing_ontology_paths:
        raise RuntimeError(
            "The current mapper reports missing ontology paths before virtualization: "
            + repr(sorted(set(mapper.report.missing_ontology_paths)))
        )
    if mapper.ontology.controlled_value_ambiguities:
        raise RuntimeError(
            "Controlled-value ambiguities must be resolved before generating virtual mappings: "
            + repr(mapper.ontology.controlled_value_ambiguities)
        )

    validate_time_transform_contract(mapper_module, mapper)
    plan = build_plan(mapper, strict_current_model=strict_current_model)
    duckdb_statements = build_duckdb_statements(
        plan, visit_crosswalk_csv=visit_crosswalk_csv
    )
    ddl = (
        "-- Generated PeDia DuckDB semantic views for Ontop virtualization.\n"
        "-- No RDF rows are materialized by this SQL.\n\n"
        + "\n\n".join(duckdb_statements).rstrip()
        + "\n"
    )
    ttl = mapping_ttl(plan.entity_specs, plan.relationship_specs)

    # Turtle syntax validation.  This also catches the missing rr: prefix issue
    # present in the supplied upstream MontoFlow mapping.ttl.
    Graph().parse(data=ttl, format="turtle")

    ddl_path = output_dir / "duckdb_virtual_views.sql"
    mapping_path = output_dir / "mapping.ttl"
    properties_path = output_dir / "ontop.properties"
    report_path = output_dir / "virtualization_report.json"
    ontology_copy = output_dir / "PeDia_Ontology.ttl"

    application = (
        apply_duckdb_statements(duckdb_path, duckdb_statements, plan)
        if apply_to_duckdb else {
            "applied": False,
            "reason": "apply_to_duckdb=False; SQL was generated but not executed",
        }
    )
    ddl_path.write_text(ddl, encoding="utf-8")
    mapping_path.write_text(ttl, encoding="utf-8")
    shutil.copy2(Path(ontology_path).resolve(), ontology_copy)

    db_abs = Path(duckdb_path).resolve().as_posix()
    properties = (
        "# PeDia DuckDB JDBC connection (same Ontop pattern as MontoFlow)\n"
        f"jdbc.url=jdbc:duckdb:{db_abs}\n"
        "jdbc.driver=org.duckdb.DuckDBDriver\n\n"
        "# Ontop files\n"
        "ontop.mapping.file=mapping.ttl\n"
        "ontop.owl.file=PeDia_Ontology.ttl\n"
    )
    properties_path.write_text(properties, encoding="utf-8")

    report = report_dict(plan)
    report["files"] = {
        "duckdb": db_abs,
        "duckdb_sql": str(ddl_path),
        "mapping_ttl": str(mapping_path),
        "ontop_properties": str(properties_path),
        "ontology_copy": str(ontology_copy),
    }

    report["duckdb_application"] = application
    report["visit_crosswalk_csv"] = (
        str(Path(visit_crosswalk_csv).resolve()) if visit_crosswalk_csv else None
    )

    report_path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    return {
        "duckdb_sql": ddl_path,
        "mapping_ttl": mapping_path,
        "ontop_properties": properties_path,
        "ontology": ontology_copy,
        "report": report_path,
        "entity_template_count": len(plan.entity_specs),
        "relationship_template_count": len(plan.relationship_specs),
        "semantic_rule_count": len(report["semantic_rules"]),
        "duckdb_application": report["duckdb_application"],
    }


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------

def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Generate PeDia DuckDB/Ontop virtualization mappings for the ten time-series sources."
    )
    p.add_argument("--duckdb", required=True, help="Existing PeDia DuckDB database")
    p.add_argument("--canonical", required=True, help="Final canonical schema JSON")
    p.add_argument("--conceptual", required=True, help="Final conceptual schema JSON")
    p.add_argument("--ontology", required=True, help="Final PeDia ontology TTL")
    p.add_argument("--mapper", required=True, help="Current ontology_mapper.py")
    p.add_argument("--preprocessing", required=True, help="Current mapping_preprocessing.py")
    p.add_argument("--output-dir", default="pedia_virtualization")
    p.add_argument("--visit-crosswalk", default=None, help="Optional Study Visit crosswalk CSV")
    p.add_argument("--generate-only", action="store_true", help="Generate files but do not modify DuckDB")
    p.add_argument("--no-strict", action="store_true", help="Disable current-model count assertions")
    return p


def main() -> None:
    args = _parser().parse_args()
    result = prepare_pedia_time_series_virtualization(
        duckdb_path=args.duckdb,
        canonical_schema_path=args.canonical,
        conceptual_schema_path=args.conceptual,
        ontology_path=args.ontology,
        mapper_path=args.mapper,
        preprocessing_path=args.preprocessing,
        output_dir=args.output_dir,
        visit_crosswalk_csv=args.visit_crosswalk,
        apply_to_duckdb=not args.generate_only,
        strict_current_model=not args.no_strict,
    )
    print(json.dumps({k: str(v) for k, v in result.items()}, indent=2, default=str))


if __name__ == "__main__":
    main()
