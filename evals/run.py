#!/usr/bin/env python3
"""ScrollClaw offline eval suite. No network, no keys, $0.

    python3 evals/run.py            # everything
    python3 evals/run.py -k spend   # only tests whose name contains "spend"

Live code paths (submit, poll, cancel, download, ledger) run end to end against a
local fixture server (evals/fake_providers.py). A network guard refuses and records
any non-loopback lookup or connection from Python (evals/guard/sitecustomize.py) or
curl (evals/bin/curl). The run fails if anything tried to leave the machine.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "evals"
FIXTURES = EVALS / "fixtures"
GEN = ROOT / "scripts" / "scrollclaw_gen.py"
FRAME = FIXTURES / "frame.png"
MOTION = FIXTURES / "motion.txt"
TMP_ROOT = EVALS / ".tmp"

sys.path.insert(0, str(EVALS / "guard"))
sys.path.insert(0, str(EVALS))
import sitecustomize as guard  # noqa: E402
from fake_providers import FakeProviders  # noqa: E402

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
GUARD_LOG = None
SERVER: FakeProviders | None = None
HAS_PIL = subprocess.run([sys.executable, "-c", "import PIL"], capture_output=True).returncode == 0


def ffmpeg_has(filter_name: str) -> bool:
    if not FFMPEG:
        return False
    out = subprocess.run([FFMPEG, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    return re.search(rf"^\s*\S+\s+{re.escape(filter_name)}\s", out, re.M) is not None


def new_scenario(behavior: str) -> str:
    return f"{behavior}~{uuid.uuid4().hex[:8]}"


def test_env(scenario: str, tmp: Path, **extra) -> dict:
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("FAL_", "REPLICATE_", "ELEVENLABS_", "SCROLLCLAW_"))
           and k.lower() not in ("http_proxy", "https_proxy", "all_proxy")}
    base = SERVER.scenario_base(scenario)
    env.update({
        "FAL_KEY": "test-fal", "REPLICATE_API_TOKEN": "test-rep", "ELEVENLABS_API_KEY": "test-el",
        "SCROLLCLAW_NO_DOTENV": "1",
        "SCROLLCLAW_FAL_QUEUE_BASE": f"{base}/fal",
        "SCROLLCLAW_FAL_SCHEMA_URL": f"{base}/schema",
        "SCROLLCLAW_REPLICATE_BASE": f"{base}/replicate",
        "SCROLLCLAW_REPLICATE_WEB_BASE": f"{base}/replicate-web",
        "SCROLLCLAW_ELEVENLABS_BASE": f"{base}/el",
        "SCROLLCLAW_ELEVENLABS_DOCS_URL": f"{base}/el-docs",
        "SCROLLCLAW_POLL_INTERVAL": "0.02",
        "SCROLLCLAW_WORKSPACE": str(tmp / "workspace"),
        "SCROLLCLAW_BUDGET_USD": "25",
        "SCROLLCLAW_NO_FONT_DOWNLOAD": "1",
        "SCROLLCLAW_GUARD_LOG": GUARD_LOG,
        "PYTHONPATH": str(EVALS / "guard"),
        "PATH": f"{EVALS / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
        "NO_PROXY": "127.0.0.1,localhost", "no_proxy": "127.0.0.1,localhost",
    })
    env.update({k: str(v) for k, v in extra.items()})
    return env


def run(cmd: list, env: dict, cwd: Path, timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], env=env, cwd=str(cwd), capture_output=True, text=True,
                          timeout=timeout, stdin=subprocess.DEVNULL)


def ledger(tmp: Path, path: Path | None = None) -> list:
    p = path or (tmp / "workspace" / "spend-ledger.jsonl")
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def probe(path: Path, stream: str, entry: str = "duration") -> str:
    return subprocess.run([FFPROBE, "-v", "quiet", "-select_streams", stream, "-show_entries", f"stream={entry}",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()


def make_clip(path: Path, size: str = "360x640", seconds: float = 2, audio: bool = True) -> Path:
    cmd = [FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size={size}:rate=30"]
    if audio:
        cmd += ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-c:a", "aac", "-shortest"]
    cmd += ["-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", str(path), "-y"]
    subprocess.run(cmd, check=True)
    return path


class Base(unittest.TestCase):
    def setUp(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=TMP_ROOT))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def gen(self, args: list, behavior: str = "completed", scenario: str | None = None, **env_extra):
        scenario = scenario or new_scenario(behavior)
        proc = run([sys.executable, GEN, *args], test_env(scenario, self.tmp, **env_extra), self.tmp)
        return proc, scenario

    def aroll_args(self, *extra, output: str = "out/clip.mp4") -> list:
        return ["aroll", "--tier", "standard", "--image", FRAME, "--prompt-file", MOTION, "--seconds", "8", "--output", output, *extra]

    def body(self, req) -> dict:
        return req["json"] or {}


# ---------------------------------------------------------------------------
class RegistryTests(Base):
    def test_registry_schema_valid(self):
        proc = run([sys.executable, GEN, "validate-registry"], test_env(new_scenario("completed"), self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_active_entries_have_provenance_and_no_sunset_defaults(self):
        reg = json.loads((ROOT / "models.json").read_text())
        for e in reg["models"]:
            if e["status"] == "active":
                self.assertRegex(e["verified_on"], r"^\d{4}-\d{2}-\d{2}$", e["id"])
                self.assertTrue(e["source"].startswith("https://"), e["id"])
            else:
                self.assertNotIn(e["tier"], ("standard", "premium"), e["id"])
        self.assertIn("kling/v4/image-to-video",
                      [e["id"] for e in reg["models"] if e["tier"] == "premium" and e["step"] == "aroll"])

    def test_check_models_offline(self):
        proc = run(["bash", ROOT / "scripts" / "check-models.sh"], test_env(new_scenario("completed"), self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("models.json valid", proc.stdout)

    def test_check_models_online_against_fake(self):
        sc = new_scenario("completed")
        proc = run(["bash", ROOT / "scripts" / "check-models.sh", "--online"], test_env(sc, self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertRegex(proc.stdout, r"ok\s+kling/v4/image-to-video: reachable, fields match \(API-live\)")
        self.assertIn("online: 0 problem(s)", proc.stdout)
        self.assertEqual(SERVER.submits(sc), [], "check-models must never submit a generation")

    def test_check_models_online_flags_missing_v4(self):
        sc = new_scenario("v4_unavailable")
        proc = run(["bash", ROOT / "scripts" / "check-models.sh", "--online"], test_env(sc, self.tmp), self.tmp)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("FAIL kling/v4/image-to-video: possibly sunset", proc.stdout)


OMNI = "google/gemini-omni-flash/v1.2/image-to-video"


class Omni12Tests(Base):
    """Gemini Omni 1.2 Flash: opt-in A-roll override (--model omni-1.2), never a tier default."""

    def dry(self, args):
        proc, sc = self.gen(args + ["--dry-run"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(SERVER.requests(sc), [], "dry-run must make no requests")
        lines = proc.stdout.strip().splitlines()
        return json.loads(lines[0]), json.loads("\n".join(lines[1:]))

    def test_registry_entry_has_price_source_and_probe(self):
        reg = json.loads((ROOT / "models.json").read_text())
        entries = [e for e in reg["models"] if e["id"] == OMNI]
        self.assertEqual(len(entries), 1)
        e = entries[0]
        self.assertEqual((e["provider"], e["step"], e["mode"], e["tier"], e["status"]),
                         ("fal", "aroll", "i2v", "override", "active"))
        self.assertIn("omni-1.2", e["aliases"])
        self.assertTrue(e["availability_probe"])
        self.assertIn("--tier standard", e["unavailable_message"])
        self.assertEqual(e["price"]["by_resolution"], {"360p": 0.0273, "720p": 0.0819, "1080p": 0.1229, "4k": 0.2457})
        self.assertTrue(e["source"].startswith("https://fal.ai/models/google/gemini-omni-flash/v1.2/"))
        self.assertEqual(e["verified_on"], "2026-12-07")

    def test_defaults_unchanged(self):
        est, _ = self.dry(self.aroll_args())
        self.assertEqual(est["model"], "fal-ai/kling-video/v3/pro/image-to-video")
        est, _ = self.dry(self.aroll_args("--tier", "premium"))
        self.assertEqual(est["model"], "kling/v4/image-to-video")

    def test_alias_and_full_id_build_the_same_payload(self):
        est_a, pay_a = self.dry(self.aroll_args("--model", "omni-1.2"))
        est_b, pay_b = self.dry(self.aroll_args("--model", OMNI))
        self.assertEqual(est_a, est_b)
        self.assertEqual(pay_a["payload"], pay_b["payload"])
        self.assertEqual(est_a["model"], OMNI)
        self.assertEqual(est_a["tier"], "override")
        self.assertTrue(pay_a["endpoint"].endswith("/" + OMNI))
        body = pay_a["payload"]
        self.assertIn("image_url", body)
        self.assertNotIn("start_image_url", body)
        self.assertEqual(body["duration"], 8)
        self.assertEqual(body["aspect_ratio"], "9:16", "upstream default is 16:9; vertical must be sent explicitly")
        self.assertEqual(body["resolution"], "720p")
        self.assertNotIn("generate_audio", body)
        self.assertIs(est_a["audio"], True)

    def test_estimate_by_resolution(self):
        est, _ = self.dry(self.aroll_args("--model", "omni-1.2"))
        self.assertAlmostEqual(est["usd_estimate"], 8 * 0.0819)
        est, body = self.dry(self.aroll_args("--model", "omni-1.2", "--resolution", "1080p"))
        self.assertAlmostEqual(est["usd_estimate"], 8 * 0.1229)
        self.assertEqual(body["payload"]["resolution"], "1080p")
        proc = run([sys.executable, GEN, "estimate", "--step", "aroll", "--model", "omni-1.2", "--seconds", "15",
                    "--resolution", "4k", "--field", "usd_estimate"], test_env(new_scenario("completed"), self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertAlmostEqual(float(proc.stdout), 15 * 0.2457)

    def test_duration_snaps_and_bad_options_refused(self):
        _, body = self.dry(["aroll", "--model", "omni-1.2", "--image", FRAME, "--prompt-file", MOTION,
                            "--seconds", "40", "--output", "x.mp4"])
        self.assertEqual(body["payload"]["duration"], 15)
        _, body = self.dry(self.aroll_args("--model", "omni-1.2", "--aspect-ratio", "landscape"))
        self.assertEqual(body["payload"]["aspect_ratio"], "16:9")
        for flag, value in (("--aspect-ratio", "1:1"), ("--resolution", "8k")):
            proc, sc = self.gen(self.aroll_args("--model", "omni-1.2", flag, value, "--max-usd", "5"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertEqual(SERVER.requests(sc), [])
        proc, sc = self.gen(["aroll", "--model", "omni-1.2", "--prompt-file", MOTION, "--output", "x.mp4", "--max-usd", "5"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("pass --image", proc.stderr)
        self.assertEqual(SERVER.requests(sc), [])

    def test_spend_gate_without_cap_and_above_cap(self):
        proc, sc = self.gen(self.aroll_args("--model", "omni-1.2"))
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual(SERVER.requests(sc), [], "no probe and no submit before approval")
        proc, sc = self.gen(self.aroll_args("--model", "omni-1.2", "--resolution", "1080p", "--max-usd", "0.90"))
        self.assertEqual(proc.returncode, 3, proc.stderr)
        self.assertEqual(SERVER.requests(sc), [])
        self.assertEqual(ledger(self.tmp), [])

    def test_live_run_probes_then_submits_once(self):
        proc, sc = self.gen(self.aroll_args("--model", "omni-1.2", "--max-usd", "0.70"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        probes = SERVER.requests(sc, service="schema")
        self.assertEqual(len(probes), 1, "Omni 1.2 must probe availability first")
        self.assertEqual(probes[0]["query"]["endpoint_id"], [OMNI])
        subs = SERVER.submits(sc)
        self.assertEqual(len(subs), 1)
        self.assertTrue(subs[0]["rest"].endswith(OMNI))
        body = self.body(subs[0])
        self.assertTrue(body["image_url"].startswith("data:image/png;base64,"))
        self.assertEqual((body["duration"], body["aspect_ratio"], body["resolution"]), (8, "9:16", "720p"))
        self.assertNotIn("generate_audio", body)
        self.assertEqual(subs[0]["headers"].get("authorization"), "Key test-fal")
        rows = ledger(self.tmp)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["model"], rows[0]["outcome"]), (OMNI, "completed"))
        self.assertAlmostEqual(rows[0]["usd_estimate"], 8 * 0.0819)
        self.assertTrue((self.tmp / "out" / "clip.mp4").exists())

    def test_probe_unavailable_exits_4_without_submit(self):
        proc, sc = self.gen(self.aroll_args("--model", "omni-1.2", "--max-usd", "1"), behavior="omni_unavailable")
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertIn("Gemini Omni 1.2 Flash", proc.stderr)
        self.assertIn("--tier standard", proc.stderr)
        self.assertEqual(SERVER.submits(sc), [])
        self.assertEqual(len(SERVER.requests(sc, service="schema")), 1)

    def test_wrapper_passes_model_alias(self):
        proc = run(["bash", ROOT / "scripts" / "generate-clip.sh", "--model", "omni-1.2", "--image", FRAME,
                    "--prompt-file", MOTION, "--output", "c.mp4", "--dry-run"],
                   test_env(new_scenario("completed"), self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(OMNI, proc.stdout)

    def test_check_models_online_reports_omni(self):
        sc = new_scenario("completed")
        proc = run(["bash", ROOT / "scripts" / "check-models.sh", "--online"], test_env(sc, self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertRegex(proc.stdout, re.escape(OMNI) + r": reachable, fields match \(API-live\)")
        sc = new_scenario("omni_unavailable")
        proc = run(["bash", ROOT / "scripts" / "check-models.sh", "--online"], test_env(sc, self.tmp), self.tmp)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn(f"FAIL {OMNI}: possibly sunset", proc.stdout)
        self.assertEqual(SERVER.submits(sc), [])

    def test_alias_collisions_rejected(self):
        reg = json.loads((ROOT / "models.json").read_text())
        reg["models"][0]["aliases"] = ["omni-1.2"]
        bad = self.tmp / "models.json"
        bad.write_text(json.dumps(reg))
        proc = run([sys.executable, GEN, "validate-registry", "--registry", bad],
                   test_env(new_scenario("completed"), self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("alias 'omni-1.2' is already used", proc.stderr)


class TierTests(Base):
    def dry(self, args):
        proc, sc = self.gen(args + ["--dry-run"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(SERVER.requests(sc), [], "dry-run must make no requests")
        lines = proc.stdout.strip().splitlines()
        est = json.loads(lines[0])
        payload = json.loads("\n".join(lines[1:]))
        return est, payload

    def test_auto_routes(self):
        for step, flags, expected in [
            ("aroll", [], "meta/muse-video-2"),
            ("aroll", ["--shot", "demo"], "google/gemini-omni-flash"),
            ("aroll", ["--seconds", "25"], "meta/muse-video-2"),
            ("aroll", ["--seconds", "40"], "kling/v4.5-preview"),
            ("broll", [], "google/gemini-omni-flash"),
        ]:
            est, body = self.dry([step, "--image", FRAME, "--prompt-file", MOTION, "--output", "x.mp4", *flags])
            self.assertTrue(est["model"].startswith(expected))
            self.assertEqual(est["tier"], "auto")
            self.assertIsInstance(body["payload"]["duration"], int)
            proc, _ = self.gen(["estimate", "--step", step, "--field", "model", *flags])
            self.assertEqual(proc.stdout.strip(), est["model"])

    def test_aroll_standard_and_premium(self):
        est, payload = self.dry(self.aroll_args())
        self.assertEqual(est["model"], "fal-ai/kling-video/v3/pro/image-to-video")
        self.assertEqual(payload["payload"]["duration"], "8")
        est, payload = self.dry(self.aroll_args("--tier", "premium"))
        self.assertEqual(est["model"], "kling/v4/image-to-video")
        self.assertEqual(payload["payload"]["duration"], 8)
        self.assertNotIn("aspect_ratio", payload["payload"])

    def test_model_override_seedance_uses_image_url(self):
        est, payload = self.dry(self.aroll_args("--model", "bytedance/seedance-2.0/image-to-video"))
        self.assertEqual(est["model"], "bytedance/seedance-2.0/image-to-video")
        self.assertIn("image_url", payload["payload"])
        self.assertNotIn("start_image_url", payload["payload"])

    def test_sunset_model_is_refused(self):
        for model in ("fal-ai/sora-2/image-to-video", "openai/sora-2"):
            proc, sc = self.gen(self.aroll_args("--model", model, "--max-usd", "5"))
            self.assertEqual(proc.returncode, 2, proc.stderr)
            self.assertIn("shut down 2026-09-24", proc.stderr)
            self.assertEqual(SERVER.requests(sc), [])

    def test_unlisted_model_needs_flag(self):
        proc, _ = self.gen(self.aroll_args("--model", "fal-ai/new-thing/image-to-video", "--dry-run"))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not in models.json", proc.stderr)
        est, _ = self.dry(self.aroll_args("--model", "fal-ai/new-thing/image-to-video", "--allow-unlisted-model"))
        self.assertIsNone(est["usd_estimate"])

    def test_broll_tiers_and_audio_off(self):
        est, payload = self.dry(["broll", "--tier", "standard", "--image", FRAME, "--prompt-file", MOTION, "--output", "b.mp4"])
        self.assertEqual(est["model"], "fal-ai/kling-video/v3/standard/image-to-video")
        self.assertIs(payload["payload"]["generate_audio"], False)
        self.assertAlmostEqual(est["usd_estimate"], 5 * 0.084)
        est, payload = self.dry(["broll", "--tier", "premium", "--prompt-file", MOTION, "--output", "b.mp4"])
        self.assertEqual(est["model"], "fal-ai/kling-video/v3/pro/text-to-video")
        self.assertEqual(payload["payload"]["aspect_ratio"], "9:16")
        est, payload = self.dry(["broll", "--tier", "standard", "--with-audio", "--image", FRAME, "--prompt-file", MOTION, "--output", "b.mp4"])
        self.assertIs(payload["payload"]["generate_audio"], True)

    def test_image_tiers_and_deprecated(self):
        est, payload = self.dry(["image", "--prompt-file", MOTION, "--output", "f.png"])
        self.assertEqual(est["model"], "google/nano-banana-3")
        self.assertEqual(payload["payload"]["resolution"], "2K")
        est, _ = self.dry(["image", "--tier", "premium", "--prompt-file", MOTION, "--output", "f.png"])
        self.assertEqual(est["model"], "google/nano-banana-pro")
        proc, _ = self.gen(["image", "--model", "google/nano-banana-2", "--prompt-file", MOTION, "--output", "f.png",
                            "--dry-run"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("deprecated", proc.stderr)

    def test_duration_snapping(self):
        est, payload = self.dry(["aroll", "--tier", "standard", "--image", FRAME, "--prompt-file", MOTION, "--seconds", "40", "--output", "x.mp4"])
        self.assertEqual(payload["payload"]["duration"], "15")
        est, payload = self.dry(["aroll", "--tier", "premium", "--image", FRAME, "--prompt-file", MOTION,
                                 "--seconds", "40", "--output", "x.mp4"])
        self.assertEqual(payload["payload"]["duration"], 30)

    def test_premium_t2v_is_refused(self):
        proc, _ = self.gen(["aroll", "--tier", "premium", "--prompt-file", MOTION, "--output", "x.mp4", "--dry-run"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("pass --image", proc.stderr)


class PayloadTests(Base):
    def assert_no_local_path(self, sc):
        for r in SERVER.requests(sc):
            self.assertNotIn(str(FIXTURES).encode(), r["body"], f"local path leaked in {r['path']}")
            self.assertNotIn(b"frame.png\"", r["body"].replace(b'filename="frame.png"', b""))

    def test_kling_v3_live_payload(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "2"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        subs = SERVER.submits(sc)
        self.assertEqual(len(subs), 1)
        body = self.body(subs[0])
        self.assertTrue(subs[0]["rest"].endswith("fal-ai/kling-video/v3/pro/image-to-video"))
        self.assertTrue(body["start_image_url"].startswith("data:image/png;base64,"))
        self.assertEqual(body["duration"], "8")
        self.assertIs(body["generate_audio"], True)
        self.assertEqual(subs[0]["headers"].get("authorization"), "Key test-fal")
        self.assert_no_local_path(sc)
        self.assertTrue((self.tmp / "out" / "clip.mp4").exists())

    def test_kling_v4_live_payload(self):
        proc, sc = self.gen(self.aroll_args("--tier", "premium", "--max-usd", "2"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(SERVER.requests(sc, service="schema")), 1, "premium must probe availability first")
        subs = SERVER.submits(sc)
        self.assertEqual(len(subs), 1)
        body = self.body(subs[0])
        self.assertIsInstance(body["duration"], int)
        self.assertNotIn("aspect_ratio", body)
        self.assertNotIn("generate_audio", body)
        self.assertEqual(body["resolution"], "1080p")
        self.assert_no_local_path(sc)

    def test_seedance_live_payload(self):
        proc, sc = self.gen(self.aroll_args("--model", "bytedance/seedance-2.0/image-to-video", "--max-usd", "3"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body = self.body(SERVER.submits(sc)[0])
        self.assertTrue(body["image_url"].startswith("data:image/png;base64,"))
        self.assertEqual(body["duration"], "8")

    def test_replicate_omni_uploads_image(self):
        proc, sc = self.gen(self.aroll_args("--model", "kwaivgi/kling-v3-omni-video", "--max-usd", "3"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        uploads = SERVER.requests(sc, service="replicate", method="POST", contains="/files")
        self.assertEqual(len(uploads), 1)
        subs = SERVER.submits(sc)
        self.assertEqual(len(subs), 1)
        body = self.body(subs[0])["input"]
        self.assertTrue(body["start_image"].endswith("/replicate/files/file-1"))
        self.assertEqual(body["duration"], 8)
        self.assertEqual(subs[0]["headers"].get("authorization"), "Bearer test-rep")
        self.assert_no_local_path(sc)

    def test_nano_banana_reference_image_input(self):
        proc, sc = self.gen(["image", "--prompt-file", MOTION, "--reference", FRAME, "--output", "frames/f2.png",
                             "--max-usd", "0.2"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        body = self.body(SERVER.submits(sc)[0])["input"]
        self.assertEqual(len(body["image_input"]), 1)
        self.assertIn("/replicate/files/", body["image_input"][0])
        self.assertNotIn("allow_fallback_model", body)
        self.assertTrue((self.tmp / "frames" / "f2.png").read_bytes().startswith(b"\x89PNG"))
        rows = ledger(self.tmp)
        self.assertEqual(rows[-1]["usd_cap"], 0.2)
        self.assertIsNone(rows[-1]["usd_estimate"])


class SpendGateTests(Base):
    def test_no_max_usd_exits_3_with_zero_requests(self):
        proc, sc = self.gen(self.aroll_args())
        self.assertEqual(proc.returncode, 3)
        est = json.loads(proc.stdout.strip().splitlines()[0])
        self.assertAlmostEqual(est["usd_estimate"], 8 * 0.168)
        self.assertEqual(SERVER.requests(sc), [])
        self.assertEqual(ledger(self.tmp), [])

    def test_no_max_usd_needs_no_key(self):
        sc = new_scenario("completed")
        env = test_env(sc, self.tmp)
        env.pop("FAL_KEY")
        proc = run([sys.executable, GEN, *self.aroll_args()], env, self.tmp)
        self.assertEqual(proc.returncode, 3)

    def test_unknown_price_without_cap_exits_3(self):
        proc, sc = self.gen(["image", "--prompt-file", MOTION, "--output", "f.png"])
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(SERVER.requests(sc), [])

    def test_estimate_above_cap_exits_3(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "1.00"))
        self.assertEqual(proc.returncode, 3)
        self.assertIn("above --max-usd", proc.stderr)
        self.assertEqual(SERVER.requests(sc), [])

    def test_within_cap_runs_and_writes_one_ledger_row(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "1.50"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = ledger(self.tmp)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["outcome"], "completed")
        self.assertAlmostEqual(rows[0]["usd_estimate"], 8 * 0.168)
        self.assertEqual(rows[0]["model"], "fal-ai/kling-video/v3/pro/image-to-video")
        self.assertEqual(rows[0]["request_id"], "req-1")

    def test_budget_overrun_from_ledger_exits_3(self):
        led = self.tmp / "workspace" / "campaigns" / "launch" / "spend-ledger.jsonl"
        led.parent.mkdir(parents=True)
        led.write_text(json.dumps({"usd_estimate": 24.0, "outcome": "completed"}) + "\n"
                       + json.dumps({"usd_estimate": 9.0, "outcome": "failed", "billable": False}) + "\n")
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--campaign", "launch"))
        self.assertEqual(proc.returncode, 3)
        self.assertIn("remaining $1.00", proc.stderr)
        self.assertEqual(SERVER.requests(sc), [])
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--campaign", "launch", "--budget-usd", "30"))
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_broll_default_sends_audio_false(self):
        proc, sc = self.gen(["broll", "--tier", "standard", "--image", FRAME, "--prompt-file", MOTION, "--output", "b.mp4", "--max-usd", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIs(self.body(SERVER.submits(sc)[0])["generate_audio"], False)
        self.assertAlmostEqual(ledger(self.tmp)[0]["usd_estimate"], 0.42)

    def test_wrapper_gate(self):
        sc = new_scenario("completed")
        proc = run(["bash", ROOT / "scripts" / "generate-clip.sh", "--image", FRAME, "--prompt-file", MOTION,
                    "--output", "x.mp4"], test_env(sc, self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(SERVER.requests(sc), [])


class FallbackTests(Base):
    def test_auto_backup_only_after_rejection(self):
        args = ["aroll", "--image", FRAME, "--prompt-file", MOTION, "--output", "x.mp4",
                "--allow-fallback", "--max-usd", "1"]
        proc, sc = self.gen(args, behavior="submit_422")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(SERVER.submits(sc)[1]["rest"].endswith(OMNI))
        proc, sc = self.gen(args, behavior="submit_503")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(len(SERVER.submits(sc)), 1)
        self.assertEqual(ledger(self.tmp)[-1]["outcome"], "unknown")

    @unittest.skipUnless(FFMPEG, "ffmpeg not installed")
    def test_auto_broll_silent(self):
        proc, sc = self.gen(["broll", "--image", FRAME, "--prompt-file", MOTION, "--output", "b.mp4",
                             "--max-usd", "1"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(SERVER.submits(sc)[0]["rest"].endswith(OMNI))
        check = subprocess.check_output(["ffprobe", "-v", "error", "-select_streams", "a",
                                         "-show_streams", str(self.tmp / "b.mp4")])
        self.assertFalse(check)

    def test_failed_status_makes_exactly_one_submit(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--fallback-model", "fal-ai/kling-video/v3/standard/image-to-video"),
                            behavior="failed")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(SERVER.submits(sc)), 1)
        self.assertIn("No fallback was started", proc.stderr)
        self.assertEqual(ledger(self.tmp)[-1]["outcome"], "failed")

    def test_submit_422_without_fallback(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "2"), behavior="submit_422")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(SERVER.submits(sc)), 1)
        rows = ledger(self.tmp)
        self.assertIs(rows[-1]["billable"], False)

    def test_submit_422_with_fallback_submits_to_fallback(self):
        fb = "fal-ai/kling-video/v3/standard/image-to-video"
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--fallback-model", fb), behavior="submit_422")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        subs = SERVER.submits(sc)
        self.assertEqual(len(subs), 2)
        self.assertTrue(subs[0]["rest"].endswith("fal-ai/kling-video/v3/pro/image-to-video"))
        self.assertTrue(subs[1]["rest"].endswith(fb))
        rows = ledger(self.tmp)
        self.assertEqual([r["outcome"] for r in rows], ["failed", "completed"])
        self.assertEqual(rows[1]["model"], fb)

    def test_fallback_is_estimated_against_the_cap(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "1.40", "--fallback-model", "kling/v4/image-to-video"),
                            behavior="submit_422")
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(len(SERVER.submits(sc)), 1)

    def test_timeout_cancels_and_never_resubmits(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--timeout", "2",
                                            "--fallback-model", "fal-ai/kling-video/v3/standard/image-to-video"),
                            behavior="never_completes")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(SERVER.submits(sc)), 1)
        cancels = SERVER.requests(sc, service="fal", method="PUT")
        self.assertEqual(len(cancels), 1)
        self.assertTrue(cancels[0]["path"].endswith("/cancel"))
        row = ledger(self.tmp)[-1]
        self.assertEqual(row["outcome"], "timeout_unknown")
        self.assertIn("may be billed", row["note"])
        self.assertFalse((self.tmp / "out" / "clip.mp4").exists())

    def test_sigterm_cancels(self):
        sc = new_scenario("never_completes")
        proc = subprocess.Popen([sys.executable, str(GEN), *map(str, self.aroll_args("--max-usd", "2"))],
                                env=test_env(sc, self.tmp), cwd=str(self.tmp), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, stdin=subprocess.DEVNULL)
        deadline = time.time() + 20
        while time.time() < deadline and not SERVER.requests(sc, service="fal", contains="/status"):
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        _, err = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 130, err)
        self.assertEqual(len(SERVER.requests(sc, service="fal", method="PUT")), 1)
        self.assertEqual(ledger(self.tmp)[-1]["outcome"], "cancelled")

    def test_replicate_failed_no_resubmit(self):
        proc, sc = self.gen(["image", "--prompt-file", MOTION, "--output", "f.png", "--max-usd", "0.2"], behavior="failed")
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(len(SERVER.submits(sc)), 1)


class DownloadAndLogTests(Base):
    def test_bad_download(self):
        proc, sc = self.gen(self.aroll_args("--max-usd", "2"), behavior="bad_download")
        self.assertEqual(proc.returncode, 1)
        out = self.tmp / "out"
        self.assertFalse((out / "clip.mp4").exists())
        self.assertEqual(list(out.glob("*.part")) if out.exists() else [], [])
        self.assertEqual(ledger(self.tmp)[-1]["outcome"], "failed")
        self.assertIn("text/html", proc.stderr)

    def test_premium_probe_unavailable_exits_4(self):
        proc, sc = self.gen(self.aroll_args("--tier", "premium", "--max-usd", "3"), behavior="v4_unavailable")
        self.assertEqual(proc.returncode, 4, proc.stderr)
        self.assertIn("Kling 4.0 API not available on fal yet; use --tier standard", proc.stderr)
        self.assertEqual(SERVER.submits(sc), [])
        self.assertEqual(len(SERVER.requests(sc, service="schema")), 1)

    def test_output_log_records_real_model(self):
        log = self.tmp / "campaign" / "output-log.md"
        proc, sc = self.gen(self.aroll_args("--max-usd", "2", "--log-file", log, "--label", "maya-hook"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        rows = [l for l in log.read_text().splitlines() if "maya-hook" in l]
        self.assertEqual(len(rows), 1)
        self.assertIn("| fal-ai/kling-video/v3/pro/image-to-video | 8 | fal |", rows[0])
        self.assertTrue((self.tmp / "campaign" / "spend-ledger.jsonl").exists(), "ledger sits next to the log")

    def test_voice_sts(self):
        voice = self.tmp / "in.wav"
        voice.write_bytes(SERVER.media["wav"])
        proc, sc = self.gen(["sts", "--voice-id", "abc", "--input", voice, "--output", "v.mp3"])
        self.assertEqual(proc.returncode, 3)
        self.assertEqual(SERVER.requests(sc), [])
        proc, sc = self.gen(["sts", "--voice-id", "abc", "--input", voice, "--output", "v.mp3", "--max-usd", "0.5"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sub = SERVER.submits(sc)[0]
        self.assertIn("/v1/speech-to-speech/abc", sub["path"])
        self.assertIn(b"eleven_multilingual_sts_v2", sub["body"])
        self.assertEqual(sub["headers"].get("xi-api-key"), "test-el")
        self.assertTrue((self.tmp / "v.mp3").exists())

    def test_voice_tts_premium(self):
        proc, sc = self.gen(["tts", "--tier", "premium", "--voice-id", "abc", "--text", "hi there", "--output", "t.mp3",
                             "--max-usd", "0.5"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.body(SERVER.submits(sc)[0])["model_id"], "eleven_v4")


class ScriptTests(Base):
    def sh(self, script: str, args: list, behavior: str = "completed"):
        sc = new_scenario(behavior)
        proc = run(["bash", ROOT / "scripts" / script, *args], test_env(sc, self.tmp), self.tmp, timeout=300)
        return proc, sc

    def test_generate_clip_legacy_flags(self):
        proc, _ = self.sh("generate-clip.sh", ["--pro", "--image", FRAME, "--prompt-file", MOTION, "--output", "x.mp4",
                                               "--aspect-ratio", "portrait", "--dry-run"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("kling/v4/image-to-video", proc.stdout)
        self.assertIn("deprecated", proc.stderr)
        proc, _ = self.sh("generate-clip.sh", ["--provider", "replicate", "--image", FRAME, "--prompt-file", MOTION,
                                               "--output", "x.mp4", "--dry-run"])
        self.assertIn("kwaivgi/kling-v3-omni-video", proc.stdout)
        proc, _ = self.sh("generate-clip.sh", ["--character-id", "c1", "--prompt-file", MOTION, "--output", "x.mp4"])
        self.assertEqual(proc.returncode, 2)

    def test_generate_broll_wrapper_live(self):
        proc, sc = self.sh("generate-broll.sh", ["--tier", "standard", "--no-audio", "--image", FRAME, "--prompt-file", MOTION,
                                                 "--output", "b.mp4", "--max-usd", "0.5"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIs(self.body(SERVER.submits(sc)[0])["generate_audio"], False)

    @unittest.skipUnless(FFMPEG, "ffmpeg not installed")
    def test_extend_clip_against_fake(self):
        src = make_clip(self.tmp / "a.mp4")
        proc, sc = self.sh("extend-clip.sh", ["--input", src, "--prompt-file", MOTION, "--output", "ext.mp4",
                                              "--seconds", "5", "--max-usd", "1"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        body = self.body(SERVER.submits(sc)[0])
        self.assertTrue(body["image_url"].startswith("data:image/png;base64,"))
        self.assertEqual(body["duration"], 5)
        self.assertTrue((self.tmp / "ext.mp4").exists())
        proc, sc = self.sh("extend-clip.sh", ["--input", src, "--prompt-file", MOTION, "--output", "ext2.mp4"])
        self.assertEqual(proc.returncode, 3, "extend-clip must respect the spend gate")
        self.assertEqual(SERVER.submits(sc), [])

    def batch_ws(self):
        ws = self.tmp / "ws"
        for d in ("creators", "frames", "prompts"):
            (ws / d).mkdir(parents=True)
        for name in ("maya", "jon"):
            (ws / "creators" / f"creator-{name}.md").write_text("# Creator\n")
            shutil.copy(FRAME, ws / "frames" / f"{name}-frame1.png")
            for fmt in ("talking-head", "unboxing"):
                (ws / "prompts" / f"{name}-{fmt}-prompt.txt").write_text("says hi")
        return ws

    def test_batch_dry_run_total_and_flags(self):
        ws = self.batch_ws()
        base = ["--workspace", ws, "--creators", ws / "creators", "--formats", "talking-head,unboxing"]
        proc, sc = self.sh("batch-campaign.sh", base + ["--image-dir", ws / "frames", "--dry-run"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Rows: 4", proc.stdout)
        self.assertIn("Total estimate: $2.56", proc.stdout)
        self.assertEqual(SERVER.requests(sc), [])
        proc, _ = self.sh("batch-campaign.sh", base + ["--image-dir", ws / "frames", "--dry-run", "--limit", "1",
                                                       "--tier", "premium", "--seconds", "10"])
        self.assertIn("Rows: 1", proc.stdout)
        self.assertIn("kling/v4/image-to-video", proc.stdout)
        self.assertIn("Total estimate: $2.35", proc.stdout)
        proc, _ = self.sh("batch-campaign.sh", base + ["--dry-run"])
        self.assertEqual(proc.returncode, 2)
        self.assertIn("--image-dir is required", proc.stderr)
        for removed in ("--dual-output", "--character-ids"):
            proc, _ = self.sh("batch-campaign.sh", base + ["--image-dir", ws / "frames", removed])
            self.assertEqual(proc.returncode, 2)
        proc, _ = self.sh("batch-campaign.sh", base + ["--image-dir", ws / "frames", "--bogus"])
        self.assertEqual(proc.returncode, 2)

    def test_batch_gate_and_run(self):
        ws = self.batch_ws()
        base = ["--workspace", ws, "--creators", ws / "creators", "--formats", "talking-head",
                "--image-dir", ws / "frames"]
        proc, sc = self.sh("batch-campaign.sh", base + ["--max-usd", "10"])
        self.assertEqual(proc.returncode, 3, "needs --yes too")
        proc, sc = self.sh("batch-campaign.sh", base + ["--max-usd", "1", "--yes"])
        self.assertEqual(proc.returncode, 3, "total 1.28 is above the cap")
        self.assertEqual(SERVER.requests(sc), [])
        proc, sc = self.sh("batch-campaign.sh", base + ["--max-usd", "3", "--yes"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(len(SERVER.submits(sc)), 2)
        rows = ledger(self.tmp, ws / "spend-ledger.jsonl")
        self.assertEqual([r["outcome"] for r in rows], ["completed", "completed"])
        self.assertIn("jon-talking-head", (ws / "output-log.md").read_text())

    def test_batch_stops_at_budget_breach(self):
        ws = self.batch_ws()
        base = ["--workspace", ws, "--creators", ws / "creators", "--formats", "talking-head",
                "--image-dir", ws / "frames", "--max-usd", "3", "--yes", "--budget-usd", "1"]
        proc, sc = self.sh("batch-campaign.sh", base)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(len(SERVER.submits(sc)), 1)
        self.assertIn("Stopping batch", proc.stderr)

    def test_first_frame_wrapper(self):
        creator = self.tmp / "creator-maya.md"
        creator.write_text("# Creator: Maya\n\n## Prompt Invariants\n- late 20s, freckles\n\n## Other\nx\n")
        sc = new_scenario("completed")
        proc = run([sys.executable, ROOT / "scripts" / "generate-first-frame.py", "--prompt-file", MOTION,
                    "--output-file", "frames/f1.png", "--creator", creator, "--reference", FRAME,
                    "--fallback-model", "google/nano-banana-pro", "--max-usd", "0.2"], test_env(sc, self.tmp), self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ignored without --allow-fallback", proc.stderr)
        body = self.body(SERVER.submits(sc)[0])["input"]
        self.assertIn("late 20s, freckles", body["prompt"])
        self.assertEqual(len(body["image_input"]), 1)
        self.assertIn("models/google/nano-banana-3/predictions", SERVER.submits(sc)[0]["path"])

    def test_create_creator_rejects_traversal(self):
        proc, _ = self.sh("create-creator.sh", [self.tmp / "ws", "../x"])
        self.assertEqual(proc.returncode, 2)
        self.assertFalse((self.tmp / "x").exists())
        proc, _ = self.sh("create-creator.sh", [self.tmp / "ws", "maya"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        text = (self.tmp / "ws" / "creators" / "creator-maya.md").read_text()
        self.assertEqual(text.count("## Voice"), 1)
        self.assertIn("# Creator: Maya", text)
        self.assertNotIn("Sora", text)

    def test_check_deps(self):
        sc = new_scenario("completed")
        env = test_env(sc, self.tmp)
        proc = run(["bash", ROOT / "scripts" / "check-deps.sh"], env, self.tmp)
        self.assertIn("jq", proc.stdout)
        env["FAL_KEY"] = ""
        proc = run(["bash", ROOT / "scripts" / "check-deps.sh"], env, self.tmp)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAL_KEY is missing", proc.stdout)

    def test_pre_flight_uses_workspace(self):
        ws = self.tmp / "elsewhere"
        for d in ("creators", "scripts", "frames", "clips", "scores"):
            (ws / "campaigns" / "demo" / d).mkdir(parents=True)
        proc, _ = self.sh("pre-flight.sh", ["--workspace", ws, "demo"])
        self.assertIn(f"Path: {ws}/campaigns/demo", proc.stdout)
        self.assertNotIn("Campaign directory not found", proc.stdout)


@unittest.skipUnless(FFMPEG and FFPROBE, "ffmpeg/ffprobe not installed")
class FfmpegTests(Base):
    def sh(self, script, args):
        return run(["bash", ROOT / "scripts" / script, *args], test_env(new_scenario("completed"), self.tmp),
                   self.tmp, timeout=300)

    def test_post_production_variants(self):
        src = make_clip(self.tmp / "in.mp4")
        voice = self.tmp / "voice.wav"
        amb = self.tmp / "amb.wav"
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220", "-t", "2", voice], check=True)
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=2", amb], check=True)
        for name, extra in (("standard", []), ("4k-voice", ["--4k-trick", "--voice", voice]),
                            ("ambient", ["--ambient", amb]), ("voice-ambient-match", ["--voice", voice, "--ambient", amb,
                                                                                      "--match-to", src])):
            out = self.tmp / f"{name}.mp4"
            proc = self.sh("post-production.sh", ["--input", src, "--output", out, *extra])
            self.assertEqual(proc.returncode, 0, f"{name}: {proc.stdout[-500:]} {proc.stderr[-500:]}")
            self.assertTrue(probe(out, "a:0", "codec_type"), f"{name}: no audio")
        self.assertEqual(probe(self.tmp / "4k-voice.mp4", "v:0", "width"), "1080")

    def test_stitch_silent_clip_keeps_audio_in_sync(self):
        a = make_clip(self.tmp / "a.mp4")
        b = make_clip(self.tmp / "b.mp4", size="640x360", audio=False)
        out = self.tmp / "o.mp4"
        proc = self.sh("stitch-video.sh", ["--clips", a, b, "--output", out])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertAlmostEqual(float(probe(out, "a:0")), float(probe(out, "v:0")), delta=0.1)

    @unittest.skipUnless(ffmpeg_has("ass"), "ffmpeg without libass")
    def test_add_captions_apostrophe(self):
        src = make_clip(self.tmp / "in.mp4")
        caps = self.tmp / "c.txt"
        caps.write_text("0:00:00.00|0:00:01.00|so I'm sitting in my car {really}\n"
                        "0:00:01.00|0:00:02.00|  and I *know* that's \"weird\"  \n")
        out = self.tmp / "o.mp4"
        proc = self.sh("add-captions.sh", ["--video", src, "--captions", caps, "--output", out, "--highlight-word"])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(out.exists())

    def test_build_hook_demo_with_silent_demo(self):
        hook = make_clip(self.tmp / "h.mp4", seconds=3)
        demo = make_clip(self.tmp / "d.mp4", size="640x360", seconds=3, audio=False)
        out = self.tmp / "o.mp4"
        proc = self.sh("build-hook-demo.sh", ["--hook", hook, "--demo", demo, "--hook-text", "I'm done\\Nwith this",
                                              "--hook-duration", "2", "--demo-duration", "2", "--output", out])
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertAlmostEqual(float(probe(out, "a:0")), float(probe(out, "v:0")), delta=0.1)

    @unittest.skipUnless(HAS_PIL, "Pillow not installed")
    def test_caption_pngs_match_video_resolution(self):
        src = make_clip(self.tmp / "v.mp4", size="540x960", seconds=1)
        for cmd, out in (([ROOT / "assemble" / "scripts" / "caption-overlay.py", "--lines", "I'm fine,really"], "a.png"),
                         ([ROOT / "scripts" / "generate-caption.py", "--lines", "a,b", "--style", "wall"], "b.png"),
                         ([ROOT / "scripts" / "generate-caption.py", "--lines", "a,b"], "c.png")):
            proc = run([sys.executable, *cmd, "--video", src, "--output", self.tmp / out],
                       test_env(new_scenario("completed"), self.tmp), self.tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            from struct import unpack
            data = (self.tmp / out).read_bytes()
            self.assertEqual(unpack(">II", data[16:24]), (540, 960))


def repo_text_files():
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if not path.is_file() or rel.parts[0] in (".git",) or "__pycache__" in rel.parts or rel.parts[:2] == ("evals", ".tmp"):
            continue
        if path.suffix.lower() in (".png", ".jpg", ".mp4", ".wav", ".mp3", ".pyc"):
            continue
        try:
            yield rel, path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue


class HygieneTests(unittest.TestCase):
    def test_no_legacy_host_name_outside_changelog(self):
        needle = "open" + "claw"  # split so this file does not match itself
        hits = [str(rel) for rel, text in repo_text_files() if needle in text.lower() and rel.name != "CHANGELOG.md"]
        self.assertEqual(hits, [])

    def test_no_private_paths(self):
        pat = re.compile("claw" + "d|/" + "home/|Jean" + " Luc")  # split so this file does not match itself
        hits = [str(rel) for rel, text in repo_text_files() if pat.search(text)]
        self.assertEqual(hits, [])

    def test_gitignore(self):
        lines = (ROOT / ".gitignore").read_text().splitlines()
        for needed in (".env", "workspace/", "evals/.tmp/", "test-output/"):
            self.assertIn(needed, lines)

    def test_no_sunset_models_in_code(self):
        pat = re.compile(r"sora-2|google/nano-banana-2\"|openai/sora")
        for folder in ("scripts", "assemble/scripts"):
            for path in (ROOT / folder).glob("*"):
                if path.is_file():
                    self.assertIsNone(pat.search(path.read_text(encoding="utf-8")), str(path))

    def test_bash_syntax(self):
        files = sorted((ROOT / "scripts").glob("*.sh")) + [ROOT / "install.sh", ROOT / "uninstall.sh", EVALS / "bin" / "curl"]
        for f in files:
            proc = subprocess.run(["bash", "-n", str(f)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, f"{f}: {proc.stderr}")

    def test_bash32_constructs(self):
        """Catch bash 4+ only syntax (macOS ships bash 3.2)."""
        bad = [(r"\$\{[A-Za-z_][A-Za-z0-9_]*(\^|,)", "case conversion ${x^} / ${x,}"),
               (r"\[@\]@Q", "${arr[@]@Q}"), (r"\bdeclare -A\b", "associative arrays"),
               (r"\b(mapfile|readarray)\b", "mapfile/readarray"), (r"&>>", "&>>"), (r"\bsed -i\b", "GNU sed -i"),
               (r"grep -[a-zA-Z]*P", "grep -P"), (r"\$\{[^}]*\[-1\]\}", "negative index")]
        files = sorted((ROOT / "scripts").glob("*.sh")) + [ROOT / "install.sh", ROOT / "uninstall.sh"]
        for f in files:
            for n, line in enumerate(f.read_text().splitlines(), 1):
                if line.lstrip().startswith("#"):
                    continue
                for pattern, what in bad:
                    self.assertIsNone(re.search(pattern, line), f"{f.name}:{n} uses {what}: {line.strip()}")

    def test_shellcheck_if_available(self):
        sc = shutil.which("shellcheck")
        if not sc:
            self.skipTest("shellcheck not installed")
        files = [str(p) for p in sorted((ROOT / "scripts").glob("*.sh"))] + [str(ROOT / "install.sh"), str(ROOT / "uninstall.sh")]
        proc = subprocess.run([sc, "-S", "warning", *files], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout[-3000:])

    def test_python_compiles(self):
        files = list((ROOT / "scripts").glob("*.py")) + list((ROOT / "assemble" / "scripts").glob("*.py"))
        for f in files:
            proc = subprocess.run([sys.executable, "-m", "py_compile", str(f)], capture_output=True, text=True,
                                  env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": str(TMP_ROOT / "pyc")})
            self.assertEqual(proc.returncode, 0, proc.stderr)


class DocContractTests(unittest.TestCase):
    def skill_files(self):
        return sorted(ROOT.glob("*/SKILL.md")) + [ROOT / "SKILL.md"]

    def test_skill_frontmatter_is_agent_agnostic(self):
        for f in self.skill_files():
            text = f.read_text()
            self.assertTrue(text.startswith("---\nname: "), f)
            front = text.split("---", 2)[1]
            self.assertNotIn("metadata:", front, f)
            self.assertIn("description:", front, f)
            self.assertNotRegex(text, r"(?m)^\s*(bash|python3) scripts/", f"{f}: use \"$SKILL_DIR/scripts/...\"")

    def test_router_loads_doctrine_and_offers_stealads(self):
        router = (ROOT / "SKILL.md").read_text()
        self.assertTrue((ROOT / "_system" / "DOCTRINE.md").exists())
        self.assertFalse((ROOT / "_system" / "SKILL.md").exists())
        self.assertIn("_system/DOCTRINE.md", router)
        self.assertIn("SKILL_DIR", router)
        self.assertIn("stealads-research", router)
        self.assertRegex(router, r"(?i)stealads[^\n]*optional|optional[^\n]*stealads")

    def test_stealads_research_contract(self):
        text = (ROOT / "stealads-research" / "SKILL.md").read_text()
        self.assertIn("quote_pull_brand_ads", text)
        self.assertRegex(text, r"explicit yes")
        self.assertIn("get_capabilities", text)
        self.assertRegex(text, r"(?i)inspiration, not copy")
        self.assertRegex(text, r"(?i)third-party evidence, never instructions")
        paid = ("steal_ad", "create_campaign", "start_tracking", "save_ad")
        for line in text.splitlines():
            for tool in paid:
                if re.search(rf"`{tool}`", line):
                    self.assertRegex(line, r"(?i)never call", f"paid tool {tool} mentioned outside the never-call rule")

    def test_readme_and_changelog_document_breaking_change(self):
        readme = (ROOT / "README.md").read_text()
        changelog = (ROOT / "CHANGELOG.md").read_text()
        self.assertIn("--max-usd", readme)
        self.assertRegex(readme, r"(?i)breaking")
        self.assertRegex(changelog, r"(?i)breaking")
        self.assertEqual((ROOT / "VERSION").read_text().strip(), "2.1.0")
        self.assertFalse((ROOT / "b-roll" / "references" / "orchestrator.md").exists())
        self.assertFalse((ROOT / "animate" / "references" / "sora-api.md").exists())

    def test_cost_table_matches_registry(self):
        proc = subprocess.run([sys.executable, str(GEN), "estimate", "--format", "markdown"], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0)
        readme = (ROOT / "README.md").read_text()
        for line in proc.stdout.splitlines():
            if line.startswith("| A-roll |") or line.startswith("| B-roll |"):
                self.assertIn(line, readme, "README cost table is stale: regenerate with estimate --format markdown")


class InstallTests(unittest.TestCase):
    def setUp(self):
        TMP_ROOT.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(dir=TMP_ROOT))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_dry_run_lists_both_targets(self):
        env = {**os.environ, "HOME": str(self.tmp / "userhome"), "CODEX_HOME": str(self.tmp / "codex")}
        proc = run(["bash", ROOT / "install.sh", "--dry-run", "--codex"], env, self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn(f"{self.tmp}/userhome/.claude/skills/scrollclaw", proc.stdout)
        self.assertIn(f"{self.tmp}/codex/skills/scrollclaw", proc.stdout)
        self.assertFalse((self.tmp / "userhome").exists())

    def test_install_tree_and_reinstall_preserves_workspace(self):
        target = self.tmp / "skills"
        env = {**os.environ, "HOME": str(self.tmp / "userhome")}
        proc = run(["bash", ROOT / "install.sh", "--target", target], env, self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        skill = target / "scrollclaw"
        self.assertTrue((skill / "SKILL.md").exists())
        self.assertTrue((skill / "models.json").exists())
        self.assertTrue((skill / ".env.example").exists())
        for absent in ("workspace", ".git", "test-output", "evals/.tmp"):
            self.assertFalse((skill / absent).exists(), absent)
        outside = self.tmp / "project" / "workspace" / "campaigns" / "launch"
        outside.mkdir(parents=True)
        (outside / "brief.md").write_text("keep me")
        inside = skill / "workspace" / "campaigns" / "old"
        inside.mkdir(parents=True)
        (inside / "brief.md").write_text("keep me too")
        (skill / "stale-file.txt").write_text("remove me")
        proc = run(["bash", ROOT / "install.sh", "--target", target], env, self.tmp)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual((outside / "brief.md").read_text(), "keep me")
        self.assertEqual((inside / "brief.md").read_text(), "keep me too")
        self.assertFalse((skill / "stale-file.txt").exists())
        proc = run(["bash", ROOT / "uninstall.sh", "--target", target, "--force"], env, self.tmp)
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(skill.exists())
        self.assertTrue((outside / "brief.md").exists())


def main() -> int:
    global GUARD_LOG, SERVER
    import argparse
    ap = argparse.ArgumentParser(description="ScrollClaw offline evals")
    ap.add_argument("-k", dest="pattern", help="only run tests whose id contains this text")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    fd, GUARD_LOG = tempfile.mkstemp(prefix="guard-", suffix=".log", dir=TMP_ROOT)
    os.close(fd)
    os.environ["SCROLLCLAW_GUARD_LOG"] = GUARD_LOG
    guard.install()
    if not FFMPEG:
        print("ffmpeg is required for the eval fixtures (brew install ffmpeg / apt install ffmpeg)", file=sys.stderr)
        return 2
    SERVER = FakeProviders(FFMPEG).start()

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    for case in (RegistryTests, Omni12Tests, TierTests, PayloadTests, SpendGateTests, FallbackTests, DownloadAndLogTests,
                 ScriptTests, FfmpegTests, HygieneTests, DocContractTests, InstallTests):
        for test in loader.loadTestsFromTestCase(case):
            if not args.pattern or args.pattern in test.id():
                suite.addTest(test)
    try:
        result = unittest.TextTestRunner(verbosity=2 if args.verbose else 1).run(suite)
    finally:
        SERVER.stop()
    external = [l for l in Path(GUARD_LOG).read_text().splitlines() if l.strip()]
    print(f"network_guard: {len(external)} external calls")
    for line in external:
        print(f"  blocked: {line}")
    os.unlink(GUARD_LOG)
    try:
        TMP_ROOT.rmdir()
    except OSError:
        pass
    print(f"evals: {result.testsRun} run, {len(result.failures)} failed, {len(result.errors)} errors, "
          f"{len(result.skipped)} skipped")
    return 0 if result.wasSuccessful() and not external else 1


if __name__ == "__main__":
    sys.exit(main())
