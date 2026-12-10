# Third-party notices

Kramkiste itself is MIT-licensed (see `LICENSE`). It contains third-party material that
keeps its own license:

- **jsQR** 1.4.0, <https://github.com/cozmo/jsQR>, Apache License 2.0
  (`app/static/vendor/jsQR.js`, license text in `app/static/vendor/jsQR-LICENSE.txt`).
  Used as a fallback QR scanner in browsers without the built-in `BarcodeDetector`.

- **Feather** icons, <https://feathericons.com>, MIT License, Copyright (c) 2013-2023 Cole Bemis.
  The line icons of the landing page (`app/templates/_macros.html`) are redrawn from their paths.
- The Android app (`android/`) uses Google's ML Kit code scanner
  (`com.google.android.gms:play-services-code-scanner`) under the terms of Google Play services.

Python dependencies (FastAPI, Uvicorn, Jinja2, python-multipart, ReportLab, Segno, Pillow,
pypdfium2 with PDFium, Anthropic SDK) are installed from PyPI at build time under their own licenses and are not
part of this repository.
