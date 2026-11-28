"""Submit individual chapters to EdgeOne Zhuque and compare paired results."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
import json
import os
from pathlib import Path
from statistics import median


HOST = "ai-gateway.edgeone.link"
ENDPOINT = "/v1/providers/zhuque-text/classify"
LABELS = ("0", "1", "2")


def ratios(result):
    if not isinstance(result, dict) or result.get("status") != "success":
        raise ValueError("Expected a successful Zhuque response.")
    values = result.get("labels_ratio")
    if not isinstance(values, dict):
        raise ValueError("Missing labels_ratio object.")
    ordered = tuple(values.get(key) for key in LABELS)
    if any(type(value) not in (int, float) or not 0 <= value <= 1 for value in ordered):
        raise ValueError("labels_ratio must contain three numbers between 0 and 1.")
    return ordered


def request_scores(text, key, is_merge):
    payload = json.dumps({"text": text, "is_merge": is_merge}, ensure_ascii=False)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    with closing(HTTPSConnection(HOST, timeout=60)) as connection:
        connection.request("POST", ENDPOINT, body=payload.encode("utf-8"), headers=headers)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"Zhuque returned HTTP {response.status}.")
        return json.loads(response.read())


def submit(source, output, paragraphs):
    if output.suffix.lower() != ".json" or not output.parent.is_dir() or output.exists():
        raise ValueError("Output must be a new .json file in an existing directory.")
    text = source.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise ValueError("Chapter is empty.")
    key = os.environ.get("MAKERS_MODELS_KEY", "").strip()
    if not key:
        raise ValueError("Set MAKERS_MODELS_KEY to your EdgeOne Makers API key.")
    result = request_scores(text, key, is_merge=not paragraphs)
    scores = ratios(result)
    result["local_eval"] = {
        "characters": len(text),
        "text_sha256": sha256(text.encode("utf-8")).hexdigest(),
        "is_merge": not paragraphs,
        "checked_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    with open(output, "x", encoding="utf-8", opener=private_output) as handle:
        json.dump(result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"Human / AI / Suspected: {format_scores(scores)}")
    print(f"Saved {output}")
    if paragraphs:
        for segment in result.get("segment_labels", []):
            if segment.get("label") in (1, 2):
                order, label = segment.get("order", "?"), segment["label"]
                snippet = " ".join(str(segment.get("text", "")).split())[:70]
                print(f"  #{order} {'AI' if label == 1 else 'Suspected'}: {snippet}")


def private_output(path, flags):
    return os.open(path, flags, 0o600)


def read_score(path):
    try:
        result = json.loads(path.read_text(encoding="utf-8-sig"))
        scores = ratios(result)
        meta = result.get("local_eval", {})
        if not isinstance(meta, dict):
            raise ValueError("Invalid local_eval metadata.")
        if meta.get("is_merge") is False:
            raise ValueError("Paragraph results are for diagnosis, not chapter comparison.")
        return scores, meta.get("characters", "-")
    except (ValueError, OSError) as exc:
        raise ValueError(f"{path}: {exc}") from exc


def paired_files(baseline, candidate):
    if baseline.is_file() and candidate.is_file():
        return [(baseline, candidate)]
    if not (baseline.is_dir() and candidate.is_dir()):
        raise ValueError("Provide two JSON files or two directories of JSON files.")
    before_names, after_names = (
        {path.name for path in folder.glob("*.json") if path.is_file()}
        for folder in (baseline, candidate)
    )
    if not before_names or before_names != after_names:
        raise ValueError(
            f"Need matching chapter names. Baseline only: {sorted(before_names - after_names)}; "
            f"candidate only: {sorted(after_names - before_names)}."
        )
    return [(baseline / name, candidate / name) for name in sorted(before_names)]


def format_scores(scores):
    return " / ".join(f"{value:.2%}" for value in scores)


def compare(baseline, candidate):
    rows = []
    for before, after in paired_files(baseline, candidate):
        old, old_len = read_score(before)
        new, new_len = read_score(after)
        ai = round(100 * (new[1] - old[1]), 6)
        combined = round(100 * (sum(new[1:]) - sum(old[1:])), 6)
        rows.append((before.stem, old, new, old_len, new_len, ai, combined))
    print("Ratios (Human / AI / Suspected); delta = candidate - baseline, in percentage points.")
    for name, old, new, old_len, new_len, ai, combined in rows:
        print(f"{name}: {format_scores(old)} -> {format_scores(new)} | chars {old_len} -> {new_len}")
        print(f"  AI {ai:+.2f} pp; AI + Suspected {combined:+.2f} pp")
    print(f"Median change: AI {median(row[-2] for row in rows):+.2f} pp; "
          f"AI + Suspected {median(row[-1] for row in rows):+.2f} pp")
    print(f"Chapters down on both measures: {sum(row[-2] < 0 and row[-1] < 0 for row in rows)}/{len(rows)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="action", required=True)
    send = subparsers.add_parser("submit", help="Send one UTF-8 chapter to Tencent; save its full response locally.")
    send.add_argument("source", type=Path)
    send.add_argument("output", type=Path)
    send.add_argument("--paragraphs", action="store_true", help="Request independent paragraph scores.")
    diff = subparsers.add_parser("compare", help="Compare saved JSON responses offline.")
    diff.add_argument("baseline", type=Path)
    diff.add_argument("candidate", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "submit":
            submit(args.source, args.output, args.paragraphs)
        else:
            compare(args.baseline, args.candidate)
    except (ValueError, OSError, HTTPException) as exc:
        parser.exit(1, f"Error: {exc}\n")


if __name__ == "__main__":
    main()
