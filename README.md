# ai-usage-review

**English** | [日本語](README.ja.md)

A Claude Code plugin that looks back on how you used Claude. Type `/usage-review`, for the last 7 days or any period you choose, and it makes a report for you from your own conversations.

The aim is to help you work better with Claude, not to grade you. There are no scores, no rankings and no comparisons with other people, and it does not comment on your tone or politeness.

![Top of a sample report: requests, conversations and active days of the period, then one finding with its percentage, example requests and phrases to try next time](docs/images/report-en.png)

<sub>The top of a sample report. The name, numbers and requests are all made up.</sub>

## What the report tells you

Up to four things can stand out. Each comes with phrases to try in your next request and, where there are any, examples from that period.

| It looks at | For example |
| --- | --- |
| Key decisions | How often you accepted Claude's proposal as it was |
| Mismatches with your instructions | How often you were the one who noticed |
| Verification | How often Claude reported without checking its work |
| Definition of done | How often a request started without one |

Below that are charts of the kind of work you did, how far things got, and the skills, tools and models you used most.

Claude sorts your requests into these groups, so read the numbers as a rough guide.

## How it works

```mermaid
flowchart LR
    A["Transcripts of<br>the period"] --> B["Shorten each<br>conversation"]
    B --> C["Claude<br>classifies it"]
    C --> D["Count and<br>write files"]
    D --> G["Claude writes<br>the advice"]
    G --> E["Report<br>(HTML)"]
    D --> F["Data file<br>(JSON)"]

    classDef local fill:#e3efe6,stroke:#357a57,color:#1d3b2b
    classDef sent fill:#e6ecf6,stroke:#40608f,color:#22344f
    class A,B,D,E,F local
    class C,G sent
```

