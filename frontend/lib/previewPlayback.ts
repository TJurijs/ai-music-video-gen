import { previewIndex, type PreviewClip } from "./scenePreview";

export type PlaybackState = "playing" | "paused" | "waiting" | "ended";

export function createPreviewPlayback(
  clips: PreviewClip[],
  song: HTMLAudioElement,
  videos: [HTMLVideoElement, HTMLVideoElement],
  onIndex: (index: number) => void,
  onState: (state: PlaybackState, message?: string) => void,
) {
  const start = clips[0].start;
  const end = clips[clips.length - 1].end;
  // Assembly can adjust the outgoing framing as well as the incoming exposure.
  // Only load the matched versions for shots touching a linked cut.
  const sources = clips.map(({ scene, src }, i) =>
    scene.chain_from_prev || clips[i + 1]?.scene.chain_from_prev
      ? `/api/scenes/${scene.id}/autoplay?source=${encodeURIComponent(src)}`
      : src);
  let index = -1;
  let visible = -1;
  let preload = false;
  let playing = false;
  let disposed = false;
  let frame = 0;
  let state: PlaybackState = "paused";

  function report(next: PlaybackState, message?: string) {
    if (state !== next || message) onState(next, message);
    state = next;
  }

  function load(video: HTMLVideoElement, position: number) {
    if (video.getAttribute("src") !== sources[position]) {
      video.muted = true;
      video.src = sources[position];
      video.playbackRate = 1;
    }
  }

  function retryOriginal(video: HTMLVideoElement, position: number) {
    // A take could change during playback, or a cached correction might fail.
    // Retry the originally selected file once, including while preloading.
    if (video.error && clips[position] && video.getAttribute("src") === sources[position]
      && sources[position] !== clips[position].src) {
      sources[position] = clips[position].src;
      load(video, position);
    }
  }

  function stop(next: PlaybackState, message?: string) {
    playing = false;
    cancelAnimationFrame(frame);
    song.pause();
    videos.forEach(v => v.pause());
    report(next, message);
  }

  function play(media: HTMLMediaElement) {
    if (!media.paused) return;
    media.play().catch(error => {
      if (disposed || !playing || error.name === "AbortError") return;
      if (media === song || media === videos[index % 2]) {
        stop("paused", "Playback paused. Press Play to resume.");
      }
    });
  }

  // The song is the only audible track and the only clock. Never restart it
  // on a normal cut, or seek it to correct a late picture.
  function sync() {
    cancelAnimationFrame(frame);
    if (disposed) return;
    const time = song.currentTime;
    const target = previewIndex(clips, time);
    const video = videos[target % 2];
    const standby = videos[1 - target % 2];
    if (index !== target) {
      index = target;
      preload = true;
      standby.pause();
      load(video, index);
    }
    retryOriginal(video, index);
    retryOriginal(standby, index + 1);
    if (song.error || video.error) {
      onIndex(index);
      stop("paused", song.error ? "Could not load the song." : `Could not load scene ${clips[index].scene.order}. Try reopening the preview.`);
      return;
    }
    const offset = Math.max(0, time - clips[index].start);
    // Keep a short take's final frame on screen. Cut long takes at the next
    // song boundary. Only seek the muted picture on a scrub or substantial drift.
    const holding = video.duration <= offset || video.ended;
    const drift = Math.min(offset, video.duration) - video.currentTime;
    if (video.readyState >= 1 && !video.seeking && Math.abs(drift) > (playing ? 0.12 : 0.001)) {
      video.currentTime = Math.min(offset, video.duration);
    }
    // Keep the outgoing picture visible until the incoming frame is decoded.
    // Recycle its player on a later tick to avoid a flash of black at the cut.
    if (video.readyState >= 2 && !video.seeking) {
      if (visible !== index) {
        visible = index;
        onIndex(index);
      } else if (preload && clips[index + 1]) {
        // After Replay cut the next video may still be parked mid-take.
        // Rewind it now, while it is hidden, instead of seeking at the cut.
        preload = false;
        if (standby.getAttribute("src") !== sources[index + 1]) load(standby, index + 1);
        else {
          if (standby.currentTime > 0) standby.currentTime = 0;
          standby.playbackRate = 1;
        }
      }
    }
    if (song.ended || time >= end) {
      stop("ended");
      return;
    }
    if (!playing) return;
    if (video.readyState < (holding ? 2 : 3) || video.seeking || song.readyState < 3 || song.seeking) {
      song.pause();
      video.pause();
      report("waiting");
    } else {
      play(song);
      if (!holding) {
        // Decoders can take a frame to start. Gently bring just the muted
        // picture into step, with a dead band to avoid repeated rate changes.
        const rate = Math.abs(drift) < 0.012 ? 1
          : Math.abs(drift) < 0.03 ? video.playbackRate : drift > 0 ? 1.06 : 0.94;
        if (rate !== video.playbackRate) video.playbackRate = rate;
        play(video);
      }
      report("playing");
    }
    frame = requestAnimationFrame(sync);
  }

  function seek(time: number) {
    song.currentTime = Math.max(start, Math.min(time, end));
    if (!playing) report("paused");
    sync();
  }

  function startPlaying() {
    if (state === "ended") seek(start);
    playing = true;
    sync();
  }

  // A paused seek can finish after the new video's metadata arrives.
  function updatePaused() {
    if (!playing) sync();
  }
  song.addEventListener("ended", sync);
  song.addEventListener("error", sync);
  for (const video of videos) {
    video.addEventListener("loadedmetadata", updatePaused);
    video.addEventListener("loadeddata", updatePaused);
    video.addEventListener("seeked", updatePaused);
    video.addEventListener("error", updatePaused);
  }
  return {
    seek,
    play: startPlaying,
    pause: () => stop("paused"),
    dispose() {
      disposed = true;
      playing = false;
      cancelAnimationFrame(frame);
      song.removeEventListener("ended", sync);
      song.removeEventListener("error", sync);
      song.pause();
      for (const video of videos) {
        video.removeEventListener("loadedmetadata", updatePaused);
        video.removeEventListener("loadeddata", updatePaused);
        video.removeEventListener("seeked", updatePaused);
        video.removeEventListener("error", updatePaused);
        video.pause();
      }
    },
  };
}
