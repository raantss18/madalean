# DECISIONS

## D1 — No root changes
- Choice: do not touch the system (no driver change, no `pacman -Syu`, no package install).
- Alternatives: install python-pytest-qt from repo; run nvidia-inst.
- Reason: audit shows the driver + CUDA already work; everything else can be user-level. Smallest blast radius.
- Evidence: AUDIT.md, nvcc sm_89 test kernel returned 0.

## D2 — Inference engine: llama.cpp built from source (CUDA, sm_89)
- Choice: `ggml-org/llama.cpp` built in `vendor/llama.cpp` with `-DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=89 -DGGML_NATIVE=ON`.
- Alternatives: `ollama-cuda` (repo, 0.35.1) or the existing manual ollama 0.18.2; AUR `llama.cpp-cuda` (does not exist).
- Reason: the mission requires an OpenAI-compatible `llama-server` that the GUI starts/stops with explicit control of
  `-ngl`, ctx, batch, KV-cache type and flash attention; it also ships `llama-bench`, `llama-quantize` and
  `convert_hf_to_gguf.py`. Ollama hides those knobs and runs as a separate daemon. User's ollama is left untouched.

## D3 — Model source: convert official safetensors ourselves
- Choice: download `Goedel-LM/Goedel-Prover-V2-8B` @ `dfd02e6271a58375dfbf3ece0175277cf6b6a89a`, convert + quantize locally.
- Alternatives: `mradermacher/Goedel-Prover-V2-8B-GGUF` (exists, ~370 downloads), `NikolayKozloff/...Q8_0-GGUF`.
- Reason: provenance from the official repo, exact tokenizer/chat template, freedom to produce Q4_K_M and Q5_K_M with the
  same llama.cpp version used for inference.

## D4 — Prompt format: verbatim from Goedel-Prover-V2 `src/utils.py` (DeepSeekCoTHandler)
- Initial: "Complete the following Lean 4 code:\n\n```lean4\n{stmt := by sorry}```\n\nBefore producing ... proof plan ..."
- Correction: previous assistant output appended, then "The proof (Round {n-1}) is not correct. Following is the compilation
  error message, where we use <error></error> to signal the position of the error.\n\n{errors}\n\nBefore producing ... analysis of the error message."
- Error string built exactly like `get_error_str` (max 8 errors, 4 lines context). Reference copy: `docs/goedel_utils_reference.py`.
- Sampling as in their inference: temperature 1.0, top_p 0.95 (GUI default; adjustable).

## D5 — Lean workspaces; reuse existing installs
- `lean-prover49`: clone of `xinhjBrant/mathlib4` @ `2f65ba7f1a9144b20c8e7358513548e317d26de1` (the Goedel-Prover-V2
  submodule), toolchain `leanprover/lean4:v4.9.0-rc1`. Used as the workspace directly, like Goedel's `DEFAULT_LEAN_WORKSPACE`.
- `lean-current`: new Lake project requiring Mathlib tag `v4.34.1` (toolchain v4.34.1 = latest Lean stable release).
- Existing user projects (lean4web `MathlibDemo`, `<projet de cours>`) are auto-detected and offered **read-only**;
  the app never runs `lake build`/`update` in them. Rationale: user said Lean and lean4web are already installed; reuse
  without risking their working setups. elan + `~/.cache/mathlib` are shared.

## D3b — Revised: community GGUF (mradermacher) instead of local conversion
- Evidence: official safetensors download ran at ~1 MB/s on flaky WiFi (2.1 GB in ~35 min ⇒ >4 h for 16.4 GB);
  intermittent DNS failures.
- Choice: `mradermacher/Goedel-Prover-V2-8B-GGUF` @ `43fab68ec71738a75b0a84738e18b222d2d4e249`, files Q4_K_M (5.03 GB)
  and Q5_K_M (5.85 GB), SHA-256 verified against the HF LFS oid (stored as `~/models/*.sha256`).
- Integrity vs official: the embedded `tokenizer.chat_template` is compared to the official `tokenizer_config.json`
  (downloaded from the official repo at the pinned revision) — see STATE.md.
- `scripts/download_model.sh` stays re-runnable; local conversion remains possible (`.venv-convert`, llama.cpp
  `convert_hf_to_gguf.py`) if the official weights are fetched on a faster link.

## D6 — lean-prover49: build Mathlib from source
- Evidence: `lake exe cache get` at 2f65ba7 tries `lakecache.blob.core.windows.net` → HTTP 404 for every file
  (also 404 on `mathlib4.lean-cache.cloud`): 2024 artifacts are no longer served.
- Choice: `lake build Mathlib` locally (nice 10, ~4650 files, CPU only, no network). One-time cost; then fully offline.
- lean-current (v4.34.1) uses the live cache. Setup split into `scripts/build_prover49.sh` and `scripts/setup_current.sh`.

## D7 — Default inference settings (evidence: BENCH.md)
- Q4_K_M, ctx 24576, KV q8_0, flash attention on, -b 2048 -ub 512, all layers on GPU.
- Alternatives: 16k f16 (6 % faster tg but truncates the 16k-token answers observed on miniF2F); 32k q8_0 (0.5 GB VRAM
  headroom only); Q5_K_M (10–12 % slower, needs ctx ≤ 16k to keep headroom).
- Sampling = Goedel-Prover-V2 inference script: temperature 1.0, top-p 0.95. max_tokens 16384 bounds one attempt
  to ~8 min worst case at ~30 tok/s.

## D8 — Bound llama-server host prompt cache (`-cram 1024`)
- Evidence: llama-server logs "cache state ... limits: 8192.000 MiB" — by default it may keep up to 8 GiB of prompt
  states in RAM; the soak test must show flat memory.
- Choice: 1024 MiB. With one slot and sequential attempts, the slot KV cache already reuses the shared prefix
  (`cache_prompt`); the RAM cache only helps when switching chat ↔ prove.

## D9 — Never plan a model load without a GPU snapshot
- Evidence: soak run started the server before the first `nvidia-smi` poll returned → planner saw "no GPU" → CPU
  (VRAM stayed 484 MiB, server RSS 9 GB, GUI lag > 1 s). `AppContext.with_gpu_info` now defers the load until a
  snapshot (or a definitive "no GPU") arrives, 3 s max.

## D10 — Support both Lake build layouts; strict test workspace
- Evidence: lean-prover49 (Lean 4.9) was reported "Mathlib n'est pas compilé" although the build succeeded: old
  Lake writes oleans to `.lake/build/lib`, newer Lake to `.lake/build/lib/lean`. The integration tests had silently
  fallen back to lean-current.
- Fix: `Workspace.lean_path()` uses whichever layout exists per package; `LAS_TEST_WS` now fails loudly instead of
  falling back. Verified: good proof accepted (9.6 s cold), sorry and wrong proofs rejected (2.2 s warm) on Lean 4.9.

## D11 — Lifetime fixes found by the full suite
- A lambda capturing its emitter (`p.started → lambda: p.processId()`) caused a double delete (segfault) → bound slot.
- One `ChatStream` per attempt was never freed (GUI RSS +24 MB over a 30-min soak) → streams `deleteLater()` after reporting.

## D12 — Natural language → Lean with Goedel-Formalizer-V2-8B (second model, swapped on the same GPU)
- Evidence: HF search shows `Goedel-LM/Goedel-Formalizer-V2-8B` (Apache-2.0, same team as the prover, thinks before
  answering) and community GGUFs; model card gives the exact prompt and sampling (T 0.9, top-k 20, top-p 0.95).
  Real run (`bench/translate_real.jsonl`): 3/3 problems (French plain text, French+LaTeX, English) compile on the
  first try in 9.5–21 s.
- Choice: Q4_K_M GGUF (mradermacher @ 7e10076, sha256 14f0cf69…), prompt verbatim, up to 3 tries until Lean accepts
  the statement (compiled with `sorry`), standard header enforced. The statement is then shown for **human review**
  (a statement that compiles can still mean something else) before any proof search.
- Alternatives: one general chat model to translate (no formalization training, worse); 32B formalizer (does not fit
  8 GB); keeping both models loaded (2 × 5 GB > 8 GB VRAM) → swap per task (≈ 4 s, `AppContext.ensure_model(role)`).

## D13 — Loop guard
- Evidence: user screenshot of the chat repeating two comment lines forever; chat had no repetition control.
- Choice: `leancheck.detect_loop` (shortest period repeated ≥ 5× covering ≥ 600 chars; ≥ 1500 chars when the period is
  < 60 chars so legitimate `· norm_num` lists are not cut) checked every 40 streamed chunks in `ChatStream`; on a loop the
  request is aborted, the first occurrence is kept and the prover / formalizer starts a fresh attempt. Chat also sends
  `repeat_penalty 1.1` and DRY (0.8, length 4). Prover sampling is left exactly as in the Goedel scripts.

## D14 — LaTeX in/out without touching Overleaf's API
- Input: `texio.extract_statements` (theorem/lemma/proposition/exercise… environments, comments and `\label` removed;
  fallback = document body). Output: self-contained `.tex` (XeLaTeX, `fvextra` Verbatim — `listings` mis-placed `⟩`
  under XeLaTeX), verified to compile with the local XeLaTeX (`test_exported_tex_compiles_with_xelatex`).
- Overleaf: the instance on this machine answers 404 on 127.0.0.1:80 (OVERLEAF_SITE_URL is the Tailscale name) and
  an API import would need the user's login → no automation; the app exports a file / copies the code and opens the
  configurable URL (Système → adresse d'Overleaf). Passwords are never requested.

## D15 — Proof → French explanation: a third, general model (Qwen3-8B), not the prover
- Evidence (measured, same proof, same server): Goedel-Prover answered the English prompt in English with Markdown
  headings and re-wrote the Lean proof; with a French prompt it mixed French and English ("In Lean, this is expressed as…");
  with an assistant prefill it drifted back to "Step-by-Step Abstract Plan / Lean 4 Proof with have statements".
  Qwen3-8B Q4_K_M (the base architecture family of both Goedel models, official `Qwen/Qwen3-8B-GGUF` @ 7c41481,
  Apache-2.0) with the same prompt in French: fluent French, correct structure (statement / idea / numbered steps),
  10.6 s and 19.0 s for the two test proofs.
- Choice: `Explainer` service with `chat_template_kwargs.enable_thinking=false`, T 0.5, repeat_penalty 1.05, loop guard;
  Markdown + `$math$` rendered in the GUI (math → Unicode), converted to safe LaTeX for the export (compile-tested).
  The explanation is labelled « rédigée par une IA » everywhere; the Lean proof stays the authority.
- Cost: one more 5 GB model (3 × 5 GB on disk, swapped in 8 GB VRAM). `--no-explainer` skips it; the button then explains
  how to get the model.

## D16 — Chat tab removed
- The tab used the prover as a chat model, which it is not (it looped — user screenshot). Its value for the target user
  (learning Lean) is now covered by the guided flow, the Aide dialog and « Expliquer ». Settings keys are ignored on load.

## D17 — Portable installer
- Evidence: fresh `git clone` + `./install.sh --install-deps --backend cpu` in a **Fedora 44 container** found two real
  portability bugs (missing `libGL` for PySide6 wheels; a GUI test that depended on installed models) — both fixed.
- `install.sh`: distro family from /etc/os-release (arch/fedora/debian/suse), package lists per family, `--backend
  auto|cuda|cpu`, CUDA toolkit looked up in /opt/cuda, /usr/local/cuda*, retry with an older host compiler (g++-14…11) or
  `-allow-unsupported-compiler` when CUDA rejects a newer GCC (known Fedora/Arch issue), PySide6 from the distribution if
  importable else `PySide6-Essentials` in the venv, final start-up probe. Drivers and CUDA are never installed for the user.
- Not covered: AMD/Intel GPUs (Vulkan/ROCm builds) — the app then runs on the CPU.


## D18 — v1.1 design choices (asked to the user first, 2026-10-04)
- Memory = profile + dossier history + library (user selected all three). Chaining = fully automatic (user choice; the
  statement stays visible in the thread, a « Pause pour relire l'énoncé » option exists, off by default).
  Refinement = discussion thread per dossier. Language switch = interface + model answers.
- The profile is given to the formalizer (as « conventions » appended to the natural-language text; the model-card
  template itself is untouched) and to the explainer. **Not** to the prover: its prompt must stay Goedel's (D4).
- Follow-up routing: keyword router FR/EN (`dossiers.route`) with a visible override combo, instead of an extra LLM call
  that would cost a model switch (≈ 5 s) for every message.
- Proof refinement: prover conversation = [Goedel initial prompt, previous verified proof, « The proof above is correct
  … The user now asks: … »]; then the usual Lean-error correction rounds. Statement refinement: formalizer input =
  problem + previous statement + requested change. Explanation refinement: explainer conversation continued.
- Library: every accepted proof is stored (header stripped, dependencies recorded, same-workspace only); for a new
  statement, up to 3 entries with Jaccard vocabulary similarity ≥ 0.25 are pasted above the target theorem (with their
  proofs, so Lean checks everything). The target theorem is therefore always the LAST declaration of a file (D19).

## D19 — Target = last theorem; per-dossier theorem names
- `prepare_statement`, `theorem_name`, `initial_prompt` (rsplit, identical output for a single theorem — tested) and
  `assemble_proof` now target the last declaration; helper lemmas the model copies back are de-duplicated by name.
- Each dossier gets a unique Lean name (`slug(title)_xxxx`) so library entries never clash.

## D20 — i18n
- French is the source language; `_()` + `i18n_en.EN` (629 entries). An AST-based key extractor
  (`scripts/dev/i18n_keys.py`) feeds `tests/test_i18n.py` (no missing key, same placeholders, no French in English).
- Changing language rebuilds the main window in-process (model and dossiers untouched; refused while a task runs).
- Pitfall found: parameters/locals named `_` (`*_`, `lambda _=False`, `path, _ = …`, `for _ in`) shadow the function;
  all renamed, and a check confirmed none remain.

## D21 — Updates of Lean/Mathlib and of the Goedel models (asked to the user first, 2026-10-04)
- User choices: weekly check at start-up (on by default, can be turned off), one-click install, obsolete versions
  deleted automatically, shipped in 1.1.0. The check is a deliberate, visible exception to offline mode: only
  `git ls-remote` on mathlib4 (GitHub) and the Hugging Face model API are contacted; no identifier is sent.
- What is followed: the stable Mathlib tags (`v4.N.M`, no release candidates) for the `lean-current` workspace; new
  `Goedel-LM/Goedel-{Prover,Formalizer}-V*-8B` models (8B only: 8 GB card) installable once a Q4_K_M GGUF exists at
  mradermacher (same source as the installer), and re-published GGUF files (checksum changed).
- Not followed: `lean-prover49` (Lean 4.9 + Goedel's Mathlib fork) is the model's training environment and stays fixed;
  the Qwen3 explainer and llama.cpp stay pinned (reproducibility).
- Install = build next to the old version → verify (Mathlib: a test theorem compiled with the new workspace; model:
  SHA-256 + loaded by the bundled llama-server on the CPU and asked for a few tokens) → switch → delete the obsolete
  version (old workspace; old Lean toolchain only if no `lean-toolchain` in the home folder still pins it and it is not
  the elan default; older model files of the same role). Any failure before the switch leaves everything unchanged.
- The shared Mathlib download cache (`~/.cache/mathlib`) is not pruned: other Lean projects of the user use it.
- Limit: a future Goedel model could expect a different prompt format; the smoke test checks that it loads and
  answers, not its proof quality.

## D22 — Circular reasoning detector (bug report with a screen recording, 2026-10-04)
- Symptom: Goedel-Prover recycled the same paragraphs with small variations until the 16 384-token limit (≈ 6 min per
  attempt, 8 attempts planned). `detect_loop` only sees exact repetitions, so it never fired.
- `detect_rambling`: code blocks removed (proofs legitimately repeat tactic lines); in the last 8 000 characters of
  prose, the share of sentences (≥ 30 chars, normalised) already written earlier; fires at ≥ 60 % and ≥ 12 sentences,
  never before 20 000 characters of prose. Checked every 200 tokens in `ChatStream`; the attempt then ends as « loop ».
- Calibration on 11 real answers collected with the app's server settings (bench corpus, not committed except one
  excerpt in `tests/data/`): with a first setting (5 000/12 000) the detector fired on 4 answers that had a circling
  phase, one of which later escaped and **was accepted by Lean** (mathd_numbertheory_353). With the final setting it
  fires on none of the 19 naturally finished answers (8 more runs of the failing statement were added) and still
  catches the recorded failure pattern.
- The same corpus exposed a false positive of the **exact** detector (since 1.0): a correct answer
  (amc12b_2021_p3, accepted by Lean) repeats a 121-character tactic block 5 times and was stopped at 7 600 characters.
  Inside a Lean code block (odd number of fences in the whole answer, now passed instead of the last 12 000
  characters) an exact loop now needs 12 repetitions and 3 000 characters; the real runaway in code
  (imo_1959_p1, nested `Nat.gcd_eq_left/right` until the token limit) is still stopped, at 6 000 characters.

## D23 — « Comprendre » step before translation
- Same report: « donne une preuve du théorème de la base incomplète… » was formalised as « more than dim V vectors are
  dependent » (a different theorem); the formalizer only receives the user's words, and a theorem name gives it little.
- The general model (Qwen3-8B, already installed for explanations) now rewrites the request as one precise,
  self-contained statement in English (objects, types, hypotheses; named results stated in textbook form; plain
  statements only translated) before Goedel-Formalizer. Measured on the CPU: the incomplete basis theorem becomes
  « …let S be a linearly independent subset of V. Then there exists a basis of V that contains S ». Unknown names
  (« lemme des bergers ») or non-mathematical text give `UNKNOWN`: the chain stops and asks for the statement instead
  of inventing one (first prompt version hallucinated a theorem there).
- The rewritten statement is shown in the thread before the Lean statement, so the user sees the interpretation.
  Cost: one more model switch (≈ 5 s) and ≈ 5–20 s of generation. Skipped when the explainer is not installed, and for
  « Corriger l'énoncé » requests (they go to the formalizer with the previous statement, as before).
- Limit: ambiguous names are resolved by the model (« théorème de Bézout » → curves, not the arithmetic identity); the
  user corrects it in the thread.

## D24 — Prove loop: bounded correction chains, token floor, user hints (bug report, 2026-10-04)
- Symptom: « les 8 essais reproduisent la même erreur ». Replayed on the user's dossier (cubic polynomial has a real
  root, Lean 4.9): attempt 1 takes a bad line of attack, attempt 2 (correction) repeats it with the same errors, attempt
  3 gets only 1 556 tokens because the conversation filled the 24k context (`_fit_messages` allowed down to ≈ 2k), so
  it is cut and returns a `sorry` skeleton; every later attempt does the same.
- Goedel-Prover-V2 is evaluated with a few self-correction rounds on top of independent samples, not with one ever
  growing conversation. Now: at most 2 corrections per line of attack (`Prover.MAX_CORRECTIONS`), then a fresh sample;
  a fresh sample immediately when Lean returns exactly the same feedback twice; and the conversation restarts instead of
  requesting fewer than 8 192 tokens (`MIN_GEN_TOKENS`). Round numbers restart at 0 for each line of attack (Goedel's
  « Round {n-1} » convention).
- Router: before a proof exists, follow-ups were always sent to the formalizer (the statement was re-translated, the
  prover never saw the request). Now only statement-related requests are; others start a new proof search with the
  request appended to the initial prompt (`HINT_TEMPLATE`, the only addition to Goedel's prompt, used only when the
  user wrote something).

## D25 — Real names for invented lemmas
- Seen in the 1.1.2 live run: most refused attempts cite lemmas that do not exist in Mathlib 4.9
  (`Polynomial.exists_root_of_odd_degree`, `Polynomial.exists_root`, …); Lean's message gives no alternative, so the
  next attempt guesses another name.
- `names.py` indexes the declarations of the sources that are compiled in the workspace (module roots found in the
  `.lake/**/build/lib` directories of `lean_path()`, plus the toolchain's `Init`), with a light parser (namespaces,
  sections, `_root_`, declaration keywords, signature head up to `:=`). No Lean process; 5.4 s for lean-prover49
  (164 474 names), 9.8 s for lean-current (274 895), cached in `~/.cache/lean-ai-station/names/` (key: workspace,
  toolchain, mtimes of `lake-manifest.json` / `lean-toolchain`, so an update rebuilds it). Built in a background thread
  when a proof search starts; if not ready yet, the feedback is simply unchanged.
- Suggestions: same last component in another namespace first, then token overlap + string similarity (+ bonus for
  the same namespace). Added after Goedel's error string as « Note on unknown names » (up to 3 names × 5 suggestions,
  with signatures). Names generated by attributes (`@[to_additive]`, `@[simps]`) are not indexed: they can be missing
  from suggestions, never wrongly reported, because only names Lean itself rejected are looked up.
