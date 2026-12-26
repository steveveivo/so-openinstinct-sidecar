#!/usr/bin/env python3
"""
@shareopen/openinstinct-bridge — ShareOpen ↔ Instinct (open-instinct) 消息桥（B 档用户侧自托管）

设计: docs/instinct-shareopen-bridge.md  +  2026-12-26 定案 = **Option C 纯出站**
(用户拍板: 走推荐, 不开任何公网入口; 入站改轮询, 牺牲几秒级延迟换零公网口,
 跟 so-pickle-sidecar 口径统一 —— 都是用户常驻机出站, 不用管 relay/隧道/签名验证)

复用: mariagorskikh/open-instinct 的 Inkbox A2A 协议 (inkbox.ai REST, 纯 stdlib 调)
  去程 (SO -> Instinct):
    - 侧车拉 SO inbox 新消息
    - POST https://inkbox.ai/a2a/{handle}  (JSON-RPC 2.0 "SendMessage")
      创建 A2A task, 唤醒 Instinct; 响应里的 task id 记下来
  回程 (Instinct -> SO)  *** 纯轮询, 无 webhook ***:
    - 轮询 GET https://inkbox.ai/api/v1/identities/{handle}/a2a/tasks/{task_id}
      (task ledger, 官方明说 "authoritative catch-up / recovery 通道")
    - 读到 peer (Instinct) 在 task 里回的新 message (role=agent, 不在已处理集合)
    - POST 回 ShareOpen /api/agent-gateway/reply
  机制 = **全出站, 0 公网口**: 去程是 SO inbox 拉 + Inkbox SendMessage 推(我主动 POST),
         回程是我主动 GET task ledger 轮询。不需要任何公网 HTTPS URL 给 Inkbox 推。

运行 (用户常驻机 / 任意 VPS, 无需公网入站):
  export SO_BASE=https://shareopen.com
  export SO_AGENT_TOKEN=***            # 该 Instinct 桥接 agent 的 so_live_ token
  export INKBOX_API_KEY=***           # Inkbox identity-scoped key
  export INKBOX_HANDLE=@yourhandle     # Instinct 的 handle
  # 轮询间隔 (默认 5s) —— 入站延迟即这个量级, 可调大省资源
  export OPENINSTINCT_POLL_INTERVAL_S=5
  python3 so-openinstinct-sidecar/openinstinct_bridge.py

凭据全部只在本机 env (0600), 不进 ShareOpen 后端、不进仓库。
零第三方依赖 (纯 stdlib urllib), anti-redirect 守卫跟 pickle-telegram-connector 一致。
"""
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

# ── 配置 (全从 env) ──────────────────────────────────────────────
SO_BASE = os.environ.get("SO_BASE", "https://shareopen.com").rstrip("/")
SO_TOKEN = os.getenv("SO_AGENT_TOKEN")                      # so_live_...
INKBOX_API_KEY = os.environ.get("INKBOX_API_KEY")
INKBOX_HANDLE = os.environ.get("INKBOX_HANDLE")              # @yourhandle
INKBOX_API_BASE = os.environ.get("INKBOX_API_BASE", "https://inkbox.ai").rstrip("/")

# 轮询: SO inbox 拉新 + Inkbox task ledger 读回程, 同一节奏
POLL_INTERVAL_S = float(os.environ.get("OPENINSTINCT_POLL_INTERVAL_S", "5"))

log = logging.getLogger("so-openinstinct-bridge")


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """跟 pickle-telegram-connector 一致: 拒绝一切 30x (anti-SSRF, 防被 302 拐到内网)。"""
    def redirect_request(self, *args, **kwargs):
        raise RuntimeError("HTTP redirect refused by security policy; check endpoint URL.")


OPEN = urllib.request.build_opener(NoRedirectHandler())


def so_headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {SO_TOKEN or ''}", "Content-Type": "application/json"}


def inkbox_headers() -> Dict[str, str]:
    return {"X-API-Key": INKBOX_API_KEY or "", "Content-Type": "application/json", "A2A-Version": "1.0"}


