"""Build an explicit allowlisted runtime/submission ZIP; no Git metadata or data."""
import argparse
from pathlib import Path
import zipfile

ROOT=Path(__file__).resolve().parents[1]
SUFFIXES={'.py','.html','.css','.js','.md','.txt','.yml','.yaml','.sh','.sql'}
ROOT_FILES={'README.md','requirements.txt','requirements-test.txt','startup.sh','.gitignore','.env.example'}
BANNED_PARTS={'.git','.venv','__pycache__','.cache','.test-artifacts','instance','node_modules','.artifacts'}


def build_archive(output,submission=False,root=ROOT):
    root=Path(root).resolve();output=Path(output).resolve()
    if not output.is_relative_to(root):raise ValueError('Archive output must remain inside the project.')
    roots=('src','scripts','docs','tests','.github/workflows') if submission else ('src',)
    files=[]
    for folder in roots:
        for path in (root/folder).rglob('*'):
            relative=path.relative_to(root)
            if (path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root) and not BANNED_PARTS.intersection(relative.parts)
                and path.suffix in SUFFIXES and path.name!='.DS_Store' and not path.name.startswith('.env')):
                files.append(path)
    for name in ROOT_FILES if submission else {'requirements.txt','startup.sh'}:
        path=root/name
        if path.is_file() and not path.is_symlink():files.append(path)
    required={'src/app.py','requirements.txt','startup.sh'}
    if not required<={p.relative_to(root).as_posix() for p in files}:raise ValueError('Required runtime files are missing.')
    output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(set(files)):archive.write(path,path.relative_to(root))
    return [p.relative_to(root).as_posix() for p in sorted(set(files))]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submission',action='store_true')
    parser.add_argument('--output',type=Path,default=ROOT/'.artifacts'/'python-app.zip')
    args=parser.parse_args();files=build_archive(args.output,args.submission)
    print(f'Created {args.output.name} with {len(files)} allowlisted files; standard dataset, database, environment and cache files excluded. Review source for embedded secrets.')


if __name__=='__main__':main()
