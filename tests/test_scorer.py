"""Tests for the deterministic scorer."""

import json
import sys
import os

# Add project root to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.scorer import (
    ScoringResult,
    _flatten_paths,
    _get_structural_paths,
    _extract_required_terms,
    _find_matching_value,
    score,
    score_contains_check,
    score_key_match,
    score_schema_valid,
)


# ---- Schema Validation Tests ----

def test_schema_valid_good():
    schema = {
        "type": "object",
        "required": ["decisions"],
        "properties": {
            "decisions": {
                "type": "array",
                "items": {"type": "object"}
            }
        }
    }
    output = {"decisions": [{"title": "test"}]}
    assert score_schema_valid(output, schema) == 1.0


def test_schema_valid_bad():
    schema = {
        "type": "object",
        "required": ["decisions"],
        "properties": {
            "decisions": {"type": "array"}
        }
    }
    output = {"something_else": "value"}
    assert score_schema_valid(output, schema) == 0.0


def test_schema_valid_not_dict():
    assert score_schema_valid("not a dict", {}) == 0.0


# ---- Key Match Tests ----

def test_flatten_paths_simple():
    obj = {"a": 1, "b": {"c": 2}}
    paths = _flatten_paths(obj)
    assert "a" in paths
    assert "b.c" in paths


def test_flatten_paths_with_array():
    obj = {"items": [{"name": "x"}, {"name": "y"}]}
    paths = _flatten_paths(obj)
    assert "items.0.name" in paths
    assert "items.1.name" in paths


def test_flatten_paths_skips_metadata():
    obj = {"title": "test", "required_terms": ["a", "b"], "title_must_contain": ["c"]}
    paths = _flatten_paths(obj)
    assert "title" in paths
    assert "required_terms" not in paths
    assert "title_must_contain" not in paths


def test_structural_paths():
    obj = {
        "decisions": [
            {
                "title": "test",
                "consequences": [{"type": "positive", "description": "good"}]
            }
        ]
    }
    paths = _get_structural_paths(obj)
    assert "decisions" in paths
    assert "decisions.title" in paths
    assert "decisions.consequences" in paths
    assert "decisions.consequences.type" in paths
    assert "decisions.consequences.description" in paths


def test_key_match_perfect():
    output = {"decisions": [{"title": "x", "context": "y"}]}
    gt = {"decisions": [{"title": "x", "context": "y"}]}
    p, r, f1 = score_key_match(output, gt)
    assert f1 == 1.0


def test_key_match_partial():
    output = {"decisions": [{"title": "x"}]}
    gt = {"decisions": [{"title": "x", "context": "y", "choice": "z"}]}
    p, r, f1 = score_key_match(output, gt)
    assert 0 < r < 1  # Missing keys
    assert p == 1.0    # All output keys are valid


def test_key_match_empty():
    p, r, f1 = score_key_match({}, {"decisions": [{"title": "x"}]})
    assert f1 == 0.0


# ---- Contains Check Tests ----

def test_extract_required_terms():
    gt = {
        "decisions": [
            {
                "title": "test",
                "context": "some context",
                "required_terms": ["ACID", "JOIN"],
                "consequences": [
                    {
                        "description": "good stuff",
                        "required_terms": ["pgAdmin"]
                    }
                ]
            }
        ]
    }
    terms = _extract_required_terms(gt)
    assert len(terms) >= 2
    # Check that we found both sets of required_terms
    all_terms = []
    for path, t in terms:
        all_terms.extend(t)
    assert "ACID" in all_terms
    assert "JOIN" in all_terms
    assert "pgAdmin" in all_terms


def test_contains_check_all_found():
    output = {
        "decisions": [
            {
                "title": "Database selection",
                "context": "Need ACID compliance and JOIN operations",
            }
        ]
    }
    gt = {
        "decisions": [
            {
                "title": "Database selection",
                "context": "some context",
                "required_terms": ["ACID", "JOIN"],
            }
        ]
    }
    recall = score_contains_check(output, gt)
    assert recall == 1.0


def test_contains_check_partial():
    output = {
        "decisions": [
            {
                "title": "Database selection",
                "context": "Need compliance for storing data",
            }
        ]
    }
    gt = {
        "decisions": [
            {
                "title": "Database selection",
                "context": "some context",
                "required_terms": ["ACID", "JOIN", "compliance"],
            }
        ]
    }
    recall = score_contains_check(output, gt)
    # "compliance" found but "ACID" and "JOIN" are not literally present
    assert 0 < recall < 1


# ---- Full Scoring Tests ----

