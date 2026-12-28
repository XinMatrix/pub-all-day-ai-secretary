"""Opt-in XM80 0.5.1/0.5.2 transport. Only fixed commands may reach the serial port."""
import os
import re
import secrets
import time

class Board:
    def __init__(self, port):
        self.port = port
        self.dev = None
        self.owned = False
        self.last_stats = {}
        self.link_output = False
        self.renew_phase = ""
        self.output_counts = {"warm": 0, "cold": 0}

    def lines(self, seconds):
        until = time.monotonic() + seconds
        pending = b""
        while time.monotonic() < until:
            pending += self.dev.readline(1025)
            if len(pending) > 1024:
                raise ValueError("serial length")
            if pending.endswith(b'\n'):
                line = pending.decode("ascii", "replace").strip()
                if line in ("HP link=warm", "HP link=cold"):
                    self.output_counts[line[8:]] += 1
                if line.startswith("VOICE sent="):
                    self.last_stats = {k:int(v) for k,v in re.findall(r"(\w+)=(\d+)", line)
                                       if k in ("sent", "rx", "decoded", "starts", "reject", "gap", "bad", "tx_fail", "overflow", "full")}
                yield line
                pending = b""
        raise TimeoutError("board timeout")

    def command(self, command, pattern=None):
        self.dev.write(command.encode("ascii") + b"\n")
        found = None
        for line in self.lines(3):
            if pattern and (match := re.fullmatch(pattern, line)):
                found = match
            if line.startswith("RESULT "):
                if line != "RESULT ESP_OK" or (pattern and not found):
                    raise ValueError("board refused")
                return found

    def status(self):
        return self.command("ble status", r"BLE name=(XM80[0-9A-F]{4}) state=([012]) window=([01])").groups()

    def idle(self):
        status = self.command("status", r"XM80 fw=(0\.5\.[12]) chip=esp32s3 .*flash_read=ESP_OK .*audio=idle wifi=off .*")
        self.link_output = status[1] == "0.5.2"

    def open(self):
        import serial
        from serial.tools.list_ports import comports
        if (os.name != "nt" or not re.fullmatch(r"COM[1-9]\d{0,2}", self.port) or
                [p.device for p in comports() if (p.vid, p.pid) == (0x1a86, 0x7523)] != [self.port]):
            raise ValueError("USB identity")
        dev = serial.Serial(port=None, baudrate=115200, timeout=.2, write_timeout=1)
        dev.dtr = dev.rts = False
        dev.port = self.port
        dev.open()
        self.dev = dev
        time.sleep(2)
        dev.reset_input_buffer()
        self.command("ping", "PONG XM80")
        self.idle()
        name, state, _ = self.status()
        if state == "2":
            raise ValueError("board busy")
        self.owned = True
        self.command("ble on")
        return name

    def connected(self, name):
        if self.status() != (name, "2", "1"):
            raise ValueError("not connected")

    def standby(self, name):
        """Renew only the Bluetooth window. Never arm or probe the microphone."""
        self.connected(name)
        self.idle()
        self.command("ble on")

    def audio_device(self, name):
        self.connected(name)
        self.idle()
        self.command("probe", r"ACK 0x1a; .*")
        key = secrets.token_bytes(32)
        mode = "voice link " if self.link_output else "voice live "
        nonce = self.command(mode + key.hex(), r"VOICE nonce=([a-f0-9]{16})")
        return key + bytes.fromhex(nonce[1])

    def renew(self):
        self.renew_phase = "段尾校验"
        stats = self.result(None)
        self.renew_phase = "帧数检查"
        if not 1200 <= stats.get('sent', 0) <= 1500:
            raise ValueError("unexpected live duration")
        time.sleep(.08)
        self.renew_phase = "空闲确认"
        self.idle()
        self.renew_phase = "蓝牙续期"
        self.command("ble on")
        self.renew_phase = ""

    def result(self, count):
        stats = {}
        for line in self.lines(4):
            if line.startswith("VOICE sent="):
                stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
            if line.startswith("END voice "):
                if count is None:
                    self.renew_phase = "段尾状态" if line != "END voice ESP_OK shutdown=ESP_OK" else "传输计数"
                if (line != "END voice ESP_OK shutdown=ESP_OK" or (count is not None and stats.get('rx') != count) or
                        any(stats.get(k) != 0 for k in 'overflow bad reject gap tx_fail full'.split()) or
                        (count == 0 and stats.get("sent", 0) < 310) or
                        (count and (stats.get("starts") != 1 or stats.get("decoded", 0) < count))):
                    raise ValueError("board counters")
                return stats

    def close(self):
        if self.dev:
            try:
                if self.owned:
                    self.command("stop")
                    for _ in range(15):
                        time.sleep(.1)
                        if self.status()[1:] == ("0", "0"):
                            self.idle()
                            return
                    raise ValueError("board shutdown")
            finally:
                self.dev.close()
