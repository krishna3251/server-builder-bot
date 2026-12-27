# Layout review dashboard

Optional preview for authorized administrators. No Discord mutations. The
dashboard reads the latest saved structural snapshot. Use `/server_history
action:save` first. Select a catalog layout, edit its categories and channels,
then validate and download the file. Compare it through `/server_diff` and use
the existing private Discord approval flow. The simulator shows permission
bits for @everyone plus one selected role. It excludes member overrides,
timeouts and other roles. Use the Discord access command for a real member.

Use a separate Python environment with `dashboard/requirements.txt`.
From `dashboard/`, install dependencies with Node 22 and `npm install`,
then run `npm run build`. Set the three environment variables
`DASHBOARD_CLIENT_ID`, `DASHBOARD_CLIENT_SECRET` and `DASHBOARD_REDIRECT`
on the server. Register the same HTTPS callback ending in `/callback`.
Keep the bot token and all credentials out of the browser bundle.
Set `BOT_DATA_DIR` to a read-only mount of the bot's runtime directory.
From the repository root the local entry point is
`uvicorn dashboard.app:create_app --factory --host 127.0.0.1 --no-access-log`.

Use a single worker behind an HTTPS proxy. Disable query logging for the
callback and apply request limits. Sessions are short-lived in memory.
Authorization is checked against Discord on each server request. The app
fails closed on provider errors. Progress polls every 15 seconds and counts
structural receipts, not every operation. SQL installations use the private
Discord history command for progress. Never expose runtime files as static
assets. OAuth and actual server access still require an approved live trial.

Run `python -m unittest dashboard.test_app` with the optional requirements.
After building, run `npx playwright install chromium` and `node smoke.mjs`
from this directory. The browser test intercepts every request and uses
synthetic data. No live sign-in or running bot is required.
