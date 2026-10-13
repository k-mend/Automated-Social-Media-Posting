# Automated-Social-Media-Posting

Automated, engagement-aware LinkedIn posting agent.

> 📘 **New to this / setting it up for the first time?** Read **[GUIDE.md](GUIDE.md)**
> — a complete, beginner-friendly walkthrough covering LinkedIn developer apps,
> access tokens, scopes, your URN, Groq, Upstash, GitHub secrets, the schedule,
> replying to comments, images, and troubleshooting. This README is the quick
> reference; GUIDE.md explains everything from zero.

The agent pulls fresh AI/dev items (GitHub trending, arXiv, Hacker News),
writes an **original-angle** take on one of them with a Groq LLM, and publishes
it to LinkedIn — following LinkedIn's current reach rules rather than outdated
"viral" tactics.

## What it does differently (engagement strategy)

LinkedIn's algorithm in 2024–2025 suppresses low-effort, link-heavy, bait-style
posts. This agent is built around that reality:

- **Source link handling.** Ideally the link lives in the first *comment* so
  the post body stays link-free (LinkedIn rewards that with reach). But the
  comment API is partner-gated (Community Management access), so by **default
  the link is appended to the post body** (`LI_LINK_PLACEMENT=body`) — which
  always works. If you have Community Management access, set
  `LI_LINK_PLACEMENT=comment`.
- **Original angle, not rephrased headlines.** The prompt asks for a point of
  view, a tradeoff, or a caveat — plus a genuine question to invite comments
  (comments drive reach far more than likes).
- **Minimal hashtags.** Zero to two specific tags; no generic mega-tags.
- **One quality post per day** (down from two generic ones). You can switch to
  Tue/Wed/Thu-only for higher reach-per-post — see the workflow file.
- **Optional images.** Occasionally attaches an image (configurable) via the
  Images API — image/text posts outperform link posts.

> Honest expectation: automation removes the structural penalties and improves
> the writing, but sustained reach still needs *your* voice and manual
> engagement in the first hour (reply to every comment). Treat this as a strong
> baseline, not a growth autopilot.

## Setup

Install deps:

```bash
pip install -r linkedln/requirements.txt
```

Environment variables (`.env` locally, or CI secrets):

| Variable | Required | Purpose |
|---|---|---|
| `GROQ_API_KEY` | yes | LLM for drafting posts |
| `LI_ACCESS_TOKEN` | yes | LinkedIn OAuth token (scope `w_member_social`) |
| `LI_AUTHOR_URN` | yes | Your person URN (bare id or `urn:li:person:XXXX`) |
| `UPSTASH_REDIS_REST_URL` | no* | Dedup store (free, no card) |
| `UPSTASH_REDIS_REST_TOKEN` | no* | Dedup store token |
| `LI_CLIENT_ID` / `LI_CLIENT_SECRET` | only for `--auth` | OAuth flow |
| `LI_IMAGE_DIR` | no | Folder of images to occasionally attach |
| `LI_IMAGE_PROBABILITY` | no | 0.0–1.0 chance a post includes an image (default 0.35) |

\* Without Upstash the agent still runs but won't remember what it already posted.

Required OAuth scopes: `w_member_social` (post + comment + image), plus
`openid profile` for identity. These match the LinkedIn app's default scopes.

Get a token once locally:

```bash
python linkedln/linkedln.py --auth
```

## Running

```bash
python linkedln/linkedln.py --run-once      # one cycle (used by CI), adds jitter
python linkedln/linkedln.py --run-once --no-jitter   # immediate, no delay
python linkedln/linkedln.py --test          # one cycle immediately (no jitter)
python linkedln/linkedln.py                 # local daemon (daily schedule)
```

CI runs via `.github/workflows/post.yml` (GitHub Actions cron, daily). To change
the frequency or days, edit the `cron:` line in that file (it's commented with
options).

## Images (optional)

1. Commit a folder of your own or royalty-free images, e.g. `linkedln/images/`.
2. In the repo: **Settings → Secrets and variables → Actions → Variables**, set
   `LI_IMAGE_DIR=images` and optionally `LI_IMAGE_PROBABILITY=0.35`.
3. The agent randomly attaches one of those images to ~35% of posts.

Leave `LI_IMAGE_DIR` unset to stay text-only.

## How it works, end to end

Each run (`--run-once`) does this:

1. **Jitter** — sleeps a random 0–25 min so the post time varies day to day
   (skip with `--no-jitter`). Set in the `__main__` block of `linkedln.py`.
