# Playing video in chat

`open_player` shows a video inside the chat. When a job in this conversation is already Done and has a playable URL, call it in the same reply as `list_jobs`. Do not only paste the link.

Pass `source_url` from `list_jobs` or `get_job_status_detailed`. Optional `poster_url` is an image shown before playback. Optional `source_type` is a MIME hint (`video/mp4`, `video/webm`, `application/x-mpegURL`, `application/dash+xml`); omit it and the player infers one. Optional `title` is a label.

## Which URL to pass

- Progressive `.mp4` and `.webm` play.
- A public HLS or DASH manifest (`.m3u8` / `.mpd`) plays in some clients and not in others. The call still succeeds. Do not retry `open_player` on that URL and do not transcode only to get a player.
- A manifest must be a public URL. A presigned one does not play: the signature covers only the playlist, and its segments fail to load. Pass the public URL of the same playlist. Do not transcode to MP4 to avoid this.
- A public Media Storage object plays from `cdn_url` on `list_objects`.
- A private progressive file (`.mp4` / `.webm`, no `cdn_url`) plays from the URL returned by `get_download_url`. Pass that URL unchanged.
- A private HLS or DASH manifest cannot play. Do not substitute a presigned URL.
- Job output on temporary storage stays valid for playback for about 24 hours.
- QuickTime / `.mov` does not play. Do not retry `open_player`. Tell the user playback needs MP4, then submit `output: "mp4"` (not `repack` with `container: "mov"`) and open the resulting `.mp4`.

The player accepts Qencode-hosted video and poster URLs: Qencode storage and CDN hosts, plus public Media Storage hosts `*.media-storage.us-west.qencode.com` and `*.media-storage.eu-central.qencode.com`.

A URL on another host still returns a result. `client_note` says this chat can only play Qencode-hosted video, and the card shows that sentence instead of a player. Do not transcode or upload the file unless the user asks. Do not retry `open_player` on that URL. A public Media Storage object in us-west or eu-central uses `cdn_url`.

## When the result has client_note

Tell the user that sentence in the same reply. Do not improvise a workaround.

- Presigned manifest: call `open_player` again on the public URL of the same playlist.
- QuickTime / `.mov`: do not retry. Submit `output: "mp4"` and open that file.
- Unlisted origin: the note is the result, not an error. Do not retry.

Some clients put the player in a collapsed tool-call block. The user sees no video until they expand it. `client_note` says so when that applies.

Signed-cookie and DRM playback do not work in the chat. Live playback URLs on `play-<id>.qencode.com` are not accepted. Give the user the URL from `list_live_streams` instead.
