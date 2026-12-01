"""
# llm_wrapper.py -- THE APPROVED LLM CALLING METHOD

## Copy provenance

Copied 2026-10-27 from C:\\sgf_pipeline\\legacy_code\\llm_wrapper.py into this scripts\\ folder
at the owner's instruction: "we have llm_wrapper.py which will show my approved llm calling
method. It gets the key from environment. use THAT to make all llm calls. but, copy it to our
scripts folder for the new code we are building."

Every LLM call in new code MUST go through this file. Do not import an LLM SDK directly and do
not write a second HTTP client. Invoke this script as a subprocess with --in-file/--out-file.

## Credential resolution (IMPORTANT -- read before debugging an auth error)

The key is resolved by `_load_mercury_key()` in this order:
  1. env MERCURY_KEY
  2. env OPENROUTER_KEY / OPENROUTER_API_KEY
  3. Windows registry HKCU then HKLM -> SOFTWARE\\MercuryLabs -> MERCURY_KEY

On this machine the environment variables are NOT set and the credential lives in the registry.
Before WP-KEY (2026-10-27) the `call_openrouter` path checked the module-level env-only constant,
so every default call died with "OPENROUTER_KEY missing or placeholder" while the registry key sat
there working. `call_openrouter` now resolves through `_load_mercury_key()` like `call_mercury`
does. If you see that error again, check the registry before assuming the key is bad.

## Approved model

    deepseek/deepseek-v4.1-flash-1017  (deepseek/deepseek-v4.1-flash-1017 on OpenRouter)

The owner approved ONLY cheap models. Do not substitute a premium model. The default model
constant in this file is deepseek/deepseek-v4.1-flash-1017 -- switched 2026-12-01 on the
owner's call: newer, cheaper, faster and more capable than deepseek-v4-flash, which it
replaces.

## Purpose

Single-file CLI wrapper for calling LLMs. Supports OpenRouter (cloud) and Ollama (local). Handles HTTP requests, retries, and output files. Callers never import LLM libraries directly -- they invoke this script via subprocess with input/output file paths.

## Quick Start

python llm_wrapper.py --in-file prompt.txt --out-file response.txt

## File Locations & Naming

All prompt/response files go in ./temp/. Use this exact pattern:

YYYYMMDD-hhmmssMMM_XXXXXX_prompt.txt
YYYYMMDD-hhmmssMMM_XXXXXX_response.txt

- MMM = milliseconds (3 digits, zero-padded)
- XXXXXX = random hex (secrets.token_hex(3))
- Both files share the same timestamp + hex (matched pair)

Example:
./temp/20260805-143012456_a1b2c3_prompt.txt
./temp/20260805-143012456_a1b2c3_response.txt

## Response Parsing

The LLM must return content inside <answer> tags. The caller extracts via:

start = response.find("<answer>") + len("<answer>")
end   = response.find("</answer>", start)
answer = response[start:end]

Optional <comments>...</comments> tags for notes. Parser ignores them.

## Forbidden in LLM Output

- Markdown fences (```)
- JSON
- Emojis, emoticons, kaomoji
- Unicode math symbols (U+2265 >=, U+2192 ->, U+2248 ~=)
- Tabs, carriage returns, zero-width spaces, BOM

## Recommended Prompt Structure

A well-structured prompt reduces confusion. Follow this layout when writing prompts. Each section is a labeled block, in this order:

1. <system> -- Set the AI's role.
2. <big_picture> -- Explain the overall project context.
3. <small_picture> -- Describe this specific task (no details yet).
4. <context> -- Provide background, input data, existing code.
5. <coding_specifications> -- The full coding standards from your guidelines.
6. <pre_built_files> -- List files that already exist and must NOT be re-created.
7. <rules> -- List the task-specific constraints.
8. <task> -- Give the detailed assignment.
9. <output_format> -- Specify required output format (include the template from the Universal Format Protocol).
10. <sample> -- Show a concrete example. Warn it is only an example. (Optional but encouraged.)
11. <previous_attempt> -- Only for hill-climbing loops. Omit otherwise.
12. <advice_to_improve> -- Only if criticism from a previous review is available. Omit otherwise.
13. <reminder> -- Final reminder (use the template from the Universal Format Protocol).

## Key Prompt Writing Rules

These rules prevent common failures. They are numbered 1-5 for clarity.

- Rule 1 -- Parser is source of truth. The LLM may use markdown fences despite instructions. Your code must handle both <answer> tags AND markdown fences. Prompts should still forbid fences, but be resilient.

- Rule 2 -- Use list/join pattern for prompts. Never use f-string triple quotes for templates longer than 5 lines. They break when the template contains quotes or triple-quote characters.

- Rule 3 -- Always declare pre-built files in a <pre_built_files> section. The LLM will try to re-create them if not warned. Currently pre-built: llm_wrapper.py, pipeline_exceptions.py, .pipeline_ignore, intelligence_patterns.md, coding_guidelines.txt.

- Rule 4 -- Handle None responses. Every LLM call site must check for None and handle gracefully (fallback, log, skip). An LLM timeout should not crash the pipeline.

- Rule 5 -- Every prompt is self-contained. Include coding specifications, pre-built files list, and all relevant context. Never assume the LLM remembers previous prompts.

## CLI Arguments

--in-file (--input-file, --in, --in_file)
    Required. Input prompt file.

--out-file (--output-file, --out, --out_file)
    Required. Output response file.

--source (--zone, --provider)
    Default: cloud. Options: cloud/openrouter/or, local/ollama/ol.

--temp (--temperature)
    Default: provider default. Number (0.1) or alias: very-low, low, medium, high, very-high.

--model
    Default: global setting. Override model name.

--thinking (--extended-thinking, --with-thinking)
    Default: OFF (thinking disabled). 3×5's tasks (classification, entity
    review, NER review) only need the ANSWER, not the reasoning trace — so
    extended thinking is DISABLED by default for speed.
    Pass --thinking to ENABLE extended reasoning for models that support it
    (DeepSeek R1, GLM 5.3 with thinking, etc.). Warning: thinking mode can
    add 30-300 seconds per call — only enable if you need the reasoning
    output (e.g., debugging model behavior).

    Mechanism: when thinking is disabled (the default), the wrapper sends
    provider preferences to OpenRouter:
      {"provider": {"allow_fallbacks": false, "require_parameters": true}}
    which requests the base model WITHOUT extended reasoning.

--verbose (-v)
    Default: off. Enable status messages.
"""

