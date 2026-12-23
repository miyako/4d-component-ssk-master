# builder

Builds the nine release zips (`data.1.zip` … `data.9.zip`) from `DATA/`. Python 3.12 or later, no packages to install, no 4D needed.

```bash
cd builder && python3 -m ssk
```

The zips go to `dist/`; use `--data` and `--out` for other folders.

```bash
cd builder && python3 -m unittest discover -s tests
```

The tests rebuild the data of release 0.1.64 from its git tag and require the `.data` files to be byte-identical to the released ones (記載事項等: to 0.1.62, because 0.1.64 shipped it empty).

## Differences from the 4D export

- `廃止年月日` is taken from the 差分 row that ends a record. The 4D import left it at `99999999`.
- 記載事項等 is filled again.
- `ID` numbers follow sorted file names. The 4D export used the order in which the runner listed the files, so `ID` could already change between releases.

## Behaviour kept from the 4D import

- 傷病名 `変更年月日` holds the value of `廃止年月日` (column 24 is read twice; 変更年月日 is column 23).
- Rows of the 記載事項等 workbook marked `*` (continuations) are skipped. `kisai.build(..., continuations=True)` includes them.
- 地方公費: in `17. 石川県.xlsx` and `27. 大阪府.xlsx` the values are one row lower than their labels from 年齢 onwards, so 点数単価 holds an age, and so on.

## Files

| File | Purpose |
|---|---|
| `ssk/rvlb.py` | 4D `VARIABLE TO BLOB` format, read and write |
| `ssk/masters.py` | CSV and Excel import, 差分 merge, 医薬品 joins |
| `ssk/columns.py` | CSV column of each field |
| `ssk/kisai.py`, `ssk/kisai_rules.py` | 記載事項等 name matching |
| `ssk/build.py` | the nine assets |
