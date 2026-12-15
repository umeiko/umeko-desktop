"""Platform adapters. Input events are observed and always passed through."""

import ctypes as C
from ctypes import wintypes as W

from PySide6.QtCore import QAbstractNativeEventFilter, QSocketNotifier, Qt
from PySide6.QtGui import QWindow


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class RawDevice(C.Structure):
    _fields_ = [('page', W.USHORT), ('usage', W.USHORT), ('flags', W.DWORD), ('target', W.HWND)]


class RawHeader(C.Structure):
    _fields_ = [('kind', W.DWORD), ('size', W.DWORD), ('device', W.HANDLE), ('param', W.WPARAM)]


class RawKeyboardInput(C.Structure):
    _fields_ = [('make_code', W.USHORT), ('flags', W.USHORT), ('reserved', W.USHORT),
                ('key', W.USHORT), ('message', W.UINT), ('extra', W.ULONG)]


class RawInput(C.Structure):
    _fields_ = [('header', RawHeader), ('keyboard', RawKeyboardInput)]


class WindowsRawKeyboard(QAbstractNativeEventFilter):
    """One passive registration per process. Each consumer controls its own lifetime."""

    @classmethod
    def for_app(cls, app):
        if not hasattr(app, '_umekoRawKeyboard'):
            app._umekoRawKeyboard = cls(app)
        return app._umekoRawKeyboard

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.receiver = None
        self.clients = {}
        user = C.WinDLL('user32')
        self.register = bind(user, 'RegisterRawInputDevices', W.BOOL, C.POINTER(RawDevice), W.UINT, W.UINT)

    def subscribe(self, callback, *, needs_message=False):
        if not self.receiver:
            receiver = QWindow()
            receiver.setFlags(Qt.Tool)
            receiver.create()
            device = RawDevice(1, 6, 0x100, int(receiver.winId()))
            if not self.register(C.byref(device), 1, C.sizeof(device)):
                receiver.destroy()
                return False
            self.receiver = receiver
            self.handle = int(receiver.winId())
            self.app.installNativeEventFilter(self)
        self.clients[callback] = needs_message
        return True

    def unsubscribe(self, callback):
        self.clients.pop(callback, None)
        if self.receiver and not self.clients:
            self.app.removeNativeEventFilter(self)
            device = RawDevice(1, 6, 1, None)
            self.register(C.byref(device), 1, C.sizeof(device))
            self.receiver.destroy()
            self.receiver = None

    def nativeEventFilter(self, kind, pointer):
        event = W.MSG.from_address(int(pointer))
        if event.message == 0x00ff and event.hWnd == self.handle:
            for callback, needs_message in tuple(self.clients.items()):
                if needs_message:
                    callback(event)
                else:
                    callback()
        return False, 0


class WindowsKeyboard:
    def __init__(self, owner):
        self.owner = owner
        self.source = WindowsRawKeyboard.for_app(owner.app)
        user = C.WinDLL('user32')
        self.read = bind(user, 'GetRawInputData', W.UINT, W.HANDLE, W.UINT, C.c_void_p, C.POINTER(W.UINT), W.UINT)
        self.key_state = bind(user, 'GetAsyncKeyState', C.c_short, C.c_int)
        self.foreground = bind(user, 'SetForegroundWindow', W.BOOL, W.HWND)

    def start(self):
        return self.source.subscribe(self.on_input, needs_message=True)

    def on_input(self, event):
        raw = RawInput()
        size = W.UINT(C.sizeof(raw))
        if self.read(event.lParam, 0x10000003, C.byref(raw), C.byref(size), C.sizeof(RawHeader)) != 0xffffffff:
            key = raw.keyboard
            down = not key.flags & 1
            if raw.header.kind == 1 and key.key in (0x12, 0xa4, 0xa5):
                modified = any(self.key_state(code) < 0 for code in (0x11, 0x10, 0x5b, 0x5c))
                side = 0xa5 if key.key == 0xa5 or key.flags & 2 else 0xa4
                self.owner.alt(side, down, event.time, modified)
            elif down and key.key != 0xff:
                self.owner.gesture.interrupt()

    def activate(self, window, _timestamp):
        self.foreground(int(window.winId()))

    def close(self):
        self.source.unsubscribe(self.on_input)


EventPrefix = [('type', C.c_int), ('serial', C.c_ulong), ('sent', C.c_int), ('display', C.c_void_p)]
GenericPrefix = EventPrefix + [('extension', C.c_int), ('event_type', C.c_int)]


class XCookie(C.Structure):
    _fields_ = GenericPrefix + [('cookie', C.c_uint), ('data', C.c_void_p)]


class XRawEvent(C.Structure):
    _fields_ = GenericPrefix + [('time', C.c_ulong), ('device', C.c_int), ('source', C.c_int),
                                 ('detail', C.c_int), ('flags', C.c_int)]


