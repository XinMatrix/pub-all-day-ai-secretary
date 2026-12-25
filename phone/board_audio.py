"""One bounded 16 kHz question and a local Chinese TTS reply, in memory only."""
import asyncio
import base64
import ctypes as ct
import math
import os
import statistics
import subprocess
from array import array
from pathlib import Path

import aiohttp

SPEAK = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Speech
$voice=New-Object System.Speech.Synthesis.SpeechSynthesizer
$memory=New-Object System.IO.MemoryStream
try {
    $zh=$voice.GetInstalledVoices() | Where-Object {$_.Enabled -and $_.VoiceInfo.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
    if (!$zh) { throw 'zh-CN missing' }
    $voice.SelectVoice($zh.VoiceInfo.Name)
    $format=[System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000,[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen,[System.Speech.AudioFormat.AudioChannel]::Mono)
    $voice.SetOutputToAudioStream($memory,$format)
    $voice.Speak([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String([Console]::In.ReadToEnd())))
    $voice.SetOutputToNull()
    $memory.Position=0
    $memory.CopyTo([Console]::OpenStandardOutput())
} finally { $voice.Dispose(); $memory.Dispose() }
"""


async def synth(text):
    ps = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    child = await asyncio.create_subprocess_exec(
        str(ps), '-NoProfile', '-NonInteractive', '-Command', SPEAK, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        pcm, _ = await child.communicate(base64.b64encode(text.encode()))
        if child.returncode or not pcm or len(pcm) > 192000 or len(pcm) % 2:
            raise ValueError("speech duration")
        return pcm
    finally:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
            await child.wait()


def question(opus, frames):
    if len(frames) != 310:
        raise ValueError("missing capture")
    dec = opus.decoder()
    levels = []
    pcm = bytearray()
    for i, p in enumerate(frames):
        if len(p) != 60 or dec.lib.opus_decode(dec.state, p, 60, dec.output, 320, 0) != 320:
            raise ValueError("invalid Opus")
        if i >= 80:
            samples = ct.string_at(dec.output, 640)
            levels.append(math.sqrt(sum(v*v for v in array('h', samples))/320))
            if i >= 110:
                pcm.extend(samples)
    threshold = max(24, 3*statistics.median(levels[:30]))
    if sum(v > threshold for v in levels[30:]) < 5:
        return None
    return bytes(pcm)


def encode(opus, raw, db):
    if not -12 <= db <= 20 or len(raw) > 192000:
        raise ValueError("reply bounds")
    pcm = array('h', raw)
    peak = max(map(abs, pcm), default=0)
    if peak < 32:
        raise ValueError("silent reply")
    gain = min(4, 14000/peak) * 10**(db/20)
    for i, v in enumerate(pcm):
        scaled = gain*v
        if abs(scaled) > 14000:
            scaled = math.copysign(14000+6000*math.tanh((abs(scaled)-14000)/6000), scaled)
        pcm[i] = round(scaled)
    pcm.extend([0]*((-len(pcm))%320 + 640))
    lib = opus.lib
    I, P = ct.c_int, ct.c_void_p
    lib.opus_encoder_get_size.argtypes = [I]
    lib.opus_encoder_init.argtypes = [P, I, I, I]
    lib.opus_encoder_ctl.argtypes = [P, I, I]
    lib.opus_encode.argtypes = [P, P, I, P, I]
    enc = ct.create_string_buffer(lib.opus_encoder_get_size(1))
    if lib.opus_encoder_init(enc, 16000, 1, 2048):
        raise ValueError("Opus init")
    for req, value in [(4002, 24000), (4006, 0), (4016, 0), (4010, 3)]:
        if lib.opus_encoder_ctl(enc, req, value):
            raise ValueError("Opus settings")
    packets = []
    buf = ct.create_string_buffer(60)
    for i in range(0, len(pcm), 320):
        if lib.opus_encode(enc, (ct.c_int16*320).from_buffer(pcm, 2*i), 320, buf, 60) != 60:
            raise ValueError("Opus encode")
        packets.append(buf.raw)
    return packets


async def answer(lab, pcm, db, deepseek, dialogue):
    replies = []
    async def emit(_event, answer=None):
        if answer:
            replies.append(answer)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=19, sock_connect=6)) as client:
        decision = await deepseek(client, lab.key, pcm, emit, usage=lab.usage, prepare=dialogue)
    if (not decision or decision.action != 'reply' or decision.failed or
            len(replies) != 1 or len(replies[0]) > 45):
        raise ValueError("no short reply")
    raw = await synth(replies[0])
    return await asyncio.to_thread(encode, lab.opus, raw, db)
