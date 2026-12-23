"""HTTP REST API for the cloud notification service.

Routes call service.store; no SQL lives here. Nothing in this module ever returns or
logs a Discord webhook URL. Webhooks are credentials and are stored encrypted.
"""

from contextlib import asynccontextmanager
import hmac
import html as html_text
import json
import os
import threading

from fastapi import Depends, FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, field_validator

from service import allowed, checker, crypto, store


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Start background checker worker on server startup (unless explicitly disabled in tests)
    stop_event = threading.Event()
    worker_thread = None
    if not os.environ.get("AED_DISABLE_CHECKER"):
        worker_thread = threading.Thread(
            target=checker.start_checker_loop,
            kwargs={"interval_seconds": 900, "stop_event": stop_event},
            daemon=True
        )
        worker_thread.start()
    yield
    stop_event.set()
    store.close_pool()


app = FastAPI(
    title="Auto Episodes Downloader - Cloud Notification Service",
    version="1.0",
    lifespan=lifespan
)


class RegistrationRequest(BaseModel):
    webhook: str

    @field_validator("webhook")
    @classmethod
    def validate_discord_webhook(cls, v: str) -> str:
        v = v.strip()
        # Ensure it is a genuine Discord webhook URL to avoid open relay abuse
        if not (v.startswith("https://discord.com/api/webhooks/") or
                v.startswith("https://discordapp.com/api/webhooks/")):
            raise ValueError("Must be a valid https://discord.com/api/webhooks/ URL")
        return v


class WatchItem(BaseModel):
    url: str
    title: str = ""
    release_day: str = ""
    seen_max: int = 0


class WatchlistSyncRequest(BaseModel):
    items: list[WatchItem]


def require_subscriber(subscriber_id: str, authorization: str = Header(default="")) -> str:
    token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
    if not token or not store.authenticate(subscriber_id, token):
        raise HTTPException(status_code=401, detail="Invalid subscriber ID or Bearer token")
    return subscriber_id


def require_service_token(authorization: str = Header(default="")) -> None:
    """For the scheduler and the person who runs the service: the token in
    AED_CHECK_TOKEN. Without one set these addresses stay closed: open to anyone,
    they spend the scraper's credits and keep the server busy."""
    expected = os.environ.get("AED_CHECK_TOKEN", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="AED_CHECK_TOKEN is not set on the service")
    token = authorization[7:].strip() if authorization.startswith("Bearer ") else ""
    if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Invalid service token")


def _js(value: str) -> str:
    """`value` as a JavaScript string for a page's <script>. JSON alone still lets
    "</script>" end the script."""
    return (json.dumps(value).replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("&", "\\u0026"))


@app.get("/")
def root():
    return {
        "service": "Auto Episodes Downloader - Cloud Notification Service",
        "status": "online",
        "version": "1.0",
        "endpoints": {
            "health": "/v1/health",
            "check": "/v1/check",
            "docs": "/docs"
        }
    }


@app.get("/health")
@app.get("/healthz")
@app.get("/v1/health")
def health():
    return {"status": "ok"}


@app.post("/v1/check", dependencies=[Depends(require_service_token)])
def trigger_check():
    """Manual trigger to immediately run a check cycle across all due anime."""
    stats = checker.run_checker_cycle()
    return {"status": "completed", "stats": stats}


@app.get("/v1/test_scrape", dependencies=[Depends(require_service_token)])
def test_scrape(url: str):
    """Debug endpoint to inspect scraper results directly from Render.

    Returns every fetcher's outcome (status, size, Cloudflare challenge, episodes,
    error) and a verdict, because a bare 0 could mean a wrong address, a page with
    no episode links, or a block -- three problems with three different fixes.
    """
    if not allowed.allowed(url):
        raise HTTPException(status_code=400, detail="Not a page of a supported site")
    trace = []
    max_ep = checker.fetch_latest_episode(url, trace=trace)
    scraper_key_present = bool(os.environ.get("SCRAPER_API_KEY", "").strip())
    steps = [t for t in trace if "fetcher" in t]
    if max_ep > 0:
        verdict = "success"
    elif any(t.get("status") == 404 and t["fetcher"] in checker._TRUSTED_404 for t in steps):
        verdict = "not_found"
    elif any(t.get("status") == 200 and not t.get("challenge") and t.get("bytes") for t in steps):
        verdict = "page_read_but_no_episodes"
    else:
        verdict = "blocked_or_unreachable"
    return {
        "url": url,
        "scraper_api_key_configured": scraper_key_present,
        "max_episode": max_ep,
        "status": "success" if max_ep > 0 else "no_episodes_or_blocked",   # unchanged, for old callers
        "verdict": verdict,
        "trace": trace,
    }


