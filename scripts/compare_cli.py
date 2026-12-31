"""Offline differential suite. Pass a development C# apphost and the Rust apphost."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def run(exe, args, root):
    result = subprocess.run([exe, *args, "--quiet"], cwd=root, text=True, capture_output=True,
                            timeout=25, stdin=subprocess.DEVNULL,
                            env={"PATH": os.environ["PATH"], "HOME": str(root), "XDG_DATA_HOME": str(root),
                                 "SUBTITLEEXTRACTSLATOR_TEMPDIR": str(root)})
    text = result.stdout
    if text.startswith("{"):
        text = json.loads(text)
        if args == ["--capabilities"]:
            text.pop("version")  # independently versioned builds
    else:
        text = text.replace("NativeAOT executable", "Rust executable").replace(
            "corresponding latest GitHub release", "corresponding verified Rust GitHub release")
    # Ignore unique snapshot paths, diagnostic timing and FFmpeg discovery logs.
    error = result.stderr.split("Detailed error log:")[0].strip().splitlines()[-1:] if result.returncode else []
    return result.returncode, text, error


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("reference", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    cases = [
        [], ["--guide"], ["--help", "--capabilities"], ["--capabilities"], ["unknown"],
        ["probe"], ["probe", "--input", "no.mkv", "--lang", "fr"],
        ["probe", "--input", "one", "two.en.srt", "--LANG", "en"],
        ["probe", "--input", "one two.en.srt", "--lang", "ja", "--env", "X=a=b;Y=2"],
        ["probe", "--input", "test.srt", "--lang", "zh"],
        ["subtitle"], ["subtitle", "auth", "status"], ["subtitle", "auth", "clear"],
        ["subtitle", "auth", "acquire"], ["subtitle", "auth", "aquire"], ["subtitle", "auth", "login"],
        ["subtitle-timing-check", "--input", "x"], ["extract", "--input", "x"],
        ["opensubtitles-search", "--input", "x", "--lang", "en"],
        ["opensubtitles-download", "--candidate-rank", "-1"],
        ["opensubtitles-download", "--candidate-rank", "2147483648"],
        ["translate", "--input", "x.mov", "--lang", "zh", "--output", "out.srt"],
        ["translate", "--llm-retry-count", "0"], ["translate", "--llm-retry-count", "x"],
        ["translate-batch", "--input-list", "list", "--lang", "zh", "--output-dir", "subs"],
        ["translate-batch", "--input-list", "empty", "--lang", "en", "--output-dir", "subs"],
        ["guide", "--env", "BAD"],
    ]
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        for name in ["one two.en.srt", "test.srt"]:
            shutil.copyfile(ROOT / "samples/demo.en.srt", root / name)
        (root / "list").write_text("# skip\nmovie.mov\nMOVIE.mp4\nmovie.mp4\n")
        (root / "empty").write_text("  \n# comment\n")
        failed = []
        for case in cases:
            ref, new = (run(exe.resolve(), case, root) for exe in [args.reference, args.candidate])
            if ref != new:
                failed.append((case, ref, new))
        if failed:
            raise SystemExit(f"{len(failed)} compatibility differences: {failed}")
    print(f"{len(cases)} CLI differential checks passed")
