"""SNAPSHOT TEST (the app's Snapshot screen, user 2026-12-11): ONE account through Part 2, exactly as a run does it (the
same plan, sign-in check, pause for a new sign-in, pages, checks and file), so a snapshot can be looked at in the app.

    python snapshot_test.py <account> [<client number>] [--keep]

Its progress goes to RUNTIME_ROOT\\qc-bar\\<user>\\snapshot-test.json (the app reads it).  A snapshot of that account
saved earlier today is set aside first (renamed ...replaced-<time>.json) so a fresh one is fetched; --keep reuses it.
"""
from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(os.path.abspath(__file__)).parent      # never .resolve(): it turns a mapped drive (S:) into its UNC form
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import qc_bar as QB                                 # noqa: E402  the assistant's Part 2 run (plan, check, pause)
from qc_bar import P, RP, sender                    # noqa: E402

TEST_ID = "SNAPSHOT-TEST"


def state_file(cfg) -> Path:
    return QB.bar_folder(cfg) / "snapshot-test.json"


class Tester(QB.Bar):
    """The assistant's run_part2, its status written for the app instead of the side bar."""

    def set(self, state: str, text: str, **extra):
        super().set(state, text, **extra)
        run = str(self.control.p.run) if self.control is not None else ""     # Continue after a new sign-in needs it
        write(self.cfg, state=state, text=text, account=self.account, runDir=run, **extra)


def write(cfg, **values) -> None:
    P.write_json(state_file(cfg), {**values, "at": P.now()})


def main(argv: list) -> int:
    args = [a for a in argv if not a.startswith("--")]
    account, client = P.norm_account(args[0] if args else ""), (args[1] if len(args) > 1 else "").strip()
    cfg = sender.load_config()
    if not account:
        write(cfg, state="failed", text="No account number given", account="")
        return 2
    write(cfg, state="checking", text="Starting", account=account)
    policy, problems = sender.validate_config(cfg)
    if problems:
        write(cfg, state="failed", text="Settings: " + "; ".join(problems), account=account)
        return 1
    rt = sender.bootstrap_storage(cfg, policy)
    try:
        RP.open_systems_edge(cfg, rt, "2")          # System 2 signs in there; Part 2 reads its cookies
    except Exception as exc:                        # noqa: BLE001
        write(cfg, state="failed", text=f"The systems Edge could not be opened ({type(exc).__name__})", account=account)
        return 1
    target = P.Paths(cfg.runtime_root, cfg.cases_root).snapshot(account)
    if target.is_file() and "--keep" not in argv:   # fetched fresh: today's earlier one is kept beside it
        target.rename(target.with_name(target.stem + f".replaced-{datetime.now():%H%M%S}.json"))
    tester = Tester(cfg, rt, None)
    tester.account = account
    paths, problem = asyncio.run(tester.run_part2(QB.plan_for([{"id": TEST_ID, "account": account, "client": client}])))
    snap = paths.snapshot(account) if paths else target
    if problem or not snap.is_file():
        failed = (P.read_json(paths.sub("status") / "part2-failed.json", {}) or {}) if paths else {}
        why = problem or str(failed.get(account) or "no snapshot was written - see logs\\part2.log in the run folder")
        partial = snap.with_name(snap.stem + ".incomplete.json")   # what was read, the failed sections marked
        write(cfg, state="failed", text=why[:500], account=account, runDir=str(paths.run) if paths else "",
              file=str(partial) if partial.is_file() else "")
        return 1
    write(cfg, state="done", text="Snapshot ready", account=account, file=str(snap), runDir=str(paths.run))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
