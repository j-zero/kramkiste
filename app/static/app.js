// Small progressive enhancements; every page also works as a plain form.
"use strict";

// Ask before destructive actions.
document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (e) => {
    if (!confirm(form.dataset.confirm)) e.preventDefault();
  });
});

// Show that a slow request (photo upload, AI) is running.
document.querySelectorAll("form[data-busy]").forEach((form) => {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button");
    button.textContent = form.dataset.busy;
    setTimeout(() => (button.disabled = true), 0);
  });
});

// Shrink photos in the browser before upload: phones produce far larger files than needed.
const MAX_EDGE = 1600;
async function shrink(file) {
  if (!file.type.startsWith("image/")) return file;
  const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
  const scale = Math.min(1, MAX_EDGE / Math.max(bitmap.width, bitmap.height));
  if (scale === 1 && file.size < 800_000 && file.type === "image/jpeg") return file;
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85));
  return new File([blob], "photo.jpg", { type: "image/jpeg" });
}
document.querySelectorAll("input[type=file][data-shrink]").forEach((input) => {
  input.addEventListener("change", async () => {
    if (!input.files.length) return;
    try {
      const transfer = new DataTransfer();
      transfer.items.add(await shrink(input.files[0]));
      input.files = transfer.files;
    } catch {
      // Unsupported format or browser: upload the original, the server checks it anyway.
    }
  });
});

// Several photos in one form: every pick (camera or gallery) is added to the list, shown as
// thumbnails and submitted together with the form. A frozen thumbnail was already sent to the AI.
document.querySelectorAll("[data-multi]").forEach((box) => {
  const main = box.querySelector("input[name=photo]");
  const thumbs = box.querySelector(".thumbs");
  const label = box.querySelector(".add-label");
  const max = Number(box.dataset.max) || 6;
  let files = [];
  let frozen = [];
  const sync = () => {
    const transfer = new DataTransfer();
    files.forEach((f) => transfer.items.add(f));
    main.files = transfer.files;
    const cell = (url, remove) => {
      const fig = document.createElement("figure");
      const img = document.createElement("img");
      img.src = url;
      fig.append(img);
      if (remove) {
        const x = document.createElement("button");
        x.type = "button";
        x.className = "remove";
        x.textContent = "×";
        x.addEventListener("click", () => { remove(); sync(); });
        fig.append(x);
      }
      return fig;
    };
    thumbs.replaceChildren(
      ...frozen.map((url) => cell(url)),
      ...files.map((f) => cell(URL.createObjectURL(f), () => files.splice(files.indexOf(f), 1))),
    );
    label.textContent = files.length + frozen.length ? label.dataset.more : label.dataset.first;
  };
  box.querySelectorAll("input[type=file]").forEach((input) => {
    input.addEventListener("change", async () => {
      const picked = [...input.files];
      if (input !== main) input.value = "";
      for (const f of picked) {
        if (files.length + frozen.length >= max) break;
        try { files.push(await shrink(f)); } catch { files.push(f); }
      }
      sync();
    });
  });
  box.photos = () => files.slice();
  box.freeze = () => {
    frozen = frozen.concat(files.map((f) => URL.createObjectURL(f)));
    files = [];
    sync();
  };
});

