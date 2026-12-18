"""Minimal PeDia adaptation of MontoFlow Static.

Uses the original sheet/row/property iteration and in-memory Turtle
accumulation. The PeDia matrix supplies complete Turtle IRI references and
literal tokens; only the ABox is written. Semantic validation is external.
"""

import argparse
from pathlib import Path
from collections import defaultdict

import pandas as pd


# --- CONFIGURATION ---
EXCEL_FILE = "Property_Matrix/OWL_Property_Matrix.xlsx"
ONTOLOGY_OUT = "PeDia_individuals.ttl"


def instantiate_matrix(excel_file=EXCEL_FILE, output_file=ONTOLOGY_OUT):
    # Read each sheet and build the Turtle content as in MontoFlow Static.
    sheets = pd.read_excel(excel_file, sheet_name=None, dtype=str, keep_default_na=False)
    final_ttl = ""
    for sheet_name, df in sheets.items():
        if df.empty:
            continue

        cols = df.columns.tolist()
        if "Individual" not in cols:
            raise KeyError(f"Sheet {sheet_name!r} has no 'Individual' column")

        predicates = cols[1:]  # everything else after 'Individual'

        # Generate TTL for each row in this sheet.
        for _, row in df.iterrows():
            subj = str(row["Individual"]).strip()
            if not subj or pd.isna(subj):
                continue

            # Collect prop list of objects.
            pmap = defaultdict(list)
            for prop in predicates:
                cell = row[prop]
                if pd.notna(cell) and str(cell).strip():
                    for raw in str(cell).split(','):
                        v = raw.strip()
                        if not v:
                            continue
                        if prop == "rdf:type":
                            pmap["a"].append(v)
                        else:
                            # Complete IRIs and literals are already encoded in the matrix.
                            pmap[prop].append(v)

            # Format the triples block using the original accumulation mechanism.
            final_ttl += f"{subj} "
            triples = []
            for p, objs in pmap.items():
                objs_s = " , ".join(objs)
                triples.append(f"{p} {objs_s}")

            final_ttl += " ;\n    ".join(triples) + " .\n\n"

    # Write only the instantiated individuals, without merging the TBox.
    output_file = Path(output_file)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(final_ttl)

    print(f"Written individuals to `{output_file}`")
    return output_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", default=EXCEL_FILE)
    parser.add_argument("--output", default=ONTOLOGY_OUT)
    args = parser.parse_args()
    instantiate_matrix(args.matrix, args.output)
