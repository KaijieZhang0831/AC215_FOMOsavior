"""Follow-up questions: the answer step sees the conversation, and evaluation/judging of multi-turn items."""
import json

from agent import prompts, rubric
from agent.evaluate import evaluate, seeded_memory
from agent.memory import SessionMemory, Turn
from agent.workflow import run

from test_workflow import RUST_STARS, TODAY, ScriptedLLM, plan

FIRST = Turn("What's hot in mlops?", "answer", "FreeToken leads with 958 stars in 30 days.",
             definition="stars gained = stars_30d")


def test_a_first_question_gets_exactly_the_old_prompt_and_a_follow_up_gets_the_conversation():
    single = prompts.answer("q", "d", "SELECT 1", ["a"], [[1]], False, [])
    assert "Conversation so far" not in single
    assert "below.\n\nQuestion: q\n" in single          # unchanged layout, so single-turn tuning data is unchanged
    follow = prompts.answer("and for inference?", "d", "SELECT 1", ["a"], [[1]], False, [], history=[FIRST])
    assert "Conversation so far" in follow and "User: What's hot in mlops?" in follow
    assert "Assistant (answer): FreeToken leads" in follow and "definition: stars gained" in follow
    assert follow.index("Conversation so far") < follow.index("Question: and for inference?")


def test_the_workflow_gives_the_answer_step_the_history(con):
    mem = SessionMemory()
    mem.add("s1", FIRST)
    llm = ScriptedLLM(plan(sql=RUST_STARS, definition="total stars"), {"answer": "ok"})
    r = run("and for rust databases?", con, llm=llm, memory=mem, session_id="s1", today=TODAY)
    assert r.behavior == "answer"
    answer_prompt = llm.prompts[1]
    assert answer_prompt.startswith("TASK: answer") and "User: What's hot in mlops?" in answer_prompt


def test_evaluation_seeds_the_items_earlier_turns():
    q = {"id": "kmt_001", "question": "and for inference?",
         "history": [{"question": "What's hot in mlops?", "behavior": "answer", "answer": "FreeToken.",
                      "definition": "stars_30d"}]}
    mem, sid = seeded_memory(q)
    assert [t.question for t in mem.get(sid)] == ["What's hot in mlops?"]
    assert seeded_memory({"id": "x", "question": "q"}) == (None, None)


def test_a_multi_turn_item_runs_through_the_workflow_with_its_history(con):
    q = {"id": "kmt_001", "category": "area_hot", "question": "and for rust databases?",
         "expected_behavior": "answer", "must_address": ["a"], "red_flags": [],
         "history": [{"question": "What's hot in mlops?", "behavior": "answer", "answer": "FreeToken."}]}
    llm = ScriptedLLM(plan(sql=RUST_STARS), {"answer": "ok"})
    report = evaluate({"version": "t", "snapshot_date": "2026-10-14", "questions": [q]}, con,
                      agent="workflow", llm=llm)
    assert report["items"][0]["result"] == "correct"
    assert "User: What's hot in mlops?" in llm.prompts[0] and "User: What's hot in mlops?" in llm.prompts[1]


def test_the_judge_sees_the_conversation_of_a_follow_up():
    seen = []
    q = {"question": "and for inference?", "expected_behavior": "answer", "must_address": ["a"], "red_flags": [],
         "history": [{"question": "What's hot in mlops?", "behavior": "answer", "answer": "FreeToken."}]}
    rubric.judge(q, "answer", "x", lambda p: seen.append(p) or json.dumps({"addressed": ["yes"], "red_flags": []}))
    assert "Earlier, the user asked: What's hot in mlops?" in seen[0]
    seen.clear()
    rubric.judge({**q, "history": []}, "answer", "x",
                 lambda p: seen.append(p) or json.dumps({"addressed": ["yes"], "red_flags": []}))
    assert "Earlier" not in seen[0] and "follow-up" not in seen[0]
