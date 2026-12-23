"""블로그 사진 자리 → AI 이미지 채우기 (실제 이미지 호출 없이 가짜 생성기로)."""
import io

from PIL import Image

from ai_workers import blog_images, formatting
from core import repo


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (64, 48), (120, 160, 130)).save(buf, "PNG")
    return buf.getvalue()


def _campaign():
    cid = repo.insert_campaign("manual", memo="m")["id"]
    content = "첫 문단입니다.\n\n둘째 문단입니다.\n\n셋째 문단입니다."
    fmt = {"items": [
        {"id": 1, "type": "photo_hint", "after": "첫 문단입니다.", "caption": "따뜻한 햇살이 드는 창가"},
        {"id": 2, "type": "photo_hint", "after": "둘째 문단입니다.", "caption": "찻잔과 노트"},
    ]}
    repo.update_campaign(cid, content=content, content_format=fmt)
    return cid


def test_open_hints_in_document_order():
    cid = _campaign()
    c = repo.get_campaign(cid)
    caps = [h["caption"] for h in formatting.open_photo_hints(c["content"], c["content_format"])]
    assert caps == ["따뜻한 햇살이 드는 창가", "찻잔과 노트"]


def test_generate_places_images_and_logs(monkeypatch):
    cid = _campaign()
    prompts = []
    monkeypatch.setattr(blog_images, "plan", lambda c: {"slots": 2, "count": 2, "model": {"vendor": "google", "model_id": "m", "display_name": "m"},
                                                          "per_image": None, "total_usd": None})

    def fake(model_id, prompt, aspect):
        prompts.append(prompt)
        return _png(), ".png", {"in": 1, "out": 2}

    res = blog_images.generate(cid, generate_fn=fake)
    assert res["made"] == 2 and res["placed"] == 2
    c = repo.get_campaign(cid)
    assert c["content"].count("[IMAGE:") == 2
    assert not [i for i in c["content_format"]["items"] if i["type"] == "photo_hint"]
    assert len(c["storage_file_paths"]) == 2
    caps = [i for i in c["content_format"]["items"] if i["type"] == "photo_caption"]
    assert [i["path"] for i in caps] == c["storage_file_paths"]
    assert caps[0]["caption"] == "따뜻한 햇살이 드는 창가 (AI로 만든 이미지)"
    assert "NO TEXT" in prompts[0] and "햇살" in prompts[0]


def test_failure_stops_and_keeps_remaining_slots(monkeypatch):
    cid = _campaign()
    monkeypatch.setattr(blog_images, "plan", lambda c: {"slots": 2, "count": 2, "model": {"vendor": "google", "model_id": "m", "display_name": "m"},
                                                          "per_image": None, "total_usd": None})
    calls = []

    def fake(model_id, prompt, aspect):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("boom")
        return _png(), ".png", {}

    res = blog_images.generate(cid, generate_fn=fake)
    c = repo.get_campaign(cid)
    assert res["made"] == 1 and len(res["failed"]) == 1
    assert c["content"].count("[IMAGE:") == 1
    assert len([i for i in c["content_format"]["items"] if i["type"] == "photo_hint"]) == 1


def test_no_model_means_disabled_message():
    est = {"slots": 2, "count": 2, "model": None, "per_image": None, "total_usd": None}
    assert "이미지 생성" in blog_images.describe(est)


def test_user_written_scene_is_used_as_is_without_variation_axes(monkeypatch):
    """확인 창에서 고쳐 쓴 자리는 쓴 그대로(장소·빛·시점 자동 축 없이), 안전 규칙은 붙고, 사진 설명도 그 문장으로."""
    cid = _campaign()
    monkeypatch.setattr(blog_images, "plan", lambda c: {"slots": 2, "count": 2, "model": {"vendor": "google", "model_id": "m", "display_name": "m"},
                                                          "per_image": None, "total_usd": None})
    prompts = []
    blog_images.generate(cid, generate_fn=lambda m, p, a: (prompts.append(p), (_png(), ".png", {}))[1],
                         scenes={1: "바닷가 노을 아래 빈 벤치"})
    assert "Camera:" in prompts[0] and "Camera:" not in prompts[1]
    assert "Setting:" not in prompts[0]                 # 설명에 이미 장소(창가)가 있으면 무작위 장소를 붙이지 않음
    assert "바닷가 노을 아래 빈 벤치" in prompts[1] and "NO TEXT" in prompts[1] and "written by the user" in prompts[1]
    caps = [i["caption"] for i in repo.get_campaign(cid)["content_format"]["items"] if i["type"] == "photo_caption"]
    assert caps == ["따뜻한 햇살이 드는 창가 (AI로 만든 이미지)", "바닷가 노을 아래 빈 벤치 (AI로 만든 이미지)"]
    assert blog_images.slot_captions(repo.get_campaign(cid)) == []          # 다 채웠으면 남은 자리 없음


def test_upfront_question_only_without_photos_and_with_an_image_model():
    cid = _campaign()
    assert blog_images.upfront(repo.get_campaign(cid)) is None              # 이미지 모델이 없으면 묻지 않음
    repo.set_slot("image", repo.upsert_model("google", "img-x", "이미지", ["image"], per_image=0.04))
    info = blog_images.upfront(repo.get_campaign(cid))
    assert info["max_count"] == blog_images.MAX_IMAGES and abs(info["max_usd"] - 0.16) < 1e-9
    assert "최대 4곳" in blog_images.describe_upfront(info) and "$0.16" in blog_images.describe_upfront(info)
    repo.update_campaign(cid, storage_file_paths=["202612/a.jpg"])
    assert blog_images.upfront(repo.get_campaign(cid)) is None              # 사진을 올렸으면 묻지 않음
