"""python3 -m ssk.web [--zips dist] [--out site/public/data] [--live URL]

Put the nine zips in one file for the download page, with a status.json that describes it.
"""
import argparse
import hashlib
import json
import os
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import rvlb
from .build import ASSETS

ROOT = Path(__file__).resolve().parents[2]


def live_status(url):
    """The status.json that is online now, or {} if there is none yet."""
    request = urllib.request.Request(url, headers={'Cache-Control': 'no-cache', 'User-Agent': 'ssk-web'})
    try:
        with urllib.request.urlopen(request, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def pack(zips, out, live, now=None):
    """Write the bundle and status.json; return the status."""
    now = now or datetime.now(timezone.utc)
    digest, files = hashlib.sha256(), []
    for number, name in ASSETS.items():
        path = zips / f'data.{number}.zip'
        with zipfile.ZipFile(path) as z:
            blob = z.read(name + '.data')
        # Of the contents, because another version of the compressor writes other bytes.
        digest.update(hashlib.sha256(blob).digest())
        files.append({'file': path.name, 'name': name, 'records': len(rvlb.loads(blob)[name]),
                      'size': path.stat().st_size})
    version = digest.hexdigest()[:12]
    # A new page with the same data keeps the date of the data.
    updated = live['updated'] if live.get('version') == version else f'{now:%Y-%m-%dT%H:%M:%SZ}'
    day = datetime.fromisoformat(updated).astimezone(timezone(timedelta(hours=9)))
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob('ssk-master-*.zip'):
        old.unlink()
    bundle = out / f'ssk-master-{day:%Y%m%d}-{version[:6]}.zip'
    with zipfile.ZipFile(bundle, 'w') as z:  # already compressed
        for f in files:
            z.write(zips / f['file'], f['file'])
    status = {'version': version, 'updated': updated, 'files': files,
              'bundle': {'file': bundle.name, 'size': bundle.stat().st_size,
                         'sha256': hashlib.sha256(bundle.read_bytes()).hexdigest()}}
    (out / 'status.json').write_text(json.dumps(status, ensure_ascii=False, indent=1) + '\n', 'utf-8')
    return status


def main():
    p = argparse.ArgumentParser(prog='ssk.web', description=__doc__.split('\n\n')[1])
    p.add_argument('--zips', type=Path, default=ROOT / 'dist')
    p.add_argument('--out', type=Path, default=ROOT / 'site' / 'public' / 'data')
    p.add_argument('--live', help='address of the status.json that is online')
    args = p.parse_args()
    live = live_status(args.live) if args.live else {}
    status = pack(args.zips, args.out, live)
    changed = status['version'] != live.get('version')
    print(f"{status['bundle']['file']}: {'new data' if changed else 'same data as online'}")
    if path := os.environ.get('GITHUB_OUTPUT'):
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f'changed={str(changed).lower()}\n')


if __name__ == '__main__':
    main()
