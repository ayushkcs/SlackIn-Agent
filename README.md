# SlackIn Agent

A Slack-native AI agent that picks up content ideas from your Linear backlog and turns them into polished, engagement-optimized LinkedIn posts.

[![SlackIn Agent Demo](https://img.youtube.com/vi/txg8oxQykac/maxresdefault.jpg)](https://youtu.be/txg8oxQykac)

## 📑 Table of Contents

- [Introduction](#introduction)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Directory Structure](#directory-structure)
- [Architecture](#architecture)
- [Database Schema](#database-schema)
- [Clone, Setup & Run Locally](#clone-setup--run-locally)
- [Contributing](#contributing)


## Introduction

SlackIn Agent lives inside your Slack workspace and turns content ideas (tracked as Linear issues) into ready-to-publish LinkedIn posts without ever leaving Slack.

It walks you through a four-phase content workflow:

1. **Pick a task** — choose an existing Linear issue or create a new one on the fly.
2. **Brain dump** — freely jot down every thought, insight, and example in a Slack thread.
3. **Draft** — select a tone and let the AI generate an optimized LinkedIn post from your notes.
4. **Refine & finalize** — iterate with revision feedback, review engagement scores and suggested hashtags, then close the Linear task automatically.

The bot also sends **daily scheduled prompts** to keep you consistent, with smart nudge reminders that use exponential backoff so they stay helpful without becoming annoying.

## ✨ Features

| Category | Feature |
|---|---|
| **Linear Integration** | Fetch your assigned tasks, create new issues, add final-draft comments, and auto-close completed tasks — all via Linear's GraphQL API. |
| **Guided Brain Dump** | Dedicated Slack thread for free-form ideation with real-time acknowledgments and quality feedback. |
| **8 Tone Presets** | Professional, Conversational, Inspirational, Educational, Personal Story, Data-Driven, Thought-Provoking, Humorous. |
| **AI Draft Generation** | Generates LinkedIn-optimized posts (150-300 words) using Groq's Llama 3.3 70B model. |
| **Iterative Revisions** | Refine drafts with natural-language feedback — the AI preserves your chosen tone while applying changes. |
| **Engagement Scoring** | AI-powered 1-10 score with breakdown across hook, structure, value, personal connection, and CTA |
| **Hashtag Suggestions** | Auto-generated 5-8 relevant hashtags tailored to your post content. |
| **Daily Prompts** | Configurable scheduled prompts (cron-based) to keep your LinkedIn cadence consistent. |
| **Smart Nudges** | Exponential-backoff reminders for both task selection and brain dump inactivity (max configurable per day). |
| **Phase Navigation** | Move freely between phases — `braindump`, `redraft`, `done` — at any point in the workflow. |
| **New Post Creation** | Create a brand-new Linear task and start the full workflow directly from Slack. |
| **Persistent State** | SQLite-backed workflow state so conversations survive bot restarts. |
| **API Test Suite** | Built-in diagnostic script (`test_apis.py`) to verify all integrations before going live. |

## 🛠 Tech Stack

| Layer | Technology |
|---|---|
| **Runtime** | Python 3.12 |
| **Slack Framework** | [slack-bolt](https://slack.dev/bolt-python/) (Socket Mode) |
| **LLM** | [Groq](https://groq.com/) — **Llama 3.3 70B Versatile** |
| **Project Management** | [Linear](https://linear.app/) (GraphQL API) |
| **Database** | SQLite (via Python `sqlite3`) |
| **Scheduling** | [APScheduler](https://apscheduler.readthedocs.io/) (BackgroundScheduler + CronTrigger) |
| **Timezone** | [pytz](https://pypi.org/project/pytz/) |
| **Config** | [python-dotenv](https://pypi.org/project/python-dotenv/) |
| **HTTP** | [requests](https://docs.python-requests.org/) (Linear API calls) |

## 📁 Directory Structure

```
SlackIn Agent/
├── app.py                    # Main entry point — Slack event handlers, workflow manager, scheduler
├── db.py                     # SQLite database layer (tasks CRUD, brain dump append, status tracking)
├── openai_api.py             # Groq LLM integration (draft generation, revision, hashtags, engagement scoring)
├── linear_api.py             # Linear GraphQL API (fetch tasks, create/close issues, add comments)
├── test_apis.py              # Diagnostic test suite for all API connections + database
├── slack-app-manifest.json   # Slack app manifest (scopes, events, bot config)
├── requirements.txt          # Python dependencies with pinned versions
├── .env.example              # Sample environment variables
├── .gitignore                # Git ignore rules
└── README.md                 # You are here
```

## 🔄 Architecture

![Architecture](/architecture.png)

The system is built around four external services that communicate through a central Python application running in Socket Mode:

1. **Slack:**
  - It acts as the user interface. All the interactions happen through DMs and threaded conversations. 
  - The bot listens for messages, button clicks (task/tone selection), and routes them to the appropriate workflow phase.

2. **Linear:**
  - It serves as the task/content backlog. 
  - The bot fetches assigned issues as post ideas, creates new issues on demand, posts the final draft as a comment, and marks issues as completed when the workflow finishes.

3. **Groq (Llama 3.3 70B):**
  - It powers the AI layer. 
  - And handles four distinct tasks: generating the initial LinkedIn draft from brain dump notes, revising drafts based on user feedback, suggesting relevant hashtags, and scoring engagement potential (1-10) with actionable feedback.

4. **SQLite:**
  - It maintains workflow state across phases.
  - Each Slack thread maps to a task record that tracks the Linear issue ID, accumulated brain dump text, current draft, selected tone, and workflow status (`waiting_dump` → `drafting` → `finalizing` → `done`).

5. **APScheduler:**
  - It runs in the background to trigger daily prompts at a configurable time and manage nudge reminders with exponential backoff.

### Workflow Phases

![Workflow Phases](/workflow_phases.png)

Users can navigate backwards at any time: type `braindump` to return to ideation, `redraft` to pick a new tone, or `done` to finalize and close the loop.

## 🗄 Database Schema

The bot uses a single SQLite table (`tasks`) to persist workflow state across phases. 

Each row maps a Slack thread to its corresponding Linear task and tracks content through every stage of the pipeline.

### `tasks` table

| Column | Type | Description |
|---|---|---|
| `thread_ts` | `TEXT` · **PK** | Slack thread timestamp — uniquely identifies each workflow conversation |
| `linear_task_id` | `TEXT` | The Linear issue ID this workflow is linked to |
| `title` | `TEXT` | Task/post title (from Linear or user-created) |
| `brain_dump` | `TEXT` | Accumulated brain dump content (appended incrementally) |
| `draft` | `TEXT` | Current LinkedIn post draft (overwritten on each revision) |
| `tone` | `TEXT` | Selected tone preset (e.g. `Professional`, `Humorous`) |
| `status` | `TEXT` | Current workflow phase — see status values below |
| `created_at` | `TEXT` | ISO 8601 timestamp of task creation |
| `updated_at` | `TEXT` | ISO 8601 timestamp of last modification |

### Status lifecycle

```
waiting_dump → drafting → finalizing → done
```

| Status | Phase | What's happening |
|---|---|---|
| `waiting_dump` | Brain Dump | User is adding thoughts; content appended to `brain_dump` column |
| `drafting` | Tone Selection | Waiting for the user to pick a tone; AI draft not yet generated |
| `finalizing` | Review & Revise | Draft delivered; user can request revisions or finalize |
| `done` | Complete | Post finalized, Linear task closed, draft posted as comment |


## 💻 Clone, Setup & Run Locally

### Prerequisites

- Python 3.10+
- [Slack workspace](https://slack.com/) - where you can install apps.
- [Groq API key](https://console.groq.com/)
- [Linear API key](https://linear.app/settings/api)

### 1. Clone the repository

```bash
git clone https://github.com/ayushkcs/slackin-agent.git
cd slackin-agent
```

### 2. Create and activate a virtual environment

```bash
python -m venv venv
source venv/bin/activate        # Linux / macOS
# venv\Scripts\activate         # Windows
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Create your Slack app

1. Go to [api.slack.com/apps](https://api.slack.com/apps) and click **Create New App**.
2. Choose **From a manifest** and paste the contents of `slack-app-manifest.json`.
3. Install the app to your workspace.
4. Copy the **Bot Token** (`xoxb-...`), **App-Level Token** (`xapp-...`), and **Signing Secret** from the app settings.

### 5. Configure environment variables

```bash
cp .env.example .env
```

Open `.env` and fill in your actual credentials:

```
SLACK_BOT_TOKEN=xoxb-your-actual-token
SLACK_APP_TOKEN=xapp-your-actual-token
SLACK_SIGNING_SECRET=your-actual-signing-secret
GROQ_API_KEY=gsk_your-actual-key
LINEAR_API_KEY=lin_api_your-actual-key
```

See `.env.example` for all available configuration options (timezone, nudge schedule, daily prompt users, etc.).

### 6. Verify API connections

```bash
python test_apis.py
```

This runs a full diagnostic — checks environment variables, tests Linear/Groq/Slack authentication, and validates the database.

### 7. Start the bot

```bash
python app.py
```

The bot connects via **Socket Mode** — no public URL or ngrok required. Send a DM to your bot in Slack to start the workflow.

## 🤝 Contributing

Contributions are welcome! Whether it's a bug fix, feature request, or documentation improvement — feel free to open an issue or submit a pull request.

1. **Fork** this repository.
2. **Create a branch**: `git checkout -b feature/my-awesome-feature`
3. **Commit your changes**: `git commit -m "feat: add my awesome feature"`
4. **Push**: `git push origin feature/my-awesome-feature`
5. **Open a Pull Request** and describe your changes.

Please keep your PRs focused and follow the existing code style.

---

<p align="center">
  Built by <strong><a href="https://ayushkb.blog">Ayush</a></strong> ✦ <a href="https://www.linkedin.com/in/ayushkcs/">LinkedIn</a> ✦ <a href="https://x.com/ayushkcs/">X</a> ✦ <a href="mailto:kayush2k02@gmail.com">Email</a>
</p>
