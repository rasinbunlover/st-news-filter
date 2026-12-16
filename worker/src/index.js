// Asks GitHub to run the "ST market news" workflow. Runs on the cron in wrangler.jsonc.
// GitHub answers 204 (or 200 with run details) when the run is queued.

export default {
  async scheduled(controller, env, ctx) {
    if (!env.GITHUB_TOKEN) {
      console.warn("GITHUB_TOKEN is not set; skipping");
      return;
    }
    const url = `https://api.github.com/repos/${env.REPO}/actions/workflows/${env.WORKFLOW}/dispatches`;
    const res = await fetch(url, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "st-news-cron (rasinbun.com)",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: env.REF }),
    });
    if (!res.ok) {
      const body = (await res.text()).slice(0, 300);
      // Throwing marks this invocation as failed in the dashboard's Cron Events.
      throw new Error(`workflow dispatch failed: ${res.status} ${body}`);
    }
    console.log(`dispatched ${env.WORKFLOW} on ${env.REF}: ${res.status}`);
  },
};
