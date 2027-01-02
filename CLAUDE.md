# Night Uploader

A Windows app that archives the user's own gameplay to their own YouTube channel overnight. In development:
uploading, the overnight run and the wake test are built; playlists and automatic titles aren't.

## Rules

- Never make or change anything without asking the user first.
- Short replies, answer first. Look facts up; don't guess.
- No repeat sign-ins, no nightly manual steps, no batch files. A proper app.
- No new dependencies unless the user agrees.
- Never move, change or delete the user's videos except as they've agreed.
- **This repo is public.** Never commit, print or open the Google key file (`client_secret*.json`), tokens, logs,
  state files or videos. Resumable-upload session URIs count as secrets too. Keep private details out of this file.
- `..\Video Cutter` is a separate project: read only.

## Planned behaviour (built, except playlists in step 4)

1. The user sets a wake time. Task Scheduler wakes the PC from sleep.
2. If the PC was already on, assume it's in use and skip tonight, unless the setting `even_if_on` is on: then upload
   anyway, tell the user (`Window.tell_running`: notification, flashing taskbar button) and always leave the PC on.
3. Check a queue folder. If it's empty, go back to sleep.
4. For each video (Video Cutter does any shrinking, not this app): upload as **unlisted**, add it to that game's playlist, move the
   original out of the queue.
5. Sleep when done (or shut down: setting `after`), unless the user has started using the PC (their choice on the Schedule page).

Titles are automatic (game, date, part). The home upload speed is the bottleneck, so file size matters most.

## Stack

Python 3.10+, PySide6, ffmpeg + ffprobe on PATH (only for pictures, lengths and resolutions). Dark Qt Fusion style matching Video Cutter,
which makes the recordings. Its exports are lossless and large by default; it can also export 1080p or 720p.

## Layout

- `Wake Test.pyw`: double-click launcher. Runs `app/wake_test.py` and shows errors in a message box, because there is
  no console. Use the same pattern for new launchers.
- `app/win.py`: the Windows parts, ctypes and command-line tools only (no Qt). Wake task (`create_wake_task`,
  `delete_task`), wake timers, logon screen after sleep, `sleep_pc`, `keep_awake`, `wake_screen`, `click_window`.
- `app/wake_test.py`: `SetupWindow` starts the test and sleeps the PC; the scheduled task reopens the script with
  `--woke`, which shows `WokeWindow`. They share `wake_test_state.json` and `wake_test_log.txt` (gitignored).
- `Night Uploader.pyw` / `app/main.py`: the app's window (`Window`): Queue, Summary (uploading now, up next, history), Schedule, PC check,
  Log and Settings in the sidebar; Upload opens from a queue card or the top bar. Choices for unbuilt features are saved in QSettings and labelled "Not used yet". Uploading and the schedule stay off until
  a Queue and a Done folder are both chosen (`folders_ready`). Subfolders of the queue folder count as games. Uploads are off until the user confirms the
  channel (`right_channel`), and `youtube.upload` checks it again with YouTube each time.
- The Queue page shows the queue folder itself: `watch_folder` looks every 3 seconds, `scan_folder` goes through every
  folder inside, except Done.
- `app/night.py`: the overnight run. Windows' daily task "Night Uploader" starts `Night Uploader.pyw --night`; `main()`
  passes that on to the window if one is already open (`QLocalServer`, which has to confirm it), else opens one. `why_not` skips the night unless
  the PC woke within `JUST_WOKE` seconds (`already_on`) or `even_if_on` is set. `Night` then waits for the network, starts the window's own
  queue run, and sleeps the PC after a countdown unless someone is there (`win.idle`).
