"""Direct WebRTC live video receiver for Home Assistant cameras (e.g. Ring) using aiortc."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from typing import Any

_LOGGER = logging.getLogger(__name__)

WEBRTC_IDLE_TIMEOUT_S = 12.0
WEBRTC_MIN_FRAME_INTERVAL_S = 0.18  # ~5.5 fps max to keep CPU & Wi-Fi crisp


def _frame_to_rgb565(frame: Any, width: int, height: int) -> bytes:
    """Center-crop, resize, and pack a PyAV VideoFrame into little-endian RGB565."""
    rgb = frame.to_rgb().to_ndarray()
    # Use PIL for fast bilinear crop+resize to exact (width, height).
    from PIL import Image  # noqa: PLC0415

    img = Image.fromarray(rgb, mode="RGB")
    src_w, src_h = img.size
    target_ratio = width / float(height)
    src_ratio = src_w / float(src_h) if src_h else target_ratio
    if src_ratio > target_ratio:
        crop_w = int(round(src_h * target_ratio))
        left = max(0, (src_w - crop_w) // 2)
        img = img.crop((left, 0, left + crop_w, src_h))
    else:
        crop_h = int(round(src_w / target_ratio))
        top = max(0, (src_h - crop_h) // 2)
        img = img.crop((0, top, src_w, top + crop_h))
    img = img.resize((width, height), Image.Resampling.BILINEAR)
    pixels = img.tobytes()
    out = bytearray(width * height * 2)
    j = 0
    for i in range(0, len(pixels), 3):
        val = ((pixels[i] & 0xF8) << 8) | ((pixels[i + 1] & 0xFC) << 3) | (pixels[i + 2] >> 3)
        out[j] = val & 0xFF
        out[j + 1] = (val >> 8) & 0xFF
        j += 2
    return bytes(out)


def _get_camera_entity(hass: Any, entity_id: str) -> Any | None:
    """Locate the live HA Camera entity instance for WebRTC offer handling."""
    comp = getattr(hass, "data", {}).get("camera")
    if comp is None:
        return None
    getter = getattr(comp, "get_entity", None)
    if callable(getter):
        return getter(entity_id)
    return None


class WebRTCCameraWorker:
    """Hold a single aiortc PeerConnection receiving real-time video from a HA camera."""

    def __init__(self, hass: Any, entity_id: str, width: int, height: int) -> None:
        self.hass = hass
        self.entity_id = entity_id
        self.width = width
        self.height = height
        self.latest_frame: bytes | None = None
        self.last_access = time.monotonic()
        self.session_id = str(uuid.uuid4())
        self.pc: Any = None
        self.task: asyncio.Task[None] | None = None
        self.stopped = False
        self.failed = False

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        self.stopped = True
        if self.pc is not None:
            try:
                await self.pc.close()
            except Exception:  # noqa: BLE001
                pass
            self.pc = None
        if self.task and not self.task.done():
            self.task.cancel()

    async def _run(self) -> None:
        try:
            from aiortc import RTCPeerConnection, RTCSessionDescription  # noqa: PLC0415
            from homeassistant.components.camera.webrtc import (  # noqa: PLC0415
                WebRTCAnswer,
                WebRTCCandidate,
                WebRTCError,
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("aiortc not installed; direct WebRTC disabled for %s", self.entity_id)
            self.failed = True
            return

        entity = _get_camera_entity(self.hass, self.entity_id)
        if entity is None or not hasattr(entity, "async_handle_async_webrtc_offer"):
            _LOGGER.warning("Camera entity %s does not support WebRTC offer handling", self.entity_id)
            self.failed = True
            return

        answer_evt = asyncio.Event()
        answer_sdp: list[str] = []
        error_msg: list[str] = []

        def send_msg(msg: Any) -> None:
            if isinstance(msg, WebRTCAnswer):
                answer_sdp.append(msg.answer)
                answer_evt.set()
            elif isinstance(msg, WebRTCError):
                error_msg.append(f"{msg.code}: {msg.message}")
                answer_evt.set()
            elif isinstance(msg, WebRTCCandidate):
                # Optional trickle ICE candidate from camera provider
                pass

        pc = RTCPeerConnection()
        self.pc = pc
        track_evt = asyncio.Event()
        video_track: list[Any] = []

        @pc.on("track")
        def on_track(track: Any) -> None:
            if getattr(track, "kind", None) == "video":
                video_track.append(track)
                track_evt.set()

        try:
            pc.addTransceiver("video", direction="recvonly")
            offer = await pc.createOffer()
            await pc.setLocalDescription(offer)

            # Briefly allow ICE gathering to include local/SRFLX candidates.
            for _ in range(15):
                if pc.iceGatheringState == "complete":
                    break
                await asyncio.sleep(0.1)

            local_sdp = pc.localDescription.sdp if pc.localDescription else offer.sdp
            await entity.async_handle_async_webrtc_offer(local_sdp, self.session_id, send_msg)

            await asyncio.wait_for(answer_evt.wait(), timeout=12.0)
            if error_msg or not answer_sdp:
                _LOGGER.warning("WebRTC error for %s: %s", self.entity_id, error_msg or "no answer")
                self.failed = True
                return

            await pc.setRemoteDescription(RTCSessionDescription(sdp=answer_sdp[0], type="answer"))
            await asyncio.wait_for(track_evt.wait(), timeout=10.0)
            track = video_track[0]
            _LOGGER.info("WebRTC live video connected for %s (%dx%d)", self.entity_id, self.width, self.height)

            last_convert = 0.0
            while not self.stopped:
                if (time.monotonic() - self.last_access) > WEBRTC_IDLE_TIMEOUT_S:
                    _LOGGER.info("Stopping idle WebRTC stream for %s", self.entity_id)
                    break
                frame = await asyncio.wait_for(track.recv(), timeout=8.0)
                now = time.monotonic()
                if (now - last_convert) < WEBRTC_MIN_FRAME_INTERVAL_S:
                    continue
                last_convert = now
                self.latest_frame = await self.hass.async_add_executor_job(
                    _frame_to_rgb565, frame, self.width, self.height
                )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("WebRTC live stream ended/failed for %s", self.entity_id, exc_info=True)
            self.failed = True
        finally:
            try:
                if hasattr(entity, "async_close_webrtc_session"):
                    entity.async_close_webrtc_session(self.session_id)
            except Exception:  # noqa: BLE001
                pass
            try:
                await pc.close()
            except Exception:  # noqa: BLE001
                pass
            self.pc = None
