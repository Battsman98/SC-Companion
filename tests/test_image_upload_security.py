import asyncio
import datetime as dt
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException, UploadFile
from PIL import Image
import pytest
from starlette.datastructures import Headers

from scripts import audit_python_dependencies as audit
from src import web


def image_bytes(format="PNG", mode="RGB", size=(32, 24)):
    output = BytesIO()
    with Image.new(mode, size) as image:
        image.save(output, format=format)
    return output.getvalue()


def uploaded(data, content_type="image/png"):
    return UploadFile(
        BytesIO(data), filename="screenshot.png",
        headers=Headers({"content-type": content_type}),
    )


@pytest.mark.parametrize(("format", "mime"), web._UPLOAD_IMAGE_MIME.items())
def test_supported_web_image_formats_remain_accepted(format, mime):
    data = image_bytes(format)
    web._verify_supported_image(data, content_type=mime)
    with web._open_supported_image(data) as image:
        assert image.format == format
        assert image.size == (32, 24)


@pytest.mark.parametrize("format", ["TIFF", "BMP"])
def test_unapproved_format_is_rejected_before_pillow_open(monkeypatch, format):
    data = image_bytes(format)
    opening = Mock(side_effect=AssertionError("unsupported decoder reached"))
    monkeypatch.setattr(Image, "open", opening)
    with pytest.raises(ValueError, match="Only PNG"):
        web._verify_supported_image(data, content_type="image/png")
    opening.assert_not_called()


def test_feedback_declared_mime_must_match_content():
    with pytest.raises(ValueError, match="declared file type"):
        web._verify_supported_image(image_bytes("JPEG"), content_type="image/png")


def test_decoder_explicitly_selected(monkeypatch):
    data = image_bytes()
    original = Image.open
    opening = Mock(wraps=original)
    monkeypatch.setattr(Image, "open", opening)
    web._verify_supported_image(data)
    assert opening.call_args.kwargs["formats"] == ("PNG",)


def test_oversized_and_integer_mode_images_rejected(monkeypatch):
    with pytest.raises(ValueError, match="resolution"):
        web._verify_supported_image(image_bytes(size=(8193, 1)))
    monkeypatch.setattr(web, "_MAX_UPLOAD_IMAGE_PIXELS", 100)
    with pytest.raises(ValueError, match="resolution"):
        web._verify_supported_image(image_bytes(size=(11, 10)))
    with pytest.raises(ValueError, match="8-bit"):
        web._verify_supported_image(image_bytes(mode="I;16", size=(4, 4)))


def test_invalid_images_never_reach_any_ocr_entry_point(monkeypatch):
    protection = SimpleNamespace(check_upload=AsyncMock())
    monkeypatch.setattr(web, "state", lambda: SimpleNamespace(
        settings=SimpleNamespace(max_upload_bytes=1024 * 1024), malware=protection,
    ))
    functions = ["_read_image_text", "_read_inventory_title", "_read_inventory_title_candidates"]
    for name in functions:
        monkeypatch.setattr(web, name, Mock(side_effect=AssertionError("OCR must not run")))
    data = image_bytes("TIFF")

    async def run():
        text, error = await web._ocr_blueprint_images([uploaded(data)])
        assert not text and "Only PNG" in error
        text, error, _, _ = await web._ocr_inventory_title_images([uploaded(data)], None)
        assert not text and "Only PNG" in error
        candidates, error = await web._ocr_inventory_title_candidates([uploaded(data)], None)
        assert not candidates and "Only PNG" in error
        raw, error = await web._read_inventory_scanner_image([uploaded(data)])
        assert not raw and "Only PNG" in error

    asyncio.run(run())
    assert protection.check_upload.await_count == 4
    for name in functions:
        getattr(web, name).assert_not_called()


def test_valid_images_still_reach_blueprint_and_live_inventory_ocr(monkeypatch):
    data = image_bytes()
    protection = SimpleNamespace(check_upload=AsyncMock())
    monkeypatch.setattr(web, "state", lambda: SimpleNamespace(
        settings=SimpleNamespace(max_upload_bytes=1024 * 1024), malware=protection,
    ))
    monkeypatch.setattr(web, "_read_image_text", Mock(return_value="Item name"))

    async def run():
        assert await web._ocr_blueprint_images([uploaded(data)]) == ("Item name", None)
        assert await web._read_inventory_scanner_image([uploaded(data)]) == (data, None)

    asyncio.run(run())
    web._read_image_text.assert_called_once_with(data)


