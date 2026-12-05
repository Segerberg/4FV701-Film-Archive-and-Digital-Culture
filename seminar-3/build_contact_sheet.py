import argparse
import csv
import html
import json
from datetime import date
from pathlib import Path
from urllib.parse import quote

CATEGORIES = {
    "film": ("Film frame", "An image from the film itself, including title cards and intertitles."),
    "blank": ("Blank", "A frame without discernible film content: black, white or grey, "
                       "often showing only leader or perforations."),
    "slate": ("Archive slate", "The Prelinger Archives identification slate added at digitisation."),
    "": ("Unclassified", "Not classified in the manual review."),
}
LEGACY_COLUMNS = {"typ": "type", "tillagd": "added", "manuell": "label", "format": "gauge", "taggar": "tags",
                  "bild": "image"}
LEGACY_VALUES = {"första": "first", "tom": "blank", "arkivskylt": "slate", "svart": "blank", "titel/text": "film",
                 "annat": "", "oklart": "unclear", "intonad skylt": "faded-in slate"}
LEGACY_AUTO = {"svart": "black", "tom": "blank", "vit": "white", "återkommande": "recurring", "platt": "blank"}
GAUGE_LABELS = {"unclear": "Unclear"}

INTRO = (
    "This page shows the first automatically generated thumbnail of every item in the "
    "<a href=\"https://archive.org/details/prelingerhomemovies\">Prelinger Home Movies</a> "
    "collection on the Internet Archive, grouped by a manual classification. "
    "The Internet Archive derives thumbnails at a fixed interval (every 30 or 60 seconds), "
    "and the first one is taken one second into the file. This is therefore the frame that "
    "the platform itself picks to begin describing each film."
)


def item_metadata(folder: Path, ident: str) -> dict:
    p = folder / f"{ident}.json"
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("metadata", {}) if p.exists() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def remote_url(folder: Path, ident: str, fname: str) -> str:
    name = f"{ident}.thumbs/{Path(fname).name}"
    p = folder / f"{ident}.json"
    try:
        files = json.loads(p.read_text(encoding="utf-8")).get("files", []) if p.exists() else []
    except (json.JSONDecodeError, OSError):
        files = []
    for f in files:
        if Path(f.get("name", "")).name == Path(fname).name:
            name = f["name"]
            break
    return f"https://archive.org/download/{ident}/{quote(name)}"


def frame_format(fmt: str) -> str:
    try:
        w, h = map(int, fmt.lower().split("x"))
        r = w / h
    except (ValueError, ZeroDivisionError):
        return ""
    return "16:9" if abs(r - 16 / 9) < 0.08 else "4:3" if abs(r - 4 / 3) < 0.08 else "other"


def text(v) -> str:
    if isinstance(v, list):
        v = v[0] if v else ""
    return str(v or "").strip()


