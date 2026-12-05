import argparse
import csv
import json
import math
import os
import random
import shutil
import subprocess
import time
import urllib.parse
from collections import defaultdict
from pathlib import Path

from quality_thumbnails import classify, wilson

UNUSABLE = {"black", "white", "flat", "slate"}
FFMPEG_METHODS = ["nearest", "best_exposed"]
PYIQA_METHODS = ["brisque", "niqe", "topiq_nr", "clipiqa", "musiq"]
LABELS = {
    "nearest": "ffmpeg · nearest usable",
    "best_exposed": "ffmpeg · best exposed",
    "brisque": "BRISQUE (classical)",
    "niqe": "NIQE (classical)",
    "topiq_nr": "TOPIQ (deep learning)",
    "clipiqa": "CLIP-IQA (image–text model)",
    "musiq": "MUSIQ (deep learning)",
}


def choose_video(meta_path: Path) -> tuple[str, int]:
    try:
        files = json.loads(meta_path.read_text(encoding="utf-8")).get("files", [])
    except (OSError, json.JSONDecodeError):
        return "", 0

    def size(f):
        try:
            return int(f.get("size", 0))
        except (TypeError, ValueError):
            return 0
    for ext in (".mp4", ".ogv", ".m4v", ".mpeg", ".mpg", ".mov"):
        candidates = [f for f in files if f.get("name", "").lower().endswith(ext) and size(f) > 0]
        if candidates:
            f = min(candidates, key=size)
            return f["name"], size(f)
    return "", 0


def measure_window(url: str, start: float, length: float, fps: float, width: int, timeout: int,
                   folder: Path) -> list[dict]:
    for old in folder.glob("*.jpg"):
        old.unlink()
    fc = (f"[0:v]fps={fps},crop='if(gt(iw/ih,1.5),ih*4/3,iw)':ih,scale={width}:-2,format=yuv420p,split[a][b];"
          "[a]signalstats,metadata=print:file=-[m];[b]scale=out_range=pc[c]")
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t", f"{length:.3f}",
           "-copyts", "-i", url, "-an", "-sn", "-filter_complex", fc, "-map", "[m]", "-f", "null", "-",
           "-map", "[c]", "-q:v", "3", "-fps_mode", "passthrough", str(folder / "%05d.jpg")]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0 and not p.stdout:
        raise RuntimeError((p.stderr.strip().splitlines() or ["unknown ffmpeg error"])[-1][:200])
    rows, cur = [], None
    for line in p.stdout.splitlines():
        if line.startswith("frame:"):
            cur = {"t": float(line.split("pts_time:")[1].split()[0])}
            rows.append(cur)
        elif "=" in line and cur is not None:
            k, v = line.split("=", 1)
            k = k.replace("lavfi.signalstats.", "")
            if k in ("YLOW", "YHIGH", "YAVG"):
                cur[k] = float(v)
    for n, r in enumerate(rows, 1):
        r["file"] = folder / f"{n:05d}.jpg"
    return [r for r in rows if {"YLOW", "YHIGH", "YAVG"} <= r.keys() and r["file"].exists()]


def exposure(x: dict) -> float:
    return (x["YHIGH"] - x["YLOW"]) / 219 - 0.5 * abs(x["YAVG"] - 126) / 110


class Pyiqa:
    def __init__(self, name: str, device: str = "auto"):
        import pyiqa
        import torch
        self.torch, self.pyiqa, self.name = torch, pyiqa, name
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else ("mps" if getattr(torch.backends, "mps", None)
                                                               and torch.backends.mps.is_available() else "cpu")
        self.metric = pyiqa.create_metric(name, device=device)
        self.lower_better = bool(getattr(self.metric, "lower_better", False))
        self.device = device

    def to_cpu(self, err: Exception):
        print(f"    {self.name}: not supported on {self.device} ({str(err).splitlines()[0][:80]}...), switching to cpu")
        self.metric = self.pyiqa.create_metric(self.name, device="cpu")
        self.device = "cpu"

    def scores(self, files: list[Path], batch: int = 16) -> list[float]:
        from PIL import Image
        import numpy as np
        out = []
        for i in range(0, len(files), batch):
            images = []
            for f in files[i:i + batch]:
                with Image.open(f) as im:
                    images.append(np.asarray(im.convert("RGB"), dtype=np.float32) / 255)
            x = self.torch.from_numpy(np.stack(images)).permute(0, 3, 1, 2)
            with self.torch.no_grad():
                try:
                    s = self.metric(x.to(self.device)).detach().float().cpu().reshape(-1).tolist()
                except (RuntimeError, NotImplementedError) as e:
                    if self.device == "cpu":
                        raise
                    self.to_cpu(e)
                    s = self.metric(x.to("cpu")).detach().float().cpu().reshape(-1).tolist()
            out += s
        return [(-v if self.lower_better else v) if v == v else -math.inf for v in out]