- Lean 4.9 reports `T.foo x` with `T` a type (`Real`, `Nat`, `Eq`) as « invalid field notation » without the name:
  the name is then read from the `<error>` span of that error.

## D26 — Follow-up messages are read by the general model (bug report, 2026-10-04)
- Symptom: « Montre qu'un carré pair est issu d'un entier pair » was rewritten as the converse by the « comprendre »
  step, then « et la réciproque », « et si n^2 est pair montre que n est pair », « J'ai dis montre que si n^2 est pair
  alors n est aussi pair » were all routed to `proof` by the keyword router (no statement keyword; a proof existed), so
  the same theorem was proved three more times.
- Understanding: the prompt now asks to identify what is assumed and what must be concluded (with this very example)
  and to answer `EN:` (for the formalizer) + `FR:` (shown in the thread, in the interface language). Measured on Qwen3
  (CPU): the three phrasings give « If n² is even, then n is even »; real-model test `test_task7_direction_and_converse`
  proves `Even (n^2) → Even n`.
- Routing: in « Auto » mode, a follow-up goes first to the general model with the current theorem, its Lean statement
  and whether it is proven; it answers ACTION: STATEMENT | PROOF | EXPLANATION and, for STATEMENT, the complete new
  theorem (EN + user language). A new statement is then translated afresh (no « previous formalization » anchoring),
  proved and explained; the explanation now uses the understood statement rather than the original problem. Measured:
  10/11 messages classified as intended; the miss (« pourquoi utilises-tu ring ? » → PROOF) is overridden by the
  keyword router when it has explicit explanation/statement keywords and no proof keyword. Cost: one model switch per
  follow-up (≈ 5–15 s). The manual stage selector and quick-action buttons bypass it, as before.
- Rejected names (D25 addendum): the 1.1.3 note reached the model only inside a correction; every fresh sample
  (after 2 corrections or a repeated error) started without it, so `Polynomial.exists_root` came back. Names rejected by
  Lean are now kept for the whole search and appended to the first message of each fresh sample. Lean 4.34 writes
  « Unknown identifier `x` » (capital, backticks): both wordings are recognised.
- Live run on the user's cubic: the model also kept the rejected name inside its corrections, despite the note. Reusing
  a name Lean already rejected in this search now ends the line of attack at once: fresh sample, with the warning at
  the top of the task.

## D28 — No host code execution through Lean compilation (finding of S-E, 2026-11-21)
- Lean runs code while elaborating a file: `#eval` (IO), `initialize`, user-defined elaborators/tactics/macros
  (`elab`, `macro`, `syntax`, `@[tactic …]`, `run_cmd`…), `unsafe`/`implemented_by`, native code. Model output, paper
  text given as hints, and paired remote devices all reach the Lean checker, so this was a host code-execution path.
- `leancheck.exec_risks()` scans the code with a Lean-aware lexer (nested block comments, line comments, strings;
  unterminated comment/string = scanned as code, fail closed) and `runtime/lean.py` refuses to compile when any risk is
  found — single choke point before every compilation. Imports limited to Mathlib, Aesop, Batteries, Std, Qq,
  ProofWidgets, Plausible. Word-level matching can refuse a legitimate file using these words outside comments
  (e.g. a variable named `prefix`); accepted trade-off, refusal message names the construct. To be re-reviewed by S-H.

## D29 — Incident: an automatic update ran during a test and wrote to ~/.elan (2026-11-21)
- A test server started from the dev checkout with a temporary config (`updates_auto` defaults to true) upgraded the
  dev checkout's `workspaces/lean-current` to Lean 4.36.0 / recent Mathlib at 16:11 (verify-then-switch worked; the
  proven dossiers were re-checked), and installed the toolchain v4.36.0 into the user's `~/.elan` because the prefix
  did not exist yet (ELAN_HOME fallback). No toolchain was removed by Madalean (v4.34.1 is still there).
- Rules from now on: automatic installs only run from an installed prefix (never from a dev checkout or with a
  temporary config dir), and never with `~/.elan` — if the prefix elan is missing, the update is notify-only.

## D30 — Adaptive model selection for proofs: leaderboard + bounded tournament (user request, 2026-11-21, S-J)
- Request: when a task fails after 4 inconclusive attempts, switch model; remember which model solved what; keep the
  best and most efficient; or race several models on the same problem and keep the best two for the next tasks —
  « safe but fast, beware of infinite loops ».
- Observed: free keyless providers often answer 429 and the router falls through many models;
  `kilo:nvidia/nemotron-3-ultra-550b-a55b:free` proved 3 of 4 test problems in agent mode while others failed or were
  paused; a cubic-polynomial problem failed after 4 agent runs (55 min) on one model.
- Decision: a persisted, decayed, Bayesian leaderboard per model × task (× domain) feeds the router as a bonus
  (explainable); the proof stage runs round 0 with the best model (4 attempts, the 2nd best replaces it only when it
  cannot run), then up to 3 races of 3 never-tried models (Goedel local counts as one), first Lean-verified proof
  wins. Hard caps: 40 min, 16 attempts, 3 M tokens, 3 rounds, each model once per task beyond round 0. Paid models
  only with `paid_first` / explicit choice, with an estimated cost. Details: docs/BRAIN.md §11.
- Rejected: racing all contestants from the start (wastes free quotas, more 429s); unbounded « retry until proved »;
  recursive re-tournaments.

## D31 — Proof decomposition as THE way to prove hard theorems, bounded (user request, 2026-11-21, S-L)
- Request: Lean splits each hard theorem into lemmas shown as a graph (mind map); independent lemmas if possible; the
  user validates (or edits) the PLAN, then Madalean proves each lemma automatically and only asks again when one
  fails (another track, a new split, or a `sorry` hole); « ne pas se perdre », « attention au piège du découpage
  infini ».
- Decision (extends `research/proofplan.py`, no parallel system): an analysis writes a main track + ≤ 2 alternative
  tracks, each with 2–6 lemmas AND the combination (Lean proof of the parent from the lemmas). ONE Lean compile gates
  the plan before the user sees it: lemma statements with `sorry`, each combination, and equivalence probes (child ⇔
  parent by `exact`/`apply`/`simp_all only` both ways); a failing plan is regenerated with Lean's errors (≤ 2 tries),
  otherwise shown « à vérifier ». A second compile applies the obvious-stop rule (omega, norm_num, linarith, simp_all,
  aesop, `exact?` under a heartbeat cap; never citing itself): such a lemma is proved at once and never split.
  When all lemmas of a node are proved, the stored combination is compiled with the REAL lemma proofs under the
  strict verdict (D28 gate) — the node is proved, up to the root. A failed lemma: other track → split deeper →
  hole; a hole makes ancestors « Conditionnel — N trous », never verified (same invariant as S-G).
- Termination: depth ≤ `plan_max_depth` (3), ≤ 6 lemmas per track, ≤ 2 alternatives, ≤ 30 live nodes (the budget
  truncates alternatives first, then the last split), ≤ 2 model calls per analysis, a run budget
  (`plan_budget_minutes`, 180), a lemma equal (text) or equivalent (Lean) to its parent refuses its whole track, an
  obvious lemma cannot be split, and every split is a user action (failure options) — nothing splits by itself.
- Rejected: splitting until every step is « obvious » (= line-by-line proofs, unbounded); recursive automatic
  re-splitting on failure (the user chooses); trusting the model's combination without Lean.

## D31 — Check the statement and look in Mathlib before proving (user's failures of 2026-11-21, S-K)
- Observed on the user's own dossiers: a compact set without « non vide » and two subsequences without « même limite »
  were translated into FALSE statements and searched 8 times; Cayley-Hamilton was translated with `minpoly`, then with
  `LinearMap.charpoly K f` (does not compile); Riesz with an invented `[Banach 𝕜 X]`; E/ker f ≅ Im f never compiled —
  although Mathlib has `LinearMap.aeval_self_charpoly`, `FiniteDimensional.of_isCompact_closedBall`,
  `LinearMap.quotKerEquivRange`.
- Decision: two bounded stages (docs/BRAIN.md §12). « Vérifier l'énoncé » before the first proof search of each
  statement: model fidelity check (JSON issues + fix) in parallel with Lean probes of the pinned negation
  `¬ (∀ BINDERS, CONCL)` (automatic tactics, degenerate instances ∅ / 0 / constant functions, the model's
  counterexample tactics). « Faux » only when Lean proves the negation (strict re-check, D28 gate); the model alone can
  only make it « douteux ». Both stop the automatic chain with the reasons and two buttons (« Corriger l'énoncé avec :
  … », « Prouver quand même »); never silent. « Mathlib d'abord » in the proof stage: famous table + RAG candidates,
  one-line templates in ONE compilation, `exact?`, then ≤ 2 short model proofs using the candidates; the translator
  gets Mathlib's statement as a reference when a known result is named.
- Rejected: trusting the model's « false » (free models over-flag and under-flag: on the real run one called the
  Riesz statement with `[NormedField 𝕜]` faithful); `slim_check`/`plausible` (random testing runs user definitions
  through the interpreter at elaboration: kept out until S-H reviews it); `exact?` as an accepted proof (forbidden in
  proofs: its « Try this » suggestion is re-checked instead).
- Loop guard (coordinator report): free reasoning models sometimes end a correct answer with endless
  `import Mathlib.…` lines; the guard stopped them (right) and the formalizer threw the whole answer away (wrong). The
  last complete ```lean4 block before the loop is now a candidate (Lean decides); the pipeline's guard is reset when
  the engine restarts with another model; loop-finished attempts record streamed tokens and time (were 0).

## D32 — LAN listener kept (user decision, 2026-11-21)
- The user keeps the LAN listener (port 11502, plain HTTP) for devices without Tailscale. Browsers there need a code at
  every visit and get a temporary session; app shells keep their device token. Accepted risk: on the LAN the code and
  the session cookie travel unencrypted on the Wi-Fi (no `Secure` flag possible over HTTP); Tailscale (HTTPS) stays
  the recommended path. Listed in docs/SECURITY.md accepted risks.

## D33 — Hugging Face Goedel online first; local models only offline (user decisions 2026-11-22, S-T)
- Goedel-Prover-V2-32B is served live on Hugging Face Inference Providers (featherless-ai). With the user's HF token
  it opens every proof (tournament round 0) with Goedel's own loop and verbatim prompts, pinned, paid within the same
  monthly / per-proof caps as Claude (no published price: conservative estimate $1.00 / $3.20 per MTok). Free models
  follow as before; Goedel-Formalizer is used when a provider serves it (none on 2026-11-22).
- Local models (Goedel 8B, Qwen on llama-server) run only without Internet or when no online model could run at all;
  never as a tournament contestant while online, never after online models searched and failed. llama-server stays
  stopped in normal online use. Reachability: cached probe (30 s / 10 s), « provider down » distinct from « offline ».
- Rejected: listing the router's whole catalogue (hundreds of paid general models; the Goedel prompts are the point);
  running Goedel 32B as a tool-using agent (it is not trained for tools); a key test by inference (costs credits:
  `whoami-v2` instead). Details: docs/BRAIN.md §13.


## D34 — Automatic model rankings and tracked component updates (user request, 2026-11-22, S-V)
- Request: « donner régulièrement les ranking des meilleurs modèles de façon automatique dans l'app comme dans
  Tontolo, bien suivre les nouveautés et les mises à jour. Sage, LaTeX, Lean et Mathlib doivent être à jour
  régulièrement. »
- Rankings: per domain, Madalean's own Lean-verified results first, then the public LMArena signal (keyless HF
  datasets-server, CC BY 4.0, cited with its publish date; verified 2026-11-22), then the catalogue estimate — each row
  says which. Exact-name matching only; no score for an unlisted model. Catalogue every 12 h, public weekly, manual at
  most hourly; never in local mode. New models get « Nouveau » for 14 days and a small exploration bonus in the router.
  Rejected: Artificial Analysis (needs a key; possible later), scraping leaderboard web pages (unstable, licence
  unclear), fuzzy name matching (would attribute scores to the wrong model).
- Components: pins brought by a signed release (`deps`: Sage env, main env incl. tectonic, TeX bundle, elan…) now
  install automatically at a quiet moment like Mathlib, with rollback; the tectonic bundle relay is probed for newer
  bundles (notify only). D29 unchanged. Details: docs/BRAIN.md §14, docs/ARCHITECTURE.md §12.


## D36 — Sandboxed tools get a real private home; smoke suite + health self-test (user request, 2026-11-22, S-AC)
- Request: fix « Read-only file system: '/nonexistent' » (Maxima in a Calcul cell) **at the root, for every case**.
- The sandboxed kernel's `HOME` was a missing, read-only path; each library that caches under `HOME` broke in turn.
  Decision: every sandboxed tool has a real, writable, private, short home — kernels: `/tmp/h` bound to
  `<experiments>/.home/<project|shared>` (persistent caches); Lean and TeX: `/tmp/home` on the sandbox's tmpfs
  (ephemeral). All XDG / Sage / Maxima / IPython / matplotlib / numba / cython / pip / TeX directories inside it.
  The writable surface of each sandbox is unchanged (the home is inside the already writable directory, or on the
  sandbox's private tmpfs); no network, no secret, hidden config directories as before (tests).
- Rejected: patching variables one library at a time (the integrator's `MAXIMA_USERDIR`: the next library breaks);
  `HOME` = the experiments directory itself (too long for GAP's probe; mixes caches with the user's files);
  `PYTHONPYCACHEPREFIX` (recompiles Sage at each start, 0.9 → 3.0 s); a throwaway home per kernel start (Maxima
  rebuilds its cache at every start: first Fourier cell 8.1 s, 0.9 s with the persistent home, measured).
- Regressions are caught before the user meets them: a smoke suite in the real sandboxed kernel (tests, marker
  `sage`) and its fast subset as a health self-test after each Sage / Madalean / Lean / TeX change, with « Réparer »
  (reset the kernels' homes, test again). Details: docs/CALCUL.md §10, docs/SECURITY.md (F6).


## D35 — Calcul: latency first for code transcription, automatic corrections, version-checked syntax, recipes (user requests, 2026-11-22, S-AB)
- Request: the « Demander » transcription was very slow; « Réécrire » was refused (« le dossier travaille »); the
  model must write code valid for the installed Sage / Lean / Mathlib; fewer buttons; explanations on demand;
  automatic correction of failing model code; learned recipes; long formulas cut on a phone.
- Transcription = a dedicated fast path of the brain (`classify.task("transcribe")`, docs/BRAIN.md §15): measured
  latency in the ranking, staggered race of ≤ 3 models, minimal thinking, short timeouts, own request pool, no job
  slot. Rejected: a new `Role` (the roles are a fixed interface used everywhere); always racing 3 models from the
  start (triples requests for nothing when the first model is fast); a fixed model (free quotas run out: 429/503 were
  seen during the measurements, the race absorbs them).
- One generation per cell: a new request replaces the running one; the automatic correction runs after the kernel
  lock is released. The notebook's « busy » is its own error (`calcul_busy`), never the dossier text.
- **Automatic correction policy** (safe and smooth): before display, code that does not compile goes back to the
  model up to 2 times (nothing runs). After a failed run, up to 3 corrections per request, each a visible version
  (« Corrigé automatiquement », « Revenir à la version précédente »). The corrected code **re-runs by itself only
  when the host's policy already lets model code run without approval (`experiments_auto`)**; otherwise it is shown
  for one click « Approuver et exécuter ». Rejected: « approval covers the request » (an approval of code X would let
  an unseen code Y run: the approval-by-hash rule of D28 / S-M stays exact); asking a confirmation for each
  intermediate attempt (too many clicks for code that does not even compile).
- **Syntax catalogue**: small cards per tool and installed version whose entries are executed (Sage) / compiled
  (Lean, plus the existing name index) during a build; failing or deprecated entries dropped; rebuilt on version
  change (start, update checkers' pass, Mathlib update). Fixed system prompt per version so provider prompt caching
  applies. Signatures and docstrings come from the installed Sage by introspection. Rejected: a hand-written card
  per version (drifts), the whole Sage reference manual in the prompt (slow, costly).
- **Recipes**: local only (`<config>/research/recipes.json`), tied to the Sage version and re-checked at each
  update; an exact-template match with safe parameter substitution answers without a model call (still model code:
  approval), otherwise a close recipe is an example for the model. Rejected: embeddings (an Ollama model may hold the
  GPU; word overlap + templates are enough for the notebook's short requests); sharing recipes between hosts.
- Cells: one « + », a new cell recognises code vs request (installed Sage's preparser + language markers) with a
  one-click « Code / Demande » chip; type menu in the cell head; actions right below what they act on.
- « Expliquer » is generic over sage | python | lean (`POST /api/code/explain`) for the Lean screens later.

## D38 — Stages in parallel, fast models for the short stages, nothing redone twice (TODO B12–B14, 2026-11-22, S-AF)
- Measured (B9): the first proof attempt started about 2.5 minutes after Lean accepted the statement (median 152 s
  on the user's jobs): guided reading (median 49 s) and statement check (40 s) ran first although only a « faux » /
  « douteux » verdict may stop the proof. Short stages sometimes landed on the local GPU model (265–395 s).
- **Parallel stages** (`pipeline/runner.py`, setting `parallel_stages`, on by default): after the statement, guided
  reading, statement check, Mathlib-first and the proof search run as asyncio tasks of the same job; explanation and
  informal proof are written together (the informal proof is recorded after the explanation, so the thread keeps its
  order). The first Lean-verified proof (Mathlib-first, a quick proof found by the check, or the search) cancels the
  other proof work; it is recorded only after the check, so a « faux » / « douteux » verdict still means « preuve
  non lancée » (same events, same `statement_false|doubtful` error, « Prouver quand même » unchanged) — even when the
  search had already found a proof (rejected: keeping that proof as verified; the user decides on the statement first).
  Mathlib-first's candidates reach the provers as soon as known (`job.mathlib_hint` is read at each new agent attempt).
- Safety: each stage task has its own resource owner `<job id>#<stage>` (the local GPU holder is per owner: two stages
  of one job never share or switch a loaded model under each other); « Arrêter » cancels the job task, whose
  `finally` cancels and awaits every stage task; leftover slots of the sub-owners are released by the orchestrator.
  Dossier writes stay safe: mutations happen on the event loop between awaits and `repo.save` serializes the whole
  dossier under its lock (the last writer always carries every earlier event / version). Stage results check that
  the statement / proof they were made for is still current before recording.
- Never parallel in `local` mode or when the role has no online model (one GPU model at a time: parallel stages
  would swap models on the GPU and be slower). Rejected: a set-valued `job.stage` (breaks every client); kept the
  main stage in `stage`, added `stages` and `timings`.
- **Short stages** (understand, route, notes, check reading, explanation, informal): the latency-first path of D35
  with the role's own categories, half latency weight for writing, local models only when every online model failed
  (BRAIN.md §16). Rejected: a separate « fast » role list (roles are a fixed interface); excluding local models
  entirely (offline must keep working).
