# Night Uploader

A Windows app that archives your own gameplay videos: it uploads finished recordings to your own
YouTube channel overnight, and will sort them into playlists.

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
- Videos upload in the order they were created. A file without a real creation date goes by the date in its name, like
  `CoD 19-07-26 19-51` (day first).
- The Queue page follows your Queue folder live, folders inside it too, and shows how far each upload is.
- On Summary, **Up next** shows the whole queue in upload order, 5 to a page. **Pause** on a waiting video makes the queue pause when it gets there. **Remove** takes a video out of the
  queue, or deletes it from your channel if it's there. It never deletes the file on your PC.
- **Cancel upload** also removes it from YouTube. If the video had already finished, it's deleted and the app checks that
  it's gone. If that can't be done right away, e.g. offline, the app keeps trying. The file on your PC isn't touched.

Closing the window keeps the app running in the tray, by the clock. Right-click its icon and choose **Quit** to close it
completely. **Close to tray** and **Start with Windows** are in Settings.

## Overnight

On the Schedule page, set a time and switch on **Upload overnight**. Every day at that time Windows wakes the PC, the app
uploads the queue, and the PC goes back to sleep, or shuts down if you choose that.

- The PC must be asleep, not shut down, and you must be signed in to Windows. Locked is fine.
- If the PC was already on, that night is skipped, unless you switch on **Upload even if the PC is on**. Then the queue
  uploads anyway: a notification and a flashing taskbar button tell you, and the PC stays on afterwards.
- If you start using the PC during a run, it stays on afterwards, unless you choose otherwise.
- It can finish when the queue is empty, or at a set time: choose whether an upload that isn't done
  then is paused until the next night, or finished first.
- After shutting down, the PC can't wake itself for the next night until you turn it on and put it to sleep again.
- The app doesn't have to be open. Summary shows how the last run went.

Switch it off before deleting the app's folder, or Windows keeps waking the PC.

## Upload speed

The Upload speed page tests your connection and shows how long your average 1080p and 720p video, and the whole queue,
should take. The averages come from the videos on your channel, or in the queue if there are none there. Once a speed is
known, each video in the queue shows its expected upload time too. Every upload of more than a few seconds updates it.

The test sends random data to Cloudflare (speed.cloudflare.com) for about 10 seconds. It can't run during an upload.

## Thumbnails

The Thumbnails page lists every video on your channel. Filter by visibility or date, or search, then click the ones you
want (Shift-click for a range).

- **Titles**: add a number to the end, e.g. "- Part {n}", or replace the title. `{n}` is where the number goes. You see
  every new title before anything changes, and **Undo last title change** puts them back.
- **Thumbnail**: choose or drop in one picture for all of them. The app can't bring the old thumbnails back.
- YouTube's daily allowance covers about 90 videos a day with both, or 180 with one of the two.

Playlists and automatic titles aren't built yet.

## Wake Test

Double-click `Wake Test.pyw` to check that your PC can put itself to sleep and wake itself up again.

## Links

- [Homepage](https://kiwamasi.github.io/night-uploader/)
- [Privacy policy](https://kiwamasi.github.io/night-uploader/privacy.html)

Not affiliated with or endorsed by YouTube or Google.
