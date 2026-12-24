"""Serial bench tools for XM80. One command or one temporary Wi-Fi session."""
import argparse
import getpass
import ipaddress
import secrets
import re
import socket
import time
import sys

import serial

from backup import verify_port

PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def local_ip(value):
    address = ipaddress.IPv4Address(value)
    if not any(address in subnet for subnet in PRIVATE):
        raise ValueError("Choose a private IPv4 address of this PC")
    return str(address)


def validate_audio(lines, replay):
    for phase in (("level", "duplex") if replay else ("level",)):
        meters = [tuple(map(int, m.groups())) for line in lines
                  if (m := re.fullmatch(rf"METER {phase} frames=(\d+) peak=(\d+) mean_square=(\d+) clip=(\d+)", line))]
        if [m[0] for m in meters] != [25, 50, 75, 100, 125, 150]:
            raise RuntimeError("Missing 20 ms frame group")
        clocks = [int(m[1]) for line in lines if
                  (m := re.fullmatch(rf"CLOCK {phase} samples=48000 elapsed_us=(\d+) rx_overflow=0", line))]
        if len(clocks) != 1 or abs(clocks[0] - 3000000) > 150000:
            raise RuntimeError("Unstable sample clock or overflow")
        if phase == "level" and not any(m[1] for m in meters):
            raise RuntimeError("ADC all zero. Check headset selection, jumpers and data input")
        if any(m[3] for m in meters):
            print("WARN: clipping detected, check microphone gain")


def command(dev, text, timeout=5):
    dev.write(text.encode("ascii") + b"\n")
    deadline = time.monotonic() + timeout
    pong = False
    lines = []
    while time.monotonic() < deadline:
        line = dev.readline().decode("ascii", "replace").strip()
        if not line:
            continue
        if line.startswith(("HEALTH ", "LEVEL ", "NOTE ", "ECHO ", "BLE ", "PONG ", "XM80 ", "ACK ", "SCAN ", "BEGIN ", "METER ", "CLOCK ", "END ", "RESULT ")):
            print(line)
        lines.append(line)
        if line == "PONG XM80":
            pong = True
        if line.startswith("RESULT "):
            if line != "RESULT ESP_OK" or (text == "ping" and not pong):
                raise RuntimeError("Board rejected command")
            if text not in ("level", "replay"):
                return lines
        if text in ("level", "replay") and line.startswith("END audio "):
            if line != "END audio ESP_OK shutdown=ESP_OK":
                raise RuntimeError("Check audio timing, wiring and codec shutdown")
            validate_audio(lines, text == "replay")
            return lines
    raise TimeoutError("No complete XM80 reply")


def join_command(ssid, password):
    ssid, password = ssid.encode(), password.encode()
    if not (1 <= len(ssid) <= 32 and 8 <= len(password) <= 63) or b"\0" in ssid + password:
        raise ValueError("Check Wi-Fi credentials")
    return f"join {ssid.hex()} {password.hex()}"


def wifi(dev, address):
    ip = local_ip(address)
    if not sys.stdin.isatty():
        raise RuntimeError("Use an interactive local terminal to protect credentials.")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((ip, 38880))
        sock.settimeout(4)
        tag = secrets.token_hex(16)
        line = join_command(input("SSID: "), getpass.getpass("WPA2 password (not saved): "))
        try:
            command(dev, line, 20)
            dev.write(f"check {ip} {tag}\n".encode())
            data, peer = sock.recvfrom(128)
            if data != tag.encode():
                raise RuntimeError("Unexpected UDP response")
            sock.sendto(data, peer)
            if dev.readline().strip() != b"RESULT ESP_OK":
                raise RuntimeError("Return packet not acknowledged")
            print("PC <-> board UDP echo OK")
        finally:
            dev.write(b"off\n")


def run(dev, action, pc=None):
    command(dev, "ping")
    if action == "selftest":
        status = command(dev, "status")
        if not any(re.match(r"XM80 fw=0\.[12345]\.0 chip=esp32s3 cores=2 flash=16777216 flash_read=ESP_OK psram=8388608 free=\d+ audio=idle wifi=off ", x) for x in status):
            raise RuntimeError("Unexpected target, memory, radio or audio state")
        result = command(dev, "scan", 12)
        if not any(re.fullmatch(r"SCAN count=\d+", x) for x in result):
            raise RuntimeError("Missing Wi-Fi scan result")
        if not any("audio=idle wifi=off" in x for x in command(dev, "status")):
            raise RuntimeError("Radio not released")
        print("PASS XM80 board self-test")
    elif action == "wifi":
        wifi(dev, pc)
    elif action in ("level", "replay"):
        command(dev, "probe")
        try:
            command(dev, action, 13)
        finally:
            dev.write(b"stop\n")
    else:
        command(dev, action, 12)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", required=True)
    ap.add_argument("action", choices=["health", "level check", "echo check", "voice status", "cut", "ble on", "ble off", "ble status", "selftest", "status", "scan", "probe", "level", "replay", "stop", "wifi", "led 48", "led 38"])
    ap.add_argument("--pc", help="IPv4 address of this PC for temporary UDP echo")
    opts = ap.parse_args()
    if opts.action == "wifi" and not opts.pc:
        ap.error("wifi requires --pc")
    verify_port(opts.port)
    device = serial.Serial(port=None, baudrate=115200, timeout=0.5, write_timeout=1)
    device.dtr = device.rts = False
    device.port = opts.port
    with device:
        time.sleep(2)
        device.reset_input_buffer()
        run(device, opts.action, opts.pc)
