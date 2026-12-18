from __future__ import annotations

import json
import math
import re
import warnings
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd


# ---------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------

ENCODINGS = [
    "utf-16",
    "utf-8-sig",
    "utf-8",
    "cp1252",
    "latin-1",
]

BOOLEAN_VALUES = {
    "0",
    "1",
    "y",
    "n",
    "yes",
    "no",
    "true",
    "false",
    "t",
    "f",
    "checked",
    "unchecked",
    "present",
    "absent",
}

FREE_TEXT_NAME_PARTS = {
    "narrative",
    "comment",
    "comments",
    "description",
    "reason",
    "notes",
    "note",
    "othertext",
    "othtext",
    "text",
}

BOOLEAN_NAME_MARKERS = {
    "unknown",
    "unk",
    "notdone",
    "notavail",
    "notavailable",
    "none",
    "approx",
    "pending",
    "flag",
    "flg",
    "uncertain",
    "yesno",
    "checked",
    "missing",
}


# ---------------------------------------------------------------------
# Name normalisation
# ---------------------------------------------------------------------

def split_camel_case(value: str) -> str:
    """
    Split CamelCase and acronym transitions.

    Examples:
        ParentLoginVisitID -> Parent Login Visit ID
        CGMValue -> CGM Value
        BASALRATECHG -> BASALRATECHG
    """
    text = str(value)

    # Split acronym followed by normal CamelCase word.
    text = re.sub(
        r"([A-Z]+)([A-Z][a-z])",
        r"\1 \2",
        text,
    )

    # Split lowercase/digit followed by uppercase.
    text = re.sub(
        r"([a-z0-9])([A-Z])",
        r"\1 \2",
        text,
    )

    return text


def normalise_name(value: str) -> str:
    """
    Produce a comparison-friendly name.

    Example:
        ParentLoginVisitID -> parent login visit id
        cgmAnalysis RCT -> cgm analysis rct
    """
    text = split_camel_case(str(value).strip())

    text = re.sub(
        r"[^A-Za-z0-9]+",
        " ",
        text,
    )

    return " ".join(
        text.lower().split()
    )


def compact_name(value: str) -> str:
    """
    Produce a lowercase alphanumeric name with no spaces.

    Example:
        ParentLoginVisitID -> parentloginvisitid
    """
    return re.sub(
        r"[^a-z0-9]",
        "",
        str(value).lower(),
    )


def normalise_table_name(
    table_name: str,
    dataset_name: str,
) -> str:
    """
    Normalise a table name for matching.

    The dataset prefix is removed only from the normalized name.
    The original table name is preserved separately.

    Examples:
        PEDAPAdvEvent, PEDAP -> adv event
        AdvEvent, SENCE -> adv event
    """
    name = str(table_name).strip()

    prefix_pattern = (
        rf"^{re.escape(dataset_name)}"
    )

    name_without_prefix = re.sub(
        prefix_pattern,
        "",
        name,
        count=1,
        flags=re.IGNORECASE,
    )

    return normalise_name(
        name_without_prefix
    )


def normalise_column_name(
    column_name: str,
) -> str:
    """
    Normalise a column name for later column matching.

    Example:
        AgeAsOfEnrollDt -> age as of enroll dt
    """
    return normalise_name(
        column_name
    )


def split_name_tokens(
    name: str,
) -> list[str]:
    """
    Return normalized tokens from a name.
    """
    return normalise_name(
        name
    ).split()


# ---------------------------------------------------------------------
# Name-based semantic hints
# ---------------------------------------------------------------------

def is_identifier_name(
    name: str,
) -> bool:
    """
    Detect likely identifier columns from their names.
    """
    compact = compact_name(name)
    tokens = split_name_tokens(name)

    exact_identifier_names = {
        "id",
        "recid",
        "ptid",
        "patientid",
        "subjectid",
        "siteid",
        "visitid",
        "loginid",
        "deviceid",
        "sourceid",
        "bolusid",
    }

    return (
        compact in exact_identifier_names
        or compact.endswith("id")
        or "identifier" in tokens
    )


