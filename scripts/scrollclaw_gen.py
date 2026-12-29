#!/usr/bin/env python3
"""ScrollClaw generation core (Python 3.9+, stdlib only).

Every paid call in ScrollClaw goes through this file:

    aroll     A-roll talking-head clip (image-to-video, native audio)
    broll     B-roll clip (visual-only by default)
    image     First frame / still (Nano Banana on Replicate)
    sts       ElevenLabs speech-to-speech (voice unify)
    tts       ElevenLabs text-to-speech (faceless voiceover)
    estimate  Price a job (or the whole registry) from models.json. $0.
    validate-registry   Check models.json against models.schema.json. $0.
    check-models        --offline (default) or --online endpoint check. $0.

Spend gate (default on): every paid subcommand prints a JSON estimate and
exits 3 without any network call unless --max-usd N is given and the estimate
is <= N. --dry-run prints the request payload (images redacted) and exits 0.

Exit codes: 0 ok, 1 generation/download failed, 2 usage or config error
(including sunset models and missing keys), 3 spend gate or budget,
4 model not available, 130 interrupted.

There is no silent fallback. --fallback-model ID is honored only when the
first submit was rejected (no request id, so nothing was billed).
"""
from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import re
import shutil
import tempfile
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
REGISTRY_PATH = SKILL_DIR / "models.json"
SCHEMA_PATH = SKILL_DIR / "models.schema.json"
VERSION = "2.1.0"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_SPEND = 3
EXIT_UNAVAILABLE = 4
EXIT_INTERRUPTED = 130

FAL_DATA_URI_MAX = 10 * 1024 * 1024
DEFAULT_BUDGET_USD = 25.0
KEY_ENV = {"fal": "FAL_KEY", "replicate": "REPLICATE_API_TOKEN", "elevenlabs": "ELEVENLABS_API_KEY"}
VIDEO_STEPS = ("aroll", "broll")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class GenError(Exception):
    code = EXIT_FAILED


class UsageError(GenError):
    code = EXIT_USAGE


class SpendGateError(GenError):
    code = EXIT_SPEND


class UnavailableError(GenError):
    code = EXIT_UNAVAILABLE


class SubmitError(GenError):
    """The provider rejected the submit. No request id, so nothing was billed."""


class JobFailed(GenError):
    pass


class JobTimeout(GenError):
    pass


class DownloadError(GenError):
    pass


class Interrupted(Exception):
    pass


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def eprint(*parts: object) -> None:
    print(*parts, file=sys.stderr, flush=True)


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def env_url(name: str, default: str) -> str:
    return (os.environ.get(name) or default).rstrip("/")


def fal_queue_base() -> str:
    return env_url("SCROLLCLAW_FAL_QUEUE_BASE", "https://queue.fal.run")


def fal_schema_url() -> str:
    return env_url("SCROLLCLAW_FAL_SCHEMA_URL", "https://fal.ai/api/openapi/queue/openapi.json")


def replicate_base() -> str:
    return env_url("SCROLLCLAW_REPLICATE_BASE", "https://api.replicate.com/v1")


def replicate_web_base() -> str:
    return env_url("SCROLLCLAW_REPLICATE_WEB_BASE", "https://replicate.com")


def elevenlabs_base() -> str:
    return env_url("SCROLLCLAW_ELEVENLABS_BASE", "https://api.elevenlabs.io")


def elevenlabs_docs_url() -> str:
    return env_url("SCROLLCLAW_ELEVENLABS_DOCS_URL", "https://elevenlabs.io/docs/overview/models")


def load_dotenv() -> None:
    """Load KEY=VALUE lines from ./.env, then <skill>/.env. Never overrides the shell."""
    if os.environ.get("SCROLLCLAW_NO_DOTENV"):
        return
    for candidate in (Path.cwd() / ".env", SKILL_DIR / ".env"):
        if not candidate.is_file():
            continue
        try:
            lines = candidate.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for raw in lines:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key) and key not in os.environ:
                os.environ[key] = value


def workspace_dir() -> Path:
    return Path(os.environ.get("SCROLLCLAW_WORKSPACE") or (Path.cwd() / "workspace"))


def fmt_usd(value: float | None) -> str:
    return "unknown" if value is None else f"${value:.2f}"


# ---------------------------------------------------------------------------
# Transport (real urllib). Tests point the *_BASE env vars at a local fake.
# ---------------------------------------------------------------------------

class Response:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.body = body or b""

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    def snippet(self, limit: int = 300) -> str:
        return self.body[:limit].decode("utf-8", "replace").strip()


class TransportError(Exception):
    pass


class Transport:
    user_agent = f"scrollclaw/{VERSION}"

    def request(self, method: str, url: str, headers: dict | None = None,
                data: bytes | None = None, timeout: float = 60) -> Response:
        hdrs = {"User-Agent": self.user_agent}
        hdrs.update(headers or {})
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return Response(resp.status, dict(resp.headers.items()), resp.read())
        except urllib.error.HTTPError as exc:
            try:
                body = exc.read()
            except Exception:  # pragma: no cover - defensive
                body = b""
            return Response(exc.code, dict(exc.headers.items()) if exc.headers else {}, body)
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as exc:
            raise TransportError(f"{method} {redact_url(url)}: {exc}") from exc


TRANSPORT: Transport = Transport()


def set_transport(transport: Transport) -> None:
    global TRANSPORT
    TRANSPORT = transport


def redact_url(url: str) -> str:
    return url if not url.startswith("data:") else "data:<redacted>"


def multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "scrollclaw-" + uuid.uuid4().hex
    out = bytearray()
    for name, value in fields.items():
        out += f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode()
    for name, (filename, content, ctype) in files.items():
        out += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n").encode()
        out += content + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def load_registry(path: str | os.PathLike | None = None) -> dict:
    p = Path(path or os.environ.get("SCROLLCLAW_MODELS") or REGISTRY_PATH)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UsageError(f"Cannot read model registry {p}: {exc}")


def mode_matches(entry_mode: str | None, mode: str | None) -> bool:
    return mode is None or entry_mode in (mode, "any")


def default_entry(reg: dict, step: str, mode: str | None, tier: str) -> dict:
    for entry in reg["models"]:
        if (entry["step"] == step and entry["tier"] == tier and entry["status"] == "active"
                and (mode is None or entry.get("mode") == mode)):
            return entry
    what = f"{step} {mode}" if mode else step
    if tier == "premium" and step == "aroll" and mode == "t2v":
        raise UsageError("There is no premium text-to-video A-roll. Premium A-roll (Kling 4.0) is image-to-video: pass --image.")
    raise UsageError(f"No active {tier} model for {what} in models.json.")


def lookup(reg: dict, model_id: str, step: str | None = None, mode: str | None = None) -> dict | None:
    matches = [e for e in reg["models"] if e["id"] == model_id or model_id in (e.get("aliases") or [])]
    if not matches:
        return None
    for pred in (lambda e: e["step"] == step and mode_matches(e.get("mode"), mode),
                 lambda e: e["step"] == step,
                 lambda e: True):
        for entry in matches:
            if pred(entry):
                return entry
    return matches[0]


def guess_provider(model_id: str) -> str:
    if model_id.startswith("eleven_"):
        return "elevenlabs"
    if model_id.startswith(("fal-ai/", "kling/", "bytedance/")):
        return "fal"
    return "replicate"


def resolve_model(reg: dict, step: str, mode: str | None, tier: str, model: str | None,
                  allow_unlisted: bool = False) -> dict:
    if not model:
        return default_entry(reg, step, mode, tier)
    entry = lookup(reg, model, step, mode)
    if entry is None:
        if not allow_unlisted:
            raise UsageError(f"{model} is not in models.json. Add it there (with fields, price, source) "
                             f"or pass --allow-unlisted-model to try it with the {step} standard field mapping.")
        base = default_entry(reg, step, mode, "standard")
        entry = dict(base)
        entry.update({"id": model, "tier": "override", "provider": guess_provider(model), "unlisted": True,
                      "label": f"{model} (unlisted)", "availability_probe": False,
                      "price": {"unit": base["price"]["unit"]}})
        eprint(f"warning: {model} is not in models.json; using the {base['id']} field mapping with an unknown price.")
        return entry
    if entry["status"] == "sunset":
        raise UsageError(entry.get("message") or f"{model} is sunset.")
    if entry["status"] == "deprecated":
        eprint("warning: " + (entry.get("message") or f"{model} is deprecated."))
    same_family = entry["step"] == step or (entry["step"] in VIDEO_STEPS and step in VIDEO_STEPS)
    if not same_family:
        raise UsageError(f"{model} is a {entry['step']} model, not {step}.")
    if mode and not mode_matches(entry.get("mode"), mode):
        if mode == "t2v":
            raise UsageError(f"{model} is image-to-video: pass --image.")
        raise UsageError(f"{model} is text-to-video and cannot take --image.")
    return entry


