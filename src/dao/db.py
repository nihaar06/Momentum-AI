import os
from supabase import Client,create_client
from dotenv import load_dotenv
import pandas as pd
from datetime import datetime,timedelta,timezone
import json
import threading
import sys
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from config import SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY

load_dotenv()

# Use environment variables if available, otherwise use config file.
# Keep compatibility with the older secret name used in CI: SUPABASE_KEY.
url = os.getenv('SUPABASE_URL') or SUPABASE_URL
key = (
    os.getenv('SUPABASE_SERVICE_ROLE_KEY')
    or os.getenv('SUPABASE_KEY')
    or SUPABASE_SERVICE_ROLE_KEY
)

if url == 'your_supabase_url_here' or key in {'your_supabase_anon_key_here', 'your_supabase_service_role_key_here'}:
    print("⚠️  WARNING: Please configure your Supabase credentials in config.py or set environment variables")
    print("   SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY")

# One client per thread. FastAPI runs sync endpoints in a thread pool, and the
# Supabase client's HTTP/2 connection is not thread-safe: shared between
# threads, simultaneous requests fail with "httpx.ReadError: [Errno 11]".
_local = threading.local()


def _client() -> Client:
    client = getattr(_local, "client", None)
    if client is None:
        client = _local.client = create_client(url, key)
    return client


class _ThreadLocalClient:
    """Looks like a supabase Client; forwards to this thread's own client."""
    def __getattr__(self, name):
        return getattr(_client(), name)


sb: Client = _ThreadLocalClient()  # type: ignore[assignment]


