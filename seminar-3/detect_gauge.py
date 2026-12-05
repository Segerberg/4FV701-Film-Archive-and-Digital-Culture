import argparse
import csv
from collections import defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

GAUGE_COLOR = {"Super 8": (37, 125, 224), "Regular 8": (244, 114, 48), "16 mm": (0, 184, 148),
               "9.5 mm": (238, 127, 172)}


def load_font(size: int = 11):
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
                 "/Library/Fonts/Arial.ttf", "/System/Library/Fonts/Helvetica.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


FONT = load_font()


def crop_bars(a: np.ndarray) -> tuple[np.ndarray, int]:
    flat_col = ((a.mean(axis=0) < 0.06) & (a.std(axis=0) < 0.03)) | (a.std(axis=0) < 0.0025)
    x0 = int(np.argmin(flat_col)) if flat_col.any() else 0
    x1 = len(flat_col) - int(np.argmin(flat_col[::-1])) if flat_col.any() else len(flat_col)
    if x1 - x0 < 20:
        return a, 0
    w = a.shape[1]
    x0, x1 = min(x0, int(0.22 * w)), max(x1, w - int(0.22 * w))
    return a[:, x0:x1], x0


def components(a: np.ndarray, t: float) -> list[dict]:
    h_img, w_img = a.shape
    lab, _ = ndimage.label(ndimage.binary_opening(a >= t, iterations=1))
    holes = []
    for i, sl in enumerate(ndimage.find_objects(lab), start=1):
        ys, xs = sl
        h, w = ys.stop - ys.start, xs.stop - xs.start
        area = int((lab[sl] == i).sum())
        if area < 0.004 * h_img * w_img or area > 0.10 * h_img * w_img:
            continue
        if area / (w * h) < 0.6 or h > 0.6 * h_img or not 0.4 <= w / h <= 3.0:
            continue
        cx = (xs.start + xs.stop) / 2 / w_img
        side = "left" if cx < 0.33 else "right" if cx > 0.67 else "centre"
        if (side == "left" and xs.start / w_img > 0.15) or (side == "right" and xs.stop / w_img < 0.85):
            continue
        holes.append({"x0": xs.start, "y0": ys.start, "x1": xs.stop, "y1": ys.stop, "w": w, "h": h,
                      "cy": (ys.start + ys.stop) / 2 / h_img, "side": side,
                      "cut": ys.start <= 1 or ys.stop >= h_img - 1})
    return holes


def centre_blank(a: np.ndarray, holes: list[dict]) -> tuple[bool, float]:
    h_img, w_img = a.shape
    m = np.ones_like(a, dtype=bool)
    m[:, : int(0.15 * w_img)] = m[:, int(0.85 * w_img):] = False
    for h in holes:
        m[max(h["y0"] - 3, 0): h["y1"] + 3, max(h["x0"] - 3, 0): h["x1"] + 3] = False
    if m.sum() < 100:
        return False, 1.0
    dy = np.abs(np.diff(a, axis=0))[m[1:] & m[:-1]]
    dx = np.abs(np.diff(a, axis=1))[m[:, 1:] & m[:, :-1]]
    edges = float((dy.mean() + dx.mean()) / 2)
    return bool(np.percentile(a[m], 99) < 0.15 or edges < 0.012), round(edges, 4)


def find_holes(a: np.ndarray) -> tuple[list[dict], bool, float]:
    bg = float(np.median(a))
    holes = []
    for t in sorted({max(0.85, bg + 0.2), 0.92, 0.95, 0.985}):
        k = components(a, t)
        if k and len(k) >= len(holes):
            holes = k
    blank, edges = centre_blank(a, holes)
    if not blank:
        holes = [h for h in holes if h["side"] != "centre"]
    return holes, blank, edges


def classify(holes: list[dict], h_img: int, w_img: int) -> tuple[str, str, str]:
    if not holes:
        return "", "", "no perforation found"
    sides = {h["side"] for h in holes}
    if sides == {"centre"}:
        return "9.5 mm", "medium", "hole in the centre of the strip"
    if {"left", "right"} <= sides:
        return "16 mm", "high", "holes on both sides"
    side = [h for h in holes if h["side"] != "centre"]
    whole = [h for h in side if not h["cut"]]
    if any(h["h"] > 1.1 * h["w"] for h in whole):
        return "Super 8", "high", "tall, narrow hole"
    if len(whole) >= 2:
        whole.sort(key=lambda h: h["cy"])
        pitch = (whole[1]["cy"] - whole[0]["cy"]) * h_img
        ratio = np.median([h["h"] for h in whole]) / pitch if pitch > 0 else 0
        if ratio >= 0.25:
            return "Regular 8", "high", f"two holes on one side, hole height / pitch {ratio:.2f}"
        if ratio > 0.08:
            return "16 mm", "high", f"two holes on one side, hole height / pitch {ratio:.2f}"
    width = max(h["w"] for h in side) / w_img
    if width >= 0.14:
        return "Regular 8", "low", f"wide hole on one side ({width:.0%} of the width)"
    return "16 mm", "low", f"small hole on one side ({width:.0%} of the width)"