def is_unit_name(
    name: str,
) -> bool:
    """
    Detect likely measurement-unit columns.
    """
    compact = compact_name(name)
    tokens = set(
        split_name_tokens(name)
    )

    return (
        bool(
            tokens
            & {
                "unit",
                "units",
                "uom",
            }
        )
        or compact.endswith("unit")
        or compact.endswith("units")
        or compact.endswith("meas")
    )


def date_name_kind(
    name: str,
) -> str | None:
    """
    Infer whether a column name indicates a date or datetime.
    """
    compact = compact_name(name)
    tokens = set(
        split_name_tokens(name)
    )

    if (
        "datetime" in tokens
        or "timestamp" in tokens
        or "dttm" in compact
        or compact.endswith("datetime")
    ):
        return "datetime"

    if (
        "date" in tokens
        or "dt" in tokens
        or compact.endswith("date")
        or compact.endswith("dt")
    ):
        return "date"

    return None


def has_boolean_name_marker(
    name: str,
) -> bool:
    """
    Detect names that commonly represent flags.
    """
    compact = compact_name(name)

    return any(
        marker in compact
        for marker in BOOLEAN_NAME_MARKERS
    )


def has_free_text_name_marker(
    name: str,
) -> bool:
    """
    Detect names that likely contain narrative or free text.
    """
    normalized = normalise_name(name)
    compact = compact_name(name)
    tokens = set(
        normalized.split()
    )

    return (
        bool(
            tokens
            & FREE_TEXT_NAME_PARTS
        )
        or any(
            marker in compact
            for marker
            in FREE_TEXT_NAME_PARTS
        )
    )


# ---------------------------------------------------------------------
# Physical type handling
# ---------------------------------------------------------------------


def normalise_pandas_type(
    dtype: Any,
) -> str:

    #Convert a pandas dtype to a simpler JSON-friendly physical type.

    if pd.api.types.is_bool_dtype(
        dtype
    ):
        return "boolean"

    if pd.api.types.is_integer_dtype(
        dtype
    ):
        return "integer"

    if pd.api.types.is_float_dtype(
        dtype
    ):
        return "number"

    if pd.api.types.is_datetime64_any_dtype(
        dtype
    ):
        return "datetime"

    if pd.api.types.is_timedelta64_dtype(
        dtype
    ):
        return "duration"

    return "string"


def observed_python_types(
    series: pd.Series,
) -> list[str]:
    """
    Return Python scalar types actually observed
    among non-null values.
    """
    values = series.dropna()

    return sorted({
        type(value).__name__
        for value in values
    })

def to_json_scalar(
    value: Any,
) -> Any:
    """
    Convert pandas and NumPy scalar values to JSON-safe Python values.
    """
    if value is None:
        return None

    try:
        if pd.isna(value):
            return None
    except (
        TypeError,
        ValueError,
    ):
        pass

    if isinstance(
        value,
        (
            pd.Timestamp,
            datetime,
        ),
    ):
        return value.isoformat()

    if hasattr(
        value,
        "item",
    ):
        try:
            value = value.item()
        except (
            ValueError,
            AttributeError,
        ):
            pass

    if isinstance(
        value,
        float,
    ):
        if not math.isfinite(
            value
        ):
            return None

        if value.is_integer():
            return int(value)

    return value


# ---------------------------------------------------------------------
# Value preparation
# ---------------------------------------------------------------------

def clean_non_null_strings(
    series: pd.Series,
) -> pd.Series:
    """
    Return non-null, non-empty values as stripped strings.
    """
    values = (
        series
        .dropna()
        .astype(str)
        .str.strip()
    )

    return values[
        values.ne("")
    ]