@app.post("/v1/subscribers", status_code=201)
def register(body: RegistrationRequest):
    sid, token = store.create_subscriber(body.webhook)
    store.record_heartbeat(sid)
    # The plaintext token is shown only once in this response; only its hash is stored
    return {
        "id": sid,
        "token": token,
        "webhook": crypto.mask_webhook(body.webhook)
    }


@app.put("/v1/subscribers/{subscriber_id}/watchlist")
def sync_watchlist(
    subscriber_id: str,
    body: WatchlistSyncRequest,
    _auth: str = Depends(require_subscriber)
):
    store.record_heartbeat(subscriber_id)
    items_dicts = [item.model_dump() for item in body.items]
    following_count = store.replace_follows(subscriber_id, items_dicts)
    return {"following": following_count}


@app.delete("/v1/subscribers/{subscriber_id}", status_code=204)
def unsubscribe(
    subscriber_id: str,
    _auth: str = Depends(require_subscriber)
):
    store.delete_subscriber(subscriber_id)
    store.prune_orphan_anime()
    return Response(status_code=204)


@app.post("/v1/subscribers/{subscriber_id}/heartbeat")
def heartbeat(
    subscriber_id: str,
    _auth: str = Depends(require_subscriber)
):
    """Updates the subscriber's online heartbeat timestamp."""
    store.record_heartbeat(subscriber_id)
    return {"status": "ok", "online": True}


@app.get("/v1/subscribers/{subscriber_id}/commands")
def get_commands(
    subscriber_id: str,
    _auth: str = Depends(require_subscriber)
):
    """Retrieves pending remote commands queued for this subscriber's PC."""
    store.record_heartbeat(subscriber_id)
    cmds = store.get_pending_commands(subscriber_id)
    return {"commands": cmds}


