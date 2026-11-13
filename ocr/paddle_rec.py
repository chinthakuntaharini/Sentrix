"""
PaddleOCR text-line recogniser for number plates (offline).

The plate is already located by the plate detector, so only PaddleOCR's
*recognition* model is needed - no page detection, orientation or unwarping
models. On a CPU that is roughly 45 ms per plate crop, and on plates it reads
markedly better than EasyOCR (it handles the plate border, the hologram and
the HSRP font that EasyOCR often turns into nothing or into 'U'/'Z' noise).

The model runs in a worker process (ocr/paddle_worker.py), not in the app:
PaddlePaddle and PyTorch in one process slow each other down several times
over, and a recognition there holds the interpreter lock, which stalls vehicle
detection and the user interface for as long as it takes. This module is the
app's side of that worker and never imports PaddlePaddle itself.

Loading the model takes several seconds, so `start_loading()` does it on a
background thread; `is_available` stays False until the model is ready and the
rest of the pipeline simply works without it in the meantime. Works with
PaddleOCR 3.x (`paddleocr.TextRecognition`); with anything older, or without
PaddleOCR, it reports itself unavailable.
"""

import atexit
import logging
import os
import re
import secrets
import subprocess
import sys
import threading
import weakref
from multiprocessing.connection import Client, Listener
from pathlib import Path
from typing import Optional, Tuple

import numpy as np

logger = logging.getLogger(__name__)

# Preferred recognition models, best first. A model already in the local PaddleX
# cache is used without any download.
PREFERRED_MODELS = ("PP-OCRv6_medium_rec", "PP-OCRv5_server_rec", "PP-OCRv5_mobile_rec",
                    "en_PP-OCRv5_mobile_rec")
_CACHE_DIR = Path.home() / ".paddlex" / "official_models"
_PLATE_CHARS = re.compile(r"[^A-Z0-9]")
_HARMLESS = re.compile(r"[\s\-.·•:]")
_WORKER = Path(__file__).resolve().with_name("paddle_worker.py")


def cached_model_name() -> Optional[str]:
    """The best preferred model that is already downloaded, if any."""
    for name in PREFERRED_MODELS:
        if (_CACHE_DIR / name).is_dir():
            return name
    return None


def _worker_python() -> str:
    """The interpreter for the worker: the console-less one on Windows when there is one."""
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and exe.with_name("pythonw.exe").exists():
        return str(exe.with_name("pythonw.exe"))
    return str(exe)


def _close_at_exit(ref: "weakref.ref") -> None:
    recognizer = ref()
    if recognizer is not None:
        recognizer.close()