# ---------------------------------------------------------------------------
# Field mapping and estimates
# ---------------------------------------------------------------------------

ASPECT_ALIASES = {"portrait": "9:16", "landscape": "16:9", "square": "1:1"}


def route_model(reg, step, mode, args):
    """Use the same ordered, capability-filtered route for estimates and jobs."""
    if args.model or args.tier != "auto" or mode == "t2v" or step not in (*VIDEO_STEPS, "image"):
        tier = "standard" if args.tier == "auto" else args.tier
        return resolve_model(reg, step, mode, tier, args.model, args.allow_unlisted_model)

    route = (getattr(args, "shot", None) if mode else None) or {"aroll": "speech", "broll": "cutaway", "image": "image"}[step]
    candidates = []
    for alias in reg["routes"][route]:
        entry = resolve_model(reg, step, mode, "standard", alias)
        fields = entry["fields"]
        duration = fields.get("duration")
        if duration and not duration["min"] <= args.seconds <= duration["max"]:
            continue
        aspect = ASPECT_ALIASES.get(args.aspect_ratio, args.aspect_ratio)
        if aspect and fields.get("aspect") and aspect not in fields["aspect"]["values"]:
            continue
        if args.resolution and args.resolution not in (fields.get("resolution") or {}).get("values", []):
            continue
        candidates.append(entry)
    if not candidates:
        raise UsageError("No compatible model for this duration, resolution and aspect ratio.")
    if getattr(args, "allow_fallback", False) and not args.fallback_model and len(candidates) > 1:
        args.fallback_model = candidates[1]["id"]
        eprint(f"Backup on rejection: {args.fallback_model}")
    return dict(candidates[0], tier="auto")


def snap_duration(spec: dict, seconds: float) -> tuple[object, int]:
    if "values" in spec:
        values = sorted(int(v) for v in spec["values"])
        best = min(values, key=lambda v: (abs(v - seconds), v))
    else:
        lo, hi = int(spec.get("min", 1)), int(spec.get("max", 3600))
        best = int(min(max(round(seconds), lo), hi))
    if abs(best - seconds) > 1e-9:
        eprint(f"warning: --seconds {seconds:g} is not valid for this model; using {best}s.")
    value: object = str(best) if spec.get("type") == "string" else int(best)
    return value, best


def price_rate(entry: dict, audio: bool, resolution: str | None) -> tuple[float | None, str]:
    price = entry.get("price") or {}
    unit = price.get("unit")
    if unit == "usd_per_second":
        if "by_resolution" in price:
            rate = price["by_resolution"].get(resolution or "")
            return rate, f"per second at {resolution}"
        key = "usd_per_second_audio" if audio else "usd_per_second_silent"
        return price.get(key), "per second " + ("with audio" if audio else "without audio")
    if unit == "usd_per_image":
        return price.get("usd_per_image"), "per image"
    if unit == "credits":
        return None, "ElevenLabs credits (no USD list price)"
    return None, "unknown"


def estimate_usd(entry: dict, seconds: float | None = None, audio: bool = False,
                 resolution: str | None = None, count: int = 1) -> tuple[float | None, str]:
    rate, basis = price_rate(entry, audio, resolution)
    if rate is None:
        return None, basis
    if (entry.get("price") or {}).get("unit") == "usd_per_second":
        return round(rate * float(seconds or 0) * count, 4), f"{seconds}s x ${rate}/s {basis}"
    return round(rate * count, 4), f"{count} x ${rate} {basis}"


def plan_video(entry: dict, step: str, prompt: str, image_ref: str | None, seconds: float,
               aspect: str | None, audio: bool, resolution: str | None) -> dict:
    fields = entry.get("fields") or {}
    payload: dict = {}
    if prompt:
        payload[fields.get("prompt", "prompt")] = prompt
    if image_ref is not None:
        if not fields.get("image"):
            raise UsageError(f"{entry['id']} does not take an input image.")
        payload[fields["image"]] = image_ref
    dur_spec = fields.get("duration") or {"name": "duration", "type": "int", "min": 1, "max": 60}
    dur_value, eff_seconds = snap_duration(dur_spec, seconds)
    payload[dur_spec.get("name", "duration")] = dur_value

    aspect_spec = fields.get("aspect")
    aspect = ASPECT_ALIASES.get(aspect or "", aspect)
    if aspect_spec:
        value = aspect or aspect_spec.get("default")
        if value is not None:
            allowed = aspect_spec.get("values")
            if allowed and value not in allowed:
                raise UsageError(f"--aspect-ratio {value} is not one of {', '.join(allowed)} for {entry['id']}.")
            payload[aspect_spec["name"]] = value
    elif aspect and image_ref is not None:
        eprint(f"note: {entry['id']} takes its aspect ratio from the start image; --aspect-ratio {aspect} is ignored.")

    res_spec = fields.get("resolution")
    eff_res = None
    if res_spec:
        eff_res = resolution or res_spec.get("default")
        if res_spec.get("values") and eff_res not in res_spec["values"]:
            raise UsageError(f"--resolution {eff_res} is not one of {', '.join(res_spec['values'])} for {entry['id']}.")
        payload[res_spec["name"]] = eff_res
    elif resolution:
        eprint(f"note: {entry['id']} has no resolution option; --resolution ignored.")

    audio_spec = fields.get("audio")
    eff_audio = bool(fields.get("audio_always"))
    if audio_spec:
        payload[audio_spec["name"]] = bool(audio)
        eff_audio = bool(audio)
    elif not eff_audio and audio and step == "aroll":
        eprint(f"note: {entry['id']} has no audio flag.")
    for key, value in (fields.get("static") or {}).items():
        payload[key] = value

    usd, basis = estimate_usd(entry, eff_seconds, eff_audio, eff_res)
    return {"payload": payload, "seconds": eff_seconds, "audio": eff_audio, "resolution": eff_res,
            "usd_estimate": usd, "price_basis": basis}


def plan_image(entry: dict, prompt: str, refs: list, aspect: str | None, resolution: str | None,
               output_format: str | None) -> dict:
    fields = entry.get("fields") or {}
    payload: dict = {fields.get("prompt", "prompt"): prompt}
    ref_spec = fields.get("references")
    if refs:
        if not ref_spec:
            raise UsageError(f"{entry['id']} does not take reference images.")
        if len(refs) > int(ref_spec.get("max", 14)):
            raise UsageError(f"{entry['id']} takes at most {ref_spec.get('max')} reference images.")
        payload[ref_spec["name"]] = list(refs)
    aspect_spec = fields.get("aspect")
    aspect = ASPECT_ALIASES.get(aspect or "", aspect)
    if aspect_spec:
        value = aspect or aspect_spec.get("default")
        if aspect_spec.get("values") and value not in aspect_spec["values"]:
            raise UsageError(f"--aspect-ratio {value} is not one of {', '.join(aspect_spec['values'])}.")
        payload[aspect_spec["name"]] = value
    res_spec = fields.get("resolution")
    if res_spec:
        value = resolution or res_spec.get("default")
        if res_spec.get("values") and value not in res_spec["values"]:
            raise UsageError(f"--resolution {value} is not one of {', '.join(res_spec['values'])}.")
        payload[res_spec["name"]] = value
    fmt_spec = fields.get("output_format")
    if fmt_spec:
        payload[fmt_spec["name"]] = output_format or fmt_spec.get("default", "png")
    usd, basis = estimate_usd(entry, count=1)
    return {"payload": payload, "seconds": None, "audio": None, "resolution": payload.get("resolution"),
            "usd_estimate": usd, "price_basis": basis}


