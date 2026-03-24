"""Optimizer Agent: Reads git history and score details, writes improved system prompt.

Usage:
    python src/optimize.py --task-dir tasks/example --prompt-file prompts/system-prompt.txt --git-log "..."
"""

import argparse
import json
import sys
import time
from pathlib import Path

from src.utils import (
    load_config,
    load_last_score_details,
    load_task_schema,
    model_provider,
)


# ---- Meta-Prompt (hardcoded, NOT part of the optimization) ----

META_PROMPT = """Du bist ein Prompt-Optimizer. Deine Aufgabe ist es, einen System-Prompt zu schreiben
der ein anderes LLM dazu bringt, aus einem Dokument einen strukturierten JSON-Output
zu extrahieren der diesem Schema entspricht:

```json
{schema}
```

Aktueller Prompt (kann leer sein):
---
{current_prompt}
---

Bisherige Versuche (Git-Log, neueste zuerst):
{git_log}

Letzte Score-Details:
{last_score_details}

## Scoring-System
Der Output wird auf drei Achsen bewertet:
1. **Schema Valid** (Gewicht {w_schema}): Ist der JSON-Output valide gemäß dem Schema? (0 oder 1)
2. **Key Match** (Gewicht {w_keys}): F1-Score der strukturellen Pfade (z.B. decisions.title, decisions.consequences) zwischen Output und Ground Truth
3. **Contains Check** (Gewicht {w_contains}): Ob bestimmte Schlüsselbegriffe (required_terms) in den entsprechenden Output-Feldern vorkommen (case-insensitive)

## Deine Strategie
- Analysiere die bisherigen Scores und identifiziere das schwächste Scoring-Kriterium
- Wenn Schema Valid < 1.0: Der Output ist kein valides JSON oder passt nicht zum Schema. Fokus auf exakte Schema-Konformität.
- Wenn Key Match niedrig: Strukturelle Pfade fehlen. Stelle sicher dass der Prompt ALLE Schema-Felder explizit anfordert.
- Wenn Contains Check niedrig: Wichtige Begriffe fehlen im Output. Fordere wörtliche Übernahme von Schlüsselbegriffen aus dem Quelldokument.
- Wenn der Prompt leer ist: Starte mit einem klaren, strukturierten Prompt der das Schema erklärt und JSON-Output anfordert.
- Vermeide Overfitting auf ein einzelnes Dokument — der Prompt muss generisch funktionieren.
- Beachte Reverts im Git-Log: Diese Änderungen haben den Score verschlechtert, vermeide ähnliche Ansätze.

## Antwort-Format
Antworte EXAKT in diesem Format:

HYPOTHESE: <deine Hypothese in einem Satz>
---
<der komplette neue System-Prompt>
"""


def _call_optimizer_llm(prompt: str, model: str) -> tuple[str, dict]:
    """Call the optimizer LLM and return (response_text, usage)."""
    provider = model_provider(model)
    max_retries = 3

    for attempt in range(max_retries):
        try:
            if provider == "anthropic":
                return _call_anthropic(prompt, model)
            elif provider == "openai":
                return _call_openai(prompt, model)
            elif provider == "google":
                return _call_google(prompt, model)
            else:
                raise ValueError(f"Unknown provider: {provider}")
        except Exception as e:
            err_str = str(e).lower()
            if "rate" in err_str or "429" in err_str or "overloaded" in err_str:
                wait = (attempt + 1) * 10
                print(f"  [RETRY] Rate limit hit, waiting {wait}s (attempt {attempt + 1}/{max_retries})", file=sys.stderr)
                time.sleep(wait)
            else:
                if attempt < max_retries - 1:
                    print(f"  [RETRY] Error: {e}, retrying...", file=sys.stderr)
                    time.sleep(3)
                else:
                    raise

    raise RuntimeError("Max retries exceeded for optimizer LLM call")


