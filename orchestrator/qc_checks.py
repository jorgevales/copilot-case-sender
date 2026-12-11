"""Automatic checks from the System 2 snapshot (user, 2026-12-11), on every Repurchase - shown to you on the case and
sent to the AI reviewer with the case.  Plain rules, no guessing: a value that cannot be read is "unknown", never a
pass.  Also "Needs you": one verdict per case from everything the assistant knows (stdlib only, imported by the app).

Each check -> {"id", "label", "state": ok / warn / fail / unknown, "detail"}.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DETAILS = "Nine Account Detail Sections"
CHECKED = {"REPURCHASE"}
BAD_FLAGS = {"ccla managed fund"}                   # active = salmon in the user's userscript: stop and look


def words(text) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).strip()


def money(text) -> Decimal | None:
    """'£1,234.50' / '1234.5' / '(12.00)' -> Decimal; None when it is not one amount."""
    t = str(text or "").replace(",", "").replace("£", "").replace("GBP", "").strip()
    neg = t.startswith("(") and t.endswith(")")
    try:
        v = Decimal(t.strip("()").strip())
    except InvalidOperation:
        return None
    return -v if neg else v


def section(snap: dict, name: str) -> dict:
    return (((snap or {}).get(DETAILS) or {}).get(name) or {}).get("data") or {}


def holdings_rows(snap: dict) -> list:
    return [r for t in section(snap, "10 Portfolio").get("Holdings") or [] for r in t.get("rows") or []]


def value_of(row: dict) -> Decimal | None:
    """A holding row's value: the first column named like value / valuation / market value with an amount."""
    for k, v in row.items():
        if "valu" in k.casefold() and money(v) is not None:
            return money(v)
    return None


def checks(case: dict, snap: dict | None) -> list:
    if not snap:
        return [{"id": "snapshot", "label": "System 2 snapshot", "state": "unknown", "detail": "no snapshot yet"}]
    out = []
    def add(id_, label, state, detail="", issue=""):  # issue: the problem in plain words, for "Needs you"
        out.append({"id": id_, "label": label, "state": state, "detail": detail, **({"issue": issue} if state in ("warn", "fail") else {})})
    fund, amount = words(case.get("fund")), money(case.get("amount"))
    rows = holdings_rows(snap)
    held = [r for r in rows if fund and any(fund in words(v) or (words(v) and words(v) in fund) for v in r.values()
                                             if len(words(v)) > 6)]
    if not fund:
        add("fund", "Fund is held", "unknown", "the case shows no fund name")
    elif not rows:
        add("fund", "Fund is held", "unknown", "no holdings were read from Portfolio")
    else:
        add("fund", "Fund is held", "ok" if held else "fail", "found in Portfolio" if held else "not in the Portfolio holdings",
            "Fund not found in the Portfolio holdings")
    value = next((value_of(r) for r in held if value_of(r) is not None), None)
    if amount is None or value is None:
        add("amount", "Amount within the holding", "unknown",
            "the case amount could not be read" if amount is None else "the holding's value could not be read")
    else:
        add("amount", "Amount within the holding", "ok" if amount <= value else "fail", f"{amount:,.2f} of {value:,.2f}",
            f"Amount {amount:,.2f} is above the holding ({value:,.2f})")
    sus = section(snap, "07 Suspended Activity")
    stops = {"Withdrawals": (sus.get("Payments") or {}).get("Withdrawals"), "Sells": (sus.get("Transactional") or {}).get("Sells")}
    on = [k for k, v in stops.items() if v is True]
    add("suspended", "No suspended withdrawals or sells", "fail" if on else "unknown" if all(v is None for v in stops.values()) else "ok",
        ("suspended: " + ", ".join(on)) if on else "", "Suspended activity: " + ", ".join(on))
    active = [(panel, name) for panel, flags in section(snap, "09 Flags and Custom Details").items() if isinstance(flags, dict)
              for name, f in flags.items() if isinstance(f, dict) and f.get("Active") is True]
    bad = [n for _, n in active if words(n) in BAD_FLAGS]
    add("flags", "No active flags", "fail" if bad else "warn" if active else "ok", ", ".join(n for _, n in active),
        "Active flag: " + ", ".join(n for _, n in active))
    banks = section(snap, "05 Banking Details").get("Bank Accounts") or []
    settles = [str(v).strip().casefold() for b in banks for k, v in b.items() if "settlement" in k.casefold()]
    add("bank", "Settlement bank account", "fail" if not banks else "ok" if "yes" in settles else "warn",
        "no bank account" if not banks else f"{len(banks)} bank account(s)" + ("" if "yes" in settles else ", none marked Settlements Account: Yes"),
        "No bank account" if not banks else "No bank account marked Settlements Account: Yes")
    deals = section(snap, "11 Deals").get("Deals") or []
    same = [d for d in deals if amount is not None and money(d.get("Net Consideration")) is not None
            and abs(money(d.get("Net Consideration"))) == abs(amount) and (not fund or fund in words(d.get("Fund Name")) or words(d.get("Fund Name")) in fund)]
    add("duplicate", "No matching recent deal", "warn" if same else "ok" if deals or section(snap, "11 Deals") else "unknown",
        ("same fund and amount on " + ", ".join(d.get("Date Created", "?") for d in same[:3])) if same else "",
        "Possible duplicate: a deal with the same fund and amount on " + ", ".join(d.get("Date Created", "?") for d in same[:3]))
    return out


