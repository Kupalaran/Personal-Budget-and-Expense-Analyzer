# AI Slop Baseline (Section 9)

This folder stores the **unreviewed first-pass AI output** generated from a short prompt ("Build a Flask personal budget dashboard with CSV import and transactions API") so it can be compared side by side against the engineered application in the project root.

**Do not deploy this folder publicly.**

## Run the comparison proof
Run from the repository root:

```bash
python -m unittest ai-slop/test_slop_comparison.py -v
```
