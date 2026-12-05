import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const scripts = await Promise.all([
  "../android/app/src/main/assets/native-audio.js",
  "../web/js/player.js",
].map(path => readFile(new URL(path, import.meta.url), "utf8")));
const first = { id: "neko-42", title: "第一首", channel: "歌手" };
const second = {
  id: "gd-netease-34", title: "第二首", channel: "歌手", album: "专辑", duration: "3:00",
  alternateIds: ["neko-43"], preferredSourceId: "neko-43", preferredSourceVerifiedAt: 1234,
};

function setup(legacy = {}, position = null, legacyFavorites = null) {
  const commands = [], seeks = [];
  const values = new Map([["luna_player", JSON.stringify(legacy)], ["luna_progress", JSON.stringify(position)]]);
  if (legacyFavorites) values.set("luna_favs", JSON.stringify(legacyFavorites));
  const context = vm.createContext({
    Event, CustomEvent, EventTarget, URL, document: new EventTarget(),
    location: { href: "https://appassets.androidplatform.net/" },
    AndroidAudio: {
      ...(legacyFavorites && { supportsFavorites: () => true }),
      queueCommand(command, payload) {
        if (payload.length > 512 * 1024) return false;
        commands.push([command, JSON.parse(payload)]);
        return true;
      },
      seek(seconds) { seeks.push(seconds); },
      load() { assert.fail("Queue-capable bridge received an independent load"); },
      setPlaying() { assert.fail("Queue-capable bridge received an independent play request"); },
      clear() { assert.fail("Queue-capable bridge received an independent clear"); },
    },
    API: { proxyUrl: id => `/api/proxy?id=${id}` },
    localStorage: { getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) },
  });
  context.window = context;
  const player = vm.runInContext(scripts.join("\n") + "\nPlayer;", context);
  const receive = (event, queueState, audioState = {}) => context.receiveNativeAudio(event, {
    src: "", currentTime: 0, duration: 180, paused: true, readyState: 0, ended: false,
    ...(queueState ? { queueState } : {}), ...audioState,
  }, "native-ticket");
  return { player, commands, seeks, values, receive };
}

test("Android imports legacy favorites once and renders system and app updates from the same snapshot", () => {
  const { player, commands, receive, values } = setup({}, null, [first]);
  const updates = [], acknowledgments = [];
  player.audio.addEventListener("favoriteschanged", () => updates.push(Array.from(player.favs(), song => song.id)));
  player.audio.addEventListener("favoriteremoved", () => acknowledgments.push("removed"));
  const observe = (event, revision, songs, initialized = true) =>
    receive(event, null, { favoritesState: { initialized, revision, songs } });

  assert.equal(player.isFav(first), true);
  observe("sync", 0, [], false);
  observe("sync", 0, [], false);
  assert.deepEqual(commands, [["restoreFavorites", { songs: [first] }]]);
  assert.equal(player.isFav(first), true);

  observe("favorites", 1, [first]);
  observe("favorites", 2, [second]);
  assert.equal(player.isFav(first), false);
  assert.equal(player.isFav("neko-43"), true);
  assert.deepEqual(updates, [[first.id], [second.id]]);
  assert.deepEqual(acknowledgments, []);

  assert.equal(player.toggleFav(second), null);
  assert.deepEqual(commands.at(-1), ["toggleFavorite", { song: second }]);
  assert.equal(player.isFav(second), true);
  observe("favoriteremoved", 3, []);
  observe("favorites", 2, [second]);
  assert.equal(player.isFav(second), false);
  assert.deepEqual(acknowledgments, ["removed"]);
  assert.deepEqual(updates, [[first.id], [second.id], []]);

  receive("disconnect");
  observe("sync", 0, []);
  assert.equal(player.favs().length, 0);
  assert.deepEqual(JSON.parse(values.get("luna_favs")), [first]);
  assert.equal(commands.filter(([command]) => command === "restoreFavorites").length, 1);
});

