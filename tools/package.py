#!/usr/bin/env python3
"""Build a deterministic basic-robots-f2 mod ZIP from tracked release sources."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def release_source(file):
    if '\\' in file or PureWindowsPath(file).drive or any(
        part in {'', '.', '..'} for part in file.split('/')
    ):
        raise ValueError(f'Unsafe release path: {file!r}')
    source = ROOT / file
    if not stat.S_ISREG(source.lstat().st_mode) or not source.resolve().is_relative_to(ROOT):
        raise ValueError(f'Release source must be a regular file within the checkout: {file!r}')
    return source


def pack(output):
    info = json.loads(release_source('info.json').read_text())
    # Validate path-defining fields before any archive or checksum is written.
    for key, pattern in [('name', r'[A-Za-z0-9_-]+'), ('version', r'\d+\.\d+\.\d+')]:
        if not isinstance(info.get(key), str) or not re.fullmatch(pattern, info[key]):
            raise ValueError(f'info.json: invalid {key}: {info.get(key)!r}')
    name = f'{info["name"]}_{info["version"]}'
    target = output / f'{name}.zip'
    tracked = subprocess.check_output(['git', 'ls-files', '-z'], cwd=ROOT).decode().split('\0')
    files = []
    for file in sorted(filter(None, tracked)):
        relative = Path(file)
        if relative.parts[0] in {'tests', 'tools', 'docs', 'portal', 'AGENTS.md', 'CONTRIBUTING.md'}:
            continue
        if len(relative.parts) >= 2 and relative.parts[:2] == ('changelog', 'unreleased'):
            continue
        if any(part.startswith('.') or part in {'build', '__pycache__'} for part in relative.parts):
            continue
        release_source(file)
        files.append(file)
    manifest = {'name': name, 'files': files}

    # Publish the ZIP only when Bun has written the entire archive.
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        staged = Path(scratch) / target.name
        with staged.open('wb') as archive:
            subprocess.run(
                ['bun', '--no-env-file', '--no-install', 'tools/write-zip.mjs'],
                input=json.dumps(manifest).encode(), cwd=ROOT, stdout=archive, check=True,
            )
        staged.replace(target)
    (output / 'SHA256SUMS').write_text(
        f'{hashlib.sha256(target.read_bytes()).hexdigest()}  {target.name}\n'
    )
    print(target)
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'build/dist')
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    pack(output)