def _call_anthropic(prompt: str, model: str) -> tuple[str, dict]:
    import anthropic
    client = anthropic.Anthropic()

    response = client.messages.create(
        model=model,
        max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )

    usage = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
    }
    print(f"  [OPTIMIZER TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)
    return response.content[0].text, usage


def _call_openai(prompt: str, model: str) -> tuple[str, dict]:
    import openai
    client = openai.OpenAI()

    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=4096,
    )

    usage = {
        "input_tokens": response.usage.prompt_tokens,
        "output_tokens": response.usage.completion_tokens,
    }
    print(f"  [OPTIMIZER TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)
    return response.choices[0].message.content, usage


def _call_google(prompt: str, model: str) -> tuple[str, dict]:
    import google.generativeai as genai

    genai_model = genai.GenerativeModel(
        model_name=model,
        generation_config=genai.GenerationConfig(max_output_tokens=4096),
    )
    response = genai_model.generate_content(prompt)

    usage_meta = response.usage_metadata
    usage = {
        "input_tokens": getattr(usage_meta, "prompt_token_count", 0),
        "output_tokens": getattr(usage_meta, "candidates_token_count", 0),
    }
    print(f"  [OPTIMIZER TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)
    return response.text, usage


def _parse_optimizer_response(response: str) -> tuple[str, str]:
    """Parse optimizer response into (hypothesis, new_prompt).

    Expected format:
    HYPOTHESE: <hypothesis>
    ---
    <new system prompt>
    """
    lines = response.strip().split("\n")

    hypothesis = ""
    prompt_start = 0

    for i, line in enumerate(lines):
        if line.strip().startswith("HYPOTHESE:") or line.strip().startswith("HYPOTHESIS:"):
            hypothesis = line.split(":", 1)[1].strip()
            # Find the separator
            for j in range(i + 1, len(lines)):
                if lines[j].strip() == "---":
                    prompt_start = j + 1
                    break
            else:
                prompt_start = i + 1
            break

    if not hypothesis:
        # Fallback: treat entire response as prompt
        hypothesis = "No explicit hypothesis found"
        new_prompt = response.strip()
    else:
        new_prompt = "\n".join(lines[prompt_start:]).strip()

    return hypothesis, new_prompt


def optimize(task_dir: str, prompt_file: str, git_log: str,
             config=None) -> str:
    """Run the optimizer agent. Returns the hypothesis.

    Side effect: overwrites prompt_file with the new prompt.
    """
    if config is None:
        config = load_config()

    schema = load_task_schema(task_dir)
    current_prompt = Path(prompt_file).read_text()
    last_details = load_last_score_details()

    # Format the meta-prompt
    weights = config.score_weights
    formatted_prompt = META_PROMPT.format(
        schema=json.dumps(schema, indent=2, ensure_ascii=False),
        current_prompt=current_prompt if current_prompt.strip() else "(leer — erster Versuch)",
        git_log=git_log if git_log.strip() else "(noch keine Commits)",
        last_score_details=json.dumps(last_details, indent=2, ensure_ascii=False) if last_details else "(noch keine Scores)",
        w_schema=weights["schema_valid"],
        w_keys=weights["key_match"],
        w_contains=weights["contains_check"],
    )

    # Call optimizer LLM
    response, usage = _call_optimizer_llm(formatted_prompt, config.optimizer_model)

    # Parse response
    hypothesis, new_prompt = _parse_optimizer_response(response)

    # Write new prompt
    Path(prompt_file).write_text(new_prompt)

    print(f"  [OPTIMIZER] Hypothesis: {hypothesis}", file=sys.stderr)
    print(f"  [OPTIMIZER] New prompt length: {len(new_prompt)} chars", file=sys.stderr)

    # Print hypothesis to stdout (for commit message)
    return hypothesis


def main():
    parser = argparse.ArgumentParser(description="Optimizer agent — writes improved system prompt")
    parser.add_argument("--task-dir", required=True, help="Path to task directory")
    parser.add_argument("--prompt-file", required=True, help="Path to system prompt file")
    parser.add_argument("--git-log", default="", help="Git log output")
    args = parser.parse_args()

    config = load_config()
    hypothesis = optimize(
        task_dir=args.task_dir,
        prompt_file=args.prompt_file,
        git_log=args.git_log,
        config=config,
    )
    print(hypothesis)


if __name__ == "__main__":
    main()
