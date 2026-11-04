"""MacBook-only report folder preferences; no browser, database or paid model."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.plugins.tools_video_review import report_output, routes, service


@pytest.fixture
def isolated_report_settings(tmp_path, monkeypatch):
    cfg = tmp_path / "config" / "report-output.json"
    cfg.parent.mkdir()
    monkeypatch.setattr(report_output, "config_path", lambda: cfg)
    return cfg


def req(origin="http://127.0.0.1:5173", uid=3, client="127.0.0.1"):
    return SimpleNamespace(state=SimpleNamespace(user={"id": uid} if uid else
                           {"username": "video-review-plugin", "id": None}),
                           client=SimpleNamespace(host=client),
                           headers={"origin": origin} if origin else {})


def test_save_and_load_per_backend_config(isolated_report_settings, tmp_path):
    out = tmp_path / "review_output"
    out.mkdir()
    saved = report_output.save_output_folder(str(out))
    assert saved["directory"] == str(out)
    assert saved["configured"] and saved["available"]
    assert saved["scope"] == "this_backend_only"
    assert isolated_report_settings.is_file()
    assert json.loads(isolated_report_settings.read_text())["directory"] == str(out)


def test_invalid_folders_rejected_without_changing_config(isolated_report_settings, tmp_path):
    good = tmp_path / "good"
    good.mkdir()
    report_output.save_output_folder(str(good))
    for value in ("", "../relative", "/", str(tmp_path / "not_here"), "\x00"):
        with pytest.raises((ValueError, OSError)):
            report_output.save_output_folder(value)
    assert report_output.get_output_config()["directory"] == str(good)


def test_local_routes_allow_logged_in_local_only(isolated_report_settings, tmp_path):
    good = tmp_path / "out"
    good.mkdir()
    saved = routes.set_local_report_output(req(), routes.ReportOutputFolderBody(directory=str(good)))
    assert saved["directory"] == str(good)
    assert routes.local_report_output(req())["configured"]
    for request in (req(uid=None), req(client="192.168.1.22"),
                    req(origin="http://192.168.1.10:5173")):
        with pytest.raises(HTTPException) as exc:
            routes.set_local_report_output(request, routes.ReportOutputFolderBody(directory=str(good)))
        assert exc.value.status_code == 403


def test_real_folder_chooser_is_only_user_initiated(isolated_report_settings, tmp_path, monkeypatch):
    out = tmp_path / "output"
    out.mkdir()
    seen = []
    monkeypatch.setattr(report_output.sys, "platform", "darwin")
    monkeypatch.setattr(report_output.subprocess, "run",
                        lambda args, **kw: (seen.append(args) or
                         SimpleNamespace(returncode=0, stdout=str(out) + "\n", stderr="")))
    chosen = routes.choose_local_report_output(req())
    assert chosen["directory"] == str(out)
    assert len(seen) == 1 and seen[0][0] == "osascript"
    assert not isolated_report_settings.exists(), "chooser must not save without Save click"


def test_copy_creates_dated_folder_without_overwriting_internal_original(isolated_report_settings, tmp_path):
    external = tmp_path / "external"
    external.mkdir()
    report_output.save_output_folder(str(external))
    internal = tmp_path / "internal.xlsx"
    internal.write_bytes(b"original xlsx bytes")
    sha = hashlib.sha256(internal.read_bytes()).hexdigest()
    result = report_output.copy_to_custom_folder(internal, day="2026-10-28")
    assert result == str(external / "2026-10-28" / "internal.xlsx")
    assert Path(result).read_bytes() == b"original xlsx bytes"
    assert hashlib.sha256(internal.read_bytes()).hexdigest() == sha
    assert report_output.copy_to_custom_folder(internal, day="2026-10-28") == result
    assert len(list((external / "2026-10-28").glob("*.xlsx"))) == 1


def test_internal_report_safe_when_selected_external_drive_disappears(isolated_report_settings, tmp_path, monkeypatch):
    external = tmp_path / "external"
    external.mkdir()
    report_output.save_output_folder(str(external))
    external.rmdir()
    original = tmp_path / "test.xlsx"
    original.write_bytes(b"valid original report")
    monkeypatch.setattr(service, "reports_root", lambda: tmp_path / "archive")
    kept = service._persist_reports("safe-job", [str(original)], mirror_to_selected_folder=True)
    assert len(kept) == 1
    assert Path(kept[0]).is_file()
    assert Path(kept[0]).read_bytes() == original.read_bytes()


def test_no_selected_folder_or_flag_never_uses_browser_or_external_path(isolated_report_settings, tmp_path, monkeypatch):
    original = tmp_path / "from-engine.xlsx"
    original.write_bytes(b"report")
    archive = tmp_path / "archive"
    monkeypatch.setattr(service, "reports_root", lambda: archive)
    kept = service._persist_reports("123456", [str(original)])
    assert len(kept) == 1
    assert Path(kept[0]).parent == archive / report_output.datetime.now().strftime("%Y-%m-%d")
    assert report_output.get_output_config()["configured"] is False


def test_start_body_archive_flag_available_and_disabled_by_default():
    assert routes.StartRequest().save_to_selected_folder is False
    assert routes.StartRequest(save_to_selected_folder=True).save_to_selected_folder is True


def test_requested_custom_folder_refuses_paid_start_when_not_configured(
    isolated_report_settings, monkeypatch
):
    # Directory validation happens before API key, ffmpeg, engine, paid POST
    # or any database task registration.
    monkeypatch.setattr(service, "_engine_script",
                        lambda: pytest.fail("engine checked before output path"))
    with pytest.raises(RuntimeError, match="尚未设置可写"):
        service._start_job({"save_to_selected_folder": True})


def test_disabled_flag_does_not_mirror_even_when_folder_is_configured(
    isolated_report_settings, tmp_path, monkeypatch
):
    output = tmp_path / "external"
    output.mkdir()
    report_output.save_output_folder(str(output))
    original = tmp_path / "report.xlsx"
    original.write_bytes(b"internal-only")
    monkeypatch.setattr(service, "reports_root", lambda: tmp_path / "archive")
    kept = service._persist_reports("not-selected", [str(original)], mirror_to_selected_folder=False)
    assert len(kept) == 1
    assert Path(kept[0]).is_file()
    assert not list(output.glob("**/*.xlsx"))


def test_backend_archive_also_mirrors_when_custom_folder_configured(
    isolated_report_settings, tmp_path, monkeypatch,
):
    """Report export is server-side; browser/plugin downloads are not needed."""
    output = tmp_path / "chosen"
    output.mkdir()
    report_output.save_output_folder(str(output))
    archive = tmp_path / "archive"
    monkeypatch.setattr(service, "reports_root", lambda: archive)
    original = tmp_path / "质检报告.xlsx"
    original.write_bytes(b"synthetic-xlsx-for-copy-test")
    saved = service._persist_reports(
        "abc123", [str(original)], mirror_to_selected_folder=True,
    )
    assert len(saved) == 1
    assert Path(saved[0]).is_file()
    mirrored = output / Path(saved[0]).parent.name / Path(saved[0]).name
    assert mirrored.read_bytes() == original.read_bytes()


def test_unavailable_custom_folder_never_discards_canonical_report(
    isolated_report_settings, tmp_path, monkeypatch,
):
    """External disk disappearing cannot erase the EVA internal archive."""
    output = tmp_path / "external"
    output.mkdir()
    report_output.save_output_folder(str(output))
    output.rmdir()
    archive = tmp_path / "archive"
    monkeypatch.setattr(service, "reports_root", lambda: archive)
    original = tmp_path / "质检报告.xlsx"
    original.write_bytes(b"synthetic-xlsx-for-copy-test")
    saved = service._persist_reports(
        "abc123", [str(original)], mirror_to_selected_folder=True,
    )
    assert len(saved) == 1
    assert Path(saved[0]).read_bytes() == original.read_bytes()
