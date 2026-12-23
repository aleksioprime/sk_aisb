const el = id => document.getElementById(id);
el("home").href = "/" + location.search;
el("manual").href = "/menu.html" + location.search + "#dataset";
let offset = 0;
let version = 0;

async function api(url, body) {
  const response = await fetch("/api/review" + url, body === undefined ? {cache: "no-store"} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.status);
  return result;
}

function report(error) { el("status").textContent = error.message; }
function card(item) {
  const node = el("photo").content.firstElementChild.cloneNode(true);
  const find = selector => node.querySelector(selector);
  find("img").src = "/api/review/image?id=" + item.id;
  find(".zoom").onclick = () => {
    el("large").src = find("img").src;
    el("large").parentNode.showModal();
  };
  const reply = item.source === "manual" ? "Ручной снимок" : ({yes: "Ответ «Да»", no: "Ответ «Нет»"}[item.answer] || "Без ответа");
  find("small").textContent = new Date(item.created * 1000).toLocaleString("ru-RU") + " · " + reply;
  find("h2").textContent = labels[item.suggested];
  const d = item.details;
  find("p").textContent = [
    item.label === "skip" ? "Исключён" : item.label ? "Проверено · " + labels[item.label] : "",
    d.mode && ({detector: "Сортировал детектор", compare: "Сравнение · сортировал детектор", classifier: "Сортировал классификатор"})[d.mode],
    d.detector && modelResult("Детектор", d.detector, d.detectorConfidence, d.detectorMs),
    d.classifier && modelResult("Классификатор", d.classifier, d.confidence, d.classifierMs),
  ].filter(Boolean).join("\n");
  const select = find("select");
  select.add(new Option("Выберите класс", ""));
  addLabels(select);
  select.value = labels[item.label] ? item.label : item.answer === "no" ? "" : item.suggested;
  find("input").value = item.series;
  const save = async label => {
    if (!label) return select.focus();
    const buttons = node.querySelectorAll("button");
    buttons.forEach(b => b.disabled = true);
    try {
      await api("", {id: item.id, label, series: find("input").value});
      await refresh();
    } catch (error) {
      buttons.forEach(b => b.disabled = false);
      report(error);
    }
  };
  find(".primary").onclick = () => save(select.value);
  find(".skip").onclick = () => save("skip");
  return node;
}

async function refresh() {
  const ticket = ++version;
  const data = await api("?filter=" + el("filter").value + "&offset=" + offset);
  if (ticket !== version) return;
  if (!data.items.length && offset) {
    offset = Math.max(0, offset - 12);
    return refresh();
  }
  el("enabled").checked = data.enabled;
  el("enabled").disabled = false;
  el("storage").textContent = data.sizeMb + " МБ из 2 ГБ";
  el("status").textContent = data.error || "";
  el("prev").disabled = offset === 0;
  el("next").disabled = offset + 12 >= data.total;
  el("count").textContent = data.total ? (offset + 1) + "–" + (offset + data.items.length) + " из " + data.total : "Нет снимков";
  el("grid").replaceChildren(...data.items.map(card));
  el("counts").replaceChildren(...Object.entries(labels).map(([key, title]) => {
    const cell = document.createElement("div");
    const count = document.createElement("b");
    count.textContent = data.counts[key] || 0;
    cell.append(count, title);
    return cell;
  }));
  el("enqueue").disabled = !Object.keys(data.counts).length;
  el("archives").replaceChildren(...data.jobs.map(job => {
    const link = document.createElement("a");
    link.className = "nav";
    link.href = "/api/review/export?id=" + job.id;
    link.textContent = "Скачать ZIP · " + new Date(job.created * 1000).toLocaleString("ru-RU");
    return link;
  }));
}

el("enabled").onchange = async () => {
  el("enabled").disabled = true;
  try { await api("/config", {enabled: el("enabled").checked}); }
  catch (error) { el("enabled").checked = !el("enabled").checked; report(error); }
  finally { el("enabled").disabled = false; }
};
el("enqueue").onclick = async () => {
  el("enqueue").disabled = true;
  try {
    const job = await api("/jobs", {});
    await refresh();
    el("status").textContent = "Задание готово · снимков " + job.count;
  } catch (error) { el("enqueue").disabled = false; report(error); }
};
el("close").onclick = () => el("large").parentNode.close();
function showJobs(show) {
  el("jobs").hidden = !show;
  el("queue").hidden = show;
  el("photos").classList.toggle("active", !show);
  el("training").classList.toggle("active", show);
  refresh().catch(report);
}
el("photos").onclick = () => showJobs(false);
el("training").onclick = () => showJobs(true);
el("filter").onchange = el("refresh").onclick = () => { offset = 0; refresh().catch(report); };
el("prev").onclick = () => { offset -= 12; refresh().catch(report); };
el("next").onclick = () => { offset += 12; refresh().catch(report); };
refresh().catch(report);
