"""python3 -m ssk [--data DATA] [--out dist]"""
import argparse
import sys
from pathlib import Path

from . import checks
from .build import build, write

ROOT = Path(__file__).resolve().parents[2]


def describe(entry):
    """One line on how far the 差分 files had drifted from a 全件 file."""
    line = (f"{entry['master']} {entry['file']}: {entry['records']:,} records, "
            f"{len(entry['missing']):,} missing from the 差分, {len(entry['extra']):,} no longer listed")
    fields = sorted(entry['fields'].items(), key=lambda f: -f[1])
    if fields:
        line += '; corrected ' + ', '.join(f'{name} {n:,}' for name, n in fields[:4])
        if len(fields) > 4:
            line += f' and {len(fields) - 4} more fields'
    return line


def main():
    p = argparse.ArgumentParser(prog='ssk', description='Build the nine release zips from DATA/.')
    p.add_argument('--data', type=Path, default=ROOT / 'DATA')
    p.add_argument('--out', type=Path, default=ROOT / 'dist')
    p.add_argument('--baseline', type=Path, default=ROOT / 'builder' / 'counts.json',
                   help='accepted record counts')
    p.add_argument('--accept-counts', action='store_true',
                   help='record the new counts, after checking that a large change is right')
    args = p.parse_args()
    drift = []
    result, problems = build(args.data, drift=drift)
    print('## 差分 compared with 全件')
    for entry in drift:
        print(describe(entry))
    print('\n## Notes')
    for problem in problems:
        print(problem)
    if args.accept_counts:
        checks.accept(result, args.baseline)
    found = checks.run(args.data, result, args.baseline)
    if found:
        print('\nNothing written:', *found[:20], sep='\n', file=sys.stderr)
        sys.exit(f'... and {len(found) - 20} more' if len(found) > 20 else 1)
    print('\n## Files (all checks passed)')
    for path, name, count in write(result, args.out):
        print(f'{path.name}  {name}  {count:,} records  {path.stat().st_size:,} bytes')


if __name__ == '__main__':
    main()
