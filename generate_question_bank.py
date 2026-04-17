# /// script
# requires-python = ">=3.11"
# dependencies = ["anthropic", "python-dotenv"]
# ///

import argparse
import json
import re
import sys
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
            "uv sync installs what's in pyproject.toml (it installs from uv.lock)",
            "uv.lock is auto-updated whenever pyproject.toml changes",
            "Installing a package with uv add makes it a dependency in pyproject.toml (transitive deps are not)",
            "The .venv directory IS the environment — losing it means losing configuration",
        ],
    },
    {
        "id": "lock-file",
        "name": "The Lock File",
        "description": "What triggers uv.lock updates, difference between uv lock / uv sync / uv add, intent vs resolved truth",
        "misconceptions": [
            "uv sync updates uv.lock — it does not, it only installs from it",
            "Editing pyproject.toml automatically regenerates uv.lock",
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

Return ONLY a valid JSON array. No markdown fences, no preamble, no explanation outside the JSON.

Each element must be an object with EXACTLY these fields:
  "id"                — string, URL-safe slug, e.g. "lock-file-sync-vs-add-01"
  "topic"             — string, the topic slug provided in the prompt
  "difficulty"        — "beginner" or "intermediate" (lowercase)
  "format"            — one of: "command_trace", "code_critique", "comparison", "mental_model", "diagnosis"
  "prompt"            — string, the question shown to the user
  "code_snippets"     — array of strings (each is a fenced code block); can be empty []
  "expected_concepts" — array of strings naming concepts a complete answer covers
  "explanation"       — string, 3–5 sentences: the full correct explanation shown after answering

Format-specific quality standards:
- command_trace: include a sequence of 3–6 commands with at least one subtle gotcha (a command that does less or more than expected)
- code_critique: show realistic configs or scripts with a non-obvious problem; don't make the bug obvious at a glance
- comparison: show two approaches that look equivalent but have an important difference; the question should ask what differs
- mental_model: target a specific false assumption; phrase it as "true or false" or "which of the following" with 4 options labeled A–D
- diagnosis: describe a broken state a real developer would encounter; ask what caused it or how to fix it

For multiple-choice questions (mental_model format), include options A–D in the prompt text and put the correct option letter as the first element of expected_concepts.

Keep code_snippets as raw fenced markdown strings, e.g.:
  "```bash\\nuv sync\\nuv add requests\\n```"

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

Generate exactly 7 questions for this topic. Requirements:
- Mix of difficulties: roughly 3 beginner, 4 intermediate
- Mix of formats: at least one command_trace, one code_critique, one comparison, one mental_model (multiple choice), one diagnosis
- Each question must target a specific misconception from the list above
- Beginner questions test the most common false assumptions; intermediate questions test subtle interactions and edge cases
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

        missing = [f for f in ("id", "topic", "difficulty", "format", "prompt", "expected_concepts", "explanation") if f not in q]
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
        if not isinstance(q["expected_concepts"], list):
            q["expected_concepts"] = [str(q["expected_concepts"])]

        valid.append(q)

    return valid


# ── Generation ────────────────────────────────────────────────────────────────

def generate_topic_questions(topic: dict) -> list[dict]:
    message = client.messages.create(
        model=MODEL,
        max_tokens=8192,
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
    all_questions: list[dict] = []

    print(f"Generating question bank — {len(topics)}/{len(TOPICS)} topics, model: {MODEL}\n")

    for idx, topic in enumerate(topics, 1):
        print(f"[{idx}/{len(TOPICS)}] {topic['name']} ({topic['id']})")

        raw = generate_topic_questions(topic)
        if not raw:
            print(f"  ✗ Skipping — no questions returned\n")
            continue

        valid = validate_questions(raw, topic["id"])
        all_questions.extend(valid)

        # Format distribution
        formats: dict[str, int] = {}
        diffs: dict[str, int] = {}
        for q in valid:
            formats[q["format"]] = formats.get(q["format"], 0) + 1
            diffs[q["difficulty"]] = diffs.get(q["difficulty"], 0) + 1

        fmt_summary = "  ".join(f"{k}: {v}" for k, v in sorted(formats.items()))
        diff_summary = "  ".join(f"{k}: {v}" for k, v in sorted(diffs.items()))
        print(f"  ✓ {len(valid)}/{len(raw)} valid  |  {fmt_summary}  |  {diff_summary}\n")

    # Write output
    output_path = Path(__file__).parent / "question_bank.json"
    with open(output_path, "w") as f:
        json.dump(all_questions, f, indent=2, ensure_ascii=False)

    # Summary
    print("=" * 60)
    print(f"Total: {len(all_questions)} questions → {output_path.name}\n")

    by_topic: dict[str, int] = {}
    by_diff: dict[str, int] = {}
    by_fmt: dict[str, int] = {}
    for q in all_questions:
        by_topic[q["topic"]] = by_topic.get(q["topic"], 0) + 1
        by_diff[q["difficulty"]] = by_diff.get(q["difficulty"], 0) + 1
        by_fmt[q["format"]] = by_fmt.get(q["format"], 0) + 1

    print("By topic:")
    for t, c in by_topic.items():
        print(f"  {t}: {c}")
    print(f"\nBy difficulty: {dict(sorted(by_diff.items()))}")
    print(f"By format:     {dict(sorted(by_fmt.items()))}")


if __name__ == "__main__":
    main()
