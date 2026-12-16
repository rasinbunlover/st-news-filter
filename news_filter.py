"""
ST market-news filter.

Reads The Straits Times RSS feeds, keeps only the market-moving headlines,
and posts each one as a single line to a Telegram channel or chat.

Runs every few minutes on GitHub Actions (see .github/workflows/news.yml),
or by hand:  python news_filter.py --dry-run
"""
import argparse
import calendar
from datetime import datetime, timezone, timedelta
import html
import json
import os
import re
import sys
import time
from pathlib import Path

import feedparser
import requests

# ---------------------------------------------------------------- settings
FEEDS = [
    "https://www.straitstimes.com/rss.xml",                 # Latest
    "https://www.straitstimes.com/news/business/rss.xml",   # Business
    "https://www.straitstimes.com/news/singapore/rss.xml",  # Singapore
    "https://www.straitstimes.com/news/asia/rss.xml",       # Asia
]
SEEN_FILE = Path(__file__).with_name("seen.json")
SEEN_LIMIT = 3000            # how many headline links to remember
FEED_FILE = Path(__file__).with_name("feed.json")  # the kept headlines, read by rasinbun.com
FEED_LIMIT = 50              # how many kept headlines feed.json holds
MAX_POSTS_PER_RUN = 15       # safety cap so a backlog never floods the chat
CLAUDE_MODEL = os.environ.get("CLAUDE_MODEL", "claude-haiku-5-5")

# Used when there is no Anthropic API key, and as a backstop if Claude fails.
KEEP_WORDS = r"""
stock|stocks|shares|equit|sti\b|sgx|nasdaq|s&p|dow\b|wall street|market|sell-off|selloff|rally|
fed\b|federal reserve|mas\b|central bank|interest rate|rate cut|rate hike|yield|bond|treasur|
inflation|cpi\b|gdp|recession|jobs report|payroll|unemployment|economy|economic|tariff|trade war|
bitcoin|crypto|ether|gold\b|oil\b|brent|crude|us\$|s\$|billion|trillion|
earnings|profit|revenue|results|guidance|dividend|ipo\b|listing|delist|reit|
acquire|acquisition|merger|takeover|stake|deal|buyback|
dbs\b|ocbc|uob\b|singtel|capitaland|keppel|sembcorp|sats\b|grab\b|sea\b|
nvidia|apple|microsoft|alphabet|google|amazon|meta\b|tesla|openai|anthropic|tsmc|
ringgit|yen\b|yuan|dollar|currency|forex|exports|imports|budget
"""
DROP_WORDS = r"""
st headstart|podcast|video:|watch:|quiz|crossword|sudoku|horoscope|recipe|
forum:|letters?:|opinion|commentary|askST|ask st\b|in pictures|photos:
"""
KEEP_RE = re.compile(r"\b(?:" + KEEP_WORDS.replace("\n", "").strip() + ")", re.I)
DROP_RE = re.compile(r"\b(?:" + DROP_WORDS.replace("\n", "").strip() + ")", re.I)

CLAUDE_PROMPT = """You pick finance and market news for a Singapore-based investor. Be strict: most headlines should be dropped.

KEEP a headline only if it is about money and markets:
- prices moving: stocks, indices, bonds and yields, bitcoin and crypto, currencies, gold, oil and other commodities
- central banks and interest rates, inflation, GDP, jobs, trade figures and other economic data
- companies' business news: earnings, guidance, deals, listings, big share moves, big investments, plants and contracts, layoffs at large firms, regulators acting against a firm
- Singapore-listed companies, S-REITs and Singapore banks
- policy aimed at an industry or at trade: tariffs, export controls, sanctions on firms or commodities, trade or chip deals, taxes on a sector. A leaders' meeting counts only when the headline names a concrete economic outcome like this.

DROP:
- politics and diplomacy: visits, summits, talks, elections, appointments and statements, even when they mention "economic ties" or "cooperation" in general terms
- wars, military news, missile tests and attacks, unless the headline itself is about a market, price or company
- crime, arrests, trials and espionage cases, even when the people work in business or tech
- scams, cyberattacks and data breaches, unless the headline is about a listed company's shares or results
- migration and citizenship, accidents, disasters, weather, health, transport, lifestyle, sport and entertainment
- small or private firms (a start-up closing, a handful of layoffs, a local lawsuit), company profiles and features
- workplace and personal-finance advice, explainers, analysis pieces, opinion, letters, podcasts and videos

When unsure, drop it. A short list of real finance news is better than a long mixed one.

Examples:
KEEP: Bitcoin falls below US$44,000 as rate and growth fears deepen crypto sell-off
KEEP: Xi, Trump agree to cooperate in semiconductor sector: Chinese state media
KEEP: Indonesia central bank surprises with rate hike to defend 'too cheap' rupiah
KEEP: Singapore's three data centre REITs fall amid growing doubts over AI spending
DROP: S'pore, Canada to strengthen economic ties during PM Wong's visit to Ottawa
DROP: North Korea fires short-range ballistic missiles off its west coast, Seoul says
DROP: Meta removes 245,000 suspected scam accounts in global operation, with help from Singapore police
DROP: Data storytelling platform Kontinentalist to cease operations by end-Jan 2027, 17 employees laid off
DROP: How workers can recover unpaid salaries and CPF contributions

Headlines (numbered):
{items}

Reply with the numbers of the headlines to keep. If none qualify, return an empty list."""

# ---------------------------------------------------------------- helpers
def load_seen():
    if SEEN_FILE.exists():
        try:
            return json.loads(SEEN_FILE.read_text())
        except json.JSONDecodeError:
            pass
    return None


def save_seen(seen):
    SEEN_FILE.write_text(json.dumps(seen[-SEEN_LIMIT:], indent=0))


