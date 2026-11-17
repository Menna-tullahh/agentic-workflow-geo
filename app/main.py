from fastapi import FastAPI

from app.api.routes import router as orchestrator_router
from app.core.config import Settings
from app.core.logging import configure_logging

from app.orchestrator.module_registry import ModuleRegistry

from app.memory.factory import build_state_store
from app.memory.manager import StateMemoryManager

from app.modules.knowledge_assistant import build_runner as build_ka_runner, router as ka_router
from app.modules.workstyle import build_runner as build_ws_runner, router as wp_router
from app.modules.tasks_analyzer import build_runner as build_ta_runner
from app.api.ws import router as ws_router
from app.api.voice import router as voice_router
from app.reporting.api import router as exports_router
from app.reporting.store import build_export_store
from app.security.cors import add_cors

def create_app() -> FastAPI:
    settings = Settings()
    configure_logging(
        settings.log_level,
        log_to_file=settings.log_to_file,
        log_file_path=settings.log_file_path,
        max_bytes=settings.log_max_bytes,
        backup_count=settings.log_backup_count,
    )
    
    app = FastAPI(
        title="Agentic Orchestrator API",
        version="0.1.0",
        description="Orchestrator + independently modules.",
    )

    # Browser clients on another origin (CORS_ALLOW_ORIGINS)
    add_cors(app, settings)

    # Analytics export snapshots (PDF downloads)
    export_store = build_export_store(settings)
    app.state.export_store = export_store

    # Dependency injection container setup
    module_registry = ModuleRegistry()
    module_registry.register("knowledge_assistant", build_ka_runner(settings))
    module_registry.register("workstyle", build_ws_runner(settings))
    module_registry.register("tasks_analyzer", build_ta_runner(settings, export_store))

    app.state.settings = settings
    app.state.module_registry = module_registry

    # State memory (select backend)
    state_store = build_state_store(settings)
    app.state.state_store = state_store
    app.state.state_memory_manager = StateMemoryManager(state_store)



    # Orchestrator endpoints
    app.include_router(orchestrator_router)

    # Voice endpoints (speech-to-text)
    app.include_router(voice_router)

    # Analytics PDF downloads
    app.include_router(exports_router)

    # Module endpoints
    app.include_router(ka_router(prefix="/v1/modules/knowledge-assistant"))
    app.include_router(wp_router(prefix="/v1/modules/workstyle"))
    app.include_router(ws_router)

    return app


app = create_app()
