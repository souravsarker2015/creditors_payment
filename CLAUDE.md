# Project rules

## Developer documentation is part of every change

`dev_doc/` holds the developer documentation, written in Bangla (code identifiers, URLs and file names stay in English).

Whenever a feature is added, changed or removed, update `dev_doc/` in the same piece of work:

1. Find the feature's file through [dev_doc/README.md](dev_doc/README.md).
2. Update its business rules, data model, URLs and caveats to match the code.
3. A new feature gets a new file (in the matching folder) and a line in `dev_doc/README.md`.
4. A removed feature's file is deleted, along with links to it.

A change is not finished until the docs match it.
