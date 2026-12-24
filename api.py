from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from uuid import UUID
import logging
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

# Updated imports to use absolute paths for better reliability in production
from src.auth import get_current_user_id
from src.services.ai_roadmap_assistant import ai_roadmap_assistant
from src.services.services import services
from src.services.rag import index_roadmap_tasks_safely

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "https://momentum-ai-frontend.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ss = services()

# --- Pydantic Models ---
# The user is identified by the bearer token, never by the request body.
# A user_id still sent by an older frontend is ignored.
class GenerateRoadmapRequest(BaseModel):
    goal: str
    duration_weeks: int
    daily_hours: int
    level: str

class UpdateTaskRequest(BaseModel):
    task_id: UUID
    completed: bool

class AssistantRequest(BaseModel):
    roadmap_id: int
    input_data: str = Field(min_length=3, max_length=2000)
    # Optional. Without them the assistant focuses on the user's current day.
    week_number: int | None = Field(default=None, ge=1)
    day_number: int | None = Field(default=None, ge=1)

# --- Helpers ---

def require_roadmap(roadmap_id: int, user_id: str) -> dict:
    """Returns the roadmap if this user owns it, otherwise 404.
    404 rather than 403, so the API does not reveal which ids exist."""
    roadmap = ss.get_roadmap(user_id, roadmap_id)
    if not roadmap:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Roadmap not found")
    return roadmap

# --- Endpoints ---

@app.post('/generate_roadmap')
def generate_roadmap(req: GenerateRoadmapRequest, background_tasks: BackgroundTasks,
                     user_id: str = Depends(get_current_user_id)):
    roadmap = ss.generate_and_persist_roadmap(
        user_id=user_id,
        input_data=req.model_dump(),
    )
    # Embed the new tasks after the response is sent, so generation stays fast.
    background_tasks.add_task(index_roadmap_tasks_safely, user_id, roadmap["roadmap_id"])
    return roadmap

@app.get('/roadmaps')
def list_roadmaps(user_id: str = Depends(get_current_user_id)):
    return ss.list_roadmaps(user_id)

@app.delete("/roadmap/{roadmap_id}")
def delete_roadmap(roadmap_id: int, user_id: str = Depends(get_current_user_id)):
    require_roadmap(roadmap_id, user_id)
    ss.delete_roadmap(roadmap_id, user_id)
    return {"success": True}

@app.get("/roadmap/{roadmap_id}/weeks")
def roadmap_weeks(roadmap_id: int, user_id: str = Depends(get_current_user_id)):
    require_roadmap(roadmap_id, user_id)
    return ss.get_roadmap_weeks(roadmap_id)

@app.get("/roadmap/{roadmap_id}/week/{week_number}")
def roadmap_week_detail(roadmap_id: int, week_number: int, user_id: str = Depends(get_current_user_id)):
    require_roadmap(roadmap_id, user_id)
    tasks = ss.get_roadmap_tasks_by_week(roadmap_id, week_number)
    if not tasks:
        return {"week_number": week_number, "progress": 0, "days": {}}

    days = {}
    completed = 0
    for t in tasks:
        days.setdefault(t["day_number"], []).append(t)
        if t["completed"]:
            completed += 1

    return {
        "week_number": week_number,
        "progress": round((completed / len(tasks)) * 100),
        "days": days,
    }

@app.get('/roadmap/{roadmap_id}')
def get_roadmap(roadmap_id: int, user_id: str = Depends(get_current_user_id)):
    require_roadmap(roadmap_id, user_id)
    tasks = ss.get_roadmap_tasks(roadmap_id)
    return {'tasks': tasks}

@app.post('/task/update')
def update_task_status(req: UpdateTaskRequest, user_id: str = Depends(get_current_user_id)):
    task_id = str(req.task_id)
    task = ss.get_roadmap_task(task_id)
    if not task:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    # The task belongs to a roadmap; the roadmap must belong to this user.
    if not ss.get_roadmap(user_id, task["roadmap_id"]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    ss.update_roadmap_task_status(task_id, req.completed)
    return {"success": True}

@app.post('/ask-assistant')
def ask_assistant(req: AssistantRequest, user_id: str = Depends(get_current_user_id)):
    require_roadmap(req.roadmap_id, user_id)
    try:
        # {response, sources, focus, retrieval}
        return ai_roadmap_assistant(
            user_id,
            req.roadmap_id,
            req.input_data,
            req.week_number,
            req.day_number
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Roadmap not found")
    except Exception:
        log.exception("Assistant failed for roadmap %s", req.roadmap_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The assistant is unavailable right now")

@app.get("/health")
def health():
    return {"status": "ok"}
