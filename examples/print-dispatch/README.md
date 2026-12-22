# Printer dispatch adapter example

A standalone example of the WATCHKEEP physical-actuator gate pattern,
extracted from the infrastructure agent so the pattern can be reused for any
device that must never receive a model's impulses directly.

`dispatch_adapter.py` is the complete adapter: gate verification, the
append-only ledger, and a single-attempt HTTP transport for a Flashforge
Creator 5 Pro over LAN. It depends on nothing but the Python standard
library.

## The pattern

1. **Verify the artifact by hash.** The archived G-code file must hash to the
   exact value recorded in the slice record, the evidence JSON and the
   approved plan. Any mismatch refuses the dispatch.
2. **Hard gate the operator attestations.** Machine model match, exactly one
   toolhead, a filament confirmation string and a plate-clear confirmation
   are required arguments, not options.
3. **Ledger everything.** Each job gets a unique ID and an append-only JSONL
   trail: `PREPARED`, `UPLOADED`, `STARTED`, `FAILED` or `UNKNOWN`.
4. **Never retry the unknown.** An upload or start that times out or errors
   is recorded `UNKNOWN` and permanently blocks any later dispatch for the
   same unit/attempt/toolpath. A human checks the physical device.
5. **Triple-gate live dispatch.** `--live` plus `WATCHKEEP_PRINTER_LIVE=1`
   plus printer credentials from the environment (never the command line)
   plus printer-readiness evidence captured at dispatch time.

## Run it

```bash
python dispatch_adapter.py plan \
  --gcode plate_1.gcode \
  --slice-json slice.json \
  --evidence-json evidence.json \
  --plan-json plan.json \
  --unit 11111111-1111-1111-1111-111111111111 \
  --product 22222222-2222-2222-2222-222222222222 \
  --attempt 1 \
  --filament-confirmed "PLA spool A on T0" \
  --plate-clear \
  --ledger ./ledger.jsonl
```

Without `--live` the run verifies every gate, prints the plan and records a
`PREPARED` ledger entry; nothing is sent to any device.

## Tests

```bash
python -m unittest test_dispatch_adapter -v
```

The tests use a fake transport; no printer is needed.

## Where is the pipeline?

The caller that produces `slice.json`, `evidence.json` and `plan.json` (the
model-to-toolpath pipeline this adapter dispatches for) lives in the print
project that uses this pattern, not in the WATCHKEEP core repository.