import os

# =====================================================================
# GLOBAL SETTINGS -- EDIT THESE
# =====================================================================

OPENROUTER_URL   = "https://openrouter.ai/api/v1/chat/completions"  # direct to OpenRouter
OPENROUTER_KEY   = os.environ.get("OPENROUTER_KEY", "") or os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_MODEL = "deepseek/deepseek-v4.1-flash-1017"

# Mercury source -- historically Inception Labs' mercury-2.5, called THROUGH
# OpenRouter per owner directive (2026-09-18); the direct api.inceptionlabs.ai
# path is dead code. THE MODEL IS NOW AN ALIAS: inception/mercury-2.5 was
# withdrawn from OpenRouter (verified 2026-12-01 -- 0 of 469 listed models
# matched mercury|inception), so MERCURY_MODEL aliases OPENROUTER_MODEL and
# this source is a synonym for `cloud`. Owner decision 2026-12-01: point the
# mercury source at DeepSeek rather than retire it. The credential is an
# OpenRouter key: env MERCURY_KEY, env OPENROUTER_KEY/_API_KEY, or registry
# SOFTWARE\MercuryLabs\MERCURY_KEY -- never hardcoded, never printed.
#
# MODEL SWITCH 2026-09-29 (owner). Both directions were MEASURED on the
# official instrument -- 5 torture sentences, propose stage, same day:
#
#   inception/mercury-2.5             the default, paid
#   stealth/space-bunny-alpha        5/5 answered, 7 synapses, 289.9 s/call
#                                    (10.2s .. 882.1s). It WORKED. At ~290s a
#                                    call a 200-sentence slice is ~32 HOURS,
#                                    so the owner ruled it out as too slow.
#   google/gemma-4-26b-a4b-it:free   0/5 -- HTTP 429, free tier rate-limited
#                                    through all 4 retries
#   poolside/laguna-s-2.1:free       0/5 -- HTTP 404, "0 endpoints out of 1
#                                    requested are available": no such endpoint
#
# The two free alternatives are not "slower", they are NON-FUNCTIONAL, so
# Mercury stays. The free tier is a smoke-test fallback, not a way to run a
# slice. To switch TO a free model: comment the line below and uncomment one
# of the SPACE_BUNNY lines. Nothing else moves -- same endpoint, same
# credential path.
#
MERCURY_MODEL = OPENROUTER_MODEL   # alias, 2026-12-01: mercury-2.5 retired from OpenRouter
# SPACE_BUNNY_MODEL = "stealth/space-bunny-alpha"
MERCURY_URL   = "https://openrouter.ai/api/v1/chat/completions"
# The constant KEEPS its historical name because what identifies the call
# path is the CREDENTIAL, not the vendor: `call_mercury` is the registry-key
# OpenRouter path, and env OPENROUTER_* is unset on this machine. Renaming it
# would churn two call sites for no gain; what matters is that the routing
# below is driven by REACHABILITY, not by the model id happening to contain
# the word "mercury".
MERCURY_KEY   = os.environ.get("MERCURY_KEY", "")

