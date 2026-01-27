# Agentic Orchestrator (LangGraph + FastAPI + OpenAI)

## Run
```bash
export OPENAI_API_KEY="your_key"
export OPENAI_MODEL="gpt-4o-mini"   # or any model you have access to
uvicorn app.main:app --host 0.0.0.0 --port 8008 --reload
