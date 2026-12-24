"""Windows personal secretary. Offline by default, independent of the phone relay."""
import argparse
import datetime as dt
import today
import asyncio
import importlib.util
import json
import os
import queue
import secrets
import shutil
import tempfile
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import aiohttp
from cryptography.exceptions import InvalidTag

import skills80
from personal import Library, seed
from knowledge import Knowledge
from secretary import Secretary, output
from bridge import token_counts
from desktop_media import exercise, map_link
from desktop_vault import LocalBucket, export_originals, restore
from memory_store import MemoryStore

BG, PANEL, LINE = "#101216", "#1b1f26", "#303740"
INK, SUB, MINT = "#f2f5f6", "#a3aeba", "#80e2c1"
FONT = "Microsoft YaHei UI"


def preflight(memory):
    checks = {"本机加密": memory.probe(), "图片组件": importlib.util.find_spec("PIL") is not None,
              "视频解码": all(shutil.which(name) for name in
              ("ffmpeg", "ffprobe")), "识别脚本": Path(__file__).with_name("desktop_ocr.ps1").is_file()
              and bool(shutil.which("powershell.exe"))}
    return [name for name, ok in checks.items() if not ok]


def remember(store, text):
    return store.save(dict(id=secrets.token_hex(16), revision=1, confirmed=int(time.time()*1000),
                           source="manual", text=skills80.short(text, 500)))


def lookup(stores, terms):
    # Explicit search only. Never send local matches to the model.
    terms = [term.strip().casefold() for term in terms if term.strip()]
    if not terms:
        return []
    matches = {}
    for store in stores:
        for term in terms:
            for row in store.search(term):
                item = row["item"]
                matches.setdefault(item["id"], item)
                if len(matches) >= 5:
                    return list(matches.values())
    return list(matches.values())


class Meter:
    """Record counts, never prompts. Optional rates are RMB per million tokens."""
    def __init__(self, root):
        self.path = root / "desktop-usage.jsonl"
        self.last = ""

    def __call__(self, kind, counts):
        event = {"time": int(time.time()), "model": kind, "tokens": counts, "estimate": None}
        self.last = "接口未返回完整用量，费用待核对"
        if counts is not None:
            self.last = f"输入 {counts[0]+counts[1]} · 输出 {counts[2]} tokens"
            try:
                rates = [float(x) for x in os.environ.get("SECRETARY_RATES", "").split(",")]
                if len(rates) == 3 and all(0 <= x < float("inf") for x in rates):
                    event["estimate"] = sum(n*r for n, r in zip(counts, rates)) / 1e6
                    self.last += f" · 估算 ¥{event['estimate']:.6f}"
                else:
                    self.last += " · 单价待核对"
            except ValueError:
                self.last += " · 单价待核对"
        with self.path.open("a", encoding="utf8") as stream:
            stream.write(json.dumps(event) + "\n")


async def ask(key, text, meter):
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as client:
        return await skills80.reason(client, key, [{"role": "user", "content": text}],
                                     False, meter, token_counts, personal=True)


def restored_text(index, bucket):
    content = "\n\n".join(f["summary"] for f in index["files"])
    return (f"已恢复 {len(index['files'])} 个文件和 {len(index['memories'])} 条记录，原件校验通过。\n\n"
            f"{content}\n\n本地模拟  ·  写入 {bucket.put_bytes:,} 字节  ·  读取 {bucket.get_bytes:,} 字节"
            "  ·  云费用 ¥0")


