"""`muster decisions` and `muster ledger`: the human's side of muster's requests, from a command line.

Standalone has no chat channel, so the person (or the coordinator for them) lists the open requests and answers them
here, through the same request files and the same gateway.shape/compose the channels use."""

import fcntl
import json
import os
import re
import sys
import time

from . import config, core, decisions, events, gateway, ledger

ID = re.compile(r"[0-9a-f]{16}")
STALE = gateway.STALE


def fail(message, code=2):
    print(message, file=sys.stderr)
    return code


def covered(req):
    """(slot, design request id) when a design request of the same version stands in for the builder's Approval
    question: that request decides the slot (the channels hide it), else None. One still in play counts unless it chose
    another question: decisions._answer_approval gives its reply to this one."""
    slot = decisions.approval_slot(req)
    if slot is None or str(slot) in (req.get("partial") or {}):
        return None
    return next(((slot, r["id"]) for r in decisions.for_ledger(req["ledger"], "design")
                 if r["status"] in decisions.OPEN and r.get("proposal") == req["proposal"]
                 and (r.get("intent") or {}).get("question") in (None, req["id"])), None)


def slots(req, cover):
    """The questions answered here, in order: every one not answered yet (gateway.scan likewise), but the Approval
    question a design request decides (cover)."""
    return [n for n in range(len(req.get("questions") or []))
            if str(n) not in (req.get("partial") or {}) and not (cover and n == cover[0])]


def requests():
    """The open requests; a covered Approval question is left out and its note names who decides it. A request with
    nothing else left to answer is not listed."""
    out = []
    for r in decisions.open_requests():
        cover = covered(r) if r["status"] == "open" else None
        keep = slots(r, cover)
        if r["status"] != "open" or r.get("questions") and not keep:
            continue
        choices = r.get("choices") or []
        out.append({"id": r["id"], "kind": r["kind"], "ledger": r["ledger"], "run": r.get("run"),
                    "questions": [r["questions"][n] for n in keep],
                    "choices": [choices[n] for n in keep] if r.get("questions") else choices,
                    "actions": r.get("actions"), "recommended": r.get("recommended"), "card": r.get("card"),
                    "tool": r.get("tool")})
        if cover:
            out[-1]["note"] = (f"Its {r['questions'][cover[0]].get('header')} question is decided by design request "
                               f"{cover[1]}: answer that one; the questions here take one --choice each, in order.")
    return out


def reviewed_run(card):
    """Whether this done card is a run: its record exists (listed until a build request or archiving covers it)."""
    for path in (config.data_dir() / "runs" / card / "run.json", config.data_dir() / "intake" / card / "launch.json"):
        if path.is_file():
            try:
                json.loads(path.read_text())
            except (OSError, ValueError):
                return False  # a corrupt record is skipped, not a reason to hide every other card
            return True
    return False


def with_run(entry):
    try:
        return {**entry, "run": decisions.run_of(entry["ledger"])}
    except (OSError, ValueError, KeyError, core.CommandError):
        return entry


def reviews(cards):
    """Work the coordinator must review: design versions and finished builds that no request covers yet."""
    every = decisions.read_all(False) + decisions.read_all(True)
    builds = [r for r in every if r.get("kind") == "build"]
    found = []
    for card in cards:
        key, status = card.get("key") or "", card["status"]
        if key.startswith("design:"):
            _, led, v, sha = (key.split(":", 3) + [""] * 4)[:4]
            if not v[1:].isdigit():
                continue  # a malformed key is skipped, not a reason to hide every other card
            pin = {"version": int(v[1:]), "sha": sha}
            if (pin["version"] == (events.versions(led) or [0])[-1]
                    and not any(r.get("kind") == "design" and r.get("ledger") == led and r.get("proposal") == pin
                                for r in every)
                    and not any(r.get("proposal") == pin and r["status"] != "open"
                                for r in decisions.for_ledger(led, "question"))):
                found.append({"kind": "design", "ledger": led, "proposal": f"{v}:{sha}", "card": card["id"]})
        elif key.startswith("review:"):
            parts = key.split(":", 2)
            if len(parts) < 3:
                continue  # a malformed key is skipped, as for design:
            _, led, head = parts
            if not any(r.get("ledger") == led and r.get("head") == head for r in builds):
                found.append(with_run({"kind": "build", "ledger": led, "head": head, "card": card["id"]}))
        elif status == "done" and reviewed_run(card["id"]) and not any(r.get("ledger") == card["id"] for r in builds):
            found.append(with_run({"kind": "build", "ledger": card["id"], "card": card["id"]}))
    return found


