# Ralph Loop Prompt Optimizer

Iterative system prompt optimization via Git. Uses the "Ralph Loop" pattern: a Bash `while true` loop where each turn gets a fresh agent context, Git serves as memory, and a ratchet mechanism prevents score regressions.

## Quick Start

```bash
# Install dependencies
pip install -e .

# Set API key (at least one)
export ANTHROPIC_API_KEY=sk-...
# export OPENAI_API_KEY=sk-...
# export GOOGLE_API_KEY=...

# Run optimization
./run.sh tasks/example claude       # Claude as target
./run.sh tasks/example gpt          # GPT as target
./run.sh tasks/example gemini       # Gemini as target
./run.sh tasks/example claude 10    # Limit to 10 iterations
```

## How It Works

1. **Start**: Empty system prompt, Score 0
2. **Optimizer Agent** reads git history (scores, hypotheses, reverts) and writes a new prompt
3. **Evaluate**: Send each document through the target LLM with the new prompt, score the output
4. **Ratchet**: If score dropped below the best → `git revert`
5. **Repeat** for N iterations

Each turn = one git commit. The git log IS the dashboard.

## Scoring (Deterministic, No LLM-as-Judge)

| Dimension | Weight | Description |
|-----------|--------|-------------|
| Schema Valid | 0.2 | Is the output valid JSON matching the schema? |
| Key Match | 0.4 | F1 of structural key paths vs ground truth |
| Contains Check | 0.4 | Do required terms appear in the right fields? |

## Create a New Task

Create a folder under `tasks/` with:

```
tasks/my-task/
├── schema.json              # JSON Schema for desired output
├── documents/
│   ├── doc1.md              # Input documents
│   └── doc2.md
└── ground-truth/
    ├── doc1.json            # Expected output with required_terms
    └── doc2.json
```

Ground truth files support `required_terms` (list of strings that must appear in the output value) and `title_must_contain` (terms that must appear in the output keys).

## Configuration

Edit `config.yaml`:

```yaml
optimizer_model: claude-sonnet-4-20250514   # Model for the optimizer agent
target_model: claude-sonnet-4-20250514      # Default target model
max_iterations: 20

score_weights:
  schema_valid: 0.2
  key_match: 0.4
  contains_check: 0.4
```

API keys via environment variables: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GOOGLE_API_KEY`.