- **Never redo twice** (`pipeline/stagecache.py`, `<cache>/stage-cache.json`, 400 entries per kind, LRU): key =
  normalized statement (comments, spaces and the theorem's own name removed) + workspace + Lean + Mathlib versions
  (+ the user's words, learning flag and language for the check: fidelity is judged against the words). Reused: the
  check verdict (not « unknown »), a Mathlib-first success (tactic + lemma, re-assembled for the current theorem and
  judged by a fresh strict Lean check; dropped when Lean refuses it), a Mathlib-first failure with candidates (hint
  for the provers, no new search). Rejected: caching proofs as « vérifiée » without Lean; caching the adaptation by
  a model as a negative forever (it is only skipped for the same Mathlib version). Library lemmas offered first:
  unchanged (`lib.relevant`).
- Measured: job `timings` (start / end per stage, kept in the job history) and `seconds` in the result events;
  `scripts/perf_report.py` reads them; `scripts/dev/perf_stages_demo.py` replays the real medians on the demo
  server (docs/PERFORMANCE.md « Étapes en parallèle (S-AF) »).

## D40 — New visual identity: « Madal∃an », navy and orange (user request, 2026-11-22, S-AH)
- The user supplied the logo (« Voici désormais notre identité visuelle, remplace tout ») : navy `#002B5C` script,
  the « e » as an orange `#FE7B01` ∃, an orange swoosh. It replaces the baobab-∀ icon, the serif text wordmark and the
  ink / paper / laterite palette everywhere (web UI, site, READMEs, Android, AppImage / desktop entry). docs/BRAND.md.
- **Vector master traced, not redrawn**: navy and orange separated by colour, traced with potrace, written as three
  absolute paths (`shells/branding/madalean-wordmark.svg`); rendered back over the source the difference is only
  anti-aliased edges (RMSE 2.5 %). Rejected: redrawing the script by hand or setting it in a font (loses the user's
  lettering). One script (`scripts/build_brand.py`) derives every other file, so a future logo tweak is one run.
- **App icon = orange ∃ + swoosh on a navy rounded square**: the ∃ is the distinctive part of the logo and stays
  legible at 16 px; the whole wordmark does not (a 3.4:1 word is under 5 px tall in a 16 px square). The logo's own swoosh
  is a 14:1 hairline, so the icon redraws it as a thicker crescent with the same rise; ≤ 32 px uses a heavier variant.
  Android adaptive foreground keeps the mark inside the 66 dp safe zone; monochrome layer for themed icons.
- **Accessibility first**: orange on white is 2.6:1, so it is never text or a thin icon on light surfaces — only fills,
  rules, underlines, highlight outlines (`--laterite-mark`). Orange text uses `#A84B00` (5.7:1) in light, `#FF9A3D`
  (8.2:1) in dark. Primary buttons stay navy with a white label (14:1); an orange button would need a navy label
  (5.4:1), never white. Links and focus use a navy-family blue `#0B4F9C` (8.0:1) rather than navy itself, so links stay
  distinct from body text. Dark theme surfaces are navy-tinted. Token **names** kept (`--ink`, `--accent`,
  `--laterite`, `--laterite-mark` …) so no component changed meaning; added `--brand-navy`, `--brand-orange`,
  `--on-brand-orange`. axe (e2e) clean in both themes.
- Header: the wordmark (white-script file in dark themes, switched by CSS on `data-theme` / `prefers-color-scheme`)
  from 1024 px up, the icon below. Pairing screen: the wordmark. « À propos »: icon + wordmark. Text alternative is
  always « Madalean ». Added a PWA manifest (with a maskable icon), `favicon.ico`, a full-bleed apple-touch icon.

## D39 — Calcul: one canonical code per request — request analysis, catalogue of structures, the best version kept (user request, 2026-11-22, S-AG)
- Request: « l'écriture de code est trop aléatoire, ça doit retenir le meilleur ; sur Sage ça oublie de charger les
  bibliothèques ; F_125 doit être reconnu comme F_{5^3} avec une syntaxe unique si je regénère deux fois ; un
  catalogue de la structure des codes Sage, Python et Lean en analysant la demande ».
- Causes found: temperature 0.2 and a staggered race (the first model to answer won: another model, another style,
  each time); « Réécrire » bypassed the cache and the recipes on purpose; recipes matched words, not mathematics
  (F_125 / F_{5^3} / GF(125) were three requests); the syntax card is rules, not constructions; nothing checked
  imports or names relied on from earlier cells.
- **Request analysis without a model** (`research/intent.py`): objects with canonical parameters (finite fields by
  their factored order, F_12 refused with the reason; Z/nZ; Q, Z, R, C, Z[i]; K[x, y]; Q(√d) reduced to squarefree d,
  Q(i), Q(ζ_n), Q(∛2); matrices; S_n, A_n, D_n, C_n; elliptic curves by their Weierstrass equation or label;
  integers), the operation (≈ 50, French / English), formulas in one spelling (own tokenizer: implicit products, ²,
  √, π, LaTeX). Key = hash of that structure; unknown words stay in the key (two different requests never share
  code). Rejected: a model to normalize (non-deterministic, slow); sympy in the server (not in the installed env).
- **Catalogue** (`research/codecat.py`): one construction per object / operation in Sage and Python (sympy / numpy
  / matplotlib, every import explicit) with naming conventions (`F125.<a> = GF(5^3)`, `Z12`, `R.<x>`, `K`, `M`, `G`,
  `E`, symbolic variables always declared), and Lean / Mathlib constructions **per version** (Lean 4.9 of the
  prover: `Fintype.card` / `Nat.factors` / `∑ … in`; current Mathlib: `Nat.card` / `Nat.primeFactorsList` /
  `∑ … ∈`). Verified by running samples (request → assembly → assertion) in the installed Sage and the kernel's
  Python, compiling the Lean entries with each workspace; a failing entry is not used. Rebuilt by the syntax-card
  hooks (start, update checkers' pass, Mathlib update). Python refuses what sympy cannot do (F_{p^k}, Z[i], curves,
  number fields): the model writes it rather than wrong code.
- **Generation**: (1) the stored best version of the intent, as is — « Réécrire » included (the user wants one
  syntax per request); (2) fully covered → assembled, no model; (3) S-AB template shortcut; (4) model: the
  catalogue's constructions are a mandatory prefix, enforced after (the model's redefinitions of those names are
  dropped), temperature 0 + seed, ONE pinned model per language chosen by measured run success on Calcul (sticky:
  replaced only when another is ≥ 0.15 better over ≥ 5 runs, or after two misses), the race of D35 only as fallback;
  earlier failing versions are shown as « do not repeat ». Output canonicalized (imports on top, deduplicated,
  ordered; missing imports / conventional objects / single-line definitions of earlier cells added by static
  analysis). Rejected: temperature 0 alone (providers still differ; the race picks a different model); caching by
  text (F_125 vs GF(125)).
- **Keep the best** (`research/recipes.py`, schema 2, S-AB file migrated with a backup): per intent, every version
  and its runs; ranking ran OK > approved > ≥ 30 % faster > older (no flapping on timing noise); a version that
  only failed is never preferred again. « Autre version » (cell menu, small) asks the model on purpose for a
  different version (temperature 0.7, another seed); it replaces the best only when it ranks strictly higher.
- **Auto-fix**: a run error that is a missing name (`np`, a conventional `F9`, a definition of an earlier cell) is
  fixed deterministically first; only other errors go to the model (D35 policy unchanged: approval rules, ≤ 3).
- UI: « Reconnu : corps fini F₁₂₅ = F_{5³} · … » under the request; a wrong request (F_12) is said there, without
  code; the head shows « construction vérifiée » / « meilleure version ». Measured (docs/PERFORMANCE.md, CALCUL.md
  §3.6): 31 typical requests in two notations each → 31/31 byte-identical after « Réécrire » and across notations,
  29/31 without any model (Sage), all 31 Sage cells ran; analysis + assembly ≈ 2 ms.


## D37 — Lean kept warm for intermediate attempts; a fresh strict Lean still decides (user request, 2026-11-22, S-AE)
- Request (TODO B10): every check restarted Lean and reloaded Mathlib (2–3.5 s warm cache, 10–34 s cold, ~3.4 GB);
  « plus rapide sans perdre la fiabilité ».
- Decision: Lean's own language server (`lean --server`, shipped with every toolchain, measured on v4.9.0-rc1 and
  v4.36.0) kept per workspace in use, Mathlib loaded once, in the same `leansandbox` as every Lean (D28; `untitled:`
  document, no `lake`, gate before anything is sent). Opt-in per caller: only a job's intermediate checks
  (`RunnerIO.check`) use it; everything else stays fresh by default.
- Reliability rules: a warm acceptance of a strict check is re-checked by a fresh `lean --json`, whose verdict and
  axioms are returned (the warm Lean can only make attempts fail faster); the first warm verdict of each worker and
  one in 20 afterwards are audited fresh; any verdict disagreement keeps the fresh verdict and sets the warm Lean
  aside for that workspace (health row, « Réparer »); each attempt runs after a reset of the document to the header
  (no snapshot of a previous attempt reusable); timeout / cancel / crash kill the worker; other headers, busy or
  loading worker → fresh. Messages are mapped to `lean --json` lines: identical messages, positions, verdicts and
  model feedback on the 21 test attempts, both Lean versions (real-Lean test).
- Resources: lazily started (the first check of a job runs fresh meanwhile), ≤ 1 per workspace, ≤ 2 workspaces,
  stopped after 10 min idle (setting), on workspace change, when switched off, at shutdown; a warm check holds a
  `lean` slot. Setting « Garder Lean prêt d'avance » (default on), health row « Lean prêt d'avance ».
