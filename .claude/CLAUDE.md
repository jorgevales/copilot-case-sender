# Project notes for cloud sessions (phone / claude.ai/code)

The full project notes are `Copilot.md` at the repository root: read it first, every session.

Rules that matter most away from the work computer:

- The owner is a medium beginner: plain language, minimal jargon.
- One branch only: `live`. Push every finished change to `live` (tests green first).
- The repository is PUBLIC: never write a page address, host, brand pattern, name or account of System 1 / System 2
  into the code. They live only in the git-ignored settings on the work VDI.
- Never commit `Combined JavaScript file (.js).js`, `sender_config.json`, tokens or anything from the VDI.
- A cloud session cannot reach the VDI, System 1, System 2, Mission Control or the S: drive: say so, and label what
  you could not run as *Proposed* (only fakes and tests ran here).
- Tests: `SENDER_TEST_ROOT=<scratch folder> python -B -m pytest -p no:cacheprovider tests`.
- The app's web source is `ui/web` (Next.js); after changing it, rebuild the committed `ui/static` with
  `bash ui/web/build.sh <a folder outside the repository>`.
- No Co-Authored-By lines in commits.