Green happens on your computer. Blue is sent to Claude through your own account. [More about your data](#your-data)

## Install

You need:

- **Claude Code**, up to date. On Windows, use the native version, not the npm one
- **Python 3.9 or later**. Nothing else to install: the plugin uses only the standard library
- **Git for Windows**, only if Claude Code runs on Windows itself, not inside WSL. The plugin runs its commands in Bash

Run these two commands in a terminal, then restart Claude Code.

```bash
claude plugin marketplace add eva1480/ai-usage-review
```

```bash
claude plugin install ai-usage-review@ai-usage-review
```

## Use it

1. Type `/usage-review` in Claude Code. Only this command starts it.
2. The first time, it says what will be sent to Claude. If you agree, answer three questions: the language of the report (English or Japanese), the name to show on it, and the output folder.
3. When it finishes, open the report in your browser.

### Choose the period

Without a period, it covers **the 7 days up to yesterday**. It tells you the dates when it starts. To choose another one, add it after the command.

| Type | What it covers |
| --- | --- |
| `/usage-review` | The 7 days up to yesterday |
| `/usage-review 30d` | That many days, up to yesterday |
| `/usage-review 2026-12-01..2026-12-15` | These dates, both included |
| `/usage-review last-week` | Last week, Monday to Sunday |
| `/usage-review all` | Every conversation still on your computer, up to today |

You can also use words, such as `/usage-review last month`. Days follow your computer's time zone.

> [!NOTE]
> By default, Claude Code deletes conversations you have not used for 30 days, so a longer period may be incomplete. The report says so when it can tell. To keep them longer, set `cleanupPeriodDays` in the settings of Claude Code.

On a PC with both Windows and WSL, it looks for your conversations in both.

## Files it makes

Each period gets its own folder, by default in `ai-usage-review` in your home folder.

```text
claude-review_2026-12-14_2026-12-20/
├── claude-review_report_2026-12-14_2026-12-20.html
├── claude-review_data_2026-12-14_2026-12-20_<name>.json
└── internal-data/
```

| File | What it is | Has parts of conversations? |
| --- | --- | :---: |
| `…_report_….html` | The report. One file that also opens offline | Yes |
| `…_data_….json` | Counts and categories, with some names (see below) | No |
| `internal-data/` | Working files behind the report | Yes |

You can delete the folder when you have read the report.

The data file is there for teams that want to add up their numbers. This plugin does not send it anywhere or include a tool to combine it.

The data file also has the dates of the period, the date of each request (not the time), counts for each day, your name, the project label if you set one, and the names of the models, skills and custom commands you used. Check it before you share it: a name can show what you work on, and the dates show which days you worked.

## Your data

| What | Where it goes |
| --- | --- |
| Conversation transcripts | Read on your computer |
| A shortened version of each conversation in the period | Sent to Claude with `claude -p`, using your own account |
| A summary of the period, with up to five short excerpts of your requests | Sent to Claude in the session where you typed `/usage-review` |
| Anything to the author of this plugin | Nothing is sent |

On the first run, Claude may also use the GitHub CLI (`gh`) to look up your account name and suggest it for the report.

**What the shortened version holds**

- Your messages, including commands you typed and messages from other Claude sessions. Long ones are cut
- The start of each of Claude's replies
- Claude's questions and your answers
- Times, tool names (including the names of MCP servers), and facts such as whether files changed

Command output and file contents are not added as such. They are sent when they appear in one of these: text you pasted, a reply where Claude quotes them, or the feedback of a Stop hook.

**Which conversations are included**

- All your projects. You cannot leave one out.
- On a PC with Windows and WSL, the conversations from both. All of them are sent with the account you use where you run `/usage-review`, so check this first if you keep work and personal accounts apart.
- If `CLAUDE_CONFIG_DIR` is set, only the conversations in that folder.

**What stays on your computer**

- The answers from the classification, so that running it again does not send the same conversations again. They can include short notes about a conversation, and they are never deleted automatically.
- Transcripts of the `claude -p` calls, which contain a copy of the shortened conversations.

[Remove it](#remove-it) shows where these are.

> [!WARNING]
> The report and `internal-data` contain excerpts from your conversations. Don't choose a shared folder for the output, and check the report before you show it to anyone.

## Tokens

Classification uses your own plan or API account. Each conversation costs a fixed amount plus an amount that grows with its length. For someone who uses Claude Code a lot, one week can take several hundred thousand tokens, and a longer period takes more.

- If the estimate is over 400,000 tokens, it asks before it starts, and you can choose a shorter period instead. The estimate is rough.
- If it stops partway, run it again with the same period. Saved answers are reused, so those conversations cost nothing more. A conversation that failed is classified again, which uses tokens.
- Periods can overlap. A conversation is classified again only if the new period cuts it at a different point.
- The Claude session that runs the steps uses some tokens too.

## Change the settings

Start `/usage-review` and tell Claude what to change, or edit the settings file yourself.

| Where you run it | Settings file |
| --- | --- |
| macOS, Linux, WSL | `~/.config/ai-usage-review/settings.json` |
| Windows | `%APPDATA%\ai-usage-review\settings.json` |

```json
{"lang": "en", "member": "alex-sample"}
```

| Setting | What it does | If you leave it out |
| --- | --- | --- |
| `lang` | Language of the report: `en` or `ja` | Required |
| `member` | Name on the report: letters, digits, `-` and `_` | Required |
| `out` | Output folder, as a full path without `~`. On Windows, write it with `/`. A Windows folder seen from WSL looks like `/mnt/c/Users/<name>/Downloads` | `ai-usage-review` in your home folder |
| `model` | Model for classification, as a full ID | `claude-sonnet-5-6` |
| `effort` | `low`, `medium`, `high`, `xhigh` or `max` | `medium` |
| `project` | A label in the data file, for teams | Empty |

A new language reuses the saved answers. A new model or effort classifies the conversations again, which uses tokens.

## If something goes wrong

| What happened | What to do |
| --- | --- |
| `/usage-review` does not appear | Restart Claude Code. If it is still missing, check `claude plugin list` |
| It stopped partway | Follow the message it shows, then run `/usage-review` again |
| Your plan cannot use the model | Set `model` to the full ID of one you can use |
| The message has `unknown option '--safe-mode'` | Your Claude Code is too old. Run `claude update` |

To get a new version, run these and restart Claude Code.

```bash
claude plugin marketplace update ai-usage-review
```

```bash
claude plugin update ai-usage-review@ai-usage-review
```

If that does not help, [open an issue](https://github.com/eva1480/ai-usage-review/issues). Issues are public, so remove anything private from the message first.

## Remove it

```bash
claude plugin uninstall ai-usage-review@ai-usage-review
```

```bash
claude plugin marketplace remove ai-usage-review
```

These leave your files in place. Delete the ones you don't need:

| What | Where |
| --- | --- |
| Reports | `ai-usage-review` in your home folder, or the folder you chose |
| Settings | The `ai-usage-review` folder that holds the settings file above |
| Saved answers | `.cache/ai-usage-review` in your home folder |
| Transcripts of the classification calls | The folder in `~/.claude/projects` with `aiur-classify` in its name. If `CLAUDE_CONFIG_DIR` is set, look in `projects` there |

## Where it has been tested

| Environment | Status |
| --- | --- |
| WSL2 on Windows, Python 3.12 | Tested: `/usage-review` run once from start to end with real conversations, and the automated tests |
| Sample reports in Chrome on Windows | Tested |
| Linux, Python 3.9 and 3.13 | Automated tests only, with a stand-in for Claude |
| Windows without WSL, Python 3.9 and 3.13 | Part of the automated tests only. `/usage-review` itself is not tested |
| macOS, Python 3.9 and 3.13 | Automated tests only, with a stand-in for Claude |

The [test workflow](.github/workflows/test.yml) runs on Linux, Windows and macOS. On Windows it skips the tests that run the commands from start to end.

To run the tests yourself:

```bash
cd plugins/ai-usage-review/scripts && python3 -m unittest discover -s tests
```

## About

This is an unofficial, personal project. It is not affiliated with or endorsed by Anthropic.

[MIT License](LICENSE)
