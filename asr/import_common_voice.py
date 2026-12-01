"""Download a Common Voice dataset from Mozilla Data Collective and turn it into a clip manifest for
asr/finetune_whisper.py, asr/finetune_qwen3.py, asr/finetune_nemo.py and asr/compare_models.py
(spec NFR-11, D5; asr/README.md step 2).

Default: Common Voice Scripted Speech 26.0 - Flemish Dutch (nl-BE, CC0-1.0). Downloading needs your
own Mozilla Data Collective account, with the dataset's terms accepted on its page, and an API key
from your profile there. The key is read from the environment, never from the command line:

  export MDC_API_KEY=...            # or put MDC_API_KEY=... in .env
  python asr/import_common_voice.py --out asr/data/cv-flemish

Already downloaded the .tar.gz in a browser? Skip the download:
  python asr/import_common_voice.py --archive ~/Downloads/common-voice-...tar.gz --out asr/data/cv-flemish

What it writes in --out (asr/data/ is in .gitignore, so nothing reaches git):
  clips/wide/*.wav    16 kHz mono
  clips/phone/*.wav   the same clip through a phone line (300-3400 Hz, 8 kHz mu-law), like prepare_audio.py
  manifest.csv        audio; audio_phone; reference; dialect; speaker; recording; source_start; source_end;
                      cv_split; age; gender; accents
  test_speakers.txt   the held-out speakers, comma-separated, ready for --test

Then, e.g.:
  python asr/finetune_whisper.py asr/data/cv-flemish/manifest.csv --text reference \
      --test $(cat asr/data/cv-flemish/test_speakers.txt) --eval-only
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tarfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from babbel.config import load_env_file  # noqa: E402
from babbel.evals.asr_tools import (  # noqa: E402
    CV_SPLITS,
    common_voice_rows,
    common_voice_test_speakers,
    write_csv_rows,
)

FLEMISH_26 = "cmruvk68500awmd07sd3l6lqe"  # Common Voice Scripted Speech 26.0 - Flemish Dutch
API = "https://mozilladatacollective.com/api/datasets/{}/download"
UA = {"User-Agent": "babbel-asr-import/1.0"}  # Cloudflare refuses Python's default (error 1010)
FIELDS = ["audio", "audio_phone", "reference", "dialect", "speaker", "recording", "source_start",
          "source_end", "cv_split", "age", "gender", "accents"]


def download(dataset: str, dest: Path) -> Path:
    key = os.environ.get("MDC_API_KEY", "")
    if not key:
        sys.exit("set MDC_API_KEY (your Mozilla Data Collective API key) or pass --archive")
    req = urllib.request.Request(API.format(dataset), data=b"{}", method="POST", headers={
        **UA, "Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        info = json.load(resp)
    url = info.get("downloadUrl")
    if not url:
        sys.exit(f"no downloadUrl in the response (accepted the dataset's terms?): {list(info)}")
    archive = dest / f"{dataset}.tar.gz"
    print(f"downloading to {archive} ...")
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=600) as resp, archive.open("wb") as fh:
        while chunk := resp.read(1 << 20):
            fh.write(chunk)
    return archive


def extract(archive: Path, dest: Path) -> Path:
    raw = dest / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as tar:
        tar.extractall(raw, filter="data")  # no absolute paths, links or devices out of the archive
    tsvs = sorted(raw.rglob("*.tsv"))
    roots = {t.parent for t in tsvs if t.stem in CV_SPLITS}
    if len(roots) != 1:
        sys.exit(f"expected one folder with Common Voice TSVs in {raw}, found {sorted(roots)}")
    return roots.pop()


def read_tsv(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t", quoting=csv.QUOTE_NONE))


def convert(src: Path, wide: Path, phone: Path) -> float:
    """16 kHz wide-band copy, phone-line copy, and the clip's duration in seconds (0 = failed)."""
    if not wide.exists():
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ac", "1", "-ar", "16000",
                        "-c:a", "pcm_s16le", str(wide)], check=False)
    if wide.exists() and not phone.exists():
        tmp = phone.with_suffix(".mulaw.wav")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(wide), "-af", "highpass=f=300,lowpass=f=3400",
                        "-ar", "8000", "-c:a", "pcm_mulaw", str(tmp)], check=False)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(tmp), "-c:a", "pcm_s16le", str(phone)],
                       check=False)
        tmp.unlink(missing_ok=True)
    if not (wide.exists() and phone.exists()):
        return 0.0
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=noprint_wrappers=1:nokey=1", str(wide)], capture_output=True, text=True)
    return float(out.stdout.strip() or 0)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=FLEMISH_26, help="Mozilla Data Collective dataset id")
    ap.add_argument("--archive", help="an already downloaded .tar.gz (skips the download)")
    ap.add_argument("--out", default="asr/data/cv-flemish")
    ap.add_argument("--dialect", default="cv-nl-be", help="value for the manifest's dialect column")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    args = ap.parse_args()
    load_env_file()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    archive = Path(args.archive) if args.archive else download(args.dataset, out)
    root = extract(archive, out)
    tables = {t.stem: read_tsv(t) for t in root.glob("*.tsv") if t.stem in CV_SPLITS}
    print("TSVs: " + ", ".join(f"{k} {len(v)}" for k, v in sorted(tables.items())))
    rows = common_voice_rows(tables)

    (out / "clips/wide").mkdir(parents=True, exist_ok=True)
    (out / "clips/phone").mkdir(parents=True, exist_ok=True)

    def one(r: dict) -> dict | None:
        name = Path(r["source"]).stem + ".wav"
        wide, phone = out / "clips/wide" / name, out / "clips/phone" / name
        dur = convert(root / "clips" / r["source"], wide, phone)
        if not dur:
            print(f"skip {r['source']}: conversion failed")
            return None
        return {**r, "audio": f"clips/wide/{name}", "audio_phone": f"clips/phone/{name}",
                "dialect": args.dialect, "source_start": 0, "source_end": round(dur, 3)}

    with ThreadPoolExecutor(args.jobs) as pool:
        done = [r for r in pool.map(one, rows) if r]
    write_csv_rows(out / "manifest.csv", FIELDS, done)

    test = common_voice_test_speakers(done)
    if not test:  # no usable test split in this release: hold out every tenth speaker
        test = sorted({r["recording"] for r in done})[::10]
    (out / "test_speakers.txt").write_text(",".join(test) + "\n", encoding="utf-8")

    hours = sum(float(r["source_end"]) for r in done) / 3600
    speakers = {r["recording"] for r in done}
    test_clips = sum(r["recording"] in test for r in done)
    aged = sum(bool(r["age"]) for r in done)
    print(f"\n{len(done)} clips, {hours:.1f} h, {len(speakers)} speakers -> {out / 'manifest.csv'}")
    print(f"held out: {len(test)} speakers, {test_clips} clips -> {out / 'test_speakers.txt'}")
    print(f"age given on {aged} clips ({aged / max(len(done), 1):.0%})")


if __name__ == "__main__":
    main()
