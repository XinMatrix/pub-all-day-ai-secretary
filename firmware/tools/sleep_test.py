"""USB-only timer deep sleep smoke test. No power consumption measurement."""
import argparse
import time
import serial
import backup
import bench
import ble_test


def exercise(dev):
    bench.command(dev, "ping")
    if not any(line.startswith(("XM80 fw=0.3.0 ", "XM80 fw=0.4.0 ", "XM80 fw=0.5.0 ")) and "audio=idle wifi=off" in line
               for line in bench.command(dev, "status")):
        raise RuntimeError("Expected idle 0.3.0 to 0.5.0")
    if ble_test.board(dev)[1] == "2":
        raise RuntimeError("Close the active BLE link first")
    bench.command(dev, "ble off")
    time.sleep(.5)
    if ble_test.board(dev)[1:] != ("0", "0"):
        raise RuntimeError("Window not closed")
    dev.write(b"nap 5\n")
    if dev.readline().strip() != b"SLEEP timer=5":
        raise RuntimeError("Sleep request not accepted")
    start = time.monotonic()
    while time.monotonic()-start < 12:
        if dev.readline().startswith(b"READY XM80"):
            break
    else:
        raise RuntimeError("No ready signal after timer wake")
    elapsed = time.monotonic()-start
    bench.command(dev, "ble off")
    time.sleep(.4)
    if "WAKE timer=1" not in bench.command(dev, "wake") or not 4.8 < elapsed < 10:
        raise RuntimeError("Unexpected wake source or timing")
    bench.command(dev, "ping")
    if ble_test.board(dev)[1:] != ("0", "0"):
        raise RuntimeError("Radio still active")
    print(f"PASS timer wake, elapsed to ready {elapsed:.3f}s")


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
        exercise(dev)
