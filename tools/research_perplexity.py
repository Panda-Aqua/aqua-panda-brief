"""Research a topic with Perplexity's Agent API. PAID when run with --run.

Usage: python tools/research_perplexity.py <issue_dir> --topic "..." [--run]

Writes research.json: {topic, text, sources: [{id, title, url, date, snippet}], usage}.
Without --run it only prints what it would send. It never retries by itself,
because a timed-out request may still have been charged.
"""
import argparse
import re
from pathlib import Path

import requests

from common import ToolError, read_json, require_env, run_cli, write_json

URL = "https://api.perplexity.ai/v1/agent"
MARKER = re.compile(r"\[(?:web:)?(\d+)\]")
INSTRUCTIONS = (
    "You are researching a short newsletter for a general audience. Search the web and "
    "prefer primary and reputable sources. Report the key facts, figures with dates and "
    "units, useful context, and any disagreement or weak evidence. Cite every factual "
    "claim. Say so plainly when something could not be confirmed."
)


def build_request(topic, angle, effort, recency):
    tool = {"type": "web_search"}
    if recency:
        tool["filters"] = {"search_recency_filter": recency}
    prompt = f"Topic: {topic}"
    if angle:
        prompt += f"\nAngle: {angle}"
    return {"effort": effort, "instructions": INSTRUCTIONS, "input": prompt, "tools": [tool]}


def parse_response(data):
    if data.get("error"):
        raise ToolError(f"Perplexity error: {data['error'].get('message', data['error'])}")
    if data.get("status") != "completed":
        raise ToolError(f"Perplexity finished with status {data.get('status')!r}: "
                        f"{data.get('incomplete_details')}")
    texts, sources, conflicts = [], {}, set()
    for item in data.get("output", []):
        if item.get("type") == "message":
            texts += [part["text"] for part in item.get("content", []) if part.get("text")]
        elif item.get("type") == "search_results":
            for r in item.get("results", []):
                source = {k: r.get(k) for k in ("id", "title", "url", "date", "snippet")}
                known = sources.setdefault(r["id"], source)
                if known["url"] != source["url"]:
                    conflicts.add(str(r["id"]))
    text = MARKER.sub(r"[\1]", "\n\n".join(texts))
    if not text.strip():
        raise ToolError("Perplexity returned no text")
    cited = set(MARKER.findall(text))
    if cited & conflicts:
        raise ToolError(f"Source ids {sorted(cited & conflicts)} point to more than one page, "
                        "so citations can't be trusted")
    return {"text": text, "sources": list(sources.values()), "usage": data.get("usage"),
            "unmatched_citations": sorted(cited - {str(i) for i in sources}, key=int)}


def research(issue_dir, topic, angle, effort, recency):
    body = build_request(topic, angle, effort, recency)
    key = require_env("PERPLEXITY_API_KEY")
    try:
        r = requests.post(URL, json=body, headers={"Authorization": f"Bearer {key}"},
                          timeout=(15, 600))
    except requests.RequestException as e:
        raise ToolError(f"Request failed: {e}. It may still have been charged; check your "
                        "Perplexity usage page before running again.") from e
    try:
        data = r.json()
    except ValueError as e:
        raise ToolError(f"Perplexity returned HTTP {r.status_code} without JSON") from e
    # Keep the raw reply first: it was paid for, even if parsing fails.
    write_json(Path(issue_dir) / "research_raw.json", data)
    if r.status_code >= 400 and not (isinstance(data, dict) and data.get("error")):
        raise ToolError(f"Perplexity returned HTTP {r.status_code}: {data}")
    result = {"topic": topic, "angle": angle, "effort": effort, **parse_response(data)}
    write_json(Path(issue_dir) / "research.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("issue_dir")
    p.add_argument("--topic", required=True)
    p.add_argument("--angle", default="")
    p.add_argument("--effort", default="medium", choices=["fast", "low", "medium", "high", "xhigh"])
    p.add_argument("--recency", choices=["day", "week", "month", "year"])
    p.add_argument("--run", action="store_true", help="make the paid call")
    p.add_argument("--force", action="store_true", help="replace existing research.json")
    a = p.parse_args()
    target = Path(a.issue_dir) / "research.json"
    if target.exists() and not a.force:
        existing = read_json(target)
        raise ToolError(f"{target} already exists (topic: {existing.get('topic')}). "
                        "Use --force to pay for new research.")
    if not a.run:
        print("DRY RUN, nothing sent. Request body:")
        print(build_request(a.topic, a.angle, a.effort, a.recency))
        print("Add --run to make the paid call.")
        return
    result = research(a.issue_dir, a.topic, a.angle, a.effort, a.recency)
    print(f"Saved {target}: {len(result['text'].split())} words, {len(result['sources'])} sources")
    cost = ((result["usage"] or {}).get("cost") or {}).get("total_cost")
    print(f"Cost: {'not reported' if cost is None else f'${cost}'}")
    if result["unmatched_citations"]:
        print(f"WARNING: no source returned for citations {result['unmatched_citations']}")


if __name__ == "__main__":
    run_cli(main)
