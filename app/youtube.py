"""YouTube: signing in, resumable uploads and checking them. Standard library only, no Qt.

Nothing here prints or logs, and errors never contain the key, a token or an upload's session address.
"""
import base64
import hashlib
import http.client
import http.server
import json
import mimetypes
import re
import secrets
import select
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import win

ROOT = Path(__file__).resolve().parent.parent
TOKEN = ROOT / "token.json"             # these two are private; .gitignore covers them
SESSIONS = ROOT / "upload_sessions.json"  # unfinished uploads by file, so they can carry on later

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
THUMB_URL = "https://youtube.googleapis.com/upload/youtube/v3/thumbnails/set"
SCOPE = "https://www.googleapis.com/auth/youtube"  # uploads and playlists

SIGN_IN_WAIT = 300   # seconds to finish signing in
MAX_FAILS = 8        # give up after more failures than this in a row, with nothing uploaded in between,
GIVE_UP = 30 * 60    # and at least this many seconds of them
SAVE_EVERY = 15      # seconds between notes of how far an upload is
BLOCK = 64 * 1024
STUCK = 120          # seconds without the network taking or giving anything before a connection counts as lost

HINTS = {
    "accessNotConfigured": "YouTube Data API v3 isn't enabled for the Google Cloud project "
                           "(APIs & Services > Library).",
    "youtubeSignupRequired": "This Google account has no YouTube channel.",
    "uploadLimitExceeded": "The channel has reached YouTube's daily upload limit. Try again tomorrow.",
    "uploadRateLimitExceeded": "The channel has reached YouTube's daily limit for custom thumbnails. Try again tomorrow.",
    "quotaExceeded": "The project's daily YouTube quota is used up. It resets at midnight Pacific Time.",
}


TEMPORARY = ("backendError", "internalError", "rateLimitExceeded", "userRateLimitExceeded")
LIMITS = ("uploadLimitExceeded", "uploadRateLimitExceeded", "quotaExceeded", "dailyLimitExceeded")
ABOUT_THE_FILE = ("invalidTitle", "invalidDescription", "invalidFilename", "invalidVideoMetadata")


class YouTubeError(Exception):
    """A problem, worded for the user."""


class SignInNeeded(YouTubeError):
    pass


class Temporary(YouTubeError):
    """Worth trying again later: no connection, or Google is having trouble."""


class LimitReached(YouTubeError):
    """Nothing more can be uploaded today."""


class FileProblem(YouTubeError):
    """Something about this one file; others may be fine."""


class Cancelled(Exception):
    pass


_token_lock, _sessions_lock = threading.Lock(), threading.RLock()


