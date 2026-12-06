"""Explicit migration-only bundle: never includes the app/auth deployment changes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile
ROOT=Path(__file__).resolve().parents[1]
BASE='8e57c60c0650360648b6f8adbf6922272cde765e'
# Explicit reviewed exception to base: MSSQL catalog inspection + enabled/trusted checks.
REVIEWED_PATCHES={'src/retail_store.py':'dea439e8cd5db05d3bb0963874e1be883008bb279d0e6ea802418e3e73aaa102'}
FILES=('requirements-migration.txt','docs/MIGRATION_OPERATOR_RUNBOOK.md',
 'src/retail_store.py','src/retail_data.py','src/legacy_migration.py',
 'scripts/migration_support.py','scripts/migrate_legacy_retail.py','scripts/validate_migration.py',
 'scripts/retail_acceptance.py','scripts/rehearse_mssql.py',
 'scripts/sql/azure_preflight.sql','scripts/sql/azure_validate.sql','scripts/sql/rollback_retail.sql')


def build(output):
    output=Path(output).resolve()
    if not output.is_relative_to(ROOT/'.artifacts'):raise ValueError('Bundle output must stay in ignored .artifacts.')
    baseline_hashes={}
    for name in ('src/retail_store.py','src/retail_data.py'):
        expected=subprocess.check_output(['git','show',BASE+':'+name],cwd=ROOT)
        baseline_hashes[name]=hashlib.sha256(expected).hexdigest()
        actual=(ROOT/name).read_bytes()
        if name in REVIEWED_PATCHES:
            if hashlib.sha256(actual).hexdigest()!=REVIEWED_PATCHES[name]:raise ValueError('Reviewed MSSQL patch changed; revalidate before packaging.')
        elif actual!=expected:raise ValueError('Application contract differs from reviewed main: '+name)
    hashes={}
    for name in FILES:
        path=ROOT/name
        if path.is_symlink() or not path.resolve().is_relative_to(ROOT):raise ValueError('Unsafe bundle source.')
        hashes[name]=hashlib.sha256(path.read_bytes()).hexdigest()
    output.parent.mkdir(exist_ok=True,parents=True)
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:archive.write(ROOT/name,name)
        archive.writestr('MIGRATION_BUNDLE_MANIFEST.json',json.dumps(dict(base_main=BASE,base_source_sha256=baseline_hashes,reviewed_patch_sha256=REVIEWED_PATCHES,sha256=hashes),indent=2)+'\n')
    return dict(files=len(FILES)+1,sha256=hashlib.sha256(output.read_bytes()).hexdigest())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'.artifacts/migration-operator.zip')
    print(build(parser.parse_args().output))
