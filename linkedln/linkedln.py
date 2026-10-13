"""
linkedln.py — Automated LinkedIn AI content agent (Render Cron + Upstash Redis)
────────────────────────────────────────────────────────────────────────────────
Requires:
    pip install requests feedparser schedule groq python-dotenv

Env vars (.env locally, Render Dashboard in production):
    GROQ_API_KEY
    LI_ACCESS_TOKEN
    LI_AUTHOR_URN           — bare numeric ID or full urn:li:person:XXXX
    LI_CLIENT_ID            — only needed for --auth
    LI_CLIENT_SECRET        — only needed for --auth
    UPSTASH_REDIS_REST_URL  — from upstash.com (free, no card)
    UPSTASH_REDIS_REST_TOKEN
    LI_IMAGE_DIR            — optional: folder of images to occasionally attach
    LI_IMAGE_PROBABILITY    — optional: 0.0–1.0 chance a post includes an image

─── UPSTASH SETUP (one-time, free) ──────────────────────────────────────────
1. Go to https://upstash.com → Create account (no card needed)
2. Create a Redis database → copy REST URL + REST Token
3. Paste both into your .env / Render environment variables
─────────────────────────────────────────────────────────────────────────────

─── RENDER DEPLOY ───────────────────────────────────────────────────────────
1. Push this file + requirements.txt to GitHub
2. Render Dashboard → New → Cron Job
3. Build command:  pip install -r requirements.txt
4. Run command:    python linkedln.py --run-once
5. Schedule:       0 9 * * *   (09:00 UTC daily)
6. Add all env vars in Render → Environment tab
─────────────────────────────────────────────────────────────────────────────
"""

import os
import sys
import json
import time
import random
import hashlib
import logging
import feedparser
import requests
import schedule
import webbrowser
import http.server
import urllib.parse
import re
from pathlib import Path
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler("agent_linkedin.log"),
        logging.StreamHandler(),
    ],
)
log = logging.getLogger(__name__)

# ── Constants ─────────────────────────────────────────────────────────────────
# One high-quality post per day. On LinkedIn, cadence beyond ~1/day of
# non-original content triggers frequency down-ranking. Quality > quantity.
MAX_POSTS_PER_DAY  = 1
LI_POST_CHAR_LIMIT = 3000
BODY_CHAR_LIMIT    = 2800
COMMENT_CHAR_LIMIT = 1250          # LinkedIn comment hard limit
VIRAL_EXAMPLES     = Path("viral_examples_linkedin.txt")
POSTING_QUEUE      = Path("queue_linkedin.json")

# LinkedIn versioned REST API (used for posts, comments, and image upload so
# everything shares one base + version header).
#
# ⚠️ LinkedIn requires a version header in "YYYYMM" format and REJECTS versions
# that have been sunset (error 426 NONEXISTENT_VERSION). Versions are supported
# ~12 months. If posting starts failing with a 426 error, bump this to a current
# version — see https://learn.microsoft.com/linkedin/marketing/versioning
# (the page lists the "Latest Version"). As of 2026-09 the latest is 202609.
LI_REST_BASE       = "https://api.linkedin.com/rest"
LI_API_VERSION     = os.getenv("LI_API_VERSION", "").strip() or "202609"
REDIS_KEY_TTL      = 7_776_000     # 90 days in seconds

# ── Where to put the source link ───────────────────────────────────────────
# Ideally the link goes in the FIRST COMMENT (keeps the post body link-free,
# which LinkedIn rewards with more reach). BUT creating comments via the API
# uses the Social Actions endpoint, which is part of LinkedIn's **Community
# Management API** — a PARTNER-GATED product. With the consumer "Share on
# LinkedIn" product (scope w_member_social) that call returns:
#     403 ACCESS_DENIED: partnerApiSocialActions.CREATE
# i.e. the comment silently fails and the post ends up with NO link at all.
#
# So the DEFAULT is "body": the link is appended to the post itself, which
# always works. If you are ever granted Community Management access, set
# LI_LINK_PLACEMENT=comment to get the better link-free body behaviour.
#   LI_LINK_PLACEMENT = body     (default, works for everyone)
#                     = comment  (needs Community Management partner access)
LINK_PLACEMENT = (os.getenv("LI_LINK_PLACEMENT", "").strip().lower() or "body")

# Optional image attachment. When enabled, the agent will attach a locally
# available image to a post "once in a while" (see IMAGE_POST_PROBABILITY).
# Set LI_IMAGE_DIR to a folder of royalty-free/own images; a random one is
# chosen. If the folder is empty or unset, posts stay text-only (which still
# performs well). Env toggles:
#     LI_IMAGE_DIR            — folder containing .jpg/.png images (optional)
#     LI_IMAGE_PROBABILITY    — 0.0–1.0, chance a given post includes an image
IMAGE_DIR             = os.getenv("LI_IMAGE_DIR", "").strip()
try:
    IMAGE_POST_PROBABILITY = float(os.getenv("LI_IMAGE_PROBABILITY", "0.35"))