def analyse(path: Path) -> dict:
    with Image.open(path) as im:
        rgb = im.convert("RGB")
    a = np.asarray(rgb.convert("L"), dtype=np.float32) / 255
    b, ox = crop_bars(a)
    holes, blank, edges = find_holes(b)
    gauge, conf, desc = classify(holes, *b.shape)
    if not holes and float(np.median(b)) > 0.8:
        desc = "background too bright to see perforations"
    if gauge and not blank and conf == "low":
        gauge, conf, desc = "", "", "uncertain hole next to picture content, no guess"
    if gauge and not blank and conf == "high":
        conf, desc = "medium", desc + " (next to picture content)"
    for h in holes:
        h["x0"] += ox
        h["x1"] += ox
    return {"gauge": gauge, "confidence": conf, "description": desc, "holes": holes,
            "centre": "blank" if blank else "content", "edges": edges,
            "sides": ",".join(sorted({h["side"] for h in holes})), "image": rgb}


def draw(res: dict, width: int = 240) -> Image.Image:
    im = res["image"].copy()
    d = ImageDraw.Draw(im)
    color = GAUGE_COLOR.get(res["gauge"], (200, 0, 0))
    for h in res["holes"]:
        d.rectangle([h["x0"], h["y0"], h["x1"] - 1, h["y1"] - 1], outline=color, width=max(2, im.width // 120))
    im = im.resize((width, round(im.height * width / im.width)))
    d = ImageDraw.Draw(im)
    d.rectangle([0, im.height - 14, im.width, im.height], fill=(0, 0, 0))
    d.text((3, im.height - 13), f'{res["gauge"] or "-"} {res["confidence"]}'.strip(),
           fill=color if res["gauge"] else (255, 255, 255), font=FONT)
    return im


def contact_sheet(images: list[tuple[str, Image.Image]], path: Path, per_row: int = 8):
    if not images:
        return
    w = max(b.width for _, b in images)
    h = max(b.height for _, b in images) + 12
    sheet = Image.new("RGB", (per_row * (w + 4), -(-len(images) // per_row) * (h + 4)), (255, 255, 255))
    d = ImageDraw.Draw(sheet)
    for i, (name, b) in enumerate(images):
        x, y = (i % per_row) * (w + 4), (i // per_row) * (h + 4)
        sheet.paste(b, (x, y))
        d.text((x + 2, y + b.height), name[:38], fill=(60, 60, 60), font=FONT)
    sheet.save(path, quality=85)


def main():
    ap = argparse.ArgumentParser(description="Suggest the original film gauge (Super 8, Regular 8, 16 mm, 9.5 mm) "
                                             "from perforations visible in the first thumbnail. No machine learning.")
    ap.add_argument("--image", type=Path, nargs="+", help="test single image files; draws the holes found")
    ap.add_argument("--films", type=Path, default=Path("analysis/films.csv"))
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--out", type=Path, default=Path("analysis"))
    ap.add_argument("--blank-only", action="store_true",
                    help="only thumbnails flagged black, white or blank (faster, but misses scans that show "
                         "perforations next to the picture)")
    ap.add_argument("--max-per-gauge", type=int, default=48, help="examples per gauge in the contact sheet")
    a = ap.parse_args()

    if a.image:
        shown = []
        for p in a.image:
            r = analyse(p)
            print(f"{p.name}: {r['gauge'] or 'no gauge'} ({r['confidence'] or '-'}) - {r['description']}"
                  f"  [{len(r['holes'])} holes: {r['sides']}; centre: {r['centre']}]")
            shown.append((p.name, draw(r)))
        contact_sheet(shown, Path("gauge_test.jpg"), per_row=min(len(shown), 6))
        print("Holes drawn in gauge_test.jpg")
        return

    with open(a.films, encoding="utf-8") as f:
        films = list(csv.DictReader(f))
    flagged = lambda fl: any(k in (fl or "") for k in ("black", "blank", "white"))
    jobs = [(r["identifier"], a.thumbnails / r["identifier"] / r["first_file"]) for r in films
            if r.get("first_file") and (not a.blank_only or flagged(r.get("first_flag")))]

    a.out.mkdir(parents=True, exist_ok=True)
    rows, examples = [], defaultdict(list)
    for n, (ident, p) in enumerate(jobs, 1):
        if not p.is_file():
            continue
        r = analyse(p)
        rows.append({"identifier": ident, "type": "first", "gauge": r["gauge"], "confidence": r["confidence"],
                     "holes": len(r["holes"]), "sides": r["sides"], "centre": r["centre"], "edges": r["edges"],
                     "description": r["description"]})
        if r["gauge"] and len(examples[r["gauge"]]) < a.max_per_gauge:
            examples[r["gauge"]].append((ident, draw(r)))
        if n % 250 == 0:
            print(f"  {n}/{len(jobs)}")

    with open(a.out / "gauge_suggestions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["identifier"])
        w.writeheader()
        w.writerows(rows)
    contact_sheet([b for g in GAUGE_COLOR for b in examples.get(g, [])], a.out / "gauge_suggestions.jpg")
    found = [r for r in rows if r["gauge"]]
    print(f"\n{len(rows)} thumbnails analysed, gauge suggested for {len(found)}:")
    for g in GAUGE_COLOR:
        rs = [r for r in found if r["gauge"] == g]
        if rs:
            print(f"  {g:<10} {len(rs):>5}   ({sum(r['confidence'] == 'high' for r in rs)} with high confidence)")
    print(f"Results: {a.out / 'gauge_suggestions.csv'}, contact sheet: {a.out / 'gauge_suggestions.jpg'}")


if __name__ == "__main__":
    main()
