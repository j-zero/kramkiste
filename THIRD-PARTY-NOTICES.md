# Third-party notices

Kramkiste itself is MIT-licensed (see `LICENSE`). It ships one third-party file that
keeps its own license:

- **jsQR** 1.4.0, <https://github.com/cozmo/jsQR>, Apache License 2.0
  (`app/static/vendor/jsQR.js`, license text in `app/static/vendor/jsQR-LICENSE.txt`).
  Used as a fallback QR scanner in browsers without the built-in `BarcodeDetector`.

Python dependencies (FastAPI, Uvicorn, Jinja2, python-multipart, ReportLab, Segno,
Anthropic SDK) are installed from PyPI at build time under their own licenses and are not
part of this repository.