def _write_private(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    for attempt in range(5):
        try:
            tmp.replace(path)
            return
        except PermissionError:  # something may have the file open for a moment
            if attempt == 4:
                raise
            time.sleep(0.1)


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _error(status, body):
    """-> the right YouTubeError for a failed reply"""
    reason = ""
    try:
        error = json.loads(body)["error"]
        reason = (error.get("errors") or [{}])[0].get("reason", "")
        message = HINTS.get(reason) or f"{error.get('message', '')} ({reason or status})"
    except (ValueError, KeyError, TypeError, AttributeError, IndexError):
        message = f"YouTube answered with error {status}."
    kind = (LimitReached if reason in LIMITS else Temporary if status >= 500 or status == 429 or reason in TEMPORARY
            else FileProblem if reason in ABOUT_THE_FILE else YouTubeError)
    return kind(message)


def _send(request):
    """-> (status, headers, body); only a failed connection raises."""
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
        raise Temporary("Couldn't reach Google. Check the internet connection.") from e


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
        kind = Temporary if status >= 500 or status == 429 else YouTubeError
        raise kind(f"Google refused the sign-in ({reply.get('error', status)}).")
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
    with _token_lock:
        token = _read(TOKEN)
        if not token.get("refresh_token"):
            raise SignInNeeded("Sign in first.")
        if renew or token.get("expires_at", 0) < time.time() + 120:
            token.update(_ask_token({"grant_type": "refresh_token", "refresh_token": token["refresh_token"]}))
            _write_private(TOKEN, token)
        return token["access_token"]


def _request(method, url, query, data=None, kind="application/json"):
    """-> (status, body)"""
    url = f"{url}?{urllib.parse.urlencode(query)}"
    headers = {"Content-Type": kind} if data is not None else {}
    for renew in (False, True):
        status, _, body = _send(urllib.request.Request(
            url, data, {"Authorization": f"Bearer {access_token(renew)}", **headers}, method=method))
        if status != 401:
            break
    return status, body


def _call(method, what, **query):
    return _request(method, f"{API}/{what}", query)


def _get(what, **query):
    status, body = _call("GET", what, **query)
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
    """A channel or video picture's bytes, or b"" if it can't be had."""
    host = urllib.parse.urlsplit(url).hostname or ""
    if not url.startswith("https://") or not host.endswith((".ggpht.com", ".googleusercontent.com", ".ytimg.com")):
        return b""
    try:
        status, _, body = _send(urllib.request.Request(url))
    except YouTubeError:
        return b""
    return body if status == 200 else b""


def video_statuses(ids):
    """-> {id: its status as YouTube has it ("privacyStatus", "uploadStatus"…)}, without those it can't find"""
    found = {}
    for i in range(0, len(ids), 50):
        for item in _get("videos", part="status", id=",".join(ids[i:i + 50]), maxResults=50).get("items", []):
            found[item["id"]] = item["status"]
    return found


def video_status(video_id):
    return video_statuses([video_id]).get(video_id)


def delete_video(video_id):
    """Delete a video from the channel, and make sure it's gone."""
    for attempt in range(4):
        status, body = _call("DELETE", "videos", id=video_id)
        if status != 404:
            break
        if attempt < 3:
            time.sleep(2)  # gone already, or so new that YouTube can't find it yet
    if status not in (200, 204, 404):
        raise _error(status, body)
    for _ in range(5):
        if (video_status(video_id) or {"uploadStatus": "deleted"}).get("uploadStatus") == "deleted":
            return
        time.sleep(2)
    raise Temporary("YouTube hasn't confirmed that the video is gone yet.")


# ---------------------------------------------------------------- videos already on the channel

def _seconds(text):
    """"PT1H2M3S" -> 3723"""
    found = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?", text or "")
    d, h, m, s = (int(x or 0) for x in found.groups()) if found else (0, 0, 0, 0)
    return ((d * 24 + h) * 60 + m) * 60 + s


def _channel_videos(part, cancelled):
    """Every video on the channel, with the given parts"""
    channels = _get("channels", part="contentDetails", mine="true").get("items")
    if not channels:
        raise YouTubeError(HINTS["youtubeSignupRequired"])
    playlist, page, ids, videos = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"], "", [], []
    while page is not None:
        if cancelled():
            raise Cancelled
        status, body = _call("GET", "playlistItems", part="contentDetails", playlistId=playlist, maxResults=50,
                             **({"pageToken": page} if page else {}))
        if status == 404:
            break  # nothing has been uploaded yet
        if status != 200:
            raise _error(status, body)
        reply = json.loads(body)
        ids += [i["contentDetails"]["videoId"] for i in reply.get("items", [])]
        page = reply.get("nextPageToken")
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        if cancelled():
            raise Cancelled
        videos += _get("videos", part=part, id=",".join(ids[i:i + 50]), maxResults=50).get("items", [])
    return videos


def uploads(cancelled=lambda: False):
    """Every video on the channel, newest first: [{"id", "title", "published", "privacy", "seconds", "picture"}]"""
    videos = []
    for v in _channel_videos("snippet,status,contentDetails", cancelled):
        pictures = v["snippet"].get("thumbnails", {})
        videos.append({"id": v["id"], "title": v["snippet"]["title"], "published": v["snippet"]["publishedAt"],
                       "privacy": v["status"].get("privacyStatus", ""),
                       "seconds": _seconds(v.get("contentDetails", {}).get("duration")),
                       "picture": (pictures.get("medium") or pictures.get("default") or {}).get("url", "")})
    return sorted(videos, key=lambda v: v["published"], reverse=True)


def file_sizes(cancelled=lambda: False):
    """[(lines, bytes, seconds)] of the files uploaded to the channel. YouTube doesn't have it for every video."""
    found = []
    for v in _channel_videos("fileDetails", cancelled):
        file = v.get("fileDetails", {})
        stream = (file.get("videoStreams") or [{}])[0]
        lines = min(stream.get("widthPixels", 0), stream.get("heightPixels", 0))  # an upright 1080x1920 is 1080p too
        if lines and file.get("fileSize"):
            found.append((lines, int(file["fileSize"]), int(file.get("durationMs", 0)) / 1000))
    return found


def set_title(video_id, title, expected):
    """Change a video's title, and nothing else. Refuses if the title isn't `expected` any more."""
    items = _get("videos", part="snippet", id=video_id).get("items")
    if not items:
        raise YouTubeError("It isn't on YouTube any more.")
    snippet = items[0]["snippet"]
    if snippet["title"] == title:
        return
    if snippet["title"] != expected:
        raise YouTubeError("Its title was changed on YouTube since the list was loaded. Refresh first.")
    # YouTube clears whatever is left out, so send back everything that can be set
    kept = {k: snippet[k] for k in ("description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage")
            if k in snippet}
    status, body = _request("PUT", f"{API}/videos", {"part": "snippet"},
                            json.dumps({"id": video_id, "snippet": {**kept, "title": title}}).encode())
    if status != 200:
        raise _error(status, body)


def set_thumbnail(video_id, data, kind):
    """Give a video its own thumbnail. kind is "image/jpeg" or "image/png"."""
    status, body = _request("POST", THUMB_URL, {"videoId": video_id, "uploadType": "media"}, data, kind)
    if status != 200:
        raise _error(status, body)


# ---------------------------------------------------------------- unfinished uploads

def key(path):
    return str(Path(path).resolve())


def _note(path, new=False, **fields):
    """Change what's saved about path's upload. Unless new, only if there is something."""
    with _sessions_lock:
        records = _read(SESSIONS)
        if new:
            records[key(path)] = fields
        elif key(path) in records:
            records[key(path)].update(fields)
        else:
            return
        _write_private(SESSIONS, records)


def unfinished():
    """-> {path: {"path", "file", "title", "description", "size", "sent", "channel", "video", "discard", "expired"}}

    "video" is set once YouTube has all of it; "discard" if it was cancelled but isn't removed from YouTube yet;
    "expired" if check() found that YouTube no longer knows it though all of it was sent. The sessions' addresses are left out.
    """
    return {path: {"path": path, **{k: v for k, v in record.items() if k != "uri"}} for path, record in _read(SESSIONS).items()}


def finished(path):
    """Forget path's upload: everything that had to happen after it is done."""
    with _sessions_lock:
        records = _read(SESSIONS)
        if records.pop(key(path), None):
            _write_private(SESSIONS, records)


def check(path):
    """Ask YouTube how a paused upload is, and note the answer -> "ready", "finished", "expired" or "" (none)

    An expired one is forgotten, so its file is an ordinary one again. Only if all of it had been sent is it kept,
    marked "expired": it may have become a video.
    """
    record = _read(SESSIONS).get(key(path))
    if not record or record.get("discard"):
        return ""
    if record.get("video"):
        return "finished"
    state, value = _state(record["uri"], record["size"])
    with _sessions_lock:
        if _read(SESSIONS).get(key(path), {}).get("uri") != record["uri"]:
            return ""  # it was started again meanwhile
        if state == "gone" and record.get("sent", 0) < record["size"]:
            finished(path)
            return "expired"
        _note(path, **({"video": value, "sent": record["size"]} if state == "done" else
                       {"sent": value, "expired": False} if state == "open" else {"expired": True}))
    return {"done": "finished", "open": "ready", "gone": "expired"}[state]


def mark_discard(path):
    _note(path, discard=True)


def _session(method, uri, headers, body=None, cancelled=lambda: False):
    """One request to an upload's own address -> (status, headers, body). Notices cancelled() within a second or so."""
    parts = urllib.parse.urlsplit(uri)
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = kind(parts.netloc, timeout=30)
    try:
        connection.putrequest(method, f"{parts.path}?{parts.query}")
        for name, value in {"Authorization": f"Bearer {access_token()}", **headers}.items():
            connection.putheader(name, value)
        connection.endheaders()
        sock = connection.sock
        sock.settimeout(1)
        moved = time.monotonic()

        def check():
            if cancelled():
                raise Cancelled
            if time.monotonic() - moved > STUCK:
                raise TimeoutError
        while body and (data := body.read()):
            left = memoryview(data)
            while left:
                try:
                    left = left[sock.send(left):]
                    moved = time.monotonic()
                except TimeoutError:
                    check()
        moved = time.monotonic()
        while not select.select([sock], [], [], 1)[0]:
            check()
        sock.settimeout(30)
        reply = connection.getresponse()
        return reply.status, reply.headers, reply.read()
    finally:
        connection.close()


def _received(headers):
    got = headers.get("Range")
    return int(got.rpartition("-")[2]) + 1 if got else 0


def _state(uri, size):
    """What became of an upload -> ("done", video id), ("open", bytes received) or ("gone", None)"""
    for renew in (False, True):
        if renew:
            access_token(True)
        try:
            status, headers, body = _session("PUT", uri, {"Content-Range": f"bytes */{size}", "Content-Length": "0"})
        except (OSError, http.client.HTTPException) as e:
            raise Temporary("Couldn't reach Google. Check the internet connection.") from e
        if status != 401:
            break
    if status in (200, 201):
        return "done", json.loads(body)["id"]
    if status == 308:
        return "open", _received(headers)
    if status in (401, 403, 429) or status >= 500:
        raise Temporary(f"YouTube answered with error {status}.")
    return "gone", None


def _end_session(uri):
    try:
        _session("DELETE", uri, {"Content-Length": "0"})
    except (OSError, http.client.HTTPException) as e:
        raise Temporary("Couldn't reach Google. Check the internet connection.") from e


def discard(path):
    """Remove path's upload from YouTube, finished or not -> (video id if there was one, whether that's certain)

    Only ever deletes the video this very upload made. If it fails, the upload stays marked, to try again later.
    """
    mark_discard(path)
    record = _read(SESSIONS).get(key(path))
    if not record:
        return "", True
    video, certain = record.get("video", ""), True
    for attempt in range(5) if not video else ():
        state, value = _state(record["uri"], record["size"])
        if state == "gone":  # it has expired; if everything had been sent, it may have become a video first
            certain = attempt > 0 or record.get("sent", 0) < record["size"]
            break
        if state == "open":
            _end_session(record["uri"])  # Google documents this for its other services, not for YouTube, so check
            state, value = _state(record["uri"], record["size"])
            if state == "gone" or state == "open" and value < record["size"]:
                break  # without the rest of the file it can't become a video
        if state == "done":
            video = value
            _note(path, video=video)
            break
        time.sleep(2)
    else:
        if not video:
            raise Temporary("YouTube is still busy with that upload.")
    if video:
        delete_video(video)
    finished(path)
    return video, certain


# ---------------------------------------------------------------- uploading

def clean_title(text):
    return " ".join(text.replace("<", "").replace(">", "").split())[:100].strip()


class _Body:
    """The rest of a file from offset, block by block; reports progress as it's read."""

    def __init__(self, file, offset, progress, cancelled):
        self.file, self.sent, self.progress, self.cancelled = file, offset, progress, cancelled
        file.seek(offset)

    def read(self):
        if self.cancelled():
            raise Cancelled
        self.progress(self.sent)  # everything before this block has been handed to the network
        try:
            data = self.file.read(BLOCK)
        except OSError as e:
            raise FileProblem("The video file couldn't be read.") from e
        self.sent += len(data)
        return data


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


def _open(path):
    try:
        return win.open_unshared(path)
    except OSError as e:
        raise FileProblem("Another program is still using that file, perhaps still recording it."
                          if getattr(e, "winerror", 0) == 32 else "That file can't be opened.") from e


def upload(path, title, description="", progress=lambda sent, size: None, cancelled=lambda: False,
           waiting=lambda seconds: None, channel_id=""):
    """Upload path as an unlisted video -> its id. The file is only read, and nothing can write to it meanwhile.

    With channel_id, refuses unless the sign-in is for that channel. An unfinished upload of the same file carries on
    where it stopped, under the title it started with. It stays in unfinished() until finished(path) is called, so
    call that once the id is safely saved.
    """
    path = Path(path).resolve()
    record = _read(SESSIONS).get(str(path), {})
    if record.get("discard"):
        discard(path)
        record = {}
    with _open(path) as f:
        info = path.stat()
        size, file = info.st_size, [info.st_size, info.st_mtime_ns, channel_id]
        if not size:
            raise FileProblem("That file is empty.")
        if record and record["file"] != file:  # the file or channel changed, so start again
            if not record.get("video"):
                try:
                    _end_session(record["uri"])
                except YouTubeError:
                    pass
            finished(path)
            record = {}
        if record.get("video"):
            progress(size, size)
            return record["video"]
        return _upload(f, path, size, file, record, title, description, progress, cancelled, waiting, channel_id)


def _upload(f, path, size, file, record, title, description, progress, cancelled, waiting, channel_id):
    uri, sent, saved = record.get("uri"), record.get("sent", 0), time.monotonic()
    offset = None if uri else 0       # None = ask YouTube how much it has
    fails, best, since = 0, 0, 0      # failures since the upload last got further, how far that was, since when
    checked, renew = not channel_id, False

    def tell(now):
        nonlocal sent
        sent = now
        progress(now, size)
        if time.monotonic() - saved > SAVE_EVERY:
            save()

    def save():
        nonlocal saved
        saved = time.monotonic()
        try:
            _note(path, sent=sent)
        except OSError:
            pass  # only used to show how far it got

    try:
        while True:
            if cancelled():
                raise Cancelled
            status, asked = 0, False  # 0 = connection lost
            try:
                if renew:
                    access_token(True)
                    renew = False
                if not checked:
                    now = channel()
                    if now["id"] != channel_id:
                        raise YouTubeError(f"Stopped: the sign-in is for {now['name']}, not the channel you confirmed.")
                    checked = True
                if not uri:
                    uri, offset = _start_session(path, size, title, description), 0
                    _note(path, new=True, file=file, uri=uri, title=title, description=description, size=size, sent=0,
                          channel=channel_id)
                    if cancelled():
                        raise Cancelled
                asked = offset is None
                if asked:
                    status, headers, body = _session(
                        "PUT", uri, {"Content-Range": f"bytes */{size}", "Content-Length": "0"}, cancelled=cancelled)
                else:
                    status, headers, body = _session(
                        "PUT", uri, {"Content-Range": f"bytes {offset}-{size - 1}/{size}",
                                     "Content-Length": str(size - offset)},
                        _Body(f, offset, tell, cancelled), cancelled)
            except (Temporary, OSError, http.client.HTTPException):
                pass
            if status in (200, 201):
                video, sent = json.loads(body)["id"], size
                _note(path, video=video, sent=size)
                progress(size, size)
                return video
            if status == 308:  # YouTube says how much it has; carry on from there
                offset = _received(headers)
                if offset > best:
                    best, fails = offset, 0
                elif not asked:
                    offset = None  # sent data, but none of it arrived: count that as a failure
                if offset is not None and offset < size:
                    continue
                offset = None
            elif status in (404, 410):  # YouTube no longer knows this upload: start it again
                finished(path)
                uri, best, sent = None, 0, 0
            elif status == 401:
                renew, offset = True, None
            elif status and status < 500 and status != 429:
                finished(path)
                raise _error(status, body)
            elif uri:
                offset = None
            if cancelled():
                raise Cancelled
            fails += 1
            if fails == 1:
                since = time.monotonic()
            if fails > MAX_FAILS and time.monotonic() - since > GIVE_UP:
                raise Temporary("The upload keeps getting cut off, so it's paused. Resume it to carry on.")
            delay = min(60, 2 ** min(fails - 1, 6)) + secrets.randbelow(1000) / 1000
            waiting(delay)
            end = time.monotonic() + delay
            while time.monotonic() < end:
                if cancelled():
                    raise Cancelled
                time.sleep(0.1)
    finally:
        save()
