import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const script = await readFile(new URL("../android/app/src/main/assets/phone-search.js", import.meta.url), "utf8");

function setup() {
  const nodes = new Map(), requests = [], cancellations = [], timers = new Map();
  let nextTimer = 0, nextSearch = 0;
  function node(selector) {
    if (!nodes.has(selector)) nodes.set(selector, Object.assign(new EventTarget(), {
      value: "", innerHTML: "", textContent: "", maxLength: 80, hidden: selector === "#searchDetail",
      blur() {}, setAttribute() {}, classList: { remove() {} },
      append(child) { this.lastChild = child; },
      insertAdjacentHTML(position, html) { this.innerHTML += html; },
    }));
    return nodes.get(selector);
  }
  const searchByTitle = vm.runInNewContext(script + "\ninitPhoneSearch();", {
    window: new EventTarget(), AbortController, $: node, $$: () => [],
    document: { activeElement: null, createElement: () => ({}) },
    crypto: { randomUUID: () => "test-search-" + ++nextSearch },
    esc: String, icon: () => "", loadingState: String,
    errorState: (title, detail) => title + " " + detail,
    bindList() {}, listItem: song => song.title,
    setTimeout(callback) { timers.set(++nextTimer, callback); return nextTimer; },
    clearTimeout(timer) { timers.delete(timer); },
    API: { searchTyped(params, { signal }) {
      if (params.cancel) { cancellations.push(params.searchId); return Promise.resolve({}); }
      return new Promise((resolve, reject) => requests.push({ params, signal, reject,
        resolve(data) { resolve({ searchId: params.searchId, revision: 1, complete: true, ...data }); },
      }));
    } },
  });
  const input = node("#searchInput"), results = node("#phoneResults");
  return {
    node, input, results, requests, cancellations, searchByTitle,
    flush() {
      for (const [id, callback] of timers) { timers.delete(id); callback(); }
    },
    enter() { input.dispatchEvent(Object.assign(new Event("keydown"), { key: "Enter" })); },
    type(query) { input.value = query; input.dispatchEvent(new Event("input")); },
  };
}

const afterRender = () => new Promise(resolve => setImmediate(resolve));

test("从播放失败进入歌曲搜索会关闭详情、退出其他分类并立即提交歌名", async () => {
  const ui = setup();
  const types = ui.node(".search-types");
  types.closest = () => ({ dataset: { kind: "artist" } });
  types.dispatchEvent(new Event("click"));
  ui.type("旧歌手");
  ui.flush();
  assert.equal(ui.requests[0].params.type, "artist");

  ui.node("#searchDetail").hidden = false;
  ui.searchByTitle("  黑夜问白天 ");
  assert.equal(ui.node("#searchDetail").hidden, true);
  assert.equal(ui.requests[0].signal.aborted, true);
  assert.equal(ui.input.value, "黑夜问白天");
  assert.deepEqual({ ...ui.requests[1].params }, {
    q: "黑夜问白天", type: "song", limit: 50, progress: 1, searchId: "test-search-1", start: 1,
  });
  ui.flush();
  assert.equal(ui.requests.length, 2);
  ui.requests[1].resolve({ results: [{ title: "黑夜问白天 (Live)" }] });
  await afterRender();
  assert.match(ui.node(".list").innerHTML, /黑夜问白天 \(Live\)/);
});

test("歌曲搜索只提交上屏后的词，回车不会重复请求，过期结果不会覆盖新查询", async () => {
  const ui = setup();
  ui.input.dispatchEvent(new Event("compositionstart"));
  ui.type("hei");
  ui.enter();
  ui.flush();
  assert.equal(ui.requests.length, 0);
  ui.type("黑夜");
  ui.input.dispatchEvent(new Event("compositionend"));
  ui.type("黑夜");
  ui.enter();
  ui.flush();
  ui.enter();
  assert.deepEqual(ui.requests.map(r => r.params.q), ["黑夜"]);
  ui.type("黑夜问白天");
  assert.equal(ui.requests[0].signal.aborted, true);
  assert.deepEqual(ui.cancellations, [ui.requests[0].params.searchId]);
  ui.flush();
  ui.requests[1].resolve({ results: [{ title: "黑夜问白天" }], verificationPartial: true });
  await afterRender();
  ui.requests[0].resolve({ results: [] });
  await afterRender();
  assert.match(ui.node(".list").innerHTML, /黑夜问白天/);
  assert.match(ui.node(".search-progress").textContent, /仅显示已确认可播放的歌曲/);
});

test("先渲染可播歌曲，并在同一次搜索中补齐后续结果", async () => {
  const ui = setup();
  ui.type("黑夜");
  ui.flush();
  assert.equal(ui.requests[0].params.start, 1);
  ui.requests[0].resolve({ results: [{ title: "黑夜问白天" }], complete: false });
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, "黑夜问白天");
  assert.match(ui.node(".search-progress").textContent, /继续检查/);
  ui.flush();
  await afterRender();
  assert.equal(ui.requests[1].params.searchId, ui.requests[0].params.searchId);
  assert.equal(ui.requests[1].params.start, undefined);
  ui.requests[1].resolve({ results: [], complete: false, revision: 0 });
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, "黑夜问白天");
  ui.flush();
  await afterRender();
  ui.requests[2].resolve({ results: [{ title: "黑夜问白天" }, { title: "黑夜" }], revision: 2 });
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, "黑夜问白天黑夜");
  assert.equal(ui.node(".search-progress").textContent, "");
  ui.flush();
  assert.equal(ui.requests.length, 3);
  assert.deepEqual(ui.cancellations, []);
});

