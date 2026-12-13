# AI Quota Meter

Double-click **Launch AI Quota Meter.cmd** to open the widget. **Refresh** checks for updates, and the time under **Quota resets** shows the last completed check. Select the gear in the upper-right corner to change **Always on top** or open the repo review.

Minimize the window to keep the timer and refresh checks running, or close it to quit. Opening the launcher again restores the existing window. On Windows, a shortcut to the launcher in your **Startup** folder (`shell:startup`) opens the widget each time you sign in.

| Quota | What the widget shows |
| --- | --- |
| Codex 5-hour and weekly | Usage percentages and reset timestamps from the signed-in Codex App Server, refreshed every five minutes. When the live check is unavailable, the widget checks local Codex activity every 30 seconds. When a timestamp passes, the widget waits for the next reported window. |
| Grok Bot weekly | Usage and reset time from the signed-in Cursor dashboard when connected. Falls back to the Tuesday schedule. |
| Grok Build (formerly Cursor) | Monthly total and Other AI models usage and reset time from the signed-in Cursor dashboard, or monthly usage from a compatible Grok CLI. Falls back to the 22nd on the legacy monthly schedule. |
| Claude (optional) | 5-hour and weekly usage and reset times reported by Claude Code for Pro, Max, and Ultra subscriptions. |

Use **Settings** to enter the Grok Bot and Grok Build fallback reset times in your Windows local time. If you leave them blank, the widget shows the reset dates and marks the times as unset. You can check the actual times in Grok Bot's **Settings → Usage & billing** and your Grok dashboard. [Grok Bot usage settings](https://docs.grok.com/grok-bot/settings-and-notifications#usage-and-billing) · [Grok dashboard](https://grok.com/dashboard)

The widget uses Python 3.10 or later with Tkinter. It needs no additional Python packages. Codex uses the existing desktop or CLI sign-in and the documented [App Server rate-limits method](https://developers.openai.com/codex/app-server#6-rate-limits-chatgpt). The local fallback reads quota events from the installed Codex session history. Reset times entered in Settings are saved in `reset-times.json` next to the widget.

## Connect Grok Bot and Grok Build

1. Sign in to Grok Build or run `cursor-agent login` with the account that owns your allowances.
2. In the widget, open **Settings**, enable **Read usage with my Grok Build sign-in**, and save. The widget checks both dashboard readings every five minutes. It reads the local sign-in and sends it only to the vendor's dashboard host, which still uses the Cursor domain. The dashboard calls are undocumented and can change.
3. If both apps use the same weekly allowance, enable **Grok Bot and Grok Build share a weekly plan**. Keep it clear if Grok Bot resets weekly and Grok Build resets monthly under separate allowances.

The compatible `grok agent stdio` connector can also supply Grok Build monthly data or a confirmed shared weekly pool. If a reading is unavailable, the card shows the saved schedule. If Cursor rejects a saved sign-in, sign in again and select **Refresh**. The personal inference and team reporting APIs serve different use cases from these subscription allowance readings. [Cursor CLI sign-in](https://docs.grok.com/build/agents-window/cloud-agent/self-hosted/worker-reference#sign-in) · [Legacy plan usage](https://docs.grok.com/build/agents-window/account/pricing/legacy-cursor-plans) · [Shared weekly pool](https://docs.grok.com/x-subscription/grok-bot)

## Quota reminders

| Allowance | Reminder with unused quota |
| --- | --- |
| Codex 5-hour | Final 2 hours |
| Codex weekly | Final 24 hours |
| Grok Bot weekly | Final 24 hours |
| Grok Build | Final 48 hours |

The widget highlights the row with a **Use soon** badge and gives a ping and a popup once per cutoff and quota window. Reminders use recent provider data. Grok weekly allowances also get a midpoint nudge if usage is below 50%. Turn off **Show quota reminders** in Settings to hide the badges and stop the alerts.

## Use spare quota for maintenance

Open **Find work** at the bottom of the widget or in a quota reminder. Choose **Connect GitHub** and paste a fine-grained personal access token with access to your chosen repositories. Grant **Read-only** access to **Issues** and **Pull requests**. GitHub includes **Metadata** access automatically. The meter keeps a pasted token in memory until you quit. For a reusable sign-in, install GitHub CLI, run `gh auth login --hostname github.com --web` in a terminal, and select **Reload**. The meter can also use `GH_TOKEN` or `GITHUB_TOKEN` from its launch environment. [GitHub token setup](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens) · [GitHub CLI sign-in](https://cli.github.com/manual/gh_auth_login)

Find Work shows your connected GitHub account and how many public and private repositories GitHub returned. If a private repository is missing, open **GitHub connection → Token settings** and check **Resource owner** and **Repository access**. For every repo under your personal account, select your username and **All repositories**, then select **Reload** in the meter. You can also keep the token limited to specific repos and include the missing ones. A fine-grained token covers one owner, and organizations can require approval or restrict access. [GitHub token settings](https://github.com/settings/personal-access-tokens) · [Fine-grained token limits](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#fine-grained-personal-access-tokens)

Filter the accessible repositories by name and use **Pin repo** to keep active projects at the top. The widget saves pins in the ignored `reset-times.json` settings file. Select a repo to see its open issues and pull requests, including drafts, most recently updated first. The public GitHub.com `origin` of your local **Maintenance repo** is also available without signing in.

Select **Triage with Codex** for an issue or **Review with Codex** for a PR to get a report in the meter. Each run uses your signed-in Codex allowance and sends a bounded excerpt of the item description and, for PRs, text patches. When your configured Maintenance repo matches the selected project, the run also includes a bounded snapshot of tracked documentation and paths. The run keeps GitHub and your checkout read-only.

Use **Copy fix prompt** to work on an issue in an AI chat with the project's checkout, **Copy review prompt** to review a PR in your own AI chat, or **Open on GitHub** to read the full thread. Browsing and copying use no AI quota.

Use **Maintenance prompts** for standalone work such as verifying docs, adding a focused regression test, making one test deterministic, or auditing onboarding. These prompts are available even if the GitHub list is empty or unavailable.

## Review a repo with Codex

Select **Review repo** in Settings or in a Codex reminder. By default, the launcher uses this project's local Git checkout when available. Choose a different **Maintenance repo** in Settings to review it instead.

Each click sends Codex a bounded snapshot of tracked documentation, launch scripts, manifests, and file paths. Codex returns a short checklist of broken references, outdated setup instructions, and cleanup candidates. The review runs with command execution disabled and keeps the selected repo read-only.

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
