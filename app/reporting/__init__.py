"""Module-agnostic analytics reporting: the conversation's analytics history, export snapshots, and the PDF renderer.

An analytics module appends `HistoryEntry`s (built from its own results as report blocks) and handles the export
request in its own graph with `create_export`; `api.router` serves the download."""
