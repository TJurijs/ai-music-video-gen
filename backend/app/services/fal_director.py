"""Capture a song-driven MiniMax H3 Max Director WebRTC session as a scene MP4."""

import asyncio
import json
import re
from collections.abc import Callable
from fractions import Fraction
from pathlib import Path

import httpx

from app.config import DIRECTOR_MAX_SECONDS
from app.services.fal_client import _headers


MODEL_ID = "minimax/h3-max/director"
MIN_DURATION = 5
MAX_DURATION = DIRECTOR_MAX_SECONDS
RESOLUTIONS = ("480p", "768p", "1080p")
ASPECTS = ("16:9", "9:16", "1:1")
FPS = 24
# Signaling follows the fal-js WMA extension; media never traverses this client.
# https://github.com/fal-ai/fal-js/blob/main/libs/client/src/realtime/wma.ts
WMA_URL = "https://wma.fal.run"
DEFAULT_ICE = [{"urls": "stun:stun.l.google.com:19302"}]


def transport_available() -> bool:
    try:
        import aiortc
        import av
        return bool(aiortc.RTCPeerConnection and av.VideoFrame)
    except (ImportError, OSError):
        return False


def split_timeline(prompt: str, duration: int) -> tuple[str, list[dict]]:
    premise, marker, timeline = prompt.partition("[DIRECTOR TIMELINE]")
    if not marker:
        return prompt, []
    beats = []
    previous = -1
    for line in timeline.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"(\d+)s\s+(.+)", line.strip())
        if not match:
            raise RuntimeError("Director timeline lines must start with a whole-second offset, such as 35s.")
        offset = int(match[1])
        if not previous < offset < duration:
            raise RuntimeError("Director timeline offsets must increase and fall inside the video.")
        beats.append({"offset": offset, "prompt": match[2]})
        previous = offset
    if not premise.strip() or not beats or len(beats) > 62:
        raise RuntimeError("Director needs an opening prompt and 1–62 timeline directions.")
    return premise.strip(), beats


def build_configuration(
    *, prompt: str, duration: int, resolution: str, aspect_ratio: str,
    image_url: str, end_image_url: str | None, audio_url: str,
) -> dict:
    if type(duration) is not int or not MIN_DURATION <= duration <= MAX_DURATION:
        raise ValueError(f"H3 Max Director requires a {MIN_DURATION}–{MAX_DURATION}s whole-second scene.")
    if resolution not in RESOLUTIONS or aspect_ratio not in ASPECTS:
        raise ValueError("H3 Max Director does not support this resolution or aspect ratio.")
    if not prompt.strip() or len(prompt) > 50_000 or not image_url or not audio_url:
        raise ValueError("H3 Max Director needs a prompt, a first frame, and the scene's song excerpt.")
    # fal's top-level end image applies to the opening chunk. A timed script
    # works for both a short single chunk and an ending later in the session.
    premise, beats = split_timeline(prompt, duration)
    if beats and beats[0]["offset"] == 0:
        script = [{**beats[0], "audio_url": audio_url}, *beats[1:]]
    else:
        script = [{"offset": 0, "audio_url": audio_url}, *beats]
    if end_image_url:
        script.append({"offset": duration, "end_image_url": end_image_url})
    return {
        "type": "configure", "protocol_version": 1, "prompt_version": 1,
        "prompt": premise, "resolution": resolution, "aspect_ratio": aspect_ratio,
        "image_url": image_url, "script": script,
    }


class _Timeline:
    """Track finished chunks announced on the control channel, separate from RTP."""

    def __init__(self, duration: int, anchored: bool):
        self.requested_frames = duration * FPS
        self.anchored = anchored
        self.available_frames = 0
        self.last_chunk = -1
        self.final_frame = None if anchored else self.requested_frames
        self.changed = asyncio.Event()
        self.chunk_starts = {}
        self.buffered_chunks = set()

    def note_buffering(self, notice: dict) -> None:
        index = notice.get("chunk_index")
        if type(index) is int and index >= 0:
            self.buffered_chunks.add(index)

    def buffered_boundary(self, index: int) -> bool:
        return self.chunk_starts.get(index) in self.buffered_chunks

    def add(self, notice: dict) -> None:
        if self.final_frame is not None and self.available_frames >= self.final_frame:
            return
        index = notice.get("chunk_index")
        if type(index) is not int:
            raise RuntimeError("H3 Max Director sent an invalid video chunk notice.")
        if index <= self.last_chunk:
            return
        if index != self.last_chunk + 1:
            raise RuntimeError("H3 Max Director skipped a video chunk.")
        count = notice.get("presented_frame_count")
        if count is None:
            seconds = notice.get("playback_seconds")
            count = round(seconds * FPS) if isinstance(seconds, (int, float)) and 0 < seconds <= 16 else 0
        if type(count) is not int or not 1 <= count <= 16 * FPS:
            raise RuntimeError("H3 Max Director sent an invalid video frame count.")
        self.last_chunk = index
        self.chunk_starts[self.available_frames] = index
        self.available_frames += count
        if self.anchored:
            if notice.get("script_end_keyframe") is True:
                # The cut and audio are fixed. A missing anchor or a chunk
                # delivered on another schedule must not become an active clip.
                if abs(self.available_frames - self.requested_frames) > 1:
                    raise RuntimeError("H3 Max Director delivered its last frame at the wrong song time.")
                self.final_frame = self.available_frames
            elif self.available_frames >= self.requested_frames:
                raise RuntimeError("H3 Max Director did not report the requested last-frame anchor.")
        self.changed.set()

    async def wait_for_frame(self, index: int) -> None:
        while self.available_frames <= index:
            self.changed.clear()
            await self.changed.wait()