// Compartment editor: a total, then one editable row per compartment. The rows are turned into the
// outline text ("Compartment 3: pot 10k; pot 20k") when the form is sent.
document.querySelectorAll("[data-comp-editor]").forEach((box) => {
  const rowsEl = box.querySelector(".comp-rows");
  const total = box.querySelector(".comp-total");
  const area = box.querySelector("textarea[name=contents]");
  const word = box.dataset.word;
  const start = Number(box.dataset.start) || 0;
  const numbered = (i) => `${word} ${i}`;
  const placeholder = box.closest("form")?.dataset.rowPlaceholder || "";
  const sync = () => { total.value = rowsEl.children.length || ""; };
  const addRow = (name = "", content = "") => {
    const row = document.createElement("div");
    row.className = "comp-row";
    row.innerHTML = '<input class="cname" aria-label="Name"><input class="ccontent" autocomplete="off"><button type="button" class="remove" aria-label="×">×</button>';
    row.querySelector(".cname").value = name;
    const c = row.querySelector(".ccontent");
    c.value = content;
    c.placeholder = box.dataset.placeholder || "";
    row.querySelector(".remove").addEventListener("click", () => { row.remove(); sync(); });
    rowsEl.append(row);
  };
  const rowsOf = () => [...rowsEl.children].map((r) => [r.querySelector(".cname").value.trim().replace(/:/g, " "), r.querySelector(".ccontent").value.trim()]);
  box.load = (text, count) => {
    const rows = [];
    for (const raw of (text || "").replace(/\t/g, "  ").split("\n")) {
      if (!raw.trim()) continue;
      const indent = raw.match(/^ */)[0].length;
      const line = raw.trim().replace(/^[-*•]\s*/, "");
      if (indent === 0 || !rows.length) {
        const i = line.indexOf(":");
        rows.push(i >= 0 ? [line.slice(0, i).trim(), line.slice(i + 1).trim()] : [line, ""]);
      } else {
        const last = rows[rows.length - 1];
        last[1] = last[1] ? `${last[1]}; ${line}` : line;
      }
    }
    const n = Number(count) || 0;
    rowsEl.replaceChildren();
    if (n > 0) {
      const byNumber = new Map();
      const others = [];
      for (const r of rows) {
        const m = r[0].match(/^\D*(\d+)$/);
        if (m && Number(m[1]) >= 1 && Number(m[1]) <= n && !byNumber.has(Number(m[1]))) byNumber.set(Number(m[1]), r);
        else others.push(r);
      }
      for (let i = 1; i <= n; i++) addRow(...(byNumber.get(i) || [numbered(start + i), ""]));
      others.forEach((r) => addRow(...r));
    } else {
      rows.forEach((r) => addRow(...r));
    }
    sync();
  };
  total.addEventListener("change", () => {
    const want = Math.max(0, Math.min(200, Number(total.value) || 0));
    while (rowsEl.children.length < want) addRow(numbered(start + rowsEl.children.length + 1));
    while (rowsEl.children.length > want) {
      const last = rowsEl.lastElementChild;
      if (last.querySelector(".ccontent").value.trim()) break;   // never silently drop a filled row
      last.remove();
    }
    sync();
  });
  box.querySelector(".comp-add").addEventListener("click", () => {
    addRow(numbered(start + rowsEl.children.length + 1));
    sync();
    rowsEl.lastElementChild.querySelector(".ccontent").focus();
  });
  box.closest("form").addEventListener("submit", () => {
    area.value = rowsOf().filter(([n, c]) => n || c).map(([n, c], i) => (c ? `${n || numbered(start + i + 1)}: ${c}` : n)).join("\n");
  });
  box.load(area.value, box.dataset.total);
});

// Pencil on a row: rename in place. Escape or Cancel goes back.
document.querySelectorAll(".row-wrap").forEach((wrap) => {
  const line = wrap.querySelector(".row-line");
  const form = wrap.querySelector("form.rename");
  const edit = wrap.querySelector(".icon-btn.edit");
  if (!form || !edit) return;
  const close = () => { form.hidden = true; line.hidden = false; };
  edit.addEventListener("click", () => {
    line.hidden = true;
    form.hidden = false;
    const input = form.querySelector("input");
    input.focus();
    input.select();
  });
  form.querySelector(".cancel").addEventListener("click", close);
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
});

// Show the quantity field only for things; boxes and places are not counted.
document.querySelectorAll("select[name=kind]").forEach((select) => {
  const sync = () => document.querySelectorAll("[data-for-things]").forEach((el) => (el.hidden = select.value !== "thing"));
  select.addEventListener("change", sync);
});

// The list of places and boxes is fetched once per page.
let storageCache = null;
const storageList = () => (storageCache ??= fetch("/api/storage").then((r) => (r.ok ? r.json() : [])).catch(() => []));