def blocked(cards):
    return [{"card": c["id"], "title": c["title"], "block_kind": c["block_kind"],
             "reason": c["comments"][-1]["body"] if c["comments"] else ""} for c in cards if c["status"] == "blocked"]


def list_(args):
    out = {"requests": requests()}
    if config.standalone:
        cards = [c for c in ledger.cards(config.settings["board"]) if c["status"] != "archived"]
        out.update(reviews=reviews(cards), blocked=blocked(cards))
    if args.json:
        print(json.dumps(out))
        return
    for r in out["requests"]:
        asked = " | ".join(q["text"] for q in r["questions"]) or (r["tool"] or {}).get("name", "")
        print(f"{r['id']} {r['kind']} {r['ledger']} {json.dumps(asked)}")
    for r in out.get("reviews", []):
        print(f"review {r['kind']} {r['ledger']} {r.get('proposal') or r.get('head') or '-'} card {r['card']}")
    for b in out.get("blocked", []):
        print(f"blocked {b['card']} {json.dumps(b['title'])} {b['block_kind']} {json.dumps(b['reason'])}")
    if any(r["kind"] == "design" for r in out.get("reviews", [])):
        print("Next: muster recommend-design <ledger> --proposal v<n>:<sha> --choice approve|revise|judgment --review FILE")
    if any(r["kind"] == "build" for r in out.get("reviews", [])):
        print("Next: muster recommend <ledger> --pr URL --head SHA --choice merge|send-back|nothing --review FILE "
              "--activation FILE")


def show(args):
    try:
        print(json.dumps(decisions.load(args.id), indent=2))
    except FileNotFoundError:
        return fail(f"no request {args.id}")
    except ValueError as error:
        return fail(f"request {args.id} is unreadable: {error}")


def stale(req):
    """Why an open request must not be shown, else None; the request is ended first."""
    if req["kind"] in ("question", "permission") and not req.get("held") and time.time() - req.get("alive", req.get("created_at", 0)) > gateway.ALIVE_MAX:
        decisions.transition(req["id"], ("open", "answered"), "stale", outcome=STALE)
        return STALE
    if req["kind"] in ("build", "feedback") and (why := decisions.obsolete(req)):
        decisions.transition(req["id"], ("open",), "stale", outcome=f"Not shown: {why}")
        return f"Not shown: {why}"


def running(boot):
    """Whether the `cli:<pid>` that took a request is still alive; any other boot value counts as alive."""
    if not str(boot).startswith("cli:"):
        return True
    try:
        os.kill(int(boot[4:]), 0)
    except ProcessLookupError:
        return False
    except (ValueError, PermissionError):
        pass
    return True


def sweep():
    """The gateway scan's housekeeping, for standalone's `muster flush`: settle and execute the answered requests,
    recover what a dead `answer` command left executing, then stale the dead ones. One sweep at a time; busy: the next
    flush."""
    path = decisions.root() / "sweep.lock"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = open(path, "w")
    except OSError as caught:
        core.log("decisions", f"sweep: {caught!r}")
        return
    with lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        for req in decisions.open_requests():
            rid, kind = req["id"], req["kind"]
            try:
                if req["status"] == "executing":  # the snapshot may predate an `answer` command that has since finished
                    req = decisions.load(rid)
                if kind == "design" and req["status"] == "executing":
                    decisions.settle_design(req)
                elif kind in ("build", "feedback", "design") and req["status"] == "answered":
                    decisions.execute(rid, f"cli:{os.getpid()}")
                elif kind in ("build", "feedback") and req["status"] == "executing" and not running(req.get("executing_boot", "")):
                    # ponytail: a cli:<pid> whose pid was reused after a reboot stays executing; add a start-time check if seen
                    decisions.recover(req)
            except Exception as caught:  # noqa: BLE001 - one poisoned request must not stop the others
                core.log("decisions", f"sweep {rid}: {caught!r}")
        for req in decisions.open_requests():
            try:
                # ponytail: one gh call per open build per flush; throttle like gateway's shared.CHECK_EVERY if rate limits bite
                if req["kind"] in ("question", "permission") or req["status"] == "open":
                    stale(req)
            except Exception as caught:  # noqa: BLE001
                core.log("decisions", f"sweep {req['id']}: {caught!r}")


