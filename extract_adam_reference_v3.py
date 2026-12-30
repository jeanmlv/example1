r"""Generic ADaM extractor for Slim ARD conflict validation.

PowerShell (standard studies):
 py extract_adam_reference_v3.py --adam-dir "$env:USERPROFILE\Downloads" --conflicts "$env:USERPROFILE\Downloads\slim_ard_stage1_conflicts.csv" --study QUASAR

PowerShell (STARDUST):
 py extract_adam_reference_v3.py --adam-dir "$env:USERPROFILE\Downloads" --conflicts "$env:USERPROFILE\Downloads\stardust_slim_ard_stage1_conflicts.csv" --study STARDUST --adam-id-column SUBJID --adam-study-id CNTO1275CRD3005

Requires pandas. Reads CSVs in chunks. Never selects a candidate.
"""
import argparse
import gzip
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

KEYS = ['USUBJID', 'AVISIT', 'AVISITN', 'PARAMCD']
KEEP = [
    *KEYS, 'PARAM', 'AVAL', 'AVALC', 'DTYPE', 'ASEQ',
    'ANL01FL', 'ANL02FL', 'ADT', 'ADTM', 'ADY', 'ADT1', 'ADY1',
    'ATPT', 'ATPTN', 'BASETYPE', 'ABLFL', 'TRTP', 'TRTA',
    'SRCDOM', 'SRCVAR', 'SRCSEQ', 'STUDYID', 'SUBJID',
    'ADAM_USUBJID_ORIGINAL', 'MATCH_ID_COLUMN',
    'ADAM_AVISIT_ORIGINAL', 'ADAM_AVISITN_ORIGINAL',
    'ADAM_PARAMCD_ORIGINAL', 'DTYPE_COLUMN_PRESENT',
]
PROVENANCE = [
    'SOURCE_DATASET', 'SOURCE_LOAD', 'SOURCE_FILE', 'SOURCE_ROW_NUMBER'
]
SOURCE_ALIASES = [
    'ADAM_REQUIRED', 'SOURCE_DATASET', 'ADAM_DATASET',
    'SOURCE', 'DATASET', 'ADAM'
]


def norm(series, key):
    x = series.astype('string').fillna('').str.strip()
    if key in ['AVISIT', 'PARAMCD']:
        x = x.str.upper()
    if key == 'AVISITN':
        x = x.str.replace(r'^(\-?\d+)\.0+$', r'\1', regex=True)
    return x


def standardize_columns(df):
    df.columns = [str(x).strip().upper() for x in df.columns]
    if df.columns.duplicated().any():
        raise ValueError('Duplicate column names after normalization')
    return df


def load_targets(path):
    c = standardize_columns(pd.read_csv(
        path, dtype=str, keep_default_na=False, encoding='utf-8-sig'
    ))
    src = next((x for x in SOURCE_ALIASES if x in c.columns), None)
    if src is None:
        raise ValueError('Dataset source column not found: ' + ', '.join(c.columns))
    missing = [k for k in KEYS if k not in c.columns]
    if missing:
        raise ValueError('Conflict columns missing: ' + ', '.join(missing))
    for k in KEYS:
        c[k] = norm(c[k], k)
    c[src] = norm(c[src], src).str.upper()
    valid = c[src].ne('') & c['USUBJID'].ne('') & c['PARAMCD'].ne('')
    skipped = int((~valid).sum())
    c = c.loc[valid].copy()
    targets = {
        ds: set(g[KEYS].itertuples(index=False, name=None))
        for ds, g in c.groupby(src)
    }
    return targets, len(c), skipped