async def _discover_ice(client: httpx.AsyncClient) -> list:
    endpoints = [
        (f"{WMA_URL}/ice", {"app_id": MODEL_ID}),
        (f"https://fal.run/{MODEL_ID}/ice", {}),
    ]
    for url, inputs in endpoints:
        try:
            response = await client.post(url, json=inputs, timeout=5.0)
            if response.is_success:
                servers = response.json().get("ice_servers")
                if isinstance(servers, list) and servers:
                    return servers
        except (httpx.RequestError, ValueError, AttributeError):
            continue
    return DEFAULT_ICE


async def _heartbeat(client: httpx.AsyncClient, session_id: str) -> None:
    strikes = 0
    while True:
        await asyncio.sleep(5)
        try:
            response = await client.post(
                f"{WMA_URL}/session/heartbeat", json={"session_id": session_id}, timeout=4.0,
            )
            status = response.json() if response.is_success else None
        except (httpx.RequestError, ValueError):
            status = None
        alive = status.get("alive") if isinstance(status, dict) else None
        if alive is False:
            raise RuntimeError("fal reported that the H3 Max Director session ended.")
        strikes = 0 if isinstance(status, dict) else strikes + 1
        if strikes >= 3:
            raise RuntimeError("Lost the H3 Max Director session heartbeat.")


async def _capture_video(track, timeline: _Timeline, output_path: str) -> None:
    import av
    from aiortc.mediastreams import MediaStreamError

    index = 0
    clock_offset = None
    previous_timestamp = None
    time_base = Fraction(1, FPS)
    with av.open(output_path, "w", format="mp4", options={"movflags": "+faststart"}) as container:
        stream = container.add_stream("libx264", rate=FPS, options={"preset": "veryfast", "crf": "17"})
        stream.pix_fmt = "yuv420p"
        while timeline.final_frame is None or index < timeline.final_frame:
            await timeline.wait_for_frame(index)
            try:
                frame = await track.recv()
            except MediaStreamError:
                raise RuntimeError("H3 Max Director stopped before all video frames arrived.") from None
            if frame.pts is None or frame.time_base is None:
                raise RuntimeError("H3 Max Director sent video without timing information.")
            timestamp = frame.pts * frame.time_base
            if index == 0:
                stream.width, stream.height = frame.width, frame.height
                clock_offset = timestamp
            if previous_timestamp is not None:
                delta = timestamp - previous_timestamp
                drift = timestamp - clock_offset - index * time_base
                # Fal can hold its media clock between chunks or advance RTP
                # during a reported buffer wait. Rebuild the song clock from
                # the delivered frame counts, allowing a gap only at that seam.
                if delta > time_base * Fraction(3, 2) and timeline.buffered_boundary(index):
                    clock_offset += drift
                elif abs(drift) > time_base / 2:
                    raise RuntimeError("H3 Max Director's stream dropped frames or paused during playback.")
            previous_timestamp = timestamp
            frame.pts, frame.time_base = index, time_base
            for packet in stream.encode(frame):
                container.mux(packet)
            index += 1
        for packet in stream.encode():
            container.mux(packet)