def read_review(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        rows = [{LEGACY_COLUMNS.get((k or "").strip(), (k or "").strip()): v for k, v in r.items()}
                for r in csv.DictReader(f)]
    for r in rows:
        for k in ("type", "label", "gauge"):
            v = (r.get(k) or "").strip()
            r[k] = LEGACY_VALUES.get(v.lower(), v)
        flags = [LEGACY_AUTO.get(t.strip(), t.strip()) for t in (r.get("auto") or "").split(",") if t.strip()]
        r["auto"] = "recurring" if "recurring" in flags else (flags[0] if flags else "")
        r["tags"] = ";".join(LEGACY_VALUES.get(t, t) for t in (r.get("tags") or "").split(";") if t)
    return [r for r in rows if r.get("type", "first") in ("first", "")]


def main():
    ap = argparse.ArgumentParser(description="Build a static website (contact sheet with statistics) of the first "
                                             "thumbnail of every item, grouped by the manual classification.")
    ap.add_argument("--review", type=Path, required=True, help="CSV exported from review.html")
    ap.add_argument("--films", type=Path, default=Path("analysis/films.csv"))
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--metadata", type=Path, default=Path("metadata"), help="cached metadata, used for titles")
    ap.add_argument("--out", type=Path, default=Path("site"))
    ap.add_argument("--include-unclassified", action="store_true", help="also show images without a category")
    ap.add_argument("--remote", action="store_true", help="link images from archive.org instead of copying them")
    ap.add_argument("--width", type=int, default=240, help="width of copied images in pixels")
    ap.add_argument("--quality", type=int, default=72, help="JPEG quality of copied images")
    ap.add_argument("--title", default="First thumbnails in Prelinger Home Movies")
    ap.add_argument("--author", default="", help="name shown in the footer")
    ap.add_argument("--intro", default=INTRO, help="introductory text (HTML allowed)")
    a = ap.parse_args()

    rows = read_review(a.review)
    unclassified = sum(1 for r in rows if not r["label"])
    if not a.include_unclassified:
        rows = [r for r in rows if r["label"]]
    if not rows:
        raise SystemExit(f"No classified first thumbnails in {a.review}.")
    first_file, formats = {}, {}
    if a.films.exists():
        with open(a.films, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                first_file[r["identifier"]] = r.get("first_file", "")
                formats[r["identifier"]] = frame_format(r.get("first_format", ""))
    labels = dict(CATEGORIES)
    for k in sorted({r["label"] for r in rows if r["label"] not in labels}):
        labels[k] = (k.capitalize(), "")

    imgdir = a.out / "img"
    if not a.remote:
        from PIL import Image
        imgdir.mkdir(parents=True, exist_ok=True)
    a.out.mkdir(parents=True, exist_ok=True)

    items, missing, index = [], 0, None
    for r in rows:
        ident = r["identifier"]
        fname = first_file.get(ident) or Path(r.get("image", "")).name
        meta = item_metadata(a.metadata, ident)
        added = r.get("added", "") or text(meta.get("addeddate"))[:10]
        if a.remote:
            if not fname:
                missing += 1
                continue
            src = remote_url(a.metadata, ident, fname)
        else:
            candidates = [a.thumbnails / ident / fname] if fname else []
            if r.get("image"):
                candidates += [Path(r["image"]), a.thumbnails / ident / Path(r["image"]).name,
                               a.review.parent / r["image"]]
            candidates.append(a.thumbnails / f"{ident}.jpg")
            source = next((c for c in candidates if c.is_file()), None)
            if source is None:
                if index is None:
                    index = {}
                    for root in {a.thumbnails, Path("ia_thumbs"), Path("thumbnails")}:
                        if root.is_dir():
                            for q in root.rglob("*.jpg"):
                                index.setdefault(q.name, q)
                names = [n for n in (fname, Path(r.get("image", "")).name) if n]
                source = next((index[n] for n in names if n in index), None)
            if source is None:
                if not missing:
                    print(f"Image not found for {ident}. Tried: " + ", ".join(str(c) for c in candidates))
                missing += 1
                continue
            target = imgdir / f"{ident}.jpg"
            if not target.exists():
                with Image.open(source) as im:
                    im = im.convert("RGB")
                    w = min(a.width, im.width)
                    im.resize((w, round(im.height * w / im.width)), Image.LANCZOS).save(
                        target, quality=a.quality, optimize=True)
            src = f"img/{ident}.jpg"
        gauge = (r.get("gauge") or "").strip()
        items.append({"id": ident, "t": text(meta.get("title")), "y": added[:4], "d": added, "c": r["label"],
                      "a": r.get("auto", ""), "f": formats.get(ident, ""),
                      "tg": [t for t in r.get("tags", "").split(";") if t],
                      "g": GAUGE_LABELS.get(gauge, gauge), "s": src})

    order = [k for k in labels if any(p["c"] == k for p in items)]
    items.sort(key=lambda p: (order.index(p["c"]), p["d"], p["id"]))
    with open(a.out / "classification.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["identifier", "title", "added", "category", "category_label", "automatic_flag",
                    "frame_format", "film_gauge", "tags", "item_url", "image_file"])
        for p in items:
            w.writerow([p["id"], p["t"], p["d"], p["c"], labels[p["c"]][0], p["a"], p["f"], p["g"],
                        ";".join(p["tg"]), f"https://archive.org/details/{p['id']}",
                        first_file.get(p["id"]) or Path(p["s"]).name])

    categories = [{"k": k, "l": labels[k][0], "b": labels[k][1], "n": sum(p["c"] == k for p in items)}
                  for k in order]
    page = (HTML.replace("__TITLE__", html.escape(a.title))
                .replace("__INTRO__", a.intro)
                .replace("__FOOTER__", html.escape((f"Compiled by {a.author}. " if a.author else "")
                                                   + f"Generated {date.today().isoformat()}."))
                .replace("__CATEGORIES__", json.dumps(categories, ensure_ascii=False))
                .replace("__DATA__", json.dumps(items, ensure_ascii=False, separators=(",", ":"))))
    (a.out / "index.html").write_text(page, encoding="utf-8")

    print(f"{len(items)} images -> {a.out / 'index.html'}"
          + (f"  ({missing} image files missing, skipped)" if missing else ""))
    if unclassified and not a.include_unclassified:
        print(f"  {unclassified} images without a category are not included (add --include-unclassified)")
    for k in categories:
        print(f"  {k['l']:<15} {k['n']:>5}  {k['n'] / max(len(items), 1):6.1%}")
    if not a.remote:
        print(f"Images: {sum(p.stat().st_size for p in imgdir.glob('*.jpg')) / 1e6:.1f} MB in {imgdir}")


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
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
  main { max-width: 1400px; margin: 0 auto; padding: 32px 24px 64px; }
  h1 { font-size: 28px; line-height: 1.2; margin: 0 0 12px; font-weight: 600; }
  h2 { font-size: 20px; margin: 0; font-weight: 600; }
  a { color: inherit; }
  .intro { max-width: 760px; color: var(--muted); margin: 0 0 24px; }
  .intro a { color: var(--fg); }

    .bar { display: flex; gap: 2px; height: 14px; margin: 8px 0 12px; }
  .bar span { border-radius: 4px; min-width: 3px; }
  .legend { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 24px; }
  .legend button { display: inline-flex; align-items: center; gap: 8px; padding: 6px 12px;
                   border: 1px solid var(--line); border-radius: 999px; background: var(--bg);
                   color: var(--fg); font: inherit; font-size: 14px; cursor: pointer; }
  .legend button[aria-pressed="false"] { opacity: .45; }
  .legend button:focus-visible { outline: 2px solid var(--fg); outline-offset: 2px; }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .num { color: var(--muted); font-variant-numeric: tabular-nums; }

  .tools { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 8px;
           position: sticky; top: 0; background: var(--bg); padding: 10px 0; z-index: 2;
           border-bottom: 1px solid var(--line); }
  .tools input[type=search] { flex: 1 1 260px; max-width: 360px; padding: 7px 10px; font: inherit;
           border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); }
  .tools label { color: var(--muted); font-size: 14px; }
  .tools select { padding: 6px 8px; font: inherit; font-size: 14px; border: 1px solid var(--line);
                  border-radius: 6px; background: var(--bg); color: var(--fg); }
  .tools .count { margin-left: auto; color: var(--muted); font-size: 14px; }

  section { margin-top: 32px; }
  section header { display: flex; align-items: baseline; gap: 12px; flex-wrap: wrap;
                   padding-bottom: 8px; margin-bottom: 12px; border-bottom: 1px solid var(--line); }
  section header .desc { color: var(--muted); font-size: 14px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(var(--size, 150px), 1fr)); gap: 10px; }
  figure { margin: 0; background: var(--card); border-radius: 4px; overflow: hidden; }
  figure a { display: block; text-decoration: none; }
  figure img { display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: contain; background: #000; }
  figcaption { padding: 5px 7px 6px; font-size: 12px; line-height: 1.35; }
  figcaption .t { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical;
                  overflow: hidden; min-height: 2.7em; }
  figcaption .m { color: var(--muted); font-family: ui-monospace, Menlo, Consolas, monospace;
                  font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  body.compact figcaption { display: none; }
  figure a:hover img, figure a:focus-visible img { outline: 2px solid var(--fg); outline-offset: -2px; }
  .more { margin-top: 12px; padding: 7px 14px; font: inherit; font-size: 14px; cursor: pointer;
          border: 1px solid var(--line); border-radius: 6px; background: var(--bg); color: var(--fg); }
  footer { margin-top: 48px; padding-top: 16px; border-top: 1px solid var(--line);
           color: var(--muted); font-size: 13px; max-width: 760px; }
  table.data { border-collapse: collapse; font-size: 14px; margin: 0 0 8px; }
  table.data td, table.data th { padding: 4px 16px 4px 0; text-align: left; }
  table.data td.r, table.data th.r { text-align: right; font-variant-numeric: tabular-nums; }
  details { margin-bottom: 16px; }
  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(520px, 100%), 1fr)); gap: 32px 40px; margin: 8px 0 40px; }
  .chart { min-width: 0; overflow-x: auto; }
  .chart h3 { font-size: 16px; font-weight: 600; margin: 0 0 2px; }
  .chart .sub { color: var(--muted); font-size: 13px; margin: 0 0 12px; }
  .rows { display: grid; grid-template-columns: max-content 1fr max-content; gap: 8px 12px; align-items: center; }
  .rows .lab { font-size: 13px; font-variant-numeric: tabular-nums; }
  .rows .n { font-size: 12px; color: var(--muted); font-variant-numeric: tabular-nums; text-align: right; }
  .seg { display: flex; gap: 2px; height: 22px; }
  .seg span { border-radius: 4px; min-width: 2px; cursor: pointer; }
  .seg span:hover { outline: 2px solid var(--fg); outline-offset: 1px; }
  .chart svg { width: 100%; height: auto; display: block; overflow: visible; }
  .chart svg text { fill: var(--muted); font-size: 11px; font-family: inherit; }
  .chart svg .grid { stroke: var(--line); }
  .chart svg rect.s { stroke: var(--bg); stroke-width: 1; }
  .chart svg g.col:hover rect.s { opacity: .8; }
  .chart .mini { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 10px; font-size: 12px; color: var(--muted); }
  .chart .mini span { display: inline-flex; align-items: center; gap: 6px; }
  .chart details { margin: 12px 0 0; }
  table.data.small { font-size: 12px; }
  table.mx td.v { text-align: right; font-variant-numeric: tabular-nums; min-width: 64px; border-radius: 3px; }
  #tip { position: fixed; pointer-events: none; z-index: 10; background: var(--fg); color: var(--bg);
         font-size: 12px; line-height: 1.4; padding: 6px 9px; border-radius: 4px; max-width: 260px;
         opacity: 0; transition: opacity .08s; white-space: pre-line; }
  h2.part { font-size: 22px; margin: 40px 0 6px; }
  .note { color: var(--muted); font-size: 13px; max-width: 760px; margin: 0 0 16px; }
  summary { cursor: pointer; color: var(--muted); font-size: 14px; }