except ValueError:
    IMAGE_POST_PROBABILITY = 0.35


# ── Upstash Redis — zero-dependency REST client ───────────────────────────────
class UpstashRedis:
    """
    Talks to Upstash via their HTTP REST API.
    No extra packages needed — just requests (already a dependency).
    Falls back silently if env vars are missing (local dev without Redis).
    """
    def __init__(self):
        self.url   = os.getenv("UPSTASH_REDIS_REST_URL", "").rstrip("/")
        self.token = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
        self.ok    = bool(self.url and self.token)
        if not self.ok:
            log.warning("Upstash Redis not configured — dedup disabled. "
                        "Set UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN.")

    def _call(self, *cmd_parts) -> dict:
        """Execute a Redis command via the REST pipeline endpoint."""
        url = f"{self.url}/{'/'.join(urllib.parse.quote(str(p), safe='') for p in cmd_parts)}"
        r   = requests.get(
            url,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=5,
        )
        r.raise_for_status()
        return r.json()

    def exists(self, key: str) -> bool:
        if not self.ok:
            return False
        try:
            return self._call("EXISTS", key).get("result", 0) == 1
        except Exception as e:
            log.error("Redis EXISTS error: %s", e)
            return False

    def set_with_ttl(self, key: str, value: str = "1"):
        """SET key value EX ttl — expires after REDIS_KEY_TTL seconds."""
        if not self.ok:
            return
        try:
            self._call("SET", key, value, "EX", REDIS_KEY_TTL)
        except Exception as e:
            log.error("Redis SET error: %s", e)


# Module-level Redis client (initialised once)
redis = UpstashRedis()


# ── Dedup helpers ─────────────────────────────────────────────────────────────
def _content_hash(text: str) -> str:
    return hashlib.md5(text.encode()).hexdigest()

def has_been_posted(h: str) -> bool:
    return redis.exists(f"li:posted:{h}")

def mark_as_posted(h: str):
    redis.set_with_ttl(f"li:posted:{h}")


# ── URN normaliser ─────────────────────────────────────────────────────────────
def _normalise_urn(raw: str) -> str:
    """
    Accepts any format and returns the confirmed-working urn:li:person: format.
    Confirmed working: urn:li:person:Zb9EXzHhi0 (from your successful test run).
    """
    clean = raw.strip().split(":")[-1]   # handles bare ID, urn:li:person:X, urn:li:member:X
    return f"urn:li:person:{clean}"


# ── Viral patterns (loaded once at startup) ───────────────────────────────────
def _load_viral_patterns() -> str:
    try:
        return VIRAL_EXAMPLES.read_text(encoding="utf-8")[-3000:]
    except FileNotFoundError:
        return """Example strong LinkedIn posts (original angle, no clickbait, no body links):

I spent a week migrating a service to the new context-caching API.
The docs sell it as a cost play. That's not where the value was.

The real win: our prompts got *smaller* because we stopped re-sending
context we'd already paid to process. Latency dropped more than the bill did.

If you're evaluating it purely on token cost, you're measuring the wrong thing.
What's the first thing you check when a new API promises savings?

---

Everyone's reposting the headline that this repo "cuts GPU cost 70%."
I pulled it down and ran it on a real workload. Here's the honest version:

- The 70% holds for small LoRA ranks. At higher ranks it's closer to 30%.
- Setup assumes you already have a clean eval harness. Most teams don't.
- The real bottleneck was never training cost — it was data quality.

Useful tool. Just not a silver bullet. Curious if anyone's seen the high-rank numbers hold up?
"""

VIRAL_PATTERNS = _load_viral_patterns()


