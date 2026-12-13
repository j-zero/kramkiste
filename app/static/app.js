// A form sent from a page that comes back to the same page (a tag or value removed, a quantity saved): it opens
// where it was, with the same sections open, never at the top. The section the form sat in stays where it was
// on the screen; without it, the old scroll position.
(() => {
  const KEY = "kk-keep-place";
  const keyOf = (d) => (d.querySelector("summary")?.textContent || "").replace(/[\d()·]/g, "").replace(/\s+/g, " ").trim();
  const selectorOf = (el) => el.tagName.toLowerCase() + [...el.classList].filter((c) => /^[\w-]+$/.test(c)).map((c) => "." + c).join("");
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (e.defaultPrevented || (form.getAttribute("method") || "get").toLowerCase() !== "post") return;
    // the section around the form: it is still there after the reload (the form itself may be gone)
    let box = form.parentElement;
    while (box && box !== document.body && !box.classList.length) box = box.parentElement;
    const sel = box && box !== document.body ? selectorOf(box) : "";
    const index = sel ? [...document.querySelectorAll(sel)].indexOf(box) : -1;
    sessionStorage.setItem(KEY, JSON.stringify({
      path: location.pathname, y: scrollY, sel, index, at: box && sel ? box.getBoundingClientRect().top : 0,
      open: [...document.querySelectorAll("details[open]")].map(keyOf), t: Date.now() }));
  });
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch { saved = null; }
  sessionStorage.removeItem(KEY);
  if (!saved || saved.path !== location.pathname || Date.now() - saved.t > 120000) return;
  document.querySelectorAll("details").forEach((d) => { if (saved.open.includes(keyOf(d))) d.open = true; });
  let placed = -1;
  const go = () => {
    const box = saved.sel ? document.querySelectorAll(saved.sel)[saved.index] : null;
    placed = box ? Math.max(0, box.getBoundingClientRect().top + scrollY - saved.at) : saved.y;
    scrollTo(0, placed);
  };
  go();
  setTimeout(go, 0);                                              // after the other scripts have laid out the page
  addEventListener("load", () => { if (Math.abs(scrollY - placed) < 4) go(); }, { once: true });   // pictures have their size now
})();

// A quantity in a row of objects: a number, a range (10-12) or about (ca. 10)
const QTY_PART = "(?:(?:ca\\.?|~|≈)\\s*)?\\d+(?:[.,]\\d+)?(?:\\s*[-–]\\s*\\d+(?:[.,]\\d+)?)?";
const QTY_TEXT = new RegExp(`^${QTY_PART}$`, "i");
// Units of the inventory (units page): those that take an SI prefix get the prefix menu behind the unit.
const SI_UNITS = JSON.parse(document.body.dataset.siUnits || "[]");
const SI_PREFIXES = ["p", "n", "µ", "m", "", "k", "M", "G"];
const reEscape = (t) => t.replace(/[.*+?^${}()|[\]\\/]/g, "\\$&");
const SPLIT_VALUE = new RegExp(`^([\\d.,/]+)\\s*([pnµmkMGT]?)(${SI_UNITS.map(reEscape).join("|") || "(?!)"})$`);
(() => {                               // the units as suggestions for every unit field
  const list = Object.assign(document.createElement("datalist"), { id: "known-units" });
  // [unit, spoken name]: the list shows "kΩ  Kiloohm", the field gets "kΩ"
  JSON.parse(document.body.dataset.units || "[]").forEach(([u, label]) => list.append(new Option(label || u, u)));
  document.body.append(list);
})();

// Tag field: the tags are chips with a small ×, a field next to them takes a new one (Enter or comma).
// The original input stays in the form as the hidden, comma separated value.
document.querySelectorAll("input[data-taginput]").forEach((store) => {
  const wrap = Object.assign(document.createElement("div"), { className: "taginput" });
  const entry = Object.assign(document.createElement("input"), { placeholder: store.dataset.new || "", autocomplete: "off", size: 12 });
  entry.setAttribute("list", "known-tags");
  const tags = () => [...wrap.querySelectorAll(".tag")].map((t) => t.dataset.value);
  const save = () => { store.value = tags().join(", "); };
  const add = (text) => {
    const value = text.trim().toLowerCase();
    if (!value || tags().includes(value)) return;
    const chip = Object.assign(document.createElement("span"), { className: "tag" });
    chip.dataset.value = value;
    const x = Object.assign(document.createElement("button"), { type: "button", className: "tag-x", textContent: "×", title: store.dataset.remove || "" });
    x.setAttribute("aria-label", `${store.dataset.remove || "×"} ${value}`);
    x.addEventListener("click", () => { chip.remove(); save(); entry.focus(); });
    chip.append(value, x);
    wrap.insertBefore(chip, entry);
  };
  const commit = () => { entry.value.split(",").forEach(add); entry.value = ""; save(); };
  const load = () => { wrap.querySelectorAll(".tag").forEach((t) => t.remove()); store.value.split(",").forEach(add); save(); };
  entry.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") { e.preventDefault(); commit(); }
    else if (e.key === "Backspace" && !entry.value && wrap.querySelector(".tag")) { [...wrap.querySelectorAll(".tag")].pop().remove(); save(); }
  });
  entry.addEventListener("blur", commit);
  entry.addEventListener("change", commit);          // a suggestion picked from the list
  store.addEventListener("tags-set", load);
  store.form?.addEventListener("submit", commit);
  wrap.append(entry);
  store.type = "hidden";
  store.after(wrap);
  load();
});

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

// Read a label: in the Android app its code scanner, in the browser a photo whose QR code is read.
// Call it from a click. Resolves to our code, "" if none was found, null if cancelled.
let labelFile = null;
function scanLabel() {
  if (window.KramkisteApp && KramkisteApp.scanCode) {
    return new Promise((resolve) => {
      window.kramkisteCode = (text) => { window.kramkisteCode = null; resolve(text == null ? null : codeFromQr(text)); };
      KramkisteApp.scanCode();
    });
  }
  if (!labelFile) {
    labelFile = Object.assign(document.createElement("input"), { type: "file", accept: "image/*", hidden: true });
    labelFile.capture = "environment";
    document.body.append(labelFile);
  }
  const file = labelFile;
  file.value = "";
  return new Promise((resolve) => {
    file.onchange = async () => resolve(file.files[0] ? codeFromQr(await readQr(file.files[0])) : null);
    file.oncancel = () => resolve(null);
    file.click();
  });
}
// A scan button: scanLabel, then use(code); no code found: the button's data-notfound.
const onLabel = (button, use) => button.addEventListener("click", async (e) => {
  e.preventDefault();
  const code = await scanLabel();
  if (code === null) return;
  if (code) use(code); else alert(button.dataset.notfound);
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
      for (const f of [...input.files].slice(0, 6)) {
        try { transfer.items.add(await shrink(f)); } catch { transfer.items.add(f); }
      }
      input.files = transfer.files;
    } catch {
      // Unsupported format or browser: upload the original, the server checks it anyway.
    }
  });
});

// QR codes in photos. The AI cannot decode them, so the browser does: BarcodeDetector where it exists,
// otherwise jsQR, loaded only when needed.
let jsQrLoading = null;
const loadJsQr = () => (window.jsQR ? Promise.resolve() : (jsQrLoading ??= new Promise((done) => {
  const script = document.createElement("script");
  script.src = "/static/vendor/jsQR.js";
  script.onload = done;
  script.onerror = done;
  document.head.append(script);
})));
async function readQr(file) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    for (const edge of [1400, 2600]) {          // a small code in a big photo needs more pixels
      const scale = Math.min(1, edge / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.round(bitmap.width * scale);
      canvas.height = Math.round(bitmap.height * scale);
      const g = canvas.getContext("2d", { willReadFrequently: true });
      g.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      if ("BarcodeDetector" in window) {
        try {
          const found = await new BarcodeDetector({ formats: ["qr_code"] }).detect(canvas);
          if (found[0]?.rawValue) return found[0].rawValue;
        } catch { /* fall through to jsQR */ }
      }
      await loadJsQr();
      if (window.jsQR) {
        const image = g.getImageData(0, 0, canvas.width, canvas.height);
        const result = jsQR(image.data, image.width, image.height);
        if (result) return result.data;
      }
      if (scale === 1) break;
    }
  } catch { /* not an image we can read */ }
  return "";
}
// kramkiste://INSTANCE/CODE, an old link ending in /c/CODE or a bare code -> the code, if it is ours
function codeFromQr(text) {
  const parts = (text || "").trim().replace(/\/+$/, "").split("/");
  const code = parts.pop();
  const instance = /^kramkiste:$/i.test(parts[0]) && parts.length === 3 ? parts[2] : "";
  // own ID or the ID of an old system this instance has taken over
  if (instance && !(document.body.dataset.instance || "").toUpperCase().split(",").includes(instance.toUpperCase())) return "";
  return /^[A-Za-z0-9]{3,12}$/.test(code || "") ? code.toUpperCase() : "";
}

// Several photos in one form: every pick (camera or gallery) is added to the list, shown as
// thumbnails and submitted together with the form. A frozen thumbnail was already sent to the AI.
document.querySelectorAll("[data-multi]").forEach((box) => {
  const main = box.querySelector("input[name=photo]");
  const thumbs = box.querySelector(".thumbs");
  const label = box.querySelector(".add-label");
  const max = Number(box.dataset.max) || 6;
  let files = [];
  let frozen = [];
  let preparing = 0;             // photos picked but still being made smaller: a packing box each
  const sync = () => {
    const transfer = new DataTransfer();
    files.forEach((f) => transfer.items.add(f));
    main.files = transfer.files;
    const cell = (url, remove, edit) => {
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
      if (edit) {
        const pen = document.createElement("button");
        pen.type = "button";
        pen.className = "edit";
        pen.textContent = "✎";
        pen.title = box.dataset.editLabel || "";
        pen.addEventListener("click", edit);
        fig.append(pen);
      }
      return fig;
    };
    const editFile = (f) => async () => {
      const change = await editPhoto(f).catch(() => null);
      if (!change || unchanged(change)) return;
      const done = await applyEdit(f, change).catch(() => null);
      if (done) { files[files.indexOf(f)] = done; sync(); }
    };
    thumbs.replaceChildren(
      ...frozen.map((url) => cell(url)),
      ...files.map((f) => cell(URL.createObjectURL(f), () => files.splice(files.indexOf(f), 1), editFile(f))),
      ...Array.from({ length: preparing }, () => Object.assign(document.createElement("figure"), { className: "preparing", innerHTML: PACKBOX })),
    );
    label.textContent = files.length + frozen.length ? label.dataset.more : label.dataset.first;
  };
  box.querySelectorAll("input[type=file]").forEach((input) => {
    input.addEventListener("change", async () => {
      const picked = [...input.files].slice(0, Math.max(0, max - files.length - frozen.length));
      if (input !== main) input.value = "";
      preparing = picked.length;
      sync();
      for (const f of picked) {
        let added = f;
        try { added = await shrink(f); } catch { /* keep the original */ }
        files.push(added);
        preparing--;
        sync();
        box.dispatchEvent(new CustomEvent("photo-added", { detail: added }));
      }
    });
  });
  box.photos = () => files.slice();
  box.freeze = () => {
    frozen = frozen.concat(files.map((f) => URL.createObjectURL(f)));
    files = [];
    sync();
  };
});

// Objects: one line per thing (quantity, name with suggestions of existing things, remove). Every object
// is a thing of its own; the lines are written to a hidden field as "5x name; name".
let thingNamesLoaded = false;
function loadThingNames() {
  if (thingNamesLoaded) return;
  thingNamesLoaded = true;
  fetch("/api/thing-names").then((r) => r.json()).then((names) => {
    const list = document.getElementById("thing-names");
    names.forEach((n) => { const o = document.createElement("option"); o.value = n; list.append(o); });
  }).catch(() => {});
}
function objectList(wrap, hidden, text, separator, addLabel) {
  const list = document.createElement("div");
  list.className = "objs";
  const add = document.createElement("button");
  add.type = "button";
  add.className = "obj-add";
  add.textContent = "+ " + addLabel;
  wrap.append(list, add);
  const serialize = () => {
    hidden.value = [...list.children].map((r) => {
      const q = r.querySelector(".oq").value.trim();
      const n = r.querySelector(".on").value.trim().replace(/[;:\n]/g, " ");
      return n ? (q && QTY_TEXT.test(q) && !/^(?:0+(?:[.,]0+)?)$/.test(q) ? `${q}x ${n}` : n) : "";
    }).filter(Boolean).join(separator);
    hidden.dispatchEvent(new Event("change"));
  };
  const addObj = (q = "", n = "") => {
    loadThingNames();
    const row = document.createElement("div");
    row.className = "obj";
    row.innerHTML = '<input class="on" list="thing-names" autocomplete="off" aria-label="Name"><input class="oq" autocomplete="off"><button type="button" class="remove" aria-label="×">×</button>';
    row.querySelector(".oq").placeholder = document.body.dataset.lQty || "";
    row.querySelector(".oq").setAttribute("aria-label", document.body.dataset.lQty || "");
    row.querySelector(".oq").value = q;
    row.querySelector(".on").value = n;
    row.addEventListener("input", serialize);
    row.querySelector(".remove").addEventListener("click", () => { row.remove(); serialize(); });
    list.append(row);
    return row;
  };
  const load = (value) => {
    list.replaceChildren();
    for (const part of (value || "").split(/[;\n]+/)) {
      const t = part.trim();
      if (!t) continue;
      const m = t.match(new RegExp(`^(${QTY_PART})\\s*(?:x|×|pcs\\.?|stk\\.?|stück)\\s+(.+)$`, "i"));
      addObj(m ? m[1] : "", m ? m[2] : t);
    }
    serialize();
  };
  add.addEventListener("click", () => { addObj().querySelector(".on").focus(); });
  // a thing that is in the inventory already: picked from a list instead of typed
  const existing = document.createElement("button");
  existing.type = "button";
  existing.className = "obj-add";
  existing.textContent = "+ " + (document.body.dataset.lExisting || "");
  existing.addEventListener("click", () => chooseThing((name) => { addObj("", name).querySelector(".oq").focus(); serialize(); },
                                                        { collection: wrap.closest("[data-collection]")?.dataset.collection || "" }));
  add.after(existing);
  load(text);
  return { load, serialize, list };
}
document.querySelectorAll("[data-objlist]").forEach((wrap) => {
  const area = wrap.querySelector("textarea");
  objectList(wrap, area, area.value, "\n", wrap.dataset.addLabel || "+");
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
    row.innerHTML = '<div class="comp-head"><input class="cname" aria-label="Name"><button type="button" class="remove" aria-label="×">×</button></div><div class="cobjs"></div><input type="hidden" class="ccontent">';
    row.querySelector(".cname").value = name;
    const hidden = row.querySelector(".ccontent");
    row._objs = objectList(row.querySelector(".cobjs"), hidden, content, "; ", box.dataset.placeholder || "+");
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
        // "Compartment 3 = label": row number 3 is named after its label
        const lab = line.match(/^\D*?(\d+)\s*=\s*([^:]+?)\s*(?::(.*))?$/);
        if (lab) rows.push(Object.assign([lab[2], (lab[3] || "").trim()], { number: Number(lab[1]) }));
        else rows.push(i >= 0 ? [line.slice(0, i).trim(), line.slice(i + 1).trim()] : [line, ""]);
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
        const number = r.number || (m ? Number(m[1]) : 0);
        if (number >= 1 && number <= n && !byNumber.has(number)) byNumber.set(number, r);
        else others.push(r);
      }
      for (let i = 1; i <= n; i++) addRow(...(byNumber.get(i) || [numbered(start + i), ""]));
      others.forEach((r) => addRow(...r));
    } else {
      rows.forEach((r) => addRow(...r));
    }
    sync();
  };
  total.addEventListener("input", () => {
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
    rowsEl.lastElementChild.querySelector(".cname").focus();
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
  // leaving the field saves (Cancel and Escape do not)
  let cancelling = false;
  form.querySelector(".cancel").addEventListener("pointerdown", () => { cancelling = true; });
  form.querySelector("input").addEventListener("blur", (e) => {
    const input = e.target;
    if (form.hidden || cancelling || (e.relatedTarget && form.contains(e.relatedTarget))) { cancelling = false; return; }
    if (!input.value.trim() || input.value.trim() === input.defaultValue.trim()) { close(); return; }
    form.requestSubmit();
  });
  let viaEnter = false;
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); viaEnter = e.key === "Enter"; });
  // Save without reloading, so the page stays where it is. Enter goes on to the next row's name.
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const input = form.querySelector("input");
    const before = input.defaultValue;
    const name = input.value.trim().replace(/\s+/g, " ");
    const next = viaEnter ? wrap.nextElementSibling : null;
    viaEnter = false;
    if (!name) return;
    try {
      const response = await fetch(form.action, { method: "POST", body: new FormData(form), headers: { "X-Fetch": "1" } });
      if (!response.ok) throw new Error(response.status);
    } catch (err) { form.submit(); return; }
    [...line.querySelectorAll("*")].filter((n) => !n.children.length && n.textContent.trim() === before).forEach((n) => { n.textContent = name; });
    input.value = input.defaultValue = name;
    close();
    const nextEdit = next && next.matches(".row-wrap") && next.querySelector(".icon-btn.edit");
    if (nextEdit) nextEdit.click(); else edit.focus();
  });
});

