# AI Quota Meter

Double-click **Launch AI Quota Meter.cmd**, or type `aiquota` or `myaiquota` in the Windows Run box, to open the widget. **Refresh** checks for updates, and the time under **Quota resets** shows the last completed check. Select `▴`/`▾` (or double-click **Quota resets**) to toggle **Compact mode**, and select the gear in the upper-right corner to change **Always on top**, **Minimize to system tray on close**, or open the repo review. Each progress bar includes a vertical tick mark showing how far through the cycle you are (hover any bar for exact pacing, or hover **Quota resets** for the current **Use next** suggestion). Select **Details** or any provider title to inspect the **Use next** recommendation, recent burn rates and sparklines, spend & bonus value, the Auto & Grok model roster, Codex free reset credits, and a link to your spending dashboard.

Closing the window minimizes it to the Windows system tray by default (click the tray icon to show/hide, right-click to refresh, open Details, or quit, or press `Ctrl+Q`). The widget remembers its last window position across launches. On Windows, a shortcut to the launcher in your **Startup** folder (`shell:startup`) opens the widget each time you sign in.

| Quota | What the widget shows |
| --- | --- |
| Codex 5-hour and weekly | Usage percentages and reset timestamps from the signed-in Codex App Server, refreshed every five minutes. When the live check is unavailable, the widget checks local Codex activity every 30 seconds. When a timestamp passes, the widget waits for the next reported window. |
| Grok Bot weekly | Usage and reset time from the signed-in Cursor dashboard when connected. Falls back to the Tuesday schedule. |
| Grok Build (formerly Cursor) | Monthly total and Other AI models usage and reset time from the signed-in Cursor dashboard, or monthly usage from a compatible Grok CLI. Falls back to the 22nd on the legacy monthly schedule. |
| Claude | Usage left and reset time for each window Claude Code reports: the 5-hour session when it is present, the weekly allowance for all models, and a model weekly cap such as Fable when Claude Code reports one. |
| ElevenLabs | Monthly character/credit allowance, remaining credits, percentage used, pacing, and reset time from `GET /v1/user/subscription` using `ELEVENLABS_API_KEY` from `.env` or your environment. |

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
| Codex free reset credit | Final 48 hours before expiry |
| Grok Bot weekly | Final 24 hours |
| Grok Build (Monthly & Other AI models) | Final 48 hours |
| Claude 5-hour / Weekly | Final 2 hours / Final 24 hours |
| ElevenLabs expiring credits | Final 7 days & final 48 hours (only when credits will actually be lost at reset) |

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

## Open from the Run box

`aiquota.vbs` starts the meter without a console window. To make `aiquota` and `myaiquota` work from the Run box and from a terminal, point the commands at that script. From this folder:

```bat
mkdir "%USERPROFILE%\.local\bin" 2>nul
> "%USERPROFILE%\.local\bin\aiquota.cmd" echo @echo off
>> "%USERPROFILE%\.local\bin\aiquota.cmd" echo wscript //nologo "%CD%\aiquota.vbs"
> "%USERPROFILE%\.local\bin\myaiquota.cmd" echo @echo off
>> "%USERPROFILE%\.local\bin\myaiquota.cmd" echo wscript //nologo "%CD%\aiquota.vbs"
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\App Paths\aiquota.exe" /ve /d "%CD%\aiquota.vbs" /f
reg add "HKCU\Software\Microsoft\Windows\CurrentVersion\App Paths\myaiquota.exe" /ve /d "%CD%\aiquota.vbs" /f
```

`%USERPROFILE%\.local\bin` needs to be on your user PATH. The App Paths entries are what the Run box uses, so `aiquota` and `myaiquota` open this checkout.

## Connect Claude Code

Sign in to Claude Code with `claude auth login` if `claude auth status` does not already show your subscription. The meter finds `claude` on PATH and, every five minutes, asks Claude Code for `/usage`. That read uses the signed-in subscription, does not save a session, and does not spend tokens.

The Claude card lists each window in the reply. A row shows the percent used, the time left until that window expires, and the local reset time. Claude Code includes the 5-hour session when that window applies, the weekly allowance for all models, and a separate model weekly cap when the plan has one. If Claude Code is not installed, the card stays hidden.

Keep any status line you already use. You do not need to change it for this read. If a status line runs `claude_limits.py`, the meter still picks up that local snapshot between `/usage` checks. The snapshot stores only percentages, reset timestamps, and the time it was received, in `%LOCALAPPDATA%\AIQuotaMeter\claude-quota.json`. [Claude Code status line reference](https://code.claude.com/docs/en/statusline#rate-limit-usage)

## Connect ElevenLabs

Add `ELEVENLABS_API_KEY=...` to a `.env` file next to the widget (`.env` is git-ignored) or set `ELEVENLABS_API_KEY` in your environment. Every five minutes, the meter queries ElevenLabs' `GET https://api.elevenlabs.io/v1/user/subscription` endpoint (which uses no credits). Scoped API keys need the `user_read` permission. If no key is configured, the ElevenLabs card stays hidden.

Because paid ElevenLabs plans roll over unused credits up to 2× your monthly plan quota (while Free plans and cancelling/downgrading plans forfeit unused credits), the meter only shows an **expiring** warning badge and reminder popup when credits will actually be lost at reset. If you are on a legacy or custom monthly allowance, you can optionally set `ELEVENLABS_MONTHLY_CREDITS=...` in `.env` to pin your exact base monthly quota.