</style>
</head>
<body>
<main>
  <h1>__TITLE__</h1>
  <p class="intro">__INTRO__</p>

  <div class="bar" id="bar" role="img"></div>
  <div class="legend" id="legend"></div>
  <details>
    <summary>Show as table</summary>
    <table class="data" id="table"></table>
  </details>

  <h2 class="part" id="statistics">Statistics</h2>
  <p class="note">All figures are computed from the manual classification. Periods refer to the date each item
  was added to the Internet Archive, not when the film was shot. Ranges in brackets are 95 % Wilson confidence
  intervals. Click a segment to see those images in the contact sheet.</p>
  <p class="note">The periods follow how the collection was uploaded and digitised rather than equal spans of years:</p>
  <ul class="note" id="periodnotes"></ul>
  <div class="stats" id="stats"></div>

  <h2 class="part" id="sheet">Contact sheet</h2>
  <div class="tools">
    <input type="search" id="q" placeholder="Search title or identifier" aria-label="Search title or identifier">
    <select id="period" aria-label="Upload period"></select>
    <select id="gauge" aria-label="Film gauge"></select>
    <select id="tagsel" aria-label="Tag"></select>
    <label><input type="checkbox" id="compact"> Images only</label>
    <label>Size <input type="range" id="size" min="90" max="260" value="150" aria-label="Thumbnail size"></label>
    <button type="button" class="more" id="reset" style="margin:0">Show all</button>
    <span class="count" id="count"></span>
  </div>

  <div id="sections"></div>

  <footer>
    <p>Each thumbnail links to its item on the Internet Archive. Images are reduced copies of
    thumbnails derived by the Internet Archive; rights are as stated on each item page.
    The classification is available as <a href="classification.csv">classification.csv</a>.</p>
    <p>__FOOTER__</p>
  </footer>