def endpoint_for(entry: dict) -> str:
    if entry["provider"] == "fal":
        return f"{fal_queue_base()}/{entry['id']}"
    if entry["provider"] == "replicate":
        return f"{replicate_base()}/models/{entry['id']}/predictions"
    endpoint = (entry.get("fields") or {}).get("endpoint", "")
    return f"{elevenlabs_base()}{endpoint}"


def redact_payload(payload: dict) -> dict:
    def red(value):
        if isinstance(value, str) and value.startswith("data:"):
            return "<data URI redacted>"
        if isinstance(value, list):
            return [red(v) for v in value]
        return value
    return {k: red(v) for k, v in payload.items()}


# ---------------------------------------------------------------------------
# Ledger, budget and output log
# ---------------------------------------------------------------------------

def ledger_path(args) -> Path:
    if getattr(args, "ledger", None):
        return Path(args.ledger)
    campaign = getattr(args, "campaign", None)
    if campaign:
        if not re.match(r"^[A-Za-z0-9._-]+$", campaign) or campaign in (".", ".."):
            raise UsageError(f"Invalid --campaign slug: {campaign}")
        return workspace_dir() / "campaigns" / campaign / "spend-ledger.jsonl"
    if getattr(args, "log_file", None):
        return Path(args.log_file).parent / "spend-ledger.jsonl"
    return workspace_dir() / "spend-ledger.jsonl"


def ledger_rows(path: Path) -> list:
    rows = []
    if not path.is_file():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            eprint(f"warning: skipping unreadable ledger line in {path}")
    return rows


def ledger_spent(path: Path) -> float:
    total = 0.0
    for row in ledger_rows(path):
        if row.get("billable", True) is False:
            continue
        amount = row.get("usd_estimate")
        if amount is None:
            amount = row.get("usd_cap") or 0.0
        total += float(amount)
    return round(total, 4)


def ledger_append(path: Path, row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, sort_keys=True) + "\n")


def budget_usd(args) -> float:
    if getattr(args, "budget_usd", None) is not None:
        return float(args.budget_usd)
    raw = os.environ.get("SCROLLCLAW_BUDGET_USD")
    if raw:
        try:
            return float(raw)
        except ValueError:
            raise UsageError(f"SCROLLCLAW_BUDGET_USD is not a number: {raw}")
    return DEFAULT_BUDGET_USD


def append_output_log(path: str, label: str, model: str, seconds, provider: str, output: str, notes: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text("# Output Log\n\n| Timestamp | Label | Model | Seconds | Provider | Output | Notes |\n"
                     "|---|---|---|---|---|---|---|\n", encoding="utf-8")
    secs = "-" if seconds is None else str(seconds)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(f"| {now_iso()} | {label} | {model} | {secs} | {provider} | {output} | {notes} |\n")


def spend_gate(plan: dict, args, ledger: Path) -> float:
    """Return the amount charged against the budget, or raise SpendGateError."""
    est = plan["usd_estimate"]
    cap = getattr(args, "max_usd", None)
    if cap is None:
        raise SpendGateError("Spend gate: nothing was sent. Show the estimate above to the user, get a yes, "
                             "then re-run with --max-usd N (N >= the estimate). Use --dry-run to inspect the request.")
    if cap < 0:
        raise UsageError("--max-usd must be >= 0")
    if est is None:
        eprint(f"warning: no list price for this model ({plan['price_basis']}); --max-usd {cap:g} is treated "
               "as the cost cap and counted against the campaign budget.")
    elif est > cap + 1e-9:
        raise SpendGateError(f"Spend gate: estimate {fmt_usd(est)} is above --max-usd {cap:g}. Nothing was sent.")
    charge = est if est is not None else cap
    budget = budget_usd(args)
    spent = ledger_spent(ledger)
    if spent + charge > budget + 1e-9:
        remaining = max(budget - spent, 0.0)
        raise SpendGateError(f"Budget: this job ({fmt_usd(charge)}) would exceed the campaign budget "
                             f"{fmt_usd(budget)}. Spent so far {fmt_usd(spent)} per {ledger}; remaining "
                             f"{fmt_usd(remaining)}. Raise --budget-usd or SCROLLCLAW_BUDGET_USD to continue.")
    return charge


def require_key(provider: str) -> str:
    env = KEY_ENV[provider]
    value = os.environ.get(env, "")
    if not value:
        raise UsageError(f"{env} is not set (needed for {provider}). Add it to .env or export it.")
    return value


# ---------------------------------------------------------------------------
# Provider clients
# ---------------------------------------------------------------------------

def fal_headers() -> dict:
    return {"Authorization": f"Key {require_key('fal')}", "Content-Type": "application/json",
            "Accept": "application/json"}


def replicate_headers(json_body: bool = True) -> dict:
    hdrs = {"Authorization": f"Bearer {require_key('replicate')}", "Accept": "application/json"}
    if json_body:
        hdrs["Content-Type"] = "application/json"
    return hdrs


def probe_fal(entry: dict) -> None:
    url = f"{fal_schema_url()}?endpoint_id={urllib.parse.quote(entry['id'], safe='/')}"
    message = entry.get("unavailable_message") or f"{entry['id']} is not available on fal."
    try:
        resp = TRANSPORT.request("GET", url, timeout=30)
    except TransportError as exc:
        raise UnavailableError(f"{message} (availability probe failed: {exc})")
    ok = False
    if resp.status == 200:
        try:
            doc = resp.json()
            ok = any(p.rstrip("/") == "/" + entry["id"] for p in (doc.get("paths") or {}))
        except (ValueError, AttributeError):
            ok = False
    if not ok:
        raise UnavailableError(f"{message} (schema probe returned HTTP {resp.status})")


def file_to_data_uri(path: Path) -> str:
    size = path.stat().st_size
    if size > FAL_DATA_URI_MAX:
        raise UsageError(f"{path} is {size} bytes; fal data URIs are limited to 10 MB. Downscale it or pass an https URL.")
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    return f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode('ascii')}"


def replicate_upload(path: Path) -> str:
    mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    body, ctype = multipart({"content_type": mime}, {"content": (path.name, path.read_bytes(), mime)})
    hdrs = replicate_headers(json_body=False)
    hdrs["Content-Type"] = ctype
    try:
        resp = TRANSPORT.request("POST", f"{replicate_base()}/files", hdrs, body, timeout=120)
    except TransportError as exc:
        raise SubmitError(f"Replicate file upload failed: {exc}")
    if resp.status >= 400:
        raise SubmitError(f"Replicate file upload failed: HTTP {resp.status} {resp.snippet()}")
    try:
        url = resp.json()["urls"]["get"]
    except (ValueError, KeyError, TypeError):
        raise SubmitError(f"Replicate file upload returned no URL: {resp.snippet()}")
    return url


def is_remote(value: str) -> bool:
    return value.startswith(("http://", "https://", "data:"))


def prepare_image(provider: str, value: str, dry_run: bool) -> str:
    """Never send a raw local path: fal gets a data URI, Replicate gets an uploaded file URL."""
    if is_remote(value):
        return value
    path = Path(value).expanduser()
    if not path.is_file():
        raise UsageError(f"Image not found: {value}")
    if dry_run:
        how = "data URI" if provider == "fal" else "Replicate file upload"
        return f"<local file {path.name}, {path.stat().st_size} bytes, sent as {how}>"
    if provider == "fal":
        return file_to_data_uri(path)
    if provider == "replicate":
        return replicate_upload(path)
    raise UsageError(f"{provider} does not take image inputs.")


class Job:
    def __init__(self, provider: str, model_id: str, request_id: str, meta: dict):
        self.provider = provider
        self.model_id = model_id
        self.request_id = request_id
        self.meta = meta


