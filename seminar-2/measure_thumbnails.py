import argparse
import csv
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw


def dhash(gray: Image.Image) -> int:
    small = np.asarray(gray.resize((9, 8), Image.LANCZOS), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def side_black(arr: np.ndarray, thr: float = 0.06) -> float:
    cols = arr.mean(axis=0)
    w = len(cols)
    left = next((i for i, c in enumerate(cols) if c >= thr), w)
    right = next((i for i, c in enumerate(cols[::-1]) if c >= thr), w)
    return round(min(left + right, w) / w, 3) if w else 0.0


def measure(path: Path) -> dict | None:
    try:
        with Image.open(path) as im:
            gray = im.convert("L")
            w, h = gray.size
            arr = np.asarray(gray, dtype=np.float32) / 255
    except Exception:
        return None
    p1, p99 = np.percentile(arr, [1, 99])
    edges = (np.abs(np.diff(arr, axis=0)).mean() + np.abs(np.diff(arr, axis=1)).mean()) / 2
    m = re.search(r"_(\d+)\.jpg$", path.name)
    return {
        "identifier": path.parent.name, "file": path.name, "second": int(m.group(1)) if m else "",
        "width": w, "height": h, "aspect": round(w / h, 3) if h else "", "side_black": side_black(arr),
        "p1": round(float(p1), 3), "p99": round(float(p99), 3),
        "mean": round(float(arr.mean()), 3), "std": round(float(arr.std()), 3), "edges": round(float(edges), 4),
        "bytes": path.stat().st_size, "dhash": f"{dhash(gray):016x}",
    }


def flag(r: dict, a) -> str:
    if r["p99"] < a.black:
        return "black"
    if r["p1"] > a.white:
        return "white"
    if r["std"] < a.blank and r["edges"] < a.edges:
        return "blank"
    return ""


def hamming(x: np.ndarray, y) -> np.ndarray:
    v = np.bitwise_xor(x, np.uint64(y))
    if hasattr(np, "bitwise_count"):
        return np.bitwise_count(v)
    return np.unpackbits(v.view(np.uint8).reshape(-1, 8), axis=-1).sum(axis=-1)


def sheet(items: list[tuple[Path, str]], path: Path, cols: int = 10, w: int = 192):
    if not items:
        return
    h = w * 9 // 16
    out = Image.new("RGB", (cols * w, -(-len(items) // cols) * (h + 26)), "white")
    d = ImageDraw.Draw(out)
    for i, (p, label) in enumerate(items):
        r, c = divmod(i, cols)
        try:
            with Image.open(p) as im:
                im = im.convert("RGB")
                im.thumbnail((w, h))
                out.paste(im, (c * w + (w - im.width) // 2, r * (h + 26)))
        except Exception:
            pass
        d.text((c * w + 2, r * (h + 26) + h + 1), p.parent.name[:28], fill="black")
        d.text((c * w + 2, r * (h + 26) + h + 13), label[:30], fill="red")
    out.save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description="Measure every downloaded thumbnail: black, white, blank, "
                                             "recurring across films, and frame format.")
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--inventory", type=Path, default=Path("inventory.csv"))
    ap.add_argument("--out", type=Path, default=Path("analysis"))
    ap.add_argument("--limit", type=int, help="process at most N items (for testing)")
    ap.add_argument("--random", action="store_true", help="random sample when used with --limit")
    ap.add_argument("--seed", type=int, default=1, help="seed for --random")
    ap.add_argument("--processes", type=int, default=4)
    ap.add_argument("--black", type=float, default=0.15, help="black: 99th brightness percentile below this (0-1)")
    ap.add_argument("--white", type=float, default=0.85, help="white: 1st brightness percentile above this (0-1)")
    ap.add_argument("--blank", type=float, default=0.05, help="blank: standard deviation below this ...")
    ap.add_argument("--edges", type=float, default=0.015, help="... and mean neighbour difference below this")
    ap.add_argument("--similarity", type=int, default=6,
                    help="max differing bits (of 64) for two images to count as the same")
    ap.add_argument("--recurring", type=int, default=20,
                    help="an image found in at least this many items counts as recurring")
    ap.add_argument("--edge-count", type=int, default=3,
                    help="number of thumbnails at the start and end of each item checked for recurring images")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)

    films = sorted(p for p in a.thumbnails.iterdir() if p.is_dir())
    if a.random:
        random.Random(a.seed).shuffle(films)
    if a.limit:
        films = films[:a.limit]
    paths = [p for f in films for p in f.glob("*.jpg") if re.search(r"_\d+\.jpg$", p.name)]
    print(f"Measuring {len(paths)} thumbnails from {len(films)} items ...")
    with ProcessPoolExecutor(max_workers=a.processes) as ex:
        rows = [r for r in ex.map(measure, paths, chunksize=64) if r]

    by_film = defaultdict(list)
    for r in rows:
        r["flag"] = flag(r, a)
        by_film[r["identifier"]].append(r)
    for rs in by_film.values():
        rs.sort(key=lambda r: r["second"])
        for i, r in enumerate(rs):
            r["index"], r["count"] = i, len(rs)
            r["rel_position"] = round(i / max(len(rs) - 1, 1), 3)

    edge_rows = [r for rs in by_film.values() for r in rs if not r["flag"]
                 and (r["index"] < a.edge_count or r["index"] >= r["count"] - a.edge_count)]
    print(f"Looking for recurring images among {len(edge_rows)} thumbnails at the start and end ...")
    hashes = np.array([int(r["dhash"], 16) for r in edge_rows], dtype=np.uint64)
    film_of = np.array([r["identifier"] for r in edge_rows])
    for i, r in enumerate(edge_rows):
        r["films_with_same_image"] = len(set(film_of[hamming(hashes, hashes[i]) <= a.similarity]))
    for r in rows:
        r.setdefault("films_with_same_image", "")
        if r["films_with_same_image"] and r["films_with_same_image"] >= a.recurring:
            r["flag"] = (r["flag"] + "," if r["flag"] else "") + "recurring"

    inv = {}
    if a.inventory.exists():
        with open(a.inventory, encoding="utf-8") as f:
            inv = {r["identifier"]: r for r in csv.DictReader(f)}
    film_rows = []
    for ident, rs in by_film.items():
        first, meta = rs[0], inv.get(ident, {})
        film_rows.append({
            "identifier": ident, "added": meta.get("added", ""), "length_min": meta.get("length_min", ""),
            "thumbnails": len(rs), "first_second": first["second"], "first_file": first["file"],
            "first_flag": first["flag"], "first_format": f'{first["width"]}x{first["height"]}',
            "first_side_black": first["side_black"],
        })

    fields = list(rows[0].keys())
    with open(a.out / "measurements.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    with open(a.out / "films.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(film_rows[0].keys()))
        w.writeheader()
        w.writerows(film_rows)

    def cat(s):
        return "recurring" if "recurring" in s else (s or "ok")

    n = len(film_rows)
    print(f"\n{n} items, {len(rows)} thumbnails\n\nFirst thumbnail:")
    for k, v in Counter(cat(r["first_flag"]) for r in film_rows).most_common():
        print(f"  {k:<12} {v:5}  ({v / n:.0%})")
    rec, example = Counter(), {}
    for r in rows:
        if "recurring" in r["flag"]:
            rec[r["dhash"]] += 1
            example.setdefault(r["dhash"], r)
    sheet([(a.thumbnails / example[h]["identifier"] / example[h]["file"], f"{c} images")
           for h, c in rec.most_common(10)], a.out / "recurring.jpg", cols=5)
    firsts = [(a.thumbnails / r["identifier"] / r["first_file"], cat(r["first_flag"])) for r in film_rows]
    sheet(random.Random(a.seed).sample(firsts, min(100, len(firsts))), a.out / "first_thumbnails.jpg")
    print(f"\nResults in {a.out}/: measurements.csv, films.csv, recurring.jpg, first_thumbnails.jpg")


if __name__ == "__main__":
    main()
