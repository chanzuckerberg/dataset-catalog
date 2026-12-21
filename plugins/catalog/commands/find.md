---
description: Find data in the Scientific Dataset Catalog — browse what exists for a topic, look up a record by UUID, name or storage path, or (--report) walk a whole filtered slice into a report.
argument-hint: [--report] [question | uuid | s3://path]
---
Run the `catalog-find` skill on `$ARGUMENTS`; a leading `--report` selects report mode (§9 of the
skill). If `$ARGUMENTS` is empty, ask one question: what data are they looking for, or which
reference (UUID, name, path) do they have.
