function playbackPhaseLabel() {
    const state = Player.audio.state;
    if (state?.phase === "connecting") return "\u6b63\u5728\u8fde\u63a5\u97f3\u6e90\u2026";
    if (state?.phase === "switching") return "\u6b63\u5728\u5207\u6362\u97f3\u6e90\u2026";
    if (state?.phase === "buffering") return "\u6b63\u5728\u7f13\u51b2\u2026";
    return "";
}

const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const esc = (value) => String(value || "").replace(/[<>&"]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;", '"': "&quot;" }[c]));
const icon = (name) => `<svg class="icon" aria-hidden="true"><use href="#i-${name}"/></svg>`;
let toastTimer;
const toast = (message) => {
  const el = $("#toast"); el.textContent = message; el.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove("show"), 2200);
};
const userErrorMessage = (value) => {
  const message = String(value || "").replace(/\s+/g, " ").trim();
  if (!message) return "请求未完成，请稍后重试";
  if (/WARNING:|ERROR:|Traceback|WinError|PSConnection|\uFFFD/.test(message)) {
    return "媒体服务暂时不可用，请检查网络连接后重试";
  }
  return message.length > 160 ? `${message.slice(0, 157)}…` : message;
};
const loadingState = (label) => `<div class="loading" role="status"><span class="spinner"></span><span>${label}</span></div>`;
const errorState = (title, detail, action) => `<div class="empty-state error-state">${icon("refresh")}<p>${esc(title)}</p><span>${esc(userErrorMessage(detail))}</span><button class="secondary-button retry" type="button">${esc(action)}</button></div>`;

const isRecommendationView = (view) => typeof phoneRecommendationMode === "function" && Boolean(phoneRecommendationMode(view));
const isAppView = (view) => ["home", "search", "profile"].includes(view) || isRecommendationView(view);

function go(view, { focusSearch = true, historyMode = "replace" } = {}) {
  const recommendation = isRecommendationView(view);
  $$(".view").forEach((el) => el.classList.toggle("active", el.dataset.view === view));
  $$(".tab").forEach((tab) => { const active = tab.dataset.go === (recommendation ? "home" : view); tab.classList.toggle("active", active); active ? tab.setAttribute("aria-current", "page") : tab.removeAttribute("aria-current"); });
  $(".topbar .title").textContent = ({ home: "汽水音乐", search: "搜索", profile: "我的音乐" })[view];
  $("#searchShell").hidden = view !== "search";
  if (view === "search" && focusSearch) setTimeout(() => $("#searchInput")?.focus(), 50);
  if (view === "profile") renderProfile();
  if (historyMode === "push") history.pushState(recommendation ? { view, backToHome: true } : { view }, "", `#${view}`);
  else if (historyMode === "replace") history.replaceState({ view }, "", `#${view}`);
  $("#mainContent").scrollTo({ top: 0, behavior: "instant" });
  if (recommendation) loadPhoneRecommendations(view);
}

const songCard = (song, index) => `<button class="song-card" type="button" data-index="${index}" data-id="${esc(song.id)}" aria-label="播放 ${esc(song._title || song.title)}">
  <span class="cover-wrap"><img class="cover" loading="lazy" src="${esc(song.thumbnail)}" alt="" width="240" height="240">${song.duration ? `<span class="dur">${esc(song.duration)}</span>` : ""}</span>
  <span class="meta"><span class="t">${esc(song._title || song.title || "未知歌曲")}</span><span class="s">${esc(song.channel || "未知歌手")}</span></span>
</button>`;

async function loadHome() {
  const el = $("#homeView"); el.innerHTML = loadingState("正在准备推荐歌曲");
  try {
    const { results = [] } = await API.playlist(20);
    if (!results.length) { el.innerHTML = errorState("暂时没有推荐", "稍后再来看看", "重新加载"); }
    else {
      results.forEach((song) => { song._title = song.query || song.title; });
      el.innerHTML = `<header class="section-h"><h2>今天听点什么</h2><span>${results.length} 首精选</span></header><div class="grid">${results.map(songCard).join("")}</div>`;
      Player.seedQueue(results);
      $$(".song-card", el).forEach((card) => card.addEventListener("click", () => Player.playSong(results[Number(card.dataset.index)])));
      bindPlayingState(el);
    }
  } catch (error) { el.innerHTML = errorState("推荐加载失败", error.message, "重新加载"); }
  $(".retry", el)?.addEventListener("click", loadHome);
}

