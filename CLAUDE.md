# Ralph Loop Prompt Optimizer

## Was ist das?
Ein CLI-Tool das System-Prompts automatisch von Null optimiert. Es nutzt das "Ralph Loop" Pattern:
ein Bash `while true` Loop, jeder Turn ein frischer Agent-Kontext, Git als Gedächtnis.

## Projektstruktur
- `run.sh` — Bash Entry-Point (Ralph Loop)
- `src/optimize.py` — Optimizer-Agent: liest Git-History, schreibt neuen Prompt
- `src/evaluate.py` — Target-LLM aufrufen + Scorer
- `src/scorer.py` — Deterministischer Scorer (Schema + Keys + Contains)
- `src/utils.py` — Git-Helpers, Config-Loader
- `tasks/` — Task-Ordner mit Schema, Dokumenten, Ground Truth
- `prompts/system-prompt.txt` — wird iterativ vom Loop geschrieben
- `results/scores.jsonl` — Score-History (append-only)

## Wie starten?
```bash
./run.sh tasks/example claude    # Claude als Target
./run.sh tasks/example gpt       # GPT als Target
```

## Neuen Task erstellen
Neuer Ordner unter `tasks/` mit:
- `schema.json` — JSON-Schema für den gewünschten Output
- `documents/*.md` — Input-Dokumente
- `ground-truth/*.json` — Erwarteter Output pro Dokument (Dateiname = Dokumentname)

## Kern-Prinzipien
- Git als Gedächtnis: Jeder Turn = ein Commit
- Ratchet: Score darf nie sinken, sonst Revert
- Deterministischer Scorer: kein LLM-as-Judge
- Frischer Kontext pro Turn: kein State außer Git + Dateien
