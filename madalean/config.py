"""Paths and persistent settings (atomic JSON in ~/.config/madalean)."""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import deps

HOME = Path.home()
STATION_DIR = Path(os.environ.get("MADALEAN_DIR", Path(__file__).resolve().parents[1]))  # repo root
CONFIG_DIR = Path(os.environ.get("MADALEAN_CONFIG_DIR", HOME / ".config" / "madalean"))
MODELS_DIR = Path(os.environ.get("MADALEAN_MODELS_DIR", HOME / "models"))
CACHE_DIR = Path(os.environ.get("MADALEAN_CACHE_DIR", HOME / ".cache" / "madalean"))
# Self-contained install (ARCHITECTURE §18): external programs live in MADALEAN_HOME (see madalean/deps); the paths
# below fall back to the development-checkout locations only when the prefix does not provide them.
MADALEAN_HOME = deps.home()
LLAMA_BIN_DIR = Path(os.environ.get("MADALEAN_LLAMA_BIN") or deps.llama_bin_dir()
                     or STATION_DIR / "vendor" / "llama.cpp" / "build" / "bin")
WORKSPACES_DIR = Path(os.environ.get("MADALEAN_WORKSPACES_DIR") or (
    deps.workspaces_dir() if deps.workspaces_dir().is_dir() else STATION_DIR / "workspaces"))
ELAN_HOME = deps.elan_home() if (deps.elan_home() / "bin" / "elan").exists() else HOME / ".elan"
ELAN_BIN = ELAN_HOME / "bin"

LEGACY_CONFIG_DIR = HOME / ".config" / "lean-ai-station"   # 1.x data, copied on first start (never modified)
SETTINGS_FILE = CONFIG_DIR / "settings.json"
SESSION_FILE = CONFIG_DIR / "session.json"
SERVER_PID_FILE = CONFIG_DIR / "llama-server.pid"
RUN_LOCK_FILE = CONFIG_DIR / "running.lock"
LOG_DIR = CONFIG_DIR / "logs"

DEFAULT_MODEL_NAME = "Goedel-Prover-V2-8B.Q4_K_M.gguf"


@dataclass
class ServerSettings:
    port: int = 8765
    ctx_size: int = 24576         # BENCH.md: answers reach ~16k tokens; 24k + q8_0 KV = 7.0 GiB VRAM
    gpu_layers: int = 99          # 99 = everything on GPU
    batch_size: int = 2048
    ubatch_size: int = 512
    kv_type: str = "q8_0"          # f16 | q8_0 | q4_0
    flash_attn: bool = True
    threads: int = 8


@dataclass
class SamplingSettings:
    temperature: float = 1.0       # Goedel-Prover-V2 inference default
    top_p: float = 0.95
    max_tokens: int = 16384