// Show the quantity field only for things; boxes and places are not counted.
document.querySelectorAll("select[name=kind]").forEach((select) => {
  const sync = () => document.querySelectorAll("[data-for-things]").forEach((el) => (el.hidden = select.value !== "thing"));
  select.addEventListener("change", sync);
});

// The list of places and boxes is fetched once per page.
let storageCache = null;
const storageList = () => (storageCache ??= fetch("/api/storage").then((r) => (r.ok ? r.json() : [])).catch(() => []));

// A picker that moves an item offers neither the item itself nor anything inside it.
const withoutSelf = (flat, exclude) => {
  if (!exclude) return flat;
  let cut = -1;
  return flat.filter((it) => {
    if (cut >= 0 && it.depth > cut) return false;
    cut = String(it.id) === String(exclude) ? it.depth : -1;
    return cut < 0;
  });
};
// A box of another collection chosen as the place: should the item go to that collection too, or stay in its
// own? The answer goes with the form (collection_choice: move / keep); places belong to no collection, no question.
// Resolves to false when the question was closed without an answer (nothing is taken then).
let colAsk = null;
function askCollection(picker, item) {
  const form = picker.closest("form");
  const setChoice = (value) => {
    if (!form) return;
    let input = form.elements.collection_choice;
    if (!input) {
      input = Object.assign(document.createElement("input"), { type: "hidden", name: "collection_choice" });
      form.append(input);
    }
    input.value = value;
  };
  const own = form?.elements.collection_id?.value || picker.closest("[data-own-collection]")?.dataset.ownCollection
    || document.body.dataset.currentCollection || "";
  if (!item || !item.collection_id || !own || String(item.collection_id) === String(own)) { setChoice(""); return Promise.resolve(true); }
  const L = document.body.dataset;
  let names = {};
  try { names = JSON.parse(L.collections || "{}"); } catch { /* names stay empty */ }
  const other = names[item.collection_id] || item.collection || "?";
  const mine = names[own] || "?";
  if (!colAsk) {
    colAsk = Object.assign(document.createElement("dialog"), { className: "chooser colask" });
    colAsk.innerHTML = '<header><strong class="title"></strong><button type="button" class="close" aria-label="×">×</button></header>'
      + '<p class="lead"></p><div class="actions"><button type="button" class="primary" data-v="move"></button><button type="button" data-v="keep"></button></div>';
    document.body.append(colAsk);
  }
  const dialog = colAsk;
  dialog.querySelector(".title").textContent = L.lColaskTitle;
  dialog.querySelector(".lead").textContent = L.lColaskLead.replace("{place}", item.name || item.path).replace("{other}", other).replace("{own}", mine);
  dialog.querySelector("[data-v=move]").textContent = L.lColaskMove.replace("{name}", other);
  dialog.querySelector("[data-v=keep]").textContent = L.lColaskKeep.replace("{name}", mine);
  return new Promise((resolve) => {
    let answered = false;
    const answer = (value) => { answered = true; setChoice(value); dialog.close(); resolve(true); };
    dialog.querySelector("[data-v=move]").onclick = () => answer("move");
    dialog.querySelector("[data-v=keep]").onclick = () => answer("keep");
    dialog.querySelector(".close").onclick = () => dialog.close();
    dialog.onclose = () => { if (!answered) resolve(false); };
    dialog.showModal();
  });
}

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
      let hits = await (await fetch(url)).json();
      if (picker.dataset.exclude) {
        const allowed = new Set(withoutSelf(await storageList(), picker.dataset.exclude).map((i) => String(i.id)));
        hits = hits.filter((hit) => allowed.has(String(hit.id)));
      }
      list.replaceChildren(...hits.map((hit) => {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = hit.name;
        if (hit.collection) button.append(" ", Object.assign(document.createElement("span"), { className: "pill other-col", textContent: hit.collection }));
        if (hit.path) {
          const small = document.createElement("small");
          small.textContent = hit.path;
          button.append(small);
        }
        button.addEventListener("click", async () => {
          list.classList.remove("open");
          if (!(await askCollection(picker, hit))) return;
          idInput.value = hit.id;
          textInput.value = hit.path ? `${hit.path} › ${hit.name}` : hit.name;
          picker.dispatchEvent(new CustomEvent("picked", { bubbles: true, detail: hit }));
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
  const remember = (id, path) => { if (picker.dataset.remember !== undefined && id) localStorage.setItem("kk-last-place", JSON.stringify({ id, path })); };
  const take = async (item) => {
    if (!(await askCollection(picker, item))) return false;
    idInput.value = item ? item.id : "";
    textInput.value = item ? item.path : "";
    remember(idInput.value, textInput.value);
    if (item) picker.dispatchEvent(new CustomEvent("picked", { bubbles: true, detail: item }));
    return true;
  };
  open.addEventListener("click", () => chooseStorage(picker, take));
  picker.append(open);
  // "Scan the box": the label of a box opens the chooser inside that box (compartments); no compartments: taken at once.
  if (picker.dataset.scan) {
    const scan = Object.assign(document.createElement("button"), { type: "button", className: "picker-scan", textContent: picker.dataset.scan });
    scan.dataset.notfound = picker.dataset.notfound;
    onLabel(scan, (code) => chooseStorage(picker, async (item) => {
      const form = picker.closest("form");
      if ((await take(item)) && item && picker.dataset.scanSubmit !== undefined && !form.hasAttribute("data-autosave")) form.requestSubmit();
    }, code));
    picker.append(scan);
  }
  if (picker.dataset.remember !== undefined) {
    // Fresh form without a place: start with the place used last (inventorying goes faster).
    if (!idInput.value && !textInput.value) {
      try {
        const last = JSON.parse(localStorage.getItem("kk-last-place") || "null");
        if (last) storageList().then((items) => {
          if (!idInput.value && items.some((i) => String(i.id) === String(last.id))) {
            idInput.value = last.id;
            textInput.value = last.path;
          }
        });
      } catch { /* ignore a broken entry */ }
    }
    picker.closest("form").addEventListener("submit", () => remember(idInput.value, textInput.value));
  }
});

// A label that is on no box yet, scanned in the place chooser: if the code is free, a small dialog makes the
// container (name, where it stands, compartments) and takes it as the place; with compartments the chooser
// opens inside it to pick one. A code in use elsewhere (a thing, another collection) is still refused.
let newBoxDialog = null;
async function offerNewBox(picker, code, done) {
  let free = false;
  try { free = (await (await fetch(`/api/code-free?code=${encodeURIComponent(code)}`)).json()).ok; } catch { /* refused below */ }
  if (!free) { alert(picker.dataset.nobox); return; }
  const L = document.body.dataset;
  if (!newBoxDialog) {
    newBoxDialog = Object.assign(document.createElement("dialog"), { className: "chooser newbox-dialog" });
    newBoxDialog.innerHTML = '<header><strong class="title"></strong><button type="button" class="close" aria-label="×">×</button></header>'
      + '<form class="stack"><p class="muted lead"></p><label><span class="l-name"></span><input name="name" autocomplete="off"></label>'
      + '<label><span class="l-where"></span><button type="button" class="where"></button></label>'
      + '<label><span class="l-slots"></span><input name="compartments" inputmode="numeric" pattern="[0-9]*" autocomplete="off" placeholder="0"></label>'
      + '<small class="error" hidden></small><div class="actions"><button class="primary"></button><button type="button" class="cancel"></button></div></form>';
    document.body.append(newBoxDialog);
    newBoxDialog.querySelectorAll(".close, .cancel").forEach((b) => b.addEventListener("click", () => newBoxDialog.close()));
  }
  const dialog = newBoxDialog;
  const form = dialog.querySelector("form");
  const where = dialog.querySelector(".where");
  const error = dialog.querySelector(".error");
  dialog.querySelector(".title").textContent = L.lNewboxTitle.replace("{code}", code);
  dialog.querySelector(".lead").textContent = L.lNewboxLead;
  dialog.querySelector(".l-name").textContent = L.lNewboxName;
  dialog.querySelector(".l-where").textContent = L.lNewboxWhere;
  dialog.querySelector(".l-slots").textContent = L.lNewboxSlots;
  dialog.querySelector(".primary").textContent = L.lNewboxCreate;
  dialog.querySelector(".cancel").textContent = L.lCancel;
  form.reset();
  form.elements.name.placeholder = `${L.lContainer} ${code}`;
  error.hidden = true;
  let whereId = "";
  where.textContent = L.lTop;
  where.onclick = () => chooseStorage(picker, (item) => {
    whereId = item ? item.id : "";
    where.textContent = item ? item.path : L.lTop;
  });
  form.onsubmit = async (e) => {
    e.preventDefault();
    const body = new FormData(form);
    body.append("code", code);
    body.append("parent_id", whereId);
    let answer = {};
    try { answer = await (await fetch("/api/newbox", { method: "POST", body })).json(); } catch { answer = { error: "?" }; }
    if (!answer.id) { error.textContent = answer.error || "?"; error.hidden = false; return; }
    dialog.close();
    storageCache = null;                     // the new box is in the list from now on
    if (answer.compartments) chooseStorage(picker, done, code);
    else done({ id: answer.id, path: answer.path });
  };
  dialog.showModal();
  form.elements.name.focus();
}

// Overlay to pick a place, level by level: building, room, shelf ... A level with only one choice is
// skipped. Typing a filter searches all places at once. Every row has a tick to take it right away.
let chooser = null;
async function chooseStorage(picker, done, code = "") {
  if (!chooser) {
    const dialog = document.createElement("dialog");
    dialog.className = "chooser";
    dialog.innerHTML = '<header><strong class="title"></strong><button type="button" class="close" aria-label="×">×</button></header>' +
      '<div class="crumbs-bar"></div><input type="search" class="filter" autocomplete="off"><div class="results"></div>';
    document.body.append(dialog);
    dialog.querySelector(".close").addEventListener("click", () => dialog.close());
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
    chooser = dialog;
  }
  const dialog = chooser;
  const filter = dialog.querySelector(".filter");
  const results = dialog.querySelector(".results");
  const bar = dialog.querySelector(".crumbs-bar");
  dialog.querySelector(".title").textContent = picker.dataset.title;
  filter.placeholder = picker.dataset.filter;
  filter.value = "";

  // tree from the flat, depth-ordered list
  const flat = withoutSelf(await storageList(), picker.dataset.exclude);
  const root = { id: "", name: picker.dataset.root, children: [], path: "" };
  const stack = [root];
  for (const it of flat) {
    const node = { ...it, children: [] };
    stack[it.depth].children.push(node);
    stack[it.depth + 1] = node;
    stack.length = it.depth + 2;
  }
  const trail = [root];            // root ... current node
  if (code) {                      // a scanned label: start inside that box
    const node = (function find(n) {
      if ((n.codes || []).includes(code)) return n;
      for (const k of n.children) { const f = find(k); if (f) return f; }
      return null;
    })(root);
    if (!node) { offerNewBox(picker, code, done); return; }
    if (!node.children.length) { done(node); return; }
    const chain = (function up(n, way) {
      if (n === node) return way;
      for (const k of n.children) { const f = up(k, [...way, k]); if (f) return f; }
      return null;
    })(root, []);
    trail.push(...chain);
  }
  const settle = () => {           // skip levels that offer no choice
    let node = trail[trail.length - 1];
    while (node.children.length === 1 && node.children[0].children.length) {
      node = node.children[0];
      trail.push(node);
    }
  };
  const pick = (item) => { dialog.close(); done(item); };
  const button = (cls, text, onClick) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = cls;
    b.textContent = text;
    b.addEventListener("click", onClick);
    return b;
  };
  const rowFor = (it, label) => {
    const main = document.createElement("button");
    main.type = "button";
    main.className = "result";
    const name = document.createElement("strong");
    name.innerHTML = it.icon; name.append(" " + it.name);
    if (it.codes && it.codes.length) {
      const code = document.createElement("code");
      code.className = "code-tag";
      code.textContent = it.codes[0];
      name.append(" ", code);
    }
    if (it.collection) name.append(" ", Object.assign(document.createElement("span"), { className: "pill other-col", textContent: it.collection }));
    main.append(name);
    if (label) {
      const small = document.createElement("small");
      small.textContent = label;
      main.append(small);
    }
    const wrap = document.createElement("div");
    wrap.className = "result-row";
    wrap.append(main);
    if (it.children && it.children.length) {
      const arrow = document.createElement("span");
      arrow.className = "arrow";
      arrow.textContent = "›";
      main.append(arrow);
      main.addEventListener("click", () => { trail.push(it); settle(); filter.value = ""; render(); });
      wrap.append(button("pick", "✓", () => pick(it)));
    } else {
      main.addEventListener("click", () => pick(it));
    }
    return wrap;
  };
  const render = () => {
    const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = [];
    bar.replaceChildren();
    if (words.length) {
      // a code (also scanned as a link) or its beginning finds the box; otherwise every word in the path
      const typed = (filter.value.trim().split("/").pop() || "").toUpperCase().replace(/[-\s]/g, "");
      const byCode = (x) => typed.length >= 2 && (x.codes || []).some((c) => c.startsWith(typed));
      const found = flat.filter((x) => byCode(x) || words.every((w) => x.path.toLowerCase().includes(w)));
      found.sort((a, b) => byCode(b) - byCode(a));
      for (const it of found.slice(0, 100)) {
        const cut = it.path.lastIndexOf(" › ");
        rows.push(rowFor({ ...it, children: [] }, cut >= 0 ? it.path.slice(0, cut) : ""));
      }
    } else {
      trail.forEach((node, i) => {
        if (i) bar.append(document.createTextNode(" › "));
        const last = i === trail.length - 1;
        const crumb = button("crumb" + (last ? " current" : ""), node.name, () => { trail.length = i + 1; render(); });
        crumb.disabled = last;
        bar.append(crumb);
      });
      const here = trail[trail.length - 1];
      if (here !== root) {
        rows.push(button("result here", "✓ " + picker.dataset.here + ": " + here.path, () => pick(here)));
      } else if (picker.dataset.top) {
        rows.push(button("result top", picker.dataset.top, () => pick(null)));
      }
      for (const child of here.children) rows.push(rowFor(child, child.children.length ? String(child.children.length) : ""));
    }
    if (!rows.length) {
      const none = document.createElement("p");
      none.className = "muted";
      none.textContent = picker.dataset.empty;
      rows.push(none);
    }
    results.replaceChildren(...rows);
  };
  if (!code) settle();
  filter.oninput = render;
  render();
  dialog.showModal();
  results.scrollTop = 0;
}

// A photo from the "AI assistant" button goes straight to the server, no extra click.
// Waiting: a little box being packed (a parcel drops in, the flaps close), in the overlay and as the
// placeholder of a photo that is still being prepared.
const PACKBOX = '<svg class="packbox" viewBox="0 0 64 64" aria-hidden="true">'
  + '<rect class="pb-item" x="25" y="4" width="14" height="12" rx="2"/>'
  + '<path class="pb-body" d="M10 30h44v28H10z"/><path class="pb-tape" d="M32 30v10"/>'
  + '<path class="pb-flap l" d="M10 30L-2 14"/><path class="pb-flap r" d="M54 30L66 14"/></svg>';
const busyOverlay = (text) => {
  const o = document.createElement("div");
  o.className = "busy-overlay";
  o.innerHTML = PACKBOX;
  o.append(Object.assign(document.createElement("span"), { textContent: text }));
  document.body.append(o);
};
// Links and forms that take a while (fact lookup, uploads): the same overlay while the next page loads.
document.querySelectorAll("a[data-wait]").forEach((a) =>
  a.addEventListener("click", (e) => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) busyOverlay(a.dataset.wait); }));
