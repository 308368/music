function createPhonePlayerSurface(page, background, searchSong, dismiss) {
  const miniOpen = $("#miniOpen");
  const pageClose = $("#npClose");
  const deck = $("#turntable");
  const arm = $(".arm-pivot", deck);
  const errorStatus = $("#recordError");
  const retryButton = $("#recordRetry");
  const searchButton = $("#recordSearch");
  const seekControls = [$("#pProgress"), $("#npSeek")];
  const queuePanel = $("#queuePanel");
  const queueToggle = $("#queueToggle");
  const queueClose = $("#queueClose");
  const editor = createPhoneQueueEditor(queuePanel, queueClose);
  const cancelGesture = bindPhonePlayerGestures(page, deck,
    () => isOpen() && !queuePanel.classList.contains("open"), dismiss);
  const trackControls = $$("#pPrev, #pNext, #pPlay, #pFav, #npMode, #npPrev, #npNext, #npPlay, #npFav, #npLyricsToggle, #npCover");
  let queueBackPending = false;
  let lyricsVisible = false;
  let heartMode = false;
  let heartPending = false;
  function syncPlayback() {
    deck.hidden = lyricsVisible;
    const song = Player.current();
    const error = heartPending ? "" : Player.error;
    const heartError = heartMode && !heartPending ? Player.audio.state?.heartError : "";
    const awaitingSongs = heartMode && (heartPending || !song);
    page.classList.toggle("heart-awaiting", awaitingSongs);
    const canSeek = Boolean(song) && Player.audio.readyState > 0 && Number.isFinite(Player.duration) && Player.duration > 0;
    seekControls.forEach(control => { control.disabled = !canSeek; });
    const findingSongs = heartMode && (awaitingSongs || (Player.audio.ended && Player.audio.state?.heartLoading));
    const message = error || heartError || (findingSongs ? "正在寻找适合你的热歌…" :
      playbackPhaseLabel());
    if (errorStatus.textContent !== message) errorStatus.textContent = message;
    errorStatus.hidden = !message;
    for (const button of [$("#npNext"), $("#pNext")]) {
      button.hidden = Boolean(error) && Player.audio.state?.canNext === false;
    }
    retryButton.hidden = !heartError && (!song || !Player.paused || !error);
    searchButton.hidden = heartMode || retryButton.hidden || !searchSong || !songTitle(song);
    const active = !document.hidden && isOpen() && !deck.hidden && Boolean(song)
      && !heartPending && !Player.paused && !Player.waiting && !Player.audio.ended && !error;
    if (active === deck.classList.contains("is-playing")) return;
    deck.classList.toggle("is-playing", active);
    if (!active) {
      deck.classList.remove("is-spinning");
      return;
    }
    const lowering = arm.getAnimations?.().find((animation) => animation.transitionProperty === "transform");
    const spin = () => {
      if (deck.classList.contains("is-playing")) deck.classList.add("is-spinning");
    };
    if (lowering) lowering.finished.then(spin, () => {});
    else spin();
  }

  retryButton.addEventListener("click", () => {
    if (retryButton.hidden) return;
    if (heartMode && Player.audio.state?.heartError && !Player.error) {
      if (!Player.retryHeart()) return;
    } else if (Player.audio.queueCommand) {
      if (!Player.audio.queueCommand("retry", { ticket: Player.audio.ticket })) return;
    } else Player.toggle();
    retryButton.hidden = true;
    searchButton.hidden = true;
    $("#npPlay").focus({ preventScroll: true });
  });

  const songTitle = (song) => (song?.title || song?._title || "").trim();
  searchButton.addEventListener("click", () => {
    if (!searchButton.hidden && isOpen()) searchSong(songTitle(Player.current()));
  });

  function isOpen() {
    return page.classList.contains("open");
  }

  function setQueueOpen(open) {
    queueBackPending = false;
    if (open && (!isOpen() || heartMode)) return;
    if (open === queuePanel.classList.contains("open")) return;
    queuePanel.classList.toggle("open", open);
    queuePanel.inert = !open;
    page.inert = open || !isOpen();
    queueToggle.setAttribute("aria-expanded", String(open));
    if (open) {
      cancelGesture();
      editor.render();
      queueClose.focus({ preventScroll: true });
      $(".queue-item.active", queuePanel)?.scrollIntoView({ block: "nearest" });
    } else {
      editor.cancelEdits(false);
      if (isOpen() && !heartMode) queueToggle.focus({ preventScroll: true });
    }
  }

  function closeQueue() {
    if (!queuePanel.classList.contains("open")) return false;
    if (history.state?.playerQueue) {
      if (!queueBackPending) {
        queueBackPending = true;
        history.back();
      }
    } else setQueueOpen(false);
    return true;
  }

  function toggleQueue() {
    if (heartMode) return;
    if (closeQueue()) return;
    if (!isOpen()) return;
    history.pushState({ ...history.state, playerQueue: true }, "");
    setQueueOpen(true);
  }

  queueClose.addEventListener("click", closeQueue);
  $("#queueBackdrop").addEventListener("click", closeQueue);
  queuePanel.addEventListener("keydown", (event) => {
    if (event.key !== "Tab") return;
    const controls = $$('button:not([disabled]):not([tabindex="-1"])', queuePanel).filter((button) => !button.closest("[hidden]"));
    const first = controls[0], last = controls.at(-1);
    const target = event.shiftKey && document.activeElement === first ? last
      : !event.shiftKey && document.activeElement === last ? first : null;
    if (target) {
      event.preventDefault();
      target.focus();
    }
  });

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) cancelGesture();
    syncPlayback();
  });

  return {
    isOpen, setQueueOpen, toggleQueue, syncPlayback,
    renderQueue() { if (!heartMode) editor.render(); },
    setHeartMode(active, pending) {
      if (heartMode === active && heartPending === pending) return;
      heartMode = active;
      heartPending = pending;
      page.classList.toggle("heart-mode", active);
      if (active) setQueueOpen(false);
      $("#recordPageTitle").textContent = active ? "心动模式" : "正在播放";
      pageClose.setAttribute("aria-label", active ? "退出心动模式" : "收起播放页");
      syncPlayback();
    },
    handleQueueEscape() {
      if (!queuePanel.classList.contains("open")) return false;
      return editor.cancelEdits(true) || closeQueue();
    },
    setTrackAvailable(available) {
      trackControls.forEach((control) => { control.disabled = !available; });
    },
    open() {
      background.forEach((surface) => { surface.inert = true; });
      page.inert = false;
      page.classList.add("open");
      pageClose.focus({ preventScroll: true });
      syncPlayback();
    },
    close() {
      page.classList.remove("open");
      cancelGesture();
      setQueueOpen(false);
      page.inert = true;
      background.forEach((surface) => { surface.inert = false; });
      (Player.current() ? miniOpen : $(".tab.active"))?.focus({ preventScroll: true });
      syncPlayback();
    },
    setLyricsOpen(open) {
      if (open && document.activeElement === $("#npCover")) $("#npLyricsToggle").focus({ preventScroll: true });
      if (open) cancelGesture();
      lyricsVisible = open;
      syncPlayback();
    },
    setProgress(value) {
      $("#npSeek").style.setProperty("--played", `${Number(value) / 10}%`);
    },
  };
}

