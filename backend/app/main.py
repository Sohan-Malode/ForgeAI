from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from .core.config import load_settings
from .db.database import init_db
from .services.providers import OllamaProvider, ProviderError
from .api.agent import router as agent_router
from .api.conversations import router as conversations_router
from .api.projects import router as projects_router
from .api.files import router as files_router
from .api.runs import router as runs_router
from .api.settings import load_runtime, router as settings_router
from .core.hardening import Hardening
from .files.store import UploadStore
from .services.appsettings import Permissions
from .services.audit import AuditLog
from .services.runs import RunManager
from .api.tools import router as tools_router
from .projects.store import ProjectStore
from .api.workspace import router as workspace_router
from .api.workspace_changes import router as workspace_changes_router
from .api.workspace_executions import router as workspace_executions_router
from .toolkit.store import ToolStore

settings = load_settings()
provider = OllamaProvider(settings.ollama_url)

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db(settings.db_url)
    load_runtime(app)  # saved settings and permissions take effect from the first request
    yield
    app.state.runs.cancel_all()  # server shutting down: stop background runs cleanly

app = FastAPI(title="ForgeAI", version="0.1.0", lifespan=lifespan)
app.state.settings = settings
app.state.base_settings = settings   # defaults from the environment; saved overrides are applied on top
app.state.permissions = Permissions()
app.state.audit = AuditLog(settings.data_dir / "audit.jsonl")
app.state.provider = provider
app.state.tool_store = ToolStore(settings.data_dir / "tools")
app.state.runs = RunManager()
app.state.upload_store = UploadStore(settings.workspace_dir / "uploads", settings.data_dir / "uploads")
app.state.project_store = ProjectStore(settings.workspace_dir / "projects", settings.data_dir / "projects")
app.include_router(conversations_router)
app.include_router(agent_router)
app.include_router(workspace_router)
app.include_router(workspace_changes_router)
app.include_router(workspace_executions_router)
app.include_router(tools_router)
app.include_router(projects_router)
app.include_router(runs_router)
app.include_router(files_router)
app.include_router(settings_router)
app.add_middleware(CORSMiddleware, allow_origins=list(settings.allowed_origins),
                   allow_methods=["*"], allow_headers=["*"])
# Added last = outermost: every request is host-checked, origin-checked, size-limited and given security headers first.
app.add_middleware(Hardening, allowed_hosts={"localhost", "127.0.0.1", "::1"},
                   allowed_origins=set(settings.allowed_origins) | {f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}"})

@app.get("/api/health")
async def health():
    return {"api": "ok", "ollama": await provider.status(),
            "default_model": settings.default_model,
            "workspace": str(settings.workspace_dir)}

@app.get("/api/models")
async def models():
    try:
        return {"models": await provider.list_models()}
    except ProviderError as e:
        return {"models": [], "error": str(e)}

# The installed app is one process: the backend also serves the built UI (frontend/dist, made by Install ForgeAI.bat).
# Mounted last so every /api route above wins. Without a build (developer mode: npm run dev) nothing is mounted.
UI_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if (UI_DIR / "index.html").is_file():
    app.mount("/", StaticFiles(directory=UI_DIR, html=True), name="ui")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)