document.querySelectorAll("form[data-wait]").forEach((form) =>
  // after the other submit handlers: a check may still stop the form
  form.addEventListener("submit", (e) => setTimeout(() => {
    if (!e.defaultPrevented && !document.querySelector(".busy-overlay")) busyOverlay(form.dataset.wait);
  })));
// Back to a page from the browser cache: no overlay left over.
addEventListener("pageshow", (e) => { if (e.persisted) document.querySelectorAll(".busy-overlay").forEach((o) => o.remove()); });
document.querySelectorAll("form[data-auto-submit]").forEach((form) => {
  const input = form.querySelector("input[type=file]");
  input.addEventListener("change", async () => {
    if (!input.files.length) return;
    busyOverlay(form.dataset.busy || "…");
    if (form.hasAttribute("data-qr-redirect")) {
      // The photo shows a printed code: it goes along with the photo. The server opens the item if the
      // code is already used; a free code goes to the new draft and the photo stays its first one.
      const code = codeFromQr(await readQr(input.files[0]));
      if (code) {
        let field = form.elements.code;
        if (!field) {
          field = document.createElement("input");
          field.type = "hidden";
          field.name = "code";
          form.append(field);
        }
        if (!field.value) field.value = code;
      }
    }
    try {
      const transfer = new DataTransfer();
      for (const f of [...input.files].slice(0, 6)) {
        try { transfer.items.add(await shrink(f)); } catch { transfer.items.add(f); }
      }
      input.files = transfer.files;
    } catch { /* send the original */ }
    form.submit();
  });
});
// A photo added in the form may show the printed code: use it as the code of the new item.
document.querySelectorAll("form[data-qr-code]").forEach((form) => {
  const box = form.querySelector("[data-multi]");
  if (!box) return;
  box.addEventListener("photo-added", async (e) => {
    const code = codeFromQr(await readQr(e.detail));
    if (!code) return;
    let input = form.elements.code;
    if (!input) {
      input = document.createElement("input");
      input.type = "hidden";
      input.name = "code";
      form.append(input);
    }
    input.value = code;
    input.closest("details")?.setAttribute("open", "");
    let note = form.querySelector(".qr-note");
    if (!note) {
      note = document.createElement("p");
      note.className = "qr-note";
      box.after(note);
    }
    note.textContent = (form.dataset.qrFound || "").replace("{code}", code);
  });
});

// "Evaluate with AI" inside the form shows the same overlay.
document.querySelectorAll("button[data-busy-text]").forEach((b) =>
  b.closest("form").addEventListener("submit", (e) => { if (e.submitter === b) busyOverlay(b.dataset.busyText); }));

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});

// Pencil next to the title: rename the item itself. Leaving the field saves a changed name (no Save needed);
// Cancel and Escape throw the change away.
document.querySelectorAll(".title-edit").forEach((edit) => {
  const form = document.querySelector("form.title-rename");
  const title = edit.closest(".title");
  if (!form) return;
  const input = form.querySelector("input[name=name]");
  let done = false;
  const close = () => { done = true; input.value = input.defaultValue; form.hidden = true; title.hidden = false; };
  edit.addEventListener("click", () => { done = false; title.hidden = true; form.hidden = false; input.focus(); input.select(); });
  form.querySelector(".cancel").addEventListener("pointerdown", () => { done = true; });   // before the field loses focus
  form.querySelector(".cancel").addEventListener("click", close);
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  form.addEventListener("submit", () => { done = true; });
  input.addEventListener("blur", (e) => {
    if (done || form.hidden) return;
    if (e.relatedTarget && form.contains(e.relatedTarget)) return;         // Save or Cancel takes over
    if (!input.value.trim() || input.value.trim() === input.defaultValue.trim()) { close(); return; }
    form.requestSubmit();
  });
});

// Filter on a list: the words typed and the tags tapped. Only tags of entries that are still listed are offered,
// so the chips always lead somewhere.
(() => {
  const items = [...document.querySelectorAll(".thing-item")];
  const field = document.getElementById("thing-filter");
  const bar = document.querySelector("[data-tagfilter]");
  const kindBar = document.querySelector("[data-kindfilter]");
  const valueBar = document.querySelector("[data-valuefilter]");
  if (!items.length || (!field && !bar && !kindBar && !valueBar)) return;
  // values of the chosen template: tick some; within one field any of them, across fields all
  const pickedValues = new Map();
  const propsOf = (el) => (el._props ??= el.dataset.props ? JSON.parse(el.dataset.props) : {});
  const valuesFit = (el, except) => [...pickedValues].every(([name, set]) => name === except || !set.size || set.has(propsOf(el)[name]));
  const picked = new Set(bar && bar.dataset.selected ? [bar.dataset.selected] : []);
  // check buttons for things, containers, places: none ticked shows everything
  const kindButtons = kindBar ? [...kindBar.querySelectorAll("[data-kind]")] : [];
  if (kindBar) kindBar.hidden = kindButtons.length < 2;
  const kinds = () => new Set(kindButtons.filter((b) => b.classList.contains("on")).map((b) => b.dataset.kind));
  const tagsOf = (el) => (el.dataset.tags ? el.dataset.tags.split("|") : []);
  const apply = () => {
    const words = (field ? field.value : "").toLowerCase().split(/\s+/).filter(Boolean);
    const counts = new Map();
    const wanted = kinds();
    items.forEach((el) => {
      const tags = tagsOf(el);
      el._base = words.every((w) => el.dataset.text.includes(w)) && [...picked].every((t) => tags.includes(t))
        && (!wanted.size || wanted.has(el.dataset.kind));
      el.hidden = !(el._base && valuesFit(el));
      if (!el.hidden) tags.forEach((t) => counts.set(t, (counts.get(t) || 0) + 1));
    });
    if (valueBar) {
      const names = JSON.parse(valueBar.dataset.fields || "[]");
      items.forEach((el) => Object.keys(propsOf(el)).forEach((n) => { if (!names.includes(n)) names.push(n); }));
      valueBar.replaceChildren(...names.map((name) => {
        // what is left for this field when all other ticks apply
        const seen = new Map();
        items.forEach((el) => { const v = propsOf(el)[name]; if (v && el._base && valuesFit(el, name)) seen.set(v, (seen.get(v) || 0) + 1); });
        const mine = pickedValues.get(name) || new Set();
        const values = [...new Set([...mine, ...seen.keys()])].sort((x, y) => x.localeCompare(y, undefined, { numeric: true }));
        if (!values.length) return "";
        const row = Object.assign(document.createElement("div"), { className: "chips" });
        row.append(Object.assign(document.createElement("span"), { className: "muted", textContent: name }));
        values.forEach((v) => {
          const chip = Object.assign(document.createElement("button"), { type: "button", className: `tag check${mine.has(v) ? " on" : ""}` });
          chip.append(v, Object.assign(document.createElement("small"), { textContent: ` ${seen.get(v) || 0}` }));
          chip.setAttribute("aria-pressed", String(mine.has(v)));
          chip.addEventListener("click", () => {
            const set = pickedValues.get(name) || new Set();
            if (set.has(v)) set.delete(v); else set.add(v);
            pickedValues.set(name, set);
            apply();
          });
          row.append(chip);
        });
        return row;
      }).filter(Boolean));
    }
    if (!bar) return;
    const shown = [...new Set([...picked, ...counts.keys()])].sort((x, y) => (counts.get(y) || 0) - (counts.get(x) || 0) || x.localeCompare(y));
    bar.replaceChildren(...shown.map((t) => {
      const chip = Object.assign(document.createElement("button"), { type: "button", className: `tag${picked.has(t) ? " on" : ""}` });
      chip.append(t, Object.assign(document.createElement("small"), { textContent: ` ${counts.get(t) || 0}` }));
      chip.setAttribute("aria-pressed", String(picked.has(t)));
      chip.addEventListener("click", () => { if (picked.has(t)) picked.delete(t); else picked.add(t); apply(); });
      return chip;
    }));
    bar.hidden = !shown.length;
  };
  field?.addEventListener("input", apply);
  kindButtons.forEach((b) => b.addEventListener("click", () => {
    b.setAttribute("aria-pressed", String(b.classList.toggle("on")));
    apply();
  }));
  apply();
})();

// A quantity one step up or down: a number, a range ("10-12": both ends move) or about ("ca. 10");
// text after it ("100 Stk") stays.
function shiftQuantity(text, step) {
  const m = String(text).trim().match(/^((?:ca\.?|~|≈)\s*)?(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(\d+(?:[.,]\d+)?))?(.*)$/i);
  const fix = (x) => String(Math.round(Math.max(0, x) * 1000) / 1000);
  if (!m) return fix(step);
  const low = parseFloat(m[2].replace(",", ".")) + step;
  const rest = m[4] || "";
  if (!m[3]) return (m[1] || "") + fix(low) + rest;
  const high = parseFloat(m[3].replace(",", ".")) + step;
  return (m[1] || "") + (fix(low) === fix(high) ? fix(low) : `${fix(low)}-${fix(high)}`) + rest;
}

// The quantity field of the new and edit forms: − and + around it, as on a thing's page
document.querySelectorAll("[data-qty-stepper]").forEach((box) => {
  const input = box.querySelector("input");
  box.querySelectorAll("[data-qty-step]").forEach((b) => b.addEventListener("click", () => {
    input.value = shiftQuantity(input.value, Number(b.dataset.qtyStep));
    input.dispatchEvent(new Event("input", { bubbles: true }));
    input.dispatchEvent(new Event("change", { bubbles: true }));     // a form that saves itself saves it
  }));
});

// Stepper: the middle shows the total; - and + change it by one, typing sets it. Taps are collected
// for a moment and saved together.
document.querySelectorAll("[data-stepper]").forEach((form) => {
  const input = form.elements.value;
  const place = form.elements.place;
  let timer;
  const save = () => { clearTimeout(timer); timer = setTimeout(() => form.requestSubmit(), 700); };
  form.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
    input.value = shiftQuantity(input.value, Number(b.dataset.step));
    save();
  }));
  input.addEventListener("change", save);
  place?.addEventListener("change", () => {
    const o = place.selectedOptions[0];
    input.value = o.dataset.num || "0";
    form.querySelector(".unit").textContent = o.dataset.unit || "";
  });
});

