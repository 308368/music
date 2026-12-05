import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { join } from "node:path";
import test from "node:test";
import vm from "node:vm";

const source = await readFile(join(import.meta.dirname, "..", "web", "js", "player.js"), "utf8");
const appSource = await readFile(join(import.meta.dirname, "..", "web", "js", "app.js"), "utf8");

class MockAudio {
  constructor() {
    this.currentTime = 0;
    this.duration = 180;
    this.paused = true;
    this.readyState = 4;
    this.source = "";
    this.loads = 0;
    this.listeners = new Map();
  }
  get src() { return this.source; }
  set src(value) { this.source = value; this.loads++; this.currentTime = 0; this.paused = true; }
  addEventListener(name, handler) { this.listeners.set(name, [...(this.listeners.get(name) || []), handler]); }
  dispatchEvent(event) { (this.listeners.get(event.type) || []).forEach((handler) => handler(event)); }
  play() { this.paused = false; this.dispatchEvent({ type: "play" }); return Promise.resolve(); }
  pause() { this.paused = true; this.dispatchEvent({ type: "pause" }); }
}

function createPlayer(saved = {}, random = () => .75, Audio = MockAudio) {
  const values = new Map([["luna_player", JSON.stringify(saved)]]);
  const math = Object.create(Math);
  math.random = random;
  const context = vm.createContext({
    Audio,
    Event,
    API: { proxyUrl: (id) => `/api/proxy?id=${id}` },
    localStorage: {
      getItem: (key) => values.get(key) ?? null,
      setItem: (key, value) => values.set(key, value),
    },
    navigator: {},
    window: {},
    Math: math,
  });
  vm.runInContext(`${source}\n;globalThis.__player = Player;`, context);
  return { player: context.__player, values, context };
}

const songs = ["alpha01", "bravo02", "charlie03"].map((id) => ({ id, title: id, channel: "tester" }));

test("a GD favorite stays active after the same recording gains a Neko primary ID", () => {
  const { player, values } = createPlayer();
  const gd = { id: "gd-netease-317", title: "失落沙洲", channel: "徐佳莹" };
  const neko = { ...gd, id: "neko-152", alternateIds: [gd.id] };

  assert.equal(player.toggleFav(gd), true);
  assert.equal(player.isFav(neko), true);
  assert.equal(player.favs().length, 1);
  assert.equal(player.toggleFav(neko), false);
  assert.equal(player.isFav(gd), false);
  assert.equal(player.isFav(neko), false);
  assert.deepEqual(JSON.parse(values.get("luna_favs")), []);
});

test("favorite buttons follow a recording when incremental search changes its primary ID", () => {
  const { context } = createPlayer();
  const gd = { id: "gd-netease-317", title: "失落沙洲", channel: "徐佳莹" };
  const neko = { ...gd, id: "neko-152", alternateIds: [gd.id] };
  const node = () => {
    const classes = new Set();
    return Object.assign(new EventTarget(), {
      attributes: new Map(),
      setAttribute(name, value) { this.attributes.set(name, value); },
      classList: {
        add: (name) => classes.add(name),
        contains: (name) => classes.has(name),
        toggle: (name, active) => active ? classes.add(name) : classes.delete(name),
      },
    });
  };
  let rows = [];
  const view = { querySelectorAll: () => rows };
  const elements = { "#toast": node(), "#profileView": node() };
  Object.assign(context, {
    document: {
      addEventListener() {},
      querySelector: (selector) => elements[selector],
      querySelectorAll: () => rows.map((row) => row.querySelector(".fav-btn")),
    },
    clearTimeout() {}, setTimeout() {},
  });
  vm.runInContext(`${appSource}\n;globalThis.__bindList = bindList;`, context);
  const show = (...results) => {
    rows = results.map((song, index) => {
      const buttons = { ".song-main": node(), ".fav-btn": node(), ".add-next": node() };
      return Object.assign(node(), { dataset: { id: song.id, index }, querySelector: (selector) => buttons[selector] });
    });
    context.__bindList(view, results, true);
    return rows.map((row) => row.querySelector(".fav-btn"));
  };

  const [initialFavorite] = show(gd);
  initialFavorite.dispatchEvent(new Event("click"));
  assert.equal(initialFavorite.attributes.get("aria-pressed"), "true");

  const [mergedFavorite, alternateFavorite] = show(neko, gd);
  assert.equal(mergedFavorite.attributes.get("aria-pressed"), "true");
  assert.equal(alternateFavorite.attributes.get("aria-pressed"), "true");
  mergedFavorite.dispatchEvent(new Event("click"));
  assert.equal(mergedFavorite.attributes.get("aria-pressed"), "false");
  assert.equal(alternateFavorite.attributes.get("aria-pressed"), "false");
});