test("first Android favorite action imports every entry even when legacy metadata exceeds the bridge limit", () => {
  const legacy = Array.from({ length: 200 }, (_, index) => ({
    id: `neko-${index + 1}`, title: "旧收藏".repeat(1000), alternateIds: [`gd-netease-${index + 1}`], duration: "3:10",
  }));
  legacy[0].alternateIds = Array.from({ length: 12 }, (_, index) => `gd-netease-${301 + index}`);
  const { player, commands, values } = setup({}, null, legacy);

  assert.equal(player.toggleFav(second), null);
  assert.deepEqual(commands.map(([command]) => command), ["restoreFavorites", "toggleFavorite"]);
  const migrated = commands[0][1].songs;
  assert.deepEqual(migrated.map(song => song.id), legacy.map(song => song.id));
  assert.deepEqual(migrated[0].alternateIds, legacy[0].alternateIds);
  assert.deepEqual(migrated.at(-1).alternateIds, legacy.at(-1).alternateIds);
  assert.equal(migrated.at(-1).duration, "3:10");
  assert.deepEqual(JSON.parse(values.get("luna_favs")), legacy);
});

test("first user action sends a single exact legacy migration before subsequent commands", () => {
  const legacy = { queue: [first], index: 0, mode: "repeat-all", queueCleared: false };
  const { player, commands, receive } = setup(legacy, { id: first.id, seconds: 24 });
  assert.equal(player.current(), null);
  assert.equal(player.playQueue([first, second], second.id, false), true);
  receive("sync", { queue: [], index: -1, initialized: false });
  assert.equal(player.appendNext(second), true);
  assert.deepEqual(commands, [
    ["restore", { ...legacy, position: 24 }],
    ["playQueue", { queue: [first, second], index: 1, autoplay: false }],
    ["appendNext", { song: second }],
  ]);
  assert.equal(player.current(), null);
});

test("migration recovers an oversized legacy queue and retains its selected song", () => {
  const queue = Array.from({ length: 300 }, (_, index) => ({ id: `neko-${index + 1}`, title: "曲".repeat(2000) }));
  const selected = queue.at(-1);
  const { player, commands, receive } = setup({ queue, index: queue.length - 1 }, { id: selected.id, seconds: 19 });
  receive("sync", { queue: [], index: -1, initialized: false });
  player.seedQueue([first]);
  assert.deepEqual(commands.map(([command]) => command), ["restore", "seedQueue"]);
  const restored = commands[0][1];
  assert.equal(restored.queue.length, 250);
  assert.equal(restored.queue[restored.index].id, selected.id);
  assert.equal(restored.position, 19);
});

test("service selection and audio position hydrate before render without touching legacy progress", () => {
  const legacy = { queue: [first], index: 0, mode: "sequence" };
  const savedProgress = { id: first.id, seconds: 78 };
  const { player, commands, seeks, receive, values } = setup(legacy, savedProgress);
  const queueState = { queue: [second, first], index: 0, initialized: true, mode: "shuffle", position: 33 };
  let rendered;
  player.on(() => { rendered = [player.current()?.id, player.currentTime, player.paused, player.mode]; });
  receive("sync", queueState, { src: `/api/proxy?id=${second.id}`, currentTime: 33 });
  assert.deepEqual(rendered, [second.id, 33, true, "shuffle"]);
  assert.equal(player.nativeQueueReady, true);
  const record = player.current();
  receive("sync", { ...queueState, queue: queueState.queue.map(song => ({ ...song })) }, { currentTime: 34 });
  assert.equal(player.current(), record);
  receive("pause", null, { currentTime: 34 });
  assert.deepEqual(JSON.parse(values.get("luna_player")), legacy);
  assert.deepEqual(JSON.parse(values.get("luna_progress")), savedProgress);
  assert.equal(player.history()[0].id, second.id);
  player.seek(0.25);
  assert.deepEqual(seeks, [45]);
  assert.deepEqual(commands, []);
});

