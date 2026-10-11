# P14: Analytics history + PDF export

**Phase B.** Depends on P09.
**Status:** ✅ done (U4 open: check a real PDF from the Docker image)

## Goal

After a few analytics questions, the user can say "export this as pdf" (or «صدّر التقرير PDF»). They get one PDF with
the **last N (default 10) successful analytics answers** of the conversation, in order, delivered as a download link.

## Design (hybrid)

The generic pieces live in `app/reporting/` so that another analytics module can reuse them. The export *node* lives
in the tasks_analyzer graph.

```
Q1..Qn ─▶ tasks_analyzer answer node ─▶ ResultSets → report blocks → state_memory["analytics_history"] (≤ N)
"export pdf" ─▶ router → tasks_analyzer START ─[is_export_request]─▶ export node ─▶ ExportStore snapshot
GET /v1/exports/{id} (JWT, owner check) ─▶ Jinja2 HTML ─▶ WeasyPrint ─▶ application/pdf
```

The export makes **no LLM call and no Task Management call**. Every number in the PDF comes from the stored results.

## Files

| File | What |
|---|---|
| `app/reporting/blocks.py` | the generic block vocabulary: `kpis`, `table`, `bars`, `text`, `notes` |
| `app/reporting/history.py` | `HistoryEntry`, `append_entry` (pure, bounded), `load_entries` (skips invalid) |
| `app/reporting/store.py` | `ExportRecord`, `InMemoryExportStore`, `ElasticsearchExportStore`, `build_export_store` |
| `app/reporting/exporter.py` | `create_export`, `parse_scope` ("last 3" / «آخر ٣»), `ExportInfo` |
| `app/reporting/render/` | `html.py` (view model + Jinja2), `pdf.py` (lazy WeasyPrint), `templates/report.html.j2`, `report.css` |
| `app/reporting/api.py` | `GET /v1/exports/{export_id}[?format=html]` |
| `app/modules/tasks_analyzer/reporting.py` | `ResultSet` → blocks; `history_entry` |
| `app/modules/tasks_analyzer/understanding/export_intent.py` | `is_export_request` (deterministic EN/AR) |
| `graph.py` | `EXPORT` node; `START` branches on `is_export_request`; `answer` adds to the history; `envelope.data.export` |
| `service.py` | `state_memory` in `OUTPUT_KEYS`; `build_runner(settings, export_store)` |
| `routing.py` | router prompt mentions export; `ANALYTICS_HISTORY: n` hint when the history is not empty |

## Rules

1. **What is remembered:** only `kind == "analytics"` answers. Clarifications, limitations, errors and exports are not.
   Each entry holds the question, the answer text and the results as display-ready blocks. Table rows are capped at
   `ANALYTICS_HISTORY_MAX_ROWS`, and the total is kept so the PDF can say "Showing 50 of 312". Ids never reach the
   report (D-21).
2. **Bound:** the last `ANALYTICS_HISTORY_LIMIT` entries are kept (0 turns the history off). `state_memory` has no
   reducer, so the graph returns the whole memory with the history updated and every other key untouched. A failure
   while building the entry is logged and the answer is returned without it.
3. **Export request:** "pdf" in any spelling is enough. Otherwise an export verb plus a word pointing back at the
   conversation is required. Arabic words are matched whole, so «مصدر» is not «صدر». An export never reaches the
   understanding LLM.
4. **Scope:** "last k" / «آخر k» exports the last k entries. Otherwise all retained entries are exported.
5. **Replies:**
   - `kind="export"`, `ta.export.ready{n}`, with `data.export = {export_id, download_url, filename, questions, expires_at}`.
   - With no history: `limitation` `ta.export.empty`.
   - With no store wired: `limitation` `ta.export.unavailable`.
6. **Download:**
   - Uses `require_jwt`. A claim that is present (employer, user) must match the export's owner, otherwise the
     response is 403. With auth off, the unguessable 128-bit id is the key.
   - Unknown, malformed or expired ids return 404. If WeasyPrint is not available the response is 503.
   - `?format=html` returns the HTML preview.
   - PDFs longer than `EXPORT_MAX_PDF_PAGES` are cut (logged).
7. **Layout:**
   - A cover with the title, generated time and number of questions, followed by a table of contents with page numbers.
   - One section per question: the question, asked time and data-as-of time, the answer text, then the blocks.
   - Times use the export's timezone. Each section keeps its own language direction (`dir="rtl"` for Arabic); the
     report chrome uses the language of the export request.
8. **Storage:** the store keeps the snapshot, not the PDF. Rendering happens on download, so every replica can serve
   it and template fixes apply to existing exports. In Elasticsearch, the snapshot is an unindexed JSON string. Delete
   expired docs with ILM or delete-by-query on `expires_at`.

## Deployment

- `pyproject.toml`: `jinja2`, `weasyprint`.
- `Dockerfile`: `libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libffi8 fonts-noto-core`.
- Windows dev: WeasyPrint needs the GTK3/Pango runtime (MSYS2 `mingw-w64-x86_64-pango`). Without it the app still
  starts: the PDF endpoint returns 503, `?format=html` works, and the tests skip the PDF-bytes check.

## Tests

- `tests/reporting/`: history, exporter, HTML rendering, and the API (owner, 403, 404, expiry, PDF or 503).
- `tests/tasks_analyzer/test_report_blocks.py`: metric, breakdown, list, detail, yes/no and multi-section, on real e2e results.
- `tests/tasks_analyzer/test_export_intent.py`: EN/AR positives and negatives.
- `tests/tasks_analyzer/test_export_e2e.py`:
  - multi-turn history and export with no LLM or HTTP calls
  - last-k and Arabic
  - bound
  - empty and unavailable
  - memory kept
  - a history failure never costs the answer
  - the orchestrator over two turns (router hint)

## U4 recipe

1. `docker compose up --build`.
2. POST `/v1/orchestrate` 3–4 times on the same `conversation_id` (EN + one AR question).
3. Send "export this as pdf".
4. GET the `download_url` with the same Authorization header.
5. Open the PDF and check: the questions are in order, the tables match the earlier `result.data.results`, the Arabic
   is right-to-left with connected letters, and the page numbers and table of contents are there.
