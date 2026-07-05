from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from dotenv import load_dotenv
import anthropic
import json
import random
import re
import subprocess
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent / ".env")

app = FastAPI(title="Code Taste")
client = anthropic.Anthropic()

TOPICS = [
    {
        "id": "mental-model-foundations",
        "title": "Mental Model Foundations",
        "description": "The three-layer model (pyproject.toml / uv.lock / .venv), what uv replaces, common false assumptions",
    },
    {
        "id": "lock-file",
        "title": "The Lock File",
        "description": "What triggers uv.lock updates, difference between uv lock / uv sync / uv add, intent vs resolved truth",
    },
    {
        "id": "venv-mechanics",
        "title": "Virtual Environment Mechanics",
        "description": "What a venv physically is, what activate does and doesn't do, why deleting and recreating is safe",
    },
    {
        "id": "uv-vs-base-venvs",
        "title": "uv vs. Base Python Venvs",
        "description": "Structural differences between uv-managed and python -m venv environments, interoperability assumptions",
    },
    {
        "id": "python-version-management",
        "title": "Python Version Management",
        "description": "How uv selects Python, the .python-version file, uv vs. pyenv coexistence",
    },
    {
        "id": "day-to-day-workflow",
        "title": "Day-to-Day Workflow",
        "description": "Command sequencing, uv add vs uv pip install, uv run vs activating, uv remove behavior",
    },
    {
        "id": "environment-drift",
        "title": "Environment Drift & Hidden State",
        "description": "When .venv doesn't match uv.lock, stale state symptoms, sync vs. rebuild",
    },
    {
        "id": "mixing-tools",
        "title": "Mixing Tools",
        "description": "pip install inside a uv project, wrong venv activated, IDE interpreter conflicts, VIRTUAL_ENV conflicts",
    },
]

TOPIC_MAP = {t["id"]: t for t in TOPICS}

# ── Question bank ─────────────────────────────────────────────────────────────

# (topic_id, difficulty_lowercase) → [question, ...]
_bank: dict[tuple[str, str], list[dict]] = defaultdict(list)
_served_by_session: dict[str, set[str]] = defaultdict(set)
_bank_status: dict = {"ready": False, "generating": False, "error": None}


def _parse_fenced_snippet(fenced: str) -> dict:
    """Convert '```bash\ncode\n```' → {label, language, code}."""
    m = re.match(r"```(\w*)\n?([\s\S]*?)```", fenced.strip())
    if m:
        return {"label": "", "language": m.group(1) or "plaintext", "code": m.group(2).rstrip()}
    return {"label": "", "language": "plaintext", "code": fenced}


def _load_bank() -> None:
    bank_path = Path(__file__).parent / "question_bank.json"
    questions = json.loads(bank_path.read_text())
    for q in questions:
        snippets = q.get("code_snippets", [])
        if snippets and isinstance(snippets[0], str):
            q["code_snippets"] = [_parse_fenced_snippet(s) for s in snippets]
        else:
            q.setdefault("code_snippets", [])
        _bank[(q.get("topic", ""), q.get("difficulty", "").lower())].append(q)


