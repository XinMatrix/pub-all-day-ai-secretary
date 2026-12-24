"""Small on-demand agenda and content-free, in-process reminders."""
import datetime as dt
import tkinter as tk
from tkinter import messagebox

from planner import agenda, briefing

BG, FG, MINT, CARD = "#13161b", "#eef2f4", "#80e2c1", "#232830"
FONT = ("Microsoft YaHei UI", 10)


def check(app):
    try:
        if app.busy or app.window.grab_current() is not None:
            return
        state = app.knowledge.plan.load()
        if state["active"]:
            rows = app.knowledge.rows()
        elif state["added"]:
            rows = app.knowledge.plan.merge([])
        else:
            return
        count, morning = app.knowledge.plan.check(rows, dt.datetime.now())
        if not count and not morning:
            return
        app.today.configure(text="今日  ·  "+(str(count) if count else "简报"))
        if app.window.state() == "withdrawn":
            return
        toast = tk.Toplevel(app.window, bg=CARD)
        toast.overrideredirect(True)
        toast.attributes("-topmost", True)
        toast.geometry(f"300x72+{max(0, toast.winfo_screenwidth()-330)}+{max(0,toast.winfo_screenheight()-155)}")
        def view():
            toast.destroy()
            app.window.deiconify()
            app.window.lift()
            show(app)
        title = f"有 {count} 项提醒" if count else "今日简报已准备好"
        tk.Button(toast, text=title + "    查看 ↗", font=FONT, command=view,
                  relief="flat", bg=CARD, fg=MINT).pack(expand=True, fill="both")
        toast.after(12000, toast.destroy)
    except Exception:
        app.today.configure(text="今日  ·  请检查")
    finally:
        app.window.after(30000, lambda: check(app))


def show(app):
    plan = app.knowledge.plan
    app.today.configure(text="今日")
    top = tk.Toplevel(app.window, bg=BG, padx=22, pady=18)
    top.title("今日  /  个人秘书")
    top.geometry("740x590")
    top.transient(app.window)
    top.grab_set()
    enabled = tk.BooleanVar(value=plan.load()["active"])
    tk.Checkbutton(top, text="每日简报、到期跟进和日程前 15 分钟提醒（运行期间）",
                   variable=enabled, command=lambda: plan.enable(enabled.get()), bg=BG, fg=MINT,
                   selectcolor=CARD, activebackground=BG, activeforeground=FG,
                   font=FONT).pack(anchor="w")
    summary = tk.Text(top, bg=BG, fg=FG, height=8, bd=0, wrap="char", font=FONT,
                      highlightthickness=0, spacing3=4)
    summary.pack(fill="x", pady=12)
    tk.Label(top, text="选择一项处理    /    仅更新本机状态，不修改手机日历或聊天记录",
             font=FONT, bg=BG, fg=MINT).pack(anchor="w")
    box = tk.Listbox(top, bg=CARD, fg=FG, selectbackground=MINT, selectforeground=BG,
                     bd=0, highlightthickness=0, font=FONT, activestyle="none", exportselection=False)
    box.pack(fill="both", expand=True, pady=10)
    bar = tk.Frame(top, bg=BG)
    bar.pack(fill="x")
    choices = []
    history = tk.BooleanVar(value=False)

    def refresh():
        rows = app.knowledge.rows()
        now = dt.datetime.now()
        choices.clear()
        box.delete(0, "end")
        summary.configure(state="normal")
        summary.delete("1.0", "end")
        summary.insert("end", briefing(rows, now))
        summary.configure(state="disabled")
        if history.get():
            for row in rows:
                if row.get("closed_at"):
                    choices.append(row)
                    box.insert("end", row["closed_at"].replace("T", " ") + "    " + row["text"])
        else:
            for at, tag, row in agenda(rows, now):
                choices.append(row)
                source = "记录于 " if row.get("candidate") and not row.get("later") else ""
                box.insert("end", f"{tag}    {source}{at:%m-%d %H:%M}    {row['text']}")
        complete.configure(text="恢复待办" if history.get() else "标记已处理")
        later.configure(state="disabled" if history.get() else "normal")

    def change(action):
        index = box.curselection()
        if not index:
            return
        selected = choices[index[0]]
        names = {"close": "标记已处理", "later": "15 分钟后提醒", "reopen": "恢复待办"}
        if messagebox.askyesno(names[action], selected["text"], parent=top):
            plan.change(selected, action, dt.datetime.now())
            refresh()

    def button(text, fn):
        control = tk.Button(bar, text=text, command=fn, font=FONT, bg=CARD, fg=FG, relief="flat",
                            padx=14, pady=7)
        control.pack(side="left", padx=(0, 10))
        return control
    complete = button("标记已处理", lambda: change("reopen" if history.get() else "close"))
    later = button("稍后 15 分钟", lambda: change("later"))
    tk.Checkbutton(bar, text="已处理", variable=history, command=refresh,
                   bg=BG, fg=FG, selectcolor=CARD, font=FONT).pack(side="left")
    button("关闭", top.destroy)
    refresh()
