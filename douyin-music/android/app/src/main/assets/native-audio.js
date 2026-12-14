// Adapt the Android service's queue and audio state to the player UI.
(() => {
  const bridge = window.AndroidAudio;
  if (!bridge) return;

  const emptyState = () => ({ currentTime: 0, duration: 0, paused: true, readyState: 0, ended: false });
  const newTicket = () => Date.now().toString(36) + "-" + Math.random().toString(36).slice(2);
  const recordingDuration = value => {
    if (typeof value !== "string" || !/^\d{1,4}:[0-5]\d$/.test(value)) return 0;
    const [minutes, seconds] = value.split(":").map(Number);
    return (minutes * 60 + seconds) * 1000;
  };
  const sourceId = (src) => {
    try { return new URL(src, location.href).searchParams.get("id"); }
    catch { return null; }
  };
  let audio;
  class NativeAudio extends EventTarget {
    constructor() {
      super();
      this.state = emptyState();
      this.source = "";
      this.ticket = "";
      this.attaching = false;
      if (typeof bridge.queueCommand === "function") {
        this.queueCommand = (command, payload = {}) => bridge.queueCommand(command, JSON.stringify(payload));
        this.supportsFavorites = typeof bridge.supportsFavorites === "function" && bridge.supportsFavorites();
      }
      audio = this;
    }
    get src() { return this.source; }
    set src(value) {
      const song = Player.current();
      this.pauseRequested = false;
      this.source = String(value);
      this.ticket = newTicket();
      this.state = emptyState();
      const args = [this.source, song?._title || song?.title || "", song?.channel || "", this.ticket];
      const recording = [...args, song?.album || "", recordingDuration(song?.duration)];
      const alternates = Array.isArray(song?.alternateIds) ? song.alternateIds.slice(0, 8) : [];
      const availableSources = [...recording, JSON.stringify(alternates)];
      const preferredId = typeof song?.preferredSourceId === "string" ? song.preferredSourceId : "";
      const verifiedAt = Number.isSafeInteger(song?.preferredSourceVerifiedAt) ? song.preferredSourceVerifiedAt : 0;
      const accepted = typeof bridge.loadWithPreferredSource === "function"
        ? bridge.loadWithPreferredSource(...availableSources, preferredId, verifiedAt)
        : typeof bridge.loadWithAlternates === "function"
          ? bridge.loadWithAlternates(...availableSources)
          : typeof bridge.loadWithRecording === "function"
            ? bridge.loadWithRecording(...recording)
            : typeof bridge.loadWithAlbum === "function"
              ? bridge.loadWithAlbum(...args, song?.album || "") : bridge.load(...args);
      if (!accepted) {
        this.source = "";
        const failedTicket = this.ticket;
        queueMicrotask(() => {
          if (this.ticket === failedTicket) this.dispatchEvent(new Event("error"));
        });
      }
    }
    get paused() { return this.state.paused; }
    get duration() { return this.state.duration || NaN; }
    get ended() { return this.state.ended; }
    get readyState() { return this.state.readyState; }
    get currentTime() { return this.state.currentTime; }
    set currentTime(seconds) {
      if (this.attaching || !Number.isFinite(seconds) || seconds < 0) return;
      this.state.currentTime = seconds;
      bridge.seek(seconds);
    }
    play() {
      if (this.source) {
        this.pauseRequested = false;
        bridge.setPlaying(true);
      }
      return Promise.resolve();
    }
    pause() {
      this.pauseRequested = true;
      bridge.setPlaying(false);
    }
    clear() {
      this.ticket = newTicket();
      this.source = "";
      this.state = emptyState();
      bridge.clear(this.ticket);
    }
  }

  window.Audio = NativeAudio;
  window.receiveNativeAudio = (event, state, ticket) => {
    if (!audio) return;
    if (audio.queueCommand) {
      audio.source = state.src || "";
      audio.ticket = ticket;
      audio.state = { ...emptyState(), ...state };
      if (state.queueState) Player.syncNativeQueue(state.queueState);
      if (event === "disconnect" || state.favoritesState) Player.syncNativeFavorites(state.favoritesState, event);
      if (event === "skippedfailed") toast("已跳过一首暂不可播的歌曲");
      if (event === "error") {
        audio.dispatchEvent(new CustomEvent("error", { detail: state.message }));
      } else if (["sync", "queue", "load", "clear", "disconnect", "heart"].includes(event)) {
        audio.dispatchEvent(new Event("durationchange"));
      } else {
        audio.dispatchEvent(new Event(event));
      }
      return;
    }
    if (event === "disconnect") {
      if (ticket && audio.ticket && ticket !== audio.ticket) return;
      audio.source = "";
      audio.ticket = "";
      audio.state = emptyState();
      audio.dispatchEvent(new Event("pause"));
      return;
    }
    if (audio.ticket && ticket !== audio.ticket) return;
    if (!state.src || sourceId(state.src) !== Player.current()?.id) return;
    if (audio.pauseRequested && (event === "waiting" || event === "play") && !state.paused) return;
    if (event === "pause") audio.pauseRequested = false;
    const attaching = !audio.source;
    audio.source = state.src;
    audio.ticket = ticket;
    audio.state = state;
    if (attaching && state.readyState >= 1) {
      // A surviving service has a more recent position than localStorage.
      audio.attaching = true;
      try { audio.dispatchEvent(new Event("loadedmetadata")); }
      finally { audio.attaching = false; }
    }
    if (event === "nexttrack") Player.next();
    else if (event === "previoustrack") Player.prev();
    else {
      // Clearing src lets the player's next play gesture reopen a failed stream.
      if (event === "error") {
        audio.source = "";
        audio.dispatchEvent(new CustomEvent("error", { detail: state.message }));
      } else {
        audio.dispatchEvent(new Event(event === "sync" ? "durationchange" : event));
      }
    }
  };
  const currentDay = () => {
    const date = new Date();
    return `${date.getFullYear()}-${date.getMonth() + 1}-${date.getDate()}`;
  };
  let homeDay = currentDay();
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && homeDay !== currentDay()) {
      homeDay = currentDay();
      loadPhoneHome();
    }
  });
  document.addEventListener("DOMContentLoaded", () => bridge.ready(), { once: true });
})();
