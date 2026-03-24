#!/bin/bash
set -euo pipefail

# ============================================================
# Ralph Loop Prompt Optimizer — Main Entry Point
#
# Usage: ./run.sh <task-dir> [model] [max-iterations]
#   task-dir:       Path to task folder (e.g. tasks/example)
#   model:          Target model shorthand: claude, gpt, gemini (default: claude)
#   max-iterations: Max optimization turns (default: 20)
# ============================================================

TASK_DIR="${1:?Usage: ./run.sh <task-dir> [model] [max-iterations]}"
TARGET_MODEL="${2:-claude}"
MAX_ITERATIONS="${3:-20}"

# Resolve to absolute path if relative
TASK_DIR="$(cd "$(dirname "$TASK_DIR")" && pwd)/$(basename "$TASK_DIR")"

# Branch name includes model and timestamp
BRANCH="run-${TARGET_MODEL}-$(date +%s)"

echo "==========================================="
echo " Ralph Loop Prompt Optimizer"
echo "==========================================="
echo " Task:       $TASK_DIR"
echo " Model:      $TARGET_MODEL"
echo " Iterations: $MAX_ITERATIONS"
echo " Branch:     $BRANCH"
echo "==========================================="
echo ""

# ---- Ensure Git is initialized ----
if ! git rev-parse --is-inside-work-tree &>/dev/null; then
    echo "[INIT] Initializing git repository..."
    git init
    git config user.email "prompt-evolver@local"
    git config user.name "Prompt Evolver"
    git add -A
    git commit -m "Initial commit" --allow-empty
fi

# ---- Create run branch ----
git checkout -b "$BRANCH"

# ---- Start with empty prompt ----
> prompts/system-prompt.txt
mkdir -p results

# Initial score entry
echo '{"turn":0,"score":0,"schema_valid":0,"key_precision":0,"key_recall":0,"contains_recall":0,"hypothesis":"Empty prompt — baseline","timestamp":"'$(date -u +%Y-%m-%dT%H:%M:%SZ)'"}' > results/scores.jsonl

git add -A
git commit -m "Turn 0: Empty system prompt — Score 0.00"

echo ""
echo "=== Starting optimization loop ==="
echo ""

# Track the best score seen so far (ratchet baseline)
BEST_SCORE="0.00"

for i in $(seq 1 "$MAX_ITERATIONS"); do
    echo "============================================"
    echo "  Turn $i / $MAX_ITERATIONS"
    echo "============================================"

    # 1. Optimizer-Agent: reads git log, writes new prompt
    echo "[1/4] Running optimizer agent..."
    GIT_LOG=$(git log --oneline -20)
    HYPOTHESIS=$(python -m src.optimize \
        --task-dir "$TASK_DIR" \
        --prompt-file prompts/system-prompt.txt \
        --git-log "$GIT_LOG")
    echo "  Hypothesis: $HYPOTHESIS"

    # 2. Evaluate: Target-LLM + Scorer
    echo "[2/4] Evaluating with $TARGET_MODEL..."
    SCORE=$(python -m src.evaluate \
        --task-dir "$TASK_DIR" \
        --prompt-file prompts/system-prompt.txt \
        --model "$TARGET_MODEL" \
        --turn "$i" \
        --hypothesis "$HYPOTHESIS")
    echo "  Score: $SCORE"

    # 3. Commit
    echo "[3/4] Committing..."
    git add -A
    git commit -m "Turn $i: Score $SCORE — $HYPOTHESIS"

    # 4. Ratchet-Check: score must not drop below best
    echo "[4/4] Ratchet check..."

    # Compare using Python for reliable float comparison
    RATCHET_RESULT=$(python3 -c "
import json, sys
lines = open('results/scores.jsonl').readlines()
lines = [l.strip() for l in lines if l.strip()]
if len(lines) < 2:
    print('KEEP')
    sys.exit(0)
current = json.loads(lines[-1])['score']
# Best score from all previous entries (excluding current)
best_prev = max(json.loads(l)['score'] for l in lines[:-1])
if current >= best_prev:
    print('KEEP')
else:
    print(f'REVERT:{best_prev}')
")

    if [[ "$RATCHET_RESULT" == "KEEP" ]]; then
        echo "  ✓ Score $SCORE >= previous best — keeping"
        # Update best score
        BEST_SCORE=$(python3 -c "print(max($BEST_SCORE, $SCORE))")
    else
        PREV_BEST="${RATCHET_RESULT#REVERT:}"
        echo "  ✗ Score $SCORE < best $PREV_BEST — REVERTING"

        # Revert the commit
        git revert HEAD --no-edit

        # Also revert the score entry: append a "reverted" entry with the previous best score
        python3 -c "
import json
from datetime import datetime, timezone
entry = {
    'turn': $i,
    'score': float('$SCORE'),
    'reverted': True,
    'reverted_to_best': float('$PREV_BEST'),
    'hypothesis': '$HYPOTHESIS (REVERTED)',
    'timestamp': datetime.now(timezone.utc).isoformat(),
}
with open('results/scores.jsonl', 'a') as f:
    f.write(json.dumps(entry) + '\n')
"
        git add -A
        git commit -m "Turn $i: REVERTED (Score $SCORE < best $PREV_BEST)"
    fi

    echo ""
done

echo "==========================================="
echo " Optimization complete!"
echo "==========================================="
echo ""
echo "Best prompt is in: prompts/system-prompt.txt"
echo "Score history:      results/scores.jsonl"
echo ""
echo "Git history:"
git log --oneline
echo ""

# Print final stats
python3 -c "
import json
lines = open('results/scores.jsonl').readlines()
entries = [json.loads(l) for l in lines if l.strip()]
scores = [e['score'] for e in entries if not e.get('reverted')]
reverts = sum(1 for e in entries if e.get('reverted'))
print(f'  Total turns: {len(entries)}')
print(f'  Reverts:     {reverts}')
print(f'  Best score:  {max(scores):.2f}')
print(f'  Start score: {scores[0]:.2f}')
print(f'  Final score: {scores[-1]:.2f}')
"