class PaddleTextRecognizer:
    """`extract_with_confidence(plate_crop)` -> (text, confidence) using PaddleOCR recognition."""

    LOAD_TIMEOUT_S = 300.0        # first use may download the model
    CALL_TIMEOUT_S = 10.0
    MAX_STARTS = 3                # worker starts per app run (the first, plus restarts after a failure)

    def __init__(self, model_name: Optional[str] = None, lazy: bool = False):
        self.model_name = model_name or cached_model_name() or PREFERRED_MODELS[0]
        self.error = ""
        self._proc: Optional[subprocess.Popen] = None
        self._conn = None
        self._loading = False
        self._closed = False
        self._starts = 0
        self._lock = threading.Lock()          # one request at a time on the connection
        atexit.register(_close_at_exit, weakref.ref(self))
        if not lazy:
            self._load()

    @property
    def is_available(self) -> bool:
        return self._conn is not None

    @property
    def is_loading(self) -> bool:
        return self._loading

    def start_loading(self) -> None:
        """Start the worker and load the model on a background thread (returns at once)."""
        if self._conn is not None or self._loading or self._closed:
            return
        self._loading = True
        threading.Thread(target=self._load, name="SentrixPaddleLoad", daemon=True).start()

    # ------------------------------------------------------------------
    # Worker process
    # ------------------------------------------------------------------

    def _load(self) -> None:
        self._loading = True
        self._starts += 1
        proc = conn = None
        try:
            authkey = secrets.token_bytes(32)
            # The app's own libraries set OMP_NUM_THREADS=1 for themselves; inherited, it
            # would hold the recogniser to one thread (about 200 ms a plate instead of 50).
            threads = max(2, min(8, (os.cpu_count() or 4) // 2))
            env = dict(os.environ, SENTRIX_PADDLE_AUTH=authkey.hex(), OMP_NUM_THREADS=str(threads))
            env.pop("MKL_NUM_THREADS", None)
            with Listener(authkey=authkey) as listener:
                proc = subprocess.Popen(
                    [_worker_python(), str(_WORKER), listener.address, self.model_name],
                    env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                conn = self._accept(listener, proc, authkey)
            status, detail = self._wait_ready(conn, proc)
            if status != "ready":
                raise RuntimeError(detail)
            if self._closed:
                raise RuntimeError("closed while loading")
            self._proc, self._conn = proc, conn
            self.error = ""
            logger.info(f"PaddleOCR plate recogniser ready ({self.model_name}, worker process {proc.pid})")
        except Exception as e:
            self.error = str(e)[:200]
            logger.warning(f"PaddleOCR plate recogniser unavailable: {self.error}")
            self._stop_worker(proc, conn)
        finally:
            self._loading = False

    @staticmethod
    def _accept(listener: Listener, proc: subprocess.Popen, authkey: bytes):
        """The worker's connection. accept() cannot time out, so it runs on a helper thread."""
        box: dict = {}

        def accept() -> None:
            try:
                box["conn"] = listener.accept()
            except Exception as e:
                box["error"] = e

        thread = threading.Thread(target=accept, name="SentrixPaddleAccept", daemon=True)
        thread.start()
        waited = 0.0
        while thread.is_alive() and proc.poll() is None and waited < 60.0:
            thread.join(0.2)
            waited += 0.2
        if thread.is_alive():
            # The worker died or never connected: connect ourselves so accept() returns.
            try:
                Client(listener.address, authkey=authkey).close()
            except Exception:
                pass
            thread.join(2.0)
            raise RuntimeError("the recogniser process did not start" if proc.poll() is None
                               else f"the recogniser process exited with code {proc.returncode}")
        if "conn" not in box:
            raise RuntimeError(f"could not connect to the recogniser process: {box.get('error')}")
        return box["conn"]

    def _wait_ready(self, conn, proc: subprocess.Popen) -> Tuple[str, str]:
        waited = 0.0
        while waited < self.LOAD_TIMEOUT_S:
            if conn.poll(0.5):
                status, detail = conn.recv()
                return str(status), str(detail)
            if proc.poll() is not None:
                return "error", f"the recogniser process exited with code {proc.returncode}"
            waited += 0.5
        return "error", "the model took too long to load"

    @staticmethod
    def _stop_worker(proc: Optional[subprocess.Popen], conn) -> None:
        try:
            if conn is not None:
                conn.close()                    # the worker exits when its connection closes
        except Exception:
            pass
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(1.0)
            except Exception:
                proc.kill()

    def _worker_failed(self, reason: str) -> None:
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        self.error = reason[:200]
        self._stop_worker(proc, conn)
        if self._starts < self.MAX_STARTS and not self._closed:
            logger.warning(f"PaddleOCR plate recogniser stopped ({self.error}); restarting it")
            self.start_loading()
        else:
            logger.warning(f"PaddleOCR plate recogniser stopped ({self.error}); continuing without it")

    def close(self) -> None:
        """Stop the worker process. Called when the app exits."""
        self._closed = True
        proc, conn = self._proc, self._conn
        self._proc = self._conn = None
        self._stop_worker(proc, conn)

    # ------------------------------------------------------------------

    def extract_with_confidence(self, image: np.ndarray) -> Tuple[Optional[str], float]:
        if self._conn is None or image is None or image.size == 0:
            return None, 0.0
        if image.ndim == 2:
            image = np.repeat(image[:, :, None], 3, axis=2)
        try:
            with self._lock:
                conn = self._conn
                if conn is None:
                    return None, 0.0
                conn.send(np.ascontiguousarray(image))
                if not conn.poll(self.CALL_TIMEOUT_S):
                    raise TimeoutError("no answer from the recogniser process")
                raw, score = conn.recv()
        except Exception as e:
            logger.debug(f"PaddleOCR recognition failed: {e}")
            with self._lock:
                if self._conn is not None:
                    self._worker_failed(str(e) or type(e).__name__)
            return None, 0.0
        text = str(raw).upper()
        score = float(score)
        # A glyph the model could not map to a plate character means a character is missing
        # from the cleaned text, which would shift every later position: trust it far less.
        if _PLATE_CHARS.sub("", _HARMLESS.sub("", text)) != _HARMLESS.sub("", text):
            score *= 0.5
        text = _PLATE_CHARS.sub("", text)
        if len(text) < 4:
            return None, 0.0
        return text, min(0.97, score)
