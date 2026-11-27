# -*- coding: utf-8 -*-
"""让测试可以直接 import scripts/render.py。"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
