import argparse
import json
import random
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

USER_AGENT = "film-archive-digital-culture/1.0"


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def second(name: str) -> int:
    m = re.search(r"_(\d+)\.jpg$", name)
    return int(m.group(1)) if m else -1


def jobs_for(meta: dict, ident: str, outdir: Path, first_only: bool):
    thumbs = sorted((f for f in meta.get("files", []) if f.get("format") == "Thumbnail"),
                    key=lambda f: second(f.get("name", "")))
    if first_only:
        thumbs = thumbs[:1]
    return [(ident, f["name"], f"https://archive.org/download/{ident}/{urllib.parse.quote(f['name'])}",
             outdir / ident / Path(f["name"]).name, int(f.get("size", 0) or 0)) for f in thumbs]


def fetch(job, pause: float) -> str:
    ident, name, url, target, size = job
    if target.exists() and (not size or target.stat().st_size == size):
        return "exists"
    try:
        data = get(url)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        time.sleep(pause)
        return "downloaded"
    except Exception as e:
        return f"error: {e.__class__.__name__}"


def main() -> None:
    ap = argparse.ArgumentParser(description="Download the automatically generated thumbnails of every item "
                                             "whose metadata is cached locally.")
    ap.add_argument("--metadata", type=Path, default=Path("metadata"), help="folder with cached metadata JSON")
    ap.add_argument("--out", type=Path, default=Path("thumbnails"))
    ap.add_argument("--first-only", action="store_true", help="only the first thumbnail of each item")
    ap.add_argument("--limit", type=int, help="process at most N items (for testing)")
    ap.add_argument("--random", action="store_true", help="random sample when used with --limit")
    ap.add_argument("--seed", type=int, default=1, help="seed for --random")
    ap.add_argument("--threads", type=int, default=2, help="parallel downloads (be gentle with the Internet Archive)")
    ap.add_argument("--pause", type=float, default=0.1, help="pause per thread after each file, in seconds")
    a = ap.parse_args()

    metas = sorted(p for p in a.metadata.glob("*.json"))
    if a.random:
        random.Random(a.seed).shuffle(metas)
    if a.limit:
        metas = metas[:a.limit]
    jobs = []
    for p in metas:
        try:
            jobs += jobs_for(json.loads(p.read_text(encoding="utf-8")), p.stem, a.out, a.first_only)
        except (OSError, json.JSONDecodeError):
            continue
    print(f"{len(metas)} items, {len(jobs)} files to check or download")

    done = errors = 0
    with ThreadPoolExecutor(max_workers=a.threads) as pool:
        for fut in as_completed([pool.submit(fetch, job, a.pause) for job in jobs]):
            errors += fut.result().startswith("error")
            done += 1
            if done % 500 == 0 or done == len(jobs):
                print(f"  {done}/{len(jobs)} files")
    print(f"\nDone. Files with errors: {errors}" + ("  (run again to retry)" if errors else ""))
    print(f"Thumbnails: {a.out}/<identifier>/")


if __name__ == "__main__":
    main()