</main>
<div id="tip" role="tooltip"></div>
<script>
const CATS = __CATEGORIES__;
const CFG = { noun: "first thumbnail" };
const Noun = "First thumbnail";
const DATA = __DATA__;
const PAGE = 240;
const COLORS = ["--c0", "--c1", "--c2", "--c3", "--c4", "--c5"];
const total = DATA.length;
const colorOf = (k, i) => k === "" ? "var(--c6)" : `var(${COLORS[i % COLORS.length]})`;
const pct = n => (100 * n / total).toFixed(1) + " %";
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

const state = { on: new Set(CATS.map(c => c.k)), q: "", p: "", g: "", t: "", shown: {} };
const TAGS = [...new Set(DATA.flatMap(d => d.tg || []))].sort();
document.getElementById("tagsel").innerHTML = `<option value="">All tags</option>` +
  TAGS.map(t => `<option>${esc(t)}</option>`).join("");
if (!TAGS.length) document.getElementById("tagsel").hidden = true;
const GORDER = ["Super 8", "Regular 8", "16 mm", "9.5 mm", "Unclear"];
const gauges = [...GORDER, ...new Set(DATA.map(d => d.g))].filter((g, i, a) => g && a.indexOf(g) === i && DATA.some(d => d.g === g));
document.getElementById("gauge").innerHTML = `<option value="">All film gauges</option>` +
  `<option value="__any">Any gauge identified</option>` + gauges.map(g => `<option>${g}</option>`).join("");
if (!gauges.length) document.getElementById("gauge").hidden = true;
const PERIODS = [
  ["2002–2008", 2002, 2011, "Early, small uploads, mostly older video transfers with the film edges cropped."],
  ["2012–2015", 2012, 2015, "The first mass uploads. Nearly every item has an animated GIF."],
  ["2016–2018", 2016, 2019, "Uploads after the Internet Archive stopped making GIFs."],
  ["2020", 2020, 2022, "A single mass upload where the Prelinger Archives slate is burnt into the file."],
  ["2023–2026", 2023, 2026, "New scans where the film edges and perforations are visible; from 2026 often with a faded-in slate."]];
