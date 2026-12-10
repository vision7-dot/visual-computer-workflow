"""Cooperative operation boundary for a visual-computer-workflow task."""
import json
import time
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener


class TaskPanel:
    def __init__(self, session_directory):
        info = json.loads((Path(session_directory) / "connection.json").read_text("utf-8-sig"))
        self.url = info["url"]
        self.token = info["token"]
        self.http = build_opener(ProxyHandler({}))

    def read(self):
        with self.http.open(self.url + "state", timeout=5) as response:
            return json.load(response)

    def post(self, event, payload):
        request = Request(self.url + "agent/" + event,
                          data=json.dumps(payload).encode(),
                          headers={"Content-Type": "application/json",
                                   "Authorization": "Bearer " + self.token})
        with self.http.open(request, timeout=5) as response:
            return json.load(response)

    def save_point(self, task_id, path, cursor):
        """Record a task-specific working copy after the host has saved and verified it."""
        return self.post("save-point", {"task": task_id, "path": str(Path(path).resolve()), "cursor": cursor})

    def recover(self, task_id, verified):
        """Reattach after the host verifies the saved copy and the operation cursor."""
        return self.post("recover", {"task": task_id, "verified": verified})

    def finish_stage(self, task_id):
        """Call after publishing the verified stage frame and before the next stage."""
        self.post("stage-finished", {"task": task_id})
        self.checkpoint(task_id)

    def checkpoint(self, task_id):
        """Call immediately before each bounded host operation, including final save."""
        acknowledged = None
        while True:
            state = self.read()
            if state["id"] != task_id or state["status"] != "running":
                raise RuntimeError("任务已切换或已停止")
            if state["takeover"] != "none":
                raise InterruptedError("用户已请求接管；停在当前位置，交给宿主接管流程")
            if not state["paused"]:
                return
            request = state.get("pauseRequest")
            if request and request != acknowledged:
                self.post("pause-ack", {"task": task_id, "request": request})
                acknowledged = request
            time.sleep(0.15)
