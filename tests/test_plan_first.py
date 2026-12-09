"""S-BM (DECISIONS D72): plan first, the slow-model cut-off, restart safety. Scripted models only (no network, no paid
call); the fixtures with the real Lean print their measures (`pytest -s tests/test_plan_first.py | grep MEASURE`):
they are FIXTURES that show the mechanisms, not a success rate on real problems."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from helpers import make_ctx, running, started, wait_idle
from madalean.brain import conductor as C
from madalean.brain.api import Chunk, ModelRef
from madalean.brain.fake import demo_responder
from madalean.brain.fake_conductor import ConductedFakeBrain, demo_conductor
from madalean.brain.router import rank
from madalean.brain.state import States
from madalean.pipeline import planfirst, runner
from madalean.research import graphsearch as GS
from madalean.server.routes_work import create_dossier
from test_prove_better import Pool, measure, prove, use_agent

ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------- plan first
EXIST = "theorem t : ∃ x : ℝ, 0 < x ∧ x ^ 2 = 2 := by sorry"
LEMMAS = [{"name": "w_pos", "title": "√2 > 0", "statement": "$0 < \\sqrt 2$", "why": "la condition de signe",
           "lean": "theorem w_pos : 0 < Real.sqrt 2 := by sorry", "uses": []},
          {"name": "w_sq", "title": "(√2)² = 2", "statement": "$\\sqrt 2^2 = 2$", "why": "l'équation",
           "lean": "theorem w_sq : Real.sqrt 2 ^ 2 = 2 := by sorry", "uses": []}]


def cut_json(witness: str) -> str:
    return json.dumps({"what": "Le témoin est √2.", "tracks": [{
        "idea": "témoin explicite", "lemmas": LEMMAS,
        "combination": f"theorem t : ∃ x : ℝ, 0 < x ∧ x ^ 2 = 2 := by\n  exact ⟨{witness}, w_pos, w_sq⟩"}]})


def planner_answer(user: str) -> str:
    """First cut: a wrong witness (Lean refuses the combination); the repair, with Lean's errors, is right."""
    return cut_json("Real.sqrt 2" if "rejected by Lean" in user else "(2 : ℝ)")


def lemma_prover(role, messages, brain):
    """Free models: one-shot proofs of the cut's lemmas; a free planner when asked (no conductor)."""
    first = next((m["content"] for m in messages if m.get("role") == "user"), "")
    if first.startswith(GS.MARK_VIABILITY):
        return '{"score": 0.6, "reason": "ok"}'
    if "task=analyse" in first:
        brain.behaviour["plans"] = brain.behaviour.get("plans", 0) + 1
        return planner_answer(first)
    if "Complete the following Lean 4 code" in first:
        if "t_a1" in first:
            return "```lean4\ntheorem t_a1 : 0 < Real.sqrt 2 := by\n  exact Real.sqrt_pos.mpr (by norm_num)\n```"
        if "t_a2" in first:
            return "```lean4\ntheorem t_a2 : Real.sqrt 2 ^ 2 = 2 := by\n  exact Real.sq_sqrt (by norm_num)\n```"
    return demo_responder(role, messages, brain)


def conductor(kind, messages, brain):
    if kind == "cut":
        brain.behaviour["cuts"] = brain.behaviour.get("cuts", 0) + 1
        return {"text": planner_answer(messages[-1].get("content", ""))}
    return demo_conductor(kind, messages, brain)


class Conducted(ConductedFakeBrain):
    MODELS = Pool.MODELS

    def pool(self, role, mode="auto", *, domain=None):
        return list(self.MODELS)


async def never(model, hint, check):        # the free agents never find the witness alone
    r = await check("theorem t : ∃ x : ℝ, 0 < x ∧ x ^ 2 = 2 := by\n  exact ⟨1, by norm_num, by norm_num⟩")
    assert not r["ok"]
    return None