def test_feedback_rejects_mislabeled_upload(monkeypatch):
    protection = SimpleNamespace(check_upload=AsyncMock())
    monkeypatch.setattr(web, "state", lambda: SimpleNamespace(
        settings=SimpleNamespace(discord_token="test-token"), malware=protection,
    ))
    monkeypatch.setattr(web, "_main_feedback_forum_id", AsyncMock(return_value=123))

    async def run():
        with pytest.raises(HTTPException) as error:
            await web.submit_feedback(
                report_type="issue", title="Test", details="Test feedback",
                expected_action="", steps="", recommendations="", guild_id=None,
                images=[uploaded(image_bytes("TIFF"))], user=None,
            )
        assert error.value.status_code == 400

    asyncio.run(run())
    protection.check_upload.assert_awaited_once()


def test_rapidocr_receives_validated_image_not_raw_bytes(monkeypatch):
    def engine(image):
        assert isinstance(image, Image.Image)
        assert image.format == "PNG"
        assert image.size == (32, 24)
        return [([[]], "Known item", 0.99)], None

    pool = SimpleNamespace(get=Mock(return_value=engine), put=Mock())
    monkeypatch.setattr(web, "_RAPID_OCR_POOL", pool)
    monkeypatch.setattr(web, "_initialize_rapid_ocr_pool", lambda: None)
    assert web._read_image_text_with_rapidocr(image_bytes()) == ("Known item", None)
    pool.put.assert_called_once_with(engine)


def test_security_exception_is_exact_and_expires():
    package = {"name": "pillow", "version": "13.0.0"}
    vulnerability = {"id": "CVE-2026-137940", "aliases": ["GHSA-rr9w-vmjp-9cg9"], "fix_versions": []}
    today = dt.date(2026, 12, 27)
    assert audit.exception_candidate(package, vulnerability, today)
    assert not audit.exception_candidate({**package, "version": "12.3.0"}, vulnerability, today)
    assert not audit.exception_candidate({**package, "version": "13.1.0"}, vulnerability, today)
    assert not audit.exception_candidate({**package, "name": "other"}, vulnerability, today)
    assert not audit.exception_candidate(package, {"id": "another", "aliases": [], "fix_versions": []}, today)
    assert not audit.exception_candidate(package, {**vulnerability, "fix_versions": ["13.1.0"]}, today)
    assert not audit.exception_candidate(package, vulnerability, audit.EXCEPTION_EXPIRY + dt.timedelta(days=1))


def test_security_exception_fails_closed_if_api_is_introduced(monkeypatch, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / "new.py").write_text("from PIL import ImageMath\n")
    monkeypatch.setattr(audit.importlib.metadata, "distributions", lambda: [])
    assert audit.source_reference_blockers(tmp_path) == ["src/new.py"]


def test_security_exception_checks_installed_dependency_sources(monkeypatch, tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    module = tmp_path / "third_party.py"
    module.write_text("from PIL import ImageMath\n")
    source_file = SimpleNamespace(suffix=".py", locate=lambda: module)
    package = SimpleNamespace(metadata={"Name": "third-party"}, files=[source_file])
    monkeypatch.setattr(audit.importlib.metadata, "distributions", lambda: [package])
    assert any("third-party" in blocker for blocker in audit.source_reference_blockers(tmp_path))


@pytest.mark.parametrize(("blockers", "other_advisory", "expected"), [
    ([], False, 0),
    (["dependency references affected API"], False, 1),
    ([], True, 1),
])
def test_security_audit_keeps_other_findings_blocking(monkeypatch, blockers, other_advisory, expected):
    import json

    vulnerabilities = [
        {"id": "CVE-2026-137940", "aliases": [], "fix_versions": []},
    ]
    if other_advisory:
        vulnerabilities.append({"id": "another-advisory", "aliases": [], "fix_versions": []})
    report = {"dependencies": [
        {"name": "pillow", "version": "13.0.0", "vulns": vulnerabilities},
    ]}
    run = Mock(return_value=SimpleNamespace(stdout=json.dumps(report), returncode=1))
    monkeypatch.setattr(audit.subprocess, "run", run)
    monkeypatch.setattr(audit, "source_reference_blockers", lambda: blockers)
    # Compare against a fixed date so the test remains valid after the exception
    # expires in production.
    class FrozenDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 27, tzinfo=tz)
    monkeypatch.setattr(audit.dt, "datetime", FrozenDateTime)
    assert audit.main() == expected
    assert "--ignore-vuln" not in run.call_args.args[0]
