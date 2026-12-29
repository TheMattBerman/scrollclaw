"""Local fixture server that impersonates fal, Replicate and ElevenLabs for the evals.

Every URL carries a scenario: http://127.0.0.1:PORT/s/<scenario>/<service>/...
The behavior is the part of the scenario before "~" (the rest just keeps tests apart):

    completed       fal: IN_QUEUE -> IN_PROGRESS -> COMPLETED, valid media download
    failed          fal/Replicate: job reports FAILED / failed
    submit_422      the FIRST submit in this scenario is rejected with HTTP 422 (no request id)
    never_completes status stays IN_PROGRESS forever (timeout path)
    bad_download    completes, but the media URL returns an HTML error page
    v4_unavailable  the fal OpenAPI schema probe returns 404
    omni_unavailable  the fal OpenAPI schema probe returns 404 for Gemini Omni 1.2 Flash

Services: fal (queue), schema (fal OpenAPI), replicate (API), replicate-web (llms.txt
pages), el (ElevenLabs API), el-docs (ElevenLabs model docs), files (media downloads).
Every request is recorded for assertions.
"""
from __future__ import annotations

import json
import struct
import subprocess
import tempfile
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


def tiny_png(width: int = 8, height: int = 8) -> bytes:
    raw = b"".join(b"\x00" + b"\x80\x40\x20" * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def make_media(ffmpeg: str = "ffmpeg") -> dict:
    """Tiny valid MP4 (video+audio) and WAV made with ffmpeg at test time."""
    out = {}
    with tempfile.TemporaryDirectory() as tmp:
        mp4 = Path(tmp) / "clip.mp4"
        wav = Path(tmp) / "voice.wav"
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=180x320:rate=15",
                        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=22050", "-t", "1",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(mp4)], check=True)
        subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:sample_rate=22050",
                        "-t", "1", str(wav)], check=True)
        out["mp4"] = mp4.read_bytes()
        out["wav"] = wav.read_bytes()
    out["png"] = tiny_png()
    return out


V4_SCHEMA_PROPS = {
    "prompt": {"type": "string"}, "start_image_url": {"type": "string"},
    "duration": {"type": "integer", "minimum": 3, "maximum": 30},
    "resolution": {"type": "string", "enum": ["720p", "1080p", "4k"]}, "hdr": {"type": "boolean"},
}
V3_SCHEMA_PROPS = {
    "prompt": {"type": "string"}, "start_image_url": {"type": "string"},
    "duration": {"type": "string", "enum": [str(i) for i in range(3, 16)]},
    "generate_audio": {"type": "boolean"}, "aspect_ratio": {"type": "string"},
}
OMNI12_PROPS = {
    "prompt": {"type": "string", "maxLength": 20000}, "image_url": {"type": "string"},
    "end_image_url": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    "duration": {"type": "integer", "minimum": 3, "maximum": 15, "default": 8},
    "aspect_ratio": {"type": "string", "enum": ["16:9", "9:16"], "default": "16:9"},
    "resolution": {"type": "string", "enum": ["360p", "720p", "1080p", "4k"], "default": "720p"},
}
SEEDANCE_PROPS = {
    "prompt": {"type": "string"}, "image_url": {"type": "string"},
    "duration": {"type": "string", "enum": ["auto"] + [str(i) for i in range(4, 16)]},
    "generate_audio": {"type": "boolean"}, "aspect_ratio": {"type": "string"}, "resolution": {"type": "string"},
}


class Recorder:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests: list = []
        self.counters: dict = {}
        self.polls: dict = {}

    def add(self, item: dict) -> None:
        with self.lock:
            self.requests.append(item)

    def for_scenario(self, scenario: str) -> list:
        with self.lock:
            return [r for r in self.requests if r["scenario"] == scenario]

    def bump(self, key: str) -> int:
        with self.lock:
            self.counters[key] = self.counters.get(key, 0) + 1
            return self.counters[key]