// Value templates: pick a template, get one field per value with suggestions; the filled ones are sent as lines.
document.querySelectorAll("[data-tplbox]").forEach((box, n) => {
  const data = JSON.parse(box.dataset.templates);
  const select = box.querySelector("select");
  const wrap = box.querySelector(".tpl-fields");
  const hidden = box.querySelector("input[type=hidden]");
  const inputs = [];
  const serialize = () => { box.querySelector("input[name=tplname]").value = select.selectedOptions[0]?.textContent || ""; hidden.value = inputs.filter(([, i]) => i.value.trim()).map(([name, i]) => `${name}: ${i.value.trim()}`).join("\n"); };
  const rebuild = () => {
    wrap.replaceChildren();
    inputs.length = 0;
    hidden.value = "";
    const template = data.find((t) => String(t.id) === select.value);
    if (!template) return;
    template.fields.forEach((f, i) => {
      const label = document.createElement("label");
      label.textContent = f.name;
      const input = document.createElement("input");
      input.autocomplete = "off";
      input.setAttribute("list", `tpl-${n}-${i}`);
      const list = document.createElement("datalist");
      list.id = `tpl-${n}-${i}`;
      (f.shown || f.options.map((o) => unitValue(o, (f.unit || "").trim()))).filter(Boolean).forEach((o) => { const opt = document.createElement("option"); opt.value = o; list.append(opt); });
      input.addEventListener("input", serialize);
      const chips = document.createElement("div");
      chips.className = "chips";
      const unit = (f.unit || "").trim();
      const withUnit = (v) => unitValue(v, unit);
      // Always possible: a value of your own that is not among the suggestions (it is remembered as one).
      input.placeholder = (box.dataset.own || "") + (unit ? ` (${unit})` : "");
      if (f.free === false && f.options.length) input.hidden = true;        // only the suggestions can be chosen
      if (unit) input.addEventListener("change", () => { input.value = withUnit(input.value.trim()); serialize(); });
      (f.shown || f.options.map(withUnit)).filter(Boolean).forEach((o) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "tag";
        chip.textContent = o;
        chip.addEventListener("click", () => { input.value = input.value === o ? "" : o; serialize(); chips.querySelectorAll(".tag").forEach((c) => c.classList.toggle("on", c.textContent === input.value)); });
        chips.append(chip);
      });
      input.addEventListener("input", () => chips.querySelectorAll(".tag").forEach((c) => c.classList.toggle("on", c.textContent === input.value)));
      label.append(input, chips, list);
      wrap.append(label);
      inputs.push([f.name, input]);
      const current = (JSON.parse(box.dataset.current || "{}"))[f.name];
      if (current) { input.value = current; input.dispatchEvent(new Event("input")); }
    });
    serialize();
  };
  // What a new item made from the template starts with: kind, description, tags, compartments and contents.
  const fillForm = () => {
    const template = data.find((t) => String(t.id) === select.value);
    const form = box.closest("form");
    if (!template || !form || form.id !== "new-form") return;
    const d = template.data || {};
    const kind = form.elements.kind;
    if (kind && d.kind && kind.value.split(":")[0] !== d.kind) { kind.value = d.kind; kind.dispatchEvent(new Event("change", { bubbles: true })); }
    if (d.description && !form.elements.description.value.trim()) form.elements.description.value = d.description;
    if (d.tags && form.elements.tags && !form.elements.tags.value.trim()) { form.elements.tags.value = d.tags; form.elements.tags.dispatchEvent(new Event("tags-set")); }
    const editor = form.querySelector("[data-comp-editor]");
    if (editor && editor.load && (d.contents || d.compartments)) {
      editor.load(d.contents || "", d.compartments || 0);
      editor.closest("details")?.setAttribute("open", "");
    }
  };
  select.addEventListener("change", () => { rebuild(); fillForm(); });
  if (select.value) { rebuild(); if (box.dataset.apply !== undefined) fillForm(); }
});

// "Template" next to an add field: one dialog for the whole page, it adds into the place that was tapped.
document.querySelectorAll("[data-tpl-add]").forEach((button) => button.addEventListener("click", () => {
  const dialog = document.getElementById("tpl-add");
  const form = dialog.querySelector("form");
  form.action = `/i/${button.dataset.tplAdd}/addobject`;
  // "Copy with other values": the dialog starts with the template and values of the thing that was tapped.
  const box = form.querySelector("[data-tplbox]");
  const copy = button.dataset.tplCopy ? JSON.parse(button.dataset.tplCopy) : null;
  if (box && (copy || box.dataset.copied)) {
    box.dataset.current = JSON.stringify(copy ? copy.values : {});
    box.dataset.copied = copy ? "1" : "";
    const select = box.querySelector("select[name=tplid]");
    if (copy) select.value = String(copy.tpl);
    select.dispatchEvent(new Event("change"));
  }
  dialog.querySelector("h2 small").textContent = button.dataset.tplTitle || "";
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.showModal();
}));

// The suggestions of existing things are loaded once a page has a field that uses them.
if (document.querySelector("input[list=thing-names]")) loadThingNames();

// Quick +/- in lists: change the quantity without leaving the page.
document.querySelectorAll("form[data-quick]").forEach((form) => form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = new FormData(form);
  body.set("direction", e.submitter?.value || "+");
  let data;
  try { data = await (await fetch(form.action, { method: "POST", body, headers: { "X-Fetch": "1" } })).json(); } catch { location.reload(); return; }
  if (data.error) { alert(data.error); return; }
  const scope = form.closest(".it") || form.closest(".row-line");
  let pill = scope.querySelector(".pill:not(.draft)");
  if (!pill) {
    pill = document.createElement("span");
    pill.className = "pill";
    const strong = scope.querySelector("strong");
    if (strong) strong.after(" ", pill); else scope.querySelector("a").append(" ", pill);
  }
  pill.textContent = data.quantity;
}));

// "Photograph label" next to the code field: the code of the label goes into the field.
document.querySelectorAll("[data-code-scan]").forEach((button) => {
  const input = button.closest("label, form").querySelector("input[name=code]");
  onLabel(button, (code) => { input.value = code; input.dispatchEvent(new Event("change")); });
});

// Value rows: one row per value with name, value(s) and an optional unit instead of typing "Name: value" lines.
// Mode "fields" (templates): the middle holds suggestions as chips, the line is "Name [unit]: a | b".
// Mode "values" (new item): the middle is the value, the line is "Name: value unit".
document.querySelectorAll("[data-valrows]").forEach((box) => {
  const area = box.querySelector("textarea");
  const fields = box.dataset.valrows === "fields";
  const rows = document.createElement("div");
  rows.className = "valrows-list";
  const el = (tag, cls, props = {}) => Object.assign(document.createElement(tag), { className: cls || "" }, props);
  const serialize = () => {
    area.value = [...rows.children].map((r) => {
      const name = r.querySelector(".vname").value.trim().replace(/[:\[\]!]/g, " ").trim();
      const unit = r.querySelector(".vunit").value.trim().replace(/[\[\]|:]/g, "");
      if (!name) return "";
      if (fields) {
        const options = [...r.querySelectorAll(".chips .tag")].map((c) => c.dataset.value);
        const free = options.length && r.querySelector(".vfree input").checked;
        return `${name}${unit ? ` [${unit}]` : ""}${options.length ? `: ${options.join(" | ")}${free ? " | …" : ""}` : ""}`;
      }
      const value = r.querySelector(".vvalue").value.trim();
      const prefix = r.querySelector(".vprefix:not([hidden])")?.value || "";
      if (value && prefix && SI_UNITS.includes(unit) && /^[\d.,/]+$/.test(value)) return `${name}: ${value} ${prefix}${unit}`;
      return value ? `${name}: ${value}${unit && !value.endsWith(unit) ? ` ${unit}` : ""}` : "";
    }).filter(Boolean).join("\n");
  };
  const addRow = (name = "", values = [], unit = "", free = false) => {
    const row = el("div", "valrow");
    const nameInput = el("input", "vname", { placeholder: box.dataset.lName, value: name, autocomplete: "off" });
    nameInput.setAttribute("list", "known-props");
    const middle = el("div", "vmiddle");
    const valueInput = el("input", "vvalue", { placeholder: box.dataset.lValue, autocomplete: "off" });
    if (fields) {
      const chips = el("div", "chips");
      const addChip = (text) => {
        let value = text.trim().replace(/[|]/g, "");
        if (["(null)", "null", "(leer)", "(empty)"].includes(value.toLowerCase())) value = "∅";
        if (value === "…" || value === "...") { const box2 = row.querySelector(".vfree input"); if (box2) box2.checked = true; return; }
        if (!value || [...chips.children].some((c) => c.dataset.value === value)) return;
        const chip = el("button", "tag", { type: "button", textContent: `${value} ×`, title: box.dataset.lRemove });
        chip.dataset.value = value;
        chip.addEventListener("click", () => { chip.remove(); serialize(); });
        chips.append(chip);
      };
      values.forEach(addChip);
      const commit = () => { valueInput.value.split("|").forEach(addChip); valueInput.value = ""; serialize(); };
      valueInput.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === "|") { e.preventDefault(); commit(); } });
      valueInput.addEventListener("blur", commit);
      middle.append(chips, valueInput);
    } else {
      valueInput.value = values[0] || "";
      middle.append(valueInput);
    }
    let prefixValue = "";
    if (!fields) {                     // "10 kΩ" becomes 10 | k | Ω, so the prefix can be chosen from the menu
      const m = (values[0] || "").match(SPLIT_VALUE);
      if (m && !unit) { valueInput.value = m[1]; prefixValue = m[2]; unit = m[3]; }
    }
    const unitInput = el("input", "vunit", { placeholder: box.dataset.lUnit, value: unit, autocomplete: "off" });
    unitInput.setAttribute("list", "known-units");
    const prefixSelect = el("select", "vprefix", { title: box.dataset.lPrefix || "" });
    SI_PREFIXES.forEach((p) => prefixSelect.append(new Option(p ? `${p}…` : "–", p)));
    prefixSelect.value = prefixValue;
    const syncPrefix = () => { prefixSelect.hidden = fields || !SI_UNITS.includes(unitInput.value.trim()); };
    unitInput.addEventListener("input", syncPrefix);
    syncPrefix();
    const remove = el("button", "icon-btn del", { type: "button", textContent: "×", title: box.dataset.lRemove });
    remove.addEventListener("click", () => { row.remove(); serialize(); });
    if (fields) {
      const label = el("label", "vfree check", { title: box.dataset.lFreeHelp || "" });
      label.append(el("input", "", { type: "checkbox", checked: free }), ` ${box.dataset.lFree || ""}`);
      row.append(nameInput, middle, unitInput, label, remove);
      row.classList.add("with-free");
    } else { row.append(nameInput, middle, unitInput, prefixSelect, remove); row.classList.add("with-prefix"); }
    row.addEventListener("input", serialize);
    row.addEventListener("change", serialize);
    // Reorder: drag the handle (mouse or finger) or use the arrow keys on it.
    const handle = el("button", "vhandle", { type: "button", textContent: "⠿", title: box.dataset.lMove || "" });
    handle.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      row.classList.add("dragging");
      const move = (ev) => {
        const other = [...rows.children].find((r) => { const b = r.getBoundingClientRect(); return r !== row && ev.clientY >= b.top && ev.clientY <= b.bottom; });
        if (!other) return;
        const b = other.getBoundingClientRect();
        rows.insertBefore(row, ev.clientY < b.top + b.height / 2 ? other : other.nextSibling);
      };
      const up = () => {
        document.removeEventListener("pointermove", move);
        document.removeEventListener("pointerup", up);
        document.removeEventListener("pointercancel", up);
        row.classList.remove("dragging");
        serialize();
      };
      document.addEventListener("pointermove", move);
      document.addEventListener("pointerup", up);
      document.addEventListener("pointercancel", up);
    });
    handle.addEventListener("keydown", (e) => {
      if (e.key === "ArrowUp" && row.previousElementSibling) rows.insertBefore(row, row.previousElementSibling);
      else if (e.key === "ArrowDown" && row.nextElementSibling) rows.insertBefore(row.nextElementSibling, row);
      else return;
      e.preventDefault(); handle.focus(); serialize();
    });
    row.prepend(handle);
    rows.append(row);
    return row;
  };
  const load = () => {
    rows.replaceChildren();
    area.value.split("\n").forEach((line) => {
      const [head, ...rest] = line.split(":");
      const tail = rest.join(":").trim();
      if (!head.trim()) return;
      const plain = head.replace(/!/g, " ");
      const m = plain.match(/^(.*?)\s*\[([^\]]*)\]\s*$/);
      const all = tail.split("|").map((v) => v.trim()).filter(Boolean);
      const marks = ["…", "..."];
      addRow((m ? m[1] : plain).trim(), fields ? all.filter((v) => !marks.includes(v)) : [tail], m ? m[2].trim() : "", all.some((v) => marks.includes(v)));
    });
    if (!rows.children.length && fields) addRow();
  };
  load();
  const add = el("button", "", { type: "button", textContent: `+ ${box.dataset.lAdd}` });
  add.addEventListener("click", () => addRow().querySelector(".vname").focus());
  // The same content as text ("code"): for typing or pasting many values at once. Both views edit the same lines.
  let code = false;
  const toggle = el("button", "link codeview", { type: "button", textContent: box.dataset.lCode || "Code" });
  const commitRows = () => { rows.querySelectorAll(".vvalue").forEach((i) => i.dispatchEvent(new Event("blur"))); serialize(); };
  toggle.addEventListener("click", () => {
    code = !code;
    if (code) commitRows(); else load();
    area.hidden = !code;
    rows.hidden = add.hidden = code;
    toggle.textContent = code ? (box.dataset.lForm || "Form") : (box.dataset.lCode || "Code");
    if (code) { area.rows = Math.max(4, area.value.split("\n").length + 1); area.focus(); }
  });
  const bar = el("div", "valrows-bar");
  bar.append(add, toggle);
  box.append(rows, bar);
  box.closest("form").addEventListener("submit", () => { if (!code) commitRows(); });
  box.setValues = (text) => { rows.replaceChildren(); text.split("\n").forEach((line) => { const [h, ...r] = line.split(":"); if (h.trim()) addRow(h.trim(), [r.join(":").trim()]); }); serialize(); };
});

// A value with its unit: "10" + "Ω" → "10 Ω"; a prefix without digits joins directly ("k" → "kΩ");
// the empty value "∅" is the unit alone.
function unitValue(value, unit) {
  if (value === "∅") return unit;
  if (!unit || !value || value.endsWith(unit)) return value;
  return /\d/.test(value) ? `${value} ${unit}` : `${value}${unit}`;
}

// The collection worked in: choosing another one switches at once.
document.querySelectorAll("select[data-switch]").forEach((select) => {
  select.addEventListener("change", () => select.form.submit());
});

// "Fill in the recognised things": the AI's guess of the contents goes into the compartment editor only on request.
document.querySelectorAll("[data-fill-things]").forEach((button) => {
  button.addEventListener("click", () => {
    const box = button.closest("[data-comp-editor]");
    box.load(box.querySelector("textarea.proposal").value, box.querySelector(".comp-total").value);
    box.querySelector(".comp-total").dispatchEvent(new Event("input"));
    button.hidden = true;
  });
});

