# econ-alerts

Telegram alerts for notable moves in global markets and macro policy, checked every 30 minutes by GitHub Actions.

**Markets:** US, China, Middle East and Australia. **Policy:** the US Federal Reserve and the Reserve Bank of Australia.

The daily digest (weekdays) and the weekly recap (Saturdays) are separate: Claude scheduled tasks write them and send them to the Claude app.

## What triggers an alert

| Check | Alerts at |
|---|---|
| S&P 500, ASX 200, CSI 300, Saudi Tadawul | ±1.5%, then ±3%, ±5% in a day |
| Nasdaq, Hang Seng | ±2%, then ±3.5%, ±5% |
| Brent and WTI oil | ±4%, then ±7%, ±10% |
| AUD/USD | ±1%, then ±2%, ±3% |
| USD/CNY (yuan) | ±0.7%, then ±1.5%, ±3% |
| US 10-year yield | ±10 bp (0.10%), then ±20, ±30 bp |
| VIX (US fear gauge) | above 25, 30 or 40, or a jump of 20%+ in a day |
| Fed and RBA | rate decisions and statements, and anything mentioning emergency, liquidity or a facility |
| Headlines | crisis topics (bank stress, defaults, emergency rate moves, crashes, capital controls, Hormuz, downgrades, PBOC stimulus, OPEC+, recession) from major outlets only |

Each level alerts once per day; crossing a higher level alerts again. Edit the levels in `config.json`.

## Setup

1. **Create the bot.** In Telegram, message **@BotFather**, send `/newbot` and follow the prompts. Copy the token it gives you.
2. **Say hi to your bot.** Open the bot's chat and send it any message.
3. **Add the token to GitHub.** In this repo go to **Settings → Secrets and variables → Actions → New repository secret**. Name: `TELEGRAM_BOT_TOKEN`, value: the token.
4. **Get your chat ID.** Go to **Actions → Economic alerts → Run workflow**, choose `test` and run it. The bot replies in Telegram with your chat ID. (It's sent there rather than printed, because the logs of a public repo are public.)
5. **Add the chat ID.** Add a second secret, `TELEGRAM_CHAT_ID`, with that number.
6. **Check it works.** Run the workflow with `test` again. You should get "econ-alerts is connected".

From then on it runs on its own. Use `dry-run` to see what would be sent right now without sending it.

## Notes

- Prices come from Yahoo Finance (via `yfinance`), headlines from Google News, and policy news from the Fed's and RBA's own RSS feeds.
- `state.json` records which alerts have been sent; the workflow commits it back after each run.
- GitHub can start scheduled runs 5–20 minutes late at busy times.
- GitHub pauses scheduled workflows in a public repo after 60 days with no commits. The alert history commits normally prevent that. If it happens, GitHub emails you, and one click in the Actions tab turns it back on.
