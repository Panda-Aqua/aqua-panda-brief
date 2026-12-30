# The Aqua Panda Brief

Give it a topic and get back a researched, illustrated email newsletter for about $0.13.

![A finished issue about red pandas, with two pixel-art infographics, numbered citations and a source list](docs/newsletter.jpg)

*The first issue, sent December 21, 2026.*

[![tests](https://github.com/Panda-Aqua/aqua-panda-brief/actions/workflows/ci.yml/badge.svg)](https://github.com/Panda-Aqua/aqua-panda-brief/actions/workflows/ci.yml)

## Why it's built this way

Letting AI spend money and send email can go wrong. So Claude does the thinking, and plain Python scripts hold the limits:

- **Dry run by default.** Research and images cost nothing until you add `--run`. The image step estimates its cost first.
- **No automatic second charge.** If an image request is cut off, the tool stops and tells you to check your usage.
- **No broken citations.** The build fails if a citation has no matching source.
- **No outdated or duplicate sends.** If the content changes after the preview is built, sending is blocked. Each issue sends once.
- **Send-only Gmail access.** It can't read your mail.

Claude also asks for your approval before each paid step and before sending. That part is a written instruction in the workflow, not a check in the code.

## How it works

```mermaid
flowchart LR
    T[Topic] --> R[Research<br/>Perplexity]
    R --> W[Write<br/>Claude Code]
    W --> I[Infographics<br/>Gemini]
    I --> P[Build preview]
    P --> A{You approve?}
    A -->|yes| S[Send<br/>Gmail]
    A -->|no| W
```

| Part | Where | What it does |
|---|---|---|
| Workflow | `workflows/newsletter.md` | The steps, writing rules, costs and known problems |
| Agent | Claude Code, guided by `CLAUDE.md` | Writes the issue, checks facts and images, asks before paid steps |
| Tools | `tools/` | Python scripts for research, images, layout and sending |
| Brand | `brand/brand.json` | Name, colors, fonts, voice and image style |

## What it costs

From the first issue, in December 2026:

| Step | Cost |
|---|---|
| Research | about $0.01 |
| Two infographics at 2K | about $0.12 |
| **Total** | **about $0.13** |

This doesn't include Claude Code itself.

## Try the tests

The tests are free, need no accounts and never contact a real service. You need Python 3.10 or newer.

```
pip install -r requirements.txt
python -m unittest discover tests
```

## Set it up

These steps are for Windows PowerShell. You need accounts with Perplexity, Google AI Studio and Google Cloud.

**1. Install the packages.** Keep the virtual environment outside synced folders such as OneDrive:

```powershell
py -m venv "$env:LOCALAPPDATA\agentic-workflows\venv"
$py = "$env:LOCALAPPDATA\agentic-workflows\venv\Scripts\python.exe"
& $py -m pip install -r requirements.txt
```

**2. Add your keys.** Create a `.env` file in the project folder:

```
PERPLEXITY_API_KEY=
GEMINI_API_KEY=
NEWSLETTER_TO=you@example.com
```

- **Perplexity:** the API needs paid credits. A Pro subscription doesn't cover it.
- **Gemini:** set up billing in Google AI Studio, because the image model has no free tier.

**3. Connect Gmail** in Google Cloud Console:

1. Enable the Gmail API.
2. Set up Google Auth Platform with the audience set to External, and add your Gmail address as a test user.
3. Create an OAuth client of type Desktop app.
4. Save its JSON file as `credentials.json` in the project folder.

The first send opens your browser to approve access. While the Google app is in Testing mode, you approve again about every 7 days.

Git ignores `.env`, `credentials.json`, `token.json` and `.tmp/`, so your keys stay on your computer.

## Make an issue

Open the project in Claude Code and give it a topic. Or run the steps yourself:

```powershell
$issue = ".tmp\newsletter\2026-12-31-my-topic"
& $py tools\research_perplexity.py $issue --topic "..." --run
# Write $issue\content.json. The format is in workflows/newsletter.md.
& $py tools\generate_image_gemini.py $issue --run
& $py tools\render_newsletter.py $issue     # then open preview.html
& $py tools\send_gmail.py $issue --send
```

## Limits

- It sends to one address, the one in `.env`. It isn't a mailing list service.
- Only one full issue has been made and sent so far.
- Claude's fact-checking can miss things, so read the preview before you approve it.

## Next

- [ ] Make the send step ask for a typed confirmation, so approval is checked in code
- [ ] Make more issues and track how many facts need correcting

## About

Built by [Tyler Gulley](https://github.com/Panda-Aqua) with Claude Code. I work in IT and have a background in telecom network engineering. I also built [SMS Bug Hunter](https://github.com/Panda-Aqua/sms-bug-hunter), which tests whether Claude can find planted bugs.

The WAT approach (Workflows, Agents, Tools) comes from Nate Herk's AI Automation Society.
