import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const [apiSource, appSource] = await Promise.all(["api.js", "app.js"].map(file =>
  readFile(new URL(`../web/js/${file}`, import.meta.url), "utf8")));
const song = {
  id: "neko-12", title: "晴天", _title: "晴天（显示标题）", channel: "周杰伦",
  album: "叶惠美", duration: "4:29", version: "studio", alternateIds: ["gd-netease-35"],
  thumbnail: "https://example.com/cover.jpg",
};
const synced = { syncedLyrics: "[00:01.00]第一句\n[00:01:50]第二句" };

function element() {
  const classes = new Set();
  const attrs = new Map();
  return Object.assign(new EventTarget(), {
    attrs, style: {}, children: [],
    classList: { contains: name => classes.has(name), toggle: (name, active) => active ? classes.add(name) : classes.delete(name) },
    setAttribute: (name, value) => attrs.set(name, value), removeAttribute: name => attrs.delete(name),
    querySelector: () => null, querySelectorAll: () => [],
    clientHeight: 160, clientTop: 0, scrollTop: 0,
    getBoundingClientRect: () => ({ top: 0, height: 44 }), scrollTo() {},
  });
}

function setup({ track = song, response = synced, storage = new Map() } = {}) {
  const nodes = new Map(), requests = [], positions = [];
  const node = selector => {
    if (!nodes.has(selector)) nodes.set(selector, element());
    return nodes.get(selector);
  };
  const content = node("#lyricsContent");
  content.querySelectorAll = selector => selector === ".lyric-line" ? content.children : [];
  Object.defineProperty(content, "innerHTML", {
    set(html) {
      this.html = html;
      this.children = [...html.matchAll(/<button class="lyric-line"[^>]+aria-label="([^"]+)"/g)].map(match => {
        const line = element();
        line.setAttribute("aria-label", match[1]);
        return line;
      });
    },
    get() { return this.html; },
  });
  const document = Object.assign(new EventTarget(), { querySelector: node, querySelectorAll: () => [] });
  const window = new EventTarget();
  const audio = Object.assign(new EventTarget(), { readyState: 4 });
  const context = vm.createContext({
    document, window, location: { protocol: "https:" }, URL, URLSearchParams, AbortController, Event,
    setTimeout, clearTimeout, matchMedia: () => ({ matches: true }),
    localStorage: { getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value) },
    async fetch(path) {
      requests.push(new URL(path, "https://appassets.androidplatform.net"));
      return { ok: true, json: async () => response };
    },
    Player: {
      current: () => track, currentTime: 1.55, duration: 100, audio, on() {},
      seek: fraction => positions.push(fraction * 100), toggle() {}, prev() {}, next() {},
    },
    createPhonePlayerSurface: () => ({ isOpen: () => true, setLyricsOpen() {} }),
  });
  vm.runInContext(`${apiSource}\n${appSource}\nbindPlayerBar();`, context);
  return {
    node, content, requests, positions, storage,
    async open() { node("#npLyricsToggle").dispatchEvent(new Event("click")); await new Promise(setImmediate); },
    click: selector => node(selector).dispatchEvent(new Event("click")),
    activeLine: () => content.children.findIndex(line => line.classList.contains("active")),
  };
}

test("Android lyrics send known recording IDs and use one adjusted time for highlight and tap-to-seek", async () => {
  const ui = setup();
  await ui.open();
  const [request] = ui.requests;
  assert.equal(request.pathname, "/api/lyrics");
  assert.deepEqual(Object.fromEntries(request.searchParams), {
    id: song.id, title: song.title, artist: song.channel, album: song.album, duration: song.duration,
    version: song.version, alternateIds: JSON.stringify(song.alternateIds),
  });
  assert.equal(ui.node("#lyricsTitle").textContent, song._title);
  assert.equal(ui.node("#lyricsArtist").textContent, song.channel);
  assert.equal(ui.node("#recordLyrics").hidden, false);
  assert.equal(ui.activeLine(), 1);

  ui.click("#lyricsLater");
  assert.equal(ui.node("#lyricsOffset").textContent, "+0.5s");
  assert.equal(ui.activeLine(), 0);
  assert.match(ui.content.children[1].attrs.get("aria-label"), /0:02\.0$/);
  ui.content.children[1].dispatchEvent(new Event("click"));
  assert.deepEqual(ui.positions, [2]);

  ui.click("#lyricsReset");
  assert.equal(ui.activeLine(), 1);
  assert.equal(ui.node("#lyricsOffset").textContent, "0.0s");
  ui.click("#lyricsEarlier");
  assert.equal(ui.node("#lyricsOffset").textContent, "-0.5s");
  ui.content.children[1].dispatchEvent(new Event("click"));
  assert.deepEqual(ui.positions, [2, 1]);
});

test("lyric timing persists for the recording and font size applies to plain lyrics too", async () => {
  const ui = setup();
  await ui.open();
  ui.click("#lyricsLater");
  ui.click("#lyricsSize");
  assert.equal(ui.node("#lyricsSize").attrs.get("aria-pressed"), "true");

  const reopened = setup({ track: { ...song, id: song.alternateIds[0], alternateIds: [] }, storage: ui.storage });
  await reopened.open();
  assert.equal(reopened.node("#lyricsOffset").textContent, "+0.5s");
  assert.equal(reopened.activeLine(), 0);
  assert.equal(reopened.node("#recordLyrics").classList.contains("lyrics-large"), true);

  const other = setup({ track: { ...song, id: "neko-99", alternateIds: [] }, response: { plainLyrics: "纯文本" }, storage: ui.storage });
  await other.open();
  assert.equal(other.node("#lyricsOffset").textContent, "0.0s");
  assert.equal(other.node("#lyricsTiming").hidden, true);
  assert.equal(other.node("#recordLyrics").classList.contains("lyrics-large"), true);
  assert.match(other.content.innerHTML, /纯文本/);
});
