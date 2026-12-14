function phoneRecommendationMode(view) {
  if (view === "qq-daily-mix") return "daily-mix";
  if (view === "qq-radio") return "radio";
  return null;
}

const loadPhoneRecommendations = (() => {
  const pages = new Map();
  const hasCandidate = (song) => typeof song?.id === "string" && song.id.length > 0;
  const titles = { "daily-mix": "每日推荐", radio: "猜你喜欢" };

  function build(view, mode) {
    const heading = titles[mode];
    const section = $(`[data-view="${view}"]`);
    section.innerHTML = `<header class="qq-page-heading">
      <button class="icon-button qq-back" type="button" aria-label="返回首页">${icon("chevron")}</button>
      <div><h2 class="page-title">${heading}</h2><p>来自你的 QQ 音乐账号</p></div>
      <button class="icon-button qq-refresh" type="button" aria-label="刷新${heading}">${icon("refresh")}</button>
    </header>
    <div class="qq-toolbar" hidden>
      <button class="play-all qq-play-all" type="button" disabled>${icon("play")}播放全部</button>
      <span class="qq-count"></span>
    </div>
    <p class="qq-status" role="status" hidden></p>
    <div class="qq-results"></div>`;
    const page = { mode, section, songs: [] };
    pages.set(view, page);
    $(".qq-back", section).addEventListener("click", () => {
      if (history.state?.backToHome) history.back();
      else go("home");
    });
    $(".qq-refresh", section).addEventListener("click", () => load(view, true));
    $(".qq-play-all", section).addEventListener("click", () => {
      const songs = page.songs.filter(hasCandidate);
      if (songs.length) Player.playQueue(songs);
    });
    $(".qq-results", section).addEventListener("click", (event) => {
      const button = event.target.closest("[data-qq-index]");
      const song = button && page.songs[Number(button.dataset.qqIndex)];
      if (hasCandidate(song)) Player.playSong(song);
      if (event.target.closest(".retry")) load(view, true);
    });
    return page;
  }

  function status(page, message) {
    const node = $(".qq-status", page.section);
    node.textContent = message;
    node.hidden = !message;
  }

  function renderSongs(page) {
    const { section, songs } = page;
    const candidateCount = songs.filter(hasCandidate).length;
    $(".qq-toolbar", section).hidden = !songs.length;
    $(".qq-count", section).textContent = candidateCount === songs.length
      ? `${songs.length} 首` : `${songs.length} 首 · ${candidateCount} 首可尝试播放`;
    $(".qq-play-all", section).disabled = !candidateCount;
    $(".qq-results", section).innerHTML = songs.length
      ? `<ol class="list home-tracks">${songs.map((song, index) => {
        const title = song.title || "未知歌曲";
        const subtitle = song.channel || "未知歌手";
        const active = hasCandidate(song);
        const artwork = song.thumbnail
          ? `<img class="cover" loading="lazy" src="${esc(song.thumbnail)}" alt="" width="40" height="40">`
          : icon("music");
        const row = `<span class="track-rank" aria-hidden="true">${index + 1}</span>
          <span class="track-art">${artwork}</span>
          <span class="meta"><span class="t">${esc(title)}</span><span class="s">${esc(subtitle)}</span></span>
          <span class="dur">${active ? esc(song.duration) : "暂无音源"}</span>`;
        return active
          ? `<li class="list-item" data-id="${esc(song.id)}"><button class="song-main" type="button" data-qq-index="${index}" aria-label="播放 ${esc(title)}">${row}</button></li>`
          : `<li class="list-item"><div class="song-main qq-unavailable-song">${row}</div></li>`;
      }).join("")}</ol>`
      : "";
    bindPlayingState(section);
  }

  function renderFailure(page, reason) {
    const setup = reason === "not_configured" || reason === "unauthorized";
    const outlet = $(".qq-results", page.section);
    if (!setup && page.songs.length) {
      status(page, "刷新失败，仍显示上次结果");
      return;
    }
    page.songs = [];
    page.loadedAt = null;
    renderSongs(page);
    if (setup) {
      const heading = reason === "not_configured" ? "连接 QQ 音乐" : "QQ 音乐授权失败";
      const detail = reason === "not_configured"
        ? "在网络设置里填写 QQ 音乐 API Key，查看你的专属推荐。"
        : "请在网络设置里检查或更换 QQ 音乐 API Key。";
      outlet.innerHTML = `<div class="empty-state qq-setup" role="status">${icon("music")}
        <p>${heading}</p><span>${detail}</span>
        <a class="network-link" href="/network-settings">网络设置</a>
        <a class="qq-key-link" href="https://y.qq.com/n/ryqq_v2/qqmusic_skills">获取 API Key</a>
      </div>`;
    } else {
      outlet.innerHTML = errorState("推荐加载失败", "请检查网络后重试。", "重试");
    }
  }

  async function load(view, refresh = false) {
    const mode = phoneRecommendationMode(view);
    if (!mode) return;
    const page = pages.get(view) || build(view, mode);
    const today = new Date().toDateString();
    if (page.controller || (!refresh && page.loadedAt === today)) return;

    const { section } = page;
    const outlet = $(".qq-results", section);
    const refreshButton = $(".qq-refresh", section);
    const controller = new AbortController();
    page.controller = controller;
    refreshButton.disabled = true;
    refreshButton.classList.add("is-busy");
    status(page, page.songs.length ? "正在刷新推荐" : "");
    if (!page.songs.length) outlet.innerHTML = loadingState("正在加载 QQ 音乐推荐");
    try {
      const { status: result, results, matchingIncomplete } = await API.qqRecommendations(mode, { signal: controller.signal });
      if (controller.signal.aborted) return;
      if (result !== "ok" || !Array.isArray(results)) {
        renderFailure(page, result);
        return;
      }
      page.songs = results.filter((song) => song && typeof song.title === "string");
      page.loadedAt = today;
      renderSongs(page);
      if (!page.songs.length) {
        outlet.innerHTML = `<div class="empty-state">${icon("music")}<p>暂时没有推荐歌曲</p><span>稍后可以刷新重试</span></div>`;
      }
      status(page, matchingIncomplete ? "部分歌曲暂时无法匹配音源，可以刷新重试。" : "");
    } catch {
      if (!controller.signal.aborted) renderFailure(page, "unavailable");
    } finally {
      if (page.controller === controller) {
        page.controller = null;
        refreshButton.disabled = false;
        refreshButton.classList.remove("is-busy");
      }
    }
  }

  window.addEventListener("qqrecommendationschanged", () => {
    for (const page of pages.values()) {
      page.controller?.abort();
      page.controller = null;
      page.loadedAt = null;
      page.songs = [];
      renderSongs(page);
    }
    const view = $(".view.active")?.dataset.view;
    if (phoneRecommendationMode(view)) load(view, true);
  });

  return load;
})();
