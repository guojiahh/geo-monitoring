import sys
from pathlib import Path

# 让 `import geo` / `import run` 在任何工作目录下都能找到仓库根目录。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
