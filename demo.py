"""Launch a disposable file-organization demo using synthetic inputs."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import mkdtemp

ROOT = Path(__file__).resolve().parent
SAMPLES = {
    "sales.csv": "item,amount\nA,320\nB,475\nC,455\n",
    "notes.txt": "Synthetic sample. Review the copy plan before continuing.\n",
    "checklist.md": "# Review\n\n- Confirm the source and destination.\n",
}


def stop(process):
    if process is not None and process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main():
    node = shutil.which("node")
    if not node:
        sys.exit("Node.js 20 or newer is required.")
    demo = Path(mkdtemp(prefix="visual-workflow-demo-"))
    source = demo / "source"
    output = demo / "output"
    session = demo / "session"
    source.mkdir()
    output.mkdir()
    for name, content in SAMPLES.items():
        (source / name).write_text(content, encoding="utf-8")

    environment = {**os.environ, "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    server = subprocess.Popen(
        [node, str(ROOT / "panel/task.mjs"), "serve", str(session), str(output)],
        stdout=subprocess.PIPE, text=True, encoding="utf-8",
    )
    worker = None
    try:
        url = server.stdout.readline().strip()
        if not url.startswith("http://127.0.0.1:"):
            sys.exit("The local panel did not start.")
        worker = subprocess.Popen([
            sys.executable, str(ROOT / "adapters/copy_by_type.py"),
            str(session), str(source), str(output),
        ], env=environment)
        print(f"Panel: {url}", flush=True)
        print(f"Demo files: {demo}", flush=True)
        print("Open the panel, inspect the plan, then choose Continue to next stage.", flush=True)
        outcome = worker.wait()
        if outcome:
            return outcome
        print("Done. Download the verification report in the panel. Press Ctrl+C to stop the demo.", flush=True)
        return server.wait()
    except KeyboardInterrupt:
        print("Demo stopped. Its files remain available in the demo directory.", flush=True)
        return 0
    finally:
        stop(worker)
        stop(server)


if __name__ == "__main__":
    sys.exit(main())
