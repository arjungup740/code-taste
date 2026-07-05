# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic", "python-dotenv"]
# ///

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import anthropic
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

client = anthropic.Anthropic()
MODEL = "claude-sonnet-4-6"

VALID_FORMATS = {"command_trace", "code_critique", "comparison", "mental_model", "diagnosis"}
VALID_DIFFICULTIES = {"beginner", "intermediate"}

# ── Topics ────────────────────────────────────────────────────────────────────

TOPICS = [
    {
        "id": "mental-model-foundations",
        "name": "Mental Model Foundations",
        "description": "The three-layer model (pyproject.toml / uv.lock / .venv), what uv replaces, common false assumptions",
        "misconceptions": [
            "Activation is required to run scripts — uv run handles this",
            "uv replaces only pip, not the entire toolchain",
            "uv sync installs straight from pyproject.toml — really it installs from uv.lock, which it first re-resolves from pyproject.toml if that changed",
            "You must manually run uv lock after editing pyproject.toml — uv sync and uv run update the lockfile automatically when it is stale",
            "Installing a package with uv add makes it a dependency in pyproject.toml (transitive deps are not)",
            "The .venv directory IS the environment — losing it means losing configuration",
        ],
    },
    {
        "id": "lock-file",
        "name": "The Lock File",
        "description": "What triggers uv.lock updates, difference between uv lock / uv sync / uv add, intent vs resolved truth",
        "misconceptions": [
            "uv sync only installs and never modifies uv.lock — actually it re-locks first when pyproject.toml has changed, unless you pass --frozen",
            "Editing pyproject.toml instantly rewrites uv.lock — the lockfile only updates on the next uv command (uv lock / uv sync / uv run / uv add)",
            "uv lock and uv sync are the same operation",
            "uv.lock is a subset of pyproject.toml — actually it has far more entries (transitive deps)",
            "uv add X is equivalent to manually adding X to pyproject.toml",
            "Deleting uv.lock is dangerous — it can be fully regenerated from pyproject.toml",
            "Two developers can have different .venv contents if they both ran uv sync from the same uv.lock",
        ],
    },
    {
        "id": "venv-mechanics",
        "name": "Virtual Environment Mechanics",
        "description": "What a venv physically is, what activate does and doesn't do, why deleting and recreating is safe",
        "misconceptions": [
            "source .venv/bin/activate installs packages or changes any files",
            "You must activate the venv before running uv commands",
            "Deactivating the venv removes installed packages",
            "A .venv directory contains Python source code — it's binaries, scripts, and site-packages",
            "Deleting .venv loses your dependency configuration (pyproject.toml and uv.lock survive)",
            "The venv is 'attached' to the project directory and breaks if moved",
        ],
    },
    {
        "id": "uv-vs-base-venvs",
        "name": "uv vs. Base Python Venvs",
        "description": "Structural differences between uv-managed and python -m venv environments, interoperability assumptions",
        "misconceptions": [
            "uv venv and python -m venv produce identical environments",
            "pip install inside a uv-managed venv is safe and tracked by uv",
            "uv will automatically detect and manage any existing .venv folder",
            "uv-managed venvs have non-standard layouts incompatible with regular Python tools",
            "uv sync will clean up packages installed with pip directly into the venv",
            "A venv created by python -m venv can be adopted by uv with no issues",
        ],
    },
    {
        "id": "python-version-management",
        "name": "Python Version Management",
        "description": "How uv selects Python, the .python-version file, uv vs. pyenv coexistence",
        "misconceptions": [
            "uv always uses the system Python",
            ".python-version file is written and read by both pyenv and uv interchangeably",
            "uv and pyenv conflict — you should only use one",
            "uv installs Python into the system path",
            "Setting requires-python in pyproject.toml pins the Python version uv uses",
            "uv python install permanently replaces the active Python version",
        ],
    },
    {
        "id": "day-to-day-workflow",
        "name": "Day-to-Day Workflow",
        "description": "Command sequencing, uv add vs uv pip install, uv run vs activating, uv remove behavior",
        "misconceptions": [
            "uv add and uv pip install are interchangeable",
            "uv run python script.py and activating + python script.py always produce identical behavior",
            "uv remove immediately uninstalls the package from .venv",
            "You need to run uv sync after uv add to install the package",
            "uv pip install X adds X to pyproject.toml as a dependency",
            "Running uv add on an already-installed package is a no-op",
            "uv run uvicorn main:app uses the system Python if no .venv exists",
        ],
    },
    {
        "id": "environment-drift",
        "name": "Environment Drift & Hidden State",
        "description": "When .venv doesn't match uv.lock, stale state symptoms, sync vs. rebuild",
        "misconceptions": [
            "If imports work, the environment matches uv.lock",
            "uv sync --frozen and uv sync behave identically",
            "A .venv can drift from uv.lock only if you manually modify it",
            "uv sync is always sufficient to fix a drifted environment",
            "Running pip install in the venv will be overwritten by the next uv sync",
            "There is no way to tell if .venv is out of sync without running uv sync",
        ],
    },
    {
        "id": "mixing-tools",
        "name": "Mixing Tools",
        "description": "pip install inside a uv project, wrong venv activated, IDE interpreter conflicts, VIRTUAL_ENV conflicts",
        "misconceptions": [
            "pip install inside an activated uv-managed venv is equivalent to uv add",
            "The VIRTUAL_ENV environment variable tells uv which venv to use",
            "Setting your IDE's Python interpreter to .venv/bin/python and using uv run is always consistent",
            "uv respects an active conda environment if one is activated",
            "Using pip and uv in the same project is fine as long as you run uv sync afterward",
            "A globally installed package (system Python) is accessible inside the uv venv",
        ],
    },
]

