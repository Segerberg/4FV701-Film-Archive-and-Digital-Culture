import argparse
import csv
import math
import random
import re
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageOps

CLASSES = ["black", "white", "flat", "slate", "ok"]
UNUSABLE = {"black", "white", "flat", "slate"}
NUMBERED = re.compile(r"_(\d+)\.jpe?g$", re.I)


def numbered_thumbnails(folder: Path) -> list[Path]:
    return sorted((p for p in folder.iterdir() if NUMBERED.search(p.name)),
                  key=lambda p: int(NUMBERED.search(p.name).group(1)))


def signalstats(images: list[Path], width: int) -> list[dict]:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        for p in images:
            f.write(f"file '{p.resolve().as_posix()}'\nduration 1\n")
        listfile = f.name
    vf = f"crop='if(gt(iw/ih,1.5),ih*4/3,iw)':ih,scale={width}:-2,signalstats,metadata=print:file=-"
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", listfile,
           "-vf", vf, "-fps_mode", "passthrough", "-f", "null", "-"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=300).stdout
    finally:
        Path(listfile).unlink(missing_ok=True)
    rows, cur = [], None
    for line in out.splitlines():
        if line.startswith("frame:"):
            cur = {}
            rows.append(cur)
        elif "=" in line and cur is not None:
            k, v = line.split("=", 1)
            k = k.replace("lavfi.signalstats.", "")
            if k in ("YMIN", "YLOW", "YAVG", "YHIGH", "YMAX"):
                cur[k] = float(v)
    return rows


def contrast_hash(path: Path) -> int | None:
    try:
        with Image.open(path) as im:
            g = im.convert("L")
    except OSError:
        return None
    w, h = g.size
    if w / h > 1.5:
        nw = int(h * 4 / 3)
        g = g.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    small = np.asarray(g.resize((64, 48)), dtype=np.int16)
    if small.max() - small.min() < 40:
        return None
    a = np.asarray(ImageOps.autocontrast(g, cutoff=1).resize((9, 8), Image.LANCZOS), dtype=np.int16)
    return int("".join("1" if b else "0" for b in (a[:, 1:] > a[:, :-1]).flatten()), 2)


def find_slates(films: list[Path], edge: int, min_films: int, max_distance: int = 6) -> set:
    entries = []
    for d in films:
        images = numbered_thumbnails(d)
        for p in images[:edge] + images[-edge:] if len(images) > 2 * edge else images:
            h = contrast_hash(p)
            if h is not None:
                entries.append((d.name, p.name, h))
    if not entries:
        return set()
    hashes = np.array([e[2] for e in entries], dtype=np.uint64)
    film = np.array([e[0] for e in entries])
    return {(entries[i][0], entries[i][1]) for i in range(len(entries))
            if len(set(film[np.bitwise_count(hashes ^ hashes[i]) <= max_distance])) >= min_films}


def classify(m: dict, a) -> str:
    if m["YHIGH"] < a.black:
        return "black"
    if m["YLOW"] > a.white:
        return "white"
    if m["YHIGH"] - m["YLOW"] < a.flat:
        return "flat"
    return "ok"


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if not n:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    r = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - r) / d, (c + r) / d


def pct(k, n):
    lo, hi = wilson(k, n)
    return f"{k / n:.1%} [{lo:.1%}-{hi:.1%}]" if n else "-"


