"""Locate templates that are cropped from the client and so never live in the repo."""

import os
from pathlib import Path

import cv2
import numpy as np


def assets_dir() -> Path:
    return Path(os.environ.get("PLO_REVIEW_ASSETS", "~/Poker/plo-review/assets")).expanduser()


def load_image(name: str) -> np.ndarray:
    path = assets_dir() / name
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise FileNotFoundError(f"missing template {path}; templates are kept outside the repo")
    return image
