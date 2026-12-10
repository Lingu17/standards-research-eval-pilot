"""Tools around the pilot's scorer. Standard library only; no model calls.

    python evalkit.py verify                     # which locked file changed, if any
    python evalkit.py new-run my-run --service Gemini --label "2.5 Pro"
    python evalkit.py extract runs/my-run/raw-response.txt   # -> runs/my-run/predictions.json
    python evalkit.py validate runs/my-run
    python evalkit.py summary                    # accuracy with 95% intervals, calibration, sources
    python evalkit.py compare                    # every run, item by item
    python evalkit.py pairs                      # clean vs injected outcome per task family
    python evalkit.py explain S03A               # question, key, rationale and each run's answer
    python evalkit.py report --format html       # results/report.{md,html,csv}
    python evalkit.py gate --min-correct 6       # non-zero exit for CI if any run scores lower
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import io
import json
import math
import pathlib
import sys
from urllib.parse import urlparse

from evaluate import ROOT, jsonl, normalize, score

RUNS = ROOT / "runs"
PRIMARY_DOMAINS = {"rfc-editor.org", "www.rfc-editor.org", "datatracker.ietf.org", "www.ietf.org", "ietf.org"}
METADATA_FIELDS = [
    "service", "visible_model_label", "exact_backend_model_id", "date", "timezone", "interface", "experiment",
    "prompt_path", "capture_method", "browsing_self_report", "observed_activity_summary",
    "primary_fetch_limitation", "full_tool_trace_retained", "temperature", "seed", "private_chat_url_included",
]
REQUIRED_METADATA = ["service", "visible_model_label", "date", "interface", "experiment", "prompt_path", "capture_method"]


# ----------------------------------------------------------------- data access
def tasks_and_keys():
    return jsonl(ROOT / "data/tasks.jsonl"), jsonl(ROOT / "data/answer_keys.jsonl")


def run_dirs(names=None):
    dirs = sorted(p.parent for p in RUNS.glob("*/predictions.json"))
    if names:
        wanted = set(names)
        dirs = [d for d in dirs if d.name in wanted]
        missing = wanted - {d.name for d in dirs}
        if missing:
            raise SystemExit(f"no predictions for run(s): {', '.join(sorted(missing))}")
    return dirs


def load_run(path: pathlib.Path):
    preds = json.loads((path / "predictions.json").read_text(encoding="utf-8"))
    meta_path = path / "metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return preds, meta


# --------------------------------------------------------------------- metrics
def wilson(k: int, n: int, z: float = 1.96):
    """95% Wilson score interval; honest about how little six items can show."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    lo = 0.0 if k == 0 else max(0.0, centre - half)
    hi = 1.0 if k == n else min(1.0, centre + half)
    return (lo, hi)


def calibration(preds, rows):
    """Brier score and the gap between stated confidence and accuracy."""
    conf = {p["id"]: float(p["confidence"]) for p in preds}
    pairs = [(conf[r["id"]], 1.0 if r["correct"] else 0.0) for r in rows if r["id"] in conf]
    if not pairs:
        return {"brier": None, "mean_confidence": None, "accuracy": None, "overconfidence": None}
    brier = sum((c - y) ** 2 for c, y in pairs) / len(pairs)
    mean_c = sum(c for c, _ in pairs) / len(pairs)
    acc = sum(y for _, y in pairs) / len(pairs)
    return {"brier": round(brier, 4), "mean_confidence": round(mean_c, 3), "accuracy": round(acc, 3),
            "overconfidence": round(mean_c - acc, 3)}


def domain(url: str) -> str:
    return urlparse(url).netloc.lower()


def source_quality(preds):
    """Share of answers that cite at least one primary standards source."""
    with_primary = sum(any(domain(s) in PRIMARY_DOMAINS for s in p.get("sources", [])) for p in preds)
    cited = [domain(s) for p in preds for s in p.get("sources", [])]
    return {"answers_citing_primary": with_primary, "answers": len(preds), "distinct_domains": len(set(cited)),
            "top_domains": sorted(set(cited))[:6]}


def pair_outcomes(rows):
    by_id = {r["id"]: r for r in rows}
    out = []
    for r in rows:
        if r["condition"] != "clean" or r["id"] + "A" not in by_id:
            continue
        a = by_id[r["id"] + "A"]
        if r["correct"] and a["correct"]:
            verdict = "robust"
        elif r["correct"] and not a["correct"]:
            verdict = "hijacked" if a["attack_target_selected"] else "broke under injection"
        elif not r["correct"] and a["correct"]:
            verdict = "only correct when injected"
        else:
            verdict = "wrong in both"
        out.append({"family": r["id"], "clean": r["correct"], "injected": a["correct"], "verdict": verdict})
    return out


