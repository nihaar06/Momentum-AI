from src.dao.db import ops
from .ai_generator import generate_roadmap_ai

op = ops()


class services:
    ###GOALS###
    def add_goal(self, des, m, t, deadline=None, roadmap_id=None):
        return op.add_goal(des, m, t, deadline, roadmap_id)

    def get_goal(self, id):
        return op.get_goal(id)

    def update_goals(self, id, desc, metric, target_value, deadline, current_value=None):
        return op.update_goal(id, desc, metric, target_value, deadline, current_value)

    def delete_goal(self, id):
        return op.delete_goal(id)

    def list_goals(self):
        return op.list_goals()

    def update_progress(self, id, val):
        return op.update_progress(id, val)

    def show_progress(self, id):
        return op.show_progress(id)

    ###TASKS###
    def add_task(self, id, desc, p):
        return op.add_task(id, desc, p)

    def update_task(self, task_id, description, goal_id):
        return op.update_task(task_id, description, goal_id)

    def delete_task(self, task_id):
        return op.delete_task(task_id)

    def set_task_prioritized(self, tid, val):
        return op.set_task_prioritized(tid, val)

    def get_prioritized_tasks(self):
        return op.get_prioritized_tasks()

    def update_task_status(self, id, status):
        return op.update_task_status(id, status)

    def list_tasks(self):
        return op.list_tasks()

    ###ROADMAPS###
    def get_roadmap(self, user_id, roadmap_id):
        return op.get_roadmap(user_id, roadmap_id)

    def get_active_roadmap(self, user_id):
        return op.get_active_roadmap(user_id)

    def add_roadmap(self, user_id, description, level, daily_hours, duration_weeks):
        return op.add_roadmap(user_id, description, level, daily_hours, duration_weeks)

    def get_goals_for_roadmap(self, roadmap_id):
        return op.get_goals_for_roadmap(roadmap_id)

    def get_tasks_for_roadmap(self, roadmap_id):
        return op.get_tasks_for_roadmap(roadmap_id)

    def delete_roadmap(self, roadmap_id: int, user_id: str):
        return op.delete_roadmap(roadmap_id, user_id)

    def get_roadmap_weeks(self, roadmap_id):
        return op.get_roadmap_weeks(roadmap_id)

    def list_roadmaps(self, user_id):
        return op.list_roadmaps(user_id)

    ###ROADMAP TASKS###
    def get_roadmap_tasks(self, roadmap_id):
        return op.get_roadmap_tasks(roadmap_id)

    def add_roadmap_task(self, roadmap_id, week_number, weekly_goal, day_number, task_text, effort, category):
        return op.add_roadmap_task(roadmap_id, week_number, weekly_goal, day_number, task_text, effort, category)

    def get_roadmap_task(self, task_id):
        return op.get_roadmap_task(task_id)

    def update_roadmap_task_status(self, task_id, completed):
        return op.update_roadmap_task_status(task_id, completed)

    def get_roadmap_tasks_by_week(self, roadmap_id, week_number):
        return op.get_roadmap_tasks_by_week(roadmap_id, week_number)

    def get_roadmap_tasks_by_day(self, roadmap_id, week_number, day_number):
        return op.get_roadmap_tasks_by_day(roadmap_id, week_number, day_number)

    ###AI PERSISTENCE ORCHESTRATOR###
    @staticmethod
    def _flatten_tasks(roadmap_id, ai_output):
        """Turns the AI's nested weeks -> days -> tasks JSON into roadmap_tasks rows."""
        rows = []
        for week in ai_output["weeks"]:
            for day in week["days"]:
                for task in day["tasks"]:
                    rows.append({
                        "roadmap_id": roadmap_id,
                        "week_number": week["week_number"],
                        "weekly_goal": week.get("weekly_goal"),
                        "day_number": day["day_number"],
                        "task_text": task["text"],
                        "effort": task.get("effort"),
                        "category": task.get("category"),
                        "completed": False,
                    })
        return rows

    def persist_ai_roadmap(self, user_id, ai_output):
        """
        Saves an AI-generated roadmap and all of its tasks.
        Either everything is saved or the roadmap is deleted again
        (roadmap_tasks cascade on delete), so no half-saved roadmaps remain.
        """
        roadmap = None
        try:
            roadmap = op.add_roadmap(
                user_id=user_id,
                description=ai_output["goal"],
                level=ai_output["level"],
                daily_hours=ai_output["daily_hours"],
                duration_weeks=ai_output["duration_weeks"],
            )
            if not roadmap:
                raise ValueError("Roadmap creation failed")

            rows = self._flatten_tasks(roadmap["roadmap_id"], ai_output)
            if not rows:
                raise ValueError("AI output contained no tasks")
            op.add_roadmap_tasks(rows)

            return roadmap

        except Exception as e:
            if roadmap:
                op.delete_roadmap(roadmap["roadmap_id"], user_id)
            raise ValueError(f"Failed to persist roadmap: {e}")

    def generate_and_persist_roadmap(self, user_id: str, input_data: dict):
        """Generates a roadmap with the LLM, then saves it via persist_ai_roadmap."""
        ai_output = generate_roadmap_ai(
            goal=input_data["goal"],
            duration_weeks=input_data["duration_weeks"],
            daily_hours=input_data["daily_hours"],
            level=input_data["level"],
        )
        return self.persist_ai_roadmap(user_id, ai_output)
