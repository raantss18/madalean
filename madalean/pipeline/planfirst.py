"""Plan first (S-BM, DECISIONS D72): on a target the cheap stage did not close, the strongest planner writes the cut
BEFORE any tournament, Lean gates it (the proof plan's own gate: lemma statements, the combination with the lemmas
assumed, equivalence probes against the target, then the cheap closers), and the free models prove the lemmas in the
bounded reasoned search. The paid model writes the cut and repairs it once; it never brute-forces the proof.

Real runs 2026-11-25 / 2026-11-28: a free reasoning model took 8–20 min per agent step, the split asked after round 0
came too late (« 0 vérifiés »), and Claude Opus only entered for the last minutes of a 40-min tournament."""
from __future__ import annotations

import asyncio
import json
import re
import time

from ..i18n import msg
from ..logs import get
from ..research import proofplan as PP
from . import conductor_hook, proofsteps

log = get("pipeline.planfirst")
SHARE = 0.4                 # share of the tournament's wall time given to the free provers on the cut
MAX_LEMMAS = 5
GATE_TRIES = 2              # cut proposals per planning (the 2nd one is a repair with Lean's errors)
REPAIRS = 1                 # repairs after the free provers failed on some lemmas
BUDGETS = {"max_attempts": 14, "max_nodes": 14, "max_expansions": 1, "max_depth": 2, "no_progress": 4}
PLAN_TIMEOUT = 300.0


def wanted(pipe, job, d, refine) -> bool:
    s = pipe.settings
    return bool(getattr(s, "plan_first", True)) and refine is None and job.mode != "local" \
        and proofsteps.can_search(pipe, d)


def _graph(pipe, d):
    gs = proofsteps.graphs_of(pipe.ctx)
    return gs, gs.ensure(d.id)


def _messages(d, name: str, sig: str, context: str, feedback: str, lang: str) -> str:
    goal = (d.understood_display or d.understood or d.problem or "").strip()
    return PP.analyse_messages(goal, name, f"theorem {name} {sig} := by sorry", context, alts=0, feedback=feedback,
                               max_lemmas=MAX_LEMMAS, lang=lang)[0]["content"]


async def _ask(pipe, job, user: str, attempt: int) -> tuple[list[dict], str, str, str]:
    """(tracks, model key, model name, what) from the planner: the conductor's `cut` decision (Claude Sonnet within
    the request's cap, else the best free reasoning conductor); without any conductor, one plain completion of the
    router's best free model for the role « prove »."""
    hook = conductor_hook.hook_of(job)
    if hook.active:
        r = await hook.cut(user, attempt)
        if r is None:
            return [], "", "", ""
        return PP.parse_tracks(json.dumps(r.data)), r.key, r.name, str(r.data.get("what") or "")
    from ..server.helpers import complete_once
    c = await asyncio.wait_for(complete_once(pipe.ctx, "prove", [{"role": "user", "content": user}], job.mode,
                                             owner=f"{job.id}#plan", max_tokens=6000, temperature=0.3),
                               PLAN_TIMEOUT)
    return PP.parse_tracks(c.text), c.model.key, c.model.name or c.model.key, ""


def _record(job, key: str, ok: bool) -> None:
    hook = conductor_hook.hook_of(job)
    if hook.active and key:
        try:
            hook.c.stats.record(key, "cut", ok)
        except Exception:  # noqa: BLE001
            pass


async def plan(pipe, job, d, ws, statement: str, feedback: str = "", attempt0: int = 0) -> dict | None:
    """A Lean-accepted cut {idea, lemmas, combination, model, name, what} or None. ≤ GATE_TRIES proposals, the
    second one repairs the first with Lean's errors."""
    parts = PP.split_decl(statement)
    if parts is None:
        return None
    context, pname, psig = parts
    imports = [ln.strip() for ln in (statement or "").split("\n") if re.match(r"\s*import\s", ln)]
    if imports:          # the step's own module (Left to Solve): kept for the gate, see PP.gate_file
        context = "\n".join(imports) + ("\n\n" + context if context else "")
        if any(" OMA" in ln for ln in imports):
            context += ("\n-- The target is a definition of the imported module: unfold it. Names declared `private`"
                        "\n-- there cannot be referenced from here (live run 2026-12-06: `cost`): never write them;"
                        "\n-- state lemmas about the unfolded statement, or with your own local copy of the definition.")
    planner = PP.Planner(pipe.ctx, None)
    lang = getattr(pipe.settings, "language", "fr") or "fr"
    for i in range(GATE_TRIES):
        try:
            tracks, key, name, what = await _ask(pipe, job, _messages(d, pname, psig, context, feedback, lang),
                                               attempt0 + i)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 (no planner: the tournament runs as before)
            log.info("job %s: no cut (%s)", job.id, str(e)[:200])
            return None
        if not key:
            return None
        tracks = planner._prepare_tracks(tracks, pname, psig, MAX_LEMMAS)      # noqa: SLF001 (the plan's own gate)
        if not tracks:
            feedback = "No usable JSON cut was found in your answer (tracks → lemmas → lean, combination)."
            _record(job, key, False)
            continue
        await planner._gate(ws, context, pname, psig, tracks[:1])            # noqa: SLF001
        t = tracks[0]
        if t["ok"]:
            await planner._closers(ws, context, [t])                         # noqa: SLF001
            _record(job, key, True)
            job.plan_first = {"model": key, "name": name}
            return {**t, "model": key, "name": name, "what": what, "context": context, "pname": pname}
        _record(job, key, False)
        feedback = planner._feedback(tracks[:1])                             # noqa: SLF001
        await pipe.event(d, job, "info", "Découpage proposé par {name} refusé par Lean : {why}", name=name,
                         why=feedback[:300])
    return None