def calculate_numeric_parse_ratio(
    values: pd.Series,
) -> tuple[
    float,
    pd.Series,
]:
    """
    Calculate the proportion of values that can be parsed as numbers.
    """
    if values.empty:
        return (
            0.0,
            pd.Series(
                dtype="float64"
            ),
        )

    parsed = pd.to_numeric(
        values,
        errors="coerce",
    )

    ratio = float(
        parsed.notna().mean()
    )

    return ratio, parsed


def calculate_date_parse_ratio(
    column_name: str,
    values: pd.Series,
) -> float:
    """
    Calculate the proportion of values that can be parsed as dates.

    Numeric identifier-like values are not treated as dates unless the
    column name itself indicates a date.
    """
    if values.empty:
        return 0.0

    name_kind = date_name_kind(
        column_name
    )

    looks_date_like = values.str.contains(
        r"[-/:]|[A-Za-z]{3,}|^\d{8}$",
        regex=True,
        na=False,
    )

    if name_kind is not None:
        candidates = values
    else:
        candidates = values[
            looks_date_like
        ]

    if candidates.empty:
        return 0.0

    with warnings.catch_warnings():
        warnings.simplefilter(
            "ignore"
        )

        parsed = pd.to_datetime(
            candidates,
            errors="coerce",
        )

    successful_count = int(
        parsed.notna().sum()
    )

    return (
        successful_count
        / len(values)
    )


def values_look_boolean(
    values: pd.Series,
) -> bool:
    """
    Detect common Boolean encodings.
    """
    if values.empty:
        return False

    unique_values = {
        value.strip().lower()
        for value
        in values.unique().tolist()
        if value.strip()
    }

    return (
        1
        <= len(unique_values)
        <= 6
        and unique_values.issubset(
            BOOLEAN_VALUES
        )
    )


# ---------------------------------------------------------------------
# Semantic type inference
# ---------------------------------------------------------------------

def infer_semantic_type(
    column_name: str,
    values: pd.Series,
    numeric_parse_ratio: float,
    date_parse_ratio: float,
    distinct_count: int,
    distinct_ratio: float,
) -> str:
    """
    Infer a coarse semantic type.

    Possible values:
        identifier
        date
        datetime
        boolean
        categorical
        numeric_measurement
        unit
        free_text
        unknown
    """
    if is_identifier_name(
        column_name
    ):
        return "identifier"

    if is_unit_name(
        column_name
    ):
        return "unit"

    name_date_type = date_name_kind(
        column_name
    )

    if name_date_type is not None:
        return name_date_type

    if values.empty:
        if has_boolean_name_marker(
            column_name
        ):
            return "boolean"

        if has_free_text_name_marker(
            column_name
        ):
            return "free_text"

        return "unknown"

    if values_look_boolean(
        values
    ):
        return "boolean"

    if (
        has_boolean_name_marker(
            column_name
        )
        and distinct_count <= 10
    ):
        return "boolean"

    if date_parse_ratio >= 0.90:
        contains_time = (
            values.str.contains(
                r"\d{1,2}:\d{2}",
                regex=True,
                na=False,
            ).any()
        )

        if contains_time:
            return "datetime"

        return "date"

    if numeric_parse_ratio >= 0.90:
        return "numeric_measurement"

    if has_free_text_name_marker(
        column_name
    ):
        return "free_text"

    lengths = values.str.len()

    average_length = (
        float(
            lengths.mean()
        )
        if not lengths.empty
        else 0.0
    )

    maximum_length = (
        int(
            lengths.max()
        )
        if not lengths.empty
        else 0
    )

    categorical_limit = min(
        200,
        max(
            20,
            int(
                math.sqrt(
                    len(values)
                )
                * 3
            ),
        ),
    )

    if (
        distinct_count
        <= categorical_limit
        and average_length <= 80
        and maximum_length <= 250
    ):
        return "categorical"

    if (
        average_length >= 40
        or maximum_length >= 250
        or distinct_ratio >= 0.50
    ):
        return "free_text"

    return "categorical"


# ---------------------------------------------------------------------
# Representative values
# ---------------------------------------------------------------------