function bindPhonePlayerGestures(page, deck, isAvailable, dismiss) {
  const header = $(".record-header", page);
  const label = $("#npCover", deck);
  const platter = $(".record-platter", deck);
  const slop = 12;
  let gesture;
  let discSwipe;
  let suppressClickUntil = 0;

  function resetDiscSwipe() {
    if (!discSwipe && !deck.classList.contains("is-swipe-dragging")) return;
    const swipe = discSwipe;
    discSwipe = null;
    swipe?.stopWaiting?.();
    deck.classList.remove("is-swipe-dragging", "is-swipe-cover-locked", "has-swipe-image");
    deck.style.removeProperty("--record-swipe-x");
    deck.style.removeProperty("--record-swipe-cover");
    swipe?.animation?.cancel();
  }

  function switchDisc(dx) {
    const skip = dx < 0 ? Player.next : () => Player.prev({ skipRestart: true });
    const previousId = Player.current?.()?.id;
    if (!platter?.animate || !previousId || typeof matchMedia !== "function" || matchMedia("(prefers-reduced-motion: reduce)").matches) {
      resetDiscSwipe();
      skip();
      return;
    }

    const swipe = discSwipe = {};
    const pageWidth = page.clientWidth || deck.clientWidth;
    const platterWidth = platter.offsetWidth || deck.clientWidth;
    const travel = Math.sign(dx) * (Math.max(Math.abs(dx), (pageWidth + platterWidth) / 2) + 12);
    const position = (x, opacity) => ({ transform: `translateX(${x}px)`, opacity });
    const originalCover = label.style.backgroundImage;
    if (originalCover) deck.style.setProperty("--record-swipe-cover", originalCover);
    deck.classList.toggle("has-swipe-image", Boolean(originalCover));
    deck.classList.add("is-swipe-cover-locked");

    function playSlide() {
      const exit = swipe.animation = platter.animate([position(dx, 1), position(travel, 0)], {
        duration: 130, easing: "ease-in", fill: "forwards",
      });
      exit.finished.then(() => {
        if (discSwipe !== swipe) return;
        deck.classList.remove("is-swipe-cover-locked", "has-swipe-image");
        deck.style.removeProperty("--record-swipe-x");
        deck.style.removeProperty("--record-swipe-cover");
        const enter = swipe.animation = platter.animate([position(-travel, 0), position(0, 1)], {
          duration: 220, easing: "cubic-bezier(.2, .72, .24, 1)", fill: "both",
        });
        exit.cancel();
        enter.finished.then(() => { if (discSwipe === swipe) resetDiscSwipe(); }, () => {});
      }, () => {});
    }

    const unsubscribe = Player.on(() => {
      const songId = Player.current()?.id;
      if (songId === previousId) return;
      swipe.stopWaiting();
      if (songId) playSlide();
      else resetDiscSwipe();
    });
    const timeout = setTimeout(resetDiscSwipe, 350);
    swipe.stopWaiting = () => {
      unsubscribe();
      clearTimeout(timeout);
      swipe.stopWaiting = null;
    };
    if (!skip()) resetDiscSwipe();
  }

  function stop(keepTranslation = false, keepDisc = false) {
    const pointer = gesture?.pointer;
    gesture = null;
    if (!keepTranslation && page.classList.contains("is-pull-dragging")) {
      page.classList.remove("is-pull-dragging");
      page.style.removeProperty("--record-pull-distance");
    }
    if (!keepDisc) resetDiscSwipe();
    if (pointer !== undefined && page.hasPointerCapture(pointer)) page.releasePointerCapture(pointer);
  }

  function update(event) {
    const dx = event.clientX - gesture.x;
    const dy = event.clientY - gesture.y;
    if (Math.max(Math.abs(dx), Math.abs(dy)) >= slop) gesture.moved = true;
    if (!gesture.axis && gesture.moved) {
      if (Math.abs(dx) > Math.abs(dy) * 1.25) gesture.axis = gesture.skip ? "skip" : "blocked";
      else if (Math.abs(dy) > Math.abs(dx) * 1.25) gesture.axis = gesture.pull && dy > 0 ? "pull" : "blocked";
      if (event.type === "pointermove" && (gesture.axis === "skip" || gesture.axis === "pull")) {
        page.setPointerCapture(gesture.pointer);
      }
    }
    if (gesture.axis === "pull") {
      page.classList.add("is-pull-dragging");
      page.style.setProperty("--record-pull-distance", `${Math.max(0, dy)}px`);
    } else if (gesture.axis === "skip") {
      deck.classList.add("is-swipe-dragging");
      deck.style.setProperty("--record-swipe-x", `${dx}px`);
    }
    return { dx, dy };
  }

  page.addEventListener("pointerdown", (event) => {
    if (event.isPrimary) suppressClickUntil = 0;
    if (gesture || discSwipe?.stopWaiting || !event.isPrimary || event.button !== 0 || event.pointerType !== "touch" || !isAvailable()) return;
    const control = event.target.closest("button, a, input, select, textarea, [contenteditable], [role='button']");
    const onDeck = !deck.hidden && deck.contains(event.target);
    const skip = onDeck && (!control || control === label);
    const pull = Boolean(dismiss) && !control && (onDeck || header?.contains(event.target));
    if (!skip && !pull) return;
    resetDiscSwipe();
    gesture = { pointer: event.pointerId, x: event.clientX, y: event.clientY, skip, pull };
  });

  page.addEventListener("pointermove", (event) => {
    if (gesture?.pointer === event.pointerId) update(event);
  });
  page.addEventListener("pointerup", (event) => {
    if (gesture?.pointer !== event.pointerId) return;
    const { dx, dy } = update(event);
    const shouldDismiss = gesture.axis === "pull" && dy >= Math.max(76, page.clientHeight * .14);
    const shouldSkip = gesture.axis === "skip" && Math.abs(dx) >= Math.max(56, deck.clientWidth * .22);
    if (gesture.moved) suppressClickUntil = event.timeStamp + 450;
    stop(shouldDismiss, shouldSkip);
    if (shouldDismiss) dismiss();
    else if (shouldSkip) switchDisc(dx);
  });
  for (const eventName of ["pointercancel", "lostpointercapture"]) {
    page.addEventListener(eventName, (event) => {
      if (gesture?.pointer === event.pointerId && (eventName === "pointercancel" || event.target === page)) stop();
    });
  }
  document.addEventListener("pointerdown", (event) => {
    if (gesture && event.pointerType === "touch" && gesture.pointer !== event.pointerId) {
      if (gesture.moved) suppressClickUntil = event.timeStamp + 450;
      stop();
    }
  }, true);
  page.addEventListener("click", (event) => {
    if (!suppressClickUntil || event.timeStamp > suppressClickUntil || event.detail === 0) return;
    suppressClickUntil = 0;
    event.preventDefault();
    event.stopImmediatePropagation();
  }, true);

  return stop;
}

