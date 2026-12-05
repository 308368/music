import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import vm from "node:vm";

const script = await readFile(new URL("../android/app/src/main/assets/phone-player.js", import.meta.url), "utf8");

function setup({ animate = false, reducedMotion = false, skipAccepted = true } = {}) {
  const page = new EventTarget();
  const document = new EventTarget();
  const actions = [];
  const classes = new Set();
  const translation = new Map();
  const captured = new Set();
  const discClasses = new Set();
  const discTranslation = new Map();
  const animations = [];
  const subscribers = new Set();
  const timers = new Map();
  let nextTimer = 0;
  let selectedId = "one";
  const platter = Object.assign(new EventTarget(), { offsetWidth: 270 }, animate ? {
    animate(frames) {
      let finish, cancel;
      const finished = new Promise((resolve, reject) => { finish = resolve; cancel = reject; });
      animations.push({ frames, finish });
      return { finished, cancel: () => cancel(new Error("cancelled")) };
    },
  } : {});
  const header = { contains: target => target === header || target === headerButton };
  const deck = {
    clientWidth: 320,
    contains: target => target === deck || target === label || target === platter,
    classList: { add: name => discClasses.add(name), contains: name => discClasses.has(name), remove: (...names) => names.forEach(name => discClasses.delete(name)),
      toggle: (name, active) => active ? discClasses.add(name) : discClasses.delete(name) },
    style: { setProperty: (key, value) => discTranslation.set(key, value), removeProperty: key => discTranslation.delete(key) },
  };
  const label = { closest: () => label, style: { backgroundImage: 'url("cover.jpg")' },
    classList: { contains: name => name === "has-cover" } };
  const headerButton = { closest: () => headerButton };
  const seekControl = { closest: () => seekControl };
  const lyrics = { closest: () => null };
  header.closest = deck.closest = platter.closest = () => null;
  Object.assign(page, {
    clientWidth: 400,
    clientHeight: 680,
    classList: { add: name => classes.add(name), contains: name => classes.has(name), remove: name => classes.delete(name) },
    style: { setProperty: (key, value) => translation.set(key, value), removeProperty: key => translation.delete(key) },
    setPointerCapture: pointer => captured.add(pointer), hasPointerCapture: pointer => captured.has(pointer),
    releasePointerCapture: pointer => captured.delete(pointer),
  });
  let available = true;
  const context = vm.createContext({
    page, deck, document,
    $: selector => selector === ".record-header" ? header : selector === ".record-platter" ? platter : label,
    isAvailable: () => available,
    dismiss: () => actions.push("dismiss"),
    matchMedia: () => ({ matches: reducedMotion }),
    setTimeout(callback) { timers.set(++nextTimer, callback); return nextTimer; },
    clearTimeout: id => timers.delete(id),
    Player: {
      current: () => ({ id: selectedId }),
      on(callback) { subscribers.add(callback); return () => subscribers.delete(callback); },
      next() { actions.push("next"); return skipAccepted; },
      prev({ skipRestart }) {
        assert.equal(skipRestart, true);
        actions.push("previous");
        return skipAccepted;
      },
    },
  });
  const reset = vm.runInContext(script + "\nbindPhonePlayerGestures(page, deck, isAvailable, dismiss);", context);

  function dispatch(type, target, properties) {
    const event = Object.assign(new Event(type, { cancelable: true }), properties);
    Object.defineProperty(event, "target", { value: target });
    if (type === "pointerdown") document.dispatchEvent(event);
    return page.dispatchEvent(event);
  }
  function point(type, target, clientX, clientY, options = {}) {
    return dispatch(type, target, { clientX, clientY, pointerType: "touch", button: 0,
      isPrimary: true, pointerId: 5, ...options });
  }
  return { page, deck, header, label, headerButton, seekControl, lyrics, actions, translation, discTranslation, discClasses,
    animations, captured, reset, point, click: (target, detail = 1) => dispatch("click", target, { detail }),
    setAvailable: enabled => { available = enabled; },
    select(id) { selectedId = id; for (const callback of subscribers) callback(); },
    flushTimers() { for (const [id, callback] of timers) { timers.delete(id); callback(); } },
  };
}

const afterAnimation = () => new Promise(resolve => setImmediate(resolve));

test("downward pull follows the finger, snaps back when short and commits only on release", () => {
  const s = setup();
  s.point("pointerdown", s.header, 145, 58);
  s.point("pointermove", s.header, 148, 106);
  assert.equal(s.translation.get("--record-pull-distance"), "48px");
  s.point("pointerup", s.page, 148, 106);
  assert.equal(s.translation.size, 0);
  assert.deepEqual(s.actions, []);
  s.point("pointerdown", s.deck, 154, 212);
  s.point("pointermove", s.deck, 156, 328);
  assert.equal(s.translation.get("--record-pull-distance"), "116px");
  assert.deepEqual(s.actions, []);
  s.point("pointerup", s.page, 158, 339);
  assert.deepEqual(s.actions, ["dismiss"]);
  assert.equal(s.translation.get("--record-pull-distance"), "127px");
  s.reset();
  assert.equal(s.translation.size, 0);
});