#: Models that were ever the DEFAULT, kept so a switch back is a one-line
#: uncomment and so `uses_registry_key` keeps answering for them.
#:
#: THE LIST IS NOT THE ROUTING RULE, and it was briefly mistaken for one. The
#: first version routed by membership, so any model not named here fell
#: through to `call_openrouter` and died on
#: `OPENROUTER_KEY missing or placeholder` -- measured 0/5 answered on
#: `google/gemma-4-26b-a4b-it:free` and `poolside/laguna-s-2.1:free`, for no
#: reason to do with those models being wrong.
#:
#: The truth: the model is a PAYLOAD parameter and the credential is a
#: CREDENTIAL, and the two are unrelated. `_load_mercury_key()` already
#: resolves env MERCURY_KEY, then env OPENROUTER_KEY/_API_KEY, then the
#: Windows registry -- so the registry-key path authenticates ANY OpenRouter
#: model. On this machine it is the only credential that works, so there is
#: exactly ONE OpenRouter path and the model name never decides it.
REGISTRY_KEY_MODELS = frozenset({
    "inception/mercury-2.5",
    "stealth/space-bunny-alpha",
    "google/gemma-4-26b-a4b-it:free",
    "poolside/laguna-s-2.1:free",
})


def uses_registry_key(model: str) -> bool:
    """True when `model` can be reached at all on this machine.

    Answer is YES for any OpenRouter model id, because the registry key
    authenticates all of them. It is a reachability question, not a
    preference: the alternative path needs OPENROUTER_KEY in env, which is
    unset here, so saying "no" is not a slower route -- it is a raised
    exception.
    """
    if not model:
        return False
    # Ollama/llama.cpp ids are local and are never OpenRouter cloud models.
    if "/" not in model:
        return False
    return True