const listItem = (song, index, actions = false) => `<div class="list-item" data-index="${index}" data-id="${esc(song.id)}">
  <button class="song-main" type="button" aria-label="播放 ${esc(song._title || song.title)}"><img class="cover" loading="lazy" src="${esc(song.thumbnail)}" alt="" width="52" height="52"><span class="meta"><span class="t">${esc(song._title || song.title || "未知歌曲")}</span><span class="s">${esc(song.channel || "未知歌手")}</span></span><span class="dur">${esc(song.duration || "")}</span></button>
  ${actions ? `<button class="icon-button fav-btn" type="button" aria-label="收藏">${icon("heart")}</button><button class="icon-button add-next" type="button" aria-label="下一首播放">${icon("plus")}</button>` : ""}
</div>`;

const favoriteButtonSongs = new WeakMap();
const setFavoriteButton = (button, active) => {
  button.classList.toggle("active", active);
  button.setAttribute("aria-label", active ? "取消收藏" : "收藏");
  button.setAttribute("aria-pressed", String(active));
};

function refreshFavoriteViews() {
  $$(".fav-btn").forEach((button) => {
    const listedSong = favoriteButtonSongs.get(button);
    if (listedSong) setFavoriteButton(button, Player.isFav(listedSong));
  });
  if ($("#profileView").classList.contains("active")) renderProfile();
}

function toggleFavorite(song) {
  const active = Player.toggleFav(song);
  if (active === null) return;
  refreshFavoriteViews();
  toast(active ? "已加入收藏" : "已取消收藏");
}

function bindList(el, list, actions = false) {
  $$(".list-item", el).forEach((row) => {
    const song = list[Number(row.dataset.index)];
    $(".song-main", row).addEventListener("click", () => Player.playSong(song));
    if (!actions) return;
    const fav = $(".fav-btn", row);
    favoriteButtonSongs.set(fav, song);
    setFavoriteButton(fav, Player.isFav(song));
    fav.addEventListener("click", () => toggleFavorite(song));
    $(".add-next", row).addEventListener("click", () => Player.appendNext(song));
  });
  bindPlayingState(el);
}

function bindPlayingState(el) {
  const id = Player.current()?.id;
  $$('[data-id]', el).forEach((row) => row.classList.toggle("is-playing", row.dataset.id === id));
}

let searchTimer;
let searchController;
function onSearchInput(value) {
  clearTimeout(searchTimer); searchController?.abort();
  searchTimer = setTimeout(() => doSearch(value), 320);
}
async function doSearch(raw) {
  const query = raw.trim(); const el = $("#searchView");
  if (!query) { el.innerHTML = `<div class="empty-state">${icon("search")}<p>搜索想听的歌</p><span>输入歌曲或歌手名称开始搜索</span></div>`; return; }
  const controller = new AbortController();
  searchController = controller;
  el.innerHTML = loadingState(`正在搜索“${esc(query)}”`);
  try {
    const { results = [] } = await API.search(query, 50, { signal: controller.signal });
    if (controller !== searchController) return;
    if (!results.length) { el.innerHTML = `<div class="empty-state">${icon("search")}<p>没有找到相关歌曲</p><span>换个歌名或歌手试试</span></div>`; return; }
    results.forEach((song) => { song._title = song.title || query; });
    el.innerHTML = `<header class="section-h"><h2>搜索结果</h2><span>${results.length} 首</span></header><div class="list">${results.map((song, i) => listItem(song, i, true)).join("")}</div>`;
    bindList(el, results, true);
  } catch (error) {
    if (controller.signal.aborted || controller !== searchController) return;
    el.innerHTML = errorState("搜索失败", error.message, "重试");
    $(".retry", el)?.addEventListener("click", () => doSearch(query));
  }
}

function renderProfile() {
  const el = $("#profileView"); const favs = Player.favs(); const historyItems = Player.history();
  const section = (items, title, empty) => `<section class="library-section"><header class="section-h"><h2>${title}</h2><span>${items.length ? `${items.length} 首` : ""}</span></header>${items.length ? `<div class="list">${items.map((song, i) => listItem(song, i)).join("")}</div>` : `<div class="library-empty">${empty}</div>`}</section>`;
  el.innerHTML = `<div class="profile-head"><span class="avatar">${icon("music")}</span><div><strong>本地音乐库</strong><span>收藏 ${favs.length} · 最近播放 ${historyItems.length}</span></div></div>${section(favs, "我的收藏", "在搜索结果中收藏喜欢的歌曲")}${section(historyItems, "最近播放", "播放过的歌曲会出现在这里")}`;
  const sections = $$(".library-section", el);
  if (favs.length) bindList(sections[0], favs);
  if (historyItems.length) bindList(sections[1], historyItems);
}