@dataclass
class Settings:
    wizard_done: bool = False
    offline: bool = True           # network hard-blocked in-app by default
    model_path: str = ""
    workspace: str = ""
    prove_attempts: int = 8
    translate_attempts: int = 3
    pause_after_translation: bool = False   # user choice (v1.1): fully automatic chain by default
    profile: str = ""                       # « mémoire » read by the translator and the explainer
    language: str = "fr"
    check_updates: bool = True              # weekly Lean/Mathlib + Goedel check (GitHub, Hugging Face only)
    overleaf_url: str = "http://127.0.0.1"
    compile_timeout_s: int = 180
    autoload_model: bool = True
    # ---- Madalean 2.0
    mode: str = "auto"                      # user choice 2026-11-21: online by default; local | auto | online
    prove_strategy: str = "auto"            # goedel | agent | auto
    prefer: dict = field(default_factory=dict)   # role -> model key forced by the user ("provider:model_id")
    statement_notes: bool = True            # gloss of the Lean statement for learners (role explain)
    informal_proof: bool = True             # natural-language proof (role explain)
    agent_max_steps: int = 24
    agent_max_seconds: int = 900
    # S-BM (D72): an agent attempt whose model writes nothing for 90 s, or completes no Lean check for this many
    # minutes, stops; the model is marked slow for the role (it comes back later) and the next one takes the slot
    agent_first_token_s: int = 90
    agent_step_minutes: int = 3
    plan_first: bool = True                 # S-BM (D72): the strongest planner writes the cut before any tournament
    # proof tournament (S-J, docs/BRAIN.md §11): best models first, then races of untried models, all bounded
    # statement check and Mathlib-first search (S-K): before any proof search, bounded (≈ 1–3 min each)
    statement_check: bool = True            # « Vérifier l'énoncé »: fidelity (model) + truth probes (Lean)
    # S-BG (D65): the user validates the meaning, then the Lean statement, before any proof (docs/DOSSIER_FLOW.md)
    validate_before_proof: bool = True
    mathlib_first: bool = True              # look for the theorem in Mathlib before the prover models
    certificates: bool = True               # S-AT (D52): « Sage calcule, Lean vérifie » before the prover models
    # S-AX (D56): « Chercher dans la littérature » beside Mathlib-first (never in Local mode); quick | deep
    literature: bool = True
    literature_depth: str = "quick"
    # S-AF (D38): once Lean accepts the statement, guided reading, statement check, Mathlib search and proof search
    # run together (explanation and informal proof too); off = the 1.x order, one stage after the other
    parallel_stages: bool = True
    tournament_enabled: bool = True
    tournament_contestants: int = 3         # models raced in parallel per exploration round (≤ online slots)
    tournament_max_rounds: int = 3          # exploration rounds after round 0
    tournament_max_minutes: int = 40        # wall-clock cap of the whole proof stage
    tournament_attempts_per_model: int = 4  # round 0: attempts of the best model before racing others
    # proof plans (S-L): decomposition into lemmas, bounded
    plan_max_depth: int = 3                 # levels of decomposition below the theorem
    plan_budget_minutes: int = 180          # total time of one plan run (all its lemmas)
    # S-AY (D57): the problem graph — memory of each problem (digest for the provers), reasoned search budgets
    problem_graph: bool = True              # record attempts / lemmas per dossier and give provers the memory digest
    graph_viability_model: bool = True      # one short model opinion per lemma before work (deterministic otherwise)
    graph_search_minutes: int = 20          # wall time of one reasoned search
    graph_search_attempts: int = 24         # proof attempts of one reasoned search
    graph_search_usd: float = 0.5           # paid models in one search (never above conductor_cap_usd)
    lessons: bool = True                    # S-AY (D57b): learn from verified fixes, model-independent
    # Claude as paid reinforcement (S-M, user decision 2026-11-21): final tournament round, within these caps
    claude_reinforce: bool = True
    claude_model: str = "auto"
    claude_cap_proof_usd: float = 1.0
    claude_cap_month_usd: float = 20.0
    # S-AI (D41): the conductor (Claude, else the best measured free model) plans each request, assigns a model per
    # task, corrects what Lean rejects and checks the final coherence — within a cap per request (USD)
    conductor: bool = True
    conductor_cap_usd: float = 1.0
    # Hugging Face Inference Providers (S-T, user decision 2026-11-22): with a token, Goedel-Prover-V2-32B served online
    # leads the proof (tournament round 0, Goedel's own prompts), paid within the caps above
    hf_goedel: bool = True
    # providers hub (S-U, docs/PROVIDERS.md): providers turned off by the user, Internet search for research
    providers_disabled: list = field(default_factory=list)
    web_search: bool = True
    host_name: str = ""                     # name shown to paired devices (default: hostname)
    # host-only switches (can only be changed from the local listener)
    lan_listener: bool = False
    lan_port: int = 11502
    remote_jupyter: bool = False
    agent_exec: bool = False
    experiments_auto: bool = False          # run conjecture experiments (Sage/Python) without asking first
    experiments_remote: bool = False        # paired devices may approve/run experiments (code runs on the host)
    updates_auto: bool = True               # install safe updates automatically at a quiet moment (else: ask first)
    browser_session_idle_minutes: int = 120  # browser (remote/LAN) session: closed after this idle time (host-only)
    local_idle_unload_minutes: int = 10     # S-N: stop llama-server after this idle time to give the GPU back (0 = never)
    # S-AS (D51): « Partage de la carte graphique avec Ollama » — before loading a local model that does not fit,
    # Madalean asks a running Ollama to unload its models (keep_alive 0), never while Ollama is answering another
    # application: it waits up to `gpu_share_busy_wait_s`, then `gpu_share_busy_fallback` (cpu: load with the free
    # memory, partly on the processor | online: let the next model of the chain — an online one — answer)
    gpu_share_ollama: bool = True
    gpu_share_busy_wait_s: int = 30
    gpu_share_busy_fallback: str = "cpu"
    calcul_idle_minutes: int = 30           # S-P: a Calcul notebook's kernel stops after this idle time (0 = never)
    # S-AO (D47): opening a Calcul document (or its project) starts its kernel in the background and runs the first-use
    # initialisations (Maxima, plots, finite fields); first-use caches are prepared once per Sage version
    calcul_warm: bool = True
    # S-AE (D37): a Lean kept running per workspace in use, Mathlib loaded, for intermediate attempts (~3.4 GB each)
    lean_warm: bool = True
    lean_warm_idle_minutes: int = 10        # stopped after this idle time
    # S-AL (D44): reuse of system tools chosen at install (setup.json, applied once at first start)
    sage_source: str = "auto"               # auto (Madalean's SageMath first, else the system's) | own | system
    tex_engine: str = "auto"                # auto (tectonic first, system TeX Live as fallback) | tectonic | system
    # S-AZ (D58): Madalean as an MCP server for clients of this computer (host-only switches, all off by default):
    # stdio (`madalean mcp serve`) and HTTP on 127.0.0.1 only; `sage_compute` (catalogue code only) needs its own switch
    mcp_server: bool = False
    mcp_server_http: bool = False
    mcp_server_sage: bool = False
    # S-BJ (D69, docs/ATTACK.md): « Attaque » — Left to Solve problems in the background. Off until the user starts it
    # (host only); Claude only within attack_usd_per_day (spend group « attack:<date> ») and the month cap; posting notes
    # to the site's teams is outward, so it has its own switch, off by default
    attack_enabled: bool = False
    attack_kinds: list = field(default_factory=lambda: ["known", "counterexample", "open"])
    attack_usd_per_day: float = 5.0
    attack_parallel: int = 2
    attack_max_difficulty_open: int = 40
    attack_post_notes: bool = False
    attack_download_max_gb: float = 0.0      # the user's consent to download the workspace (and updates up to this size)
    server: ServerSettings = field(default_factory=ServerSettings)
    sampling: SamplingSettings = field(default_factory=SamplingSettings)


