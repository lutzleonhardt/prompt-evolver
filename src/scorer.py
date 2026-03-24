"""Deterministic scorer: Schema validation + Key matching + Contains check.

Three scoring dimensions:
1. Schema Valid (weight from config) — Is output valid JSON matching the schema?
2. Key Match (weight from config) — F1 of flattened key paths vs ground truth
3. Contains Check (weight from config) — Do output values contain required terms?

Total score: weighted sum, scaled to 0-100.
"""

from dataclasses import dataclass, field

import jsonschema


@dataclass
class ScoringResult:
    schema_valid: float = 0.0
    key_precision: float = 0.0
    key_recall: float = 0.0
    key_f1: float = 0.0
    contains_recall: float = 0.0
    total: float = 0.0
    details: dict = field(default_factory=dict)


def _flatten_paths(obj: dict | list, prefix: str = "") -> set[str]:
    """Recursively flatten a nested dict/list into dot-separated key paths.

    Example: {"a": {"b": 1}, "c": [{"d": 2}]} -> {"a.b", "c.0.d"}
    For arrays, we use numeric indices.
    """
    paths = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            # Skip metadata keys used by ground truth
            if key in ("required_terms", "title_must_contain"):
                continue
            new_prefix = f"{prefix}.{key}" if prefix else key
            if isinstance(value, (dict, list)):
                paths.update(_flatten_paths(value, new_prefix))
            else:
                paths.add(new_prefix)
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            new_prefix = f"{prefix}.{i}"
            if isinstance(item, (dict, list)):
                paths.update(_flatten_paths(item, new_prefix))
            else:
                paths.add(new_prefix)
    return paths


def _normalize_path(path: str) -> str:
    """Normalize a path for comparison — lowercase, strip whitespace."""
    return path.lower().strip()


def _get_structural_paths(obj: dict | list, prefix: str = "") -> set[str]:
    """Get structural paths (ignoring array indices for comparison).

    This gives us paths like 'decisions.title', 'decisions.consequences'
    rather than 'decisions.0.title', 'decisions.1.title' etc.
    This way we compare structure, not exact array positions.
    """
    paths = set()
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in ("required_terms", "title_must_contain"):
                continue
            new_prefix = f"{prefix}.{key}" if prefix else key
            if isinstance(value, dict):
                paths.update(_get_structural_paths(value, new_prefix))
            elif isinstance(value, list) and value:
                # For lists, recurse into first element to get structure
                paths.add(new_prefix)
                if isinstance(value[0], dict):
                    paths.update(_get_structural_paths(value[0], new_prefix))
            else:
                paths.add(new_prefix)
    elif isinstance(obj, list) and obj:
        if isinstance(obj[0], dict):
            paths.update(_get_structural_paths(obj[0], prefix))
        else:
            paths.add(prefix)
    return paths


def score_schema_valid(output: dict, schema: dict) -> float:
    """Score 1: Is the output valid JSON matching the schema? Returns 0.0 or 1.0."""
    if not isinstance(output, dict):
        return 0.0
    try:
        jsonschema.validate(instance=output, schema=schema)
        return 1.0
    except jsonschema.ValidationError:
        return 0.0
    except jsonschema.SchemaError:
        # Bad schema — can't validate, give benefit of the doubt
        return 0.5


def score_key_match(output: dict, ground_truth: dict) -> tuple[float, float, float]:
    """Score 2: F1 of structural key paths.

    Returns (precision, recall, f1).
    """
    output_paths = {_normalize_path(p) for p in _get_structural_paths(output)}
    gt_paths = {_normalize_path(p) for p in _get_structural_paths(ground_truth)}

    if not output_paths and not gt_paths:
        return 1.0, 1.0, 1.0
    if not output_paths:
        return 0.0, 0.0, 0.0
    if not gt_paths:
        return 0.0, 0.0, 0.0

    true_positives = output_paths & gt_paths
    precision = len(true_positives) / len(output_paths) if output_paths else 0.0
    recall = len(true_positives) / len(gt_paths) if gt_paths else 0.0

    if precision + recall == 0:
        f1 = 0.0
    else:
        f1 = 2 * precision * recall / (precision + recall)

    return precision, recall, f1


def _extract_required_terms(gt_obj: dict | list, prefix: str = "") -> list[tuple[str, list[str]]]:
    """Extract all (path, required_terms) pairs from ground truth.

    Ground truth entries can have:
    - "required_terms": ["term1", "term2"] — terms that must appear in the value
    - "title_must_contain": ["term"] — terms that must appear in the key/title
    """
    results = []

    if isinstance(gt_obj, dict):
        # Check if this dict level has required_terms
        if "required_terms" in gt_obj:
            results.append((prefix, gt_obj["required_terms"]))

        for key, value in gt_obj.items():
            if key in ("required_terms", "title_must_contain"):
                continue
            new_prefix = f"{prefix}.{key}" if prefix else key
            if isinstance(value, (dict, list)):
                results.extend(_extract_required_terms(value, new_prefix))
    elif isinstance(gt_obj, list):
        for i, item in enumerate(gt_obj):
            new_prefix = f"{prefix}.{i}"
            if isinstance(item, (dict, list)):
                results.extend(_extract_required_terms(item, new_prefix))

    return results


