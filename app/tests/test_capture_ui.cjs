const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { test } = require("node:test");
const vm = require("node:vm");

const web = name => readFileSync(join(__dirname, "../web", name), "utf8");

test("Ручной сбор сохраняет ракурсы в одной серии и меняет номер по кнопке", async () => {
  const html = web("menu.html");
  const controls = {};
  for (const [, id] of html.matchAll(/\bid="([^"]+)"/g)) {
    controls[id] = {
      value: "", href: "", removeAttribute() {},
      add(option) { if (!this.value) this.value = option.value; },
      replaceChildren(...options) { this.selectedOptions = options; this.value = options[0].value; },
    };
  }
  const format = html.match(/<select id="format">([\s\S]*?)<\/select>/)[1];
  controls.format.value = format.match(/value="(\w+)" selected/)[1];
  assert.equal(controls.format.value, "cls");
  const posts = [];
  const first = {number: 7, series: "Предмет 007", shots: 0};
  const replies = [
    {active: true, item: first},
    {item: {...first, category: "plastic", shots: 1}},
    {item: {...first, category: "plastic", shots: 2}},
    {number: 8, series: "Предмет 008", shots: 0},
    {filename: "test.jpg"},
  ];
  const context = vm.createContext({
    document: {getElementById: id => controls[id]},
    location: {hash: "#dataset", search: ""},
    Option: class { constructor(text, value) { Object.assign(this, {text, value}); } },
    async fetch(path, {body}) {
      if (body) posts.push([path, JSON.parse(body)]);
      const data = body ? replies.shift() : {active: false, destinations: [{id: "local", name: "Память"}]};
      return {ok: true, json: async () => data};
    },
  });
  for (const name of ["labels.js", "menu.js"]) vm.runInContext(web(name), context);
  await new Promise(resolve => setImmediate(resolve));
  await controls.start.onclick();
  assert.equal(controls.series.value, first.series);
  assert.equal(controls["detector-inputs"].hidden, true);
  controls["cls-category"].value = "plastic";
  await controls.capture.onclick();
  assert.equal(controls["cls-category"].disabled, true);
  await controls.capture.onclick();
  assert.deepEqual(posts[1], ["/api/capture",
    {classification: true, category: "plastic", number: 7, series: first.series}]);
  assert.deepEqual(posts[2], posts[1]);
  const advance = controls["next-item"].onclick();
  assert.equal(controls["capture-controls"].disabled, true);
  await advance;
  assert.deepEqual(posts[3], ["/api/capture/next", {number: 7}]);
  assert.equal(controls.series.value, "Предмет 008");
  assert.equal(controls["cls-category"].value, "plastic");
  assert.equal(controls["cls-category"].disabled, false);
  controls.format.value = "detect";
  controls.format.onchange();
  assert.equal(controls["classifier-inputs"].hidden, true);
  controls.category.value = "background";
  await controls.capture.onclick();
  assert.deepEqual(posts[4], ["/api/capture", {destination: "local", category: "background"}]);
});