document.getElementById("periodnotes").innerHTML = PERIODS.map(([p, , , t]) => `<li><strong>${p}</strong>: ${t}</li>`).join("");
const periodOf = y => { const n = +y; for (const [p, lo, hi] of PERIODS) if (n >= lo && n <= hi) return p; return "Unknown"; };
DATA.forEach(d => d.p = periodOf(d.y));
const periodsUsed = [...PERIODS.map(p => p[0]), "Unknown"].filter(p => DATA.some(d => d.p === p));
document.getElementById("period").innerHTML = `<option value="">All upload periods</option>` +
  periodsUsed.map(p => `<option>${p}</option>`).join("");

document.getElementById("bar").setAttribute("aria-label",
  CATS.map(c => `${c.l}: ${c.n} (${pct(c.n)})`).join(", "));
document.getElementById("bar").innerHTML = CATS.map((c, i) =>
  `<span style="flex:${c.n};background:${colorOf(c.k, i)}" title="${esc(c.l)}: ${c.n} (${pct(c.n)})"></span>`).join("");
document.getElementById("legend").innerHTML = CATS.map((c, i) =>
  `<button type="button" data-k="${esc(c.k)}" aria-pressed="true">
     <span class="dot" style="background:${colorOf(c.k, i)}"></span>${esc(c.l)}
     <span class="num">${c.n.toLocaleString("en")} · ${pct(c.n)}</span></button>`).join("");
document.getElementById("table").innerHTML =
  `<tr><th>Category</th><th class="r">Items</th><th class="r">Share</th></tr>` +
  CATS.map(c => `<tr><td>${esc(c.l)}</td><td class="r">${c.n}</td><td class="r">${pct(c.n)}</td></tr>`).join("") +
  `<tr><th>Total</th><th class="r">${total}</th><th class="r">100 %</th></tr>`;

function card(d) {
  const meta = [d.id, d.y, d.g, ...(d.tg || [])].filter(Boolean).join(" · ");
  return `<figure><a href="https://archive.org/details/${encodeURIComponent(d.id)}" target="_blank" rel="noopener"
      title="${esc(d.t || d.id)}">
    <img loading="lazy" decoding="async" src="${esc(d.s)}" alt="${Noun} of ${esc(d.t || d.id)}">
    <figcaption><div class="t">${esc(d.t || "Untitled")}</div><div class="m">${esc(meta)}</div></figcaption>
  </a></figure>`;
}

function render() {
  const q = state.q.toLowerCase();
  let visible = 0;
  document.getElementById("sections").innerHTML = CATS.filter(c => state.on.has(c.k)).map(c => {
    const items = DATA.filter(d => d.c === c.k && (!state.p || d.p === state.p) &&
      (!state.g || (state.g === "__any" ? !!d.g : d.g === state.g)) &&
      (!state.t || (d.tg || []).includes(state.t)) && (!q || d.id.toLowerCase().includes(q) || d.t.toLowerCase().includes(q)));
    visible += items.length;
    if (!items.length) return "";
    const limit = state.shown[c.k] || PAGE;
    const rest = items.length - limit;
    return `<section>
      <header><h2>${esc(c.l)}</h2><span class="num">${items.length.toLocaleString("en")}</span>
        <span class="desc">${esc(c.b)}</span></header>
      <div class="grid">${items.slice(0, limit).map(card).join("")}</div>
      ${rest > 0 ? `<button class="more" data-k="${esc(c.k)}">Show ${Math.min(rest, PAGE * 4)} more of ${rest}</button>` : ""}
    </section>`;
  }).join("");
  document.getElementById("count").textContent =
    `${visible.toLocaleString("en")} of ${total.toLocaleString("en")} items`;
}

document.getElementById("legend").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  const k = b.dataset.k;
  state.on.has(k) ? state.on.delete(k) : state.on.add(k);
  b.setAttribute("aria-pressed", state.on.has(k));
  render();
});
document.getElementById("sections").addEventListener("click", e => {
  const b = e.target.closest("button.more"); if (!b) return;
  state.shown[b.dataset.k] = (state.shown[b.dataset.k] || PAGE) + PAGE * 4;
  render();
});
let timer;
document.getElementById("q").addEventListener("input", e => {
  clearTimeout(timer); timer = setTimeout(() => { state.q = e.target.value.trim(); render(); }, 150);
});
document.getElementById("reset").addEventListener("click", () => {
  state.on = new Set(CATS.map(c => c.k)); state.p = ""; state.q = ""; state.g = ""; state.t = "";
  document.getElementById("period").value = ""; document.getElementById("gauge").value = ""; document.getElementById("tagsel").value = ""; document.getElementById("q").value = "";
  document.querySelectorAll(".legend button").forEach(b => b.setAttribute("aria-pressed", "true"));
  render();
});
document.getElementById("period").addEventListener("change", e => { state.p = e.target.value; render(); });
document.getElementById("gauge").addEventListener("change", e => { state.g = e.target.value; render(); });
document.getElementById("tagsel").addEventListener("change", e => { state.t = e.target.value; render(); });
document.getElementById("compact").addEventListener("change", e =>
  document.body.classList.toggle("compact", e.target.checked));
