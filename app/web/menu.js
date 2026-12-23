const el = id => document.getElementById(id);
const modelsVisible = location.hash !== "#dataset";
const captureVisible = location.hash !== "#model";
el("model-card").hidden = !modelsVisible;
el("capture-card").hidden = !captureVisible;
if (!captureVisible) {
  el("menu-title").textContent = "Выбор модели";
  el("finish").textContent = "Готово";
} else if (!modelsVisible) {
  el("menu-title").textContent = "Сбор датасета";
}

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
  return result;
}

function options(select, items) {
  select.replaceChildren(...items.map(item => new Option(item.name, item.id)));
}

for (const id of ["demo", "review"]) el(id).href += location.search;
addLabels(el("cls-category"));
const percent = () => { el("percent").textContent = el("threshold").value + "%"; };
el("threshold").oninput = percent;
let active;
function renderMode() {
  const mode = el("mode").value;
  const missing = mode !== "detector" && !el("classifier").value;
  el("cls-options").hidden = mode === "detector";
  el("apply").disabled = missing;
  el("mode-hint").textContent = missing ? "Добавьте файл .pt в ~/app/data/classifiers/ и откройте меню снова." : {
    detector: "Сортировка по рамкам детектора.",
    compare: "Сортирует детектор. Откройте демонстрацию, чтобы сравнить ответы на одном кадре.",
    classifier: "Материал выбирает классификатор. Для проверки руки работает детектор. Нужен снимок пустой площадки.",
  }[mode];
}
el("mode").onchange = renderMode;
function showModel(data) {
  active = data;
  options(el("model"), data.models);
  el("model").value = data.active || "";
  el("mode").value = data.mode;
  el("classifier").replaceChildren(...data.classifiers.map(name => new Option(name, name)));
  if (data.classifier && data.classifiers.includes(data.classifier)) el("classifier").value = data.classifier;
  el("threshold").value = Math.round(data.threshold * 100);
  percent();
  renderMode();
  el("model-status").textContent = data.warning || (data.active ?
    "Активный режим · " + el("mode").selectedOptions[0].text + " · " +
    [el("model").selectedOptions[0]?.text, data.mode !== "detector" && data.classifier].filter(Boolean).join(" / ")
    : "Модель загружается");
}

function renderFormat() {
  const cls = el("format").value === "cls";
  el("detector-inputs").hidden = cls;
  el("classifier-inputs").hidden = !cls;
  el("capture").disabled = !cls && !el("destination").value;
}
el("format").onchange = () => {
  el("photo-status").textContent = "";
  renderFormat();
};

let itemNumber;
function showItem(item) {
  itemNumber = item.number;
  el("series").value = item.series;
  if (item.category) el("cls-category").value = item.category;
  el("series").readOnly = el("cls-category").disabled = item.shots > 0;
  el("photo-status").textContent = item.shots
    ? `${item.series} · ${labels[item.category]} · Сохранено на проверку: ${item.shots}`
    : "";
}

function showMode({active, item}) {
  el("start").hidden = active;
  el("capture-controls").hidden = !active;
  el("review").hidden = active;
  if (active) {
    showItem(item);
    el("view").src = "/api/camera.mjpg";
  }
  else el("view").removeAttribute("src");
}

async function destinations() {
  const data = await request("/api/capture");
  const select = el("destination");
  const previous = select.value;
  options(select, data.destinations);
  if (previous) select.value = previous;
  if (!select.value && el("format").value === "detect") el("photo-status").textContent = "Выберите доступный носитель";
  renderFormat();
  return data;
}

function action(id, status, callback) {
  const button = el(id);
  button.onclick = async () => {
    const capture = status === "photo-status";
    if (capture) el("capture-controls").disabled = el("finish").disabled = true;
    button.disabled = true;
    try { await callback(); }
    catch (error) { el(status).textContent = error.message; }
    finally {
      button.disabled = false;
      if (capture) el("capture-controls").disabled = el("finish").disabled = false;
    }
  };
}

async function applyModel(rollback) {
  el("model-status").textContent = "Загрузка модели…";
  try {
    showModel(await request("/api/models", {
      id: rollback ? active.active : el("model").value, mode: rollback ? "detector" : el("mode").value,
      classifier: el("classifier").value || null, threshold: Number(el("threshold").value) / 100,
    }));
  }
  catch (error) {
    showModel(await request("/api/models"));
    el("model-status").textContent += `. Ошибка: ${error.message}`;
  }
}
action("apply", "model-status", () => applyModel(false));
action("rollback", "model-status", () => applyModel(true));
action("start", "photo-status", async () => {
  const data = await request("/api/capture/mode", {active: true});
  showMode(data);
  await destinations();
});
action("finish", captureVisible ? "photo-status" : "model-status", async () => {
  if (captureVisible) await request("/api/capture/mode", {active: false});
  location.assign("/" + location.search);
});
action("refresh", "photo-status", destinations);
action("next-item", "photo-status", async () => {
  showItem(await request("/api/capture/next", {number: itemNumber}));
});
el("destination").onchange = () => { el("capture").disabled = !el("destination").value; };
action("capture", "photo-status", async () => {
  if (el("format").value === "cls") {
    const saved = await request("/api/capture", {classification: true, category: el("cls-category").value,
      number: itemNumber, series: el("series").value});
    showItem(saved.item);
    return;
  }
  const result = await request("/api/capture", {
    category: el("category").value, destination: el("destination").value,
  });
  el("photo-status").textContent = `Сохранено: ${el("destination").selectedOptions[0].text} / ${result.filename}`;
});

if (modelsVisible) {
  request("/api/models").then(showModel).catch(error => { el("model-status").textContent = error.message; });
}
if (captureVisible) {
  el("start").disabled = true;
  destinations().then(showMode).catch(error => { el("photo-status").textContent = error.message; })
    .finally(() => { el("start").disabled = false; });
}
