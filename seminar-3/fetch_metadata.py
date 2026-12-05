import argparse
import csv
import json
import random
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "film-archive-digital-culture/1.0"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def collection_ids(collection: str) -> list[str]:
    ids, cursor = [], None
    while True:
        params = {"q": f"collection:{collection} AND mediatype:movies", "fields": "identifier", "count": 10000}
        if cursor:
            params["cursor"] = cursor
        data = json.loads(get("https://archive.org/services/search/v1/scrape?" + urllib.parse.urlencode(params)))
        ids += [it["identifier"] for it in data.get("items", [])]
        print(f"  fetched {len(ids)} of {data.get('total', '?')}")
        cursor = data.get("cursor")
        if not cursor:
            return ids


def parse_length(value) -> float | None:
    s = str(value or "").strip()
    if re.fullmatch(r"\d+(\.\d+)?", s):
        return float(s)
    if re.fullmatch(r"\d+(:\d{1,2}){1,2}(\.\d+)?", s):
        secs = 0.0
        for part in s.split(":"):
            secs = secs * 60 + float(part)
        return secs
    return None


def metadata(ident: str, metadir: Path) -> dict:
    path = metadir / f"{ident}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    meta = json.loads(get(f"https://archive.org/metadata/{ident}"))
    path.write_text(json.dumps(meta), encoding="utf-8")
    return meta


def inventory_row(ident: str, meta: dict) -> dict:
    files = meta.get("files", [])
    md = meta.get("metadata", {})
    gifs = [f for f in files if f.get("format") == "Animated GIF"]
    thumbs = sorted(int(m.group(1)) for f in files if f.get("format") == "Thumbnail"
                    and (m := re.search(r"_(\d+)\.jpg$", f.get("name", ""))))
    steps = [b - a for a, b in zip(thumbs[1:], thumbs[2:])]
    lengths = [n for f in files if (n := parse_length(f.get("length"))) and n > 0]
    title = md.get("title", "")
    return {
        "identifier": ident,
        "title": title[0] if isinstance(title, list) and title else title,
        "has_gif": "yes" if gifs else "no",
        "gif_file": gifs[0]["name"] if gifs else "",
        "gif_bytes": int(gifs[0].get("size", 0) or 0) if gifs else "",
        "length_min": round(max(lengths) / 60, 1) if lengths else "",
        "thumbnails": len(thumbs),
        "interval_s": max(set(steps), key=steps.count) if steps else "",
        "added": str(md.get("addeddate", ""))[:10],
        "status": "",
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Fetch Internet Archive metadata (and animated GIFs) for a collection "
                                             "and write an inventory.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--collection", help="collection identifier, e.g. prelingerhomemovies")
    src.add_argument("--list", type=Path, help="text file with one identifier per line")
    ap.add_argument("--limit", type=int, help="process at most N items (for testing)")
    ap.add_argument("--random", action="store_true", help="random sample when used with --limit")
    ap.add_argument("--seed", type=int, default=1, help="seed for --random")
    ap.add_argument("--metadata", type=Path, default=Path("metadata"), help="folder for cached metadata JSON")
    ap.add_argument("--gifs", type=Path, default=Path("gifs"), help="folder for downloaded GIFs")
    ap.add_argument("--no-gifs", action="store_true", help="fetch metadata only, do not download GIFs")
    ap.add_argument("--inventory", type=Path, default=Path("inventory.csv"))
    ap.add_argument("--pause", type=float, default=0.2, help="seconds between requests")
    a = ap.parse_args()

    a.metadata.mkdir(parents=True, exist_ok=True)
    if not a.no_gifs:
        a.gifs.mkdir(parents=True, exist_ok=True)

    if a.collection:
        idfile = a.metadata / f"_{a.collection}_identifiers.txt"
        if idfile.exists():
            ids = idfile.read_text().split()
            print(f"Read {len(ids)} identifiers from {idfile}")
        else:
            print(f"Fetching the item list for {a.collection}")
            ids = collection_ids(a.collection)
            idfile.write_text("\n".join(ids) + "\n")
    else:
        ids = [line.strip() for line in a.list.read_text().splitlines() if line.strip()]
    if a.random:
        random.Random(a.seed).shuffle(ids)
    if a.limit:
        ids = ids[:a.limit]

    rows = []
    for n, ident in enumerate(ids, 1):
        try:
            row = inventory_row(ident, metadata(ident, a.metadata))
        except Exception as e:
            rows.append({"identifier": ident, "status": f"error: {e.__class__.__name__}"})
            print(f"  [{n}/{len(ids)}] {ident}: metadata error ({e.__class__.__name__})")
            continue
        target = a.gifs / f"{ident}.gif"
        if row["has_gif"] == "no":
            row["status"] = "no gif"
        elif a.no_gifs:
            row["status"] = "gif not downloaded"
        elif target.exists():
            row["status"] = "already downloaded"
        else:
            try:
                target.write_bytes(get(f"https://archive.org/download/{ident}/{urllib.parse.quote(row['gif_file'])}"))
                row["status"] = "downloaded"
            except Exception as e:
                row["status"] = f"error: {e.__class__.__name__}"
        rows.append(row)
        print(f"  [{n}/{len(ids)}] {ident:<45} {row['status']}")
        time.sleep(a.pause)

    fields = ["identifier", "title", "has_gif", "gif_file", "gif_bytes", "length_min",
              "thumbnails", "interval_s", "added", "status"]
    with open(a.inventory, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fields})

    with_gif = sum(1 for r in rows if r.get("has_gif") == "yes")
    errors = sum(1 for r in rows if str(r.get("status", "")).startswith("error"))
    print(f"\nItems: {len(rows)}   with GIF: {with_gif} ({with_gif / max(len(rows), 1):.0%})   errors: {errors}"
          + ("  (run again to retry)" if errors else ""))
    print(f"Inventory: {a.inventory}   metadata: {a.metadata}/" + ("" if a.no_gifs else f"   GIFs: {a.gifs}/"))


if __name__ == "__main__":
    main()