def submit(entry: dict, payload: dict) -> Job:
    provider = entry["provider"]
    if provider == "fal":
        try:
            resp = TRANSPORT.request("POST", endpoint_for(entry), fal_headers(),
                                     json.dumps(payload).encode("utf-8"), timeout=120)
        except TransportError as exc:
            raise GenError(str(exc))
        if resp.status >= 500 or resp.status == 408:
            raise GenError(f"HTTP {resp.status}")
        if resp.status >= 400:
            raise SubmitError(f"fal rejected the submit: HTTP {resp.status} {resp.snippet()}")
        try:
            data = resp.json()
        except ValueError:
            raise GenError(f"fal returned a non-JSON submit response: {resp.snippet()}")
        rid = data.get("request_id")
        if not rid:
            raise GenError(f"fal returned no request_id: {resp.snippet()}")
        app = "/".join(entry["id"].split("/")[:2])
        base = f"{fal_queue_base()}/{app}/requests/{rid}"
        meta = {"status_url": data.get("status_url") or f"{base}/status",
                "response_url": data.get("response_url") or base,
                "cancel_url": data.get("cancel_url") or f"{base}/cancel"}
        return Job("fal", entry["id"], rid, meta)
    if provider == "replicate":
        try:
            resp = TRANSPORT.request("POST", endpoint_for(entry), replicate_headers(),
                                     json.dumps({"input": payload}).encode("utf-8"), timeout=120)
        except TransportError as exc:
            raise GenError(str(exc))
        if resp.status >= 500 or resp.status == 408:
            raise GenError(f"HTTP {resp.status}")
        if resp.status >= 400:
            raise SubmitError(f"Replicate rejected the submit: HTTP {resp.status} {resp.snippet()}")
        try:
            data = resp.json()
        except ValueError:
            raise GenError(f"Replicate returned a non-JSON submit response: {resp.snippet()}")
        pid = data.get("id")
        if not pid:
            raise GenError(f"Replicate returned no prediction id: {resp.snippet()}")
        urls = data.get("urls") or {}
        meta = {"get": urls.get("get") or f"{replicate_base()}/predictions/{pid}",
                "cancel": urls.get("cancel") or f"{replicate_base()}/predictions/{pid}/cancel",
                "initial": data}
        return Job("replicate", entry["id"], pid, meta)
    raise UsageError(f"Provider {provider} has no queue.")


def poll_json(url: str, headers: dict):
    try:
        resp = TRANSPORT.request("GET", url, headers, timeout=60)
    except TransportError as exc:
        eprint(f"  poll error (will retry): {exc}")
        return None
    if resp.status >= 500 or resp.status == 429:
        eprint(f"  poll HTTP {resp.status} (will retry)")
        return None
    if resp.status >= 400:
        raise JobFailed(f"status check failed: HTTP {resp.status} {resp.snippet()}")
    try:
        return resp.json()
    except ValueError:
        eprint("  poll returned non-JSON (will retry)")
        return None


def wait(job: Job, timeout: float, poll_interval: float) -> dict:
    deadline = time.monotonic() + timeout
    started = time.monotonic()
    while True:
        if job.provider == "fal":
            data = poll_json(job.meta["status_url"], fal_headers())
            if data is not None:
                status = str(data.get("status", "")).upper()
                if status == "COMPLETED":
                    if data.get("error"):
                        raise JobFailed(str(data.get("error")))
                    try:
                        resp = TRANSPORT.request("GET", job.meta["response_url"], fal_headers(), timeout=60)
                    except TransportError as exc:
                        raise JobFailed(f"could not fetch the result: {exc}")
                    if resp.status >= 400:
                        raise JobFailed(f"result fetch failed: HTTP {resp.status} {resp.snippet()}")
                    try:
                        return resp.json()
                    except ValueError:
                        raise JobFailed(f"result was not JSON: {resp.snippet()}")
                if status in ("FAILED", "ERROR", "CANCELLED", "CANCELED"):
                    raise JobFailed(str(data.get("error") or status))
                eprint(f"  {status or 'UNKNOWN'} ({int(time.monotonic() - started)}s)")
        else:
            data = poll_json(job.meta["get"], replicate_headers())
            if data is not None:
                status = str(data.get("status", ""))
                if status == "succeeded":
                    return data
                if status in ("failed", "canceled"):
                    raise JobFailed(str(data.get("error") or status))
                eprint(f"  {status or 'unknown'} ({int(time.monotonic() - started)}s)")
        if time.monotonic() >= deadline:
            raise JobTimeout(f"no result after {timeout:g}s")
        time.sleep(min(poll_interval, max(deadline - time.monotonic(), 0.01)))


def cancel(job: Job) -> str:
    try:
        if job.provider == "fal":
            resp = TRANSPORT.request("PUT", job.meta["cancel_url"], fal_headers(), b"", timeout=30)
        else:
            resp = TRANSPORT.request("POST", job.meta["cancel"], replicate_headers(), b"{}", timeout=30)
        return f"cancel HTTP {resp.status}"
    except (TransportError, GenError) as exc:
        return f"cancel failed: {exc}"


def output_url(result: dict) -> str | None:
    if not isinstance(result, dict):
        return None
    for key in ("video", "image", "audio"):
        item = result.get(key)
        if isinstance(item, dict) and isinstance(item.get("url"), str):
            return item["url"]
    for key in ("images", "videos"):
        items = result.get(key)
        if isinstance(items, list) and items and isinstance(items[0], dict) and items[0].get("url"):
            return items[0]["url"]
    out = result.get("output")
    if isinstance(out, str):
        return out
    if isinstance(out, list):
        for item in out:
            if isinstance(item, str):
                return item
    if isinstance(out, dict):
        for value in out.values():
            if isinstance(value, str) and value.startswith("http"):
                return value
    return None


# ---------------------------------------------------------------------------
# Download and validation
# ---------------------------------------------------------------------------

