"""python3 -m ssk [--data DATA] [--out dist]"""
import argparse
from pathlib import Path

from .build import build, write

ROOT = Path(__file__).resolve().parents[2]


def main():
    p = argparse.ArgumentParser(prog='ssk', description='Build the nine release zips from DATA/.')
    p.add_argument('--data', type=Path, default=ROOT / 'DATA')
    p.add_argument('--out', type=Path, default=ROOT / 'dist')
    args = p.parse_args()
    result, problems = build(args.data)
    for problem in problems:
        print('記載事項等', problem)
    for path, name, count in write(result, args.out):
        print(f'{path.name}  {name}  {count:,} records  {path.stat().st_size:,} bytes')


if __name__ == '__main__':
    main()