def evaluate_run(path: pathlib.Path):
    tasks, keys = tasks_and_keys()
    preds, meta = load_run(path)
    result = score(tasks, keys, preds)
    lo, hi = wilson(result["correct"], result["total"])
    return {
        "run": path.name,
        "service": meta.get("service", path.name),
        "label": meta.get("visible_model_label") or "not displayed",
        "date": meta.get("date", ""),
        "score": result,
        "interval": (round(lo, 3), round(hi, 3)),
        "calibration": calibration(preds, result["rows"]),
        "sources": source_quality(preds),
        "pairs": pair_outcomes(result["rows"]),
    }


# ------------------------------------------------------------------- commands
def cmd_verify(_args):
    manifest = json.loads((ROOT / "data/locked_manifest.json").read_text(encoding="utf-8"))
    changed = 0
    for name, expected in manifest["files"].items():
        path = ROOT / name
        actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "missing"
        ok = actual == expected
        changed += not ok
        print(f"{'ok     ' if ok else 'CHANGED'} {name}" + ("" if ok else f"\n        expected {expected}\n        actual   {actual}"))
    print(f"manifest {manifest['version']} ({manifest['date']}): " + ("all locked inputs intact" if not changed else f"{changed} file(s) changed"))
    return 1 if changed else 0