MAGIC = {
    "image": (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"RIFF", b"GIF8"),
    "audio": (b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2", b"RIFF", b"OggS", b"fLaC"),
}


def ffprobe_bin() -> str | None:
    return os.environ.get("FFPROBE") or shutil.which("ffprobe")


def valid_media(path: Path, kind: str) -> tuple[bool, str]:
    head = path.read_bytes()[:16] if path.exists() else b""
    if not head:
        return False, "empty file"
    if kind == "video":
        probe = ffprobe_bin()
        if probe:
            proc = subprocess.run([probe, "-v", "error", "-show_entries", "stream=codec_type", "-of", "json", str(path)],
                                  capture_output=True, text=True)
            if proc.returncode != 0:
                return False, f"ffprobe rejected it: {proc.stderr.strip()[:200]}"
            try:
                types = [s.get("codec_type") for s in json.loads(proc.stdout).get("streams", [])]
            except ValueError:
                return False, "ffprobe output unreadable"
            return ("video" in types), ("ok" if "video" in types else "no video stream")
        ok = head[4:8] == b"ftyp" or head.startswith(b"\x1aE\xdf\xa3")
        return ok, "ok" if ok else "not an MP4/WebM file"
    if kind == "image":
        ok = any(head.startswith(m) for m in MAGIC["image"])
        return ok, "ok" if ok else "not a PNG/JPEG/WebP/GIF image"
    ok = any(head.startswith(m) for m in MAGIC["audio"])
    return ok, "ok" if ok else "not an audio file"


def save_bytes(data: bytes, dest: Path, kind: str) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        part.write_bytes(data)
        ok, why = valid_media(part, kind)
        if not ok:
            raise DownloadError(f"downloaded file is not a valid {kind}: {why}")
        os.replace(part, dest)
    finally:
        if part.exists():
            part.unlink()
    return len(data)


def download(url: str, dest: Path, kind: str) -> int:
    if url.startswith("data:"):
        try:
            data = base64.b64decode(url.split(",", 1)[1])
        except (IndexError, ValueError):
            raise DownloadError("result was an unreadable data URI")
        return save_bytes(data, dest, kind)
    try:
        resp = TRANSPORT.request("GET", url, timeout=600)
    except TransportError as exc:
        raise DownloadError(f"download failed: {exc}")
    if resp.status != 200:
        raise DownloadError(f"download failed: HTTP {resp.status}")
    ctype = resp.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype.startswith("text/") or ctype in ("application/json", "application/xml"):
        raise DownloadError(f"download returned {ctype}, not a {kind}: {resp.snippet(120)}")
    return save_bytes(resp.body, dest, kind)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _raise_interrupt(signum, frame):  # pragma: no cover - exercised via subprocess
    raise Interrupted(signum)


def read_prompt(args, required: bool = True) -> str:
    if getattr(args, "prompt", None):
        return args.prompt.strip()
    if getattr(args, "prompt_file", None):
        try:
            return Path(args.prompt_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise UsageError(f"Cannot read --prompt-file: {exc}")
    if required:
        raise UsageError("--prompt-file (or --prompt) is required.")
    return ""


def print_estimate(entry: dict, step: str, plan: dict) -> None:
    out = {"step": step, "model": entry["id"], "provider": entry["provider"], "tier": entry["tier"],
           "seconds": plan.get("seconds"), "audio": plan.get("audio"), "resolution": plan.get("resolution"),
           "usd_estimate": plan["usd_estimate"], "price_basis": plan["price_basis"]}
    print(json.dumps(out), flush=True)


def alternatives(reg: dict, entry: dict, step: str) -> list:
    return [e["id"] for e in reg["models"]
            if e["step"] == step and e["status"] == "active" and e["id"] != entry["id"]]


def base_row(step: str, entry: dict, plan: dict, args, charge: float | None) -> dict:
    return {"ts": now_iso(), "step": step, "provider": entry["provider"], "model": entry["id"],
            "seconds": plan.get("seconds"), "audio": plan.get("audio"), "resolution": plan.get("resolution"),
            "usd_estimate": plan["usd_estimate"], "usd_cap": getattr(args, "max_usd", None),
            "label": getattr(args, "label", None), "output": str(getattr(args, "output", "") or ""),
            "request_id": None, "billable": True, "outcome": None, "charge": charge}


def execute(step: str, reg: dict, entry: dict, plan: dict, args, build_plan, kind: str) -> int:
    """Run one paid job with gate, ledger, cancel-on-timeout and optional submit-only fallback.

    build_plan(entry, dry_run) -> plan, used to (re)build payloads with uploaded images.
    """
    ledger = ledger_path(args)
    charge = spend_gate(plan, args, ledger)
    require_key(entry["provider"])
    if entry.get("availability_probe"):
        probe_fal(entry)

    mute = (step == "broll" and not args.with_audio) or getattr(args, "no_audio", False)
    if mute and (plan["audio"] or args.fallback_model) and not shutil.which("ffmpeg"):
        raise UsageError("ffmpeg is required to remove native audio.")
    output = Path(args.output)
    attempts = [entry]
    fallback_id = getattr(args, "fallback_model", None)
    job = None
    final_plan = None
    for attempt, current in enumerate(attempts):
        final_plan = build_plan(current, False)
        row = base_row(step, current, final_plan, args, charge)
        try:
            eprint(f"Submitting {step} to {current['provider']} {current['id']} "
                   f"(estimate {fmt_usd(final_plan['usd_estimate'])})")
            job = submit(current, final_plan["payload"])
            break
        except SubmitError as exc:
            row.update(outcome="failed", billable=False, note=f"submit rejected: {exc}")
            ledger_append(ledger, row)
            eprint(f"error: {exc}")
            eprint("Nothing was billed (no request id).")
            if fallback_id and attempt == 0:
                fb = resolve_model(reg, step, getattr(args, "_mode", None), "standard", fallback_id,
                                   getattr(args, "allow_unlisted_model", False))
                fb_plan = build_plan(fb, True)
                eprint(f"Trying --fallback-model {fb['id']} (submit-time failure only).")
                print_estimate(fb, step, fb_plan)
                charge = spend_gate(fb_plan, args, ledger)
                require_key(fb["provider"])
                if fb.get("availability_probe"):
                    probe_fal(fb)
                attempts.append(fb)
                continue
            alts = ", ".join(alternatives(reg, current, step)) or "none"
            eprint(f"Next: fix the request and re-run, or pick another model with --model (options: {alts}).")
            return EXIT_FAILED
        except GenError as exc:
            row.update(outcome="unknown", note=str(exc))
            ledger_append(ledger, row)
            raise GenError(f"Submit outcome unknown. Check provider before retrying. No fallback: {exc}")
    assert job is not None and final_plan is not None
    current = attempts[-1]
    row = base_row(step, current, final_plan, args, charge)
    row["request_id"] = job.request_id
    eprint(f"Request: {job.request_id}")

    old_term = signal.signal(signal.SIGTERM, _raise_interrupt)
    try:
        try:
            result = wait(job, float(args.timeout), float(args.poll_interval))
        except JobTimeout as exc:
            status = cancel(job)
            row.update(outcome="timeout_unknown", note=f"{exc}; {status}; may be billed")
            ledger_append(ledger, row)
            eprint(f"error: timed out: {exc}. Sent cancel ({status}). The job may still be billed.")
            eprint("No second job was started. Re-run later or raise --timeout.")
            return EXIT_FAILED
        except (KeyboardInterrupt, Interrupted):
            status = cancel(job)
            row.update(outcome="cancelled", note=f"interrupted; {status}")
            ledger_append(ledger, row)
            eprint(f"Interrupted. Sent cancel ({status}).")
            return EXIT_INTERRUPTED
        except JobFailed as exc:
            row.update(outcome="failed", note=f"provider reported failure: {exc}")
            ledger_append(ledger, row)
            alts = ", ".join(alternatives(reg, current, step)) or "none"
            eprint(f"error: generation failed: {exc}")
            eprint(f"No fallback was started. Next: re-run, or choose another model with --model (options: {alts}).")
            return EXIT_FAILED
    finally:
        signal.signal(signal.SIGTERM, old_term)

    url = output_url(result)
    if not url:
        row.update(outcome="failed", note="completed without an output URL")
        ledger_append(ledger, row)
        eprint(f"error: the provider finished but returned no output URL: {json.dumps(result)[:300]}")
        return EXIT_FAILED
    try:
        if mute and final_plan["audio"]:
            output.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
                raw = Path(tmp) / "raw.mp4"
                silent = Path(tmp) / "silent.mp4"
                download(url, raw, kind)
                proc = subprocess.run(["ffmpeg", "-v", "error", "-i", str(raw), "-map", "0:v:0",
                                       "-c:v", "copy", "-an", str(silent)])
                if proc.returncode:
                    raise DownloadError("Could not remove native audio")
                silent.replace(output)
                size = output.stat().st_size
        else:
            size = download(url, output, kind)
    except DownloadError as exc:
        row.update(outcome="failed", note=f"{exc}; provider url {redact_url(url)}")
        ledger_append(ledger, row)
        eprint(f"error: {exc}")
        eprint(f"The job completed and was likely billed. Provider URL (may expire): {redact_url(url)}")
        return EXIT_FAILED

    row.update(outcome="completed", note=f"saved {size} bytes")
    ledger_append(ledger, row)
    if getattr(args, "log_file", None):
        append_output_log(args.log_file, args.label, current["id"], final_plan.get("seconds"), current["provider"],
                          str(output), f"id={job.request_id}; est={fmt_usd(final_plan['usd_estimate'])}")
    print(json.dumps({"ok": True, "step": step, "model": current["id"], "provider": current["provider"],
                      "request_id": job.request_id, "output": str(output), "bytes": size,
                      "usd_estimate": final_plan["usd_estimate"], "ledger": str(ledger)}), flush=True)
    return EXIT_OK


def cmd_video(args, step: str) -> int:
    reg = load_registry()
    mode = "i2v" if args.image else "t2v"
    args._mode = mode
    entry = route_model(reg, step, mode, args)
    if step == "aroll" and mode == "t2v":
        eprint("note: text-to-video makes a new random person every clip. Doctrine: never use it for a locked creator.")
    prompt = read_prompt(args)
    audio = True if step == "aroll" else bool(args.with_audio)
    if step == "aroll" and getattr(args, "no_audio", False):
        audio = False

    def build(current: dict, dry: bool) -> dict:
        image_ref = prepare_image(current["provider"], args.image, dry) if args.image else None
        return plan_video(current, step, prompt, image_ref, float(args.seconds), args.aspect_ratio, audio,
                          args.resolution)

    plan = build(entry, True)
    print_estimate(entry, step, plan)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "endpoint": endpoint_for(entry), "provider": entry["provider"],
                          "model": entry["id"], "payload": redact_payload(plan["payload"])}, indent=2))
        return EXIT_OK
    return execute(step, reg, entry, plan, args, build, "video")


