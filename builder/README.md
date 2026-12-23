# builder

Builds the nine release zips (`data.1.zip` … `data.9.zip`) from `DATA/`. Python 3.12 or later, no packages to install, no 4D needed.

```bash
cd builder && python3 -m ssk
```

The zips go to `dist/`; use `--data` and `--out` for other folders.

Nothing is written unless all of these pass; otherwise the build lists the problems and exits with an error:

- **Official files**: active records equal the newest 全件 files, field by field.
- **Layout**: the files of the newest series have the expected columns, codes and Excel headers, and no data in a column that is not imported.
- **Links**: 単位, 注加算診療行為コード and 移行先コード point to existing records. 記載事項等 links every code to exactly the comments in the official コメント関連テーブル.
- **Counts**: no master loses records, and none changes by more than 10% from `counts.json`. After a revision, check the new numbers and run with `--accept-counts`.
- **Zips**: each one is read back and compared before all nine are moved to `dist/`.

It also reports what the 差分 files had missed before each 全件 file.

To test the zips in 4D, through the component in a host project (`acceptance/`):

```bash
cd builder && python3 -m ssk.acceptance --tool4d /path/to/tool4d.app/Contents/MacOS/tool4d
```

This compares `get()`, `query()` and record counts with the zips. It uses a temporary home folder, so downloaded masters in your own are neither used nor changed.

```bash
cd builder && python3 -m unittest discover -s tests
```

The tests check three things:

- **The port is exact.** With `legacy=True` the builder repeats the 4D import. The data of release 0.1.64, rebuilt from its git tag, must be byte-identical to the released `.data` files (記載事項等: to 0.1.62, because 0.1.64 shipped it empty).
- **The checks work.** They must pass on the current data and catch damaged data.

- **The watcher works**, on a small copy of the official pages.

## Updates and releases

1. **Watch** (`.github/workflows/watch.yml`, daily at 18:30 in Japan) compares the official pages with `DATA/manifest.json`, saves new and replaced files in `DATA/r08/` and opens a pull request. It lists the files, the records added, changed and ended, and any failed check. While it is open, later files are added to it, and commits made in it by hand are kept.
2. **Check** builds the zips of a pull request and tests them in 4D. The zips are attached to its run.
3. Merging starts **Export**, which builds and tests again, raises the version and publishes the release. If a check fails, nothing is released and the version stays.

**Publish** does the same and adds the signed component. Start it by hand.

Things to know:

- "Allow GitHub Actions to create and approve pull requests" must be on (repository Settings → Actions → General). While it is off, the watcher opens an issue with a link instead.
- If a page changes its layout, or a new fiscal year or series starts, the watcher opens an issue. A new series needs new addresses in `ssk/watch.py` and a new folder.
- A pull request closed without merging comes back the next day. To ignore a file for good, add `"skipped": "reason"` to its entry in `DATA/manifest.json` on `main`.
- 地方公費 comes from PDF tables. A table that cannot be read with certainty is left as it was, and the watcher opens an issue.

To look for new files on your own computer (`--check` only lists them):

```bash
cd builder && python3 -m ssk.watch --check
```

## Download page

