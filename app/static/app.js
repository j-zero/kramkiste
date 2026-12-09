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

// Location picker: type a name or code, choose from live suggestions.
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
      status.textContent = "";
    } catch (err) {
      status.textContent = err.message || aiBox.dataset.failed;
    }
    button.disabled = false;
  });
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