def cmd_image(args) -> int:
    reg = load_registry()
    entry = route_model(reg, "image", None, args)
    prompt = read_prompt(args)
    refs = list(args.reference or [])

    def build(current: dict, dry: bool) -> dict:
        prepared = [prepare_image(current["provider"], r, dry) for r in refs]
        return plan_image(current, prompt, prepared, args.aspect_ratio, args.resolution, args.output_format)

    plan = build(entry, True)
    print_estimate(entry, "image", plan)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "endpoint": endpoint_for(entry), "provider": entry["provider"],
                          "model": entry["id"], "payload": redact_payload(plan["payload"])}, indent=2))
        return EXIT_OK
    return execute("image", reg, entry, plan, args, build, "image")


def cmd_voice(args, step: str) -> int:
    reg = load_registry()
    entry = resolve_model(reg, step, None, args.tier, args.model, args.allow_unlisted_model)
    if entry["provider"] != "elevenlabs":
        raise UsageError(f"{entry['id']} is not an ElevenLabs model.")
    endpoint = endpoint_for(entry).replace("{voice_id}", urllib.parse.quote(args.voice_id, safe=""))
    plan = {"payload": {"model_id": entry["id"]}, "seconds": None, "audio": True, "resolution": None,
            "usd_estimate": None, "price_basis": estimate_usd(entry)[1]}
    if step == "sts":
        src = Path(args.input)
        if not src.is_file():
            raise UsageError(f"--input not found: {args.input}")
        plan["payload"]["audio"] = f"<file {src.name}, {src.stat().st_size} bytes>"
    else:
        text = args.text or (Path(args.text_file).read_text(encoding="utf-8").strip() if args.text_file else "")
        if not text:
            raise UsageError("--text or --text-file is required.")
        plan["payload"]["text"] = text
    print_estimate(entry, step, plan)
    if args.dry_run:
        print(json.dumps({"dry_run": True, "endpoint": endpoint, "provider": "elevenlabs", "model": entry["id"],
                          "payload": plan["payload"]}, indent=2))
        return EXIT_OK
    ledger = ledger_path(args)
    charge = spend_gate(plan, args, ledger)
    key = require_key("elevenlabs")
    row = base_row(step, entry, plan, args, charge)
    hdrs = {"xi-api-key": key, "Accept": "audio/mpeg"}
    if step == "sts":
        src = Path(args.input)
        mime = mimetypes.guess_type(str(src))[0] or "application/octet-stream"
        body, ctype = multipart({"model_id": entry["id"]}, {"audio": (src.name, src.read_bytes(), mime)})
        hdrs["Content-Type"] = ctype
    else:
        body = json.dumps({"text": plan["payload"]["text"], "model_id": entry["id"]}).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    eprint(f"Submitting {step} to elevenlabs {entry['id']}")
    try:
        resp = TRANSPORT.request("POST", endpoint, hdrs, body, timeout=float(args.timeout))
    except TransportError as exc:
        row.update(outcome="timeout_unknown", note=f"{exc}; may be billed")
        ledger_append(ledger, row)
        eprint(f"error: {exc}. The request may still be billed.")
        return EXIT_FAILED
    row["request_id"] = resp.headers.get("request-id") or resp.headers.get("x-request-id")
    if resp.status >= 400:
        row.update(outcome="failed", billable=False, note=f"HTTP {resp.status}")
        ledger_append(ledger, row)
        eprint(f"error: ElevenLabs HTTP {resp.status}: {resp.snippet()}")
        return EXIT_FAILED
    try:
        size = save_bytes(resp.body, Path(args.output), "audio")
    except DownloadError as exc:
        row.update(outcome="failed", note=str(exc))
        ledger_append(ledger, row)
        eprint(f"error: {exc}")
        return EXIT_FAILED
    row.update(outcome="completed", note=f"saved {size} bytes")
    ledger_append(ledger, row)
    if args.log_file:
        append_output_log(args.log_file, args.label, entry["id"], None, "elevenlabs", args.output,
                          f"id={row['request_id'] or 'n/a'}; credits")
    print(json.dumps({"ok": True, "step": step, "model": entry["id"], "provider": "elevenlabs",
                      "output": args.output, "bytes": size, "ledger": str(ledger)}))
    return EXIT_OK


# ---------------------------------------------------------------------------
# Estimate and registry tooling ($0)
# ---------------------------------------------------------------------------

def cmd_estimate(args) -> int:
    reg = load_registry()
    if args.format == "markdown":
        print(markdown_costs(reg))
        return EXIT_OK
    if not args.step:
        raise UsageError("estimate needs --step (or --format markdown).")
    step = args.step
    mode = None
    if step in VIDEO_STEPS:
        mode = "t2v" if args.t2v else "i2v"
    entry = route_model(reg, step, mode, args)
    if step in VIDEO_STEPS:
        audio = True if step == "aroll" else bool(args.with_audio)
        plan = plan_video(entry, step, "", None, float(args.seconds), args.aspect_ratio, audio, args.resolution)
        if args.count > 1:
            plan["usd_estimate"] = None if plan["usd_estimate"] is None else round(plan["usd_estimate"] * args.count, 4)
    elif step == "image":
        plan = plan_image(entry, "", [], args.aspect_ratio, args.resolution, None)
        usd, basis = estimate_usd(entry, count=args.count)
        plan.update(usd_estimate=usd, price_basis=basis)
    else:
        plan = {"seconds": None, "audio": None, "resolution": None, "usd_estimate": None,
                "price_basis": estimate_usd(entry)[1]}
    if args.field:
        value = plan.get(args.field) if args.field != "model" else entry["id"]
        print("null" if value is None else value)
        return EXIT_OK
    print_estimate(entry, step, plan)
    return EXIT_OK


def rate_text(entry: dict) -> str:
    price = entry.get("price") or {}
    unit = price.get("unit")
    if unit == "credits":
        return "ElevenLabs credits"
    if unit == "usd_per_image":
        v = price.get("usd_per_image")
        return "not published" if v is None else f"${v}/image"
    if "by_resolution" in price:
        return ", ".join(f"${v}/s at {k}" for k, v in price["by_resolution"].items())
    a, s = price.get("usd_per_second_audio"), price.get("usd_per_second_silent")
    if a is None and s is None:
        return "not published"
    parts = []
    if s is not None:
        parts.append(f"${s}/s silent")
    if a is not None:
        parts.append(f"${a}/s with audio")
    return ", ".join(parts)


STEP_NAMES = {"aroll": "A-roll", "broll": "B-roll", "image": "First frame", "sts": "Voice unify (STS)",
              "tts": "Voiceover (TTS)", "voice_design": "Voice design"}


def markdown_costs(reg: dict) -> str:
    lines = [f"Prices from `models.json` (checked {reg.get('checked_on')}). List prices drift; "
             "`scripts/check-models.sh --online` re-checks endpoints.", "",
             "| Step | Mode | Tier | Model | Price | Example |", "|---|---|---|---|---|---|"]
    routed = {lookup(reg, alias)["id"] for route in reg["routes"].values() for alias in route}
    for entry in reg["models"]:
        if entry["status"] != "active" or (entry["tier"] == "override" and entry["id"] not in routed):
            continue
        step = entry["step"]
        example = ""
        if step == "aroll":
            usd, _ = estimate_usd(entry, 8, True, (entry["fields"].get("resolution") or {}).get("default"))
            example = f"8s clip with audio: {fmt_usd(usd)}"
        elif step == "broll":
            usd, _ = estimate_usd(entry, 5, False, None)
            example = f"5s clip, no audio: {fmt_usd(usd)}"
        elif step == "image":
            example = "check provider pricing"
        tier = "auto" if entry["tier"] == "override" else entry["tier"]
        lines.append(f"| {STEP_NAMES.get(step, step)} | {entry.get('mode') or '-'} | {tier} | "
                     f"`{entry['id']}` | {rate_text(entry)} | {example} |")
    a = default_entry(reg, "aroll", "i2v", "standard")
    b = default_entry(reg, "broll", "i2v", "standard")
    a_usd = estimate_usd(a, 8, True, None)[0] or 0
    b_usd = estimate_usd(b, 5, False, None)[0] or 0
    total = 3 * a_usd + 2 * b_usd
    lines += ["", "Worked example, a 20s talking head on the standard tier:", "",
              f"- 3 x 8s A-roll ({a['id']}): {fmt_usd(3 * a_usd)}",
              f"- 2 x 5s B-roll ({b['id']}, audio off): {fmt_usd(2 * b_usd)}",
              "- 3 first frames (Nano Banana 2.1, price not published on Replicate; about $0.04-0.06 each on fal)",
              f"- About {fmt_usd(total + 0.15)} per attempt, plus rerolls (about 1 in 3 clips needs one for hand artifacts)."]
    return "\n".join(lines)