test("horizontal disc swipes switch once and suppress the cover click; a normal cover tap passes", () => {
  const s = setup();
  s.point("pointerdown", s.label, 200, 245);
  s.point("pointermove", s.label, 178, 248);
  assert.equal(s.captured.has(5), true);
  s.point("lostpointercapture", s.label, 178, 248);
  s.point("pointerup", s.page, 96, 252);
  assert.deepEqual(s.actions, ["next"]);
  assert.equal(s.click(s.label), false);

  s.point("pointerdown", s.label, 144, 240);
  s.point("pointermove", s.label, 170, 244);
  s.point("pointerup", s.page, 237, 247);
  assert.deepEqual(s.actions, ["next", "previous"]);
  assert.equal(s.click(s.label, 0), true);

  s.point("pointerdown", s.label, 182, 241);
  s.point("pointerup", s.label, 184, 243);
  assert.equal(s.click(s.label), true);
  assert.deepEqual(s.actions, ["next", "previous"]);
});

test("short horizontal swipes follow the touch and return to centre without changing tracks", () => {
  const s = setup({ animate: true });
  s.point("pointerdown", s.deck, 160, 245);
  s.point("pointermove", s.deck, 123, 247);
  assert.equal(s.discTranslation.get("--record-swipe-x"), "-37px");
  assert.equal(s.discClasses.has("is-swipe-dragging"), true);
  s.point("pointerup", s.page, 123, 247);
  assert.equal(s.discTranslation.has("--record-swipe-x"), false);
  assert.equal(s.discClasses.has("is-swipe-dragging"), false);
  assert.deepEqual(s.actions, []);
  assert.equal(s.animations.length, 0);
});

test("successful swipes animate the platter in the travel direction and enter from the other side", async t => {
  for (const [offset, action] of [[-100, "next"], [100, "previous"]]) {
    await t.test(action, async () => {
      const s = setup({ animate: true });
      s.point("pointerdown", s.deck, 160, 245);
      s.point("pointermove", s.deck, 160 + offset, 245);
      s.point("pointerup", s.page, 160 + offset, 245);
      assert.deepEqual(s.actions, [action]);
      assert.equal(s.animations.length, 0);
      assert.equal(s.discTranslation.get("--record-swipe-cover"), 'url("cover.jpg")');

      s.label.style.backgroundImage = 'url("another-cover.jpg")';
      s.select("two");
      await afterAnimation();
      assert.equal(s.animations.length, 1);
      const [start, finish] = s.animations[0].frames;
      assert.equal(start.transform, `translateX(${offset}px)`);
      const exitOffset = Number.parseFloat(finish.transform.split("(")[1]);
      assert.equal(Math.sign(exitOffset), Math.sign(offset));
      assert.ok(Math.abs(exitOffset) > Math.abs(offset));
      assert.equal(s.discClasses.has("is-swipe-cover-locked"), true);

      s.animations[0].finish();
      await afterAnimation();
      assert.equal(s.animations.length, 2);
      const [enter, centre] = s.animations[1].frames;
      assert.equal(Number.parseFloat(enter.transform.split("(")[1]), -exitOffset);
      assert.match(centre.transform, /^translateX\(0(?:px)?\)$/);
      assert.equal(s.discClasses.has("is-swipe-cover-locked"), false);
      s.animations[1].finish();
      await afterAnimation();
      assert.equal(s.discTranslation.has("--record-swipe-x"), false);
    });
  }
});

test("an unavailable skip, native skip without a new selection, and reduced motion do not transition", () => {
  const rejected = setup({ animate: true, skipAccepted: false });
  const boundary = setup({ animate: true });
  const reduced = setup({ animate: true, reducedMotion: true });
  for (const s of [rejected, boundary, reduced]) {
    s.point("pointerdown", s.deck, 160, 245);
    s.point("pointermove", s.deck, 60, 245);
    s.point("pointerup", s.page, 60, 245);
    assert.deepEqual(s.actions, ["next"]);
    s.flushTimers();
    s.select("later-selection");
    assert.equal(s.animations.length, 0);
    assert.equal(s.discTranslation.has("--record-swipe-x"), false);
  }
});

test("lyric scrolling, controls, queue, multi-touch and pointer cancel do not trigger player gestures", () => {
  const s = setup();
  for (const target of [s.lyrics, s.seekControl, s.headerButton]) {
    s.point("pointerdown", target, 110, 105);
    s.point("pointermove", target, 105, 225);
    s.point("pointerup", target, 105, 230);
  }

  s.setAvailable(false);
  s.point("pointerdown", s.header, 110, 105);
  s.point("pointermove", s.header, 111, 225);
  s.point("pointerup", s.header, 111, 230);
  s.setAvailable(true);

  s.point("pointerdown", s.header, 110, 105);
  s.point("pointermove", s.header, 111, 225);
  s.point("pointerdown", s.lyrics, 180, 310, { isPrimary: false, pointerId: 6 });
  s.point("pointerup", s.page, 111, 230);
  assert.equal(s.translation.size, 0);

  s.point("pointerdown", s.deck, 210, 116);
  s.point("pointermove", s.deck, 111, 117);
  s.point("pointercancel", s.page, 111, 118);
  s.point("pointerup", s.page, 108, 119);
  assert.deepEqual(s.actions, []);
});
