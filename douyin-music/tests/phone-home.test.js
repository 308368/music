import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const script = await readFile(new URL("../android/app/src/main/assets/phone-home.js", import.meta.url), "utf8");
const oldChart = { title: "2026年11月抖音热曲", source: "旧榜单", results: [{ id: "neko-1", title: "旧歌曲" }] };
const newChart = { title: "2026年12月抖音热曲", source: "新榜单", results: [{ id: "neko-2", title: "新歌曲" }] };

function setup() {
  const nodes = new Map(), requests = [], seeds = [], plays = [];
  function node(selector) {
    if (!nodes.has(selector)) nodes.set(selector, Object.assign(new EventTarget(), {
      innerHTML: "", textContent: "", hidden: false, disabled: selector === "#homePlayAll",
      classList: new Set(), getContext: () => null,
      click() { if (!this.disabled) this.dispatchEvent(new Event("click")); },
    }));
    return nodes.get(selector);
  }
  const refresh = node("#homeRefresh");
  refresh.classList.remove = refresh.classList.delete.bind(refresh.classList);
  const load = vm.runInNewContext(script + "\nloadPhoneHome;", {
    $(selector, parent) {
      if (selector === "#homeResults" && !node("#homeView").innerHTML.includes('id="homeResults"')) return null;
      if (selector === ".retry" && !parent.innerHTML.includes('class="retry"')) return null;
      return node(selector);
    },
    esc: String, icon: () => "", loadingState: String,
    errorState: (title, message) => `${title} ${message}<button class="retry"></button>`,
    bindList() {},
    API: { playlist(count, { refresh }) {
      return new Promise((resolve, reject) => requests.push({ count, refresh, resolve, reject }));
    } },
    Player: {
      seedQueue: tracks => seeds.push(tracks[0].id),
      playQueue: tracks => plays.push(tracks[0].id),
    },
  });
  return { load, node, requests, seeds, plays };
}

test("刷新时旧榜单仍可播放，超时或空结果保留旧榜单，成功后替换", async () => {
  const ui = setup();
  const firstLoad = ui.load();
  ui.requests[0].resolve(oldChart);
  await firstLoad;

  const refresh = ui.node("#homeRefresh"), play = ui.node("#homePlayAll");
  const outlet = ui.node("#homeResults"), status = ui.node("#homeStatus");
  const oldList = outlet.innerHTML;
  const timeout = ui.load(true);
  assert.equal(ui.requests[1].refresh, true);
  assert.equal(refresh.disabled, true);
  assert.equal(refresh.classList.has("is-busy"), true);
  assert.equal(outlet.innerHTML, oldList);
  assert.equal(ui.node("#homePlaylist").textContent, "旧榜单");
  play.click();
  assert.deepEqual(ui.plays, ["neko-1"]);
  ui.requests[1].reject(new Error("请求超时"));
  await timeout;
  assert.equal(status.textContent, "刷新失败，仍显示上次结果");
  assert.equal(refresh.disabled, false);
  assert.equal(refresh.classList.has("is-busy"), false);

  const empty = ui.load(true);
  ui.requests[2].resolve({ ...newChart, results: [] });
  await empty;
  assert.equal(outlet.innerHTML, oldList);
  assert.equal(ui.node("#homePeriod").textContent, "2026 年 11 月");
  assert.equal(ui.node("#homePlaylist").textContent, "旧榜单");
  assert.equal(play.disabled, false);
  assert.equal(status.textContent, "刷新失败，仍显示上次结果");

  const retained = ui.load(true);
  ui.requests[3].resolve({ ...newChart, refreshFailed: true });
  await retained;
  assert.equal(outlet.innerHTML, oldList);
  assert.equal(ui.node("#homePlaylist").textContent, "旧榜单");
  assert.equal(status.textContent, "刷新失败，仍显示上次结果");

  const success = ui.load(true);
  ui.requests[4].resolve(newChart);
  await success;
  assert.match(outlet.innerHTML, /新歌曲/);
  assert.doesNotMatch(outlet.innerHTML, /旧歌曲/);
  assert.equal(ui.node("#homePlaylist").textContent, "新榜单");
  assert.equal(status.textContent, "");
  assert.deepEqual(ui.seeds, ["neko-1", "neko-2"]);
  play.click();
  assert.deepEqual(ui.plays, ["neko-1", "neko-2"]);
});

test("首页没有榜单时提供重试，重试可显示后端保留的榜单", async () => {
  const ui = setup();
  const firstLoad = ui.load();
  ui.requests[0].resolve({ results: [], message: "暂时无法找到榜单" });
  await firstLoad;
  assert.match(ui.node("#homeResults").innerHTML, /暂无可播放的热曲/);
  assert.equal(ui.node("#homePlayAll").disabled, true);

  ui.node(".retry").click();
  assert.equal(ui.requests[1].refresh, true);
  ui.requests[1].resolve({ ...oldChart, refreshFailed: true });
  await new Promise(resolve => setImmediate(resolve));
  assert.match(ui.node("#homeResults").innerHTML, /旧歌曲/);
  assert.equal(ui.node("#homePlaylist").textContent, "旧榜单");
  assert.equal(ui.node("#homeStatus").textContent, "刷新失败，仍显示上次结果");
  assert.equal(ui.node("#homePlayAll").disabled, false);
});