def _type_ok(value, expected) -> bool:
    types = expected if isinstance(expected, list) else [expected]
    for t in types:
        if t == "null" and value is None:
            return True
        if t == "string" and isinstance(value, str):
            return True
        if t == "integer" and isinstance(value, int) and not isinstance(value, bool):
            return True
        if t == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
            return True
        if t == "boolean" and isinstance(value, bool):
            return True
        if t == "object" and isinstance(value, dict):
            return True
        if t == "array" and isinstance(value, list):
            return True
    return False


def validate_schema(value, schema: dict, path: str = "$") -> list:
    """Minimal JSON Schema subset: type, enum, required, properties, additionalProperties, items, pattern."""
    errors = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return [f"{path}: expected {schema['type']}, got {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: {value!r} not in {schema['enum']}")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        errors.append(f"{path}: {value!r} does not match {schema['pattern']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required '{key}'")
        props = schema.get("properties", {})
        for key, sub in value.items():
            if key in props:
                errors += validate_schema(sub, props[key], f"{path}.{key}")
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected property '{key}'")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(value):
            errors += validate_schema(item, schema["items"], f"{path}[{i}]")
    return errors


def registry_errors(reg: dict) -> list:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = validate_schema(reg, schema)
    if errors:
        return errors
    seen = {}
    ids = {e["id"] for e in reg["models"]}
    alias_owner: dict = {}
    for i, e in enumerate(reg["models"]):
        where = f"models[{i}] {e['id']}"
        key = (e["id"], e["step"], e.get("mode"))
        if key in seen:
            errors.append(f"{where}: duplicate (id, step, mode)")
        seen[key] = True
        for alias in e.get("aliases") or []:
            if alias in ids:
                errors.append(f"{where}: alias '{alias}' collides with a model id")
            elif alias_owner.setdefault(alias, e["id"]) != e["id"]:
                errors.append(f"{where}: alias '{alias}' is already used by {alias_owner[alias]}")
        if e["status"] != "active" and e["tier"] in ("standard", "premium"):
            errors.append(f"{where}: a {e['status']} model cannot be a tier default")
        if e["status"] != "active" and not e.get("message"):
            errors.append(f"{where}: {e['status']} entries need a message")
        if e["status"] == "active":
            if e["step"] in VIDEO_STEPS:
                f = e.get("fields") or {}
                if "duration" not in f or "image" not in f:
                    errors.append(f"{where}: video entries need fields.image and fields.duration")
                if e.get("mode") == "i2v" and not f.get("image"):
                    errors.append(f"{where}: i2v entry without an image field")
            if e.get("availability_probe") and not e.get("unavailable_message"):
                errors.append(f"{where}: availability_probe needs unavailable_message")
    for step, mode in (("aroll", "i2v"), ("aroll", "t2v"), ("broll", "i2v"), ("broll", "t2v"),
                       ("image", None), ("sts", None), ("tts", None)):
        defaults = [e for e in reg["models"] if e["step"] == step and e.get("mode") == mode
                    and e["tier"] == "standard" and e["status"] == "active"]
        if len(defaults) != 1:
            errors.append(f"{step} {mode or ''}: expected exactly one active standard default, found {len(defaults)}")
    for name in ("speech", "demo", "cutaway", "image"):
        route = reg["routes"].get(name)
        if not isinstance(route, list) or not route:
            errors.append(f"Missing or empty route: {name}")
            continue
        for alias in route:
            entry = lookup(reg, alias) if isinstance(alias, str) else None
            if not entry or entry["status"] != "active" or (
                entry["step"] != "image" if name == "image" else entry.get("mode") != "i2v"
            ):
                errors.append(f"Invalid model in {name} route: {alias}")
    return errors


def cmd_validate(args) -> int:
    reg = load_registry(args.registry)
    errors = registry_errors(reg)
    if errors:
        for err in errors:
            eprint(f"FAIL {err}")
        return EXIT_FAILED
    active = sum(1 for e in reg["models"] if e["status"] == "active")
    print(f"models.json OK: {len(reg['models'])} entries ({active} active), checked_on {reg['checked_on']}")
    return EXIT_OK


def _resolve_ref(doc: dict, node: dict) -> dict:
    hops = 0
    while isinstance(node, dict) and "$ref" in node and hops < 10:
        ref = node["$ref"]
        if not ref.startswith("#/"):
            return {}
        cur = doc
        for part in ref[2:].split("/"):
            cur = cur.get(part, {}) if isinstance(cur, dict) else {}
        node = cur
        hops += 1
    return node if isinstance(node, dict) else {}


def fal_input_schema(doc: dict, model_id: str) -> dict | None:
    for path, ops in (doc.get("paths") or {}).items():
        if path.rstrip("/") == "/" + model_id and isinstance(ops, dict) and "post" in ops:
            try:
                ref = ops["post"]["requestBody"]["content"]["application/json"]["schema"]
            except (KeyError, TypeError):
                return {}
            return _resolve_ref(doc, ref)
    return None


def _prop_type(doc: dict, prop: dict) -> set:
    prop = _resolve_ref(doc, prop)
    types = set()
    if "type" in prop:
        types |= set(prop["type"] if isinstance(prop["type"], list) else [prop["type"]])
    for alt in prop.get("anyOf", []) + prop.get("oneOf", []):
        types |= _prop_type(doc, alt)
    if "enum" in prop:
        types |= {type(v).__name__ for v in prop["enum"]}
    return types


def fal_drift(doc: dict, entry: dict, schema: dict) -> list:
    props = schema.get("properties") or {}
    f = entry.get("fields") or {}
    drift = []
    if f.get("image") and f["image"] not in props:
        drift.append(f"image field '{f['image']}' missing")
    dur = f.get("duration")
    if dur:
        if dur.get("name", "duration") not in props:
            drift.append("duration field missing")
        else:
            t = _prop_type(doc, props[dur.get("name", "duration")])
            want = {"string", "str"} if dur.get("type") == "string" else {"integer", "int"}
            if t and not (t & want):
                drift.append(f"duration type {sorted(t)} != {dur.get('type')}")
    audio = f.get("audio")
    if audio and audio["name"] not in props:
        drift.append(f"audio flag '{audio['name']}' missing")
    if not audio and f.get("audio_always") and "generate_audio" in props:
        drift.append("schema now has generate_audio; update fields.audio")
    for key in ("aspect", "resolution"):
        spec = f.get(key)
        if spec and spec["name"] not in props:
            drift.append(f"{key} field '{spec['name']}' missing")
    return drift


