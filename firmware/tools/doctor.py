"""Read-only USB summary for the XM80 0.5.0 bench. No scan or audio I/O."""
import argparse
import io
import re
import time
from contextlib import redirect_stdout

import serial

import backup
import bench


def read(dev, command, prefix):
    # Never print arbitrary boot text or retain raw console logs.
    with redirect_stdout(io.StringIO()):
        lines = bench.command(dev, command)
    match = next((s for s in lines if s.startswith(prefix + " ")), None)
    if not match:
        raise RuntimeError("缺少预期状态，请检查主板版本和串口占用")
    return dict(re.findall(r"(\w+)=([\w.]+)", match))


def diagnosis(status, health):
    if status.get("fw") != "0.5.0" or status.get("chip") != "esp32s3":
        raise RuntimeError("当前工具只适配 XM80 0.5.0")
    advice = []
    if status.get("flash_read") != "ESP_OK" or status.get("flash") != "16777216":
        advice.append("Flash 状态异常。暂停升级，重新核实芯片与容量。")
    if status.get("psram") != "8388608" or int(health["psram_max"]) < 15000*84:
        advice.append("外部内存或连续可用空间不足。暂停长录音，检查 PSRAM 和内存占用。")
    outcome = health["outcome"]
    frames, ack = int(health["frames"]), int(health["ack"])
    if outcome == "delivered" and (not frames or ack != frames):
        advice.append("回执与帧数不符。不要自动重交，先核对接收端。")
    elif outcome == "delivered":
        advice.append("接收端已确认整段。本机测试不会发给 AI 服务。")
    elif outcome == "cancelled":
        advice.append("你已取消，未提交，无需重传。")
    elif outcome == "failed":
        if health["code"] == "ESP_ERR_TIMEOUT":
            advice.append("等待超时。检查蓝牙连接、保活与接收端确认。")
        elif health["code"] == "ESP_ERR_NO_MEM":
            advice.append("分配失败。检查可用内存与固件配置。")
        else:
            advice.append("会话异常。检查连接、USB 授权、麦克风和时钟。")
        if frames and ack == frames:
            advice.append("帧已到齐，最终回执未确认。先核实接收端，防止重复提交。")
        else:
            advice.append("没有完整回执。确认主板空闲后重新授权，不会恢复上次的片段。")
    elif outcome == "running":
        advice.append("当前会话仍在运行，不要另开客户端。")
    elif outcome == "none":
        advice.append("本次启动尚无手动录音。")
    else:
        raise ValueError("未知的手动录音状态")
    if int(health["tx_fail"]) or int(health["queue_full"]):
        advice.append("上一次数据流遇到队列或发送异常。检查距离、干扰和主机响应。")
    if int(health["busy_ticks"]):
        advice.append("蓝牙曾暂时忙，待发帧已留在队列。是否交付以最终回执为准。")
    return advice


def report(dev):
    status = read(dev, "status", "XM80")
    if status.get("fw") != "0.5.0":
        raise RuntimeError("请检查当前固件版本")
    health = read(dev, "health", "HEALTH")
    link = read(dev, "ble status", "BLE")
    label = {"0": "空闲", "1": "广播中", "2": "已连接"}
    print(f"固件 {status['fw']}  蓝牙{label[link['state']]}  音频 {status['audio']}  Wi-Fi {status['wifi']}")
    print(f"最近一次手动录音 {int(health['frames'])*.02:.2f} 秒，确认 {health['ack']} 帧，"
          f"重试 {health['retry']} 轮。本次启动共 {health['sessions']} 次，失败 {health['failed']} 次。")
    for remark in diagnosis(status, health):
        print(remark)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    port = parser.parse_args().port
    backup.verify_port(port)
    dev = serial.Serial(None, 115200, timeout=.5, write_timeout=1)
    dev.dtr = dev.rts = False
    dev.port = port
    with dev:
        time.sleep(2)
        dev.reset_input_buffer()
        report(dev)
