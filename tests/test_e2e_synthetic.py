"""End-to-end integration tests exercising real tools, synthetic HDR HEIC, and parallel batching."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

import pillow_heif
import pytest
from PIL import Image, ImageCms

from apple_photos_to_android.batch import audit_batch, plan_batch, run_batch, status_batch
from apple_photos_to_android.cli import main as cli_main
from apple_photos_to_android.color_profiles import build_display_p3_icc
from apple_photos_to_android.convert import APPLE_AUX_TYPE, convert_file
from apple_photos_to_android.jpeg_container import (
    find_mpf_segment,
    find_xmp_segment,
    merge_motion_photo,
    parse_container_items,
    parse_mpf,
    scan_jpeg,
    xmp_xml,
)
from apple_photos_to_android.verify import verify_bytes, verify_file
from conftest import make_exif_bytes, make_synthetic_mp4


class _FakeAuxImage:
    def __init__(self, image: Image.Image) -> None:
        self._image = image

    def to_pillow(self) -> Image.Image:
        return self._image


class _FakeAppleHdrHeif:
    """In-memory Apple gain-map HEIC stand-in (libheif bindings do not write aux images)."""

    def __init__(
        self, primary: Image.Image, gain_map: Image.Image, *, nclx_p3: bool = True
    ) -> None:
        self._primary = primary
        self._gain = gain_map
        self.info: dict[str, object] = {
            "aux": {APPLE_AUX_TYPE: [1]},
            "nclx_profile": {"color_primaries": 12, "transfer_characteristics": 13}
            if nclx_p3
            else {},
        }

    def to_pillow(self) -> Image.Image:
        return self._primary

    def get_aux_image(self, aux_id: int) -> _FakeAuxImage:
        assert aux_id == 1
        return _FakeAuxImage(self._gain)


def _patch_hdr_heic(
    monkeypatch: pytest.MonkeyPatch,
    heic_path: Path,
    *,
    headroom: float = 4.0,
    content_id_value: str | None = None,
) -> None:
    """Attach synthetic Apple gain-map metadata and auxiliary pixels for a specific test HEIC."""
    real_open_heif = pillow_heif.open_heif
    primary_img = Image.new("RGB", (64, 48), (160, 110, 70))
    primary_img.info["exif"] = make_exif_bytes("2026:10:14 12:30:00")
    primary_img.info["nclx_profile"] = {"color_primaries": 12, "transfer_characteristics": 13}
    gain_img = Image.linear_gradient("L").resize((32, 24))

    def fake_open_heif(path: str | Path, convert_hdr_to_8bit: bool = True) -> object:
        if Path(path).resolve() == heic_path.resolve():
            return _FakeAppleHdrHeif(primary_img, gain_img, nclx_p3=True)
        return real_open_heif(path, convert_hdr_to_8bit=convert_hdr_to_8bit)

    monkeypatch.setattr(pillow_heif, "open_heif", fake_open_heif)

    import apple_photos_to_android.convert as convert_mod
    import apple_photos_to_android.media as media_mod
    import apple_photos_to_android.workflow as workflow_mod

    real_metadata = workflow_mod.metadata
    real_read_apple = convert_mod.read_apple_metadata
    real_audit_exif = convert_mod.audit_capture_metadata

    def fake_metadata(path: str | Path, exiftool: str) -> dict[str, object]:
        if Path(path).resolve() == heic_path.resolve():
            rec: dict[str, object] = {
                "XMP:HDRGainMapVersion": 131072,
                "XMP:HDRGainMapHeadroom": headroom,
                "EXIF:DateTimeOriginal": "2026:10:14 12:30:00",
                "EXIF:CreateDate": "2026:10:14 12:30:00",
            }
            if content_id_value:
                rec["Apple:ContentIdentifier"] = content_id_value
            return rec
        return real_metadata(path, exiftool)

    def fake_read_apple(
        path: Path, exiftool: str, headroom_override: float | None = None
    ) -> dict[str, object]:
        if Path(path).resolve() == heic_path.resolve():
            return {
                "headroom": headroom_override if headroom_override is not None else headroom,
                "headroom_source": "synthetic XMP HDRGainMapHeadroom",
                "profile": "Display P3",
                "profiles": ["Display P3"],
                "raw": {},
            }
        return real_read_apple(path, exiftool, headroom_override)

    def fake_audit_exif(source: Path, output: Path, exiftool: str) -> list[str]:
        if Path(source).resolve() == heic_path.resolve():
            out_meta = real_metadata(output, exiftool)
            assert any(
                str(v) == "2026:10:14 12:30:00"
                for k, v in out_meta.items()
                if "DateTimeOriginal" in k
            )
            return ["DateTimeOriginal"]
        return real_audit_exif(source, output, exiftool)

    def fake_read_pts(video: Path, exiftool: str) -> int:
        _ = (video, exiftool)
        return 350_000

    monkeypatch.setattr(workflow_mod, "metadata", fake_metadata)
    monkeypatch.setattr(media_mod, "metadata", fake_metadata)
    monkeypatch.setattr("apple_photos_to_android.batch.metadata", fake_metadata)
    monkeypatch.setattr(convert_mod, "read_apple_metadata", fake_read_apple)
    monkeypatch.setattr(media_mod, "read_apple_metadata", fake_read_apple)
    monkeypatch.setattr(convert_mod, "audit_capture_metadata", fake_audit_exif)
    monkeypatch.setattr(media_mod, "audit_capture_metadata", fake_audit_exif)
    monkeypatch.setattr(convert_mod, "read_live_photo_presentation_timestamp", fake_read_pts)
    monkeypatch.setattr(media_mod, "read_live_photo_presentation_timestamp", fake_read_pts)


@pytest.mark.integration
def test_synthetic_ultrahdr_with_builtin_display_p3_icc(
    tmp_path: Path, tools: dict[str, str]
) -> None:
    base = tmp_path / "base.jpg"
    gain = tmp_path / "gain.jpg"
    cfg = tmp_path / "map.cfg"
    still = tmp_path / "still.jpg"

    Image.new("RGB", (64, 48), (150, 90, 60)).save(
        base, "JPEG", quality=95, icc_profile=build_display_p3_icc()
    )
    Image.linear_gradient("L").resize((16, 12)).save(gain, "JPEG", quality=95)
    cfg.write_text(
        "--maxContentBoost 4\n--minContentBoost 1\n--gamma 1\n"
        "--offsetSdr 0\n--offsetHdr 0\n--hdrCapacityMin 1\n"
        "--hdrCapacityMax 4\n--useBaseColorSpace 1\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            tools["ultrahdr_app"],
            "-m",
            "0",
            "-i",
            str(base),
            "-g",
            str(gain),
            "-f",
            str(cfg),
            "-z",
            str(still),
        ],
        check=True,
        capture_output=True,
    )
    mp4 = make_synthetic_mp4(tmp_path / "clip.mp4", tools["ffmpeg"], duration=0.7)
    combo = merge_motion_photo(still.read_bytes(), mp4.read_bytes(), compatibility="oppo")
    primary = scan_jpeg(combo)
    xml = xmp_xml(combo, find_xmp_segment(combo, primary, require_container=True))
    assert b'OpCamera:MotionPhotoOwner="oplus"' in xml
    assert [i["semantic"] for i in parse_container_items(xml)] == [
        "Primary",
        "GainMap",
        "MotionPhoto",
    ]
    mpf = parse_mpf(combo, find_mpf_segment(combo, primary))
    assert len(mpf["entries"]) == 2  # type: ignore[arg-type]

    report = verify_bytes(combo, ultrahdr_app=tools["ultrahdr_app"])
    assert report.valid, report.errors
    assert report.reference_probe is True


@pytest.mark.integration
@pytest.mark.parametrize("target", ["standard", "oppo", "honor"])
def test_convert_file_all_targets_with_builtin_p3_and_motion(
    tmp_path: Path,
    tools: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    target: str,
) -> None:
    heic = tmp_path / "IMG_0001.HEIC"
    pillow_heif.from_pillow(Image.new("RGB", (64, 48), (160, 110, 70))).save(
        heic, exif=make_exif_bytes("2026:10:14 12:30:00")
    )
    mov = make_synthetic_mp4(
        tmp_path / "IMG_0001.MOV", tools["ffmpeg"], duration=0.8, mov_container=True
    )
    cid = "11111111-2222-3333-4444-555555555555"
    subprocess.run(
        [tools["exiftool"], "-overwrite_original", f"-Keys:ContentIdentifier={cid}", str(mov)],
        check=True,
        capture_output=True,
    )
    _patch_hdr_heic(monkeypatch, heic, headroom=4.0, content_id_value=cid)

    out_dir = tmp_path / f"out-{target}"
    out_dir.mkdir()
    res = convert_file(
        heic,
        out_dir,
        video_path=mov,
        compatibility=target,
        auto_name=True,
        exiftool=tools["exiftool"],
        ultrahdr_app=tools["ultrahdr_app"],
        ffmpeg=tools["ffmpeg"],
    )
    out_file = Path(str(res["output"]))
    assert out_file.is_file()
    assert res["compatibility"] == target
    assert "built-in Display P3 ICC" in str(res["icc_source"])
    report = verify_file(out_file, tools["ultrahdr_app"])
    assert report.valid, report.errors
    assert report.reference_probe is True


@pytest.mark.integration
def test_parallel_batch_plan_run_status_audit_manifest_and_library(
    tmp_path: Path,
    tools: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EXIFTOOL", tools["exiftool"])
    monkeypatch.setenv("ULTRAHDR_APP", tools["ultrahdr_app"])
    monkeypatch.setenv("FFMPEG", tools["ffmpeg"])

    src_dir = tmp_path / "sources"
    src_dir.mkdir()

    # 1. Apple HDR Live Photo (real HEIC container with patched gain-map aux + real MOV)
    hdr_heic = src_dir / "hdr.HEIC"
    pillow_heif.from_pillow(Image.new("RGB", (64, 48), (160, 110, 70))).save(
        hdr_heic, exif=make_exif_bytes("2026:10:14 12:30:00")
    )
    cid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    hdr_mov = make_synthetic_mp4(
        src_dir / "hdr.MOV", tools["ffmpeg"], duration=0.8, mov_container=True
    )
    subprocess.run(
        [tools["exiftool"], "-overwrite_original", f"-Keys:ContentIdentifier={cid}", str(hdr_mov)],
        check=True,
        capture_output=True,
    )
    _patch_hdr_heic(monkeypatch, hdr_heic, headroom=3.5, content_id_value=cid)

    # 2. Real SDR HEIC produced by pillow-heif with Display P3 ICC and EXIF
    sdr_heic = src_dir / "sdr.heic"
    sdr_img = Image.new("RGB", (48, 32), (30, 120, 200))
    pillow_heif.from_pillow(sdr_img).save(
        sdr_heic, exif=make_exif_bytes("2026:10:14 12:31:00"), icc_profile=build_display_p3_icc()
    )

    # 3. Copy-only PNG screenshot
    shot_png = src_dir / "shot.png"
    Image.new("RGB", (40, 40), (220, 220, 220)).save(shot_png, "PNG")

    # 4. Standalone MP4/MOV video
    standalone_mov = make_synthetic_mp4(
        src_dir / "clip.mov", tools["ffmpeg"], duration=0.5, mov_container=True
    )

    manifest_path = src_dir / "catalog.json"
    manifest = {
        "schema_version": 1,
        "assets": [
            {
                "id": "a1-hdr-live",
                "path": str(hdr_heic),
                "video": str(hdr_mov),
                "kind": "image",
                "capture_local": "2026:10:14 12:30:00",
                "albums": [{"id": "alb-trip", "name": "Trip 2026"}],
                "screenshot": False,
            },
            {
                "id": "a2-sdr-heic",
                "path": str(sdr_heic),
                "kind": "image",
                "capture_local": "2026:10:14 12:31:00",
                "albums": [],
                "screenshot": False,
            },
            {
                "id": "a3-shot",
                "path": str(shot_png),
                "kind": "image",
                "capture_local": "2026:10:14 12:32:00",
                "albums": [],
                "screenshot": True,
            },
            {
                "id": "a4-video",
                "path": str(standalone_mov),
                "kind": "video",
                "capture_local": "2026:10:14 12:33:00",
                "albums": [],
                "screenshot": False,
            },
        ],
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    work = tmp_path / "work"
    output = tmp_path / "delivery"

    plan_summary = plan_batch(
        work=work,
        output=output,
        target="oppo",
        manifest=manifest_path,
        album_mode="camera-and-albums",
    )
    assert plan_summary["counts"] == {"pending": 4}
    assert plan_summary["planned_placements"] == 5

    run_summary = run_batch(work, workers=2, quiet=True)
    assert run_summary["counts"] == {"complete": 4}
    assert run_summary["workers"] == 2

    # Resume should skip rebuilds and remain complete.
    resumed = run_batch(work, workers=2, quiet=True)
    assert resumed["counts"] == {"complete": 4}
    assert status_batch(work)["next_action"] == "audit"

    audit = audit_batch(work)
    assert audit["status"] == "VALID_CATALOG", audit["errors"]
    assert audit["completed_assets"] == 4
    assert audit["actual_files"] == 5

    assert (output / "DCIM/Camera/IMG20261014123000.jpg").is_file()
    assert (output / "Pictures/Trip 2026/IMG20261014123000.jpg").is_file()
    assert (output / "DCIM/Camera/IMG20261014123100.jpg").is_file()
    assert (output / "Pictures/Screenshots/IMG20261014123200.png").is_file()
    assert (output / "DCIM/Camera/VID20261014123300.mp4").is_file()

    # Also exercise synthetic .photoslibrary SQLite adapter end-to-end (plan -> run -> audit).
    lib = tmp_path / "Test.photoslibrary"
    (lib / "database").mkdir(parents=True)
    (lib / "originals/0").mkdir(parents=True)
    (lib / "resources/renders/A").mkdir(parents=True)
    lib_img = lib / "originals/0/pic.jpg"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (32, 32), (90, 90, 90)).save(
        lib_img, "JPEG", quality=95, icc_profile=icc, exif=make_exif_bytes("2026:10:14 14:00:00")
    )
    conn = sqlite3.connect(lib / "database/Photos.sqlite")
    conn.executescript(
        """
        CREATE TABLE ZASSET (
            Z_PK INTEGER PRIMARY KEY, ZUUID TEXT, ZKIND INTEGER, ZKINDSUBTYPE INTEGER,
            ZTRASHEDSTATE INTEGER, ZHIDDEN INTEGER, ZISDETECTEDSCREENSHOT INTEGER,
            ZDIRECTORY TEXT, ZFILENAME TEXT, ZDATECREATED REAL, ZADJUSTMENTSSTATE INTEGER,
            ZADDITIONALATTRIBUTES INTEGER
        );
        CREATE TABLE ZADDITIONALASSETATTRIBUTES (
            Z_PK INTEGER PRIMARY KEY, ZTIMEZONEOFFSET INTEGER, ZINFERREDTIMEZONEOFFSET INTEGER
        );
        CREATE TABLE ZGENERICALBUM (
            Z_PK INTEGER PRIMARY KEY, ZUUID TEXT, ZTITLE TEXT, ZKIND INTEGER, ZTRASHEDSTATE INTEGER
        );
        CREATE TABLE Z_1ASSETS (Z_1ALBUMS INTEGER, Z_1ASSETS INTEGER);
        INSERT INTO ZADDITIONALASSETATTRIBUTES VALUES (1, 28800, 28800);
        INSERT INTO ZGENERICALBUM VALUES (10, 'alb-1', 'Favorites Test', 2, 0);
        INSERT INTO ZASSET VALUES (1, 'A-UUID-1', 0, 0, 0, 0, 0, '0', 'pic.jpg', 813650400.0, 0, 1);
        INSERT INTO Z_1ASSETS VALUES (10, 1);
        """
    )
    conn.close()

    lib_work = tmp_path / "lib-work"
    lib_out = tmp_path / "lib-out"
    assert (
        cli_main(
            [
                "plan",
                "--library",
                str(lib),
                "--work",
                str(lib_work),
                "--output",
                str(lib_out),
                "--target",
                "standard",
            ]
        )
        == 0
    )
    assert cli_main(["run", "--work", str(lib_work), "--workers", "2", "--quiet"]) == 0
    assert cli_main(["audit", "--work", str(lib_work)]) == 0
    assert (lib_out / "Pictures/Favorites Test/IMG_20261014_140000.jpg").is_file()