def choose(method: str, frames: list[dict], t: float, models: dict) -> tuple[dict | None, float | None]:
    ok = [x for x in frames if x["class"] == "ok"]
    if method == "nearest":
        return (min(ok, key=lambda x: (abs(x["t"] - t), -x["t"])), None) if ok else (None, None)
    if method == "best_exposed":
        if not ok:
            return None, None
        b = max(ok, key=lambda x: (round(exposure(x), 3), -abs(x["t"] - t)))
        return b, round(exposure(b), 3)
    s = models[method].scores([x["file"] for x in frames])
    if not s or max(s) == -math.inf:
        return None, None
    i = max(range(len(frames)), key=lambda j: (s[j], -abs(frames[j]["t"] - t)))
    return frames[i], round(-s[i] if models[method].lower_better else s[i], 3)


def main():
    ap = argparse.ArgumentParser(description="For every unusable thumbnail, stream a window of the film from "
                                             "archive.org and let several methods choose a replacement frame. "
                                             "Builds a static comparison page.")
    ap.add_argument("--quality", type=Path, default=Path("analysis/quality.csv"))
    ap.add_argument("--metadata", type=Path, default=Path("metadata"))
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--out", type=Path, default=Path("replacements"))
    ap.add_argument("--methods", default="",
                    help="comma-separated, e.g. nearest,best_exposed,brisque,topiq_nr. Default: nearest,best_exposed, "
                         "plus brisque,topiq_nr if pyiqa is installed")
    ap.add_argument("--selection", choices=["first", "all"], default="first",
                    help="first = only the first thumbnail of items where it is unusable; all = every unusable thumbnail")
    ap.add_argument("--identifier", nargs="+", help="only these items")
    ap.add_argument("--limit", type=int, default=0, help="process at most N items")
    ap.add_argument("--random", action="store_true", help="random sample of items (with --limit)")
    ap.add_argument("--seed", type=int, default=None, help="seed for the random sample; implies --random")
    ap.add_argument("--window", type=float, default=0, help="± seconds around the thumbnail (0 = half the interval)")
    ap.add_argument("--fps", type=float, default=2, help="frames sampled per second")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between items (be gentle with the Internet Archive)")
    ap.add_argument("--timeout", type=int, default=180)
    ap.add_argument("--url-template", default="https://archive.org/download/{identifier}/{file}",
                    help="where videos are streamed from; {identifier} and {file} are replaced")
    ap.add_argument("--width", type=int, default=320)
    ap.add_argument("--black", type=float, default=38)
    ap.add_argument("--white", type=float, default=217)
    ap.add_argument("--flat", type=float, default=13)
    ap.add_argument("--device", choices=["auto", "cpu", "mps", "cuda"], default="auto",
                    help="where pyiqa models run; auto falls back to cpu when a model is not supported")
    ap.add_argument("--page-only", action="store_true", help="only rebuild the summary and the page")
    a = ap.parse_args()

    for sub in ("", "frames", "_tmp"):
        (a.out / sub).mkdir(parents=True, exist_ok=True)
    results = a.out / "results.jsonl"
    with open(a.quality, encoding="utf-8") as f:
        quality = list(csv.DictReader(f))
    if not a.page_only:
        run(a, quality, results)
    report(a, quality, results)


def read_results(path: Path) -> dict:
    res = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                r = json.loads(line)
                res[(r["identifier"], r["second"])] = r
    return res