function bindPlayerBar(searchByTitle) {
  const bar = $("#player"), play = $("#pPlay"), progress = $("#pProgress"), miniFav = $("#pFav");
  const nowPlaying = $("#nowPlaying"), npPlay = $("#npPlay"), npSeek = $("#npSeek"), npFav = $("#npFav");
  const backgroundSurfaces = [$(".topbar"), $("#mainContent"), $(".tabbar"), bar];
  const phone = typeof createPhonePlayerSurface === "function"
    ? createPhonePlayerSurface(nowPlaying, backgroundSurfaces, searchByTitle ? searchFailedSong : null, () => closeNowPlaying())
    : null;
  let pendingSongSearch;
  let heartVisible = false;
  let heartPending = false;
  let heartLeaving = false;
  const isNowPlayingOpen = () => phone ? phone.isOpen() : !nowPlaying.hidden;
  let queueSignature = "";
  let seekDragging = false;
  let restoreFocus = null;
  let closeTimer = null;
  let lyricsOpen = false;
  let lyricsSongId = "";
  let lyricsLines = [];
  let activeLyricIndex = -1;
  let lyricsController = null;
  let browsingLyrics = false;
  let lyricsFollowTimer;
  const lyricPointers = new Set();
  const lyricsCache = new Map();
  const lyricsPanel = $("#lyricsPanel"), lyricsContent = $("#lyricsContent"), lyricsToggle = $("#npLyricsToggle"), npCover = $("#npCover"), modeButton = $("#npMode");
  const lyricsSurface = phone ? $("#recordLyrics") : null;
  const lyricsTiming = lyricsSurface && $("#lyricsTiming");
  const lyricsSize = lyricsSurface && $("#lyricsSize");
  const lyricOffsetLimit = 20;
  let largerLyrics = false, lyricOffsetSteps = 0;
  const lyricOffsets = new Map();
  if (lyricsSurface) {
    try {
      const saved = JSON.parse(localStorage.getItem("luna_lyrics") || "{}");
      largerLyrics = saved?.large === true;
      for (const [id, steps] of Object.entries(saved?.offsets || {})) {
        if (Number.isInteger(steps) && Math.abs(steps) <= lyricOffsetLimit) lyricOffsets.set(id, steps);
      }
    } catch {}
  }
  const modeMeta = {
    sequence: { label: "顺序播放", icon: "sequence" },
    "repeat-all": { label: "列表循环", icon: "loop" },
    "repeat-one": { label: "单曲循环", icon: "repeat-one" },
    shuffle: { label: "随机播放", icon: "shuffle" },
  };
  const formatTime = (seconds) => {
    if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
    const total = Math.floor(seconds);
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  };
  const coverUrl = (value) => {
    try { const url = new URL(value); return ["http:", "https:"].includes(url.protocol) ? `url("${url.href.replace(/"/g, "%22")}")` : ""; }
    catch { return ""; }
  };
  const toggleCurrentFavorite = () => {
    const song = Player.current();
    if (!song) return;
    toggleFavorite(song);
  };
  const parseSyncedLyrics = (source) => {
    const timeTag = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;
    const lines = [];
    String(source || "").split(/\r?\n/).forEach((raw) => {
      const timestamps = [...raw.matchAll(timeTag)];
      const text = raw.replace(timeTag, "").trim();
      if (!text) return;
      timestamps.forEach(([, minutes, seconds, fraction = "0"]) => {
        const time = Number(minutes) * 60 + Number(seconds) + Number(`0.${fraction}`);
        lines.push({ time, text });
      });
    });
    return lines.sort((a, b) => a.time - b.time);
  };
  const lyricsTime = (time) => Math.max(0, time + lyricOffsetSteps / 2);
  const formatLyricTime = (seconds) => `${formatTime(seconds)}.${Math.floor(seconds * 10 + 1e-6) % 10}`;
  const lyricsLineLabel = (line) => `歌词：${line.text}，跳转到 ${formatLyricTime(lyricsTime(line.time))}`;
  const saveLyricsPreferences = () => {
    try { localStorage.setItem("luna_lyrics", JSON.stringify({ large: largerLyrics, offsets: Object.fromEntries(lyricOffsets) })); }
    catch {}
  };
  const syncLyricsTools = () => {
    if (!lyricsSurface) return;
    lyricsSurface.classList.toggle("lyrics-large", largerLyrics);
    lyricsSize.setAttribute("aria-pressed", String(largerLyrics));
    lyricsSize.textContent = largerLyrics ? "字号 较大" : "字号 标准";
    lyricsTiming.hidden = !lyricsLines.length;
    $("#lyricsEarlier").disabled = lyricOffsetSteps <= -lyricOffsetLimit;
    $("#lyricsLater").disabled = lyricOffsetSteps >= lyricOffsetLimit;
    $("#lyricsReset").disabled = lyricOffsetSteps === 0;
    const offsetLabel = $("#lyricsOffset");
    const value = `${lyricOffsetSteps > 0 ? "+" : ""}${(lyricOffsetSteps / 2).toFixed(1)}s`;
    if (offsetLabel.textContent !== value) offsetLabel.textContent = value;
  };
  const renderLyricsState = (title, detail, retry = false) => {
    syncLyricsTools();
    lyricsContent.innerHTML = `<div class="lyrics-state">${icon(retry ? "refresh" : "lyrics")}<strong>${esc(title)}</strong><span>${esc(detail)}</span>${retry ? '<button class="secondary-button lyrics-retry" type="button">重新加载</button>' : ""}</div>`;
    $(".lyrics-retry", lyricsContent)?.addEventListener("click", () => loadLyrics(Player.current(), { refresh: true }));
  };
  const renderLyrics = (result) => {
    lyricsLines = result.instrumental ? [] : parseSyncedLyrics(result.syncedLyrics);
    activeLyricIndex = -1;
    syncLyricsTools();
    if (result.instrumental) { renderLyricsState("纯音乐", "这首歌没有人声歌词"); return; }
    if (lyricsLines.length) {
      lyricsContent.innerHTML = lyricsLines.map((line, index) => `<button class="lyric-line" type="button" data-lyric-index="${index}" aria-label="${esc(lyricsLineLabel(line))}">${esc(line.text)}</button>`).join("");
      $$(".lyric-line", lyricsContent).forEach((button, index) => {
        button.addEventListener("click", () => {
          if (!Number.isFinite(Player.duration) || Player.duration <= 0 || (phone && Player.audio.readyState === 0)) return;
          Player.seek(lyricsTime(lyricsLines[index].time) / Player.duration);
        });
      });
      updateActiveLyric();
      return;
    }
    if (result.plainLyrics) { lyricsContent.innerHTML = `<p class="lyrics-plain">${esc(result.plainLyrics)}</p>`; return; }
    renderLyricsState("暂时没有歌词", "这首歌还没有可用的歌词");
  };
  const loadLyrics = async (song, { refresh = false } = {}) => {
    if (!song) return;
    lyricsController?.abort();
    const controller = new AbortController();
    lyricsController = controller;
    lyricsSongId = song.id;
    lyricsLines = [];
    activeLyricIndex = -1;
    if (lyricsSurface) {
      const id = [...recordingIdsForLyrics(song)].find(id => lyricOffsets.has(id));
      lyricOffsetSteps = lyricOffsets.get(id) || 0;
      $("#lyricsTitle").textContent = song._title || song.title || "未知歌曲";
      $("#lyricsArtist").textContent = song.channel || "未知歌手";
      $("#lyricsCover").style.backgroundImage = coverUrl(song.thumbnail);
    }
    renderLyricsState("正在加载歌词", "马上就好");
    try {
      const cacheKey = JSON.stringify([song.id, song.alternateIds, song.album, song.duration, song.version]);
      let result = !refresh && lyricsCache.get(cacheKey);
      if (!result) {
        result = await API.lyrics(song, { signal: controller.signal, ...(phone ? { timeout: 22000 } : {}) });
        if (result.error) throw new Error(result.error);
        if (controller.signal.aborted || lyricsSongId !== song.id) return;
        lyricsCache.set(cacheKey, result);
      }
      if (controller.signal.aborted || lyricsSongId !== song.id) return;
      renderLyrics(result);
    } catch (error) {
      if (controller.signal.aborted || lyricsSongId !== song.id) return;
      renderLyricsState("歌词加载失败", userErrorMessage(error.message), true);
    }
  };
  const centerCurrentLyric = () => {
    if (!lyricsOpen || browsingLyrics || !isNowPlayingOpen() || activeLyricIndex < 0) return;
    const line = lyricsContent.children[activeLyricIndex];
    if (!line) return;
    const row = line.getBoundingClientRect();
    const panelTop = lyricsPanel.getBoundingClientRect().top + lyricsPanel.clientTop;
    const top = lyricsPanel.scrollTop + row.top - panelTop + (row.height - lyricsPanel.clientHeight) / 2;
    lyricsPanel.scrollTo({ top, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  };
  const scheduleLyricFollow = () => {
    clearTimeout(lyricsFollowTimer);
    if (lyricPointers.size) return;
    lyricsFollowTimer = setTimeout(() => {
      browsingLyrics = false;
      centerCurrentLyric();
    }, 2000);
  };
  const browseLyrics = () => {
    if (!browsingLyrics) {
      browsingLyrics = true;
      // A new gesture takes over even if an automatic scroll is still in progress.
      lyricsPanel.scrollTo({ top: lyricsPanel.scrollTop, behavior: "instant" });
    }
    scheduleLyricFollow();
  };
  const stopBrowsingLyrics = () => {
    clearTimeout(lyricsFollowTimer);
    lyricPointers.clear();
    browsingLyrics = false;
  };
  const setLyricsOpen = (open) => {
    lyricsOpen = Boolean(open);
    phone?.setLyricsOpen(lyricsOpen);
    npCover.hidden = lyricsOpen;
    lyricsPanel.hidden = !lyricsOpen;
    if (lyricsSurface) lyricsSurface.hidden = !lyricsOpen;
    lyricsToggle.classList.toggle("active", lyricsOpen);
    lyricsToggle.setAttribute("aria-expanded", String(lyricsOpen));
    lyricsToggle.setAttribute("aria-label", lyricsOpen ? "显示封面" : "显示歌词");
    if (!lyricsOpen) stopBrowsingLyrics();
    if (lyricsOpen && Player.current() && lyricsSongId !== Player.current().id) loadLyrics(Player.current());
    else if (lyricsOpen) centerCurrentLyric();
  };
  const updateActiveLyric = () => {
    if (!lyricsOpen || !lyricsLines.length) return;
    let nextIndex = -1;
    const playTime = Player.currentTime + .08;
    for (let index = 0; index < lyricsLines.length && lyricsTime(lyricsLines[index].time) <= playTime; index += 1) nextIndex = index;
    if (nextIndex === activeLyricIndex) return;
    activeLyricIndex = nextIndex;
    $$(".lyric-line", lyricsContent).forEach((line, index) => {
      const active = index === activeLyricIndex;
      line.classList.toggle("active", active);
      active ? line.setAttribute("aria-current", "true") : line.removeAttribute("aria-current");
    });
    centerCurrentLyric();
  };
  const recordingIdsForLyrics = (song) => new Set([song.id, ...(song.alternateIds || [])]);
  const adjustLyrics = (steps) => {
    const song = Player.current();
    if (!song || song.id !== lyricsSongId || !lyricsLines.length) return;
    lyricOffsetSteps = Math.min(lyricOffsetLimit, Math.max(-lyricOffsetLimit, steps));
    for (const id of recordingIdsForLyrics(song)) {
      if (lyricOffsetSteps) lyricOffsets.set(id, lyricOffsetSteps);
      else lyricOffsets.delete(id);
    }
    saveLyricsPreferences();
    syncLyricsTools();
    $$(".lyric-line", lyricsContent).forEach((line, index) => line.setAttribute("aria-label", lyricsLineLabel(lyricsLines[index])));
    stopBrowsingLyrics();
    updateActiveLyric();
  };
  if (lyricsSurface) {
    $("#lyricsEarlier").addEventListener("click", () => adjustLyrics(lyricOffsetSteps - 1));
    $("#lyricsReset").addEventListener("click", () => adjustLyrics(0));
    $("#lyricsLater").addEventListener("click", () => adjustLyrics(lyricOffsetSteps + 1));
    lyricsSize.addEventListener("click", () => {
      largerLyrics = !largerLyrics;
      saveLyricsPreferences();
      syncLyricsTools();
      centerCurrentLyric();
    });
  }
  const syncModeButton = () => {
    const meta = modeMeta[Player.mode];
    modeButton.innerHTML = icon(phone && Player.mode === "sequence" ? "loop" : meta.icon);
    modeButton.dataset.mode = Player.mode;
    modeButton.classList.toggle("active", Player.mode !== "sequence");
    modeButton.setAttribute("aria-label", `播放模式：${meta.label}，点击切换`);
  };
  const renderQueue = () => {
    if (phone) { phone.renderQueue(); return; }
    const list = Player.queue;
    const signature = `${Player.index}:${Player.paused}:${list.map((song) => song.id).join("|")}`;
    if (signature === queueSignature) return;
    queueSignature = signature;
    $("#queueCount").textContent = `${list.length} 首`;
    const queueList = $("#queueList");
    queueList.innerHTML = list.map((song, index) => `<button class="queue-item${index === Player.index ? " active" : ""}" type="button" data-queue-index="${index}" aria-current="${index === Player.index ? "true" : "false"}"><span class="queue-number">${index === Player.index ? icon(Player.paused ? "play" : "music") : index + 1}</span><span class="queue-meta"><strong>${esc(song._title || song.title || "未知歌曲")}</strong><span>${esc(song.channel || "未知歌手")}</span></span><span class="dur">${esc(song.duration || "")}</span></button>`).join("");
    $(".queue-item", queueList).forEach((item) => item.addEventListener("click", () => Player.playIndex(Number(item.dataset.queueIndex))));
  };
  const detailUrl = (song) => song ? `#song/${encodeURIComponent(song.id)}` : "#now-playing";
  const openHeartPage = (updateHistory) => {
    heartVisible = true;
    phone.setHeartMode(true, heartPending);
    setLyricsOpen(false);
    if (updateHistory) history.pushState({ nowPlaying: true, heartMode: true, view: history.state?.view || "home" }, "", "#heart-mode");
    if (!isNowPlayingOpen()) phone.open();
  };
  const startHeartMode = () => {
    if (!phone || heartVisible || heartLeaving) return;
    heartPending = true;
    if (!Player.startHeart()) {
      heartPending = false;
      toast("暂时无法开启心动模式，请重试");
      return;
    }
    if (!heartVisible) openHeartPage(true);
  };
  const openNowPlaying = ({ updateHistory = true } = {}) => {
    if (!Player.current()) return;
    if (isNowPlayingOpen()) return;
    if (phone) {
      if (updateHistory) history.pushState({ nowPlaying: true, view: history.state?.view || "home" }, "", detailUrl(Player.current()));
      phone.open();
      centerCurrentLyric();
      return;
    }
    clearTimeout(closeTimer);
    restoreFocus = document.activeElement;
    backgroundSurfaces.forEach((surface) => { surface.inert = true; });
    nowPlaying.hidden = false;
    $("#app").classList.add("now-playing-open");
    if (updateHistory) history.pushState({ nowPlaying: true, view: history.state?.view || "home" }, "", detailUrl(Player.current()));
    requestAnimationFrame(() => { nowPlaying.classList.add("open"); $("#npClose").focus(); centerCurrentLyric(); });
  };
  const closeNowPlaying = ({ fromHistory = false } = {}) => {
    if (!isNowPlayingOpen()) return;
    if (!fromHistory && history.state?.nowPlaying) { history.back(); return; }
    if (heartVisible) {
      heartVisible = heartPending = false;
      heartLeaving = true;
      if (!Player.stopHeart()) {
        heartLeaving = false;
        openHeartPage(!history.state?.heartMode);
        toast("暂时无法退出心动模式，请重试");
        return;
      }
      phone.setHeartMode(false, false);
    }
    stopBrowsingLyrics();
    if (phone) { phone.close(); return; }
    nowPlaying.classList.remove("open");
    $("#app").classList.remove("now-playing-open");
    closeTimer = setTimeout(() => { nowPlaying.hidden = true; backgroundSurfaces.forEach((surface) => { surface.inert = false; }); restoreFocus?.focus?.(); }, matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 240);
  };
  function startSongSearch(title) {
    const historyMode = history.state?.view === "search" ? "replace" : "push";
    go("search", { focusSearch: false, historyMode });
    searchByTitle(title);
  }
  function searchFailedSong(title) {
    if (!title || pendingSongSearch) return;
    if (history.state?.nowPlaying) {
      pendingSongSearch = title;
      history.go(history.state.playerQueue ? -2 : -1);
    } else {
      closeNowPlaying({ fromHistory: true });
      startSongSearch(title);
    }
  }
  $("#miniOpen").addEventListener("click", openNowPlaying);
  play.addEventListener("click", Player.toggle); $("#pPrev").addEventListener("click", Player.prev); $("#pNext").addEventListener("click", Player.next);
  miniFav.addEventListener("click", toggleCurrentFavorite);
  npFav.addEventListener("click", toggleCurrentFavorite); npPlay.addEventListener("click", Player.toggle);
  $("#npPrev").addEventListener("click", Player.prev); $("#npNext").addEventListener("click", Player.next);
  modeButton.addEventListener("click", () => { const mode = Player.cycleMode(); toast(`已切换为${modeMeta[mode].label}`); });
  npCover.addEventListener("click", () => setLyricsOpen(true));
  lyricsToggle.addEventListener("click", () => setLyricsOpen(!lyricsOpen));
  lyricsPanel.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    lyricPointers.add(event.pointerId);
    browseLyrics();
  }, { passive: true });
  const releaseLyricPointer = (event) => {
    if (lyricPointers.delete(event.pointerId)) scheduleLyricFollow();
  };
  window.addEventListener("pointerup", releaseLyricPointer, true);
  window.addEventListener("pointercancel", releaseLyricPointer, true);
  window.addEventListener("blur", () => {
    if (!lyricPointers.size) return;
    lyricPointers.clear();
    if (browsingLyrics) scheduleLyricFollow();
  });
  lyricsPanel.addEventListener("wheel", browseLyrics, { passive: true });
  lyricsPanel.addEventListener("keydown", (event) => {
    if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End"].includes(event.key)) browseLyrics();
  });
  lyricsPanel.addEventListener("scroll", () => {
    // Keep waiting through touch momentum; automatic scrolling never starts a hold.
    if (browsingLyrics) scheduleLyricFollow();
  }, { passive: true });
  $("#npClose").addEventListener("click", closeNowPlaying);
  $("#queueToggle").addEventListener("click", () => {
    if (phone) { phone.toggleQueue(); return; }
    const panel = $("#queuePanel"); const expanded = panel.hidden;
    panel.hidden = !expanded; $("#queueToggle").setAttribute("aria-expanded", String(expanded));
    if (expanded) panel.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  progress.addEventListener("click", (event) => { const rect = progress.getBoundingClientRect(); Player.seek((event.clientX - rect.left) / rect.width); });
  progress.addEventListener("keydown", (event) => { if (!["ArrowLeft", "ArrowRight"].includes(event.key)) return; event.preventDefault(); Player.seek((Player.currentTime + (event.key === "ArrowRight" ? 5 : -5)) / Player.duration); });
  npSeek.addEventListener("pointerdown", () => { seekDragging = true; });
  npSeek.addEventListener("pointerup", () => { seekDragging = false; Player.seek(Number(npSeek.value) / 1000); });
  npSeek.addEventListener("pointercancel", () => { seekDragging = false; });
  npSeek.addEventListener("change", () => { seekDragging = false; Player.seek(Number(npSeek.value) / 1000); });
  npSeek.addEventListener("input", () => {
    if (seekDragging) $("#npCurrent").textContent = formatTime(Player.duration * Number(npSeek.value) / 1000);
    phone?.setProgress(npSeek.value);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !isNowPlayingOpen()) return;
    event.preventDefault();
    if (!phone?.handleQueueEscape()) closeNowPlaying();
  });
  window.addEventListener("popstate", (event) => {
    if (phone && event.state?.heartMode) {
      if (heartVisible || (Player.audio.state?.heartMode && !heartLeaving)) {
        openHeartPage(false);
        return;
      }
      history.replaceState({ view: "home" }, "", "#home");
      go("home", { historyMode: "pop" });
      return;
    }
    if (event.state?.nowPlaying) {
      openNowPlaying({ updateHistory: false });
      const song = Player.current();
      if (phone && isNowPlayingOpen()) {
        if (location.hash !== detailUrl(song)) history.replaceState(event.state, "", detailUrl(song));
        phone.setQueueOpen(Boolean(event.state.playerQueue));
      }
    } else {
      if (pendingSongSearch && event.state?.searchDetail) {
        history.back();
        return;
      }
      closeNowPlaying({ fromHistory: true });
      if (pendingSongSearch) {
        const title = pendingSongSearch;
        pendingSongSearch = null;
        startSongSearch(title);
      } else if (phone && isAppView(event.state?.view)
          && $(".view.active")?.dataset.view !== event.state.view) {
        go(event.state.view, { focusSearch: false, historyMode: "pop" });
      }
    }
  });
  if (phone) window.addEventListener("openheartmode", startHeartMode);
  let hadPhoneTrack;
  Player.on(() => {
    if (phone && Player.audio.state?.heartMode && !heartLeaving) {
      heartPending = false;
      if (!heartVisible) openHeartPage(!history.state?.heartMode);
      else phone.setHeartMode(true, false);
    } else if (heartLeaving && Player.audio.state?.heartMode === false) {
      heartLeaving = false;
    }
    const song = Player.current();
    if (phone && hadPhoneTrack !== Boolean(song)) {
      hadPhoneTrack = Boolean(song);
      phone.setTrackAvailable(hadPhoneTrack);
      if (!song) {
        lyricsController?.abort();
        lyricsSongId = "";
        lyricsLines = [];
        activeLyricIndex = -1;
        lyricsContent.replaceChildren();
        setLyricsOpen(false);
        seekDragging = false;
        npSeek.value = 0;
        phone.setProgress(0);
        npCover.style.backgroundImage = "";
        npCover.classList.remove("has-cover");
        $("#npTitle").textContent = "暂未播放";
        $("#npArtist").textContent = "";
        $("#npCurrent").textContent = $("#npDuration").textContent = formatTime(0);
        npPlay.innerHTML = icon("play");
        npPlay.setAttribute("aria-label", "播放");
        npPlay.classList.remove("waiting");
        setFavoriteButton(npFav, false);
        if (!heartVisible && isNowPlayingOpen() && history.state?.nowPlaying) history.replaceState(history.state, "", detailUrl(null));
      }
    }
    if (!song) {
      bar.classList.remove("show");
      if (phone) {
        phone.renderQueue();
        phone.syncPlayback();
      }
      return;
    }
    bar.classList.add("show"); const cover = $("#pCover"); cover.style.backgroundImage = coverUrl(song.thumbnail); cover.classList.toggle("has-src", Boolean(song.thumbnail));
    $("#pTitle").textContent = song._title || song.title || "未知歌曲"; $("#pSub").textContent = Player.error || playbackPhaseLabel() || song.channel || "";
    $("#miniOpen").setAttribute("aria-label", `打开 ${song._title || song.title || "当前歌曲"} 的播放详情`);
    play.innerHTML = icon(Player.waiting ? "refresh" : Player.paused ? "play" : "pause"); play.classList.toggle("waiting", Player.waiting); play.setAttribute("aria-label", Player.paused ? "播放" : "暂停");
    const value = Player.duration ? Math.round(Player.currentTime / Player.duration * 100) : 0; $("#pFill").style.width = `${value}%`; progress.setAttribute("aria-valuenow", value);
    const favorite = Player.isFav(song); setFavoriteButton(miniFav, favorite); setFavoriteButton(npFav, favorite);
    npCover.style.backgroundImage = coverUrl(song.thumbnail);
    if (phone) npCover.classList.toggle("has-cover", Boolean(npCover.style.backgroundImage));
    $("#npTitle").textContent = song._title || song.title || "未知歌曲"; $("#npArtist").textContent = song.channel || "未知歌手";
    npPlay.innerHTML = icon(Player.waiting ? "refresh" : Player.paused ? "play" : "pause"); npPlay.classList.toggle("waiting", Player.waiting); npPlay.setAttribute("aria-label", Player.paused ? "播放" : "暂停");
    if (!seekDragging) npSeek.value = Player.duration ? Math.round(Player.currentTime / Player.duration * 1000) : 0;
    phone?.setProgress(npSeek.value);
    $("#npCurrent").textContent = formatTime(Player.currentTime); $("#npDuration").textContent = formatTime(Player.duration);
    syncModeButton();
    if (lyricsOpen && lyricsSongId !== song.id) loadLyrics(song);
    updateActiveLyric();
    if (!heartVisible && isNowPlayingOpen() && history.state?.nowPlaying && location.hash !== detailUrl(song)) history.replaceState({ ...history.state, nowPlaying: true }, "", detailUrl(song));
    renderQueue();
    phone?.syncPlayback();
  });
  Player.audio.dispatchEvent(new Event("durationchange"));
  return { openNowPlaying, phone };
}

document.addEventListener("DOMContentLoaded", () => {
  Player.audio.addEventListener("favoriteschanged", refreshFavoriteViews);
  Player.audio.addEventListener("favoriteadded", () => toast("已加入收藏"));
  Player.audio.addEventListener("favoriteremoved", () => toast("已取消收藏"));
  Player.audio.addEventListener("favoriteunavailable", () => toast("暂时无法修改收藏，请重试"));
  Player.audio.addEventListener("queuefull", () => toast("播放队列已满（250 首），移除一首后再添加"));
  Player.audio.addEventListener("nextadded", () => toast("已加入下一首"));
  Player.audio.addEventListener("nextcurrent", () => toast("这首歌已是当前曲目"));
  Player.audio.addEventListener("nextunavailable", () => toast("暂时无法加入播放队列，请重试"));
  const searchByTitle = typeof initPhoneSearch === "function" ? initPhoneSearch() : null;
  if (!searchByTitle) $("#searchInput").addEventListener("input", (event) => onSearchInput(event.target.value));
  $$(".tab").forEach((tab) => tab.addEventListener("click", () => {
    if (tab.dataset.go === "home" && history.state?.backToHome) history.back();
    else go(tab.dataset.go);
  }));
  const requested = location.hash.slice(1);
  const detailMatch = requested.match(/^song\/(.+)$/);
  let highlightedId;
  Player.on(() => {
    const id = Player.current()?.id;
    if (id !== highlightedId) {
      highlightedId = id;
      bindPlayingState($("#mainContent"));
    }
  });
  const playerUi = bindPlayerBar(searchByTitle);
  const startView = isAppView(requested) ? requested : history.state?.view;
  go(isAppView(startView) ? startView : "home", {
    historyMode: history.state?.backToHome && requested === startView ? "pop" : "replace",
  });
  if (detailMatch) {
    let requestedId = "";
    try { requestedId = decodeURIComponent(detailMatch[1]); } catch {}
    const detailIndex = Player.queue.findIndex((song) => song.id === requestedId);
    if (detailIndex >= 0) {
      if (detailIndex !== Player.index) Player.playIndex(detailIndex, false);
      if (playerUi.phone) playerUi.openNowPlaying();
      else {
        history.replaceState({ nowPlaying: true, view: "home" }, "", `#song/${encodeURIComponent(requestedId)}`);
        playerUi.openNowPlaying({ updateHistory: false });
      }
    }
  }
  loadHome();
  API.health().then(() => $(".status-dot").classList.add("online")).catch(() => {});
  document.addEventListener("keydown", (event) => { if (event.code === "Space" && !/INPUT|BUTTON|TEXTAREA/.test(event.target.tagName)) { event.preventDefault(); Player.toggle(); } });
});
