---
name: watchkeep-doctor
description: Run Watchkeep configuration preflight (doctor) without printing secrets. Use when onboarding or when sources report UNKNOWN unexpectedly.
---

# Watchkeep doctor

Arguments: $ARGUMENTS (optional extra flags such as --live).

1. Run `python -m watchkeep.cli doctor` (add `--live` only when the operator wants live source checks and credentials are configured).
2. Report configured booleans and live-check statuses exactly as printed. The output never contains secret values; keep it that way.
3. For any source showing unknown, name the missing configuration by variable name only (see `.env.example`) and stop. Do not invent endpoints or credentials.