def run(a, quality, results):
    try:
        import pyiqa
        has_pyiqa = True
    except ImportError:
        has_pyiqa = False
    methods = [m.strip() for m in a.methods.split(",") if m.strip()] or \
        (FFMPEG_METHODS + (["brisque", "topiq_nr"] if has_pyiqa else []))
    unknown = [m for m in methods if m not in FFMPEG_METHODS + PYIQA_METHODS]
    if unknown:
        raise SystemExit(f"Unknown method: {', '.join(unknown)}. Choose from {', '.join(FFMPEG_METHODS + PYIQA_METHODS)}.")
    if any(m in PYIQA_METHODS for m in methods) and not has_pyiqa:
        raise SystemExit("pyiqa is missing. Install it with: pip install pyiqa  (or use --methods nearest,best_exposed)")
    if not has_pyiqa and not a.methods:
        print("pyiqa is not installed: running the ffmpeg methods only (pip install pyiqa for more).")
    models = {}
    for m in methods:
        if m in PYIQA_METHODS:
            print(f"Loading {m} ...")
            models[m] = Pyiqa(m, a.device)
    print("Methods:", ", ".join(methods))

    by_film = defaultdict(list)
    for r in quality:
        by_film[r["identifier"]].append(r)
    for rs in by_film.values():
        rs.sort(key=lambda r: int(r["index"]))

    def targets(rs):
        if a.selection == "first" and not a.identifier:
            return [rs[0]] if rs[0]["class"] in UNUSABLE else []
        return [r for r in rs if r["class"] in UNUSABLE]
    films = [i for i in (a.identifier or by_film) if i in by_film and targets(by_film[i])]
    if a.random or a.seed is not None:
        seed = 1 if a.seed is None else a.seed
        random.Random(seed).shuffle(films)
        print(f"Random sample with seed {seed}.")
    if a.limit:
        films = films[: a.limit]

    done = read_results(results)
    print(f"{len(films)} items ({a.selection}).")
    fh = open(results, "a", encoding="utf-8")
    for n, ident in enumerate(films, 1):
        rs = by_film[ident]
        todo = []
        for r in targets(rs):
            old = done.get((ident, int(r["second"])))
            missing = [m for m in methods if not old or old.get("status") == "error" or m not in old.get("choices", {})]
            if missing:
                todo.append((r, missing, old))
        if not todo:
            continue
        fname, nbytes = choose_video(a.metadata / f"{ident}.json")
        if not fname:
            for r, _, _ in todo:
                fh.write(json.dumps({"identifier": ident, "second": int(r["second"]), "ia_class": r["class"],
                                     "ia_file": r["file"], "status": "no video in metadata", "choices": {}}) + "\n")
            continue
        url = a.url_template.format(identifier=urllib.parse.quote(ident), file=urllib.parse.quote(fname))
        secs = sorted(int(r["second"]) for r in rs)
        interval = max((y - x for x, y in zip(secs[1:], secs[2:])), default=30) if len(secs) > 2 else 30
        window = a.window or interval / 2
        print(f"[{n}/{len(films)}] {ident}: {len(todo)} thumbnail(s), window ±{window:g} s")
        for r, missing, old in todo:
            t = int(r["second"])
            start = max(0.0, t - window)
            t0 = time.time()
            row = {"identifier": ident, "second": t, "ia_class": r["class"], "ia_file": r["file"],
                   "window": window, "video": fname,
                   "choices": dict(old.get("choices", {})) if old and old.get("status") != "error" else {}}
            try:
                frames = measure_window(url, start, t + window - start, a.fps, a.width, a.timeout, a.out / "_tmp")
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                row.update(status="error", error=str(e)[:200])
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                fh.flush()
                print(f"    {t:>6} s  error: {e}")
                continue
            for x in frames:
                x["class"] = classify(x, a)
                if r["class"] == "slate" and x["class"] == "ok" and \
                        abs(x["YLOW"] - float(r["YLOW"])) <= 4 and abs(x["YHIGH"] - float(r["YHIGH"])) <= 4:
                    x["class"] = "slate"
            parts = []
            for method in missing:
                b, score = choose(method, frames, t, models)
                if b is None:
                    row["choices"][method] = {"status": "none"}
                    parts.append(f"{method}: -")
                    continue
                frame = f"{ident}_{t:06d}_{method}.jpg"
                shutil.copyfile(b["file"], a.out / "frames" / frame)
                row["choices"][method] = {"status": "found", "t": round(b["t"], 2), "dt": round(b["t"] - t, 2),
                                          "YLOW": b["YLOW"], "YHIGH": b["YHIGH"], "YAVG": b["YAVG"],
                                          "class": b["class"], "score": score, "frame": frame}
                parts.append(f"{method}: {b['t'] - t:+.1f} s")
            row.update(status="done", samples=len(frames), seconds_streamed=round(t + window - start, 1),
                       estimated_mb=round(nbytes * (t + window - start) / (max(secs) + interval / 2) / 1e6, 2)
                       if nbytes else None, time_s=round(time.time() - t0, 1))
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            fh.flush()
            print(f"    {t:>6} s  {r['class']:<6} " + " · ".join(parts))
        time.sleep(a.pause)
    fh.close()


