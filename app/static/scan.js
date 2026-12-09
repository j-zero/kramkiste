// Live QR scanning: the browser's BarcodeDetector where available, jsQR otherwise.
"use strict";
(async () => {
  const video = document.getElementById("scan-video");
  const status = document.getElementById("scan-status");
  const open = (text) => {
    const code = text.trim().replace(/\/+$/, "").split("/").pop();
    if (code) location.href = "/c/" + encodeURIComponent(code);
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
      if (text) {
        done = true;
        video.srcObject.getTracks().forEach((track) => track.stop());
        return open(text);
      }
    }
    setTimeout(tick, 150);
  }
  tick();
})();