class FakeProviders:
    def __init__(self, ffmpeg: str = "ffmpeg"):
        self.media = make_media(ffmpeg)
        self.rec = Recorder()
        handler = self._handler()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> "FakeProviders":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def scenario_base(self, scenario: str) -> str:
        return f"{self.base}/s/{scenario}"

    def requests(self, scenario: str, service: str | None = None, method: str | None = None,
                 contains: str | None = None) -> list:
        out = []
        for r in self.rec.for_scenario(scenario):
            if service and r["service"] != service:
                continue
            if method and r["method"] != method:
                continue
            if contains and contains not in r["path"]:
                continue
            out.append(r)
        return out

    def submits(self, scenario: str) -> list:
        """Generation submits only (fal model POSTs and Replicate prediction POSTs)."""
        out = []
        for r in self.rec.for_scenario(scenario):
            if r["method"] != "POST":
                continue
            if r["service"] == "fal" and not r["rest"].startswith("requests/"):
                out.append(r)
            elif r["service"] == "replicate" and r["rest"].endswith("/predictions"):
                out.append(r)
            elif r["service"] == "el":
                out.append(r)
        return out

    # ------------------------------------------------------------------
    def _handler(self):
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):  # silence
                pass

            def _send(self, status: int, body: bytes, ctype: str = "application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, status: int, obj):
                self._send(status, json.dumps(obj).encode("utf-8"))

            def _dispatch(self, method: str):
                parsed = urlparse(self.path)
                parts = parsed.path.strip("/").split("/")
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                if len(parts) < 3 or parts[0] != "s":
                    return self._json(404, {"detail": "unknown route"})
                scenario, service = parts[1], parts[2]
                rest = "/".join(parts[3:])
                behavior = scenario.split("~", 1)[0]
                parsed_json = None
                try:
                    parsed_json = json.loads(body) if body and body[:1] in b"{[" else None
                except ValueError:
                    parsed_json = None
                outer.rec.add({"scenario": scenario, "service": service, "method": method, "path": parsed.path,
                               "rest": rest, "query": parse_qs(parsed.query), "body": body, "json": parsed_json,
                               "headers": {k.lower(): v for k, v in self.headers.items()}})
                root = f"{outer.base}/s/{scenario}"
                handler = getattr(self, "_svc_" + service.replace("-", "_"), None)
                if handler is None:
                    return self._json(404, {"detail": "unknown service"})
                return handler(method, rest, body, parsed_json, behavior, scenario, root, parse_qs(parsed.query))

            def do_GET(self):
                self._dispatch("GET")

            def do_POST(self):
                self._dispatch("POST")

            def do_PUT(self):
                self._dispatch("PUT")

            # --- fal queue -------------------------------------------------
            def _svc_fal(self, method, rest, body, js, behavior, scenario, root):
                fal = f"{root}/fal"
                if method == "POST" and not rest.startswith("requests/"):
                    n = outer.rec.bump(f"{scenario}:fal-submit")
                    if behavior == "submit_503":
                        return self._json(503, {})
                    if behavior == "submit_422" and n == 1:
                        return self._json(422, {"detail": [{"msg": "invalid input"}]})
                    rid = f"req-{n}"
                    return self._json(200, {"request_id": rid, "status_url": f"{fal}/requests/{rid}/status",
                                            "response_url": f"{fal}/requests/{rid}",
                                            "cancel_url": f"{fal}/requests/{rid}/cancel"})
                bits = rest.split("/")
                if len(bits) >= 2 and bits[0] == "requests":
                    rid = bits[1]
                    tail = bits[2] if len(bits) > 2 else ""
                    if tail == "cancel" and method == "PUT":
                        return self._json(202, {"status": "CANCELLATION_REQUESTED"})
                    if tail == "status":
                        n = outer.rec.bump(f"{scenario}:{rid}:poll")
                        if behavior == "never_completes":
                            return self._json(202, {"status": "IN_PROGRESS"})
                        if behavior == "failed" and n >= 2:
                            return self._json(200, {"status": "FAILED", "error": "content policy"})
                        if n == 1:
                            return self._json(202, {"status": "IN_QUEUE", "queue_position": 0})
                        if n == 2 and behavior != "failed":
                            return self._json(202, {"status": "IN_PROGRESS"})
                        return self._json(200, {"status": "COMPLETED"})
                    if tail == "" and method == "GET":
                        url = f"{root}/files/{rid}.mp4"
                        return self._json(200, {"video": {"url": url, "content_type": "video/mp4"}})
                return self._json(404, {"detail": "not found"})

            # --- fal OpenAPI schema ---------------------------------------
            def _svc_schema(self, method, rest, body, js, behavior, scenario, root, query=None):
                endpoint = (query or {}).get("endpoint_id", [""])[0]
                if behavior == "v4_unavailable" and endpoint.startswith("kling/v4"):
                    return self._json(404, {"detail": "endpoint not found"})
                if behavior == "omni_unavailable" and endpoint.startswith("google/gemini-omni-flash/"):
                    return self._json(404, {"detail": "endpoint not found"})
                if "sora-2" in endpoint:
                    return self._json(404, {"detail": "endpoint not found"})
                if endpoint.startswith("kling/v4"):
                    props = V4_SCHEMA_PROPS
                elif endpoint.startswith(("google/gemini-omni-flash/", "meta/muse-video-2/")):
                    props = OMNI12_PROPS
                elif endpoint.startswith("bytedance/"):
                    props = SEEDANCE_PROPS
                else:
                    props = dict(V3_SCHEMA_PROPS)
                    if "image-to-video" not in endpoint:
                        props.pop("start_image_url")
                doc = {"openapi": "3.1.0", "paths": {f"/{endpoint}": {"post": {"requestBody": {"content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/Input"}}}}}}},
                    "components": {"schemas": {"Input": {"type": "object", "properties": props}}}}
                return self._json(200, doc)

            # --- media downloads ------------------------------------------
            def _svc_files(self, method, rest, body, js, behavior, scenario, root, query=None):
                if behavior == "bad_download":
                    return self._send(200, b"<html><body>502 Bad Gateway</body></html>", "text/html")
                if rest.endswith(".png"):
                    return self._send(200, outer.media["png"], "image/png")
                if rest.endswith(".wav"):
                    return self._send(200, outer.media["wav"], "audio/wav")
                return self._send(200, outer.media["mp4"], "video/mp4")

            # --- Replicate --------------------------------------------------
            def _svc_replicate(self, method, rest, body, js, behavior, scenario, root, query=None):
                rep = f"{root}/replicate"
                if method == "POST" and rest == "files":
                    n = outer.rec.bump(f"{scenario}:upload")
                    return self._json(201, {"id": f"file-{n}", "urls": {"get": f"{rep}/files/file-{n}"}})
                if method == "POST" and rest.startswith("models/") and rest.endswith("/predictions"):
                    model = rest[len("models/"):-len("/predictions")]
                    n = outer.rec.bump(f"{scenario}:rep-submit")
                    if behavior == "submit_422" and n == 1:
                        return self._json(422, {"detail": "invalid input"})
                    pid = f"pred-{n}"
                    outer.rec.counters[f"{scenario}:{pid}:model"] = model
                    return self._json(201, {"id": pid, "status": "starting",
                                            "urls": {"get": f"{rep}/predictions/{pid}",
                                                     "cancel": f"{rep}/predictions/{pid}/cancel"}})
                bits = rest.split("/")
                if len(bits) >= 2 and bits[0] == "predictions":
                    pid = bits[1]
                    if len(bits) > 2 and bits[2] == "cancel":
                        return self._json(200, {"id": pid, "status": "canceled"})
                    n = outer.rec.bump(f"{scenario}:{pid}:poll")
                    if behavior == "never_completes" or n == 1:
                        return self._json(200, {"id": pid, "status": "processing"})
                    if behavior == "failed":
                        return self._json(200, {"id": pid, "status": "failed", "error": "model error"})
                    model = outer.rec.counters.get(f"{scenario}:{pid}:model", "")
                    ext = "png" if "nano-banana" in model else "mp4"
                    return self._json(200, {"id": pid, "status": "succeeded", "output": [f"{root}/files/{pid}.{ext}"]})
                return self._json(404, {"detail": "not found"})

            def _svc_replicate_web(self, method, rest, body, js, behavior, scenario, root, query=None):
                if "sora-2" in rest:
                    return self._send(404, b"not found", "text/plain")
                text = ("# model\nInputs: prompt, image_input, start_image, duration, aspect_ratio, resolution, "
                        "output_format, generate_audio, mode\n")
                return self._send(200, text.encode(), "text/plain")

            # --- ElevenLabs ------------------------------------------------
            def _svc_el(self, method, rest, body, js, behavior, scenario, root, query=None):
                if method == "POST" and (rest.startswith("v1/speech-to-speech/") or rest.startswith("v1/text-to-speech/")):
                    if behavior == "submit_422":
                        return self._json(422, {"detail": "bad audio"})
                    return self._send(200, outer.media["wav"], "audio/mpeg")
                return self._json(404, {"detail": "not found"})

            def _svc_el_docs(self, method, rest, body, js, behavior, scenario, root, query=None):
                text = ("eleven_multilingual_sts_v2 eleven_english_sts_v2 eleven_flash_v2_5 eleven_v4 "
                        "eleven_ttv_v3")
                return self._send(200, text.encode(), "text/html")

        # handlers that take a query param need it passed; normalize the fal one too
        original = Handler._svc_fal

        def fal_wrapper(self, method, rest, body, js, behavior, scenario, root, query=None):
            return original(self, method, rest, body, js, behavior, scenario, root)

        Handler._svc_fal = fal_wrapper
        return Handler
