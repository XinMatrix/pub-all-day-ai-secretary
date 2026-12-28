"""Read-only DSH probe. Fixed method set, no input or window activation."""
from harness import Runtime,ROOT
from harness import CODE
def safe_environment():
    return {k:v for k,v in os.environ.items() if k.upper() in
            ('SYSTEMROOT','WINDIR','TMP','TEMP','LOCALAPPDATA','USERPROFILE','PATH','COMSPEC','APPDATA','PROGRAMDATA','SYSTEMDRIVE','PROCESSOR_ARCHITECTURE','PROGRAMFILES','PATHEXT')}

from desktop_policy import windows_sample,Lease

import json,re,os,subprocess,sys,secrets,time
from pathlib import Path

APP=Path(r'C:\Program Files\Tencent\Weixin\Weixin.exe')
def clean_name(s):
    return re.sub(r'[\s\-·•.]','',s)

def local_ocr(path,*,bubbles=False):
    p=subprocess.run([os.environ['SYSTEMROOT']+r'\System32\WindowsPowerShell\v1.0\powershell.exe','-NoProfile','-NonInteractive',
        '-File',str(CODE/'read_areas.ps1'),'-Image',str(path),*(['-Bubbles'] if bubbles else [])],capture_output=True,timeout=18,creationflags=subprocess.CREATE_NO_WINDOW)
    if p.returncode:
        msg=p.stderr.decode('utf8','ignore')
        fault=re.search(r'OCR_FAIL [0-9]+ [A-Za-z0-9_]+ [A-Za-z0-9,._-]+',msg)
        if fault:raise RuntimeError(fault[0])
        line=re.search(r'read_areas\.ps1:(\d+)',msg)
        errors=re.findall(r'\b[A-Za-z0-9]+(?:Exception|Error)\b|0x[0-9A-Fa-f]{8}|\blayout\b',msg)
        raise RuntimeError('local OCR failed: '+str(p.returncode)+' line '+(line[1] if line else '?')+' '+' '.join(errors[:3]))
    return json.loads(p.stdout.decode('utf-8-sig'))

class Wx(Runtime):
    def __init__(self,temp,lease):
        self.temp=temp
        self.lease=lease
        self.ask=False
        env=safe_environment()
        env.update(DSH_HOME=str(temp),DSH_PERMISSION_MODE='read-only',DSH_CUA_WORKSPACE=str(temp/'workspace'),
            DSH_CUA_CONSENT='elicit',TEMP=str(temp),TMP=str(temp))
        super().__init__('cua-mcp',cua_env=env)
    def check(self):
        self.lease.check('wechat',windows_sample())
        if (self.temp/'stop').exists():raise PermissionError('cancelled')
    def elicitation(self,p):
        self.check()
        msg=p.get('message','')
        choices=p.get('requestedSchema',{}).get('properties',{}).get('decision',{}).get('enum',[])
        if (self.ask and 'Allow for this session' in choices and
            re.match(r'^Allow computer use to launch if needed, read, capture, and control (微信|WeChat|Weixin|Weixin\.exe)\?',msg,re.I)
            and not re.search(r'mouse|keyboard|system input',msg,re.I)):
            self.ask=False
            return dict(action='accept',content=dict(decision='Allow for this session'))
        return dict(action='cancel')
    description='Read the approved current Weixin window only'
    def read(self,program):
        self.check()
        out=self.call('tools/call',dict(name='cua_run_code',arguments=dict(code=program,description=self.description,timeoutMs=22000)),limit=32)
        self.check()
        raw=' '.join(c.get('text','') for c in out.get('content',[]) if c['type']=='text')
        if out.get('isError') or 'WXJSON' not in raw:
            flags=[k for k in ['LOCKED','NOT_FOUND','APP_DENIED','PERMISSION','WINDOW','sandbox','cancel','ACCESS','timeout','unavailable','closed','denied','No match'] if k in raw]
            raise RuntimeError('No observation '+str(flags))
        return json.JSONDecoder().raw_decode(raw.split('WXJSON',1)[1].lstrip())[0]
    def initialize(self):
        self.call('initialize',dict(protocolVersion='2025-06-18',capabilities={'elicitation':{'form':{}}},clientInfo=dict(name='XM80Read',version='1')))
        self.send(dict(method='notifications/initialized'))
    def observe(self,guide):
        self.initialize()
        return self.visible(guide)
    def visible(self,guide):
        m=self.read(r"""
const wxCaps=await cua.getCapabilities()
if(wxCaps.sessionLocked!==false) throw Error("LOCKED")
const wxList=(await cua.listApps()).filter(x=>x.isRunning && /^(微信|WeChat|Weixin|Weixin\.exe)$/i.test(x.displayName))
console.log('WXJSON',JSON.stringify(wxList.length))
""")
        if m!=1:raise RuntimeError('expected one running Weixin app, got '+str(m))
        self.ask=True
        try:
            info=self.read("""
const wxApp=await cua.getApp(%s)
const wxWindows=async()=> (await wxApp.getWindows()).filter(w=>w.isOnScreen && /^(微信|WeChat|Weixin)$/i.test(w.title) && w.bounds.width>650 && w.bounds.height>410)
const wxMatches=await wxWindows()
console.log('WXJSON',JSON.stringify({matches:wxMatches.length}))
"""%json.dumps(str(APP)))
        finally:self.ask=False
        if info['matches']!=1:raise RuntimeError('not exactly one visible chat window')
        meta=self.read("""
const wxWin=await wxApp.getWindow(wxMatches[0].windowId)
const wxTree=await wxWin.getAccessibilityTree({maxElements:100})
console.log('WXJSON',JSON.stringify({nodes:wxTree.split('\\n').length}))
""")
        print('DSH UIA nodes',meta['nodes'],file=sys.stderr,flush=True)
        try:
            guide.send('hide')
            time.sleep(.09)
            frame=self.read("""
const wxNow=await wxWindows()
if((await cua.getCapabilities()).sessionLocked!==false||wxNow.length!==1||wxNow[0].windowId!==wxWin.windowId)throw Error('WINDOW')
const wxShot=await wxWin.getScreenshot()
console.log('WXJSON',JSON.stringify({width:wxShot.width,height:wxShot.height}))
""")
        finally:
            if not (self.temp/'stop').exists():guide.send('read')
        print('DSH frame',frame,file=sys.stderr,flush=True)
        files=[]
        for p in (self.temp/'attachments').rglob('*'):
            if p.is_file() and re.fullmatch('[0-9a-f]{64}',p.name):
                with p.open('rb') as f:
                    if f.read(8)==b'\x89PNG\r\n\x1a\n':files.append(p)
        if len(files)!=1:raise RuntimeError('expected one local attachment')
        return files[0]
