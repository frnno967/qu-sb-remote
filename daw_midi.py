"""Sends the DAW transport buttons to recording software on this computer. Mac only, standard library only.

The app shows up as a MIDI input called "Qu-SB Remote" (a CoreMIDI virtual source) that sends MIDI Machine
Control. This doesn't go through the mixer: a Qu-SB doesn't pass MMC it gets over the network on to USB.
"""
import ctypes
import struct
import sys

NAME = 'Qu-SB Remote'
UNIQUE_ID = 0x51755342      # fixed, so recording software recognises the port again after a restart
MMC = {'stop': 0x01, 'play': 0x02, 'ff': 0x04, 'rew': 0x05, 'record': 0x06}     # Logic Pro ignores pause (09)


class DawPort:
    """`ok` is False when there's no such port (not a Mac, or CoreMIDI refused)."""

    def __init__(self):
        self.ok = False
        self._source = ctypes.c_uint32()
        if sys.platform != 'darwin': return
        try: self._open()
        except (OSError, AttributeError): pass

    def _open(self):
        u32, ptr = ctypes.c_uint32, ctypes.c_void_p
        cf = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        cf.CFStringCreateWithCString.restype = ptr
        cf.CFStringCreateWithCString.argtypes = [ptr, ctypes.c_char_p, u32]
        self._midi = midi = ctypes.CDLL('/System/Library/Frameworks/CoreMIDI.framework/CoreMIDI')
        midi.MIDIClientCreate.argtypes = [ptr, ptr, ptr, ctypes.POINTER(u32)]
        midi.MIDISourceCreate.argtypes = [u32, ptr, ctypes.POINTER(u32)]
        midi.MIDIObjectSetIntegerProperty.argtypes = [u32, ptr, ctypes.c_int32]
        midi.MIDIReceived.argtypes = [u32, ctypes.c_char_p]
        self._now = ctypes.CDLL('/usr/lib/libSystem.B.dylib').mach_absolute_time
        self._now.restype = ctypes.c_uint64
        name = cf.CFStringCreateWithCString(None, NAME.encode(), 0x08000100)      # UTF-8
        client = u32()
        if midi.MIDIClientCreate(name, None, None, ctypes.byref(client)): return
        if midi.MIDISourceCreate(client, name, ctypes.byref(self._source)): return
        # fails if a second copy of the app is running: that one just gets a random id
        midi.MIDIObjectSetIntegerProperty(self._source, ptr.in_dll(midi, 'kMIDIPropertyUniqueID'), UNIQUE_ID)
        self.ok = True

    def send(self, cmd):
        if not self.ok or cmd not in MMC: return False
        data = bytes([0xF0, 0x7F, 0x7F, 0x06, MMC[cmd], 0xF7])
        # MIDIPacketList: packet count, then time, length and bytes (packed to 4 bytes)
        return self._midi.MIDIReceived(self._source, struct.pack('<IQH', 1, self._now(), len(data)) + data) == 0
