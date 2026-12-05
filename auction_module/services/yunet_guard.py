# -*- coding: utf-8 -*-
"""Face detection outside the Odoo process.

OpenCV 5 aborts the whole server when YuNet runs inside a busy Odoo
worker (the "new graph engine" warning, then a segmentation fault).
A separate process does the scan. If that process dies, the crop falls
back and the auction stays up.
"""
import logging
import os
import select
import struct
import subprocess
import sys
import threading
from io import BytesIO

_logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_PROC = None
_DIR = os.path.dirname(os.path.abspath(__file__))
_WORKER = os.path.join(_DIR, 'yunet_worker.py')
_MODEL = os.path.normpath(os.path.join(_DIR, '..', 'data', 'face_detection_yunet_2023mar.onnx'))


def _stop():
    global _PROC
    proc = _PROC
    _PROC = None
    if not proc:
        return
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=1)
    except Exception:
        pass


def _ensure():
    global _PROC
    proc = _PROC
    if proc is not None and proc.poll() is None:
        return proc
    _stop()
    if not (os.path.isfile(_WORKER) and os.path.isfile(_MODEL)):
        return None
    _PROC = subprocess.Popen(
        [sys.executable, _WORKER, _MODEL],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )
    return _PROC


def _read(stream, size, timeout):
    chunks = []
    left = size
    while left:
        ready, _, _ = select.select([stream], [], [], timeout)
        if not ready:
            return None
        part = stream.read(left)
        if not part:
            return None
        chunks.append(part)
        left -= len(part)
    return b''.join(chunks)


def detect_faces(image):
    """Return (x, y, w, h, score) boxes for a PIL image, or an empty list."""
    if image is None:
        return []
    try:
        width, height = image.size
    except Exception:
        return []
    if width < 16 or height < 16:
        return []
    try:
        buf = BytesIO()
        image.convert('RGB').save(buf, format='JPEG', quality=90)
        blob = buf.getvalue()
    except Exception:
        _logger.debug('face scan could not encode the photo', exc_info=True)
        return []
    if not blob:
        return []
    with _LOCK:
        for _attempt in (1, 2):
            proc = _ensure()
            if proc is None or proc.stdin is None or proc.stdout is None:
                return []
            try:
                proc.stdin.write(struct.pack('>I', len(blob)))
                proc.stdin.write(blob)
                proc.stdin.flush()
                hdr = _read(proc.stdout, 4, 8)
                if not hdr:
                    _stop()
                    continue
                size = struct.unpack('>I', hdr)[0]
                if size == 0:
                    return []
                if size > 1000000:
                    _stop()
                    continue
                payload = _read(proc.stdout, size, 8)
                if payload is None:
                    _stop()
                    continue
            except Exception:
                _logger.debug('face scan process failed', exc_info=True)
                _stop()
                continue
            faces = []
            for line in payload.decode('ascii', errors='ignore').splitlines():
                parts = line.split()
                if len(parts) != 5:
                    continue
                try:
                    faces.append(tuple(float(part) for part in parts))
                except ValueError:
                    continue
            return faces
    return []
