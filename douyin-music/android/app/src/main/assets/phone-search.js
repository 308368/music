function phoneMusicAttribution(song) {
  if (song?.source === "gd") {
    const track = /^https:\/\/(?:music\.163\.com\/song\?id=[1-9][0-9]{0,19}|www\.bilibili\.com\/video\/BV[A-Za-z0-9]{10}\/?)$/;
    const sourcePage = track.test(song.sourcePageUrl)
      ? `<a href="${esc(song.sourcePageUrl)}">作品页</a>` : "";
    return `<span class="gd-attribution"><a href="https://music.gdstudio.xyz/">GD 音乐台</a>${sourcePage}</span>`;
  }
  if (song?.source !== "jamendo") return "";
  const track = /^https:\/\/www\.jamendo\.com\/track\/[1-9][0-9]{0,14}\/?$/;
  const license = /^https:\/\/creativecommons\.org\/(?:licenses\/(by|by-sa|by-nd|by-nc|by-nc-sa|by-nc-nd)\/(?:[1-4]\.0|2\.5)(?:\/[a-z]{2,3})?|publicdomain\/zero\/1\.0)\/?$/;
  const licenseMatch = license.exec(song.licenseUrl);
  const source = track.test(song.sourcePageUrl)
    ? `<a href="${esc(song.sourcePageUrl)}">Jamendo 作品页</a>` : "Jamendo";
  const rights = licenseMatch
    ? `<a href="${esc(song.licenseUrl)}">${licenseMatch[1] ? `CC ${licenseMatch[1].toUpperCase()}` : "CC0"}</a>` : "";
  return `<span class="jamendo-attribution">${source}${rights}</span>`;
}