def _generate_bank_background() -> None:
    try:
        result = subprocess.run(
            ["uv", "run", "generate_question_bank.py"],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            _load_bank()
            _bank_status["ready"] = True
        else:
            _bank_status["error"] = (result.stderr or "Generation failed with no output.")[-600:]
    except Exception as e:
        _bank_status["error"] = str(e)
    finally:
        _bank_status["generating"] = False


def _init_bank() -> None:
    bank_path = Path(__file__).parent / "question_bank.json"
    if bank_path.exists():
        _load_bank()
        _bank_status["ready"] = True
    else:
        _bank_status["generating"] = True
        thread = threading.Thread(target=_generate_bank_background, daemon=True)
        thread.start()


_init_bank()


def _next_question(topic_id: str, difficulty: str, session_id: str) -> dict:
    key = (topic_id, difficulty.lower())
    pool = _bank.get(key)
    if not pool:
        raise HTTPException(
            status_code=404,
            detail=f"No questions available for topic '{topic_id}' at '{difficulty}' difficulty.",
        )
    served = _served_by_session[session_id]
    unserved = [q for q in pool if q.get("id") not in served]
    if not unserved:
        served.clear()
        unserved = pool
    q = random.choice(unserved)
    served.add(q.get("id", ""))
    return {
        "topic_id": topic_id,
        "difficulty": difficulty,
        "format": q["format"],
        "prompt": q["prompt"],
        "code_snippets": q["code_snippets"],
    }


# ── History ───────────────────────────────────────────────────────────────────

_history: list[dict] = []
_history_lock = threading.Lock()
_history_path = Path(__file__).parent / "history.json"


def _load_history() -> None:
    if _history_path.exists():
        _history.extend(json.loads(_history_path.read_text()))


def _append_history(entry: dict) -> None:
    with _history_lock:
        _history.append(entry)
        _history_path.write_text(json.dumps(_history, indent=2, ensure_ascii=False))


_load_history()


# ── Evaluation prompt ─────────────────────────────────────────────────────────

EVALUATION_SYSTEM_PROMPT = """You are an encouraging but rigorous engineering mentor evaluating a quiz answer.

Guidelines:
- First work out the correct answer yourself from your own knowledge of how the tools actually work, then grade the user's answer against that. For a multiple-choice question, determine which option is actually correct before judging.
- If the question's premise or one of its options is itself factually wrong, grade the USER'S answer by what is actually true and note the discrepancy in the explanation, rather than rewarding a factually wrong belief.
- Award partial credit when the user identifies some correct concepts even if the answer is incomplete
- Be warm and constructive, never harsh or dismissive
- Explain WHY with concrete reasoning, not just "that's right/wrong"
- The ideal_answer section should show what mastery looks like, concretely

Return ONLY valid JSON with this exact structure — no markdown fences, no extra text:
{
  "correct": true | false | "partial",
  "score": 0.0,
  "explanation": "2-3 sentences explaining the verdict with specific reasoning",
  "ideal_answer": "What a great answer would include — specific concepts, exact details, or key reasoning"
}

score is a float from 0.0 (completely wrong) to 1.0 (perfect). partial answers typically score 0.3–0.7."""


# ── Rate limiting ─────────────────────────────────────────────────────────────

_rate_buckets: dict[str, list[float]] = defaultdict(list)
_RATE_WINDOW = 60   # seconds
_RATE_MAX = 20      # evaluations per IP per window


def _get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(ip: str) -> None:
    now = time.time()
    _rate_buckets[ip] = [t for t in _rate_buckets[ip] if now - t < _RATE_WINDOW]
    if len(_rate_buckets[ip]) >= _RATE_MAX:
        raise HTTPException(status_code=429, detail="Too many requests — slow down a bit.")
    _rate_buckets[ip].append(now)


# ── Request models ────────────────────────────────────────────────────────────

class GenerateQuestionRequest(BaseModel):
    topic_id: str
    difficulty: str = "beginner"
    session_id: str = ""


class EvaluateAnswerRequest(BaseModel):
    question: dict
    user_answer: str


class FollowupRequest(BaseModel):
    question: dict
    user_answer: str
    evaluation: dict
    messages: list[dict]  # [{role, content}, ...]


def parse_claude_json(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1]
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()
    return json.loads(text)


# ── Endpoints ─────────────────────────────────────────────────────────────────

@app.get("/history")
def get_history():
    return list(reversed(_history))


@app.get("/status")
def get_status():
    return _bank_status


@app.get("/topics")
def get_topics():
    if not _bank_status["ready"]:
        raise HTTPException(status_code=503, detail="Question bank not ready yet.")
    return TOPICS


@app.post("/generate-question")
def generate_question(req: GenerateQuestionRequest):
    if not _bank_status["ready"]:
        raise HTTPException(status_code=503, detail="Question bank not ready yet.")
    if req.topic_id not in TOPIC_MAP:
        raise HTTPException(status_code=404, detail="Topic not found")
    return _next_question(req.topic_id, req.difficulty, req.session_id)


@app.post("/evaluate-answer")
def evaluate_answer(req: EvaluateAnswerRequest, request: Request):
    _check_rate_limit(_get_client_ip(request))
    topic = TOPIC_MAP.get(req.question.get("topic_id", ""))
    topic_name = topic["title"] if topic else "General"

    snippets_text = ""
    for s in req.question.get("code_snippets", []):
        label = s.get("label", "")
        lang = s.get("language", "")
        code = s.get("code", "")
        prefix = f"{label} " if label else ""
        snippets_text += f"\n{prefix}({lang}):\n```{lang}\n{code}\n```"

    user_prompt = (
        f"Topic: {topic_name}\n\n"
        f"Question: {req.question.get('prompt', '')}"
        f"{snippets_text}\n\n"
        f"User's answer:\n{req.user_answer}\n\n"
        "Evaluate this answer."
    )

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        temperature=0,
        system=EVALUATION_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_prompt}],
    )

    try:
        result = parse_claude_json(message.content[0].text)
    except (json.JSONDecodeError, KeyError, IndexError) as e:
        raise HTTPException(status_code=500, detail=f"Failed to parse evaluation: {e}")

    _append_history({
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "topic_id": req.question.get("topic_id", ""),
        "topic_title": topic_name,
        "difficulty": req.question.get("difficulty", ""),
        "format": req.question.get("format", ""),
        "prompt": req.question.get("prompt", ""),
        "code_snippets": req.question.get("code_snippets", []),
        "user_answer": req.user_answer,
        **result,
    })

    return result


@app.post("/followup")
def followup(req: FollowupRequest, request: Request):
    _check_rate_limit(_get_client_ip(request))
    topic = TOPIC_MAP.get(req.question.get("topic_id", ""))
    topic_name = topic["title"] if topic else "General"

    snippets_text = ""
    for s in req.question.get("code_snippets", []):
        label = s.get("label", "")
        lang = s.get("language", "")
        code = s.get("code", "")
        prefix = f"{label} " if label else ""
        snippets_text += f"\n{prefix}({lang}):\n```{lang}\n{code}\n```"

    ev = req.evaluation
    system = (
        f"You are an encouraging engineering mentor helping a student deepen their understanding after a quiz.\n\n"
        f"Topic: {topic_name}\n"
        f"Question: {req.question.get('prompt', '')}"
        f"{snippets_text}\n\n"
        f"Student's answer: {req.user_answer}\n\n"
        f"Evaluation given:\n"
        f"- Explanation: {ev.get('explanation', '')}\n"
        f"- Ideal answer: {ev.get('ideal_answer', '')}\n\n"
        "Answer follow-up questions clearly and specifically. "
        "Use inline code for commands and file names. "
        "Be concrete — avoid vague generalities."
    )

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=1024,
        system=system,
        messages=req.messages,
    )

    return {"content": message.content[0].text}


# ── Static / frontend ─────────────────────────────────────────────────────────

frontend_path = Path(__file__).parent / "frontend"
app.mount("/static", StaticFiles(directory=str(frontend_path)), name="static")


@app.get("/")
def serve_frontend():
    return FileResponse(str(frontend_path / "index.html"))
