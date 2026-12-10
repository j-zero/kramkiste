// Live scanning of QR codes and barcodes: the browser's BarcodeDetector where available, jsQR otherwise.
"use strict";
(async () => {
  const video = document.getElementById("scan-video");
  const status = document.getElementById("scan-status");
  const open = (text, typed) => {
    // kramkiste://INSTANCE/CODE or an old http link ending in /c/CODE is one of our labels; anything
    // else (a barcode, a foreign QR code) is looked up on the server.
    const value = text.trim();
    const parts = value.replace(/\/+$/, "").split("/");
    const code = parts.pop();
    const ours = /^kramkiste:$/i.test(parts[0]) || /\/c$/.test(parts.join("/"));
    const instance = /^kramkiste:$/i.test(parts[0]) && parts.length === 3 ? parts[2] : "";
    if (instance && !status.dataset.instance.toUpperCase().split(",").includes(instance.toUpperCase())) {
      status.textContent = status.dataset.foreign;
      return false;
    }
    if (!value) return false;
    location.href = ours || typed ? "/scan/result?kk=1&value=" + encodeURIComponent(code)
      : "/scan/result?value=" + encodeURIComponent(value);
    return true;
  };
  document.getElementById("scan-form").addEventListener("submit", (e) => {
    e.preventDefault();
    open(document.getElementById("scan-code").value, true);
  });

  // A live camera needs https (or localhost). Two ways around it:
  // 1. the Android app has its own scanner, 2. take a photo of the code and read it from the picture.
  const nativeButton = document.getElementById("scan-native");
  const photoLabel = document.getElementById("scan-photo");
  const photoInput = photoLabel.querySelector("input");
  let detector = null;
  if ("BarcodeDetector" in window) {
    try { detector = new BarcodeDetector(); } catch { detector = null; }   // every format the browser knows
  }

  window.kramkisteScanned = (text) => { if (text) open(text); };
  window.kramkisteScanFailed = () => { status.textContent = status.dataset.nocamera; };

  async function readPhoto(file) {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, 1600 / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const g = canvas.getContext("2d", { willReadFrequently: true });
    g.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    if (detector) {
      try { const r = await detector.detect(canvas); if (r[0]?.rawValue) return r[0].rawValue; } catch { /* use jsQR */ }
    }
    const image = g.getImageData(0, 0, canvas.width, canvas.height);
    return window.jsQR ? (jsQR(image.data, image.width, image.height)?.data || "") : "";
  }
  photoInput.addEventListener("change", async () => {
    const file = photoInput.files[0];
    photoInput.value = "";
    if (!file) return;
    status.textContent = status.dataset.reading;
    let text = "";
    try { text = await readPhoto(file); } catch { /* not an image */ }
    if (text) open(text); else status.textContent = status.dataset.notfound;
  });

  const noLiveCamera = () => {
    video.hidden = true;
    status.textContent = status.dataset.nocamera;
    photoLabel.hidden = false;
  };

  // In the app the code scanner is a full screen of its own: it starts on a tap only, so the page's
  // other way in ("Recognise a thing") stays visible.
  if (window.KramkisteApp && KramkisteApp.scan) {
    video.hidden = true;
    nativeButton.hidden = false;
    status.textContent = "";
    nativeButton.addEventListener("click", () => KramkisteApp.scan());
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia) {
    noLiveCamera();
    return;
  }
  status.textContent = status.dataset.starting;
  try {
    video.srcObject = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" }, audio: false,
    });
    await video.play();
  } catch {
    noLiveCamera();
    return;
  }
  status.textContent = status.dataset.aim;

  const canvas = document.createElement("canvas");
  const context = canvas.getContext("2d", { willReadFrequently: true });
  let done = false;

  async function tick() {
    if (done) return;
    if (video.readyState >= 2 && video.videoWidth) {
      let text = "";
      if (detector) {
        try { text = (await detector.detect(video))[0]?.rawValue || ""; } catch { detector = null; }
      } else if (window.jsQR) {
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        context.drawImage(video, 0, 0);
        const image = context.getImageData(0, 0, canvas.width, canvas.height);
        text = jsQR(image.data, image.width, image.height)?.data || "";
      }
      if (text && open(text)) {
        done = true;
        video.srcObject.getTracks().forEach((track) => track.stop());
        return;
      }
    }
    setTimeout(tick, 150);
  }
  tick();
})();
