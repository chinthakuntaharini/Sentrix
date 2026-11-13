"""Sentrix test suite. Run with:  python -m unittest discover -s tests -v"""

# Pre-import PyTorch on Windows before Qt creates any objects or loads DLLs
try:
    import torch
except Exception:
    pass