# ── LinkedIn OAuth2 token helper ──────────────────────────────────────────────
class LinkedInAuth:
    """Run once locally: python linkedln.py --auth"""
    AUTH_URL  = "https://www.linkedin.com/oauth/v2/authorization"
    TOKEN_URL = "https://www.linkedin.com/oauth/v2/accessToken"
    REDIRECT  = "http://localhost:8765/callback"
    SCOPE     = "w_member_social profile openid"

    def __init__(self):
        self.client_id     = os.getenv("LI_CLIENT_ID")
        self.client_secret = os.getenv("LI_CLIENT_SECRET")
        if not self.client_id or not self.client_secret:
            raise EnvironmentError("Set LI_CLIENT_ID and LI_CLIENT_SECRET in .env to run --auth.")

    def run(self):
        code_holder = {}

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                log.info("Auth callback received. Path: %s", self.path)
                parsed = urllib.parse.urlparse(self.path)
                qs     = urllib.parse.parse_qs(parsed.query)
                code_holder["code"] = qs.get("code", [None])[0]
                error = qs.get("error", [None])[0]
                if error:
                    log.error("LinkedIn error: %s — %s",
                              error, qs.get("error_description", [""])[0])
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"<h2>Auth complete. You can close this tab.</h2>")
            def log_message(self, *args): pass

        class ReusableTCPServer(http.server.HTTPServer):
            allow_reuse_address = True

        srv = ReusableTCPServer(("localhost", 8765), Handler)
        log.info("Local auth server listening on port 8765.")

        params = {
            "response_type": "code",
            "client_id":     self.client_id,
            "redirect_uri":  self.REDIRECT,
            "scope":         self.SCOPE,
            "state":         "li_auth",
        }
        auth_url = f"{self.AUTH_URL}?{urllib.parse.urlencode(params)}"
        webbrowser.open(auth_url)
        print("\n" + "=" * 60)
        print("If browser didn't open, paste this URL manually:")
        print(auth_url)
        print("=" * 60 + "\n")
        log.info("Waiting for callback on http://localhost:8765/callback ...")

        srv.timeout = 120
        srv.handle_request()

        code = code_holder.get("code")
        if not code:
            raise RuntimeError(
                "No auth code received. Checklist:\n"
                "  1. Did you click Allow on the LinkedIn consent screen?\n"
                "  2. Is http://localhost:8765/callback registered in your app?\n"
                "  3. Check port conflict: sudo lsof -i :8765\n"
                "  4. Try the URL above in a private/incognito window."
            )

        resp = requests.post(self.TOKEN_URL, data={
            "grant_type":    "authorization_code",
            "code":          code,
            "redirect_uri":  self.REDIRECT,
            "client_id":     self.client_id,
            "client_secret": self.client_secret,
        })
        resp.raise_for_status()
        token = resp.json()["access_token"]

        print("\n✅ LinkedIn Auth complete!")
        print("\nAdd this to your .env / Render environment variables:")
        print(f"LI_ACCESS_TOKEN={token}")
        print("\nLI_AUTHOR_URN stays the same. Token valid ~60 days.")