`site/` is an [Astro](https://astro.build) page for people who do not use GitHub: https://miyako.github.io/4d-component-ssk-master/. **Site** (`.github/workflows/site.yml`) prepares it every three hours and after each merge:

1. It looks for new official files, like Watch, but commits nothing.
2. It builds the zips with all checks. If the data is the same as online, it stops here.
3. It tests the zips in 4D and publishes them in one file with the page.

- If a step fails, the page keeps the previous files. A large jump in the counts fails until the new counts are merged.
- New data appears on the page before anyone has reviewed it. Releases still wait for the merge.
- "Check for updates" reads GitHub's public API. The page holds no token, so it cannot start the workflow.
- GitHub stops scheduled workflows after 60 days without activity in the repository. Turn them on again under Actions.

To see the page on your own computer:

```bash
cd builder && python3 -m ssk && python3 -m ssk.web && cd ../site && npm ci && npm run dev
```

## Source files

| Folder | Contents |
|---|---|
| `DATA/` | files up to September 2025 |
| `DATA/r06/` | the rest of the 令和6年 series, merged by date with `DATA/` |
| `DATA/r08/` | the 令和8年 series, applied afterwards; the watcher adds files here |
| `DATA/地方公費/` | one workbook per prefecture, written by the watcher |

The series are kept apart because they overlap: both have an `s_20260501.csv`. 労災 files have no date in their official names, so they are saved as `rezept-master-NN-<更新日>.csv`. For 一般名 and 薬価 only the newest series is read; replace the old file when adding a new one.

- **差分 (`.csv`)**: a blank cell means "unchanged".
- **全件 (`.zip`)**: every cell counts, and records it no longer lists have ended. Their 廃止年月日 comes from the 経過措置 date. If there is none it stays `99999999`, and the build reports how many.

`y_20261203.csv` has 32 rows, although its page says 163. The other 131 come from `y_ALL20261214.zip`.

## Differences from the 4D export

- 廃止年月日 is set on ended records. The 4D import left it at `99999999`.
- Records that a 全件 file drops are kept and marked 変更区分 9, including 傷病名 and 修飾語.
- 診療行為 has the six items added in 令和8年 (物価対応料区分 to 外科医療確保特別加算).
- 傷病名 変更年月日 is read from its own column. The 4D import read 廃止年月日 twice.
- 記載事項等 is filled again, from other sources (see below).
- `ID` numbers follow the file order used here, so they differ from earlier releases.

## 記載事項等

| Source in `DATA/r08/` | Used for |
|---|---|
| `ck_ALL_*.zip`, コメント関連テーブル | which 診療行為 or 特定器材 takes which コメント |
| `beppyo1-*.xlsx`, 別表Ⅰ (医科) | instructions for 診療行為 |
| `beppyo4-*.xlsx`, 別表Ⅳ | instructions for 特定器材 |
| `beppyo2-*.xlsx`, 別表Ⅱ | comments and instructions for 医薬品 |

The table and the workbooks share the same 項番, so 診療行為 and 特定器材 are not matched by name. The workbooks are saved under their official number, e.g. `001732129.xlsx`.

- Each 枝番 of the table is one element of `steps`. `条件` has one object for each step: 枝番, 条件区分, 非算定理由コメント, 入外区分, 算定回数 and 変更年月日 (when it starts to apply, which can be in the future).
- `別表` is new: `Ⅰ`, `Ⅱ` or `Ⅳ`. 項番 starts again in each 別表, and the two together can still have several items.
- 医薬品 are not in the table. 別表Ⅱ names products, and a name must equal the 品名 of the price list or the name in the master. A name that is not found is reported.
- 別表Ⅱ items come last. `診療行為コード` holds their 医薬品 codes, and `効能・効果` says when an instruction is limited to some indications. The workbook does not say which comments are alternatives, so each instruction has one step with all of them, and `条件` is blank.
- An item appears more than once when its 診療行為 do not all take the same comments.
- What the workbook marks 紙レセのみ記載 is left out, such as 算定日. Electronic claims do not need it.
- 199999999 (診療行為 not specified), 819999999 (選定療養) and 811999999 (一部保険外療養) are codes from the table, not records in a master.

`DATA/記載事項等/` and `ssk/kisai.py` match by name, as the 4D export did. Only the test against release 0.1.62 uses them.

## 地方公費

The workbooks are made from the 保険番号マスタ tables that the [ORCA project](https://www.orca.med.or.jp/receipt/users/chihoukouhi/index.html) publishes as PDF. `ssk/orca.py` reads them by position with `pdftotext` (`brew install poppler`). Building does not need it.

- A workbook is overwritten when its table changes, so do not edit it by hand.
- When a page has a table up to a date and one from the next day, the one valid today is used. The next run after that date takes the new one.
- The schemes for every prefecture (84x) follow at the end of each workbook.
- 福島県 has a second table (福島市 and others), which differs in 保険番号 245; the table for the other cities is used. 福岡県 has one for 北九州市 and others, which differs in レセプト請求 of 141 and 241; the table for 福岡市 and others is used.
- Footnote marks (※, ▲) are dropped. `DATA/manifest.json` keeps the date of each table and notes such as an empty cell, which counts as 0.
- 食事療養費 is in the workbooks but not in the zip, as in the 4D export.
- ORCA lists some 保険番号 twice, in 長野県, 岡山県 and 山口県. Both are kept.

## Known gaps


- 記載事項等: 別表Ⅲ (検査値), 歯科, 調剤 and 訪問看護 are not imported.

## Files

| File | Purpose |
|---|---|
| `ssk/rvlb.py` | 4D `VARIABLE TO BLOB` format, read and write |
| `ssk/masters.py` | CSV and Excel import, 差分 merge, 医薬品 joins |
| `ssk/columns.py` | CSV column of each field |
| `ssk/comment_links.py` | 記載事項等 |
| `ssk/orca.py` | 地方公費 tables, PDF to workbook |
| `ssk/web.py` | one zip and its description for the download page |
| `ssk/kisai.py`, `ssk/kisai_rules.py` | 記載事項等 as in release 0.1.62 |
| `ssk/reconcile.py` | comparison with the official 全件 files |
| `ssk/checks.py` | all other checks |
| `ssk/acceptance.py`, `acceptance/` | test in 4D |
| `ssk/watch.py`, `watch.sh` | find new files, open the pull request |
| `ssk/report.py` | text of the pull request |
| `ssk/build.py` | the nine assets |
