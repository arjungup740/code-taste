# Code Taste

A local quiz platform for training engineering instinct. Claude generates fresh questions each session across topics like `uv` environment management, DRY/YAGNI principles, SQL index design, and more.

## Reference

- [uv: Intuitively and Exhaustively Explained](https://iaee.substack.com/p/uv-intuitively-and-exhaustively-explained) — source material for the `uv` topics.

## Setup

```bash
cd code_taste

# Create venv and install dependencies
uv venv
uv pip install fastapi "uvicorn[standard]" anthropic
```

## Configuration

```bash
export ANTHROPIC_API_KEY=sk-ant-...
```

Or create a `.env` file and source it before running.

## Run

```bash
uv run uvicorn main:app --reload
```

Then open [http://localhost:8000](http://localhost:8000).

## Topics

Topics are defined in `main.py` under `TOPICS`. Add a new dict with `id`, `title`, `description`, and `difficulty` — Claude handles question generation automatically.

## API

| Endpoint | Method | Description |
|---|---|---|
| `/topics` | GET | List all topics |
| `/generate-question` | POST | `{ topic_id, difficulty }` → question object |
| `/evaluate-answer` | POST | `{ question, user_answer }` → evaluation |


Generate questions across these themes, at Beginner and Intermediate difficulty only:

1. **Mental Model Foundations** — the three-layer model (pyproject.toml / uv.lock / .venv), what uv replaces, common false assumptions (activation is required, lockfile auto-updates, install = declared dependency)
2. **The Lock File** — what triggers updates vs. not, difference between `uv lock` / `uv sync` / `uv add`, intent vs. resolved truth
3. **Virtual Environment Mechanics** — what a venv physically is, what `activate` does and doesn't do, why deleting and recreating is safe
4. **uv vs. Base Python Venvs** — structural differences, interoperability assumptions, how uv treats pre-existing venvs
5. **Python Version Management** — how uv selects Python, `.python-version` file, uv vs. pyenv coexistence
6. **Day-to-Day Workflow** — command sequencing, `uv add` vs `uv pip install`, `uv run` vs activating, `uv remove` behavior
7. **Environment Drift & Hidden State** — when .venv doesn't match uv.lock, stale state symptoms, sync vs. rebuild
8. **Mixing Tools** — `pip install` inside a uv project, wrong venv activated, IDE interpreter conflicts, VIRTUAL_ENV conflicts