// Photos open in an overlay on the same page; a tap, the × or Escape closes it, arrows go through the photos.
(() => {
  const isPhoto = (a) => a && /^\/media\//.test(a.getAttribute("href") || "") && a.querySelector("img");
  let dialog, image, prev, next, count, links = [], index = 0;
  // zoom: two fingers (or the wheel, or a double tap) make it larger, one finger then moves it
  let scale = 1, tx = 0, ty = 0, moved = false;
  const pointers = new Map();
  let gesture = null;
  const apply = () => {
    const w = image.clientWidth, h = image.clientHeight;
    const mx = Math.max(0, (w * scale - window.innerWidth) / 2), my = Math.max(0, (h * scale - window.innerHeight) / 2);
    tx = Math.min(mx, Math.max(-mx, tx));
    ty = Math.min(my, Math.max(-my, ty));
    image.style.transform = scale > 1 ? `translate(${tx}px, ${ty}px) scale(${scale})` : "";
    dialog.classList.toggle("zoomed", scale > 1);
  };
  // zoom to s, keeping the point (x, y) of the screen where it is
  const zoomAt = (s, x, y) => {
    s = Math.min(8, Math.max(1, s));
    const cx = x - window.innerWidth / 2, cy = y - window.innerHeight / 2;
    tx = cx - (cx - tx) * (s / scale);
    ty = cy - (cy - ty) * (s / scale);
    scale = s;
    if (scale === 1) { tx = 0; ty = 0; }
    apply();
  };
  const reset = () => { scale = 1; tx = 0; ty = 0; if (image) apply(); };
  const show = (i) => {
    index = (i + links.length) % links.length;
    reset();
    image.src = links[index].getAttribute("href");
    const many = links.length > 1;
    prev.hidden = next.hidden = count.hidden = !many;
    count.textContent = `${index + 1} / ${links.length}`;
    if (many) [index + 1, index - 1].forEach((n) => { new Image().src = links[(n + links.length) % links.length].getAttribute("href"); });
  };
  const spread = () => { const [a, b] = [...pointers.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  const middle = () => { const [a, b] = [...pointers.values()]; return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 }; };
  const wire = () => {
    dialog.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".lightbox-close, .lightbox-nav")) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 1) { moved = false; gesture = { x: e.clientX, y: e.clientY, tx, ty }; }
      if (pointers.size === 2) { const m = middle(); gesture = { pinch: true, d: spread(), scale, x: m.x, y: m.y, tx, ty }; moved = true; }
    });
    dialog.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId) || !gesture) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (gesture.pinch && pointers.size >= 2) {
        const m = middle();
        scale = gesture.scale; tx = gesture.tx + (m.x - gesture.x); ty = gesture.ty + (m.y - gesture.y);
        zoomAt(gesture.scale * spread() / gesture.d, m.x, m.y);
      } else if (!gesture.pinch) {
        const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
        if (Math.hypot(dx, dy) > 8) moved = true;
        if (scale > 1) { tx = gesture.tx + dx; ty = gesture.ty + dy; apply(); }
      }
    });
    const up = (e) => {
      if (!pointers.has(e.pointerId)) return;
      const start = gesture;
      pointers.delete(e.pointerId);
      // a swipe sideways (not zoomed) goes to the next or previous photo
      if (start && !start.pinch && scale === 1 && links.length > 1) {
        const dx = e.clientX - start.x;
        if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(e.clientY - start.y)) show(index + (dx < 0 ? 1 : -1));
      }
      if (pointers.size === 1) { const [p] = [...pointers.values()]; gesture = { x: p.x, y: p.y, tx, ty }; }
      else if (!pointers.size) gesture = null;
    };
    dialog.addEventListener("pointerup", up);
    dialog.addEventListener("pointercancel", up);
    dialog.addEventListener("wheel", (e) => { e.preventDefault(); moved = true; zoomAt(scale * (e.deltaY < 0 ? 1.2 : 1 / 1.2), e.clientX, e.clientY); }, { passive: false });
    dialog.addEventListener("dblclick", (e) => { moved = true; zoomAt(scale > 1 ? 1 : 2.5, e.clientX, e.clientY); });
  };
  document.addEventListener("click", (e) => {
    const link = e.target.closest("a");
    if (!isPhoto(link) || e.ctrlKey || e.metaKey || e.shiftKey || typeof HTMLDialogElement === "undefined") return;
    e.preventDefault();
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "lightbox";
      image = document.createElement("img");
      const close = Object.assign(document.createElement("button"), { type: "button", className: "lightbox-close", textContent: "×" });
      close.setAttribute("aria-label", "Close");
      // a slide show: ‹ › (also the arrow keys and a swipe) go through the photos of the page
      prev = Object.assign(document.createElement("button"), { type: "button", className: "lightbox-nav prev", textContent: "‹" });
      next = Object.assign(document.createElement("button"), { type: "button", className: "lightbox-nav next", textContent: "›" });
      prev.setAttribute("aria-label", "←");
      next.setAttribute("aria-label", "→");
      prev.addEventListener("click", () => show(index - 1));
      next.addEventListener("click", () => show(index + 1));
      count = Object.assign(document.createElement("span"), { className: "lightbox-count" });
      dialog.append(image, close, prev, next, count);
      wire();
      // a tap closes; not after zooming or moving, and a double tap only zooms
      let pending = null;
      dialog.addEventListener("click", (e) => {
        if (e.target.closest(".lightbox-close")) { dialog.close(); return; }
        if (e.target.closest(".lightbox-nav")) return;
        if (moved) { moved = false; return; }
        clearTimeout(pending);
        if (e.detail > 1) return;
        pending = setTimeout(() => { if (!moved) dialog.close(); }, 280);
      });
      dialog.addEventListener("close", reset);
      dialog.addEventListener("keydown", (ev) => {
        if (ev.key === "ArrowRight") show(index + 1);
        if (ev.key === "ArrowLeft") show(index - 1);
      });
      document.body.append(dialog);
    }
    // every photo once (the main photo is also in the list of photos), in the order of the page
    const seen = new Set();
    links = [...document.querySelectorAll("a")].filter(isPhoto).filter((a) => !seen.has(a.getAttribute("href")) && seen.add(a.getAttribute("href")));
    show(Math.max(0, links.findIndex((a) => a.getAttribute("href") === link.getAttribute("href"))));
    dialog.showModal();
  });
})();

// Grid view: the pencil in a cell renames the compartment in place. Enter saves and goes on to the next cell.
document.querySelectorAll("[data-cell-rename]").forEach((cell) => {
  const link = cell.querySelector("a");
  const label = link.querySelector("span");
  const edit = cell.querySelector(".cell-edit");
  edit.addEventListener("click", () => {
    if (cell.querySelector("input")) return;
    const before = label.textContent;
    const input = Object.assign(document.createElement("input"), { value: before });
    let done = false;
    const finish = async (save, onward) => {
      if (done) return;
      done = true;
      const name = input.value.trim().replace(/\s+/g, " ");
      if (save && name && name !== before) {
        const body = new FormData();
        body.append("name", name);
        try {
          const response = await fetch(cell.dataset.cellRename, { method: "POST", body, headers: { "X-Fetch": "1" } });
          if (!response.ok) throw new Error(response.status);
          label.textContent = name;
          link.title = name + link.title.slice(before.length);
          // the same compartment in the list below
          const form = document.querySelector(`form.rename[action="${cell.dataset.cellRename}"]`);
          if (form) {
            const row = form.closest(".row-wrap").querySelector(".row-line");
            [...row.querySelectorAll("*")].filter((n) => !n.children.length && n.textContent.trim() === before).forEach((n) => { n.textContent = name; });
            form.querySelector("input").value = form.querySelector("input").defaultValue = name;
          }
        } catch (err) { /* the old name stays */ }
      }
      input.remove();
      link.hidden = edit.hidden = false;
      const next = onward && cell.nextElementSibling;
      if (next && next.matches("[data-cell-rename]")) next.querySelector(".cell-edit").click();
    };
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); finish(true, true); }
      if (e.key === "Escape") finish(false, false);
    });
    input.addEventListener("blur", () => finish(true, false));
    link.hidden = edit.hidden = true;
    cell.append(input);
    input.focus();
    input.select();
  });
});

// Variable grid: in "Change the grid" a tap selects a compartment (two at most); the buttons merge two that form
// a rectangle, let two of the same size change places, or split a merged one.
document.querySelectorAll("[data-layout]").forEach((wrap) => {
  const toggle = wrap.querySelector("[data-layout-toggle]");
  const form = wrap.querySelector(".layout-tools");
  const selected = [];
  const sync = () => {
    wrap.querySelectorAll(".cell").forEach((c) => c.classList.toggle("picked", selected.includes(c)));
    form.elements.a.value = selected[0] ? selected[0].dataset.id : "";
    form.elements.b.value = selected[1] ? selected[1].dataset.id : "";
    const [merge, swap, split] = form.querySelectorAll("button");
    merge.disabled = swap.disabled = selected.length !== 2;
    split.disabled = !(selected.length === 1 && Number(selected[0].dataset.span) > 1);
  };
  const setMode = (on) => {
    wrap.classList.toggle("editing", on);
    form.hidden = !on;
    const size = wrap.querySelector(".layout-size");
    if (size) size.hidden = !on;
    toggle.textContent = on ? toggle.dataset.on : toggle.dataset.off;
    selected.length = 0;
    sync();
  };
  toggle.addEventListener("click", () => setMode(!wrap.classList.contains("editing")));
  wrap.querySelector(".compgrid").addEventListener("click", (e) => {
    if (!wrap.classList.contains("editing")) return;
    const cell = e.target.closest(".cell");
    if (!cell) return;
    e.preventDefault();
    e.stopPropagation();
    const at = selected.indexOf(cell);
    if (at >= 0) selected.splice(at, 1);
    else { if (selected.length === 2) selected.shift(); selected.push(cell); }
    sync();
  }, true);
  if (new URLSearchParams(location.search).get("layout")) setMode(true);
});

// "Scan the label of the place": the code of a box becomes the place of the new item; a free code makes a new container.
document.querySelectorAll("[data-place-scan]").forEach((button) => {
  const wrap = button.closest(".place-scan");
  const form = button.closest("form");
  onLabel(button, (code) => {
    wrap.querySelector("input[name=parent_code]").value = code;
    form.elements.parent_id.value = "";
    form.elements.parent_text.value = code;
    wrap.querySelector("[data-place-note]").textContent = button.dataset.found.replace("{code}", code);
  });
  // typing another place afterwards takes the scanned code back
  form.elements.parent_text.addEventListener("input", () => { wrap.querySelector("input[name=parent_code]").value = ""; wrap.querySelector("[data-place-note]").textContent = ""; });
});

// Only inside the Android app: open its list of servers (switch, add an https address).
if (window.KramkisteApp && KramkisteApp.changeServer) {
  document.querySelectorAll("[data-app-server]").forEach((el) => {
    el.hidden = false;
    if (el.tagName === "BUTTON") el.addEventListener("click", () => KramkisteApp.changeServer());
  });
}

// "Scan a code" on a draft: the code of the label goes to the server, which decides.
document.querySelectorAll("[data-draft-scan]").forEach((button) => {
  const form = button.form || button.closest("form");     // it may sit in the AI row, its form is named by form=
  onLabel(button, (code) => { form.elements.code.value = code; form.submit(); });
});

// ⇄ on a place of a thing: shows the form below it to change that place.
document.querySelectorAll("[data-toggle-next]").forEach((button) => {
  const form = button.closest(".stock-row").querySelector(".stock-move");
  button.addEventListener("click", () => {
    form.hidden = !form.hidden;
    button.classList.toggle("on", !form.hidden);
    if (!form.hidden) form.querySelector("input[type=text]").focus();
  });
});

// Chooser for a thing that exists already: a filter field and the names of all things. onPick gets the name.
let thingDialog = null;
function chooseThing(onPick, preset = {}) {
  if (!thingDialog) {
    thingDialog = Object.assign(document.createElement("dialog"), { className: "chooser thing-dialog" });
    thingDialog.innerHTML = '<header><strong></strong><button type="button" class="close" aria-label="×">×</button></header><input type="search" autocomplete="off"><div class="chips pick-cols"></div><div class="thing-names"></div>';
    thingDialog.querySelector("strong").textContent = document.body.dataset.lExisting || "";
    thingDialog.querySelector("input").placeholder = document.body.dataset.lExistingFilter || "";
    thingDialog.querySelector(".close").addEventListener("click", () => thingDialog.close());
    document.body.append(thingDialog);
  }
  const field = thingDialog.querySelector("input");
  const list = thingDialog.querySelector(".thing-names");
  const colBox = thingDialog.querySelector(".pick-cols");
  const all = document.body.dataset.lAllShort || "*";
  // the collection of the box things are added to is chosen first; "" = all
  let things = [], col = preset.collection || "";
  const chips = (box, title, entries, current, set) => {
    box.replaceChildren(Object.assign(document.createElement("small"), { className: "muted pick-title", textContent: title }), ...entries.map(([value, label]) => {
      const b = Object.assign(document.createElement("button"), { type: "button", className: "tag check" + (String(value) === String(current) ? " on" : ""), textContent: label });
      b.addEventListener("click", () => { set(value); render(); });
      return b;
    }));
    box.hidden = entries.length <= 1;
  };
  let data = { collections: [] };
  const render = () => {
    chips(colBox, document.body.dataset.lCollection || "", [["", all], ...data.collections.map((c) => [String(c.id), c.name])], col, (v) => { col = v; });
    const words = field.value.toLowerCase().split(/\s+/).filter(Boolean);
    const hits = things.filter((t) => (!col || t.collections.map(String).includes(col))
      && words.every((w) => `${t.name} ${t.words}`.toLowerCase().includes(w))).slice(0, 80);
    list.replaceChildren(...hits.map((t) => {
      const b = Object.assign(document.createElement("button"), { type: "button", className: "row" });
      b.append(document.createTextNode(t.name));
      b.addEventListener("click", () => { thingDialog.close(); onPick(t.name); });
      return b;
    }));
    if (!hits.length) list.append(Object.assign(document.createElement("p"), { className: "muted", textContent: document.body.dataset.lExistingNone || "" }));
  };
  field.value = "";
  field.oninput = render;
  field.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); list.querySelector("button")?.click(); } };
  fetch("/api/thing-choices").then((r) => r.json()).then((d) => {
    data = d; things = d.things;
    if (col && !d.collections.some((c) => String(c.id) === String(col))) col = "";
    render();
  }).catch(render);
  thingDialog.showModal();
  field.focus();
}
// "Existing" next to an add field on an item page: the picked thing goes into that place (it then also lies there).
document.querySelectorAll("[data-existing-add]").forEach((button) => button.addEventListener("click", () => {
  const form = button.closest("form");
  const preset = { collection: button.closest("[data-collection]")?.dataset.collection || "" };
  chooseThing((name) => {
    form.elements.name.value = name;
    const qty = form.elements.qty;
    // The quantity lying here is asked for next (Enter adds); it is sent at once if it was typed before.
    if (qty && !qty.value.trim()) qty.focus(); else form.requestSubmit(form.querySelector("button.primary"));
  }, preset);
}));

