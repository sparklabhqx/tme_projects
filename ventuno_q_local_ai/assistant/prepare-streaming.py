#!/usr/bin/env python3
"""Explicit public downloads for offline Vosk streaming; never run by capture."""
import hashlib
import json
import subprocess
from pathlib import Path
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent
ARTIFACTS = {
    'vosk-0.3.45-aarch64.whl': {
        'url': 'https://files.pythonhosted.org/packages/a4/23/3130a69fa0bf4f5566a52e415c18cd854bf561547bb6505666a6eb1bb625/vosk-0.3.45-py3-none-manylinux2014_aarch64.whl',
        'size': 2368543,
        'sha256': '54efb47dd890e544e9e20f0316413acec7f8680d04ec095c6140ab4e70262704',
    },
    'vosk-model-small-en-us-0.15.zip': {
        'url': 'https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip',
        'size': 41205931,
        # Published by the official model-list.json; SHA256 also recorded after download.
        'md5': '09ab50ccd62b674cbaa231b825f9c1cb',
        'sha256': '30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498',
    },
}


def main():
    cache = ROOT / 'sources/streaming-artifacts'
    cache.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for filename, expected in ARTIFACTS.items():
        dest = cache / filename
        if not dest.exists():
            part = dest.with_suffix(dest.suffix + '.part')
            print(f'Downloading public artifact: {filename}', flush=True)
            with urllib.request.urlopen(expected['url'], timeout=60) as src, part.open('wb') as out:
                while data := src.read(1024 * 1024):
                    out.write(data)
            part.rename(dest)
        hashes = {}
        for algorithm in ('sha256', 'md5'):
            with dest.open('rb') as f:
                hashes[algorithm] = hashlib.file_digest(f, algorithm).hexdigest()
        if dest.stat().st_size != expected['size'] or any(
                hashes[k] != expected[k] for k in ('sha256', 'md5') if k in expected):
            raise RuntimeError(f'Artifact checksum/size mismatch: {dest}; refusing extraction')
        manifest[filename] = {**expected, **hashes}
        print(f'Verified {filename}: SHA256 {hashes["sha256"]}', flush=True)
    library_dir = ROOT / 'runtime/vosk'
    library_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(cache / 'vosk-0.3.45-aarch64.whl') as archive:
        for name in ('vosk/libvosk.so', 'vosk-0.3.45.dist-info/METADATA', 'vosk-0.3.45.dist-info/WHEEL'):
            dest = library_dir / Path(name).name
            content = archive.read(name)
            if dest.exists() and dest.read_bytes() != content:
                raise RuntimeError(f'Refusing to replace a different existing runtime: {dest}')
            dest.write_bytes(content)
    # The host lacks libatomic. Copy just this userspace dependency from our
    # already prepared Ubuntu build image; do not install/upgrade host packages.
    atomic = library_dir / 'libatomic.so.1'
    if not atomic.exists():
        cid = subprocess.check_output(['docker', 'create', '--entrypoint', '/bin/true',
                                       'ventuno-cpu-builder:local'], text=True).strip()
        try:
            subprocess.run(['docker', 'cp', cid + ':/usr/lib/aarch64-linux-gnu/libatomic.so.1.2.0',
                            str(atomic)], check=True)
            subprocess.run(['docker', 'cp', cid + ':/usr/share/doc/gcc-14-base/copyright',
                            str(library_dir / 'libatomic-copyright')], check=True)
        finally:
            subprocess.run(['docker', 'rm', cid], check=True, stdout=subprocess.DEVNULL)
    manifest['private-libatomic'] = {
        'source': 'ventuno-cpu-builder:local / Ubuntu libatomic1 14.2.0-4ubuntu2~24.04.1',
        'sha256': hashlib.sha256(atomic.read_bytes()).hexdigest(),
    }
    model_name = 'vosk-model-small-en-us-0.15'
    models = ROOT / 'models'
    models.mkdir(exist_ok=True)
    if not (models / model_name).exists():
        with tempfile.TemporaryDirectory(prefix='.vosk-extract-', dir=models) as directory:
            with zipfile.ZipFile(cache / (model_name + '.zip')) as archive:
                for name in archive.namelist():
                    if not name.startswith(model_name + '/') or '..' in Path(name).parts:
                        raise RuntimeError('Unexpected model archive member')
                archive.extractall(directory)
            (Path(directory) / model_name).rename(models / model_name)
    (library_dir / 'artifacts.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('Streaming runtime/model prepared. No microphone or cloud inference started.')


if __name__ == '__main__':
    main()
