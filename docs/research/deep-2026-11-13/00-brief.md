Deep research for Cutroom Local - common brief (13 November 2026)

The owner asked (in Urdu, translated): "Start a deep research on whatever platforms you find best - GitHub, YouTube,
X, news, articles, etc. - on what can improve what we are developing, what we still lack, which new technologies
relate to us that we are not using: automation, AI video editing, AI video generation, audio, video, internal
linking, MCP. Overall, really deep research according to our app, for a high-end result and an advanced, innovative
video editor."

WHAT CUTROOM LOCAL IS
An offline-first Windows desktop video editor (Python 3.13, PySide6 / Qt 6, FFmpeg 9 as the render engine, a
frame server for live playback), free GPL-3.0-or-later, built for one owner who makes Islamic videos: Urdu / Arabic /
English Bayans (talks), Quran recitation with exact verse captions, documentaries, and YouTube / Instagram /
Facebook / TikTok Shorts. It runs on an 8 GB Windows laptop with 4 cores (sometimes a small GPU); AI can be Local
(Ollama / LM Studio / its own local model, Whisper via FFmpeg, ONNX Runtime), Paid (cloud LLM APIs with a per-video
USD budget) or Mixed, chosen per video. AI edits apply directly to the timeline with a recovery checkpoint and one
undo. It has an MCP server (docs/MCP.md) so Claude can drive it with commands.

BEFORE SEARCHING, READ (in C:\Users\User\VideoEditor; read with offsets, these are big):
- docs/DECISIONS.md (the owner's decisions; the Islamic content rules: no ordinary music in Islamic videos -
  nasheeds only, the recitation is protected and never cut or sped up, Quran text only from Tanzil; GPL; offline
  first).
- reports/source/plan_v2_content.py: the plan of 12 November - search "NEW_MODULES", "PHASE_C", "6.3", "6.4", "6.5",
  "6.6" to see what is already planned; reports/source/plan_repos.json and docs/research/REPOSITORIES.md: the
  repositories the 11 November research already found. Do NOT re-report those as new; you may report that a
  planned item has a better or newer option now.
- CAPABILITY_REGISTER.csv is 360 KB: do not read it whole; grep it for the keywords of your topic to see what is
  already built ("Automated-tested") or planned.
- `git log --oneline -60` shows what was built in the last days.

HOW TO RESEARCH
- Use web search and fetch pages (GitHub repos and their READMEs / release notes / licences / stars / last commit,
  official product pages and changelogs, papers, news articles, YouTube video pages and descriptions, X posts that
  search shows). Prefer 2025-2026 sources; give the date of each source. Use many searches; follow leads.
- For every recommendation give: what it is; why it matters for THIS owner (Bayans, Quran, Shorts, documentaries,
  Urdu / Arabic); whether Cutroom already has or plans it (cite the plan row / register id / commit) and the gap;
  licence (GPL-compatible? MIT / Apache / BSD / LGPL fine; non-commercial or research-only = say so plainly); the
  hardware it needs (does it run on an 8 GB, 4-core laptop on CPU, or with a 4-8 GB GPU, or only by cloud API with
  what price); effort (S < 1 day, M 1-5 days, L > 5 days of coding); confidence; source URLs.
- Be honest: say when something is hype, unverified, or unsuitable (licence, hardware, Islamic rules, privacy).
- Never download models or code, never install anything, never change any file in the repository. Never touch
  127.0.0.1:8735 or the owner's data folder. Never send the owner's name, email or project details to any service.

OUTPUT
Write your findings to the file named in your task (Markdown, plain simple English - the owner is not a native
speaker), structured as:
1. Top 10 recommendations for your topic, ranked by value to this owner divided by effort (a table: rank, item,
   gap in Cutroom, licence, hardware, effort, value).
2. Detailed findings (each with the fields above and sources).
3. What Cutroom does that is already ahead or on par (short).
4. Things to avoid, and why.
5. Open questions for the owner.
Aim for depth: 2 500-5 000 words. Then reply with a 200-word summary and the file path.