document.getElementById("size").addEventListener("input", e =>
  document.documentElement.style.setProperty("--size", e.target.value + "px"));

function wilson(k, n, z = 1.96) {
  if (!n) return [0, 0];
  const p = k / n, d = 1 + z * z / n, c = p + z * z / (2 * n);
  const r = z * Math.sqrt(p * (1 - p) / n + z * z / (4 * n * n));
  return [(c - r) / d, (c + r) / d];
}
const f1 = x => (100 * x).toFixed(1);
const ci = (k, n) => { const [lo, hi] = wilson(k, n); return `[${f1(lo)}–${f1(hi)}]`; };
const catColor = k => colorOf(k, CATS.findIndex(c => c.k === k));
const catLabel = k => (CATS.find(c => c.k === k) || { l: k }).l;
const legendRow = items => `<div class="mini">${items.map(([l, col]) =>
  `<span><span class="dot" style="background:${col}"></span>${esc(l)}</span>`).join("")}</div>`;

function shareRows(groups, keys, colorFn, labelFn, getKey, clickable) {
  return `<div class="rows">${groups.map(g => {
    const items = DATA.filter(d => d.p === g && getKey(d));
    const n = items.length;
    const segs = keys.map(k => {
      const m = items.filter(d => getKey(d) === k).length;
      if (!m) return "";
      const tip = `${g}\n${labelFn(k)}: ${m} of ${n}\n${f1(m / n)} % ${ci(m, n)}`;
      return `<span style="flex:${m};background:${colorFn(k)}" data-tip="${esc(tip)}"
        ${clickable ? `data-p="${esc(g)}" data-k="${esc(k)}"` : ""}></span>`;
    }).join("");
    return `<div class="lab">${esc(g)}</div><div class="seg">${segs}</div><div class="n">n = ${n.toLocaleString("en")}</div>`;
  }).join("")}</div>`;
}

function periodTable(keys, labelFn, getKey) {
  const head = `<tr><th>Period</th><th class="r">n</th>${keys.map(k => `<th class="r">${esc(labelFn(k))}</th>`).join("")}</tr>`;
  const body = periodsUsed.map(g => {
    const items = DATA.filter(d => d.p === g && getKey(d)); const n = items.length;
    if (!n) return "";
    return `<tr><td>${g}</td><td class="r">${n}</td>${keys.map(k => {
      const m = items.filter(d => getKey(d) === k).length;
      return `<td class="r">${m} (${f1(m / n)} %)<br><span class="num">${ci(m, n)}</span></td>`;
    }).join("")}</tr>`;
  }).join("");
  return `<details><summary>Show as table</summary><table class="data small">${head}${body}</table></details>`;
}

function yearChart() {
  const years = DATA.map(d => +d.y).filter(Boolean);
  if (!years.length) return "";
  const y0 = Math.min(...years), y1 = Math.max(...years), span = y1 - y0 + 1;
  const W = 600, H = 230, L = 40, B = 24, T = 8, pw = W - L - 8, ph = H - B - T;
  const per = {}; DATA.forEach(d => { if (+d.y) (per[d.y] ||= []).push(d); });
  const max = Math.max(...Object.values(per).map(a => a.length));
  const step = Math.pow(10, Math.floor(Math.log10(max))); const top = Math.ceil(max / step) * step;
  const ticks = [0, .25, .5, .75, 1].map(t => Math.round(top * t));
  const bw = pw / span, gap = Math.min(4, bw * .2);
  let s = ticks.map(t => { const y = T + ph - ph * t / top;
    return `<line class="grid" x1="${L}" x2="${W - 8}" y1="${y}" y2="${y}"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${t}</text>`; }).join("");
  for (let y = y0; y <= y1; y++) {
    const items = per[y] || []; const x = L + (y - y0) * bw + gap / 2;
    let acc = 0, rects = "";
    CATS.forEach(c => {
      const m = items.filter(d => d.c === c.k).length; if (!m) return;
      const h = ph * m / top; acc += h;
      rects += `<rect class="s" x="${x}" y="${T + ph - acc}" width="${bw - gap}" height="${h}" fill="${catColor(c.k)}"/>`;
    });
    const tip = `${y}: ${items.length} items` + CATS.map(c => {
      const m = items.filter(d => d.c === c.k).length; return m ? `\n${c.l}: ${m}` : ""; }).join("");
    s += `<g class="col" data-tip="${esc(tip)}">${rects}<rect x="${x - gap / 2}" y="${T}" width="${bw}" height="${ph}" fill="transparent"/></g>`;
    if ((y - y0) % (span > 14 ? 2 : 1) === 0)
      s += `<text x="${x + (bw - gap) / 2}" y="${H - 6}" text-anchor="middle">${y}</text>`;
  }
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Items added per year by category">${s}</svg>`;
}

