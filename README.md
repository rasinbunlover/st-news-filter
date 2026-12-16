# ST market news filter

Reads The Straits Times feeds every 10 minutes, keeps only market-moving headlines, and posts each one as a single line to Telegram:

```
16:15  Bitcoin falls below US$44,000 as rate and growth fears deepen crypto sell-off
15:30  Nvidia offers Amazon up to a year to pay for AI chips, FT reports
12:30  Economists lift Singapore's 2027 GDP forecast to 3.8% as AI-driven growth holds: MAS survey
```

Each line links to the ST article. Lifestyle, crime, opinion, podcasts and videos are dropped.

**How it filters:** Claude (Haiku) reads each new batch of headlines and keeps the market-moving ones. Without an Anthropic API key, or if the API call fails, it falls back to a keyword list.

## Setup (about 15 minutes)

### 1. Make a Telegram bot
1. In Telegram, message **@BotFather**, send `/newbot` and follow the prompts.
2. Copy the **bot token** it gives you (looks like `123456:ABC-...`).

### 2. Pick where it posts
- **Just you:** send your bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the number after `"chat":{"id":`.
- **A channel:** create a private channel, add the bot as an admin, post one message in it, then use the same `getUpdates` link. The channel id starts with `-100`.

Keep the channel **private**. The headlines are ST's text, which is fine for your own reading but not for republishing in a public channel.

### 3. Put the code on GitHub
1. Create a new repository and upload these files, keeping the `.github/workflows/news.yml` path.
2. **Public or private?** GitHub Actions is free and unlimited on public repos; there is nothing secret in the code. On a private repo the free tier is 2,000 minutes a month, so change the schedule in `news.yml` from `*/10` to `*/30`.

### 4. Add the secrets
Repo **Settings → Secrets and variables → Actions → New repository secret**:

| Name | Value |
|---|---|
| `TELEGRAM_BOT_TOKEN` | the token from step 1 |
| `TELEGRAM_CHAT_ID` | the id from step 2 |
| `ANTHROPIC_API_KEY` | your key from console.anthropic.com (optional, but filtering is much better with it) |

### 5. Start it
**Actions** tab → enable workflows → **ST market news** → **Run workflow**.

The first run only remembers the headlines already on ST, so your chat isn't flooded. New headlines start arriving from the next run.

## The website feed
Every headline the bot keeps is also saved to `feed.json` (the latest 50, newest first), which rasinbun.com reads from this public repo:
`https://raw.githubusercontent.com/rasinbunlover/st-news-filter/main/feed.json`

## Adjusting it
All the settings are at the top of `news_filter.py`:
- `FEEDS`: add or remove feeds (any RSS feed works, e.g. CNA or Business Times).
- `CLAUDE_PROMPT`: what counts as important. Edit the KEEP and DROP lists in plain English.
- `KEEP_WORDS` / `DROP_WORDS`: the keyword fallback.
- `MAX_POSTS_PER_RUN`: safety cap per run (default 15).

Test changes locally without posting:
```
pip install -r requirements.txt
python news_filter.py --dry-run
```

## Cost
- GitHub Actions: free (public repo).
- Claude Haiku: roughly 150 headline batches a day, a few hundred tokens each; expect cents a month.
- Telegram: free.

## Notes
- GitHub's scheduler can run a few minutes late at busy times, so treat it as "within about 15 minutes", not instant.
- If ST changes a feed address, that feed is skipped with a warning in the Actions log; the others keep working.