def _load_mercury_key() -> str:
    """env MERCURY_KEY, else env OPENROUTER_KEY/_API_KEY, else Windows
    registry (HKCU then HKLM). Placeholder values are ignored."""
    if MERCURY_KEY and "YOUR" not in MERCURY_KEY.upper() \
            and not MERCURY_KEY.startswith("["):
        return MERCURY_KEY
    for env_name in ("OPENROUTER_KEY", "OPENROUTER_API_KEY"):
        val = os.environ.get(env_name, "")
        if val and "YOUR" not in val.upper() and not val.startswith("["):
            return val
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\MercuryLabs") as k:
                    val, _ = winreg.QueryValueEx(k, "MERCURY_KEY")
                    if val and "YOUR" not in val and not val.startswith("["):
                        return val
            except OSError:
                continue
    except ImportError:
        pass
    return ""

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
OLLAMA_MODEL = "qwen3:8b"

# llama.cpp llama-server (OpenAI-compatible). Runs the local Qwen model the
# owner uses for this project (see DESIGN_prose_to_sql.md). No API key needed.
QWEN_URL   = "http://127.0.0.1:8080/v1/chat/completions"
QWEN_MODEL = "qwen3.8-27b"

DEFAULT_SOURCE = "cloud"        # "cloud", "local", "mercury", or "qwen"
DEFAULT_TIMEOUT = 300           # seconds per request
MAX_RETRIES = 3                 # total attempts (simple linear retry)
RETRY_DELAY = 2                 # seconds between retries
# D13/D19 history: 16,384 truncated FX9's burst (51,466 chars), 32,768 truncated stage
# 06 (113,511 ≈ 33k tokens), so the CEILING went to 65,536 — which then exposed an
# EXTERNAL wall (D19, measured mid-baseline): "requested up to 65536 tokens, but can
# only afford 61889" — the OpenRouter key's per-request credit ceiling, falling as the
# run burned credit. A 64k request rejected costs every stage its chain even though
# small stages never needed 64k. RESOLUTION: per-call scoping — default 16,384 (the
# original, always-affordable value); only the measured-big callers opt up via
# --max-tokens (stage 04: 32,768; stage 06: 65,536). The provider's affordability
# number is per-request, so a small cap stays affordable at any credit level.
MAX_TOKENS = 65536              # ceiling; opt-in via --max-tokens
VERBOSE = False                 # set True to see status messages (--verbose flag)

# =====================================================================
# TEMPERATURE PARSING (PUBLIC)
# =====================================================================

TEMP_ALIASES = {
    "very-low": 0.1, "very_low": 0.1, "vl": 0.1,
    "low": 0.3, "l": 0.3,
    "medium": 0.5, "med": 0.5, "balanced": 0.5, "m": 0.5, "b": 0.5,
    "high": 0.7, "h": 0.7,
    "very-high": 0.9, "very_high": 0.9, "vh": 0.9,
}


def parse_temperature(val: str | None) -> float | None:
    """
    Convert CLI string to float.
    Returns None if not provided or if value is unrecognised (uses provider default).
    Accepts aliases (very-low, low, medium, balanced, high, very-high) or numeric strings.
    """
    if val is None:
        return None
    val = val.strip().lower()
    if val in TEMP_ALIASES:
        return TEMP_ALIASES[val]
    try:
        f = float(val)
        if 0.0 <= f <= 2.0:
            return f
    except ValueError:
        pass
    # Invalid value -- silently use provider default
    if VERBOSE:
        print(f"[WARNING] Invalid temperature '{val}', using provider default.", file=sys.stderr)
    return None


# =====================================================================
# SOURCE PARSING (PUBLIC)
# =====================================================================

def parse_source(val: str) -> str:
    """Normalise 'cloud'/'openrouter'/'or' -> 'cloud', 'local'/'ollama'/'ol' -> 'local',
    'mercury'/'inception'/'ml' -> 'mercury', 'qwen'/'local-openai'/'lc' -> 'qwen'."""
    v = val.strip().lower()
    if v in ("cloud", "openrouter", "or"):
        return "cloud"
    if v in ("local", "ollama", "ol"):
        return "local"
    if v in ("mercury", "inception", "ml"):
        return "mercury"
    if v in ("qwen", "local-openai", "lc", "llamacpp"):
        return "qwen"
    raise ValueError(f"Invalid source '{val}'. Use cloud/openrouter, local/ollama, mercury/inception, or qwen/llamacpp.")


