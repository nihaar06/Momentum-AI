"""
Manual end-to-end check: generates a real roadmap, then asks the assistant about it.
Calls the LLM and writes to Supabase, so it is not part of the pytest suite.

Usage: python test_ai_output.py <supabase-auth-user-uuid>
The user id must exist in auth.users (roadmaps.user_id references it).
"""
import sys

from src.services import services
from src.services.ai_roadmap_assistant import ai_roadmap_assistant

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python test_ai_output.py <supabase-auth-user-uuid>")
    user_id = sys.argv[1]

    ss = services()
    roadmap = ss.generate_and_persist_roadmap(
        user_id=user_id,
        input_data={
            "goal": "Learn Machine Learning",
            "duration_weeks": 8,
            "daily_hours": 2,
            "level": "beginner",
        },
    )
    print(f"Created roadmap {roadmap['roadmap_id']}")

    resp = ai_roadmap_assistant(
        user_id=user_id,
        roadmap_id=roadmap["roadmap_id"],
        input_data="Summarize what the roadmap is about. And provide me some resources to learn from.",
    )
    print(resp["response"])
    print("focus:", resp["focus"], "| retrieval:", resp["retrieval"])
    for s in resp["sources"]:
        print(f"  [{s['n']}] {s['title']} (similarity {s['similarity']}, cited={s['cited']})")