async def _run_session(
    config: dict, duration: int, anchored: bool, output_path: str,
    on_session: Callable[[str], None] | None,
) -> None:
    from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
    from aiortc.contrib.media import MediaBlackhole
    from aiortc.exceptions import InvalidStateError

    async with httpx.AsyncClient(headers=_headers(), timeout=120.0) as client:
        servers = await _discover_ice(client)
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[
            RTCIceServer(
                urls=server["urls"], username=server.get("username"), credential=server.get("credential"),
            )
            for server in servers
        ]))
        audio_sink = MediaBlackhole()
        tasks = []
        channel = None
        try:
            loop = asyncio.get_running_loop()
            video_track = loop.create_future()
            failure = loop.create_future()
            timeline = _Timeline(duration, anchored)

            def report_error(error: Exception) -> None:
                if not failure.done():
                    failure.set_result(error)

            @pc.on("track")
            async def accept_track(track):
                if track.kind == "video" and not video_track.done():
                    video_track.set_result(track)
                elif track.kind == "audio":
                    # The app mixes the original song in preview and assembly.
                    audio_sink.addTrack(track)
                    await audio_sink.start()

            @pc.on("connectionstatechange")
            def connection_changed():
                if pc.connectionState == "failed":
                    report_error(RuntimeError("Could not establish the fal Director WebRTC media connection."))

            pc.addTransceiver("video", direction="recvonly")
            pc.addTransceiver("audio", direction="recvonly")
            channel = pc.createDataChannel("control")

            @channel.on("open")
            def configure():
                try:
                    channel.send(json.dumps(config))
                except InvalidStateError:
                    report_error(RuntimeError("H3 Max Director disconnected before configuration."))

            @channel.on("close")
            def closed():
                report_error(RuntimeError("H3 Max Director closed the control channel early."))

            @channel.on("message")
            def handle_message(raw):
                try:
                    payload = json.loads(raw)
                except (ValueError, TypeError):
                    return
                if not isinstance(payload, dict):
                    return
                kind = payload.get("type")
                if kind in ("error", "audio_rejected", "prompt_rejected"):
                    raw_code = payload.get("code") or payload.get("reason")
                    code = raw_code if isinstance(raw_code, str) and re.fullmatch(r"[a-z_]{1,60}", raw_code) else "unknown_error"
                    report_error(RuntimeError(f"H3 Max Director rejected the session ({code})."))
                elif kind == "chunk":
                    try:
                        timeline.add(payload)
                    except RuntimeError as exc:
                        report_error(exc)
                elif kind == "deadline_missed" and payload.get("behavior") == "freeze_video_and_silence_audio_until_ready":
                    timeline.note_buffering(payload)
                elif kind == "stream_exhausted" and (
                    timeline.final_frame is None or timeline.available_frames < timeline.final_frame
                ):
                    report_error(RuntimeError("H3 Max Director finished before the requested scene ending."))

            try:
                await asyncio.wait_for(pc.setLocalDescription(await pc.createOffer()), timeout=20)
            except TimeoutError:
                raise RuntimeError("Timed out gathering WebRTC connection candidates for fal Director.") from None
            local = pc.localDescription
            response = await client.post(f"{WMA_URL}/session", json={
                "app_id": MODEL_ID, "sdp": local.sdp, "type": local.type,
            })
            if not response.is_success:
                raise RuntimeError(f"fal Director could not start a session (HTTP {response.status_code}).")
            answer = response.json()
            session_id = answer["session_id"]
            if on_session:
                on_session(session_id)
            await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type="answer"))

            async def capture():
                await _capture_video(await video_track, timeline, output_path)

            capture_task = asyncio.create_task(capture())
            heartbeat_task = asyncio.create_task(_heartbeat(client, session_id))
            tasks.extend([capture_task, heartbeat_task])
            done, _ = await asyncio.wait(
                (capture_task, heartbeat_task, failure), return_when=asyncio.FIRST_COMPLETED,
            )
            if failure in done:
                raise failure.result()
            if heartbeat_task in done:
                await heartbeat_task
            await capture_task
        finally:
            try:
                if channel is not None and channel.readyState == "open":
                    channel.send('{"type":"stop"}')
                    # Let the stop control message drain before closing the peer.
                    await asyncio.sleep(0.1)
            except InvalidStateError:
                pass
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await audio_sink.stop()
                await pc.close()


async def render_clip(
    *, prompt: str, duration: int, resolution: str, aspect_ratio: str,
    image_url: str, end_image_url: str | None, audio_url: str, output_path: str,
    is_cancelled: Callable[[], bool] | None = None,
    on_session: Callable[[str], None] | None = None,
) -> None:
    """Capture a bounded Director session. Live sessions can't resume after disconnect."""
    config = build_configuration(
        prompt=prompt, duration=duration, resolution=resolution, aspect_ratio=aspect_ratio,
        image_url=image_url, end_image_url=end_image_url, audio_url=audio_url,
    )
    if not transport_available():
        raise RuntimeError("H3 Max Director requires the backend's aiortc and PyAV dependencies.")
    if is_cancelled and is_cancelled():
        raise asyncio.CancelledError

    destination = Path(output_path)
    temporary = destination.with_name(destination.name + ".director.partial")
    task = asyncio.create_task(_run_session(config, duration, bool(end_image_url), str(temporary), on_session))
    try:
        async with asyncio.timeout(240 + duration * 3):
            while not task.done():
                if is_cancelled and is_cancelled():
                    raise asyncio.CancelledError
                await asyncio.wait((task,), timeout=0.25)
            await task
            temporary.replace(destination)
    except TimeoutError:
        raise RuntimeError("H3 Max Director timed out before the scene was captured.") from None
    except httpx.RequestError:
        raise RuntimeError("Could not reach fal during H3 Max Director session setup.") from None
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        temporary.unlink(missing_ok=True)