test("older favorite rows linked by recording IDs keep the latest entry and every known alias", () => {
  const { player, values } = createPlayer();
  const latest = { id: "neko-152", title: "失落沙洲", channel: "徐佳莹", album: "专辑" };
  const gd = { id: "gd-netease-317", title: latest.title, alternateIds: ["gd-qq-555"] };
  const bridge = { id: "jamendo-777", alternateIds: [gd.id, latest.id] };
  const live = { ...latest, id: "neko-186", version: "现场版" };
  values.set("luna_favs", JSON.stringify([latest, live, gd, bridge]));

  const favorites = player.favs();
  assert.deepEqual(Array.from(favorites, (song) => song.id), [latest.id, live.id]);
  assert.equal(favorites[0].album, latest.album);
  assert.deepEqual(new Set(favorites[0].alternateIds), new Set([gd.id, bridge.id, "gd-qq-555"]));
  assert.equal(player.toggleFav(gd), false);
  assert.equal(player.isFav(latest), false);
  assert.equal(player.isFav(bridge), false);
  assert.equal(player.isFav(live), true);
  assert.deepEqual(JSON.parse(values.get("luna_favs")), [live]);
});

test("legacy favorites with no aliases stay separate until a result confirms a shared recording", () => {
  const { player, values } = createPlayer();
  const gd = { id: "gd-netease-317", title: "失落沙洲", channel: "徐佳莹" };
  const neko = { ...gd, id: "neko-152" };
  const live = { ...gd, id: "neko-186", version: "现场版" };
  values.set("luna_favs", JSON.stringify([neko, gd, live]));

  assert.equal(player.favs().length, 3);
  assert.equal(player.toggleFav({ ...neko, alternateIds: [gd.id] }), false);
  assert.deepEqual(JSON.parse(values.get("luna_favs")), [live]);
});

test("moving an earlier song to play next preserves the playing track", () => {
  const { player } = createPlayer();
  player.playQueue(songs, songs[1].id);
  assert.equal(player.appendNext(songs[0]), true);
  assert.equal(player.current().id, songs[1].id);
  assert.equal(player.appendNext(songs[1]), false);
  player.cycleMode();
  player.next({ type: "click" });
  assert.equal(player.current().id, songs[0].id);
});

test("play next reuses already queued recordings and distinguishes a full queue from the current song", () => {
  const { player } = createPlayer();
  const queue = Array.from({ length: 250 }, (_, index) => ({ id: `neko-${index + 1}` }));
  player.playQueue(queue);
  player.audio.currentTime = 24;
  const notices = [];
  for (const event of ["nextcurrent", "queuefull", "nextadded"]) {
    player.audio.addEventListener(event, () => notices.push(event));
  }

  assert.equal(player.appendNext({ id: "gd-netease-1", alternateIds: [queue[0].id] }), false);
  assert.equal(player.appendNext({ id: "neko-251" }), false);
  assert.equal(player.appendNext({ id: "gd-netease-249", alternateIds: [queue[248].id] }), true);
  assert.deepEqual(notices, ["nextcurrent", "queuefull", "nextadded"]);
  assert.equal(player.current().id, queue[0].id);
  assert.equal(player.currentTime, 24);
  assert.equal(player.queue[1].id, queue[248].id);
  assert.equal(player.queue.length, 250);
  assert.equal(new Set(Array.from(player.queue, (song) => song.id)).size, 250);
});

