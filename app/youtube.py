"""YouTube: signing in, resumable uploads and checking them. Standard library only, no Qt.

Nothing here prints or logs, and errors never contain the key, a token or an upload's session address.
"""
import base64
import hashlib
import http.client
import http.server
import json
import mimetypes
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = ROOT / "token.json"             # these two are private; .gitignore covers them
SESSION = ROOT / "upload_session.json"  # an unfinished upload, so it can carry on later

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPE = "https://www.googleapis.com/auth/youtube"  # uploads and playlists

SIGN_IN_WAIT = 300   # seconds to finish signing in
MAX_FAILS = 8        # failures in a row, with nothing uploaded in between, before giving up
BLOCK = 64 * 1024

HINTS = {
    "accessNotConfigured": "YouTube Data API v3 isn't enabled for the Google Cloud project "
                           "(APIs & Services > Library).",
    "youtubeSignupRequired": "This Google account has no YouTube channel.",
    "uploadLimitExceeded": "The channel has reached YouTube's daily upload limit. Try again tomorrow.",
    "quotaExceeded": "The project's daily YouTube quota is used up. It resets at midnight Pacific Time.",
}


class YouTubeError(Exception):
    """A problem, worded for the user."""


class SignInNeeded(YouTubeError):
    pass


class Cancelled(Exception):
    pass


