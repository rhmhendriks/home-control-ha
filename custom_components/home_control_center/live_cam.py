"""Low-latency on-demand live camera frame hub using ffmpeg inside Home Assistant."""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from typing import Any

_LOGGER = logging.getLogger(__name__)

FRAME_IDLE_TIMEOUT_S = 10.0
DEFAULT_FPS = 5


class _CameraWorker:
    """Maintain a single ffmpeg subprocess writing the newest raw RGB565 frame into memory."""

    def __init__(self, entity_id: str, url: str, width: int, height: int) -> None:
        self.entity_id = entity_id
        self.url = url
        self.width = width
        self.height = height
        self.frame_size = width * height * 2
        self.latest_frame: bytes | None = None
        self.latest_ts = 0.0
        self.last_access = time.monotonic()
        self.proc: asyncio.subprocess.Process | None = None
        self.task: asyncio.Task[None] | None = None
        self.stopped = False

    def start(self) -> None:
        """Spawn the background reader task."""
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        """Terminate ffmpeg cleanly and stop the reader loop."""
        self.stopped = True
        if self.proc and self.proc.returncode is None:
            try:
                self.proc.kill()
                await asyncio.wait_for(self.proc.wait(), timeout=2.0)
            except Exception:  # noqa: BLE001
                pass
        if self.task and not self.task.done():
            self.task.cancel()

    async def _run(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            _LOGGER.warning("ffmpeg not found; live camera streaming unavailable")
            return
        cmd = [
            ffmpeg,
            "-loglevel",
            "error",
            "-fflags",
            "nobuffer",
            "-flags",
            "low_delay",
            "-analyzeduration",
            "0",
            "-probesize",
            "32768",
            "-i",
            self.url,
            "-vf",
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=increase,crop={self.width}:{self.height}",
            "-r",
            str(DEFAULT_FPS),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb565le",
            "pipe:1",
        ]
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            assert self.proc.stdout is not None
            while not self.stopped:
                if (time.monotonic() - self.last_access) > FRAME_IDLE_TIMEOUT_S:
                    _LOGGER.info("Stopping idle live camera worker for %s", self.entity_id)
                    break
                try:
                    frame = await asyncio.wait_for(
                        self.proc.stdout.readexactly(self.frame_size),
                        timeout=6.0,
                    )
                except (asyncio.IncompleteReadError, asyncio.TimeoutError):
                    break
                self.latest_frame = frame
                self.latest_ts = time.monotonic()
        except Exception:  # noqa: BLE001
            _LOGGER.warning("Live camera ffmpeg worker failed for %s", self.entity_id, exc_info=True)
        finally:
            if self.proc and self.proc.returncode is None:
                try:
                    self.proc.kill()
                    await self.proc.wait()
                except Exception:  # noqa: BLE001
                    pass


class LiveCameraHub:
    """Manage active low-latency ffmpeg live streams keyed by (entity_id, w, h)."""

    def __init__(self) -> None:
        self._workers: dict[tuple[str, int, int], _CameraWorker] = {}

    async def async_get_live_frame(
        self,
        hass: Any,
        entity_id: str,
        width: int,
        height: int,
    ) -> bytes | None:
        """Return the newest raw RGB565 frame for entity_id, starting ffmpeg if needed."""
        if not shutil.which("ffmpeg"):
            return None

        key = (entity_id, width, height)
        worker = self._workers.get(key)
        if worker and worker.task and not worker.task.done():
            worker.last_access = time.monotonic()
            return worker.latest_frame

        # Resolve the best live stream URL from Home Assistant (RTSP/HLS/go2rtc/ring-mqtt),
        # or fall back to a Ring/camera MP4 video_url if no live stream source exists.
        stream_url: str | None = None
        try:
            from homeassistant.components.camera import async_get_stream_source  # noqa: PLC0415

            stream_url = await async_get_stream_source(hass, entity_id)
        except Exception:  # noqa: BLE001
            stream_url = None

        if not stream_url:
            st = hass.states.get(entity_id)
            vid_url = st.attributes.get("video_url") if st else None
            if isinstance(vid_url, str) and vid_url.startswith(("http://", "https://", "rtsp://", "rtsps://")):
                stream_url = vid_url

        if not stream_url:
            return None

        worker = _CameraWorker(entity_id, stream_url, width, height)
        self._workers[key] = worker
        worker.start()

        # Wait briefly (up to ~2.5s) for the very first decoded frame so the UI fills immediately.
        for _ in range(25):
            if worker.latest_frame is not None:
                return worker.latest_frame
            if worker.task and worker.task.done():
                break
            await asyncio.sleep(0.1)
        return worker.latest_frame