@pytest.mark.parametrize("how", ["before", "sonnet", "free"])
async def test_an_existence_target_is_cut_first(tmp_path, ws, monkeypatch, how):
    log: list = []
    use_agent(monkeypatch, never, log)
    if how == "sonnet":
        brain = Conducted(tmp_path / "cfg", conductor=conductor, responder=lemma_prover)
    else:
        brain = Pool(lemma_prover)
    ctx = make_ctx(tmp_path, ws=ws, brain=brain)
    async with running(ctx):                            # the research plugin (problem graph) runs with the server
        ctx.settings.plan_first = how != "before"
        ctx.settings.tournament_max_minutes = 8
        d, job, s = await prove(ctx, EXIST)
    measure("existence", how, d, job, s, log)
    texts = [e.text for e in d.events]
    if how == "before":
        assert not d.proof_is_current and len(log) >= 3
    else:
        assert d.proof_is_current, texts
        assert d.proofs[-1].meta["strategy"] == "graph" and log == []          # no agent run at all
        assert any("refusé par Lean" in t for t in texts)                      # the first cut, repaired
        assert any("Découpage d'abord" in t for t in texts)
        if how == "sonnet":
            assert brain.behaviour["cuts"] == 2
            assert {c["model"] for c in brain.calls if c["kind"] == "cut"} == {"anthropic:claude-sonnet-5-5"}
            assert all(c["extra"].get("thinking_off") is False for c in brain.calls if c["kind"] == "cut")
            assert not any("Renfort payant" in t for t in texts)
        else:
            assert brain.behaviour["plans"] == 2


def test_the_cut_is_sonnets_job_then_the_free_chain(tmp_path):
    b = ConductedFakeBrain(tmp_path / "cfg")
    c = C.Conductor(b)
    b.ledger.scope_caps["s"] = 1.0
    for diff in ("easy", "medium", "hard"):
        chain = c.choose("cut", diff, mode="auto", scope="s", prompt_tokens=4000)
        assert chain[0].key == "anthropic:claude-sonnet-5-5" and {x.tier for x in chain[1:]} == {"free"}
    b.ledger.scope_caps["s"] = 0.0                       # nothing left in the request's cap: free models only
    chain = c.choose("cut", "hard", mode="auto", scope="s", prompt_tokens=4000)
    assert chain[0].est_usd > c.room("s")                # ask() skips it without asking (planfirst: ask_cap False)
    nokey = C.Conductor(ConductedFakeBrain(tmp_path / "n", claude_key=False))
    assert {x.tier for x in nokey.choose("cut", "hard", mode="auto", scope=None, prompt_tokens=4000)} == {"free"}


def test_plan_first_only_where_it_can_work(tmp_path):
    class P:
        settings = type("S", (), {"plan_first": True})()

    class J:
        mode = "online"
    assert not planfirst.wanted(P(), J(), None, refine="x")
    J.mode = "local"
    assert not planfirst.wanted(P(), J(), None, refine=None)


# ---------------------------------------------------------------- slow models
def stalling_agent(monkeypatch, log, slow: str, how: str):
    async def prove_with_agent(brain, retriever, *, statement, workspace_key, check, library_search, hint, on_chunk,
                               mode, max_steps, max_seconds, only=None):
        log.append(only)
        on_chunk(Chunk("info", f"agent: {only}", {"event": "model", "model": only}))
        if only == slow:
            if how == "no_step":
                on_chunk(Chunk("thinking", "hmm… "))
            await asyncio.sleep(max_seconds)            # thinks for ever, never checks anything
            return {"code": None, "model": only, "steps": 0, "finish": "budget", "checks": 0, "transcript": []}
        on_chunk(Chunk("text", "proof:"))
        code = "theorem t (n : ℕ) : n < n + 1 := by\n  omega"
        r = await check(code)
        return {"code": code if r["ok"] else None, "model": only, "steps": 1, "finish": "proved", "checks": 1,
                "transcript": []}
    monkeypatch.setattr(runner, "_agent_fn", lambda: prove_with_agent)


class SlowPool(ConductedFakeBrain):
    MODELS = [ModelRef("free", f"{f}-0", f"{f}-0") for f in ("qwen", "llama", "gemini")]

    def pool(self, role, mode="auto", *, domain=None):
        return list(self.MODELS)