def representative_values(
    values: pd.Series,
    semantic_type: str,
    numeric_parse_ratio: float,
    limit: int = 5,
) -> tuple[
    list[Any],
    bool,
]:
    """
    Return representative values.

    Identifier, date, datetime, free-text, and unknown values are not
    included to avoid exposing potentially sensitive values.
    """
    redacted_types = {
        "identifier",
        "date",
        "datetime",
        "free_text",
        "unknown",
    }

    if (
        semantic_type in redacted_types
        or values.empty
    ):
        return [], True

    counts = values.value_counts(
        dropna=True
    )

    selected_values = counts.index[
        :limit
    ].tolist()

    if (
        semantic_type
        == "numeric_measurement"
        and numeric_parse_ratio >= 0.90
    ):
        converted_values: list[Any] = []

        for value in selected_values:
            parsed_value = pd.to_numeric(
                value,
                errors="coerce",
            )

            converted_values.append(
                to_json_scalar(
                    parsed_value
                )
            )

        return (
            converted_values,
            False,
        )

    return (
        [
            to_json_scalar(
                value
            )
            for value
            in selected_values
        ],
        False,
    )


# ---------------------------------------------------------------------
# Column profiling
# ---------------------------------------------------------------------

def profile_column(
    column_name: str,
    series: pd.Series,
    sampled_row_count: int,
    sample_value_limit: int = 5,
) -> dict[str, Any]:
    """
    Build a profile for one column.
    """
    values = clean_non_null_strings(
        series
    )

    non_null_count = int(
        series.notna().sum()
    )

    null_count = int(
        sampled_row_count
        - non_null_count
    )

    null_ratio = (
        null_count
        / sampled_row_count
        if sampled_row_count
        else 0.0
    )

    distinct_count = int(
        values.nunique(
            dropna=True
        )
    )

    distinct_ratio = (
        distinct_count
        / len(values)
        if len(values)
        else 0.0
    )

    (
        numeric_parse_ratio,
        parsed_numeric,
    ) = calculate_numeric_parse_ratio(
        values
    )

    date_parse_ratio = (
        calculate_date_parse_ratio(
            column_name=column_name,
            values=values,
        )
    )

    semantic_type = (
        infer_semantic_type(
            column_name=column_name,
            values=values,
            numeric_parse_ratio=(
                numeric_parse_ratio
            ),
            date_parse_ratio=(
                date_parse_ratio
            ),
            distinct_count=(
                distinct_count
            ),
            distinct_ratio=(
                distinct_ratio
            ),
        )
    )

    (
        sample_values,
        sample_values_redacted,
    ) = representative_values(
        values=values,
        semantic_type=semantic_type,
        numeric_parse_ratio=(
            numeric_parse_ratio
        ),
        limit=sample_value_limit,
    )

    minimum = None
    maximum = None

    numeric_values = (
        parsed_numeric.dropna()
    )

    if (
        semantic_type
        == "numeric_measurement"
        and not numeric_values.empty
    ):
        minimum = to_json_scalar(
            numeric_values.min()
        )

        maximum = to_json_scalar(
            numeric_values.max()
        )

    candidate_key_in_sample = (
        semantic_type
        == "identifier"
        and sampled_row_count > 0
        and non_null_count
        == sampled_row_count
        and distinct_count
        == sampled_row_count
    )

    return {
        "column_name": str(
            column_name
        ),
        "normalized_column_name": (
            normalise_column_name(
                column_name
            )
        ),
        "pandas_dtype": str(
            series.dtype
        ),
        "physical_type": (
            normalise_pandas_type(
                series.dtype
            )
        ),
        "semantic_type": (
            semantic_type
        ),
        "non_null_count": (
            non_null_count
        ),
        "null_count": (
            null_count
        ),
        "null_ratio": round(
            null_ratio,
            6,
        ),
        "distinct_count": (
            distinct_count
        ),
        "distinct_ratio": round(
            distinct_ratio,
            6,
        ),
        "numeric_parse_ratio": round(
            numeric_parse_ratio,
            6,
        ),
        "date_parse_ratio": round(
            date_parse_ratio,
            6,
        ),
        "minimum": minimum,
        "maximum": maximum,
        "sample_values": (
            sample_values
        ),
        "sample_values_redacted": (
            sample_values_redacted
        ),
        "candidate_key_in_sample": (
            candidate_key_in_sample
        ),
    }


