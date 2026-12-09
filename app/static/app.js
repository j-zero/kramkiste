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

  // Choose from the list of all places and boxes (indented like the tree), no code needed.
  storageList().then((items) => {
    if (!items.length) return;
    const select = document.createElement("select");
    select.className = "picker-select";
    select.setAttribute("aria-label", picker.dataset.choose || "");
    select.append(new Option(picker.dataset.choose || "…", ""));
    for (const it of items) {
      const option = new Option("\u00a0\u00a0".repeat(it.depth) + it.icon + " " + it.name, it.id);
      option.dataset.path = it.path;
      select.append(option);
    }
    select.value = idInput.value;
    select.addEventListener("change", () => {
      const option = select.selectedOptions[0];
      idInput.value = select.value;
      textInput.value = select.value ? option.dataset.path : "";
    });
    textInput.addEventListener("input", () => (select.value = ""));
    picker.append(select);
  });
});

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
      if (data.contents) form.elements.contents.closest("details").open = true;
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