def save_feed(kept):
    """Add the kept headlines to feed.json, newest first, for rasinbun.com to show."""
    try:
        old = json.loads(FEED_FILE.read_text())["items"] if FEED_FILE.exists() else []
    except (json.JSONDecodeError, KeyError, TypeError):
        old = []
    links = {i["link"] for i in kept}
    new = [{"title": i["title"], "link": i["link"], "time": i["ts"], "source": "The Straits Times"} for i in kept]
    items = sorted(new + [o for o in old if o.get("link") not in links], key=lambda i: i.get("time") or 0, reverse=True)
    FEED_FILE.write_text(json.dumps({"updated": int(time.time()), "items": items[:FEED_LIMIT]}, ensure_ascii=False, indent=1) + "\n")


def fetch_items(feed_urls):
    items, seen_links = [], set()
    for url in feed_urls:
        parsed = feedparser.parse(url, agent="st-news-filter/1.0")
        if parsed.bozo and not parsed.entries:
            print(f"warning: could not read {url}: {parsed.get('bozo_exception')}", file=sys.stderr)
            continue
        for e in parsed.entries:
            link = (e.get("link") or "").split("?")[0]
            title = html.unescape((e.get("title") or "").strip())
            if not link or not title or link in seen_links:
                continue
            seen_links.add(link)
            ts = e.get("published_parsed") or e.get("updated_parsed")
            items.append({"link": link, "title": title, "ts": calendar.timegm(ts) if ts else 0})
    items.sort(key=lambda i: i["ts"])  # oldest first, so the chat reads in order
    return items


def keyword_filter(items):
    return [i for i in items if KEEP_RE.search(i["title"]) and not DROP_RE.search(i["title"])]


KEEP_SCHEMA = {
    "type": "object",
    "properties": {"keep": {"type": "array", "items": {"type": "integer"}}},
    "required": ["keep"],
    "additionalProperties": False,
}


def claude_filter(items):
    """Ask Claude which headlines to keep. Returns None on any problem, so the caller falls back to keywords."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not items:
        return None
    import anthropic
    numbered = "\n".join(f"{n}. {i['title']}" for n, i in enumerate(items, 1))
    try:
        client = anthropic.Anthropic(api_key=key)
        msg = client.messages.create(
            model=CLAUDE_MODEL,
            # Haiku 5.5 thinks before it answers, and the thinking counts towards max_tokens.
            # 400 was used up by thinking alone, leaving no answer, so every run kept nothing.
            max_tokens=4000,
            output_config={
                "effort": "low",
                "format": {"type": "json_schema", "schema": KEEP_SCHEMA},
            },
            messages=[{"role": "user", "content": CLAUDE_PROMPT.format(items=numbered)}],
        )
        if msg.stop_reason != "end_turn":
            raise RuntimeError(f"stop_reason={msg.stop_reason}")
        text = next(b.text for b in msg.content if b.type == "text")
        keep = json.loads(text)["keep"]
        kept = [items[n - 1] for n in sorted(set(keep)) if isinstance(n, int) and 1 <= n <= len(items)]
        print(f"claude: kept {len(kept)} of {len(items)} ({msg.usage.output_tokens} output tokens)")
        return kept
    except Exception as exc:  # fall back to keywords rather than miss news
        print(f"warning: Claude filter failed ({exc!r}); using keywords", file=sys.stderr)
        return None


def format_line(item):
    sgt = timezone(timedelta(hours=8))
    when = datetime.fromtimestamp(item["ts"], sgt).strftime("%H:%M") if item["ts"] else ""
    title = html.escape(item["title"])
    return f'{when + "  " if when else ""}<a href="{item["link"]}">{title}</a>'


def post_telegram(line, retry=True):
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat, "text": line, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=20,
    )
    if r.status_code == 429 and retry:  # rate limited: wait and retry once
        time.sleep(r.json().get("parameters", {}).get("retry_after", 5))
        return post_telegram(line, retry=False)
    r.raise_for_status()


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print instead of posting; don't save seen.json")
    ap.add_argument("--feeds", nargs="*", help="override the feed list (URLs or local files)")
    ap.add_argument("--all", type=float, metavar="HOURS",
                    help="with --dry-run: judge every headline from the last HOURS, seen or not (to test the prompt)")
    args = ap.parse_args()

    seen = load_seen()
    items = fetch_items(args.feeds or FEEDS)
    if not items:
        print("no items fetched")
        return

    if seen is None and not args.dry_run:
        # First run: remember what's already there so the chat isn't flooded.
        save_seen([i["link"] for i in items])
        print(f"first run: marked {len(items)} existing headlines as seen; new ones post from the next run")
        return

    seen = seen or []
    seen_set = set(seen)
    if args.all and args.dry_run:
        cutoff = time.time() - args.all * 3600
        new = [i for i in items if i["ts"] >= cutoff]
    else:
        new = [i for i in items if i["link"] not in seen_set]
    if not new:
        print("nothing new")
        return

    keep = claude_filter(new)
    method = "claude"
    if keep is None:
        keep, method = keyword_filter(new), "keywords"
    if not (args.all and args.dry_run):
        keep = keep[-MAX_POSTS_PER_RUN:]
    print(f"{len(new)} new, {len(keep)} kept ({method})")

    for item in keep:
        line = format_line(item)
        if args.dry_run:
            print("POST:", re.sub("<[^>]+>", "", line))
        else:
            post_telegram(line)
            time.sleep(1)

    if args.all and args.dry_run:
        for item in new:
            if item not in keep:
                print("DROP:", item["title"])

    if not args.dry_run:
        save_seen(seen + [i["link"] for i in new])
        if keep:
            save_feed(keep)


if __name__ == "__main__":
    main()