# =====================================================================
# I/O & HTTP INTERNALS
# =====================================================================

import json
import os
import sys
import time
from pathlib import Path
import urllib.error
import urllib.request


def _read_text(path: str) -> str:
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _write_text(path: str, text: str) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def _post_json(url: str, payload: dict, headers: dict, timeout: int) -> str:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


class _TransientProviderError(RuntimeError):
    """HTTP 200, but the body is an error or carries no usable content.

    Raised by the extractors, never by the HTTP layer. It gets its own,
    larger retry budget, because a 200 with `{"error": {"code":
    "PI_AI_ERROR", "message": "Provider returned an empty response"}}` is a
    provider hiccup dressed as a success and the entire remedy is to ask
    again. Owner directive 2026-09-29.
    """


#: Attempts for a 200-OK-but-empty body, vs MAX_RETRIES for HTTP errors.
#: Larger on purpose: nothing about an empty response is deterministic, so
#: the only lever is asking again, and these are cheap on a free tier.
EMPTY_RESPONSE_RETRIES = 4


#: S64 token/dollar budget: accumulated `usage` from the last responses.
#: Additive; `reset_usage()` starts a fresh window (the caller scopes it to
#: one compile). Never affects returned content.
LAST_USAGE = {"prompt": 0, "completion": 0, "calls": 0}


def reset_usage() -> dict:
    """Reset and return the accumulated token usage (S64 budget window)."""
    global LAST_USAGE
    prev = dict(LAST_USAGE)
    LAST_USAGE = {"prompt": 0, "completion": 0, "calls": 0}
    return prev


def _extract_openrouter(raw: str) -> str:
    """Assistant text from an OpenRouter-shaped body, or RAISE.

    It used to be `data.get("choices", [{}])[0].get("message", {}).get(
    "content", "")`, which returns "" for every malformed body -- and "" is
    indistinguishable from a successful empty answer to every caller
    downstream. A silent empty pass scored as a pass is the defect class S22
    measured on the pipeline; the same shape here would have turned a
    provider outage into "the model declined to answer", which is a claim
    nobody checked and nobody can check after the fact.

    S64 side effect: the body's `usage` (prompt/completion tokens) is
    ACCUMULATED into `LAST_USAGE` so a caller can record token counts on
    compile_run (the budget column the ticket asks for). It is additive and
    never affects the returned content.
    """
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise _TransientProviderError(f"unparseable body: {e}") from e
    # S64: capture token usage (if the provider reported it)
    usage = data.get("usage")
    if isinstance(usage, dict):
        try:
            LAST_USAGE["prompt"] += int(usage.get("prompt_tokens") or 0)
            LAST_USAGE["completion"] += int(usage.get("completion_tokens")
                                            or 0)
            LAST_USAGE["calls"] += 1
        except (TypeError, ValueError):
            pass
    err = data.get("error")
    if err:
        code = (err.get("code") or err.get("type") or "unknown")
        raise _TransientProviderError(
            f"provider error {code}: {err.get('message', err)}")
    choices = data.get("choices") or []
    if not choices:
        raise _TransientProviderError("200 OK with no choices")
    content = (choices[0].get("message") or {}).get("content")
    if content is None or not str(content).strip():
        # A refusal/finish_reason is a REAL answer and must pass through; an
        # empty body is not. Only the empty case is retried.
        raise _TransientProviderError(
            "200 OK with empty content (finish_reason=%r)"
            % (choices[0].get("finish_reason"),))
    return content


def _extract_ollama(raw: str) -> str:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise _TransientProviderError(f"unparseable body: {e}") from e
    text = data.get("response")
    if not str(text or "").strip():
        raise _TransientProviderError("200 OK with empty response")
    return text


