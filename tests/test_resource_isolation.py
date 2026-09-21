"""资源文件隔离：美团可见全部，其他账号仅本人质检报告。"""

from __future__ import annotations

from backend.auth.resource_isolation import (
    can_view_all_resources,
    filter_video_review_resource_files,
    user_can_access_video_review_report,
)


def test_meituan_and_admin_see_all() -> None:
    assert can_view_all_resources({"id": 1, "display_name": "美团", "username": "111", "is_admin": False})
    assert can_view_all_resources({"id": 2, "display_name": "系统管理员", "username": "admin", "is_admin": True})
    assert not can_view_all_resources({"id": 4, "display_name": "孟云飞", "username": "mengyunfei", "is_admin": False})
    assert not can_view_all_resources(None)


def test_filter_keeps_only_matching_job_prefix(monkeypatch) -> None:
    files = [
        {"name": "aaaa1111bbbb2222_质检报告.xlsx", "path": "/tmp/aaaa1111bbbb2222_质检报告.xlsx"},
        {"name": "cccc3333dddd4444_质检报告.xlsx", "path": "/tmp/cccc3333dddd4444_质检报告.xlsx"},
    ]

    def fake_index(_owner_id: int):
        return set(), {"aaaa1111bbbb2222"}

    monkeypatch.setattr(
        "backend.auth.resource_isolation._owner_job_index",
        fake_index,
    )
    user = {"id": 4, "display_name": "孟云飞", "username": "mengyunfei", "is_admin": False}
    kept = filter_video_review_resource_files(files, user)
    assert [f["name"] for f in kept] == ["aaaa1111bbbb2222_质检报告.xlsx"]
    assert user_can_access_video_review_report(
        user, path=files[0]["path"], name=files[0]["name"]
    )
    assert not user_can_access_video_review_report(
        user, path=files[1]["path"], name=files[1]["name"]
    )
