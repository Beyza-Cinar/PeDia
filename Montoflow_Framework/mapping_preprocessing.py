from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Any, Callable, TYPE_CHECKING

import pandas as pd
from rdflib.namespace import RDFS, XSD

if TYPE_CHECKING:
    from ontology_mapper import AttributeRule, OntologyDataMapper


# -----------------------------------------------------------------------------
# Source-value preprocessing and normalization helpers
# -----------------------------------------------------------------------------

def is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() == ""
    try:
        result = pd.isna(value)
        if isinstance(result, bool):
            return result
    except Exception:
        pass
    return False


def safe_text(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def normalize_entity_key(value: str) -> str:
    """Normalize display names for internal handler dispatch only."""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def normalize_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not is_missing(value):
        if float(value) == 1.0:
            return True
        if float(value) == 0.0:
            return False
    s = safe_text(value).lower()
    if s in {"true", "yes", "y", "1", "1.0"}:
        return True
    if s in {"false", "no", "n", "0", "0.0"}:
        return False
    raise ValueError(f"Cannot convert to boolean: {value!r}")


def parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    ts = pd.to_datetime(value, errors="raise")
    return ts.date()


def parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value

    text = safe_text(value).strip()

    # SAS-style datetime used in cgmAnalysis files:
    # 28FEB2000:00:08:31.000
    for fmt in [
        "%d%b%Y:%H:%M:%S.%f",
        "%d%b%Y:%H:%M:%S",
    ]:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass

    # General fallback for normal date/time formats
    ts = pd.to_datetime(text, errors="raise")
    return ts.to_pydatetime()


def parse_time(value: Any) -> time:
    if isinstance(value, time):
        return value
    if isinstance(value, datetime):
        return value.time()
    ts = pd.to_datetime(value, errors="raise")
    return ts.time()


def basal_schedule_time_from_column(column_name: str) -> time:
    """Derive the basal-schedule clock time encoded in InsBasalHHMM.

    Example: InsBasal0030 -> datetime.time(0, 30).  The source cell itself
    remains the basal-rate value; the time is metadata encoded in the source
    column name.
    """
    match = re.fullmatch(r"InsBasal(\d{4})", column_name)
    if match is None:
        raise ValueError(f"Not an InsBasalHHMM column: {column_name!r}")

    token = match.group(1)
    hour = int(token[:2])
    minute = int(token[2:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"Invalid HHMM suffix in basal-rate column: {column_name!r}")
    return time(hour, minute, 0)


# Controlled categorical values sometimes carry source-specific numeric display
# prefixes that are not part of the semantic value used by the ontology.
# Normalization is intentionally restricted to known canonical fields; it is
# never applied globally to arbitrary strings.
def strip_numeric_label_prefix(value: Any) -> Any:
    """Remove a leading coded display prefix from a categorical label.

    Examples
    --------
    ``1) Overall`` -> ``Overall``
    ``2 - Full Meal Bolus Plus Exercise`` -> ``Full Meal Bolus Plus Exercise``

    Non-string values and strings without one of these prefixes are returned
    unchanged.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    return re.sub(r"^\d+\s*(?:\)|-)\s*", "", text)


# Canonical-table/column normalizers used before semantic mapping. These three
# fields are the controlled-value paths whose observed source values differ
# from the ontology sourceValue only by a numeric display prefix.
CANONICAL_VALUE_NORMALIZERS: dict[tuple[str, str], Callable[[Any], Any]] = {
    ("CGM_Summary_Indices", "time"): strip_numeric_label_prefix,
    ("CGM_Summary_Indices", "period"): strip_numeric_label_prefix,
    ("CGM_Readings", "period"): strip_numeric_label_prefix,
    ("MealExerciseLog", "SessionType"): strip_numeric_label_prefix,
}


def preprocess_canonical_row(
    canonical_row: dict[str, Any],
    canonical_table: str,
) -> dict[str, Any]:
    """Return a mapping-ready copy of one canonical row.

    This layer performs only source/canonical normalization. It does not inspect
    RDF, OWL classes/properties, named individuals, or SHACL constraints.
    """
    out = dict(canonical_row)
    for (table, column), normalizer in CANONICAL_VALUE_NORMALIZERS.items():
        if table != canonical_table or column not in out or is_missing(out[column]):
            continue
        out[column] = normalizer(out[column])
    return out


def transform_controlled_label(
    row: dict[str, Any],
    rule: "AttributeRule",
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Normalize a known coded categorical label for one conceptual attribute."""
    # Each current controlled-label path is backed by one canonical column with
    # the same attribute name. The exact-path registry below prevents this from
    # being applied to unrelated fields that happen to share a generic name.
    value = row.get(rule.attribute_name)
    if is_missing(value):
        return []
    return [strip_numeric_label_prefix(value)]


# -----------------------------------------------------------------------------
# Attribute preprocessing / transformation functions
# -----------------------------------------------------------------------------

# Runtime transform signature is intentionally generic to avoid a circular
# import; function annotations remain available under TYPE_CHECKING.
Transform = Callable[..., list[Any]]

def _compose_partial_date(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
    *,
    full_column: str | None,
    month_column: str,
    year_column: str,
) -> list[Any]:
    """Resolve one temporal feature from full-date or month/year source columns.

    Full dates always win. Month/year preserves its actual precision when the
    target permits xsd:gYearMonth or a string. For an xsd:date target, the
    configured partial_date_policy decides whether YYYY-MM becomes YYYY-MM-01
    or is skipped.
    """
    if full_column is not None:
        full = row.get(full_column)
        if not is_missing(full):
            return [full]

    month = row.get(month_column)
    year = row.get(year_column)
    if is_missing(month) or is_missing(year):
        return []

    try:
        y = int(float(year))
        m = int(float(month))
        if not 1 <= m <= 12:
            raise ValueError(f"Month out of range: {m}")
    except Exception as exc:
        mapper.report.conversion_errors.append({
            "canonical_table": rule.canonical_table,
            "path": rule.path,
            "value": {"year": year, "month": month},
            "datatype": str(rule.datatype) if rule.datatype else None,
            "error": str(exc),
        })
        return []

    year_month = f"{y:04d}-{m:02d}"
    if rule.datatype == XSD.gYearMonth:
        return [year_month]
    if rule.datatype in {None, RDFS.Literal, XSD.string}:
        return [year_month]
    if rule.datatype == XSD.date and mapper.partial_date_policy == "first_day":
        return [date(y, m, 1)]

    mapper.report.skipped_partial_dates.append({
        "path": rule.path,
        "year": y,
        "month": m,
        "reason": (
            "Source provides only year/month and target datatype cannot preserve "
            "that precision under the configured partial_date_policy."
        ),
    })
    return []


def transform_medcond_diag_date(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _compose_partial_date(
        row, rule, mapper,
        full_column="MedCondDiagDt",
        month_column="MedCondDiagMonth",
        year_column="MedCondDiagYear",
    )


def transform_medication_start_date(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Map only the exact medication start date when day precision exists."""
    value = row.get("MedStartDt")
    return [] if is_missing(value) else [value]


def transform_medication_start_year_month(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Map start month/year only when no exact start date is available."""
    if not is_missing(row.get("MedStartDt")):
        return []
    return _compose_partial_date(
        row, rule, mapper,
        full_column=None,
        month_column="MedStartMonth",
        year_column="MedStartYear",
    )


def transform_medication_stop_date(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Map only the exact medication stop date when day precision exists."""
    value = row.get("MedStopDt")
    return [] if is_missing(value) else [value]


def transform_medication_stop_year_month(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Map stop month/year only when no exact stop date is available."""
    if not is_missing(row.get("MedStopDt")):
        return []
    return _compose_partial_date(
        row, rule, mapper,
        full_column=None,
        month_column="MedStopMonth",
        year_column="MedStopYear",
    )


def transform_medication_start_timing_category(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Map MedStartTrtCat as categorical timing context, never as a date."""
    value = row.get("MedStartTrtCat")
    return [] if is_missing(value) else [value]


def _compose_clock_values(
    hour_value: Any,
    minute_value: Any,
    ampm_value: Any = None,
) -> time | None:
    """Combine hour/minute/(optional AM/PM) components into one clock time."""
    if is_missing(hour_value) or is_missing(minute_value):
        return None

    h = int(float(hour_value))
    m = int(float(minute_value))
    if not 0 <= m <= 59:
        raise ValueError(f"Minute out of range: {m}")

    if not is_missing(ampm_value):
        marker = safe_text(ampm_value).upper().replace(".", "")
        if marker not in {"AM", "PM"}:
            raise ValueError(f"Invalid AM/PM marker: {ampm_value!r}")
        if not 1 <= h <= 12:
            raise ValueError(f"12-hour clock hour out of range: {h}")
        if marker == "PM" and h != 12:
            h += 12
        elif marker == "AM" and h == 12:
            h = 0
    elif not 0 <= h <= 23:
        raise ValueError(f"24-hour clock hour out of range: {h}")

    return time(h, m)


def _compose_clock(row: dict[str, Any], prefix: str) -> time | None:
    return _compose_clock_values(
        row.get(prefix + "Hr"),
        row.get(prefix + "Min"),
        row.get(prefix + "AMPM"),
    )


def _clock_value_for_rule(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
    *,
    prefix: str,
    date_column: str | None = "SessionDt",
) -> list[Any]:
    """Return a fused clock value using the ontology property's datatype."""
    try:
        t = _compose_clock(row, prefix)
    except Exception as exc:
        mapper.report.conversion_errors.append({
            "canonical_table": rule.canonical_table,
            "path": rule.path,
            "value": {
                "hour": row.get(prefix + "Hr"),
                "minute": row.get(prefix + "Min"),
                "ampm": row.get(prefix + "AMPM"),
            },
            "datatype": str(rule.datatype) if rule.datatype else None,
            "error": str(exc),
        })
        return []
    if t is None:
        return []

    if rule.datatype == XSD.dateTime:
        if date_column is None or is_missing(row.get(date_column)):
            mapper.report.incomplete_expanded_records.append({
                "canonical_table": rule.canonical_table,
                "entity": rule.entity_name,
                "attribute": rule.attribute_name,
                "missing_components": [date_column or "date"],
            })
            return []
        return [datetime.combine(parse_date(row.get(date_column)), t)]
    if rule.datatype == XSD.time:
        return [t]
    return [t.strftime("%H:%M:%S")]


def transform_meal_start(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="MealStart")


def transform_meal_end(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="MealEnd")


def transform_exercise_start(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="ExerciseStart")


def transform_exercise_end(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="ExerciseEnd")


def transform_fbi_start(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="FBIStart", date_column=None)


def transform_fbi_end(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    return _clock_value_for_rule(row, rule, mapper, prefix="FBIEnd", date_column=None)


def transform_fbi_duration(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    """Fuse FBI duration hour/minute into one duration feature.

    xsd:duration is emitted as ISO-8601 (for example PT1H30M). String targets
    receive the same lexical form. Other target datatypes are left unresolved
    rather than silently choosing a unit.
    """
    h = row.get("FBIDurationHr")
    m = row.get("FBIDurationMin")
    if is_missing(h) and is_missing(m):
        return []
    try:
        hours = 0 if is_missing(h) else int(float(h))
        minutes = 0 if is_missing(m) else int(float(m))
        if hours < 0 or not 0 <= minutes <= 59:
            raise ValueError("Invalid FBI duration components")
        value = f"PT{hours}H{minutes}M"
        if rule.datatype in {None, RDFS.Literal, XSD.string, XSD.duration}:
            return [value]
    except Exception:
        return []
    return []

def is_active_flag(value: Any) -> bool:
    """
    Return True when a source flag means that the category is selected.
    """
    if is_missing(value):
        return False

    text = safe_text(value).strip().lower()

    return text in {
        "1",
        "1.0",
        "yes",
        "y",
        "true"
    }


def transform_name_derived_categories(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """
    For one-hot columns, derive the semantic value from the source
    column name rather than from the cell value.
    """

    mappings = {

        # -----------------------------------------------------
        # Insurance coverage
        # -----------------------------------------------------
        "Insurance Coverage.insurance_coverage_type": {
            "InsIndian": "Indian Health Service",
            "InsMedicaid": "Medicaid",
            "InsMedicare": "Medicare",
            "InsMediGap": "Medigap",
            "InsMilitary": "Military",
            "InsNoAns": "No answer",
            "InsNoCoverage": "No coverage",
            "InsOtherGov": "Other government",
            "InsPrivate": "Private",
            "InsSCHIP": "SCHIP",
            "InsSingleService": "Single service",
            "InsState": "State",
            "InsUnk": "Unknown",
        },

        # -----------------------------------------------------
        # Device issue -> adverse-event likelihood
        # -----------------------------------------------------
        "Device Issue Adverse Event Assessment.DevIssueAELikelihoodByType": {
            "DevIssueAELikelyHyper": "Hyperglycemia",
            "DevIssueAELikelyHypo": "Hypoglycemia",
            "DevIssueAELikelyOth": "Other",
        },

        # -----------------------------------------------------
        # Sensor usability issue
        # -----------------------------------------------------
        "Reasons for Reduced CGM Usage.cgm_reduced_usage_reason": {
            "SensUseSkinIrrit": "Skin irritation",
            "SensUseUncomf": "Uncomfortable",
            "SensUseAlarms": "Alarms",
            "SensUseNotAccurate": "Not accurate",
            "SensUseDiffOperate": "Difficult to operate",
            "SensUseTooBusy": "Too busy",
            "SensUseSecCareHes": "Secondary caregiver hesitation",
            "SensUseForget": "Forgot to use",
            "SensUseNoHelp": "Not helpful",
            "SensUseTooBig": "Too big",
            "SensUseOth": "Other",
        },

        # -----------------------------------------------------
        # Serious adverse-event criteria
        # -----------------------------------------------------
        "Serious Adverse Event Criteria.SAECriteriaType": {
            "AEConAnomaly": "Congenital anomaly",
            "AEDeath": "Death",
            "AEDisability": "Disability",
            "AEHosp": "Hospitalization",
            "AELifeThreat": "Life threatening",
            "AEOther": "Other",
            "AEMedEvent": "Important medical event",
        },
        # -----------------------------------------------------
        # Adverse event cause
        # -----------------------------------------------------
        "Adverse Event Device Context.EventCauseFactorType": {
            "EventCauseStdyDev": "Study device",
            "EventCauseNonStdy": "Non-study-device-related factor",
        },
    }

    column_mapping = mappings.get(rule.path)

    if column_mapping is None:
        return []

    values = []

    for column, semantic_value in column_mapping.items():
        if is_active_flag(row.get(column)):
            values.append(semantic_value)

    return values



def _active_categories(row: dict[str, Any], mapping: dict[str, str]) -> list[str]:
    return [label for col, label in mapping.items() if is_active_flag(row.get(col))]


def transform_grouped_category(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    mappings: dict[str, dict[str, str]] = {
        "insurance_coverage_type": {
            "InsIndian": "Indian Health Service", "InsMedicaid": "Medicaid",
            "InsMedicare": "Medicare", "InsMediGap": "Medigap",
            "InsMilitary": "Military", "InsNoAns": "No answer",
            "InsNoCoverage": "No coverage", "InsOtherGov": "Other government",
            "InsPrivate": "Private", "InsSCHIP": "SCHIP",
            "InsSingleService": "Single service", "InsState": "State",
            "InsUnk": "Unknown",
        },
        "SAECriteriaType": {
            "AEConAnomaly": "Congenital anomaly", "AEDeath": "Death",
            "AEDisability": "Disability", "AEHosp": "Hospitalization",
            "AELifeThreat": "Life threatening", "AEOther": "Other",
            "AEMedEvent": "Important medical event",
        },
        "SkinReactionType": {
            "SkinReactionBruising": "Bruising", "SkinReactionPain": "Pain",
            "SkinReactionRedness": "Redness", "SkinReactionSwelling": "Swelling",
        },
        "cgm_reduced_usage_reason": {
            "SensUseAlarms": "Alarms", "SensUseDiffOperate": "Difficult to operate",
            "SensUseForget": "Forgot to use", "SensUseNoHelp": "Not helpful",
            "SensUseNotAccurate": "Not accurate", "SensUseOth": "Other",
            "SensUseSecCareHes": "Secondary caregiver hesitation",
            "SensUseSkinIrrit": "Skin irritation", "SensUseTooBig": "Too big",
            "SensUseTooBusy": "Too busy", "SensUseUncomf": "Uncomfortable",
        },
        "TranscriptionSourceType": {
            "DataTransCRF": "CRF worksheet", "DataTransEMR": "Electronic medical record (EMR)",
            "DataTransOth": "Other", "DataTransPtChart": "Written patient chart",
            "DataTransTestResult": "Test/lab result", "DataTransVerbalPt": "Verbally from participant",
        },
        "InsulinDeliveryModality": {
            "InsModInhaled": "Inhaled", "InsModInjections": "Injections",
            "InsModNone": "None", "InsModPump": "Pump",
        },
        "DevIssueAELikelihoodByType": {
            "DevIssueAELikelyHyper": "Hyperglycemia",
            "DevIssueAELikelyHypo": "Hypoglycemia",
            "DevIssueAELikelyOth": "Other",
        },
        "EventCauseContributorType": {
            "EventCauseStdyDev": "Study device",
            "EventCauseNonStdy": "Non-study-device-related factor",
        },
        "EventCauseFactorType": {
            "EventCauseStdyDev": "Study device",
            "EventCauseNonStdy": "Non-study-device-related factor",
        },
        "AssistanceType": {
            "HypoAmbulance": "Ambulance called", "HypoEMT": "EMT assistance",
            "HypoReqAssist": "Required assistance",
            "HypoHthCareProv": "Healthcare provider evaluation/treatment",
        },
        "ClinicalActionType": {
            "GlucGiven": "Glucagon given", "GlucMeterCk": "Glucose meter checked",
        },
        "HbA1cExecutionStatus": {
            "HbA1cDrawn": "Drawn", "HbA1cNotDone": "Not done",
            "HbA1cNotAvailable": "Not available", "HbA1cTestResPending": "Result pending",
        },
        "VisitDeviationType": {
            "OutOfWin": "Outside protocol visit window",
            "VisitMiss": "Missed visit",
        },
        "WithdrawalReasonType": {
            "PtWithdrawAE": "Adverse event", "PtWithdrawChgDr": "Changed doctor",
            "PtWithdrawChgIns": "Changed insurance", "PtWithdrawFin": "Financial reason",
            "PtWithdrawMoved": "Moved", "PtWithdrawNoStdyTrt": "No study treatment",
            "PtWithdrawOth": "Other", "PtWithdrawOthTrtReq": "Other treatment required",
            "PtWithdrawPoorHealth": "Poor health", "PtWithdrawPoorOut": "Poor outcome",
            "PtWithdrawSched": "Scheduling", "PtWithdrawTravDiff": "Travel difficulty",
            "PtWithdrawUnk": "Unknown", "PtWithdrawVisLen": "Visit length",
        },
    }
    mapping = mappings.get(rule.attribute_name)
    if mapping is None:
        return []
    return _active_categories(row, mapping)


def transform_cgm_use_device(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper"
) -> list[Any]:

    direct = row.get("CGMUseDevice")

    if not is_missing(direct):
        return [safe_text(direct)]

    if is_active_flag(row.get("CurrentDexcomG6User")):
        return ["Dexcom G6"]

    if is_active_flag(row.get("CurrentDexcomUser")):
        return ["Dexcom CGM"]

    return []


def transform_transmission_source_type(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    mapping = {
        "DataTransSourceCRF": "CRF worksheet",
        "DataTransSourceEMR": "Electronic medical record (EMR)",
        "DataTransSourceOth": "Other",
        "DataTransSourcePtChart": "Written patient chart",
        "DataTransSourceTestResult": "Test/lab result",
        "DataTransSourceVerbalPt": "Verbally from participant",
    }
    values = []
    for col, label in mapping.items():
        v = row.get(col)
        if is_missing(v):
            continue
        try:
            if float(v) <= 0:
                continue
        except Exception:
            if not is_active_flag(v):
                continue
        values.append(label)
    return values


def transform_any_active_boolean(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    present = [row.get(c) for c in rule.source_columns if not is_missing(row.get(c))]
    if not present:
        return []
    return [any(is_active_flag(v) for v in present)]


def _qualifier_from_flags(row: dict[str, Any], *, approx: str, unknown: str, evidence: tuple[str, ...]) -> list[str]:
    if is_active_flag(row.get(unknown)):
        return ["Unknown"]
    if is_active_flag(row.get(approx)):
        return ["Approximate"]
    if any(not is_missing(row.get(c)) for c in evidence):
        return ["Exact"]
    return []


def transform_temporal_qualifier(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    if rule.attribute_name == "MedCondDiagDateQualifier":
        return _qualifier_from_flags(row, approx="MedCondDiagDtApprox", unknown="MedCondDiagDtUnk", evidence=("MedCondDiagDt", "MedCondDiagMonth", "MedCondDiagYear"))
    if rule.attribute_name == "DiagnosisDateQualifier":
        return _qualifier_from_flags(row, approx="DiagDtApprox", unknown="DiagDtUnk", evidence=("DiagDt",))
    if rule.attribute_name == "DiagnosisAgeQualifier":
        return _qualifier_from_flags(row, approx="DiagAgeApprox", unknown="DiagAgeUnk", evidence=("DiagAge",))
    return []


def transform_status_from_unknown_na(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    configs = {
        "InsLongActAvgUnitsStatus": ("InsLongActAvgUnitsUnk", "InsLongActAvgUnitsNA", "InsLongActAvgUnits"),
        "LongActInsulinInjectionFrequencyStatus": ("InsLongActInjectNumUnk", "InsLongActInjectNumNA", "InsLongActInjectNum"),
        "InsShortActInjectStatus": ("InsShortActInjectNumUnk", "InsShortActInjectNumNA", "InsShortActInjectNum"),
        "InsShortActAvgUnitsStatus": ("InsShortActAvgUnitsUnk", "InsShortActAvgUnitsNA", "InsShortActAvgUnits"),
    }
    cfg = configs.get(rule.attribute_name)
    if cfg is None:
        return []
    unk, na, value_col = cfg
    if is_active_flag(row.get(unk)):
        return ["Unknown"]
    if is_active_flag(row.get(na)):
        return ["Not available"]
    if not is_missing(row.get(value_col)):
        return ["Known"]
    return []


def transform_multi_present_values(
    row: dict[str, Any], rule: AttributeRule, mapper: "OntologyDataMapper"
) -> list[Any]:
    out = []
    seen = set()
    for c in rule.source_columns:
        v = row.get(c)
        if is_missing(v):
            continue
        key = safe_text(v)
        if key not in seen:
            seen.add(key)
            out.append(v)
    return out


def transform_injection_frequency(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    value = row.get("InsInjectionFreq")

    if is_missing(value):
        return []

    if safe_text(value).strip().lower() == "unknown":
        return []

    return [value]


def transform_injection_frequency_unknown(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """
    Indicate that insulin injection frequency is unknown.

    The source uses the literal value "Unknown" in InsInjectionFreq
    instead of a separate unknown flag.
    """

    value = row.get("InsInjectionFreq")

    if is_missing(value):
        return []

    if safe_text(value).strip().lower() == "unknown":
        return [True]

    return []


def _diagnosis_timing_basis(row: dict[str, Any]) -> str | None:
    if not is_missing(row.get("DiagDt")):
        return "date"

    if not is_missing(row.get("DiagAge")):
        return "age"

    if is_active_flag(row.get("DiagDtUnk")):
        return "date"

    if is_active_flag(row.get("DiagAgeUnk")):
        return "age"

    return None
    
def transform_diagnosis_timing_value(
        row: dict[str, Any],
        rule: AttributeRule,
        mapper: "OntologyDataMapper",
    ) -> list[Any]:
        basis = _diagnosis_timing_basis(row)

        if basis == "date":
            value = row.get("DiagDt")

            if is_missing(value):
                return ["Unknown"]

            try:
                return [parse_date(value).isoformat()]
            except Exception:
                return [safe_text(value)]

        if basis == "age":
            value = row.get("DiagAge")

            if is_missing(value):
                return ["Unknown"]

            return [safe_text(value)]

        return []


def transform_diagnosis_timing_type(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    basis = _diagnosis_timing_basis(row)

    if basis == "date":
        return ["Diagnosis date"]

    if basis == "age":
        return ["Age at diagnosis"]

    return []


def transform_diagnosis_timing_certainty(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    basis = _diagnosis_timing_basis(row)

    if basis == "date":
        if is_active_flag(row.get("DiagDtUnk")):
            return ["Unknown"]

        if is_active_flag(row.get("DiagDtApprox")):
            return ["Approximate"]

        return ["Exact"]

    if basis == "age":
        if is_active_flag(row.get("DiagAgeUnk")):
            return ["Unknown"]

        if is_active_flag(row.get("DiagAgeApprox")):
            return ["Approximate"]

        return ["Exact"]

    return []

def transform_insulin_usage_start(
row: dict[str, Any],
rule: AttributeRule,
mapper: "OntologyDataMapper",
) -> list[Any]:
    start_type = row.get("InsTypeStart")
    start_date = row.get("InsTypeStartDt")

    if (
        is_active_flag(row.get("InsTypeStartUnknown"))
        or (
            not is_missing(start_type)
            and safe_text(start_type).lower() == "unknown"
        )
    ):
        if rule.datatype in {XSD.date, XSD.dateTime, XSD.time}:
            return []
        return ["Unknown"]

    if not is_missing(start_type):
        text = safe_text(start_type)

        if text.lower() == "in use at time of enrollment":
            return ["In use at time of enrollment"]

    if not is_missing(start_date):
        try:
            result = parse_date(start_date).isoformat()
        except Exception:
            result = safe_text(start_date)

        if (
            is_active_flag(row.get("InsTypeStartEstimate"))
            and rule.datatype not in {XSD.date, XSD.dateTime, XSD.time}
        ):
            result += " (estimated)"

        return [result]

    if not is_missing(start_type):
        return [safe_text(start_type)]

    return []


def transform_insulin_usage_stop(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    stop_date = row.get("InsTypeStopDt")

    if is_active_flag(row.get("InsTypeStopUnknown")):
        if rule.datatype in {XSD.date, XSD.dateTime, XSD.time}:
            return []
        return ["Unknown"]

    if not is_missing(stop_date):
        try:
            result = parse_date(stop_date).isoformat()
        except Exception:
            result = safe_text(stop_date)

        if (
            is_active_flag(row.get("InsTypeStopEstimate"))
            and rule.datatype not in {XSD.date, XSD.dateTime, XSD.time}
        ):
            result += " (estimated)"

        return [result]

    return []

def transform_any_unknown_flag(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    present = [
        row.get(column)
        for column in rule.source_columns
        if not is_missing(row.get(column))
    ]

    if not present:
        return []

    return [
        any(is_active_flag(value) for value in present)
    ]

def transform_medication_reporting_not_required(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper"
) -> list[Any]:

    mapping = {
        "AdvEventNotReqd": "Adverse event form",
        "MedCondNotReqd": "Medical condition form",
        "PreExistCondNotReqd": "Pre-existing condition form",
    }

    return _active_categories(row, mapping)

def transform_hba1c_test_source_context(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper"
) -> list[Any]:

    value = row.get("TestSourceContext")

    if is_missing(value):
        return []

    if safe_text(value).lower() == "not specified":
        return []

    return [safe_text(value)]

ATTRIBUTE_TRANSFORMS: dict[str, Transform] = {
    # Current conceptual-schema paths. Exact paths are preferred where a
    # transformation is specific to one conceptual meaning.
    "Medical Condition.MedCondDiagDateValue": transform_medcond_diag_date,
    "Meal Log Entry.MealStartTime": transform_meal_start,
    "Meal Log Entry.MealEndTime": transform_meal_end,
    "Exercise Log Entry.ExerciseStartTime": transform_exercise_start,
    "Exercise Log Entry.ExerciseEndTime": transform_exercise_end,

    # One-hot / source-column-name derived categories.
    "Insurance Coverage.insurance_coverage_type": transform_name_derived_categories,
    "Device Issue Adverse Event Assessment.DevIssueAELikelihoodByType": transform_name_derived_categories,
    "Reasons for Reduced CGM Usage.cgm_reduced_usage_reason": transform_name_derived_categories,
    "Serious Adverse Event Criteria.SAECriteriaType": transform_name_derived_categories,
    "Adverse Event Device Context.EventCauseFactorType": transform_name_derived_categories,

    # Composite / precision-preserving value extraction.
    "Medication.ReportingNotRequiredType": transform_medication_reporting_not_required,
    "Medication Treatment Timeline.MedicationStartDateTime": transform_medication_start_date,
    "Medication Treatment Timeline.MedicationStartYearMonth": transform_medication_start_year_month,
    "Medication Treatment Timeline.MedicationStopDateTime": transform_medication_stop_date,
    "Medication Treatment Timeline.MedicationStopYearMonth": transform_medication_stop_year_month,

    # Attribute-specific source cleanup.
    "Insulin Delivery Modality Profile.InsInjectionFreq": transform_injection_frequency,
    "Insulin Delivery Modality Profile.InsInjectionFreqUnknown": transform_injection_frequency_unknown,
    "Fingerstick Glucose Measurement.GlucMeterResUnk": transform_any_unknown_flag,
    "Medication Treatment Timeline.MedStartTrtCat": transform_medication_start_timing_category,

    # Controlled values whose source display labels include numeric prefixes.
    "CGM Summary Metric.time": transform_controlled_label,
    "Lifestyle Log.SessionType": transform_controlled_label,
    "Study Period.period": transform_controlled_label,

    "HbA1c Measurement.TestSourceContext": transform_hba1c_test_source_context,
}

# Attribute-name fallbacks make temporal fusion robust to entity regrouping or
# renaming in the conceptual schema. Exact path transforms above still win.
def transform_systolic_blood_pressure_value(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Map only BldPrSys to the systolic BP property."""
    value = row.get("BldPrSys")
    return [] if is_missing(value) else [value]


def transform_diastolic_blood_pressure_value(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Map only BldPrDia to the diastolic BP property."""
    value = row.get("BldPrDia")
    return [] if is_missing(value) else [value]


_GLUCOSE_THRESHOLD_RE = re.compile(
    r"\s*(<=|>=|<|>)\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*"
)


def _glucose_source_values(
    row: dict[str, Any],
    rule: AttributeRule,
) -> list[tuple[str, Any, re.Match[str] | None]]:
    values: list[tuple[str, Any, re.Match[str] | None]] = []
    for column in rule.source_columns:
        value = row.get(column)
        if is_missing(value):
            continue
        match = _GLUCOSE_THRESHOLD_RE.fullmatch(safe_text(value))
        values.append((column, value, match))
    return values


def _report_glucose_conflict(
    values: list[tuple[str, Any, re.Match[str] | None]],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> None:
    mapper.report.unresolved_grouped_attributes.append({
        "canonical_table": rule.canonical_table,
        "path": rule.path,
        "source_columns": [column for column, _, _ in values],
        "present_values": {column: value for column, value, _ in values},
    })


def transform_glucose_value(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Map exact numeric glucose values; threshold-coded values map elsewhere."""
    exact = [item for item in _glucose_source_values(row, rule) if item[2] is None]
    if not exact:
        return []
    if len(exact) == 1:
        return [exact[0][1]]

    normalized = {safe_text(value) for _, value, _ in exact}
    if len(normalized) == 1:
        return [exact[0][1]]

    _report_glucose_conflict(exact, rule, mapper)
    return []


def transform_glucose_threshold(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Extract the numeric threshold from values such as ``<40``."""
    thresholded = [item for item in _glucose_source_values(row, rule) if item[2] is not None]
    if not thresholded:
        return []

    parsed = [(column, value, match.group(2)) for column, value, match in thresholded if match]
    unique = {threshold for _, _, threshold in parsed}
    if len(unique) == 1:
        return [parsed[0][2]]

    _report_glucose_conflict(thresholded, rule, mapper)
    return []


def transform_glucose_comparator(
    row: dict[str, Any],
    rule: AttributeRule,
    mapper: "OntologyDataMapper",
) -> list[Any]:
    """Extract the comparator from threshold-coded values such as ``<40``."""
    thresholded = [item for item in _glucose_source_values(row, rule) if item[2] is not None]
    if not thresholded:
        return []

    parsed = [(column, value, match.group(1)) for column, value, match in thresholded if match]
    unique = {comparator for _, _, comparator in parsed}
    if len(unique) == 1:
        return [parsed[0][2]]

    _report_glucose_conflict(thresholded, rule, mapper)
    return []


ATTRIBUTE_NAME_TRANSFORMS: dict[str, Transform] = {
    # Blood pressure is one measurement individual with two semantically
    # distinct values. Never collapse BldPrSys/BldPrDia into a generic
    # multi-valued BloodPressureValue property.
    "SystolicBloodPressureValue": transform_systolic_blood_pressure_value,
    "DiastolicBloodPressureValue": transform_diastolic_blood_pressure_value,
    "GlucoseValue": transform_glucose_value,
    "GlucoseThreshold": transform_glucose_threshold,
    "GlucoseComparator": transform_glucose_comparator,
    "MedCondDiagDateValue": transform_medcond_diag_date,
    "MedicationStartDateTime": transform_medication_start_date,
    "MedicationStartYearMonth": transform_medication_start_year_month,
    "MedicationStopDateTime": transform_medication_stop_date,
    "MedicationStopYearMonth": transform_medication_stop_year_month,
    "InsInjectionFreq": transform_injection_frequency,
    "InsInjectionFreqUnknown": transform_injection_frequency_unknown,
    "MedStartTrtCat": transform_medication_start_timing_category,
    "MealStartTime": transform_meal_start,
    "MealEndTime": transform_meal_end,
    "ExerciseStartTime": transform_exercise_start,
    "ExerciseEndTime": transform_exercise_end,
    "insurance_coverage_type": transform_grouped_category,
    "SAECriteriaType": transform_grouped_category,
    "SkinReactionType": transform_grouped_category,
    "cgm_reduced_usage_reason": transform_grouped_category,
    "TranscriptionSourceType": transform_grouped_category,
    "TransmissionSourceType": transform_transmission_source_type,
    "InsulinDeliveryModality": transform_grouped_category,
    "DevIssueAELikelihoodByType": transform_grouped_category,
    "EventCauseContributorType": transform_grouped_category,
    "EventCauseFactorType": transform_grouped_category,
    "AssistanceType": transform_grouped_category,
    "ClinicalActionType": transform_grouped_category,
    "HbA1cExecutionStatus": transform_grouped_category,
    "VisitDeviationType": transform_grouped_category,
    "WithdrawalReasonType": transform_grouped_category,
    "CGMUseDevice": transform_cgm_use_device,
    "WeightAvailabilityStatus": transform_any_active_boolean,
    "GlucMeterResUnk": transform_any_active_boolean,
    "MedCondDiagDateQualifier": transform_temporal_qualifier,
    "DiagnosisDateQualifier": transform_temporal_qualifier,
    "DiagnosisAgeQualifier": transform_temporal_qualifier,
    "InsLongActAvgUnitsStatus": transform_status_from_unknown_na,
    "LongActInsulinInjectionFrequencyStatus": transform_status_from_unknown_na,
    "InsShortActInjectStatus": transform_status_from_unknown_na,
    "InsShortActAvgUnitsStatus": transform_status_from_unknown_na,
    "VisitDeviationReason": transform_multi_present_values,
    "WithdrawalReasonCategory": transform_multi_present_values,
}


# Repeated source columns that encode multiple conceptual instances per row.
WIDE_TO_LONG_ENTITY_KEYS = {
    normalize_entity_key(x) for x in {
        "Insulin Bolus Pump CHO Ratio",
        "Insulin Bolus Pump Correction Factor",
        "Basal Rate Schedule",
        "Insulin Bolus Pump Configuration",
        "Blood Gas and Electrolyte Panel",
        "CGM Summary Metric",
        "CGM Usage and Configuration",
        "Device Data Upload",
        "Medical Monitor Clinical Assessment",
        "Screening Completion Tasks",
        "Study Device Provisioning",
        "Insulin Product Usage History",
        "Diabetic Ketoacidosis Event History",
    }
}


# Canonical rows that denote a core event/entity even when all datatype
