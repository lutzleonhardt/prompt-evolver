"""Git helpers, config loader, and shared utilities."""

import json
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Config:
    optimizer_model: str = "claude-sonnet-4-20250514"
    target_model: str = "claude-sonnet-4-20250514"
    max_iterations: int = 20
    score_weights: dict = field(default_factory=lambda: {
        "schema_valid": 0.2,
        "key_match": 0.4,
        "contains_check": 0.4,
    })


def load_config(config_path: str = "config.yaml") -> Config:
    """Load config from YAML file, falling back to defaults."""
    path = Path(config_path)
    if not path.exists():
        print(f"[WARN] Config {config_path} not found, using defaults", file=sys.stderr)
        return Config()

    with open(path) as f:
        raw = yaml.safe_load(f) or {}

    return Config(
        optimizer_model=raw.get("optimizer_model", Config.optimizer_model),
        target_model=raw.get("target_model", Config.target_model),
        max_iterations=raw.get("max_iterations", Config.max_iterations),
        score_weights=raw.get("score_weights", Config().score_weights),
    )


def resolve_model(cli_model: str | None, config: Config) -> str:
    """Resolve the target model from CLI shorthand or config.

    CLI shorthands:
      claude  -> config.target_model (if it contains 'claude', else claude-sonnet-4-20250514)
      gpt     -> gpt-4o
      gemini  -> gemini-2.0-flash
      <full>  -> passed through as-is
    """
    if cli_model is None:
        return config.target_model

    shortcuts = {
        "claude": config.target_model if "claude" in config.target_model else "claude-sonnet-4-20250514",
        "gpt": "gpt-4o",
        "gemini": "gemini-2.0-flash",
    }
    return shortcuts.get(cli_model.lower(), cli_model)


def model_provider(model: str) -> str:
    """Determine the provider from a model name."""
    m = model.lower()
    if "claude" in m or "anthropic" in m:
        return "anthropic"
    elif "gpt" in m or "o1" in m or "o3" in m or "o4" in m:
        return "openai"
    elif "gemini" in m or "google" in m:
        return "google"
    else:
        raise ValueError(f"Unknown model provider for: {model}")


# --- Git Helpers ---

def git_run(*args: str, check: bool = True) -> str:
    """Run a git command and return stdout."""
    result = subprocess.run(
        ["git"] + list(args),
        capture_output=True,
        text=True,
        check=check,
    )
    if result.returncode != 0 and check:
        print(f"[GIT ERROR] {result.stderr}", file=sys.stderr)
    return result.stdout.strip()


def git_log_oneline(n: int = 20) -> str:
    """Get the last n commits as one-line summaries."""
    return git_run("log", "--oneline", f"-{n}", check=False)


def git_commit(message: str) -> None:
    """Stage all changes and commit."""
    git_run("add", "-A")
    # Check if there's anything to commit
    result = subprocess.run(
        ["git", "diff", "--cached", "--quiet"],
        capture_output=True,
    )
    if result.returncode != 0:  # There are staged changes
        git_run("commit", "-m", message)
    else:
        print("[GIT] Nothing to commit", file=sys.stderr)


def git_revert_head() -> None:
    """Revert the last commit."""
    git_run("revert", "HEAD", "--no-edit")


def ensure_git_init() -> None:
    """Ensure we're in a git repo, init if not."""
    result = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        git_run("init")
        git_run("config", "user.email", "prompt-evolver@local")
        git_run("config", "user.name", "Prompt Evolver")


# --- Task Helpers ---

def load_task_schema(task_dir: str) -> dict:
    """Load the JSON schema for a task."""
    schema_path = Path(task_dir) / "schema.json"
    if not schema_path.exists():
        raise FileNotFoundError(f"Schema not found: {schema_path}")
    with open(schema_path) as f:
        return json.load(f)


def load_task_documents(task_dir: str) -> list[tuple[str, str]]:
    """Load all documents from a task. Returns [(name, content), ...]."""
    docs_dir = Path(task_dir) / "documents"
    if not docs_dir.exists():
        raise FileNotFoundError(f"Documents directory not found: {docs_dir}")

    docs = []
    for doc_path in sorted(docs_dir.glob("*.md")):
        name = doc_path.stem
        content = doc_path.read_text()
        docs.append((name, content))

    if not docs:
        raise ValueError(f"No .md documents found in {docs_dir}")
    return docs


def load_ground_truth(task_dir: str, doc_name: str) -> dict:
    """Load ground truth for a specific document."""
    gt_path = Path(task_dir) / "ground-truth" / f"{doc_name}.json"
    if not gt_path.exists():
        raise FileNotFoundError(f"Ground truth not found: {gt_path}")
    with open(gt_path) as f:
        return json.load(f)


def load_last_score_details(scores_path: str = "results/scores.jsonl") -> dict | None:
    """Load the last score entry from the JSONL log."""
    path = Path(scores_path)
    if not path.exists():
        return None

    lines = path.read_text().strip().split("\n")
    lines = [l for l in lines if l.strip()]
    if not lines:
        return None

    return json.loads(lines[-1])


def append_score(score_entry: dict, scores_path: str = "results/scores.jsonl") -> None:
    """Append a score entry to the JSONL log."""
    path = Path(scores_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(score_entry) + "\n")


def get_previous_score(scores_path: str = "results/scores.jsonl") -> float:
    """Get the score from the second-to-last entry (for ratchet comparison)."""
    path = Path(scores_path)
    if not path.exists():
        return 0.0

    lines = path.read_text().strip().split("\n")
    lines = [l for l in lines if l.strip()]
    if len(lines) < 2:
        return 0.0

    return json.loads(lines[-2]).get("score", 0.0)


def get_best_score(scores_path: str = "results/scores.jsonl") -> float:
    """Get the highest score ever achieved."""
    path = Path(scores_path)
    if not path.exists():
        return 0.0

    lines = path.read_text().strip().split("\n")
    lines = [l for l in lines if l.strip()]
    if not lines:
        return 0.0

    return max(json.loads(l).get("score", 0.0) for l in lines)
