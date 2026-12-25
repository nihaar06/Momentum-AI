"""The RAG assistant. Database, retrieval and the LLM are faked."""
import importlib
from unittest.mock import MagicMock

import pytest

from src.services.embeddings import EmbeddingError

# src.services re-exports a *function* named ai_roadmap_assistant, which shadows
# the module of the same name on `from src.services import ...`.
assistant = importlib.import_module("src.services.ai_roadmap_assistant")

USER = "11111111-1111-1111-1111-111111111111"
ROADMAP = {"roadmap_id": 1, "description": "Learn SQL", "level": "beginner",
           "duration_weeks": 2, "daily_hours": 1}


def task(week, day, text, completed=False):
    return {"id": f"{week}-{day}-{text}", "week_number": week, "day_number": day,
            "weekly_goal": f"Goal of week {week}", "task_text": text, "completed": completed}


TASKS = [
    task(1, 1, "SELECT basics", completed=True),
    task(1, 2, "WHERE filters", completed=True),
    task(1, 3, "ORDER BY"),
    task(2, 1, "INNER JOIN"),
]


def chunk(week, day, content, similarity=0.6):
    return {"chunk_id": 1, "document_id": 9, "title": "Roadmap tasks", "source_type": "roadmap_task",
            "content": content, "metadata": {"week_number": week, "day_number": day},
            "similarity": similarity}


@pytest.fixture
def env(monkeypatch):
    op = MagicMock()
    op.get_roadmap.return_value = ROADMAP
    op.get_roadmap_tasks.return_value = TASKS
    monkeypatch.setattr(assistant, "op", op)

    rag = MagicMock()
    rag.retrieve.return_value = [chunk(1, 3, "ORDER BY"), chunk(2, 1, "INNER JOIN")]
    monkeypatch.setattr(assistant, "rag", rag)

    chat = MagicMock(return_value="Joins start in week 2 [2].")
    monkeypatch.setattr(assistant, "_chat", chat)
    return op, rag, chat


def prompt_of(chat):
    return chat.call_args.args[0][1]["content"]


# --- focus ---------------------------------------------------------------

def test_focus_is_first_unfinished_task_in_order():
    shuffled = [TASKS[3], TASKS[0], TASKS[2], TASKS[1]]
    assert assistant.infer_focus(shuffled) == (1, 3)


def test_focus_when_everything_is_done_is_last_day():
    done = [dict(t, completed=True) for t in TASKS]
    assert assistant.infer_focus(done) == (2, 1)


def test_focus_of_empty_roadmap():
    assert assistant.infer_focus([]) is None
    assert assistant.resolve_focus([]) == (None, None, True)


@pytest.mark.parametrize("week,day,expected", [
    (None, None, (1, 3, True)),     # inferred from progress
    (2, None, (2, None, False)),    # a whole week selected
    (2, 1, (2, 1, False)),          # a day selected
    (None, 5, (1, 5, False)),       # a day of the current week
])
def test_resolve_focus(week, day, expected):
    assert assistant.resolve_focus(TASKS, week, day) == expected


# --- answering -----------------------------------------------------------

def test_answer_uses_inferred_focus_and_cites_sources(env):
    _, rag, chat = env
    result = assistant.ai_assistant(USER, 1, "When do I learn joins?")

    rag.ensure_task_index.assert_called_once_with(USER, 1)
    rag.retrieve.assert_called_once_with(USER, 1, "When do I learn joins?")
    assert result["focus"] == {"week_number": 1, "day_number": 3, "inferred": True}
    assert result["retrieval"] == "ok"

    # The focus task is source [1]; its retrieved chunk is a duplicate and is dropped.
    assert [s["title"] for s in result["sources"]] == ["Roadmap · Week 1, Day 3", "Roadmap · Week 2, Day 1"]
    assert [s["n"] for s in result["sources"]] == [1, 2]
    assert [s["in_focus"] for s in result["sources"]] == [True, False]
    assert [s["cited"] for s in result["sources"]] == [False, True]
    # Prompt-only fields are not returned.
    assert "task_text" not in result["sources"][0]

    prompt = prompt_of(chat)
    assert "## Current focus: Week 1, Day 3" in prompt
    assert "[1] [ ] ORDER BY" in prompt
    assert "Progress: 2/4 tasks completed" in prompt
    assert "[2] Roadmap · Week 2, Day 1\nINNER JOIN" in prompt


def test_whole_week_focus_lists_days_and_excludes_that_weeks_chunks(env):
    _, rag, chat = env
    rag.retrieve.return_value = [chunk(1, 1, "SELECT basics"), chunk(2, 1, "INNER JOIN")]
    result = assistant.ai_assistant(USER, 1, "Summarize this week", week_number=1)

    assert result["focus"] == {"week_number": 1, "day_number": None, "inferred": False}
    # Week 1's three tasks are focus sources; only the week 2 chunk is retrieved.
    assert [(s["week_number"], s["in_focus"]) for s in result["sources"]] == [
        (1, True), (1, True), (1, True), (2, False)]
    prompt = prompt_of(chat)
    assert "## Current focus: Week 1 (all days)" in prompt
    assert "[1] [x] Day 1: SELECT basics" in prompt


def test_embeddings_unavailable_still_answers(env):
    _, rag, chat = env
    rag.retrieve.side_effect = EmbeddingError("no key")
    result = assistant.ai_assistant(USER, 1, "What should I do today?")

    assert result["retrieval"] == "unavailable"
    # Today's task is still citable without embeddings.
    assert [s["title"] for s in result["sources"]] == ["Roadmap · Week 1, Day 3"]
    assert "(no additional passages were retrieved)" in prompt_of(chat)


def test_indexing_crash_still_answers(env):
    _, rag, _ = env
    rag.ensure_task_index.side_effect = RuntimeError("db down")
    assert assistant.ai_assistant(USER, 1, "Hi there")["retrieval"] == "unavailable"


def test_other_users_roadmap_raises(env):
    op, _, chat = env
    op.get_roadmap.return_value = None
    with pytest.raises(LookupError):
        assistant.ai_assistant(USER, 1, "Hello")
    chat.assert_not_called()


def test_uncited_sources_are_flagged(env):
    _, _, chat = env
    chat.return_value = "Keep going with ORDER BY today."
    result = assistant.ai_assistant(USER, 1, "What now?")
    assert [s["cited"] for s in result["sources"]] == [False, False]


def test_today_question_can_cite_the_focus_task(env):
    _, rag, chat = env
    rag.retrieve.return_value = []
    chat.return_value = "Today, practise ORDER BY [1]."
    result = assistant.ai_assistant(USER, 1, "What should I focus on today?")
    source = result["sources"][0]
    assert source["cited"] is True and source["in_focus"] is True
    assert "Task: ORDER BY" in source["content"]


def test_cited_numbers_parsing():
    assert assistant.cited_numbers("See [1] and [2, 3]. Not [x] or [].") == {1, 2, 3}


def test_source_title_shows_page_or_section():
    pdf = {"source_type": "pdf", "title": "Notes.pdf", "metadata": {"page": 2}}
    md = {"source_type": "md", "title": "guide.md", "metadata": {"section": "Joins"}}
    assert assistant._source_title(pdf) == "Notes.pdf · p. 2"
    assert assistant._source_title(md) == "guide.md · Joins"
