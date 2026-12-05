import argparse
import csv
import json
from pathlib import Path

HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Review of the first thumbnails</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 0; background: #f4f4f2; color: #222; }
  header { position: sticky; top: 0; background: #fff; border-bottom: 1px solid #ddd;
           padding: 10px 16px; z-index: 10; display: flex; flex-wrap: wrap; gap: 12px; align-items: center; }
  header h1 { font-size: 16px; margin: 0 12px 0 0; }
  .keys span { display: inline-block; margin-right: 8px; font-size: 13px; }
  .keys b { background: #eee; border: 1px solid #ccc; border-radius: 3px; padding: 0 5px; }
  #grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; padding: 16px; }
  .card { background: #fff; border: 3px solid transparent; border-radius: 6px; padding: 6px; cursor: pointer; }
  .card.sel { border-color: #1f6feb; }
  .card.done { opacity: .55; }
  .card.done.sel { opacity: 1; }
  .card img { width: 100%; aspect-ratio: 16/9; object-fit: contain; background: #000; display: block; }
  .meta { font-size: 11px; color: #555; margin-top: 4px; word-break: break-all; }
  .auto { font-size: 11px; color: #a33; }
  .btns { display: flex; flex-wrap: wrap; gap: 3px; margin-top: 5px; }
  .btns button { font-size: 11px; padding: 2px 5px; border: 1px solid #bbb; background: #fafafa;
                 border-radius: 3px; cursor: pointer; }
  .btns button.on { background: #1f6feb; color: #fff; border-color: #1f6feb; }
  .btns.gauge button { border-style: dashed; }
  .btns.gauge button.on { background: #b35900; border-color: #b35900; border-style: solid; }
  .btns.tag button { border-style: dotted; border-radius: 12px; }
  .btns.tag button.on { background: #6b3fa0; color: #fff; border-color: #6b3fa0; border-style: solid; }
  .suggestion { display: flex; align-items: center; gap: 6px; margin-top: 4px; font-size: 11px; color: #555; }
  .suggestion button { font-size: 11px; padding: 1px 6px; border: 1px solid #2a8a2a; color: #2a8a2a;
                       background: #fff; border-radius: 3px; cursor: pointer; }
  .suggestion .ok { color: #2a8a2a; font-weight: 600; }
  .suggestion .diff { color: #8a6d00; }
  #stats { font-size: 13px; }
  table { border-collapse: collapse; font-size: 12px; margin: 0 16px 16px; background: #fff; }
  td, th { border: 1px solid #ddd; padding: 3px 7px; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
</style>
</head>
<body>
<header>
  <h1>Review of the first thumbnails</h1>
  <span id="stats"></span>
  <label>Show:
    <select id="filter">
      <option value="all">all</option>
      <option value="unreviewed">unreviewed</option>
      <option value="reviewed">reviewed</option>
      <option value="differs">differs from the suggestion</option>
      <option value="hasgauge">has a gauge suggestion</option>
      <option value="imported">imported (from an earlier CSV)</option>
      <option value="confirmed">confirmed suggestions</option>
      <option value="manual">set by me on this page</option>
    </select>
  </label>
  <label>Category: <select id="catfilter"><option value="">all</option></select></label>
  <label>Gauge: <select id="gaugefilter"><option value="">all</option><option value="__with">with gauge</option><option value="__without">without gauge</option></select></label>
  <label>Tag: <select id="tagfilter"><option value="">all</option><option value="__with">with tag</option></select></label>
  <label>Automatic flag: <select id="autofilter"><option value="">all</option></select></label>
  <button id="export">Export CSV</button>
  <label>Import CSV <input type="file" id="import" accept=".csv"></label>
  <button id="compare">Compare with the automatic flags</button>
  <button id="bulk">Confirm all visible unreviewed</button>
  <div class="keys" id="keys"></div>
</header>
<div id="comparison"></div>
<div id="grid"></div>
<script>
const DATA = __DATA__, CATS = __CATS__, GAUGES = __GAUGES__, TAGS = __TAGS__;
const GKEYS = ["q", "w", "e", "r", "t", "y", "u", "i", "o"], TKEYS = ["a", "s", "d", "f", "g", "h", "j", "k", "l"];
const COLUMN_ALIASES = { typ: "type", manuell: "label", format: "gauge", taggar: "tags", "källa": "source" };
const VALUE_ALIASES = { "första": "first", tom: "blank", arkivskylt: "slate", svart: "blank", "titel/text": "film",
                        annat: "", oklart: "unclear", "intonad skylt": "faded-in slate",
                        "bekräftad": "confirmed", manuell: "manual", importerad: "imported" };
const alias = v => (v in VALUE_ALIASES ? VALUE_ALIASES[v] : v);
const STORE = "review_first";
const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k) || d); } catch (e) { return JSON.parse(d); } };
let labels = load(STORE, "{}"), gauges = load(STORE + "_gauge", "{}"), source = load(STORE + "_source", "{}"),
    tags = load(STORE + "_tags", "{}");
let selected = 0, shown = [];
const $ = id => document.getElementById(id);
const key = d => d.identifier + "|" + d.type;
function save() {
  try {
    localStorage.setItem(STORE, JSON.stringify(labels)); localStorage.setItem(STORE + "_gauge", JSON.stringify(gauges));
    localStorage.setItem(STORE + "_source", JSON.stringify(source)); localStorage.setItem(STORE + "_tags", JSON.stringify(tags));
  } catch (e) {}
}

$("keys").innerHTML =
  CATS.map((c, i) => `<span><b>${i + 1}</b> ${c}</span>`).join("") + `<span><b>0</b> clear</span>` +
  GAUGES.map((g, i) => `<span><b>${GKEYS[i].toUpperCase()}</b> ${g}</span>`).join("") + `<span><b>⌫</b> clear gauge</span>` +
  TAGS.map((t, i) => `<span><b>${TKEYS[i].toUpperCase()}</b> tag: ${t}</span>`).join("") +
  `<span><b>Enter</b>/<b>B</b>/<b>space</b> confirm suggestion</span><span><b>← →</b> move</span>`;
$("tagfilter").innerHTML += TAGS.map(t => `<option value="${t}">${t}</option>`).join("");
if (!TAGS.length) $("tagfilter").parentElement.hidden = true;
$("catfilter").innerHTML += `<option value="__none">not categorised</option>` + CATS.map(c => `<option value="${c}">${c}</option>`).join("");
$("gaugefilter").innerHTML += GAUGES.map(g => `<option value="${g}">${g}</option>`).join("");
$("autofilter").innerHTML += [...new Set(DATA.map(d => d.auto))].sort().map(a => `<option value="${a}">${a}</option>`).join("");

const AUTO_TEXT = { recurring: "recurring image (same image in many items, probably the slate)", ok: "ok (not black or blank)" };

function differs(d) {
  const k = key(d);
  if (!(k in labels)) return false;
  return (d.autocat && labels[k] !== d.autocat) || (d.autogauge && (gauges[k] || "") !== d.autogauge);
}

function visible() {
  const f = $("filter").value, af = $("autofilter").value, cf = $("catfilter").value,
        gf = $("gaugefilter").value, tf = $("tagfilter").value;
  return DATA.filter(d => {
    const k = key(d), c = labels[k] || "", g = gauges[k] || "", tg = tags[k] || [];
    if (tf && !(tf === "__with" ? tg.length : tg.includes(tf))) return false;
    const okF = f === "all" ? true : f === "differs" ? differs(d) : f === "hasgauge" ? !!d.autogauge
      : ["imported", "confirmed", "manual"].includes(f) ? (k in labels || k in gauges) && (source[k] || "imported") === f
      : (f === "reviewed") === (k in labels);
    return okF && (!af || d.auto === af) && (!cf || (cf === "__none" ? !c : c === cf))
      && (!gf || (gf === "__with" ? !!g : gf === "__without" ? !g : g === gf));
  });
}

function suggestionHtml(d) {
  if (!d.autocat && !d.autogauge) return "";
  const k = key(d);
  const txt = [d.autocat, d.autogauge ? `${d.autogauge}${d.autoconf ? " (" + d.autoconf + ")" : ""}` : ""].filter(Boolean).join(" · ");
  const diff = (k in labels || k in gauges) && differs(d);
  const status = source[k] === "confirmed" ? `<span class="ok">✓ confirmed</span>`
    : diff ? `<span class="diff" title="Your judgement stands; the automatic suggestion differs.">suggestion differs</span>` : "";
  const btn = diff ? `<button data-confirm="1" title="Replace your judgement with the suggestion">use suggestion</button>`
                   : `<button data-confirm="1" title="Enter">✓ correct</button>`;
  return `<div class="suggestion">suggestion: ${txt} ${btn} ${status}</div>`;
}

function confirmOne(d) {
  const k = key(d);
  if (d.autocat) labels[k] = d.autocat;
  if (d.autogauge) gauges[k] = d.autogauge;
  if (d.autocat || d.autogauge) source[k] = "confirmed";
}

function render() {
  shown = visible();
  selected = Math.min(selected, Math.max(shown.length - 1, 0));
  $("grid").innerHTML = shown.map((d, i) => {
    const k = key(d), lab = labels[k], g = gauges[k];
    return `<div class="card ${lab ? "done" : ""} ${i === selected ? "sel" : ""}" data-i="${i}">
      <img loading="lazy" src="${d.image}" alt="">
      <div class="meta">${d.identifier}${d.added ? " · " + d.added : ""}</div>
      <div class="auto">auto: ${AUTO_TEXT[d.auto] || d.auto}</div>
      <div class="btns">${CATS.map(c => `<button data-c="${c}" class="${lab === c ? "on" : ""}">${c}</button>`).join("")}</div>
      <div class="btns gauge">${GAUGES.map(x => `<button data-g="${x}" class="${g === x ? "on" : ""}">${x}</button>`).join("")}</div>
      ${TAGS.length ? `<div class="btns tag">${TAGS.map(t => `<button data-t="${t}" class="${(tags[k] || []).includes(t) ? "on" : ""}">${t}</button>`).join("")}</div>` : ""}
      ${suggestionHtml(d)}
    </div>`;
  }).join("");
  stats();
}

function stats() {
  const keys = new Set(DATA.map(key));
  const n = Object.keys(labels).filter(k => keys.has(k)).length;
  const ng = Object.keys(gauges).filter(k => keys.has(k)).length;
  const per = { imported: 0, confirmed: 0, manual: 0 };
  keys.forEach(k => { if (k in labels || k in gauges) per[source[k] || "imported"]++; });
  $("stats").textContent = `${n} of ${DATA.length} categorised (${per.imported} imported, ${per.confirmed} confirmed, ` +
    `${per.manual} set here) · ${ng} with gauge` + (TAGS.length ? ` · ${Object.keys(tags).filter(k => keys.has(k)).length} tagged` : "");
}

const card = i => document.querySelector(`.card[data-i="${i}"]`);
function refreshSuggestion(i) {
  const el = card(i) && card(i).querySelector(".suggestion");
  if (el && shown[i]) el.outerHTML = suggestionHtml(shown[i]);
}
function setLabel(i, c) {
  const d = shown[i];
  if (!d) return;
  if (c) labels[key(d)] = c; else delete labels[key(d)];
  source[key(d)] = "manual"; save(); refreshSuggestion(i);
  if (card(i)) {
    card(i).classList.toggle("done", !!c);
    card(i).querySelectorAll("button[data-c]").forEach(b => b.classList.toggle("on", b.dataset.c === c));
  }
  stats();
}
function setGauge(i, g) {
  const d = shown[i];
  if (!d) return;
  if (g) gauges[key(d)] = g; else delete gauges[key(d)];
  source[key(d)] = "manual"; save(); refreshSuggestion(i);
  if (card(i)) card(i).querySelectorAll("button[data-g]").forEach(b => b.classList.toggle("on", b.dataset.g === g));
  stats();
}
function toggleTag(i, t) {
  const d = shown[i];
  if (!d) return;
  const k = key(d), tg = new Set(tags[k] || []);
  tg.has(t) ? tg.delete(t) : tg.add(t);
  if (tg.size) tags[k] = [...tg]; else delete tags[k];
  save();
  if (card(i)) card(i).querySelectorAll("button[data-t]").forEach(b => b.classList.toggle("on", tg.has(b.dataset.t)));
  stats();
}
function confirmAt(i, fromKey = false) {
  const d = shown[i];
  if (!d) return;
  if (fromKey && (key(d) in labels || key(d) in gauges) && differs(d)) { select(i + 1); return; }
  if (!d.autocat && !d.autogauge) {
    const old = $("stats").textContent;
    $("stats").textContent = "No suggestion for this image"; setTimeout(() => ($("stats").textContent = old), 1200);
    return;
  }
  confirmOne(d); save();
  const keep = selected; render(); select(Math.min(i + 1, keep + 1, shown.length - 1));
}
function select(i) {
  const cards = document.querySelectorAll(".card");
  if (!cards.length) return;
  selected = Math.max(0, Math.min(i, cards.length - 1));
  cards.forEach(c => c.classList.remove("sel"));
  cards[selected].classList.add("sel");
  cards[selected].scrollIntoView({ block: "nearest" });
}

$("grid").addEventListener("click", e => {
  const c = e.target.closest(".card");
  if (!c) return;
  const i = +c.dataset.i, t = e.target.dataset;
  if (t.confirm) { confirmAt(i); return; }
  if (t.c) setLabel(i, t.c);
  if (t.t) toggleTag(i, t.t);
  if (t.g) setGauge(i, shown[i] && gauges[key(shown[i])] === t.g ? null : t.g);
  select(i);
});

document.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT" && e.target.type !== "file") return;
  if (e.target.tagName === "SELECT" && ["ArrowUp", "ArrowDown"].includes(e.key)) return;
  if (e.target.tagName === "SELECT" || e.target.tagName === "BUTTON") e.target.blur();
  const k = e.key.toLowerCase();
  if (e.key === "ArrowRight") { select(selected + 1); e.preventDefault(); }
  else if (e.key === "ArrowLeft") { select(selected - 1); e.preventDefault(); }
  else if (e.key === "0") setLabel(selected, null);
  else if (e.key === "Enter" || e.key === " " || k === "b") { confirmAt(selected, true); e.preventDefault(); }
  else if (e.key === "Backspace") { setGauge(selected, null); e.preventDefault(); }
  else if (GKEYS.includes(k) && GAUGES[GKEYS.indexOf(k)]) { setGauge(selected, GAUGES[GKEYS.indexOf(k)]); select(selected + 1); }
  else if (TKEYS.includes(k) && TAGS[TKEYS.indexOf(k)]) toggleTag(selected, TAGS[TKEYS.indexOf(k)]);
  else if (/^[1-9]$/.test(e.key) && CATS[+e.key - 1]) { setLabel(selected, CATS[+e.key - 1]); select(selected + 1); }
});

document.querySelectorAll("header select").forEach(s => s.addEventListener("change", () => { s.blur(); render(); }));
$("bulk").onclick = () => {
  const todo = visible().filter(d => !(key(d) in labels) && !(key(d) in gauges) && (d.autocat || d.autogauge));
  if (!todo.length) { alert("No unreviewed images with suggestions in the current selection."); return; }
  if (!confirm(`Confirm the suggestion for ${todo.length} unreviewed images in the current selection?`)) return;
  todo.forEach(confirmOne); save(); render();
};

const csvCell = v => { v = String(v ?? ""); return /[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v; };
$("export").onclick = () => {
  const rows = [["identifier", "type", "added", "auto", "label", "gauge", "tags", "source", "auto_gauge", "image"]];
  DATA.forEach(d => {
    const k = key(d), set = k in labels || k in gauges;
    rows.push([d.identifier, d.type, d.added, d.auto, labels[k] || "", gauges[k] || "", (tags[k] || []).join(";"),
               set ? ((source[k] || "imported") === "imported" ? "manual" : source[k]) : "", d.autogauge || "", d.image]);
  });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([rows.map(r => r.map(csvCell).join(",")).join("\n")], { type: "text/csv" }));
  a.download = "review_" + new Date().toISOString().slice(0, 10) + ".csv";
  a.click();
};

$("import").onchange = e => {
  const file = e.target.files[0];
  if (!file) return;
  file.text().then(text => {
    const lines = text.trim().split(/\r?\n/);
    const head = lines[0].split(",").map(h => COLUMN_ALIASES[h] || h);
    const col = n => head.indexOf(n);
    let n = 0, ng = 0;
    lines.slice(1).forEach(line => {
      const cols = line.match(/("([^"]|"")*"|[^,]*)(,|$)/g).map(c => c.replace(/,$/, "").replace(/^"|"$/g, "").replace(/""/g, '"'));
      const k = cols[col("identifier")] + "|" + alias(cols[col("type")] || "first");
      const c = alias(cols[col("label")] || ""), g = col("gauge") >= 0 ? alias(cols[col("gauge")] || "") : "";
      if (c) { labels[k] = c; n++; }
      if (g) { gauges[k] = g; ng++; }
      if (col("tags") >= 0 && cols[col("tags")]) tags[k] = cols[col("tags")].split(";").filter(Boolean).map(alias);
      if (c || g) source[k] = alias(cols[col("source")] || "") === "confirmed" ? "confirmed" : "imported";
    });
    save(); render();
    alert(`Imported ${n} categories and ${ng} gauges`);
  });
};

$("compare").onclick = () => {
  const done = DATA.filter(d => key(d) in labels);
  const rowsA = [...new Set(done.map(d => d.auto))].sort();
  const colsM = CATS.filter(c => done.some(d => labels[key(d)] === c));
  const count = (a, m) => done.filter(d => d.auto === a && labels[key(d)] === m).length;
  $("comparison").innerHTML = done.length ? `
    <table><tr><th>auto \\ manual</th>${colsM.map(c => `<th>${c}</th>`).join("")}<th>total</th></tr>
    ${rowsA.map(a => `<tr><td>${a}</td>${colsM.map(m => `<td>${count(a, m) || ""}</td>`).join("")}
      <td>${done.filter(d => d.auto === a).length}</td></tr>`).join("")}</table>` : "";
};

render();
</script>
</body>
</html>
"""


def split(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()][:9]


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a static HTML page for manually classifying the first "
                                             "thumbnail of every item. Work is exported as CSV.")
    ap.add_argument("--films", type=Path, default=Path("analysis/films.csv"))
    ap.add_argument("--thumbnails", type=Path, default=Path("thumbnails"))
    ap.add_argument("--gauge-suggestions", type=Path, default=Path("analysis/gauge_suggestions.csv"),
                    help="output of detect_gauge.py (skipped if missing)")
    ap.add_argument("--categories", default="film,blank,slate", help="comma-separated, at most 9 (keys 1-9)")
    ap.add_argument("--gauges", default="Super 8,Regular 8,16 mm,9.5 mm,unclear",
                    help="comma-separated, at most 9 (keys Q W E R T ...)")
    ap.add_argument("--tags", default="faded-in slate", help="free tags, comma-separated, at most 9 (keys A S D ...)")
    ap.add_argument("--out", type=Path, default=Path("review.html"))
    a = ap.parse_args()
    cats, gauge_list, tag_list = split(a.categories), split(a.gauges), split(a.tags)

    def autocat(flag: str) -> str:
        k = ("slate" if "recurring" in flag else
             "blank" if any(x in flag for x in ("black", "blank", "white")) else "film" if flag == "ok" else "")
        return k if k in cats else ""

    with open(a.films, encoding="utf-8") as f:
        films = list(csv.DictReader(f))
    suggestions = {}
    if a.gauge_suggestions.exists():
        with open(a.gauge_suggestions, encoding="utf-8") as f:
            suggestions = {r["identifier"]: r for r in csv.DictReader(f)}
        print(f"Gauge suggestions: {sum(1 for r in suggestions.values() if r.get('gauge'))} from {a.gauge_suggestions}")

    base = a.out.resolve().parent
    data = []
    for r in films:
        if not r.get("first_file"):
            continue
        p = (a.thumbnails / r["identifier"] / r["first_file"]).resolve()
        flag = "recurring" if "recurring" in r.get("first_flag", "") else (r.get("first_flag") or "ok")
        s = suggestions.get(r["identifier"], {})
        d = {"identifier": r["identifier"], "type": "first", "added": r.get("added", ""), "auto": flag,
             "image": p.relative_to(base).as_posix() if p.is_relative_to(base) else p.as_posix(),
             "autocat": autocat(flag), "autogauge": s.get("gauge", ""), "autoconf": s.get("confidence", "")}
        if d["autocat"] == "film" and s.get("centre") == "blank" and "blank" in cats:
            d["autocat"] = "blank"
        if d["autocat"] == "slate" and d["autogauge"] and s.get("centre") == "blank" and "blank" in cats:
            d["autocat"] = "blank"
        data.append(d)

    html = (HTML.replace("__DATA__", json.dumps(data, ensure_ascii=False))
                .replace("__CATS__", json.dumps(cats, ensure_ascii=False))
                .replace("__GAUGES__", json.dumps(gauge_list, ensure_ascii=False))
                .replace("__TAGS__", json.dumps(tag_list, ensure_ascii=False)))
    a.out.write_text(html, encoding="utf-8")
    print(f"{len(data)} images -> {a.out}  (open it in a browser)")
    print("Keys:   " + ", ".join(f"{i + 1}={c}" for i, c in enumerate(cats)) + ", 0=clear, arrows=move")
    print("Gauge:  " + ", ".join(f"{k}={g}" for k, g in zip("QWERTYUIO", gauge_list)) + ", Backspace=clear")
    if tag_list:
        print("Tags:   " + ", ".join(f"{k}={t}" for k, t in zip("ASDFGHJKL", tag_list)) + " (toggle)")


if __name__ == "__main__":
    main()