# ---------------------------------------------------------------------
# Table reading
# ---------------------------------------------------------------------

def read_table_sample(
    file_path: Path,
    sample_rows: int | None = 10_000,
) -> tuple[
    pd.DataFrame,
    str,
    bool,
]:
    """
    Read a sample from a pipe-delimited TXT file.

    Pass sample_rows=None to read the entire table with the same options.

    One additional row is requested to determine whether the table
    contains more rows than the requested sample size.

    Returns:
        dataframe
        successful encoding
        whether the sample was truncated
    """
    errors: list[str] = []

    for encoding in ENCODINGS:
        try:
            dataframe = pd.read_csv(
                file_path,
                sep="|",
                encoding=encoding,
                nrows=None if sample_rows is None else sample_rows + 1,
                low_memory=False,
                on_bad_lines="warn",
            )

            dataframe.columns = [
                str(column)
                .replace(
                    "\ufeff",
                    "",
                )
                .strip()
                for column
                in dataframe.columns
            ]

            duplicate_columns = (
                dataframe.columns[
                    dataframe.columns.duplicated()
                ].tolist()
            )

            if duplicate_columns:
                raise ValueError(
                    "Duplicate column names found: "
                    + ", ".join(
                        duplicate_columns
                    )
                )

            sample_is_truncated = (
                sample_rows is not None
                and len(dataframe) > sample_rows
            )

            if sample_is_truncated:
                dataframe = (
                    dataframe
                    .iloc[:sample_rows]
                    .copy()
                )

            return (
                dataframe,
                encoding,
                sample_is_truncated,
            )

        except (
            UnicodeDecodeError,
            UnicodeError,
        ) as error:
            errors.append(
                f"{encoding}: {error}"
            )

    error_details = "\n".join(
        errors
    )

    raise UnicodeError(
        f"Could not decode "
        f"{file_path.name}.\n"
        f"Attempted encodings:\n"
        f"{error_details}"
    )


# ---------------------------------------------------------------------
# Table profiling
# ---------------------------------------------------------------------

def build_table_profile(
    dataset_name: str,
    file_path: Path,
    dataframe: pd.DataFrame,
    encoding: str,
    sample_is_truncated: bool,
    sample_value_limit: int = 5,
) -> dict[str, Any]:
    """
    Build a profile for one table.
    """
    sampled_row_count = len(
        dataframe
    )

    original_table_name = (
        file_path.stem
    )

    columns = [
        profile_column(
            column_name=str(
                column_name
            ),
            series=dataframe[
                column_name
            ],
            sampled_row_count=(
                sampled_row_count
            ),
            sample_value_limit=(
                sample_value_limit
            ),
        )
        for column_name
        in dataframe.columns
    ]

    candidate_keys = [
        column["column_name"]
        for column in columns
        if column[
            "candidate_key_in_sample"
        ]
    ]

    semantic_type_counts: dict[
        str,
        int,
    ] = {}

    for column in columns:
        semantic_type = column[
            "semantic_type"
        ]

        semantic_type_counts[
            semantic_type
        ] = (
            semantic_type_counts.get(
                semantic_type,
                0,
            )
            + 1
        )

    return {
        "dataset_name": (
            dataset_name
        ),
        "table_name": (
            original_table_name
        ),
        "normalized_table_name": (
            normalise_table_name(
                table_name=(
                    original_table_name
                ),
                dataset_name=(
                    dataset_name
                ),
            )
        ),
        "source_file": (
            file_path.name
        ),
        "encoding": (
            encoding
        ),
        "delimiter": "|",
        "sampled_row_count": (
            sampled_row_count
        ),
        "sample_is_truncated": (
            sample_is_truncated
        ),
        "row_count": (
            None
            if sample_is_truncated
            else sampled_row_count
        ),
        "column_count": len(
            dataframe.columns
        ),
        "candidate_key_columns_in_sample": (
            candidate_keys
        ),
        "semantic_type_counts": (
            semantic_type_counts
        ),
        "columns": (
            columns
        ),
    }