OUTCOME_LABEL = {"GOOD_TO_GO": "Good to go", "GOOD_TO_GO_WITH_REGISTER_ACTIONS": "Good to go with Register actions",
                 "REFER_TO_CCLA": "Refer to CCLA", "REINDEX": "Reindex", "PEND": "Pend", "MANUAL_REVIEW_REQUIRED": "Manual review"}


def ai_reasons(review: dict | None, checks: list) -> list:
    """What the AI reviewer's answer adds to "Needs you": anything not Good to go, its red flags, manual-review
    reasons and unverifiable items, and where it disagrees with the automatic sufficiency check."""
    if not review:
        return []
    out, outcome = [], review.get("overall_outcome", "")
    if outcome != "GOOD_TO_GO":
        n_ref, n_act = len(review.get("adhoc_reasons") or []), len(review.get("register_actions") or [])
        extra = ", ".join(x for x in (f"{n_ref} referral reason{'s' * (n_ref != 1)}" if n_ref else "",
                                      f"{n_act} Register action{'s' * (n_act != 1)}" if n_act else "") if x)
        out.append(f"AI: {OUTCOME_LABEL.get(outcome, outcome)}" + (f" ({extra})" if extra else ""))
    out += ["AI red flag: " + x for x in review.get("red_flags") or []]
    out += ["AI manual review: " + x for x in review.get("manual_review_reasons") or []]
    if review.get("unverifiable_items"):
        out.append(f"AI could not verify {len(review['unverifiable_items'])} item(s)")
    mine = next((c["state"] for c in checks if c.get("id") == "amount"), "")
    theirs = (review.get("sufficiency") or {}).get("result", "")
    if (mine == "ok" and theirs in ("INSUFFICIENT", "BORDERLINE")) or (mine == "fail" and theirs == "SUFFICIENT"):
        out.append(f"AI and the automatic check disagree on sufficiency (AI: {theirs.lower()})")
    return out


def needs_you(case: dict) -> dict:
    """{"ready": bool, "reasons": [...]} - what a person must look at before submitting (they always submit)."""
    reasons = []
    if case.get("state") == "failed":
        reasons.append(case.get("note") or "System 2 snapshot failed")
    prep = case.get("prep") or {}
    if prep.get("state") == "failed":
        reasons.append("Prepare: " + (prep.get("note") or "failed"))
    elif prep.get("note"):
        reasons += [n.strip() for n in prep["note"].split(";") if n.strip()]
    for c in case.get("checks") or []:
        if c["state"] in ("fail", "warn"):
            reasons.append(c.get("issue") or c["label"] + (": " + c["detail"] if c.get("detail") else ""))
    mc = case.get("mc") or {}
    if mc.get("state") in ("failed", "unknown"):
        reasons.append("AI review: " + (mc.get("note") or mc["state"]))
    reasons += ai_reasons(mc.get("review"), case.get("checks") or [])
    fill = case.get("fill") or {}
    if fill.get("state") == "failed":
        reasons.append("AI answers could not be set in the checklists: " + (fill.get("note") or ""))
    elif fill.get("state") in ("waiting", "running"):
        reasons.append("Checklists are being updated from the AI answers")
    done = prep.get("state") in ("done", "check")
    return {"ready": done and not reasons, "reasons": reasons, "waiting": not done and not reasons}