function createPhoneQueueEditor(panel, closeButton) {
  const list = $("#queueList", panel);
  const count = $("#queueCount", panel);
  const empty = $("#queueEmpty", panel);
  const clear = $("#queueClear", panel);
  const confirm = $("#queueConfirm", panel);
  const cancel = $("#queueClearCancel", panel);
  const status = $("#queueStatus", panel);
  let renderedQueue;
  let selected = -1;
  let drag;
  let editFocus;

  const rows = () => Array.from(list.children);
  const focusRow = (index, control) => {
    const button = $(`[data-queue-index="${index}"] .${control}`, list);
    (button || closeButton).focus({ preventScroll: true });
    button?.scrollIntoView({ block: "nearest" });
  };
  const renumber = () => rows().forEach((row, index) => {
    $(".queue-number", row).textContent = String(index + 1).padStart(2, "0");
  });

  function render() {
    const queue = Player.queue;
    if (!renderedQueue || queue.length !== renderedQueue.length || queue.some((song, index) => song !== renderedQueue[index])) {
      stopDrag();
      const scroll = list.scrollTop;
      renderedQueue = queue;
      selected = null;
      list.innerHTML = queue.map((song, index) => {
        const title = esc(song._title || song.title || "未知歌曲");
        const art = song.thumbnail ? `<img src="${esc(song.thumbnail)}" width="40" height="40" loading="lazy" alt="">` : icon("music");
        return `<li class="record-queue-row" data-queue-index="${index}">
          <button class="queue-item" type="button"><span class="queue-number" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span><span class="record-queue-art">${art}</span><span class="queue-meta"><strong>${title}</strong><span>${esc(song.channel || "未知歌手")}</span></span><span class="dur">${esc(song.duration || "")}</span></button>
          <button class="icon-button queue-remove" type="button" aria-label="移出 ${title}">${icon("close")}</button>
          <button class="icon-button queue-handle" type="button" aria-label="调整 ${title} 的位置" aria-describedby="queueMoveHint" aria-keyshortcuts="ArrowUp ArrowDown">${icon("queue-grip")}</button>
        </li>`;
      }).join("");
      list.scrollTop = scroll;
      count.textContent = `${queue.length} 首`;
      empty.hidden = Boolean(queue.length);
      clear.disabled = !queue.length;
      if (!queue.length) setConfirm(false);
      if (editFocus) {
        const { at, control } = editFocus;
        editFocus = null;
        focusRow(Math.min(at, queue.length - 1), control);
      }
    }
    if (selected === Player.index) return;
    selected = Player.index;
    rows().forEach((row) => {
      const active = Number(row.dataset.queueIndex) === selected;
      row.classList.toggle("is-current", active);
      const songButton = $(".queue-item", row);
      songButton.classList.toggle("active", active);
      songButton.setAttribute("aria-current", String(active));
    });
  }

  function setConfirm(open) {
    confirm.hidden = !open;
    clear.setAttribute("aria-expanded", String(open));
  }

  function positionDraggedRow() {
    const { row, y } = drag;
    const before = rows().find((item) => {
      if (item === row) return false;
      const rect = item.getBoundingClientRect();
      return y < rect.top + rect.height / 2;
    }) || null;
    if (row.nextElementSibling !== before) {
      list.insertBefore(row, before);
      renumber();
    }
  }

  function scrollWhileDragging() {
    if (!drag) return;
    const rect = list.getBoundingClientRect();
    const edge = Math.min(48, rect.height / 5);
    const previous = list.scrollTop;
    if (drag.y < rect.top + edge) list.scrollTop -= 6;
    if (drag.y > rect.bottom - edge) list.scrollTop += 6;
    if (previous !== list.scrollTop) positionDraggedRow();
    drag.frame = requestAnimationFrame(scrollWhileDragging);
  }

  function stopDrag() {
    if (!drag) return null;
    const old = drag;
    drag = null;
    clearTimeout(old.timer);
    cancelAnimationFrame(old.frame);
    if (list.hasPointerCapture(old.pointer)) list.releasePointerCapture(old.pointer);
    old.row.classList.remove("is-moving");
    return old;
  }

  function move(from, to) {
    const queue = Player.queue;
    const song = queue[from];
    if (!song || from === to || to < 0 || to >= queue.length) return false;
    if (song === queue[to]) renderedQueue = null;
    editFocus = { at: to, control: "queue-handle" };
    if (!Player.moveQueueItem(from, to)) { editFocus = null; return false; }
    status.textContent = `${song._title || song.title || "歌曲"} 已移到第 ${to + 1} 首`;
    return true;
  }

  function finishDrag(commit, restoreFocus = true) {
    const old = stopDrag();
    if (!old?.active) return Boolean(old);
    const from = Number(old.row.dataset.queueIndex);
    const to = rows().indexOf(old.row);
    if (commit && move(from, to)) return true;
    if (from !== to) {
      list.append(...rows().sort((a, b) => Number(a.dataset.queueIndex) - Number(b.dataset.queueIndex)));
      renumber();
    }
    if (restoreFocus) focusRow(from, "queue-handle");
    return true;
  }

  list.addEventListener("pointerdown", (event) => {
    const handle = event.target.closest(".queue-handle");
    if (!handle || drag || !event.isPrimary || event.button !== 0 || Player.queue.length < 2) return;
    const row = handle.closest(".record-queue-row");
    list.setPointerCapture(event.pointerId);
    drag = {
      row, pointer: event.pointerId, startX: event.clientX, startY: event.clientY, y: event.clientY,
      timer: setTimeout(() => {
        drag.active = true;
        row.classList.add("is-moving");
      }, 320),
    };
  });
  list.addEventListener("pointermove", (event) => {
    if (drag?.pointer !== event.pointerId) return;
    drag.y = event.clientY;
    if (drag.active) {
      positionDraggedRow();
      if (!drag.frame) drag.frame = requestAnimationFrame(scrollWhileDragging);
    } else if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) > 8) {
      finishDrag(false);
    }
  });
  list.addEventListener("pointerup", (event) => {
    if (drag?.pointer === event.pointerId) finishDrag(true);
  });
  for (const eventName of ["pointercancel", "lostpointercapture"]) {
    list.addEventListener(eventName, (event) => {
      if (event.target === list && drag?.pointer === event.pointerId) finishDrag(false);
    });
  }
  list.addEventListener("contextmenu", (event) => {
    if (event.target.closest(".queue-handle")) event.preventDefault();
  });
  list.addEventListener("keydown", (event) => {
    const handle = event.target.closest(".queue-handle");
    if (!handle || drag || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
    event.preventDefault();
    const from = Number(handle.closest(".record-queue-row").dataset.queueIndex);
    move(from, from + (event.key === "ArrowUp" ? -1 : 1));
  });
  list.addEventListener("click", (event) => {
    const row = event.target.closest(".record-queue-row");
    if (!row || drag) return;
    const index = Number(row.dataset.queueIndex);
    if (event.target.closest(".queue-item")) {
      Player.playIndex(index);
    } else if (event.target.closest(".queue-remove")) {
      const song = Player.queue[index];
      if (!song) return;
      editFocus = { at: index, control: "queue-remove" };
      if (!Player.removeQueueItem(index)) { editFocus = null; return; }
      status.textContent = `已移出 ${song._title || song.title || "歌曲"}`;
    }
  });
  clear.addEventListener("click", () => {
    setConfirm(true);
    cancel.focus();
  });
  cancel.addEventListener("click", () => {
    setConfirm(false);
    clear.focus();
  });
  $("#queueClearConfirm", panel).addEventListener("click", () => {
    setConfirm(false);
    if (Player.clearQueue()) status.textContent = "播放队列已清空";
    closeButton.focus();
  });
  return {
    render,
    cancelEdits(restoreFocus) {
      if (finishDrag(false, restoreFocus)) return true;
      if (confirm.hidden) return false;
      setConfirm(false);
      if (restoreFocus) clear.focus();
      return true;
    },
  };
}