def test_full_score_perfect():
    schema = {
        "type": "object",
        "required": ["decisions"],
        "properties": {
            "decisions": {
                "type": "array",
                "items": {"type": "object"}
            }
        }
    }
    output = {
        "decisions": [
            {
                "title": "Test Decision",
                "context": "Need ACID and JOIN support",
                "choice": "PostgreSQL",
                "consequences": [{"type": "positive", "description": "Good ACID"}],
                "alternatives": [{"name": "MongoDB", "reason_rejected": "Not relational"}],
            }
        ]
    }
    gt = {
        "decisions": [
            {
                "title": "Test Decision",
                "context": "context",
                "required_terms": ["ACID", "JOIN"],
                "choice": "PostgreSQL",
                "consequences": [{"type": "positive", "description": "Good"}],
                "alternatives": [{"name": "MongoDB", "reason_rejected": "Bad"}],
            }
        ]
    }
    result = score(output, gt, schema)
    assert result.schema_valid == 1.0
    assert result.total > 50  # Should score well


def test_full_score_empty_output():
    schema = {
        "type": "object",
        "required": ["decisions"],
        "properties": {"decisions": {"type": "array"}}
    }
    result = score({}, {"decisions": [{"title": "x"}]}, schema)
    assert result.schema_valid == 0.0  # Not valid
    assert result.key_f1 == 0.0  # No matching keys
    assert result.total < 50  # Should score poorly overall


def test_score_with_real_task():
    """Test scoring with the actual example task data."""
    import os
    task_dir = os.path.join(os.path.dirname(__file__), "..", "tasks", "example")
    schema_path = os.path.join(task_dir, "schema.json")
    gt_path = os.path.join(task_dir, "ground-truth", "doc1.json")

    if not os.path.exists(schema_path):
        return  # Skip if test data not available

    with open(schema_path) as f:
        schema = json.load(f)
    with open(gt_path) as f:
        gt = json.load(f)

    # Simulate a mediocre LLM output (missing some details)
    mediocre_output = {
        "decisions": [
            {
                "title": "Database Selection",
                "context": "Need a database for user service",
                "choice": "PostgreSQL",
                "consequences": [
                    {"type": "positive", "description": "Good tooling"},
                ],
                "alternatives": [
                    {"name": "MongoDB", "reason_rejected": "Not suitable"},
                ]
            }
        ]
    }
    result = score(mediocre_output, gt, schema)
    print(f"\nMediocre output score: {result.total:.1f}")
    print(f"  Schema: {result.schema_valid}")
    print(f"  Key F1: {result.key_f1:.2f}")
    print(f"  Contains: {result.contains_recall:.2f}")
    assert result.schema_valid == 1.0  # Valid structure
    assert result.contains_recall < 0.5  # Missing required terms
    assert 20 < result.total < 70  # Mediocre range

    # Simulate a good LLM output
    good_output = {
        "decisions": [
            {
                "title": "Database Selection for User Service",
                "context": "User management service needs persistent store for 50,000 users scaling to 500,000. Data is inherently relational with JOIN operations needed for role-based access control. Requires ACID compliance.",
                "choice": "PostgreSQL 16 with JSONB support for flexibility. Row-level security (RLS) for multi-tenant requirements.",
                "consequences": [
                    {"type": "positive", "description": "Strong ACID guarantees, mature tooling including pgAdmin, pg_dump, Flyway migration framework."},
                    {"type": "negative", "description": "More upfront schema design needed. Zero-downtime migration strategies required. Horizontal scaling needs PgBouncer or Citus."},
                    {"type": "negative", "description": "Dependency on SQL expertise. Junior devs need training on CTEs and window functions."},
                ],
                "alternatives": [
                    {"name": "MongoDB", "reason_rejected": "Data is relational. Complex aggregation pipelines for hierarchies. Eventual consistency conflicts with permission change requirements."},
                    {"name": "DynamoDB", "reason_rejected": "Limited query flexibility. Access patterns unpredictable, needs multiple secondary indexes."},
                ]
            }
        ]
    }
    result_good = score(good_output, gt, schema)
    print(f"\nGood output score: {result_good.total:.1f}")
    print(f"  Schema: {result_good.schema_valid}")
    print(f"  Key F1: {result_good.key_f1:.2f}")
    print(f"  Contains: {result_good.contains_recall:.2f}")
    assert result_good.total > 60  # Should score well
    assert result_good.total > result.total  # Better than mediocre


if __name__ == "__main__":
    test_schema_valid_good()
    test_schema_valid_bad()
    test_schema_valid_not_dict()
    test_flatten_paths_simple()
    test_flatten_paths_with_array()
    test_flatten_paths_skips_metadata()
    test_structural_paths()
    test_key_match_perfect()
    test_key_match_partial()
    test_key_match_empty()
    test_extract_required_terms()
    test_contains_check_all_found()
    test_contains_check_partial()
    test_full_score_perfect()
    test_full_score_empty_output()
    test_score_with_real_task()
    print("\n✓ All tests passed!")