- `app/theme.py`: colours, style sheet, icons (Windows' icon font), logo. YouTube-like, but never YouTube's or
  Google's logos. `app/widgets.py`: cards, card grid, switches, setting rows.
- The Schedule page holds only what belongs to the overnight run; everything else goes in Settings.
- Closing the window hides it in the tray unless that's switched off (`Window.use_tray`, only set up by `main()`); Quit really closes. "Start with
  Windows" is an entry in the user's `Run` registry key that starts the app with `--tray`.
- `tools/make_icon.py` writes `app/icon.ico` from `theme.draw_logo`; run it after changing the drawing.
  `tools/create_shortcut.ps1` makes the Windows shortcut (gitignored).
- `app/files.py`: `made_on` and `upload_order` decide the queue's order (creation date, then the date in the name).
  `move_to_done`: after an upload from the queue is confirmed unlisted, its file moves to the same
  subfolder of Done, never replacing anything (agreed with the user). Files picked from elsewhere are left alone.
- `app/speed.py`: the Upload speed page (`Speed`) and `measure`, which posts random data to Cloudflare over one connection.
  The setting `speed` holds the last speed, from a test or a real upload (`Speed.uploaded`), and every estimate uses it
  (`Window.estimate`). Average videos come from `youtube.file_sizes` (the owner-only `fileDetails` part, 1 unit per 50).
- `app/videos.py`: the Thumbnails page (`Videos`): all the channel's videos, numbered titles and one thumbnail for many at
  once. Always previewed and confirmed first. `title_changes.json` (gitignored) holds the last batch, for undo.
  `edit_units` counts what the page has spent today, to leave quota for uploads.
- `app/log.py`: `night_uploader.log` (gitignored), shown on the Log page. Log anything worth knowing, never secrets.
- `app/youtube.py`: sign-in, channel, resumable uploads, status, deleting cancelled uploads. Standard library only, no
  Qt; never prints or logs. Private files it and the window write (gitignored): `token.json`, `upload_sessions.json`,
  `history.json`.
- `Upload Test.pyw` / `app/upload_test.py`: the first, small upload window. `main.py` uses its `Worker`.
- `docs/`: GitHub Pages site (homepage and privacy policy). Google's app settings link to both pages, so don't move or
  rename them. Keep the privacy policy true to what the app does.

## Uploads: how they stay safe

- `upload_sessions.json` holds one record per file, from the session's start until `youtube.finished(path)`. The window
  calls that last, after History, the unlisted check and the move, so a crash at any point resumes instead of uploading
  twice. `unfinished()` lists them without the session addresses.
- Pause = stop and keep the record. Cancel = `mark_discard` at once, then `discard`: ask the session what became of it,
  end it, or delete the video and confirm it's gone. Only ever delete an id that this very upload returned. A
  discard that fails stays marked; `Window.tidy` retries it at start and every 10 minutes.
- Google documents ending a session with DELETE for Cloud Storage, not for YouTube, so `discard` asks again afterwards.
  Without the rest of the file, an unfinished session can't become a video.
- `Worker.commit()` is the point of no return, just before the file moves. While the cancel question is open it waits.
- `win.open_unshared` keeps anything from writing to the file during its upload, and refuses one still being recorded.
- Error types decide what the queue run does: `FileProblem` skips that file, anything else (`Temporary` after its
  retries, `LimitReached`, `SignInNeeded`, wrong channel) ends the run and leaves the rest queued. So does a video that
  isn't confirmed unlisted.
- The run (`Window.all_clicked`, `step`) skips files changed in the last 2 minutes and ones the user removed
  (`skipped`), and pauses when it reaches one the user paused (`held`). Both are lists of paths in QSettings.
- Remove never deletes a file on the PC. In History it deletes the video from the channel, after asking.
- YouTube can fail or reject a video after accepting it, so `tidy` re-checks the last 7 days' uploads.
- `tidy` also asks YouTube about paused uploads (`youtube.check`): ready, finished or expired. Never ask about the one
  that's being sent. An expired one is forgotten, so its file is an ordinary one in the queue again. If everything
  had been sent it may have become a video, so that one is kept, marked, and left alone by the queue run.

## Windows notes

- The wake task runs once, only while the user is logged in (`InteractiveToken`), and is not run late if missed.
- `Window.set_schedule` makes the overnight task match the switch, at start too, and checks that it does
  (`task_exists`, `remove_task`). Tests must never touch the real task: stub these.
- `create_wake_task(daily=True)` makes the overnight task: every day, no time limit. The wake test's runs once and is
  stopped after 10 minutes.
- `sleep_pc()` returns only after the PC wakes again (False if Windows refused).
- `slept_total()` compared before and after tells real sleep from the PC having been on.
- `keep_awake(True)` also keeps the display on; pass `screen=False` for overnight work.
- Turning the logon screen after sleep on or off needs a one-time administrator prompt.

## Status

- Wake test: a real run passed on 31 Dec 2026 (slept 62 s, woke itself, task started 8 s late). Later edits (30 s
  default, PC stays awake afterwards) were only tested with simulated sleep.
- Google Cloud project: External user type, Desktop client. Key file is in the project root, gitignored, under the long
  name Google gave it, so find it with `client_secret*.json`.
- To confirm with the user: YouTube Data API v3 is enabled, and publishing status is "In production".

## Google facts (checked against Google's docs, 31 Dec 2026)

- Since 2 Nov 2026, uploads from unverified API projects are no longer locked to private, so no audit is needed for
  that. Source: https://developers.google.com/youtube/v3/revision_history (older pages may still give the old rule).
- Always set `status.privacyStatus="unlisted"`: leaving it out defaults to **public**. Read it back after upload.
- Default limits: 100 `videos.insert` calls a day per project, in their own quota bucket. Most other calls share
  10,000 units a day; playlist writes cost 50 each. Quotas reset at midnight Pacific Time.
- Each channel also has a daily upload limit (`uploadLimitExceeded`), separate from the API quota. The API docs give no
  number for it.
- Videos: at most 256 GB or 12 hours, whichever is less. Over 15 minutes needs a phone-verified account.
- A sign-in belongs to one channel. For a Brand Account channel, the Brand Account has to be picked at Google's sign-in,
  and it's listed under its own name, which can differ from the channel's. Apps can't choose the channel themselves.
- Titles: at most 100 characters, no `<` or `>`.
- With "Testing" status, sign-ins expire after 7 days. Otherwise a refresh token can still stop working, e.g. if revoked
  or unused for six months. The "unverified app" warning at sign-in is expected.
- `videos.update` with `part=snippet` clears whatever is left out (description, tags), so `youtube.set_title` reads the
  snippet first and sends it all back. It refuses if the title isn't the expected one, so a retry can't number twice.
- `thumbnails.set`: JPEG or PNG, 50 units, needs a verified account; channels have a daily limit, without a number.
- `videos.delete` works with the `youtube` scope and costs 50 units.
- Resumable uploads: save the session URI, ask the server how much it has (308 + `Range` header) and carry on from the
  next byte. Back off exponentially on 5xx errors.

## Upload test (built)

`Upload Test.pyw`: pick one short clip, sign in once in the browser (loopback redirect + PKCE), upload it as unlisted
with a progress bar, confirm the status through the API, then show the link.

- Request the `https://www.googleapis.com/auth/youtube` scope now, so playlists don't need a second sign-in.
- Store the token in a gitignored file.
- Only read the chosen clip.

Pass = the link opens in a private browser window. Don't build the full app until this passes.

## Ask the user before building the full app

- Latest finish time (e.g. 6am), or run until the queue is empty?
- If they start using the PC mid-upload, skip the sleep at the end?
- Keep or delete originals after upload?
- What to do with copyright-claimed videos?
