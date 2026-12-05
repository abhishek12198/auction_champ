# -*- coding: utf-8 -*-
"""YuNet process. A crash here must not kill Odoo.

Protocol on stdin/stdout, big-endian:
  request:  uint32 jpeg length, then jpeg bytes
  response: uint32 text length, then "x y w h score" lines
"""
import struct
import sys
from io import BytesIO


def main():
    import cv2
    import numpy as np
    from PIL import Image

    model = sys.argv[1]
    try:
        cv2.setNumThreads(1)
    except Exception:
        pass
    det = None
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        hdr = stdin.read(4)
        if len(hdr) < 4:
            return
        size = struct.unpack('>I', hdr)[0]
        if size <= 0 or size > 20000000:
            return
        blob = stdin.read(size)
        if len(blob) < size:
            return
        text = b''
        try:
            im = Image.open(BytesIO(blob)).convert('RGB')
            width, height = im.size
            if width >= 16 and height >= 16:
                bgr = cv2.cvtColor(np.asarray(im, dtype=np.uint8), cv2.COLOR_RGB2BGR)
                if det is None:
                    det = cv2.FaceDetectorYN.create(
                        model, '', (width, height), 0.5, 0.3, 5000)
                else:
                    det.setInputSize((width, height))
                _ret, faces = det.detect(bgr)
                lines = []
                if faces is not None:
                    for row in faces:
                        lines.append('%f %f %f %f %f' % (
                            float(row[0]), float(row[1]), float(row[2]),
                            float(row[3]), float(row[-1]),
                        ))
                text = ('\n'.join(lines)).encode('ascii')
        except Exception:
            det = None
            text = b''
        stdout.write(struct.pack('>I', len(text)))
        if text:
            stdout.write(text)
        stdout.flush()


if __name__ == '__main__':
    main()
