"""Integration tests: validate the full pipeline without LLM calls."""

import json
import os
import sys
import tempfile
import shutil

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.utils import (
    load_config,
    load_task_schema,
    load_task_documents,
    load_ground_truth,
    append_score,
    load_last_score_details,
    get_previous_score,
    get_best_score,
    resolve_model,
    model_provider,
)
from src.scorer import score


def test_config_loading():
    """Test that config.yaml loads correctly."""
    config = load_config(os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
    assert config.optimizer_model == "claude-sonnet-4-20250514"
    assert config.target_model == "claude-sonnet-4-20250514"
    assert config.max_iterations == 20
    assert config.score_weights["schema_valid"] == 0.2
    assert config.score_weights["key_match"] == 0.4
    assert config.score_weights["contains_check"] == 0.4
    print("  ✓ Config loading")


def test_model_resolution():
    """Test model shorthand resolution."""
    config = load_config(os.path.join(os.path.dirname(__file__), "..", "config.yaml"))
    assert "claude" in resolve_model("claude", config)
    assert resolve_model("gpt", config) == "gpt-4o"
    assert resolve_model("gemini", config) == "gemini-2.0-flash"
    assert resolve_model("custom-model-v1", config) == "custom-model-v1"
    print("  ✓ Model resolution")


def test_model_provider():
    """Test provider detection."""
    assert model_provider("claude-sonnet-4-20250514") == "anthropic"
    assert model_provider("gpt-4o") == "openai"
    assert model_provider("gemini-2.0-flash") == "google"
    print("  ✓ Model provider detection")


def test_task_loading():
    """Test loading task schema, documents, and ground truth."""
    task_dir = os.path.join(os.path.dirname(__file__), "..", "tasks", "example")

    schema = load_task_schema(task_dir)
    assert "decisions" in schema.get("properties", {})
    print(f"  ✓ Schema loaded ({len(json.dumps(schema))} chars)")

    docs = load_task_documents(task_dir)
    assert len(docs) == 3
    for name, content in docs:
        assert len(content) > 100
        print(f"    Doc: {name} ({len(content)} chars)")
    print("  ✓ Documents loaded")

    for name, _ in docs:
        gt = load_ground_truth(task_dir, name)
        assert "decisions" in gt
        assert len(gt["decisions"]) > 0
        print(f"    GT: {name} ({len(gt['decisions'])} decisions)")
    print("  ✓ Ground truth loaded")


def test_score_tracking():
    """Test score append/read cycle."""
    with tempfile.TemporaryDirectory() as tmpdir:
        scores_path = os.path.join(tmpdir, "scores.jsonl")

        # Initially empty
        assert get_previous_score(scores_path) == 0.0
        assert get_best_score(scores_path) == 0.0
        assert load_last_score_details(scores_path) is None

        # Append first entry
        append_score({"turn": 0, "score": 0.0}, scores_path)
        assert load_last_score_details(scores_path)["turn"] == 0

        # Append second entry
        append_score({"turn": 1, "score": 45.5}, scores_path)
        assert get_previous_score(scores_path) == 0.0
        assert get_best_score(scores_path) == 45.5

        # Append third entry
        append_score({"turn": 2, "score": 62.0}, scores_path)
        assert get_previous_score(scores_path) == 45.5
        assert get_best_score(scores_path) == 62.0

        # Score drop
        append_score({"turn": 3, "score": 30.0}, scores_path)
        assert get_previous_score(scores_path) == 62.0
        assert get_best_score(scores_path) == 62.0  # Still 62

    print("  ✓ Score tracking")


def test_full_scoring_pipeline():
    """Simulate a full scoring run with mock LLM outputs."""
    task_dir = os.path.join(os.path.dirname(__file__), "..", "tasks", "example")
    schema = load_task_schema(task_dir)
    docs = load_task_documents(task_dir)

    # Simulate: empty prompt gives mediocre output
    mock_outputs = {
        "doc1": {
            "decisions": [{
                "title": "Database Selection",
                "context": "Need a database for user service",
                "choice": "PostgreSQL",
                "consequences": [{"type": "positive", "description": "Good tooling"}],
                "alternatives": [{"name": "MongoDB", "reason_rejected": "Not suitable"}],
            }]
        },
        "doc2": {
            "decisions": [{
                "title": "Service Architecture",
                "context": "Monolith needs splitting",
                "choice": "Microservices",
                "consequences": [{"type": "positive", "description": "Independent deployment"}],
                "alternatives": [{"name": "Monolith", "reason_rejected": "Too coupled"}],
            }]
        },
        "doc3": {
            "decisions": [{
                "title": "Rendering Strategy",
                "context": "Need SSR for SEO",
                "choice": "Next.js with SSR",
                "consequences": [{"type": "positive", "description": "Good SEO"}],
                "alternatives": [{"name": "SPA", "reason_rejected": "No SEO"}],
            }]
        },
    }

    scores = []
    for doc_name, doc_content in docs:
        gt = load_ground_truth(task_dir, doc_name)
        output = mock_outputs.get(doc_name, {})
        result = score(output, gt, schema)
        scores.append(result.total)
        print(f"    {doc_name}: {result.total:.1f} (schema={result.schema_valid}, "
              f"keys={result.key_f1:.2f}, contains={result.contains_recall:.2f})")

    avg = sum(scores) / len(scores)
    print(f"  Average score: {avg:.1f}")
    assert 30 < avg < 70, f"Expected mediocre range, got {avg:.1f}"
    print("  ✓ Full scoring pipeline")


def test_ratchet_logic():
    """Test the ratchet comparison logic from run.sh (Python version)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        scores_path = os.path.join(tmpdir, "scores.jsonl")

        # Turn 0: baseline
        append_score({"turn": 0, "score": 0}, scores_path)

        # Turn 1: improvement → KEEP
        append_score({"turn": 1, "score": 35.0}, scores_path)
        lines = open(scores_path).readlines()
        current = json.loads(lines[-1])["score"]
        best_prev = max(json.loads(l)["score"] for l in lines[:-1])
        assert current >= best_prev, "Should KEEP: 35 >= 0"

        # Turn 2: improvement → KEEP
        append_score({"turn": 2, "score": 52.0}, scores_path)
        lines = open(scores_path).readlines()
        current = json.loads(lines[-1])["score"]
        best_prev = max(json.loads(l)["score"] for l in lines[:-1])
        assert current >= best_prev, "Should KEEP: 52 >= 35"

        # Turn 3: regression → REVERT
        append_score({"turn": 3, "score": 40.0}, scores_path)
        lines = open(scores_path).readlines()
        current = json.loads(lines[-1])["score"]
        best_prev = max(json.loads(l)["score"] for l in lines[:-1])
        assert current < best_prev, "Should REVERT: 40 < 52"

    print("  ✓ Ratchet logic")


if __name__ == "__main__":
    print("Integration tests:")
    test_config_loading()
    test_model_resolution()
    test_model_provider()
    test_task_loading()
    test_score_tracking()
    test_full_scoring_pipeline()
    test_ratchet_logic()
    print("\n✓ All integration tests passed!")