// Shelf view of a place: boxes stand in slots. Drag a box onto a slot or another box, or switch on
// "Rearrange" and tap the box, then the slot.
document.querySelectorAll("[data-shelf]").forEach((wrap) => {
  const form = wrap.querySelector("form");
  const toggle = wrap.querySelector("[data-shelf-toggle]");
  const hint = wrap.querySelector("[data-shelf-hint]");
  let picked = null;
  const put = (box, slot) => {
    if (!box || !slot || box === slot) return;
    form.elements.a.value = box.dataset.id;
    form.elements.x.value = slot.dataset.x;
    form.elements.y.value = slot.dataset.y;
    sessionStorage.setItem("kk-shelf-edit", wrap.classList.contains("editing") ? location.pathname : "");
    form.submit();
  };
  const setMode = (on) => {
    wrap.classList.toggle("editing", on);
    hint.hidden = !on;
    toggle.textContent = on ? toggle.dataset.on : toggle.dataset.off;
    picked?.classList.remove("picked");
    picked = null;
  };
  toggle.addEventListener("click", () => setMode(!wrap.classList.contains("editing")));
  wrap.querySelector(".compgrid").addEventListener("click", (e) => {
    if (!wrap.classList.contains("editing")) return;
    const cell = e.target.closest(".cell");
    if (!cell) return;
    e.preventDefault();
    if (!picked) { if (cell.dataset.id) { picked = cell; cell.classList.add("picked"); } return; }
    if (cell === picked) { picked.classList.remove("picked"); picked = null; return; }
    put(picked, cell);
  }, true);
  let dragged = null;
  wrap.addEventListener("dragstart", (e) => { dragged = e.target.closest?.(".cell[data-id]"); if (dragged) e.dataTransfer.effectAllowed = "move"; });
  wrap.addEventListener("dragover", (e) => {
    const cell = e.target.closest?.(".cell");
    wrap.querySelectorAll(".drop-over").forEach((c) => c.classList.remove("drop-over"));
    if (!dragged || !cell || cell === dragged) return;
    e.preventDefault();
    cell.classList.add("drop-over");
  });
  wrap.addEventListener("drop", (e) => { const cell = e.target.closest?.(".cell"); if (dragged && cell) { e.preventDefault(); put(dragged, cell); } });
  wrap.addEventListener("dragend", () => { dragged = null; wrap.querySelectorAll(".drop-over").forEach((c) => c.classList.remove("drop-over")); });
  if (sessionStorage.getItem("kk-shelf-edit") === location.pathname) setMode(true);   // keep rearranging after a move
  sessionStorage.removeItem("kk-shelf-edit");
});

// Code typed or scanned where the form cannot come back with an error (assistant): check it at once and
// do not send a code that is malformed or already on another item.
document.querySelectorAll("input[data-code-check]").forEach((input) => {
  const note = input.closest("label").querySelector("[data-code-note]");
  const check = async () => {
    const code = input.value.trim();
    let answer = { ok: true, error: "" };
    if (code) {
      try { answer = await (await fetch(`/api/code-free?item_id=${input.dataset.codeCheck}&code=${encodeURIComponent(code)}`)).json(); } catch { /* the server decides */ }
    }
    note.textContent = answer.error || "";
    note.hidden = answer.ok;
    input.setCustomValidity(answer.ok ? "" : answer.error);
    return answer.ok;
  };
  input.addEventListener("change", check);
  input.addEventListener("input", () => { input.setCustomValidity(""); note.hidden = true; });
  input.form.addEventListener("submit", async (e) => {
    if (input.dataset.checked === input.value || !input.value.trim()) return;
    e.preventDefault();
    if (await check()) { input.dataset.checked = input.value; input.form.requestSubmit(e.submitter || undefined); } else input.reportValidity();
  });
});

// Marking on a photo: tap the spot, a pin appears and the form asks what is there. Picking from the list sends at once.
document.querySelectorAll("[data-marking]").forEach((wrap) => {
  const img = wrap.querySelector("img");
  const pin = wrap.querySelector(".pin-new");
  const form = document.querySelector(".mark-form");
  img.addEventListener("click", (e) => {
    const box = img.getBoundingClientRect();
    const x = (e.clientX - box.left) / box.width, y = (e.clientY - box.top) / box.height;
    form.elements.x.value = x.toFixed(4);
    form.elements.y.value = y.toFixed(4);
    pin.style.left = `${x * 100}%`;
    pin.style.top = `${y * 100}%`;
    pin.hidden = false;
    form.hidden = false;
    form.scrollIntoView({ block: "nearest", behavior: "smooth" });
    (form.elements.pick || form.elements.item_text).focus({ preventScroll: true });
  });
  form.querySelector("[data-autosend]")?.addEventListener("change", (e) => { if (e.target.value) form.submit(); });
  form.querySelector("[data-mark-cancel]").addEventListener("click", () => { form.hidden = true; pin.hidden = true; });
});

// What is made (place, container, thing): the radio buttons set the hidden kind of every form around them.
document.querySelectorAll(".kindpick").forEach((group) => {
  const scope = group.closest("[data-kindscope]");
  const sync = () => {
    const chosen = group.querySelector("input:checked");
    group.querySelectorAll("label").forEach((l) => l.classList.toggle("on", l.contains(chosen)));
    if (scope && group.hasAttribute("data-kindsync")) scope.querySelectorAll("input[type=hidden][name=kind]").forEach((h) => { h.value = chosen ? chosen.value : ""; });
  };
  group.addEventListener("change", sync);
  sync();
});

// Zoom on the marking page: + / − (or Ctrl + wheel) make the photo larger inside a scrolling frame; the pins
// sit in percent, and a tap is measured on the shown picture, so marking works at every size.
document.querySelectorAll("[data-zoombox]").forEach((frame) => {
  const wrap = frame.querySelector(".pinwrap");
  const bar = document.querySelector("[data-zoombar]");
  const level = bar.querySelector("[data-zoom-level]");
  let zoom = 1;
  const set = (z, cx = 0.5, cy = 0.5) => {
    const before = { x: frame.scrollLeft + frame.clientWidth * cx, y: frame.scrollTop + frame.clientHeight * cy, w: wrap.offsetWidth, h: wrap.offsetHeight };
    zoom = Math.min(8, Math.max(1, z));
    frame.classList.toggle("zoomed", zoom > 1);
    wrap.style.width = zoom > 1 ? `${zoom * 100}%` : "";
    level.textContent = `${Math.round(zoom * 100)} %`;
    // keep the spot under the centre (or the mouse) where it was
    const fx = before.w ? before.x / before.w : 0.5, fy = before.h ? before.y / before.h : 0.5;
    frame.scrollLeft = fx * wrap.offsetWidth - frame.clientWidth * cx;
    frame.scrollTop = fy * wrap.offsetHeight - frame.clientHeight * cy;
  };
  bar.querySelectorAll("[data-zoom]").forEach((b) => b.addEventListener("click", () => {
    const step = Number(b.dataset.zoom);
    set(step === 0 ? 1 : zoom * (step > 0 ? 1.5 : 1 / 1.5));
  }));
  frame.addEventListener("wheel", (e) => {
    if (!e.ctrlKey) return;
    e.preventDefault();
    const box = frame.getBoundingClientRect();
    set(zoom * (e.deltaY < 0 ? 1.25 : 0.8), (e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height);
  }, { passive: false });
});

// Suggestions under the search field: while typing ("Potentiometer 5k") the matching things appear at once;
// arrow keys and Enter choose one, Enter without a choice searches as before.
document.querySelectorAll("form.searchbar input[name=q]").forEach((input) => {
  const form = input.form;
  form.classList.add("has-suggest");
  const list = Object.assign(document.createElement("div"), { className: "suggest", hidden: true });
  list.setAttribute("role", "listbox");
  form.append(list);
  input.setAttribute("autocomplete", "off");
  let timer = 0, asked = "", active = -1;
  const icons = { thing: "⬡", container: "▣", compartment: "▫", place: "⌂" };
  const close = () => { list.hidden = true; active = -1; };
  const mark = () => list.querySelectorAll("a").forEach((a, i) => a.classList.toggle("on", i === active));
  const show = (hits, q) => {
    list.replaceChildren();
    hits.forEach((h) => {
      const a = Object.assign(document.createElement("a"), { href: `/i/${h.id}`, className: "sugg" });
      a.setAttribute("role", "option");
      const pic = h.photo ? Object.assign(document.createElement("img"), { src: h.photo, alt: "", loading: "lazy" })
                          : Object.assign(document.createElement("span"), { className: "sugg-icon", textContent: icons[h.kind] || "" });
      const text = document.createElement("span");
      text.className = "sugg-text";
      const name = Object.assign(document.createElement("strong"), { textContent: h.name });
      const where = Object.assign(document.createElement("small"), { className: "muted", textContent: h.path });
      text.append(name, where);
      a.append(pic, text);
      if (h.quantity) a.append(Object.assign(document.createElement("span"), { className: "sugg-qty", textContent: h.quantity }));
      list.append(a);
    });
    const all = Object.assign(document.createElement("a"), { href: `/search?q=${encodeURIComponent(q)}`, className: "sugg sugg-all",
                                                              textContent: form.dataset.lAll || document.body.dataset.lAll || "→" });
    if (hits.length) list.append(all);
    list.hidden = !hits.length;
    active = -1;
  };
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) { close(); return; }
    timer = setTimeout(async () => {
      asked = q;
      try {
        const hits = await (await fetch(`/api/suggest?q=${encodeURIComponent(q)}`)).json();
        if (asked === input.value.trim()) show(hits, q);
      } catch { close(); }
    }, 180);
  });
  input.addEventListener("keydown", (e) => {
    const links = [...list.querySelectorAll("a")];
    if (list.hidden || !links.length) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const n = links.length + 1;                     // -1 is the search field itself
      active = ((active + 1 + (e.key === "ArrowDown" ? 1 : -1)) % n + n) % n - 1;
      mark();
    } else if (e.key === "Enter" && active >= 0) {
      e.preventDefault();
      location.href = links[active].href;
    } else if (e.key === "Escape") close();
  });
  input.addEventListener("focus", () => { if (list.children.length && input.value.trim().length >= 2) list.hidden = false; });
  document.addEventListener("click", (e) => { if (!form.contains(e.target)) close(); });
});

// Theme in the settings: shown at once while choosing, kept with Save.
document.querySelectorAll("[data-theme-pick]").forEach((select) => select.addEventListener("change", () => {
  document.documentElement.dataset.theme = select.value;
}));

// Mass editing: "Select" puts a box in front of every entry of the list; the bar below counts them and opens
// one form for all (collection, tags, place). Hidden entries (filtered out) are never chosen by "All shown".
document.querySelectorAll("[data-bulk]").forEach((list) => {
  const bar = document.querySelector("[data-bulkbar]");
  const dialog = document.querySelector("[data-bulk-dialog]");
  if (!bar || !dialog) return;
  const start = Object.assign(document.createElement("button"), { type: "button", className: "bulk-start", textContent: document.body.dataset.lSelect || "Select" });
  list.before(start);
  const chosen = new Set();
  const idOf = (item) => (item.querySelector("a[href^='/i/']")?.getAttribute("href").match(/\/i\/(\d+)/) || [])[1];
  const count = () => {
    document.querySelectorAll("[data-bulk-count]").forEach((e) => { e.textContent = `${chosen.size} ${document.body.dataset.lChosen || ""}`; });
    bar.querySelector("[data-bulk-edit]").disabled = !chosen.size;
  };
  const on = () => {
    list.classList.add("selecting");
    bar.hidden = false;
    start.hidden = true;
    list.querySelectorAll(".thing-item").forEach((item) => {
      const id = idOf(item);
      if (!id || item.querySelector(".bulk-check")) return;
      const box = Object.assign(document.createElement("input"), { type: "checkbox", className: "bulk-check" });
      box.addEventListener("change", () => { box.checked ? chosen.add(id) : chosen.delete(id); count(); });
      item.prepend(box);
    });
    count();
  };
  const off = () => {
    list.classList.remove("selecting");
    list.querySelectorAll(".bulk-check").forEach((b) => b.remove());
    chosen.clear();
    bar.hidden = true;
    start.hidden = false;
  };
  start.addEventListener("click", on);
  bar.querySelector("[data-bulk-off]").addEventListener("click", off);
  bar.querySelector("[data-bulk-all]").addEventListener("click", () => {
    const shown = [...list.querySelectorAll(".thing-item")].filter((i) => i.offsetParent !== null);
    const all = shown.every((i) => i.querySelector(".bulk-check")?.checked);
    shown.forEach((i) => { const b = i.querySelector(".bulk-check"); if (b) { b.checked = !all; b.dispatchEvent(new Event("change")); } });
  });
  // in selecting mode a tap on an entry ticks it instead of opening it
  list.addEventListener("click", (e) => {
    if (!list.classList.contains("selecting") || e.target.classList.contains("bulk-check")) return;
    const item = e.target.closest(".thing-item");
    const box = item?.querySelector(".bulk-check");
    if (!box) return;
    e.preventDefault();
    box.checked = !box.checked;
    box.dispatchEvent(new Event("change"));
  });
  bar.querySelector("[data-bulk-edit]").addEventListener("click", () => {
    const form = dialog.querySelector("form");
    form.elements.ids.value = [...chosen].join(",");
    form.elements.back.value = location.pathname + location.search;
    count();
    dialog.showModal();
  });
  dialog.querySelector("[data-bulk-close]").addEventListener("click", () => dialog.close());
});

