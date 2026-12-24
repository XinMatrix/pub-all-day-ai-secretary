"""One foreground transfer with an explicit stop button. No persisted credentials."""
import io
import os
import queue
import threading
import time
import tkinter as tk

from tkinter import filedialog

from cryptography.exceptions import InvalidTag
from obs_credentials import read_pair
from memory_store import MemoryStore
from obs_drop import Batch, CloudError, Huawei

BG, FG, MINT = "#15181e", "#edf1f4", "#80e2c1"


def receive(root, values, events, cancel):
    bucket, endpoint, ak, sk, password, repeat, number = values
    cloud = None
    try:
        cloud = Huawei(root, bucket, endpoint, ak, sk)
        job = Batch(cloud, number or None)
        if number:
            job.unlock(password)
        else:
            if password != repeat:
                raise CloudError("两次密码不一致。")
            code = job.create(password)
            events.put(("ticket", (job.number, code)))
        deadline = time.monotonic() + 3600
        while not cancel.is_set():
            entries = job.ready()
            if entries:
                def progress(text):
                    if cancel.is_set():
                        raise CloudError("已停止接收，可凭批次编号继续。")
                    events.put(("status", text))
                progress("已收到手机完成通知")
                result = job.process(root, password, entries, progress)
                events.put(("ok", (result, job.number, cloud.requests, cloud.read, cloud.written)))
                return
            if time.monotonic() >= deadline:
                raise CloudError("本轮等待结束。如已上传，输入原批次编号继续接收。")
            events.put(("status", f"正在等手机上传  ·  电脑请求 {cloud.requests} 次  ·  每 15 秒复查"))
            cancel.wait(15)
        raise CloudError("接收已停止，已签发的手机授权到期后失效。")
    except InvalidTag:
        events.put(("error", "恢复密码错误或密文校验失败，未确认成功。"))
    except CloudError as exc:
        events.put(("error", str(exc)))
    except Exception as exc:
        # Third-party error strings may contain credentials or the complete signed URL.
        events.put(("error", "请检查依赖、网络或媒体格式，可用批次编号重试。 " + type(exc).__name__))
    finally:
        if cloud is not None:
            cloud.close()


def open_transfer(app):
    top = tk.Toplevel(app.window)
    top.title("从手机接收   /   华为云 OBS")
    top.configure(bg=BG, padx=20, pady=16)
    top.transient(app.window)
    top.grab_set()
    ui = dict(bg=BG, fg=FG, font=("Microsoft YaHei UI", 10))
    form = tk.Frame(top, bg=BG)
    form.pack(fill="x")
    labels = ["桶名", "区域 Endpoint", "访问密钥 AK", "秘密密钥 SK", "恢复密码", "新建时重复密码", "续收批次编号（可空）"]
    inputs = []
    for i, name in enumerate(labels):
        tk.Label(form, text=name, **ui).grid(row=i, column=0, sticky="w", pady=6)
        field = tk.Entry(form, width=38, show="●" if 2 <= i <= 5 else "", insertbackground=FG,
                         relief="flat", bg="#262d34", fg=FG, font=("Consolas", 11))
        field.grid(row=i, column=1, ipady=6)
        inputs.append(field)
    # Non-secret defaults are scoped to the launcher. Credentials stay blank.
    for field, key in zip(inputs[:2], ("SECRETARY_OBS_BUCKET", "SECRETARY_OBS_ENDPOINT")):
        field.insert(0, os.environ.get(key, "").strip())
    next(field for field in inputs if not field.get()).focus_set()
    info = tk.Label(top, text="新建时设置至少 10 位恢复密码。凭据仅在本次使用。\n"
                    "开始后会访问付费私有桶，并写入加密授权或识别结果。", **ui)
    info.pack(pady=8)
    picture = tk.Label(top, bg=BG)
    picture.pack()
    status = tk.Label(top, text="", wraplength=460, **ui)
    status.pack(pady=8)
    def import_csv():
        path = filedialog.askopenfilename(parent=top, title="选择本机的华为云访问密钥 CSV",
                                          filetypes=[("访问密钥", "*.csv")])
        if not path:
            return
        for field in inputs[2:4]:
            field.delete(0, "end")
        try:
            pair = read_pair(path)
        except (OSError, ValueError):
            status.configure(text="未导入，请选择只有一组 AK 和 SK 的 UTF-8 CSV。")
            return
        for field, value in zip(inputs[2:4], pair):
            field.insert(0, value)
        status.configure(text="已在本机导入。本次窗口关闭后需重新选择。")
        inputs[4].focus_set()

    tk.Button(form, text="从本机 CSV 导入 AK 和 SK", command=import_csv, relief="flat",
              bg="#262d34", fg=MINT, font=("Microsoft YaHei UI", 10), pady=5).grid(
                  row=len(labels), columnspan=2, sticky="ew", pady=5)
    events, cancel = queue.Queue(), threading.Event()
    running = False

    def close():
        if running:
            cancel.set()
            status.configure(text="正在停止，等待本次请求结束…")
        else:
            top.destroy()

    def poll():
        nonlocal running
        while not events.empty():
            kind, value = events.get_nowait()
            if kind == "ticket":
                import segno
                from PIL import Image, ImageTk
                number, code = value
                output = io.BytesIO()
                segno.make(code, micro=False, error="m").save(output, kind="png", scale=5, border=4)
                picture.image = ImageTk.PhotoImage(Image.open(output))
                picture.configure(image=picture.image)
                info.configure(text="仅限本人扫码，一小时有效，勿分享。\n桶  " + values_bucket + "\n批次  " + number)
            elif kind == "status":
                status.configure(text=value)
            else:
                running = False
                if kind == "ok":
                    (target, index, local), number, count, read, sent = value
                    app.recovered = MemoryStore(target)
                    app.choose("查找")
                    text = "\n\n".join(f["summary"] for f in index["files"])
                    app.show("已校验、识别并保存  ·  可查找或导出原件",
                             f"{text}\n\n批次 {number}\n电脑 {count} 次请求  ·  下载 {read:,} 字节"
                             f"  ·  上传 {sent:,} 字节\n费用以云账单为准  ·  本机副本 {local.folder.name}")
                    top.destroy()
                else:
                    picture.pack_forget()
                    status.configure(text=value)
                    control.configure(text="关闭")
                return
        top.after(150, poll)

    values_bucket = ""

    def begin():
        nonlocal running, values_bucket
        values = [f.get() if i in (4, 5) else f.get().strip() for i, f in enumerate(inputs)]
        if not all(values[:5]) or (not values[6] and (len(values[4]) < 10 or values[4] != values[5])):
            status.configure(text="请核对必填项和恢复密码，续收只需填写一次密码。")
            return
        running = True
        values_bucket = values[0]
        form.destroy()
        control.configure(text="停止接收", command=close)
        info.configure(text="正在连接私有桶…")
        threading.Thread(target=receive, args=(app.root, values, events, cancel), daemon=True).start()
        poll()

    control = tk.Button(top, text="开始按量接收", command=begin, bg=MINT, fg=BG,
                        relief="flat", font=("Microsoft YaHei UI", 11), pady=8)
    control.pack(fill="x")
    top.protocol("WM_DELETE_WINDOW", close)