@pytest.mark.parametrize("how", ["first_token", "no_step", "before"])
async def test_a_slow_model_gives_its_slot_to_the_next(tmp_path, monkeypatch, how):
    log: list = []
    slow = "free:qwen-0"
    stalling_agent(monkeypatch, log, slow, "first_token" if how == "before" else how)
    if how == "before":
        monkeypatch.setattr(runner.SlowWatch, "stalled", lambda self: None)
    brain = SlowPool(tmp_path / "cfg", settings={"conductor": False})
    ctx = await started(make_ctx(tmp_path, brain=brain, lean_seconds=0.0))
    ctx.settings.conductor = False
    ctx.settings.agent_first_token_s = 2
    ctx.settings.agent_step_minutes = 0.05                # 3 s without a Lean check
    ctx.settings.agent_max_seconds = 30
    d, job, s = await prove(ctx, "theorem t (n : ℕ) : n < n + 1 := by sorry")
    measure("slow-model", how, d, job, s, log)
    assert d.proof_is_current and log[:2] == [slow, "free:llama-0"]
    st = brain.states
    if how == "before":
        assert s >= 25 and st.slow_of(slow, "prove") == (0.0, False)
        await ctx.stop()
        return
    assert s < 15
    slow_att = next(a for a in job.attempts if a.model == slow)
    assert slow_att.status == "error" and "trop lent" in slow_att.summary
    w, out = st.slow_of(slow, "prove")
    assert out and w == pytest.approx(1.0, abs=0.01)
    assert st.slow_of(slow, "explain") == (0.0, False)     # only that role
    if how == "first_token":
        assert st.latency(slow) >= 2.0                     # the stall is a latency sample for the router
    lb = brain.leaderboard.entry(slow, "prove")
    assert lb is None or lb.n == 0                         # not a mathematical failure
    await ctx.stop()


def test_slowness_moves_the_router_and_fades(tmp_path, monkeypatch):
    b = ConductedFakeBrain(tmp_path / "cfg")
    view = b._view()
    st = States(tmp_path / "s.json")
    key = "fake:fake-prove"
    base = {c.model.key: c.score for c in rank(view, st, "prove")}
    until = st.mark_slow(key, "prove", "no_step")
    assert until - time.time() == pytest.approx(1800, abs=5)
    after = {c.model.key: c for c in rank(view, st, "prove")}
    assert base[key] - after[key].score == pytest.approx(0.6, abs=0.01) and "too slow" in after[key].why
    assert st.mark_slow(key, "prove", "no_step") - time.time() == pytest.approx(3600, abs=5)   # doubled
    st2 = States(tmp_path / "s.json")                          # persisted
    assert st2.slow_of(key, "prove")[1]
    import madalean.brain.state as S
    later = time.time() + 2 * S.SLOW_HALF_LIFE
    monkeypatch.setattr(S, "now", lambda: later)
    w, out = st2.slow_of(key, "prove")
    assert not out and w == pytest.approx(0.5, abs=0.02)        # faded, out of the pause
    st.record_latency("fake:fake-formalize", 120.0)
    pen = {c.model.key: c for c in rank(view, st, "formalize")}["fake:fake-formalize"]
    assert "measured 120 s" in pen.why


def test_watch_counts_only_model_tokens_and_not_lean_time():
    class S:
        agent_first_token_s, agent_step_minutes = 10, 1
    t = [0.0]
    w = runner.SlowWatch(S(), clock=lambda: t[0])
    w.chunk(Chunk("info", "agent: x", {"event": "model", "model": "free:x"}))
    t[0] = 9
    assert w.stalled() is None and w.model == "free:x"
    t[0] = 11
    assert w.stalled().why == "first_token"
    w.chunk(Chunk("thinking", "…"))
    assert w.stalled() is None
    w.checking = True
    t[0] = 200                                   # a long Lean check is not the model's slowness
    assert w.stalled() is None
    w.checked()
    t[0] = 261
    assert w.stalled().why == "no_step"
    w.chunk(Chunk("info", "→ y", {"event": "switch", "model": "free:y"}))
    assert w.model == "free:y" and w.stalled() is None