// Fields of the collection on a thing page: typed values are saved when a field is left ("Name: value unit").
// Repeatable fields come as rows (one per supplier); row n is stored as "name n".
document.querySelectorAll("[data-colvalues]").forEach((form) => {
  const start = new Map([...form.querySelectorAll("[data-field]")].map((i) => [i, i.value]));
  const save = () => {
    const inputs = [...form.querySelectorAll("[data-field]")];
    if (inputs.every((i) => i.value === (start.get(i) ?? ""))) return;
    form.elements.values.value = inputs.filter((i) => i.value.trim()).map((i) => {
      const v = i.value.trim(), unit = i.dataset.unit;
      return `${i.dataset.field}: ${v}${unit && /^[\d.,/ -]+$/.test(v) ? " " + unit : ""}`;
    }).join("\n");
    form.elements.clear.value = inputs.filter((i) => !i.value.trim() && (start.get(i) || "").trim()).map((i) => i.dataset.field).join("\n");
    form.requestSubmit();
  };
  // saved when the fields are left (not when moving from one to the next) or with Enter
  // a column from a list (supplier …): its entry's address, filled with the row's values, as a link
  const relink = (row) => {
    const cells = [...row.querySelectorAll("[data-field]")];
    cells.forEach((cell, n) => {
      if (cell.tagName !== "SELECT") return;
      const link = cell.parentElement.querySelector(".col-link");
      const url = cell.selectedOptions[0]?.dataset.url || "";
      const values = Object.fromEntries(cells.map((c) => [c.dataset.base.toLowerCase(), c.value.trim()]));
      let missing = !url;
      const href = url.replace(/\{([^{}]*)\}/g, (_m, name) => {
        const v = name.trim() ? values[name.trim().toLowerCase()] || "" : (cells[n + 1]?.value || "").trim();
        if (!v) missing = true;
        return encodeURIComponent(v);
      });
      link.hidden = missing || !/^https?:\/\/\S+$/i.test(href);
      if (!link.hidden) link.href = href;
    });
  };
  const wire = (i) => {
    i.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); save(); } });
    i.addEventListener(i.tagName === "SELECT" ? "change" : "input", () => relink(i.closest(".col-row")));
  };
  form.addEventListener("focusout", (e) => {
    if (e.relatedTarget && form.contains(e.relatedTarget)) return;
    setTimeout(() => { if (!form.contains(document.activeElement)) save(); }, 150);
  });
  window.addEventListener("pagehide", save);
  form.querySelectorAll("[data-field]").forEach(wire);
  form.querySelectorAll("[data-colrows]").forEach((rows) => {
  rows.querySelector(".col-row-add")?.addEventListener("click", () => {
    const all = rows.querySelectorAll(".col-row:not(.col-head)");
    const last = all[all.length - 1];
    const row = last.cloneNode(true);
    row.querySelectorAll(".col-link:not([data-list-link])").forEach((a) => a.remove());
    row.querySelectorAll("[data-list-link]").forEach((a) => { a.hidden = true; });
    row.querySelectorAll("[data-field]").forEach((i) => { i.value = ""; i.dataset.field = `${i.dataset.base} ${all.length + 1}`; wire(i); });
    row.querySelector(".col-row-off").addEventListener("click", () => row.remove());
    last.after(row);
    row.querySelector("input").focus();
  });
  rows.querySelectorAll(".col-row:not(.col-head)").forEach((row) => row.querySelector(".col-row-off")?.addEventListener("click", () => {
    row.querySelectorAll("[data-field]").forEach((i) => { i.value = ""; });
    save();
  }));
  });
});

// Collections: tables, one line each: "Name + = column, column" (with "+": several rows allowed)
document.querySelectorAll("[data-groups]").forEach((box) => {
  const area = box.querySelector("textarea");
  const add = box.querySelector(".group-add");
  const d = box.dataset;
  const lists = JSON.parse(d.lists || "[]");
  const write = () => {
    area.value = [...box.querySelectorAll(".group-card")].map((card) => {
      const name = card.querySelector(".gname").value.replace(/[=+]/g, " ").trim();
      const cols = [...card.querySelectorAll(".gcolwrap")].map((w) => {
        const name = w.querySelector(".gcol").value.replace(/[,=@]/g, " ").trim();
        const list = w.querySelector(".gtype").value;
        return name && list ? `${name} @${list}` : name;
      }).filter(Boolean);
      return name && cols.length ? `${name}${card.querySelector(".gmulti").checked ? " +" : ""} = ${cols.join(", ")}` : "";
    }).filter(Boolean).join("\n");
  };
  const el = (tag, props) => Object.assign(document.createElement(tag), props);
  const card = (name, cols, multiple) => {
    const c = el("div", { className: "group-card" });
    const head = el("div", { className: "group-head" });
    const n = el("input", { className: "gname", value: name, placeholder: d.lName, autocomplete: "off" });
    const multi = el("label", { className: "check" });
    const box2 = el("input", { type: "checkbox", className: "gmulti", checked: multiple });
    multi.append(box2, " " + d.lMultiple);
    const x = el("button", { type: "button", className: "link", textContent: "×", title: d.lRemove });
    x.addEventListener("click", () => { c.remove(); write(); });
    head.append(n, multi, x);
    const row = el("div", { className: "group-cols" });
    const plus = el("button", { type: "button", className: "link", textContent: "+ " + d.lAddColumn });
    const col = (value) => {
      const w = el("span", { className: "gcolwrap" });
      const at = value.lastIndexOf("@");
      const list = at > 0 ? value.slice(at + 1).trim() : "";
      const i = el("input", { className: "gcol", value: at > 0 ? value.slice(0, at).trim() : value, placeholder: d.lColumn, autocomplete: "off" });
      // what the column holds: free text, or an entry of one of the lists (suppliers …)
      const type = el("select", { className: "gtype", title: d.lType });
      type.append(el("option", { value: "", textContent: d.lFree }), ...lists.map((n) => el("option", { value: n, textContent: n })));
      if (list && !lists.includes(list)) type.append(el("option", { value: list, textContent: list }));
      type.value = list;
      const rm = el("button", { type: "button", className: "link", textContent: "×", title: d.lRemove });
      rm.addEventListener("click", () => { w.remove(); write(); });
      i.addEventListener("input", write);
      type.addEventListener("change", write);
      w.append(i, type, rm);
      plus.before(w);
      return i;
    };
    row.append(plus);
    plus.addEventListener("click", () => col("").focus());
    (cols.length ? cols : ["", ""]).forEach(col);
    n.addEventListener("input", write);
    box2.addEventListener("change", write);
    c.append(head, row);
    add.before(c);
    return c;
  };
  area.value.split("\n").filter((l) => l.includes("=")).forEach((l) => {
    const k = l.indexOf("=");
    let name = l.slice(0, k).trim();
    const multiple = name.endsWith("+");
    name = name.replace(/\+$/, "").trim();
    card(name, l.slice(k + 1).split(",").map((x) => x.trim()).filter(Boolean), multiple);
  });
  add.addEventListener("click", () => card("", [], true).querySelector(".gname").focus());
});

// Attaching files: choosing them sends them at once
document.querySelectorAll("[data-autosubmit-files] input[type=file]").forEach((input) => {
  input.addEventListener("change", () => { if (input.files.length) input.form.requestSubmit(); });
});

// Cropping: drag a frame over the photo (finger or mouse); a drag inside the frame moves it.
// rect holds parts of the picture (0…1); show() puts the frame where rect says.
function frameDrag(wrap, rect, show) {
  // The frame sits exactly on the picture: the wrapper gets the size the picture is shown in (fitting the room
  // around it), again whenever the window changes. The frame is kept in parts of the picture, so it stays on it.
  const img = wrap.querySelector("img");
  const fit = () => {
    if (!img.naturalWidth) return;
    const room = wrap.parentElement;
    const maxW = room.clientWidth || innerWidth;
    const editor = wrap.closest(".photo-editor .pe-stage");
    const maxH = editor ? editor.clientHeight : innerHeight * 0.75;
    const aspect = img.naturalWidth / img.naturalHeight;
    const w = Math.max(40, Math.min(maxW, maxH * aspect));
    Object.assign(wrap.style, { width: `${Math.round(w)}px`, height: `${Math.round(w / aspect)}px` });
    show();
  };
  img.addEventListener("load", fit);
  if (img.complete) fit();
  new ResizeObserver(fit).observe(wrap.parentElement);
  addEventListener("resize", fit);

  // Corners and edges of a frame are handles: dragging one changes the size, the other side stays.
  const box = wrap.querySelector(".cropbox");
  if (box && !box.querySelector(".crop-handle")) ["nw", "n", "ne", "e", "se", "s", "sw", "w"].forEach((h) => box.append(Object.assign(document.createElement("span"), { className: `crop-handle ${h}` })));
  const at = (e) => {
    const r = wrap.getBoundingClientRect();
    return { x: Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y: Math.min(1, Math.max(0, (e.clientY - r.top) / r.height)) };
  };
  const handleAt = (e) => {
    const r = wrap.getBoundingClientRect();
    const reach = e.pointerType === "touch" ? 28 : 14;
    const px = e.clientX - r.left, py = e.clientY - r.top;
    const L = rect.x * r.width, R = (rect.x + rect.w) * r.width, T = rect.y * r.height, B = (rect.y + rect.h) * r.height;
    const inY = py > T - reach && py < B + reach, inX = px > L - reach && px < R + reach;
    const v = Math.abs(py - T) < reach && inX ? "n" : Math.abs(py - B) < reach && inX ? "s" : "";
    const h = Math.abs(px - L) < reach && inY ? "w" : Math.abs(px - R) < reach && inY ? "e" : "";
    return v + h;
  };
  const cursors = { n: "ns-resize", s: "ns-resize", e: "ew-resize", w: "ew-resize", nw: "nwse-resize", se: "nwse-resize", ne: "nesw-resize", sw: "nesw-resize" };
  let start = null, moving = null, sizing = null;
  wrap.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    wrap.setPointerCapture(e.pointerId);
    const p = at(e);
    const handle = handleAt(e);
    const inside = p.x > rect.x && p.x < rect.x + rect.w && p.y > rect.y && p.y < rect.y + rect.h && rect.w < 0.999;
    if (handle) sizing = { handle, left: rect.x, top: rect.y, right: rect.x + rect.w, bottom: rect.y + rect.h };
    else if (inside) moving = { dx: p.x - rect.x, dy: p.y - rect.y };
    else start = p;
  });
  wrap.addEventListener("pointermove", (e) => {
    const p = at(e);
    if (sizing) {
      const s = { ...sizing }, MIN = 0.02;
      if (s.handle.includes("w")) s.left = Math.min(p.x, s.right - MIN);
      if (s.handle.includes("e")) s.right = Math.max(p.x, s.left + MIN);
      if (s.handle.includes("n")) s.top = Math.min(p.y, s.bottom - MIN);
      if (s.handle.includes("s")) s.bottom = Math.max(p.y, s.top + MIN);
      Object.assign(rect, { x: s.left, y: s.top, w: s.right - s.left, h: s.bottom - s.top });
      show();
    } else if (moving) {
      rect.x = Math.min(1 - rect.w, Math.max(0, p.x - moving.dx));
      rect.y = Math.min(1 - rect.h, Math.max(0, p.y - moving.dy));
      show();
    } else if (start) {
      Object.assign(rect, { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y), w: Math.abs(p.x - start.x), h: Math.abs(p.y - start.y) });
      show();
    } else {
      const handle = handleAt(e);
      const inside = p.x > rect.x && p.x < rect.x + rect.w && p.y > rect.y && p.y < rect.y + rect.h && rect.w < 0.999;
      wrap.style.cursor = handle ? cursors[handle] : inside ? "move" : "";
    }
  });
  const end = () => { start = null; moving = null; sizing = null; };
  wrap.addEventListener("pointerup", end);
  wrap.addEventListener("pointercancel", end);
}
const placeFrame = (box, rect) =>
  Object.assign(box.style, { left: `${rect.x * 100}%`, top: `${rect.y * 100}%`, width: `${rect.w * 100}%`, height: `${rect.h * 100}%` });

document.querySelectorAll("[data-crop]").forEach((form) => {
  const box = form.querySelector(".cropbox");
  const f = form.elements;
  const rect = { x: +f.x.value, y: +f.y.value, w: +f.w.value, h: +f.h.value };
  const show = () => {
    placeFrame(box, rect);
    f.x.value = rect.x.toFixed(5); f.y.value = rect.y.toFixed(5); f.w.value = rect.w.toFixed(5); f.h.value = rect.h.toFixed(5);
  };
  frameDrag(form.querySelector(".cropwrap"), rect, show);
});

// Photo editor before saving (new item, assistant): turn by quarters and cut out a part.
// editPhoto(blob) resolves to { turns, rect } or null (cancelled); turns are quarters to the right,
// rect is in parts of the turned picture.
async function editPhoto(blob) {
  const tpl = document.getElementById("photo-editor");
  if (!tpl) return null;
  const bitmap = await createImageBitmap(blob, { imageOrientation: "from-image" });
  const node = tpl.content.firstElementChild.cloneNode(true);
  const img = node.querySelector("img");
  const box = node.querySelector(".cropbox");
  let turns = 0;
  const rect = { x: 0, y: 0, w: 1, h: 1 };
  const show = () => placeFrame(box, rect);
  const draw = () => {
    const c = turned(bitmap, turns, 900);
    img.src = c.toDataURL("image/jpeg", 0.85);
    Object.assign(rect, { x: 0, y: 0, w: 1, h: 1 });
    show();
  };
  frameDrag(node.querySelector(".cropwrap"), rect, show);
  document.body.append(node);
  draw();
  return new Promise((resolve) => {
    const close = (result) => { node.remove(); document.removeEventListener("keydown", key); resolve(result); };
    const key = (e) => { if (e.key === "Escape") close(null); };
    document.addEventListener("keydown", key);
    node.querySelector("[data-left]").addEventListener("click", () => { turns = (turns + 3) % 4; draw(); });
    node.querySelector("[data-right]").addEventListener("click", () => { turns = (turns + 1) % 4; draw(); });
    node.querySelector("[data-whole]").addEventListener("click", () => { Object.assign(rect, { x: 0, y: 0, w: 1, h: 1 }); show(); });
    node.querySelector("[data-cancel]").addEventListener("click", () => close(null));
    node.querySelector("[data-apply]").addEventListener("click", () => {
      const small = rect.w < 0.02 || rect.h < 0.02;
      close({ turns, rect: small ? { x: 0, y: 0, w: 1, h: 1 } : { ...rect } });
    });
  });
}
// The picture turned by quarters to the right, at most `edge` pixels on its long side (0: full size).
function turned(bitmap, turns, edge = 0) {
  const scale = edge ? Math.min(1, edge / Math.max(bitmap.width, bitmap.height)) : 1;
  const w = Math.round(bitmap.width * scale), h = Math.round(bitmap.height * scale);
  const c = document.createElement("canvas");
  [c.width, c.height] = turns % 2 ? [h, w] : [w, h];
  const g = c.getContext("2d");
  g.translate(c.width / 2, c.height / 2);
  g.rotate((turns * Math.PI) / 2);
  g.drawImage(bitmap, -w / 2, -h / 2, w, h);
  return c;
}
// Apply an edit to a picture in the browser: a new JPEG file.
async function applyEdit(blob, { turns, rect }) {
  const bitmap = await createImageBitmap(blob, { imageOrientation: "from-image" });
  const whole = turned(bitmap, turns);
  const sx = Math.round(rect.x * whole.width), sy = Math.round(rect.y * whole.height);
  const out = document.createElement("canvas");
  out.width = Math.max(1, Math.round(rect.w * whole.width));
  out.height = Math.max(1, Math.round(rect.h * whole.height));
  out.getContext("2d").drawImage(whole, sx, sy, out.width, out.height, 0, 0, out.width, out.height);
  const jpeg = await new Promise((done) => out.toBlob(done, "image/jpeg", 0.9));
  return new File([jpeg], "photo.jpg", { type: "image/jpeg" });
}
const unchanged = (e) => !e.turns && e.rect.w > 0.995 && e.rect.h > 0.995;