@app.post("/v1/subscribers/{subscriber_id}/commands/{command_id}/ack")
def ack_command(
    subscriber_id: str,
    command_id: int,
    _auth: str = Depends(require_subscriber)
):
    """Acknowledges execution of a remote download command."""
    ok = store.ack_command(subscriber_id, command_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Command not found or already acknowledged")
    return {"status": "acknowledged"}


class QueueSubmitRequest(BaseModel):
    sid: str
    url: str
    title: str = ""
    ep: str = ""
    sig: str = ""


@app.post("/v1/queue/submit")
def submit_remote_download(body: QueueSubmitRequest):
    """Interactive AJAX endpoint to queue or re-trigger a remote download."""
    action_key = f"{body.url}:{body.ep}"
    # Verify signature against original ep or bare url
    if not (crypto.verify_action(body.sid, action_key, body.sig) or crypto.verify_action(body.sid, f"{body.url}:", body.sig)):
        raise HTTPException(status_code=401, detail="Invalid action signature")

    cmd_id = store.queue_command(body.sid, body.url, body.title or body.url, body.ep or "latest")
    if cmd_id is None:
        raise HTTPException(status_code=404, detail="Subscriber session expired. Please use the newest notification.")

    is_online = store.is_subscriber_online(body.sid)
    return {
        "status": "success",
        "command_id": cmd_id,
        "online": is_online,
        "message": "PC is Online — Downloading Now!" if is_online else "PC is Offline — Queued for next boot!"
    }


@app.get("/v1/queue", response_class=Response)
def queue_remote_download(sid: str, url: str, title: str = "", ep: str = "", sig: str = ""):
    """Interactive web application triggered from Discord to manage and send downloads to PC."""
    action_key = f"{url}:{ep}"
    if not (crypto.verify_action(sid, action_key, sig) or crypto.verify_action(sid, f"{url}:", sig)):
        return Response(
            content="""<!DOCTYPE html>
<html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>
<title>Link Expired • Auto Episodes Downloader</title>
<style>
body{font-family:"Segoe UI Variable","Segoe UI",sans-serif;text-align:center;padding:50px 20px;background:#1e1e1e;color:#ffffff;}
.box{background:rgba(255,255,255,0.04);max-width:400px;margin:auto;padding:30px;border-radius:8px;border:1px solid rgba(255,255,255,0.08);}
</style></head>
<body><div class='box'><div style='font-size:40px'>🔒</div><h2 style='color:#ff4d4d;margin:12px 0;font-weight:600;'>Link Expired</h2><p style='color:#aaaaaa;line-height:1.5;font-size:14px;'>This download link has expired or is invalid. Please trigger the action from the newest notification card in Discord.</p></div></body></html>""",
            media_type="text/html",
            status_code=401
        )

    # Do NOT queue here. This page loads whenever the link is opened -- including link
    # previews and reloads -- so queuing on load double-triggered every download. The
    # button below is the single deliberate action; it POSTs to /v1/queue/submit.
    is_online = store.is_subscriber_online(sid)

    status_badge_class = "badge-online" if is_online else "badge-offline"
    status_text = "🟢 PC is Online — Downloading Now!" if is_online else "💤 PC is Offline — Queued for PC Boot"

    # All of it comes from the link, and the title isn't signed. Unescaped, a title
    # could add its own script -- and "Hell's Paradise" ended the script's string,
    # so its button did nothing.
    shown_title, shown_ep = html_text.escape(title), html_text.escape(ep)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{shown_title or 'Anime'} • Auto Episodes Downloader</title>
    <style>
        /* Matches the desktop app: neutral dark greys (no blue tint), Segoe UI
           Variable, 6px controls / 8px cards, and the same WinUI 3 accent the
           Watchlist buttons use -- #4CC2FF with black text, not white. */
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: "Segoe UI Variable", "Segoe UI", sans-serif;
            background: #1e1e1e;
            color: #ffffff;
            font-size: 14px;
            min-height: 100vh;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 20px;
        }}
        .card {{
            background: #202020;
            width: 100%;
            max-width: 440px;
            padding: 32px 24px;
            border-radius: 8px;
            box-shadow: 0 16px 48px rgba(0, 0, 0, 0.6);
            border: 1px solid rgba(255, 255, 255, 0.08);
            text-align: center;
            animation: fadeIn 0.4s ease-out;
        }}
        @keyframes fadeIn {{
            from {{ opacity: 0; transform: translateY(12px); }}
            to {{ opacity: 1; transform: translateY(0); }}
        }}
        @media (prefers-reduced-motion: reduce) {{
            .card {{ animation: none; }}
            .btn-action {{ transition: none; }}
        }}
        .icon {{ font-size: 50px; margin-bottom: 8px; }}
        h1 {{ font-size: 20px; color: #ffffff; margin-bottom: 6px; font-weight: 600; }}
        .anime-title {{ font-size: 17px; font-weight: 600; color: #ffffff; margin: 12px 0 4px; line-height: 1.4; }}
        .ep-badge {{ font-size: 13px; color: #aaaaaa; margin-bottom: 16px; }}

        .status-badge {{
            display: inline-block;
            padding: 8px 18px;
            border-radius: 6px;
            font-weight: 600;
            font-size: 13px;
            margin: 10px 0 20px;
            transition: all 0.3s;
        }}
        .badge-online {{ background: rgba(76, 194, 255, 0.15); color: #4CC2FF; border: 1px solid rgba(76, 194, 255, 0.4); }}
        .badge-offline {{ background: rgba(255, 255, 255, 0.05); color: #aaaaaa; border: 1px solid rgba(255, 255, 255, 0.12); }}

        .control-group {{
            background: rgba(255, 255, 255, 0.04);
            padding: 20px;
            border-radius: 8px;
            border: 1px solid rgba(255, 255, 255, 0.08);
            margin: 15px 0;
            text-align: center;
        }}
        .ep-box {{
            background: #2b2b2b;
            border: 1px solid #444444;
            border-radius: 5px;
            padding: 12px 16px;
            margin-bottom: 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .ep-box-label {{ font-size: 13px; color: #aaaaaa; font-weight: 600; }}
        .ep-box-val {{ font-size: 16px; color: #4CC2FF; font-weight: 700; }}

        .btn-action {{
            width: 100%;
            background: #4CC2FF;
            color: #000000;
            border: 1px solid #4CC2FF;
            border-radius: 6px;
            padding: 15px 20px;
            font-family: inherit;
            font-size: 15px;
            font-weight: 700;
            cursor: pointer;
            transition: all 0.2s;
        }}
        .btn-action:hover {{ background: #48B2E9; border-color: #48B2E9; }}
        .btn-action:active {{ background: #43A2D2; border-color: #43A2D2; }}
        .btn-action:disabled {{ background: #2D2D2D; border-color: #2D2D2D; color: #888888; cursor: not-allowed; }}

        .feedback-box {{
            margin-top: 16px;
            padding: 12px;
            border-radius: 6px;
            font-size: 13px;
            display: none;
            line-height: 1.4;
        }}
        .feedback-success {{ background: rgba(76, 194, 255, 0.12); color: #4CC2FF; border: 1px solid rgba(76, 194, 255, 0.35); }}
        .feedback-error {{ background: rgba(255, 77, 77, 0.12); color: #ff4d4d; border: 1px solid rgba(255, 77, 77, 0.35); }}

        .note {{ font-size: 12px; color: #aaaaaa; margin-top: 22px; line-height: 1.5; }}
    </style>
</head>
<body>
    <div class="card">
        <div class="icon">📥</div>
        <h1>Download Manager</h1>
        <div class="anime-title">{shown_title or 'Anime Episode'}</div>
        <div class="ep-badge">{shown_title or 'Anime'}</div>
        
        <div id="status-badge" class="status-badge {status_badge_class}">{status_text}</div>

        <div class="control-group">
            <div class="ep-box">
                <span class="ep-box-label">Target Episode</span>
                <span class="ep-box-val">Episode {shown_ep or 'Latest'}</span>
            </div>
            
            <button id="btn-submit" class="btn-action" onclick="triggerDownload()">
                🚀 Start Download on PC
            </button>
        </div>

        <div id="feedback" class="feedback-box feedback-success">
            ✅ <b>Download Queued!</b> Your PC is receiving the command.
        </div>

        <div class="note">
            Auto Episodes Downloader on your PC will automatically receive this task and download the episode.
        </div>
    </div>

    <script>
        async function triggerDownload() {{
            const btn = document.getElementById('btn-submit');
            const feedback = document.getElementById('feedback');
            
            btn.disabled = true;
            btn.innerText = '⏳ Sending to PC...';
            feedback.style.display = 'none';

            try {{
                const res = await fetch('/v1/queue/submit', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    body: JSON.stringify({{
                        sid: {_js(sid)},
                        url: {_js(url)},
                        title: {_js(title)},
                        ep: {_js(ep)},
                        sig: {_js(sig)}
                    }})
                }});

                const data = await res.json();
                if (res.ok) {{
                    feedback.className = 'feedback-box feedback-success';
                    feedback.textContent = '✅ ' + (data.message || 'Download queued for PC.');
                    feedback.style.display = 'block';

                    const badge = document.getElementById('status-badge');
                    if (data.online) {{
                        badge.className = 'status-badge badge-online';
                        badge.innerText = '🟢 PC is Online — Downloading Now!';
                    }} else {{
                        badge.className = 'status-badge badge-offline';
                        badge.innerText = '💤 PC is Offline — Queued for PC Boot';
                    }}
                }} else {{
                    feedback.className = 'feedback-box feedback-error';
                    feedback.textContent = '❌ ' + (data.detail || 'Could not queue download.');
                    feedback.style.display = 'block';
                }}
            }} catch (err) {{
                feedback.className = 'feedback-box feedback-error';
                feedback.innerHTML = '❌ Network error connecting to cloud server.';
                feedback.style.display = 'block';
            }} finally {{
                btn.disabled = false;
                btn.innerText = '🚀 Start Download on PC';
            }}
        }}
    </script>
</body>
</html>"""
    return Response(content=html, media_type="text/html")