// Location picker: type a name or code, or choose from the list.
document.querySelectorAll(".picker").forEach((picker) => {
  const [idInput, textInput] = picker.querySelectorAll("input");
  const list = picker.querySelector(".picker-list");
  let timer;
  textInput.addEventListener("input", () => {
    idInput.value = "";
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = textInput.value.trim();
      if (q.length < 2) return list.classList.remove("open");
      const url = `/api/search?storage=${picker.dataset.storage}&q=${encodeURIComponent(q)}`;
      const hits = await (await fetch(url)).json();
      list.replaceChildren(...hits.map((hit) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = hit.name;
        if (hit.path) {
          const small = document.createElement("small");
          small.textContent = hit.path;
          button.append(small);
        }
        button.addEventListener("click", () => {
          idInput.value = hit.id;
          textInput.value = hit.path ? `${hit.path} › ${hit.name}` : hit.name;
          list.classList.remove("open");
        });
        return button;
      }));
      list.classList.toggle("open", hits.length > 0);
    }, 200);
  });
  document.addEventListener("click", (e) => {
    if (!picker.contains(e.target)) list.classList.remove("open");
  });

  // A button opens the chooser overlay: all places as full paths with a filter.
  const open = document.createElement("button");
  open.type = "button";
  open.className = "picker-open";
  open.textContent = picker.dataset.choose;
  open.addEventListener("click", () => chooseStorage(picker, (item) => {
    idInput.value = item ? item.id : "";
    textInput.value = item ? item.path : "";
  }));
  picker.append(open);
});

// Overlay to pick a place: flat list of paths (not a tree), filtered while typing.
let chooser = null;
async function chooseStorage(picker, done) {
  if (!chooser) {
    const dialog = document.createElement("dialog");
    dialog.className = "chooser";
    dialog.innerHTML = '<header><strong class="title"></strong><button type="button" class="close" aria-label="×">×</button></header>' +
      '<input type="search" class="filter" autocomplete="off"><div class="results"></div>';
    document.body.append(dialog);
    dialog.querySelector(".close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    chooser = dialog;
  }
  const dialog = chooser;
  const filter = dialog.querySelector(".filter");
  const results = dialog.querySelector(".results");
  dialog.querySelector(".title").textContent = picker.dataset.title;
  filter.placeholder = picker.dataset.filter;
  filter.value = "";
  const items = (await storageList()).slice().sort((x, y) => x.path.localeCompare(y.path));
  const pick = (item) => { dialog.close(); done(item); };
  const render = () => {
    const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    const shown = items.filter((it) => words.every((w) => it.path.toLowerCase().includes(w))).slice(0, 200);
    const rows = [];
    if (picker.dataset.top && !words.length) {
      const top = document.createElement("button");
      top.type = "button";
      top.className = "result top";
      top.textContent = picker.dataset.top;
      top.addEventListener("click", () => pick(null));
      rows.push(top);
    }
    for (const it of shown) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "result";
      const cut = it.path.lastIndexOf(" › ");
      const name = document.createElement("strong");
      name.textContent = it.icon + " " + it.name;
      button.append(name);
      if (cut >= 0) {
        const small = document.createElement("small");
        small.textContent = it.path.slice(0, cut);
        button.append(small);
      }
      button.addEventListener("click", () => pick(it));
      rows.push(button);
    }
    if (!rows.length) {
      const none = document.createElement("p");
      none.className = "muted";
      none.textContent = picker.dataset.empty;
      rows.push(none);
    }
    results.replaceChildren(...rows);
  };
  filter.oninput = render;
  render();
  dialog.showModal();
  filter.focus();
}

// "Describe it in your own words": the AI fills the form, the user corrects and saves.
const aiBox = document.getElementById("ai-box");
if (aiBox) {
  const button = document.getElementById("ai-button");
  const status = document.getElementById("ai-status");
  const form = document.getElementById("new-form");
  button.addEventListener("click", async () => {
    const body = new FormData();
    body.set("text", document.getElementById("ai-text").value);
    const widget = form.querySelector("[data-multi]");
    const sent = widget ? widget.photos() : [];
    sent.forEach((f) => body.append("photo", f));
    button.disabled = true;
    status.textContent = aiBox.dataset.working;
    try {
      const response = await fetch("/api/structure", { method: "POST", body });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      for (const key of ["name", "kind", "quantity", "description", "contents"]) {
        form.elements[key].value = data[key] ?? "";
      }
      const editor = form.querySelector("[data-comp-editor]");
      if (editor) editor.load(data.contents, data.compartments);
      if (data.contents || data.compartments) form.elements.contents.closest("details").open = true;
      if (data.photos && data.photos.length) {
        // Stored on the server already: attach them on save instead of uploading again.
        const pending = form.elements.pending_photo;
        pending.value = [pending.value, ...data.photos].filter(Boolean).join(",");
        widget.freeze();
      }
      status.textContent = "";
    } catch (err) {
      status.textContent = err.message || aiBox.dataset.failed;
    }
    button.disabled = false;
  });
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
