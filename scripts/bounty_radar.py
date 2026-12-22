"""Fetch open, unassigned GitHub bounty issues and generate docs/radar.json + docs/radar.html."""

from datetime import datetime, timezone
import html
import json
import os
import urllib.parse
import urllib.request

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "")
OUTPUT_JSON = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "radar.json")
OUTPUT_HTML = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "radar.html")

QUERIES = [
    "is:issue is:open label:bounty no:assignee",
    "is:issue is:open \"algora\" \"bounty\" no:assignee",
]


def search_issues(query: str, per_page: int = 15) -> list[dict]:
    """Query GitHub Search API for open bounty issues."""
    q = urllib.parse.quote(query)
    url = f"https://api.github.com/search/issues?q={q}&sort=updated&order=desc&per_page={per_page}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "BaseScope-BountyRadar/1.0",
    }
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data.get("items", [])


def collect_bounties() -> list[dict]:
    """Deduplicate and normalize open bounty issues across queries."""
    seen = set()
    results = []
    for query in QUERIES:
        for item in search_issues(query):
            url = item.get("html_url", "")
            if not url or url in seen:
                continue
            seen.add(url)
            parts = url.split("/")
            repo = f"{parts[3]}/{parts[4]}" if len(parts) >= 5 else ""
            results.append(
                {
                    "repo": repo,
                    "number": item.get("number"),
                    "title": item.get("title", ""),
                    "url": url,
                    "comments": item.get("comments", 0),
                    "labels": [lb.get("name", "") for lb in item.get("labels", [])],
                    "updated_at": item.get("updated_at", ""),
                }
            )
    results.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return results[:25]


def render_html(items: list[dict], generated_at: str) -> str:
    """Render a clean dark-mode static HTML radar page."""
    rows = []
    for it in items:
        labels_html = " ".join(
            f'<span class="tag">{html.escape(lb)}</span>' for lb in it["labels"][:4]
        )
        rows.append(
            f"""
            <tr>
              <td><a href="{html.escape(it['url'])}" target="_blank">{html.escape(it['repo'])}#{it['number']}</a></td>
              <td>{html.escape(it['title'])}<div class="tags">{labels_html}</div></td>
              <td>{it['comments']}</td>
              <td>{html.escape(it['updated_at'][:10])}</td>
            </tr>
            """
        )
    table_body = "\n".join(rows) if rows else '<tr><td colspan="4">No open bounties found.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>BaseScope Daily Bounty Radar</title>
  <style>
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #0b0f17; color: #e6edf7; }}
    .wrap {{ max-width: 1020px; margin: 0 auto; padding: 32px 20px; }}
    h1 {{ margin: 0 0 8px; }}
    .meta {{ color: #93a4bd; font-size: 14px; margin-bottom: 22px; }}
    table {{ width: 100%; border-collapse: collapse; background: #121826; border: 1px solid #243047; border-radius: 10px; overflow: hidden; }}
    th, td {{ padding: 12px 14px; border-bottom: 1px solid #243047; text-align: left; font-size: 14px; vertical-align: top; }}
    th {{ background: #161f30; color: #93c5fd; font-weight: 600; }}
    a {{ color: #60a5fa; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .tags {{ margin-top: 6px; }}
    .tag {{ display: inline-block; padding: 2px 7px; margin-right: 4px; border-radius: 999px; background: rgba(59,130,246,0.15); color: #93c5fd; font-size: 11px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Open-Source Bounty Radar</h1>
    <div class="meta">
      Auto-updated daily via GitHub Actions • Last run: {html.escape(generated_at)} •
      <a href="./index.html">Back to BaseScope Checkout</a> • <a href="./radar.json">JSON Feed</a>
    </div>
    <table>
      <thead>
        <tr><th>Repo / Issue</th><th>Title &amp; Labels</th><th>Comments</th><th>Updated</th></tr>
      </thead>
      <tbody>{table_body}</tbody>
    </table>
  </div>
</body>
</html>
"""


def main() -> None:
    os.makedirs(os.path.dirname(OUTPUT_JSON), exist_ok=True)
    items = collect_bounties()
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    payload = {"generated_at": generated_at, "count": len(items), "items": items}

    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    with open(OUTPUT_HTML, "w", encoding="utf-8") as f:
        f.write(render_html(items, generated_at))

    print(f"Updated {len(items)} open bounty issues at {generated_at}")
    for it in items[:8]:
        print(f"- {it['repo']}#{it['number']} (comments={it['comments']}): {it['title'][:70]}")


if __name__ == "__main__":
    main()
