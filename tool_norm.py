# -*- coding: utf-8 -*-
"""工具呼叫的統一格式：agy、本地模型（Antigravity SDK）的工具名和參數名各不相同，也會改名
（agy 在 2026-10 把 view_file／AbsolutePath 改成 read_file／Path，靠名稱判斷的檢查全部失效過）。
所有判斷之前先轉成這裡的格式，後面的程式只認得這一種。

統一後：讀檔 read_file、寫檔 write_file、改檔 edit_file，路徑一律在 Path，被取代的內容在 *Content；
MCP 工具一律是 call_mcp_tool（ServerName、ToolName、Arguments）。
"""
import json
import re

READ, WRITE, EDIT, RUN, MCP = "read_file", "write_file", "edit_file", "run_command", "call_mcp_tool"

ALIASES = {
    "view_file": READ,
    "write_to_file": WRITE, "create_file": WRITE,
    "replace_file_content": EDIT, "multi_replace_file_content": EDIT, "sed_file": EDIT, "notebook_edit": EDIT,
    "list_directory": "list_dir", "search_directory": "grep_search", "find_file": "find_by_name",
}

# 會執行東西的工具（規劃模式不給用）
EXEC_TOOLS = {RUN, "run_workflow", "notebook_execution", "send_command_input", "execute_browser_javascript"}

# 看過、知道在做什麼的工具（來源：agy 1.6.5 官方文件與實際呼叫紀錄、SDK 0.1.22）。不在這裡的會在畫面上提醒
KNOWN = {READ, WRITE, EDIT, MCP, "list_dir", "grep_search", "find_by_name", "search_web", "read_url_content",
         "manage_task", "command_status", "schedule", "wait", "wait_5_seconds", "finish", "update_steps", "skill_lookup",
         "list_resources", "read_resource", "generate_image", "ask_question", "ask_permission", "ask_custom_permission",
         "list_permissions", "enter_plan_mode", "exit_plan_mode", "invoke_subagent", "define_subagent",
         "manage_subagents", "send_message", "manage_inbox"} | EXEC_TOOLS

# 不認得的工具靠名稱猜：下次再改名時，寧可當成會改檔／會執行來擋，也不要整個放過
_EDIT_LIKE = re.compile(r"write|replace|edit|create|delete|remove|move|rename|patch|append|insert|\bsed\b|sed_", re.I)
_EXEC_LIKE = re.compile(r"run|exec|shell|terminal|command|script", re.I)

_PATH_KEYS = {"path", "filepath", "absolutepath", "targetfile", "file", "filename", "notebookpath"}
_TEXT_KEYS = {"target": "TargetContent", "replacement": "ReplacementContent",
              "oldstring": "TargetContent", "newstring": "ReplacementContent"}


def _flat(key):
    return re.sub(r"[^a-z]", "", str(key).lower())


def _mcp_direct(tool, servers):
    """mcp_<伺服器>_<工具> → (伺服器, 工具)。伺服器和工具名都可能有底線，所以先比對已知的伺服器（最長的優先）。"""
    rest = tool[4:]
    for s in sorted({*servers, "lumina"}, key=len, reverse=True):
        for form in {s, re.sub(r"[^\w-]", "_", s), re.sub(r"\W", "_", s)}:
            if rest.startswith(form + "_"):
                return s, rest[len(form) + 1:]
    server, _, name = rest.partition("_")
    return server, name


def normalize(tool, args, servers=()):
    """回傳 (統一的工具名, 統一的參數)。servers：使用者設定的 MCP 伺服器名稱。不會改動傳進來的 args。"""
    tool = str(tool or "")
    args = dict(args) if isinstance(args, dict) else {}
    if tool.startswith("mcp_"):
        server, name = _mcp_direct(tool, servers)
        outer = {k: args.pop(k) for k in ("toolSummary", "toolAction") if k in args}
        return MCP, {"ServerName": server, "ToolName": name, "Arguments": args, **outer}
    if tool == MCP:
        inner = args.get("Arguments")
        if isinstance(inner, str):
            try:
                inner = json.loads(inner)
            except ValueError:
                pass
        if not isinstance(inner, dict):
            inner = {} if inner is None else {"value": inner}
        return MCP, {**args, "Arguments": inner}
    tool = ALIASES.get(tool, tool)
    if tool == RUN:                                    # 本地模型叫 command_line、working_dir
        for key, names in (("CommandLine", ("commandline", "command")), ("Cwd", ("cwd", "workingdir", "workingdirectory"))):
            if not args.get(key):
                hit = next((v for k, v in args.items() if _flat(k) in names and isinstance(v, str)), None)
                if hit is not None:
                    args[key] = hit
    if is_edit(tool) or tool == READ:
        out = {}
        for k, v in args.items():
            out[_TEXT_KEYS.get(_flat(k), k)] = v      # 內容欄位改名，才不會被當成路徑檢查
        if "Path" not in out:                          # 補上 Path；原本的欄位留著，同時給兩個路徑時兩個都會檢查到
            hit = next((v for k, v in out.items() if _flat(k) in _PATH_KEYS and isinstance(v, str)), None)
            if hit is not None:
                out["Path"] = hit
        args = out
    return tool, args


def known(tool):
    return tool in KNOWN


def is_edit(tool):
    return tool in (WRITE, EDIT) or (tool not in KNOWN and bool(_EDIT_LIKE.search(tool)))


def is_exec(tool):
    return tool in EXEC_TOOLS or (tool not in KNOWN and bool(_EXEC_LIKE.search(tool)))
