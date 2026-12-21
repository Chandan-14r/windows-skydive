"""Tests for multi-platform social post organizer, local media discovery, and API security."""
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.pairing import BASE, SITE
from app.services import skydive_engine, skydive_social_poster


def test_parse_social_post_commands_and_safety():
    p1 = skydive_social_poster.parse_social_post_command(
        "post to reddit, instagram and twitter about launching Windows Skydive with pics"
    )
    assert p1 is not None
    assert p1["platforms"] == ["reddit", "instagram", "x"]
    assert p1["media_wanted"] is True
    assert p1["media_kind"] == "image"
    assert "Windows Skydive" in p1["topic"]

    p2 = skydive_social_poster.parse_social_post_command(
        "post in r/windows about my new release with 2 screenshots"
    )
    assert p2 is not None
    assert p2["platforms"] == ["reddit"]
    assert p2["subreddit"] == "r/windows"
    assert p2["folder_hint"] == "screenshots"
    assert p2["media_count"] == 2

    p3 = skydive_social_poster.parse_social_post_command(
        "upload latest video from Videos to youtube and instagram"
    )
    assert p3 is not None
    assert p3["platforms"] == ["youtube", "instagram"]
    assert p3["media_kind"] == "video"
    assert p3["folder_hint"] == "videos"

    # Never hijack WhatsApp messages or YouTube comments
    assert skydive_social_poster.parse_social_post_command("send hi to Mom on WhatsApp") is None
    assert skydive_social_poster.parse_social_post_command("add a YouTube comment saying Great video") is None

    # Routed through engine fast path
    eng = skydive_engine._parse_fast_path_intent("post to reddit and twitter about my app with pics")
    assert eng is not None and eng["kind"] == "social_post"


def test_discover_local_media_and_path_guard(tmp_path):
    pics = tmp_path / "Pictures"
    shots = pics / "Screenshots"
    vids = tmp_path / "Videos"
    secret_dir = tmp_path / "Secrets"
    for d in (pics, shots, vids, secret_dir):
        d.mkdir(parents=True)

    (pics / "sunset_beach.jpg").write_bytes(b"img1")
    (shots / "skydive_demo.png").write_bytes(b"img2")
    (vids / "launch_clip.mp4").write_bytes(b"vid1")
    (pics / "malware.exe").write_bytes(b"bad")
    outside = secret_dir / "private.png"
    outside.write_bytes(b"secret")

    roots = [("screenshots", shots.resolve()), ("pictures", pics.resolve()), ("videos", vids.resolve())]
    with patch.object(skydive_social_poster, "get_approved_media_roots", return_value=roots):
        assert skydive_social_poster.is_safe_media_path(str(pics / "sunset_beach.jpg")) is not None
        assert skydive_social_poster.is_safe_media_path(str(pics / "malware.exe")) is None
        assert skydive_social_poster.is_safe_media_path(str(outside)) is None

        imgs = skydive_social_poster.discover_local_media("skydive", kind="image", limit=5)
        assert imgs[0]["name"] == "skydive_demo.png"
        assert all(i["kind"] == "image" for i in imgs)

        videos = skydive_social_poster.discover_local_media("", kind="video", limit=5)
        assert len(videos) == 1 and videos[0]["name"] == "launch_clip.mp4"


def test_organize_social_posts_fallback_and_ai_json():
    media = [{"id": "abc", "path": "C:/fake/demo.png", "name": "demo.png", "folder": "screenshots",
              "kind": "image", "size_bytes": 100, "modified_at": "2026-12-20T10:00:00", "match_reason": "Recent"}]
    with patch.object(skydive_social_poster, "discover_local_media", return_value=media), \
         patch.object(skydive_social_poster.skydive_providers, "compose_text_sync", return_value={"ok": False, "text": ""}):
        res = skydive_social_poster.organize_social_posts(
            "Launching Windows Skydive v1.2 — open-source desktop AI",
            ["reddit", "x", "instagram"],
            media_wanted=True,
        )
    assert res["ok"] is True
    assert res["provider"] == "local-formatter"
    assert len(res["drafts"]) == 3
    by_p = {d["platform"]: d for d in res["drafts"]}
    assert by_p["reddit"]["title"] and by_p["reddit"]["subreddit"].startswith("r/")
    assert len(by_p["x"]["body"]) <= 280
    assert by_p["instagram"]["hashtags"]

    ai_json = '{"reddit":{"title":"Show HN/Reddit: Skydive v1.2","body":"Full breakdown!","hashtags":["AI"],"subreddit":"r/windows"},"x":{"title":"","body":"Just shipped Skydive v1.2! #AI","hashtags":["#AI"],"subreddit":""}}'
    with patch.object(skydive_social_poster, "discover_local_media", return_value=media), \
         patch.object(skydive_social_poster.skydive_providers, "compose_text_sync",
                      return_value={"ok": True, "text": ai_json, "provider": "openai_compat", "model": "gpt-4o-mini"}):
        res2 = skydive_social_poster.organize_social_posts(
            "Skydive v1.2 launch", ["reddit", "x"], media_wanted=False
        )
    assert res2["provider"] == "openai_compat"
    assert res2["drafts"][0]["title"] == "Show HN/Reddit: Skydive v1.2"
    assert res2["drafts"][0]["subreddit"] == "r/windows"


def test_social_api_routes_and_pairing_isolation(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    roots = [("screenshots", tmp_path.resolve())]
    with patch.object(skydive_social_poster, "get_approved_media_roots", return_value=roots), \
         patch.object(skydive_social_poster.skydive_providers, "compose_text_sync", return_value={"ok": False, "text": ""}), \
         TestClient(app, base_url="http://127.0.0.1:8000") as client:
        # Local loopback works
        m = client.get(BASE + "/social/media")
        assert m.status_code == 200 and m.json()["count"] == 1
        prev = client.get(BASE + "/social/media-preview", params={"path": str(img)})
        assert prev.status_code == 200 and prev.headers["content-type"] == "image/png"
        org = client.post(BASE + "/social/organize", json={"topic": "Hello world", "platforms": ["reddit", "x"], "media_wanted": True})
        assert org.status_code == 200 and len(org.json()["drafts"]) == 2
        prep = client.post(BASE + "/social/prepare", json={
            "platform": "reddit", "title": "Hello", "body": "World", "media_paths": [str(img)], "open_browser": True
        })
        assert prep.status_code == 200 and prep.json()["ok"] is True

        # Remote paired origin strictly blocked (403)
        for path in ("/social/media", "/social/media-preview"):
            assert client.get(BASE + path, headers={"Origin": SITE}).status_code == 403
        for path in ("/social/organize", "/social/prepare", "/social/copy-media"):
            assert client.post(BASE + path, headers={"Origin": SITE}, json={}).status_code == 403
