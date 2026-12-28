"""Only expose non-content state of the installed Weixin main window to the local MCP adapter."""
import ctypes as c
from ctypes import wintypes as wt
from dataclasses import dataclass
from pathlib import Path
from wx_observe import APP
import os

user=c.WinDLL('user32',use_last_error=True)
kernel=c.WinDLL('kernel32',use_last_error=True)
def api(lib,name,types,res=wt.BOOL):
    f=getattr(lib,name)
    f.argtypes=types
    f.restype=res
    return f
H=wt.HWND
P=c.POINTER
CB=c.WINFUNCTYPE(wt.BOOL,H,wt.LPARAM)
enum=api(user,'EnumWindows',[CB,wt.LPARAM])
pid_for=api(user,'GetWindowThreadProcessId',[H,P(wt.DWORD)],wt.DWORD)
title=api(user,'GetWindowTextW',[H,wt.LPWSTR,c.c_int],c.c_int)
classname=api(user,'GetClassNameW',[H,wt.LPWSTR,c.c_int],c.c_int)
bounds=api(user,'GetWindowRect',[H,P(wt.RECT)])
visible=api(user,'IsWindowVisible',[H])
iconic=api(user,'IsIconic',[H])
zoomed=api(user,'IsZoomed',[H])
enabled=api(user,'IsWindowEnabled',[H])
active=api(user,'GetForegroundWindow',[],H)
open_process=api(kernel,'OpenProcess',[wt.DWORD,wt.BOOL,wt.DWORD],wt.HANDLE)
query=api(kernel,'QueryFullProcessImageNameW',[wt.HANDLE,wt.DWORD,wt.LPWSTR,P(wt.DWORD)])
close_process=api(kernel,'CloseHandle',[wt.HANDLE])
def installed(pid):
    p=open_process(0x1000,False,pid)
    if not p:return False
    try:
        b=c.create_unicode_buffer(1024)
        n=wt.DWORD(1024)
        return bool(query(p,0,b,c.byref(n))) and os.path.normcase(b.value)==os.path.normcase(str(APP))
    finally:close_process(p)
@dataclass(frozen=True)
class Window:
    handle:int
    pid:int
    cls:str
    rect:tuple
    shown:bool
    mini:bool
    maxi:bool
    usable:bool
    @property
    def mode(self):
        if not self.shown:return 'hidden'
        if self.mini:return 'minimized'
        return 'maximized' if self.maxi else 'visible'
    @property
    def identity(self):
        return self.handle,self.pid,self.cls

def weixin():
    found=[]
    @CB
    def visit(h,unused):
        t=c.create_unicode_buffer(96)
        if not title(h,t,len(t)) or t.value not in ('微信','Weixin','WeChat'):return True
        p=wt.DWORD()
        if not pid_for(h,c.byref(p)) or not installed(p.value):return True
        rect=wt.RECT()
        cl=c.create_unicode_buffer(120)
        if bounds(h,c.byref(rect)) and classname(h,cl,len(cl)):
            found.append(Window(h,p.value,cl.value,(rect.left,rect.top,rect.right-rect.left,rect.bottom-rect.top),
                bool(visible(h)),bool(iconic(h)),bool(zoomed(h)),bool(enabled(h))))
        return True
    if not enum(visit,0):raise OSError('window enumeration failed')
    return found
def primary():
    targets=[w for w in weixin() if w.cls.startswith('Qt') and w.cls.endswith('QWindowIcon')
             and (w.mini or (w.rect[2]>650 and w.rect[3]>410))]
    if len(targets)!=1 or not targets[0].usable:raise RuntimeError('ambiguous_window')
    return targets[0]

def checked(snapshot):
    now=primary()
    if now.identity!=snapshot.identity:raise RuntimeError('changed_window')
    return now

def transition(w,mode):
    import time
    if checked(w)!=w:raise RuntimeError('stale_window')
    if mode=='show':
        cmd=4 if w.mini else 8
    elif mode=='hidden':cmd=0
    elif mode=='minimized':cmd=7
    else:raise ValueError('unsupported transition')
    show=api(user,'ShowWindowAsync',[H,c.c_int])
    if not show(w.handle,cmd):raise RuntimeError('dispatch_failed')
    for _ in range(30):
        time.sleep(.08)
        current=checked(w)
        if (mode=='show' and current.shown and not current.mini) or mode==current.mode:
            time.sleep(.24)
            return checked(w)
    raise RuntimeError('window_timeout')

def restore(initial):
    current=checked(initial)
    if current.mode!=initial.mode and initial.mode in ('hidden','minimized'):
        if not current.shown or current.mini:raise RuntimeError('unexpected_change')
        current=transition(current,initial.mode)
    return current==initial