def values(req, args, keep):
    """The answer for each question in `keep`, or an error string."""
    count = len(keep)
    if not count:
        return []  # nothing left to answer: answered, ended, or decided by a design request (answer says which)
    if args.text is not None:
        return [args.text] if count == 1 else "--text answers one question; this request has several"
    if len(args.choice or []) != count:
        return f"give --choice once per question ({count})"
    for n, value in zip(keep, args.choice):
        if gateway.shape(req, n, value)[1] in (None, []):  # free text, or an empty multi-select
            return f"{value!r} is not a non-empty selection from {req['choices'][n]}"
    return args.choice


def answer(args):
    if not config.standalone:
        return fail("answer in your chat channel")
    if os.environ.get("MUSTER_PANE"):
        return fail("a builder pane cannot answer its own request")
    try:
        req = decisions.load(args.id)
    except FileNotFoundError:
        return fail(f"no request {args.id}")
    rid, kind = args.id, req["kind"]
    if args.message and not args.deny:
        return fail("--message goes with --deny")
    if kind == "permission":
        if not (args.allow or args.deny):
            return fail("a permission request takes --allow or --deny")
        got = {"decision": "allow"} if args.allow else {"decision": "deny", **({"message": args.message} if args.message else {})}
    elif args.allow or args.deny:
        return fail("--allow and --deny answer a permission request only")
    else:
        cover = covered(req)  # a covered Approval slot waits for the design request's answer (decisions._give)
        keep = slots(req, cover)
        if cover and not keep:
            return fail("the design request decides this design: answer that one")
        got = values(req, args, keep)
        if isinstance(got, str):
            return fail(got)
    if req["status"] == "open" and (why := stale(req)):
        print(why)
        return 1
    if kind == "permission":
        result = "completed" if decisions.transition(rid, ("open",), "answered", answer=got)[1] else "closed"
    else:
        total, results, lost = len(req["questions"]), [], []
        for n, value in zip(keep, got):
            _, result = decisions.answer_part(rid, n, gateway.shape(req, n, value), total,
                                              lambda parts: gateway.compose(req, parts))
            if result == "closed":
                break
            if result == "duplicate":  # answered meanwhile: the first answer stands, the rest still count
                lost.append(req["questions"][n]["text"])
            results.append(result)
        result = "completed" if "completed" in results else "accepted" if "accepted" in results else "closed"
        if lost and result != "closed":
            fail(f"already answered, your choice not sent: {' | '.join(lost)}")
    if result == "closed":
        print("already answered or ended")
        return 1
    if result == "completed" and kind in ("build", "feedback", "design"):
        decisions.execute(rid, f"cli:{os.getpid()}")
    final = decisions.load(rid)
    print(f"{final['status']}: {final.get('outcome') or ''}".rstrip(": "))
    return 1 if final["status"] == "failed" or kind != "permission" and lost else 0


def main(args):
    if getattr(args, "id", None) is not None and not ID.fullmatch(args.id):
        return fail("a request id is 16 lowercase hex characters")
    return {"list": list_, "show": show, "answer": answer}[args.decisions_command](args)


def ledger_cmd(args):
    """`muster ledger <hermes kanban args>`: any kanban verb (the coordinator mostly needs show, comment, complete)."""
    if not config.standalone:
        return fail("use hermes kanban")
    if os.environ.get("MUSTER_PANE"):
        return fail("a builder pane cannot use the ledger")
    try:
        print(core.kanban(*args.args))
    except core.CommandError as error:
        return fail(error, 1)
