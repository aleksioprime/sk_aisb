const labels = {
  paper: "Бумага", plastic: "Пластик", organic: "Органика", other: "Прочие отходы",
  empty: "Пустая площадка", hand: "Рука", multiple: "Несколько предметов",
};
function addLabels(select) {
  for (const [key, title] of Object.entries(labels)) select.add(new Option(title, key));
}
function modelResult(model, label, confidence, ms) {
  return [model, labels[label], confidence == null ? "" : Math.round(confidence * 100) + "%",
    ms == null ? "" : ms + " мс"].filter(Boolean).join(" · ");
}
