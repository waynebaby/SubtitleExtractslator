"""Exercise caller-supplied SRT, VobSub (.idx + .sub) and PGS (.sup) fixtures.

Use a real Rust CLI and FFmpeg. Only the model is simulated. No downloads,
third-party fixture files, credentials or subtitle text are needed in Git.
"""
import argparse
import base64
from collections import Counter
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading


def check(condition, message):
    if not condition:
        raise ValueError(message)


def marker(data):
    return hashlib.sha256(data).hexdigest()[:16]


def translation(text):
    return "T" + marker(text.encode("utf-8"))


def reply_for(payload, images):
    check(payload["model"] == "fixture-vision", "incorrect model")
    message = payload["messages"][-1]
    check(message["role"] == "user", "missing user content")
    body = message["content"]
    if isinstance(body, str):
        main = body.split("<main_section>\n", 1)[1].split("</main_section>", 1)[0]
        rows = re.findall(r"^ +\[(\d+)\]\t(.+)$", main, re.M)
        check(rows, "missing translation rows")
        return "\n".join(f"[{i}] {translation(text)}" for i, text in rows)
    names = []
    for block in body[1:]:
        uri = block["image_url"]["url"]
        prefix = "data:image/png;base64,"
        check(block["type"] == "image_url" and uri.startswith(prefix), "expected PNG input")
        image = base64.b64decode(uri[len(prefix):], validate=True)
        check(image.startswith(b"\x89PNG\r\n\x1a\n"), "invalid PNG signature")
        names.append(marker(image))
    images.extend(names)
    if "DVD" in body[0]["text"]:
        return "\n".join(f"[{i}]\n{name}" for i, name in enumerate(names, 1))
    check(len(names) == 1, "PGS requires one image per request")
    return names[0]


class LocalModel(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.handle_model("/v1/models")

    def do_POST(self):
        self.handle_model("/v1/chat/completions")

    def handle_model(self, path):
        status = 200
        try:
            check(self.headers["Host"] == f"127.0.0.1:{self.server.server_port}", "wrong port")
            check(self.headers["Authorization"] == "Bearer local-fixture", "wrong bearer header")
            check(self.path == path, "wrong model path")
            self.server.requests.append(self.command)
            if self.command == "GET":
                response = {"data": [{"id": "fixture-vision", "state": "ready",
                                      "input_modalities": ["image", "text"]}]}
            else:
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result = reply_for(payload, self.server.images)
                response = {"choices": [{"message": {"content": result}}]}
        except Exception as error:
            self.server.failures.append(str(error))
            status, response = 400, {"error": "unexpected model request"}
        raw = json.dumps(response).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def cues(path):
    parts = path.read_text("utf-8-sig").strip().split("\n\n")
    return [(int(index), timeline, " ".join(lines)) for index, timeline, *lines in
            (part.splitlines() for part in parts)]


def milliseconds(stamp):
    hours, minutes, seconds, millis = map(int, re.split("[:,]", stamp))
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def validate_bitmap(path, rows, manifest, images):
    # FFprobe independently decodes complete subpictures, including split SPUs.
    data = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "s:0", "-show_frames", "-show_entries",
        "subtitle=pts_time,start_display_time,end_display_time,num_rects", "-of", "json", path
    ], timeout=90)
    # Count only visible pictures, but use the first subsequent FFprobe clear
    # event as independent evidence of when each PGS picture disappears.
    frames, clears = [], {}
    for frame in json.loads(data)["frames"]:
        if frame["num_rects"]:
            frames.append(frame)
        elif frames and path.suffix.lower() == ".sup":
            clear = float(frame["pts_time"]) * 1000 + frame["start_display_time"]
            if clear > float(frames[-1]["pts_time"]) * 1000 + frames[-1]["start_display_time"]:
                clears.setdefault(len(frames), clear)
    timeline = json.loads(Path(manifest["TimelinePath"]).read_bytes())
    check(len(frames) == len(rows) == len(timeline), "frame / cue count mismatch")
    pgs = path.suffix.lower() == ".sup"
    starts = [float(f["pts_time"]) * 1000 + f["start_display_time"] for f in frames]
    durations = []
    if not pgs:
        data = subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "s:0", "-show_entries",
            "packet=pts_time,duration_time", "-of", "json", path
        ], timeout=90)
        packets = json.loads(data)["packets"]
        check(len(packets) == manifest["PacketCount"], "unexpected packet count")
        if len(packets) == len(frames):
            durations = [float(p.get("duration_time", 0)) * 1000 for p in
                         sorted(packets, key=lambda p: float(p["pts_time"]))]
        else:
            durations = [f["end_display_time"] - f["start_display_time"] for f in frames]
    for i, (row, entry) in enumerate(zip(rows, timeline), 1):
        check(row[0] == entry["Index"] == i, "incorrect cue index")
        start, end = map(milliseconds, row[1].split(" --> "))
        pts = starts[i - 1]
        next_pts = starts[i] if i < len(rows) else None
        expected_end = pts + 2000 if next_pts is None else next_pts
        if i in clears:
            expected_end = clears[i]
        elif pgs and next_pts is not None:
            expected_end = max(pts + 300, next_pts) if next_pts > pts else pts + 400
        if not pgs and 0 < durations[i - 1] < 2**32 - 1:
            expected_end = pts + durations[i - 1]
            if next_pts is not None:
                expected_end = min(expected_end, next_pts)
        # SRT truncates to ms. FFprobe rounds its decimal PTS at 6 places.
        check(abs(start - pts) <= 1.001 and abs(end - expected_end) <= 1.001,
              f"cue {i} differs from FFprobe timestamps")
        check(row[2] == marker(Path(entry["ImagePath"]).read_bytes()), f"wrong image for cue {i}")
    expected_images = [row[2] for row in rows]
    if path.suffix.lower() == ".idx":
        expected_images = set(expected_images)
    check(Counter(images) == Counter(expected_images), "OCR image submissions differ from timeline")


