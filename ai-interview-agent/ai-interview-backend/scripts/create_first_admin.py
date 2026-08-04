"""Backward-compatible entry point for the canonical admin seed command."""
import sys
import asyncio
from pathlib import Path

# 将项目根目录添加到 Python 路径
project_root = Path(__file__).parent.parent
sys.path.insert(0, str(project_root))

from app.scripts.seed_admin import seed


if __name__ == "__main__":
    asyncio.run(seed())
