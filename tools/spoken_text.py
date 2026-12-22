"""Plain, brief speech copies. The full screen reply remains intact."""
import re,html

def plain(text):
    text=str(text or '')
    text=re.sub(r'\[(?:memory|note|segment|task|entry):\d+\]','',text)
    text=re.sub(r'```[\s\S]*?```','代码放在对话窗口里了。',text)
    text=re.sub(r'!\[[^\]]*\]\([^)]*\)','',text)
    text=re.sub(r'\[([^\]]+)\]\([^)]*\)',r'\1',text)
    text=re.sub(r'https?://\S+','',text)
    text=re.sub(r'<[^>]+>','',text)
    text=html.unescape(text)
    lines=[]
    for line in text.splitlines():
        if re.match(r'^\s*#{1,6}\s',line):continue
        if re.match(r'^\s*\|',line):continue
        line=re.sub(r'^\s*(?:#{1,6}\s*|>\s*|[-*+]\s+|\d+[.)、]\s*)','',line)
        line=re.sub(r'(?<=\d)\*(?=\d)','乘以',line)
        line=re.sub(r'[*`#]','',line)
        line=re.sub(r'(?<!\w)_+|_+(?!\w)','',line)
        line=line.strip()
        if line:lines.append(line)
    joined=re.sub(r'\s+',' ','。'.join(x.rstrip('。') for x in lines)).strip(' 。')
    return joined+('。' if lines and lines[-1].endswith('。') and joined else '')

def brief(text,limit=120):
    cleaned=plain(text)
    if not cleaned:return '详细内容放在对话窗口里了。'
    sentences=re.findall(r'.+?(?:[。！？!?]|(?<=[A-Za-z])\.(?=\s|$)|$)',cleaned)
    chosen=[];length=0
    for sentence in sentences:
        if len(chosen)>=2 or length+len(sentence)>limit:break
        chosen.append(sentence.strip());length+=len(sentence)
    if chosen:
        spoken=''.join(chosen)
        if len(chosen)<len(sentences):spoken=spoken.rstrip('。')+'。其余内容放在窗口里了。'
        return spoken
    # Avoid cutting an identifier or a long sentence into misleading fragments.
    return '这段内容比较长，我放在对话窗口里了，你可以直接查看。'