def _call_with_retry(url: str, payload: dict, headers: dict, timeout: int,
                     extract=None) -> str:
    """Retry on 429/5xx/net errors AND on a 200-OK-but-useless body.

    The second case is the one that bit us. OpenRouter reports upstream
    provider failures INSIDE a 200 response, so an HTTP-status-only retry
    never sees them -- the request "succeeds" and yields an empty string.
    Empty responses get EMPTY_RESPONSE_RETRIES attempts, HTTP errors get
    MAX_RETRIES; both sleep RETRY_DELAY.
    """
    last_err = ""
    total = max(MAX_RETRIES, EMPTY_RESPONSE_RETRIES if extract else 0)
    for attempt in range(total):
        try:
            raw = _post_json(url, payload, headers, timeout)
            if extract is None:
                return raw
            try:
                return extract(raw)
            except _TransientProviderError as e:
                last_err = f"Transient provider: {e}"
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}: {e.read().decode('utf-8', errors='replace')}"
            if e.code not in (429, 500, 502, 503, 504):
                raise RuntimeError(last_err)
        except urllib.error.URLError as e:
            last_err = f"Network: {e.reason}"
        except Exception as e:
            last_err = f"Unexpected: {e}"
        if attempt < total - 1:
            if VERBOSE and last_err:
                print(f"   retry {attempt + 1}/{total}: {last_err}",
                      file=sys.stderr)
            time.sleep(RETRY_DELAY)
    raise RuntimeError(f"Failed after {total} attempts. Last error: {last_err}")


# =====================================================================
# PROVIDER IMPLEMENTATIONS (PUBLIC)
# =====================================================================

def call_openrouter(prompt: str, model: str, temp: float | None,
                    no_thinking: bool = False, max_tokens: int = 16384) -> str:
    """Call OpenRouter Chat Completions API. Returns assistant message content.

    WP-KEY (2026-10-27). The credential is resolved through `_load_mercury_key()`, NOT the
    module-level `OPENROUTER_KEY` constant. The constant reads env only (line 119), and on
    this machine the env vars are unset while the credential lives in registry
    SOFTWARE\\MercuryLabs\\MERCURY_KEY. The old check here tested the constant, so every
    `--source cloud` call died with "OPENROUTER_KEY missing or placeholder" even though the
    registry key was present and working. The registry-key path (`call_mercury`) authenticated
    fine, which is why the bug looked like a model problem and was not one: the credential and
    the model are unrelated, as the comment at line 152 already says. This function now
    resolves the key the same way `call_mercury` does, so `cloud` works without env vars set.
    """
    key = _load_mercury_key()
    if not key or "YOUR" in key.upper():
        raise RuntimeError(
            "No OpenRouter credential. Set env OPENROUTER_KEY/OPENROUTER_API_KEY/MERCURY_KEY, "
            "or add registry SOFTWARE\\MercuryLabs\\MERCURY_KEY.")

    messages = [{"role": "user", "content": prompt}]

    payload = {"model": model, "messages": messages, "max_tokens": max_tokens}
    if temp is not None:
        payload["temperature"] = temp
    if no_thinking:
        # Disable extended thinking/reasoning mode by telling OpenRouter to
        # use the base model without fallbacks. This skips the 30-300s
        # internal reasoning phase for DeepSeek, GLM, and similar models.
        payload["provider"] = {"allow_fallbacks": False, "require_parameters": True}
        # WP-THINK (2026-10-28). The provider-routing block above does NOT stop a
        # reasoning model from reasoning — it only constrains WHERE the request is routed.
        # Measured: deepseek-v4.1-flash-1017 on the stage-04 burst prompt burned all 16,384
        # max_tokens on internal reasoning and returned "200 OK with empty content
        # (finish_reason='length')" four times in a row (1,232s total). The wrapper's own
        # docs promise thinking is DISABLED by default; that promise was not implemented for
        # models that default to reasoning. effort="none" enforces it on OpenRouter's side.
        payload["reasoning"] = {"effort": "none"}

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/local-llm-wrapper",
        "X-Title": "Local LLM Wrapper",
    }

    return _call_with_retry(OPENROUTER_URL, payload, headers, DEFAULT_TIMEOUT,
                            _extract_openrouter)


