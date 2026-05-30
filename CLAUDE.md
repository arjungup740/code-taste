# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Run dev server (hot reload)
uv run uvicorn main:app --reload

# Generate question bank (calls Claude API, writes question_bank.json)
uv run generate_question_bank.py
uv run generate_question_bank.py --limit 3   # generate only first 3 topics

# Docker
docker build -t code_taste .
docker run -e ANTHROPIC_API_KEY=sk-ant-... -p 8000:8000 code_taste
```

**Environment:** Copy `.env` with `ANTHROPIC_API_KEY=sk-ant-...`. No other setup needed.

## Architecture

**Stack:** FastAPI + vanilla JS/HTML (no build step). No database — state is `question_bank.json` (pre-generated, read-only at runtime) and `history.json` (append-only, git-ignored).

**Three backend files:**
- `main.py` — FastAPI app. Loads question bank on startup (spawns background thread if missing). Endpoints: `GET /topics`, `POST /generate-question`, `POST /evaluate-answer`, `GET /history`, `GET /status`. Per-IP rate limiting (20 evals/60s) via simple time-bucket.
- `generate_question_bank.py` — Standalone script that calls Claude to produce `question_bank.json`. Contains topic definitions with misconception lists that guide prompt engineering. Run once before deployment.
- `frontend/index.html` — Single-file SPA. All UI state, API calls, and rendering live here. Uses `localStorage` for per-topic score persistence.

**Question flow:**
1. `generate_question_bank.py` pre-generates 7 questions per topic (3 beginner, 4 intermediate) and writes them to `question_bank.json`.
2. At runtime, `POST /generate-question` picks an unserved question from the in-memory pool matching (topic, difficulty). The `_served` set resets on restart.
3. `POST /evaluate-answer` sends the question + user answer to Claude Sonnet 4.6 and returns structured JSON: `{correct, score, explanation, ideal_answer}`.

**Topics** are defined in two places: `main.py` (id/title/description for the API) and `generate_question_bank.py` (same ids plus misconception lists used in generation prompts). Both must stay in sync when adding topics.

**Deployment:** Railway. `railway.toml` points the health check at `GET /status`. The `PORT` env var is respected; defaults to 8000.

## General

Behavioral guidelines to reduce common LLM coding mistakes. Merge with project-specific instructions as needed.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.