def dataset_for_file(path, needed):
    stem = path.stem.upper()
    matches = [
        ds for ds in needed
        if stem == ds or stem.startswith(ds + '_') or stem.startswith(ds + '-')
    ]
    return max(matches, key=len) if matches else None


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--adam-dir', type=Path, required=True)
    p.add_argument('--conflicts', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, default=Path('adam_reference_output'))
    p.add_argument('--study', default='study', help='Output filename prefix')
    p.add_argument('--chunksize', type=int, default=50000)
    p.add_argument('--adam-id-column', choices=['USUBJID', 'SUBJID'],
                   default='USUBJID', help='ADaM identifier for matching')
    p.add_argument('--adam-study-id', default=None,
                   help='Require exact STUDYID in every source row, if specified')
    args = p.parse_args()
    if not args.adam_dir.is_dir():
        p.error('ADaM folder not found: ' + str(args.adam_dir))
    if not args.conflicts.is_file():
        p.error('Conflict CSV not found: ' + str(args.conflicts))
    if args.chunksize < 1:
        p.error('--chunksize must be positive')
    if args.adam_study_id is not None:
        args.adam_study_id = args.adam_study_id.strip().upper()
        if not args.adam_study_id:
            p.error('--adam-study-id must not be blank')

    targets, nconf, skipped = load_targets(args.conflicts)
    if not targets:
        p.error('No usable conflicts found')
    needed = sorted(targets)
    print('Conflict rows:', nconf, '| ADaM required:', ', '.join(needed))
    print('ADaM identifier:', args.adam_id_column)
    print('Expected STUDYID:', args.adam_study_id or 'Not enforced')
    if skipped:
        print('WARNING: Conflict rows skipped due to incomplete identifiers:', skipped)

    paths = {ds: [] for ds in needed}
    for f in args.adam_dir.rglob('*'):
        if f.is_file() and f.suffix.lower() == '.csv':
            ds = dataset_for_file(f, needed)
            if ds and f.resolve() != args.conflicts.resolve():
                paths[ds].append(f)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    prefix = re.sub(r'[^a-zA-Z0-9_-]+', '_', args.study).strip('_').lower() or 'study'
    out = args.output_dir / f'{prefix}_adam_reference.csv.gz'
    audit_path = args.output_dir / 'extraction_audit.csv'

    # Avoid mistaking stale output for a successful current run.
    if out.exists():
        out.unlink()
    if audit_path.exists():
        audit_path.unlink()

    audit = []
    coverage = {ds: set() for ds in needed}
    failed = bool(skipped)
    total_exported = 0

    # Stage each file separately so a late error cannot publish partial records
    # from that source. Disk use is proportional to the extracted records.
    with TemporaryDirectory(dir=args.output_dir) as tmp:
        tmp = Path(tmp)
        combined = tmp / 'reference.csv.gz'
        with gzip.open(combined, 'wt', encoding='utf-8', newline='') as final:
            pd.DataFrame(columns=PROVENANCE + KEEP).to_csv(final, index=False)

            for ds in needed:
                if not paths[ds]:
                    failed = True
                    audit.append(dict(
                        dataset=ds, file='NOT FOUND', status='MISSING',
                        records_read=0, records_exported=0,
                        target_keys=len(targets[ds]), matched_keys=0,
                        missing_target_keys=len(targets[ds]),
                        match_id_column=args.adam_id_column,
                        study_ids='', missing_optional_columns=''
                    ))
                    continue

                for f in sorted(paths[ds]):
                    read_count = export_count = 0
                    seen_keys, study_ids, missing_optional = set(), set(), set()
                    rel = str(f.relative_to(args.adam_dir))
                    part = tmp / 'source.csv'
                    status = 'OK'
                    try:
                        with part.open('w', encoding='utf-8', newline='') as staged:
                            reader = pd.read_csv(
                                f, dtype=str, keep_default_na=False,
                                encoding='utf-8-sig', chunksize=args.chunksize,
                                on_bad_lines='error'
                            )
                            for chunk in reader:
                                chunk = standardize_columns(chunk)
                                n = len(chunk)
                                # Keep pre-normalization values for traceability.
                                required = [args.adam_id_column, 'AVISIT', 'AVISITN', 'PARAMCD']
                                missing = [k for k in required if k not in chunk.columns]
                                if missing:
                                    raise ValueError('Required columns missing: ' + ', '.join(missing))
                                if 'STUDYID' in chunk:
                                    study = norm(chunk['STUDYID'], 'STUDYID').str.upper()
                                    study_ids.update(study.unique())
                                elif args.adam_study_id:
                                    raise ValueError('STUDYID column required for study validation')
                                if args.adam_study_id and not study.eq(args.adam_study_id).all():
                                    raise ValueError('Unexpected or blank STUDYID: ' + repr(sorted(study_ids)))

                                actual = set(chunk.columns)
                                missing_optional.update(k for k in KEEP if k not in actual and
                                    k not in KEYS and not k.startswith('ADAM_') and
                                    k not in ['MATCH_ID_COLUMN', 'DTYPE_COLUMN_PRESENT'])
                                chunk['ADAM_USUBJID_ORIGINAL'] = (
                                    chunk['USUBJID'] if 'USUBJID' in chunk else ''
                                )
                                chunk['MATCH_ID_COLUMN'] = args.adam_id_column
                                for k in ['AVISIT', 'AVISITN', 'PARAMCD']:
                                    chunk['ADAM_' + k + '_ORIGINAL'] = chunk[k]
                                chunk['DTYPE_COLUMN_PRESENT'] = 'Y' if 'DTYPE' in actual else 'N'

                                # Explicit mapping; never infer identifier equivalence.
                                chunk['USUBJID'] = chunk[args.adam_id_column]
                                for k in KEYS:
                                    chunk[k] = norm(chunk[k], k)
                                keys = list(chunk[KEYS].itertuples(index=False, name=None))
                                mask = [key in targets[ds] for key in keys]
                                selected = chunk.loc[mask].copy()
                                read_count += n
                                if selected.empty:
                                    continue
                                seen_keys.update(key for key, hit in zip(keys, mask) if hit)
                                for k in KEEP:
                                    if k not in selected.columns:
                                        selected[k] = ''
                                # Pandas chunk indices are cumulative. Logical CSV
                                # record number, including the header as row 1.
                                original_row = (selected.index.to_series() + 2).astype(str)
                                selected = selected[KEEP]
                                selected.insert(0, 'SOURCE_DATASET', ds)
                                selected.insert(1, 'SOURCE_LOAD', f.stem)
                                selected.insert(2, 'SOURCE_FILE', rel)
                                selected.insert(3, 'SOURCE_ROW_NUMBER', original_row)
                                selected.to_csv(staged, header=False, index=False)
                                export_count += len(selected)

                    except Exception as e:
                        status = 'ERROR: ' + str(e)
                        failed = True
                        export_count = 0
                        seen_keys.clear()
                    else:
                        if export_count:
                            with part.open('r', encoding='utf-8', newline='') as staged:
                                shutil.copyfileobj(staged, final)
                            total_exported += export_count
                            coverage[ds].update(seen_keys)
                        else:
                            status = 'ZERO_MATCHES'
                            failed = True
                    finally:
                        if part.exists():
                            part.unlink()

                    audit.append(dict(
                        dataset=ds, file=rel, status=status,
                        records_read=read_count, records_exported=export_count,
                        target_keys=len(targets[ds]), matched_keys=len(seen_keys),
                        missing_target_keys=len(targets[ds] - seen_keys),
                        match_id_column=args.adam_id_column,
                        study_ids=' | '.join(sorted(study_ids)),
                        missing_optional_columns=' | '.join(sorted(missing_optional))
                    ))

        # No gzip is published when no source records matched.
        if total_exported:
            combined.replace(out)

    results = pd.DataFrame(audit)
    results.to_csv(audit_path, index=False)
    print(results.to_string(index=False))
    print('\nUnique target-key coverage across all loads:')
    for ds in needed:
        missing = len(targets[ds] - coverage[ds])
        print(f'{ds}: {len(coverage[ds])}/{len(targets[ds])}; missing={missing}')
        failed = failed or bool(missing)
    print('Audit:', audit_path)
    if total_exported:
        print('Reference:', out, '| records:', total_exported,
              '| MB:', round(out.stat().st_size / 1048576, 2))
    else:
        print('No records exported; review subject IDs, visits and extraction audit.')
    if failed:
        print('WARNING: Missing coverage, skipped conflicts or source errors. Review audit before Stage 2.')
    print('Original ADaM files remain unchanged.')


if __name__ == '__main__':
    main()
