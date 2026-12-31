# Sign Skills

Reusable internal Codex, Claude Code, and Antigravity skills for Sign projects.

## Available skills

| Skill | Purpose |
| --- | --- |
| [`architecture-diagram`](architecture-diagram/) | Creates polished dark-themed system, infrastructure, cloud, security, and network diagrams as self-contained HTML with inline SVG. |
| [`claude-agent-ladder`](claude-agent-ladder/) | Claude Code only. Installs tiered subagents and routing rules that send each delegated task to the cheapest model and effort that can do it, escalating on failure. |
| [`claude-delegator`](claude-delegator/) | Uses an installed Claude Code CLI for independent, read-only advisory reviews by default, or an opt-in collaboration where Codex and Claude agree on a plan and one executor before substantive work. |
| [`codex-agent-ladder`](codex-agent-ladder/) | Automatically routes substantial Codex work among tiered subagents with bounded escalation and separate verification; its installer enables the routing. |
| [`codex-delegator`](codex-delegator/) | Lets Claude Code ask the installed Codex CLI for an independent, read-only review of code changes or plans, or of a document or question against the code at an exact commit. On Windows it can also have Codex carry out a bounded task in a disposable copy and return a patch. |
| [`gemini-agent-ladder`](gemini-agent-ladder/) | Antigravity-native Gemini 4 skill and plugin that adds Orchestrator-aware tiered subagent routing, context isolation, and clean-context verification. |
| [`gemini-delegator`](gemini-delegator/) | Lets Claude Code ask Gemini, through the installed Antigravity CLI, for an independent, read-only review of code changes or plans, or of a document or question against the code at an exact commit. |
| [`google-doc-editor`](google-doc-editor/) | Edits any existing Google Doc fast and safely: opens it as text files, sends only what changed as one guarded edit, checks the result, moves sections by exact copy, and brings a reviewed original to its shared copy, with an archive copy for a new version. Needs your own Google service account, which your agent can set up for you. |
| [`sign-slide-design`](sign-slide-design/) | Creates, redesigns, and reviews presentation decks against the official Sign deck design system. |
| [`writing-panel`](writing-panel/) | Claude Code only. Reviews a piece of writing with four cold AI readers on four models (Fable, Opus, Gemini Carbon and Gemini Neon) and a rule checker that start from the piece's agreed purpose and give no scores. Once the content is settled, a second stage polishes the language: readers mark where the reading stumbles, one editor proposes wording, and every edit has to win a blind comparison with the original. It never changes the document itself. |

Each skill is self-contained and includes a reader-facing `README.md`, an agent-facing `SKILL.md`, metadata, and any references, scripts, or approved assets needed to do the work faithfully. Import details and third-party licensing are recorded in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) and in the affected skill directory.

## Useful tools

| Tool | Purpose |
| --- | --- |
| [Recordly](https://github.com/webadderallorg/Recordly) | An open-source desktop screen recorder and editor for polished walkthroughs, demos, and product videos. |
| [Chatterbox](https://github.com/resemble-ai/chatterbox) | A family of open-source text-to-speech models for generating natural, expressive voices from text. |