def call_mercury(prompt: str, model: str, temp: float | None,
                 max_tokens: int = 16384) -> str:
    """Call a REGISTRY-KEY model THROUGH OpenRouter.

    The name is historical. What this function actually is: the
    OpenRouter chat-completions endpoint authenticated with the credential
    from `_load_mercury_key()` (env MERCURY_KEY, env OPENROUTER_*, or
    registry SOFTWARE\\MercuryLabs). Owner directive 2026-09-18: the direct
    api.inceptionlabs.ai path is dead code. The model behind it is
    MERCURY_MODEL, which since 2026-12-01 aliases OPENROUTER_MODEL because
    inception/mercury-2.5 was withdrawn from OpenRouter (the space-bunny
    experiment of 2026-09-29 was measured, rejected and reverted in
    753439b). This source is therefore a synonym for `cloud`, and the
    function returns the assistant message content."""
    key = _load_mercury_key()
    if not key:
        raise RuntimeError("Registry-key model credential missing (env "
                           "MERCURY_KEY/OPENROUTER_KEY or registry "
                           "SOFTWARE\\MercuryLabs).")

    payload = {"model": model or MERCURY_MODEL,
               "max_tokens": max_tokens,
               "messages": [{"role": "user", "content": prompt}]}
    if temp is not None:
        payload["temperature"] = temp

    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json",
               "HTTP-Referer": "https://github.com/local-llm-wrapper",
               "X-Title": "Local LLM Wrapper"}
    return _call_with_retry(MERCURY_URL, payload, headers, DEFAULT_TIMEOUT,
                            _extract_openrouter)


def call_ollama(prompt: str, model: str, temp: float | None,
                max_tokens: int = 16384) -> str:
    """Call Ollama /api/generate. Returns response text."""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "30m",
        "options": {"num_predict": max_tokens}
    }
    if temp is not None:
        payload["options"]["temperature"] = temp

    headers = {"Content-Type": "application/json"}
    raw = _call_with_retry(OLLAMA_URL, payload, headers, DEFAULT_TIMEOUT,
                           _extract_ollama)
    data = json.loads(raw)
    return data.get("response") or data.get("message", {}).get("content", "")


def call_qwen(prompt: str, model: str, temp: float | None,
              no_thinking: bool = False, max_tokens: int = 16384) -> str:
    """Call llama.cpp llama-server (OpenAI-compatible /v1/chat/completions) for the
    local Qwen model. No API key. Same request shape as OpenRouter minus auth.
    Returns assistant message content."""
    messages = [{"role": "user", "content": prompt}]
    payload = {"model": model or QWEN_MODEL, "messages": messages, "max_tokens": max_tokens}
    if temp is not None:
        payload["temperature"] = temp
    # llama.cpp honours an optional 'reasoning'/'think' flag; owner runs with
    # --reasoning off by default, so we do not force thinking on.

    headers = {"Content-Type": "application/json"}
    raw = _call_with_retry(QWEN_URL, payload, headers, DEFAULT_TIMEOUT,
                           _extract_openrouter)
    data = json.loads(raw)
    return data.get("choices", [{}])[0].get("message", {}).get("content", "")


# =====================================================================
# CLI ENTRYPOINT
# =====================================================================

import argparse


class CleanArgParser(argparse.ArgumentParser):
    """Override error method to show only primary option names."""
    def error(self, message):
        if "the following arguments are required" in message:
            print(f"usage: {self.prog} [-h] --in-file IN_FILE --out-file OUT_FILE [--source SOURCE] [--temp TEMP] [--model MODEL] [--verbose]", file=sys.stderr)
            print(f"{self.prog}: error: the following arguments are required: --in-file, --out-file", file=sys.stderr)
        else:
            super().error(message)
        sys.exit(2)