# ---------------------------------------------------------------- restart safety
async def test_a_restart_interrupts_then_resumes(tmp_path, monkeypatch):
    gate = {"block": True}

    async def agent(brain, retriever, *, statement, check, on_chunk, max_seconds, only=None, **kw):
        on_chunk(Chunk("text", "…"))
        while gate["block"]:
            await asyncio.sleep(0.05)
        code = "theorem t (n : ℕ) : n < n + 1 := by\n  omega"
        r = await check(code)
        return {"code": code if r["ok"] else None, "model": only, "steps": 1, "finish": "proved", "checks": 1,
                "transcript": []}
    monkeypatch.setattr(runner, "_agent_fn", lambda: agent)
    ctx = await started(make_ctx(tmp_path, brain=Pool(), lean_seconds=0.0))
    ctx.settings.mode = "online"
    ctx.settings.literature = ctx.settings.mathlib_first = ctx.settings.statement_check = False
    ctx.settings.certificates = False
    d, _j = await create_dossier(ctx, {"statement": "theorem t (n : ℕ) : n < n + 1 := by sorry", "start": False,
                                       "workspace": ctx.settings.workspace})
    d2, _j2 = await create_dossier(ctx, {"statement": "theorem u (n : ℕ) : n ≤ n := by sorry", "start": False,
                                         "workspace": ctx.settings.workspace})
    job = ctx.orchestrator.submit(d.id, [{"stage": "proof"}, {"stage": "explanation"}], strategy="agent")
    job2 = ctx.orchestrator.submit(d2.id, [{"stage": "proof"}], strategy="agent", user=False)
    from madalean.pipeline import gates
    gates.force(d)                                                # the statement was approved before the restart
    await ctx.repo.save(d)
    t0 = time.monotonic()
    while job.stage != "proof" and time.monotonic() - t0 < 30:
        await asyncio.sleep(0.05)
    active = json.loads((ctx.paths.config / "active-jobs.json").read_text())["jobs"]
    assert {r["id"] for r in active} == {job.id, job2.id}       # install.sh can see them
    await ctx.stop()                                              # what SIGTERM does (systemctl restart)
    assert job.state == "cancelled" and job.error == "interrupted"
    assert job.summary["text"].startswith("Interrompu par une mise à jour ou un redémarrage")
    assert not any("Arrêté à votre demande" in e.text for e in d.events)
    rows = json.loads((ctx.paths.config / "active-jobs.json").read_text())["jobs"]
    row = next(r for r in rows if r["id"] == job.id)
    assert [p["stage"] for p in row["plan"]] == ["proof", "explanation"] and row["run"] == job.run
    # the next start: the person's job resumes, the automatic one is only reported
    gate["block"] = False
    t1 = time.monotonic()
    ctx2 = await started(make_ctx(tmp_path, brain=Pool(), lean_seconds=0.0))
    ctx2.settings.mode = "online"
    for c in (ctx2,):
        c.settings.literature = c.settings.mathlib_first = c.settings.statement_check = c.settings.certificates = False
    await asyncio.sleep(ctx2.orchestrator.RESUME_DELAY + 0.5)
    await wait_idle(ctx2, 120)
    dd, dd2 = ctx2.repo.get(d.id), ctx2.repo.get(d2.id)
    print(f"MEASURE restart resume: proved_after_restart={dd.proof_is_current} seconds={time.monotonic() - t1:.1f}")
    assert dd.proof_is_current and any("Reprise automatique" in e.text for e in dd.events)
    assert not dd2.proof_is_current and any("relancez quand vous voulez" in e.text for e in dd2.events)
    assert not (ctx2.paths.config / "active-jobs.json").exists() or \
        json.loads((ctx2.paths.config / "active-jobs.json").read_text())["jobs"] == []
    await ctx2.stop()