def seed(pipe, job, d, cut: dict) -> int:
    """The cut in the problem graph (lemmas of the goal + combination); closers' proofs are proved nodes and board
    lemmas. Returns the number of lemmas already proved."""
    from ..research import proofgraph as G
    gs, g = _graph(pipe, d)
    root = g["nodes"][g["root"]]
    board = proofsteps.board_of(job)
    comb, done = cut["combination"], 0
    for lm in cut["lemmas"]:
        node, created = G.add_node(g, G.new_node("lemma", lm["title"], lean=lm["lean"], statement_nl=lm["statement"],
                                                 why=lm.get("why") or cut["idea"],
                                                 source={"kind": "plan_first", "model": cut["model"]}),
                                   parent=g["root"])
        old = PP.split_decl(node.get("lean") or "")
        if not created and old and old[1] != lm["name"]:
            comb = PP.rename_refs(comb, {lm["name"]: old[1]})      # the same statement, kept under its first name
        if node["status"] in G.VERIFIED:
            done += 1
            continue
        if lm.get("obvious_proof") and node["status"] == "open":
            node["proof"], node["tactics"] = lm["obvious_proof"], G.tactics_of(lm["obvious_proof"])
            G.set_status(g, node["id"], "proved", "", self_contained=True)
            if board is not None:
                board.add_lemma(lm["name"], lm["sig"], lm["obvious_proof"].strip(), "lean")
            done += 1
    root["combination"] = comb
    root["idea"] = cut["idea"][:300]
    G.touch(g, "plan_first", g["root"], model=cut["model"], n=len(cut["lemmas"]))
    gs.save(d.id)
    gs.publish(d.id)
    return done


def _unlink_root(pipe, d) -> None:
    from ..research import proofgraph as G
    gs, g = _graph(pipe, d)
    root = g["root"]
    g["edges"] = [e for e in g["edges"] if not (e[0] == root and e[1] == "uses")]
    g["nodes"][root].pop("combination", None)
    g["nodes"][root]["combined"] = None
    G.touch(g, "plan_first_repair", root)
    gs.save(d.id)


def _feedback_of(pipe, d, cut: dict) -> str:
    """What the free provers left on the cut's lemmas: proved ones (to keep) and failed ones with Lean's error."""
    from ..research import proofgraph as G
    _gs, g = _graph(pipe, d)
    lines = []
    for nid in G.uses_of(g, g["root"]):
        n = g["nodes"][nid]
        st = G.effective(g, nid)["state"]
        if st == "verified":
            lines.append(f"- PROVED (keep it, same statement): {n.get('lean', '')[:400]}")
        else:
            err = (n.get("last_error") or n.get("reason") or "")[:300]
            lines.append(f"- NOT PROVED by the prover models: {n.get('lean', '')[:400]}" + (f"\n  Lean: {err}" if err
                                                                                             else ""))
    return ("The prover models worked on your cut:\n" + "\n".join(lines[:8]) +
            "\nRepair the cut: keep the proved lemmas, replace the others by easier ones (or a different idea).")


def _has_cut(pipe, d) -> bool:
    from ..research import proofgraph as G
    _gs, g = _graph(pipe, d)
    return bool(G.uses_of(g, g["root"]))


async def run(pipe, job, d, io, ws, statement: str, minutes: float):
    """Plan, gate, seed, let the free provers work, repair once. Returns a strict ProveResult or None (the tournament
    then runs as before on what is left, with the cut and the blackboard)."""
    t_end = time.monotonic() + max(1.0, minutes) * 60.0 * SHARE
    cut = None
    if not _has_cut(pipe, d):
        cut = await plan(pipe, job, d, ws, statement)
        if cut is None:
            proofsteps._tried(job, "plan_first", n=0, k=0, model="")                       # noqa: SLF001
            return None
        k = seed(pipe, job, d, cut)
        await pipe.event(d, job, "info", "Découpage d'abord, par {name} : {n} lemmes acceptés par Lean ({k} prouvés "
                         "directement). {what}", name=cut["name"], n=len(cut["lemmas"]), k=k, what=cut["what"][:300],
                         model=cut["model"])
    for r in range(REPAIRS + 1):
        left = t_end - time.monotonic()
        if left < 20:
            break
        res = await proofsteps.reasoned(pipe, job, d, io, ws, statement, left if cut is None or r == REPAIRS
                                        else left * 0.6, BUDGETS)
        if res is not None:
            proofsteps._tried(job, "plan_first", n=len(cut["lemmas"]) if cut else 0, k=-1,         # noqa: SLF001
                              model=(cut or {}).get("name", ""))
            return res
        if cut is None or r == REPAIRS or t_end - time.monotonic() < 60:
            break
        fb = _feedback_of(pipe, d, cut)
        new = await plan(pipe, job, d, ws, statement, fb, attempt0=GATE_TRIES)
        if new is None:
            break
        _unlink_root(pipe, d)
        k = seed(pipe, job, d, new)
        cut = new
        await pipe.event(d, job, "info", "Découpage réparé par {name} : {n} lemmes acceptés par Lean ({k} déjà "
                         "prouvés). {what}", name=new["name"], n=len(new["lemmas"]), k=k, what=new["what"][:300],
                         model=new["model"])
    if cut is not None:
        proofsteps._tried(job, "plan_first", n=len(cut["lemmas"]), k=0, model=cut["name"])  # noqa: SLF001
    return None


def report_line(step: dict) -> str:
    if not step.get("n"):
        return msg("Découpage d'abord : aucun découpage accepté par Lean.")["text"]
    return msg("Découpage d'abord ({model}) : {n} lemmes.", model=step.get("model") or "?", n=step["n"])["text"]