def main():
    ap = argparse.ArgumentParser(description="Classify every thumbnail as black, white, flat, archive slate or "
                                             "usable, using only the ffmpeg signalstats filter and image fingerprints.")
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--measurements", type=Path, default=Path("analysis/measurements.csv"),
                    help="output of measure_thumbnails.py; its recurring images are added as slates (optional)")
    ap.add_argument("--inventory", type=Path, default=Path("inventory.csv"), help="for upload dates (optional)")
    ap.add_argument("--out", type=Path, default=Path("analysis"))
    ap.add_argument("--limit", type=int, default=0, help="process at most N items (for testing)")
    ap.add_argument("--threads", type=int, default=4, help="parallel ffmpeg processes")
    ap.add_argument("--width", type=int, default=320, help="images are scaled to this width before measuring")
    ap.add_argument("--black", type=float, default=38, help="black: YHIGH (90th percentile, 0-255) below this")
    ap.add_argument("--white", type=float, default=217, help="white: YLOW (10th percentile, 0-255) above this")
    ap.add_argument("--flat", type=float, default=13, help="flat: YHIGH - YLOW below this")
    ap.add_argument("--slate-films", type=int, default=20,
                    help="an image at the start or end found in at least this many items counts as a slate")
    ap.add_argument("--slate-edge", type=int, default=3, help="number of thumbnails at the start and end checked")
    ap.add_argument("--sheet", type=int, default=48, help="random examples per class in the contact sheets")
    a = ap.parse_args()

    films = sorted(p for p in a.thumbnails.iterdir() if p.is_dir())
    if a.limit:
        films = films[: a.limit]
    slates = set()
    if a.measurements.exists():
        with open(a.measurements, encoding="utf-8") as f:
            slates = {(r["identifier"], r["file"]) for r in csv.DictReader(f) if "recurring" in r.get("flag", "")}
    print("Looking for archive slates (the same image at the start or end of many items) ...")
    found = find_slates(films, a.slate_edge, a.slate_films)
    print(f"  {len(found)} found" + (f", plus {len(slates)} recurring images from {a.measurements}" if slates else ""))
    slates |= found
    added = {}
    if a.inventory.exists():
        with open(a.inventory, encoding="utf-8") as f:
            added = {r["identifier"]: (r.get("added") or "")[:10] for r in csv.DictReader(f)}

    def one_film(d: Path):
        images = numbered_thumbnails(d)
        return d.name, images, signalstats(images, a.width) if images else []

    a.out.mkdir(parents=True, exist_ok=True)
    rows, film_rows = [], []
    with ThreadPoolExecutor(a.threads) as ex:
        for n, (ident, images, stats) in enumerate(ex.map(one_film, films), 1):
            if len(stats) != len(images):
                print(f"  warning: {ident}: {len(stats)} measurements for {len(images)} images, skipped")
                continue
            film = []
            for i, (p, m) in enumerate(zip(images, stats)):
                film.append({"identifier": ident, "file": p.name, "second": int(NUMBERED.search(p.name).group(1)),
                             "index": i, "count": len(images),
                             "rel_position": round(i / (len(images) - 1), 3) if len(images) > 1 else 0,
                             **{k: round(v, 2) for k, v in m.items()},
                             "class": "slate" if (ident, p.name) in slates else classify(m, a),
                             "added": added.get(ident, "")})
            rows += film
            first_ok = next((r for r in film if r["class"] == "ok"), None)
            film_rows.append({"identifier": ident, "added": added.get(ident, ""), "thumbnails": len(film),
                              **{f"n_{k}": sum(r["class"] == k for r in film) for k in CLASSES},
                              "first_class": film[0]["class"] if film else "",
                              "first_usable_index": first_ok["index"] if first_ok else "",
                              "first_usable_second": first_ok["second"] if first_ok else ""})
            if n % 100 == 0:
                print(f"  {n}/{len(films)} items")

    if not rows:
        raise SystemExit("No thumbnails measured. Check --thumbnails and that ffmpeg is installed.")
    for name, data in (("quality.csv", rows), ("quality_films.csv", film_rows)):
        with open(a.out / name, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
            w.writeheader()
            w.writerows(data)
    summary(rows, film_rows, a)
    contact_sheets(rows, a)


def summary(rows, film_rows, a):
    n_img, n_film = len(rows), len(film_rows)
    c = Counter(r["class"] for r in rows)
    fc = Counter(r["first_class"] for r in film_rows)
    unusable, first_unusable = sum(c[k] for k in UNUSABLE), sum(fc[k] for k in UNUSABLE)
    skipped = sorted(int(r["first_usable_index"]) for r in film_rows if r["first_usable_index"] not in ("", 0))
    md = ["# Image quality of the Internet Archive thumbnails (ffmpeg signalstats)\n",
          f"{n_img:,} thumbnails in {n_film:,} items. Thresholds: black YHIGH < {a.black:g}, white YLOW > {a.white:g}, "
          f"flat YHIGH - YLOW < {a.flat:g}. Slates: same fingerprint in at least {a.slate_films} items.\n",
          f"**{unusable:,} of {n_img:,} thumbnails ({pct(unusable, n_img)}) are not usable.**\n",
          "| Class | Thumbnails | Share |\n|---|---:|---|"]
    md += [f"| {k} | {c[k]:,} | {pct(c[k], n_img)} |" for k in CLASSES if c[k]]
    md += ["", f"**The first thumbnail is not usable in {first_unusable:,} of {n_film:,} items "
               f"({pct(first_unusable, n_film)}).**\n", "| Class of the first thumbnail | Items | Share |\n|---|---:|---|"]
    md += [f"| {k} | {fc[k]:,} | {pct(fc[k], n_film)} |" for k in CLASSES if fc[k]]
    md += ["", f"Items where at least one thumbnail must be skipped to reach the first usable one: **{len(skipped):,}** "
               f"(median {skipped[len(skipped) // 2] if skipped else 0} skipped). Items without any usable thumbnail: "
               f"{sum(1 for r in film_rows if r['first_usable_index'] == '')}.\n"]

    def zone(r):
        return "first" if r["index"] == 0 else "last" if r["index"] == r["count"] - 1 else "middle"
    md += ["## By position in the item\n", "| Position | Thumbnails | Not usable | black | white | flat | slate |",
           "|---|---:|---|---:|---:|---:|---:|"]
    for z in ("first", "middle", "last"):
        rs = [r for r in rows if zone(r) == z]
        cz = Counter(r["class"] for r in rs)
        md.append(f"| {z} | {len(rs):,} | {pct(sum(cz[k] for k in UNUSABLE), len(rs))} | "
                  + " | ".join(f"{cz[k]:,}" for k in ["black", "white", "flat", "slate"]) + " |")
    periods = [("2002-2011", 2002, 2011), ("2012-2015", 2012, 2015), ("2016-2019", 2016, 2019),
               ("2020-2023", 2020, 2023), ("2024-2026", 2024, 2026)]
    if any(r["added"] for r in rows):
        md += ["", "## By upload period\n", "| Period | Thumbnails | Not usable | First thumbnail not usable |",
               "|---|---:|---|---|"]
        for p, lo, hi in periods:
            rs = [r for r in rows if r["added"][:4].isdigit() and lo <= int(r["added"][:4]) <= hi]
            fs = [r for r in film_rows if r["added"][:4].isdigit() and lo <= int(r["added"][:4]) <= hi]
            if rs:
                md.append(f"| {p} | {len(rs):,} | {pct(sum(r['class'] in UNUSABLE for r in rs), len(rs))} | "
                          f"{pct(sum(r['first_class'] in UNUSABLE for r in fs), len(fs))} |")
    (a.out / "quality.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n" + "\n".join(md[:12]))


def contact_sheets(rows, a):
    rng = random.Random(1)
    for k in CLASSES:
        rs = [r for r in rows if r["class"] == k]
        if not rs:
            continue
        sample = rng.sample(rs, min(a.sheet, len(rs)))
        w, h, per_row = 200, 150, 8
        sheet = Image.new("RGB", (per_row * (w + 4), -(-len(sample) // per_row) * (h + 30)), "white")
        d = ImageDraw.Draw(sheet)
        for i, r in enumerate(sample):
            x, y = (i % per_row) * (w + 4), (i // per_row) * (h + 30)
            try:
                with Image.open(a.thumbnails / r["identifier"] / r["file"]) as im:
                    im = im.convert("RGB")
                    im.thumbnail((w, h))
                    sheet.paste(im, (x + (w - im.width) // 2, y))
            except OSError:
                continue
            d.text((x + 2, y + h + 1), r["identifier"][:30], fill=(60, 60, 60))
            d.text((x + 2, y + h + 14), f"YLOW {r['YLOW']:.0f}  YHIGH {r['YHIGH']:.0f}", fill=(120, 120, 120))
        sheet.save(a.out / f"quality_{k}.jpg", quality=85)
    print(f"\nResults in {a.out}/: quality.csv, quality_films.csv, quality.md, quality_<class>.jpg")


if __name__ == "__main__":
    main()