class ops:
    ###GOALS###
    def add_goal(self,description,metric,target,deadline=None,roadmap_id=None):
        try:
            payload={'description':description,'metric':metric,'target_value':target,'deadline':deadline,'roadmap_id':roadmap_id}
            resp=sb.table('goals').insert(payload).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"An error occured! {e}")

    def update_goal(self, goal_id, description, metric, target_value,deadline=None,current_value=None):
        """Updates an existing goal's details."""
        try:
            payload = {
                'description': description,
                'metric': metric,
                'target_value': target_value,
                'deadline':deadline,
                'current_value':current_value
            }
            res = sb.table('goals').update(payload).eq('goal_id', goal_id).execute()
            return res.data
        except Exception as e:
            raise ValueError(f"Error! Could not update goal: {e}")

    def delete_goal(self, goal_id):
        """Deletes a goal by its ID."""
        try:
            res = sb.table('goals').delete().eq('goal_id', goal_id).execute()
            return res.data
        except Exception as e:
            raise ValueError(f"Error! Could not delete goal: {e}")
    
    def list_goals(self):
        try:
            res=sb.table('goals').select('*').execute()
            return res.data if res.data else None
        except Exception as e:
            raise ValueError(f"Error! Could not retrieve the data:{e}")
        
    def get_goal(self,goal_id):
        try:
            resp=sb.table('goals').select('*').eq('goal_id',goal_id).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error Occured! Could not retrieve the goal:{e}")
    
    def update_progress(self,goal_id,value):
        try:
            resp=sb.table('goals').select('*').eq('goal_id',goal_id).execute()
            if resp.data:
                n=resp.data[0]['current_value']+value
                res=sb.table('goals').update({'current_value':n}).eq('goal_id',goal_id).execute()
                return res.data if res.data else None
        except Exception as e:
            raise ValueError(f"Error! Could not update progress:{e}")
        
    def show_progress(self,goal_id):
        try:
            resp=sb.table('goals').select('*').eq('goal_id',goal_id).execute()
            if resp.data:
                if resp.data[0]['target_value']==0:
                    return 0.0
                progress=resp.data[0]['current_value']/resp.data[0]['target_value']
                return progress
        except Exception as e:
            raise ValueError(f"Error! Unable to show progress:{e}")
    
    ###TASKS###
    def add_task(self,goal_id,description,priority):
        try:
            payload={'goal_id':goal_id,'description':description,'is_prioritized':priority}
            resp=sb.table('tasks').insert(payload).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f'Error Occured! Could not add the task:{e}')
        
    def get_task(self,task_id):
        try:
            resp=sb.table('tasks').select('*').eq('task_id',task_id).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error Occured! Could not retrieve the task:{e}")
    
    def list_tasks(self):
        try:
            resp=sb.table("tasks").select("*").execute()
            return resp.data if resp.data else None
        except Exception as e:
            raise ValueError(f"Error Occured! Could not retrieve the tasks table:{e}")      

    def update_task(self, task_id, description, goal_id):
        """Updates an existing task's details."""
        try:
            payload = {'description': description, 'goal_id': goal_id}
            res = sb.table('tasks').update(payload).eq('task_id', task_id).execute()
            return res.data
        except Exception as e:
            raise ValueError(f"Error! Could not update task: {e}")

    def delete_task(self, task_id):
        """Deletes a task by its ID."""
        try:
            res = sb.table('tasks').delete().eq('task_id', task_id).execute()
            return res.data
        except Exception as e:
            raise ValueError(f"Error! Could not delete task: {e}")
    def update_task_status(self,task_id,status):
        try:
            res=sb.table('tasks').update({'status':status}).eq('task_id',task_id).execute()
            return res.data if res.data else None
        except Exception as e:
            raise ValueError(f'Error! Could not update:{e}')
    
    def get_task_status(self,task_id):
        try:
            resp=sb.table('tasks').select('*').eq('task_id',task_id).execute()
            if resp.data:
                return resp.data[0]['status']
        except Exception as e:
            raise ValueError(f"Database error:{e}")
        
    def set_task_prioritized(self,task_id,val):
        try:
            resp=sb.table("tasks").update({'is_prioritized':val}).eq('task_id',task_id).execute()
            return resp.data if resp.data else None
        except Exception as e:
            raise ValueError(f"Error! Could not prioritize the task:{e}")
        
    def get_prioritized_tasks(self):
        try:
            resp=sb.table('tasks').select('*').eq('is_prioritized',True).execute()
            return resp.data if resp.data else None
        except Exception as e:
            raise ValueError(f"Error! Could not retrieve prioritized Tasks:{e}")
        
    ###ROADMAPS###
    def add_roadmap(self,user_id,description,level,daily_hours,duration_weeks):
        payload={
            'user_id':user_id,
            'description':description,
            'level':level,
            'daily_hours':daily_hours,
            'duration_weeks':duration_weeks
        }
        resp=sb.table('roadmaps').insert(payload).execute()
        return resp.data[0] if resp.data else None
    
    def list_roadmaps(self, user_id):
        try:
            resp = sb.table("roadmaps").select("*").eq("user_id", user_id).execute()
            return resp.data if resp.data else []
        except Exception as e:
            raise ValueError(f"Error! Could not retrieve data:{e}")

    def get_active_roadmap(self, user_id):
        """
        Returns the single active roadmap for a user (or None).
        """
        try:
            resp = (
                sb.table("roadmaps")
                .select("*")
                .eq("is_active", True)
                .eq("user_id", user_id)
                .execute()
            )
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Could not retrieve active roadmap:{e}")
    
    def mark_roadmap_inactive(self, user_id, roadmap_id):
        try:
            resp = (
                sb.table("roadmaps")
                .update({"is_active": False})
                .eq("roadmap_id", roadmap_id)
                .eq("user_id", user_id)
                .execute()
            )
            return resp.data if resp.data else None
        except Exception as e:
            raise ValueError(f"Could not mark roadmap inactive:{e}")
        
    def delete_roadmap(self, roadmap_id: int, user_id: str):
        try:
            # Ensure user owns the roadmap
            resp = (
                sb
                .table("roadmaps")
                .delete()
                .eq("roadmap_id", roadmap_id)
                .eq("user_id", user_id)
                .execute()
            )

            if not resp.data:
                raise ValueError("Roadmap not found or unauthorized")

        except Exception as e:
            raise ValueError(f"Failed to delete roadmap: {e}")


        
    def get_roadmap(self, user_id, roadmap_id):
        try:
            resp = (
                sb.table("roadmaps")
                .select("*")
                .eq("roadmap_id", roadmap_id)
                .eq("user_id", user_id)
                .execute()
            )
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Could not retrieve roadmap:{e}")

    def get_goals_for_roadmap(self, roadmap_id):
        try:
            resp = sb.table("goals").select("*").eq("roadmap_id", roadmap_id).execute()
            return resp.data if resp.data else None
        except Exception as e:
            raise ValueError(
                f"Could not retrieve goals for the given roadmap_id:{e}"
            )

    def get_tasks_for_roadmap(self, roadmap_id):
        """
        Returns all tasks that belong to goals under the given roadmap.
        Implemented without joins for better client compatibility.
        """
        try:
            goals_resp = (
                sb.table("goals")
                .select("goal_id")
                .eq("roadmap_id", roadmap_id)
                .execute()
            )
            if not goals_resp.data:
                return None

            goal_ids = [g["goal_id"] for g in goals_resp.data]

            tasks = []
            for gid in goal_ids:
                task_resp = (
                    sb.table("tasks")
                    .select("*")
                    .eq("goal_id", gid)
                    .execute()
                )
                if task_resp.data:
                    tasks.extend(task_resp.data)

            return tasks or None
        except Exception as e:
            raise ValueError(f"Could not retrieve tasks for roadmap:{e}")
        
    def get_roadmap_weeks(self, roadmap_id: int):
        res = (
            sb
            .from_("roadmap_tasks")
            .select(
                "week_number, weekly_goal, completed"
            )
            .eq("roadmap_id", roadmap_id)
            .execute()
        )

        rows = res.data or []
        weeks = {}

        for r in rows:
            w = r["week_number"]
            if w not in weeks:
                weeks[w] = {
                    "week_number": w,
                    "weekly_goal": r["weekly_goal"],
                    "total_tasks": 0,
                    "completed_tasks": 0,
                }

            weeks[w]["total_tasks"] += 1
            if r["completed"]:
                weeks[w]["completed_tasks"] += 1

        result = []
        for w in sorted(weeks.keys()):
            data = weeks[w]
            progress = (
                int((data["completed_tasks"] / data["total_tasks"]) * 100)
                if data["total_tasks"] > 0
                else 0
            )

            result.append({
                "week_number": w,
                "weekly_goal": data["weekly_goal"],
                "total_tasks": data["total_tasks"],
                "completed_tasks": data["completed_tasks"],
                "progress": progress,
            })

        return result



    ###ROADMAPS_TASKS###
    def get_roadmap_tasks(self, roadmap_id: int):
        try:
            resp = (
                sb.table("roadmap_tasks")
                .select("*")
                .eq("roadmap_id", roadmap_id)
                .order("week_number").order("day_number").order("created_at").order("id").order("created_at").order("id")
                .execute()
            )
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error retrieving roadmap tasks: {e}")

    def get_roadmap_tasks_by_week(self, roadmap_id: int, week_number: int):
        try:
            resp = (
                sb.table("roadmap_tasks")
                .select("*")
                .eq("roadmap_id", roadmap_id)
                .eq("week_number", week_number)
                .order("day_number").order("created_at").order("id")
                .execute()
            )
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error retrieving roadmap tasks for week {week_number}: {e}")
        
    def get_roadmap_tasks_by_day(self, roadmap_id: int, week_number: int, day_number: int):
        try:
            resp=sb.table("roadmap_tasks").select("*").eq("roadmap_id",roadmap_id).eq("week_number",week_number).eq("day_number",day_number).order("day_number").order("created_at").order("id").execute()
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error retrieving roadmap tasks for week {week_number} day {day_number}:{e}")
     
    def add_roadmap_task(self, roadmap_id: int,week_number:int,weekly_goal:str, day_number: int, task_text: str,effort:str,category:str):
        try:
            resp = (
                sb.table("roadmap_tasks")
                .insert({
                    "roadmap_id": roadmap_id,
                    "week_number": week_number,
                    "weekly_goal":weekly_goal,
                    "day_number": day_number,
                    "task_text": task_text,
                    "effort":effort,
                    "category":category,
                    "completed": False
                })
                .execute()
            )
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error inserting roadmap task: {e}")

    def get_roadmap_task(self, task_id: str):
        try:
            resp = sb.table("roadmap_tasks").select("*").eq("id", task_id).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error retrieving roadmap task: {e}")

    def add_roadmap_tasks(self, rows: list[dict]):
        """Inserts many roadmap tasks in a single request."""
        try:
            resp = sb.table("roadmap_tasks").insert(rows).execute()
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error inserting roadmap tasks: {e}")



    def update_roadmap_task_status(self, task_id: str, completed: bool):
        payload: dict[str, bool | str | None] = {
            "completed": completed,
        }

        if completed:
            payload["completed_at"] = datetime.now(timezone.utc).isoformat()
        else:
            payload["completed_at"] = None

        res = (
            sb
            .table("roadmap_tasks")
            .update(payload)
            .eq("id", task_id)
            .execute()
        )
    
        if not res.data:
            raise ValueError("Task update failed")
    
        return res.data


    ###RAG: DOCUMENTS + CHUNKS###
    def get_task_index_document(self, roadmap_id: int):
        """The single 'roadmap_task' document that indexes a roadmap's tasks, if any."""
        try:
            resp = (
                sb.table("documents")
                .select("*")
                .eq("roadmap_id", roadmap_id)
                .eq("source_type", "roadmap_task")
                .execute()
            )
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error retrieving task index document: {e}")

    def create_document(self, payload: dict):
        try:
            resp = sb.table("documents").insert(payload).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error creating document: {e}")

    def update_document(self, document_id: int, fields: dict):
        try:
            resp = sb.table("documents").update(fields).eq("document_id", document_id).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error updating document: {e}")

    def delete_document(self, document_id: int):
        """Deletes a document; its chunks are removed by ON DELETE CASCADE."""
        try:
            sb.table("documents").delete().eq("document_id", document_id).execute()
        except Exception as e:
            raise ValueError(f"Error deleting document: {e}")

    def add_document_chunks(self, rows: list[dict], batch_size: int = 50):
        """Inserts chunks in batches; each row carries a 1536-float embedding,
        so batching keeps request bodies small."""
        try:
            for i in range(0, len(rows), batch_size):
                sb.table("document_chunks").insert(rows[i:i + batch_size]).execute()
        except Exception as e:
            raise ValueError(f"Error inserting document chunks: {e}")

    def match_chunks(self, query_embedding: list[float], user_id: str, roadmap_id: int,
                     match_count: int = 6, min_similarity: float = 0.0):
        """Vector search scoped to one user's roadmap (see match_chunks in schema.sql)."""
        try:
            resp = sb.rpc("match_chunks", {
                "query_embedding": query_embedding,
                "p_user_id": user_id,
                "p_roadmap_id": roadmap_id,
                "match_count": match_count,
                "min_similarity": min_similarity,
            }).execute()
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error searching document chunks: {e}")

    def match_chunks_hybrid(self, query_embedding: list[float], query_text: str, user_id: str,
                            roadmap_id: int, match_count: int = 30, min_similarity: float = 0.25,
                            keyword_min_similarity: float = 0.15):
        """Vector + keyword search fused by rank (see match_chunks_hybrid in schema.sql)."""
        try:
            resp = sb.rpc("match_chunks_hybrid", {
                "query_embedding": query_embedding,
                "query_text": query_text,
                "p_user_id": user_id,
                "p_roadmap_id": roadmap_id,
                "match_count": match_count,
                "min_similarity": min_similarity,
                "keyword_min_similarity": keyword_min_similarity,
            }).execute()
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error in hybrid search: {e}")

    def get_document(self, document_id: int):
        try:
            resp = sb.table("documents").select("*").eq("document_id", document_id).execute()
            return resp.data[0] if resp.data else None
        except Exception as e:
            raise ValueError(f"Error retrieving document: {e}")

    def list_documents(self, user_id: str, roadmap_id: int):
        """All documents of a roadmap, newest first (including the task index)."""
        try:
            resp = (
                sb.table("documents")
                .select("*")
                .eq("user_id", user_id)
                .eq("roadmap_id", roadmap_id)
                .order("created_at", desc=True)
                .execute()
            )
            return resp.data or []
        except Exception as e:
            raise ValueError(f"Error listing documents: {e}")

    ###STORAGE: uploaded materials###
    MATERIALS_BUCKET = "roadmap-materials"

    def upload_material(self, path: str, data: bytes, content_type: str):
        try:
            sb.storage.from_(self.MATERIALS_BUCKET).upload(
                path, data, {"content-type": content_type, "upsert": "false"}
            )
        except Exception as e:
            raise ValueError(f"Error uploading material: {e}")

    def remove_materials(self, paths: list[str]):
        if not paths:
            return
        try:
            sb.storage.from_(self.MATERIALS_BUCKET).remove(paths)
        except Exception as e:
            raise ValueError(f"Error removing materials: {e}")