// Photos already uploaded for a new item (after recognition): edited on the server, the form gets the new name.
document.querySelectorAll("[data-pending-photo]").forEach((fig) => {
  fig.querySelector("[data-edit]").addEventListener("click", async () => {
    const img = fig.querySelector("img");
    const name = fig.dataset.pendingPhoto;
    let change;
    try { change = await editPhoto(await (await fetch(img.src)).blob()); } catch { return; }
    if (!change || unchanged(change)) return;
    const body = new FormData();
    Object.entries({ name, turns: change.turns, ...change.rect }).forEach(([k, v]) => body.append(k, v));
    const answer = await (await fetch("/photos/pending/edit", { method: "POST", body })).json().catch(() => ({}));
    if (!answer.name) { alert(answer.error || "?"); return; }
    fig.dataset.pendingPhoto = answer.name;
    img.src = `/media/${answer.name}`;
    document.querySelectorAll("input[name=pending_photo]").forEach((input) => {
      input.value = input.value.split(",").map((n) => (n === name ? answer.name : n)).join(",");
    });
  });
});

// Drawing editor of a template: examples, live preview with sample values
document.querySelectorAll("[data-drawing-editor]").forEach((box) => {
  const code = box.querySelector("[data-drawing-code]");
  const sample = box.querySelector("[data-drawing-sample]");
  const img = box.querySelector("[data-drawing-img]");
  const examples = JSON.parse(box.querySelector("[data-drawing-examples]").textContent);
  const form = box.closest("form");
  let timer, url;
  const preview = () => {
    if (!code.value.trim()) { img.removeAttribute("src"); return; }
    const body = new FormData();
    body.append("code", code.value);
    body.append("sample", sample.value);
    body.append("fields", form.elements.fields?.value || "");
    fetch("/templates/drawing-preview", { method: "POST", body }).then((r) => r.blob()).then((b) => {
      if (url) URL.revokeObjectURL(url);
      url = URL.createObjectURL(b);
      img.src = url;
    }).catch(() => {});
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(preview, 350); };
  code.addEventListener("input", later);
  sample.addEventListener("input", later);
  box.querySelector("[data-drawing-example]").addEventListener("change", (e) => {
    const n = e.target.selectedIndex - 1;
    if (n < 0) return;
    if (code.value.trim() && !confirm(document.body.dataset.lReplace || "Replace?")) { e.target.selectedIndex = 0; return; }
    code.value = examples[n];
    e.target.selectedIndex = 0;
    preview();
  });
  // Tab in the code area indents instead of leaving it
  code.addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    e.preventDefault();
    const s = code.selectionStart;
    code.setRangeText("  ", s, code.selectionEnd, "end");
  });
  box.addEventListener("toggle", () => { if (box.open) preview(); });
  if (box.open) preview();
});

// Name pattern of a template: the fields above as chips; a tap puts {Field} where the cursor is
document.querySelectorAll("[data-pattern-fields]").forEach((box) => {
  const form = box.closest("form");
  const input = form.elements.pattern;
  const fields = form.elements.fields;
  let at = input.value.length, end = at;
  const remember = () => { at = input.selectionStart ?? input.value.length; end = input.selectionEnd ?? at; };
  ["keyup", "click", "select", "input"].forEach((e) => input.addEventListener(e, remember));
  const names = () => (fields?.value || "").split("\n")
    .map((l) => l.split(":")[0].replace(/\[[^\]]*\]/, "").replace(/!/g, " ").trim()).filter(Boolean);
  let last = "";
  const build = () => {
    const list = names();
    if (list.join("\n") === last) return;
    last = list.join("\n");
    box.replaceChildren(...list.map((n) => {
      const b = Object.assign(document.createElement("button"), { type: "button", className: "tag", textContent: `{${n}}` });
      b.addEventListener("mousedown", (e) => e.preventDefault());       // the field keeps its cursor
      b.addEventListener("click", () => {
        const before = input.value.slice(0, at), after = input.value.slice(end);
        const gap = before && !/\s$/.test(before) ? " " : "";
        const text = `${gap}{${n}}`;
        input.value = before + text + after;
        at = end = before.length + text.length;
        input.focus();
        input.setSelectionRange(at, at);
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
      return b;
    }));
    box.hidden = !list.length;
  };
  build();
  // the fields editor writes its hidden field without events: look again whenever something changes in the form
  form.addEventListener("input", () => setTimeout(build));
  form.addEventListener("click", () => setTimeout(build));
  form.addEventListener("change", () => setTimeout(build));
});

// Template catalogue: all or none
document.querySelectorAll("[data-catalog]").forEach((form) => {
  form.querySelector("[data-catalog-all]").addEventListener("click", () => {
    const boxes = [...form.querySelectorAll("input[name=names]")];
    const on = !boxes.every((b) => b.checked);
    boxes.forEach((b) => { b.checked = on; });
  });
});

// Shopping list: tick = bought, quantity saved on change; copy the open entries as text
document.querySelectorAll("[data-shoplist]").forEach((list) => {
  const post = (url, data) => fetch(url, { method: "POST", body: new URLSearchParams(data) });
  list.querySelectorAll("[data-entry]").forEach((row) => {
    const id = row.dataset.entry;
    const box = row.querySelector(".shop-check");
    box.addEventListener("change", () => {
      row.classList.toggle("ticked", box.checked);
      post(`/shopping/${id}/done`, box.checked ? { done: "1" } : {});
    });
    const qty = row.querySelector("input.shop-qty");
    qty.addEventListener("change", () => post(`/shopping/${id}/quantity`, { quantity: qty.value }));
    qty.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); qty.blur(); } });
  });
  const copy = document.querySelector("[data-shop-copy]");
  copy?.addEventListener("click", async () => {
    const open = [...list.querySelectorAll("[data-entry]")].filter((r) => !r.querySelector(".shop-check").checked);
    const text = [`${list.dataset.textTitle}:`, ...open.map((r) => {
      const q = r.querySelector("input.shop-qty").value.trim();
      return `- ${q ? q + " × " : ""}${r.querySelector(".shop-name strong").textContent.trim()}`;
    })].join("\n");
    try { await navigator.clipboard.writeText(text); }
    catch {
      const area = Object.assign(document.createElement("textarea"), { value: text });
      document.body.append(area); area.select(); document.execCommand("copy"); area.remove();
    }
    const old = copy.textContent; copy.textContent = copy.dataset.done;
    setTimeout(() => { copy.textContent = old; }, 1500);
  });
});

// Description on an item's page: it is a text field; grows with the text, saved when left
document.querySelectorAll("[data-desc]").forEach((form) => {
  const area = form.elements.description;
  const save = form.querySelector("button");
  let saved = area.value;
  const grow = () => { area.style.height = "auto"; area.style.height = `${area.scrollHeight + 2}px`; };
  grow();
  const links = form.querySelector("[data-desc-links]");
  const showLinks = () => {                       // the web addresses in the text, clickable below it
    if (!links) return;
    const found = [...new Set(area.value.match(/\b(?:https?:\/\/|www\.)[^\s<>"']+[^\s<>"'.,;:!?)\]}»“”]/gi) || [])];
    links.replaceChildren(...found.map((u) => {
      const href = /^http/i.test(u) ? u : "https://" + u;
      let label = u;
      try { const p = new URL(href); const tail = p.pathname.replace(/\/$/, "").split("/").pop(); label = p.host.replace(/^www\./, "") + (tail ? (p.pathname.replace(/^\/|\/$/g, "").includes("/") ? "/…/" : "/") + tail : ""); } catch { /* keep it as typed */ }
      return Object.assign(document.createElement("a"), { href, target: "_blank", rel: "noopener noreferrer", textContent: "↗ " + label.slice(0, 48) });
    }));
  };
  area.addEventListener("input", () => { grow(); save.hidden = area.value === saved; showLinks(); });
  const send = async () => {
    if (area.value === saved) return;
    const value = area.value;
    const r = await fetch(form.action, { method: "POST", headers: { "x-fetch": "1" }, body: new FormData(form) });
    if (r.ok) { saved = value; save.hidden = area.value === saved; form.classList.add("saved"); setTimeout(() => form.classList.remove("saved"), 900); }
  };
  area.addEventListener("blur", send);
  form.addEventListener("submit", (e) => { e.preventDefault(); send(); });
  window.addEventListener("pagehide", () => { if (area.value !== saved) navigator.sendBeacon(form.action, new FormData(form)); });
});

// Adding to a compartment: opening it puts the cursor in the name field
document.querySelectorAll("details.add-more").forEach((d) => {
  d.addEventListener("toggle", () => { if (d.open) d.querySelector("input[name=name]")?.focus(); });
});

// Copy buttons (the new access key)
document.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
  const input = b.parentElement.querySelector("input");
  try { await navigator.clipboard.writeText(b.dataset.copy); } catch (e) { input?.select(); document.execCommand?.("copy"); }
  b.textContent = "✓";
}));

// Forms that save themselves: no Save button, a change is saved at once.
//   data-autosave          the form is sent as usual, the page comes back where it was (place, quantity, grid …)
//   data-autosave="quiet"  sent in the background, the page stays as it is; a short "Saved" shows
// A chosen place (picker) counts as a change; typing in the place field does not until one is chosen.
// Buttons with data-save are only for browsers without scripts. Buttons with a name (finish, rotate …) stay
// actions of their own. data-choice buttons: two ways to save, asked about when a place is chosen.
// A field with data-reload sends a quiet form the usual way (it changes what the page shows).
const autosaveNote = (() => {
  let note, timer;
  return (text, bad) => {
    note ??= Object.assign(document.createElement("div"), { className: "autosave-note", role: "status" });
    if (!note.isConnected) document.body.append(note);
    note.textContent = text;
    note.classList.toggle("bad", !!bad);
    note.classList.add("show");
    clearTimeout(timer);
    timer = setTimeout(() => note.classList.remove("show"), bad ? 4000 : 1200);
  };
})();
document.querySelectorAll("button[data-save]").forEach((b) => (b.hidden = true));
document.querySelectorAll("form[data-autosave]").forEach((form) => {
  const quiet = form.dataset.autosave === "quiet";
  const L = document.body.dataset;
  form.querySelectorAll("[data-choice]").forEach((b) => (b.hidden = true));
  let timer, chain = Promise.resolve(), sent = false;
  const choose = async () => {
    const choices = [...form.querySelectorAll("button[data-choice]")];
    if (choices.length < 2) return choices[0] || null;
    const dialog = document.createElement("dialog");
    dialog.className = "colask";
    const lead = Object.assign(document.createElement("p"), { className: "lead", textContent: form.dataset.ask || "" });
    const row = Object.assign(document.createElement("div"), { className: "actions" });
    const cancel = Object.assign(document.createElement("button"), { type: "button", textContent: L.lCancel || "Cancel" });
    dialog.append(lead, row);
    document.body.append(dialog);
    return new Promise((resolve) => {
      let picked = null;
      choices.forEach((c, i) => row.append(Object.assign(document.createElement("button"), {
        type: "button", className: i ? "" : "primary", textContent: c.textContent.trim(),
        onclick: () => { picked = c; dialog.close(); } })));
      cancel.onclick = () => dialog.close();
      row.append(cancel);
      dialog.onclose = () => { dialog.remove(); resolve(picked); };
      dialog.showModal();
    });
  };
  const submit = async (picking) => {
    clearTimeout(timer);
    if (!quiet && sent) return;
    let by = null;
    if (picking && form.querySelector("button[data-choice]")) {
      by = await choose();
      if (!by) return;
    }
    if (!form.checkValidity()) { form.reportValidity(); return; }
    if (!quiet) sent = true;
    form.requestSubmit(by || undefined);
  };
  const later = () => { clearTimeout(timer); timer = setTimeout(submit, 700); };
  form.addEventListener("change", (e) => {
    const picker = e.target.closest(".picker");
    if (picker && e.target.value.trim()) return;                 // half typed: wait until a place is chosen
    if (quiet && e.target.matches("[data-reload]")) { form.dataset.reloadOnce = "1"; }
    submit();
  });
  form.addEventListener("picked", () => submit(true));
  if (quiet) {
    // editors built of buttons (suggestion chips, rows added or removed, dragged): saved after a moment
    form.addEventListener("click", (e) => { if (e.target.closest("button[type=button]")) later(); });
    form.addEventListener("dragend", later);
    form.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) later(); });
    form.addEventListener("submit", (e) => {
      if (e.defaultPrevented) return;
      const by = e.submitter;
      if (form.dataset.reloadOnce || (by && (by.name || by.hasAttribute("formaction") || by.hasAttribute("data-done")))) return;
      e.preventDefault();
      const body = new FormData(form);
      chain = chain.then(async () => {
        try {
          const r = await fetch(form.action, { method: "POST", body, headers: { "X-Fetch": "1" }, keepalive: true });
          if (!r.ok) throw new Error(r.status);
          // the message of the page it went to, translated (e.g. a place that was not found); else "Saved"
          const msg = new URL(r.url, location.href).searchParams.get("msg")
            ? new DOMParser().parseFromString(await r.text(), "text/html").querySelector("p.msg")?.textContent.trim() : "";
          autosaveNote(msg || L.lSaved || "✓", false);
        } catch { autosaveNote(L.lNotSaved || "!", true); }
      });
    });
    addEventListener("pagehide", () => { if (timer) { clearTimeout(timer); timer = null; navigator.sendBeacon(form.action, new FormData(form)); } });
  }
});

// Moving a thing within its box: a button beside it opens the compartments of that box; a tap moves it.
document.addEventListener("click", (e) => {
  const btn = e.target.closest?.("[data-move-thing]");
  const dialog = btn && document.getElementById(`move-in-${btn.dataset.box}`);
  if (!dialog) return;
  e.preventDefault();
  const form = dialog.querySelector("form");
  form.action = `/i/${btn.dataset.moveThing}/stock/move`;
  form.elements.parent_id.value = btn.dataset.from;
  dialog.querySelector("[data-move-name]").textContent = btn.dataset.name;
  const elsewhere = dialog.querySelector("[data-move-elsewhere]");
  if (elsewhere) elsewhere.href = `/i/${btn.dataset.moveThing}`;
  dialog.querySelectorAll(".cell-pick").forEach((b) => {
    const here = b.value === btn.dataset.from;
    b.classList.toggle("here", here);
    b.disabled = here;
  });
  dialog.querySelector("[data-close]").onclick = () => dialog.close();
  dialog.showModal();
});