def _extract_title_must_contain(gt_obj: dict | list, prefix: str = "") -> list[tuple[str, list[str]]]:
    """Extract all (path, title_must_contain) pairs from ground truth."""
    results = []

    if isinstance(gt_obj, dict):
        if "title_must_contain" in gt_obj:
            results.append((prefix, gt_obj["title_must_contain"]))

        for key, value in gt_obj.items():
            if key in ("required_terms", "title_must_contain"):
                continue
            new_prefix = f"{prefix}.{key}" if prefix else key
            if isinstance(value, (dict, list)):
                results.extend(_extract_title_must_contain(value, new_prefix))
    elif isinstance(gt_obj, list):
        for i, item in enumerate(gt_obj):
            new_prefix = f"{prefix}.{i}"
            if isinstance(item, (dict, list)):
                results.extend(_extract_title_must_contain(item, new_prefix))

    return results


def _get_value_at_path(obj: dict | list, path: str) -> str | None:
    """Navigate to a path and return the string representation of the value."""
    parts = path.split(".")
    current = obj

    for part in parts:
        if not part:
            continue
        if isinstance(current, dict):
            if part in current:
                current = current[part]
            else:
                return None
        elif isinstance(current, list):
            try:
                idx = int(part)
                if idx < len(current):
                    current = current[idx]
                else:
                    return None
            except ValueError:
                # Try to find in list items
                return None
        else:
            return None

    if isinstance(current, (dict, list)):
        # Stringify complex objects for contains-checking
        import json
        return json.dumps(current, ensure_ascii=False).lower()
    return str(current).lower() if current is not None else None


def _find_matching_value(output: dict | list, path: str, terms: list[str]) -> float:
    """Try to find a value in output that matches the ground truth path.

    Handles array index mismatches by searching through array elements.
    Returns the fraction of terms found (0.0 to 1.0).
    """
    # First: try exact path
    value = _get_value_at_path(output, path)
    if value is not None:
        found = sum(1 for t in terms if t.lower() in value)
        return found / len(terms) if terms else 1.0

    # Second: if path contains numeric indices, try searching through arrays
    parts = path.split(".")
    return _search_array_elements(output, parts, 0, terms)


def _search_array_elements(obj, parts: list[str], idx: int, terms: list[str]) -> float:
    """Recursively search through array elements for matching terms."""
    if idx >= len(parts):
        if isinstance(obj, (dict, list)):
            import json
            value = json.dumps(obj, ensure_ascii=False).lower()
        else:
            value = str(obj).lower() if obj is not None else ""
        found = sum(1 for t in terms if t.lower() in value)
        return found / len(terms) if terms else 1.0

    part = parts[idx]

    if isinstance(obj, dict) and part in obj:
        return _search_array_elements(obj[part], parts, idx + 1, terms)
    elif isinstance(obj, list):
        # Try numeric index first
        try:
            num_idx = int(part)
            if num_idx < len(obj):
                return _search_array_elements(obj[num_idx], parts, idx + 1, terms)
        except ValueError:
            pass
        # Search all array elements
        best = 0.0
        for item in obj:
            score = _search_array_elements(item, parts, idx, terms)
            best = max(best, score)
            # Also try skipping this level (array element is dict with the key)
            if isinstance(item, dict) and part in item:
                score2 = _search_array_elements(item[part], parts, idx + 1, terms)
                best = max(best, score2)
        return best

    return 0.0


def score_contains_check(output: dict, ground_truth: dict) -> float:
    """Score 3: Do output values contain required terms from ground truth?

    Checks both required_terms and title_must_contain.
    Returns mean recall across all fields.
    """
    required_terms = _extract_required_terms(ground_truth)
    title_checks = _extract_title_must_contain(ground_truth)

    field_scores = []

    # Check required_terms
    for path, terms in required_terms:
        if not terms:
            continue
        field_score = _find_matching_value(output, path, terms)
        field_scores.append(field_score)

    # Check title_must_contain
    for path, terms in title_checks:
        if not terms:
            continue
        # For title checks, we look at the keys/titles in the output
        import json
        output_str = json.dumps(output, ensure_ascii=False).lower()
        found = sum(1 for t in terms if t.lower() in output_str)
        field_scores.append(found / len(terms))

    if not field_scores:
        return 1.0  # No terms to check

    return sum(field_scores) / len(field_scores)


def score(output: dict, ground_truth: dict, schema: dict,
          weights: dict | None = None) -> ScoringResult:
    """Main scoring function. Combines all three scoring dimensions.

    Args:
        output: The LLM's JSON output
        ground_truth: The expected output with required_terms annotations
        schema: The JSON schema
        weights: Score weights dict (schema_valid, key_match, contains_check)

    Returns:
        ScoringResult with all metrics and total score (0-100)
    """
    if weights is None:
        weights = {"schema_valid": 0.2, "key_match": 0.4, "contains_check": 0.4}

    schema_valid = score_schema_valid(output, schema)
    key_precision, key_recall, key_f1 = score_key_match(output, ground_truth)
    contains_recall = score_contains_check(output, ground_truth)

    total = (
        schema_valid * weights["schema_valid"]
        + key_f1 * weights["key_match"]
        + contains_recall * weights["contains_check"]
    )
    total_scaled = total * 100

    return ScoringResult(
        schema_valid=schema_valid,
        key_precision=key_precision,
        key_recall=key_recall,
        key_f1=key_f1,
        contains_recall=contains_recall,
        total=total_scaled,
        details={
            "weights": weights,
            "schema_valid_weighted": schema_valid * weights["schema_valid"] * 100,
            "key_match_weighted": key_f1 * weights["key_match"] * 100,
            "contains_weighted": contains_recall * weights["contains_check"] * 100,
        },
    )