async def test_a_question_pending_is_not_resumed(tmp_path):
    ctx = await started(make_ctx(tmp_path, brain=Pool(), lean_seconds=0.0))
    d, _j = await create_dossier(ctx, {"statement": "theorem t (n : ℕ) : n < n + 1 := by sorry", "start": False,
                                       "workspace": ctx.settings.workspace})
    d.extra["gate"] = {"id": "g-1", "kind": "statement", "state": "pending", "t": time.time()}
    row = {"id": "j-x", "dossier_id": d.id, "plan": [{"stage": "proof"}], "user": True, "priority": 0}
    assert ctx.orchestrator.resumable(row) == "gate"
    assert ctx.orchestrator.resumable({**row, "priority": 2}) == "not_user"     # the attack re-leases its own
    await ctx.stop()


def _install_functions(tmp_path: Path, jobs: list[int]) -> Path:
    """install.sh's restart-safety functions alone, with a fake curl (one answer per call) and systemctl."""
    src = (ROOT / "install.sh").read_text()
    a = src.index("RESTART_SKIPPED=0")
    b = src.index("# ------------------------------------------------------------------ systemd user unit")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (tmp_path / "answers").write_text("\n".join(json.dumps({"active": [{}] * n}) for n in jobs) + "\n")
    (bin_ / "curl").write_text(f"#!/bin/bash\nf={tmp_path}/answers\nhead -1 $f; sed -i 1d $f\n")
    (bin_ / "systemctl").write_text("#!/bin/bash\nexit 0\n")
    (bin_ / "sleep").write_text("#!/bin/bash\nexit 0\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    script = tmp_path / "t.sh"
    script.write_text("set -euo pipefail\nPORT=1; UNIT=madalean; RESTART_NOW=${NOW:-0}; RESTART_WAIT_MIN=1\n"
                      + src[a:b] + "\nif wait_for_jobs; then echo RESTART; else echo SKIPPED; fi\n")
    return script


@pytest.mark.parametrize("jobs, now, want", [([0], 0, "RESTART"), ([2, 2, 1, 0], 0, "RESTART"),
                                             ([2] * 9, 0, "SKIPPED"), ([2], 1, "RESTART")])
def test_install_waits_for_running_jobs(tmp_path, jobs, now, want):
    script = _install_functions(tmp_path, jobs)
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "NOW": str(now), "PY": "python3"}
    out = subprocess.run(["bash", str(script)], capture_output=True, text=True, env=env, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith(want), out.stdout
    if want == "SKIPPED":
        assert "attente : 00:10 restantes" in out.stdout


async def test_paid_first_claude_proves_before_the_free_chain(tmp_path, ws, monkeypatch):
    """Calibration 2026-12-09: the free chain + plan first found 0 of 3 OEIS conjectures, Claude Opus as a contestant
    found 2. The attack's jobs (`paid_first`) give Claude the first run; nothing else runs when it proves."""
    log: list = []

    async def opus_only(model, hint, check):
        if model != "anthropic:claude-opus-5-5":
            return None
        code = "theorem t : ∃ x : ℝ, 0 < x ∧ x ^ 2 = 2 := by\n  exact ⟨Real.sqrt 2, Real.sqrt_pos.mpr (by norm_num), Real.sq_sqrt (by norm_num)⟩"
        r = await check(code)
        return code if r["ok"] else None
    use_agent(monkeypatch, opus_only, log)

    class Paid(Pool):
        def reinforcements(self, role, mode="auto", *, domain=None):
            return [ModelRef("anthropic", "claude-opus-5-5", "Claude Opus 5.5")]
    ctx = make_ctx(tmp_path, ws=ws, brain=Paid(lemma_prover))
    async with running(ctx):
        ctx.settings.tournament_max_minutes = 8
        d, job, _s = await prove(ctx, EXIST, plan=[{"stage": "proof", "paid_first": True}])
    texts = [e.text for e in d.events]
    assert d.proof_is_current, texts
    assert log[0][0] == "anthropic:claude-opus-5-5" and len(log) == 1          # first, and alone
    assert any("cherche la preuve en premier" in t for t in texts)
    assert not any("Découpage d'abord" in t for t in texts)
