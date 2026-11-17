# Agentic Orchestrator (LangGraph + FastAPI + OpenAI)

## Run
```bash
export OPENAI_API_KEY="your_key"
export OPENAI_MODEL="gpt-4o-mini"   # or any model you have access to
uvicorn app.main:app --host 0.0.0.0 --port 8008 --reload
```

## Analytics PDF export
After a few task-analytics questions, "export this as pdf" returns a `download_url` (`GET /v1/exports/{id}`, same
Authorization header). PDFs are rendered with WeasyPrint, which needs Pango (already in the Docker image). On Windows,
install the GTK3/Pango runtime (MSYS2 `mingw-w64-x86_64-pango`) and set the environment variable
`WEASYPRINT_DLL_DIRECTORIES=C:\msys64\mingw64\bin` (an OS variable: `.env` doesn't reach WeasyPrint). Without it, the endpoint answers 503, and
`?format=html` still shows the report. Details: `docs/tasks_analyzer/parts/P14_export_pdf.md`.