def _from_dict(cls, data: dict):
    kwargs = {}
    names = {f.name: f for f in fields(cls)}
    for k, v in (data or {}).items():
        if k not in names:
            continue
        default = getattr(cls(), k)
        if hasattr(default, "__dataclass_fields__") and isinstance(v, dict):
            kwargs[k] = _from_dict(type(default), v)
        elif isinstance(default, bool):
            kwargs[k] = bool(v)
        elif isinstance(default, dict):
            if isinstance(v, dict):
                kwargs[k] = {str(a): b for a, b in v.items() if isinstance(b, (str, int, float, bool))}
        elif isinstance(default, list):
            if isinstance(v, list):
                kwargs[k] = [x for x in v if isinstance(x, (str, int, float))]
        elif isinstance(default, (int, float, str)) and isinstance(v, (int, float, str)):
            try:
                kwargs[k] = type(default)(v)
            except (TypeError, ValueError):
                pass
    return cls(**kwargs)


def atomic_write_text(path: Path, text: str) -> None:
    """Write via temp file + fsync + rename so a crash never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path) -> tuple[dict, bool]:
    """Return (data, was_corrupt). A corrupt file is kept aside as *.corrupt-<ts>."""
    try:
        return json.loads(path.read_text(encoding="utf-8")), False
    except FileNotFoundError:
        return {}, False
    except (OSError, ValueError):
        try:
            path.rename(path.with_name(f"{path.name}.corrupt-{int(time.time())}"))
        except OSError:
            pass
        return {}, True


def publish_preferences(s: Settings) -> None:
    """Tool preferences read by modules without a context (export, Sage bridge): madalean.deps.preference()."""
    deps.set_preferences(sage_source=s.sage_source, tex_engine=s.tex_engine)


def load_settings() -> tuple[Settings, bool]:
    data, corrupt = read_json(SETTINGS_FILE)
    s = _from_dict(Settings, data)
    publish_preferences(s)
    return s, corrupt


def save_settings(s: Settings) -> None:
    atomic_write_text(SETTINGS_FILE, json.dumps(asdict(s), indent=2, ensure_ascii=False))
    publish_preferences(s)


def load_session() -> dict:
    return read_json(SESSION_FILE)[0]


def save_session(data: dict) -> None:
    atomic_write_text(SESSION_FILE, json.dumps(data, indent=1, ensure_ascii=False))


def tilde(p: Path | str) -> str:
    """Display form of a path: ~/… instead of the full home directory."""
    s = str(p)
    h = str(HOME)
    return "~" + s[len(h):] if s == h or s.startswith(h + "/") else s


def ensure_dirs() -> None:
    for d in (CONFIG_DIR, LOG_DIR, CACHE_DIR, CACHE_DIR / "tmp", MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)
