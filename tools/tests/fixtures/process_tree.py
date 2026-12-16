"""A quiet process tree for exercising timeout and orphan cleanup."""

import os
import subprocess
import sys
import time
from pathlib import Path


def main() -> None:
    if os.environ.get("PROCESS_TREE_PARENT") == "1":
        child_env = os.environ | {"PROCESS_TREE_PARENT": "0"}
        child = subprocess.Popen(
            [sys.executable, __file__],
            env=child_env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        Path(os.environ["PROCESS_TREE_PID"]).write_text(str(child.pid))
        if os.environ.get("PROCESS_TREE_EXIT") == "1":
            return
    # No newline: a blocked readline must not defeat the wall-clock deadline.
    print("started", end="", flush=True)
    time.sleep(60)


if __name__ == "__main__":
    main()
