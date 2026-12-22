# Contributing to WATCHKEEP

Thanks for helping build an agent that people trust with their infrastructure.
The bar is high on purpose.

## Ground rules

1. **Docs, then tests, then code.** Any behavior change starts with the
   documentation that states the contract, then the tests that enforce it,
   then the implementation.
2. **Mutations never run inside an LLM process.** The MCP chat surface stays
   read-only plus the guarded readwrite surface. All other mutations run as
   deterministic recipes in the executor process
   ([src/watchkeep/change_control.py](src/watchkeep/change_control.py)).
3. **Fail closed.** Missing or failed sources are UNKNOWN or degraded, never
   healthy. Unknown target classes default to protected.
4. **No site-specific values in shared logic.** Node names, VMIDs, bridges,
   storage names and subnets belong in configuration (`fleet.yaml`,
   environment), never in `src/`.
5. **Secrets stay out.** Never commit or log credentials. Errors are
   sanitized to class names plus a hint.
6. **Adapters:** fixed endpoints, verified TLS through `tls_context`, bounded
   responses, explicit field projection. See
   `.cursor/rules/watchkeep-adapters.mdc` for the checklist.

## Workflow

1. Fork, create a branch.
2. Run the full offline suite:

   ```bash
   python -m unittest discover -s tests -v
   ```

3. If you touched the MCP surface, run the stdio check (requires the `mcp`
   extra):

   ```bash
   python -m pip install -e '.[mcp]'
   python scripts/mcp_stdio_check.py
   ```

4. Update `tests/test_mcp_sdk.py` and `scripts/mcp_stdio_check.py` expected
   tool sets together with any registry change; they must never drift.
5. Keep commits small, with messages that say what changed and why.

## Adding a service adapter

1. Write `src/watchkeep/<service>_readonly.py` following the adapter rules.
2. Add its broker handler in `make_broker` and its name in
   `broker.ALLOWED_TOOLS`.
3. Add a `ToolSpec` in `src/watchkeep/tools.py`.
4. If it belongs in a skill, add it to `SKILLS` in `agent.py`.
5. Add offline tests: fixed paths, field projection, redaction, oversize,
   malformed input, UNKNOWN on failure. Use injected transports.
6. Update the MCP expected tool sets (step 4 above).

## Reporting issues

Include what you ran, what you expected, and sanitized output. Redact
addresses, tokens and hostnames; treat journal and snapshot output as
sensitive. Security issues: see [SECURITY.md](SECURITY.md), report privately.

## License

By contributing you agree that your contributions are licensed under the
Apache-2.0 license of this repository.
