"""跑测试并把完整输出写成 evidence/tests.txt（UTF-8、LF、无 BOM）。

用法：
    python scripts/collect_evidence.py
    python scripts/collect_evidence.py --keep-going
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evidence" / "tests.txt"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep-going", action="store_true", help="失败也写证据文件")
    args = parser.parse_args()

    database_url = (os.environ.get("TEST_DATABASE_URL") or "").strip()
    if not database_url:
        print("缺少 TEST_DATABASE_URL，拒绝伪造测试证据", file=sys.stderr)
        return 2

    env = dict(os.environ)
    env["SOP_DATABASE_URL"] = database_url
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"

    command = [sys.executable, "-m", "pytest"]
    print("$ " + " ".join(command))
    completed = subprocess.run(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    output = completed.stdout
    print(output)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(output)

    if completed.returncode != 0 and not args.keep_going:
        print(f"测试未全绿（exit={completed.returncode}），不写成功证据", file=sys.stderr)
        return completed.returncode
    print(f"证据已写入 {OUT.relative_to(ROOT)}")
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