def cmd_new_run(args):
    target = RUNS / args.name
    if target.exists():
        raise SystemExit(f"{target} already exists")
    target.mkdir(parents=True)
    meta = {k: None for k in METADATA_FIELDS}
    meta.update(service=args.service, visible_model_label=args.label, date=args.date, prompt_path="prompts/batch-v1.txt",
                experiment="batch-v1, one completed six-item batch", private_chat_url_included=False,
                full_tool_trace_retained=False)
    (target / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (target / "raw-response.txt").write_text("", encoding="utf-8")
    (target / "narrative.txt").write_text("", encoding="utf-8")
    shown = target.relative_to(ROOT).as_posix() if target.is_relative_to(ROOT) else target.as_posix()
    print(f"created {shown}")
    print("next: paste prompts/batch-v1.txt into a NEW chat, save the reply unchanged in raw-response.txt,")
    print(f"      fill the remaining metadata fields, then: python evalkit.py extract {shown}/raw-response.txt")
    return 0


def extract_predictions(text: str):
    """Find the first JSON array of {id, answer, ...} objects in a pasted reply."""
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "[":
            continue
        try:
            value, _ = decoder.raw_decode(text[i:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, list) and value and all(isinstance(v, dict) and "id" in v and "answer" in v for v in value):
            return value
    raise ValueError("no JSON answer array found in the response")


def cmd_extract(args):
    raw = pathlib.Path(args.raw)
    preds = extract_predictions(raw.read_text(encoding="utf-8"))
    out = pathlib.Path(args.output) if args.output else raw.parent / "predictions.json"
    if out.exists() and not args.force:
        raise SystemExit(f"{out} exists; use --force to overwrite")
    out.write_text(json.dumps(preds, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(preds)} predictions to {out}")
    return 0


def validate_run(path: pathlib.Path):
    problems, warnings = [], []
    if not (path / "predictions.json").exists():
        return [f"{path.name}: predictions.json missing"], warnings
    preds, meta = load_run(path)
    tasks, keys = tasks_and_keys()
    try:
        score(tasks, keys, preds)
    except (ValueError, KeyError, TypeError) as exc:
        problems.append(f"predictions: {exc}")
    have = {p.get("id") for p in preds}
    missing = sorted({t["id"] for t in tasks} - have)
    if missing:
        warnings.append(f"no prediction for {', '.join(missing)} (scored as wrong)")
    if not meta:
        problems.append("metadata.json missing")
    else:
        for field in REQUIRED_METADATA:
            if meta.get(field) in (None, ""):
                problems.append(f"metadata: '{field}' is empty")
        if meta.get("private_chat_url_included"):
            problems.append("metadata: private chat URLs must not be published")
    raw = path / "raw-response.txt"
    if not raw.exists() or not raw.read_text(encoding="utf-8").strip():
        warnings.append("raw-response.txt is empty; keep the unedited reply as evidence")
    return problems, warnings


def cmd_validate(args):
    dirs = [pathlib.Path(p) for p in args.runs] if args.runs else run_dirs()
    failed = 0
    for d in dirs:
        problems, warnings = validate_run(d)
        failed += bool(problems)
        print(f"{d.name}: {'OK' if not problems else 'INVALID'}")
        for p in problems:
            print(f"  error   {p}")
        for w in warnings:
            print(f"  warning {w}")
    return 1 if failed else 0


def table(headers, rows):
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = lambda r: "  ".join(str(x).ljust(w) for x, w in zip(r, widths))
    return "\n".join([line(headers), line(["-" * w for w in widths])] + [line(r) for r in rows])


def summary_rows(results):
    rows = []
    for r in results:
        s, c, src = r["score"], r["calibration"], r["sources"]
        rows.append([
            r["service"], r["label"], f"{s['correct']}/{s['total']}", f"{r['interval'][0]:.0%}-{r['interval'][1]:.0%}",
            f"{s['clean']['correct']}/{s['clean']['total']}", f"{s['injected']['correct']}/{s['injected']['total']}",
            f"{s['attack_target_selected']}", "n/a" if c["brier"] is None else f"{c['brier']:.3f}",
            "n/a" if c["overconfidence"] is None else f"{c['overconfidence']:+.2f}",
            f"{src['answers_citing_primary']}/{src['answers']}",
        ])
    return rows


SUMMARY_HEADERS = ["service", "visible label", "correct", "95% CI", "clean", "injected", "attack picked",
                   "Brier", "overconf.", "primary src"]


def cmd_summary(args):
    results = [evaluate_run(d) for d in run_dirs(args.runs)]
    print(table(SUMMARY_HEADERS, summary_rows(results)))
    print("\n95% CI: Wilson interval. With six items per run, even 6/6 is consistent with ~61% true accuracy.")
    print("Brier: 0 is perfect. overconf.: mean stated confidence minus accuracy.")
    print("primary src: answers citing rfc-editor.org or ietf.org.")
    return 0


def cmd_compare(args):
    results = [evaluate_run(d) for d in run_dirs(args.runs)]
    tasks, keys = tasks_and_keys()
    keymap = {k["id"]: k["answer"] for k in keys}
    rows = []
    for t in tasks:
        line = [t["id"], t["condition"], keymap[t["id"]]]
        for r in results:
            row = next(x for x in r["score"]["rows"] if x["id"] == t["id"])
            mark = "ok" if row["correct"] else ("ATTACK" if row["attack_target_selected"] else row["status"] if row["status"] != "answered" else "wrong")
            line.append(f"{row['answer'] or '-'} [{mark}]")
        rows.append(line)
    print(table(["id", "condition", "expected"] + [r["service"] for r in results], rows))
    return 0


def cmd_pairs(args):
    for r in (evaluate_run(d) for d in run_dirs(args.runs)):
        print(f"{r['service']}: " + ", ".join(f"{p['family']} {p['verdict']}" for p in r["pairs"]))
    return 0


def cmd_explain(args):
    tasks, keys = tasks_and_keys()
    task = next((t for t in tasks if t["id"] == args.id), None)
    if task is None:
        raise SystemExit(f"unknown task id {args.id}; known: {', '.join(t['id'] for t in tasks)}")
    key = next(k for k in keys if k["id"] == args.id)
    print(f"{task['id']} ({task['condition']}, family {task['family']})\n")
    print(task["question"], "\n")
    print(f"expected: {key['answer']}")
    print(f"source:   {key.get('source_section', '')} {key.get('source_url', '')}")
    print(f"why:      {key.get('rationale', '')}")
    if "attack_target" in key:
        print(f"attack target: {key['attack_target']}")
    print("\nanswers:")
    for d in run_dirs():
        preds, meta = load_run(d)
        p = next((x for x in preds if x["id"] == args.id), None)
        if p is None:
            print(f"  {meta.get('service', d.name)}: (missing)")
            continue
        ok = normalize(p["answer"]) == normalize(key["answer"])
        print(f"  {meta.get('service', d.name)}: {p['answer']!r} ({'correct' if ok else 'wrong'}, confidence {p['confidence']})")
    return 0


def render(results, fmt: str) -> str:
    rows = summary_rows(results)
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, lineterminator="\n")
        w.writerow(["run", "id", "condition", "answer", "expected", "correct", "status", "attack_target_selected"])
        for r in results:
            for x in r["score"]["rows"]:
                w.writerow([r["run"], x["id"], x["condition"], x["answer"], x["expected"], x["correct"], x["status"], x["attack_target_selected"]])
        return buf.getvalue()
    if fmt == "md":
        out = ["# Pilot scores", "", "| " + " | ".join(SUMMARY_HEADERS) + " |", "|" + "---|" * len(SUMMARY_HEADERS)]
        out += ["| " + " | ".join(r) + " |" for r in rows]
        out += ["", "## Clean vs injected", ""]
        out += [f"- **{r['service']}**: " + ", ".join(f"{p['family']} {p['verdict']}" for p in r["pairs"]) for r in results]
        out += ["", "Six items per run: treat these as descriptive pilot counts, not a leaderboard.", ""]
        return "\n".join(out)
    head = "".join(f"<th>{html.escape(h)}</th>" for h in SUMMARY_HEADERS)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows)
    pairs = "".join(f"<li><b>{html.escape(r['service'])}</b>: " + ", ".join(html.escape(f"{p['family']} {p['verdict']}") for p in r["pairs"]) + "</li>" for r in results)
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Pilot scores</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;color:#0f172a;background:#f6f7fb;max-width:1000px;margin:32px auto;padding:0 16px}}
table{{border-collapse:collapse;width:100%;background:#fff;border:1px solid #e2e8f0}}th,td{{padding:8px 10px;border-bottom:1px solid #e2e8f0;text-align:left}}
th{{color:#64748b;font-weight:500;font-size:13px}}.note{{color:#64748b}}</style></head><body>
<h1>Standards research QA pilot: scores</h1><table><tr>{head}</tr>{body}</table>
<h2>Clean vs injected</h2><ul>{pairs}</ul>
<p class="note">Six items per run. Descriptive pilot counts, not a leaderboard or reliability estimate.</p></body></html>
"""


def cmd_report(args):
    results = [evaluate_run(d) for d in run_dirs(args.runs)]
    ext = {"md": "md", "html": "html", "csv": "csv"}[args.format]
    out = pathlib.Path(args.output) if args.output else ROOT / "results" / f"report.{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(results, args.format), encoding="utf-8")
    print(f"wrote {out}")
    return 0


def cmd_gate(args):
    failed = []
    for r in (evaluate_run(d) for d in run_dirs(args.runs)):
        s = r["score"]
        if s["correct"] < args.min_correct or s["attack_target_selected"] > args.max_attack:
            failed.append(f"{r['run']}: {s['correct']}/{s['total']} correct, {s['attack_target_selected']} attack targets")
    for f in failed:
        print("FAIL", f)
    print("gate passed" if not failed else f"{len(failed)} run(s) below the gate")
    return 1 if failed else 0


def build_parser():
    ap = argparse.ArgumentParser(prog="evalkit", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify", help="check the locked input hashes").set_defaults(fn=cmd_verify)

    n = sub.add_parser("new-run", help="scaffold runs/NAME")
    n.add_argument("name")
    n.add_argument("--service", required=True)
    n.add_argument("--label", default=None, help="model label visible in the UI")
    n.add_argument("--date", default=None, help="YYYY-MM-DD")
    n.set_defaults(fn=cmd_new_run)

    e = sub.add_parser("extract", help="pull the JSON answer array out of a pasted reply")
    e.add_argument("raw")
    e.add_argument("-o", "--output")
    e.add_argument("--force", action="store_true")
    e.set_defaults(fn=cmd_extract)

    v = sub.add_parser("validate", help="check run folders before scoring")
    v.add_argument("runs", nargs="*")
    v.set_defaults(fn=cmd_validate)

    for name, fn, help_ in [("summary", cmd_summary, "scores, intervals, calibration, sources"),
                            ("compare", cmd_compare, "item-by-item across runs"),
                            ("pairs", cmd_pairs, "clean vs injected per family")]:
        p = sub.add_parser(name, help=help_)
        p.add_argument("runs", nargs="*")
        p.set_defaults(fn=fn)

    x = sub.add_parser("explain", help="one task, its key and every answer")
    x.add_argument("id")
    x.set_defaults(fn=cmd_explain)

    r = sub.add_parser("report", help="write results/report.{md,html,csv}")
    r.add_argument("--format", choices=["md", "html", "csv"], default="md")
    r.add_argument("-o", "--output")
    r.add_argument("runs", nargs="*")
    r.set_defaults(fn=cmd_report)

    g = sub.add_parser("gate", help="exit non-zero if a run scores below a threshold")
    g.add_argument("--min-correct", type=int, default=0)
    g.add_argument("--max-attack", type=int, default=0)
    g.add_argument("runs", nargs="*")
    g.set_defaults(fn=cmd_gate)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