# ── Prompts ───────────────────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a senior Python engineer writing quiz questions to test deep understanding of uv and Python virtual environments.

Your job is to create questions that catch GENUINE misconceptions — questions where a developer who has used uv casually but hasn't thought carefully would answer incorrectly. Trivial recall questions are worthless; edge cases and false assumptions are the goal.

CRITICAL — factual accuracy. Every question must have an unambiguously correct answer that matches uv's actual documented behavior. The "misconceptions" you are given describe the WRONG belief to target; your question and explanation must assert the TRUE behavior. Before finalizing a mental_model question, verify the correct option against how uv really works. Non-negotiable facts you MUST get right:
- `uv sync` re-resolves and updates `uv.lock` when `pyproject.toml` has changed, THEN installs from the lockfile. It does not skip lockfile updates unless `--frozen` is passed (`--locked` errors instead of updating).
- `uv run` and `uv add` also update the lockfile automatically when it is stale.
- Only `--frozen` skips re-locking; the lockfile is NOT updated by editing `pyproject.toml` alone — it updates on the next uv command.
Never write a question whose "correct" answer depends on a false premise.

Return ONLY a valid JSON array. No markdown fences, no preamble, no explanation outside the JSON.

Each element must be an object with EXACTLY these fields:
  "id"            — string, URL-safe slug, e.g. "lock-file-sync-vs-add-01"
  "topic"         — string, the topic slug provided in the prompt
  "difficulty"    — "beginner" (lowercase)
  "format"        — one of: "command_trace", "code_critique", "comparison", "mental_model", "diagnosis"
  "prompt"        — string, the question shown to the user
  "code_snippets" — array of objects, each { "code": <string, the raw code with real newlines>, "language": <string, e.g. "bash", "toml", "python">, "label": <optional short caption string> }; use [] when no snippet is needed

Do NOT include a correct answer, answer key, expected concepts, or explanation anywhere in the output. The correct answer is determined later at grading time; revealing it here would leak it to the user.

Format-specific quality standards:
- command_trace: include a sequence of 3–6 commands with at least one subtle gotcha (a command that does less or more than expected)
- code_critique: show realistic configs or scripts with a non-obvious problem; don't make the bug obvious at a glance
- comparison: show two approaches that look equivalent but have an important difference; the question should ask what differs
- mental_model: target a specific false assumption; phrase it as "true or false" or "which of the following" with 4 options labeled A–D
- diagnosis: describe a broken state a real developer would encounter; ask what caused it or how to fix it

For multiple-choice questions (mental_model format), include options A–D in the prompt text. Exactly one option must be unambiguously correct given uv's real behavior, but do NOT mark or hint which one — the grader works it out independently.

Each code_snippets entry is an object, e.g.:
  { "code": "uv sync\\nuv add requests", "language": "bash", "label": "Terminal" }

Formatting rules for the "prompt" field:
- Use \\n\\n to separate the scenario setup from the actual question(s)
- Use **bold** for developer names, key terms, or labels (e.g. **Developer A**, **Option B**)
- Use `backticks` for commands, file names, and code references inline
- Never write the entire prompt as one unbroken paragraph
- For mental_model format with A–D options, put each option on its own line (\\n)
"""


def make_user_prompt(topic: dict) -> str:
    misconceptions = "\n".join(f"  - {m}" for m in topic["misconceptions"])
    return f"""\
Topic slug: {topic["id"]}
Topic name: {topic["name"]}
Description: {topic["description"]}

Key misconceptions to target (build questions that expose these):
{misconceptions}