2. **Fetch** — pulls recent items from GitHub trending, arXiv, and Hacker News
   (`fetch_content` → `_fetch_github` / `_fetch_arxiv` / `_fetch_hackernews`).
3. **Dedup** — hashes each item's title and skips anything already posted,
   using Upstash Redis with a 90-day TTL (`has_been_posted` / `mark_as_posted`).
4. **Draft** — `curate_post` sends the item to Groq with the prompt in
   `_build_prompt`, then cleans the model output and **strips every URL from the
   body**. Returns `{body, url}`.
5. **Image (optional)** — `_pick_image` randomly decides (per `LI_IMAGE_PROBABILITY`)
   whether to attach an image from `LI_IMAGE_DIR`; `_upload_image` registers and
   uploads it, returning an `urn:li:image:...`.
6. **Post** — `_li_post` publishes the body (plus image if any) via
   `POST /rest/posts` and returns the new post's URN from the `x-restli-id`
   response header.
7. **Link in comment** — `_li_comment` posts `Source / read more: <link>` as the
   first comment via `POST /rest/socialActions/{postUrn}/comments`. This keeps
   the body link-free (the key reach fix).
8. **Mark posted** — records the item hash in Redis so it won't repeat.

Only `MAX_POSTS_PER_DAY` items (currently **1**) are published per run.

## What changed vs the old version, and why

If impressions were flat for months, these were the likely causes. Each fix is
listed with the reason so you can evaluate them later.

| Change | Before | Now | Why |
|---|---|---|---|
| Link placement | Link appended to post body | Link posted as first **comment** | Outbound links in the body are down-ranked ~50–70%. Biggest single fix. |
| Content style | "Viral" clickbait hooks + forced emoji | Original-angle take + genuine question | LinkedIn suppresses engagement-bait and rephrased headlines. |
| Hashtags | 2–3 generic (`#AI #MachineLearning`) | 0–2 specific, or none | Generic mega-tags read as spam and no longer drive reach. |
| Posts per run | 2 | 1 | Multiple mediocre posts/day trigger frequency down-ranking. |
| Timing | Fixed minute daily | Same slot **+ 0–25 min jitter** | Clockwork timing looks automated. |
| Images | None | Optional, occasional | Image/text posts out-reach link posts. |
| API | `/v2/posts` | Versioned `/rest` for post + comment + image | One consistent base; needed for the comment/image endpoints. |

**Cadence note:** the schedule stays **daily** (as it was). The improvement is
that each day now posts *one strong* post instead of *two generic* ones. If you
later want to test posting only Tue/Wed/Thu for higher reach-per-post, change
the `cron:` line in `.github/workflows/post.yml` (the alternative is written in
the comments there).

## Tuning knobs

- **Frequency / days** — `cron:` in `.github/workflows/post.yml`.
- **Posts per run** — `MAX_POSTS_PER_DAY` in `linkedln.py`.
- **Jitter window** — the `random.randint(0, 25 * 60)` line in `__main__`.
- **Image frequency** — `LI_IMAGE_PROBABILITY` (0.0–1.0).
- **Writing style** — `_build_prompt` (the rules the model follows) and the
  fallback examples in `_load_viral_patterns`. You can also drop a file named
  `viral_examples_linkedin.txt` next to the script with your own best posts as
  style examples — it's loaded automatically if present.

## First-run checklist

Do this once to confirm everything works before trusting the schedule:

1. Make sure these repo secrets exist (Settings → Secrets and variables →
   Actions): `GROQ_API_KEY`, `LI_ACCESS_TOKEN`, `LI_AUTHOR_URN`,
   and (recommended) `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`.
2. Go to the **Actions** tab → **LinkedIn Daily Post** → **Run workflow**
   (this is `workflow_dispatch`, runs immediately with jitter).
3. Open the run log and confirm you see, in order:
   `Posted to LinkedIn. ID: ...` then `Posted link comment on ...`.
   If an image was attached you'll also see `Image uploaded: urn:li:image:...`.
4. Check your LinkedIn profile: the post should have NO link in the body and the
   source link as the first comment.
5. If the comment step logs an error, it's almost always the token's
   `w_member_social` scope or an expired token — regenerate with
   `python linkedln/linkedln.py --auth`.

> Reminder: the automation gives you a clean, penalty-free baseline. The real
> reach multiplier is replying to comments within the first hour and
> occasionally adding your own experience to a post.

