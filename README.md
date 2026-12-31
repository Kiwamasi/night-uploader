# Night Uploader

A Windows app that archives your own gameplay videos: it shrinks finished recordings, uploads them to your own
YouTube channel, and sorts them into playlists.

**In development.** It isn't ready to use yet.

## Requirements

- Windows (it doesn't run on anything else)
- Python 3.10+
- PySide6: `pip install PySide6`
- ffmpeg on PATH, for video pictures and lengths

## Open it

Double-click `Night Uploader.pyw`, or make a shortcut with the app's icon first:
`powershell -ExecutionPolicy Bypass -File tools\create_shortcut.ps1` (add `-Desktop` or `-StartMenu` to put it there too).

Choose a Queue and a Done folder, sign in and confirm your
channel. Then click a video to upload just that one, or press **Upload all** to do the whole queue, one after another.
Everything is uploaded as unlisted, and files move from Queue to Done once YouTube confirms it.

- **Pause** stops an upload; **Resume** carries on where it stopped, even after closing the app. YouTube only keeps an
  unfinished upload for a limited time, after which it starts again from the beginning. The app checks paused uploads
  when it opens, and every 10 minutes.
- **Cancel upload** also removes it from YouTube. If the video had already finished, it's deleted and the app checks that
  it's gone. If that can't be done right away, e.g. offline, the app keeps trying. The file on your PC isn't touched.

## Overnight

On the Schedule page, set a time and switch on **Upload overnight**. Every day at that time Windows wakes the PC, the app
uploads the queue, and the PC goes back to sleep.

- The PC must be asleep, not shut down, and you must be signed in to Windows. Locked is fine.
- If the PC was already on, that night is skipped. If you start using it during a run, it stays on afterwards.
- It can finish when the queue is empty, or at a set time: an upload that isn't done then carries on the next night.
- The app doesn't have to be open. Summary shows how the last run went.

Shrinking to 720p, playlists and automatic titles aren't built yet.

## Wake Test

Double-click `Wake Test.pyw` to check that your PC can put itself to sleep and wake itself up again.

## Links

- [Homepage](https://kiwamasi.github.io/night-uploader/)
- [Privacy policy](https://kiwamasi.github.io/night-uploader/privacy.html)

Not affiliated with or endorsed by YouTube or Google.
