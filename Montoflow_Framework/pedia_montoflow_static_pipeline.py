"""Direct PeDia -> OWL Property Matrix preparation for adapted MontoFlow Static.

Uses the same mapper semantics as direct RDF generation. Does not construct
an instance Graph, stage an ontology, or create a copy of the input tables.
"""
from __future__ import annotations

import hashlib
import importlib.util
import re
import sys
from collections import defaultdict
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from rdflib import Literal, RDF, URIRef


def _load_module_from_path(module_name, path):
    path = Path(path).resolve()
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def load_pedia_mapper(mapper_path, preprocessing_path):
    _load_module_from_path("mapping_preprocessing", preprocessing_path)
    return _load_module_from_path("ontology_mapper", mapper_path).OntologyDataMapper


def _safe_sheet_name(class_iri, used):
    base = re.sub(r"[\\/*?:\[\]]", "_", str(class_iri).rsplit("#", 1)[-1].rsplit("/", 1)[-1]).strip().strip("'") or "Class"
    candidate = base[:31].rstrip("'")
    if candidate.casefold() in used:
        digest = hashlib.sha1(str(class_iri).encode()).hexdigest()[:8]
        candidate = f"{base[:22]}_{digest}"
        i = 2
        while candidate.casefold() in used:
            suffix = f"_{i}"
            candidate = f"{base[:31-len(suffix)]}{suffix}"
            i += 1
    used.add(candidate.casefold())
    return candidate


def _iri_token(value):
    if not isinstance(value, URIRef):
        raise TypeError(f"Expected IRI, got {value!r}")
    # Commas are escaped so MontoFlow can retain its original comma separator.
    return value.n3().replace(",", r"\u002C")


def _literal_token(value):
    # Short Turtle literal syntax, preserving lexical value and datatype.
    escapes = {'\\': r'\\', '"': r'\"', '\t': r'\t', '\n': r'\n', '\r': r'\r', ',': r'\u002C'}
    lexical = ''.join(escapes.get(c, f'\\u{ord(c):04X}' if ord(c) < 32 or ord(c) in (0xFFFE, 0xFFFF) else c) for c in str(value))
    token = f'"{lexical}"'
    if value.language:
        token += f"@{value.language}"
    elif value.datatype:
        token += f"^^{_iri_token(value.datatype)}"
    return token


def _object_token(value):
    if isinstance(value, URIRef):
        return _iri_token(value)
    if isinstance(value, Literal):
        return _literal_token(value)
    raise TypeError(f"Unsupported RDF object: {value!r}")


def _checked_cell(value, subject):
    if value is not None and len(value) > 32767:
        raise ValueError(f"Excel cell limit exceeded for {subject}; no truncation allowed")
    return value


def write_property_matrix(backend, workbook_path):
    """One class-group sheet per primary explicit type; all types retained.

    Individual and object IRIs are complete Turtle IRI references, not aliases.
    Multi-valued cells use commas; commas inside terms are escaped.
    """
    path = Path(workbook_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    grouped = defaultdict(list)
    for subject, predicates in backend.records.items():
        types = predicates.get(RDF.type, set())
        if not types or not all(isinstance(t, URIRef) for t in types):
            raise ValueError(f"Missing or invalid rdf:type for {subject}")
        grouped[min(types, key=str)].append(subject)
    if not grouped:
        raise ValueError("No typed individuals to export")
    wb = Workbook(write_only=True)
    used = set()
    for class_iri, subjects in sorted(grouped.items(), key=lambda item: str(item[0])):
        if len(subjects) > 1048575:
            raise ValueError(f"Excel row limit exceeded for {class_iri}")
        predicates = sorted({p for s in subjects for p in backend.records[s] if p != RDF.type}, key=str)
        if len(predicates) + 2 > 16384:
            raise ValueError(f"Excel column limit exceeded for {class_iri}")
        ws = wb.create_sheet(_safe_sheet_name(class_iri, used))
        ws.freeze_panes = "C2"
        headers = ["Individual", "rdf:type"] + [_iri_token(p) for p in predicates]
        header_cells = []
        for h in headers:
            cell = WriteOnlyCell(ws, value=_checked_cell(h, class_iri))
            cell.font = Font(bold=True)
            header_cells.append(cell)
        ws.append(header_cells)
        for subject in sorted(subjects, key=str):
            values = backend.records[subject]
            row = [_iri_token(subject)]
            for pred in [RDF.type, *predicates]:
                terms = sorted((_object_token(o) for o in values.get(pred, ())))
                row.append(", ".join(terms) if terms else None)
            ws.append([_checked_cell(v, subject) for v in row])
    wb.save(path)
    return path


def prepare_pedia_for_montoflow_static(
    tables, *, canonical_schema_path, conceptual_schema_path, ontology_path,
    mapper_path, preprocessing_path, output_dir="pedia_montoflow_static_revised",
):
    """Populate the matrix directly from already-loaded static source tables."""
    mapper_class = load_pedia_mapper(mapper_path, preprocessing_path)
    mapper = mapper_class.from_files(canonical_schema_path, conceptual_schema_path, ontology_path)
    backend, report = mapper.map_tables(tables, include_ontology=False, output_format="property_matrix")
    path = write_property_matrix(backend, Path(output_dir) / "OWL_Property_Matrix.xlsx")
    return {"property_matrix": path, "mapping_report": report,
            "assertion_count": len(backend), "individual_count": len(backend.records)}
