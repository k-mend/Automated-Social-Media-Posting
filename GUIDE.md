# Complete Beginner's Guide

This guide assumes you know **nothing** about LinkedIn's developer tools, APIs,
tokens, or GitHub Actions. Read it top to bottom once. Every term is explained
the first time it appears. Take your time — you only set most of this up once.

---

## Table of contents

1. [What this project actually does](#1-what-this-project-actually-does)
2. [The big picture (how the pieces fit)](#2-the-big-picture-how-the-pieces-fit)
3. [Vocabulary — plain-English definitions](#3-vocabulary--plain-english-definitions)
4. [Step 1 — Create a LinkedIn Developer App](#4-step-1--create-a-linkedin-developer-app)
5. [Step 2 — Get your LinkedIn secrets (Client ID & Secret)](#5-step-2--get-your-linkedin-secrets-client-id--secret)
6. [Step 3 — Request the right permissions (scopes)](#6-step-3--request-the-right-permissions-scopes)
7. [Step 4 — Get your Access Token](#7-step-4--get-your-access-token)
8. [Step 5 — Find your Author URN](#8-step-5--find-your-author-urn)
9. [Step 6 — Get a free Groq API key (the AI writer)](#9-step-6--get-a-free-groq-api-key-the-ai-writer)
10. [Step 7 — Get a free Upstash Redis (the memory)](#10-step-7--get-a-free-upstash-redis-the-memory)
11. [Step 8 — Put the secrets into GitHub](#11-step-8--put-the-secrets-into-github)
12. [Step 9 — Test it once, safely](#12-step-9--test-it-once-safely)
13. [How the daily schedule works (and why it's fast now)](#13-how-the-daily-schedule-works-and-why-its-fast-now)
14. [Replying to comments](#14-replying-to-comments)
15. [Adding images](#15-adding-images)
16. [Tuning everything](#16-tuning-everything)
17. [Troubleshooting](#17-troubleshooting)
18. [Keeping your account safe](#18-keeping-your-account-safe)

---

## 1. What this project actually does

Once a day, a program ("the agent") runs automatically on GitHub's servers. It:

1. Looks at fresh tech news (GitHub trending repos, AI research on arXiv, and
   Hacker News).
2. Picks one item it hasn't used before.
3. Asks an AI (Groq) to write a short, original-sounding LinkedIn post about it.
4. Publishes that post to **your** LinkedIn profile.
5. Puts the source link in the **first comment** (not in the post itself — this
   is deliberate; links inside the post reduce how many people LinkedIn shows it to).

You don't have to turn your computer on. GitHub does it for you on a schedule.

---

## 2. The big picture (how the pieces fit)

```
   ┌─────────────┐   triggers daily    ┌────────────────────┐
   │ GitHub      │ ──────────────────▶ │  The agent script  │
   │ Actions     │   (the "cron")      │  linkedln.py       │
   │ (scheduler) │                     └─────────┬──────────┘
   └─────────────┘                               │
                                                 │ asks for text
                                                 ▼
                                        ┌────────────────────┐
                                        │ Groq  (free AI)    │  ← writes the post
                                        └─────────┬──────────┘
                                                  │
                        remembers what it posted  │  publishes
                                   ▼              ▼
                       ┌────────────────┐   ┌────────────────────┐
                       │ Upstash Redis  │   │ LinkedIn API       │ ← your profile
                       │ (free memory)  │   │ (posts + comments) │
                       └────────────────┘   └────────────────────┘
```

- **GitHub Actions** = a free robot that runs your script on a timer.
- **Groq** = a free AI service that writes the post text.
- **LinkedIn API** = the official doorway LinkedIn gives developers to post on
  your behalf. You unlock it with an **access token**.
- **Upstash Redis** = a tiny free online notebook where the agent writes down
  what it already posted, so it never repeats itself.

You need an account/key from each of these. The steps below walk you through all
of them.

---

## 3. Vocabulary — plain-English definitions

- **API** (Application Programming Interface): a way for one program to talk to
  another. LinkedIn's API lets your script create posts without you clicking buttons.
- **Developer App**: a registration on LinkedIn that says "this program is
  allowed to use the API." It gives you an ID and a secret.
- **Client ID / Client Secret**: like a username and password for your *app*
  (not your personal login). The secret must stay private.
- **Scope / Permission**: a specific thing your app is allowed to do, e.g.
  "create posts." You only get the scopes you request and are granted.
- **Access Token**: a long string of characters that proves your app is allowed
  to act for your account right now. Think of it as a temporary key. LinkedIn
  tokens last about **60 days**, then you make a new one.
- **URN** (Uniform Resource Name): LinkedIn's internal ID for a thing. Your
  personal URN looks like `urn:li:person:AbC123`. The agent needs it to know
  *whose* profile to post to.
- **Secret (in GitHub)**: a hidden value you store in your repository settings
  so the script can use it without the value ever appearing in your code.
- **Cron**: a line that means "run at this time." `14 6 * * *` means 06:14 UTC
  every day.

---

## 4. Step 1 — Create a LinkedIn Developer App

1. Go to **https://www.linkedin.com/developers/apps** and sign in with your
   normal LinkedIn account.
2. Click **Create app**.
3. Fill in:
   - **App name**: anything, e.g. "My Auto Poster".
   - **LinkedIn Page**: you need to associate the app with a LinkedIn **Company
     Page**. If you don't have one, click **Create a new LinkedIn Page** (it's
     free; a simple page about you or a project is fine).
   - **App logo**: upload any square image.
   - Accept the legal terms.
4. Click **Create app**.

> Why a Company Page? LinkedIn requires every developer app to be linked to a
> Page. It does **not** mean you post as the company — you'll still post to your
> personal profile. The Page is just an administrative requirement.

---

## 5. Step 2 — Get your LinkedIn secrets (Client ID & Secret)

1. Open your app, go to the **Auth** tab.
2. You'll see **Client ID** and **Primary Client Secret**. Copy both somewhere
   safe for now (you'll put them into GitHub later).
   - `LI_CLIENT_ID`  = Client ID
   - `LI_CLIENT_SECRET` = Primary Client Secret
3. On the same **Auth** tab, find **Authorized redirect URLs for your app** and
   add exactly:
   ```
   http://localhost:8765/callback
   ```
   This is where LinkedIn sends you back during the one-time login that creates
   your token (Step 4). Click **Update** to save.

> **Keep the Client Secret private.** Anyone with it can act as your app. Never
> paste it into chat, screenshots, or public code.

---

## 6. Step 3 — Request the right permissions (scopes)

1. In your app, go to the **Products** tab.
2. Request **"Share on LinkedIn"** and **"Sign In with LinkedIn using OpenID
   Connect"**. These are self-serve and usually approved instantly.
3. After they're added, the **Auth** tab → **OAuth 2.0 scopes** should list at
   least:
   - `w_member_social` — **create/modify/delete posts, comments, reactions**
     (this is the one that lets the agent post and comment). ✅ Required.
   - `openid`, `profile` — read your basic identity (name, photo). ✅ Required.
   - `email`, `r_profile_basicinfo`, `r_verify` may also appear — fine to have.

### Important truth about replying to comments

To **read** the comments on your posts (so the bot could reply to them
automatically), LinkedIn requires a scope called **`r_member_social`**. LinkedIn
only grants it to "select developers" and is **currently not accepting new
requests** for it.

So:

- ✅ The bot **can post** and **can reply** to a comment (writing needs only
  `w_member_social`).
- ❌ The bot **cannot automatically discover** which comments exist (reading
  needs `r_member_social`, which you don't have).

That's why auto-reply has two modes in this project — see
[section 14](#14-replying-to-comments). The **manual helper works today**; the
fully-automatic version is built but dormant until LinkedIn opens that scope.

---

## 7. Step 4 — Get your Access Token

The access token is the key the agent uses to post. You create it **once**, on
your own computer, with a helper built into the script.

**Prerequisites:** Python 3.11+ installed, and this repo downloaded.

1. Open a terminal in the project folder.
2. Install the dependencies:
   ```bash
   pip install -r linkedln/requirements.txt
   ```
3. Create a file named `.env` inside the `linkedln/` folder with your app
   secrets from Step 2:
   ```
   LI_CLIENT_ID=your_client_id_here
   LI_CLIENT_SECRET=your_client_secret_here
   ```
4. Run the auth helper:
   ```bash
   python linkedln/linkedln.py --auth
   ```
5. Your browser opens a LinkedIn consent screen. Click **Allow**.
6. The terminal prints:
   ```
   LI_ACCESS_TOKEN=AQV....(a very long string)
   ```
   Copy that whole token. This is your `LI_ACCESS_TOKEN`.

> Tokens expire in ~60 days. When posting suddenly stops working, just run
> `--auth` again to make a fresh token and update it in GitHub (Step 8).

---

## 8. Step 5 — Find your Author URN

The agent needs your personal URN so it knows whose profile to post to.

**Easiest way:** right after the `--auth` step, you can get it from the token.
Or use this one-liner (replace `YOUR_TOKEN`):

```bash
curl -s -H "Authorization: Bearer YOUR_TOKEN" \
  "https://api.linkedin.com/v2/userinfo"
```

Look for the `"sub"` field in the output — it's a value like `AbC123XyZ`. Your
URN is that value with a prefix:

```
LI_AUTHOR_URN=urn:li:person:AbC123XyZ
```

(The script also accepts just the bare `AbC123XyZ` — it adds the prefix for you.)

---

## 9. Step 6 — Get a free Groq API key (the AI writer)

Groq runs the AI model that writes your posts. It's free and needs no card.

1. Go to **https://console.groq.com** and sign up.
2. Open **API Keys** → **Create API Key**.
3. Copy the key (starts with `gsk_...`). This is your `GROQ_API_KEY`.

---

## 10. Step 7 — Get a free Upstash Redis (the memory)

Upstash gives the agent a tiny online memory so it never posts the same item
twice and only posts once per day. Free, no card.

1. Go to **https://upstash.com** and sign up.
2. **Create Database** → pick any region → **Create**.
3. On the database page, scroll to **REST API**. Copy:
   - **UPSTASH_REDIS_REST_URL** (looks like `https://xxxx.upstash.io`)
   - **UPSTASH_REDIS_REST_TOKEN** (a long string)

> If you skip Upstash the agent still posts, but it can't remember what it
> already posted. For the daily schedule, Upstash is strongly recommended.

---

## 11. Step 8 — Put the secrets into GitHub

Now the robot (GitHub Actions) needs all those keys. You store them as
**Secrets** so they stay hidden.

1. Go to your repo on GitHub → **Settings** → (left menu) **Secrets and
   variables** → **Actions**.
2. Click **New repository secret** and add each of these, one at a time
   (name on the left, value on the right):

   | Secret name | Value |
   |---|---|
   | `GROQ_API_KEY` | your Groq key (`gsk_...`) |
   | `LI_ACCESS_TOKEN` | the token from Step 4 (`AQV...`) |
   | `LI_AUTHOR_URN` | `urn:li:person:...` from Step 5 |
   | `UPSTASH_REDIS_REST_URL` | from Step 7 |
   | `UPSTASH_REDIS_REST_TOKEN` | from Step 7 |

3. (Optional, for images) Still under **Secrets and variables → Actions**, open
   the **Variables** tab (not Secrets) and add:
   - `LI_IMAGE_DIR` = `images`  (a folder you commit, see [section 15](#15-adding-images))
   - `LI_IMAGE_PROBABILITY` = `0.35`

> Secrets are write-only: after saving you can't read them back, only replace
> them. That's normal and safe.

---

## 12. Step 9 — Test it once, safely

Don't wait for the schedule — trigger it manually and watch it work.

1. On GitHub, go to the **Actions** tab.
2. Click **LinkedIn Daily Post** in the left list.
3. Click **Run workflow** → **Run workflow** (green button).
4. Click into the run that appears and open the **Run agent** step logs.
5. You want to see, in order:
   ```
   Posted to LinkedIn. ID: urn:li:share:....
   Posted link comment on urn:li:share:....
   ```
   (If an image was attached, also `Image uploaded: urn:li:image:...`.)
6. Open your LinkedIn profile. The new post should have **no link in the body**,
   and the **source link as the first comment**.

If you see an error, jump to [Troubleshooting](#17-troubleshooting).

---

## 13. How the daily schedule works (and why it's fast now)

The schedule lives in `.github/workflows/post.yml`:

```yaml
on:
  schedule:
    - cron: '14 6 * * *'   # 06:14 UTC = 09:14 EAT, once per day
```

### Why it used to take ~7 minutes (and why it doesn't now)

The old version slept for a random 0–25 minutes to vary the post time. But while
it slept, GitHub's machine was **running and being billed** against your free
Actions minutes — which are **shared across all your repos**, including BREME.
A single post could eat 7+ minutes for no reason.

**The fix:** we deleted the sleep. Timing still varies because GitHub's
scheduled jobs naturally start a few minutes late under load. Each run now
finishes in **well under a minute**. We also:

- Added **pip caching** so installing dependencies is near-instant after the
  first run.
- Added a **5-minute timeout** so a stuck run can never drain your minutes.
- Added a **"concurrency group"** so overlapping runs don't pile up.
- Kept a tiny **"keep schedule alive"** empty commit — GitHub disables scheduled
  workflows after 60 days with no commits, and this prevents that. (The workflow
  grants `contents: write` so this push is allowed.)

Nothing about *what* gets posted changed — only the wasted waiting time was removed.

### Safety net

The script also writes a "posted today" marker in Redis. If you ever manually
re-run the workflow on the same day, it sees the marker and skips, so you can't
accidentally double-post.

### Want fewer days?

To post only Tuesday/Wednesday/Thursday (often higher engagement), change the
cron line to:

```yaml
    - cron: '14 6 * * 2,3,4'
```

### Are "LinkedIn Daily Post" and "LinkedIn Reply To Comments" the same workflow?

**No — they are two separate workflows that do different jobs.** They look
similar because every workflow needs the same boilerplate (check out the code,
set up Python, install dependencies, load secrets). The parts that MATTER are
different:

| | **LinkedIn Daily Post** | **LinkedIn Reply To Comments** |
|---|---|---|
| File | `.github/workflows/post.yml` | `.github/workflows/reply.yml` |
| Command it runs | `python linkedln.py --run-once` | `python linkedln.py --reply-comments` |
| Code it triggers | `run_pipeline()` — writes & publishes a post | `reply_to_recent_comments()` — replies to comments |
| When it runs | **Daily** (cron) + manual button | **Manual button only** (schedule commented out) |
| Needs partner access? | No (posting works with your scopes) | Yes, to actually read/reply (see section 14) |

A **green checkmark on "Reply To Comments" does NOT mean it replied to anyone.**
With your current permissions it runs, finds no comments it's allowed to read,
and exits cleanly (green). That's expected — see section 14 for why. The real
work is done by **Daily Post**.

---

## 14. Replying to comments

There are **two** ways, because of the scope limitation explained in
[section 6](#6-step-3--request-the-right-permissions-scopes).

### A) Manual helper — works TODAY ✅

You copy a comment from LinkedIn and the agent drafts (and optionally posts) a
reply. Run on your computer:

```bash
# Draft only (safe — shows you the reply, posts nothing):
python linkedln/linkedln.py --assist-reply \
  --post-urn "urn:li:ugcPost:1234567890" \
  --comment-urn "urn:li:comment:(urn:li:ugcPost:1234567890,9876543210)" \
  --comment-text "Great point — how does this handle rate limits?"

# Add --post to actually publish the reply:
python linkedln/linkedln.py --assist-reply \
  --post-urn "urn:li:ugcPost:1234567890" \
  --comment-urn "urn:li:comment:(urn:li:ugcPost:1234567890,9876543210)" \
  --comment-text "Great point — how does this handle rate limits?" --post
```

How to find those URNs: open your post on LinkedIn, click the "..." menu on the
comment → **Copy link to comment**; the numbers in that link are the IDs. (This
is fiddly — honestly, for a handful of comments it's often easier to just reply
by hand. The helper is most useful for drafting a thoughtful reply quickly.)

### B) Fully automatic — built but dormant ⚠️

The code to scan your recent posts and auto-reply to new comments exists
(`--reply-comments` and the **LinkedIn Reply To Comments** workflow). But it
needs the restricted `r_member_social` scope to **read** comments, which LinkedIn
isn't granting right now. Until you have that scope, the automatic job will
simply find nothing and do nothing (it won't error or spam).

If you're ever granted `r_member_social`:
1. Open `.github/workflows/reply.yml`.
2. Uncomment the `schedule:` lines.
3. Done — the automatic replies start, no code changes needed.

> Honestly: manual replies in the first hour after posting are the single
> biggest thing you can do for reach. Even without automation, replying to every
> comment yourself beats any bot.

---

## 15. Adding images

Posts with an image tend to out-reach plain link posts. The agent can attach one
occasionally.

1. Create a folder `linkedln/images/` and put a few of your own or
   royalty-free images in it (`.jpg` or `.png`).
2. Commit and push them.
3. In GitHub → Settings → Secrets and variables → **Variables**, set:
   - `LI_IMAGE_DIR` = `images`
   - `LI_IMAGE_PROBABILITY` = `0.35` (≈ 35% of posts get an image; use `1.0`
     for always, `0` for never)

Leave `LI_IMAGE_DIR` empty/unset to stay text-only. The agent picks a random
image and attaches it; if upload fails for any reason it quietly posts text-only.

---

## 16. Tuning everything

| What you want to change | Where | How |
|---|---|---|
| How often it posts | `.github/workflows/post.yml` | edit the `cron:` line |
| Posts per run | `linkedln/linkedln.py` | `MAX_POSTS_PER_DAY` |
| Writing style / rules | `linkedln/linkedln.py` | `_build_prompt` method |
| Your own example posts | add file `linkedln/viral_examples_linkedin.txt` | it's auto-loaded as style guidance |
| How often images appear | GitHub Variables | `LI_IMAGE_PROBABILITY` |
| Where news comes from | `linkedln/linkedln.py` | `_fetch_github` / `_fetch_arxiv` / `_fetch_hackernews` |
| Reply tone | `linkedln/linkedln.py` | `_generate_reply` method |

---

## 17. Troubleshooting

**"LinkedIn API error 401" / "token expired"**
Your access token aged out (~60 days). Re-run `python linkedln/linkedln.py --auth`,
copy the new token, and update the `LI_ACCESS_TOKEN` secret in GitHub.

**"LinkedIn API error 426" / "NONEXISTENT_VERSION ... is not active"**
LinkedIn sunset the API version the code was using. Versions last ~12 months.
Fix: set a repo **Variable** named `LI_API_VERSION` to a current version
(e.g. `202609`) under Settings → Secrets and variables → Actions → Variables.
No code edit needed. Find the latest version at
https://learn.microsoft.com/linkedin/marketing/versioning (the "Latest Version"
box). This is the error that stopped posting in October 2026.

**"Comment API error 403: ACCESS_DENIED ... partnerApiSocialActions"**
Posting a comment via the API (used for link-in-comments AND auto-reply) needs
LinkedIn's **Community Management API**, which is partner-gated — not available
with the consumer "Share on LinkedIn" product. Your post still publishes fine;
only the comment step fails. **This is why the default puts the link in the post
body** (`LI_LINK_PLACEMENT=body`). Only set `LI_LINK_PLACEMENT=comment` if you've
been granted Community Management access. Nothing to fix otherwise — the link
goes in the body and the post works.

**"LinkedIn API error 403"**
Usually a missing scope. Confirm `w_member_social` is listed on your app's Auth
tab. If it's the auto-reply job failing to read comments, that's the expected
`r_member_social` limitation — use the manual helper instead.

**Nothing posts, logs say "Already posted today"**
The once-per-day guard is doing its job. It resets the next day. To force a post
for testing, you can temporarily clear the `li:postedday:*` key in Upstash, or
just wait.

**"Redis dedup DISABLED" warning**
Your Upstash secrets are missing or wrong. The agent still posts, but can't
remember history. Re-check `UPSTASH_REDIS_REST_URL` and `UPSTASH_REDIS_REST_TOKEN`.

**The workflow is "disabled" on GitHub**
Scheduled workflows auto-disable after 60 days of no commits. The "keep schedule
alive" step prevents this; if it still happens, open the Actions tab and click
**Enable workflow**.

**It posted twice**
Only possible if Redis is off (no day-guard). Add your Upstash secrets.

**The post text looks like AI reasoning / has weird prefixes**
The cleaning logic strips most of this, but models vary. Tweak `_build_prompt`
to be stricter, or lower the `temperature` in `curate_post`.

---

## 18. Keeping your account safe

- **Never commit your `.env` file or tokens.** The `.gitignore` already excludes
  `.env`. Secrets belong only in GitHub's Secrets settings.
- **Don't over-post.** One quality post a day is the sweet spot. Rapid automated
  posting can look spammy to LinkedIn and risk your account.
- **Keep a human in the loop.** Read your posts occasionally; reply to comments
  yourself. Automation is a helper, not a replacement for being present.
- **Rotate your token** if you ever suspect it leaked (run `--auth` again — the
  old token keeps working until it expires, but a new one is issued).

---

That's everything. Set it up once, test it manually, then let it run. When you
have time, skim [section 2](#2-the-big-picture-how-the-pieces-fit) and
[section 13](#13-how-the-daily-schedule-works-and-why-its-fast-now) again —
those two explain the whole system.