const AUTO = { ok: "No flag", recurring: "Recurring image", black: "Black", blank: "Blank", white: "White" };
const AUTO_MAP = { ok: "film", recurring: "slate", black: "blank", blank: "blank", white: "blank" };
function autoMatrix() {
  const rows = DATA.filter(d => d.a);
  if (!rows.length) return "";
  const autos = [...Object.keys(AUTO), ...new Set(rows.map(d => d.a).filter(a => !(a in AUTO)))].filter(a => rows.some(d => d.a === a));
  const agree = rows.filter(d => AUTO_MAP[d.a] === d.c).length;
  const head = `<tr><th>Automatic \\ manual</th>${CATS.map(c => `<th class="r">${esc(c.l)}</th>`).join("")}<th class="r">n</th></tr>`;
  const body = autos.map(a => {
    const r = rows.filter(d => d.a === a);
    return `<tr><td>${esc(AUTO[a] || a)}</td>${CATS.map(c => {
      const m = r.filter(d => d.c === c.k).length, sh = m / r.length;
      const ok = AUTO_MAP[a] === c.k;
      return `<td class="v" style="background:color-mix(in srgb, var(--c0) ${Math.round(sh * 70)}%, transparent);${sh > .55 ? "color:#fff;" : ""}${ok ? "font-weight:600;" : ""}"
        data-tip="${esc(`${AUTO[a] || a} → ${c.l}\n${m} of ${r.length} (${f1(sh)} %)`)}">${m || ""}</td>`;
    }).join("")}<td class="r num">${r.length}</td></tr>`;
  }).join("");
  return `<div class="chart"><h3>Automatic detection vs manual review</h3>
    <p class="sub">The automatic flags (brightness, contrast, edges and recurring images) agree with the manual
    category for ${f1(agree / rows.length)} % ${ci(agree, rows.length)} of ${rows.length.toLocaleString("en")} images.
    Shading shows each row's share; bold cells are the expected match.</p>
    <table class="data small mx">${head}${body}</table></div>`;
}

function tagChart(tag) {
  const items = DATA.filter(d => (d.tg || []).includes(tag) && d.d);
  if (!items.length) return "";
  const dates = items.map(d => d.d).sort();
  const years = DATA.map(d => +d.y).filter(Boolean);
  const y0 = Math.min(...years), y1 = Math.max(...years), span = y1 - y0 + 1;
  const W = 600, H = 190, L = 40, B = 24, T = 8, pw = W - L - 8, ph = H - B - T;
  const per = {}; items.forEach(d => per[d.y] = (per[d.y] || 0) + 1);
  const all = {}; DATA.forEach(d => { if (+d.y) all[d.y] = (all[d.y] || 0) + 1; });
  const max = Math.max(...Object.values(per));
  const top = max <= 10 ? Math.max(2, Math.ceil(max / 2) * 2) : Math.ceil(max / 10) * 10;
  const bw = pw / span, gap = Math.min(4, bw * .2);
  let s = [0, .5, 1].map(t => { const y = T + ph - ph * t;
    return `<line class="grid" x1="${L}" x2="${W - 8}" y1="${y}" y2="${y}"/><text x="${L - 6}" y="${y + 4}" text-anchor="end">${Math.round(top * t)}</text>`; }).join("");
  for (let y = y0; y <= y1; y++) {
    const n = per[y] || 0, x = L + (y - y0) * bw + gap / 2, h = ph * n / top;
    s += `<g class="col" data-tip="${y}: ${n} of ${all[y] || 0} items added that year${all[y] ? ` (${f1(n / all[y])} %)` : ""}">
      ${n ? `<rect class="s" x="${x}" y="${T + ph - h}" width="${bw - gap}" height="${h}" rx="3" fill="var(--c4)"/>` : ""}
      <rect x="${x - gap / 2}" y="${T}" width="${bw}" height="${ph}" fill="transparent"/></g>`;
    if ((y - y0) % (span > 14 ? 2 : 1) === 0)
      s += `<text x="${x + (bw - gap) / 2}" y="${H - 6}" text-anchor="middle">${y}</text>`;
  }
  const cats = CATS.filter(c => items.some(d => d.c === c.k)).map(c => `${c.l.toLowerCase()} ${items.filter(d => d.c === c.k).length}`);
  return `<div class="chart"><h3>Tag: ${esc(tag)}</h3>
    <p class="sub">${items.length} ${CFG.noun}s, added between <strong>${dates[0]}</strong> and <strong>${dates[dates.length - 1]}</strong>
    (${esc(cats.join(", "))}). Bars show the number per year the items were added.</p>
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Items tagged ${esc(tag)} per year">${s}</svg></div>`;
}

