---
title: Google Sheets and Excel task trackers
type: overview
summary: How a project's task sheet (Google Sheet or an Excel file in Drive) is linked, mapped once by AI, then read row by row without AI.
tags: sources, google, sheets
status: current
updated: 2026-12-26
---

# Google Sheets and Excel task trackers

Code: `watson/sources/gsheet.py`.

## Linking

A project's task sheet (e.g. a client tracker) is linked like a repo: project
page → Repos & sheets, paste the sheet URL (`api_link_repo` sends sheet URLs to
`gsheet.link`).

- Source kind `gsheet`, locator `docs.google.com/spreadsheets/d/<id>`.
- Read with the first connected Google account that can open it
  (`config.account`), via Drive: the file `version` is the cheap check, and the
  first tab is exported as CSV. The Sheets API isn't enabled in the Cloud
  project and isn't needed.
- An Excel file stored in Drive (.xlsx, same link shape) works too: downloaded
  and read with the standard library (`gsheet.xlsx_rows`), from `config.tab`
  (set at link time: the named tab, else the tab the workbook opens on).
  Date-formatted cells become YYYY-MM-DD.
- Title and note rows above the table are skipped (`_header_at`).

## Mapping

The AI maps columns once per header (`config.columns`: title, details, id,
status, assignee, priority, end_date, due) and every status value (re-asked
for new values); rows are then parsed without AI.

- Due dates come from the sheet's due columns (`config.columns.due`; the first
  filled one wins, e.g. agreed before proposed). End dates are never due dates.
- A lettered row ID (`SF512A`, `SF247-A`) whose base ID is also a row becomes
  that row's subtask when created (`SourceItem.parent_ref`; a person's later
  change stands).

## Rows and tasks

- Every row is a task (ref `row <id>` or `row <title fingerprint>`, title
  prefixed with the row ID).
- Finished rows come in Done with the row's end date (`SourceItem.done_date` /
  `update_task(completed_on=)`), so auto-archive files the history.
- Reconcile: done items are matched exactly only (no AI); open ones go to the
  AI in batches of 60 against the project's other open tasks (cross-source dedup).
- Rows gone from the sheet → `removed_from_source` review.

Unlinking works as for repos ([git.md](git.md#unlinking)).