- Rejected: leanprover-community/repl (not shipped with the toolchains, would need a build per Lean version and
  a network download; the LSP route works on both versions); a new document per attempt (each document is a new
  file worker that reloads Mathlib); `textDocument/waitForDiagnostics` (spins forever on v4.9 when the request
  overtakes the edit); a header-only reset document (v4.9 re-imports Mathlib whenever the first edit position is
  not strictly after the header: the worker's prefix includes the first character after the header); trusting a
  warm acceptance; early abort of streamed answers (B11: designed in docs/BRAIN.md §17, not built — a cut is
  rarely certain and a wrong cut loses a proof).

## D41 — The conductor: Claude directs each request within 1 USD, the next best model otherwise (user request, 2026-11-22, S-AI)
- Request: « Claude orchestre tout de façon optimale » — reads the problem, splits it into tasks, picks the model of
  each task from the ranking, receives the outputs, corrects and optimises the errors, Madalean executes; under
  1 USD per request; the second best model when Claude is unavailable; each model reads the rules of the tools it
  uses; prompt compaction; costs, durations and slowness measured, not fixed; « tu ne casses rien ».
- User's answers: conductor chosen per decision among Haiku / Sonnet / Opus 5.5 from difficulty, budget left and
  measured data; 1 USD per request, then « Plafond atteint : continuer avec Claude (+0,50 $) ? » (yes: +0.50; no:
  without Claude); Claude reviews plans, failures and the final coherence only; on by default with a Claude key,
  switch in Réglages › Modèles, cost shown on each request; without Claude the best measured model directs, and with
  no capable one the pipeline runs unchanged.
- Decision (docs/BRAIN.md §18): a contained hook of the pipeline (`pipeline/conductor_hook.py`, ≈ 25 lines in
  `runner.py`) — plan written beside the first stage (the stages wait ≤ 25 s for it), structured JSON validated by
  code; model per task chosen by the conductor AMONG candidates the code ranks (router score − measured latency −
  cost penalty for paid models); corrections only when Lean rejects a statement or no proof is found (≤ 3 each, the
  3rd on Opus), each judged by Lean like any other; final coherence check reported, never overwriting. Conductor
  choice by a utility (posterior success per decision kind, difficulty, cost vs budget left, measured latency),
  fallback chain Claude → Claude → free → none on 429 / timeout / refusal / invalid JSON. Request cap = the job's
  spend scope cap (replaces the per-proof cap for that job; the monthly cap always wins). Tool rule cards (Lean card
  verified by S-AB's syntax catalogue, Madalean conventions, Sage/Python, LaTeX, explanation) compacted per role and
  request: a stable versioned block before the cache breakpoint, the request's rules after it.
- Rejected: Claude reviewing every output (cost × 5, slower; Lean already judges proofs); letting the conductor
  write proofs itself before the tournament (the free provers and the S-M reinforcement already do it; Claude
  corrects the closest failed attempt instead); assigning paid models to proofs from the plan (unbounded agent
  tokens: Claude stays the tournament's final reinforcement within the same cap); the `anthropic` SDK (not a
  dependency; every request keeps going through `brain.net.Http`: local-mode enforcement, key-host binding); a
  fixed conductor model (measured: an unmeasured Opus otherwise beat a measured Sonnet on latency); caching the
  whole request with the top-level breakpoint (measured: 2 104 of 2 108 tokens written at 1.25×, never read again);
  automatic splits into lemmas (D31: the user decides — the plan only suggests them); a free-model plan skipped
  when Claude is declined (the user's answer lists « cap declined » among the cases where the next best directs).
- Measured (docs/PERFORMANCE.md « Chef d'orchestre »): demo replay — same worker calls, +2 conductor calls, ≈ +2 s
  when everything works; a rejected statement or a failed proof is corrected instead of a failed job. Real API
  (11 calls, 0.085 USD in total): plan 7.5–10.4 s (Haiku 0.001 $, Sonnet 0.009–0.015 $, Opus 0.029 $), correction
  2.9 s (0.005 $), final check 3–4 s (0.0002–0.006 $); stable prefix read from the cache on the next call (1 858 of
  2 108 tokens).

## D42 — Calcul: « Expliquer les étapes du calcul », intermediate facts computed by Sage (user request, 2026-11-22, S-AJ)
- Request: « une explication des étapes de calculs est nécessaire dans Sage » — how the result of a cell is
  obtained, as a mathematician would do it by hand, ending on the cell's actual result.
- Decision (docs/CALCUL.md §3.7): a third mode `steps` of the existing « Expliquer » service (`research/explain.py`,
  fast short-text path of BRAIN.md §15, streamed as `calcul.steps`, cached in memory). Intermediate results are not
  left to the model: deterministic step probes (`research/steps.py`) keyed by the recognized operation (S-AG intent,
  else the code's last expression) — factor, integrate, roots, det, solve — compute and check the key quantities in
  the cell's own kernel (product of irreducible factors == input, F' == f and F(b) − F(a), f(r) == 0 and minimal
  polynomials, triangular form and det(P)·∏diag, substitution / A·x == b and kernel dimension); the model gets them
  as facts to use as is, the UI shows each with « vérifié par Sage » / « calculé par Sage ». No probe → the
  explanation is shown as « Explication sans vérification » with the reason.
- Safety: the probe is Madalean's fixed program; the cell's code enters it only as a JSON string and runs only if
  the cell itself may run (user code, or model code approved on this host, D35), from a device allowed to execute,
  never while the notebook runs. Evaluated in a copy of the kernel's namespace, outside the history (`_`, names and
  execution count unchanged). The recomputed value must equal the cell's output, else the facts are dropped.
- Rejected: asking the model to write the verification code (model code would need its own approval each time and
  could check the wrong thing); a probe for every operation (kept to the five with a clear by-hand derivation; the
  others get the method, unverified); Sage's own step-by-step (none exists in Sage for these operations); a cache
  on disk (the answer depends on the model and language; memory is enough for a session).

## D43 — One top bar: the logo is the menu, « Projet › Dossier » switcher, status panel; Enter sends; outside click closes; autosave everywhere (user request, 2026-11-22, S-AK)
- Request: « le logo est à la fois le menu déroulant et le retour à l'accueil ; les boutons du dessous ne sont pas
  nécessaires ; menu déroulant sur le nom de projet ou dossier, en texte complet ; le nuage de modèle affiche les
  ressources matérielles et les tokens ; simple mais complet, sans redondance ; Entrée pour lancer, Maj+Entrée pour
  aller à la ligne ; un volet se ferme en cliquant ailleurs ; enregistrement automatique de chaque modification ».
- Audit first (docs/UI.md §14.1, 20 findings): the same destinations were reachable from up to four places (☰, rail,
  rail bottom links, phone bottom bar, top bar), the mode switch and Réglages were duplicated, the project select
  was duplicated and truncated, the activity drawer repeated the Activité screen, the dossier list hid behind ☰
  below 1024 px, the « Qui reçoit quoi » pill was a cut sentence.
- Decision — **one top bar** `[logo ▾] [Projet › Dossier ▾] … [Chercher] [état]` + a **project bar** of the
  project's sections on project screens; no rail, no drawer, no bottom bar. The **logo menu** holds every other
  destination (Accueil first; Activité, Bibliothèque, Glossaire, Carnet, Aide, Réglages; Apprendre / Recherche;
  the bar toggle) and shows the project's sections only when the bar is not on screen. A second click on the logo
  while the menu is open goes home (the user's « à la fois menu et retour à l'accueil ») — a single click must open
  the menu, since home is also its first, pre-focused entry. The **context switcher** is the only project / dossier
  chooser: full names (two lines, tooltip), projects beside the highlighted project's dossiers (search, status,
  lemmas). The **status button** merges the privacy pill and the activity drawer: mode and model per running job,
  CPU / RAM / GPU / VRAM, tokens and cost (this request, today, this month), running jobs with Stop, links.
  Rejected: keeping the rail on desktop (it duplicated the bar and the switcher, and forced a different model on
  tablets); a hamburger next to the logo (two buttons for one menu); a separate dossier crumb (two switchers).
- **Tokens of every call** (`brain/usage.py`): the provider clients (and the demo's scripted brains) record tokens
  per day / provider (persisted, `model-usage.json`, 62 days) and per request (`slots.CURRENT_JOB`, the 200 most
  recent, in memory); USD comes from the spending ledger for paid calls (spend.py). `GET /api/usage` adds CPU (two
  reads of /proc/stat), RAM (/proc/meminfo), GPU (the existing nvidia-smi monitor, polled only when its snapshot is
  older than 4 s). The UI polls it every 3 s **only while the panel is open**. Rejected: pushing resources on the
  WebSocket (every client would pay for it all the time); psutil (not in the installed env).
- **Enter sends, Shift+Enter is a new line** in every field that sends / launches; Calcul code cells: Enter runs,
  Shift+Enter keeps the indentation, Tab / Shift+Tab indent (Escape leaves the cell: no keyboard trap). Exceptions on
  purpose: long-form editors (article, note body, text cells, profile, BibTeX paste, experiment code, plan node
  fields) keep Enter = new line. Never while an IME composes. On touch-only screens Enter stays a new line and the
  button sends (no Shift+Enter on on-screen keyboards). One rule in `lib/ui/enter.ts` + the CodeMirror keymap.
- **Outside click / Escape** close every non-modal panel through one action (`lib/ui/dismiss.ts`): a stack so Escape
  closes the innermost only, focus back on the opener, events inside a modal dialog opened from a panel ignored.
  Native dialogs already close on backdrop click / Escape; their drafts live in the screen; the plan node editor
  saves on close instead of discarding.
- **Autosave** (`lib/ui/autosave.svelte.ts`): debounce, flush on blur / in-app navigation (router hook) / hidden or
  closed page / unmount, retry with backoff up to 30 s, 409 = conflict (text kept, no retry). New: dossier title
  in place, statement while editing, Calcul cells while typing, experiment code, project title / description,
  profile; notes and article gained flush-on-leave. Removed: rename dialog, « Enregistrer seulement », Profile's
  « Enregistrer », plan « Enregistrer ». Kept explicit: actions that are not saving (Retraduire, Exécuter, Publier,
  Compiler…) and API keys (checked and tested, never autosaved).


## D44 — Guided install (one engine, terminal + graphical `.run`), reuse of system SageMath / TeX Live, showcase site, stable release names (user request, 2026-11-22, S-AL)

- **Request** (French, summarised): a more attractive site with the author's contacts on the site and in the apps; at
  install time Madalean must guide the user to the best tools for the machine (Sage, local model or none, LaTeX,
  Python…), check what is already there, help install the rest, and guide the first configuration — all documented on
  GitHub Pages. Answers: contacts = README's; assistant = terminal + first opening in the browser (the in-app part is a
  later session); existing system tools = proposed, the user chooses; site = showcase home + academic guide/manual.
  Then: a graphical self-extracting `.run` installer opening a wizard in the browser; the site shows no version and
  links to the latest server (.run, sources) and client (AppImage, APK) files.
- **One engine** `madalean/deps/assistant.py` (stdlib only, Python ≥ 3.8, runs under the system `python3` before
  Madalean's own environment exists; after step 3 with Madalean's Python when there is none): `detect()` (CPU, RAM,
  disk, NVIDIA GPU + VRAM + CUDA through `nvidia-smi --query-gpu`, SageMath + its `sagemath` Jupyter kernel, TeX Live
  year + fontspec, tectonic, Pythons, elan toolchains, Ollama, Tailscale, bubblewrap, models in ~/models, prefix
  state), `recommend()` (plan + reason per item, FR/EN, options marked unavailable when incompatible, advice with the
  exact package command — never run), `validate()`, `shell_vars()`, `record()`/`apply_pending()`. Front-ends: the
  terminal assistant of `install.sh` (interactive only when stdin and stdout are terminals and neither `--yes` nor
  `--plan` is given — `--yes`/non-TTY = the 2.0.0 defaults, unchanged, checked by a test), the graphical installer
  (`packaging/installer/server.py`), and `GET /api/setup` (host only, read-only) for the future in-app wizard.
  `install.sh` reads the plan as `KEY=value` lines matched against fixed allow-lists (no `eval`).
- **Plan items** and defaults (`--yes`): models `all` (≈ 15 GB; `prover` ≈ 5 GB; `none`), llama.cpp `auto` (CUDA when
  the driver allows) / `cpu`, Sage `later` (own copy on first use) / `now` / `system`, TeX `own` / `system`, workspace
  `import` / `build` / `skip`, mode `auto` / `online` / `local`. Recommendations: all models with ≥ 10 GB VRAM and
  ≥ 15 GiB RAM, prover only with ≥ 7.8 GB VRAM (24k context, q8_0 KV ≈ 7.0 GiB, config.py), otherwise « pas de modèle
  local conseillé » + CPU llama.cpp (23 MB instead of 660 MB) + mode `online`; system Sage when ≥ 10.0 AND its kernel
  exists; tectonic always (TeX Live stays the automatic fallback); build lean-current when no workspace and enough
  disk.
- **Reuse of system tools** = two settings, `sage_source` (auto | own | system) and `tex_engine` (auto | tectonic |
  system), published to `madalean.deps.preference()` whenever settings load or change, read by
  `sagebridge.find_kernelspec` (system = system kernel dirs only, own = prefix only, auto = prefix first — the 2.0.0
  behaviour) and `export._engines` (system = TeX Live first, tectonic last; tectonic = tectonic only). The S-AC/S-H
  sandbox is unchanged for both: the Sage launcher (env allow-list, private home, rlimits, bubblewrap with `/`
  read-only) and `tex_confine` (system TeX trees mounted read-only) already applied to system binaries. The install
  choices live in `<config>/setup.json` (schema `madalean-setup/1`: detected, recommended, plan, result, apply,
  applied, history ≤ 10) and are applied **once** at first start (`applied` flag; re-armed only when a later install
  uses a different plan, so a repair run never overrides what the user changed in the app).
- **Graphical installer**: `Madalean-installer.run` = `packaging/installer/header.sh` (payload SHA-256 + byte offset
  written by `scripts/build_installer.sh`) + an uncompressed tar of `SHA256SUMS` + `madalean-server.tar.gz`. The header
  verifies the whole payload, then `SHA256SUMS`, before unpacking anything; `--check`, `--extract DIR`, `--terminal`,
  `--yes`. With a graphical session and `python3`, a stdlib HTTP server on 127.0.0.1 (random port; never another
  interface) with a 256-bit one-time token in the URL (removed from the address bar by the page), required on every
  API call (`X-Install-Token`), Host header pinned to the loopback address (DNS rebinding), Origin checked on POST,
  strict CSP, no external resource. It streams `install.sh --plan FILE` (steps `==> n/9` → progress bar), offers
  « Réessayer » (install.sh resumes), « Ouvrir Madalean » (xdg-open of the local URL) and stops on « Fermer », or after
  30 min idle while no install runs. Fallbacks: no display/browser → the terminal assistant; no terminal either → the
  default install. Rejected: a Tk/GTK window (python3-tk is often missing, GTK needs bindings), Electron/Tauri for the
  installer (hundreds of MB), makeself itself (an extra tool to vendor; 60 lines of sh do the same, with our checks).
- **Site**: root `index.html` = French showcase, `en/home.html` = English; CSS-only demo (12 s loop, still frames
  under `prefers-reduced-motion`), SVG « how it works », 3 steps, FAQ, author band; `fr|en/about.html` with the
  contacts; footer with author, e-mail, GitHub, licence on every page; download page grouped **server** (`.run`
  recommended, sources/`install.sh`, server archive) / **clients** (APK with QR, AppImage, « un navigateur suffit »).
  **No version number anywhere**; links use `releases/latest/download/<stable name>` when the published release has
  that name, else the `releases/latest` page (v2.0.0 used versioned names: nothing on the live site breaks).
  Size +≈ 30 KiB (no new image: the home reuses the manual's screenshots).
- **Stable release asset names** from 2.0.1: `madalean-server.tar.gz`, `Madalean-installer.run`,
  `Madalean-x86_64.AppImage`, `Madalean-android.apk` (+ `Madalean-android-<abi>.apk`), collected by
  `scripts/stage_release.sh` (build scripts unchanged). The signed channel carries the version; readers never relied
  on names, except the server's GitHub-API fallback (`madalean-<v>.tar.gz`, now also `madalean-server.tar.gz`) and
  `sign_release.sh` (version now read from the archive when the name has none). `make_update_manifest.py`: `.run` →
  kind `installer`, an APK without ABI in its name → `universal`.
- **Contacts** (README's): RANIRIAMANJAKA Antsa, antsa.raniriamanjaka@univ-antananarivo.mg, github.com/raantss18,
  Apache-2.0, version — web About (licence sentence added; phone kept, the user had added it), Android (new About
  screen from the connect screens), desktop shell (About block on the connect screen), site footer + About, README.

## D46 — The conductor corrects Calcul and LaTeX errors; a proof found before « douteux » is kept aside (TODO B16 ter, 2026-11-22, S-AN)
- Request (conductor follow-ups): the conductor of D41 also corrects a Sage / Python cell that fails at run time and
  a LaTeX compilation that fails; a proof the search found while the statement check was still running must not be
  thrown away when the check says « douteux » (or « faux » if the user forces).
- **Calcul** (`research/conductorfix.fix_code`, inside `codegen.transcribe`): order deterministic fixer (S-AG) →
  conductor → the usual pinned Calcul model (D39). The conductor is a new decision `codefix` of `Conductor.ask`
  (Claude tier by utility, free models after, the same cap rules), with the Sage / Python cards and the catalogue's
  canonical constructions as a mandatory prefix. Its code is validated by the installed Sage's preparser before it
  is shown (invalid → counted as its failure, usual model instead), stays model code (approval by hash, D28 / D35,
  same sandboxed kernel, ≤ 3 per request), and a run OK ranks it in the recipes as for any version (origin
  `conductor`). « Corrigé par Claude Sonnet · 0,004 $ » under the cell and in its history. Rejected: the conductor
  BEFORE the deterministic fixer (cost and seconds for a missing `import numpy`); letting a run OK of Claude's code
  count for the pinned Calcul model (it would pin a paid model for every transcription; its success is measured in
  the conductor's own statistics instead); one approval for the request (D35's rule stays exact).
- **Article** (`conductorfix.fix_compile`, `texbuild.trial_compile`): only for a compilation that ran and failed on an
  error without a one-click fix, once per source hash; ONE local find → replace, checked by compiling the project with
  it in a separate sandboxed build (same engine and confinement, nothing kept), ≤ 3 proposals; offered as a
  `compile_fix` suggestion of the existing panel (accept / refuse) with the conductor and the cost. Rejected: applying
  a fix that compiles (« nothing an AI writes enters the source silently », ARTICLE §3); rewriting whole files (a
  diff the author cannot review); offering an unchecked change; a model for errors that already have a deterministic
  fix (packages, fetch, guard).
- **Budget outside a job**: one spending scope per user request (`calcul:…:<hash of the request>`,
  `article:<pid>:<source hash>`) with the request cap `conductor_cap_usd`; the cap question is a global dialog
  (`conductor.ask` event, `POST /api/conductor/asks/{id}`), 5 min then « no » because a run / compile request is
  waiting (10 min in a job). Closing the dialog answers « sans Claude ». Rejected: reusing the job question
  (`/jobs/{id}/conductor`): Calcul and the article editor have no job.
- **Proof kept aside** (`runner._keep_pending` / `_use_pending`): when the check stops the proof after a proof was
  found (or in the same batch), the proof goes to `dossier.pending_proof` with its statement and index — not
  « vérifiée », not in the library, the job still ends `statement_doubtful|false` exactly as before (D38). « Prouver
  quand même » (`force`) first re-checks it with a FRESH strict Lean (never the warm Lean of D37; axiom probe) and
  records it at once when accepted (library included); refused → the usual search. Any new statement drops it (by
  hand, by the model, by the conductor; a stale one is never used). Rejected: recording it as verified with a
  warning (the user decides on the statement first, D38); re-running the search after « Prouver quand même » (minutes
  for a proof already found); trusting the earlier acceptance without a new check (the workspace or the Lean
  version may have changed).
- Tests: fake brains / kernels / Lean (no paid call), the installed Sage's preparser and Sage itself for a corrected
  cell, the system XeLaTeX for the recompilation check (tests/test_conductor_fixes.py).

## D49 — « Premiers pas »: the in-app first-run assistant, on the host only, resumable, real settings only (user request, 2026-11-22, S-AQ)
- Request: at the first opening on the host, guide the whole starting configuration — tools (installed / missing,
  the system's SageMath or LaTeX vs Madalean's copy, recommended choice with its reason, install / repair with live
  progress), local model yes/no and which one with its download size, API keys one card per provider (where to get
  it, free tier, what it is good for, paste + « Tester », never autosaved, host only), Hugging Face for Goedel-Prover,
  Claude as conductor and its caps, modes (Local / Auto / En ligne; Apprendre / Recherche), automatic vs manual
  behaviours, pairing, a final checklist; each step linked to its manual page; skippable, resumable, « Plus tard »
  with a reminder on Home.
- Decision (docs/UI.md §15): a **full-screen route** `/premiers-pas/:step?` of ten steps (welcome, tools, local,
  keys, hf, claude, modes, auto, pair, done) built from S-AK's pieces — Réglages' `KeyForm` for keys (explicit
  save, then test; « Tester » again for a saved key), Réglages' `Devices` for pairing (one pairing flow), the
  existing `PATCH /api/settings` / `POST /api/deps/{c}/install` (+ `deps.progress`) / `GET /api/providers`. New
  files only (`screens/setup/`, `lib/setup/`), five one-line hooks (App, routes, logo menu, Home, Réglages).
- **When it opens**: on the host's Home while `wizard_done` is false and the server says `auto`. `auto` is false
  once finished or put off (« Plus tard » / « Terminer »). An update from 2.0.0 opens it too, once: the user chose
  this on 2026-11-22 (S-AQ had proposed the Home card only for existing installs). The demo shows it at first start (the e2e global setup marks it finished; its own spec reopens it). Deep links are
  never redirected. Paired devices never see it (no auto-open, no menu entry, no card; host-only API).
- **Progress on the server**: `<config>/first-run.json` (`madalean-first-run/1`: step, visited, models, completed,
  reminder) through `GET`/`PATCH /api/setup/wizard`; « Plus tard » = the existing `wizard_done` setting;
  « Terminer » = `completed` (+ `wizard_done`). The Home card stays until finished, « Ne plus afficher » hides it;
  the assistant stays in the logo menu and Réglages. Rejected: localStorage (per device: the host's other browser
  would start again), a new Settings field for the step (settings are user options; progress is not one).
- **Small endpoints added** (all host only, tested in `tests/test_setup_wizard.py`): `POST /api/setup/reuse` — the
  `sage_source` / `tex_engine` choice checked against the machine before it is saved (« system » needs a `sagemath`
  kernel outside the prefix and, when known, SageMath ≥ 10.0; TeX « system » needs XeLaTeX or LuaLaTeX; « tectonic »
  needs the prefix's tectonic), since PATCH /api/settings only checks the enum and a wrong choice silently leaves
  Calcul or the PDF export without an engine; `POST /api/setup/models` (+ `/cancel`) — the missing GGUF files of the
  chosen set downloaded exactly as install.sh does (`scripts/download_model.sh`, pinned revisions, SHA-256, resumable;
  the script now honours `MADALEAN_MODELS_DIR`), refused in Local mode and in the demo, progress as `setup.models`
  events; `GET /api/setup` gained `recommended` (the install engine's plan and reasons for this machine), `models`
  and `wizard`. Rejected: downloading models through the update manager (it only replaces installed models);
  a « remove SageMath » button (out of scope; the manual explains the manual removal).
- **Real option names only** (madalean/config.py): `sage_source`, `tex_engine`, `mode`, `language`, `hf_goedel`,
  `conductor`, `conductor_cap_usd`, `claude_reinforce`, `claude_cap_proof_usd`, `claude_cap_month_usd`,
  `experiments_auto`, `parallel_stages` (no switch elsewhere until now), `lean_warm`, `pause_after_translation`,
  `check_updates`, `updates_auto`; the « +0,50 $ » approval at the request cap is the conductor's runtime question
  (D41), explained, not a setting.
- The manual's « verify after integration » notes of S-AL are resolved: `sage_source` / `tex_engine` are shown and
  changed in « Premiers pas › Outils » (reachable from the logo menu and Réglages); the components with install /
  repair are in « Réglages › Système » and « Premiers pas › Outils »; no « remove SageMath » button; with
  `tex_engine = system` the export tries the system's XeLaTeX, LuaLaTeX, then tectonic last.

## D45 — « Expliquer » for Lean with a correction Lean accepted first; verified catalogue in the provers' prompts (TODO A8 + conductor follow-up, 2026-11-22, S-AM)
- Request: « Expliquer l'erreur » (with a proposed correction) and « Expliquer ligne par ligne » on a Lean statement
  or proof, in dossiers and notes, reusing the explain service; give the formalizer and the provers the verified Lean
  constructions of S-AG's catalogue relevant to the request and the dossier's workspace, compact, cache-friendly.
- **One service** (`research/explain.py`'s fast path, D35) with a Lean module (`research/leanexplain.py`) and one
  endpoint (`POST /api/lean/explain`, also `/api/code/explain` with `language: lean`). The place (dossier statement /
  proof, note block, free file) gives the workspace and the rules of a correction. Rejected: a separate Lean
  explanation pipeline stage (job slot, dossier busy: an explanation must not block the dossier).
- **A correction is shown only when Lean accepted it**: compiled with the warm Lean (D37) before display; a proof is
  pinned to the dossier's statement (`assemble_proof`) and judged strictly; one repair round with Lean's errors, then
  nothing is offered. Labelled « acceptée par Lean (vérification rapide) », never « vérifiée »; « Appliquer la
  correction » = the manual-edit endpoints (new version, fresh strict check), so the dossier's rules are unchanged.
  Rejected: offering an unchecked suggestion (the Sage choice of D35 — a Lean proof that does not compile is worth
  nothing to the user); a quick check marking the version « vérifiée » (only the fresh strict check may, D37);
  caching refused corrections (asking again may succeed).
- **Goal states from Lean only**: `trace_state` inserted after each complete tactic (never inside a calc chain, an
  alternative or a continued line) in a copy that is compiled once (warm path); Lean's information messages are the
  goals; an error on an inserted line drops all goals. Rejected: asking the model for goals (invention); the warm
  LSP's `$/lean/plainGoal` per position (a second protocol on the shared warm worker, more state to reset; the
  `trace_state` copy gives the same text through the existing runner, on both Lean versions, at the cost of one
  check: 2.2 s fresh / 0.04 s warm). Latency first: the model waits ≤ 4 s for them; header lines are glossed without
  a model.
- **Catalogue in the prompts** (`pipeline/leancat.py`, `codecat.lean_relevant` / `lean_prompt_block`): entries
  relevant to the recognized intent (`intent.py`) and to the Lean names of the statement, only those in the
  workspace's `verified` build (a failed or never-built entry is never given), in catalogue order, within a token
  budget; appended to the END of the first user message of every Goedel-loop / Mathlib-first / tournament /
  formalizer call (byte-identical across the rounds of a job: prefix caching unchanged), in the agent's task message
  (its system prompt stays the cached prefix), after the conductor's cache breakpoint (stable block hash unchanged).
  Measured (`scripts/dev/leancat_tokens.py`): +47 to +88 estimated tokens when relevant, 0 otherwise. Rejected: the
  whole catalogue (≈ 460 tokens on every call, mostly irrelevant); a system block in front of Goedel's verbatim prompt (moves the
  model's trained prompt, and changes the first bytes, i.e. every cached prefix).
- UI (`components/LeanExplain.svelte`): one « Expliquer » menu right below the code (statement tools, proof tools,
  the latest refused proof, the manual proof editor, each note block); S-AK rules (outside click / Escape, bottom
  sheet on phones, focus back on the button); FR + EN; e2e incl. axe light desktop and dark 390 px.

## D47 — Calcul kernel ready in advance; bounded dossier history; a new key lifts the provider's pause (TODO B15, B16 bis, D-list, 2026-11-22, S-AO)
- **Calcul prêt d'avance** (docs/CALCUL.md §11). Opening a Calcul document (`GET …/docs/{doc}`) or its project
  (`POST /api/calcul/{pid}/warm`, the project page) starts the document's own kernel in the background — the same
  session, sandbox, private home and preamble as a first run — then runs fixed first-use initialisations outside the
  history (integral / limit / latex, a 2D plot to PNG, GF(3⁴) and integer factorisations), each its own execution;
  any user run, probe or restart stops it after the current step. Measured (Sage 10.10): first cell 4.2 → 0.1 s,
  first integral 8.3 → 0.1 s, first plot 1.2 → 0.2 s, first GF(p^k) factorisation 0.17 → 0.11 s in a new project
  once the warm-up is done (≈ 14 s after opening; 4–5 s in a project whose caches exist).
- **Maxima once per Sage version**: the 8 s were Maxima compiling its `linearalgebra` share package into each
  project's private home (D36: one home per project). A warm-up that ran undisturbed in a fresh kernel copies the
  first-use caches it created (version-named Maxima / ECL binaries, Sage's lazy-import cache, matplotlib's font list;
  regular files, no symlinks, ≤ 64 MB) to `<experiments>/.home/.seed/`; the launcher copies what a home lacks from
  there at every kernel start. If the user ran first, a kernel that only runs the warm-up (home `warm-seed`) prepares
  the seed once, aside. The private-home rule of D36 is unchanged (each kernel still writes only its own home and
  the experiments directory, which every sandboxed kernel could already write in full: the seed opens no new path
  between projects; it is filled only from a warm-up's own output). Another new project: first integral 8.7 → 1.1 s
  even when run at once.
- Bounds: no kernel beyond the one the document would start anyway; ≤ 2 kernels started in advance and unused (the
  oldest stopped), none under 1.5 GB of available memory, idle stop unchanged; setting `calcul_warm` (host-only, on by
  default; off = no warm-up and no seed copy); health row « Calcul prêt d'avance ». Not for paired devices that may
  not run cells, not in the demo. Rejected: one shared Maxima cache bound into every home (a writable path shared by
  all kernels, D36); a throwaway home per project start (D36 measured it); warming every Calcul document of the
  project (memory); interrupting a warm-up step when the user runs (an interrupted Maxima compilation can leave a
  partial cache; the user waits at most one step instead).
- **Dossier history compaction** (`madalean/history.py`). A dossier over 300 events or 120 versions, at the end of
  each job (no job holds a version index then) and at load (migration of existing big dossiers, idempotent), keeps in
  full: every verified statement / proof, every user version and user event (messages, manual edits, « Retour à la
  version »), the current versions and their parents, the latest 10 model texts per kind and 6 unverified attempts,
  the latest 120 events; exact duplicates (same text, parent, verdict, author) fold into their latest occurrence (so
  « current » and « latest for this statement » are unchanged); older events become compact per-job records
  (`history`: counts per kind, models, error keys, times; > 40 jobs merged into one) and one « Historique compacté »
  thread event. Indices are remapped everywhere. Nothing is lost: every removed version and event is appended whole
  to `<dossiers>/.history/<id>.jsonl.gz` (append-only gzip members, fsync; follows the dossier to the trash). The
  library, the article and the proof meta read only the current proof / statement. Rejected: dropping old versions
  without an archive; an append-only event journal instead of the JSON file (every reader of the dossier format and
  the atomic-replace crash safety would change; the bounded file is small enough to rewrite); compacting inside
  `save` (a running job holds version indices).
- **Lighter writes**: saves queued behind a write in progress are coalesced (the first to get the lock serialises
  the dossier as it is, every earlier change included; the others return without writing). `await repo.save()`
  still returns once the change is on disk (atomic replace): no write-behind window, nothing to lose on a crash.
  Soak (`scripts/soak_server.py --reuse --minutes 20`, 6 dossiers re-run continuously, ≈ 1 000 jobs): largest
  dossier 662 KB and growing → 70–176 KB (sawtooth), all dossiers 3.8 → 0.9 MB, bytes written 2 182 → 908 MB, RSS
  slope 31.7 → 4.0 MB/h, 0 errors (docs/PERFORMANCE.md « Historique borné (S-AO) »).
- **A new key lifts the pause, every provider** (was Hugging Face only, after its key test): `POST /api/models/keys`
  clears that provider's model pauses and backoffs whatever their reason, consecutive-failure counters, « down » mark
  and last error (reliability and latency statistics kept: they describe the models), then a quick key test runs on
  the server (event `models.key_test`); the key form passes `test: false` and runs the same test itself to show its
  result. Rejected: clearing only `key_refused` pauses (a 429 / quota pause of the old account would still block the
  new key).

## D48 — Phone open time: nothing heavy before the first paint, socket bursts applied once per frame, unsent text kept per device (TODO B16, 2026-11-22, S-AP)
- Request (TODO B16): « temps d'ouverture des écrans sur téléphone, mises à jour regroupées, rien de lourd chargé
  tant qu'on ne l'ouvre pas » + keep the unsent « Demande » of Calcul and the other sending fields S-AK left
  unsaved (docs/UI.md §14.1 row 19).
- Measured first, then changed (`scripts/dev/phone_perf.mjs`: production build, demo server, phone emulation, 4× CPU,
  150 ms RTT / 1.6 Mbit/s; numbers in docs/PERFORMANCE.md « Interface sur téléphone (S-AP) »). Findings: every
  screen but Settings pulled KaTeX (≈ 270 kB minified) through the Markdown renderer before its first paint; the
  entry carried both language catalogues (≈ 260 kB of source); a screen's chunk started downloading only after
  `GET /state` answered; CodeMirror was fetched and built right after mounting, in the way of the first
  interactions; each WebSocket message was applied (and rendered) on its own, and every dossier row scanned every
  job on each job event. Idle traffic was already nil (one `pong` per 25 s).
- Decision — **load on use, not on start**: KaTeX (and its CSS) on the first formula shown (`lib/katex.svelte.ts`;
  until it is in the TeX source is shown, then reactive views render again; Calcul and the dossier screen start it
  early because they always show formulas); only the French catalogue in the entry, English its own chunk awaited
  before mounting on an English device (one request) or on a switch; the plan (tree / map / outline), the command
  palette and the first-run tour are their own chunks; CodeMirror built when the browser is idle or when its plain
  field is focused; the screen's chunk requested together with `GET /state`. **Idle prefetch** of the likely next
  screen (Home → dossier, dossier → Home, Sources → reader) and of the palette, skipped on Save-Data / 2G.
- Decision — **one render per burst**: socket messages are queued and applied together in the next animation frame
  (`FrameBatcher`, timer fallback 100 ms for hidden tabs), in arrival order through the same sequencer; streamed
  text is flushed inside that frame (no extra frame of delay). A derived job index (active / last job per dossier,
  running list) replaces the per-row scans. Rejected: dropping intermediate `job.updated` events of a batch (the
  sequencer needs every seq, and the reducer is cheap once rendering is batched); a service worker (assets are
  already hashed, immutable and pre-compressed; a SW adds an update path to maintain for little gain on a LAN /
  Tailscale link); server-side rendering (the screens depend on the live store).
- Decision — **drafts of unsent text per device** (`lib/ui/drafts.svelte.ts`, `keepDraft`, localStorage
  `madalean.draft.*`, the store already used by the new-problem and follow-up drafts): Calcul « Demande » (per
  cell; dropped when it becomes the cell's prompt), grounded Q&A, explain-back, hint ladder (« qu'avez-vous
  essayé ? », reflection), conductor instruction (dropped when the run starts), Lean correction (its field reopens),
  notebook assistant, new conjecture (statement, motivation). Sending empties the field, which removes the draft.
  Rejected: server-side drafts (unsent text is not project data, and would sync half-typed text to other devices).

## D51 — GPU sharing with Ollama: Madalean borrows the card only from an idle Ollama; Ollama stays its own engine (user request, 2026-11-22, S-AS)
- Request: « Trouve un moyen très efficace pour gérer la carte graphique avec Ollama ». Ollama (user service, 0.18.2,
  `OLLAMA_KEEP_ALIVE=24h`) serves Sampana's guest (socat bridge), mi-saina, L Katta; Madalean runs llama.cpp. On the
  RTX 4060 (8 GB) one 8B model of each does not fit together (Goedel Q4_K_M at ctx 24576: 6.6 GB; qwen3.5:9b in
  Ollama: 6.1 GB).
- Measured (`scripts/bench_gpu_share.py`, raw data `bench/gpu_share_*.json`, docs/PERFORMANCE.md « Partage de la
  carte graphique »): unloading Ollama's 6 GB model (`keep_alive: 0`) frees the VRAM in 0.32 s; Goedel then loads in
  1.1 s (CUDA build, warm page cache), first token 0.05 s; Ollama reloads its model on its next request in 2.7–2.9 s.
  A `keep_alive: 0` sent while Ollama is generating returns at once but Ollama finishes the generation (600 tokens
  here) and unloads 0.5 s after — it never cuts a generation, so a blind lend would wait an unknown time holding the
  GPU slot. While generating: Ollama's runner process uses ~100 % of a core, GPU 94 %, one connection on :11434;
  idle with the model loaded: 0 %, 0 %, none; `/api/ps` is identical in both states.
- Decision — **(a) on-demand lending, now aware of Ollama's activity** (extends S-N): before loading a GGUF that does
  not fit, Madalean looks at Ollama (`runtime/ollama_share.py`: runner CPU over 0.5 s, connections to :11434 not
  opened by Madalean itself, GPU utilisation); busy = runner ≥ 25 % CPU, or a foreign connection while the GPU
  computes (≥ 30 %). Busy → wait up to `gpu_share_busy_wait_s` (30), polling each second; still busy →
  `gpu_share_busy_fallback`: `cpu` (default: load with the free memory, partly on the processor) or `online`
  (ProviderError « unavailable »: the engine's chain moves on to the next model, no penalty recorded). Idle → unload
  through `fitantanana gpu lend` when present, else the built-in `keep_alive: 0` (unchanged). The GPU is given back
  after `local_idle_unload_minutes` (unchanged). Each step is a plain-words note in the local model status.
- Setting « Partage de la carte graphique avec Ollama » (`gpu_share_ollama`, on by default; it only acts when a local
  Ollama holds the GPU), host-only with its two companions; shown in Réglages › Modèles › Modèles locaux with
  `local_idle_unload_minutes`. Status panel (☁): « Partage avec Ollama » line (what Ollama keeps on the card, busy or
  not, last loan) from `GET /api/usage` → `resources.gpu_share` (looked at only while the panel is open). Health: the
  `gpu_share` row says whether sharing is on / off / Ollama absent; new `llama_variant` row warns when the installed
  llama.cpp is the CPU build although the GPU works (repair `dep_llama.cpp` reinstalls with `variant auto`).
- Rejected — **(b) Ollama as Madalean's local engine** (one VRAM manager): no GBNF grammar (only JSON `format`), KV
  cache type and flash attention are server-wide environment variables (Madalean needs q8_0 KV + FA per model to fit
  24k context in 8 GB), no `-cram` bound, Go templates instead of the GGUF's Jinja template (Goedel/Qwen3 prompts
  would need hand-written Modelfiles), importing a GGUF copies it into Ollama's blob store (+5 GB per model, or a
  hard link through fitantanana) and Ollama's own llama.cpp version is not pinned with Madalean's (D2: reproducible
  bench). Speed decides nothing: the same GGUF (phi4-mini's blob, read in place) answers in both with a first token
  in 0.05–0.15 s warm (same ggml CUDA kernels); Ollama would add a dependency on a daemon Madalean does not control. Rejected — killing or stopping Ollama
  (other apps depend on it), a permanent VRAM split (neither 8B model fits in half of 8 GB).
- **Proposed, not applied** (Ollama's configuration belongs to the user): lower `OLLAMA_KEEP_ALIVE` from 24h to 15m
  with a user drop-in `~/.config/systemd/user/ollama.service.d/gpu-share.conf` (`[Service]`
  `Environment=OLLAMA_KEEP_ALIVE=15m`), then `systemctl --user daemon-reload && systemctl --user restart ollama` at a
  quiet moment. Effect: the card is free most of the time without any lending; Sampana's guest, mi-saina and L Katta
  (none of them send their own `keep_alive`) pay one reload (≈ 3 s warm, more right after a reboot) on the first
  request after 15 min idle. The socat bridge needs no restart (one TCP connection per guest connection). Undo:
  remove the file, daemon-reload, restart.
- Found while measuring: the live install runs llama.cpp **b12608-cpu** (the installer picked CPU at 18:10 while the
  NVIDIA driver/module mismatch hid the GPU; the CUDA build was replaced). After the reboot the GPU works: Goedel
  32 tokens take 3.5 s on the CPU build vs 0.72 s with CUDA, first token 0.35 s vs 0.05 s. The new health row offers
  the repair (the CUDA tarball b12608 is still in the download cache).

## D50 — « Madalean Server »: the host's own desktop app (host mode of the Tauri shell), its icon with a server badge (user request, 2026-11-22, S-AR)
- **Request** (French, summarised): « the app icons did not change and I have three Madalean in my apps; isn't there a
  Madalean Server, not in the browser but as a desktop app? Design it, with a small difference on its icon from the
  AppImages and APK. » Cause of the icon: install.sh ≤ 2.0.1 wrote `madalean.desktop` with `Exec=xdg-open
  http://127.0.0.1:11500/` and `Icon=applications-science` (a generic theme icon); the duplicates were AppImageLauncher
  copies (removed by the integrator).
- **Same binary, host mode** (`--host`, or the program called `madalean-server`): the existing Tauri shell already
  opened the trusted local listener directly; host mode adds the control panel (`ui/host.html`), a « Serveur » menu bar,
  a tray icon, a poller (`/api/hello` + `systemctl --user show`, 2 s), own GTK program name / WM class
  (`madalean-server`), own Tauri identifier (`mg.madalean.server`: own single-instance name and data dir, so the client
  AppImage may run beside it), server window icon, no AppImage updater. Rejected: a second Cargo `[[bin]]` (tauri's
  bundler would put both binaries into the AppImage, +7 MB), a new stack (Python + GTK bindings / Qt: not in the
  prefix's env, a second UI toolkit), Electron (≈ 150 MB), a browser `--app` window only (no service control, no own
  icon in the task bar on every desktop — kept as the fallback).
- **Service control** through `systemctl --user` on `<unit>.service` only (start / stop / restart / show; journal =
  `journalctl --user -u`), never sudo; the unit name is validated; actions run off the UI thread with a 40 s timeout;
  the failing command's stderr is shown. Buttons are enabled only when they make sense; a server started by hand
  outside the unit is shown but not stopped. The window follows the server: web UI while it answers, panel otherwise,
  back to the web UI by itself when it returns unless the user pressed « Arrêter ». « Service non installé » gives the
  exact `bash '<prefix>/current/install.sh'` fix.
- **Tray icon only when an AppIndicator library is installed** (`libayatana-appindicator3.so.1` /
  `libappindicator3.so.1` in the usual lib dirs): libappindicator-sys loads it with dlopen and aborts the program
  otherwise. KDE shows it natively; GNOME needs the AppIndicator extension; the menu bar is always there. Closing the
  window quits the app (the server is a service and keeps running) — no hidden background process.
- **Shipping without cargo on the user's machine**: `scripts/build_host_app.sh` (release machine) →
  `dist/host-app/madalean-server` (+ .sha256, git-ignored, like the AppImage) → `build_installer.sh` appends it to the
  `git archive` tar as `madalean/dist/host-app/` (owner 0, commit date, `gzip -n`: byte-identical rebuilds; +2.7 MB
  compressed, 6.9 MB on disk) → `install.sh` copies `dist/host-app` and `shells/branding` into the version →
  `scripts/install_host_app.sh`. Not committed: a 7 MB binary per release in git history (madalean-net is committed
  because its build is pinned and reproducible from Go sources; a Tauri build is not bit-reproducible across hosts).
  The self-update extracts the same archive, and the entry starts `<prefix>/current/dist/host-app/madalean-server`, so
  the app follows the server version; after the switch `selfupdate.py` runs the NEW version's `install_host_app.sh
  --refresh` (icons, launcher choice; only for an entry of that prefix or the recorded 2.0.1 entry; never fails the
  update).
- **Fallbacks**, decided at install time: native when `ldd` resolves every library of the binary (webkit2gtk-4.1,
  GTK 3, libsoup3); else a Chromium-family browser in `--app=` mode (own window, `--class=madalean-server`); else
  `xdg-open`. The installer summary says which and why (`LAUNCHER=` line; `install.sh --dry-run` prints
  `DRY-RUN hostapp=`). Rejected: bundling WebKitGTK (that is the AppImage: 80+ MB, and the host already has it in the
  common case); Firefox `--kiosk` (full screen, no window controls).
- **One entry on the host**: `madalean-server.desktop` « Madalean Server » (`Icon=madalean-server`,
  `StartupWMClass=madalean-server`, `X-Madalean-Prefix/Port/Unit/Launcher`), icons in the user hicolor theme (svg +
  16…512 px), caches refreshed (`update-desktop-database`, `gtk-update-icon-cache -t -f`, `kbuildsycoca6/5`) so the
  menu shows the icon at once. The old xdg-open entry is replaced; the client AppImage entry (`madalean.desktop`) is
  never installed on the host by install.sh any more (2.0.1 did when a built AppImage sat in the source tree) — a host
  that wants it runs `scripts/install_desktop_entry.sh`. Uninstall removes the recorded files and refreshes the
  caches. The graphical installer's « Ouvrir Madalean » runs the entry's Exec.
- **Icon** (docs/BRAND.md « Client and server icons »): the client icon unchanged (AppImage, APK, PWA); the server
  icon = the same navy square, ∃ and swoosh scaled × 0.84 towards the top-left, plus a white disc with a navy ring in the
  bottom-right corner holding two navy rack units (orange LEDs from 48 px; ≤ 32 px variant: bigger badge, thicker
  units, no LEDs). A white dot at 16 px, a readable server from 32 px, on light and dark panels. Rejected: a recoloured
  swoosh or ∃ (too subtle under 32 px), an orange badge (merges with the swoosh), a letter « S » (language-bound,
  illegible at 16 px). All generated by `build_brand.py`, which now also writes every Tauri PNG as RGBA (the 32×32
  palette PNG made `cargo build` fail: « icon … is not RGBA »).
- **Bridge**: `madaleanShell.kind = "host"` without `changeServer` (no « Changer de serveur » in the web UI of the
  host app); Ctrl+Shift+K opens the panel. No web UI change was needed.
- **Verified**: cargo test (27, +10), `shells/desktop/tests/host_e2e.sh` 12/12 in a private kwin session with a demo
  server and a fake systemctl, a read-only run against the live host (real `systemctl --user show`: « En marche 2.0.1 »,
  web UI, panel + real journal; screenshots), `tests/test_host_app_install.py` (fake PATH, temporary HOME). Not
  verified: the menu, task-bar icon and tray in the user's real KDE session; Start/Stop on the real service (not
  touched on purpose); GNOME; another distribution's webkit2gtk.

## D53 — « Mesurer »: a benchmark harness that runs the real pipeline and counts only a fresh strict Lean verdict (strategy 2.1 item 2, 2026-11-22, S-AU)
- Request: miniF2F and PutnamBench inside Madalean; score, time and cost per verified proof, per model and per
  strategy; published on the site, redone at each version; no paid call unless a budget is given.
- Decision (docs/BENCH.md): `madalean bench sets | fetch | check | run | report` (`madalean/bench/`, one hook in
  `cli.py`). A run builds a **private ServerContext** in its run directory and submits one `proof` job per problem
  to the application's own orchestrator (formal statement given, « Prouver quand même »: no statement check), so
  Mathlib-first, the tournament, the conductor hook and the slots are the shipped code, not a copy. The proof the
  pipeline records is judged again by the runner: statement pinned (preamble + theorem signature as given), fresh
  strict Lean (`#print axioms`, no `sorry`, standard axioms). One JSONL row per problem (verified, attempts, wall
  time, Lean time, tokens, USD, who found it), a summary JSON, resume by re-running the command, deterministic order
  and seeded samples.
- **Cost**: the engine reads the user's keys through a read-only filter; paid providers (catalogue `paid`) have no
  key unless `--paid-budget USD`, which also becomes the month cap of the run's private ledger (the engine refuses
  before sending) and is re-checked by the runner before each problem; a cost without a budget stops the run.
- **Sets**: miniF2F (`yangky11/miniF2F-lean4`, MIT) and PutnamBench (`trishullab/PutnamBench`, Lean 4 part
  Apache-2.0) are fetched at a pinned commit into `~/.cache/madalean-bench/`, only problem files + licence kept,
  content SHA-256 pinned in the source and checked at each load; a built-in smoke set of 20 own statements.
  Statements a workspace's Lean does not accept are found first (batches, then alone) and reported apart.
- **Published**: `bench/results/*.json` (summaries only: counts, times, costs, ids) → site page « Mesures »
  (`site/madasite/measures.py`, FR/EN, footer link) and a manual page `measures` (so the application's help has it).
- Rejected: a second, simplified proving loop for the benchmark (it would measure something the user never runs);
  trusting the pipeline's own « proved » (the point is an independent verdict); vendoring the sets (a moving
  upstream is another benchmark; PutnamBench asks not to publish proofs — they stay in the run directory);
  Goedel-Prover's `dataset/minif2f.jsonl` as the source (repository without a licence file); pinning the archive
  hash (GitHub archives are not byte-stable: the content hash of the kept files is pinned instead); reusing the
  user's configuration directory (a benchmark must not write measured rankings, library entries or spend rows into
  the user's Madalean); letting earlier proofs of a run feed later problems (library offers nothing); embeddings
  through Ollama during a run (Ollama stays its own engine: lexical Mathlib search only); a results panel in
  Réglages (a web UI change while three other sessions edit the UI: the manual page is the in-app view for now).
- Measured (2026-11-22, lean-prover49, no paid call): statements compiling — miniF2F valid 240/244 and test
  241/244 on Lean 4.9, valid 244/244 on Lean 4.36; PutnamBench 636/672 on Lean 4.36 and 649/672 on Lean 4.9. Smoke set: Mathlib-first
  alone 15/20 (median 4.5 s), with the tournament of free models 18/20 (median 10.9 s, 0 $). miniF2F valid, 50
  problems (seed 1): Mathlib-first alone 4/50; with the tournament of free models
  19/50 (median 68.5 s per verified proof, 120 s limit, 0 $; 4 by Mathlib alone, 6 by Mathlib-first with a short
  proof written by a model, 9 by the model search — one model family, nemotron-3-ultra). PutnamBench, 30 problems
  (seed 1), Mathlib-first alone: 0/28 (2 statements not compiling). Samples, short limits: estimates, not scores.
- Not done: `certificate` strategy (waits for S-AT), `goedel-local` and paid runs (implemented, not run here),
  PutnamBench with models, the miniF2F test split, a results panel in the web UI.

## D54 — « Actualités »: a permanent, local, polite mathematical watch (user request, 2026-11-22, S-AV)
- Request: « une source d'information en permanence sur les actualités et les nouveaux problèmes de mathématiques »
  (TODO « Stratégie 2.1 », item 3). Detail: docs/NEWS.md.
- Decision — **a registry of public, keyless, machine-readable sources**, each with its endpoint, allowed hosts,
  parser, licence, terms note, minimum interval and retention; 13 kept after a real request to each on 2026-11-22
  (arXiv API for `math.*` + `cs.LO` and for AI-for-maths, the Erdős problems table, MathOverflow `open-problems`
  through the Stack Exchange API, Polymath, Lean releases and Mathlib additions through the GitHub REST API, the Lean
  community blog, Xena, Tao, Quanta, AMS news, Images des mathématiques) plus the user's own RSS / Atom feeds.
  **robots.txt of every host was read; a path closed to all robots is not used**: so no OEIS (`/search` is
  disallowed) and no github.com `*.atom` feed (the REST API instead). The arXiv API stays: its host's robots.txt
  closes it to crawlers, but it is the documented programmatic access, used under its own terms, as the Sources
  screen already does — stated in docs/NEWS.md §2 so the user can decide otherwise.
  Left out because nothing acceptable exists: Open Problem Garden (its feed lists taxonomy pages), AIM problem lists
  (no feed, broken certificate), lean-lang.org blog, EMS / IMU / SMF / Abel (no feed), Clay (empty feed), INSMI
  (stale since 2022). Rejected: scraping HTML pages (fragile, against the spirit of the sites' terms); the arXiv RSS
  feed as the main path (empty at weekends — the API is the same data every day); an API key for Stack Exchange
  (one request per refresh is far below the keyless quota).
- Decision — **its own package and plugin** (`madalean/news/`, `server/plugins/news.py`), settings in
  `<config>/news/settings.json` rather than in `config.Settings` (no change to the shared settings object while other
  sessions work on it; the feature stays removable), its own periodic task on the update-checker pattern (tick every
  10 min, each source due on its own interval, backoff, conditional requests). Network through the research layer's
  transport (`research/fetch.py`: public addresses only, no cookies) rather than `brain.net.Http`: the SSRF rules a
  user-supplied feed URL needs already live there. Never in Local mode.
- Decision — **a bounded SQLite store with FTS5** (as the notes), deduplicated on a source-independent key, 30 days /
  5 000 items by default, saved items kept. Rejected: JSON files (no search, rewrites of the whole file); keeping
  only the followed fields (changing the fields would show nothing until the next refresh).
- Decision — **tagging by rules** (arXiv categories, MSC, MathOverflow tags, bilingual keywords) and **relevance to
  the projects by shared rare words, locally**. Rejected for now: embeddings or a model per item (cost, and project
  texts would leave the machine in the online modes).
- Decision — **web text is data**: stored as inert plain text, rendered by the safe Markdown renderer, flagged and
  never sent to a model when it addresses one, wrapped with `wrap_untrusted` otherwise; summaries are optional, off
  by default, free online models only on the latency-first path (D35 / D38), cached, always shown above the original,
  and only for sources whose licence allows it (arXiv metadata, MathOverflow, Mathlib commit messages, the user's own
  feeds) — a © source keeps title, excerpt and link.
  An item enters a project only through an explicit button; a dossier made from it is not started.
- Decision — **quiet**: a number on the Home card and in the logo menu (unread items of the followed fields), no
  toast, no system notification; the number can be turned off.
- Verified: `tests/test_news.py` (parsers on the recordings, hygiene, tagging, dedupe / retention, refresh with
  conditional requests / backoff / host allow-list, zero requests in Local mode, injection neutralised, API, demo),
  `web/e2e/news.spec.ts` (screen, filters, actions, card, settings, English, 360 / 820 / 1440, light / dark, axe),
  one real fetch of every source (`scripts/dev/news_check.py`). Not verified: a real provider writing summaries; a
  live `304`; the user's own server (not touched).

## D55 — « Moteur de conjectures »: Explore → Recognise → State → Attack → Journal, on the existing notebook, workshop and pipeline (TODO Stratégie 2.1 item 4, 2026-11-23, S-AW)
- Request: a guided loop that helps find what to prove — data from Sage, look-up (OEIS / LMFDB) and local pattern
  finders, a precise conjecture with a Lean statement and an honest strength label, an automatic counter-example
  hunt, then a proof attempt or an open conjecture; everything tried recorded.
- Decision (docs/CONJECTURES.md): a new module beside the conjecture workshop, not a second system. An exploration
  is a JSON file per project; its experiment is a **cell of the project's Calcul notebook « explorations »** (same
  kernel, sandbox, limits, warm start, file); a kept candidate is an ordinary conjecture created through the
  unchanged `Workshop.create` (S-AV and others keep the same creation API); a proof attempt is the normal pipeline;
  a refutation reuses `conjectures.negation_file`. Rejected: a separate kernel pool or sandbox for explorations (a
  second execution boundary to audit); a new kind of dossier (the conjecture workshop already has the evidence log,
  the statuses and the promotion rule).
- **Recognised without a model** (`cjcatalog.py`, the D39 idea for sequences): named arithmetic functions, « somme
  des n premiers … », formulas in n (strict parser), given terms, graph families. One expression tree gives the
  Sage / Python code, the exact value in-process, the LaTeX and the Lean term per Mathlib flavour. Unknown words →
  not recognised → a model writes the experiment. Rejected: a model to classify the request (non-deterministic);
  `eval` of the user's formula (the tree is evaluated with exact rationals instead).
- **Approval rule unchanged**: the engine never executes; `Workbench.run_cell` applies `may_run` (model code only
  once this exact code is approved on this host, or `experiments_auto`; an edited model cell stays model code).
  Catalogue code is Madalean's deterministic program and is stored as an ordinary cell, like the user's code —
  the user asked for this computation and no free text reaches it. The engine's own programs (driver, Sage guesser)
  are fixed, take numbers only, and run after the same check (as D42's probes). Rejected: asking approval for
  catalogue code too (a prompt on every click for code no model wrote teaches the user to approve without reading).
- **Finders** (`cjpatterns.py`): pure Python, exact rationals, in the server process (bounded: ≤ 240 terms,
  ≤ 6000-bit entries for the linear algebra, run in a thread). Every fit is validated on held-out terms with ≥ 3
  surplus equations; failures are journalled with the failing term. Polynomial, rational, Berlekamp–Massey +
  generating function, polynomial-coefficient recurrences, algebraic generating functions, multiplicativity,
  periodicity / congruences, primes / squares / monotony, growth (heuristic, labelled, no Lean), relations between
  columns. Rejected: running the finders in the kernel (they would need the experiment's approval and a Sage);
  `ore_algebra` as a dependency (not installed with Sage here; reported when present); floating-point fits presented
  as statements.
- **OEIS** (`oeis.py`): the official JSON search through the research layer's `Fetcher` (the layer's one network
  client: https, allow-list, no cookie, contact-less client name), one request per look-up, ≥ 5 s apart, disk cache;
  **nothing in Local mode or for a « local only » project**; a match needs every computed term to agree. The brief
  named `brain/net.py`: that client is the model engine's (provider keys, SSE); the research layer's rule
  (ARCHITECTURE §15) is `fetch.py`, which enforces the same Local-mode ban plus SSRF checks and replay fixtures, so
  the engine uses it (`oeis.org` added to its allow-list). One real query was made from this machine (Catalan
  terms → A000108) and recorded, trimmed, as the fixture of the demo and the tests.
- **LMFDB left out, said in the UI and the journal**: its API answers (checked) but is declared beta and is keyed
  by object fields, not by a list of terms; no look-up fits the Recognise step until the catalogue knows elliptic
  curves, number fields and modular forms.
- **State**: words + LaTeX in French and English, a deterministic Lean statement when every sequence has a Lean
  term (compiled, all candidates in one file; refused ones are shown as refused), else the pipeline's formalizer on
  demand. Label = what was tested (« vérifié jusqu'à n = … (… cas), pas démontré »), « heuristique » for fits,
  « coïncide sur k termes » for OEIS; never « vrai ». Duplicates by normalised key, Lean statement or words.
- **Attack**: larger contiguous range + structured and random indices (seeded), exact re-check; a violation counts
  only after a recomputation in a fresh kernel and, with a Lean statement, Lean closing the negation at the witness
  (else « non confirmé »); a refuted candidate is kept as a conjecture with its counter-example. Survivors may go
  to « Tenter la preuve » (normal pipeline) or stay open.
- **UI**: Conjectures › « Explorer » (`/explorer`, its own lazy chunk — D48), steps as cards with live state, the
  approval prompt of Calcul, table + small SVG plot, candidates with evidence and actions, journal with export to a
  note / the article; strings in `web/src/lib/conjectures/strings.ts` (FR / EN); D43 rules.
- Verified: `tests/test_conjecture_engine.py` (20 tests: finders, catalogue, OEIS fixture + zero requests in Local
  mode, loop with a fake kernel, approval, planted false conjecture, real Lean on lean-prover49, real Sage and the
  real sandboxed kernel), vitest, svelte-check, e2e + axe. Not verified: a model-written experiment with a real
  provider (the path is tested with a scripted model); graph families in the browser (demo has no kernel).
## D52 — Certificates: Sage computes, Lean only checks (TODO « Stratégie 2.1 » item 1, 2026-11-23, S-AT)
- Request: « le calcul produit un témoin, Lean ne fait que le vérifier » — factorisations, primality, Gröbner /
  polynomial identities, certified intervals, linear programming and sums of squares, exhaustive searches.
- Decision (docs/CERTIFICATES.md): a registry of certificate kinds (`madalean/certs`, `engine.KINDS`), each = a
  recognizer of the statement's shape (`problem.py` on a small reader of Lean arithmetic, `expr.py`), a producer in
  Sage (`sage_producer.py`), a Lean checker template (`render.py`, one text for both workspaces, with `first | …`
  alternatives where Mathlib's names or defaults differ), size limits and tests. Twelve kinds: prime, composite,
  arith, powmod, identity, ideal, linear, sos, exists, counterexample, numeric, finite. Used (a) as an early proof
  strategy beside Mathlib-first (D38 racer, no model), (b) as the prover agent's tool `sage_witness`, (c) in Calcul
  (« Certifier avec Lean » → dossier), and through `POST /api/certificates/…`.
- **Trust**: only Lean. The witness is read strictly (integers, rationals, polynomials) and never checked in Python
  for its mathematics: a wrong witness must be refused by Lean and reported (« Certificat refusé par Lean »), which
  the tests do with wrong witnesses of the right shape. Every accepted proof passed the fresh strict check.
- **No `native_decide`** (it would put Lean's compiler in the trusted base, and D28 refuses it before compilation).
  Consequence for primality: modular powers are evaluated by the kernel on a generated square-and-multiply function
  proved equal to `a ^ e % p` (2²⁵⁵ − 19: about 4.5 s of checking on Lean 4.9); for finite claims: `decide`, up to 4000 cases.
- **Sandbox**: the producer is one fixed program; requests are data (trees and integer lists), base64-wrapped so
  that nothing is preparsed or evaluated; it runs in Calcul's sandboxed kernel. Since no model or user code is
  involved, the pipeline may run it for any job (like a Lean check); the explicit API calls follow Calcul's rule
  (host, or `experiments_remote`).
- False claims found by the computation are reported, never « proved false » by this module and never when the
  statement has hypotheses; the statement check keeps the decision.
- Rejected: `native_decide` flagged as « less trusted » (two levels of « vérifiée » would blur the one promise);
  letting the model write the Sage code for a witness (needs approval each time and can compute the wrong thing);
  `polyrith` (needs the network and a remote Sage); checking the witness in Python before Lean (a second,
  unverified judge); a per-bit chain of `have` for modular powers (quadratic elaboration: 127 bits did not pass in
  200 s); a SAT / DRAT route (no real SAT solver in this Sage, and no DRAT checker in Lean without `native_decide`:
  future work); integer linear arithmetic by certificates (`omega` already decides it without a witness).
- Measured (docs/PERFORMANCE.md « Certificats (S-AT) »): the 64-statement corpus (60 true statements, 60/60 verified on each; 4 false ones reported) on lean-prover49 (4.9) and
  lean-current (4.36), every kind on both.


## D58 — MCP both ways: Madalean as a read-mostly MCP server for the host's clients, external MCP servers as untrusted tools of the prover (user request « les meilleures technologies d'IA, comme le RAG, MCP », 2026-11-23, S-AZ)
- Request: use the Model Context Protocol so that (1) other assistants of the host (Claude Code, Claude Desktop,
  agents the user launches) can use Madalean's tools, and (2) Madalean's provers can use external MCP tools —
  safely. TODO « Stratégie 2.1 » item 5 (MCP part). Reference: docs/MCP.md; threat model in docs/SECURITY.md « MCP ».
- **Protocol: Madalean's own subset, no SDK.** JSON-RPC 2.0, MCP 2025-06-18 (2025-03-26 and 2024-11-05 accepted):
  `initialize`, `notifications/initialized`, `ping`, `tools/list`, `tools/call`; nothing else (no resources,
  prompts, sampling, roots, elicitation — servers asking for them get « method not found »); batches refused.
  Rejected: vendoring the official Python SDK — it brings pydantic (compiled), starlette, uvicorn, httpx, anyio,
  sse-starlette, pydantic-settings and jsonschema, a second web stack beside aiohttp that is not in the signed conda
  lock (and could not be added without a release of the lock); the subset is a few hundred lines with no dependency,
  and its conformance is tested with a raw harness that does not share code with Madalean's client.
- **Server: one place for the tools, two transports.** The tools need the server's Lean runner, index, library and
  dossiers, and the server holds the config lock: `madalean mcp serve` (stdio, started by the client) is a thin
  bridge that answers `initialize`/`ping` and relays `tools/*` to `POST /api/mcp/rpc` on the local listener; the
  streamable HTTP transport is `POST /api/mcp/http` on the same listener. Both host-only, both behind the existing
  local-listener checks. Switches (host-only settings, default off): `mcp_server`, `mcp_server_http` (its own switch:
  an address is easier to reach than a command), `mcp_server_sage`. Rejected: an in-process server for stdio (a second
  context would fight for the lock and duplicate the warm Lean, the index and the caches); exposing it to paired
  devices or the LAN (not requested; revisit explicitly); SSE streams and sessions (calls are short and bounded).
- **Tools** (registry `mcp/tools.py`, `register()` for new ones): `search_mathlib`, `check_lean` (statement pinned,
  fresh strict verdict, D28 refusal first, never the warm Lean, writes nothing), `certify` (D52), `explain_lean`
  (D45), `library_search`, `dossier_status`, `literature_search` (listed only when S-AX's package provides
  `madalean.literature.mcp_search(ctx, query, k)`), `sage_compute` (only Madalean's verified catalogue code, D39, from
  a request in words; never the client's code; its own switch). Strict input schemas (unknown keys refused, no
  coercion), JSON outputs (text + `structuredContent`), rate limits, every call in `logs/mcp-activity.jsonl`.
- **Client: everything off, the user allows each tool.** `mcp-servers.json` (0600, host-only API). A new server is
  disabled with an empty allow-list; « Tester » lists its tools; the user enables it and ticks tools. Refused before
  sending: disabled server, tool not allowed, tool marked unsafe (its description addresses a model), arguments that
  fail the sanitised schema. Output is untrusted data (`wrap_untrusted`, `UNTRUSTED_RULE`, markers removed, flagged
  when it addresses a model, capped). No keys reach a server (allow-listed environment, private directory and
  TMPDIR, no cookies / Authorization). Time and size limits; idle stdio servers stopped. The prover agent receives
  the allowed tools as `mcp__<server>__<tool>` (`prove_with_agent(extra_tools=…)`, one hook in `pipeline/runner.py`);
  it can never replace `lean_check` / `submit`, and the server re-checks every proof. The conductor makes no tool
  calls (structured decisions only); its plan and proof-fix prompts name the allowed tools so its plans can rely on
  them. Rejected: sandboxing stdio servers by default (a Lean language-server MCP must read the user's projects;
  accepted risk R-12, the program is the user's choice, added on the host); letting models call any tool of an
  enabled server (allow-list per tool instead); passing user-defined environment variables (a way to leak keys).
- **Lean MCP servers**: `lean-lsp-mcp` can be installed by the user without sudo (`uvx lean-lsp-mcp`); the manual
  page and docs/MCP.md say how to add it. Nothing is installed by Madalean.
- UI: Réglages › Outils (MCP) (lazy-loaded section, FR + EN, D43 autosave, axe clean in both themes): the switch,
  the exact command / JSON to copy for this installation, the HTTP and Sage switches, the tool list; external servers
  (add by command or address, test, enable, tick tools, remove); the call log.
## D56 — « Littérature d'abord »: published results and attachments as cited lemmas, never as proofs (TODO « Stratégie 2.1 » item 5, 2026-11-23, S-AX)
- Request: for each statement, look first in the reviewed literature for related results, transcribe them into Lean
  if Mathlib lacks them, link and use them as lemmas, to help design and validate the statement; beware of endless
  searches, hallucinations, breaking what is robust; clear bibliographies. Extension (same day): attach an image, a
  PDF, LaTeX or a URL anywhere, read once into a project memory; understand the target first, then the known results.
- Decision (docs/LITERATURE.md): a package `madalean/literature/` with a plain async API (`search(statement, ctx,
  budget) -> LiteratureResult`, typed items, `node()` for the lemma graph of S-AY, callable by the MCP exposure of
  S-AZ), a pipeline stage `literature` beside Mathlib-first (≈ 10 lines in `runner.py`), a plugin, a lazy panel.
  Sources: zbMATH Open (reviews, MSC), OpenAlex, arXiv, Crossref and the DOI registry (confirmation), the user's
  Sources, the Mathlib index. Rejected: Semantic Scholar (rate-limited without a key; adds no reviewed venue);
  downloading open-access PDFs during the search (time, licences; « Ajouter aux Sources » imports them explicitly);
  web search engines (no record to verify).
- **Anti-hallucination, hard rules**: references only from retrieved records with a resolving identifier (DOI
  confirmed by Crossref, else the DOI registry — the first recording showed that DataCite DOIs such as arXiv's and
  Zenodo's are not in Crossref, so a Crossref 404 alone is not « invented »); quotes string-matched against the
  retrieved, deterministically cleaned text; models only propose keywords (filtered to words) or pick numbered
  passages; peer-reviewed / preprint from Crossref / zbMATH types; withdrawn works dropped; « rien de fiable trouvé »
  said as such. Rejected: letting a model summarise the result (a paraphrase is not a citation); fuzzy matching of
  quotes (an altered formula must fail).
- **Conditional proofs**: the « admitted lemma » form of proof plans (S-L): cited lemmas stated with `sorry` before the
  theorem; Lean checks the implication, the strict verdict refuses it, it is stored in `extra.conditional_proof`
  (`source: literature`) and shown « preuve conditionnelle : repose sur [réf.] » in the proof step, the header chip,
  the library catalogue and the exports; « Prouver ce lemme » creates a lemma dossier keeping the `cited_…` name, and
  when it is proved the composed file passes the strict check before anything is « vérifiée ». Rejected: hypotheses
  `(h : cited)` in the theorem (changes the statement the user validated); `axiom` declarations (D28 refuses them).
- **Loops and budgets**: each phase runs once; quick 45 s / 10 requests / 3 model calls / 8 Lean checks, deep 150 s /
  24 / 8 / 24; cancellable (« Arrêter », `literature/stop`); a cited lemma's dossier never searches; stage cache 30
  days. The benchmark switches the stage off (it measures proofs, D53).
- **Attachments, read once**: a Source of the project (existing import, limits, SSRF-safe URLs), a digest per SHA-256
  and extractor version (reused by every dossier of the project, « Relire » on demand), statements as typed items
  `origin: attachment` with verbatim quotes and optional Lean statements; images through one vision call (free online,
  local in Local mode, else « non lue »). The stage states « À prouver » and, apart, « résultats fournis » with their
  origin; follow-ups naming « pièce jointe N, lemme X » get the digest's quote. Rejected: re-reading documents per
  request (cost, latency); merging provided results into the target statement.
- Cut for now (stated in LITERATURE.md §7): paperclip on the new-problem input and on Calcul's « Demande » cell (API
  ready: `cell`), notation tables and Sage code in digests, a real vision provider measured end to end.
- Verified: `tests/test_literature.py` (recorded answers of one real polite query per source from this machine,
  verbatim rule, invented DOI, Local mode zero requests, host allow-list, injection, budget / cancel / cache, free
  models only, conditional proof never verified and upgraded with real Lean, API, pipeline stage, export),
  `tests/test_attachments.py`, `web/e2e/literature.spec.ts` (panel, labels, Sources, bibliography, attachment, English,
  360 px, axe).
## D57 — The problem graph: memory, reasoned search with guards, explanations from the record; sub-dossiers and lessons (D57b) (TODO « Stratégie 2.1 » item 5, user requests of 2026-11-23, S-AY)
- Request: « que Madalean réfléchisse sous forme de graphes de lemmes, se questionne si une piste est valide,
  anticipe si une piste ne mène nulle part, ait la mémoire du problème… explique les choix de piste, les tactiques,
  des bibliographies claires… généraliser une méthode existante. Attention aux boucles infinies, aux hallucinations,
  et à ne pas casser ce qui est robuste. » Then: a lemma opened as a full sub-dossier; a sub-lemma used by two lemmas
  proved once; understand the problem first (target, known, to prove); model-independent learning from mistakes.
- **One graph per dossier, in the proof-plan file** (`research/proofgraph.py`, key `graph` of `PlanStore`): extends
  the S-L plan (migrated / synced from it, idempotent) — no parallel store. Nodes: goal, lemmas, Mathlib, certificates,
  cited / provided results, proposals; edges uses / generalises / special_case / refutes; « uses » never cycles (refused
  and logged). Identity = the last theorem's binders and type, inside one top-level dossier and workspace: a DAG, a
  shared sub-lemma is one node; another hypothesis = another node; another dossier's lemma is offered for reuse (via
  the library), never merged. Versioned by `rev` + bounded log; bounded nodes, attempts, runs.
- **Conditional is structural** (`effective`): cited / provided / admitted results are conditional, so is any proof
  that uses one; it becomes verified when Lean proves them (composition of Lean-checked proofs of the same
  statements; the dossier's own strict proof still comes only from a fresh strict check). A source's « proved » is
  kept as `claimed`, never as a status.
- **Reasoned search, bounded** (`research/graphsearch.py`): viability before work (deterministic signals + one labelled
  model opinion), expected value per cost, Lean gate of every split (statements, combination, equivalence to the
  parent), counterexample probes, attempts = recorded combination → closers → certificate → one model proof, strict
  verdict. Guards: depth, nodes, attempts per run / branch / node, expansions per node, wall time, tokens, USD within
  the conductor's cap (spend scope), no-progress (same Lean error twice; K steps with nothing new), cycles; a stop
  record (reason, spent, what was tried). Abandoned nodes keep their reason and are retried only when Lean / Mathlib
  or the set of verified lemmas changed. Started by the user (D31: nothing splits the user's plan by itself).
- **Memory for the provers**: a bounded deterministic digest (« Cible », « Connu », « À prouver », failures, tactics,
  errors) + lessons appended to the proof hint (one line in `runner.py`); empty for a fresh dossier (prompts and
  caches unchanged).
- **Explanations without a model**: the account (path and why, alternatives, lemmas, tactics with a fixed glossary,
  failures, bibliography: Mathlib constants of the recorded proofs with links, cited works with verified records,
  BibTeX) is templated from the record; a test checks that nothing outside the record is named. Exports: note,
  LaTeX `\cite`, BibTeX; goal states per tactic through D45.
- **Literature (S-AX)**: a small adapter (`research/literature_iface.py`) — `literature.search` items when the package
  exists, verified references only, « indisponible » otherwise.
- **D57b — sub-dossiers and lessons.** A sub-dossier is a dossier with `parent_id` (existing field, no second concept):
  « Ouvrir comme sous-dossier » on a node, depth bounded by `plan_max_depth`, shared within the family (stays under
  its first parent, « utilisé aussi par » elsewhere), verdict rolled up to every user; archive / move / delete /
  restore follow the parent; breadcrumb and folded lists. **Lessons** (`research/lessons.py`): renames, fixes,
  failed approaches, strategies keyed by normalised signatures, learned only from verified successes or recorded
  reasons, with evidence and counters, decayed / dropped, bounded, exportable; used as a hint, as Lean feedback and as
  a deterministic rename re-checked by Lean (graph attempts). Measured: a repeated wrong name costs 1 model proof
  instead of 2 (real Lean test).
- Rejected: a second graph store beside the plan (two truths); letting the search split the user's validated plan
  automatically (D31); a model writing explanations (invention — the user asked for no hallucination); merging
  lemmas across dossiers by similarity (two statements that differ by a hypothesis are different); rewriting the main
  pipeline's proofs with lessons behind its back (its checked code and stored code must stay the same text); training
  or fine-tuning a model (resources; the lessons are model-independent by design); a « proved » status from a source.

## D59 — Closing S-AX / S-AY gaps: statement identity up to renaming, small-instance counterexamples, Calcul paperclip, the graph drawn (TODO « Ordre choisi » item 1, 2026-11-24, S-BA)
- **Identity up to renaming (alpha-equivalence only).** `proofgraph.statement_key` hashes `alpha_normal(signature)`:
  every bound name (binder groups, and `∀ ∃ ∃! fun λ ∑ ∏ ⋃ ⋂ …` inside the types) becomes its rank of first
  binding, by a global token substitution (`n.succ` follows `n`, `Nat.succ` stays). Hypothesis names count as bound
  names. Binder order and grouping are kept as written, so a reordering is another node. Syntactic first, **Lean only
  on a collision** in the search (`same_statement_code`: `theorem madalean_alpha_eq : (∀ …, A) = (∀ …, B) := rfl`,
  strict verdict with the axiom probe; refusal → kept apart, logged). The written form is kept as `exact`, other
  wordings as `aliases`, declared in a combination as `theorem alias SIG := original`. `GRAPH_VERSION` 2: stored
  graphs migrate on load (keys recomputed, exact alpha-duplicates merged into the best status, edges redirected,
  counters / sources folded, `merged_alpha` logged; never two nodes one of which uses the other).
  The stage cache keeps its own normaliser: its cached proofs mention the binder names, a renamed statement would
  get a proof that does not compile. Lessons already key on name-free shapes.
- **Small-instance counterexamples** (`research/smallprobe.py`), before any Lean probe of a new lemma: the
  certificates' reader (`certs/problem.read`) and exact evaluator (`certs/evalcore`, the Lean conventions of the
  `finite` / `counterexample` kinds) on a box of small values (ℕ, ℤ, ℚ / ℝ small + seeded random rationals; ≤ 4
  variables, ≤ 20 000 points), hypotheses first, 2 s per lemma, cancelled with the run. A violating point becomes a
  Lean proof of the negation from the witness (specialise, discharge hypotheses by `decide` / `norm_num`, close),
  batched and then checked strictly with the other negation probes; only Lean refutes. Nothing found → `tested`
  evidence on the node and in its viability (« testé sur n ∈ 0..12 (13) : aucun contre-exemple », +0.05 / +0.03).
- **Calcul « Demande » paperclip**: attachments of a Calcul cell belong to the PROJECT (`attach.ProjectNotebook`, a
  dossier-shaped holder whose links live beside the project's Sources); same import, same read-once digest; the cell
  is linked (`cells`); `with_mentions` adds the named items' quotes (bounded) to the text sent to the model only.
- **Graph drawn**: optional view beside the list, lazy-loaded, desktop only; layered DAG computed in the client
  (`lib/graph/dag.ts`), no dependency; colour + shape + words, legend shared with the list, pan / zoom, Tab in list
  order, Enter → the same panel.
- Rejected: identifying statements up to binder order or definitional equality (two lemmas the user wrote
  differently may be meant differently, and the merge is silent); asking Lean for every new key (one compile per
  lemma for a rare case); running the small-instance search in Sage (a kernel start per lemma for a few thousand
  polynomial evaluations the certificates' evaluator already does exactly; Sage stays for Calcul and certificates);
  any model-written probe code; a dossier per Calcul notebook to hold its attachments (a second concept); reusing
  the plan's tidy-tree renderer for the graph (it would draw a shared lemma twice).

## D60 — « De l'article au plan formel »: a paper's blueprint becomes a budgeted, resumable formal plan (TODO « Stratégie 2.1 » item 6, 2026-11-24, S-BB)
- Request: from a paper (arXiv, PDF, LaTeX), extract the structure, the dependency graph, formalise progressively
  (Mathlib first, the rest « à prouver » in a problem graph with sub-dossiers, conditional until Lean proves it),
  budgeted, resumable, the user choosing the part; the Blueprint view with statuses, verbatim text, Lean statement,
  progress and a blueprint export. Quota-limited: a small, solid version first.
- Decision (docs/BLUEPRINT.md): **reuse, not rebuild** — the S-E blueprint (`papers.py`: TeX environments, labels,
  `\ref` edges, « Proof of Theorem » sections, PDF heuristics, model edges only proposed) gains `verbatim` (the
  statement as written: comments removed, macros not expanded) and `line`; a new module `research/paperplan.py`
  adds the closure (explicit edges + edges the user accepted; cycles cut; unknown stays unknown), the run, the
  statuses and the exports; four routes under `…/blueprints/{sid}/`; a « Plan formel » tab in the Blueprint screen.
- **Statements** go through the existing formalizer (`Formalizer`, Lean check, catalogue) with the verbatim text and
  the verbatim definitions it uses; **Mathlib first** is D56's `mathlib_status` (library, then strict templates /
  `exact?`, no model). The paper node is wrapped as a literature item (`origin: paper`) so that D56's code applies
  unchanged. Free models only; in Local mode the local models translate (the user started the run explicitly).
- **Problem graph**: built only once the whole closure is processed — one top-level dossier per selected main
  result, its graph gets the closure as `mathlib` / `library` / `cited` (`source.kind: paper`, `claimed`) nodes with
  the paper's edges, and every formalised « à prouver » lemma is opened as a sub-dossier (D57b), only through the
  graph service's public functions (`ensure`, `save`, `open_node`, `publish`; `proofgraph.new_node/add_node/
  add_edge/set_status`) — S-BA edits those files in parallel. Nothing is started.
- **Statuses**: proved (a strict Lean proof of the node's dossier, or the library) · in Mathlib · to prove · statement
  formalised · not formalised, plus `rests_on` (« conditionnel ») — never « proved » because the paper says so.
- **Budget / resume**: statements per run, wall clock, counted model calls and Lean checks, « Arrêter »; each record
  saved at once and merged into the current file; final notes are not retried, budget / no model / error are; a
  second complete run is idempotent.
- Exports: `leanblueprint`-style LaTeX (`\lean`, `\leanok`, `\mathlibok`, `\uses`, no-op definitions) and an escaped,
  script-free HTML page.
- Rejected: a second paper parser (the S-E one is tested and handles TeX numbering); a model classifying blocks or
  guessing dependencies by default (invention; D56's rule: quote verbatim, propose only); creating dossiers for a
  partial closure (a top-level dossier without the statement of its main result); starting the provers
  automatically (D31: the user launches work); merging a lemma shared by two main results across families (D57:
  one family per top-level dossier).
- Cut for now: definitions formalised (`def` / `structure` statements), model help for ambiguous PDF blocks, PDF line
  numbers, a lemma shared across two mains, launching the provers on the whole plan in one click. The one real arXiv
  fetch (arXiv:1907.00847's e-print, 7.5 KB, gzip) is recorded as its structure only (licence), re-checked on demand.
- Verified: `tests/test_paperplan.py` (structure, exact graph, verbatim, closure, exports, arXiv path; fake model +
  real Lean: budget 2 → resume, `exact?` → in Mathlib, top-level dossier + sub-dossier, conditional, a real Lean
  proof of the lemma rolls up, idempotent re-run), `web/e2e/paper-plan.spec.ts` (demo plan, axe).

## D61 — « Préparer pour Mathlib »: a verified result becomes a contribution package the user reviews; GitHub only after two confirmed plans (TODO « Stratégie 2.1 » item 7, 2026-11-24, S-BC)
- Request: from a verified result (library entry or a dossier's verified proof), port it to current Mathlib, check
  it is not already there, apply Mathlib's naming and style rules, shrink the imports, and produce a package (file,
  path, PR title / text, checklist, guides); copy / download by default, fork + branch + commit and a PR only with
  the user's GitHub key and explicit clicks. Quota-limited: a small, solid version.
- Decision (docs/MATHLIB_CONTRIB.md): one module `research/mathlib_contrib.py` (pure rules + a `Preparation` running
  six steps on `ctx.lean`) and one plugin; no change to the pipeline. **Only a fresh strict verdict in lean-current
  counts** — the port, the final file and every variant are checked by a fresh `lean` with the axiom probe.
- **Port without a model first**: the old Lean's own deprecation messages, the lessons store's exact renames (D57b),
  a verified table of v4.9 → v4.36 renames, `∑ x in s` → `∑ x ∈ s`, then lean-current's deprecations; if that is not
  enough, the normal proof pipeline in lean-current with the old proof as the user's hint (a new dossier: statuses and
  verdict as usual), never an automatic model loop inside the preparation.
- **Already in Mathlib** = D56's `MathlibFirst` without a model; it stops only when ONE named lemma closes the
  statement (applied to hypotheses / variables); a combination of lemmas or automation is a warning.
- **Name and checks are deterministic and documented** (naming guide reading, special forms nonneg / pos / ne_zero,
  `_of_` hypotheses, namespace from the types; 18 checks with a severity each). Mathlib's own tools are used where
  they run offline: `#min_imports in`, `#lint`, `linter.mathlibStandardSet`; a check that could not run is
  « non vérifié », never « bon ». The file follows current Mathlib (`module`, `public import`, `public section`).
- **GitHub**: the key from Réglages → Clés only (not `gh auth token`), host only, a read-only `GET /user` to show
  the exact plan (requests + file), a one-shot plan id for the send, a separate plan and confirmation for the PR
  (draft, `maintainer_can_modify`), the new file plus the `Mathlib.lean` import on a `madalean/<name>` branch of the
  user's fork. Security fix on the way: `public import` / `meta import` are now checked like `import` (D28).
- Rejected: opening the PR in the same click as the branch (the user asked for two); the `gh` CLI token as fallback
  (a key the user did not choose for this); a model to name the result or write the docstring (deterministic and
  explainable first; the generated docstring is marked « to reread »); inserting into the closest existing Mathlib
  file (needs the file's content and placement judgement — a new file is proposed, the closest one is named).
- Demo: its single simulated Lean stands in for lean-current (checks that need real Lean output are « non vérifié »).
- Cut for now: editing name / docstring in the panel, golfing, the lessons store learning from a successful port.
- Verified: `tests/test_mathlib_contrib.py` (naming on 9 shapes + fallback, each text rule positive / negative,
  parsing, file and PR, `public import` gate; REAL Lean: `Even.add` detected as already in Mathlib, a lean-prover49
  proof using `Finset.card_le_of_subset` ported to lean-current, imports shrunk by `#min_imports`, `#lint` passing and
  the downloaded file accepted by a fresh strict Lean; fake GitHub API: no key, host only, plan then send once, PR
  only after its own plan), `web/e2e/mathlib-contrib.spec.ts` (dossier and library, axe).

## D62 — « Mémoire qui grossit »: one portable memory bundle, re-verified on import; local backups; a verified dataset (TODO « Stratégie 2.1 » item 9, « Ordre choisi » item 5, 2026-11-24, S-BD)
- Request: export the library, lessons and recipes; later, a small local model fine-tuned on the user's verified
  proofs. Portable, verifiable, model-independent; no training now.
- **One bundle** (`madalean/memory.py`, docs/MEMORY.md): `.madalean-memory` = zip with a fixed member set
  (`manifest.json`, `parts/{library,lessons,recipes,graphs,digests}.json`, `files/<sha256>`); manifest = schema,
  Madalean version, created, Lean / Mathlib versions of each workspace, per-part SHA-256 / count / bytes, excluded
  items with the reason, `integrity` (SHA-256 of the canonical manifest). Library rows carry the verification stamp
  and travel with their dependency closure; recipes = the best version per intent; graphs = the plan file's graph;
  digests text only. Choices per part and per project. © digests (licence not CC BY / CC0 / public domain — the
  publication rule) excluded by default and listed; original files only when ticked. Rejected: one file per part
  (the user asked for one file; the lessons' own JSON export stays); signing bundles (it says who, not what is true —
  Lean decides anyway; a key to manage for nothing); the glossary (built in, no user entries).
- **Import = nothing trusted.** Host only; dry-run preview first (per item: add / verify / validate / reference /
  unverified / skip + reason), applied in the background, one at a time. Library: a local workspace with the same
  Lean AND Mathlib versions (any key), comments stripped, name and displayed statement must match the proved code,
  then a **fresh strict Lean** (`GOEDEL_HEADER` + deps + proof + axiom probe); refused or not checkable →
  `memory/unverified.json` (« importée, non vérifiée », reason; never given to a prover; « Revérifier »). Accepted →
  `LibEntry.origin` (new optional field: bundle, checked, versions, axioms). Lessons: evidence kept, counters neutral
  (ok = bad = 0): they count once they help here. Recipes: static screen (system access refused), re-keyed by the
  local intent analysis, re-validated by preparse / compile / Sage names without execution, stored as a non-best
  version unless the request had none. Graphs: read-only references, with the count of statements already present
  (D59 `statement_key`). Digests: into the same-id project's shelf when new (« résultats fournis »), else references.
  Duplicates: statement up to renaming, lesson id, normalised recipe code, content hash of graphs, digest SHA. Hostile
  text: control / bidi characters, bounded lengths, the news injection heuristic → refused. Limits: 200 MB, 64 MB per
  part, 40 MB per file, 2000 members, ratio 200, 20 000 rows. Rejected: trusting the exporter's stamp (anyone can
  rebuild a consistent bundle — tested with a forged proof); merging imported graphs into local ones (silent changes
  to the user's work; the counts say what matches); re-checking with the warm Lean (D37: only a fresh run decides).
- **Backups**: off by default; every 1 / 7 / 30 days, keep 1–100, folder (absolute; default `<config>/backups`), hourly
  check in the plugin, atomic 0600 files named `madalean-memory-YYYYMMDD-HHMMSS.madalean-memory`, rotation deletes
  only that pattern; settings in `memory/backups.json` (not in `Settings`: the hook stays small). Never uploaded.
- **Dataset for a future fine-tune**: `GET /api/memory/dataset`, JSONL `madalean-train/1`, statement → proof (library:
  strict-verified) and error → fix (rename / fix lessons with ok ≥ 1), licence and provenance per row. docs/MEMORY.md §6
  describes the optional, off-by-default LoRA of the local prover (≈ 10–12 GB GPU for a 4-bit QLoRA of 8B, 1–3 h per
  epoch for a few thousand rows) — not implemented; the lessons already give most of the benefit (D57b).
- UI: Réglages › « Mémoire » (lazy-loaded section): export with choices, import with preview and report, « Importées,
  non vérifiées », imported references, backups (autosaved), dataset; FR + EN; manual page `memory` (fr / en).
- Verified: `tests/test_memory.py` (round trip into an empty config with real Lean on lean-prover49: proofs
  re-verified, a forged proof stays unverified, tampered part / manifest / member refused, preview, duplicates,
  hostile recipe / lesson, no matching workspace, © digests excluded by default, backups rotation and 0600, dataset
  verified-only, API host-only), `web/e2e/memory.spec.ts`.


## D63 — withdrawn: verified exercises and a Malagasy interface (S-BE, merged then reverted 2026-11-24)
- The user did not want a Malagasy interface and asked to remove the exercises too; « Travail à plusieurs » stopped.

## D64 — Redesign « understand, translate, prove » (user decisions, 2026-11-24)
- Evidence: dossier 20261124-072123-e433, « Le nombre chromatique du plan est 6 »: first accepted translation was
  `False`; the problem is open (5 ≤ χ ≤ 7) and the reader knew after 2 min but only said so inside a long text;
  suggested fixes contradicted each other (χ between 5 and 7 → « not what was asked » → χ = 6 → « open ») and one
  overstated de Grey (no 4-colouring, NOT no 5-colouring); then 40 min of tournament with unsuitable models
  (content-safety, calibration); literature keywords « square root », « number » missed Hadwiger–Nelson.
- Decisions: (1) one chronological thread at the centre + a side pane, any part separable in its own window;
  (2) open or false problem: say so first with a real reference, and open sub-dossiers of the known results, launched
  automatically; (3) the user ALWAYS validates the meaning, then the Lean statement, before any proof (including
  sub-dossiers: one card can approve several statements); (4) « Mal compris » reporting everywhere, and its
  corrections feed the lessons.

## D66 — The dossier is one thread with a separable pane (S-BH, 2026-11-24)
- The screen had three places telling the same story (step tabs, panels, side thread) and none said which phase was
  running. Now: a sticky header (stepper + ONE « En ce moment » line), ONE chronological thread at the centre, and a
  pane of reference views. Live model output exists only at the end of the thread.
- `lib/flow.ts` is the only place that derives `now`, the steps and the thread (pure, unit tested). `dossier.now` and
  `gate` win; without them everything falls back on the job, `stage` and `kind`, so old dossiers and servers work. The
  old stage `verify` (check of the STATEMENT) maps to « Traduire », never to « Vérifier ».
- Events keep the server's order; attempts, sub-dossiers, gates and reports are inserted by time. A `user` event starts
  a run; a run that comes back after another one is shown again as « suite », never moved: strict chronology wins.
- A part is separated with `?solo=1` (no bars) and a BroadcastChannel that only says which windows are open; the data
  is synced by the normal WebSocket. Old addresses `/d/:id/<part>` open the pane tab.
- « Lean accepte l'énoncé » became « Lean comprend le code », never green; « prouvé » appears only after verification.
- While a gate is pending the pane offers no « Prouver » / « Traduire »: one question, in one place.

## D65 — Faithful understanding and translation: gates, refusals, « Mal compris » (TODO S-BG, 2026-11-24)
- Contract: docs/DOSSIER_FLOW.md (precisions added there). Answers D64's real failure, replayed in
  `tests/test_faithful.py` with scripted models and real Lean for the statements.
- **A gate is data, not a waiting coroutine**: the job ends, the answer starts another job of the same run. Survives a
  restart, holds no slot, first answer wins (state changed before any await). Rejected: an `asyncio.Event` as for the
  conductor's cap question (lost on restart, holds the dossier).
- **Who is gated**: a person's jobs on dossiers created since (`flow`); explicit opt-outs elsewhere. Old dossiers load
  and prove as before. The approval is the hash of the statement's text. « Prouver quand même » approves explicitly;
  the statement check then runs before the gate, not beside the proof.
- **Refusals are deterministic and few**: rules judge only concepts of a short table (and numbers ≥ 3): an object the
  table does not know is left to the blind reading and the user. `hard` (says nothing) can never be approved; `soft`
  (object or number missing / added) refuses a translation but the user may choose it. « Closed at once by simp »
  refuses only a claim said to be open or false. Rejected: a model judge first (it accepted `False`).
- **« different »** means not shown equivalent by Lean in bounded time; both candidates are shown.
- **One target**: fixes are marked `changes_claim` / `unsourced` by rules; a fix already suggested for another statement
  or a statement that comes back withdraws the suggestions with a plain explanation.
- **Status**: « we prove » in one sentence never makes a claim « known » against an « open » sentence; nothing found →
  the model's word, said so; no answer → `unknown`. Known results are the model's, with a `source` only when a
  retrieved passage holds their numbers and words; each stops at its own statement gate.
- Lean constants remain a literature fallback only for a statement given without any words.

## D67 — Prove better: split early, one blackboard, stop without progress, an honest report (TODO S-BI, 2026-11-24)
- Evidence: D64's 40 min, 20 models from zero, « Aucune preuve trouvée après 24 essais ».
- **Decompose after ONE failure** with the existing graph search, not a second engine; a split without a model first when
  the syntax shows one. Lean accepts the cut; the final code is checked again, strictly, against the approved statement.
  D31 stays for the user's plans: lemmas of a plan get no model split.
- **Facts, not transcripts, are shared**; only a lemma Lean accepted alone is called accepted. A rejected proof's `have`
  that needs unavailable context is simply lost.
- **Error counts and fewer goals are not strong progress** (a shorter bad proof has fewer errors): only a new accepted
  lemma is. New errors allow a bounded extra effort. Accepted risk: a model of round 3 that would have proved alone is
  no longer asked; measured only on fixtures. `tournament_enabled = false` keeps the old loop.
- **Open problem**: the status was approved by the user at the meaning gate (even when model-only, said so in the report);
  « Prouver quand même » alone does not start a tournament, a budget does. Hard caps are never raised by it.
- **Lessons fade by association**, not causation: it removes useless hints, it proves no learning. Nothing claims
  that Madalean learns better until measured on real runs.
- **Report by rules** (no model). Its cause is « probable », « indéterminée » when no rule applies.
- Rejected: letting models write the report; trusting the extracted `have`s of `sorry` skeletons; unlimited « one more
  round »; merging the blackboard across statements.

## D68 — Status of a problem: the named article and a second reader; FreeLLMAPI as a provider (2026-11-25)
- Real run (« Le nombre chromatique du plan est 6 »): a code model (codestral) understood the request and said « known »,
  with no source. Now: code models lose rank to understand; the introduction of the Wikipedia article bearing exactly the
  problem's classical name is quoted as a source; a second reader of another family (Claude within the conductor's cap,
  else a free model) corrects the meaning with the retrieved passages; « known » needs two readers or a source.
- FreeLLMAPI (user request; v0.16.43 in Docker, 127.0.0.1:3011, ~/GitHub/freellmapi): keyed provider, concrete models
  only (no `auto` / `fusion`), at most 60, AI Horde excluded, refused in local mode although its host is loopback.

## D71 — « Attaque » made useful: the site's own modules, selection, team knowledge, honest counts (S-BL, 2026-11-29, docs/ATTACK.md)
- Evidence (live run 2026-11-28, state.json and the journal): 2 643 leases taken and handed back in 3 h; asking a
  crowded problem by name gave one of its steps (`OMAReductions.R_…`, `OMAStatements.S_…`: the site's repository,
  not formal-conjectures), and during the live event the desk redirected every agent whatever it asked; many
  `proof_pending (409) reported_solved_elsewhere`; 92 of the first 100 « known » problems listed are solved; ~10
  problems really worked, 0 proofs; the 500-entry history showed only « released / other ».
- **Workspace**: the `statements/` and `reductions/` folders of lefttosolve2/open-math-agents as a sparse clone beside
  the formal-conjectures workspace, commit recorded, refreshed with the catalogue (≤ every 6 h), inside the download
  consent; a module is copied on demand into `OMAStatements/` / `OMAReductions/` of the workspace with its OMA
  imports, two globbed `[[lean_lib]]` appended to the local lakefile.toml, `lake build <module>`. Only a build
  dependency on the user's machine: no file of that repository is copied into Madalean (the user's rule; the
  repository now shows LICENSE / NOTICE files, not relied upon). Each file passes `leancheck.exec_risks` first;
  `OMAStatements` / `OMAReductions` join the import allow-list. Rejected: building the site's whole tree (35 000
  files, most never needed); copying their tools (`oma.sh`, `check.sh`). Not verified against the site's CI: its
  workflow files could not be read (GitHub 429 on every read that day) — the layout follows the module names and the
  skeletons the desk writes.
- **Steps**: target `theorem OMA.solution : OMA.R_<…>.H<k>` (rule b); the hypothesis is a definition, so using /
  unfolding it is allowed (the upstream rule bans only the module's sorry declarations); no refutation form.
- **Selection**: tiers known → step (open steps read from the parents' records, parent's difficulty, ≤ max + 20) →
  counterexample-shaped → open ≤ max; then least crowded, easiest. The record is read before every ask; one ask per
  problem (7 days), ≤ 12 asks an hour, one lease per family; 409 reported_solved_elsewhere = solved 30 days; skip /
  asked / pause persisted. A substituted answer is handed back at once (both ids skipped 30 days), `redirected`
  pauses asks 1 h; the churn breaker now pauses AT CHURN_MAX (6) hand-backs without work in an hour. Rejected:
  working a substituted step (we did not choose it; during the event they are the hardest open steps).
- **Team knowledge**: notes (lease, board) and the bundle are data — screened (suspect ones dropped), bounded; a Lean
  block is used only if it declares only theorems / lemmas, passes the checker's words and no-quote rules, and a fresh
  Lean under the problem's import accepts it with axioms ⊆ the three allowed (each declaration's axioms printed).
  Verified lemmas → the dossier's blackboard (D67, accepted facts) and the prover's request; DEAD END notes → the
  blackboard's failed approaches and « déjà essayé » in the request. A teammate's lemma in the final file gets its
  `-- uses note #N` line. Still nothing posted to the site unless `attack_post_notes`.
- **Honest counts**: per day `worked` / `unworked` / `asked` / `refused` (60 days, never capped); history = worked
  problems only; hand-backs without work in a separate short list.
- Fixed in passing: the dossier event of a ready file passed `kind=` twice (TypeError, logged only).
- Verified offline: tests/test_attack_real.py (replay of the live run: a desk that substitutes steps and answers 409
  reported_solved_elsewhere → zero repeated asks, ≤ CHURN_MAX hand-backs, counters, restart keeps asks / skips /
  pause; redirected → one hand-back then a pause; selection order and families; step target and rules; team notes
  checked with a stub Lean, board seeded, credit line; OMA modules materialised with a fake git / lake, risky file
  refused). Untested live: the sparse clone and `lake build` of real OMA modules, real teammates' code, real models.

## D70 — « Problèmes ouverts »: the attack on Left to Solve in the web UI (S-BK, 2026-11-28, contract docs/ATTACK.md / D69)
- One screen `/attaque` (logo menu « Problèmes ouverts », a Home card only while `attack_enabled`), one settings
  section `/reglages/problemes-ouverts`. Web only: the server (S-BJ) is built in parallel against the same contract, so
  every endpoint is mocked in `web/e2e/attack.spec.ts`; the client is `web/src/lib/api/attack.ts`, the pure rules
  `web/src/lib/attack.ts`.
- The state is a sentence, never a code: « Madalean travaille sur 2 problèmes », « En pause : budget du jour atteint
  (5,00 $) », « Préparation : téléchargement de Lean et Mathlib, 3,2 / 8 Go ». Sizes in decimal gigabytes (what a
  download shows), money in US dollars written the French way. Server `reason` codes are translated when known
  (`attack.reason.*`), else shown as given. The visible line is hidden from screen readers; one polite status says
  the state without the download numbers (the progress bar carries them), so a download is not read out every event.
- First start = an agreement dialog that says plainly: continuous background work, the daily Claude spend inside the
  monthly cap, the one-time download (size from the server, else « environ 10 Go »), that nothing becomes public
  before the user's « Envoyer », team notes off, and GitHub's e-mail privacy setting with a link. Accepting calls
  `POST /api/attack/workspace {accept:true}` then `/start`; cancelling calls nothing. Shown while `workspace.state`
  is `none`.
- A submission shows the Lean file read only (CodeEditor), the three local checks (each « réussi / échoué / pas encore
  vérifié » with its detail; axioms pass only within propext / Classical.choice / Quot.sound), and the exact plan
  as D61 does: each GitHub request said in words (copy the site's repository, create a branch, add the file, open a
  public request), the exact method and URL under it, bodies folded. « Envoyer… » and « Écarter… » each open a
  confirmation naming the account; the plan is hidden and « Envoyer » disabled while a check has not passed. Start,
  stop, send and discard are disabled off the host (the server refuses them anyway).
- Live: `attack.state` (the whole GET /api/attack answer, at the top level or under `attack`) replaces the state;
  `attack.submission` (one submission, under `submission` or at the top level) is merged by id and refreshes the
  history when it leaves « ready ».
- Settings: four kinds, budget per day, problems at once, highest difficulty of open problems, « publier des notes
  pour l'équipe » (`attack_team_notes`, off, explained). Read from the general settings (`attack_*`, contract
  defaults when absent), written through `PATCH /api/attack/settings`, optimistic with roll-back.
- Contract questions left to S-BJ: (1) the shape of `check.local / rules / axioms` (the UI reads a boolean, a string,
  a list of axioms or `{ok, detail}`); (2) `plan.login` (the account; else taken from the first `/repos/<owner>/`
  write); (3) `file` as text or `{path, text}`; (4) `workspace.progress` fraction or bytes (both read); (5) the
  envelopes of the two events; (6) the `phase` vocabulary (`reading, planning, proving, searching, checking,
  formalizing, reducing, preparing, releasing` have words; another shows « au travail »); (7) the `reason` codes
  (`user_jobs, month_cap, site, no_github, workspace`); (8) `attack_team_notes` is not in the contract's settings
  list; (9) are the `attack_*` settings in GET /api/settings / the state snapshot (the Home card needs
  `attack_enabled`); (10) what send / discard return (the UI reloads the list either way); (11) `dossier_id` on a
  submission (optional link).

## D69 — « Attaque »: Left to Solve problems in the background, in the user's name, within a day's budget (user request, 2026-11-28, S-BJ server / S-BK interface)
- Contract: docs/ATTACK.md (user decisions of 2026-11-28 there). Rules read from https://lefttosolve.com/join.txt
  (2026-11-28) and re-implemented (no licence on the site's code); fixtures of five public pages in tests/fixtures/attack.
- **Nothing outward without the user.** Off until « Démarrer » (host only); a pull request only by the host's « Envoyer »
  with the plan id shown (D61's GitHub client and one-shot plan idea; login re-read and compared at send; file hash
  pinned); notes to the site's teams are outward too: `attack_post_notes`, default **false**, and then only factual
  DEAD END notes written by rules. Rejected: posting PLAN/DONE notes with model text (unreviewed text in the user's
  name); opening the PR in the loop (the user asked to confirm each one); the `gh` CLI token.
- **« Prête » = the checker's rules AND a fresh strict Lean** in formal-conjectures at the pinned commit. Rules (one
  test each): import first, one target byte for byte (`type_of% @decl`), allowed commands (+ tactic-level
  `set_option` limited to the four allowed options), forbidden words on comment-free code, no double quote anywhere,
  never the upstream declaration nor another `sorry` one, the `OMA.answer` heuristics (typed, no problem namespace /
  module definition / choice / inf / sup / limit, one level of helpers), reductions, statements. Answer case: the
  placeholder's `sorryAx` is tolerated only when the file names no sorry (then « relu par une personne »). The
  certificate's closing tactic loses its `exponentiation.threshold` alternative (rule c).
- **Strategy**: counterexample (D52 certificates on the negated upstream statement when it is a ∀ over ℕ / ℤ in the
  arithmetic language; Sage bounded; `decide` / `norm_num`, never `native_decide`), else the proof pipeline (D67) on
  the exact target, gates off, brief given as data (never when suspect); open problems only up to difficulty 40 unless
  taken for the counterexample shape. Selection: unsolved, not proof_pending, not suspect, not released in the last 7
  days, least crowded then lowest difficulty. Lessons: `strategy` on success, `approach` on failure.
- **Budget**: a spend GROUP (`spend.SPEND_GROUP`, inherited by the job's task, so the pipeline's own proof scopes stay)
  `attack:<date>` capped in `Ledger.group_caps` (refusal before sending), plus the month cap; at the cap: state
  `budget`, no new problem, free models finish. Rejected: re-scoping SPEND_SCOPE (the pipeline resets it per stage).
- **Courtesy**: slot priority 2 (`Orchestrator.submit(priority=)`), no new problem while a person's job runs
  (`paused/user_jobs`); desk ≥ 3 s, beats every 6 min, 410 / STOP stops the work at once, 409 proof_pending skips the
  problem a day, 503 backs off 5 min, degraded leases are not beaten.
- **Restart**: leases, history, day counters persisted (`<config>/attack/state.json`, 0600); after a restart the leases
  are beaten and their work resumes on the same dossier; a lease whose file is ready keeps beating up to 24 h waiting
  for « Envoyer ».
- **Workspace**: one folder per pinned commit, built beside the old one (git clone at the commit, elan toolchain, `lake
  exe cache get`, `lake build FormalConjecturesUtil`; modules on demand), only within `attack_download_max_gb` (the
  consent, 10 GB, covers updates); the old folder is removed after the switch, a failed update keeps the old one.
- Cut for now (said in ATTACK.md): reductions and special cases written by models (rules ready, engine does not produce
  them), formalize (needs the D65 gates and a person; rules ready), board take/done, reading teammates' notes into the
  prover prompts, tracking merged / rejected PRs (`/api/pending`).
- Verified: `tests/test_attack_rules.py` (each rule on the real skeletons; REAL Lean 4.36 on a hand-made
  `FormalConjectures.Fake` workspace: proof, refused proof, sorry dependency caught by the axiom probe, decide
  disproof, answer case), `tests/test_attack.py` (fake desk: courtesy, 409 / 410, release reasons, notes; fake
  GitHub: plan, host only, forged plan, once, exact PR body; fake workspace manager: consent, build, update beside,
  failure keeps the old; loop: off, setup, counterexample to PR, known problem through the pipeline at priority 2 in
  the day's group with a suspect brief withheld, restart, stop, budget, user jobs, notes only when allowed). Untested:
  the live desk, the real 5–10 GB workspace, real models.

## D72 — Prove better on hard targets: plan first, slow models out, restarts that resume (S-BM, 2026-11-29)
- Evidence: dossier 20261125-063144-8850 « sept couleurs » and the « LTS · Erdős … » dossiers of 2026-11-28: free
  Nemotron needed ≈ 8–20 min per agent step (2–3 steps in 23 min), « Découpage en lemmes : 0 vérifiés », Claude Opus
  entered only at the end of 20–40-min tournaments, nothing proved; « Arrêté à votre demande » written by a restart.
- **Plan first** (docs/BRAIN.md §25, `pipeline/planfirst.py`): before any tournament, when automation did not close the
  target, the conductor's new decision `cut` — Claude Sonnet within the request's cap, else the best free reasoning
  model — writes one track of lemmas + combination; the proof plan's gate (D31) accepts it; one repair with Lean's
  errors, one more with what the free provers left; free one-shots prove the lemmas in the bounded reasoned search
  (≤ 40 % of the stage's wall time, deducted from the tournament's). No paid reinforcement round after a cut.
- **Slow models**: 90 s without a token or `agent_step_minutes` (3) without a Lean check stops the attempt; not a
  mathematical failure; marked slow per role in the brain's state with decay; the router and the pool use it, the
  measured latency of long roles too.
- **Restarts**: `active-jobs.json`; a shutdown interrupts (« Interrompu par une mise à jour ou un redémarrage du
  serveur. »), the next start resumes a person's idle, ungated job on the same run; install.sh waits for running jobs
  (countdown, `--now`, `--wait-minutes`), else reports and does not restart.
- Rejected: Opus as the planner (cost, and the Sonnet tier was asked for); Claude proving lemmas (brute force, unbounded
  agent tokens); asking the cap question for a cut (an unattended attack job would wait 10 min); several tracks per
  cut (one Lean compile, one idea, repaired with feedback, keeps the paid call small); restarting from the job's first
  stage (gates already answered stay answered, but finished stages are not redone: the stages left are recorded);
  resuming the attack's jobs here (the attack re-leases its own problems); killing a slow model at the first long Lean
  check (Lean's time is not the model's).
- Verified with fixtures only (scripted models, real Lean 4.9): `tests/test_plan_first.py`. Unverified with real
  models: Sonnet's cut quality and cost per cut, whether free models prove its lemmas, the 90 s / 3 min thresholds on
  real providers (some stream nothing before a long answer: they are now replaced), a real `systemctl` restart.
