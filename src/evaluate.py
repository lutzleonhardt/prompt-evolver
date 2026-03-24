"""Evaluate: Send documents to Target-LLM with current system prompt, score results.

Usage:
    python src/evaluate.py --task-dir tasks/example --prompt-file prompts/system-prompt.txt [--model claude] [--turn 1] [--hypothesis "..."]
"""

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from src.scorer import score
from src.utils import (
    Config,
    append_score,
    load_config,
    load_ground_truth,
    load_task_documents,
    load_task_schema,
    model_provider,
    resolve_model,
)


def _call_llm(system_prompt: str, user_message: str, model: str, schema: dict) -> tuple[dict, dict]:
    """Call the target LLM and return (parsed_json, usage_info).

    Uses JSON mode / structured output where supported.
    Includes retry logic for rate limits.
    """
    provider = model_provider(model)
    max_retries = 3

    for attempt in range(max_retries):
        try:
            if provider == "anthropic":
                return _call_anthropic(system_prompt, user_message, model, schema)
            elif provider == "openai":
                return _call_openai(system_prompt, user_message, model, schema)
            elif provider == "google":
                return _call_google(system_prompt, user_message, model, schema)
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

    return {}, {"error": "max retries exceeded"}


def _call_anthropic(system_prompt: str, user_message: str, model: str, schema: dict) -> tuple[dict, dict]:
    """Call Anthropic Claude API."""
    import anthropic

    client = anthropic.Anthropic()

    # Build system prompt that requests JSON
    full_system = system_prompt
    if not full_system.strip():
        full_system = "Extract structured information from the document. Respond with valid JSON only."

    response = client.messages.create(
        model=model,
        max_tokens=4096,
        system=full_system,
        messages=[
            {"role": "user", "content": user_message + "\n\nRespond with valid JSON only. No markdown, no code fences, just the JSON object."}
        ],
    )

    usage = {
        "input_tokens": response.usage.input_tokens,
        "output_tokens": response.usage.output_tokens,
        "model": model,
    }
    print(f"  [TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)

    raw_text = response.content[0].text.strip()
    parsed = _parse_json_response(raw_text)
    return parsed, usage


def _call_openai(system_prompt: str, user_message: str, model: str, schema: dict) -> tuple[dict, dict]:
    """Call OpenAI GPT API with JSON mode."""
    import openai

    client = openai.OpenAI()

    full_system = system_prompt
    if not full_system.strip():
        full_system = "Extract structured information from the document. Respond with valid JSON only."

    response = client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": full_system},
            {"role": "user", "content": user_message},
        ],
        max_tokens=4096,
    )

    usage = {
        "input_tokens": response.usage.prompt_tokens,
        "output_tokens": response.usage.completion_tokens,
        "model": model,
    }
    print(f"  [TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)

    raw_text = response.choices[0].message.content.strip()
    parsed = _parse_json_response(raw_text)
    return parsed, usage


def _call_google(system_prompt: str, user_message: str, model: str, schema: dict) -> tuple[dict, dict]:
    """Call Google Gemini API."""
    import google.generativeai as genai

    full_system = system_prompt
    if not full_system.strip():
        full_system = "Extract structured information from the document. Respond with valid JSON only."

    genai_model = genai.GenerativeModel(
        model_name=model,
        system_instruction=full_system,
        generation_config=genai.GenerationConfig(
            response_mime_type="application/json",
            max_output_tokens=4096,
        ),
    )

    response = genai_model.generate_content(user_message)

    # Gemini usage metadata
    usage_meta = response.usage_metadata
    usage = {
        "input_tokens": getattr(usage_meta, "prompt_token_count", 0),
        "output_tokens": getattr(usage_meta, "candidates_token_count", 0),
        "model": model,
    }
    print(f"  [TOKENS] {model}: {usage['input_tokens']} in / {usage['output_tokens']} out", file=sys.stderr)

    raw_text = response.text.strip()
    parsed = _parse_json_response(raw_text)
    return parsed, usage


def _parse_json_response(raw: str) -> dict:
    """Parse JSON from LLM response, handling markdown code fences."""
    # Strip markdown code fences if present
    if raw.startswith("```"):
        # Remove first line (```json or ```) and last line (```)
        lines = raw.split("\n")
        if lines[0].strip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        raw = "\n".join(lines)

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try to find JSON object in the text
        match = re.search(r'\{[\s\S]*\}', raw)
        if match:
            try:
                return json.loads(match.group())
            except json.JSONDecodeError:
                pass

        print(f"  [WARN] Failed to parse JSON response: {raw[:200]}...", file=sys.stderr)
        return {}


def evaluate(task_dir: str, prompt_file: str, model: str, turn: int = 0,
             hypothesis: str = "", config: Config | None = None) -> float:
    """Run evaluation: send all documents through target LLM, score, and log results.

    Returns the total score (0-100).
    """
    if config is None:
        config = load_config()

    schema = load_task_schema(task_dir)
    documents = load_task_documents(task_dir)
    system_prompt = Path(prompt_file).read_text()

    weights = config.score_weights
    per_document = {}
    total_usage = {"input_tokens": 0, "output_tokens": 0}

    for doc_name, doc_content in documents:
        print(f"  Evaluating: {doc_name}", file=sys.stderr)

        # Call LLM
        output, usage = _call_llm(system_prompt, doc_content, model, schema)
        total_usage["input_tokens"] += usage.get("input_tokens", 0)
        total_usage["output_tokens"] += usage.get("output_tokens", 0)

        # Load ground truth
        ground_truth = load_ground_truth(task_dir, doc_name)

        # Score
        result = score(output, ground_truth, schema, weights)

        per_document[doc_name] = {
            "score": result.total,
            "schema_valid": result.schema_valid,
            "key_f1": result.key_f1,
            "key_precision": result.key_precision,
            "key_recall": result.key_recall,
            "contains_recall": result.contains_recall,
            "output_preview": json.dumps(output, ensure_ascii=False)[:500],
        }

        print(f"    Score: {result.total:.1f} (schema={result.schema_valid:.1f}, "
              f"keys_f1={result.key_f1:.2f}, contains={result.contains_recall:.2f})", file=sys.stderr)

    # Aggregate
    doc_scores = [d["score"] for d in per_document.values()]
    avg_score = sum(doc_scores) / len(doc_scores) if doc_scores else 0.0

    avg_schema = sum(d["schema_valid"] for d in per_document.values()) / len(per_document) if per_document else 0.0
    avg_key_precision = sum(d["key_precision"] for d in per_document.values()) / len(per_document) if per_document else 0.0
    avg_key_recall = sum(d["key_recall"] for d in per_document.values()) / len(per_document) if per_document else 0.0
    avg_contains = sum(d["contains_recall"] for d in per_document.values()) / len(per_document) if per_document else 0.0

    # Log
    score_entry = {
        "turn": turn,
        "score": round(avg_score, 2),
        "schema_valid": round(avg_schema, 2),
        "key_precision": round(avg_key_precision, 2),
        "key_recall": round(avg_key_recall, 2),
        "contains_recall": round(avg_contains, 2),
        "per_document": per_document,
        "hypothesis": hypothesis,
        "model": model,
        "usage": total_usage,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    append_score(score_entry)

    print(f"\n  === Turn {turn} Total Score: {avg_score:.1f} ===", file=sys.stderr)
    print(f"  Tokens: {total_usage['input_tokens']} in / {total_usage['output_tokens']} out", file=sys.stderr)

    # Print score to stdout for run.sh to capture
    return avg_score


def main():
    parser = argparse.ArgumentParser(description="Evaluate system prompt against task documents")
    parser.add_argument("--task-dir", required=True, help="Path to task directory")
    parser.add_argument("--prompt-file", required=True, help="Path to system prompt file")
    parser.add_argument("--model", default=None, help="Target model (claude/gpt/gemini or full name)")
    parser.add_argument("--turn", type=int, default=0, help="Current turn number")
    parser.add_argument("--hypothesis", default="", help="Current hypothesis")
    args = parser.parse_args()

    config = load_config()
    model = resolve_model(args.model, config)

    score_value = evaluate(
        task_dir=args.task_dir,
        prompt_file=args.prompt_file,
        model=model,
        turn=args.turn,
        hypothesis=args.hypothesis,
        config=config,
    )

    # Print just the score to stdout (run.sh captures this)
    print(f"{score_value:.2f}")


if __name__ == "__main__":
    main()
