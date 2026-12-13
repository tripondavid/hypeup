"""Export for editing programs: EDL, Final Cut 7 XML (Premiere, Resolve), subtitles and the full package."""
import io
import re
import xml.etree.ElementTree as ET
import zipfile

from contracts.schemas import TranscriptWord
from hypeup_api import export

from .test_m1 import auth
from .test_m2 import app_client, put_demo_clips, upload_footage  # noqa: F401  (app_client is a fixture)

BRAND = "usr_brand_volt"


def made(client, app):
    put_demo_clips(app)
    footage = upload_footage(client, seconds=48).json()["id"]
    clips = client.post(f"/footage/{footage}/clips", headers=auth(client, BRAND), json={"mode": "HIGHLIGHTS"}).json()
    store = app.state.store
    first = store.get_clip(clips[0]["id"])
    words = [("Energie", 0.2, 0.6), ("toata", 0.7, 1.0), ("noaptea", 1.1, 1.6), ("la", 3.0, 3.1), ("Sunwave", 3.2, 3.8)]
    store.save_clip(first.model_copy(update={"transcriptWords": [TranscriptWord(word=w, start=s, end=e) for w, s, e in words]}))
    return footage, clips


def test_timecodes():
    assert export.timecode(3661.4, 25) == "01:01:01:10"  # 0.4 s = 10 frames at 25 fps
    assert export.timecode(1.0, 29.97) == "00:00:01:00" and export.timebase(29.97) == (30, True)
    assert export.ascii_text("Pregătiri pentru hackathon\nok") == "Pregatiri pentru hackathon ok"


def test_edl_is_cmx3600(app_client):
    client, app = app_client
    footage, clips = made(client, app)
    r = client.get(f"/footage/{footage}/export/edl", headers=auth(client, BRAND))
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment;")
    text = r.text
    assert text.startswith("TITLE: HypeUp - ") and "FCM: NON-DROP FRAME" in text
    events = re.findall(r"^(\d{3})  AX       AA/V  C        (\S+) (\S+) (\S+) (\S+)\r$", text, re.M)
    assert [e[0] for e in events] == [f"{n:03d}" for n in range(1, len(clips) + 1)]
    assert events[0][3] == "01:00:00:00" and all(events[n][3] == events[n - 1][4] for n in range(1, len(events)))
    assert text.count("* FROM CLIP NAME: ") == len(clips)


def test_xml_opens_as_a_timeline(app_client):
    client, app = app_client
    footage, clips = made(client, app)
    r = client.get(f"/footage/{footage}/export/xml", headers=auth(client, BRAND))
    root = ET.fromstring(r.content)
    assert root.tag == "xmeml" and root.get("version") == "4"
    video = root.findall("./sequence/media/video/track/clipitem")
    audio = root.findall("./sequence/media/audio/track/clipitem")
    assert len(video) == len(audio) == len(clips)
    assert video[0].find("file/pathurl").text.startswith("file://localhost/")
    assert int(video[0].find("start").text) == 0 and int(video[1].find("start").text) == int(video[0].find("end").text)
    assert all(int(c.find("out").text) > int(c.find("in").text) for c in video)


def test_subtitles_and_package(app_client):
    client, app = app_client
    footage, clips = made(client, app)
    srt = client.get(f"/clips/{clips[0]['id']}/export/srt", headers=auth(client, BRAND))
    assert srt.status_code == 200
    assert srt.text.startswith("1\n00:00:00,200 --> 00:00:01,600\nEnergie toata noaptea\n")
    assert "2\n00:00:03,000 --> 00:00:03,800\nla Sunwave" in srt.text  # a pause starts a new line
    assert client.get(f"/clips/{clips[1]['id']}/export/srt", headers=auth(client, BRAND)).json()["error"]["code"] == "NO_TRANSCRIPT"
    assert client.get(f"/clips/{clips[0]['id']}/export/srt", headers=auth(client, "usr_inf_andrei")).status_code == 200
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/footage/{footage}/export/zip", headers=auth(client, BRAND)).content))
    names = z.namelist()
    assert any(n.startswith("recording/") for n in names) and "HOW-TO-IMPORT.txt" in names
    assert sum(n.startswith("clips/") and n.endswith(".mp4") for n in names) == len(clips)
    assert sum(n.endswith(".srt") for n in names) == 1 and any(n.endswith(".xml") for n in names) and any(n.endswith(".edl") for n in names)
    assert "recording/" in z.read(next(n for n in names if n.endswith(".xml"))).decode()


def test_only_the_owner_brand(app_client):
    client, app = app_client
    footage, _ = made(client, app)
    for user in ("usr_brand_nordic", "usr_inf_andrei"):
        assert client.get(f"/footage/{footage}/export/zip", headers=auth(client, user)).status_code == 403
    empty = upload_footage(client, seconds=30).json()["id"]
    assert client.get(f"/footage/{empty}/export/edl", headers=auth(client, BRAND)).json()["error"]["code"] == "NO_CLIPS"