def cmd_check_models(args) -> int:
    reg = load_registry(args.registry)
    errors = registry_errors(reg)
    if errors:
        for err in errors:
            eprint(f"FAIL {err}")
        return EXIT_FAILED
    print(f"offline: models.json valid ({len(reg['models'])} entries)")
    if not args.online:
        return EXIT_OK
    problems = 0
    eleven_body = None
    for e in reg["models"]:
        mid, prov = e["id"], e["provider"]
        try:
            if prov == "fal":
                url = f"{fal_schema_url()}?endpoint_id={urllib.parse.quote(mid, safe='/')}"
                resp = TRANSPORT.request("GET", url, timeout=30)
                schema = None
                doc = {}
                if resp.status == 200:
                    try:
                        doc = resp.json()
                        schema = fal_input_schema(doc, mid)
                    except ValueError:
                        schema = None
                live = schema is not None
                if e["status"] == "sunset":
                    print(f"{'NOTE' if live else 'ok  '} {mid}: sunset in registry; schema {'still listed' if live else 'gone (HTTP %d)' % resp.status}")
                    continue
                if not live:
                    problems += 1
                    print(f"FAIL {mid}: possibly sunset (schema HTTP {resp.status}, endpoint not listed)")
                    continue
                drift = fal_drift(doc, e, schema)
                if drift:
                    problems += 1
                    print(f"DRIFT {mid}: " + "; ".join(drift))
                else:
                    extra = " (API-live)" if e.get("availability_probe") else ""
                    print(f"ok   {mid}: reachable, fields match{extra}")
            elif prov == "replicate":
                resp = TRANSPORT.request("GET", f"{replicate_web_base()}/{mid}/llms.txt", timeout=30)
                if e["status"] == "sunset":
                    print(f"{'NOTE' if resp.status == 200 else 'ok  '} {mid}: sunset in registry; page HTTP {resp.status}")
                    continue
                if resp.status != 200:
                    problems += 1
                    print(f"FAIL {mid}: possibly sunset (page HTTP {resp.status})")
                    continue
                text = resp.body.decode("utf-8", "replace")
                f = e.get("fields") or {}
                names = [f.get("image"), (f.get("references") or {}).get("name"), (f.get("duration") or {}).get("name"),
                         (f.get("aspect") or {}).get("name")]
                missing = [n for n in names if n and n not in text]
                if missing:
                    problems += 1
                    print(f"DRIFT {mid}: fields not mentioned on the model page: {', '.join(missing)}")
                else:
                    print(f"ok   {mid}: reachable{' (deprecated upstream)' if e['status'] == 'deprecated' else ''}")
            else:
                if eleven_body is None:
                    resp = TRANSPORT.request("GET", elevenlabs_docs_url(), timeout=30)
                    eleven_body = resp.body.decode("utf-8", "replace") if resp.status == 200 else ""
                if mid in eleven_body:
                    print(f"ok   {mid}: listed in ElevenLabs model docs")
                else:
                    problems += 1
                    print(f"FAIL {mid}: not found in ElevenLabs model docs")
        except TransportError as exc:
            problems += 1
            print(f"FAIL {mid}: {exc}")
    print(f"online: {problems} problem(s)")
    return EXIT_OK if problems == 0 else EXIT_FAILED


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def add_paid_args(p: argparse.ArgumentParser, step: str) -> None:
    p.add_argument("--tier", choices=["auto", "standard", "premium"],
                   default="auto" if step in (*VIDEO_STEPS, "image") else "standard")
    if step in (*VIDEO_STEPS, "image"):
        p.add_argument("--allow-fallback", action="store_true", help="Allow one compatible auto backup")
    if step in VIDEO_STEPS:
        p.add_argument("--shot", choices=["speech", "demo", "cutaway"])
    p.add_argument("--model", help="Override the model id or alias (must be listed in models.json), "
                                   "e.g. omni-1.2 for Gemini Omni 1.2 Flash A-roll")
    p.add_argument("--allow-unlisted-model", action="store_true", help="Allow a --model that is not in models.json")
    p.add_argument("--output", required=True, help="Where to save the result")
    p.add_argument("--max-usd", type=float, default=None,
                   help="Approve spend up to this many USD. Without it the command only prints an estimate (exit 3)")
    p.add_argument("--budget-usd", type=float, default=None,
                   help="Campaign budget (default: SCROLLCLAW_BUDGET_USD or 25)")
    p.add_argument("--campaign", help="Campaign slug: ledger at $SCROLLCLAW_WORKSPACE/campaigns/<slug>/spend-ledger.jsonl")
    p.add_argument("--ledger", help="Explicit spend-ledger.jsonl path")
    p.add_argument("--log-file", help="Append a row to this output-log.md")
    p.add_argument("--label", default=step, help="Label for the log row")
    p.add_argument("--dry-run", action="store_true", help="Print the request payload (images redacted) and exit 0")
    p.add_argument("--timeout", type=float, default=600, help="Seconds before cancelling the job (default 600)")
    p.add_argument("--poll-interval", type=float,
                   default=float(os.environ.get("SCROLLCLAW_POLL_INTERVAL") or 10), help="Seconds between polls")
    p.add_argument("--fallback-model",
                   help="Second model, used only if the first submit is rejected (nothing billed). Never after a timeout or failure")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="scrollclaw_gen.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd")

    for step, secs in (("aroll", 8), ("broll", 5)):
        p = sub.add_parser(step, help={"aroll": "Generate an A-roll clip", "broll": "Generate a B-roll clip"}[step])
        add_paid_args(p, step)
        p.add_argument("--prompt-file")
        p.add_argument("--prompt")
        p.add_argument("--image", help="First frame: local file (sent as data URI / upload) or https URL")
        p.add_argument("--seconds", type=float, default=secs)
        p.add_argument("--aspect-ratio", help="9:16, 16:9, 1:1 (or portrait/landscape). Ignored when the model takes aspect from the image")
        p.add_argument("--resolution", help="Model resolution option (e.g. 720p, 1080p, 4k for Kling 4.0; "
                                            "360p-4k for omni-1.2)")
        if step == "broll":
            p.add_argument("--with-audio", action="store_true", help="Bill and generate audio (off by default: B-roll is visual-only)")
            p.add_argument("--no-audio", action="store_true", help=argparse.SUPPRESS)
        else:
            p.add_argument("--no-audio", action="store_true", help="Silent A-roll (rare)")

    p = sub.add_parser("image", help="Generate a first frame / still")
    add_paid_args(p, "image")
    p.add_argument("--prompt-file")
    p.add_argument("--prompt")
    p.add_argument("--reference", action="append", help="Reference image (repeatable): chain from frame1.png")
    p.add_argument("--aspect-ratio", default=None)
    p.add_argument("--resolution", default=None)
    p.add_argument("--output-format", default=None)

    for step in ("sts", "tts"):
        p = sub.add_parser(step, help="ElevenLabs " + ("speech-to-speech" if step == "sts" else "text-to-speech"))
        add_paid_args(p, step)
        p.add_argument("--voice-id", required=True)
        if step == "sts":
            p.add_argument("--input", required=True, help="Source speech audio")
        else:
            p.add_argument("--text")
            p.add_argument("--text-file")

    p = sub.add_parser("estimate", help="Price a job from models.json ($0)")
    p.add_argument("--step", choices=["aroll", "broll", "image", "sts", "tts"])
    p.add_argument("--tier", choices=["auto", "standard", "premium"], default="auto")
    p.add_argument("--shot", choices=["speech", "demo", "cutaway"])
    p.add_argument("--model")
    p.add_argument("--allow-unlisted-model", action="store_true")
    p.add_argument("--seconds", type=float, default=8)
    p.add_argument("--t2v", action="store_true", help="Price the text-to-video model")
    p.add_argument("--with-audio", action="store_true")
    p.add_argument("--aspect-ratio")
    p.add_argument("--resolution")
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--field", choices=["usd_estimate", "seconds", "model", "price_basis"])
    p.add_argument("--format", choices=["json", "markdown"], default="json")

    p = sub.add_parser("validate-registry", help="Validate models.json ($0)")
    p.add_argument("--registry")
    p = sub.add_parser("check-models", help="Check registry offline, or endpoints online ($0)")
    p.add_argument("--registry")
    p.add_argument("--online", action="store_true")
    p.add_argument("--offline", action="store_true")
    return ap


def main(argv: list | None = None) -> int:
    load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return EXIT_USAGE
    try:
        if args.cmd in VIDEO_STEPS:
            return cmd_video(args, args.cmd)
        if args.cmd == "image":
            return cmd_image(args)
        if args.cmd in ("sts", "tts"):
            return cmd_voice(args, args.cmd)
        if args.cmd == "estimate":
            return cmd_estimate(args)
        if args.cmd == "validate-registry":
            return cmd_validate(args)
        if args.cmd == "check-models":
            return cmd_check_models(args)
    except GenError as exc:
        eprint(f"error: {exc}")
        return exc.code
    except (KeyboardInterrupt, Interrupted):
        eprint("Interrupted before any job was submitted.")
        return EXIT_INTERRUPTED
    return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
