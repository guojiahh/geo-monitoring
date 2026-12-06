#!/usr/bin/env python3
"""跑 tests/test_*.py：每个文件单独起一个进程（有的测试会往 sys.modules 里塞桩，不能共用进程）。

脚本式测试直接用 python 跑；含 test_ 函数的文件用 pytest 跑（需要 `pip install pytest`）。
全部通过时退出码为 0。
"""
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main():
    tests = sorted((ROOT / "tests").glob("test_*.py"))
    has_pytest = importlib.util.find_spec("pytest") is not None
    failed, skipped = [], []
    for t in tests:
        uses_pytest = re.search(r"^def test_", t.read_text(encoding="utf-8"), re.M) is not None
        if uses_pytest and not has_pytest:
            skipped.append(t.name)
            print(f"[SKIP] {t.name}（需要 pytest）")
            continue
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(t)] if uses_pytest \
            else [sys.executable, str(t)]
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        ok = r.returncode == 0
        print(f"[{'PASS' if ok else 'FAIL'}] {t.name}")
        if not ok:
            failed.append(t.name)
            print("  " + "\n  ".join((r.stdout + r.stderr).strip().splitlines()[-15:]))
    print(f"{len(tests) - len(failed) - len(skipped)}/{len(tests)} 通过"
          + (f"，{len(skipped)} 个因缺 pytest 跳过" if skipped else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