def main():
    global VERBOSE

    parser = CleanArgParser(
        description="Single-file LLM Wrapper (OpenRouter + Ollama)",
        usage="llm_wrapper.py [-h] --in-file IN_FILE --out-file OUT_FILE [--source SOURCE] [--temp TEMP] [--model MODEL] [--verbose]",
        formatter_class=argparse.RawTextHelpFormatter
    )

    # Required -- only primary alias in help text, but all aliases accepted
    parser.add_argument("--in-file", "--input-file", "--in", "--input_file", "--in_file",
                        required=True, dest="in_file",
                        help="Input prompt file (aliases: --input-file, --in, --in_file)")
    parser.add_argument("--out-file", "--output-file", "--out", "--output_file", "--out_file",
                        required=True, dest="out_file",
                        help="Output response file (aliases: --output-file, --out, --out_file)")

    # Optional
    parser.add_argument("--source", "--zone", "--provider",
                        default=DEFAULT_SOURCE, dest="source",
                        help=f"Source: cloud/openrouter or local/ollama (default: {DEFAULT_SOURCE})")
    parser.add_argument("--temp", "--temperature",
                        default=None, dest="temp",
                        help="Temperature: number (0.1) or alias (very-low, low, medium, high, very-high).\n"
                             "Invalid values silently use provider default. Omit for provider default.")
    parser.add_argument("--model",
                        default=None, dest="model",
                        help="Override model name (default: global setting for source)")
    parser.add_argument("--max-tokens",
                        type=int, default=16384, dest="max_tokens",
                        help="Completion cap for THIS request (default 16384 — the "
                             "always-affordable value; D19: OpenRouter rejects over-"
                             "sized caps against the key's credit ceiling even when "
                             "the answer would have been small). Callers that measured "
                             "a real need opt up (stage 04: 32768, stage 06: 65536).")
    parser.add_argument("--thinking", "--extended-thinking", "--with-thinking",
                        action="store_false", dest="no_thinking",
                        help="ENABLE extended thinking/reasoning mode (DEFAULT: OFF). "
                             "3×5's tasks only need the answer, not the reasoning trace, "
                             "so thinking is disabled by default for speed. Pass --thinking "
                             "to turn it ON for models that support it (DeepSeek R1, GLM 5.3). "
                             "Warning: thinking can add 30-300s per call.")
    parser.add_argument("--verbose", "-v",
                        action="store_true", dest="verbose",
                        help="Enable status messages (off by default)")

    args = parser.parse_args()
    if args.verbose:
        VERBOSE = True

    # Resolve settings
    try:
        source = parse_source(args.source)
        temperature = parse_temperature(args.temp)
        model = args.model or (OPENROUTER_MODEL if source == "cloud"
                               else OLLAMA_MODEL if source == "local"
                               else QWEN_MODEL if source == "qwen"
                               else MERCURY_MODEL)
        no_thinking = args.no_thinking if args.no_thinking is not None else True
    except ValueError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    # Load prompt
    try:
        prompt = _read_text(args.in_file)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    # Dispatch
    if VERBOSE:
        print(f"-> Calling [{source.upper()}] model: {model} | temp: {temperature if temperature is not None else 'provider-default'}", file=sys.stderr)
    try:
        if source == "cloud":
            response = call_openrouter(prompt, model, temperature, no_thinking,
                                       args.max_tokens)
        elif source == "qwen":
            response = call_qwen(prompt, model, temperature, no_thinking,
                                 args.max_tokens)
        elif source == "mercury":
            response = call_mercury(prompt, model, temperature, args.max_tokens)
        else:
            response = call_ollama(prompt, model, temperature, args.max_tokens)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)

    # Save
    _write_text(args.out_file, response or "")
    if VERBOSE:
        print(f"Written to {args.out_file}", file=sys.stderr)


if __name__ == "__main__":
    main()