# ---------------------------------------------------------------------
# Dataset profiling
# ---------------------------------------------------------------------

def extract_txt_table_profiles(
    dataset_name: str,
    folder_path: str | Path,
    output_file: str | Path,
    sample_rows: int = 10_000,
    sample_value_limit: int = 5,
) -> dict[str, Any]:
    """
    Profile all pipe-delimited TXT files in one folder.
    """
    folder = Path(
        folder_path
    )

    output_path = Path(
        output_file
    )

    if not folder.exists():
        raise FileNotFoundError(
            f"Folder does not exist: "
            f"{folder}"
        )

    if not folder.is_dir():
        raise NotADirectoryError(
            f"Path is not a folder: "
            f"{folder}"
        )

    txt_files = sorted(
        folder.glob("*.txt"),
        key=lambda path: (
            path.name.lower()
        ),
    )

    result: dict[str, Any] = {
        "dataset_name": (
            dataset_name
        ),
        "generated_at_utc": (
            datetime.now(
                timezone.utc
            ).isoformat()
        ),
        "source_folder": str(
            folder.resolve()
        ),
        "delimiter": "|",
        "sample_size_per_table": (
            sample_rows
        ),
        "sample_value_limit": (
            sample_value_limit
        ),
        "tables": [],
        "errors": [],
    }

    for file_path in txt_files:
        try:
            (
                dataframe,
                encoding,
                sample_is_truncated,
            ) = read_table_sample(
                file_path=(
                    file_path
                ),
                sample_rows=(
                    sample_rows
                ),
            )

            table_profile = (
                build_table_profile(
                    dataset_name=(
                        dataset_name
                    ),
                    file_path=(
                        file_path
                    ),
                    dataframe=(
                        dataframe
                    ),
                    encoding=(
                        encoding
                    ),
                    sample_is_truncated=(
                        sample_is_truncated
                    ),
                    sample_value_limit=(
                        sample_value_limit
                    ),
                )
            )

            result[
                "tables"
            ].append(
                table_profile
            )

            print(
                f"Processed: "
                f"{file_path.name} | "
                f"normalized="
                f"{table_profile['normalized_table_name']} | "
                f"encoding={encoding} | "
                f"rows_sampled="
                f"{len(dataframe)} | "
                f"columns="
                f"{len(dataframe.columns)} | "
                f"truncated="
                f"{sample_is_truncated}"
            )

        except Exception as error:
            result[
                "errors"
            ].append(
                {
                    "source_file": (
                        file_path.name
                    ),
                    "error_type": (
                        type(
                            error
                        ).__name__
                    ),
                    "error": str(
                        error
                    ),
                }
            )

            print(
                f"Failed: "
                f"{file_path.name} | "
                f"{type(error).__name__}: "
                f"{error}"
            )

    # Always derive these values from the actual output.
    result["file_count"] = len(
        txt_files
    )

    result["table_count"] = len(
        result["tables"]
    )

    result["error_count"] = len(
        result["errors"]
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with output_path.open(
        mode="w",
        encoding="utf-8",
    ) as json_file:
        json.dump(
            result,
            json_file,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )

    print()
    print(
        f"Dataset: "
        f"{dataset_name}"
    )
    print(
        f"JSON created: "
        f"{output_path.resolve()}"
    )
    print(
        f"TXT files found: "
        f"{result['file_count']}"
    )
    print(
        f"Tables processed: "
        f"{result['table_count']}"
    )
    print(
        f"Errors: "
        f"{result['error_count']}"
    )
    print()

    return result


# ---------------------------------------------------------------------
# Output validation
# ---------------------------------------------------------------------

def validate_profile_file(
    profile_file: str | Path,
) -> None:
    """
    Validate basic internal consistency of a generated profile.
    """
    profile_path = Path(
        profile_file
    )

    with profile_path.open(
        mode="r",
        encoding="utf-8",
    ) as json_file:
        profile = json.load(
            json_file
        )

    assert (
        profile["table_count"]
        == len(
            profile["tables"]
        )
    ), (
        "table_count does not match "
        "the tables array."
    )

    assert (
        profile["error_count"]
        == len(
            profile["errors"]
        )
    ), (
        "error_count does not match "
        "the errors array."
    )

    table_names = [
        table[
            "table_name"
        ]
        for table
        in profile["tables"]
    ]

    if (
        len(table_names)
        != len(set(table_names))
    ):
        raise ValueError(
            "Duplicate table names were found."
        )

    for table in profile[
        "tables"
    ]:
        if (
            table["column_count"]
            != len(
                table["columns"]
            )
        ):
            raise ValueError(
                "Column count mismatch for "
                f"{table['table_name']}."
            )

        column_names = [
            column[
                "column_name"
            ]
            for column
            in table["columns"]
        ]

        if (
            len(column_names)
            != len(
                set(column_names)
            )
        ):
            raise ValueError(
                "Duplicate columns found in "
                f"{table['table_name']}."
            )

    print(
        f"Validation passed: "
        f"{profile_path.name}"
    )

# ---------------------------------------------------------------------
# Complete value sets (additional stage)
# ---------------------------------------------------------------------


def resolve_source_file(folder: Path, table: dict[str, Any]) -> Path:
    name = str(table.get("source_file") or table["table_name"])
    if not name.lower().endswith(".txt"):
        name += ".txt"
    path = folder / name
    if path.is_file():
        return path
    matches = [p for p in folder.iterdir()
               if p.is_file() and p.name.casefold() == name.casefold()]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise ValueError(f"Ambiguous source file: {name}")
    raise FileNotFoundError(path)


def complete_value_profile(series: pd.Series, max_distinct_values: int,
                           chunksize: int = 100_000) -> dict[str, Any]:
    """Use the original value cleaning, with a bounded distinct set."""
    distinct = set()
    count = 0
    exceeded = False
    for start in range(0, len(series), chunksize):
        values = clean_non_null_strings(series.iloc[start:start + chunksize])
        count += len(values)
        if not exceeded:
            for value in values.unique():
                distinct.add(value)
                if len(distinct) > max_distinct_values:
                    exceeded = True
                    distinct.clear()
                    break
    result = {
        "extraction_method": "full_scan",
        "max_distinct_values": max_distinct_values,
        "non_null_count": count,
        "null_count": len(series) - count,
        "complete": not exceeded,
        "status": "skipped" if exceeded else "complete",
        "distinct_count": None if exceeded else len(distinct),
        "distinct_values": None if exceeded else sorted(distinct),
    }
    if exceeded:
        result.update(reason="distinct_value_limit_exceeded",
                      distinct_count_lower_bound=max_distinct_values + 1)
    return result


def enrich_with_complete_value_sets(
    schema_json: str | Path,
    folder_path: str | Path,
    output_json: str | Path,
    max_distinct_values: int = 10_000,
    chunksize: int = 100_000,
    include_sensitive: bool = True,
) -> dict[str, Any]:
    """Enrich the original physical schema, using its original pandas reader.

    One complete dataframe is read at a time; chunksize bounds value processing,
    not file reading. Existing profiling and glossary metadata is preserved.
    """
    if max_distinct_values < 1 or chunksize < 1:
        raise ValueError("Limits must be positive")
    schema_path, folder, output = map(Path, (schema_json, folder_path, output_json))
    if not folder.is_dir():
        raise NotADirectoryError(folder)
    if schema_path.resolve() == output.resolve():
        raise ValueError("Use a separate output JSON")
    with schema_path.open(encoding="utf-8-sig") as file:
        schema = json.load(file)
    if not isinstance(schema, dict) or not isinstance(schema.get("tables"), list):
        raise ValueError("Expected the physical schema with a tables array")
    errors = []
    summary = dict.fromkeys(("tables_scanned", "tables_failed", "columns_complete",
                             "columns_over_limit", "columns_privacy_excluded",
                             "columns_failed"), 0)
    redacted_types = {"identifier", "date", "datetime", "free_text", "unknown"}
    for table in schema["tables"]:
        name = table["table_name"]
        columns = table["columns"]
        table.update(full_scan_completed=False, full_scan_row_count=None,
                     value_set_scan={"status": "pending"})
        for field in ("resolved_source_file", "full_scan_encoding"):
            table.pop(field, None)
        print(f"PROCESSING: {name}")
        dataframe = None
        try:
            path = resolve_source_file(folder, table)
            # Keep the original reading options and encoding fallback.
            # Reject parser warnings rather than claiming skipped rows were scanned.
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", pd.errors.ParserWarning)
                dataframe, encoding, _ = read_table_sample(path, sample_rows=None)
            parser_warnings = [str(w.message) for w in caught
                               if issubclass(w.category, pd.errors.ParserWarning)]
            if parser_warnings:
                raise ValueError("Pandas parser warning: " + "; ".join(parser_warnings[:3]))
            if not isinstance(dataframe.index, pd.RangeIndex):
                raise ValueError("Unexpected inferred index; check source field counts")
            expected = [c["column_name"] for c in columns]
            if len(set(expected)) != len(expected) or set(expected) != set(dataframe.columns):
                raise ValueError(f"Column mismatch: missing={sorted(set(expected)-set(dataframe.columns))}, "
                                 f"extra={sorted(set(dataframe.columns)-set(expected))}")
            profiles = []
            for column in columns:
                if not include_sensitive and column.get("semantic_type", "unknown") in redacted_types:
                    profile = {"status": "skipped", "complete": False,
                               "distinct_count": None, "distinct_values": None,
                               "reason": "privacy_exclusion"}
                else:
                    profile = complete_value_profile(dataframe[column["column_name"]],
                                                     max_distinct_values, chunksize)
                profiles.append(profile)
            complete = over = excluded = 0
            for column, profile in zip(columns, profiles):
                column["value_profile"] = profile
                if profile["complete"]:
                    complete += 1
                elif profile.get("reason") == "distinct_value_limit_exceeded":
                    over += 1
                else:
                    excluded += 1
            table.update(full_scan_completed=True, full_scan_row_count=len(dataframe),
                         resolved_source_file=path.name, full_scan_encoding=encoding,
                         value_set_scan={"status": "complete", "columns_complete": complete,
                                         "columns_over_limit": over,
                                         "columns_privacy_excluded": excluded})
            summary["tables_scanned"] += 1
            summary["columns_complete"] += complete
            summary["columns_over_limit"] += over
            summary["columns_privacy_excluded"] += excluded
            print(f"COMPLETE: {name} | rows={len(dataframe):,} | complete={complete} | over limit={over}")
        except Exception as error:
            summary["tables_failed"] += 1
            summary["columns_failed"] += len(columns)
            errors.append({"table_name": name, "error": str(error)})
            table["value_set_scan"] = {"status": "error", "error": str(error)}
            for column in columns:
                column["value_profile"] = {"status": "error", "complete": False,
                                           "distinct_count": None, "distinct_values": None}
            print(f"FAILED: {name}: {error}")
        finally:
            del dataframe
    schema["value_set_extraction"] = {
        "reader": "original_pandas_full_table", "max_distinct_values": max_distinct_values,
        "include_sensitive": include_sensitive, "summary": summary, "errors": errors,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as file:
        json.dump(schema, file, indent=2, ensure_ascii=False, allow_nan=False)
    print(json.dumps(summary, indent=2))
    print(f"Output: {output.resolve()}")
    return schema
