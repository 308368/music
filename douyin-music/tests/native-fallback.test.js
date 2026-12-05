import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const scripts = await Promise.all([
  "../android/app/src/main/assets/phone-player.js",
  "../android/app/src/main/assets/native-audio.js",
  "../web/js/player.js",
].map(path => readFile(new URL(path, import.meta.url), "utf8")));
const appScript = await readFile(new URL("../web/js/app.js", import.meta.url), "utf8");
const studio = { id: "gd-netease-123", title: "黑夜问白天", channel: "林俊杰", album: "伟大的渺小" };
const live = { ...studio, id: "gd-netease-456", title: "黑夜问白天 (Live)" };

function control() {
  const classes = new Set();
  return Object.assign(new EventTarget(), {
    focus() {},
    classList: {
      contains: name => classes.has(name),
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
    },
  });
}

function setup(songs = [studio], bridgeSupport) {
  const nodes = new Map();
  const loads = [];
  const commands = [];
  const searchedTitles = [];
  const document = Object.assign(new EventTarget(), { hidden: false });
  const node = selector => {
    assert.doesNotMatch(selector, /inlineRecording|studioRecording/);
    if (!nodes.has(selector)) nodes.set(selector, control());
    return nodes.get(selector);
  };
  const context = vm.createContext({
    Event, CustomEvent, EventTarget, URL, document,
    location: { href: "https://appassets.androidplatform.net/", assign() { assert.fail("Playback navigated away"); } },
    $: node,
    $$: () => [],
    searchByTitle: title => searchedTitles.push(title),
    AndroidAudio: {
      ...(bridgeSupport === "queue" && {
        queueCommand(command, payload) {
          commands.push({ command, payload: JSON.parse(payload) });
          return true;
        },
      }),
      ...(bridgeSupport === "preferred" && {
        loadWithPreferredSource(src, title, artist, ticket, album, duration, alternateIds, preferredSourceId, verifiedAt) {
          loads.push({ src, ticket, album, duration, alternateIds: JSON.parse(alternateIds), preferredSourceId, verifiedAt });
          return true;
        },
      }),
      ...(bridgeSupport === "alternates" && {
        loadWithAlternates(src, title, artist, ticket, album, duration, alternateIds) {
          loads.push({ src, ticket, album, duration, alternateIds: JSON.parse(alternateIds) });
          return true;
        },
      }),
      loadWithAlbum(src, title, artist, ticket, album) {
        loads.push({ src, ticket, album });
        return true;
      },
      setPlaying() {}, seek() {}, clear() {},
    },
    API: { proxyUrl: id => "/api/proxy?id=" + id },
    localStorage: { getItem() { return null; }, setItem() {} },
  });
  context.window = context;
  const player = vm.runInContext(scripts.join("\n") + "\nPlayer;", context);
  const surface = vm.runInContext('createPhonePlayerSurface($("#nowPlaying"), [], searchByTitle)', context);
  player.on(surface.syncPlayback);
  player.playQueue(songs, songs[0].id);
  surface.open();

  function receive(event, state, load = loads.at(-1)) {
    context.receiveNativeAudio(event, {
      src: load.src, currentTime: 0, duration: 0, paused: false, readyState: 0, ended: false,
      ...state,
    }, load.ticket);
  }
  return { player, loads, commands, searchedTitles, receive, node, deck: node("#turntable"), status: node("#recordError") };
}

test("native load preserves the queue ID and sends the matched fallback IDs", () => {
  const song = { ...studio, duration: "4:52", alternateIds: ["neko-531", "jamendo-42"] };
  const { player, loads } = setup([song], "alternates");
  assert.equal(player.current().id, studio.id);
  assert.equal(loads[0].src, "/api/proxy?id=" + studio.id);
  assert.equal(loads[0].duration, 292000);
  assert.deepEqual(loads[0].alternateIds, song.alternateIds);
});

test("native load forwards the verified playback preference without changing the queue or proxy ID", () => {
  const song = {
    ...studio, alternateIds: ["jamendo-42"], preferredSourceId: "jamendo-42", preferredSourceVerifiedAt: Date.now(),
  };
  const { player, loads } = setup([song], "preferred");
  assert.equal(player.current().id, studio.id);
  assert.equal(loads[0].src, "/api/proxy?id=" + studio.id);
  assert.deepEqual(loads[0].alternateIds, song.alternateIds);
  assert.equal(loads[0].preferredSourceId, song.preferredSourceId);
  assert.equal(loads[0].verifiedAt, song.preferredSourceVerifiedAt);
});

test("same-page native fallback keeps the original record and spins it when playback resumes", () => {
  const { player, loads, receive, deck, status } = setup();
  receive("waiting", { sourceAttempt: 2 });
  assert.equal(deck.hidden, false);
  assert.equal(deck.classList.contains("is-spinning"), false);
  assert.equal(status.textContent, "正在尝试第 2 个音源…");
  receive("play", { currentTime: 7, duration: 292, readyState: 4, sourceAttempt: 2 });
  assert.equal(deck.hidden, false);
  assert.equal(deck.classList.contains("is-spinning"), true);
  assert.equal(player.currentTime, 7);
  assert.equal(player.duration, 292);
  assert.equal(loads.length, 1);
  assert.equal(loads[0].album, studio.album);
  receive("pause", { currentTime: 7, duration: 292, paused: true, readyState: 4, sourceAttempt: 2 });
  assert.equal(deck.classList.contains("is-spinning"), false);
});

