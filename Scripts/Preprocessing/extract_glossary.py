from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from striprtf.striprtf import rtf_to_text


# -------------------------------------------------------------------
# Configuration
# -------------------------------------------------------------------

INPUT_SCHEMA_JSON = Path(r"/path/to/PEDAP_table_schemas.json")
GLOSSARY_RTF = Path(r"/path/to/DataGlossary.rtf")
OUTPUT_JSON = Path(r"/path/to/PEDAP_llm_tables_enriched.json")

TEST_TABLE = "PEDAPKetone"


# -------------------------------------------------------------------
# Read RTF
# -------------------------------------------------------------------

def read_rtf_text(file_path: Path) -> str:
    """Convert an RTF document to plain text."""

    with file_path.open("r", encoding="utf-8", errors="ignore") as file:
        rtf_content = file.read()

    return rtf_to_text(rtf_content)


def clean_lines(text: str) -> list[str]:
    """Clean RTF-derived text into non-empty stripped lines."""

    lines = []

    for line in text.splitlines():
        line = re.sub(r"\s+", " ", line).strip()

        if line:
            lines.append(line)

    return lines


# -------------------------------------------------------------------
# Locate one table in glossary
# -------------------------------------------------------------------

def find_table_section(
    lines: list[str],
    table_name: str,
) -> list[str]:
    """
    Find the glossary section belonging to one table.

    For this first test, the section ends when the next PEDAP table
    heading is encountered.
    """

    start_index = None

    for index, line in enumerate(lines):
        if line == table_name:
            start_index = index
            break

    if start_index is None:
        raise ValueError(
            f"Could not find table '{table_name}' in glossary."
        )

    end_index = len(lines)

    # PEDAP glossary table headings normally start with PEDAP.
    for index in range(start_index + 1, len(lines)):
        line = lines[index]

        if (
            line.startswith("PEDAP")
            and line != table_name
            and " " not in line
        ):
            end_index = index
            break

    return lines[start_index:end_index]


# -------------------------------------------------------------------
# Extract table metadata
# -------------------------------------------------------------------

def extract_prefixed_value(
    section: list[str],
    prefix: str,
) -> str | None:
    """Return text following a known label such as Description."""

    for line in section:
        if line.lower().startswith(prefix.lower()):
            value = line[len(prefix):].strip(" :")

            if value:
                return value

    return None


def get_next_meaningful_line(
    section: list[str],
    start_index: int,
) -> str | None:
    """
    Find the next likely descriptive line after a field name.
    """

    ignore_values = {
        "description",
        "field_name",
        "min",
        "max",
        "possible_values",
    }

    for line in section[start_index + 1:]:
        if line.lower() in ignore_values:
            continue

        return line

    return None


def extract_column_description(
    section: list[str],
    column_name: str,
) -> str | None:
    """
    Find a column name in the glossary section and retrieve its
    documented description.
    """

    for index, line in enumerate(section):
        if line == column_name:
            return get_next_meaningful_line(
                section=section,
                start_index=index,
            )

    return None


# -------------------------------------------------------------------
# Enrich one table
# -------------------------------------------------------------------

def enrich_test_table(
    schema_json: Path,
    glossary_rtf: Path,
    output_json: Path,
    table_name: str,
) -> None:

    # Load existing structural schema.
    with schema_json.open("r", encoding="utf-8") as file:
        schema: dict[str, Any] = json.load(file)

    # Convert glossary to text.
    glossary_text = read_rtf_text(glossary_rtf)
    glossary_lines = clean_lines(glossary_text)

    # Find requested table.
    target_table = None

    for table in schema["tables"]:
        if table["table_name"] == table_name:
            target_table = table
            break

    if target_table is None:
        raise ValueError(
            f"Table '{table_name}' not found in schema JSON."
        )

    # Extract only that table's glossary section.
    section = find_table_section(
        lines=glossary_lines,
        table_name=table_name,
    )

    # Add table-level documentation.
    target_table["table_description"] = extract_prefixed_value(
        section,
        "Description",
    )

    target_table["data_source_description"] = extract_prefixed_value(
        section,
        "Data Source",
    )

    # Add column-level documentation.
    for column in target_table["columns"]:
        column["column_description"] = extract_column_description(
            section=section,
            column_name=column["column_name"],
        )

    # For this test, save the whole schema JSON with only PEDAPKetone enriched.
    with output_json.open("w", encoding="utf-8") as file:
        json.dump(
            schema,
            file,
            indent=2,
            ensure_ascii=False,
        )

    print(f"Enriched table: {table_name}")
    print(
        "Table description:",
        target_table["table_description"],
    )
    print(
        "Data source:",
        target_table["data_source_description"],
    )

    print("\nColumns:")

    for column in target_table["columns"]:
        print(
            f"- {column['column_name']}: "
            f"{column['column_description']}"
        )

    print(f"\nOutput written to: {output_json.resolve()}")


# -------------------------------------------------------------------
# Run
# -------------------------------------------------------------------

if __name__ == "__main__":
    enrich_test_table(
        schema_json=INPUT_SCHEMA_JSON,
        glossary_rtf=GLOSSARY_RTF,
        output_json=OUTPUT_JSON,
        table_name=TEST_TABLE,
    )