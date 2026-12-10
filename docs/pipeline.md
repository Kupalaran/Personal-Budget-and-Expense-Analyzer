# Processing pipeline

Every CSV import (web upload, `POST /api/pipeline/runs` or `python -m pipeline.run`) goes through these stages in order. Each stage is a class in `pipeline/` that overrides `run()`; `pipeline/runner.py` runs them and logs records in, records out, errors and time per stage to the `pipeline_stage_logs` table and `logs/pipeline.log`.

```mermaid
flowchart LR
  A["1 Acquire<br/>CSV upload or file<br/>+ Frankfurter rates"] --> B["2 Validate<br/>types, required, ranges"]
  B -->|valid rows| C["3 Clean<br/>fill blanks, drop duplicates"]
  B -->|invalid rows| X["Rejected rows<br/>line + reason"]
  C -->|duplicates| X
  C --> D["4 Process<br/>convert to PHP,<br/>Income/Expense objects"]
  D --> E[("5 Store<br/>SQLite, one transaction")]
  E --> F["6 Report<br/>JSON in data/processed<br/>+ run log"]
  F --> G["7 Serve<br/>REST API /api/...<br/>dashboard charts"]
```

| Stage | Input | Output | What it does |
|---|---|---|---|
| 1. Acquire | CSV text (upload) or a file in data/raw/ | Raw rows with line numbers; exchange rates | Reads the file (UTF-8, header check) and fetches one Frankfurter rate per foreign currency. |
| 2. Validate | Raw rows | Clean dicts (float amount, ISO date, known category/currency) | Rejects wrong types, missing fields and out-of-range values; raises RowValidationError per bad row. |
| 3. Clean | Valid rows | Unique rows | Fills blank notes and drops rows already in the file or the database, using a set of fingerprints. |
| 4. Process | Unique rows | Income / Expense objects | Converts foreign amounts to pesos and computes income, expense and net with signed_amount(). |
| 5. Store | Transaction objects | Saved rows with ids | Inserts everything in one SQLite transaction; rolls back if any insert fails. |
| 6. Report | Saved rows | JSON report file + run log | Writes data/processed/import-*.json; the runner saves stage logs to pipeline_stage_logs. |
| 7. Serve | Database | JSON + charts | The REST API (/api/transactions, /api/summary, /api/pipeline/runs) and the dashboard charts. |

Run it: `python -m pipeline.run --user member01` (add `--file data/raw/malformed_transactions.csv` to see rejected rows, `--offline` to use fixed sample rates).