# ── Main agent ────────────────────────────────────────────────────────────────
class ViralLinkedInAgent:

    def __init__(self):
        # ── Groq ──────────────────────────────────────────────────────────────
        groq_key = os.getenv("GROQ_API_KEY")
        if not groq_key:
            raise EnvironmentError("GROQ_API_KEY not set.")
        self.groq = Groq(api_key=groq_key)

        # ── LinkedIn ───────────────────────────────────────────────────────────
        self.li_token = os.getenv("LI_ACCESS_TOKEN")
        raw_urn       = os.getenv("LI_AUTHOR_URN")
        if not self.li_token or not raw_urn:
            raise EnvironmentError(
                "LI_ACCESS_TOKEN and LI_AUTHOR_URN must be set.\n"
                "Run: python linkedln.py --auth"
            )
        self.li_author = _normalise_urn(raw_urn)
        log.info("ViralLinkedInAgent ready. Author URN: %s", self.li_author)
        log.info("Redis dedup: %s", "enabled" if redis.ok else "DISABLED (no Upstash config)")

    # ── Content fetching ───────────────────────────────────────────────────────
    def _fetch_github(self) -> list[dict]:
        try:
            r = requests.get(
                "https://api.github.com/search/repositories"
                "?q=stars:>500+language:python&sort=updated&order=desc",
                headers={"Accept": "application/vnd.github.v3+json"}, timeout=6,
            )
            r.raise_for_status()
            return [
                {"title": i["name"], "description": i.get("description") or "No description", "url": i["html_url"]}
                for i in r.json().get("items", [])[:3]
            ]
        except Exception as e:
            log.warning("GitHub fetch failed: %s", e)
            return []

    def _fetch_arxiv(self) -> list[dict]:
        try:
            feed = feedparser.parse(
                "http://export.arxiv.org/api/query"
                "?search_query=cat:cs.LG+OR+cat:cs.AI+OR+cat:cs.CL"
                "&max_results=5&sortBy=submittedDate&sortOrder=descending"
            )
            return [
                {"title": e.title, "description": (e.summary[:300] + "…"), "url": e.link}
                for e in feed.entries
            ]
        except Exception as e:
            log.warning("arXiv fetch failed: %s", e)
            return []

    def _fetch_hackernews(self) -> list[dict]:
        results = []
        keywords = {"ai", "llm", "gpt", "machine learning", "deep learning",
                    "neural", "openai", "anthropic", "deepseek"}
        try:
            ids = requests.get(
                "https://hacker-news.firebaseio.com/v0/topstories.json", timeout=5
            ).json()[:40]
            for sid in ids:
                if len(results) >= 3:
                    break
                try:
                    s = requests.get(
                        f"https://hacker-news.firebaseio.com/v0/item/{sid}.json", timeout=3
                    ).json()
                    title = s.get("title", "")
                    if any(kw in title.lower() for kw in keywords):
                        results.append({
                            "title":       title,
                            "description": "Trending on Hacker News",
                            "url":         s.get("url", f"https://news.ycombinator.com/item?id={sid}"),
                        })
                except Exception:
                    continue
        except Exception as e:
            log.warning("HN fetch failed: %s", e)
        return results

    def fetch_content(self) -> list[dict]:
        raw   = self._fetch_github() + self._fetch_arxiv() + self._fetch_hackernews()
        fresh = []
        for item in raw:
            h = _content_hash(item["title"])
            if not has_been_posted(h):
                fresh.append({**item, "hash": h})
        log.info("Fetched %d items, %d new after Redis dedup.", len(raw), len(fresh))
        return fresh

    # ── Link shortening ────────────────────────────────────────────────────────
    @staticmethod
    def shorten_link(url: str) -> str:
        if not url:
            return ""
        try:
            r = requests.get(
                f"https://tinyurl.com/api-create.php?url={urllib.parse.quote(url, safe=':/')}",
                timeout=4,
            )
            short = r.text.strip()
            return short if short.startswith("http") else url
        except Exception:
            return url

    # ── Post generation ────────────────────────────────────────────────────────
    def _build_prompt(self, item: dict) -> str:
        return f"""You are helping a software/ML practitioner write ONE authentic LinkedIn post
reacting to a piece of tech news. The goal is reach through genuine insight —
NOT clickbait. LinkedIn's algorithm suppresses engagement-bait, generic
rephrased headlines, and posts that feel automated. Write like a real engineer
sharing a considered take.

SOURCE ITEM (your starting point, NOT the whole post):
TITLE: {item['title']}
DESCRIPTION: {item['description']}

EXAMPLES OF THE TONE AND STRUCTURE WE WANT:
{VIRAL_PATTERNS}

WRITE A POST THAT:
1. Opens with a specific, human hook — a point of view, a surprising detail,
   or a small observation. NOT "This repo just..." or "Stop doing X". NOT a
   question as the very first line.
2. Adds an ORIGINAL ANGLE: what does this actually mean for a practitioner?
   a tradeoff, a caveat, a "here's what the headline misses", or a lesson.
   It is good to be mildly skeptical or nuanced — that reads as authentic.
3. Is concrete. Prefer specifics (numbers, a scenario, a gotcha) over hype.
4. Uses short lines and blank lines between thoughts for mobile readability.
5. Ends with ONE genuine question to the reader to invite comments
   (comments drive reach far more than likes).

HARD RULES:
- Do NOT put any URL or link in the post. The source link goes in a comment.
  You may write a short line like "Link to the source in the comments." if natural.
- At most ONE emoji in the whole post, and only if it genuinely fits. None is fine.
- Hashtags: either NONE, or at most TWO specific, relevant ones on the final
  line (e.g. #LLMOps #RAG). Never generic mega-tags like #AI #Tech #Innovation.
- No "I'm thrilled/humbled/excited to share", no fake-vulnerability openers,
  no "Agree?" bait, no listicle padding.
- Keep it under {BODY_CHAR_LIMIT} characters. Shorter and sharper is better —
  aim for 60–150 words.

OUTPUT ONLY THE POST TEXT. No commentary, no quotes, no markdown fences."""

    def curate_post(self, item: dict) -> dict | None:
        """
        Returns {"body": <post text, no link>, "url": <source url>} or None.
        The URL is deliberately kept OUT of the body — it is posted as the
        first comment to avoid LinkedIn's outbound-link reach penalty.
        """
        try:
            resp = self.groq.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a thoughtful software/ML practitioner writing in your own voice. "
                            "Output ONLY the final raw LinkedIn post, nothing else. "
                            "Do NOT use thinking blocks, reasoning steps, preambles, introductions, markdown fences, or any meta-commentary. "
                            "The first character of your output must be the first character of the LinkedIn post."
                        ),
                    },
                    {"role": "user", "content": self._build_prompt(item)},
                ],
                max_tokens=1500,
                temperature=0.75,
            )

            raw_content = resp.choices[0].message.content.strip()

            # 1. Strip ALL XML-style thinking/reasoning tags (handles <think>, </think>, variations)
            raw_content = re.sub(r"</?(?:think|thought|reasoning|analysis)[^>]*>", "", raw_content, flags=re.IGNORECASE).strip()

            # 2. Split on "Thinking Process:", "Here's a thinking process:", etc. and take ONLY the post
            thinking_markers = [
                "Thinking Process:",
                "thinking process:",
                "Here's a thinking process:",
                "here's a thinking process:",
                "Let me think about this:",
                "Reasoning:",
                "Analysis:",
            ]
            for marker in thinking_markers:
                if marker in raw_content:
                    # Take everything BEFORE the marker (the actual post)
                    raw_content = raw_content.split(marker)[0].strip()
                    break

            # 3. Remove conversational intros ("Here is your post:", "Sure, here's...", etc.)
            raw_content = re.sub(
                r"^(Here is|Here's|Sure|Certainly|Alright|Okay|OK|Let me write|I'll write|Here's your).*?:\s*",
                "",
                raw_content,
                flags=re.IGNORECASE
            ).strip()

            # 4. Remove any remaining lines that look like reasoning
            lines = []
            for line in raw_content.splitlines():
                stripped = line.strip()
                if stripped and not (
                    stripped[0].isdigit() and "." in stripped[:3] and any(
                        keyword in line.lower() for keyword in ["deconstruct", "analyze", "key insight", "pattern"]
                    )
                ):
                    lines.append(line)
            raw_content = "\n".join(lines).strip()

            # 5. Strip ANY URL from the body — the link belongs in the comment,
            #    not the post (outbound links in the body suppress reach).
            body = "\n".join(
                line for line in raw_content.splitlines()
                if not re.search(r"https?://", line)
            ).strip()

            # 6. Enforce the body character limit.
            if len(body) > BODY_CHAR_LIMIT:
                body = body[:BODY_CHAR_LIMIT].rsplit("\n", 1)[0] + "…"

            if not body:
                log.warning("Model returned empty body for '%s'.", item["title"])
                return None

            return {"body": body, "url": item.get("url", "")}

        except Exception as e:
            log.error("Post generation failed for '%s': %s", item["title"], e)
            raise RuntimeError(f"Groq API generation failed: {e}")

    # ── LinkedIn API posting ───────────────────────────────────────────────────
    def _li_headers(self) -> dict:
        return {
            "Authorization":             f"Bearer {self.li_token}",
            "Content-Type":              "application/json",
            "X-Restli-Protocol-Version": "2.0.0",
            "LinkedIn-Version":          LI_API_VERSION,
        }

    def _pick_image(self) -> str | None:
        """Randomly decide whether to attach an image and, if so, pick one."""
        if not IMAGE_DIR:
            return None
        try:
            folder = Path(IMAGE_DIR)
            if not folder.is_dir():
                return None
            candidates = [
                p for p in folder.iterdir()
                if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif"}
            ]
            if not candidates:
                return None
            if random.random() > IMAGE_POST_PROBABILITY:
                return None   # this post stays text-only
            return str(random.choice(candidates))
        except Exception as e:
            log.warning("Image selection failed: %s", e)
            return None

    def _upload_image(self, image_path: str) -> str | None:
        """
        Register + upload an image via the Images API.
        Returns the image URN (urn:li:image:...) to reference in a post,
        or None on failure (post then falls back to text-only).
        """
        try:
            # 1. Initialize the upload to get a signed upload URL + image URN.
            init = requests.post(
                f"{LI_REST_BASE}/images?action=initializeUpload",
                headers=self._li_headers(),
                json={"initializeUploadRequest": {"owner": self.li_author}},
                timeout=10,
            )
            if init.status_code not in (200, 201):
                log.error("Image initializeUpload failed %d: %s",
                          init.status_code, init.text[:300])
                return None
            value      = init.json().get("value", {})
            upload_url = value.get("uploadUrl")
            image_urn  = value.get("image")
            if not upload_url or not image_urn:
                log.error("Image init response missing uploadUrl/image: %s", value)
                return None

            # 2. PUT the raw bytes to the signed upload URL.
            with open(image_path, "rb") as fh:
                data = fh.read()
            put = requests.put(
                upload_url,
                headers={"Authorization": f"Bearer {self.li_token}"},
                data=data,
                timeout=30,
            )
            if put.status_code not in (200, 201):
                log.error("Image byte upload failed %d: %s",
                          put.status_code, put.text[:200])
                return None

            log.info("Image uploaded: %s", image_urn)
            return image_urn
        except Exception as e:
            log.error("Image upload error: %s", e)
            return None

    def _li_post(self, text: str, image_urn: str | None = None,
                 image_alt: str = "") -> str | None:
        """
        Create a post. Returns the post URN (from x-restli-id) on success so a
        follow-up comment can be attached, or None on failure.
        """
        payload = {
            "author":      self.li_author,
            "commentary":  text,
            "visibility":  "PUBLIC",
            "distribution": {
                "feedDistribution":               "MAIN_FEED",
                "targetEntities":                 [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState":            "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }

        # Attach image content if we have one.
        if image_urn:
            payload["content"] = {
                "media": {
                    "id":    image_urn,
                    "altText": (image_alt or "Illustrative image")[:4000],
                }
            }

        try:
            r = requests.post(
                f"{LI_REST_BASE}/posts",
                headers=self._li_headers(),
                json=payload, timeout=15,
            )
            if r.status_code in (200, 201):
                post_id = r.headers.get("x-restli-id")
                log.info("Posted to LinkedIn. ID: %s", post_id)
                return post_id or "unknown"

            log.error("LinkedIn API error %d: %s", r.status_code, r.text[:300])
            raise RuntimeError(f"LinkedIn API error {r.status_code}: {r.text[:300]}")

        except Exception as e:
            log.error("LinkedIn request failed: %s", e)
            raise RuntimeError(f"LinkedIn request failed: {e}")

    def _li_comment(self, post_urn: str, text: str) -> bool:
        """
        Post a first comment on the given post URN. Used to place the source
        link in the comments (keeps the body link-free for better reach).
        """
        if not post_urn or post_urn == "unknown":
            log.warning("No post URN available; skipping comment.")
            return False

        text = text[:COMMENT_CHAR_LIMIT]
        encoded_urn = urllib.parse.quote(post_urn, safe="")
        payload = {
            "actor":   self.li_author,
            "object":  post_urn,
            "message": {"text": text},
        }
        try:
            r = requests.post(
                f"{LI_REST_BASE}/socialActions/{encoded_urn}/comments",
                headers=self._li_headers(),
                json=payload, timeout=10,
            )
            if r.status_code in (200, 201):
                log.info("Posted link comment on %s", post_urn)
                return True
            log.error("Comment API error %d: %s", r.status_code, r.text[:300])
            return False
        except Exception as e:
            log.error("Comment request failed: %s", e)
            return False

    # ── Replying to comments ────────────────────────────────────────────────
    #
    # IMPORTANT SCOPE NOTE:
    #   • POSTING a reply only needs `w_member_social` (which you have).
    #   • READING the comments on your post needs `r_member_social`, which
    #     LinkedIn restricts to "select developers only" and is currently
    #     closed to new requests. So the FULLY AUTOMATIC path below
    #     (`reply_to_recent_comments`) will not work until/unless you are
    #     granted that scope — it is written and guarded so it's ready if you
    #     ever get access, but it is OFF by default.
    #   • The MANUAL helper (`assist_reply`) works TODAY with only
    #     `w_member_social`: you paste a post URN + the comment text, it drafts
    #     a reply and (optionally) posts it. A human in the loop is also better
    #     for the algorithm than blanket auto-replies.

    def _generate_reply(self, post_excerpt: str, comment_text: str) -> str | None:
        """Draft a short, warm, on-topic reply to a comment using Groq."""
        prompt = f"""Someone commented on my LinkedIn post. Write a short, genuine reply.

MY POST (excerpt):
{post_excerpt[:600]}

THEIR COMMENT:
{comment_text[:600]}

REPLY RULES:
- 1–3 sentences, warm and specific — react to what THEY actually said.
- Sound like a real person, not a brand. No corporate filler.
- If they asked a question, answer it briefly and honestly.
- End by inviting more conversation ONLY if it feels natural (not forced).
- No hashtags. At most one emoji, and only if it fits. Plain text only.

OUTPUT ONLY THE REPLY TEXT."""
        try:
            resp = self.groq.chat.completions.create(
                model="openai/gpt-oss-120b",
                messages=[
                    {"role": "system", "content":
                        "You write brief, authentic LinkedIn comment replies in a real "
                        "person's voice. Output ONLY the reply text, nothing else."},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=400,
                temperature=0.7,
            )
            reply = resp.choices[0].message.content.strip()
            reply = re.sub(r"</?(?:think|thought|reasoning|analysis)[^>]*>", "", reply,
                           flags=re.IGNORECASE).strip()
            reply = reply.strip('"').strip()
            return reply[:COMMENT_CHAR_LIMIT] if reply else None
        except Exception as e:
            log.error("Reply generation failed: %s", e)
            return None

    def _reply_to_comment(self, post_urn: str, parent_comment_urn: str,
                          text: str) -> bool:
        """
        Post a nested reply under an existing comment.
        `parent_comment_urn` is the composite URN of the comment being replied
        to, e.g. urn:li:comment:(urn:li:ugcPost:123,456). Needs w_member_social.
        """
        text = text[:COMMENT_CHAR_LIMIT]
        encoded_urn = urllib.parse.quote(post_urn, safe="")
        payload = {
            "actor":         self.li_author,
            "object":        post_urn,
            "message":       {"text": text},
            "parentComment": parent_comment_urn,
        }
        try:
            r = requests.post(
                f"{LI_REST_BASE}/socialActions/{encoded_urn}/comments",
                headers=self._li_headers(),
                json=payload, timeout=10,
            )
            if r.status_code in (200, 201):
                log.info("Replied to comment %s", parent_comment_urn)
                return True
            log.error("Reply API error %d: %s", r.status_code, r.text[:300])
            return False
        except Exception as e:
            log.error("Reply request failed: %s", e)
            return False

    def _list_comments(self, post_urn: str) -> list[dict]:
        """
        List first-level comments on a post.
        REQUIRES the restricted `r_member_social` scope. With only
        `w_member_social` this returns [] (LinkedIn responds 403).
        """
        encoded_urn = urllib.parse.quote(post_urn, safe="")
        try:
            r = requests.get(
                f"{LI_REST_BASE}/socialActions/{encoded_urn}/comments",
                headers=self._li_headers(), timeout=10,
            )
            if r.status_code == 403:
                log.warning("Reading comments needs the restricted r_member_social "
                            "scope — not available. Skipping auto-reply.")
                return []
            if r.status_code not in (200, 201):
                log.error("List comments error %d: %s", r.status_code, r.text[:200])
                return []
            return r.json().get("elements", [])
        except Exception as e:
            log.error("List comments failed: %s", e)
            return []

    def reply_to_recent_comments(self, post_urns: list[str] | None = None) -> int:
        """
        AUTOMATIC auto-reply. Reads comments on the given post URNs (or, if
        none given, posts whose URNs we stored in Redis), drafts a reply to any
        we haven't replied to yet, and posts it. De-dups via Redis so we never
        reply to the same comment twice.

        ⚠️ Needs the restricted r_member_social scope to READ comments. Without
        it, `_list_comments` returns [] and this safely does nothing.
        """
        replied = 0
        urns = post_urns or self._recent_post_urns()
        if not urns:
            log.info("No post URNs available to scan for comments.")
            return 0

        for post_urn in urns:
            for c in self._list_comments(post_urn):
                comment_urn = c.get("commentUrn") or c.get("id")
                comment_text = (c.get("message") or {}).get("text", "")
                actor = c.get("actor", "")
                if not comment_urn or not comment_text:
                    continue
                # Never reply to our own comments (e.g. the link comment).
                if actor and actor == self.li_author:
                    continue
                dedup_key = f"li:replied:{_content_hash(str(comment_urn))}"
                if redis.exists(dedup_key):
                    continue
                reply = self._generate_reply(post_urn, comment_text)
                if reply and self._reply_to_comment(post_urn, comment_urn, reply):
                    redis.set_with_ttl(dedup_key)
                    replied += 1
                    time.sleep(3)
        log.info("Auto-reply complete. Replied to %d comment(s).", replied)
        return replied

    def _recent_post_urns(self) -> list[str]:
        """
        Return post URNs we published recently (stored in Redis under
        li:recentpost:*). Used by auto-reply when no URNs are passed in.
        """
        # Upstash REST supports KEYS via the pipeline; keep it simple and
        # best-effort. Returns [] if Redis is unavailable.
        if not redis.ok:
            return []
        try:
            data = redis._call("KEYS", "li:recentpost:*")
            keys = data.get("result", []) or []
            urns = []
            for k in keys:
                v = redis._call("GET", k).get("result")
                if v:
                    urns.append(v)
            return urns
        except Exception as e:
            log.warning("Could not list recent posts from Redis: %s", e)
            return []

    def assist_reply(self, post_urn: str, comment_urn: str,
                     comment_text: str, auto_post: bool = False) -> str | None:
        """
        MANUAL helper that works TODAY with only w_member_social.
        You supply the post URN, the comment's composite URN, and the comment
        text (copy them from LinkedIn). It drafts a reply; if auto_post=True it
        also posts the reply. Returns the drafted reply text.
        """
        reply = self._generate_reply(post_urn, comment_text)
        if not reply:
            print("Could not generate a reply.")
            return None
        print("\n--- Suggested reply ---\n" + reply + "\n-----------------------")
        if auto_post:
            if self._reply_to_comment(post_urn, comment_urn, reply):
                print("✅ Reply posted.")
            else:
                print("❌ Failed to post reply (check token/scope).")
        else:
            print("(dry run — pass --post to actually publish)")
        return reply

    # ── Core pipeline (used by both --run-once and scheduler) ─────────────────
    def run_pipeline(self):
        log.info("Pipeline starting.")

        # Once-per-day guard. The workflow has several cron triggers to vary
        # the post TIME, but we only want ONE post per day. The first trigger
        # that runs sets a day-stamped Redis key; later triggers that day exit.
        # (If Redis isn't configured, this guard is skipped — see note.)
        if redis.ok:
            day_key = f"li:postedday:{time.strftime('%Y-%m-%d', time.gmtime())}"
            if redis.exists(day_key):
                log.info("Already posted today (%s). Skipping this trigger.", day_key)
                return 0

        items  = self.fetch_content()
        posted = 0

        for item in items[:MAX_POSTS_PER_DAY]:
            result = self.curate_post(item)
            if not result:
                continue
            body = result["body"]
            url  = result["url"]
            short = self.shorten_link(url) if url else ""

            # LINK PLACEMENT — see LINK_PLACEMENT note near the top of the file.
            # In "body" mode (default, works for everyone) we append the link to
            # the post text itself before publishing. In "comment" mode we leave
            # the body link-free and post the link as a comment afterwards
            # (needs Community Management partner access, or it 403s).
            body_to_post = body
            if short and LINK_PLACEMENT == "body":
                candidate = f"{body}\n\n{short}"
                if len(candidate) <= LI_POST_CHAR_LIMIT:
                    body_to_post = candidate
                else:
                    allowed = LI_POST_CHAR_LIMIT - len(short) - 4
                    body_to_post = body[:allowed].rstrip() + f"…\n\n{short}"

            # Optionally attach an image ("once in a while, where applicable").
            image_urn = None
            image_path = self._pick_image()
            if image_path:
                image_urn = self._upload_image(image_path)

            post_urn = self._li_post(body_to_post, image_urn=image_urn,
                                     image_alt=item["title"])
            if post_urn:
                # In "comment" mode, add the source link as the first comment.
                # If your app lacks Community Management access this will 403 —
                # we log it but the post itself already succeeded.
                if short and LINK_PLACEMENT == "comment":
                    comment_text = f"Source / read more: {short}"
                    time.sleep(2)   # small gap before commenting
                    if not self._li_comment(post_urn, comment_text):
                        log.warning("Link comment failed (likely no Community "
                                    "Management access). Consider "
                                    "LI_LINK_PLACEMENT=body so the link is never lost.")

                # Remember this post URN (7-day TTL) so the auto-reply job can
                # find recent posts to scan for comments.
                if redis.ok and post_urn != "unknown":
                    try:
                        redis._call("SET", f"li:recentpost:{_content_hash(post_urn)}",
                                    post_urn, "EX", 604_800)
                    except Exception as e:
                        log.warning("Could not store recent post URN: %s", e)

                mark_as_posted(item["hash"])   # ← saved to Upstash Redis
                posted += 1
                time.sleep(3)

        # Mark that we've posted today so other cron triggers skip (TTL ~26h).
        if posted and redis.ok:
            day_key = f"li:postedday:{time.strftime('%Y-%m-%d', time.gmtime())}"
            try:
                redis._call("SET", day_key, "1", "EX", 93_600)
            except Exception as e:
                log.warning("Could not set day guard: %s", e)

        log.info("Pipeline complete. Posted %d item(s).", posted)
        return posted


# ── Entry point ───────────────────────────────────────────────────────────────
if __name__ == "__main__":

    # --auth: one-time LinkedIn OAuth2 flow (run locally)
    if "--auth" in sys.argv:
        LinkedInAuth().run()
        sys.exit(0)

    # --test: run pipeline once immediately (local testing)
    if "--test" in sys.argv:
        agent = ViralLinkedInAgent()
        print("\n--- Running pipeline ---")
        agent.run_pipeline()
        sys.exit(0)

    # --run-once: used by CI cron (runs pipeline and exits cleanly)
    if "--run-once" in sys.argv:
        # NOTE: timing variance is handled by the GitHub Actions schedule
        # (several cron trigger times), NOT by sleeping here. Sleeping would
        # keep the runner idle and burn your shared Actions minutes.
        agent = ViralLinkedInAgent()
        agent.run_pipeline()
        sys.exit(0)

    # --reply-comments: fetch recent comments on your posts and reply to them
    # (runs separately from posting; used by its own CI schedule).
    if "--reply-comments" in sys.argv:
        agent = ViralLinkedInAgent()
        agent.reply_to_recent_comments()
        sys.exit(0)

    # --assist-reply: MANUAL reply helper that works with only w_member_social.
    # Usage:
    #   python linkedln.py --assist-reply \
    #       --post-urn "urn:li:ugcPost:123" \
    #       --comment-urn "urn:li:comment:(urn:li:ugcPost:123,456)" \
    #       --comment-text "their comment here" [--post]
    # Without --post it only drafts (dry run). With --post it publishes.
    if "--assist-reply" in sys.argv:
        def _arg(flag, default=""):
            return sys.argv[sys.argv.index(flag) + 1] if flag in sys.argv else default
        agent = ViralLinkedInAgent()
        agent.assist_reply(
            post_urn=_arg("--post-urn"),
            comment_urn=_arg("--comment-urn"),
            comment_text=_arg("--comment-text"),
            auto_post=("--post" in sys.argv),
        )
        sys.exit(0)

    # Default: local scheduler mode (keeps process alive on your own machine)
    agent = ViralLinkedInAgent()
    schedule.every().day.at("09:00").do(agent.run_pipeline)
    log.info("Scheduler running. Press Ctrl+C to stop.")
    while True:
        schedule.run_pending()
        time.sleep(30)
