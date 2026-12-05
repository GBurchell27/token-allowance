# AI Quota Meter

Double-click **Launch AI Quota Meter.cmd** to open the widget. It runs in a small window that stays above other apps by default. Clear **Always on top** to use it as an ordinary window. **Refresh** checks Codex immediately.

| Quota | What the widget shows |
| --- | --- |
| Codex 5-hour and weekly | Usage percentages and reset timestamps from the signed-in Codex App Server, refreshed every five minutes. When the live check is unavailable, the widget checks local Codex activity every 30 seconds. When a timestamp passes, the widget waits for the next reported window. |
| Grok Bot weekly | Countdown to Tuesday. If it shares your Grok Build allowance, enable the shared weekly plan setting to use the live reading when available. |
| Grok Build (formerly Cursor) | Live monthly usage and reset time when the signed-in Grok CLI reports a monthly allowance. Otherwise, the legacy schedule uses the 22nd. If both products share a weekly plan, the widget can show that live pool for both. |
| Claude (optional) | 5-hour and weekly usage and reset times reported by Claude Code for Pro, Max, and Ultra subscriptions. |

Use **Settings** to enter the Grok Bot and Grok Build fallback reset times in your Windows local time. If you leave them blank, the widget shows the reset dates and marks the times as unset. You can check the actual times in Grok Bot's **Settings → Usage & billing** and your Grok dashboard. [Grok Bot usage settings](https://docs.grok.com/grok-bot/settings-and-notifications#usage-and-billing) · [Grok dashboard](https://grok.com/dashboard)

Live Grok readings require a signed-in Grok terminal client that supports `grok agent stdio` and its billing extension. The widget checks every five minutes using the CLI's existing sign-in. If the CLI can't read the allowance, the widget shows the saved schedule. Enable **Grok Bot and Grok Build share a weekly plan** only if both products use the same account and allowance. A separate legacy Grok Bot allowance still uses the Tuesday schedule. [Grok CLI setup](https://docs.grok.com/build/overview) · [Legacy plan usage](https://docs.grok.com/build/agents-window/account/pricing/legacy-cursor-plans) · [Grok Build billing source](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-shell/src/extensions/billing.rs)

The widget uses Python 3.10 or later with Tkinter. It needs no additional Python packages. Codex uses the existing desktop or CLI sign-in and the documented [App Server rate-limits method](https://developers.openai.com/codex/app-server#6-rate-limits-chatgpt). The local fallback reads quota events from the installed Codex session history. Reset times entered in Settings are saved in `reset-times.json` next to the widget.

## Connect Claude Code

1. Sign in to Claude Code with a Claude Pro, Max, or Ultra subscription. Make sure `python --version` works from your terminal.
2. Add this `statusLine` entry to `%USERPROFILE%\.claude\settings.json`, or to the settings file under `CLAUDE_CONFIG_DIR` if you use one. Replace the example path with the full path to your copy of `claude_limits.py` and keep the forward slashes. If the file already has other settings, add the entry inside the existing JSON object.

   ```json
   {
     "statusLine": {
       "type": "command",
       "command": "python -B 'C:/path/to/token-allowance/claude_limits.py'"
     }
   }
   ```

   If you already have a status line, keep its settings and prepend `python -B 'C:/path/to/token-allowance/claude_limits.py' --passthrough |` to its command. This lets your existing script keep receiving the same Claude Code input.

3. Open or resume a Claude Code session. The Claude card appears after Claude Code reports its first rate-limit snapshot. The widget shows the latest local reading, labels when it was updated, and keeps counting down while Claude Code is closed.

The bridge saves only quota percentages, reset timestamps, and the time it received them in `%LOCALAPPDATA%\AIQuotaMeter\claude-quota.json`. Claude Code supplies the data during normal use and the widget reads the local snapshot. [Claude Code status line reference](https://code.claude.com/docs/en/statusline#rate-limit-usage)