def exercise(cli, path, model, work):
    model.images, model.requests, model.failures = [], [], []
    env = dict(PATH=os.environ["PATH"], HOME=str(work), SUBTITLEEXTRACTSLATOR_TEMPDIR=str(work),
               LLM_MODEL="fixture-vision", LLM_AUTH_TYPE="key", LLM_API_KEY="local-fixture",
               LLM_ENDPOINT=f"http://127.0.0.1:{model.server_port}/v1/chat/completions")
    def run(*args):
        proc = subprocess.run([cli, *args, "--quiet"], cwd=work, capture_output=True, text=True,
                              env=env, timeout=180)
        check(not model.failures, str(model.failures))
        check(proc.returncode == 0, f"{path.name} {args[0]} failed: {proc.stderr}")
        return json.loads(proc.stdout)

    extracted, output = work / "extracted.srt", work / "translated.srt"
    track = run("probe", "--input", path, "--lang", "en")["Tracks"][0]
    result = run("extract", "--input", path, "--out", extracted)
    rows = cues(extracted)
    if path.suffix.lower() == ".srt":
        check(extracted.read_bytes() == path.read_bytes(), "SRT copy mismatch")
        check(not model.requests, "SRT copy unexpectedly contacted model")
    else:
        validate_bitmap(path, rows, json.loads(Path(result["ArtifactManifestPath"]).read_bytes()),
                        model.images)
        check(model.requests[0] == "GET" and model.requests.count("POST"), "missing OCR preflight")
    before = len(model.requests)
    run("translate", "--input", extracted, "--output", output, "--lang", "zh",
        "--cues-per-group", "3", "--body-size", "2")
    check(model.requests[before] == "GET" and model.requests[before + 1] == "POST",
          "missing translation preflight")
    expected = [(i, time, translation(text)) for i, time, text in rows]
    check(cues(output) == expected, f"{path.name}: translated indices, timing, order or text differ")
    return dict(name=path.name, codec=track["CodecName"], cues=len(rows), images=len(model.images),
                requests=dict(Counter(model.requests)), bearer=True, port=model.server_port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, required=True)
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    with ThreadingHTTPServer(("127.0.0.1", 0), LocalModel) as model:
        thread = threading.Thread(target=model.serve_forever, daemon=True)
        thread.start()
        try:
            for path in args.files:
                with tempfile.TemporaryDirectory() as work:
                    print(json.dumps(exercise(args.cli.resolve(), path.resolve(), model, Path(work))),
                          flush=True)
        finally:
            model.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