class Desktop:
    def __init__(self, window, root):
        self.window = window
        self.root = root
        self.notes = MemoryStore(root / "notes")
        self.library = Library(root)
        self.knowledge = Knowledge(self.library, self.stores)
        self.secretary = Secretary(self.knowledge)
        self.desk = skills80.Desk(root, self.notes)
        self.meter = Meter(root)
        self.recovered = self.synced = None
        self.events = queue.Queue()
        self.busy = False
        self.sandbox = tempfile.TemporaryDirectory(dir=root)
        self.buttons = []
        self.mode = "查找"
        window.title("个人秘书   ·   0.22")
        window.geometry("950x700")
        window.minsize(800, 620)
        window.configure(bg=BG)
        window.protocol("WM_DELETE_WINDOW", self.close)
        header = self.row(24)
        self.label(header, "80    /    个人秘书", INK, 15).pack(side="left")
        from obs_panel import open_transfer
        self.button(header, "从手机接收   /   OBS", lambda: open_transfer(self), True)
        self.button(header, "导入资料", self.import_data)
        self.today = self.button(header, "今日", lambda: today.show(self))
        self.label(header, ("虚构演练   /   " if root.name == "example" else "DEMO   /   ") + "0.22", SUB, 10).pack(side="right")
        actions = self.row(2)
        for name, command in [("一键演示", self.demo), ("备份样本", self.backup),
                              ("恢复副本", self.restore), ("导出原件", self.export),
                              ("手机资料", self.connect),
                              ("查看位置", self.location), ("清屏", self.clear)]:
            self.button(actions, name, command, name == "一键演示")
        panel = tk.Frame(window, bg=PANEL, padx=20, pady=12)
        panel.pack(fill="both", expand=True, padx=36, pady=(24, 16))
        self.title = self.label(panel, "", MINT, 11)
        self.title.pack(anchor="w", pady=5)
        self.body = tk.Text(panel, bg=PANEL, fg=INK, height=6, font=(FONT, 13), bd=0,
                            wrap="char", spacing2=5, spacing3=4, highlightthickness=0)
        self.body.pack(fill="both", expand=True, pady=10)
        modes = self.row(2)
        self.modes = {}
        for mode in ("查找", "记下", "计算", "草稿", "提醒", "问 AI"):
            self.modes[mode] = self.button(modes, mode, lambda m=mode: self.choose(m))
        self.button(modes, "工作盘空间", lambda: self.action(dict(action="storage")))
        bar = self.row(12)
        self.entry = tk.Entry(bar, font=(FONT, 14), relief="flat", bg=PANEL, fg=INK,
                              insertbackground=MINT, highlightthickness=1,
                              highlightbackground=LINE, highlightcolor=MINT)
        self.entry.pack(side="left", expand=True, fill="both", padx=(0, 10), ipady=9)
        self.entry.bind("<Return>", lambda _: self.submit())
        self.button(bar, "执行   ↵", self.submit, True)
        self.hint = self.label(window, "", SUB, 10)
        self.hint.pack(anchor="w", padx=36, pady=(0, 22))
        self.choose("查找")
        self.clear()
        missing = preflight(self.notes)
        if missing:
            self.show("启动检查", "需要检查 " + "、".join(missing))
        window.after(70, self.poll)
        window.after(2000, lambda: today.check(self))

    def row(self, pad):
        row = tk.Frame(self.window, bg=BG)
        row.pack(fill="x", padx=36, pady=pad)
        return row

    @staticmethod
    def label(parent, text, color, size):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(FONT, size))

    def button(self, parent, text, command, accent=False):
        button = tk.Button(parent, text=text, command=command, bg=MINT if accent else PANEL,
                           fg=BG if accent else INK, activebackground=MINT, activeforeground=BG,
                           font=(FONT, 10), bd=0, padx=14, pady=8, cursor="hand2")
        button.pack(side="left", padx=(0, 7))
        self.buttons.append(button)
        return button

    def choose(self, mode):
        self.mode = mode
        for name, button in self.modes.items():
            button.configure(bg=LINE if name == mode else PANEL, fg=MINT if name == mode else SUB)
        self.hint.configure(text={
            "查找": "可按称呼、项目或内容提问。追问可用他或她，清屏会清除指代。",
            "记下": "保存到本机加密笔记，最多 500 个字符。",
            "计算": "输入算式，支持括号和小数。",
            "草稿": "输入正文，确认后加密保存到本机，不对外发送。",
            "提醒": "输入内容和延时。提醒加密保存，程序关闭期间错过的提醒会在重开时检查。",
            "问 AI": "确认后仅将输入框里的文字交给 DeepSeek，按量计费。"
        }[mode])
        self.entry.focus_set()

    def show(self, title, text):
        self.title.configure(text=title)
        self.body.configure(state="normal")
        self.body.delete("1.0", "end")
        self.body.insert("end", text)
        self.body.yview_moveto(0)
        self.body.configure(state="disabled")

    def clear(self):
        self.entry.delete(0, "end")
        self.knowledge.clear()
        if self.root.name == "example":
            self.show("演练模式   /   以下资料均为虚构",
                      "可以直接提问\n\n宝贝的微信号是什么？\n她最近和我聊过什么？\n我有哪些项目，分别要做什么？\n\n"
                      "点击「今日」查看逾期任务、待核对的承诺和明天的日程。")
            return
        self.show("准备好了", "选择「一键演示」，用一张海报和一段短视频试跑备份与恢复。\n\n"
                  "也可以直接输入称呼或项目名称查资料，或切换到记事、计算和提醒。\n\n"
                  "本地演示退出后清理。使用云端需单独开启「从手机接收」。")

    def close(self):
        if self.busy:
            self.hint.configure(text="正在处理，请完成后再退出。")
            return
        self.sandbox.cleanup()
        self.window.destroy()

    def start(self, title, fn, done):
        if self.busy:
            return
        self.busy = True
        self.show(title, "正在处理…")
        for button in self.buttons:
            button.configure(state="disabled")

        def worker():
            try:
                self.events.put(("done", done, fn()))
            except InvalidTag:
                self.events.put(("error", None, "密码不匹配或密文已改变，未完成恢复。"))
            except Exception as exc:
                self.events.put(("error", None, "请检查输入、文件格式和运行环境。未确认成功。"
                                 + "\n" + type(exc).__name__))
        threading.Thread(target=worker, daemon=True).start()

    def progress(self, message):
        self.events.put(("progress", None, message))

    def poll(self):
        try:
            while True:
                kind, done, value = self.events.get_nowait()
                if kind == "progress":
                    self.show("本机演练", value)
                    continue
                self.busy = False
                for button in self.buttons:
                    button.configure(state="normal")
                try:
                    if kind == "error":
                        self.show("未完成", value)
                    else:
                        done(value)
                except Exception as exc:
                    self.show("操作未完成", type(exc).__name__)
        except queue.Empty:
            pass
        self.window.after(70, self.poll)

    def finished(self, result):
        target, index, bucket = result
        self.recovered = MemoryStore(target)
        label = ("演示副本，退出时清理" if bucket.folder.is_relative_to(Path(self.sandbox.name))
                 else "备份目录  " + str(bucket.folder))
        self.show("恢复完成   /   可按关键词查找", restored_text(index, bucket) + "\n" + label)
        self.choose("查找")

    def demo(self):
        self.start("合成样本", lambda: exercise(Path(self.sandbox.name), secrets.token_urlsafe(32),
                                               progress=self.progress), self.finished)

    def backup(self):
        paths = filedialog.askopenfilenames(title="仅选测试文件，每类最多一个，每个不超过 32 MiB",
                                           filetypes=[("测试文件", "*.jpg *.jpeg *.png *.mp4 *.txt")])
        if not paths:
            return
        password = simpledialog.askstring("本机模拟备份", "新设测试密码，至少 10 位。请另行保管。", show="●")
        if not password:
            return
        if len(password) < 10 or password != simpledialog.askstring("确认", "再次输入测试密码", show="●"):
            self.show("没有备份", "两次密码不一致，或长度不足 10 位。")
            return
        include = messagebox.askyesno("附加笔记", "同时备份本程序内记下的全部本地笔记？\n不包含已连接的手机资料。")
        def save():
            records = [r["item"] for r in self.notes.search("")] if include else []
            return exercise(self.root, password, paths, records, self.progress)
        self.start("本机模拟备份", save, self.finished)

    def restore(self):
        folder = filedialog.askdirectory(title="选择含 index.80 的备份目录", initialdir=self.root / "objects")
        if not folder:
            return
        password = simpledialog.askstring("恢复", "请输入该备份的测试密码", show="●")
        if password:
            def load():
                bucket = LocalBucket(folder)
                target = self.root / "profiles" / secrets.token_hex(12)
                return target, restore(bucket, password, target), bucket
            self.start("恢复到独立目录", load, self.finished)

    def export(self):
        if not self.recovered:
            return self.show("导出原件", "请先完成演示或恢复一份备份。")
        directory = filedialog.askdirectory(title="选择私有目录，导出的原件将以明文保存")
        if directory and messagebox.askyesno("导出原件", "将当前恢复的原件以明文另存到新子目录？"):
            self.start("校验原件", lambda: export_originals(self.recovered.db.parent, directory),
                       lambda path: self.show("已导出明文原件", str(path)))

    def connect(self):
        if self.synced:
            self.synced = None
            self.show("已断开", "本次搜索不再包含手机资料。")
            return
        path = filedialog.askopenfilename(title="选择电脑接收服务的 memory.sqlite3",
                                          filetypes=[("已同步资料", "memory.sqlite3")])
        if path and Path(path).name == "memory.sqlite3":
            try:
                self.synced = MemoryStore(Path(path).parent)
                self.show("已连接本机资料", "仅在查询时读取。再次点「手机资料」可断开。")
            except Exception:
                self.show("连接失败", "请核对目录和 Windows 账户。")

    def import_data(self):
        path = filedialog.askopenfilename(title="选择授权整理的 JSON 资料",
                                          filetypes=[("个人资料", "*.json")])
        if not path or not messagebox.askyesno("替换资料", "用选定文件替换当前人物、项目和记录？本机笔记及手机原件保持不变。"):
            return
        def done(counts):
            self.knowledge.clear()
            self.show("导入完成", "已加密保存 %d 位联系人、%d 个项目、%d 条记录。" % counts)
        self.start("正在校验", lambda: self.library.import_file(path), done)

    def stores(self):
        return [db for db in (self.notes, self.synced, self.recovered) if db is not None]

    def location(self):
        candidates = (row["item"] for db in (self.synced, self.recovered) if db
                      for row in db.search("") if row["item"].get("snapshot", {}).get("kind") == "location")
        item = max(candidates, key=lambda x: (not x["snapshot"]["data"]["mock"],
                                               x["snapshot"]["data"]["time"]), default=None)
        if not item:
            self.show("位置", "请先演示，或从手机确认同步一条 GPS 位置。")
            return
        data = item["snapshot"]["data"]
        stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(data["time"]/1000))
        text = ("模拟" if data["mock"] else "已同步") + f" · {stamp} · 精度约 {data['accuracyMeters']} 米"
        text += f"\n经度 {data['longitude']}    纬度 {data['latitude']}"
        self.show("位置快照", text)
        if data["source"] == "gps" and messagebox.askyesno("打开高德地图", text + "\n将此坐标交给高德并在浏览器打开？"):
            webbrowser.open(map_link(item))

    def submit(self):
        text = self.entry.get().strip()
        if self.busy or not text:
            return
        self.entry.delete(0, "end")
        if self.mode == "问 AI":
            key = os.environ.get("DEEPSEEK_API_KEY")
            key_path = os.environ.get("SECRETARY_MODEL_KEY_FILE")
            if not key and not key_path:
                self.show("尚未连接模型", "配置 DEEPSEEK_API_KEY 或 SECRETARY_MODEL_KEY_FILE。请勿在对话里粘贴密钥。")
            elif messagebox.askyesno("按量调用", "仅发送以下文字给 DeepSeek？\n\n" + text):
                def finish(task):
                    if isinstance(task, dict) and task["action"] == "recall":
                        task["prompt"] = text
                    self.action(task)
                def request():
                    token = key or Path(key_path).read_text(encoding="utf-8-sig").strip()
                    if not token.startswith("sk-") or not token.isascii() or not token.isprintable():
                        raise ValueError("Invalid model credentials")
                    return asyncio.run(ask(token, text, self.meter))
                self.start("等待回答", request, finish)
            return
        if self.mode == "提醒":
            minutes = simpledialog.askinteger("提醒", "多少分钟后提醒？", minvalue=1, maxvalue=1440)
            if not minutes:
                return
            return self.action(dict(action="remind", text=text, at=int(time.time()*1000)+minutes*60000))
        if self.mode == "查找":
            self.start("本机秘书", lambda: self.secretary.handle(text), self.action)
            return
        task = {"记下": dict(action="remember", text=text),
                "计算": dict(action="calculate", expression=text), "草稿": dict(action="draft", body=text)}
        self.action(task[self.mode])

    def action(self, task):
        try:
            if self.mode == "问 AI" and self.meter.last:
                self.hint.configure(text=self.meter.last)
            if not isinstance(task, dict):
                return self.show("AI", task.reply or "本轮已结束。")
            kind = task["action"]
            if kind == "personal":
                self.action(self.secretary.handle(task["prompt"], task["op"], task["terms"]))
            elif kind == "result":
                self.show("本机秘书", task["text"])
            elif kind == "export":
                if messagebox.askyesno("导出到本机？", task["preview"] + "\n\n将这些消息明文另存到 exports 目录？"):
                    target = output(self.root, task["body"])
                    self.show("已导出到本机", str(target))
                else:
                    self.show("已取消", "未导出任何记录。")
            elif kind == "recall":
                self.show("本机查找", self.knowledge.query(task.get("prompt", task["terms"][0]), task["terms"]))
            elif kind == "remember":
                if self.mode == "记下" or messagebox.askyesno("保存笔记？", task["text"]):
                    remember(self.notes, task["text"])
                    self.show("已记下", "可按关键词查找。")
            elif kind in ("storage", "calculate"):
                self.show("电脑工具", asyncio.run(self.desk.execute(task))["text"])
            elif kind == "draft":
                if messagebox.askyesno("保存加密草稿？", task["body"]):
                    async def save():
                        pending = await self.desk.execute(task)
                        return await self.desk.confirm(pending["ticket"])
                    if asyncio.run(save()) == "SAVED":
                        self.show("草稿已保存到 notes/drafts", task["body"])
                    else:
                        self.show("草稿", "无法确认保存状态。")
            elif kind == "remind" and "repeat" not in task:
                delay = task["at"] - int(time.time()*1000)
                if delay <= 0:
                    return self.show("提醒", "请选择未来的时间。")
                when = dt.datetime.fromtimestamp(task["at"]/1000)
                prompt = f"{when:%m 月 %d 日 %H:%M}  ·  {task['text']}"
                if self.mode == "提醒" or messagebox.askyesno("设一次提醒？", prompt):
                    self.knowledge.plan.add(task["text"], when)
                    self.show("已加密保存提醒", prompt)
            else:
                self.show("手机操作", "请在手机上处理该项，本机未执行。")
        except Exception as exc:
            self.show("未确认完成", "请核对输入或本机状态。 " + type(exc).__name__)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path, help="Private directory outside Git")
    parser.add_argument("--check", action="store_true", help="Run synthetic demo without a window")
    parser.add_argument("--example", action="store_true", help="Use a separate synthetic profile")
    parser.add_argument("--legacy-window", action="store_true", help="Open the archived 0.22 test harness explicitly")
    args = parser.parse_args()
    root = args.work.resolve()
    if args.example:
        root = root / "example"
        seed(root)
        from planner import Planner
        if not Planner(root).path.exists():
            Planner(root).enable(True)
    if args.check:
        missing = preflight(MemoryStore(root / "notes"))
        if missing:
            raise SystemExit("需要检查 " + "、".join(missing))
        with tempfile.TemporaryDirectory(dir=root) as temp:
            _, index, bucket = exercise(Path(temp), secrets.token_urlsafe(32))
            print(restored_text(index, bucket))
        return
    if not args.legacy_window:
        print("0.23 · 在手机上操作。后台启动见 docs/demo23.md，本机维护页 http://127.0.0.1:18445/")
        return
    window = tk.Tk()
    Desktop(window, root)
    window.mainloop()


if __name__ == "__main__":
    main()