function renderStats() {
  const keys = CATS.map(c => c.k);
  const film = DATA.filter(d => d.c === "film").length;
  let h = `<div class="chart"><h3>${Noun} by upload period</h3>
    <p class="sub">Overall, ${f1(film / total)} % ${ci(film, total)} of ${CFG.noun}s show an image from the film itself.</p>
    ${shareRows(periodsUsed, keys, catColor, catLabel, d => d.c, true)}
    ${legendRow(CATS.map(c => [c.l, catColor(c.k)]))}
    ${periodTable(keys, catLabel, d => d.c)}</div>`;
  h += `<div class="chart"><h3>Items added per year</h3>
    <p class="sub">Number of items by the year they were added, coloured by the category of the ${CFG.noun}.</p>
    ${yearChart()}${legendRow(CATS.map(c => [c.l, catColor(c.k)]))}</div>`;
  if (DATA.some(d => d.f)) {
    const fk = ["4:3", "16:9", "other"].filter(k => DATA.some(d => d.f === k));
    const fc = k => ({ "4:3": "var(--c0)", "16:9": "var(--c1)", other: "var(--c6)" })[k];
    h += `<div class="chart"><h3>Frame format of the ${CFG.noun}</h3>
      <p class="sub">Aspect ratio of the derived thumbnail. A 16:9 frame from a 4:3 film means side bars were added at digitisation.</p>
      ${shareRows(periodsUsed, fk, fc, k => k, d => d.f, false)}
      ${legendRow(fk.map(k => [k, fc(k)]))}
      ${periodTable(fk, k => k, d => d.f)}</div>`;
  }
  if (gauges.length) {
    const gc = g => ({ "Super 8": "var(--c0)", "Regular 8": "var(--c1)", "16 mm": "var(--c2)", "9.5 mm": "var(--c4)", Unclear: "var(--c6)" })[g] || "var(--c3)";
    const withG = DATA.filter(d => d.g);
    const inCat = CATS.filter(c => withG.some(d => d.c === c.k)).map(c => `${c.l.toLowerCase()} (${withG.filter(d => d.c === c.k).length})`);
    h += `<div class="chart"><h3>Film gauge visible in the ${CFG.noun}</h3>
      <p class="sub">Identified from perforations and edge markings in ${withG.length.toLocaleString("en")} images,
      mostly leader frames: ${esc(inCat.join(", "))}. The gauge is visible only when the image shows the
      film strip itself, so this is not a count of gauges in the collection.</p>
      ${shareRows(periodsUsed.filter(p => withG.some(d => d.p === p)), gauges, gc, g => g, d => d.g, false)}
      ${legendRow(gauges.map(g => [g, gc(g)]))}
      ${periodTable(gauges, g => g, d => d.g)}</div>`;
  }
  TAGS.forEach(t => h += tagChart(t));
  h += autoMatrix();
  document.getElementById("stats").innerHTML = h;
}

document.getElementById("stats").addEventListener("click", e => {
  const s = e.target.closest("[data-p][data-k]"); if (!s) return;
  state.p = s.dataset.p; state.on = new Set([s.dataset.k]); state.q = "";
  document.getElementById("period").value = state.p; document.getElementById("q").value = "";
  document.querySelectorAll(".legend button").forEach(b => b.setAttribute("aria-pressed", state.on.has(b.dataset.k)));
  render(); document.getElementById("sheet").scrollIntoView({ behavior: "smooth" });
});

const tip = document.getElementById("tip");
document.addEventListener("mousemove", e => {
  const t = e.target.closest("[data-tip]");
  if (!t) { tip.style.opacity = 0; return; }
  tip.textContent = t.dataset.tip; tip.style.opacity = 1;
  const x = Math.min(e.clientX + 14, innerWidth - tip.offsetWidth - 8);
  const y = e.clientY + 16 + tip.offsetHeight > innerHeight ? e.clientY - tip.offsetHeight - 10 : e.clientY + 16;
  tip.style.left = x + "px"; tip.style.top = y + "px";
});

renderStats();
render();
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()