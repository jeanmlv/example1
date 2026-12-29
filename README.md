

from pathlib import Path
import pandas as pd

FOLDER = Path.home() / "Downloads"

CONFLICTS = FOLDER / "stardust_slim_ard_stage1_conflicts.csv"

DATASETS = {
    "ADEFF": FOLDER / "adeff.csv",
    "ADQS": FOLDER / "adqs.csv",
}

KEYS = ["USUBJID", "AVISIT", "AVISITN", "PARAMCD"]

KEEP = KEYS + [
    "PARAM", "AVAL", "AVALC", "DTYPE",
    "ASEQ", "ANL01FL", "ANL02FL",
    "ADT", "ADY", "BASETYPE", "ABLFL"
]

def normalize(df):
    df = df.copy()
    df.columns = df.columns.str.strip().str.upper()

    for col in KEYS:
        df[col] = df[col].str.strip()

    for col in ["AVISIT", "PARAMCD"]:
        df[col] = df[col].str.upper()

    df["AVISITN"] = df["AVISITN"].str.replace(
        r"^(-?\d+)\.0+$", r"\1", regex=True
    )

    return df


conflicts = normalize(pd.read_csv(
    CONFLICTS, dtype=str, keep_default_na=False,
    encoding="utf-8-sig"
))

results = []
audit = []

for source, path in DATASETS.items():

    targets = conflicts[
        conflicts["SOURCE"].str.upper().eq(source)
    ]

    if not path.exists():
        print(f"File not found: {path}")
        continue

    adam = pd.read_csv(
        path, dtype=str, keep_default_na=False,
        encoding="utf-8-sig",
        usecols=lambda col: col.strip().upper() in KEEP
    )

    adam = normalize(adam)

    subjects = set(adam["USUBJID"])
    parameters = set(adam["PARAMCD"])

    for keyset in [
        ["USUBJID"],
        ["PARAMCD"],
        ["USUBJID", "PARAMCD"],
        ["USUBJID", "PARAMCD", "AVISIT"],
        ["USUBJID", "PARAMCD", "AVISITN"],
        KEYS
    ]:
        available = set(
            adam[keyset].itertuples(index=False, name=None)
        )

        matches = sum(
            key in available
            for key in targets[keyset].itertuples(
                index=False, name=None
            )
        )

        audit.append({
            "DATASET": source,
            "MATCHING_KEYS": " + ".join(keyset),
            "CONFLICT_ROWS": len(targets),
            "MATCHES": matches
        })

    # Export candidate records for diagnostic review only.
    # No visit matching or value selection is performed here.
    reference = adam.merge(
        targets[["USUBJID", "PARAMCD"]].drop_duplicates(),
        on=["USUBJID", "PARAMCD"],
        how="inner"
    )

    reference.insert(0, "SOURCE_DATASET", source)
    results.append(reference)

summary = pd.DataFrame(audit)

summary.to_csv(
    FOLDER / "stardust_matching_diagnostic.csv",
    index=False
)

if results:
    pd.concat(results, ignore_index=True).to_csv(
        FOLDER / "stardust_diagnostic_reference.csv.gz",
        index=False,
        compression="gzip"
    )

print(summary.to_string(index=False))
print("Diagnostic completed.")

































