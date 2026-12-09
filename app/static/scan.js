// Live QR scanning: the browser's BarcodeDetector where available, jsQR otherwise.
"use strict";
(async () => {
  const video = document.getElementById("scan-video");
  const status = document.getElementById("scan-status");
  const open = (text) => {
    // kramkiste://INSTANCE/CODE, an old http link ending in /c/CODE, or just the code
    const parts = text.trim().replace(/\/+$/, "").split("/");
    const code = parts.pop();
    const instance = /^kramkiste:$/i.test(parts[0]) && parts.length === 3 ? parts[2] : "";
    if (instance && instance.toUpperCase() !== status.dataset.instance) {
      status.textContent = status.dataset.foreign;
      return false;
    }
    if (code) location.href = "/c/" + encodeURIComponent(code);
    return true;
  };
  document.getElementById("scan-form").addEventListener("submit", (e) => {
    e.preventDefault();
    open(document.getElementById("scan-code").value);
  });

  if (!navigator.mediaDevices?.getUserMedia) {
    video.hidden = true;
    status.textContent = status.dataset.nocamera;
    return;
  }
  status.textContent = status.dataset.starting;
  try {
    video.srcObject = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: "environment" }, audio: false,
    });
    await video.play();
  } catch {
    video.hidden = true;
    status.textContent = status.dataset.nocamera;
    return;
  }
  status.textContent = status.dataset.aim;

  let detector = null;
  if ("BarcodeDetector" in window) {
    try { detector = new BarcodeDetector({ formats: ["qr_code"] }); } catch { detector = null; }
  }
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