class XClientMessage(C.Structure):
    _fields_ = EventPrefix + [('window', C.c_ulong), ('message_type', C.c_ulong),
                               ('format', C.c_int), ('data', C.c_long * 5)]


class XEvent(C.Union):
    _fields_ = [('cookie', XCookie), ('client', XClientMessage), ('padding', C.c_long * 24)]


class XMask(C.Structure):
    _fields_ = [('device', C.c_int), ('length', C.c_int), ('mask', C.POINTER(C.c_ubyte))]


class X11Keyboard:
    def __init__(self, owner):
        self.owner = owner
        self.display = self.notifier = None
        x11, xi = C.CDLL('libX11.so.6'), C.CDLL('libXi.so.6')
        ptr, integer, scalar = C.c_void_p, C.c_int, C.c_ulong
        self.open = bind(x11, 'XOpenDisplay', ptr, C.c_char_p)
        self.close_display = bind(x11, 'XCloseDisplay', integer, ptr)
        self.root = bind(x11, 'XDefaultRootWindow', scalar, ptr)
        self.connection = bind(x11, 'XConnectionNumber', integer, ptr)
        self.extension = bind(x11, 'XQueryExtension', integer, ptr, C.c_char_p, *([C.POINTER(integer)] * 3))
        self.version = bind(xi, 'XIQueryVersion', integer, ptr, C.POINTER(integer), C.POINTER(integer))
        self.select = bind(xi, 'XISelectEvents', integer, ptr, scalar, C.POINTER(XMask), integer)
        self.flush = bind(x11, 'XFlush', integer, ptr)
        self.pending = bind(x11, 'XPending', integer, ptr)
        self.next = bind(x11, 'XNextEvent', integer, ptr, C.POINTER(XEvent))
        self.event_data = bind(x11, 'XGetEventData', integer, ptr, C.POINTER(XCookie))
        self.free_event = bind(x11, 'XFreeEventData', None, ptr, C.POINTER(XCookie))
        self.keycode = bind(x11, 'XKeysymToKeycode', C.c_ubyte, ptr, scalar)
        self.keysym = bind(x11, 'XStringToKeysym', scalar, C.c_char_p)
        self.keymap = bind(x11, 'XQueryKeymap', integer, ptr, ptr)
        self.atom = bind(x11, 'XInternAtom', scalar, ptr, C.c_char_p, integer)
        self.send = bind(x11, 'XSendEvent', integer, ptr, scalar, integer, C.c_long, C.POINTER(XEvent))

    def start(self):
        self.display = self.open(None)
        if not self.display:
            return False
        code, event, error, major, minor = C.c_int(), C.c_int(), C.c_int(), C.c_int(2), C.c_int(2)
        if (not self.extension(self.display, b'XInputExtension', C.byref(code), C.byref(event), C.byref(error))
                or self.version(self.display, C.byref(major), C.byref(minor)) or (major.value, minor.value) < (2, 2)):
            return False
        self.opcode = code.value
        # XIAllMasterDevices, RawKeyPress (13), RawKeyRelease (14), RawButtonPress (15).
        events = (C.c_ubyte * 2)(0, 0xe0)
        selection = XMask(1, len(events), events)
        if self.select(self.display, self.root(self.display), C.byref(selection), 1):
            return False
        self.flush(self.display)
        self.alt_keys = self.lookup_keys(b'Alt_L', b'Alt_R')
        self.modifiers = self.lookup_keys(b'Control_L', b'Control_R', b'Shift_L', b'Shift_R',
                                          b'Super_L', b'Super_R', b'Meta_L', b'Meta_R',
                                          b'Hyper_L', b'Hyper_R', b'ISO_Level3_Shift') - self.alt_keys
        if not self.alt_keys:
            return False
        self.notifier = QSocketNotifier(self.connection(self.display), QSocketNotifier.Read, self.owner)
        self.notifier.activated.connect(self.drain)
        return True

    def lookup_keys(self, *symbols):
        return {self.keycode(self.display, self.keysym(symbol)) for symbol in symbols} - {0}

    def drain(self):
        event = XEvent()
        while self.pending(self.display):
            self.next(self.display, C.byref(event))
            cookie = event.cookie
            if cookie.type != 35 or cookie.extension != self.opcode or not self.event_data(self.display, C.byref(cookie)):
                continue
            try:
                raw = XRawEvent.from_address(cookie.data)
                if cookie.event_type in (13, 14) and raw.detail in self.alt_keys:
                    if not raw.flags & (1 << 16):  # XIKeyRepeat
                        keys = (C.c_ubyte * 32)()
                        self.keymap(self.display, keys)
                        modified = any(keys[key // 8] & (1 << (key % 8)) for key in self.modifiers)
                        self.owner.alt(raw.detail, cookie.event_type == 13, raw.time, modified)
                elif cookie.event_type in (13, 15):
                    self.owner.gesture.interrupt()
            finally:
                self.free_event(self.display, C.byref(cookie))

    def activate(self, window, timestamp):
        event = XEvent()
        event.client.type = 33  # ClientMessage
        event.client.display = self.display
        event.client.window = int(window.winId())
        event.client.message_type = self.atom(self.display, b'_NET_ACTIVE_WINDOW', 0)
        event.client.format = 32
        event.client.data[0] = 1  # Application, as defined by EWMH.
        event.client.data[1] = timestamp
        self.send(self.display, self.root(self.display), 0, (1 << 19) | (1 << 20), C.byref(event))
        self.flush(self.display)

    def close(self):
        if self.notifier:
            self.notifier.setEnabled(False)
            self.notifier.activated.disconnect(self.drain)
            self.notifier.deleteLater()
            self.notifier = None
        if self.display:
            self.close_display(self.display)
            self.display = None


class MacKeyboard:
    def __init__(self, owner):
        self.owner = owner
        self.tap = self.source = self.loop = None
        ptr, u32, u64 = C.c_void_p, C.c_uint32, C.c_uint64
        graphics = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
        core = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
        self.has_permission = bind(graphics, 'CGPreflightListenEventAccess', C.c_bool)
        self.request_permission = bind(graphics, 'CGRequestListenEventAccess', C.c_bool)
        callback_type = C.CFUNCTYPE(ptr, ptr, u32, ptr, ptr)
        self.callback = callback_type(self.receive)
        self.create = bind(graphics, 'CGEventTapCreate', ptr, u32, u32, u32, u64, callback_type, ptr)
        self.enable = bind(graphics, 'CGEventTapEnable', None, ptr, C.c_bool)
        self.flags = bind(graphics, 'CGEventGetFlags', u64, ptr)
        self.timestamp = bind(graphics, 'CGEventGetTimestamp', u64, ptr)
        self.field = bind(graphics, 'CGEventGetIntegerValueField', C.c_int64, ptr, u32)
        self.create_source = bind(core, 'CFMachPortCreateRunLoopSource', ptr, ptr, ptr, C.c_long)
        self.main_loop = bind(core, 'CFRunLoopGetMain', ptr)
        self.add_source = bind(core, 'CFRunLoopAddSource', None, ptr, ptr, ptr)
        self.remove_source = bind(core, 'CFRunLoopRemoveSource', None, ptr, ptr, ptr)
        self.invalidate = bind(core, 'CFMachPortInvalidate', None, ptr)
        self.release = bind(core, 'CFRelease', None, ptr)
        self.common_modes = ptr.in_dll(core, 'kCFRunLoopCommonModes')

    def start(self):
        # Session event tap, head insertion, listen-only. KeyDown invalidates chords.
        mask = sum(1 << kind for kind in (1, 3, 10, 12, 25))
        self.tap = self.create(1, 0, 1, mask, self.callback, None)
        if not self.tap:
            return False
        self.source = self.create_source(None, self.tap, 0)
        if not self.source:
            return False
        self.loop = self.main_loop()
        self.add_source(self.loop, self.source, self.common_modes)
        return True

    def receive(self, _proxy, kind, event, _context):
        if kind in (0xffffffff, 0xfffffffe):
            self.owner.gesture.held.clear()
            self.owner.gesture.interrupt()
            if kind == 0xfffffffe:  # Tap disabled by a timeout.
                self.enable(self.tap, True)
        elif kind == 12 and (key := self.field(event, 9)) in (58, 61):  # FlagsChanged, keyboard keycode
            flags = self.flags(event)
            modified = bool(flags & ((1 << 17) | (1 << 18) | (1 << 20) | (1 << 23)))
            self.owner.alt(key, bool(flags & (0x20 if key == 58 else 0x40)),
                           self.timestamp(event) // 1_000_000, modified)
        else:
            self.owner.gesture.interrupt()
        return event

    def activate(self, window, _timestamp):
        ptr = C.c_void_p
        objc = C.CDLL('/usr/lib/libobjc.A.dylib')
        lookup = bind(objc, 'objc_getClass', ptr, C.c_char_p)
        selector = bind(objc, 'sel_registerName', ptr, C.c_char_p)
        send = C.cast(objc.objc_msgSend, ptr).value
        app = C.CFUNCTYPE(ptr, ptr, ptr)(send)(lookup(b'NSApplication'), selector(b'sharedApplication'))
        activate = selector(b'activate')
        responds = C.CFUNCTYPE(C.c_bool, ptr, ptr, ptr)(send)
        if responds(app, selector(b'respondsToSelector:'), activate):
            C.CFUNCTYPE(None, ptr, ptr)(send)(app, activate)
        else:
            C.CFUNCTYPE(None, ptr, ptr, C.c_bool)(send)(app, selector(b'activateIgnoringOtherApps:'), True)
        window.requestActivate()

    def close(self):
        if self.source:
            self.remove_source(self.loop, self.source, self.common_modes)
            self.release(self.source)
            self.source = self.loop = None
        if self.tap:
            self.invalidate(self.tap)
            self.release(self.tap)
            self.tap = None
