"""
PaddleOCR recognition worker process (started by ocr.paddle_rec).

Runs the PaddleOCR text recognition model in a process of its own:

    python paddle_worker.py <pipe address> <model name>

PaddlePaddle and PyTorch each bring their own OpenMP runtime. Loaded into one
process they slow each other down several times over (a 50 ms recognition takes
200 ms and PyTorch drops to one thread), and a recognition holds the Python
interpreter lock for its whole duration, stalling vehicle detection and the
user interface. In a separate process none of that happens.

This file is run as a script and must not import anything from Sentrix (that
would pull PyTorch in here as well).

Protocol (multiprocessing.connection, authenticated with SENTRIX_PADDLE_AUTH):
    worker -> app   ("ready", model_name) or ("error", message), once
    app -> worker   image (H x W x 3 uint8 array), or None to quit
    worker -> app   (text, score) for each image
"""

import os
import sys


def _predict(model, image):
    for result in model.predict(image):
        return str(result["rec_text"] or ""), float(result["rec_score"] or 0.0)
    return "", 0.0


def main() -> int:
    address, model_name = sys.argv[1], sys.argv[2]
    authkey = bytes.fromhex(os.environ.pop("SENTRIX_PADDLE_AUTH", ""))
    from multiprocessing.connection import Client
    conn = Client(address, authkey=authkey)

    try:
        # Skip PaddleX's start-up check of every model host; the model is local or downloaded once.
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        import numpy as np
        from paddleocr import TextRecognition
        model = TextRecognition(model_name=model_name)
        _predict(model, np.full((48, 200, 3), 255, dtype=np.uint8))      # warm-up
    except Exception as e:
        conn.send(("error", str(e)[:200]))
        return 1
    conn.send(("ready", model_name))

    while True:
        try:
            image = conn.recv()
        except (EOFError, OSError):
            return 0                    # the app closed (or crashed): nothing left to do
        if image is None:
            return 0
        try:
            conn.send(_predict(model, image))
        except Exception:
            conn.send(("", 0.0))


if __name__ == "__main__":
    sys.exit(main())