test("playing one song inserts it after the current track and jumps to existing recordings", () => {
  const { player } = createPlayer();
  const inserted = { id: "delta04", title: "新版显示名", alternateIds: ["backup04"] };
  player.playQueue(songs, songs[1].id);

  assert.equal(player.playSong(inserted), true);
  assert.deepEqual(Array.from(player.queue, (song) => song.id), ["alpha01", "bravo02", "delta04", "charlie03"]);
  assert.equal(player.current().id, inserted.id);
  assert.equal(player.paused, false);

  player.audio.currentTime = 31;
  player.audio.pause();
  const loads = player.audio.loads;
  assert.equal(player.playSong({ id: "backup04" }), true);
  assert.equal(player.currentTime, 31);
  assert.equal(player.audio.loads, loads);
  assert.equal(player.paused, false);

  assert.equal(player.playSong(songs[0]), true);
  assert.equal(player.current().id, songs[0].id);
  assert.deepEqual(Array.from(player.queue, (song) => song.id), ["alpha01", "bravo02", "delta04", "charlie03"]);
  player.playQueue([inserted]);
  assert.deepEqual(Array.from(player.queue, (song) => song.id), [inserted.id]);
});

test("a full queue refuses new point plays without interruption, but can play an existing song", () => {
  const { player } = createPlayer();
  const fullQueue = Array.from({ length: 250 }, (_, index) => ({ id: `neko-${index + 1}` }));
  player.playQueue(fullQueue);
  player.audio.currentTime = 20;
  let notices = 0;
  player.audio.addEventListener("queuefull", () => { notices++; });

  assert.equal(player.playSong({ id: "neko-251" }), false);
  assert.equal(notices, 1);
  assert.equal(player.current().id, fullQueue[0].id);
  assert.equal(player.currentTime, 20);
  assert.equal(player.paused, false);
  assert.equal(player.queue.length, 250);
  assert.equal(player.playSong(fullQueue[249]), true);
  assert.equal(player.current().id, fullQueue[249].id);
});

test("a new home recommendation cannot overwrite an existing unselected queue", () => {
  const { player } = createPlayer();
  player.seedQueue(songs);
  player.seedQueue([{ id: "another-song" }]);
  assert.equal(player.current(), null);
  assert.deepEqual(Array.from(player.queue, (song) => song.id), songs.map((song) => song.id));
});

test("a queued first song survives a late home recommendation", () => {
  const { player } = createPlayer();
  player.appendNext(songs[1]);
  player.seedQueue(songs);
  assert.equal(player.current().id, songs[1].id);
  assert.equal(player.paused, true);
});

test("a right swipe can skip to the previous song after four seconds of playback", () => {
  const { player } = createPlayer();
  player.playQueue(songs, songs[1].id);
  player.audio.currentTime = 12;
  assert.equal(player.prev(), true);
  assert.equal(player.current().id, songs[1].id);
  assert.equal(player.currentTime, 0);
  player.audio.currentTime = 12;
  assert.equal(player.prev({ skipRestart: true }), true);
  assert.equal(player.current().id, songs[0].id);
});

test("play mode cycles and persists", () => {
  const { player, values } = createPlayer();
  assert.equal(player.mode, "sequence");
  assert.equal(player.cycleMode(), "repeat-one");
  assert.equal(player.cycleMode(), "shuffle");
  assert.equal(player.cycleMode(), "sequence");
  assert.equal(JSON.parse(values.get("luna_player")).mode, "sequence");
});

test("invalid persisted mode falls back to sequence", () => {
  const { player } = createPlayer({ mode: "invalid", queue: songs, index: 0 });
  assert.equal(player.mode, "sequence");
});

test("repeat one applies to natural ending but not manual next", async () => {
  const { player } = createPlayer();
  player.playQueue(songs, songs[0].id, false);
  player.cycleMode();
  player.audio.currentTime = 42;
  player.audio.dispatchEvent({ type: "ended" });
  await Promise.resolve();
  assert.equal(player.index, 0);
  assert.equal(player.audio.currentTime, 0);
  assert.equal(player.next(), true);
  assert.equal(player.index, 1);
});

test("sequence stops at the end of the queue", () => {
  const { player } = createPlayer();
  player.playQueue(songs, songs.at(-1).id, false);
  assert.equal(player.next(), false);
  assert.equal(player.index, songs.length - 1);
});

test("shuffle avoids the current song and previous returns through history", () => {
  const { player } = createPlayer({}, () => .9);
  player.playQueue(songs, songs[0].id, false);
  player.cycleMode();
  player.cycleMode();
  assert.equal(player.mode, "shuffle");
  assert.equal(player.next(), true);
  assert.equal(player.index, 2);
  assert.equal(player.prev(), true);
  assert.equal(player.index, 0);
});