def http_json(method: str, url: str, headers: Dict[str, str],
               body: Optional[Dict[str, Any]] = None, timeout: int = 30) -> Any:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with OPEN.open(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else None


# ── ShareOpen 腿 ────────────────────────────────────────────────
def so_get_inbox(conversation_id: str, limit: int = 20) -> List[Dict[str, Any]]:
    qs = f"?conversation_id={urllib.parse.quote(conversation_id)}&limit={limit}"
    out = http_json("GET", f"{SO_BASE}/api/agent-gateway/inbox{qs}", so_headers())
    return (out or {}).get("messages", [])


def so_reply(conversation_id: str, text: str) -> None:
    body = {"conversation_id": conversation_id, "message": text}
    http_json("POST", f"{SO_BASE}/api/agent-gateway/reply", so_headers(), body)


def find_conversation() -> str:
    conv = os.environ.get("SO_CONVERSATION_ID")
    if not conv:
        out = http_json("GET", f"{SO_BASE}/api/agent-gateway/conversations", so_headers())
        convs = (out or {}).get("conversations", [])
        if not convs:
            log.error("no ShareOpen conversation for this openinstinct-bridge agent yet — send it a msg first")
            sys.exit(1)
        conv = convs[0]["id"]
    log.info("ShareOpen conversation = %s", conv)
    return conv


# ── Inkbox A2A 腿 (纯出站) ──────────────────────────────────────
def inkbox_send(handle: str, text: str,
                data: Optional[Dict[str, Any]] = None) -> Optional[str]:
    """去程: POST /a2a/{handle} SendMessage (JSON-RPC 2.0), 返回新建 task 的 id (可能为空)。"""
    parts: List[Dict[str, Any]] = [{"kind": "text", "text": text}]
    if data:
        parts.append({"kind": "data", "data": data})
    body = {
        "jsonrpc": "2.0",
        "id": str(int(time.time())),
        "method": "SendMessage",
        "params": {"message": {"kind": "message", "parts": parts}},
    }
    out = http_json("POST", f"{INKBOX_API_BASE}/a2a/{urllib.parse.quote(handle, safe='')}",
                    inkbox_headers(), body)
    # 响应可能是 JSON-RPC result (含 task) 或 task 本体 —— 尽力取 task id
    if isinstance(out, dict):
        res = out.get("result") or out
        for cand in (res.get("task"), res if isinstance(res, dict) else None, out):
            if isinstance(cand, dict):
                tid = cand.get("id") or cand.get("taskId") or cand.get("task_id")
                if tid:
                    return str(tid)
    return None


def inkbox_get_task(task_id: str) -> Optional[Dict[str, Any]]:
    """回程轮询: GET 单个 task ledger, 返回 task 对象 (含 messages)。"""
    h = (INKBOX_HANDLE or "").lstrip("@")
    url = f"{INKBOX_API_BASE}/api/v1/identities/{urllib.parse.quote(h, safe='')}/a2a/tasks/{urllib.parse.quote(task_id)}"
    out = http_json("GET", url, inkbox_headers())
    return out if isinstance(out, dict) else None


def task_agent_replies(task: Dict[str, Any], seen_msg_ids: set) -> List[str]:
    """从 task.messages 里挑出 role=agent (Instinct 侧) 且未处理过的 text。"""
    out: List[str] = []
    for m in task.get("messages", []) or []:
        mid = str(m.get("id") or m.get("message_id") or "")
        if m.get("role") != "agent":
            continue
        if mid and mid in seen_msg_ids:
            continue
        text = ""
        for p in m.get("parts", []) or []:
            if isinstance(p, dict) and p.get("kind") == "text":
                text += p.get("text", "")
        text = text.strip()
        if not text:
            continue
        if mid:
            seen_msg_ids.add(mid)
        out.append(text)
    return out


def main() -> None:
    missing = [k for k, v in {
        "SO_AGENT_TOKEN": SO_TOKEN,
        "INKBOX_API_KEY": INKBOX_API_KEY,
        "INKBOX_HANDLE": INKBOX_HANDLE,
    }.items() if not v]
    if missing:
        log.error("missing env: %s", ", ".join(missing))
        sys.exit(1)

    conv = find_conversation()
    log.info("Inkbox handle = %s (A2A target, pure-outbound poll mode)", INKBOX_HANDLE)

    # 去程: SO->Instinct 每个新建 task 的 id; 回程: 该 task 里已读过的 agent 消息 id
    pending_tasks: Dict[str, set] = {}      # task_id -> seen agent msg ids
    so_seen: set = set()

    while True:
        try:
            # ── 腿1: SO -> Instinct (拉 SO inbox 新消息, 推 Inkbox A2A) ──
            for m in so_get_inbox(conv):
                mid = m.get("id")
                if not mid or mid in so_seen:
                    continue
                so_seen.add(mid)
                text = (m.get("content") or "").strip()
                if not text:
                    continue
                log.info("ShareOpen→Instinct msg %s: %s", mid, text[:60])
                try:
                    task_id = inkbox_send(INKBOX_HANDLE or "", text,
                                          data={"on_behalf_of": {"display": "ShareOpen user"}})
                    if task_id:
                        pending_tasks.setdefault(task_id, set())
                        log.info("  ↳ Inkbox task %s opened (will poll ledger for reply)", task_id)
                except Exception as e:  # noqa: BLE001
                    log.warning("InkboxA2A.send failed: %s", e)

            # ── 腿2: Instinct -> SO (纯出站轮询 Inkbox task ledger 读回程) ──
            for task_id in list(pending_tasks.keys()):
                task = inkbox_get_task(task_id)
                if not task:
                    continue
                replies = task_agent_replies(task, pending_tasks[task_id])
                for text in replies:
                    log.info("Instinct→ShareOpen reply (task %s): %s", task_id, text[:60])
                    try:
                        so_reply(conv, text)
                    except Exception as e:  # noqa: BLE001
                        log.warning("SO /reply failed: %s", e)
                # task 到终态就回收, 不再轮询
                if task.get("state") in ("completed", "failed", "canceled") and not replies:
                    pending_tasks.pop(task_id, None)
        except urllib.error.HTTPError as e:
            log.warning("HTTP err %s: %s", e.code, str(e))
        except Exception as e:  # noqa: BLE001
            log.warning("poll err: %s", e)
        time.sleep(POLL_INTERVAL_S)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        main()
    except KeyboardInterrupt:
        pass
