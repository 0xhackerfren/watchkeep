# Release checklist: v1.0.0

Ordered ship checklist for the first public release. Work through the steps
in order and do not skip the scrub gates.

1. Full tests green: run the complete unit suite and the MCP stdio check
   (`.venv\Scripts\python.exe -m unittest discover -s tests -v` and
   `.venv\Scripts\python.exe scripts\mcp_stdio_check.py` on Windows).
2. History audit: run `scripts/history_audit.py` in stream mode over the full
   private history and confirm no client data appears in any commit.
3. Staging scrub: run `scripts/sync_public.py` to stage a public tree in a
   temp directory, scan the staging tree with `.gitleaks.toml`, and grep the
   staging tree clean of client names, hosts, and secrets before proceeding.
4. Create the PUBLIC repo from the staging tree only. Never push private
   history to the public remote; the first public commit is the scrubbed
   staging tree.
5. PyPI trusted publishing: configure a pending publisher on PyPI for the
   public repo and the release workflow, so `release.yml` can publish by
   trusted publishing (OIDC) without stored tokens.
6. Tag `v1.0.0`: pushing the tag triggers `.github/workflows/release.yml`
   (tests, trusted publishing to PyPI, multi-arch image to GHCR).
7. Verify the release: check the PyPI project page and the GHCR image, then
   run the container demo from the published image.
8. Record the 90s demo GIF and update the README badges (PyPI, GHCR, CI)
   to point at the public release.
9. Calendar follow-ups (operator only):
   - awesome-selfhosted: a human makes the submission at first release plus
     4 months. Requirements:
     https://github.com/awesome-selfhosted/awesome-selfhosted/blob/master/CONTRIBUTING.md
   - community-scripts: eligibility at 1000+ stars and 6+ months, submitted
     via DevScripts. The bare-metal CT script in this repo is ready for
     that submission. Details:
     https://github.com/community-scripts/ProxmoxVE
10. Launch posts: r/selfhosted and Show HN, linking the public repo, the
    PyPI page, and the demo.
11. Rollback if needed: yank the PyPI release, delete the GHCR tag, and ship
    a fix-forward release from a re-scrubbed staging tree (repeat steps 2
    and 3 first). Never force-push rewritten history to the public repo.