test("后续检查超时会保留可播结果并提供重试", async () => {
  const ui = setup();
  ui.type("黑夜");
  ui.flush();
  ui.requests[0].resolve({ results: [{ title: "黑夜问白天" }], complete: false });
  await afterRender();
  ui.flush();
  await afterRender();
  ui.requests[1].reject(new Error("请求超时"));
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, "黑夜问白天");
  assert.match(ui.node(".search-progress").textContent, /仍可播放/);
  assert.deepEqual(ui.cancellations, [ui.requests[0].params.searchId]);
  ui.node(".search-progress").lastChild.onclick();
  assert.equal(ui.requests[2].params.q, "黑夜");
  assert.notEqual(ui.requests[2].params.searchId, ui.requests[0].params.searchId);
});

test("重试期间保留原列表，并将新确认的歌曲补入列表", async () => {
  const ui = setup();
  const existing = { id: "neko-1", title: "原有版本" };
  const sameRecording = { id: "gd-netease-12", title: "原有版本", alternateIds: [existing.id] };
  const additional = { id: "neko-2", title: "新确认的版本" };
  ui.type("黑夜");
  ui.flush();
  ui.requests[0].resolve({ results: [existing], verificationPartial: true });
  await afterRender();
  const listMarkup = ui.results.innerHTML;
  assert.match(listMarkup, /class="list"/);

  ui.node(".search-progress").lastChild.onclick();
  assert.equal(ui.requests[1].params.start, 1);
  assert.notEqual(ui.requests[1].params.searchId, ui.requests[0].params.searchId);
  assert.equal(ui.results.innerHTML, listMarkup);
  assert.equal(ui.node(".list").innerHTML, existing.title);
  assert.match(ui.node(".search-progress").textContent, /正在重试/);

  ui.requests[1].resolve({ results: [], complete: false });
  await afterRender();
  assert.equal(ui.results.innerHTML, listMarkup);
  assert.equal(ui.node(".list").innerHTML, existing.title);

  ui.flush();
  await afterRender();
  ui.requests[2].resolve({ results: [sameRecording, additional], revision: 2 });
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, existing.title + additional.title);

  ui.type("另一首歌");
  assert.doesNotMatch(ui.results.innerHTML, /class="list"/);
  ui.flush();
  assert.equal(ui.requests[3].params.q, "另一首歌");
  const replacement = { id: "neko-3", title: "另一首歌" };
  ui.requests[3].resolve({ results: [replacement] });
  await afterRender();
  assert.equal(ui.node(".list").innerHTML, replacement.title);
});

test("重试没有返回旧歌曲或请求失败时，旧歌曲仍显示", async t => {
  for (const outcome of ["只找到新结果", "没有结果", "请求失败"]) {
    await t.test(outcome, async () => {
      const ui = setup();
      const existing = { id: "neko-1", title: "原有版本" };
      const additional = { id: "neko-2", title: "新确认的版本" };
      ui.type("黑夜");
      ui.flush();
      ui.requests[0].resolve({ results: [existing], verificationPartial: true });
      await afterRender();

      ui.node(".search-progress").lastChild.onclick();
      if (outcome === "请求失败") ui.requests[1].reject(new Error("请求超时"));
      else ui.requests[1].resolve({ results: outcome === "没有结果" ? [] : [additional] });
      await afterRender();

      assert.match(ui.results.innerHTML, /class="list"/);
      assert.equal(ui.node(".list").innerHTML,
        existing.title + (outcome === "只找到新结果" ? additional.title : ""));
      if (outcome === "没有结果") assert.match(ui.node(".search-progress").textContent, /未找到更多/);
      if (outcome === "请求失败") assert.match(ui.node(".search-progress").textContent, /仍可播放/);
    });
  }
});

test("歌曲搜索空结果区分无匹配、无可播音源和曲库故障，并能重试", async () => {
  const ui = setup();
  ui.type("没有的歌");
  ui.flush();
  ui.requests[0].resolve({ results: [] });
  await afterRender();
  assert.match(ui.results.innerHTML, /没有找到匹配的歌曲/);

  ui.type("黑夜问白天");
  ui.flush();
  ui.requests[1].resolve({ results: [], hadCandidates: true, verificationPartial: true,
    partial: true, sourceStatus: { neko: "ready", gd: "rate_limited" } });
  await afterRender();
  assert.match(ui.results.innerHTML, /尚未检查完/);
  assert.match(ui.results.innerHTML, /GD 音乐台请求过多/);
  ui.node(".retry").dispatchEvent(new Event("click"));
  assert.equal(ui.requests[2].params.q, "黑夜问白天");
  ui.requests[2].resolve({ results: [], hadCandidates: true });
  await afterRender();
  assert.match(ui.results.innerHTML, /都无法播放/);

  ui.type("别的歌");
  ui.flush();
  ui.requests[3].resolve({ results: [], partial: true, sourceStatus: { neko: "unreachable" } });
  await afterRender();
  assert.match(ui.results.innerHTML, /暂时无法搜索歌曲/);

  ui.type("下一首歌");
  ui.flush();
  ui.requests[4].resolve({ results: [], partial: true, sourceStatus: { neko: "ready", gd: "unreachable" } });
  await afterRender();
  assert.match(ui.results.innerHTML, /已查询的曲库暂无匹配.*请稍后重试/);
});
