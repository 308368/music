// 常驻播放器：音频代理、播放队列、本地历史与收藏。
const Player = (() => {
  const audio = new Audio();
  audio.preload = "metadata";
  const nativeQueue = typeof audio.queueCommand === "function";
  const nativeFavorites = nativeQueue && audio.supportsFavorites === true;
  // The Android service publishes its own session for the native decoder.
  const webMediaSession = window.AndroidAudio ? null : navigator.mediaSession;
  let queue = [];
  let index = -1;
  let queueCleared = false;
  let error = "";
  let resumePosition = 0;
  let lastSavedPosition = 0;
  const modes = ["sequence", ...(nativeQueue || typeof createPhonePlayerSurface === "function" ? ["repeat-all"] : []), "repeat-one", "shuffle"];
  let mode = "sequence";
  let shuffleHistory = [];
  const subs = new Set();
  const on = (fn) => { subs.add(fn); return () => subs.delete(fn); };
  const emit = () => subs.forEach((fn) => { try { fn(); } catch {} });

  const readArray = (key) => {
    try {
      const value = JSON.parse(localStorage.getItem(key) || "[]");
      return Array.isArray(value) ? value.filter((item) => item && typeof item.id === "string") : [];
    } catch { return []; }
  };
  const write = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch {} };
  try {
    const saved = JSON.parse(localStorage.getItem("luna_player") || "{}");
    if (Array.isArray(saved.queue)) queue = saved.queue.filter((item) => item && typeof item.id === "string");
    if (Number.isInteger(saved.index) && saved.index >= 0 && saved.index < queue.length) index = saved.index;
    queueCleared = saved.queueCleared === true && !queue.length;
    if (modes.includes(saved.mode)) mode = saved.mode;
    const progress = JSON.parse(localStorage.getItem("luna_progress") || "null");
    if (queue[index] && progress?.id === queue[index].id && Number.isFinite(progress.seconds) && progress.seconds > 0) {
      resumePosition = progress.seconds;
    }
  } catch {}
  let legacyQueue = null;
  let nativeQueueReady = false;
  let restoreSent = false;
  if (nativeQueue) {
    legacyQueue = { queue, index, mode, queueCleared, position: resumePosition };
    queue = [];
    index = -1;
    mode = "sequence";
    queueCleared = false;
    resumePosition = 0;
  }
  const save = () => write("luna_player", { queue, index, mode, queueCleared });
  const history = () => readArray("luna_history");
  const maxFavorites = 200;
  let nativeFavoriteSongs = null, nativeFavoriteRevision = -1, favoriteRestoreSent = false;
  const recordingIds = (song) => new Set([song.id, ...(Array.isArray(song.alternateIds) ? song.alternateIds : [])]
    .filter((id) => typeof id === "string" && id.length));
  const matchesRecording = (song, ids) => {
    if (ids.has(song.id)) return true;
    return Array.isArray(song.alternateIds) && song.alternateIds.some((id) => ids.has(id));
  };
  const favs = () => {
    if (nativeFavoriteSongs) return nativeFavoriteSongs.slice();
    const groups = [];
    const byId = new Map();
    for (const song of readArray("luna_favs")) {
      const ids = recordingIds(song);
      const matches = new Set([...ids].map((id) => byId.get(id)).filter(Boolean));
      // Favorites are stored newest first. An older row can connect several groups.
      const orderedMatches = [...matches].sort((left, right) => left.order - right.order);
      let group = orderedMatches[0];
      if (!group) {
        group = { song, ids, order: groups.length };
        groups.push(group);
      } else {
        for (const match of orderedMatches.slice(1)) {
          for (const id of match.ids) group.ids.add(id);
        }
        for (const id of ids) group.ids.add(id);
      }
      for (const id of group.ids) byId.set(id, group);
    }
    return groups.filter((group) => byId.get(group.song.id) === group).map(({ song, ids }) => {
      const alternateIds = [...ids].filter((id) => id !== song.id);
      return alternateIds.length ? { ...song, alternateIds } : song;
    });
  };
  const pushHistory = (song) => write("luna_history", [song, ...history().filter((x) => x.id !== song.id)].slice(0, 50));
  const compactLegacyFavorite = (song) => {
    const validId = (id) => typeof id === "string" && /^[A-Za-z0-9_-]{1,100}$/.test(id);
    const row = { id: song.id };
    for (const field of ["title", "_title", "channel", "album", "version"]) {
      if (typeof song[field] === "string") {
        row[field] = Array.from(song[field].replace(/[\x00-\x1f\uD800-\uDFFF]/gu, "")).slice(0, 96).join("");
      }
    }
    for (const field of ["thumbnail", "sourcePageUrl", "licenseUrl"]) {
      const url = song[field];
      if (typeof url === "string" && url.length <= 96 && !/[\x00-\x1f\\"]/u.test(url)) row[field] = url;
    }
    if (typeof song.duration === "string" && /^\d{1,4}:[0-5]\d$/.test(song.duration)) row.duration = song.duration;
    if (["neko", "gd", "jamendo"].includes(song.source)) row.source = song.source;
    if (song.playable === false) row.playable = false;
    if (Array.isArray(song.alternateIds)) row.alternateIds = song.alternateIds.filter(validId).slice(0, maxFavorites * 9 - 1);
    if (validId(song.preferredSourceId) && Number.isSafeInteger(song.preferredSourceVerifiedAt)) {
      row.preferredSourceId = song.preferredSourceId;
      row.preferredSourceVerifiedAt = song.preferredSourceVerifiedAt;
    }
    return row;
  };
  const restoreNativeFavorites = () => {
    if (nativeFavoriteSongs || favoriteRestoreSent) return true;
    let songs = readArray("luna_favs").slice(0, maxFavorites);
    if (JSON.stringify({ songs }).length > 512 * 1024) {
      songs = songs.filter((song) => /^[A-Za-z0-9_-]{1,100}$/.test(song.id)).map(compactLegacyFavorite);
      if (JSON.stringify({ songs }).length > 512 * 1024) {
        songs = songs.map((song) => Array.isArray(song.alternateIds)
          ? { ...song, alternateIds: song.alternateIds.slice(0, 8) } : song);
      }
    }
    favoriteRestoreSent = audio.queueCommand("restoreFavorites", { songs }) === true;
    return favoriteRestoreSent;
  };
  const syncNativeFavorites = (state, event) => {
    if (!nativeFavorites) return;
    if (event === "disconnect") {
      favoriteRestoreSent = false;
      nativeFavoriteRevision = -1;
      return;
    }
    if (!state?.initialized) {
      if (state?.initialized === false) {
        nativeFavoriteSongs = null;
        restoreNativeFavorites();
      }
      return;
    }
    if (!Array.isArray(state.songs) || !Number.isSafeInteger(state.revision) ||
        (event !== "sync" && state.revision <= nativeFavoriteRevision)) return;
    nativeFavoriteRevision = state.revision;
    nativeFavoriteSongs = state.songs;
    favoriteRestoreSent = false;
    audio.dispatchEvent(new Event("favoriteschanged"));
    emit();
  };
  const toggleFav = (song) => {
    if (nativeFavorites) {
      if (!restoreNativeFavorites() || audio.queueCommand("toggleFavorite", { song }) !== true) {
        audio.dispatchEvent(new Event("favoriteunavailable"));
      }
      return null;
    }
    const ids = recordingIds(song);
    const list = favs();
    const remaining = list.filter((favorite) => !matchesRecording(favorite, ids));
    const added = remaining.length === list.length;
    if (added) remaining.unshift(song);
    write("luna_favs", remaining.slice(0, maxFavorites));
    emit();
    return added;
  };
  const isFav = (song) => {
    const ids = typeof song === "string" ? new Set([song]) : recordingIds(song || {});
    return (nativeFavoriteSongs || readArray("luna_favs")).some((favorite) => matchesRecording(favorite, ids));
  };
  const current = () => index >= 0 && index < queue.length ? queue[index] : null;
  const maxQueueTracks = 250;
  const findRecording = (song) => {
    const exact = queue.findIndex((item) => item.id === song.id);
    if (exact >= 0) return exact;
    const ids = recordingIds(song);
    return queue.findIndex((item) => matchesRecording(item, ids));
  };
  const requestNativeQueue = (command, payload) => {
    if (audio.queueCommand(command, payload) === true) return true;
    const songs = payload.queue;
    if (!songs) return false;
    // The bridge bounds message size. Keep the selected song when reducing an oversized list.
    for (let count = Math.min(songs.length - 1, maxQueueTracks); count > 0; count = Math.floor(count / 2)) {
      const smaller = { ...payload, queue: songs.slice(0, count) };
      if (payload.index >= count) {
        smaller.index = count - 1;
        smaller.queue[smaller.index] = songs[payload.index];
      }
      if (audio.queueCommand(command, smaller) === true) return true;
    }
    return false;
  };
  const restoreNativeQueue = () => {
    if (nativeQueueReady || restoreSent) return true;
    restoreSent = requestNativeQueue("restore", legacyQueue);
    return restoreSent;
  };
  const sendQueueCommand = (command, payload = {}) => restoreNativeQueue() && requestNativeQueue(command, payload);
  const startHeart = () => {
    if (!nativeQueue) return false;
    const legacy = history().filter((song) => typeof song?.id === "string" && (song.title || song._title) && song.channel)
      .slice(0, 12).map((song) => ({
        id: song.id.slice(0, 96),
        title: String(song.title || song._title).slice(0, 120),
        channel: String(song.channel).slice(0, 120),
      }));
    return sendQueueCommand("startHeart", { legacy });
  };
  const syncNativeQueue = (state) => {
    if (!nativeQueue || !Array.isArray(state?.queue)) return;
    if (state.initialized === false) {
      restoreNativeQueue();
      return;
    }
    nativeQueueReady = true;
    legacyQueue = null;
    const previous = current();
    const previousSongs = new Map(queue.map((song) => [song.id, song]));
    const selected = Number.isInteger(state.index) ? state.queue[state.index] : null;
    const songs = state.queue.filter((song) => song && typeof song.id === "string");
    index = songs.indexOf(selected);
    queue = songs.map((song) => {
      const old = previousSongs.get(song.id);
      return old && JSON.stringify(old) === JSON.stringify(song) ? old : song;
    });
    queueCleared = state.queueCleared === true && !queue.length;
    if (modes.includes(state.mode)) mode = state.mode;
    const song = current();
    if (song && previous?.id !== song.id) pushHistory(song);
  };
  const savePosition = (seconds) => {
    if (!current() || !Number.isFinite(seconds)) return;
    lastSavedPosition = seconds;
    write("luna_progress", { id: current().id, seconds });
  };
  const capturePosition = () => {
    if (audio.src && audio.readyState >= 1 && !resumePosition) {
      savePosition(audio.ended ? 0 : audio.currentTime);
    }
  };

  const syncMediaSession = (song) => {
    if (!webMediaSession || (song && !("MediaMetadata" in window))) return;
    webMediaSession.metadata = song ? new MediaMetadata({
      title: song._title || song.title || "未知歌曲", artist: song.channel || "",
      artwork: song.thumbnail ? [{ src: song.thumbnail }] : [],
    }) : null;
  };
  const isQueueIndex = (position) => Number.isInteger(position) && position >= 0 && position < queue.length;
  const playIndex = (nextIndex, autoplay = true, { remember = true, startAt = 0 } = {}) => {
    if (!isQueueIndex(nextIndex)) return false;
    if (nativeQueue) return sendQueueCommand("playIndex", { index: nextIndex, autoplay });
    if (mode === "shuffle" && remember && index >= 0 && index !== nextIndex) {
      shuffleHistory.push(index);
      shuffleHistory = shuffleHistory.slice(-100);
    }
    index = nextIndex;
    const song = queue[index];
    error = "";
    resumePosition = startAt;
    savePosition(startAt);
    audio.src = API.proxyUrl(song.id);
    syncMediaSession(song);
    pushHistory(song);
    save(); emit();
    if (autoplay) audio.play().catch(() => {});
    return true;
  };
  const playQueue = (list, startId, autoplay = true) => {
    const songs = Array.isArray(list) ? list.filter((song) => song?.id) : [];
    if (!songs.length) return false;
    const found = startId ? songs.findIndex((song) => song.id === startId) : 0;
    if (nativeQueue) return sendQueueCommand("playQueue", { queue: songs, index: Math.max(found, 0), autoplay });
    queue = songs;
    queueCleared = false;
    shuffleHistory = [];
    return playIndex(found >= 0 ? found : 0, autoplay, { remember: false });
  };
  const playSong = (song) => {
    if (!song?.id) return false;
    if (nativeQueue) return sendQueueCommand("playSong", { song });
    const found = findRecording(song);
    if (found === index && found >= 0) {
      if (!audio.src) return playIndex(index, true, { startAt: resumePosition });
      if (audio.paused || audio.ended) audio.play().catch(() => {});
      return true;
    }
    if (found >= 0) return playIndex(found);
    if (queue.length >= maxQueueTracks) {
      audio.dispatchEvent(new Event("queuefull"));
      return false;
    }
    const insertion = index + 1;
    queue.splice(insertion, 0, song);
    shuffleHistory = shuffleHistory.map((previous) => previous >= insertion ? previous + 1 : previous);
    queueCleared = false;
    return playIndex(insertion);
  };
  const seedQueue = (list) => {
    if (!queueCleared && !queue.length && Array.isArray(list) && list.length) {
      if (nativeQueue) {
        sendQueueCommand("seedQueue", { queue: list.filter((song) => song?.id) });
        return;
      }
      queue = list.filter((song) => song?.id);
      index = -1;
      save();
    }
  };
  const appendNext = (song) => {
    if (!song?.id || nativeQueue) {
      const accepted = !!song?.id && sendQueueCommand("appendNext", { song });
      if (!accepted) audio.dispatchEvent(new Event("nextunavailable"));
      return accepted;
    }
    const found = findRecording(song);
    if (found >= 0 && found === index) {
      audio.dispatchEvent(new Event("nextcurrent"));
      return false;
    }
    if (found < 0 && queue.length >= maxQueueTracks) {
      audio.dispatchEvent(new Event("queuefull"));
      return false;
    }
    if (found >= 0) {
      [song] = queue.splice(found, 1);
      if (found < index) index--;
    }
    queue.splice(Math.max(0, index + 1), 0, song);
    if (index < 0) index = 0;
    queueCleared = false;
    shuffleHistory = [];
    save(); emit();
    audio.dispatchEvent(new Event("nextadded"));
    return true;
  };
  const clearQueue = () => {
    if (!queue.length) return false;
    if (nativeQueue) return sendQueueCommand("clearQueue");
    queue = [];
    index = -1;
    queueCleared = true;
    shuffleHistory = [];
    error = "";
    resumePosition = 0;
    lastSavedPosition = 0;
    write("luna_progress", null);
    save();
    if (typeof audio.clear === "function") {
      audio.clear();
    } else {
      audio.pause?.();
      if (typeof audio.removeAttribute === "function") audio.removeAttribute("src");
      else audio.src = "";
      audio.load?.();
    }
    syncMediaSession(null);
    emit();
    return true;
  };
  const removeQueueItem = (at) => {
    if (!isQueueIndex(at)) return false;
    if (nativeQueue) return sendQueueCommand("removeQueueItem", { index: at });
    if (queue.length === 1) return clearQueue();
    const removingCurrent = at === index;
    const autoplay = audio.playingIntent ?? (!audio.paused && !audio.ended);
    queue.splice(at, 1);
    shuffleHistory = shuffleHistory.filter((previous) => previous !== at).map((previous) => previous > at ? previous - 1 : previous);
    if (removingCurrent) {
      const replacement = Math.min(at, queue.length - 1);
      while (shuffleHistory.at(-1) === replacement) shuffleHistory.pop();
      return playIndex(replacement, autoplay, { remember: false });
    }
    if (index > at) index--;
    save(); emit();
    return true;
  };
  const moveQueueItem = (from, to) => {
    if (!isQueueIndex(from) || !isQueueIndex(to) || from === to) return false;
    if (nativeQueue) return sendQueueCommand("moveQueueItem", { from, to });
    const [song] = queue.splice(from, 1);
    queue.splice(to, 0, song);
    const shiftPosition = (position) => {
      if (position === from) return to;
      if (position > from && position <= to) return position - 1;
      if (position >= to && position < from) return position + 1;
      return position;
    };
    index = shiftPosition(index);
    shuffleHistory = shuffleHistory.map(shiftPosition);
    save(); emit();
    return true;
  };
  const randomIndex = () => {
    if (queue.length < 2) return index;
    let candidate = index;
    while (candidate === index) candidate = Math.floor(Math.random() * queue.length);
    return candidate;
  };
  const next = (fromEnded = false) => {
    if (!current()) return false;
    if (nativeQueue) return fromEnded !== true && sendQueueCommand("next");
    if (fromEnded === true && mode === "repeat-one") {
      audio.currentTime = 0;
      audio.play().catch(() => {});
      emit();
      return true;
    }
    if (mode === "shuffle") return playIndex(randomIndex());
    if (mode === "repeat-all" && index === queue.length - 1) return playIndex(0);
    return index < queue.length - 1 && playIndex(index + 1);
  };
  const prev = (options) => {
    if (!current()) return false;
    const skipRestart = options?.skipRestart === true;
    if (nativeQueue) return sendQueueCommand("prev", skipRestart ? { skipRestart } : {});
    if (!skipRestart && audio.currentTime > 4) { audio.currentTime = 0; return true; }
    if (mode === "shuffle" && shuffleHistory.length) {
      return playIndex(shuffleHistory.pop(), true, { remember: false });
    }
    if (mode === "repeat-all" && index === 0) return playIndex(queue.length - 1);
    return index > 0 && playIndex(index - 1);
  };
  const cycleMode = () => {
    const nextMode = modes[(modes.indexOf(mode) + 1) % modes.length];
    if (nativeQueue) return sendQueueCommand("cycleMode") ? nextMode : mode;
    mode = nextMode;
    shuffleHistory = [];
    save(); emit();
    return mode;
  };
  const toggle = async () => {
    if (nativeQueue) return sendQueueCommand("toggle");
    if (!current()) return;
    const source = audio.src;
    try {
      if (!source) { playIndex(index, true, { startAt: resumePosition }); return; }
      if (audio.paused) await audio.play(); else audio.pause();
    }
    catch {
      if (!current() || audio.src !== source) return;
      error = "浏览器阻止了播放，请再次点击播放";
      emit();
    }
  };
  const seek = (fraction) => {
    if (current() && Number.isFinite(audio.duration)) audio.currentTime = Math.max(0, Math.min(1, fraction)) * audio.duration;
  };

  ["timeupdate", "durationchange", "pause", "canplay"].forEach((event) => audio.addEventListener(event, emit));
  for (const event of ["play", "waiting"]) audio.addEventListener(event, () => { error = ""; emit(); });
  audio.addEventListener("error", (event) => {
    if (!current()) return;
    error = event?.detail || "播放失败，音频链接可能已失效";
    emit();
  });
  if (nativeQueue) {
    audio.addEventListener("ended", emit);
  } else {
    audio.addEventListener("loadedmetadata", () => {
      if (!resumePosition) return;
      const position = resumePosition;
      resumePosition = 0;
      if (!Number.isFinite(audio.duration) || position < audio.duration) audio.currentTime = position;
      capturePosition();
      emit();
    });
    audio.addEventListener("timeupdate", () => {
      if (Math.abs(audio.currentTime - lastSavedPosition) >= 5) capturePosition();
    });
    audio.addEventListener("pause", capturePosition);
    audio.addEventListener("seeked", capturePosition);
    window.addEventListener?.("pagehide", capturePosition);
    audio.addEventListener("ended", () => { savePosition(0); if (!next(true)) emit(); });
  }
  if (webMediaSession) {
    const setMediaAction = (action, handler) => {
      try { webMediaSession.setActionHandler(action, handler); } catch {}
    };
    setMediaAction("play", () => { if (current()) return audio.play(); });
    setMediaAction("pause", () => audio.pause());
    setMediaAction("previoustrack", prev);
    setMediaAction("nexttrack", next);
    setMediaAction("seekto", ({ seekTime }) => { if (current() && Number.isFinite(seekTime)) audio.currentTime = seekTime; });
  }
  return {
    audio, on, current, playIndex, playQueue, playSong, seedQueue, appendNext, clearQueue, removeQueueItem, moveQueueItem,
    next, prev, toggle, seek, cycleMode, syncNativeQueue, syncNativeFavorites, startHeart,
    stopHeart: () => nativeQueue && sendQueueCommand("stopHeart"),
    retryHeart: () => nativeQueue && sendQueueCommand("retryHeart"),
    get nativeQueueReady() { return nativeQueueReady; },
    get queue() { return queue.slice(); }, get index() { return index; },
    get paused() { return !current() || audio.paused; },
    get currentTime() { return current() ? resumePosition || audio.currentTime || 0 : 0; },
    get duration() { return current() ? audio.duration || 0 : 0; },
    get waiting() { return !!current() && audio.readyState < 3 && !audio.paused; },
    get error() { return nativeQueue ? audio.state?.message || "" : error; },
    get mode() { return mode; }, history, favs, toggleFav, isFav,
  };
})();