test("native exhaustion leaves the record visible and a stale error cannot interrupt the next song", () => {
  const { player, loads, receive, deck, status } = setup([studio, live]);
  const failure = { paused: true, message: "可用音源均未能播放同版本录音" };
  receive("error", failure);
  assert.equal(deck.hidden, false);
  assert.equal(status.textContent, failure.message);
  assert.equal(player.audio.src, "");
  player.next();
  receive("error", failure, loads[0]);
  assert.equal(player.current().id, live.id);
  assert.equal(player.error, "");
});

test("the failure button retries the failed native ticket and hides when a new recording is loading", () => {
  const { commands, node, receive } = setup([studio, live], "queue");
  const retry = node("#recordRetry");
  const failed = { src: "/api/proxy?id=" + studio.id, ticket: "failed-track" };
  const queueState = { initialized: true, queue: [studio, live], index: 0 };
  receive("error", { paused: true, message: "音源暂不可用", queueState }, failed);
  assert.equal(retry.hidden, false);
  retry.dispatchEvent(new Event("click"));
  retry.dispatchEvent(new Event("click"));
  assert.deepEqual(commands.filter(({ command }) => command === "retry"), [
    { command: "retry", payload: { ticket: "failed-track" } },
  ]);
  assert.equal(retry.hidden, true);
  receive("waiting", { queueState: { ...queueState, index: 1 } }, { src: "/api/proxy?id=" + live.id, ticket: "next-track" });
  assert.equal(retry.hidden, true);
});

test("only a failed recording offers a title search, without sending a playback command", () => {
  const song = { ...studio, _title: "榜单显示名称" };
  const { commands, node, receive, searchedTitles } = setup([song, live], "queue");
  const search = node("#recordSearch");
  const queueState = { initialized: true, queue: [song, live], index: 0 };
  const failed = { src: "/api/proxy?id=" + song.id, ticket: "failed-track" };
  receive("waiting", { sourceAttempt: 2, queueState }, failed);
  assert.equal(search.hidden, true);
  receive("error", { paused: true, message: "音源暂不可用", queueState }, failed);
  assert.equal(search.hidden, false);
  const beforeSearch = [...commands];
  search.dispatchEvent(new Event("click"));
  assert.deepEqual(searchedTitles, [song.title]);
  assert.deepEqual(commands, beforeSearch);
  receive("waiting", { queueState: { ...queueState, index: 1 } }, { src: "/api/proxy?id=" + live.id, ticket: "next-track" });
  assert.equal(search.hidden, true);
});

test("failed-track search preserves Home in history and skips the previous search detail", () => {
  const window = new EventTarget();
  const document = new EventTarget();
  const nodes = new Map();
  const node = (selector) => {
    if (!nodes.has(selector)) nodes.set(selector, Object.assign(control(), { setAttribute() {}, scrollTo() {} }));
    return nodes.get(selector);
  };
  const views = ["home", "search", "profile"].map(view => Object.assign(control(), { dataset: { view } }));
  const activeView = () => views.find(view => view.classList.contains("active"));
  document.querySelector = selector => selector === ".view.active" ? activeView() : node(selector);
  document.querySelectorAll = selector => selector === ".view" ? views : [];

  const location = { hash: "#home" };
  const entries = [{ state: { view: "home" }, hash: location.hash }];
  let position = 0;
  const history = {
    get state() { return entries[position].state; },
    replaceState(state, unused, hash) { entries[position] = { state, hash }; location.hash = hash; },
    pushState(state, unused, hash) { entries.splice(++position, entries.length, { state, hash }); location.hash = hash; },
    go(delta) {
      position += delta;
      location.hash = entries[position].hash;
      window.dispatchEvent(Object.assign(new Event("popstate"), { state: this.state }));
    },
    back() { this.go(-1); },
  };
  const searches = [];
  let searchFromPlayer, nowPlaying = false;
  const context = vm.createContext({
    console, document, window, history, location, Event, clearTimeout,
    Player: { current: () => studio, audio: new EventTarget(), on() {}, toggle() {}, prev() {}, next() {} },
    createPhonePlayerSurface(page, background, searchSong) {
      searchFromPlayer = searchSong;
      return { isOpen: () => nowPlaying, open() { nowPlaying = true; }, close() { nowPlaying = false; }, setQueueOpen() {} };
    },
    searchByTitle: title => searches.push(title),
  });
  const bar = vm.runInContext(appScript + '\ngo("home"); bindPlayerBar(searchByTitle);', context);

  bar.openNowPlaying();
  searchFromPlayer(studio.title);
  assert.equal(nowPlaying, false);
  assert.equal(activeView().dataset.view, "search");
  assert.equal(location.hash, "#search");
  assert.deepEqual(searches, [studio.title]);
  history.back();
  assert.equal(activeView().dataset.view, "home");

  history.pushState({ view: "search" }, "", "#search");
  vm.runInContext('go("search", { focusSearch: false, historyMode: "pop" });', context);
  history.pushState({ view: "search", searchDetail: { kind: "playlist" } }, "", "#search/detail");
  bar.openNowPlaying();
  searchFromPlayer(live.title);
  assert.equal(nowPlaying, false);
  assert.equal(activeView().dataset.view, "search");
  assert.equal(location.hash, "#search");
  assert.deepEqual({ ...history.state }, { view: "search" });
  assert.equal(position, 1);
  assert.deepEqual(searches, [studio.title, live.title]);
});

test("progress controls wait for a known decoder duration", () => {
  const { node, receive, deck } = setup();
  const sliders = [node("#pProgress"), node("#npSeek")];
  receive("waiting", { duration: 292 });
  assert.ok(sliders.every(control => control.disabled));
  receive("play", { duration: 0, readyState: 4 });
  assert.ok(sliders.every(control => control.disabled));
  assert.equal(deck.classList.contains("is-spinning"), true);
  receive("durationchange", { duration: 292, readyState: 4 });
  assert.ok(sliders.every(control => !control.disabled));
});