def _write_private(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    tmp.replace(path)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _error(status, body):
    """-> YouTubeError for a failed reply"""
    try:
        error = json.loads(body)["error"]
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        message = HINTS.get(reason) or f"{error.get('message', '')} ({reason or status})"
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        message = f"YouTube answered with error {status}."
    return YouTubeError(message)


def _send(request):
    """-> (status, headers, body); only a failed connection raises."""
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise YouTubeError("Couldn't reach Google. Check the internet connection.") from e


# ---------------------------------------------------------------- signing in

def _client():
    files = list(ROOT.glob("client_secret*.json"))
    if len(files) != 1:
        raise YouTubeError("The Google key file (client_secret….json) is missing from the project folder."
                           if not files else "There is more than one Google key file in the project folder.")
    client = _read(files[0]).get("installed")
    if not client:
        raise YouTubeError("The Google key file isn't for a Desktop app.")
    return client


def _ask_token(fields):
    client = _client()
    data = urllib.parse.urlencode(
        {"client_id": client["client_id"], "client_secret": client["client_secret"], **fields}).encode()
    status, _, body = _send(urllib.request.Request(TOKEN_URL, data))
    try:
        reply = json.loads(body)
    except ValueError:
        reply = {}
    if status != 200:
        if reply.get("error") == "invalid_grant":
            raise SignInNeeded("The Google sign-in has expired or was removed. Sign in again.")
        raise YouTubeError(f"Google refused the sign-in ({reply.get('error', status)}).")
    reply["expires_at"] = time.time() + reply.get("expires_in", 3600)
    return reply


def signed_in():
    return bool(_read(TOKEN).get("refresh_token"))


def sign_in(open_browser, cancelled=lambda: False):
    """Sign in through the browser (loopback redirect + PKCE) and save the result."""
    client = _client()
    verifier, state = secrets.token_urlsafe(64), secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    answer = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 10

        def do_GET(self):
            query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            ours = secrets.compare_digest(query.get("state", "").encode(), state.encode())
            if ours and ("code" in query or "error" in query):
                answer.update(query)
            text = "You can close this tab and go back to Night Uploader." if ours else "Not found."
            page = f"<!DOCTYPE html><meta charset=utf-8><title>Night Uploader</title><p>{text}</p>".encode()
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def log_message(self, *_):  # the default would print the sign-in code
            pass

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.5
        redirect = f"http://127.0.0.1:{server.server_port}"
        open_browser(AUTH_URL + "?" + urllib.parse.urlencode({
            "client_id": client["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
            "access_type": "offline", "prompt": "consent select_account"}))
        deadline = time.monotonic() + SIGN_IN_WAIT
        while not answer:
            if cancelled():
                raise Cancelled
            if time.monotonic() > deadline:
                raise YouTubeError("Sign-in wasn't finished in time. Try again.")
            server.handle_request()
    if "code" not in answer:
        raise YouTubeError("Sign-in was declined." if answer["error"] == "access_denied" else
                           f"Google refused the sign-in ({answer['error']}).")
    token = _ask_token({"grant_type": "authorization_code", "code": answer["code"], "code_verifier": verifier,
                        "redirect_uri": redirect})
    if SCOPE not in token.get("scope", "").split():
        raise YouTubeError("YouTube access wasn't allowed. Sign in again and allow it.")
    if not token.get("refresh_token"):
        raise YouTubeError("Google didn't give a lasting sign-in. Try again.")
    _write_private(TOKEN, token)


def access_token(renew=False):
    token = _read(TOKEN)
    if not token.get("refresh_token"):
        raise SignInNeeded("Sign in first.")
    if renew or token.get("expires_at", 0) < time.time() + 120:
        token.update(_ask_token({"grant_type": "refresh_token", "refresh_token": token["refresh_token"]}))
        _write_private(TOKEN, token)
    return token["access_token"]


def _get(what, **query):
    url = f"{API}/{what}?{urllib.parse.urlencode(query)}"
    for renew in (False, True):
        status, _, body = _send(urllib.request.Request(
            url, headers={"Authorization": f"Bearer {access_token(renew)}"}))
        if status != 401:
            break
    if status != 200:
        raise _error(status, body)
    return json.loads(body)


def channel():
    """The signed-in channel: {"id", "name", "handle", "avatar" (a web address), "long_uploads"}"""
    items = _get("channels", part="snippet,status", mine="true").get("items")
    if not items:
        raise YouTubeError(HINTS["youtubeSignupRequired"])
    snippet = items[0]["snippet"]
    return {"id": items[0].get("id", ""), "name": snippet["title"], "handle": snippet.get("customUrl", ""),
            "avatar": snippet.get("thumbnails", {}).get("default", {}).get("url", ""),
            "long_uploads": items[0].get("status", {}).get("longUploadsStatus") == "allowed"}


def picture(url):
    """A channel picture's bytes, or b"" if it can't be had."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if not url.startswith("https://") or not host.endswith((".ggpht.com", ".googleusercontent.com")):
        return b""
    try:
        status, _, body = _send(urllib.request.Request(url))
    except YouTubeError:
        return b""
    return body if status == 200 else b""


def video_status(video_id):
    """The video's status as YouTube has it ("privacyStatus", "uploadStatus"…), or None if it can't be found."""
    items = _get("videos", part="status", id=video_id).get("items")
    return items[0]["status"] if items else None


# ---------------------------------------------------------------- uploading

def clean_title(text):
    return " ".join(text.replace("<", "").replace(">", "").split())[:100].strip()


class _Body:
    """The rest of a file from offset, for http.client to send; reports progress as it's read."""

    def __init__(self, file, offset, progress, cancelled):
        self.file, self.sent, self.progress, self.cancelled = file, offset, progress, cancelled
        file.seek(offset)

    def read(self, _size=-1):
        if self.cancelled():
            raise Cancelled
        self.progress(self.sent)  # everything before this block has been handed to the network
        data = self.file.read(BLOCK)
        self.sent += len(data)
        return data


def _put(uri, headers, body=b""):
    parts = urllib.parse.urlsplit(uri)
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = kind(parts.netloc, timeout=120)
    try:
        connection.request("PUT", f"{parts.path}?{parts.query}", body,
                           {"Authorization": f"Bearer {access_token()}", **headers})
        reply = connection.getresponse()
        return reply.status, reply.headers, reply.read()
    finally:
        connection.close()


def _start_session(path, size, title, description):
    """Tell YouTube about the video -> the address to send it to"""
    body = json.dumps({"snippet": {"title": title, "description": description, "categoryId": "20"},  # Gaming
                       "status": {"privacyStatus": "unlisted"}}).encode()  # leaving this out would make it public
    query = urllib.parse.urlencode({"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "false"})
    kind = mimetypes.guess_type(path.name)[0] or ""
    for renew in (False, True):
        status, headers, reply = _send(urllib.request.Request(f"{UPLOAD_URL}?{query}", body, {
            "Authorization": f"Bearer {access_token(renew)}", "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": kind if kind.startswith("video/") else "application/octet-stream"}))
        if status != 401:
            break
    if status != 200 or not headers.get("Location"):
        raise _error(status, reply)
    return headers["Location"]


def upload(path, title, description="", progress=lambda sent, size: None, cancelled=lambda: False,
           waiting=lambda seconds: None, channel_id=""):
    """Upload path as an unlisted video -> its id. The file is only read.

    With channel_id, refuses unless the sign-in is for that channel.

    An upload that was cut off or cancelled carries on where it stopped when the same file and title are
    uploaded again.
    """
    path = Path(path).resolve()
    info = path.stat()
    if not info.st_size:
        raise YouTubeError("That file is empty.")
    if channel_id:
        now = channel()
        if now["id"] != channel_id:
            raise YouTubeError(f"Stopped: the sign-in is for {now['name']}, not the channel you confirmed.")
    size, job = info.st_size, [str(path), info.st_size, info.st_mtime_ns, title, channel_id]
    saved = _read(SESSION)
    uri = saved.get("uri") if saved.get("job") == job else None
    fails, best = 0, 0                # failures since the upload last got further, and how far that was
    offset = None if uri else 0       # None = ask YouTube how much it has
    with path.open("rb") as f:
        while True:
            if cancelled():
                raise Cancelled
            if not uri:
                uri, offset = _start_session(path, size, title, description), 0
                _write_private(SESSION, {"job": job, "uri": uri})
            asked = offset is None
            try:
                if asked:
                    status, headers, body = _put(uri, {"Content-Range": f"bytes */{size}", "Content-Length": "0"})
                else:
                    status, headers, body = _put(
                        uri, {"Content-Range": f"bytes {offset}-{size - 1}/{size}",
                              "Content-Length": str(size - offset)},
                        _Body(f, offset, lambda sent: progress(sent, size), cancelled))
            except (OSError, http.client.HTTPException):
                status = 0  # connection lost
            except YouTubeError as e:
                if isinstance(e, SignInNeeded):
                    raise
                status = 0
            if status in (200, 201):
                SESSION.unlink(missing_ok=True)
                progress(size, size)
                return json.loads(body)["id"]
            if status == 308:  # YouTube says how much it has; carry on from there
                got = headers.get("Range")
                offset = int(got.rpartition("-")[2]) + 1 if got else 0
                if offset > best:
                    best, fails = offset, 0
                elif not asked:
                    offset = None  # sent data, but none of it arrived: count that as a failure
                if offset is not None and offset < size:
                    continue
                offset = None
            elif status in (404, 410):  # YouTube no longer knows this upload: start it again
                SESSION.unlink(missing_ok=True)
                uri, best = None, 0
            elif status == 401:
                access_token(renew=True)
                offset = None
            elif status and status < 500 and status != 429:
                SESSION.unlink(missing_ok=True)
                raise _error(status, body)
            else:
                offset = None
            fails += 1
            if fails > MAX_FAILS:
                raise YouTubeError("The upload keeps getting cut off. Upload the same file again to carry on.")
            delay = min(60, 2 ** (fails - 1)) + secrets.randbelow(1000) / 1000
            waiting(delay)
            end = time.monotonic() + delay
            while time.monotonic() < end:
                if cancelled():
                    raise Cancelled
                time.sleep(0.1)