def report(a, quality, results):
    done = [r for r in read_results(results).values() if r.get("status") == "done"]
    if not done:
        print("No finished thumbnails yet.")
        return
    methods = [m for m in FFMPEG_METHODS + PYIQA_METHODS if any(m in r["choices"] for r in done)]
    md = ["# Replacement frames: comparison of methods\n",
          f"Thumbnails: {len(done):,} in {len({r['identifier'] for r in done}):,} items. "
          f"Streamed {sum(r.get('seconds_streamed') or 0 for r in done) / 60:.0f} min of video.\n",
          "| Method | Tested | Found | Share | Median distance | Chose black/white/flat/slate | Same frame as nearest |",
          "|---|---:|---:|---|---:|---:|---:|"]
    for m in methods:
        rs = [r for r in done if m in r["choices"]]
        hit = [r for r in rs if r["choices"][m]["status"] == "found"]
        lo, hi = wilson(len(hit), len(rs))
        dist = sorted(abs(r["choices"][m]["dt"]) for r in hit)
        bad = sum(r["choices"][m].get("class") != "ok" for r in hit)
        same = sum(1 for r in hit if r["choices"].get("nearest", {}).get("t") == r["choices"][m]["t"])
        md.append(f"| {LABELS.get(m, m)} | {len(rs):,} | {len(hit):,} | {len(hit) / len(rs):.0%} [{lo:.0%}-{hi:.0%}] | "
                  f"{dist[len(dist) // 2] if dist else 0:.1f} s | {bad:,} | " + (f"{same:,}" if m != "nearest" else "-") + " |")
    (a.out / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n" + "\n".join(md))
    page(a, quality, done, methods)
    print(f"\nPage: {a.out / 'comparison.html'}")


def page(a, quality, done, methods):
    titles = {}
    for ident in {r["identifier"] for r in done}:
        p = a.metadata / f"{ident}.json"
        if p.exists():
            try:
                t = json.loads(p.read_text(encoding="utf-8")).get("metadata", {}).get("title", "")
                titles[ident] = t[0] if isinstance(t, list) and t else (t or "")
            except (json.JSONDecodeError, OSError):
                pass
    current = {(x["identifier"], int(x["second"])): x["class"] for x in quality}
    thumbs = Path(os.path.relpath(a.thumbnails.resolve(), a.out.resolve())).as_posix()
    data = sorted(({"id": r["identifier"], "s": r["second"], "k": current.get((r["identifier"], r["second"]), r["ia_class"]),
                    "f": r.get("ia_file", ""), "ti": titles.get(r["identifier"], ""), "w": r.get("window"),
                    "v": {m: r["choices"][m] for m in methods if m in r["choices"]}} for r in done),
                  key=lambda d: (d["id"], d["s"]))
    html = (HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
                .replace("__METHODS__", json.dumps([[m, LABELS.get(m, m)] for m in methods], ensure_ascii=False))
                .replace("__THUMBS__", json.dumps(thumbs)))
    (a.out / "comparison.html").write_text(html, encoding="utf-8")


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Replacement frames: how different methods choose</title>
<style>
  :root {
    --bg: #ffffff; --fg: #191919; --muted: #666666; --line: #e6e6e6; --card: #f6f6f4;
    --c0: #257de0; --c1: #f47230; --c2: #00b894; --c3: #f2a600; --c4: #ee7fac; --c5: #008a17; --c6: #999999;
  }
  @media (prefers-color-scheme: dark) {
    :root { --bg: #161616; --fg: #ececec; --muted: #a0a0a0; --line: #2e2e2e; --card: #222222; }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--fg);
         font: 15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { max-width: 1500px; margin: 0 auto; padding: 32px 24px 64px; }
  h1 { font-size: 28px; line-height: 1.2; margin: 0 0 12px; font-weight: 600; }
  h2.part { font-size: 22px; margin: 32px 0 8px; font-weight: 600; }
  a { color: inherit; }
  code { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: .9em; }
  .intro { max-width: 820px; color: var(--muted); margin: 0 0 20px; }
  table.sum { border-collapse: collapse; font-size: 14px; margin-bottom: 8px; }
  table.sum th, table.sum td { padding: 6px 14px 6px 0; text-align: left; border-bottom: 1px solid var(--line); }
  table.sum td.r, table.sum th.r { text-align: right; font-variant-numeric: tabular-nums; }
  .num { color: var(--muted); font-variant-numeric: tabular-nums; }
  .tools { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 12px;
           position: sticky; top: 0; background: var(--bg); padding: 10px 0; z-index: 2;
           border-bottom: 1px solid var(--line); }
  .tools input[type=search] { flex: 1 1 220px; max-width: 300px; padding: 7px 10px; font: inherit;
           border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); }
  .tools label { color: var(--muted); font-size: 14px; }
  .tools select { padding: 6px 8px; font: inherit; font-size: 14px; border: 1px solid var(--line);
                  border-radius: 6px; background: var(--bg); color: var(--fg); }
  .tools .count { margin-left: auto; color: var(--muted); font-size: 14px; }
  .rows { display: grid; gap: 14px; }
  .row { display: grid; grid-template-columns: repeat(var(--cols), minmax(0, 1fr)); gap: 8px;
         padding-bottom: 14px; border-bottom: 1px solid var(--line); }
  .rowhead { grid-column: 1 / -1; display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; font-size: 14px; }
  .rowhead b { font-weight: 600; }
  .rowhead .m { color: var(--muted); font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 12px; }
  .colhead { font-size: 12px; color: var(--muted); font-weight: 600; }
  figure { margin: 0; background: var(--card); border-radius: 4px; overflow: hidden; }
  figure img { display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: contain; background: #000; }
  figure.ia { outline: 2px solid var(--c1); outline-offset: -2px; }
  figure.none { display: flex; align-items: center; justify-content: center; aspect-ratio: 4 / 3.6;
                color: var(--muted); font-size: 12px; text-align: center; padding: 8px; }
  figcaption { padding: 4px 6px 6px; font-size: 11px; line-height: 1.35; }
  figcaption .l { font-weight: 600; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  figcaption .m { color: var(--muted); font-family: ui-monospace, Menlo, Consolas, monospace; }
  figcaption .bad { color: var(--c1); font-weight: 600; }
  .dot { width: 9px; height: 9px; border-radius: 50%; display: inline-block; margin-right: 5px; }
  .more { margin-top: 12px; padding: 7px 14px; font: inherit; font-size: 14px; cursor: pointer;
          border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); }
  footer { margin-top: 48px; padding-top: 16px; border-top: 1px solid var(--line);
           color: var(--muted); font-size: 13px; max-width: 820px; }
</style>
</head>
<body>
<main>
  <h1>Replacement frames: how different methods choose</h1>
  <p class="intro">For every Internet Archive thumbnail that is black, burnt out, flat or shows the archive slate,
  a window of the film around the same moment was streamed from archive.org and sampled twice a second.
  Each method then picked one frame from that same window. The <em>ffmpeg</em> methods use only simple brightness
  measurements (<code>signalstats</code>) and skip frames that fail the thresholds. The other methods are trained
  image-quality models (via <a href="https://github.com/chaofengc/IQA-PyTorch">pyiqa</a>) and choose freely in the
  window, so you can see what each model itself considers the best frame.</p>

  <h2 class="part">Summary</h2>
  <table class="sum" id="sum"></table>

  <h2 class="part">Thumbnails</h2>
  <div class="tools">
    <input type="search" id="q" placeholder="Search title or identifier" aria-label="Search">
    <label>Class <select id="cls"><option value="">all</option></select></label>
    <label>Show <select id="vis">
      <option value="">all rows</option>
      <option value="differ">methods disagree</option>
      <option value="unusable">a method chose a black, white, flat or slate frame</option>
    </select></label>
    <span class="count" id="count"></span>
  </div>
  <div class="rows" id="rows"></div>
  <button type="button" class="more" id="more">Show more</button>

  <footer>
    <p>Times are seconds into the film; Δ is the distance from the Internet Archive's thumbnail. Score is the
    method's own value (exposure score for ffmpeg · best exposed; the model's quality score for the others,
    where lower is better for BRISQUE and NIQE). Click an image to open it at full size.</p>
  </footer>
</main>
<script>
const D = __DATA__, M = __METHODS__, THUMBS = __THUMBS__;
const KL = { black: "Black", white: "White (burnt out)", flat: "Flat", slate: "Archive slate", ok: "usable" };
const PAGE = 40;
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
let limit = PAGE;
document.documentElement.style.setProperty("--cols", M.length + 1);

(() => {
  const rad = M.map(([m, l]) => {
    const rs = D.filter(d => d.v[m]), hit = rs.filter(d => d.v[m].status === "found");
    const av = hit.map(d => Math.abs(d.v[m].dt)).sort((a, b) => a - b);
    const bad = hit.filter(d => d.v[m].class !== "ok").length;
    const same = hit.filter(d => d.v.nearest && d.v.nearest.t === d.v[m].t).length;
    return `<tr><td>${esc(l)}</td><td class="r">${hit.length} / ${rs.length}</td>
      <td class="r">${av.length ? av[Math.floor(av.length / 2)].toFixed(1) + " s" : "–"}</td>
      <td class="r">${bad}</td><td class="r">${m === "nearest" ? "–" : same}</td></tr>`;
  }).join("");
  $("sum").innerHTML = `<tr><th>Method</th><th class="r">Found a frame</th><th class="r">Median distance</th>
    <th class="r">Chose black/white/flat/slate</th><th class="r">Same frame as ffmpeg · nearest</th></tr>` + rad;
})();
const classes = [...new Set(D.map(d => d.k))];
$("cls").innerHTML += classes.map(k => `<option value="${k}">${KL[k] || k}</option>`).join("");

function figur(d, m) {
  const v = d.v[m];
  if (!v || v.status !== "found") return `<figure class="none">${v ? "no frame chosen" : "not run"}</figure>`;
  const bad = v.class !== "ok";
  return `<figure><a href="frames/${encodeURIComponent(v.frame)}" target="_blank" rel="noopener">
    <img loading="lazy" src="frames/${encodeURIComponent(v.frame)}" alt="Frame chosen by ${esc(m)} at ${v.t} s"></a>
    <figcaption><div class="m">${v.t} s · Δ ${v.dt >= 0 ? "+" : ""}${v.dt.toFixed(1)} s${v.score != null ? " · score " + v.score : ""}</div>
    <div class="m">L ${v.YLOW} · H ${v.YHIGH}${bad ? ` · <span class="bad">${KL[v.class] || v.class}</span>` : ""}</div></figcaption></figure>`;
}

function render() {
  const q = $("q").value.trim().toLowerCase(), k = $("cls").value, vis = $("vis").value;
  const rs = D.filter(d => (!k || d.k === k)
    && (!q || d.id.toLowerCase().includes(q) || (d.ti || "").toLowerCase().includes(q))
    && (vis !== "differ" || new Set(M.map(([m]) => d.v[m] && d.v[m].t)).size > 1)
    && (vis !== "unusable" || M.some(([m]) => d.v[m] && d.v[m].status === "found" && d.v[m].class !== "ok")));
  $("count").textContent = `${rs.length.toLocaleString("en")} of ${D.length.toLocaleString("en")} thumbnails`;
  const header = `<div class="colhead">Internet Archive</div>` + M.map(([, l]) => `<div class="colhead">${esc(l)}</div>`).join("");
  $("rows").innerHTML = rs.slice(0, limit).map(d => {
    const ia = `${THUMBS}/${encodeURIComponent(d.id)}/${encodeURIComponent(d.f)}`;
    return `<div class="row">
      <div class="rowhead"><b>${esc(d.ti || d.id)}</b><span class="m">${esc(d.id)} · ${d.s} s · ±${d.w} s window</span></div>
      ${header}
      <figure class="ia"><a href="${ia}" target="_blank" rel="noopener"><img loading="lazy" src="${ia}" alt="Internet Archive thumbnail"></a>
        <figcaption><div class="m">${d.s} s · <span class="bad">${KL[d.k] || d.k}</span></div></figcaption></figure>
      ${M.map(([m]) => figur(d, m)).join("")}
    </div>`;
  }).join("");
  $("more").hidden = rs.length <= limit;
  $("more").textContent = `Show ${Math.min(PAGE, rs.length - limit)} more of ${rs.length - limit}`;
}
["q", "cls", "vis"].forEach(id => $(id).addEventListener(id === "q" ? "input" : "change", () => { limit = PAGE; render(); }));
$("more").addEventListener("click", () => { limit += PAGE; render(); });
render();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
