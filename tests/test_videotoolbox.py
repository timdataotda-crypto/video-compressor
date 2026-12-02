from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from app.core.compressor import Compressor
from app.ffmpeg import ffmpeg as ffmpeg_module
from app.ffmpeg import hardware
from app.ffmpeg.hardware import EncoderChoice, EncoderInfo, reset_encoder_cache
from app.ffmpeg.ffmpeg import FFmpegRunner
from app.models.job import Job, JobStatus
from app.utils.deps import check_ffmpeg_deps


@pytest.fixture(autouse=True)
def _clear_cache():
    reset_encoder_cache()
    yield
    reset_encoder_cache()


def test_probe_uses_realistic_size_and_bitrate(monkeypatch) -> None:
    """Probe harus memakai ukuran dan bitrate seperti encode nyata, bukan 320x240."""
    captured: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(hardware, "_ffmpeg_bin", lambda: "ffmpeg")
    monkeypatch.setattr(hardware.subprocess, "run", fake_run)

    assert hardware._probe_encoder("h264_videotoolbox") is True
    cmd = captured[0]
    assert "color=c=black:s=1920x1080:r=30:d=0.5" in cmd
    assert "-b:v" in cmd and cmd[cmd.index("-b:v") + 1] == "5000k"
    assert "320x240" not in " ".join(cmd)


def test_darwin_uses_videotoolbox_hwaccel_for_decode(tmp_path: Path, monkeypatch) -> None:
    captured: list[list[str]] = []

    def fake_execute(self, cmd, *args, **kwargs):
        captured.append(cmd)

    monkeypatch.setattr(FFmpegRunner, "_execute", fake_execute)
    monkeypatch.setattr(ffmpeg_module, "find_binary", lambda name: Path("ffmpeg"))
    monkeypatch.setattr(sys, "platform", "darwin")

    FFmpegRunner(hardware="auto")._run_pass(
        input_path=tmp_path / "in.mp4",
        output_path=tmp_path / "out.mp4",
        video_bitrate_kbps=3000,
        audio_bitrate_kbps=0,
        include_audio=False,
        scale_filter=None,
        duration=5.0,
        preset="slow",
        encoder=EncoderChoice.VIDEOTOOLBOX,
        pass_num=0,
        passlog=None,
        on_progress=None,
        progress_offset=0.0,
        progress_scale=1.0,
        mode="abr",
        crf=28,
    )
    cmd = captured[0]
    assert cmd[cmd.index("-hwaccel") + 1] == "videotoolbox"
    assert cmd.index("-hwaccel") < cmd.index("-i")


def test_cpu_preference_disables_hwaccel(tmp_path: Path, monkeypatch) -> None:
    captured: list[list[str]] = []

    monkeypatch.setattr(
        FFmpegRunner, "_execute", lambda self, cmd, *a, **k: captured.append(cmd)
    )
    monkeypatch.setattr(ffmpeg_module, "find_binary", lambda name: Path("ffmpeg"))
    monkeypatch.setattr(sys, "platform", "darwin")

    FFmpegRunner(hardware="cpu")._run_pass(
        input_path=tmp_path / "in.mp4",
        output_path=tmp_path / "out.mp4",
        video_bitrate_kbps=3000,
        audio_bitrate_kbps=0,
        include_audio=False,
        scale_filter=None,
        duration=5.0,
        preset="slow",
        encoder=EncoderChoice.LIBX264,
        pass_num=0,
        passlog=None,
        on_progress=None,
        progress_offset=0.0,
        progress_scale=1.0,
        mode="abr",
        crf=28,
    )
    assert "-hwaccel" not in captured[0]


def test_runner_records_last_encoder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        ffmpeg_module,
        "detect_encoder",
        lambda pref: EncoderInfo(EncoderChoice.VIDEOTOOLBOX, "Apple VideoToolbox"),
    )
    runner = FFmpegRunner(hardware="auto")
    monkeypatch.setattr(runner, "_encode_with", lambda **kwargs: None)

    runner.encode(input_path=tmp_path / "a.mp4", output_path=tmp_path / "b.mp4")
    assert runner.last_encoder == EncoderChoice.VIDEOTOOLBOX


def _make_small_video(path: Path) -> None:
    if not check_ffmpeg_deps().ok:
        pytest.skip("ffmpeg/ffprobe tidak tersedia")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=2:size=640x360:rate=30",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            str(path),
        ],
        check=True,
    )


def test_crf_fallback_skipped_for_hardware_encoder(tmp_path: Path, monkeypatch) -> None:
    """Encoder hardware tidak mendukung CRF; fallback tidak boleh mengulang encode."""
    src = tmp_path / "src.mp4"
    _make_small_video(src)

    monkeypatch.setattr(
        ffmpeg_module,
        "detect_encoder",
        lambda pref: EncoderInfo(EncoderChoice.VIDEOTOOLBOX, "Apple VideoToolbox"),
    )

    def fake_encode_with(self, **kwargs):
        # Hasil selalu terlalu besar, sehingga validasi selalu gagal.
        kwargs["output_path"].write_bytes(b"\0" * (2 * 1024 * 1024))

    monkeypatch.setattr(FFmpegRunner, "_encode_with", fake_encode_with)

    crf_calls: list[int] = []
    monkeypatch.setattr(
        Compressor,
        "_crf_fallback",
        lambda self, **kwargs: crf_calls.append(1),
    )

    job = Job(source_path=str(src), output_path=str(tmp_path / "out.mp4"))
    compressor = Compressor(
        target_size_mb=0.01,
        max_retries=2,
        preset="ultrafast",
        hardware="auto",
        crf_fallback=True,
        auto_retry=True,
    )
    result = compressor.compress_job(job)

    assert crf_calls == []
    assert result.status == JobStatus.FAILED


def test_crf_fallback_still_runs_for_libx264(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "src.mp4"
    _make_small_video(src)

    monkeypatch.setattr(
        ffmpeg_module,
        "detect_encoder",
        lambda pref: EncoderInfo(EncoderChoice.LIBX264, "CPU (libx264)"),
    )

    def fake_encode_with(self, **kwargs):
        kwargs["output_path"].write_bytes(b"\0" * (2 * 1024 * 1024))

    monkeypatch.setattr(FFmpegRunner, "_encode_with", fake_encode_with)

    crf_calls: list[int] = []
    monkeypatch.setattr(
        Compressor,
        "_crf_fallback",
        lambda self, **kwargs: crf_calls.append(1) or None,
    )

    job = Job(source_path=str(src), output_path=str(tmp_path / "out.mp4"))
    compressor = Compressor(
        target_size_mb=0.01,
        max_retries=2,
        preset="ultrafast",
        hardware="cpu",
        crf_fallback=True,
        auto_retry=True,
    )
    compressor.compress_job(job)

    assert crf_calls == [1]
