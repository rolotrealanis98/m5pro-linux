# SPDX-License-Identifier: MIT
"""The AirDrop BLE trigger, through BlueZ's mgmt socket (no bluetoothd change, no packages).

A sender advertises Apple manufacturer data type 0x05 so that receivers in Everyone mode start their AirDrop Bonjour
server on AWDL. airdrop-13 findings (macOS 27 receiver):
- the form that works for Everyone mode: 05 12, 8 zero bytes, version 01, four zero 2-byte contact hashes, 00
  (the v3 form with zero hashes is ignored);
- 100 ms interval (the 1.28 s default made the receiver drop us after ~15 s);
- no mgmt timeout (a non-zero one overflowed into a ~20 s controller duration); "stop" removes the instance;
- the receiving Mac keeps us "found" only while its display is on.
"""
import logging
import socket
import struct

log = logging.getLogger("airdrop.ble")

HCI_DEV_NONE = 0xFFFF
HCI_CHANNEL_CONTROL = 3
OP_ADD_EXT_ADV_PARAMS = 0x0054
OP_ADD_EXT_ADV_DATA = 0x0055
OP_REMOVE_ADVERTISING = 0x003F
EV_CMD_COMPLETE, EV_CMD_STATUS = 0x0001, 0x0002
PARAM_TIMEOUT, PARAM_INTERVALS, PARAM_TX_POWER = 1 << 13, 1 << 14, 1 << 15
INSTANCE = 5

ADV_V1 = bytes([0x17, 0xFF, 0x4C, 0x00, 0x05, 0x12]) + bytes(8) + b"\x01" + bytes(8) + b"\x00"


class BleError(OSError):
    pass


def _mgmt(sock, op, params, index=0):
    sock.send(struct.pack("<HHH", op, index, len(params)) + params)
    sock.settimeout(3)
    while True:
        ev = sock.recv(512)
        code, _idx, ln = struct.unpack("<HHH", ev[:6])
        if code in (EV_CMD_COMPLETE, EV_CMD_STATUS):
            rop, status = struct.unpack("<HB", ev[6:9])
            if rop == op:
                return status, ev[9:6 + ln]


def _open():
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
    s.bind((HCI_DEV_NONE, HCI_CHANNEL_CONTROL))
    return s


def start(interval_ms=100, instance=INSTANCE, index=0):
    units = int(interval_ms / 0.625)
    with _open() as s:
        p = struct.pack("<BIHHIIb", instance, PARAM_INTERVALS | PARAM_TX_POWER, 0, 0, units, units, 12)
        st, rp = _mgmt(s, OP_ADD_EXT_ADV_PARAMS, p, index)
        if st:
            raise BleError(f"mgmt add-ext-adv-params: status {st:#x} (Bluetooth off?)")
        st, rp = _mgmt(s, OP_ADD_EXT_ADV_DATA, struct.pack("<BBB", instance, len(ADV_V1), 0) + ADV_V1, index)
        if st:
            raise BleError(f"mgmt add-ext-adv-data: status {st:#x}")
    log.info("BLE AirDrop trigger on (instance %d, %d ms)", instance, interval_ms)


def stop(instance=INSTANCE, index=0):
    try:
        with _open() as s:
            st, _ = _mgmt(s, OP_REMOVE_ADVERTISING, bytes([instance]), index)
    except OSError as e:
        log.warning("BLE stop: %s", e)
        return False
    log.info("BLE AirDrop trigger off (status %#x)", st)
    return st in (0, 0x11)
