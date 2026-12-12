# Live capture tests

> [2026-12-12 13:06] [@dorianpop1512@gmail.com] First trials of capturing a TikTok or Instagram Live from its link. Experiment only: live ingest is still out of the MVP.

[2026-12-12 13:06] [@dorianpop1512@gmail.com] Results on December 12, 2026:

| Check | Result |
| --- | --- |
| TikTok Live link (yt-dlp + FFmpeg) | Captured 60 s of one 720p live with sound, in 9-12 s clips. No login or Apify. Not tested on a vertical phone live. |
| Instagram Live (Apify `memo23/instagram-live-monitor`) | **Unproven.** The actor reported all 30 accounts checked as offline, so no real live was captured. |
| DASH test streams, the format Instagram uses | FFmpeg 6.1 captured the one with a segment timeline and got no video from the one with numbered segments. |
| Deepgram on one 12 s clip | 1.5 s, 39 timed words. Accuracy not checked. |
| Gemini on the same clip | 2.6 s, about $0.0006. Summary mostly right. Logo box was wrong at the reported time and the undefined highlight score is not usable. |

[2026-12-12 13:06] [@dorianpop1512@gmail.com] Next: try single frames plus the sponsor's logo image, and ask for the `reasonTag` values instead of a score. Use lives you have permission to capture.

## Clips from a running live (L2)

[2026-12-12 14:00] [@dorianpop1512@gmail.com] `live_to_event.py` records a TikTok Live and, every 30 s, uploads the finished part to an event and asks for highlight clips. They show up in the event's Clips tab on their own.

```sh
python scripts/live-capture/live_to_event.py https://www.tiktok.com/@USERNAME/live --event cmp_sunwave_volt --minutes 3
python scripts/live-capture/live_to_event.py --rehearse uploads/demo/festival-fixture.mp4 --event cmp_sunwave_volt --minutes 1
```

[2026-12-12 14:00] [@dorianpop1512@gmail.com] The second command plays a local video at normal speed, to test without a live. The api must be running, and the web app needs `NEXT_PUBLIC_USE_MOCK=false`. At the end it prints how long clips took from the moment to playable (L4).

[2026-12-12 14:00] [@dorianpop1512@gmail.com] Tested with `--rehearse`, the real api and a stand-in for the ai-worker: clips were ready about 33 s after the moment, while the recording was still running. Most of that is the 30 s window. Not tested yet: our own phone live (L1, L3), the real ai-worker, cost per live minute. A line said exactly where two windows meet is cut in two.

## From the web app

[2026-12-12 14:48] [@dorianpop1512@gmail.com] The event's **Clips** tab has a **Connect a live** box with two sources: a TikTok Live link (runs `live_to_event.py` on the computer that runs the web app) and a camera test (the browser films and sends 30 s parts). It needs `NEXT_PUBLIC_USE_MOCK=false`, the api, the ai-worker, FFmpeg and yt-dlp. A hosted web app can't record.

[2026-12-12 14:48] [@dorianpop1512@gmail.com] **Clip when someone says** a phrase in Romanian: `phrase.py` transcribes each part with Deepgram (paid call), finds the phrase even with small transcript mistakes or missing diacritics, and clips the 10 s around it.

[2026-12-12 14:48] [@dorianpop1512@gmail.com] Tested with the real api and ai-worker (`MOCK_AI=true`) and a generated Romanian voice: the phrase was said 3 times and gave 3 clips, about 40 s after the moment. Not tested yet: a real TikTok Live (L1, L3), a real voice over loud music.

[2026-12-12 15:26] [@dorianpop1512@gmail.com] A live can look for three things, alone or together: Cristian's **Highlights**, his **Sponsor** mode (the event's logo is on screen) and a phrase. In the script: `--modes HIGHLIGHTS,SPONSOR` and `--phrase "..."`. Every 30 s part is uploaded once and sent to `/footage/{id}/clips` once per mode. With `MOCK_AI=true` the worker pretends to see the logo in one moment of every part; real logo detection needs `MOCK_AI=false` (paid Gemini calls).