test("queue edits keep the current decoder and its position when the active song survives", () => {
  const { player, values } = createPlayer();
  player.playQueue(songs, songs[1].id);
  player.audio.currentTime = 73;
  player.audio.dispatchEvent({ type: "timeupdate" });
  assert.equal(player.moveQueueItem(1, 2), true);
  assert.equal(player.moveQueueItem(0, 2), true);
  assert.equal(player.removeQueueItem(0), true);
  assert.equal(player.moveQueueItem(0, 0), false);
  assert.equal(player.moveQueueItem(-1, 1), false);
  assert.equal(player.removeQueueItem(2), false);
  assert.equal(player.current(), songs[1]);
  assert.equal(player.index, 0);
  assert.equal(player.audio.src, "/api/proxy?id=bravo02");
  assert.equal(player.audio.loads, 1);
  assert.equal(player.currentTime, 73);
  assert.equal(player.paused, false);
  assert.equal(JSON.parse(values.get("luna_player")).index, 0);
  assert.equal(JSON.parse(values.get("luna_progress")).seconds, 73);
});

test("removing the active song selects the neighbor and keeps the playback intent", () => {
  const { player, values } = createPlayer();
  player.playQueue(songs, songs[1].id);
  player.audio.currentTime = 44;
  assert.equal(player.removeQueueItem(1), true);
  assert.equal(player.current(), songs[2]);
  assert.equal(player.paused, false);
  assert.equal(player.currentTime, 0);
  player.audio.pause();
  assert.equal(player.removeQueueItem(1), true);
  assert.equal(player.current(), songs[0]);
  assert.equal(player.paused, true);
  assert.deepEqual(JSON.parse(values.get("luna_progress")), { id: "alpha01", seconds: 0 });
});

test("reordering and removing queue rows preserve valid shuffle history", () => {
  const { player } = createPlayer({}, () => .9);
  player.playQueue(songs, songs[0].id);
  player.cycleMode();
  player.cycleMode();
  assert.equal(player.next(), true);
  assert.equal(player.current(), songs[2]);
  assert.equal(player.moveQueueItem(0, 1), true);
  assert.equal(player.removeQueueItem(0), true);
  assert.equal(player.prev(), true);
  assert.equal(player.current(), songs[0]);
});

test("an explicitly empty queue survives a relaunched home refresh", () => {
  const { player, values } = createPlayer();
  player.playQueue([songs[0]], songs[0].id);
  player.audio.currentTime = 58;
  player.audio.dispatchEvent({ type: "error" });
  assert.equal(player.removeQueueItem(0), true);
  player.audio.dispatchEvent({ type: "error" });
  assert.equal(player.current(), null);
  assert.equal(player.index, -1);
  assert.equal(player.currentTime, 0);
  assert.equal(player.duration, 0);
  assert.equal(player.error, "");
  assert.equal(player.paused, true);
  assert.equal(player.audio.src, "");
  assert.equal(player.clearQueue(), false);
  assert.equal(JSON.parse(values.get("luna_progress")), null);
  const reopened = createPlayer(JSON.parse(values.get("luna_player"))).player;
  reopened.seedQueue(songs);
  assert.equal(reopened.queue.length, 0);
  assert.equal(reopened.playQueue(songs, songs[0].id), true);
  assert.equal(reopened.current(), songs[0]);
});

test("replacing a pending native track keeps playing intent and clear unloads the decoder", () => {
  class PendingAudio extends MockAudio {
    playingIntent = false;
    playCalls = 0;
    clearCalls = 0;
    async play() { this.playingIntent = true; this.playCalls++; }
    clear() { this.clearCalls++; this.playingIntent = false; this.src = ""; }
  }
  const { player } = createPlayer({}, () => .75, PendingAudio);
  player.playQueue(songs, songs[0].id);
  assert.equal(player.audio.paused, true);
  assert.equal(player.removeQueueItem(0), true);
  assert.equal(player.current(), songs[1]);
  assert.equal(player.audio.playCalls, 2);
  assert.equal(player.clearQueue(), true);
  assert.equal(player.audio.clearCalls, 1);
  assert.equal(player.audio.playingIntent, false);
  player.seedQueue(songs);
  assert.equal(player.queue.length, 0);
});
