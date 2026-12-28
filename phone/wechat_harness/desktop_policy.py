"""Local ownership of the Windows desktop. No command or input injection."""
from dataclasses import dataclass
from math import isfinite
from time import monotonic
IDLE_SECONDS=600
MANUAL_SECONDS=300

def eligible(seconds):
    return type(seconds) in (int,float) and isfinite(seconds) and seconds>=IDLE_SECONDS

@dataclass(frozen=True)
class Sample:
    last:int
    idle:float
    at:float

def windows_sample():
    import ctypes as c
    from ctypes.wintypes import DWORD
    class Info(c.Structure):
        _fields_=[('cbSize',DWORD),('dwTime',DWORD)]
    info=Info()
    info.cbSize=c.sizeof(info)
    if not c.windll.user32.GetLastInputInfo(c.byref(info)):raise PermissionError('idle unknown')
    now=c.windll.kernel32.GetTickCount() & 0xffffffff
    dt=(now-info.dwTime)&0xffffffff
    if dt>0x7fffffff:raise PermissionError('ambiguous last input')
    return Sample(info.dwTime,dt/1000,monotonic())

class Lease:
    """One task, one input generation. Grant creation is never an MCP tool."""
    def __init__(self,task,first,*,manual=False):
        if type(task)!=str or not task or type(manual)!=bool:raise PermissionError('invalid task')
        self.task=task
        self.first=first
        self.manual=manual
        self.ended=False
        self.check(task,first)
    def check(self,task,current):
        age=monotonic()-current.at
        if (self.ended or task!=self.task or not 0<=age<=1.5 or
            current.last!=self.first.last or type(current.last)!=int or
            current.at<self.first.at or not 0<=current.idle<2147484 or
            (self.manual and current.at-self.first.at>=MANUAL_SECONDS) or
            (not self.manual and not eligible(current.idle))):
            self.ended=True
            raise PermissionError('control returned to user')
    def finish(self):
        self.ended=True