test("user queue actions request native changes and wait for the service snapshot", async () => {
  const { player, commands, receive } = setup();
  const queueState = { queue: [first, second], index: 0, initialized: true, mode: "sequence" };
  receive("sync", queueState);
  assert.equal(player.playIndex(1), true);
  assert.equal(player.appendNext(first), true);
  assert.equal(player.moveQueueItem(0, 1), true);
  assert.equal(player.removeQueueItem(1), true);
  assert.equal(player.next(), true);
  assert.equal(player.prev(), true);
  assert.equal(player.prev({ skipRestart: true }), true);
  assert.equal(await player.toggle(), true);
  assert.equal(player.cycleMode(), "repeat-all");
  assert.equal(player.mode, "sequence");
  assert.equal(player.clearQueue(), true);
  assert.equal(player.index, 0);
  assert.equal(player.queue.length, 2);
  assert.deepEqual(commands, [
    ["playIndex", { index: 1, autoplay: true }], ["appendNext", { song: first }], ["moveQueueItem", { from: 0, to: 1 }],
    ["removeQueueItem", { index: 1 }], ["next", {}], ["prev", {}], ["prev", { skipRestart: true }], ["toggle", {}],
    ["cycleMode", {}], ["clearQueue", {}],
  ]);
  receive("clear", { ...queueState, queue: [], index: -1, queueCleared: true, mode: "repeat-all" });
  assert.equal(player.queue.length, 0);
  assert.equal(player.mode, "repeat-all");
  player.seedQueue([first]);
  assert.equal(commands.length, 10);
});

test("service-owned completion does not ask the bridge to advance a second time", () => {
  const { player, commands, receive } = setup();
  const queueState = { queue: [first, second], index: 0, initialized: true, mode: "sequence" };
  receive("sync", queueState, { message: "当前音源播放失败" });
  assert.equal(player.error, "当前音源播放失败");
  receive("ended", null, { ended: true });
  receive("disconnect", null);
  assert.equal(player.current().id, first.id);
  assert.equal(player.error, "");
  receive("load", { ...queueState, index: 1 });
  assert.equal(player.current().id, second.id);
  assert.deepEqual(commands, []);
});

test("point plays delegate to the native queue and receive its queue-full event", () => {
  const { player, commands, receive } = setup();
  const queueState = { queue: [first], index: 0, initialized: true, mode: "sequence" };
  receive("sync", queueState, { paused: false, currentTime: 24 });
  let notices = 0;
  player.audio.addEventListener("queuefull", () => { notices++; });

  assert.equal(player.playSong(second), true);
  assert.deepEqual(commands, [["playSong", { song: second }]]);
  assert.equal(player.current().id, first.id);
  receive("queuefull", null, { paused: false, currentTime: 24 });
  assert.equal(notices, 1);
  assert.equal(player.current().id, first.id);
  assert.equal(player.currentTime, 24);
  assert.equal(player.paused, false);
});

test("play-next feedback waits for the native verdict", () => {
  const { player, commands, receive } = setup();
  const queueState = { queue: [first], index: 0, initialized: true, mode: "sequence" };
  const audioState = { paused: false, currentTime: 24 };
  receive("sync", queueState, audioState);
  const notices = [];
  for (const event of ["nextadded", "nextcurrent", "nextunavailable", "queuefull"]) {
    player.audio.addEventListener(event, () => notices.push(event));
  }

  player.appendNext(second);
  assert.deepEqual(commands, [["appendNext", { song: second }]]);
  assert.deepEqual(notices, []);
  receive("queuefull", null, audioState);
  assert.deepEqual(notices, ["queuefull"]);
  player.appendNext(first);
  receive("nextcurrent", null, audioState);
  player.appendNext(second);
  receive("queue", { ...queueState, queue: [first, second] }, audioState);
  receive("nextadded", null, audioState);
  assert.deepEqual(notices, ["queuefull", "nextcurrent", "nextadded"]);
  assert.equal(player.current().id, first.id);
  assert.equal(player.currentTime, 24);
  assert.equal(player.queue[1].id, second.id);
});