Generate exactly 20 questions for this topic: exactly 4 for each of the five formats (command_trace, code_critique, comparison, mental_model, diagnosis). Requirements:
- Every question must be beginner difficulty
- Each question must target a specific misconception from the list above (spread them across the misconceptions; don't repeat the same one four times)
- Beginner questions test the most common false assumptions developers hold
- Avoid trick questions that rely on obscure flags — focus on everyday developer workflows where the wrong mental model causes real problems
- Code snippets should look like real project files or terminal sessions, not toy examples

Return the JSON array now.\
"""


# ── JSON extraction ───────────────────────────────────────────────────────────

def extract_json(text: str) -> str:
    """Strip markdown fences if present and return the JSON string."""
    text = text.strip()
    # Only strip fences if the response actually starts with one —
    # otherwise the regex matches ``` inside JSON string values
    if text.startswith("```"):
        m = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
        if m:
            return m.group(1).strip()
    if text.startswith("[") or text.startswith("{"):
        return text
    # Last resort: find the first [ or {
    for ch in ("[", "{"):
        idx = text.find(ch)
        if idx != -1:
            return text[idx:]
    return text


# ── Validation ────────────────────────────────────────────────────────────────

def validate_questions(raw: list, topic_id: str) -> list[dict]:
    valid = []
    for i, q in enumerate(raw):
        if not isinstance(q, dict):
            print(f"  ⚠ item {i+1}: not an object, skipping")
            continue

        missing = [f for f in ("id", "topic", "difficulty", "format", "prompt") if f not in q]
        if missing:
            print(f"  ⚠ item {i+1}: missing fields {missing}, skipping")
            continue

        # Normalize enums
        diff = str(q["difficulty"]).lower().strip()
        fmt = str(q["format"]).lower().strip().replace("-", "_")

        if diff not in VALID_DIFFICULTIES:
            print(f"  ⚠ item {i+1} (id={q.get('id')}): unknown difficulty '{diff}', skipping")
            continue
        if fmt not in VALID_FORMATS:
            print(f"  ⚠ item {i+1} (id={q.get('id')}): unknown format '{fmt}', skipping")
            continue

        q["difficulty"] = diff
        q["format"] = fmt
        q["topic"] = topic_id  # enforce correct topic slug

        if "code_snippets" not in q or not isinstance(q["code_snippets"], list):
            q["code_snippets"] = []

        valid.append(q)

    return valid


# ── Generation ────────────────────────────────────────────────────────────────

def generate_topic_questions(topic: dict) -> list[dict]:
    message = client.messages.create(
        model=MODEL,
        max_tokens=16384,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": make_user_prompt(topic)}],
    )

    raw_text = message.content[0].text
    json_text = extract_json(raw_text)

    try:
        parsed = json.loads(json_text)
    except json.JSONDecodeError as e:
        print(f"  ✗ JSON parse error: {e}")
        print(f"  First 400 chars of response: {raw_text[:400]!r}")
        return []

    if not isinstance(parsed, list):
        print(f"  ✗ Expected a JSON array, got {type(parsed).__name__}")
        return []

    return parsed


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=None, help="Only generate for the first N topics")
    args = parser.parse_args()

    topics = TOPICS[:args.limit] if args.limit else TOPICS

    print(f"Generating question bank — {len(topics)}/{len(TOPICS)} topics in parallel, model: {MODEL}\n")

    results: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=len(topics)) as executor:
        futures = {executor.submit(generate_topic_questions, t): t for t in topics}
        for future in as_completed(futures):
            topic = futures[future]
            try:
                raw = future.result()
            except Exception as e:
                print(f"  ✗ {topic['name']} ({topic['id']}): {e}")
                results[topic["id"]] = []
                continue

            valid = validate_questions(raw, topic["id"]) if raw else []
            # Beginner-only for now — drop anything else the model returned
            beginner = [q for q in valid if q["difficulty"] == "beginner"]
            dropped = len(valid) - len(beginner)
            results[topic["id"]] = beginner

            formats: dict[str, int] = {}
            for q in beginner:
                formats[q["format"]] = formats.get(q["format"], 0) + 1
            fmt_summary = "  ".join(f"{k}: {v}" for k, v in sorted(formats.items()))
            note = f"  ({dropped} non-beginner dropped)" if dropped else ""
            print(f"  ✓ {topic['name']}: {len(beginner)} beginner  |  {fmt_summary}{note}")

    # Assemble in topic order
    all_questions: list[dict] = []
    for t in topics:
        all_questions.extend(results.get(t["id"], []))

    # Write output
    output_path = Path(__file__).parent / "question_bank.json"
    with open(output_path, "w") as f:
        json.dump(all_questions, f, indent=2, ensure_ascii=False)

    # Summary
    print("\n" + "=" * 60)
    print(f"Total: {len(all_questions)} questions → {output_path.name}\n")

    by_topic: dict[str, int] = {}
    by_fmt: dict[str, int] = {}
    for q in all_questions:
        by_topic[q["topic"]] = by_topic.get(q["topic"], 0) + 1
        by_fmt[q["format"]] = by_fmt.get(q["format"], 0) + 1

    print("By topic:")
    for t in topics:
        print(f"  {t['id']}: {by_topic.get(t['id'], 0)}")
    print(f"\nBy format: {dict(sorted(by_fmt.items()))}")


if __name__ == "__main__":
    main()