function initPhoneSearch() {
  const view = $("#searchView"), input = $("#searchInput"), main = $("#mainContent");
  const labels = { song: "歌曲", lyric: "歌词", artist: "歌手", playlist: "歌单" };
  const prompts = { song: "输入歌曲名称", lyric: "输入记得的一句歌词", artist: "输入歌手名称", playlist: "输入歌单名称" };
  const sources = { neko: "Neko", netease: "网易云音乐", qq: "QQ 音乐", qishui: "汽水音乐" };
  const gdMessages = {
    rate_limited: "GD 音乐台请求过多，请稍后重试。",
    unsupported: "当前选定的 GD 曲库暂不可用，请检查网络设置。",
    restricted: "GD 音乐台拒绝了此请求。",
    forbidden: "GD 音乐台拒绝了此请求。",
    not_found: "GD 音乐台未找到对应资料。",
    unavailable: "GD 音乐台暂时不可用，请稍后重试。",
    unreachable: "暂时无法连接 GD 音乐台，请稍后重试。",
    upstream_unavailable: "GD 音乐台的上游曲库暂时不可用，请稍后重试。"
  };
  let kind = "song", timer, searchJob, scheduledKey, composing = false;
  let visibleSongs;
  let detailJob, detailKey, returnScroll = 0, returnFocus;
  const chevron = '<svg class="search-chevron" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>';
  view.innerHTML = '<div class="search-types" role="group" aria-label="搜索分类"></div><div id="phoneResults"></div><div id="searchDetail" hidden></div>';
  const types = $(".search-types", view), results = $("#phoneResults", view), detail = $("#searchDetail", view);
  types.innerHTML = Object.entries(labels).map(([key, label]) => `<button type="button" data-kind="${key}">${label}</button>`).join("");
  const empty = (message) => `<div class="empty-state" role="status">${icon("search")}<p>${esc(message)}</p></div>`;

  function setKind(next) {
    kind = next;
    input.placeholder = prompts[kind];
    input.setAttribute("aria-label", prompts[kind]);
    $$("button", types).forEach(button => button.setAttribute("aria-pressed", String(button.dataset.kind === kind)));
  }

  function renderTracks(target, tracks) {
    const playable = [];
    target.innerHTML = tracks.map((song, index) => {
      let row;
      const alternateAvailable = song.alternateIds?.length > 0 || (song.source === "gd" && Boolean(song.channel?.trim()));
      if (song.playable === false && !alternateAvailable) {
        const needsLicense = ["license_unverified", "authorization_required", "restricted"].includes(song.availabilityReason);
        const reason = song.source === "gd" ? "上游暂不提供播放"
          : needsLicense ? "缺少可确认的播放许可" : "暂无可播放的音频";
        const cover = song.thumbnail ? `<img class="cover" loading="lazy" src="${esc(song.thumbnail)}" alt="" width="40" height="40">` : "";
        const lyrics = song.source === "gd"
          ? `<button class="search-lyrics-action" type="button" data-lyric-index="${index}" data-choice="${esc(song.id)}" aria-label="${esc(song.title)}的歌词">歌词</button>` : "";
        row = `<div class="search-unmatched search-restricted">${cover}<span><strong>${esc(song.title)}</strong><small>${esc(song.channel)}</small><small>${reason}</small></span>${lyrics}</div>`;
      } else {
        row = listItem(song, playable.length, true);
        playable.push(song);
        if (song.playable === false && song.source === "gd") {
          row = `<div class="search-track-with-lyrics">${row}<button class="search-lyrics-action" type="button" data-lyric-index="${index}" data-choice="${esc(song.id)}" aria-label="${esc(song.title)}的歌词">歌词</button></div>`;
        }
      }
      return song.source === "jamendo" ? `<div class="jamendo-result">${row}${phoneMusicAttribution(song)}</div>` : row;
    }).join("");
    $$(".list-item", target).forEach(row => {
      const song = playable[Number(row.dataset.index)];
      if (!song.snippet) return;
      const snippet = document.createElement("span");
      snippet.className = "lyric-hit";
      snippet.textContent = song.snippet;
      $(".meta", row).append(snippet);
    });
    bindList(target, playable, true);
    $$("[data-lyric-index]", target).forEach(button => {
      button.addEventListener("click", () => {
        const { id, title, channel, source, sourcePageUrl } = tracks[Number(button.dataset.lyricIndex)];
        returnScroll = main.scrollTop;
        returnFocus = button.dataset.choice;
        const entry = { kind: "trackLyrics", query: input.value, name: title, id, channel, source, sourcePageUrl };
        history.pushState({ view: "search", searchDetail: entry }, "", "#search/detail");
        openDetail(entry);
      });
    });
  }

  function sourceNotice(status, partial) {
    if (!partial) return "";
    const jamendo = status?.jamendo;
    const messages = {
      invalid_client_id: "Jamendo Client ID 无效，请检查网络设置。",
      suspended: "此 Jamendo 应用已暂停，请核对 Client ID。",
      rate_limited: "Jamendo 请求过多，请稍后重试。",
      forbidden: "Jamendo 拒绝了此请求，请核对 Client ID。",
      unavailable: "Jamendo 暂时不可用，请稍后重试。",
      unreachable: "暂时无法连接 Jamendo，请稍后重试。",
      upstream_unavailable: "Jamendo 暂时不可用，请稍后重试。"
    };
    const showJamendo = Object.prototype.hasOwnProperty.call(messages, jamendo);
    const showNeko = status?.neko && status.neko !== "ready";
    const gd = status?.gd;
    const showGd = Object.prototype.hasOwnProperty.call(gdMessages, gd);
    const settings = ["invalid_client_id", "suspended", "forbidden"].includes(jamendo);
    return `<div class="search-source-notice" role="status">
      ${showNeko ? "<p>Neko 暂时不可用。</p>" : ""}
      ${showJamendo ? `<p>${messages[jamendo]}</p>${settings ? '<a href="/network-settings">打开网络设置</a>' : ""}` : ""}
      ${showGd ? `<p>${gdMessages[gd]}</p>` : ""}
      ${!showNeko && !showJamendo && !showGd ? "<p>部分曲库暂时无法查询。</p>" : ""}
    </div>`;
  }

  function renderChoices(target, rows, playlist) {
    const activeId = document.activeElement?.dataset.choice;
    target.innerHTML = rows.map((row, index) => {
      const subtitle = playlist ? [sources[row.source], row.owner, Number.isInteger(row.count) ? row.count + " 首" : ""].filter(Boolean).join(" · ") : "";
      const key = playlist ? row.source + "/" + row.id : row.name;
      return `<button class="search-choice" type="button" data-index="${index}" data-choice="${esc(key)}">
        <span class="search-choice-symbol">${icon(playlist ? "queue" : "user")}</span>
        <span class="search-choice-meta"><strong>${esc(row.name)}</strong>${subtitle ? `<small>${esc(subtitle)}</small>` : ""}</span>${chevron}</button>`;
    }).join("");
    $$("button", target).forEach((button, index) => {
      button.addEventListener("click", () => {
        const row = rows[index];
        returnScroll = main.scrollTop;
        returnFocus = button.dataset.choice;
        const entry = { kind, query: input.value, name: row.name, id: row.id, source: row.source };
        history.pushState({ view: "search", searchDetail: entry }, "", "#search/detail");
        openDetail(entry);
      });
      if (activeId && button.dataset.choice === activeId) button.focus({ preventScroll: true });
    });
  }

  function renderError(target, message, detail, retry) {
    target.innerHTML = errorState(message, detail, "重试");
    $(".retry", target).addEventListener("click", retry);
  }

  async function playlists(query, job) {
    const found = new Map(), failed = new Set(), pending = new Set(Object.keys(sources));
    results.innerHTML = '<div class="list"></div><div class="search-progress" role="status"></div>';
    const list = $(".list", results), progress = $(".search-progress", results);
    function paint() {
      if (job.signal.aborted) return;
      const sorted = Array.from(found.values()).sort((a,b) => b.score - a.score || a.name.localeCompare(b.name, "zh-CN"));
      renderChoices(list, sorted, true);
      const notes = [];
      if (pending.size) notes.push("正在查询" + Array.from(pending, k => sources[k]).join("、"));
      if (failed.size) notes.push(Array.from(failed, k => sources[k]).join("、") + "暂时无法查询");
      if (!pending.size && !sorted.length && failed.size < Object.keys(sources).length) notes.push("没有找到匹配的歌单");
      progress.textContent = notes.join("。");
      if (!pending.size && failed.size) {
        const retry = document.createElement("button");
        retry.className = "secondary-button";
        retry.textContent = "重试失败来源";
        retry.onclick = () => {
          const keys = Array.from(failed);
          failed.clear();
          keys.forEach(k => pending.add(k));
          paint();
          keys.forEach(load);
        };
        progress.append(retry);
      }
    }
    async function load(source) {
      try {
        const data = await API.searchTyped({ q: query, type: "playlist", source, limit: 18 }, { signal: job.signal, timeout: 35000 });
        for (const item of data.results) {
          if (!item.id || !item.name) continue;
          found.set(source + "/" + item.id, { ...item, source, score: Number(item.score) || 0 });
        }
        if (data.partial) failed.add(source);
      } catch { failed.add(source); }
      pending.delete(source);
      paint();
    }
    paint();
    await Promise.all(Array.from(pending, load));
  }

  function renderSongRows(list, tracks) {
    const active = document.activeElement;
    const row = active?.closest("[data-id], [data-choice]")?.dataset;
    const id = row?.id ?? row?.choice;
    const action = ["song-main", "fav-btn", "add-next", "search-lyrics-action"].find(name => active?.classList.contains(name));
    renderTracks(list, tracks);
    if (!id || !action) return;
    const currentId = tracks.find(song => song.id === id || song.alternateIds?.includes(id))?.id || id;
    const control = $$("." + action, list).find(button => {
      const row = button.closest("[data-id], [data-choice]")?.dataset;
      return currentId === (row?.id ?? row?.choice);
    });
    control?.focus({ preventScroll: true });
  }

  function mergeRetriedSongs(previous, incoming) {
    const songs = previous.slice();
    for (const song of incoming) {
      const ids = new Set([song.id, ...(song.alternateIds || [])].filter(Boolean));
      const exact = songs.findIndex(row => row.id && row.id === song.id);
      const index = exact >= 0 ? exact : songs.findIndex(row =>
        ids.has(row.id) || row.alternateIds?.some(id => ids.has(id)));
      if (index < 0) {
        songs.push(song);
        continue;
      }
      const previousSong = songs[index];
      const alternateIds = [...new Set([...ids, previousSong.id, ...(previousSong.alternateIds || [])])]
        .filter(id => id && id !== song.id);
      songs[index] = alternateIds.length ? { ...song, alternateIds } : song;
    }
    return songs;
  }

  function songSearchStatus(progress, message, retry = false) {
    progress.textContent = message;
    if (retry) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "secondary-button";
      button.textContent = "重试";
      button.onclick = retrySearch;
      progress.append(button);
    }
  }

  function finishEmptySongSearch(data) {
    const notice = sourceNotice(data.sourceStatus, data.partial);
    if (data.hadCandidates || data.verificationPartial) {
      const detail = data.verificationPartial
        ? "部分音源尚未检查完，可以重试或缩小搜索范围。" : "已检查的音源暂时都无法播放。";
      renderError(results, "暂未找到可播放的歌曲", detail, retrySearch);
    } else if (data.partial) {
      if (Object.values(data.sourceStatus || {}).includes("ready")) {
        renderError(results, "已查询的曲库暂无匹配", "部分曲库暂未返回结果，请稍后重试。", retrySearch);
      } else {
        renderError(results, "暂时无法搜索歌曲", "请稍后再试，或检查网络设置。", retrySearch);
      }
    } else {
      results.innerHTML = empty("没有找到匹配的歌曲");
    }
    results.insertAdjacentHTML("beforeend", notice);
  }

  function waitForSongUpdate(signal) {
    return new Promise(resolve => {
      const timer = setTimeout(finish, 350);
      signal.addEventListener("abort", finish, { once: true });
      function finish() {
        clearTimeout(timer);
        signal.removeEventListener("abort", finish);
        resolve();
      }
    });
  }

  async function searchSongs(query, signal, retained) {
    const params = { q: query, type: "song", limit: 50, progress: 1, searchId: crypto.randomUUID() };
    const deadline = Date.now() + 65000;
    let complete = false, revision = -1, displayed = retained;
    const retainedCount = retained?.tracks.length || 0;
    const cancel = () => { API.searchTyped({ ...params, cancel: 1 }, { timeout: 4000 }).catch(() => {}); };
    signal.addEventListener("abort", cancel, { once: true });
    try {
      let request = { ...params, start: 1 };
      while (!signal.aborted) {
        if (Date.now() >= deadline) throw new Error("检查音源超时，请稍后重试。");
        const data = await API.searchTyped(request, { signal, timeout: 4000 });
        if (signal.aborted) return;
        if (typeof data.error === "string") throw new Error(data.error);
        if (data.expired) throw new Error("这次搜索已过期，请重试。");
        if (data.searchId !== params.searchId || !Number.isInteger(data.revision) || !Array.isArray(data.results)) {
          throw new Error("未能读取搜索结果，请重试。");
        }
        if (data.revision > revision) {
          revision = data.revision;
          complete = data.complete === true;
          if (data.results.length) {
            if (!displayed) {
              results.innerHTML = '<div class="list"></div><div class="search-progress" role="status"></div><div class="song-source-notices"></div>';
              displayed = visibleSongs = {
                query, tracks: [], list: $(".list", results),
                progress: $(".search-progress", results), notices: $(".song-source-notices", results),
              };
            }
            const tracks = retained ? mergeRetriedSongs(displayed.tracks, data.results) : data.results;
            const signature = JSON.stringify(tracks);
            if (displayed.signature !== signature) {
              renderSongRows(displayed.list, tracks);
              displayed.tracks = tracks;
              displayed.signature = signature;
            }
          }
          if (displayed) {
            const { notices, progress, tracks } = displayed;
            const needsRetry = complete && (data.verificationPartial || data.partial);
            if (complete) notices.innerHTML = sourceNotice(data.sourceStatus, data.partial);
            let message = "已找到可播放的歌曲，正在继续检查其他音源。";
            if (complete) {
              if (data.verificationPartial) message = "部分音源尚未检查完，仅显示已确认可播放的歌曲。";
              else if (retained && !needsRetry && tracks.length === retainedCount) message = "本次未找到更多可播放的歌曲。";
              else message = "";
            } else if (retained) message = "正在重试，已确认的歌曲仍可播放。";
            songSearchStatus(progress, message, needsRetry);
          } else if (complete) {
            finishEmptySongSearch(data);
          }
        }
        if (complete) return;
        await waitForSongUpdate(signal);
        request = params;
      }
    } catch (error) {
      if (signal.aborted) return;
      if (displayed) songSearchStatus(displayed.progress, "其余音源暂时无法检查，已确认的歌曲仍可播放。", true);
      else renderError(results, "搜索失败", error.message, retrySearch);
    } finally {
      signal.removeEventListener("abort", cancel);
      if (!complete && !signal.aborted) cancel();
    }
  }

  async function runSearch(query, job, retained) {
    if (kind === "playlist") return playlists(query, job);
    if (kind === "song") return searchSongs(query, job.signal, retained);
    try {
      const data = await API.searchTyped({ q: query, type: kind, limit: 50 }, { signal: job.signal });
      if (job.signal.aborted) return;
      if (!data.results.length) {
        results.innerHTML = empty("没有找到匹配的" + labels[kind]);
        return;
      }
      results.innerHTML = '<div class="list"></div>';
      if (kind === "artist") renderChoices($(".list", results), data.results, false);
      else renderTracks($(".list", results), data.results);
    } catch (error) {
      if (!job.signal.aborted) renderError(results, "搜索失败", error.message, retrySearch);
    }
  }
  function retrySearch() {
    schedule(0, true);
  }

  function schedule(delay = 0, retry = false) {
    const query = input.value.trim();
    const key = kind + "\n" + query;
    if (!retry && key === scheduledKey && (delay || timer == null)) return;
    scheduledKey = key;
    clearTimeout(timer);
    timer = null;
    searchJob?.abort();
    const retained = retry && kind === "song" && visibleSongs?.query === query ? visibleSongs : null;
    if (retained) {
      retained.notices.innerHTML = "";
      songSearchStatus(retained.progress, "正在重试，已确认的歌曲仍可播放。");
    } else {
      visibleSongs = null;
      results.innerHTML = query ? loadingState(kind === "song" ? "正在搜索并检查音源" : "正在搜索" + labels[kind]) : empty(prompts[kind]);
    }
    if (!query) return;
    const job = new AbortController();
    searchJob = job;
    if (!delay) {
      runSearch(query, job, retained);
      return;
    }
    timer = setTimeout(() => {
      timer = null;
      runSearch(query, job);
    }, delay);
  }

  function closeDetail(restore = true) {
    if (detail.hidden) return;
    detailJob?.abort();
    detailKey = null;
    detail.hidden = true;
    main.classList.remove("search-detail-open");
    types.hidden = results.hidden = false;
    if (restore) {
      main.scrollTop = returnScroll;
      const button = $$("[data-choice]", results).find(b => b.dataset.choice === returnFocus);
      button?.focus({ preventScroll: true });
    }
  }
  async function renderTrackLyrics(body, entry, job) {
    const result = await API.lyrics({ id: entry.id }, { signal: job.signal });
    if (job.signal.aborted) return;
    if (result.error) throw new Error(result.error);
    const text = result.plainLyrics || String(result.syncedLyrics || "")
      .replace(/\[(?:\d{1,3}:\d{2}(?:[.:]\d{1,3})?|[a-z]+:[^\]\r\n]*)\]/gi, "").trim();
    body.innerHTML = `<div class="gd-lyrics-meta"><span>${esc(entry.channel)}</span>${phoneMusicAttribution(entry)}</div>`
      + (text ? `<p class="search-plain-lyrics">${esc(text)}</p>` : empty("没有可显示的歌词"));
  }
  async function openDetail(entry) {
    detailJob?.abort();
    const job = new AbortController();
    detailJob = job;
    detailKey = entry;
    detail.hidden = false;
    types.hidden = results.hidden = true;
    main.classList.add("search-detail-open");
    main.scrollTop = 0;
    detail.innerHTML = `<button class="search-back" type="button">${chevron}返回搜索</button><h2 class="page-title">${esc(entry.name)}</h2><div class="search-detail-body"></div>`;
    const back = $(".search-back", detail), body = $(".search-detail-body", detail);
    back.onclick = () => history.back();
    back.focus({ preventScroll: true });
    const trackLyrics = entry.kind === "trackLyrics";
    body.innerHTML = loadingState(trackLyrics ? "正在加载歌词" : "正在加载曲目");
    const playlist = entry.kind === "playlist";
    try {
      if (trackLyrics) {
        await renderTrackLyrics(body, entry, job);
        return;
      }
      const data = playlist
        ? await API.playlistDetail({ id: entry.id, source: entry.source }, { signal: job.signal, timeout: 120000 })
        : await API.searchTyped({ type: "artistTracks", q: entry.name, limit: 50 }, { signal: job.signal });
      if (job.signal.aborted) return;
      const entries = data.results;
      const playable = playlist ? entries.map(row => row.track).filter(Boolean) : entries;
      body.innerHTML = '<div class="search-detail-head"><span></span><button class="search-play-all" type="button">' + icon("play") + '播放全部</button></div><div class="list"></div>';
      $(".search-detail-head span", body).textContent = playlist
        ? sources[entry.source] + " · 已匹配 " + playable.length + " / " + entries.length + " 首"
        : playable.length + " 首作品";
      const playAll = $(".search-play-all", body);
      playAll.disabled = !playable.length;
      playAll.onclick = () => Player.playQueue(playable);
      const list = $(".list", body);
      if (!entries.length) { list.innerHTML = empty("暂无曲目"); return; }
      renderTracks(list, playable);
      if (playlist) {
        const rows = Array.from(list.children);
        let n = 0;
        const fragment = document.createDocumentFragment();
        for (const row of entries) {
          if (row.track) { fragment.append(rows[n++]); continue; }
          const item = document.createElement("div");
          item.className = "search-unmatched";
          item.innerHTML = `<span><strong>${esc(row.title)}</strong><small>${esc(row.channel)}</small></span><small>曲库未匹配</small>`;
          fragment.append(item);
        }
        list.replaceChildren(fragment);
      }
    } catch (error) {
      if (!job.signal.aborted) renderError(body, trackLyrics ? "歌词加载失败" : "曲目加载失败", error.message, () => openDetail(entry));
    }
  }
  types.addEventListener("click", event => {
    const key = event.target.closest("[data-kind]")?.dataset.kind;
    if (!key || key === kind) return;
    setKind(key);
    schedule();
  });
  function scheduleInput() { schedule(kind === "song" ? 600 : 320); }
  input.addEventListener("compositionstart", () => {
    composing = true;
    clearTimeout(timer);
    timer = null;
    searchJob?.abort();
    scheduledKey = null;
  });
  input.addEventListener("input", event => {
    if (!composing && !event.isComposing) scheduleInput();
  });
  input.addEventListener("compositionend", () => {
    composing = false;
    scheduleInput();
  });
  input.addEventListener("keydown", event => {
    if (event.key === "Enter" && !composing && !event.isComposing && event.keyCode !== 229) { input.blur(); schedule(); }
  });
  window.addEventListener("popstate", event => {
    if (event.state?.nowPlaying) return;
    const entry = event.state?.searchDetail;
    if (entry && view.classList.contains("active")) {
      if (entry.kind !== detailKey?.kind || entry.name !== detailKey?.name || entry.id !== detailKey?.id || entry.source !== detailKey?.source) openDetail(entry);
    } else closeDetail();
  });
  $$(".tab").forEach(tab => tab.addEventListener("click", () => closeDetail(false), true));
  setKind("song");
  schedule();

  return (title) => {
    closeDetail(false);
    setKind("song");
    input.blur();
    composing = false;
    input.value = title.replace(/\s+/g, " ").trim().slice(0, input.maxLength);
    retrySearch();
  };
}
