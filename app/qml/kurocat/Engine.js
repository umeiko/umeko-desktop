// Generated from qianyiai/KuroCat 97bb22b018258261e760a9103b24315905152ca4 (MIT). See LICENSE.
var Kuro = {}; function returnClass(renderer) { Kuro.KuroCatEngine = renderer }
var performance = { now: function() { return Date.now() } }
var window = {devicePixelRatio:1,addEventListener:function(){},clearTimeout:function(){}};
(() => {
  var __defProp = Object.defineProperty;
  var __defProps = Object.defineProperties;
  var __getOwnPropDescs = Object.getOwnPropertyDescriptors;
  var __getOwnPropSymbols = Object.getOwnPropertySymbols;
  var __hasOwnProp = Object.prototype.hasOwnProperty;
  var __propIsEnum = Object.prototype.propertyIsEnumerable;
  var __defNormalProp = (obj, key, value) => key in obj ? __defProp(obj, key, { enumerable: true, configurable: true, writable: true, value }) : obj[key] = value;
  var __spreadValues = (a, b) => {
    for (var prop in b || (b = {}))
      if (__hasOwnProp.call(b, prop))
        __defNormalProp(a, prop, b[prop]);
    if (__getOwnPropSymbols)
      for (var prop of __getOwnPropSymbols(b)) {
        if (__propIsEnum.call(b, prop))
          __defNormalProp(a, prop, b[prop]);
      }
    return a;
  };
  var __spreadProps = (a, b) => __defProps(a, __getOwnPropDescs(b));
  var __publicField = (obj, key, value) => __defNormalProp(obj, typeof key !== "symbol" ? key + "" : key, value);

  // src/macbookLayout.ts
  var VK_MAC_FN = 319;
  var letters = (row2) => [...row2].map((letter) => [letter.toLowerCase(), letter, letter.charCodeAt(0)]);
  var modifierBubbles = {
    command: "\u2318",
    option: "\u2325",
    control: "\u2303",
    "caps lock": "\u21EA"
  };
  function row(index, caps) {
    let start = 0;
    return caps.map(([id, label, vk, uWidth = 1]) => {
      var _a;
      const key = {
        id,
        label,
        bubble: (_a = modifierBubbles[label]) != null ? _a : label || "Space",
        row: index,
        uStart: start,
        uWidth,
        vkCodes: Array.isArray(vk) ? vk : [vk]
      };
      start += uWidth;
      return key;
    });
  }
  var functionKeys = Array.from({ length: 12 }, (_, index) => {
    const media = [177, 179, 176, 173, 174, 175];
    const codes = [112 + index];
    codes.push(index < 6 ? 320 + index : media[index - 6]);
    return [`f${index + 1}`, `F${index + 1}`, codes, 13.5 / 13];
  });
  var MACBOOK_LAYOUT = {
    id: "macbook",
    totalUnits: 15,
    totalRows: 6,
    keys: [
      ...row(0, [["esc", "esc", 27, 1.5], ...functionKeys, ["touchid", "Touch ID", [], 13.5 / 13]]),
      ...row(1, [
        ["grave", "`", 192],
        ...letters("1234567890"),
        ["minus", "-", 189],
        ["equal", "=", 187],
        ["bs", "\u232B", 8, 2]
      ]),
      ...row(2, [
        ["tab", "tab", 9, 1.5],
        ...letters("QWERTYUIOP"),
        ["lb", "[", 219],
        ["rb", "]", 221],
        ["bslash", "\\", 220, 1.5]
      ]),
      ...row(3, [
        ["caps", "caps lock", 20, 1.75],
        ...letters("ASDFGHJKL"),
        ["semi", ";", 186],
        ["quote", "'", 222],
        ["enter", "\u21A9\uFE0E", [13, 269], 2.25]
      ]),
      ...row(4, [
        ["lshift", "\u21E7", [160, 16], 2.25],
        ...letters("ZXCVBNM"),
        ["comma", ",", 188],
        ["dot", ".", 190],
        ["slash", "/", 191],
        ["rshift", "\u21E7", 161, 2.75]
      ]),
      ...row(5, [
        ["fn", "fn", VK_MAC_FN],
        ["lctrl", "control", [162, 17, 163]],
        ["loption", "option", [164, 18]],
        ["lcommand", "command", 91, 1.25],
        ["space", "", 32, 5.5],
        ["rcommand", "command", 92, 1.25],
        ["roption", "option", 165],
        ["left", "\u2190", 37]
      ]),
      { id: "up", label: "\u2191", bubble: "\u2191", row: 5, rowSpan: 0.5, uStart: 13, uWidth: 1, vkCodes: [38] },
      { id: "down", label: "\u2193", bubble: "\u2193", row: 5, rowY: 5.5, rowSpan: 0.5, uStart: 13, uWidth: 1, vkCodes: [40] },
      { id: "right", label: "\u2192", bubble: "\u2192", row: 5, uStart: 14, uWidth: 1, vkCodes: [39] }
    ]
  };

  // src/keyboardLayout.ts
  function isKeyboardLayoutId(raw) {
    return raw === "65" || raw === "98" || raw === "108" || raw === "macbook";
  }
  function normalizeKeyboardLayout(raw) {
    return isKeyboardLayoutId(raw) ? raw : "65";
  }
  var VK_NUMPAD_ENTER = 269;
  var IS_MAC = typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || navigator.userAgent);
  var SPACE_ROW_65_WIN = [
    { id: "lctrl", label: "Ctrl", bubble: "Ctrl", row: 4, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17] },
    { id: "lwin", label: "Win", bubble: "Win", row: 4, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [91, 92] },
    { id: "lalt", label: "Alt", bubble: "Alt", row: 4, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 4, uStart: 3.75, uWidth: 6.25, vkCodes: [32] },
    { id: "ralt", label: "Alt", bubble: "Alt", row: 4, uStart: 10, uWidth: 1, accent: "mod", vkCodes: [165, 163] }
  ];
  var SPACE_ROW_65_MAC = [
    { id: "lctrl", label: "\u2303", bubble: "\u2303", row: 4, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17, 163] },
    { id: "lalt", label: "\u2325", bubble: "\u2325", row: 4, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "lwin", label: "\u2318", bubble: "\u2318", row: 4, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [91] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 4, uStart: 3.75, uWidth: 5.25, vkCodes: [32] },
    { id: "rwin", label: "\u2318", bubble: "\u2318", row: 4, uStart: 9, uWidth: 1, accent: "mod", vkCodes: [92] },
    { id: "ralt", label: "\u2325", bubble: "\u2325", row: 4, uStart: 10, uWidth: 1, accent: "mod", vkCodes: [165] }
  ];
  var KEYBOARD_KEYS_65 = [
    // Row 0: Esc + 1..0 + - + = + Backspace (15U total)
    { id: "esc", label: "ESC", bubble: "Esc", row: 0, uStart: 0, uWidth: 1, accent: "mod", vkCodes: [27, 192] },
    { id: "1", label: "1", bubble: "1", row: 0, uStart: 1, uWidth: 1, vkCodes: [49, 97, 112] },
    { id: "2", label: "2", bubble: "2", row: 0, uStart: 2, uWidth: 1, vkCodes: [50, 98, 113] },
    { id: "3", label: "3", bubble: "3", row: 0, uStart: 3, uWidth: 1, vkCodes: [51, 99, 114] },
    { id: "4", label: "4", bubble: "4", row: 0, uStart: 4, uWidth: 1, vkCodes: [52, 100, 115] },
    { id: "5", label: "5", bubble: "5", row: 0, uStart: 5, uWidth: 1, vkCodes: [53, 101, 116] },
    { id: "6", label: "6", bubble: "6", row: 0, uStart: 6, uWidth: 1, vkCodes: [54, 102, 117] },
    { id: "7", label: "7", bubble: "7", row: 0, uStart: 7, uWidth: 1, vkCodes: [55, 103, 118] },
    { id: "8", label: "8", bubble: "8", row: 0, uStart: 8, uWidth: 1, vkCodes: [56, 104, 119] },
    { id: "9", label: "9", bubble: "9", row: 0, uStart: 9, uWidth: 1, vkCodes: [57, 105, 120] },
    { id: "0", label: "0", bubble: "0", row: 0, uStart: 10, uWidth: 1, vkCodes: [48, 96, 121] },
    { id: "minus", label: "-", bubble: "-", row: 0, uStart: 11, uWidth: 1, vkCodes: [189, 109, 122] },
    { id: "equal", label: "=", bubble: "=", row: 0, uStart: 12, uWidth: 1, vkCodes: [187, 107, 123] },
    { id: "bs", label: "\u232B", bubble: "\u232B", row: 0, uStart: 13, uWidth: 2, accent: "mod", vkCodes: [8, 46] },
    // Row 1: Tab + Q..P + [ ] \ (15U total; W orange gamer accent)
    { id: "tab", label: "\u21B9", bubble: "Tab", row: 1, uStart: 0, uWidth: 1.5, accent: "mod", vkCodes: [9] },
    { id: "q", label: "Q", bubble: "Q", row: 1, uStart: 1.5, uWidth: 1, vkCodes: [81] },
    { id: "w", label: "W", bubble: "W", row: 1, uStart: 2.5, uWidth: 1, accent: "orange", vkCodes: [87] },
    { id: "e", label: "E", bubble: "E", row: 1, uStart: 3.5, uWidth: 1, vkCodes: [69] },
    { id: "r", label: "R", bubble: "R", row: 1, uStart: 4.5, uWidth: 1, vkCodes: [82] },
    { id: "t", label: "T", bubble: "T", row: 1, uStart: 5.5, uWidth: 1, vkCodes: [84] },
    { id: "y", label: "Y", bubble: "Y", row: 1, uStart: 6.5, uWidth: 1, vkCodes: [89] },
    { id: "u", label: "U", bubble: "U", row: 1, uStart: 7.5, uWidth: 1, vkCodes: [85] },
    { id: "i", label: "I", bubble: "I", row: 1, uStart: 8.5, uWidth: 1, vkCodes: [73] },
    { id: "o", label: "O", bubble: "O", row: 1, uStart: 9.5, uWidth: 1, vkCodes: [79] },
    { id: "p", label: "P", bubble: "P", row: 1, uStart: 10.5, uWidth: 1, vkCodes: [80] },
    { id: "lb", label: "[", bubble: "[", row: 1, uStart: 11.5, uWidth: 1, vkCodes: [219] },
    { id: "rb", label: "]", bubble: "]", row: 1, uStart: 12.5, uWidth: 1, vkCodes: [221] },
    { id: "bslash", label: "\\", bubble: "\\", row: 1, uStart: 13.5, uWidth: 1.5, accent: "mod", vkCodes: [220, 45, 36] },
    // Row 2: Caps + A..L + ; ' + Enter (15U total; A/S/D orange accents)
    { id: "caps", label: "\u21EA", bubble: "Caps", row: 2, uStart: 0, uWidth: 1.75, accent: "mod", vkCodes: [20] },
    { id: "a", label: "A", bubble: "A", row: 2, uStart: 1.75, uWidth: 1, accent: "orange", vkCodes: [65] },
    { id: "s", label: "S", bubble: "S", row: 2, uStart: 2.75, uWidth: 1, accent: "orange", vkCodes: [83] },
    { id: "d", label: "D", bubble: "D", row: 2, uStart: 3.75, uWidth: 1, accent: "orange", vkCodes: [68] },
    { id: "f", label: "F", bubble: "F", row: 2, uStart: 4.75, uWidth: 1, vkCodes: [70] },
    { id: "g", label: "G", bubble: "G", row: 2, uStart: 5.75, uWidth: 1, vkCodes: [71] },
    { id: "h", label: "H", bubble: "H", row: 2, uStart: 6.75, uWidth: 1, vkCodes: [72] },
    { id: "j", label: "J", bubble: "J", row: 2, uStart: 7.75, uWidth: 1, vkCodes: [74] },
    { id: "k", label: "K", bubble: "K", row: 2, uStart: 8.75, uWidth: 1, vkCodes: [75] },
    { id: "l", label: "L", bubble: "L", row: 2, uStart: 9.75, uWidth: 1, vkCodes: [76] },
    { id: "semi", label: ";", bubble: ";", row: 2, uStart: 10.75, uWidth: 1, vkCodes: [186] },
    { id: "quote", label: "'", bubble: "'", row: 2, uStart: 11.75, uWidth: 1, vkCodes: [222] },
    { id: "enter", label: "\u21B5", bubble: "\u21B5", row: 2, uStart: 12.75, uWidth: 2.25, accent: "orange", vkCodes: [13, VK_NUMPAD_ENTER] },
    // Row 3: LShift + Z..M + , . / + RShift (15U total)
    { id: "lshift", label: "\u21E7", bubble: "\u21E7", row: 3, uStart: 0, uWidth: 2.25, accent: "mod", vkCodes: [160, 16] },
    { id: "z", label: "Z", bubble: "Z", row: 3, uStart: 2.25, uWidth: 1, vkCodes: [90] },
    { id: "x", label: "X", bubble: "X", row: 3, uStart: 3.25, uWidth: 1, vkCodes: [88] },
    { id: "c", label: "C", bubble: "C", row: 3, uStart: 4.25, uWidth: 1, vkCodes: [67] },
    { id: "v", label: "V", bubble: "V", row: 3, uStart: 5.25, uWidth: 1, vkCodes: [86] },
    { id: "b", label: "B", bubble: "B", row: 3, uStart: 6.25, uWidth: 1, vkCodes: [66] },
    { id: "n", label: "N", bubble: "N", row: 3, uStart: 7.25, uWidth: 1, vkCodes: [78] },
    { id: "m", label: "M", bubble: "M", row: 3, uStart: 8.25, uWidth: 1, vkCodes: [77] },
    { id: "comma", label: ",", bubble: ",", row: 3, uStart: 9.25, uWidth: 1, vkCodes: [188] },
    { id: "dot", label: ".", bubble: ".", row: 3, uStart: 10.25, uWidth: 1, vkCodes: [190, 110] },
    { id: "slash", label: "/", bubble: "/", row: 3, uStart: 11.25, uWidth: 1, vkCodes: [191, 111] },
    { id: "rshift", label: "\u21E7", bubble: "\u21E7", row: 3, uStart: 12.25, uWidth: 2.75, accent: "mod", vkCodes: [161] },
    // Row 4: space-row modifiers (per platform) + Left Down Up Right (rotates 180° to top row closest to cat!) (15U total)
    ...IS_MAC ? SPACE_ROW_65_MAC : SPACE_ROW_65_WIN,
    { id: "left", label: "\u2190", bubble: "\u2190", row: 4, uStart: 11, uWidth: 1, accent: "mod", vkCodes: [37, 35] },
    { id: "down", label: "\u2193", bubble: "\u2193", row: 4, uStart: 12, uWidth: 1, accent: "mod", vkCodes: [40, 34] },
    { id: "up", label: "\u2191", bubble: "\u2191", row: 4, uStart: 13, uWidth: 1, accent: "mod", vkCodes: [38, 33] },
    { id: "right", label: "\u2192", bubble: "\u2192", row: 4, uStart: 14, uWidth: 1, accent: "mod", vkCodes: [39] }
  ];
  var NAV_X = 15.35;
  var NUM_X = 18.7;
  var SPACE_ROW_108_WIN = [
    { id: "lctrl", label: "Ctrl", bubble: "Ctrl", row: 5, rowY: 5.25, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17] },
    { id: "lwin", label: "Win", bubble: "Win", row: 5, rowY: 5.25, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [91] },
    { id: "lalt", label: "Alt", bubble: "Alt", row: 5, rowY: 5.25, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 5, rowY: 5.25, uStart: 3.75, uWidth: 6.25, vkCodes: [32] },
    { id: "ralt", label: "Alt", bubble: "Alt", row: 5, rowY: 5.25, uStart: 10, uWidth: 1.25, accent: "mod", vkCodes: [165] },
    { id: "rwin", label: "Win", bubble: "Win", row: 5, rowY: 5.25, uStart: 11.25, uWidth: 1.25, accent: "mod", vkCodes: [92] },
    { id: "menu", label: "\u25A4", bubble: "Menu", row: 5, rowY: 5.25, uStart: 12.5, uWidth: 1.25, accent: "mod", vkCodes: [93] },
    { id: "rctrl", label: "Ctrl", bubble: "Ctrl", row: 5, rowY: 5.25, uStart: 13.75, uWidth: 1.25, accent: "mod", vkCodes: [163] }
  ];
  var SPACE_ROW_108_MAC = [
    { id: "lctrl", label: "\u2303", bubble: "\u2303", row: 5, rowY: 5.25, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17] },
    { id: "lalt", label: "\u2325", bubble: "\u2325", row: 5, rowY: 5.25, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "lwin", label: "\u2318", bubble: "\u2318", row: 5, rowY: 5.25, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [91] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 5, rowY: 5.25, uStart: 3.75, uWidth: 6.25, vkCodes: [32] },
    { id: "rwin", label: "\u2318", bubble: "\u2318", row: 5, rowY: 5.25, uStart: 10, uWidth: 1.25, accent: "mod", vkCodes: [92] },
    { id: "ralt", label: "\u2325", bubble: "\u2325", row: 5, rowY: 5.25, uStart: 11.25, uWidth: 1.25, accent: "mod", vkCodes: [165] },
    { id: "menu", label: "\u25A4", bubble: "Menu", row: 5, rowY: 5.25, uStart: 12.5, uWidth: 1.25, accent: "mod", vkCodes: [93] },
    { id: "rctrl", label: "\u2303", bubble: "\u2303", row: 5, rowY: 5.25, uStart: 13.75, uWidth: 1.25, accent: "mod", vkCodes: [163] }
  ];
  var KEYBOARD_KEYS_108 = [
    // Row 0 (rowY=0): Esc + F1..F12 + Prt/Scr/Pau + 4 signature 108-key media/utility keys above Numpad (20 keys)
    { id: "esc", label: "Esc", bubble: "Esc", row: 0, rowY: 0, uStart: 0, uWidth: 1, accent: "mod", vkCodes: [27] },
    { id: "f1", label: "F1", bubble: "F1", row: 0, rowY: 0, uStart: 2, uWidth: 1, vkCodes: [112] },
    { id: "f2", label: "F2", bubble: "F2", row: 0, rowY: 0, uStart: 3, uWidth: 1, vkCodes: [113] },
    { id: "f3", label: "F3", bubble: "F3", row: 0, rowY: 0, uStart: 4, uWidth: 1, vkCodes: [114] },
    { id: "f4", label: "F4", bubble: "F4", row: 0, rowY: 0, uStart: 5, uWidth: 1, vkCodes: [115] },
    { id: "f5", label: "F5", bubble: "F5", row: 0, rowY: 0, uStart: 6.5, uWidth: 1, accent: "mod", vkCodes: [116] },
    { id: "f6", label: "F6", bubble: "F6", row: 0, rowY: 0, uStart: 7.5, uWidth: 1, accent: "mod", vkCodes: [117] },
    { id: "f7", label: "F7", bubble: "F7", row: 0, rowY: 0, uStart: 8.5, uWidth: 1, accent: "mod", vkCodes: [118] },
    { id: "f8", label: "F8", bubble: "F8", row: 0, rowY: 0, uStart: 9.5, uWidth: 1, accent: "mod", vkCodes: [119] },
    { id: "f9", label: "F9", bubble: "F9", row: 0, rowY: 0, uStart: 11, uWidth: 1, vkCodes: [120] },
    { id: "f10", label: "F10", bubble: "F10", row: 0, rowY: 0, uStart: 12, uWidth: 1, vkCodes: [121] },
    { id: "f11", label: "F11", bubble: "F11", row: 0, rowY: 0, uStart: 13, uWidth: 1, vkCodes: [122] },
    { id: "f12", label: "F12", bubble: "F12", row: 0, rowY: 0, uStart: 14, uWidth: 1, vkCodes: [123] },
    { id: "prt", label: "Prt", bubble: "PrtSc", row: 0, rowY: 0, uStart: NAV_X, uWidth: 1, accent: "mod", vkCodes: [44] },
    { id: "scr", label: "Scr", bubble: "ScrLk", row: 0, rowY: 0, uStart: NAV_X + 1, uWidth: 1, accent: "mod", vkCodes: [145] },
    { id: "pau", label: "Pau", bubble: "Pause", row: 0, rowY: 0, uStart: NAV_X + 2, uWidth: 1, accent: "mod", vkCodes: [19] },
    { id: "m_mute", label: "M1", bubble: "Mute", row: 0, rowY: 0, uStart: NUM_X, uWidth: 1, accent: "mod", vkCodes: [173] },
    { id: "m_vdown", label: "M2", bubble: "Vol-", row: 0, rowY: 0, uStart: NUM_X + 1, uWidth: 1, accent: "mod", vkCodes: [174] },
    { id: "m_vup", label: "M3", bubble: "Vol+", row: 0, rowY: 0, uStart: NUM_X + 2, uWidth: 1, accent: "mod", vkCodes: [175] },
    { id: "m_calc", label: "M4", bubble: "Calc", row: 0, rowY: 0, uStart: NUM_X + 3, uWidth: 1, accent: "mod", vkCodes: [183, 179] },
    // Row 1 (rowY=1.25): ` 1..0 - = Backspace | Ins Hom PgU | Num / * - (21 keys)
    { id: "grave", label: "`", bubble: "`", row: 1, rowY: 1.25, uStart: 0, uWidth: 1, vkCodes: [192] },
    { id: "1", label: "1", bubble: "1", row: 1, rowY: 1.25, uStart: 1, uWidth: 1, vkCodes: [49] },
    { id: "2", label: "2", bubble: "2", row: 1, rowY: 1.25, uStart: 2, uWidth: 1, vkCodes: [50] },
    { id: "3", label: "3", bubble: "3", row: 1, rowY: 1.25, uStart: 3, uWidth: 1, vkCodes: [51] },
    { id: "4", label: "4", bubble: "4", row: 1, rowY: 1.25, uStart: 4, uWidth: 1, vkCodes: [52] },
    { id: "5", label: "5", bubble: "5", row: 1, rowY: 1.25, uStart: 5, uWidth: 1, vkCodes: [53] },
    { id: "6", label: "6", bubble: "6", row: 1, rowY: 1.25, uStart: 6, uWidth: 1, vkCodes: [54] },
    { id: "7", label: "7", bubble: "7", row: 1, rowY: 1.25, uStart: 7, uWidth: 1, vkCodes: [55] },
    { id: "8", label: "8", bubble: "8", row: 1, rowY: 1.25, uStart: 8, uWidth: 1, vkCodes: [56] },
    { id: "9", label: "9", bubble: "9", row: 1, rowY: 1.25, uStart: 9, uWidth: 1, vkCodes: [57] },
    { id: "0", label: "0", bubble: "0", row: 1, rowY: 1.25, uStart: 10, uWidth: 1, vkCodes: [48] },
    { id: "minus", label: "-", bubble: "-", row: 1, rowY: 1.25, uStart: 11, uWidth: 1, vkCodes: [189] },
    { id: "equal", label: "=", bubble: "=", row: 1, rowY: 1.25, uStart: 12, uWidth: 1, vkCodes: [187] },
    { id: "bs", label: "\u232B", bubble: "\u232B", row: 1, rowY: 1.25, uStart: 13, uWidth: 2, accent: "mod", vkCodes: [8] },
    { id: "ins", label: "Ins", bubble: "Ins", row: 1, rowY: 1.25, uStart: NAV_X, uWidth: 1, accent: "mod", vkCodes: [45] },
    { id: "home", label: "Hm", bubble: "Home", row: 1, rowY: 1.25, uStart: NAV_X + 1, uWidth: 1, accent: "mod", vkCodes: [36] },
    { id: "pgup", label: "PU", bubble: "PgUp", row: 1, rowY: 1.25, uStart: NAV_X + 2, uWidth: 1, accent: "mod", vkCodes: [33] },
    { id: "numlk", label: "Num", bubble: "Num", row: 1, rowY: 1.25, uStart: NUM_X, uWidth: 1, accent: "mod", vkCodes: [144] },
    { id: "np_div", label: "/", bubble: "Num/", row: 1, rowY: 1.25, uStart: NUM_X + 1, uWidth: 1, accent: "mod", vkCodes: [111] },
    { id: "np_mul", label: "*", bubble: "Num*", row: 1, rowY: 1.25, uStart: NUM_X + 2, uWidth: 1, accent: "mod", vkCodes: [106] },
    { id: "np_sub", label: "-", bubble: "Num-", row: 1, rowY: 1.25, uStart: NUM_X + 3, uWidth: 1, accent: "mod", vkCodes: [109] },
    // Row 2 (rowY=2.25): Tab Q..P [ ] \ | Del End PgD | 7 8 9 +(2U tall) (21 keys)
    { id: "tab", label: "\u21B9", bubble: "Tab", row: 2, rowY: 2.25, uStart: 0, uWidth: 1.5, accent: "mod", vkCodes: [9] },
    { id: "q", label: "Q", bubble: "Q", row: 2, rowY: 2.25, uStart: 1.5, uWidth: 1, vkCodes: [81] },
    { id: "w", label: "W", bubble: "W", row: 2, rowY: 2.25, uStart: 2.5, uWidth: 1, accent: "orange", vkCodes: [87] },
    { id: "e", label: "E", bubble: "E", row: 2, rowY: 2.25, uStart: 3.5, uWidth: 1, vkCodes: [69] },
    { id: "r", label: "R", bubble: "R", row: 2, rowY: 2.25, uStart: 4.5, uWidth: 1, vkCodes: [82] },
    { id: "t", label: "T", bubble: "T", row: 2, rowY: 2.25, uStart: 5.5, uWidth: 1, vkCodes: [84] },
    { id: "y", label: "Y", bubble: "Y", row: 2, rowY: 2.25, uStart: 6.5, uWidth: 1, vkCodes: [89] },
    { id: "u", label: "U", bubble: "U", row: 2, rowY: 2.25, uStart: 7.5, uWidth: 1, vkCodes: [85] },
    { id: "i", label: "I", bubble: "I", row: 2, rowY: 2.25, uStart: 8.5, uWidth: 1, vkCodes: [73] },
    { id: "o", label: "O", bubble: "O", row: 2, rowY: 2.25, uStart: 9.5, uWidth: 1, vkCodes: [79] },
    { id: "p", label: "P", bubble: "P", row: 2, rowY: 2.25, uStart: 10.5, uWidth: 1, vkCodes: [80] },
    { id: "lb", label: "[", bubble: "[", row: 2, rowY: 2.25, uStart: 11.5, uWidth: 1, vkCodes: [219] },
    { id: "rb", label: "]", bubble: "]", row: 2, rowY: 2.25, uStart: 12.5, uWidth: 1, vkCodes: [221] },
    { id: "bslash", label: "\\", bubble: "\\", row: 2, rowY: 2.25, uStart: 13.5, uWidth: 1.5, accent: "mod", vkCodes: [220] },
    { id: "del", label: "Del", bubble: "Del", row: 2, rowY: 2.25, uStart: NAV_X, uWidth: 1, accent: "mod", vkCodes: [46] },
    { id: "end", label: "End", bubble: "End", row: 2, rowY: 2.25, uStart: NAV_X + 1, uWidth: 1, accent: "mod", vkCodes: [35] },
    { id: "pgdn", label: "PD", bubble: "PgDn", row: 2, rowY: 2.25, uStart: NAV_X + 2, uWidth: 1, accent: "mod", vkCodes: [34] },
    { id: "np_7", label: "7", bubble: "Num7", row: 2, rowY: 2.25, uStart: NUM_X, uWidth: 1, vkCodes: [103] },
    { id: "np_8", label: "8", bubble: "Num8", row: 2, rowY: 2.25, uStart: NUM_X + 1, uWidth: 1, vkCodes: [104] },
    { id: "np_9", label: "9", bubble: "Num9", row: 2, rowY: 2.25, uStart: NUM_X + 2, uWidth: 1, vkCodes: [105] },
    { id: "np_add", label: "+", bubble: "Num+", row: 2, rowY: 2.25, rowSpan: 2, uStart: NUM_X + 3, uWidth: 1, accent: "mod", vkCodes: [107] },
    // Row 3 (rowY=3.25): Caps A..L ; ' Enter | (nav gap) | 4 5 6 (16 keys)
    { id: "caps", label: "\u21EA", bubble: "Caps", row: 3, rowY: 3.25, uStart: 0, uWidth: 1.75, accent: "mod", vkCodes: [20] },
    { id: "a", label: "A", bubble: "A", row: 3, rowY: 3.25, uStart: 1.75, uWidth: 1, accent: "orange", vkCodes: [65] },
    { id: "s", label: "S", bubble: "S", row: 3, rowY: 3.25, uStart: 2.75, uWidth: 1, accent: "orange", vkCodes: [83] },
    { id: "d", label: "D", bubble: "D", row: 3, rowY: 3.25, uStart: 3.75, uWidth: 1, accent: "orange", vkCodes: [68] },
    { id: "f", label: "F", bubble: "F", row: 3, rowY: 3.25, uStart: 4.75, uWidth: 1, vkCodes: [70] },
    { id: "g", label: "G", bubble: "G", row: 3, rowY: 3.25, uStart: 5.75, uWidth: 1, vkCodes: [71] },
    { id: "h", label: "H", bubble: "H", row: 3, rowY: 3.25, uStart: 6.75, uWidth: 1, vkCodes: [72] },
    { id: "j", label: "J", bubble: "J", row: 3, rowY: 3.25, uStart: 7.75, uWidth: 1, vkCodes: [74] },
    { id: "k", label: "K", bubble: "K", row: 3, rowY: 3.25, uStart: 8.75, uWidth: 1, vkCodes: [75] },
    { id: "l", label: "L", bubble: "L", row: 3, rowY: 3.25, uStart: 9.75, uWidth: 1, vkCodes: [76] },
    { id: "semi", label: ";", bubble: ";", row: 3, rowY: 3.25, uStart: 10.75, uWidth: 1, vkCodes: [186] },
    { id: "quote", label: "'", bubble: "'", row: 3, rowY: 3.25, uStart: 11.75, uWidth: 1, vkCodes: [222] },
    { id: "enter", label: "\u21B5", bubble: "\u21B5", row: 3, rowY: 3.25, uStart: 12.75, uWidth: 2.25, accent: "orange", vkCodes: [13] },
    { id: "np_4", label: "4", bubble: "Num4", row: 3, rowY: 3.25, uStart: NUM_X, uWidth: 1, vkCodes: [100] },
    { id: "np_5", label: "5", bubble: "Num5", row: 3, rowY: 3.25, uStart: NUM_X + 1, uWidth: 1, vkCodes: [101] },
    { id: "np_6", label: "6", bubble: "Num6", row: 3, rowY: 3.25, uStart: NUM_X + 2, uWidth: 1, vkCodes: [102] },
    // Row 4 (rowY=4.25): LShift Z..M , . / RShift(orange) | Up | 1 2 3 NumEnter(2U tall, orange!) (17 keys)
    { id: "lshift", label: "\u21E7", bubble: "\u21E7", row: 4, rowY: 4.25, uStart: 0, uWidth: 2.25, accent: "mod", vkCodes: [160, 16] },
    { id: "z", label: "Z", bubble: "Z", row: 4, rowY: 4.25, uStart: 2.25, uWidth: 1, vkCodes: [90] },
    { id: "x", label: "X", bubble: "X", row: 4, rowY: 4.25, uStart: 3.25, uWidth: 1, vkCodes: [88] },
    { id: "c", label: "C", bubble: "C", row: 4, rowY: 4.25, uStart: 4.25, uWidth: 1, vkCodes: [67] },
    { id: "v", label: "V", bubble: "V", row: 4, rowY: 4.25, uStart: 5.25, uWidth: 1, vkCodes: [86] },
    { id: "b", label: "B", bubble: "B", row: 4, rowY: 4.25, uStart: 6.25, uWidth: 1, vkCodes: [66] },
    { id: "n", label: "N", bubble: "N", row: 4, rowY: 4.25, uStart: 7.25, uWidth: 1, vkCodes: [78] },
    { id: "m", label: "M", bubble: "M", row: 4, rowY: 4.25, uStart: 8.25, uWidth: 1, vkCodes: [77] },
    { id: "comma", label: ",", bubble: ",", row: 4, rowY: 4.25, uStart: 9.25, uWidth: 1, vkCodes: [188] },
    { id: "dot", label: ".", bubble: ".", row: 4, rowY: 4.25, uStart: 10.25, uWidth: 1, vkCodes: [190] },
    { id: "slash", label: "/", bubble: "/", row: 4, rowY: 4.25, uStart: 11.25, uWidth: 1, vkCodes: [191] },
    { id: "rshift", label: "\u21E7", bubble: "\u21E7", row: 4, rowY: 4.25, uStart: 12.25, uWidth: 2.75, accent: "mod", vkCodes: [161] },
    { id: "up", label: "\u2191", bubble: "\u2191", row: 4, rowY: 4.25, uStart: NAV_X + 1, uWidth: 1, accent: "mod", vkCodes: [38] },
    { id: "np_1", label: "1", bubble: "Num1", row: 4, rowY: 4.25, uStart: NUM_X, uWidth: 1, vkCodes: [97] },
    { id: "np_2", label: "2", bubble: "Num2", row: 4, rowY: 4.25, uStart: NUM_X + 1, uWidth: 1, vkCodes: [98] },
    { id: "np_3", label: "3", bubble: "Num3", row: 4, rowY: 4.25, uStart: NUM_X + 2, uWidth: 1, vkCodes: [99] },
    { id: "np_ent", label: "\u21B5", bubble: "Num\u21B5", row: 4, rowY: 4.25, rowSpan: 2, uStart: NUM_X + 3, uWidth: 1, accent: "mod", vkCodes: [VK_NUMPAD_ENTER] },
    // Row 5 (rowY=5.25): space-row modifiers (per platform) | Left Down Right | 0(2U) . (13 keys)
    ...IS_MAC ? SPACE_ROW_108_MAC : SPACE_ROW_108_WIN,
    { id: "left", label: "\u2190", bubble: "\u2190", row: 5, rowY: 5.25, uStart: NAV_X, uWidth: 1, accent: "mod", vkCodes: [37] },
    { id: "down", label: "\u2193", bubble: "\u2193", row: 5, rowY: 5.25, uStart: NAV_X + 1, uWidth: 1, accent: "mod", vkCodes: [40] },
    { id: "right", label: "\u2192", bubble: "\u2192", row: 5, rowY: 5.25, uStart: NAV_X + 2, uWidth: 1, accent: "mod", vkCodes: [39] },
    { id: "np_0", label: "0", bubble: "Num0", row: 5, rowY: 5.25, uStart: NUM_X, uWidth: 2, vkCodes: [96] },
    { id: "np_dot", label: ".", bubble: "Num.", row: 5, rowY: 5.25, uStart: NUM_X + 2, uWidth: 1, vkCodes: [110] }
  ];
  var NUM98_X = 15.5;
  var SPACE_ROW_98_WIN = [
    { id: "lctrl", label: "Ctrl", bubble: "Ctrl", row: 5, rowY: 5.25, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17] },
    { id: "lwin", label: "Win", bubble: "Win", row: 5, rowY: 5.25, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [91] },
    { id: "lalt", label: "Alt", bubble: "Alt", row: 5, rowY: 5.25, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 5, rowY: 5.25, uStart: 3.75, uWidth: 6.25, vkCodes: [32] },
    { id: "ralt", label: "Alt", bubble: "Alt", row: 5, rowY: 5.25, uStart: 10, uWidth: 1, accent: "mod", vkCodes: [165] },
    { id: "fn", label: "Fn", bubble: "Fn", row: 5, rowY: 5.25, uStart: 11, uWidth: 1, accent: "mod", vkCodes: [92, 93] },
    { id: "rctrl", label: "Ctrl", bubble: "Ctrl", row: 5, rowY: 5.25, uStart: 12, uWidth: 1, accent: "mod", vkCodes: [163] }
  ];
  var SPACE_ROW_98_MAC = [
    { id: "lctrl", label: "\u2303", bubble: "\u2303", row: 5, rowY: 5.25, uStart: 0, uWidth: 1.25, accent: "mod", vkCodes: [162, 17] },
    { id: "lalt", label: "\u2325", bubble: "\u2325", row: 5, rowY: 5.25, uStart: 1.25, uWidth: 1.25, accent: "mod", vkCodes: [164, 18] },
    { id: "lwin", label: "\u2318", bubble: "\u2318", row: 5, rowY: 5.25, uStart: 2.5, uWidth: 1.25, accent: "mod", vkCodes: [91] },
    { id: "space", label: "\u2423", bubble: "\u2423", row: 5, rowY: 5.25, uStart: 3.75, uWidth: 6.25, vkCodes: [32] },
    { id: "rwin", label: "\u2318", bubble: "\u2318", row: 5, rowY: 5.25, uStart: 10, uWidth: 1, accent: "mod", vkCodes: [92, 93] },
    { id: "ralt", label: "\u2325", bubble: "\u2325", row: 5, rowY: 5.25, uStart: 11, uWidth: 1, accent: "mod", vkCodes: [165] },
    { id: "rctrl", label: "\u2303", bubble: "\u2303", row: 5, rowY: 5.25, uStart: 12, uWidth: 1, accent: "mod", vkCodes: [163] }
  ];
  var KEYBOARD_KEYS_98 = [
    // Row 0 (rowY=0): Esc + F1..F12 + Ins Del PgUp PgDn above Numpad (17 keys)
    { id: "esc", label: "Esc", bubble: "Esc", row: 0, rowY: 0, uStart: 0, uWidth: 1, accent: "mod", vkCodes: [27] },
    { id: "f1", label: "F1", bubble: "F1", row: 0, rowY: 0, uStart: 2, uWidth: 1, vkCodes: [112] },
    { id: "f2", label: "F2", bubble: "F2", row: 0, rowY: 0, uStart: 3, uWidth: 1, vkCodes: [113] },
    { id: "f3", label: "F3", bubble: "F3", row: 0, rowY: 0, uStart: 4, uWidth: 1, vkCodes: [114] },
    { id: "f4", label: "F4", bubble: "F4", row: 0, rowY: 0, uStart: 5, uWidth: 1, vkCodes: [115] },
    { id: "f5", label: "F5", bubble: "F5", row: 0, rowY: 0, uStart: 6.5, uWidth: 1, accent: "mod", vkCodes: [116] },
    { id: "f6", label: "F6", bubble: "F6", row: 0, rowY: 0, uStart: 7.5, uWidth: 1, accent: "mod", vkCodes: [117] },
    { id: "f7", label: "F7", bubble: "F7", row: 0, rowY: 0, uStart: 8.5, uWidth: 1, accent: "mod", vkCodes: [118] },
    { id: "f8", label: "F8", bubble: "F8", row: 0, rowY: 0, uStart: 9.5, uWidth: 1, accent: "mod", vkCodes: [119] },
    { id: "f9", label: "F9", bubble: "F9", row: 0, rowY: 0, uStart: 11, uWidth: 1, vkCodes: [120] },
    { id: "f10", label: "F10", bubble: "F10", row: 0, rowY: 0, uStart: 12, uWidth: 1, vkCodes: [121] },
    { id: "f11", label: "F11", bubble: "F11", row: 0, rowY: 0, uStart: 13, uWidth: 1, vkCodes: [122] },
    { id: "f12", label: "F12", bubble: "F12", row: 0, rowY: 0, uStart: 14, uWidth: 1, vkCodes: [123] },
    { id: "ins", label: "Ins", bubble: "Ins", row: 0, rowY: 0, uStart: NUM98_X, uWidth: 1, accent: "mod", vkCodes: [45] },
    { id: "del", label: "Del", bubble: "Del", row: 0, rowY: 0, uStart: NUM98_X + 1, uWidth: 1, accent: "mod", vkCodes: [46] },
    { id: "pgup", label: "PU", bubble: "PgUp", row: 0, rowY: 0, uStart: NUM98_X + 2, uWidth: 1, accent: "mod", vkCodes: [33] },
    { id: "pgdn", label: "PD", bubble: "PgDn", row: 0, rowY: 0, uStart: NUM98_X + 3, uWidth: 1, accent: "mod", vkCodes: [34] },
    // Row 1 (rowY=1.25): ` 1..0 - = Backspace | Num / * - (18 keys)
    { id: "grave", label: "`", bubble: "`", row: 1, rowY: 1.25, uStart: 0, uWidth: 1, vkCodes: [192] },
    { id: "1", label: "1", bubble: "1", row: 1, rowY: 1.25, uStart: 1, uWidth: 1, vkCodes: [49] },
    { id: "2", label: "2", bubble: "2", row: 1, rowY: 1.25, uStart: 2, uWidth: 1, vkCodes: [50] },
    { id: "3", label: "3", bubble: "3", row: 1, rowY: 1.25, uStart: 3, uWidth: 1, vkCodes: [51] },
    { id: "4", label: "4", bubble: "4", row: 1, rowY: 1.25, uStart: 4, uWidth: 1, vkCodes: [52] },
    { id: "5", label: "5", bubble: "5", row: 1, rowY: 1.25, uStart: 5, uWidth: 1, vkCodes: [53] },
    { id: "6", label: "6", bubble: "6", row: 1, rowY: 1.25, uStart: 6, uWidth: 1, vkCodes: [54] },
    { id: "7", label: "7", bubble: "7", row: 1, rowY: 1.25, uStart: 7, uWidth: 1, vkCodes: [55] },
    { id: "8", label: "8", bubble: "8", row: 1, rowY: 1.25, uStart: 8, uWidth: 1, vkCodes: [56] },
    { id: "9", label: "9", bubble: "9", row: 1, rowY: 1.25, uStart: 9, uWidth: 1, vkCodes: [57] },
    { id: "0", label: "0", bubble: "0", row: 1, rowY: 1.25, uStart: 10, uWidth: 1, vkCodes: [48] },
    { id: "minus", label: "-", bubble: "-", row: 1, rowY: 1.25, uStart: 11, uWidth: 1, vkCodes: [189] },
    { id: "equal", label: "=", bubble: "=", row: 1, rowY: 1.25, uStart: 12, uWidth: 1, vkCodes: [187] },
    { id: "bs", label: "\u232B", bubble: "\u232B", row: 1, rowY: 1.25, uStart: 13, uWidth: 2, accent: "mod", vkCodes: [8] },
    { id: "numlk", label: "Num", bubble: "Num", row: 1, rowY: 1.25, uStart: NUM98_X, uWidth: 1, accent: "mod", vkCodes: [144] },
    { id: "np_div", label: "/", bubble: "Num/", row: 1, rowY: 1.25, uStart: NUM98_X + 1, uWidth: 1, accent: "mod", vkCodes: [111] },
    { id: "np_mul", label: "*", bubble: "Num*", row: 1, rowY: 1.25, uStart: NUM98_X + 2, uWidth: 1, accent: "mod", vkCodes: [106] },
    { id: "np_sub", label: "-", bubble: "Num-", row: 1, rowY: 1.25, uStart: NUM98_X + 3, uWidth: 1, accent: "mod", vkCodes: [109] },
    // Row 2 (rowY=2.25): Tab Q..P [ ] \ | 7 8 9 +(2U tall) (18 keys)
    { id: "tab", label: "\u21B9", bubble: "Tab", row: 2, rowY: 2.25, uStart: 0, uWidth: 1.5, accent: "mod", vkCodes: [9] },
    { id: "q", label: "Q", bubble: "Q", row: 2, rowY: 2.25, uStart: 1.5, uWidth: 1, vkCodes: [81] },
    { id: "w", label: "W", bubble: "W", row: 2, rowY: 2.25, uStart: 2.5, uWidth: 1, accent: "orange", vkCodes: [87] },
    { id: "e", label: "E", bubble: "E", row: 2, rowY: 2.25, uStart: 3.5, uWidth: 1, vkCodes: [69] },
    { id: "r", label: "R", bubble: "R", row: 2, rowY: 2.25, uStart: 4.5, uWidth: 1, vkCodes: [82] },
    { id: "t", label: "T", bubble: "T", row: 2, rowY: 2.25, uStart: 5.5, uWidth: 1, vkCodes: [84] },
    { id: "y", label: "Y", bubble: "Y", row: 2, rowY: 2.25, uStart: 6.5, uWidth: 1, vkCodes: [89] },
    { id: "u", label: "U", bubble: "U", row: 2, rowY: 2.25, uStart: 7.5, uWidth: 1, vkCodes: [85] },
    { id: "i", label: "I", bubble: "I", row: 2, rowY: 2.25, uStart: 8.5, uWidth: 1, vkCodes: [73] },
    { id: "o", label: "O", bubble: "O", row: 2, rowY: 2.25, uStart: 9.5, uWidth: 1, vkCodes: [79] },
    { id: "p", label: "P", bubble: "P", row: 2, rowY: 2.25, uStart: 10.5, uWidth: 1, vkCodes: [80] },
    { id: "lb", label: "[", bubble: "[", row: 2, rowY: 2.25, uStart: 11.5, uWidth: 1, vkCodes: [219] },
    { id: "rb", label: "]", bubble: "]", row: 2, rowY: 2.25, uStart: 12.5, uWidth: 1, vkCodes: [221] },
    { id: "bslash", label: "\\", bubble: "\\", row: 2, rowY: 2.25, uStart: 13.5, uWidth: 1.5, accent: "mod", vkCodes: [220] },
    { id: "np_7", label: "7", bubble: "Num7", row: 2, rowY: 2.25, uStart: NUM98_X, uWidth: 1, vkCodes: [103, 36] },
    { id: "np_8", label: "8", bubble: "Num8", row: 2, rowY: 2.25, uStart: NUM98_X + 1, uWidth: 1, vkCodes: [104] },
    { id: "np_9", label: "9", bubble: "Num9", row: 2, rowY: 2.25, uStart: NUM98_X + 2, uWidth: 1, vkCodes: [105] },
    { id: "np_add", label: "+", bubble: "Num+", row: 2, rowY: 2.25, rowSpan: 2, uStart: NUM98_X + 3, uWidth: 1, accent: "mod", vkCodes: [107] },
    // Row 3 (rowY=3.25): Caps A..L ; ' Enter | 4 5 6 (16 keys)
    { id: "caps", label: "\u21EA", bubble: "Caps", row: 3, rowY: 3.25, uStart: 0, uWidth: 1.75, accent: "mod", vkCodes: [20] },
    { id: "a", label: "A", bubble: "A", row: 3, rowY: 3.25, uStart: 1.75, uWidth: 1, accent: "orange", vkCodes: [65] },
    { id: "s", label: "S", bubble: "S", row: 3, rowY: 3.25, uStart: 2.75, uWidth: 1, accent: "orange", vkCodes: [83] },
    { id: "d", label: "D", bubble: "D", row: 3, rowY: 3.25, uStart: 3.75, uWidth: 1, accent: "orange", vkCodes: [68] },
    { id: "f", label: "F", bubble: "F", row: 3, rowY: 3.25, uStart: 4.75, uWidth: 1, vkCodes: [70] },
    { id: "g", label: "G", bubble: "G", row: 3, rowY: 3.25, uStart: 5.75, uWidth: 1, vkCodes: [71] },
    { id: "h", label: "H", bubble: "H", row: 3, rowY: 3.25, uStart: 6.75, uWidth: 1, vkCodes: [72] },
    { id: "j", label: "J", bubble: "J", row: 3, rowY: 3.25, uStart: 7.75, uWidth: 1, vkCodes: [74] },
    { id: "k", label: "K", bubble: "K", row: 3, rowY: 3.25, uStart: 8.75, uWidth: 1, vkCodes: [75] },
    { id: "l", label: "L", bubble: "L", row: 3, rowY: 3.25, uStart: 9.75, uWidth: 1, vkCodes: [76] },
    { id: "semi", label: ";", bubble: ";", row: 3, rowY: 3.25, uStart: 10.75, uWidth: 1, vkCodes: [186] },
    { id: "quote", label: "'", bubble: "'", row: 3, rowY: 3.25, uStart: 11.75, uWidth: 1, vkCodes: [222] },
    { id: "enter", label: "\u21B5", bubble: "\u21B5", row: 3, rowY: 3.25, uStart: 12.75, uWidth: 2.25, accent: "orange", vkCodes: [13] },
    { id: "np_4", label: "4", bubble: "Num4", row: 3, rowY: 3.25, uStart: NUM98_X, uWidth: 1, vkCodes: [100] },
    { id: "np_5", label: "5", bubble: "Num5", row: 3, rowY: 3.25, uStart: NUM98_X + 1, uWidth: 1, vkCodes: [101] },
    { id: "np_6", label: "6", bubble: "Num6", row: 3, rowY: 3.25, uStart: NUM98_X + 2, uWidth: 1, vkCodes: [102] },
    // Row 4 (rowY=4.25): LShift Z..M , . / RShift(1.75U orange) | Up | 1 2 3 NumEnter(2U tall, orange) (17 keys)
    { id: "lshift", label: "\u21E7", bubble: "\u21E7", row: 4, rowY: 4.25, uStart: 0, uWidth: 2.25, accent: "mod", vkCodes: [160, 16] },
    { id: "z", label: "Z", bubble: "Z", row: 4, rowY: 4.25, uStart: 2.25, uWidth: 1, vkCodes: [90] },
    { id: "x", label: "X", bubble: "X", row: 4, rowY: 4.25, uStart: 3.25, uWidth: 1, vkCodes: [88] },
    { id: "c", label: "C", bubble: "C", row: 4, rowY: 4.25, uStart: 4.25, uWidth: 1, vkCodes: [67] },
    { id: "v", label: "V", bubble: "V", row: 4, rowY: 4.25, uStart: 5.25, uWidth: 1, vkCodes: [86] },
    { id: "b", label: "B", bubble: "B", row: 4, rowY: 4.25, uStart: 6.25, uWidth: 1, vkCodes: [66] },
    { id: "n", label: "N", bubble: "N", row: 4, rowY: 4.25, uStart: 7.25, uWidth: 1, vkCodes: [78] },
    { id: "m", label: "M", bubble: "M", row: 4, rowY: 4.25, uStart: 8.25, uWidth: 1, vkCodes: [77] },
    { id: "comma", label: ",", bubble: ",", row: 4, rowY: 4.25, uStart: 9.25, uWidth: 1, vkCodes: [188] },
    { id: "dot", label: ".", bubble: ".", row: 4, rowY: 4.25, uStart: 10.25, uWidth: 1, vkCodes: [190] },
    { id: "slash", label: "/", bubble: "/", row: 4, rowY: 4.25, uStart: 11.25, uWidth: 1, vkCodes: [191] },
    { id: "rshift", label: "\u21E7", bubble: "\u21E7", row: 4, rowY: 4.25, uStart: 12.25, uWidth: 1.75, accent: "mod", vkCodes: [161] },
    { id: "up", label: "\u2191", bubble: "\u2191", row: 4, rowY: 4.25, uStart: 14.25, uWidth: 1, accent: "mod", vkCodes: [38] },
    { id: "np_1", label: "1", bubble: "Num1", row: 4, rowY: 4.25, uStart: NUM98_X, uWidth: 1, vkCodes: [97, 35] },
    { id: "np_2", label: "2", bubble: "Num2", row: 4, rowY: 4.25, uStart: NUM98_X + 1, uWidth: 1, vkCodes: [98] },
    { id: "np_3", label: "3", bubble: "Num3", row: 4, rowY: 4.25, uStart: NUM98_X + 2, uWidth: 1, vkCodes: [99] },
    { id: "np_ent", label: "\u21B5", bubble: "Num\u21B5", row: 4, rowY: 4.25, rowSpan: 2, uStart: NUM98_X + 3, uWidth: 1, accent: "mod", vkCodes: [VK_NUMPAD_ENTER] },
    // Row 5 (rowY=5.25): space-row modifiers (per platform) | Left Down Right | 0(1U) . (12 keys)
    ...IS_MAC ? SPACE_ROW_98_MAC : SPACE_ROW_98_WIN,
    { id: "left", label: "\u2190", bubble: "\u2190", row: 5, rowY: 5.25, uStart: 13.25, uWidth: 1, accent: "mod", vkCodes: [37] },
    { id: "down", label: "\u2193", bubble: "\u2193", row: 5, rowY: 5.25, uStart: 14.25, uWidth: 1, accent: "mod", vkCodes: [40] },
    { id: "right", label: "\u2192", bubble: "\u2192", row: 5, rowY: 5.25, uStart: 15.25, uWidth: 1, accent: "mod", vkCodes: [39] },
    { id: "np_0", label: "0", bubble: "Num0", row: 5, rowY: 5.25, uStart: NUM98_X + 1, uWidth: 1, vkCodes: [96] },
    { id: "np_dot", label: ".", bubble: "Num.", row: 5, rowY: 5.25, uStart: NUM98_X + 2, uWidth: 1, vkCodes: [110] }
  ];
  var KEYBOARD_LAYOUTS = {
    "65": {
      id: "65",
      totalUnits: 15,
      totalRows: 5,
      keys: KEYBOARD_KEYS_65
    },
    "98": {
      id: "98",
      totalUnits: 19.5,
      totalRows: 6.25,
      keys: KEYBOARD_KEYS_98
    },
    "108": {
      id: "108",
      totalUnits: 22.7,
      totalRows: 6.25,
      keys: KEYBOARD_KEYS_108
    },
    macbook: MACBOOK_LAYOUT
  };
  var vkLookups = {
    "65": /* @__PURE__ */ new Map(),
    "98": /* @__PURE__ */ new Map(),
    "108": /* @__PURE__ */ new Map(),
    macbook: /* @__PURE__ */ new Map()
  };
  for (const layoutId of ["65", "98", "108", "macbook"]) {
    for (const key of KEYBOARD_LAYOUTS[layoutId].keys) {
      for (const vk of key.vkCodes) {
        vkLookups[layoutId].set(vk, key);
      }
    }
  }
  function getKeyboardLayout(layoutId) {
    var _a;
    return (_a = KEYBOARD_LAYOUTS[layoutId]) != null ? _a : KEYBOARD_LAYOUTS["65"];
  }
  function resolveKeyByVk(vk, layoutId = "65") {
    var _a;
    const direct = vkLookups[layoutId].get(vk);
    if (direct) return direct;
    if (layoutId === "65" && vk >= 112 && vk <= 135) {
      const idx = Math.min(12, Math.max(1, vk - 111));
      return (_a = KEYBOARD_KEYS_65[idx]) != null ? _a : KEYBOARD_KEYS_65[0];
    }
    return null;
  }
  function compactAliasBubble(vk) {
    if (vk >= 112 && vk <= 123) {
      return `F${vk - 111}`;
    }
    if (vk === 192) return "`";
    if (vk === 46) return "Del";
    if (vk === 36) return "Home";
    if (vk === 35) return "End";
    if (vk === 33) return "PgUp";
    if (vk === 34) return "PgDn";
  }
  function formatBubbleForVk(vk, spec, layoutId) {
    const aliasBubble = compactAliasBubble(vk);
    if (layoutId === "65") {
      if (vk === 45) return "Ins";
      if (vk === 107) return "+";
      if (vk === 163 && (spec == null ? void 0 : spec.id) === "ralt") return "Ctrl";
      if (aliasBubble) return aliasBubble;
    }
    return (spec == null ? void 0 : spec.bubble) || aliasBubble || (vk === VK_NUMPAD_ENTER ? "Num\u21B5" : "");
  }

  // src/macbookFinish.ts
  var macbookFinishes = {
    black: {
      top: "#27282c",
      side: "#141519",
      ink: "#f1f1f3",
      plate: "#35363b",
      shell: "#a5a8b0",
      base: "#737781",
      bezel: "#b2b5bd"
    },
    white: {
      top: "#f7f7f5",
      side: "#c2c5c8",
      ink: "#2b3036",
      plate: "#9a9ea4",
      shell: "#d5d8da",
      base: "#a7adb1",
      bezel: "#e0e2e3"
    }
  };

  // src/macbookLegend.ts
  var sun = "M12 1v3m0 16v3M1 12h3m16 0h3M4 4l2 2m12 12 2 2M4 20l2-2M18 6l2-2M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0Z";
  var speaker = "M3 9h4l5-4v14l-5-4H3Z";
  var icons = {
    f1: sun,
    f2: sun,
    f3: "M2 4h12v8H2ZM16 5h6v6h-6ZM8 14h13v7H8Z",
    f4: "M16 10a6 6 0 1 1-12 0 6 6 0 1 1 12 0Zm-1 5 6 6",
    f5: "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0ZM6 11v1a6 6 0 0 0 12 0v-1m-6 7v4m-4 0h8",
    f6: "M20 16A9 9 0 0 1 8 4a9 9 0 1 0 12 12Z",
    f7: "M11 6 3 12l8 6Zm10 0-8 6 8 6Z",
    f8: "M4 5v14l9-7ZM16 5v14m4-14v14",
    f9: "M3 6v12l8-6Zm10 0v12l8-6Z",
    f10: speaker + "M16 9l6 6m0-6-6 6",
    f11: speaker + "M16 9q3 3 0 6",
    f12: speaker + "M15 9q3 3 0 6m3-9q6 6 0 12",
    fn: "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM2 12h20M12 2q-10 10 0 20 10-10 0-20Z"
  };
  var paths = /* @__PURE__ */ new Map();
  var symbols = { control: "\u2303", option: "\u2325", command: "\u2318" };
  var shifted = {
    grave: "~",
    "1": "!",
    "2": "@",
    "3": "#",
    "4": "$",
    "5": "%",
    "6": "^",
    "7": "&",
    "8": "*",
    "9": "(",
    "0": ")",
    minus: "_",
    equal: "+",
    lb: "{",
    rb: "}",
    bslash: "|",
    semi: ":",
    quote: '"',
    comma: "<",
    dot: ">",
    slash: "?"
  };
  function paintMacBookLegend(ctx, key, width, height, rotated, ink = "#f1f1f3") {
    var _a;
    ctx.save();
    if (rotated) ctx.rotate(Math.PI);
    ctx.strokeStyle = ctx.fillStyle = ink;
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const unit = Math.min(width / key.uWidth, height / ((_a = key.rowSpan) != null ? _a : 1));
    const text = (value, size, y) => {
      ctx.font = `500 ${size}px -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
      ctx.fillText(value, 0, y, width * 0.89);
    };
    if (key.id === "touchid") {
      ctx.lineWidth = unit * 0.055;
      ctx.strokeStyle = "#696a70";
      ctx.beginPath();
      ctx.arc(0, 0, unit * 0.32, 0, Math.PI * 2);
      ctx.stroke();
    } else if (icons[key.id]) {
      const size = unit * (key.id === "f1" ? 0.37 : 0.48);
      let path = paths.get(key.id);
      if (!path) {
        path = new Path2D(icons[key.id]);
        paths.set(key.id, path);
      }
      ctx.save();
      ctx.translate(-size / 2, -height * 0.16 - size / 2);
      ctx.scale(size / 24, size / 24);
      ctx.lineWidth = 1.9;
      ctx.stroke(path);
      ctx.restore();
      text(key.label, unit * 0.24, height * 0.29);
    } else if (symbols[key.label] || shifted[key.id]) {
      text(symbols[key.label] || shifted[key.id], unit * 0.39, -height * 0.19);
      text(key.label, unit * (key.label.length > 1 ? 0.23 : 0.34), height * 0.26);
    } else if (key.label) {
      const size = key.rowSpan === 0.5 ? height * 0.78 : unit * (key.label.length > 1 ? 0.32 : 0.54);
      text(key.label, size, 0);
    }
    ctx.restore();
  }

  // src/trackpad.ts
  var PAD_DEPTH_RATIO = 114.9 / 160;
  function padCenterDepth(keyboardDepth, padDepth) {
    return (padDepth - keyboardDepth) / 2;
  }
  var PAD_USABLE = 0.9;
  var PRESS_MS = 220;
  var MARK_MS = 800;
  var NATIVE_CONTACT_GRACE_MS = 450;
  var HOLD_LAST_TOUCH_MS = 900;
  var POINTER_FALLBACK_TTL_MS = 4e3;
  var WHEEL_GLIDE_TTL_MS = 1400;
  function clamp(v, lo, hi) {
    return v < lo ? lo : v > hi ? hi : v;
  }
  function contactCentroid(points) {
    if (points.length === 0) return void 0;
    if (points.length === 1) return points[0];
    let sx = 0;
    let sy = 0;
    for (let i = 0; i < points.length; i++) {
      sx += points[i].x;
      sy += points[i].y;
    }
    return {
      id: points[0].id,
      x: sx / points.length,
      y: sy / points.length
    };
  }
  function drawClickMark(ctx, radius) {
    ctx.beginPath();
    ctx.arc(0, 0, radius * 0.77, 0, Math.PI * 2);
    ctx.lineWidth = radius * 0.39;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
    ctx.lineWidth = radius * 0.22;
    ctx.strokeStyle = "#1555bd";
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(0, 0, radius * 0.24, 0, Math.PI * 2);
    ctx.fillStyle = "#103878";
    ctx.fill();
    ctx.lineWidth = radius * 0.12;
    ctx.strokeStyle = "#fff";
    ctx.stroke();
  }
  var Trackpad = class {
    constructor() {
      __publicField(this, "enabled", false);
      __publicField(this, "points", []);
      __publicField(this, "clickPoint");
      __publicField(this, "clickedAt", -Infinity);
      __publicField(this, "lastNativePoint");
      __publicField(this, "lastNativeAt", -Infinity);
      __publicField(this, "fallbackPoint");
      __publicField(this, "fallbackAt", -Infinity);
      __publicField(this, "wheelOffsetY", 0);
      __publicField(this, "lastWheelAt", -Infinity);
    }
    setEnabled(enabled) {
      if (this.enabled === enabled) return;
      this.enabled = enabled;
      this.points = [];
      this.clickedAt = -Infinity;
      this.clickPoint = void 0;
      this.lastNativePoint = void 0;
      this.lastNativeAt = -Infinity;
      this.fallbackPoint = void 0;
      this.fallbackAt = -Infinity;
      this.wheelOffsetY = 0;
      this.lastWheelAt = -Infinity;
    }
    setContacts(points, now = performance.now()) {
      this.points = points;
      const centroid = contactCentroid(points);
      if (centroid) {
        this.lastNativePoint = centroid;
        this.lastNativeAt = now;
        this.wheelOffsetY = 0;
      }
    }
    onPointerMove(nx, ny, now = performance.now()) {
      if (!this.enabled) return;
      this.fallbackPoint = {
        id: -1,
        x: clamp(nx, 0.06, 0.94),
        y: clamp(ny, 0.06, 0.94)
      };
      this.fallbackAt = now;
      this.wheelOffsetY = 0;
    }
    onScroll(delta, now = performance.now()) {
      if (!this.enabled || !Number.isFinite(delta) || delta === 0) return;
      if (this.points.length > 0 || now - this.lastNativeAt < NATIVE_CONTACT_GRACE_MS) {
        return;
      }
      const prevElapsed = Math.max(0, now - this.lastWheelAt);
      const decayed = prevElapsed < WHEEL_GLIDE_TTL_MS ? this.wheelOffsetY * Math.exp(-prevElapsed / 260) : 0;
      const step = Math.tanh(delta / 24) * 0.14;
      this.wheelOffsetY = clamp(decayed + step, -0.36, 0.36);
      this.lastWheelAt = now;
      if (!this.fallbackPoint) {
        this.fallbackPoint = { id: -1, x: 0.5, y: 0.5 };
      }
    }
    press(point, now = performance.now()) {
      var _a;
      this.clickPoint = (_a = point != null ? point : contactCentroid(this.points)) != null ? _a : this.getTarget(now);
      this.clickedAt = now;
    }
    get pressed() {
      return performance.now() - this.clickedAt < PRESS_MS;
    }
    clickMark(now = performance.now()) {
      const progress = (now - this.clickedAt) / MARK_MS;
      if (!this.enabled || !this.clickPoint || progress < 0 || progress >= 1) return;
      return {
        point: this.clickPoint,
        scale: 1 + 0.32 * progress,
        opacity: Math.min(1, (1 - progress) * 3)
      };
    }
    getTarget(now = performance.now()) {
      const live = contactCentroid(this.points);
      if (live) return live;
      if (now - this.clickedAt < PRESS_MS && this.clickPoint && this.clickedAt >= this.lastNativeAt) {
        return this.clickPoint;
      }
      const nativeAge = now - this.lastNativeAt;
      if (this.lastNativePoint && nativeAge < NATIVE_CONTACT_GRACE_MS) {
        return this.lastNativePoint;
      }
      const wheelAge = now - this.lastWheelAt;
      const hasRecentWheel = wheelAge < WHEEL_GLIDE_TTL_MS;
      const hasRecentPointer = now - this.fallbackAt < POINTER_FALLBACK_TTL_MS;
      if (this.fallbackPoint && (hasRecentPointer || hasRecentWheel)) {
        const wy = hasRecentWheel ? this.wheelOffsetY * Math.exp(-Math.max(0, wheelAge) / 260) : 0;
        return {
          id: -1,
          x: clamp(this.fallbackPoint.x, 0.06, 0.94),
          y: clamp(this.fallbackPoint.y + wy, 0.08, 0.92)
        };
      }
      if (this.lastNativePoint && nativeAge < HOLD_LAST_TOUCH_MS) {
        return this.lastNativePoint;
      }
      return void 0;
    }
    get target() {
      return this.getTarget();
    }
  };
  function padPosition(point, catFacing, width, depth) {
    var _a, _b;
    const direction = catFacing ? -1 : 1;
    return {
      x: (((_a = point == null ? void 0 : point.x) != null ? _a : 0.5) - 0.5) * width * direction,
      y: (((_b = point == null ? void 0 : point.y) != null ? _b : 0.5) - 0.5) * depth * direction
    };
  }

  // inactive:./audio
  var catAudio = new Proxy({}, { get: () => () => {
  } });
  var sampleTailYowlMouth = () => ({ open: 0, width: 1 });

  // inactive:./i18n
  var t = () => "";

  // src/catSkins.ts
  function clampNum(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }
  function resolveCatContour(raw) {
    const fsRaw = ((raw == null ? void 0 : raw.faceShape) || "round").toLowerCase();
    const faceShape = fsRaw === "square" || fsRaw === "wide" || fsRaw === "fox" || fsRaw === "oval" || fsRaw === "yuumi" ? fsRaw : "round";
    const esRaw = ((raw == null ? void 0 : raw.earShape) || "cat").toLowerCase();
    const earShape = esRaw === "round" || esRaw === "tall" || esRaw === "small" || esRaw === "wide" || esRaw === "folded" || esRaw === "floppy" || esRaw === "none" ? esRaw : "cat";
    const psRaw = ((raw == null ? void 0 : raw.pupilShape) || "oval").toLowerCase();
    const pupilShape = psRaw === "round" || psRaw === "slit" || psRaw === "dot" ? psRaw : "oval";
    const nsRaw = ((raw == null ? void 0 : raw.noseShape) || "cat").toLowerCase();
    const noseShape = nsRaw === "round" || nsRaw === "wide" || nsRaw === "small" || nsRaw === "none" ? nsRaw : "cat";
    const msRaw = ((raw == null ? void 0 : raw.mouthShape) || "w").toLowerCase();
    const mouthShape = msRaw === "smile" || msRaw === "flat" || msRaw === "blep" || msRaw === "none" ? msRaw : "w";
    const ebRaw = ((raw == null ? void 0 : raw.eyebrowStyle) || "none").toLowerCase();
    const eyebrowStyle = ebRaw === "soft" || ebRaw === "thick" || ebRaw === "angry" || ebRaw === "worried" ? ebRaw : "none";
    const numOr = (val, lo, hi, fallback) => typeof val === "number" && Number.isFinite(val) ? clampNum(val, lo, hi) : fallback;
    const defaultHeadWidth = faceShape === "yuumi" ? 1.01 : faceShape === "fox" ? 0.98 : faceShape === "oval" ? 0.93 : 1;
    const defaultJawSquareness = 0;
    return {
      faceShape,
      headWidth: numOr(raw == null ? void 0 : raw.headWidth, 0.78, 1.32, defaultHeadWidth),
      jawSquareness: numOr(raw == null ? void 0 : raw.jawSquareness, 0, 1, defaultJawSquareness),
      earShape,
      earScale: numOr(raw == null ? void 0 : raw.earScale, 0.55, 1.55, 1),
      earSpacing: numOr(raw == null ? void 0 : raw.earSpacing, 0.7, 1.35, 1),
      earTilt: numOr(raw == null ? void 0 : raw.earTilt, -0.45, 0.65, 0),
      eyeSquint: numOr(raw == null ? void 0 : raw.eyeSquint, 0, 0.75, 0),
      eyeScale: numOr(raw == null ? void 0 : raw.eyeScale, 0.55, 1.45, 1),
      eyeAspect: numOr(raw == null ? void 0 : raw.eyeAspect, 0.6, 1.4, 1),
      eyeSpacing: numOr(raw == null ? void 0 : raw.eyeSpacing, 0.72, 1.35, 1),
      eyeOffsetY: numOr(raw == null ? void 0 : raw.eyeOffsetY, -1, 1, 0),
      eyeTilt: numOr(raw == null ? void 0 : raw.eyeTilt, -0.5, 0.5, 0),
      pupilShape,
      pupilScale: numOr(raw == null ? void 0 : raw.pupilScale, 0.4, 1.45, 1),
      noseShape,
      noseScale: numOr(raw == null ? void 0 : raw.noseScale, 0.5, 1.8, 1),
      noseOffsetY: numOr(raw == null ? void 0 : raw.noseOffsetY, -1, 1, 0),
      mouthShape,
      mouthScale: numOr(raw == null ? void 0 : raw.mouthScale, 0.55, 1.7, 1),
      mouthOffsetY: numOr(raw == null ? void 0 : raw.mouthOffsetY, -1, 1, 0),
      whiskerLength: numOr(raw == null ? void 0 : raw.whiskerLength, 0, 1.6, 1),
      eyebrowStyle,
      blushAlways: Boolean(raw == null ? void 0 : raw.blushAlways),
      blushScale: numOr(raw == null ? void 0 : raw.blushScale, 0.5, 1.6, 1),
      bodyChubbiness: numOr(raw == null ? void 0 : raw.bodyChubbiness, 0.8, 1.25, 1)
    };
  }
  function parseHexLuminance(hex) {
    const m = hex.trim().match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (!m) return 0.5;
    let h = m[1];
    if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
    const r = parseInt(h.slice(0, 2), 16) / 255;
    const g = parseInt(h.slice(2, 4), 16) / 255;
    const b = parseInt(h.slice(4, 6), 16) / 255;
    return 0.299 * r + 0.587 * g + 0.114 * b;
  }
  function isLightColor(hex) {
    return parseHexLuminance(hex) > 0.48;
  }
  function resolveEyeCatchlightStyle(raw, darkBase) {
    const style = raw == null ? void 0 : raw.eyeCatchlightStyle;
    if (style === "none" || style === "single" || style === "double" || style === "star") {
      return style;
    }
    if (typeof (raw == null ? void 0 : raw.pupilShape) === "string" && raw.pupilShape.toLowerCase() === "star") {
      return "star";
    }
    if ((raw == null ? void 0 : raw.eyeCatchlight) === false) return "none";
    if ((raw == null ? void 0 : raw.eyeCatchlight) === true) return "double";
    const isDark = darkBase != null ? darkBase : (raw == null ? void 0 : raw.furColor) ? !isLightColor(raw.furColor) : false;
    return isDark ? "none" : "double";
  }
  function resolveCustomSkin(raw) {
    var _a, _b;
    const fur = raw.furColor || "#f2a452";
    const darkBase = !isLightColor(fur);
    const pattern = raw.pattern || "solid";
    const defaultOutline = darkBase ? null : "#524840";
    const outlineColor = raw.outlineColor !== void 0 ? raw.outlineColor || null : defaultOutline;
    const pawColor = raw.pawColor || (pattern === "tuxedo" ? "#faf9f5" : fur);
    const armColor = raw.armColor || fur;
    const pawIsLight = isLightColor(pawColor);
    const eyeCatchlightStyle = resolveEyeCatchlightStyle(raw, darkBase);
    const eyeCatchlight = eyeCatchlightStyle !== "none";
    const calicoOrange = raw.maskColor || "#ea9446";
    const calicoDark = raw.calicoPatchColor || "#3a3533";
    const rawTail = ((_a = raw.tailColor) == null ? void 0 : _a.trim().toLowerCase()) || "";
    const rawTailTip = ((_b = raw.tailTipColor) == null ? void 0 : _b.trim().toLowerCase()) || "";
    const tailStripes = raw.tailStripes !== void 0 ? Boolean(raw.tailStripes) : pattern === "tabby";
    const tailGradient = raw.tailGradient !== void 0 ? Boolean(raw.tailGradient) : pattern === "bicolor" || pattern === "siamese";
    const tailCalicoBands = pattern === "calico" && !tailStripes && !tailGradient && (!rawTail && !rawTailTip || rawTail === calicoDark.toLowerCase() && (!rawTailTip || rawTailTip === calicoOrange.toLowerCase()) || rawTail === "#3c3634" && rawTailTip === "#ea9446");
    const resolvedStripeColor = raw.stripeColor || (pattern === "tabby" ? "#9e5318" : null);
    const resolvedTailColor = raw.tailColor || (pattern === "calico" ? calicoDark : raw.earOuterColor || raw.maskColor || fur);
    const resolvedTailTipColor = raw.tailTipColor || (tailStripes ? resolvedStripeColor || (isLightColor(resolvedTailColor) ? "#8f5220" : "#4a4e5c") : pattern === "calico" ? calicoDark : raw.earTipColor || resolvedTailColor);
    return {
      id: raw.id,
      name: raw.name || raw.id,
      isDarkBase: darkBase,
      furColor: fur,
      furSecondaryColor: pattern === "bicolor" ? fur : raw.furSecondaryColor || fur,
      outlineColor,
      legLineColor: raw.legLineColor || (darkBase ? "rgba(214, 218, 224, 0.62)" : "rgba(82, 72, 64, 0.62)"),
      pattern,
      maskColor: raw.maskColor || (pattern === "siamese" ? "#4a382c" : pattern === "bicolor" ? "#9a897d" : null),
      foreheadBridgeColor: pattern === "bicolor" ? null : raw.foreheadBridgeColor || null,
      flankColor: pattern === "bicolor" ? null : raw.flankColor || null,
      bellyBibColor: pattern === "bicolor" ? null : raw.bellyBibColor || (pattern === "tuxedo" ? "#faf9f5" : null),
      stripeColor: resolvedStripeColor,
      calicoPatchColor: raw.calicoPatchColor || (pattern === "calico" ? "#3a3533" : null),
      earOuterColor: raw.earOuterColor || raw.maskColor || fur,
      earTipColor: raw.earTipColor || null,
      earInnerColor: raw.earInnerColor || (darkBase ? null : "#efc4c8"),
      earTuftColor: raw.earTuftColor || null,
      tailColor: resolvedTailColor,
      tailTipColor: resolvedTailTipColor,
      tailFluffy: Boolean(raw.tailFluffy),
      tailStripes,
      tailGradient,
      tailCalicoBands,
      tailHidden: Boolean(raw.tailHidden),
      tailStyle: raw.tailStyle === "plume" ? "plume" : "classic",
      eyeColorTop: raw.eyeColorTop || "#5a94d6",
      eyeColorBottom: raw.eyeColorBottom || raw.eyeColorTop || "#a3d2f2",
      rightEyeColorTop: raw.rightEyeColorTop || raw.eyeColorTop || "#5a94d6",
      rightEyeColorBottom: raw.rightEyeColorBottom || raw.rightEyeColorTop || raw.eyeColorBottom || raw.eyeColorTop || "#a3d2f2",
      pupilColor: raw.pupilColor || "#10141e",
      eyeCatchlight,
      eyeCatchlightStyle,
      eyeEyeliner: Boolean(raw.eyeEyeliner),
      eyeRimColor: raw.eyeRimColor || (darkBase ? null : "rgba(42, 46, 58, 0.78)"),
      squintColor: raw.squintColor || (darkBase ? raw.eyeColorTop || "#d4f044" : "#2c2928"),
      squintGlowColor: raw.squintGlowColor || null,
      noseColor: raw.noseColor !== void 0 ? raw.noseColor || null : darkBase ? null : "#ee8e9e",
      mouthColor: raw.mouthColor || (darkBase ? null : "rgba(72, 68, 76, 0.78)"),
      blushColor: raw.blushColor || (darkBase ? null : "#f492a6"),
      whiskerColor: raw.whiskerColor || (darkBase ? "rgba(210, 214, 220, 0.56)" : "rgba(84, 76, 70, 0.56)"),
      eyebrowColor: raw.eyebrowColor || (darkBase ? "#e8e2d4" : outlineColor || "#4a3d35"),
      armColor,
      pawColor,
      pawOutlineColor: raw.pawOutlineColor !== void 0 ? raw.pawOutlineColor || null : pawIsLight ? outlineColor || "#524840" : null,
      armCreaseColor: raw.armCreaseColor !== void 0 ? raw.armCreaseColor || null : !pawIsLight ? "rgba(216, 218, 222, 0.62)" : null,
      accentColor: raw.accentColor || "#d2f244",
      accentSideColor: raw.accentSideColor || "#8cb014",
      contour: resolveCatContour(raw),
      spots: Array.isArray(raw.spots) ? raw.spots : []
    };
  }

  // inactive:./dafeiyuRenderer
  var DaFeiYuRenderer = class {
    isActive() {
      return false;
    }
    setOnImageReady() {
    }
    onKeyUp() {
    }
    resetLeftHandForMouse() {
    }
    onMouseAction() {
    }
  };

  // inactive:./animeChibi2dRenderer
  var AnimeChibi2DRenderer = class {
    isActive() {
      return false;
    }
    setOnImageReady() {
    }
    onKeyUp() {
    }
    resetLeftHandForMouse() {
    }
    onMouseAction() {
    }
  };

  // src/gamepadTypes.ts
  var GAMEPAD_BTN = {
    A: 1 << 0,
    B: 1 << 1,
    X: 1 << 2,
    Y: 1 << 3,
    LB: 1 << 4,
    RB: 1 << 5,
    UP: 1 << 6,
    DOWN: 1 << 7,
    LEFT: 1 << 8,
    RIGHT: 1 << 9,
    START: 1 << 10,
    BACK: 1 << 11
  };

  // src/treatTypes.ts
  var TREAT_FLAVORS = {
    tuna: {
      id: "tuna",
      name: "\u91D1\u67AA\u9C7C\u732B\u6761",
      shortName: "\u91D1\u67AA\u9C7C",
      labelEn: "MAGURO",
      icon: "\u{1F41F}",
      pouchBase: "#f5efe4",
      tubePrimary: "#bf4c54",
      tubeDark: "#872f37",
      tubeLight: "#e39ca0",
      stripeColor: "#d4b072",
      pureeColor: "#dbb592",
      pureeSpeck: "#be916c",
      pureeHighlight: "#f4dfc9"
    },
    chicken: {
      id: "chicken",
      name: "\u9C9C\u9E21\u8089\u732B\u6761",
      shortName: "\u9C9C\u9E21\u8089",
      labelEn: "SASAMI",
      icon: "\u{1F357}",
      pouchBase: "#f7f2e7",
      tubePrimary: "#cc853b",
      tubeDark: "#91571e",
      tubeLight: "#e9c08e",
      stripeColor: "#d8b97c",
      pureeColor: "#e6cca6",
      pureeSpeck: "#c8aa7f",
      pureeHighlight: "#faf0db"
    },
    salmon: {
      id: "salmon",
      name: "\u4E09\u6587\u9C7C\u732B\u6761",
      shortName: "\u4E09\u6587\u9C7C",
      labelEn: "SALMON",
      icon: "\u{1F363}",
      pouchBase: "#f6efe9",
      tubePrimary: "#cf776e",
      tubeDark: "#974a42",
      tubeLight: "#ebbcb6",
      stripeColor: "#dbb884",
      pureeColor: "#e4b79a",
      pureeSpeck: "#c79374",
      pureeHighlight: "#f9e4d4"
    },
    bonito: {
      id: "bonito",
      name: "\u6D77\u76D0\u9CA3\u9C7C\u732B\u6761",
      shortName: "\u6D77\u76D0\u9CA3\u9C7C",
      labelEn: "KATSUO",
      icon: "\u{1F30A}",
      pouchBase: "#f1f2ee",
      tubePrimary: "#4d7c9e",
      tubeDark: "#2f5370",
      tubeLight: "#97bad4",
      stripeColor: "#c9b385",
      pureeColor: "#d8bc9a",
      pureeSpeck: "#b89874",
      pureeHighlight: "#f2e4d1"
    },
    lobster: {
      id: "lobster",
      name: "\u9C9C\u9F99\u867E\u732B\u6761",
      shortName: "\u9C9C\u9F99\u867E",
      labelEn: "LOBSTER",
      icon: "\u{1F99E}",
      pouchBase: "#fff5ec",
      tubePrimary: "#d93829",
      tubeDark: "#8f1d14",
      tubeLight: "#f68d76",
      stripeColor: "#f2c14e",
      pureeColor: "#f2b895",
      pureeSpeck: "#d9855b",
      pureeHighlight: "#ffe8d6"
    }
  };
  var TREAT_FLAVOR_LIST = [
    TREAT_FLAVORS.chicken,
    TREAT_FLAVORS.salmon,
    TREAT_FLAVORS.lobster,
    TREAT_FLAVORS.tuna,
    TREAT_FLAVORS.bonito
  ];

  // src/tailKeyTypes.ts
  var DEFAULT_TAIL_KEY_IDS = ["enter", "space", "bs", "esc"];

  // src/catNameTag.ts
  var DEFAULT_CAT_NAME_TAG = {
    enabled: false,
    name: "Kuro",
    material: "silver",
    strap: "red",
    withBell: true,
    size: "standard",
    fontStyle: "rounded",
    showPawIcon: false
  };
  var NAME_TAG_MATERIALS = {
    gold: {
      id: "gold",
      label: "\u9999\u69DF\u96FE\u91D1",
      baseTop: "#fae8b2",
      baseMid: "#e4c574",
      baseBottom: "#c6a24b",
      rimColor: "#b38e36",
      rimHighlight: "#fff6d6",
      borderColor: "rgba(104, 72, 18, 0.40)",
      textColor: "#120a02",
      textOutlineColor: "rgba(255, 248, 224, 0.68)",
      pawColor: "rgba(54, 32, 6, 0.74)",
      ringColor: "#dfb14a",
      isDarkFace: false,
      specStrength: 0.36,
      rimStrength: 0.28,
      specPower: 34,
      grainKind: "brushed"
    },
    silver: {
      id: "silver",
      label: "\u62C9\u4E1D\u949B\u94A2\u94F6",
      baseTop: "#f8fbff",
      baseMid: "#dce4ef",
      baseBottom: "#bcc6d6",
      rimColor: "#919db0",
      rimHighlight: "#ffffff",
      borderColor: "rgba(38, 48, 64, 0.42)",
      textColor: "#090d14",
      textOutlineColor: "rgba(255, 255, 255, 0.84)",
      pawColor: "rgba(24, 34, 50, 0.72)",
      ringColor: "#cfd8e4",
      isDarkFace: false,
      specStrength: 0.36,
      rimStrength: 0.28,
      specPower: 36,
      grainKind: "brushed"
    },
    rose: {
      id: "rose",
      label: "\u96FE\u9762\u73AB\u7470\u91D1",
      baseTop: "#f4d8d2",
      baseMid: "#ddb2a9",
      baseBottom: "#bd8d83",
      rimColor: "#a8776d",
      rimHighlight: "#fff0ec",
      borderColor: "rgba(98, 52, 44, 0.38)",
      textColor: "#180907",
      textOutlineColor: "rgba(255, 242, 238, 0.68)",
      pawColor: "rgba(66, 30, 24, 0.74)",
      ringColor: "#d9a499",
      isDarkFace: false,
      specStrength: 0.36,
      rimStrength: 0.28,
      specPower: 36,
      grainKind: "brushed"
    },
    cobalt: {
      id: "cobalt",
      label: "\u7535\u9540\u5B9D\u77F3\u84DD",
      baseTop: "#3e6ee8",
      baseMid: "#2349ba",
      baseBottom: "#15318a",
      rimColor: "#2950bd",
      rimHighlight: "#9ec0ff",
      borderColor: "rgba(220, 234, 255, 0.48)",
      textColor: "#ffffff",
      textOutlineColor: "rgba(8, 20, 64, 0.85)",
      pawColor: "rgba(232, 242, 255, 0.88)",
      ringColor: "#cfd8e4",
      isDarkFace: true,
      specStrength: 0.4,
      rimStrength: 0.3,
      specPower: 42,
      grainKind: "brushed"
    },
    obsidian: {
      id: "obsidian",
      label: "\u6218\u672F\u9ED1\u949B",
      baseTop: "#2c313b",
      baseMid: "#1b1f27",
      baseBottom: "#101319",
      rimColor: "#565f70",
      rimHighlight: "#c6d0e0",
      borderColor: "rgba(218, 226, 240, 0.56)",
      textColor: "#f5f8ff",
      textOutlineColor: "rgba(0, 0, 0, 0.90)",
      pawColor: "rgba(226, 234, 248, 0.84)",
      ringColor: "#8d98ab",
      isDarkFace: true,
      specStrength: 0.34,
      rimStrength: 0.26,
      specPower: 42,
      grainKind: "brushed"
    },
    cream: {
      id: "cream",
      label: "\u5976\u6CB9\u6EF4\u80F6",
      baseTop: "#ffffff",
      baseMid: "#fcf7ec",
      baseBottom: "#f2e8d4",
      rimColor: "#d8af54",
      rimHighlight: "#fff6d8",
      borderColor: "rgba(196, 152, 62, 0.68)",
      textColor: "#120e0b",
      textOutlineColor: "rgba(255, 255, 255, 0.88)",
      pawColor: "rgba(180, 114, 46, 0.85)",
      ringColor: "#dfb44c",
      isDarkFace: false,
      specStrength: 0.36,
      rimStrength: 0.24,
      specPower: 52,
      grainKind: "enamel"
    },
    crimson: {
      id: "crimson",
      label: "\u6731\u7802\u70E4\u6F06",
      baseTop: "#d63e32",
      baseMid: "#b5251c",
      baseBottom: "#881611",
      rimColor: "#e5bc5c",
      rimHighlight: "#ffeeb8",
      borderColor: "rgba(252, 222, 146, 0.76)",
      textColor: "#fff8e2",
      textOutlineColor: "rgba(64, 8, 6, 0.85)",
      pawColor: "rgba(255, 234, 172, 0.88)",
      ringColor: "#e2b858",
      isDarkFace: true,
      specStrength: 0.38,
      rimStrength: 0.26,
      specPower: 54,
      grainKind: "enamel"
    }
  };
  var NAME_TAG_STRAPS = {
    red: { id: "red", label: "\u6731\u7802\u7EA2", color: "#c9382e", edgeColor: "#8d1f18" },
    blue: { id: "blue", label: "\u96FE\u973E\u84DD", color: "#477cc0", edgeColor: "#2b548a" },
    caramel: { id: "caramel", label: "\u7126\u7CD6\u5C0F\u76AE", color: "#b56a35", edgeColor: "#7a421b" },
    pink: { id: "pink", label: "\u6A31\u82B1\u7C89", color: "#e47c99", edgeColor: "#b5506d" },
    green: { id: "green", label: "\u677E\u53F6\u7EFF", color: "#458f5f", edgeColor: "#2a613d" },
    black: { id: "black", label: "\u66DC\u77F3\u9ED1", color: "#242730", edgeColor: "#0f1116" },
    steelchain: {
      id: "steelchain",
      label: "\u94F6\u8272\u94A2\u73E0\u94FE",
      color: "#cfd8e4",
      edgeColor: "#7c8799",
      isChain: true,
      chainColor: "#cfd8e4",
      chainHighlight: "#ffffff"
    },
    chain: {
      id: "chain",
      label: "\u7EC6\u91D1\u73E0\u94FE",
      color: "#e2b855",
      edgeColor: "#a87f24",
      isChain: true,
      chainColor: "#e4bd5c",
      chainHighlight: "#fff6d4"
    }
  };
  var NAME_TAG_SIZE_SCALE = {
    compact: 0.86,
    standard: 1,
    large: 1.18
  };
  function sanitizeTagName(raw) {
    const trimmed = (raw || "").trim().replace(/\s+/g, " ");
    return Array.from(trimmed).slice(0, 8).join("");
  }
  function getTagFontFamily(style) {
    switch (style) {
      case "pixel":
        return '"Consolas", "JetBrains Mono", "Courier New", "Microsoft YaHei UI", monospace';
      case "serif":
        return '"Noto Serif SC", "Songti SC", "SimSun", Georgia, serif';
      case "hand":
        return '"YouYuan", "PingFang SC", "KaiTi", "Microsoft YaHei UI", sans-serif';
      case "rounded":
      default:
        return '"PingFang SC", "Microsoft YaHei UI", "Hiragino Sans GB", "Segoe UI", system-ui, sans-serif';
    }
  }
  function drawMiniPawVector(g, cx, cy, r, color) {
    g.save();
    g.fillStyle = color;
    g.beginPath();
    g.ellipse(cx, cy + r * 0.28, r * 0.62, r * 0.46, 0, 0, Math.PI * 2);
    g.fill();
    const toes = [
      [-0.64, -0.22, 0.24, 0.3, -0.35],
      [-0.22, -0.52, 0.24, 0.32, -0.1],
      [0.22, -0.52, 0.24, 0.32, 0.1],
      [0.64, -0.22, 0.24, 0.3, 0.35]
    ];
    for (const [tx, ty, rx, ry, rot] of toes) {
      g.beginPath();
      g.ellipse(cx + tx * r, cy + ty * r, rx * r, ry * r, rot, 0, Math.PI * 2);
      g.fill();
    }
    g.restore();
  }
  function drawEngravedTextFitted(g, text, cx, cy, maxWidth, maxFontPx, minFontPx, fontStyle, pal, weight = 700) {
    const family = getTagFontFamily(fontStyle);
    const display = text || "Kuro";
    const isSmallCanvas = maxFontPx < 32;
    const effectiveWeight = isSmallCanvas ? Math.min(weight, 700) : Math.min(weight, 800);
    const fitStep = isSmallCanvas ? 0.5 : 2;
    let fontPx = maxFontPx;
    g.textAlign = "center";
    g.textBaseline = "middle";
    while (fontPx > minFontPx) {
      g.font = `${effectiveWeight} ${fontPx}px ${family}`;
      if (g.measureText(display).width <= maxWidth) break;
      fontPx = Math.max(minFontPx, fontPx - fitStep);
    }
    g.font = `${effectiveWeight} ${fontPx}px ${family}`;
    g.lineJoin = "round";
    g.lineCap = "round";
    if (isSmallCanvas) {
      g.strokeStyle = pal.textOutlineColor;
      g.lineWidth = Math.max(0.55, Math.min(1.15, fontPx * 0.085));
      g.strokeText(display, cx, cy + fontPx * 0.03, maxWidth);
      g.fillStyle = pal.textColor;
      g.fillText(display, cx, cy, maxWidth);
      return fontPx;
    }
    g.strokeStyle = pal.textOutlineColor;
    g.lineWidth = fontPx * 0.068;
    g.strokeText(display, cx, cy + fontPx * 0.018, maxWidth);
    const extraBoldRatio = fontStyle === "serif" || fontStyle === "hand" ? 0.032 : 0.012;
    if (extraBoldRatio > 0) {
      g.strokeStyle = pal.textColor;
      g.lineWidth = fontPx * extraBoldRatio;
      g.strokeText(display, cx, cy, maxWidth);
    }
    g.fillStyle = pal.textColor;
    g.fillText(display, cx, cy, maxWidth);
    return fontPx;
  }

  // src/catNameTag2d.ts
  function traceFishPath2D(ctx, w, h) {
    const sx = w / 0.54;
    const sy = -h / 0.304;
    ctx.beginPath();
    ctx.moveTo(-0.268 * sx, 0);
    ctx.bezierCurveTo(-0.265 * sx, 0.112 * sy, -0.155 * sx, 0.15 * sy, -0.045 * sx, 0.15 * sy);
    ctx.bezierCurveTo(0.055 * sx, 0.15 * sy, 0.12 * sx, 0.088 * sy, 0.15 * sx, 0.038 * sy);
    ctx.bezierCurveTo(0.185 * sx, 0.082 * sy, 0.232 * sx, 0.125 * sy, 0.265 * sx, 0.118 * sy);
    ctx.bezierCurveTo(0.275 * sx, 0.095 * sy, 0.245 * sx, 0.036 * sy, 0.214 * sx, 0);
    ctx.bezierCurveTo(0.245 * sx, -0.036 * sy, 0.275 * sx, -0.095 * sy, 0.265 * sx, -0.118 * sy);
    ctx.bezierCurveTo(0.232 * sx, -0.125 * sy, 0.185 * sx, -0.082 * sy, 0.15 * sx, -0.038 * sy);
    ctx.bezierCurveTo(0.12 * sx, -0.088 * sy, 0.055 * sx, -0.15 * sy, -0.045 * sx, -0.15 * sy);
    ctx.bezierCurveTo(-0.155 * sx, -0.15 * sy, -0.265 * sx, -0.112 * sy, -0.268 * sx, 0);
    ctx.closePath();
  }
  var CatNameTag2D = class {
    constructor() {
      __publicField(this, "config", __spreadValues({}, DEFAULT_CAT_NAME_TAG));
      __publicField(this, "swingAngle", 0);
      __publicField(this, "swingVel", 0);
      __publicField(this, "bellAngle", 0);
      __publicField(this, "bellVel", 0);
      __publicField(this, "prevNeckX", 0);
      __publicField(this, "hasPrevNeck", false);
      __publicField(this, "glint", -1.2);
      __publicField(this, "glintActive", false);
      __publicField(this, "lastCollarRect", null);
    }
    getConfig() {
      return this.config;
    }
    setConfig(next) {
      const prevName = this.config.name;
      const prevEnabled = this.config.enabled;
      this.config = __spreadValues(__spreadValues({}, this.config), next);
      if (this.config.enabled && (this.config.name !== prevName || !prevEnabled)) {
        this.triggerGlint();
        this.kick(0.6);
      }
    }
    isCollarActive() {
      var _a;
      return (_a = this.config.collarEnabled) != null ? _a : this.config.enabled;
    }
    triggerGlint() {
      this.glint = -0.6;
      this.glintActive = true;
    }
    kick(strength = 1) {
      const dir = Math.random() < 0.5 ? -1 : 1;
      this.swingVel += dir * 2.7 * strength;
      this.bellVel -= dir * 3.5 * strength;
    }
    onTypingImpulse(side) {
      if (!this.config.enabled) return;
      this.swingVel += side * 0.68;
      this.bellVel += side * 1.05;
    }
    hitTestLogical(lx, ly) {
      const r = this.lastCollarRect;
      return this.config.enabled && r !== null && lx >= r.x && lx <= r.x + r.w && ly >= r.y && ly <= r.y + r.h;
    }
    step(dtRaw, neckX, scruffSwing, scruffAmt) {
      const dt = Math.max(1e-3, Math.min(0.05, dtRaw));
      if (this.glintActive) {
        this.glint += dt * 2.2;
        if (this.glint > 1.8) {
          this.glintActive = false;
          this.glint = -1.2;
        }
      }
      const dx = this.hasPrevNeck ? (neckX - this.prevNeckX) / dt : 0;
      this.prevNeckX = neckX;
      this.hasPrevNeck = true;
      const target = Math.max(-0.42, Math.min(0.42, -dx * 22e-4 + scruffSwing * scruffAmt * 0.34));
      const w = 2 * Math.PI * 2.4;
      const damp = 0.36;
      this.swingVel += (w * w * (target - this.swingAngle) - 2 * damp * w * this.swingVel) * dt;
      this.swingAngle += this.swingVel * dt;
      const wb = 2 * Math.PI * 2.9;
      this.bellVel += (wb * wb * (target * 1.15 - this.bellAngle) - 2 * 0.32 * wb * this.bellVel) * dt;
      this.bellAngle += this.bellVel * dt;
    }
    drawCollarTag(ctx, neckX, neckY, neckHalfW, headTilt) {
      this.lastCollarRect = null;
      if (!this.isCollarActive()) return;
      const pal = NAME_TAG_MATERIALS[this.config.material];
      const strap = NAME_TAG_STRAPS[this.config.strap];
      const scale = NAME_TAG_SIZE_SCALE[this.config.size];
      const name = sanitizeTagName(this.config.name) || "Kuro";
      ctx.save();
      ctx.translate(neckX, neckY);
      ctx.rotate(headTilt * 0.32);
      const rx = neckHalfW * 0.96;
      const dip = 10;
      if (strap.isChain) {
        const beads = 19;
        for (let i = 0; i <= beads; i++) {
          const u = i / beads;
          const bx = (u * 2 - 1) * rx;
          const by = (1 - (u * 2 - 1) * (u * 2 - 1)) * dip;
          ctx.fillStyle = strap.chainColor || pal.ringColor;
          ctx.beginPath();
          ctx.arc(bx, by, 2.2, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = strap.chainHighlight || "#ffffff";
          ctx.beginPath();
          ctx.arc(bx - 0.6, by - 0.6, 0.8, 0, Math.PI * 2);
          ctx.fill();
        }
      } else {
        ctx.beginPath();
        ctx.moveTo(-rx, 1.4);
        ctx.quadraticCurveTo(0, dip + 6, rx, 1.4);
        ctx.strokeStyle = "rgba(0,0,0,0.26)";
        ctx.lineWidth = 6.4;
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(-rx, 0);
        ctx.quadraticCurveTo(0, dip + 4.8, rx, 0);
        ctx.strokeStyle = strap.edgeColor;
        ctx.lineWidth = 5.4;
        ctx.lineCap = "round";
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(-rx, -0.4);
        ctx.quadraticCurveTo(0, dip + 4.1, rx, -0.4);
        ctx.strokeStyle = strap.color;
        ctx.lineWidth = 3.8;
        ctx.lineCap = "round";
        ctx.stroke();
      }
      if (this.config.withBell) {
        ctx.save();
        ctx.translate(15.2 * scale, dip + 2.8);
        ctx.rotate(this.bellAngle - headTilt * 0.32);
        ctx.fillStyle = "#e8b842";
        ctx.strokeStyle = "#735012";
        ctx.lineWidth = 0.95;
        ctx.beginPath();
        ctx.arc(0, 4.9, 3.8 * scale, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = "#332208";
        ctx.fillRect(-2.1 * scale, 5.7, 4.2 * scale, 1.05);
        ctx.fillStyle = "#fff8dc";
        ctx.beginPath();
        ctx.arc(-1.2 * scale, 3.5, 1.05 * scale, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      if (!this.config.enabled) {
        ctx.restore();
        return;
      }
      const w = 48 * scale;
      const h = 26.5 * scale;
      ctx.save();
      ctx.translate(0, dip + 3.2);
      ctx.rotate(this.swingAngle - headTilt * 0.32);
      ctx.strokeStyle = strap.chainColor || pal.ringColor;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(0, 2.5, 2.7, 0, Math.PI * 2);
      ctx.stroke();
      const tagCy = h * 0.5 + 4.1;
      ctx.translate(0, tagCy);
      ctx.save();
      ctx.translate(0, 1.8);
      traceFishPath2D(ctx, w, h);
      ctx.fillStyle = "rgba(0, 0, 0, 0.28)";
      ctx.fill();
      ctx.restore();
      traceFishPath2D(ctx, w, h);
      const grad = ctx.createLinearGradient(-w * 0.35, -h * 0.5, w * 0.35, h * 0.5);
      grad.addColorStop(0, pal.baseTop);
      grad.addColorStop(0.55, pal.baseMid);
      grad.addColorStop(1, pal.baseBottom);
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = pal.rimColor;
      ctx.stroke();
      ctx.save();
      traceFishPath2D(ctx, w, h);
      ctx.clip();
      ctx.fillStyle = pal.textColor;
      ctx.beginPath();
      ctx.arc(-w * 0.385, -h * 0.04, 1.2 * scale, 0, Math.PI * 2);
      ctx.fill();
      if (this.config.showPawIcon) {
        drawMiniPawVector(ctx, -w * 0.05, -h * 0.26, 2.2 * scale, pal.pawColor);
      }
      drawEngravedTextFitted(
        ctx,
        name,
        -w * 0.05,
        this.config.showPawIcon ? h * 0.09 : 0.45,
        w * 0.58,
        11.8 * scale,
        7.2 * scale,
        this.config.fontStyle,
        pal,
        700
      );
      if (this.glintActive) {
        const gx = (this.glint - 0.5) * w * 1.4;
        const shimmer = ctx.createLinearGradient(gx - 14, -h * 0.5, gx + 14, h * 0.5);
        shimmer.addColorStop(0, "rgba(255,250,225,0)");
        shimmer.addColorStop(0.5, "rgba(255,250,225,0.62)");
        shimmer.addColorStop(1, "rgba(255,250,225,0)");
        ctx.fillStyle = shimmer;
        ctx.fillRect(-w * 0.6, -h * 0.6, w * 1.2, h * 1.2);
      }
      ctx.restore();
      ctx.restore();
      ctx.restore();
      this.lastCollarRect = {
        x: neckX - w * 0.6,
        y: neckY + dip + 4,
        w: w * 1.2,
        h: h + 14
      };
    }
  };

  // src/obsEyeAnchor.ts
  function computeAnchoredScreenGaze(nx, ny, anchor) {
    const safeNx = Number.isFinite(nx) ? nx : 0.5;
    const safeNy = Number.isFinite(ny) ? ny : 0.5;
    const ax = Math.max(0, Math.min(1, Number.isFinite(anchor.x) ? anchor.x : 0.5));
    const ay = Math.max(0, Math.min(1, Number.isFinite(anchor.y) ? anchor.y : 0.5));
    const dx = Math.max(-1.25, Math.min(1.25, (safeNx - ax) * 2));
    const dyDown = Math.max(-1.15, Math.min(1.15, (safeNy - ay) * 2));
    const gx = Math.tanh(dx * 1.15);
    const gyDown = Math.tanh(dyDown * (dyDown < 0 ? 0.78 : 1.05));
    return { gx, gyDown, gyUp: gyDown === 0 ? 0 : -gyDown };
  }

  // src/cat2dMath.ts
  function computeDesktop2DViewportTransform(params) {
    const cw = params.canvasWidth;
    const ch = params.canvasHeight;
    const cssW = Math.max(1, params.stageCssWidth);
    const dpr = cw / cssW;
    const fitScale = Math.min(cw / params.logicalWidth, ch / params.logicalHeight);
    const uniformScale = Math.min(fitScale, params.renderScale * dpr);
    const drawW = params.logicalWidth * uniformScale;
    const drawH = params.logicalHeight * uniformScale;
    return {
      offsetX: cw - drawW,
      offsetY: ch - drawH,
      uniformScale
    };
  }
  function computeBodySpotTransform(params) {
    const { spotX, spotY, spotRy, catHeight, purrShift, bellySwell, sampleSpine } = params;
    const safeHeight = Math.max(1, catHeight);
    const rawT = 0.7 + spotY * 65 / safeHeight;
    const spotT = Math.max(0.38, Math.min(1, rawT));
    const overflowY = (rawT - spotT) * safeHeight;
    const sp = sampleSpine(spotT);
    const swellWeight = Math.max(0, Math.min(1, (spotT - 0.38) / (0.47 - 0.38)));
    const scaleX = 1 + (bellySwell - 1) * swellWeight;
    const spanDt = Math.max(0.04, Math.min(0.12, Math.max(2, spotRy) / safeHeight));
    const tUp = Math.max(0.32, spotT - spanDt);
    const tDn = Math.min(1, spotT + spanDt);
    const spUp = sampleSpine(tUp);
    const spDn = sampleSpine(tDn);
    const restSpanY = Math.max(1, (tDn - tUp) * safeHeight);
    const liveSpanY = Math.max(1, spDn.y - spUp.y);
    const shearX = (spDn.x - spUp.x) / restSpanY;
    const scaleY = Math.max(0.55, Math.min(1.35, liveSpanY / restSpanY));
    return {
      cx: sp.x + purrShift + spotX * 65 * scaleX + overflowY * shearX,
      cy: sp.y + overflowY * scaleY,
      scaleX,
      shearX,
      scaleY
    };
  }

  // src/fishing2dCrown.ts
  function drawGoldenCrown2D(c, x, y, tilt, phase, scale = 1, variant = "gold") {
    const isDiamond = variant === "diamond";
    c.save();
    c.translate(x, y);
    c.rotate(tilt);
    c.scale(scale, scale);
    const shimmer = (isDiamond ? 0.3 : 0.25) + 0.12 * Math.sin(phase * 2.4);
    const aura = c.createRadialGradient(0, -14, 4, 0, -14, isDiamond ? 38 : 34);
    if (isDiamond) {
      aura.addColorStop(0, `rgba(125, 211, 252, ${shimmer.toFixed(3)})`);
      aura.addColorStop(0.55, `rgba(192, 132, 252, ${(shimmer * 0.42).toFixed(3)})`);
      aura.addColorStop(1, "rgba(56, 189, 248, 0)");
    } else {
      aura.addColorStop(0, `rgba(255, 224, 96, ${shimmer.toFixed(3)})`);
      aura.addColorStop(1, "rgba(255, 210, 60, 0)");
    }
    c.fillStyle = aura;
    c.beginPath();
    c.arc(0, -14, isDiamond ? 38 : 34, 0, Math.PI * 2);
    c.fill();
    c.fillStyle = isDiamond ? "#1e3a8a" : "#991b1b";
    c.beginPath();
    c.ellipse(0, -2, 22, 6.2, 0, 0, Math.PI * 2);
    c.fill();
    const bodyGrad = c.createLinearGradient(-24, -26, 24, 2);
    if (isDiamond) {
      bodyGrad.addColorStop(0, "#f8fafc");
      bodyGrad.addColorStop(0.32, "#bae6fd");
      bodyGrad.addColorStop(0.68, "#38bdf8");
      bodyGrad.addColorStop(1, "#0284c7");
    } else {
      bodyGrad.addColorStop(0, "#fde047");
      bodyGrad.addColorStop(0.5, "#facc15");
      bodyGrad.addColorStop(1, "#ca8a04");
    }
    c.fillStyle = bodyGrad;
    c.strokeStyle = isDiamond ? "#0c4a6e" : "#713f12";
    c.lineWidth = 2;
    c.lineJoin = "round";
    c.beginPath();
    c.moveTo(-24, 2);
    c.lineTo(-27, -18);
    c.lineTo(-14, -10);
    c.lineTo(-11, -24);
    c.lineTo(-4, -13);
    c.lineTo(0, -29);
    c.lineTo(4, -13);
    c.lineTo(11, -24);
    c.lineTo(14, -10);
    c.lineTo(27, -18);
    c.lineTo(24, 2);
    c.quadraticCurveTo(0, 8, -24, 2);
    c.closePath();
    c.fill();
    c.stroke();
    if (isDiamond) {
      c.strokeStyle = "rgba(255, 255, 255, 0.65)";
      c.lineWidth = 1.1;
      c.beginPath();
      c.moveTo(0, -27);
      c.lineTo(0, -6);
      c.moveTo(-11, -22);
      c.lineTo(-12, -6);
      c.moveTo(11, -22);
      c.lineTo(12, -6);
      c.stroke();
    }
    c.fillStyle = isDiamond ? "#e0f2fe" : "#fef08a";
    c.beginPath();
    c.moveTo(-19.4, -4.5);
    c.arcTo(22, -4.5, 22, 0.7, 2.6);
    c.arcTo(22, 0.7, -22, 0.7, 2.6);
    c.arcTo(-22, 0.7, -22, -4.5, 2.6);
    c.arcTo(-22, -4.5, 22, -4.5, 2.6);
    c.closePath();
    c.fill();
    c.strokeStyle = isDiamond ? "#0369a1" : "#854d0e";
    c.lineWidth = 1.2;
    c.stroke();
    const tips = [
      [-27, -19],
      [-11, -25.5],
      [0, -30.5],
      [11, -25.5],
      [27, -19]
    ];
    for (const [tx, ty] of tips) {
      c.fillStyle = isDiamond ? "#f0f9ff" : "#fef9c3";
      c.strokeStyle = isDiamond ? "#0284c7" : "#854d0e";
      c.lineWidth = 1.2;
      c.beginPath();
      if (isDiamond) {
        const r = tx === 0 ? 4.2 : 3.2;
        c.moveTo(tx, ty - r);
        c.lineTo(tx + r * 0.78, ty);
        c.lineTo(tx, ty + r);
        c.lineTo(tx - r * 0.78, ty);
        c.closePath();
      } else {
        c.arc(tx, ty, 3, 0, Math.PI * 2);
      }
      c.fill();
      c.stroke();
    }
    const jewels = isDiamond ? [
      { jx: 0, jy: -2, col: "#e0f2fe", r: 4 },
      { jx: -12.5, jy: -1.6, col: "#c084fc", r: 2.9 },
      { jx: 12.5, jy: -1.6, col: "#22d3ee", r: 2.9 }
    ] : [
      { jx: 0, jy: -2, col: "#ef4444", r: 3.6 },
      { jx: -12.5, jy: -1.6, col: "#38bdf8", r: 2.8 },
      { jx: 12.5, jy: -1.6, col: "#34d399", r: 2.8 }
    ];
    for (const j of jewels) {
      c.fillStyle = j.col;
      c.strokeStyle = isDiamond ? "#0c4a6e" : "#713f12";
      c.lineWidth = 1.1;
      c.beginPath();
      if (isDiamond) {
        c.moveTo(j.jx, j.jy - j.r);
        c.lineTo(j.jx + j.r * 0.85, j.jy);
        c.lineTo(j.jx, j.jy + j.r);
        c.lineTo(j.jx - j.r * 0.85, j.jy);
        c.closePath();
      } else {
        c.arc(j.jx, j.jy, j.r, 0, Math.PI * 2);
      }
      c.fill();
      c.stroke();
      c.fillStyle = "rgba(255, 255, 255, 0.84)";
      c.beginPath();
      c.arc(j.jx - j.r * 0.28, j.jy - j.r * 0.28, j.r * 0.32, 0, Math.PI * 2);
      c.fill();
    }
    const glint = 0.55 + 0.45 * Math.sin(phase * 3.8);
    const drawGlint = (gx, gy, radBig, alpha) => {
      c.save();
      c.translate(gx, gy);
      c.globalAlpha = alpha;
      c.fillStyle = "#ffffff";
      c.beginPath();
      for (let i = 0; i < 8; i++) {
        const a = i * Math.PI / 4;
        const rad = i % 2 === 0 ? radBig : radBig * 0.28;
        if (i === 0) c.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
        else c.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
      }
      c.closePath();
      c.fill();
      c.restore();
    };
    drawGlint(10, -24, 5.2, glint);
    if (isDiamond) {
      const glint2 = 0.45 + 0.55 * Math.sin(phase * 4.6 + 1.9);
      drawGlint(-12, -26, 4.4, glint2);
    }
    c.restore();
  }

  // src/knitting2dSantaHat.ts
  function drawSantaHat2D(c, x, y, tilt, phase, scale = 1) {
    c.save();
    c.translate(x, y);
    c.rotate(tilt - 0.08);
    c.scale(scale, scale);
    const sway = Math.sin(phase) * 2.4;
    const bob = Math.cos(phase * 1.5) * 1.1;
    c.fillStyle = "rgba(20, 12, 18, 0.22)";
    c.beginPath();
    c.ellipse(0, 4.5, 29, 7.2, 0, 0, Math.PI * 2);
    c.fill();
    const capGrad = c.createLinearGradient(-22, -38, 34, 4);
    capGrad.addColorStop(0, "#f03e52");
    capGrad.addColorStop(0.45, "#d11e34");
    capGrad.addColorStop(1, "#7d0f20");
    c.fillStyle = capGrad;
    c.strokeStyle = "#5c0a16";
    c.lineWidth = 2;
    c.lineJoin = "round";
    c.lineCap = "round";
    const tipX = 36 + sway;
    const tipY = -12 + bob;
    c.beginPath();
    c.moveTo(-24, -1);
    c.bezierCurveTo(-22, -26, -4, -44, 15, -36);
    c.bezierCurveTo(28, -31, 34, -22, tipX, tipY);
    c.bezierCurveTo(26, -15, 22, -21, 13, -18);
    c.bezierCurveTo(18, -11, 22, -5, 24, -1);
    c.closePath();
    c.fill();
    c.stroke();
    c.save();
    c.strokeStyle = "rgba(92, 10, 22, 0.34)";
    c.lineWidth = 1.6;
    c.beginPath();
    c.moveTo(9, -23);
    c.quadraticCurveTo(16, -21, 20, -15);
    c.stroke();
    c.strokeStyle = "rgba(255, 196, 204, 0.38)";
    c.lineWidth = 2.4;
    c.beginPath();
    c.moveTo(-15, -13);
    c.quadraticCurveTo(-8, -31, 8, -32);
    c.stroke();
    c.restore();
    const cuffGrad = c.createLinearGradient(0, -10, 0, 8);
    cuffGrad.addColorStop(0, "#fffdf9");
    cuffGrad.addColorStop(0.62, "#f1ebe4");
    cuffGrad.addColorStop(1, "#cfc5ce");
    c.fillStyle = cuffGrad;
    c.strokeStyle = "#8b7f8c";
    c.lineWidth = 1.8;
    c.beginPath();
    c.moveTo(-27, -2);
    c.bezierCurveTo(-29, -10, -16, -11, 0, -9.5);
    c.bezierCurveTo(16, -11, 29, -10, 27, -2);
    c.bezierCurveTo(29, 5.5, 16, 7.5, 0, 6.2);
    c.bezierCurveTo(-16, 7.5, -29, 5.5, -27, -2);
    c.closePath();
    c.fill();
    c.stroke();
    c.strokeStyle = "rgba(255, 255, 255, 0.85)";
    c.lineWidth = 1.8;
    c.beginPath();
    c.moveTo(-20, -5.5);
    c.quadraticCurveTo(0, -8, 20, -5.5);
    c.stroke();
    const pomX = tipX + 2.5;
    const pomY = tipY + 2.5;
    const pomGrad = c.createRadialGradient(pomX - 2.6, pomY - 2.8, 1.4, pomX, pomY, 9.2);
    pomGrad.addColorStop(0, "#ffffff");
    pomGrad.addColorStop(0.68, "#f0eae3");
    pomGrad.addColorStop(1, "#c8bec9");
    c.fillStyle = pomGrad;
    c.strokeStyle = "#8b7f8c";
    c.lineWidth = 1.7;
    c.beginPath();
    c.arc(pomX, pomY, 8.2, 0, Math.PI * 2);
    c.fill();
    c.stroke();
    c.restore();
  }

  // src/christmasScarf2d.ts
  function drawSnowflake2D(c, cx, cy, r) {
    c.save();
    c.translate(cx, cy);
    c.strokeStyle = "#fff8ee";
    c.lineWidth = Math.max(1.2, r * 0.24);
    c.lineCap = "round";
    for (let i = 0; i < 4; i++) {
      const a = i * Math.PI / 4;
      const dx = Math.cos(a) * r;
      const dy = Math.sin(a) * r;
      c.beginPath();
      c.moveTo(-dx, -dy);
      c.lineTo(dx, dy);
      c.stroke();
    }
    c.fillStyle = "#fff8ee";
    for (let i = 0; i < 4; i++) {
      const a = i * Math.PI / 2;
      c.beginPath();
      c.arc(Math.cos(a) * (r * 0.72), Math.sin(a) * (r * 0.72), r * 0.16, 0, Math.PI * 2);
      c.fill();
    }
    c.fillStyle = "#f5cb6e";
    c.beginPath();
    c.arc(0, 0, Math.max(1.3, r * 0.24), 0, Math.PI * 2);
    c.fill();
    c.restore();
  }
  function drawPlushPom2D(c, x, y, r) {
    const grad = c.createRadialGradient(x - r * 0.3, y - r * 0.34, r * 0.16, x, y, r * 1.1);
    grad.addColorStop(0, "#ffffff");
    grad.addColorStop(0.68, "#f0eae3");
    grad.addColorStop(1, "#c8bec9");
    c.fillStyle = grad;
    c.strokeStyle = "#8b7f8c";
    c.lineWidth = 1.5;
    c.beginPath();
    c.arc(x, y, r, 0, Math.PI * 2);
    c.fill();
    c.stroke();
  }
  function drawHollyCharm2D(c, x, y) {
    c.save();
    c.translate(x, y);
    const drawLeaf = (angle, scale) => {
      c.save();
      c.rotate(angle);
      c.scale(scale, scale);
      const lg = c.createLinearGradient(0, 0, 14, 0);
      lg.addColorStop(0, "#145232");
      lg.addColorStop(0.55, "#1e784b");
      lg.addColorStop(1, "#319660");
      c.fillStyle = lg;
      c.strokeStyle = "#0d3621";
      c.lineWidth = 1.2;
      c.beginPath();
      c.moveTo(0, 0);
      c.quadraticCurveTo(4, -5.5, 9, -4);
      c.quadraticCurveTo(12, -2, 16, 0);
      c.quadraticCurveTo(12, 2, 9, 4);
      c.quadraticCurveTo(4, 5.5, 0, 0);
      c.closePath();
      c.fill();
      c.stroke();
      c.strokeStyle = "rgba(174, 240, 200, 0.45)";
      c.lineWidth = 0.9;
      c.beginPath();
      c.moveTo(2, 0);
      c.lineTo(13, 0);
      c.stroke();
      c.restore();
    };
    drawLeaf(-2.35, 0.92);
    drawLeaf(-0.42, 0.86);
    const berries = [
      [0, -1.8],
      [-3.1, 1.9],
      [2.9, 1.8]
    ];
    for (const [bx, by] of berries) {
      c.fillStyle = "#e11d3a";
      c.strokeStyle = "#6c0a1a";
      c.lineWidth = 1;
      c.beginPath();
      c.arc(bx, by, 2.9, 0, Math.PI * 2);
      c.fill();
      c.stroke();
      c.fillStyle = "rgba(255, 224, 230, 0.85)";
      c.beginPath();
      c.arc(bx - 0.9, by - 0.9, 0.95, 0, Math.PI * 2);
      c.fill();
    }
    c.restore();
  }
  function drawGoldBellCharm2D(c, x, y, swing) {
    c.save();
    c.translate(x, y);
    c.rotate(swing);
    c.strokeStyle = "#8b6214";
    c.lineWidth = 1.5;
    c.beginPath();
    c.arc(0, 1.5, 2.2, 0, Math.PI * 2);
    c.stroke();
    const bg = c.createRadialGradient(-2, 6, 1, 0, 8, 6.8);
    bg.addColorStop(0, "#fff5c4");
    bg.addColorStop(0.45, "#f0c04a");
    bg.addColorStop(1, "#a97416");
    c.fillStyle = bg;
    c.strokeStyle = "#6e490a";
    c.lineWidth = 1.3;
    c.beginPath();
    c.arc(0, 8.2, 5.5, 0, Math.PI * 2);
    c.fill();
    c.stroke();
    c.strokeStyle = "#3d2606";
    c.lineWidth = 1.4;
    c.beginPath();
    c.moveTo(-3.4, 9.6);
    c.lineTo(3.4, 9.6);
    c.stroke();
    c.fillStyle = "#3d2606";
    c.beginPath();
    c.arc(0, 9.6, 1.3, 0, Math.PI * 2);
    c.fill();
    c.restore();
  }
  function drawChristmasScarf2D(c, opts) {
    const {
      x,
      y,
      neckHalfW,
      headTilt,
      phase,
      swayOffset = 0,
      popScale = 1,
      style,
      charm,
      coverage = "neck"
    } = opts;
    if (popScale <= 0.02) return;
    const isSnug = coverage === "snug";
    c.save();
    c.translate(x, y + 3);
    c.rotate(headTilt * (isSnug ? 0.48 : 0.34));
    c.scale(popScale, popScale);
    const rx = neckHalfW * (isSnug ? 1.18 : 1.08);
    const sway = Math.sin(phase) * 2.8 + swayOffset * 10;
    const bob = Math.cos(phase * 1.3) * 1.2;
    const knotX = -rx * 0.44;
    const knotY = isSnug ? 13.5 : 12.5;
    c.fillStyle = "rgba(20, 8, 14, 0.24)";
    c.beginPath();
    c.moveTo(-rx - 4, 3);
    c.quadraticCurveTo(0, 25, rx + 4, 3);
    c.quadraticCurveTo(0, 32, -rx - 4, 3);
    c.closePath();
    c.fill();
    c.save();
    c.translate(knotX + 7, knotY + 4);
    c.rotate(-0.18 + sway * 0.015);
    const subGrad = c.createLinearGradient(-8, 0, 12, 34);
    subGrad.addColorStop(0, "#b5172a");
    subGrad.addColorStop(0.55, "#9d1223");
    subGrad.addColorStop(1, "#750c1a");
    c.fillStyle = subGrad;
    c.strokeStyle = "#560813";
    c.lineWidth = 1.7;
    c.lineJoin = "round";
    c.beginPath();
    c.moveTo(-6, 0);
    c.quadraticCurveTo(-7, 17, -10 + sway * 0.25, 34 + bob * 0.5);
    c.lineTo(10 + sway * 0.28, 32 + bob * 0.5);
    c.quadraticCurveTo(8, 16, 6, 0);
    c.closePath();
    c.fill();
    c.stroke();
    if (style === "plush-pom") {
      c.fillStyle = "#f8f4ee";
      c.fillRect(-9 + sway * 0.22, 26 + bob * 0.4, 18.5, 5.5);
      drawPlushPom2D(c, sway * 0.26, 38 + bob * 0.5, 5.8);
    } else {
      c.strokeStyle = "#fff7ea";
      c.lineWidth = 2.2;
      c.beginPath();
      c.moveTo(-8 + sway * 0.2, 25 + bob * 0.4);
      c.lineTo(8.5 + sway * 0.23, 23.5 + bob * 0.4);
      c.stroke();
      c.strokeStyle = "#f2c768";
      c.lineWidth = 1.5;
      c.beginPath();
      c.moveTo(-8.5 + sway * 0.22, 28.5 + bob * 0.4);
      c.lineTo(9 + sway * 0.25, 27 + bob * 0.4);
      c.stroke();
      c.strokeStyle = "#f6f0e8";
      c.lineWidth = 2;
      c.lineCap = "round";
      for (let i = -2; i <= 2; i++) {
        const tx = i * 3.8 + sway * 0.26;
        c.beginPath();
        c.moveTo(tx, 33 + bob * 0.5);
        c.lineTo(tx + sway * 0.14 + i * 0.4, 41 + bob * 0.5);
        c.stroke();
      }
    }
    c.restore();
    const lowerGrad = c.createLinearGradient(0, -4, 0, 24);
    lowerGrad.addColorStop(0, "#c61c31");
    lowerGrad.addColorStop(0.6, "#a51427");
    lowerGrad.addColorStop(1, "#750c1b");
    c.fillStyle = lowerGrad;
    c.strokeStyle = "#560813";
    c.lineWidth = 1.9;
    c.lineJoin = "round";
    c.beginPath();
    c.moveTo(-rx - 2, -2);
    c.bezierCurveTo(-rx - 6, 13, -rx * 0.4, 24, 0, 24.5);
    c.bezierCurveTo(rx * 0.4, 24, rx + 6, 13, rx + 2, -2);
    c.bezierCurveTo(rx * 0.55, 8, -rx * 0.55, 8, -rx - 2, -2);
    c.closePath();
    c.fill();
    c.stroke();
    const upperGrad = c.createLinearGradient(0, isSnug ? -28 : -10, 0, 17);
    upperGrad.addColorStop(0, "#f24356");
    upperGrad.addColorStop(0.5, "#d11f35");
    upperGrad.addColorStop(1, "#8c1021");
    c.fillStyle = upperGrad;
    c.strokeStyle = "#5a0915";
    c.lineWidth = 1.9;
    if (isSnug) {
      c.beginPath();
      c.moveTo(-rx - 1.5, -8.5);
      c.bezierCurveTo(-rx - 5.5, 4, -rx * 0.44, 15.5, 0, 16.5);
      c.bezierCurveTo(rx * 0.44, 15.5, rx + 5.5, 4, rx + 1.5, -8.5);
      c.bezierCurveTo(rx * 0.5, -1, -rx * 0.5, -1, -rx - 1.5, -8.5);
      c.closePath();
      c.fill();
      c.stroke();
      const topCowlGrad = c.createLinearGradient(0, -20.5, 0, 5);
      topCowlGrad.addColorStop(0, "#f54b5d");
      topCowlGrad.addColorStop(0.55, "#d32036");
      topCowlGrad.addColorStop(1, "#931122");
      c.fillStyle = topCowlGrad;
      c.beginPath();
      c.moveTo(-rx - 0.5, -15);
      c.bezierCurveTo(-rx * 0.55, -18.2, -rx * 0.24, -19.8, 0, -19.8);
      c.bezierCurveTo(rx * 0.24, -19.8, rx * 0.55, -18.2, rx + 0.5, -15);
      c.bezierCurveTo(rx + 4, -4.5, rx * 0.44, 4.5, 0, 5.2);
      c.bezierCurveTo(-rx * 0.44, 4.5, -rx - 4, -4.5, -rx - 0.5, -15);
      c.closePath();
      c.fill();
      c.stroke();
      c.save();
      c.strokeStyle = "rgba(84, 8, 20, 0.26)";
      c.lineWidth = 1.25;
      c.lineCap = "round";
      for (let i = -5; i <= 5; i++) {
        const u = i / 5.5;
        const gx = u * rx * 0.88;
        const topArch = -18.2 + u * u * 4.2;
        const botArch = 3.5 - u * u * 7.5;
        c.beginPath();
        c.moveTo(gx - u * 1.4, topArch + 1.5);
        c.lineTo(gx + u * 0.8, botArch - 1);
        c.stroke();
      }
      c.strokeStyle = "rgba(255, 212, 218, 0.46)";
      c.lineWidth = 1.9;
      c.beginPath();
      c.moveTo(-rx * 0.72, -16);
      c.quadraticCurveTo(0, -18.8, rx * 0.72, -16);
      c.stroke();
      if (style === "plush-pom") {
        c.strokeStyle = "#faf6f0";
        c.lineWidth = 3;
        c.beginPath();
        c.moveTo(-rx + 1, -14.5);
        c.quadraticCurveTo(0, -19.4, rx - 1, -14.5);
        c.stroke();
      } else if (style === "nordic") {
        c.strokeStyle = "#fff8ec";
        c.lineWidth = 1.65;
        c.beginPath();
        c.moveTo(-rx + 4, -12.5);
        c.quadraticCurveTo(0, -16.5, rx - 4, -12.5);
        c.stroke();
        c.strokeStyle = "#f2c768";
        c.lineWidth = 1.25;
        c.setLineDash([3, 3]);
        c.beginPath();
        c.moveTo(-rx + 6, -9.8);
        c.quadraticCurveTo(0, -13.8, rx - 6, -9.8);
        c.stroke();
        c.setLineDash([]);
      }
      c.restore();
    } else {
      c.beginPath();
      c.moveTo(-rx - 1, -7);
      c.bezierCurveTo(-rx - 5, 5, -rx * 0.42, 16, 0, 16.5);
      c.bezierCurveTo(rx * 0.42, 16, rx + 5, 5, rx + 1, -7);
      c.bezierCurveTo(rx * 0.46, 2.5, -rx * 0.46, 2.5, -rx - 1, -7);
      c.closePath();
      c.fill();
      c.stroke();
    }
    c.save();
    c.strokeStyle = "rgba(84, 8, 20, 0.28)";
    c.lineWidth = 1.25;
    c.lineCap = "round";
    for (let i = -5; i <= 5; i++) {
      const u = i / 5.5;
      const gx = u * rx * 0.88;
      const dip = (1 - u * u) * 11;
      c.beginPath();
      c.moveTo(gx - u * 1.8, -1 + dip * 0.45);
      c.lineTo(gx + u * 0.8, 12.5 + dip * 0.65);
      c.stroke();
    }
    c.restore();
    if (style === "plush-pom") {
      c.strokeStyle = "#faf6f0";
      c.lineWidth = 3.4;
      c.lineCap = "round";
      c.beginPath();
      c.moveTo(-rx + 2, 10.5);
      c.quadraticCurveTo(0, 26, rx - 2, 10.5);
      c.stroke();
    } else if (style === "nordic") {
      c.strokeStyle = "#fff8ec";
      c.lineWidth = 1.9;
      c.lineCap = "round";
      c.beginPath();
      c.moveTo(-rx + 4, 8.5);
      c.quadraticCurveTo(0, 23, rx - 4, 8.5);
      c.stroke();
      c.strokeStyle = "#f2c768";
      c.lineWidth = 1.4;
      c.setLineDash([3.2, 3.2]);
      c.beginPath();
      c.moveTo(-rx + 6, 11.5);
      c.quadraticCurveTo(0, 25.5, rx - 6, 11.5);
      c.stroke();
      c.setLineDash([]);
    } else {
      c.strokeStyle = "#fff8ec";
      c.lineWidth = 1.8;
      c.beginPath();
      c.moveTo(-rx + 4, 8.5);
      c.quadraticCurveTo(0, 23, rx - 4, 8.5);
      c.stroke();
      c.strokeStyle = "#f2c768";
      c.lineWidth = 1.4;
      c.beginPath();
      c.moveTo(-rx + 6, 11.5);
      c.quadraticCurveTo(0, 25.5, rx - 6, 11.5);
      c.stroke();
    }
    c.strokeStyle = "rgba(255, 206, 212, 0.42)";
    c.lineWidth = 2;
    c.lineCap = "round";
    c.beginPath();
    c.moveTo(-rx * 0.72, -1);
    c.quadraticCurveTo(0, 7.5, rx * 0.72, -1);
    c.stroke();
    c.save();
    c.translate(knotX, knotY + 2);
    c.rotate(0.11 + sway * 0.02);
    const tailGrad = c.createLinearGradient(-12, 0, 14, 46);
    tailGrad.addColorStop(0, "#ec384b");
    tailGrad.addColorStop(0.5, "#cc1d33");
    tailGrad.addColorStop(1, "#850e20");
    c.fillStyle = tailGrad;
    c.strokeStyle = "#560813";
    c.lineWidth = 1.85;
    c.lineJoin = "round";
    const txTip = sway * 0.45;
    const tyTip = 43 + bob;
    c.beginPath();
    c.moveTo(-7.5, 0);
    c.bezierCurveTo(-10.5, 16, -12.5 + txTip * 0.5, 31, -13 + txTip, tyTip);
    c.quadraticCurveTo(txTip, tyTip + 3.2, 13 + txTip, tyTip - 1.5);
    c.bezierCurveTo(12.5 + txTip * 0.5, 30, 10.5, 15, 8, 0);
    c.closePath();
    c.fill();
    c.stroke();
    c.save();
    c.clip();
    if (style === "nordic") {
      c.strokeStyle = "#fff8ee";
      c.lineWidth = 2.2;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 9.5);
      c.lineTo(14 + txTip, tyTip - 11);
      c.stroke();
      c.strokeStyle = "#1d6846";
      c.lineWidth = 3.2;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 6.2);
      c.lineTo(14 + txTip, tyTip - 7.7);
      c.stroke();
      c.strokeStyle = "#f2c768";
      c.lineWidth = 1.7;
      c.setLineDash([2.8, 2.8]);
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 6.2);
      c.lineTo(14 + txTip, tyTip - 7.7);
      c.stroke();
      c.setLineDash([]);
      c.strokeStyle = "#fff8ee";
      c.lineWidth = 1.9;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 3.2);
      c.lineTo(14 + txTip, tyTip - 4.7);
      c.stroke();
      drawSnowflake2D(c, txTip * 0.65, 22.5 + bob * 0.45, 6.2);
    } else if (style === "plush-pom") {
      c.fillStyle = "#faf5ee";
      c.fillRect(-16 + txTip, tyTip - 8.5, 32, 12);
      c.strokeStyle = "#f2c768";
      c.lineWidth = 1.8;
      c.beginPath();
      c.moveTo(-14 + txTip * 0.85, tyTip - 11.5);
      c.lineTo(14 + txTip * 0.85, tyTip - 13);
      c.stroke();
    } else {
      c.strokeStyle = "#fff8ee";
      c.lineWidth = 2.6;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 12);
      c.lineTo(14 + txTip, tyTip - 13.5);
      c.stroke();
      c.strokeStyle = "#f2c768";
      c.lineWidth = 2;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 8);
      c.lineTo(14 + txTip, tyTip - 9.5);
      c.stroke();
      c.strokeStyle = "#fff8ee";
      c.lineWidth = 2.4;
      c.beginPath();
      c.moveTo(-14 + txTip, tyTip - 4.2);
      c.lineTo(14 + txTip, tyTip - 5.7);
      c.stroke();
    }
    c.restore();
    if (style === "plush-pom") {
      drawPlushPom2D(c, txTip, tyTip + 6.8, 7.2);
    } else {
      c.strokeStyle = "#faf5ed";
      c.lineWidth = 2.3;
      c.lineCap = "round";
      for (let i = -2.5; i <= 2.5; i += 1) {
        const fx = i * 4.2 + txTip;
        c.beginPath();
        c.moveTo(fx, tyTip + 1);
        c.lineTo(fx + sway * 0.22 + i * 0.55, tyTip + 10.5);
        c.stroke();
      }
    }
    c.restore();
    const knotGrad = c.createRadialGradient(knotX - 3, knotY - 3, 2, knotX, knotY, 13.5);
    knotGrad.addColorStop(0, "#f44759");
    knotGrad.addColorStop(0.55, "#cc1d32");
    knotGrad.addColorStop(1, "#780c1c");
    c.fillStyle = knotGrad;
    c.strokeStyle = "#560813";
    c.lineWidth = 1.85;
    c.beginPath();
    c.ellipse(knotX, knotY, 13.2, 9.8, -0.14, 0, Math.PI * 2);
    c.fill();
    c.stroke();
    c.strokeStyle = "rgba(84, 8, 20, 0.42)";
    c.lineWidth = 1.45;
    c.beginPath();
    c.moveTo(knotX - 6, knotY - 4);
    c.quadraticCurveTo(knotX + 1, knotY + 1, knotX + 7, knotY + 4);
    c.stroke();
    if (charm === "holly") {
      drawHollyCharm2D(c, knotX + 1.5, knotY - 0.5);
    } else if (charm === "bell") {
      drawGoldBellCharm2D(c, knotX + 1, knotY + 5.5, sway * 0.045);
    }
    c.restore();
  }

  // inactive:./plazaSprite2dRenderer
  var PlazaSprite2DRenderer = class {
    isActive() {
      return false;
    }
    setOnImageReady() {
    }
    onKeyUp() {
    }
    resetLeftHandForMouse() {
    }
    onMouseAction() {
    }
  };

  // src/catEngine.ts
  var EDGE_PROTECTED_WASD_IDS = /* @__PURE__ */ new Set(["q", "w", "e", "a", "s", "d", "z", "x", "c", "space"]);
  var Spring = class {
    constructor(initial = 0, hz = 2.4, damping = 0.72) {
      __publicField(this, "x");
      __publicField(this, "v", 0);
      __publicField(this, "hz");
      __publicField(this, "damping");
      this.x = initial;
      this.hz = hz;
      this.damping = damping;
    }
    step(target, dt) {
      const w = 2 * Math.PI * this.hz;
      const n = Math.max(1, Math.ceil(dt * 240));
      const h = dt / n;
      for (let i = 0; i < n; i++) {
        this.v += (w * w * (target - this.x) - 2 * this.damping * w * this.v) * h;
        this.x += this.v * h;
      }
      return this.x;
    }
    kick(dv) {
      this.v += dv;
    }
    set(val) {
      this.x = val;
      this.v = 0;
    }
  };
  function parseHexRgb(color) {
    const c = color.trim();
    const hex = c.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (hex) {
      let h = hex[1];
      if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
      return [
        parseInt(h.slice(0, 2), 16),
        parseInt(h.slice(2, 4), 16),
        parseInt(h.slice(4, 6), 16)
      ];
    }
    const rgb = c.match(/^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)/i);
    if (rgb) {
      return [parseFloat(rgb[1]), parseFloat(rgb[2]), parseFloat(rgb[3])];
    }
    return null;
  }
  function blendHex(colorA, colorB, t2) {
    const a = parseHexRgb(colorA);
    const b = parseHexRgb(colorB);
    if (!a || !b) return colorA;
    const u = Math.max(0, Math.min(1, t2));
    const r = Math.round(a[0] + (b[0] - a[0]) * u);
    const g = Math.round(a[1] + (b[1] - a[1]) * u);
    const bl = Math.round(a[2] + (b[2] - a[2]) * u);
    return `rgb(${r}, ${g}, ${bl})`;
  }
  function colorWithAlpha(color, alpha) {
    const a = Math.max(0, Math.min(1, alpha));
    const c = color.trim();
    const hex = c.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/i);
    if (hex) {
      let h = hex[1];
      if (h.length === 3) h = h[0] + h[0] + h[1] + h[1] + h[2] + h[2];
      const r = parseInt(h.slice(0, 2), 16);
      const g = parseInt(h.slice(2, 4), 16);
      const b = parseInt(h.slice(4, 6), 16);
      return `rgba(${r}, ${g}, ${b}, ${a.toFixed(3)})`;
    }
    const rgb = c.match(/^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)(?:\s*,\s*([\d.]+))?\s*\)$/i);
    if (rgb) {
      const baseA = rgb[4] !== void 0 ? parseFloat(rgb[4]) : 1;
      return `rgba(${rgb[1]}, ${rgb[2]}, ${rgb[3]}, ${(baseA * a).toFixed(3)})`;
    }
    return c;
  }
  var BODY_SLICES = [
    { t: 0.12, hw: 49 },
    // forehead / ear base
    { t: 0.21, hw: 56 },
    // eye line
    { t: 0.3, hw: 60 },
    // chubby cheeks widest
    { t: 0.38, hw: 52 },
    // gentle neck indent
    { t: 0.47, hw: 54 },
    // upper chest
    { t: 0.57, hw: 62 },
    // mid chest
    { t: 0.68, hw: 70 },
    // plump belly
    { t: 0.79, hw: 73 },
    // widest soft thighs!
    { t: 0.9, hw: 69 },
    // lower thigh curve
    { t: 0.97, hw: 58 },
    // tapers softly inward at base!
    { t: 1, hw: 46 }
    // cozy bottom rest
  ];
  var ACTION_RENDER_AFTER_MS = 2200;
  var AMBIENT_RENDER_AFTER_MS = 1800;
  var AMBIENT_FRAME_MS = 44;
  var MAC_AMBIENT_FRAME_MS = 58;
  var IDLE_FRAME_MS = 66;
  var MAC_IDLE_FRAME_MS = 100;
  var DEEP_SLEEP_FRAME_MS = 100;
  var DEEP_SLEEP_ECO_FRAME_MS = 250;
  var DEEP_SLEEP_HIBERNATE_FRAME_MS = 500;
  var DEEP_SLEEP_ECO_AFTER_MS = 2e4;
  var DEEP_SLEEP_HIBERNATE_AFTER_MS = 75e3;
  var DEEP_SLEEP_ZERO_FPS_AFTER_MS = 12e4;
  var MAC_DEEP_SLEEP_HIBERNATE_AFTER_MS = 75e3;
  var MAC_DEEP_SLEEP_ZERO_FPS_AFTER_MS = 12e4;
  var KEYBOARD_HIT_HALF_WIDTH_RATIO = 0.54;
  var KEYBOARD_HIT_HALF_HEIGHT_RATIO = 0.56;
  var TAIL_PAT_WINDUP_GAP_MS = 260;
  var TAIL_CROSS_BLEND_RATE = 9;
  var _KuroCatEngine = class _KuroCatEngine {
    constructor(canvas, options) {
      __publicField(this, "canvas");
      __publicField(this, "ctx");
      __publicField(this, "isMacDesktop", false);
      __publicField(this, "running", false);
      __publicField(this, "hibernated", false);
      __publicField(this, "displaySleeping", false);
      __publicField(this, "rafId", null);
      __publicField(this, "idleFrameTimer", null);
      __publicField(this, "pacingTier", "action");
      __publicField(this, "directRafPrevMs", 0);
      __publicField(this, "lastRenderMs", 0);
      __publicField(this, "lastRenderPerfMs", 0);
      __publicField(this, "vsyncMs", 16.67);
      __publicField(this, "vsyncSamples", 0);
      __publicField(this, "highRefreshHits", 0);
      __publicField(this, "gameActive", false);
      __publicField(this, "kbCacheCanvas", null);
      __publicField(this, "kbCacheKey", "");
      __publicField(this, "gradCache", /* @__PURE__ */ new Map());
      __publicField(this, "lastActionAt", 0);
      __publicField(this, "lastAmbientAt", 0);
      __publicField(this, "deepSleepSinceMs", 0);
      __publicField(this, "lastTime", 0);
      __publicField(this, "elapsed", 0);
      __publicField(this, "showKeyBubbles", true);
      __publicField(this, "privacyMode", false);
      __publicField(this, "onAfterRender", null);
      /** Invoked inside the 2D fishing cat-space transform (with catShiftY applied) before fishing head overlay & foreground. */
      __publicField(this, "onRenderFishingCatOverlay", null);
      /** Optional custom 2D arm renderer for 2D fishing rod/reel gripping & catch hugging; returns true if handled. */
      __publicField(this, "onDrawCustomFishingArm", null);
      __publicField(this, "catBreed", "black");
      __publicField(this, "customSkin", null);
      __publicField(this, "crownVisible", false);
      __publicField(this, "crownVariant", "gold");
      __publicField(this, "santaHatVisible", false);
      __publicField(this, "santaHatPhase", 0);
      __publicField(this, "christmasScarfVisible", false);
      __publicField(this, "christmasScarfPhase", 0);
      __publicField(this, "whiteKeyboard", false);
      __publicField(this, "pad", new Trackpad());
      __publicField(this, "padWidth", 80);
      __publicField(this, "keyboardLayout", "65");
      __publicField(this, "keyboardOrientation", "cat");
      __publicField(this, "tailKeyMode", "smart");
      __publicField(this, "tailKeyIdSet", new Set(DEFAULT_TAIL_KEY_IDS));
      __publicField(this, "tailPickerActive", false);
      __publicField(this, "tailPickerSelection", null);
      __publicField(this, "tailPickerHoverId", null);
      __publicField(this, "renderScale", 1);
      __publicField(this, "chromaKeyBg", null);
      __publicField(this, "embedded", false);
      __publicField(this, "allowDeepSleepFreeze", true);
      __publicField(this, "dafeiyu", new DaFeiYuRenderer());
      __publicField(this, "animeChibi", new AnimeChibi2DRenderer());
      __publicField(this, "plazaSprite2d", new PlazaSprite2DRenderer());
      __publicField(this, "activePeripheralTheme", null);
      __publicField(this, "peripheralMouseBadgeImg", null);
      __publicField(this, "peripheralMouseBadgeUrl", "");
      __publicField(this, "foundationRgbPhase", 0);
      __publicField(this, "foundationKnobAngle", 0);
      __publicField(this, "purrAllowed", true);
      __publicField(this, "nameTag2d", new CatNameTag2D());
      __publicField(this, "catTail", {
        heldVks: /* @__PURE__ */ new Set(),
        targetX: 320,
        targetY: 345,
        tipX: 320,
        tipY: 250,
        reach: 0,
        hover: 0,
        tapAt: -1e4,
        patAt: -1e4,
        releaseAt: -1e4,
        impactSquash: 0,
        active: false
      });
      __publicField(this, "tailCrossLeft", 0);
      __publicField(this, "privacyClose", 0);
      __publicField(this, "privacyTypingAt", -1e4);
      __publicField(this, "lastMouseNX", 0.5);
      __publicField(this, "hasGlobalScreenCursor", false);
      __publicField(this, "eyeGazeMode", "screen");
      __publicField(this, "screenGazeAnchor", null);
      __publicField(this, "lastDt", 1 / 60);
      __publicField(this, "onTreatUpdate", null);
      __publicField(this, "treatActive", false);
      __publicField(this, "treatFlavor", "tuna");
      __publicField(this, "treatPhase", "idle");
      __publicField(this, "treatAmount", 1);
      __publicField(this, "treatFedCount", 0);
      __publicField(this, "treatAutoDemo", false);
      __publicField(this, "treatAutoStartMs", 0);
      __publicField(this, "treatSqueezing", false);
      __publicField(this, "treatHasPointer", false);
      __publicField(this, "treatPointerClientX", 0);
      __publicField(this, "treatPointerClientY", 0);
      __publicField(this, "treatTipX", 310);
      __publicField(this, "treatTipY", 148);
      __publicField(this, "treatGoalX", 310);
      __publicField(this, "treatGoalY", 148);
      __publicField(this, "treatNearTime", 0);
      __publicField(this, "treatSwatUntil", -1e4);
      __publicField(this, "treatSwatSide", 1);
      __publicField(this, "treatAfterglowUntil", -1e4);
      __publicField(this, "treatLickAmt", 0);
      __publicField(this, "treatBlissAmt", 0);
      __publicField(this, "treatImpatientAmt", 0);
      __publicField(this, "treatPopScale", 0);
      __publicField(this, "treatLickPhase", 0);
      __publicField(this, "treatPawBouncePhase", 0);
      __publicField(this, "treatSniffPhase", 0);
      __publicField(this, "treatLastLickCycle", 0);
      __publicField(this, "treatNextHeartAt", 0);
      __publicField(this, "treatLastEmitMs", 0);
      // Dynamic logical proportions (65% compact = 420x440; 108-key full-size = 540x456)
      __publicField(this, "logicalW", 420);
      __publicField(this, "logicalH", 440);
      __publicField(this, "lastStageCssW", 420);
      __publicField(this, "catCenterX", 196);
      __publicField(this, "catTopY", 82);
      __publicField(this, "catBaseY", 308);
      __publicField(this, "catHeight", 226);
      // Mechanical keyboard deck below the sitting cat
      __publicField(this, "kbCenterX", 214);
      __publicField(this, "kbCenterY", 353);
      __publicField(this, "kbWidth", 266);
      __publicField(this, "kbHeight", 74);
      __publicField(this, "kbTiltRad", 3.4 * Math.PI / 180);
      // True-scale white oval mouse / optional drawing tablet to the left of keyboard + optional 2D Pro Gamepad
      __publicField(this, "mouseVisible", true);
      __publicField(this, "tabletActive", false);
      __publicField(this, "gamepadActive", false);
      __publicField(this, "fishing2dHook", null);
      __publicField(this, "fishing2dPose", null);
      __publicField(this, "gpTarget", { lx: 0, ly: 0, rx: 0, ry: 0, lt: 0, rt: 0, buttons: 0 });
      __publicField(this, "gpSmLx", 0);
      __publicField(this, "gpSmLy", 0);
      __publicField(this, "gpSmRx", 0);
      __publicField(this, "gpSmRy", 0);
      __publicField(this, "gpSmLt", 0);
      __publicField(this, "gpSmRt", 0);
      __publicField(this, "gpBtnAnim", new Float32Array(12));
      __publicField(this, "gpLastButtons", 0);
      __publicField(this, "gpLastLtActive", false);
      __publicField(this, "gpLastRtActive", false);
      __publicField(this, "gpLastInputAt", -1e4);
      __publicField(this, "gpInputLive", false);
      __publicField(this, "gpBounce", 0);
      __publicField(this, "gpTapL", 0);
      __publicField(this, "gpTapR", 0);
      __publicField(this, "gpTailWasActive", false);
      __publicField(this, "gpTailLastTargetKey", "");
      __publicField(this, "gpClock", 0);
      __publicField(this, "tabletPenX", 0);
      __publicField(this, "tabletPenY", 0);
      __publicField(this, "tabletTargetPenX", 0);
      __publicField(this, "tabletTargetPenY", 0);
      __publicField(this, "tabletStrokes", []);
      __publicField(this, "tabletWasDrawing", false);
      __publicField(this, "mouseBaseX", 54);
      __publicField(this, "mouseBaseY", 334);
      __publicField(this, "mouseStyle", "classic");
      __publicField(this, "critterTailPhase", 0);
      __publicField(this, "critterTailLag", 0);
      __publicField(this, "critterTailVel", 0);
      __publicField(this, "mouseOffsetX", 0);
      __publicField(this, "mouseOffsetY", 0);
      __publicField(this, "mouseTargetOffsetX", 0);
      __publicField(this, "mouseTargetOffsetY", 0);
      __publicField(this, "mouseLeftDown", false);
      __publicField(this, "mouseRightDown", false);
      __publicField(this, "mouseMiddleDown", false);
      __publicField(this, "mouseDownAt", {
        left: 0,
        right: 0,
        middle: 0
      });
      __publicField(this, "mouseLeftPress", 0);
      __publicField(this, "mouseRightPress", 0);
      __publicField(this, "mouseMiddlePress", 0);
      __publicField(this, "lastMouseClickAt", -1e4);
      __publicField(this, "mouseScrollFlash", 0);
      __publicField(this, "lastMouseMoveAt", -1e4);
      __publicField(this, "lastMouseNY", 0.5);
      __publicField(this, "lastCursorEyeAt", -1e4);
      __publicField(this, "mouseBadges", []);
      // Cursor & 100% live eye tracking + 2.5D head turn
      __publicField(this, "cursorRelX", 0.5);
      __publicField(this, "cursorRelY", 0.5);
      __publicField(this, "hasPointerPosition", false);
      __publicField(this, "cursorOverCat", false);
      __publicField(this, "eyeLookX", 0);
      __publicField(this, "eyeLookY", 0);
      __publicField(this, "faceTurnX", 0);
      // Staggered 240Hz spring hierarchy: eyes fastest (9.5Hz near-critically damped -> liquid silky!) -> ears (5.2Hz) -> head (2.6Hz) -> spine (1.9Hz)
      __publicField(this, "eyeXSpring", new Spring(0, 9.5, 0.96));
      __publicField(this, "eyeYSpring", new Spring(0, 9.5, 0.96));
      __publicField(this, "earPerkSpring", new Spring(0, 5.2, 0.36));
      __publicField(this, "headTiltSpring", new Spring(0, 2.6, 0.62));
      __publicField(this, "faceTurnSpring", new Spring(0, 2.9, 0.74));
      __publicField(this, "spineLeanSpring", new Spring(0, 1.9, 0.72));
      __publicField(this, "hunchSpring", new Spring(0, 2, 0.68));
      __publicField(this, "squashSpring", new Spring(0, 2.6, 0.54));
      __publicField(this, "curiousSpring", new Spring(0, 3.8, 0.72));
      __publicField(this, "crossSpring", new Spring(0, 1.9, 0.86));
      __publicField(this, "deskHopSpring", new Spring(0, 9.2, 0.34));
      __publicField(this, "headsetSpring", new Spring(0, 5.4, 0.7));
      __publicField(this, "scruffSpring", new Spring(0, 5, 0.72));
      __publicField(this, "scruffSwingSpring", new Spring(0, 2.9, 0.24));
      __publicField(this, "tailRecoilSpring", new Spring(0, 7.6, 0.42));
      __publicField(this, "peekSpring", new Spring(0, 4.4, 0.72));
      __publicField(this, "peekHoverSpring", new Spring(0, 5.8, 0.74));
      __publicField(this, "headphonesOn", false);
      // Alive cat emotional state machine: curious (laser-pointer eyes), sleepy loaf (Zzz), idle fidgets, cross (airplane ears + tail desk-thump!)
      __publicField(this, "lastInputAt", performance.now());
      __publicField(this, "asleep", false);
      __publicField(this, "sleepAmount", 0);
      __publicField(this, "breathPhase", 0);
      __publicField(this, "tailDriftPhase", 0);
      __publicField(this, "wakeAt", -1e4);
      __publicField(this, "nextZAt", 0);
      __publicField(this, "agentThinking", false);
      __publicField(this, "thinkWanted", false);
      __publicField(this, "thinkAmt", 0);
      __publicField(this, "thinkPhase", 0);
      __publicField(this, "nextThinkFxAt", 0);
      __publicField(this, "pointerSamples", []);
      __publicField(this, "lastPointerSampleX", null);
      __publicField(this, "lastPointerSampleY", null);
      __publicField(this, "lastPointerSampleAt", -1e4);
      __publicField(this, "curiousUntil", -1e4);
      __publicField(this, "curiousAmount", 0);
      __publicField(this, "annoy", 0);
      __publicField(this, "lastPokeAt", -1e4);
      __publicField(this, "isCross", false);
      __publicField(this, "crossSince", -1e4);
      __publicField(this, "crossCooldownUntil", -1e4);
      __publicField(this, "crossAmount", 0);
      __publicField(this, "crossHuffDir", -1);
      __publicField(this, "thumpPhase", 0);
      __publicField(this, "thumpLift", 0);
      __publicField(this, "thumpLash", 0);
      __publicField(this, "lastSlamAt", -1e4);
      __publicField(this, "deskHopY", 0);
      __publicField(this, "idleAct", null);
      __publicField(this, "nextIdleActAt", performance.now() + 4500);
      __publicField(this, "fxParticles", []);
      // New rich idle vignettes (doze nod-off, yawn, stretch, groom face-wash, biscuit knead)
      __publicField(this, "dozeLidClose", 0);
      __publicField(this, "dozeNod", 0);
      __publicField(this, "dozeJoltFired", false);
      __publicField(this, "yawnAmount", 0);
      __publicField(this, "stretchAmount", 0);
      __publicField(this, "groomAmount", 0);
      __publicField(this, "groomLickAmount", 0);
      __publicField(this, "groomEarPressLeft", 0);
      __publicField(this, "groomEarPressRight", 0);
      __publicField(this, "groomSparkleSpawned", false);
      __publicField(this, "kneadAmount", 0);
      __publicField(this, "kneadPhase", 0);
      __publicField(this, "waveAmount", 0);
      __publicField(this, "wavePhase", 0);
      __publicField(this, "cheerAmount", 0);
      __publicField(this, "cheerPhase", 0);
      __publicField(this, "celebrateFxSpawned", false);
      __publicField(this, "hadHeartyPet", false);
      __publicField(this, "petEndedAt", -1e4);
      __publicField(this, "yawnDoneThisIdle", false);
      __publicField(this, "dozeDoneThisIdle", false);
      // New interactive states: scruffed drag + body-zone boop / chin scratch / tail poke
      __publicField(this, "isDragging", false);
      __publicField(this, "scruffDemoUntil", -1e4);
      __publicField(this, "scruffAmount", 0);
      __publicField(this, "scruffSwing", 0);
      __publicField(this, "scruffDragVelX", 0);
      __publicField(this, "dizzyUntil", -1e4);
      __publicField(this, "dizzyAmount", 0);
      __publicField(this, "dizzyPhase", 0);
      __publicField(this, "dizzyWobblePhase", 0);
      __publicField(this, "dizzyStarPhase", 0);
      __publicField(this, "lastDizzySfxAt", -1e4);
      __publicField(this, "scruffShakeXDir", 0);
      __publicField(this, "scruffShakeXOpp", 0);
      __publicField(this, "scruffShakeXTimes", []);
      __publicField(this, "scruffShakeYDir", 0);
      __publicField(this, "scruffShakeYOpp", 0);
      __publicField(this, "scruffShakeYTimes", []);
      __publicField(this, "scruffShakeLastAt", -1e4);
      __publicField(this, "boopStartAt", -1e4);
      __publicField(this, "boopUntil", -1e4);
      __publicField(this, "boopAmount", 0);
      __publicField(this, "boopCrossEye", 0);
      __publicField(this, "boopSneezeFired", false);
      __publicField(this, "boopShake", 0);
      __publicField(this, "chinScratchEnergy", 0);
      __publicField(this, "companionPurrUntil", -1e4);
      __publicField(this, "onNightLampReady");
      __publicField(this, "chinAmount", 0);
      __publicField(this, "habitChinAnticipate", false);
      __publicField(this, "habitTailGuard", false);
      __publicField(this, "chinHoverSince", -1e4);
      __publicField(this, "tailGuardAmount", 0);
      // Classic vintage pull-chain night lamp (2D parity with NightLamp3D)
      __publicField(this, "nightLampDesired", false);
      __publicField(this, "lastNightLampInteractable2D", false);
      __publicField(this, "nightLampPresence", 0);
      __publicField(this, "nightLampLitTarget", false);
      __publicField(this, "nightLampLitAmount", 0);
      __publicField(this, "nightLampHovered", false);
      __publicField(this, "nightLampPhase", 0);
      __publicField(this, "lampPullMode", "none");
      __publicField(this, "lampPullElapsed", 0);
      __publicField(this, "lampPullClicked", false);
      __publicField(this, "lampPullDrop", 0);
      __publicField(this, "lampLookWeight", 0);
      __publicField(this, "lampPawWeight", 0);
      __publicField(this, "lampChainSwing", 0);
      __publicField(this, "lampChainSwingVel", 0);
      __publicField(this, "lampShadeNod", 0);
      __publicField(this, "lampShadeNodVel", 0);
      __publicField(this, "nextHeartAt", 0);
      __publicField(this, "tailRecoil", 0);
      __publicField(this, "tailGlanceUntil", -1e4);
      __publicField(this, "tailGlanceAmount", 0);
      __publicField(this, "tailPokeTimes", []);
      __publicField(this, "tailLastPokePts", []);
      __publicField(this, "tailLastPokeAt", -1e4);
      __publicField(this, "tailYowlStartAt", -1e4);
      __publicField(this, "tailYowlAmount", 0);
      __publicField(this, "tailYowlWidth", 1);
      __publicField(this, "liveTailCurvePts", []);
      // Screen-edge peek mode (cat hides keyboard & torso off-edge, peeking ONLY its head & gripping paws!)
      __publicField(this, "peekEdge", "none");
      __publicField(this, "peekPreviewEdge", "none");
      __publicField(this, "peekVisualEdge", "left");
      __publicField(this, "peekAmount", 0);
      __publicField(this, "peekHover", 0);
      __publicField(this, "peekTransform", { tx: 0, ty: 0, rot: 0, pivotX: 196, pivotY: 136 });
      // Spine-shear deformation state (exact measured flexible cat spine + playful typing body/head sway!)
      __publicField(this, "spineLean", 0);
      // -1 (mouse lean: head shifts -46px left while hips stay anchored!) .. +1
      __publicField(this, "headTilt", 0);
      __publicField(this, "typingHunch", 0);
      // 0..1 lowers head & rounds posture slightly when typing
      __publicField(this, "typingSway", 0);
      // -1..+1 lively left-right torso & head sway while typing!
      __publicField(this, "typingSwayVel", 0);
      __publicField(this, "typingGroovePhase", 0);
      __publicField(this, "lastKeyBias", 0);
      __publicField(this, "strikeRock", 0);
      __publicField(this, "strikeRockVel", 0);
      __publicField(this, "bodyBob", 0);
      __publicField(this, "kbBounce", 0);
      // Blinking, petting, ear micro-twitch, typing rhythm
      __publicField(this, "nextBlinkAt", 2.8);
      __publicField(this, "blinkProgress", 0);
      __publicField(this, "isBlinking", false);
      __publicField(this, "lastPetCursorX", null);
      __publicField(this, "lastPetCursorY", null);
      __publicField(this, "petAnchorX", null);
      __publicField(this, "petAnchorY", null);
      __publicField(this, "petStrokeDirX", 0);
      __publicField(this, "petStrokeDirY", 0);
      __publicField(this, "petStrokeTravel", 0);
      __publicField(this, "petReverseTravel", 0);
      __publicField(this, "petStrokeCount", 0);
      __publicField(this, "lastPetMoveAt", -1e4);
      __publicField(this, "petEnergy", 0);
      __publicField(this, "squintAmount", 0);
      __publicField(this, "earTwitchLeft", 0);
      __publicField(this, "earTwitchRight", 0);
      __publicField(this, "recentKeyTimes", []);
      __publicField(this, "typingEnergy", 0);
      __publicField(this, "lastAnyKeyAt", -1e4);
      __publicField(this, "lastRealKeyAt", -1e4);
      __publicField(this, "lastKeySynthetic", false);
      // Paws & continuous held-key tracking (Fixes #3)
      __publicField(this, "leftPaw");
      __publicField(this, "rightPaw");
      __publicField(this, "lastSpacePaw", "left");
      __publicField(this, "heldKeys", /* @__PURE__ */ new Map());
      __publicField(this, "catTailHeldAt", /* @__PURE__ */ new Map());
      // Keys & bubbles
      __publicField(this, "keyAnims", /* @__PURE__ */ new Map());
      __publicField(this, "bubbles", []);
      __publicField(this, "nextBubbleId", 1);
      __publicField(this, "fpsCap", 0);
      __publicField(this, "sleepTrimSent", false);
      __publicField(this, "onDeepSleep", null);
      __publicField(this, "onInteractionSync", null);
      __publicField(this, "renderFrame", (now) => {
        var _a, _b, _c;
        if (!this.running || this.displaySleeping) {
          this.rafId = null;
          return;
        }
        const frameId = this.rafId;
        const workStart = performance.now();
        if (this.directRafPrevMs > 0) {
          const gap = now - this.directRafPrevMs;
          if (gap >= 3.2 && gap <= 25) {
            if (gap < 13.5) {
              this.highRefreshHits = Math.min(4, this.highRefreshHits + 1);
              if (this.highRefreshHits >= 2) {
                this.vsyncMs = Math.min(this.vsyncMs, gap);
              }
            } else {
              this.highRefreshHits = Math.max(0, this.highRefreshHits - 1);
              if (this.highRefreshHits === 0) {
                this.vsyncMs = this.vsyncSamples === 0 ? gap : this.vsyncMs * 0.75 + gap * 0.25;
              }
            }
            if (this.vsyncSamples < 8) {
              this.vsyncSamples += 1;
            }
          }
        }
        const uncapped = this.fpsCap === 999;
        const gameEcoActive = this.gameActive && this.fpsCap === 0;
        const eco30 = gameEcoActive || this.fpsCap === 30;
        const highRefreshGameEco = gameEcoActive && this.vsyncMs < 13.5;
        const preTier = this.computePacingTier(now);
        if (preTier === "sleep") {
          if (this.deepSleepSinceMs === 0) this.deepSleepSinceMs = now;
        } else {
          this.deepSleepSinceMs = 0;
        }
        const sleepTargetMs = preTier === "sleep" ? this.getTargetIntervalMs("sleep", eco30, now) : DEEP_SLEEP_FRAME_MS;
        const ambientTargetMs = this.getAmbientFrameMs();
        const idleTargetMs = this.getIdleFrameMs();
        const minIntervalMs = preTier === "action" ? uncapped ? 0 : eco30 ? Math.max(20, 33.33 - this.vsyncMs * 0.45) : this.vsyncMs < 13.5 ? Math.max(10, 16.67 - this.vsyncMs * 0.45) : 0 : preTier === "ambient" ? Math.max(36, ambientTargetMs - 8) : preTier === "idle" ? Math.max(56, idleTargetMs - 10) : Math.round(sleepTargetMs * 0.85);
        if (this.lastRenderMs > 0 && minIntervalMs > 0) {
          const sinceLast = now - this.lastRenderMs;
          if (sinceLast >= 0 && sinceLast < minIntervalMs) {
            if (preTier === "action" && !highRefreshGameEco) {
              this.pacingTier = "action";
              this.directRafPrevMs = now;
              this.rafId = requestAnimationFrame(this.renderFrame);
            } else {
              const preTargetMs = preTier === "action" && highRefreshGameEco ? 33.33 : this.getTargetIntervalMs(preTier, eco30, now);
              const remainingMs = preTargetMs - sinceLast;
              this.directRafPrevMs = 0;
              this.scheduleNextFrame(
                preTier,
                Math.max(4, Math.floor(remainingMs - Math.max(4, this.vsyncMs * 0.5)))
              );
            }
            return;
          }
        }
        const maxDt = preTier === "sleep" ? 0.55 : 0.05;
        const dt = Math.min(maxDt, Math.max(1e-3, (now - this.lastTime) / 1e3));
        this.lastTime = now;
        this.lastRenderMs = now;
        this.lastRenderPerfMs = workStart;
        this.update(dt, now);
        this.render();
        (_a = this.onAfterRender) == null ? void 0 : _a.call(this);
        if (this.rafId !== frameId) return;
        if (this.sleepAmount > 0.96) {
          if (!this.sleepTrimSent) {
            this.sleepTrimSent = true;
            (_b = this.onDeepSleep) == null ? void 0 : _b.call(this);
          }
        } else if (this.sleepAmount < 0.2) {
          this.sleepTrimSent = false;
        }
        const tier = this.computePacingTier(now);
        if (tier === "sleep") {
          if (this.deepSleepSinceMs === 0) this.deepSleepSinceMs = now;
          const sleepDur = Math.max(0, now - this.deepSleepSinceMs);
          if (this.allowDeepSleepFreeze && sleepDur >= this.getDeepSleepZeroFpsAfterMs() && this.sleepAmount > 0.98 && this.fxParticles.length === 0 && this.bubbles.length === 0 && this.mouseBadges.length === 0) {
            this.rafId = null;
            this.idleFrameTimer = null;
            this.directRafPrevMs = 0;
            this.pacingTier = "sleep";
            this.hibernated = true;
            this.releaseOffscreenCaches();
            (_c = this.onDeepSleep) == null ? void 0 : _c.call(this);
            return;
          }
        } else {
          this.deepSleepSinceMs = 0;
        }
        if (tier === "action" && !highRefreshGameEco) {
          this.pacingTier = "action";
          this.directRafPrevMs = now;
          this.rafId = requestAnimationFrame(this.renderFrame);
          return;
        }
        this.directRafPrevMs = 0;
        const workMs = performance.now() - workStart;
        const targetMs = tier === "action" && highRefreshGameEco ? 33.33 : this.getTargetIntervalMs(tier, eco30, now);
        const sleepMs = Math.max(
          4,
          Math.floor(targetMs - workMs - Math.max(4, this.vsyncMs * 0.5))
        );
        this.scheduleNextFrame(tier, sleepMs);
      });
      var _a;
      this.canvas = canvas;
      this.embedded = Boolean(options == null ? void 0 : options.embedded);
      this.allowDeepSleepFreeze = (options == null ? void 0 : options.allowDeepSleepFreeze) !== void 0 ? Boolean(options.allowDeepSleepFreeze) : !this.embedded;
      this.isMacDesktop = !this.embedded && typeof navigator !== "undefined" && /Mac/i.test(navigator.platform || navigator.userAgent);
      const ctx = this.isMacDesktop ? (_a = canvas.getContext("2d", { alpha: true, willReadFrequently: true })) != null ? _a : canvas.getContext("2d") : canvas.getContext("2d");
      if (!ctx) throw new Error("Could not initialize 2D canvas context");
      this.ctx = ctx;
      for (const layout of Object.values(KEYBOARD_LAYOUTS)) {
        for (const k of layout.keys) {
          if (!this.keyAnims.has(k.id)) {
            this.keyAnims.set(k.id, { pressed: false, pressAmount: 0, lastHitAt: -1e4 });
          }
        }
      }
      this.leftPaw = {
        side: "left",
        shoulderNormY: 0.65,
        shoulderHalfX: -43,
        pos: { x: this.catCenterX - 18, y: this.catBaseY },
        vel: { x: 0, y: 0 },
        target: { x: this.catCenterX - 18, y: this.catBaseY },
        mode: "idle",
        idleWeight: 1,
        curlWeight: 0,
        pokeTime: 1,
        impactSquash: 0,
        lastActiveAt: -1e4,
        smears: []
      };
      this.rightPaw = {
        side: "right",
        shoulderNormY: 0.65,
        shoulderHalfX: 43,
        pos: { x: this.catCenterX + 18, y: this.catBaseY },
        vel: { x: 0, y: 0 },
        target: { x: this.catCenterX + 18, y: this.catBaseY },
        mode: "idle",
        idleWeight: 1,
        curlWeight: 0,
        pokeTime: 1,
        impactSquash: 0,
        lastActiveAt: -1e4,
        smears: []
      };
      this.plazaSprite2d.setOnImageReady(() => this.wakeAction());
      this.animeChibi.setOnImageReady(() => this.wakeAction());
      this.resize();
      window.addEventListener("resize", () => this.resize());
    }
    get padDepth() {
      const layout = getKeyboardLayout(this.keyboardLayout);
      const unitWidth = this.kbWidth / layout.totalUnits;
      const unitDepth = this.kbHeight / layout.totalRows;
      return this.padWidth * PAD_DEPTH_RATIO * unitDepth / unitWidth;
    }
    deskWidthScale(y) {
      return 0.995 + 0.08 * y / this.kbHeight;
    }
    get padCenterX() {
      return -(this.kbWidth + this.padWidth) / 2 - 7;
    }
    get padCenterY() {
      return padCenterDepth(this.kbHeight, this.padDepth);
    }
    get padShear() {
      return this.padCenterX * 0.08 / this.kbHeight;
    }
    get padTravel() {
      return this.pad.pressed || this.mouseLeftDown || this.mouseRightDown ? 0.8 : 0;
    }
    setTrackpad(enabled) {
      if (this.pad.enabled === enabled) return;
      this.pad.setEnabled(enabled);
      this.syncLayoutPositions();
      this.wakeAction();
    }
    setMouseStyle(style) {
      const next = style === "critter" ? "critter" : "classic";
      if (this.mouseStyle === next) return;
      this.mouseStyle = next;
      this.clearGradCache();
      this.wakeAction();
    }
    onTrackpad(points) {
      if (!this.pad.enabled) return;
      const now = performance.now();
      this.pad.setContacts(points, now);
      if (points.length) {
        this.wakeCat(now, "abrupt", false);
        this.lastMouseMoveAt = now;
        this.leftPaw.mode = "mouse";
        this.leftPaw.lastActiveAt = now;
      }
      this.wakeAction();
    }
    padOffset(point = this.pad.target) {
      const p = padPosition(
        point,
        this.keyboardOrientation === "cat",
        this.padWidth * PAD_USABLE,
        this.padDepth * PAD_USABLE
      );
      return {
        x: p.x * this.deskWidthScale(this.padCenterY + p.y) + this.padShear * p.y,
        y: p.y + this.padTravel
      };
    }
    padWorldPoint(point = this.pad.target) {
      const p = this.padOffset(point);
      const c = Math.cos(this.kbTiltRad);
      const s = Math.sin(this.kbTiltRad);
      return {
        x: this.mouseBaseX + p.x * c - p.y * s,
        y: this.mouseBaseY + this.deskHopY + p.x * s + p.y * c
      };
    }
    setPurrAllowed(allowed) {
      this.purrAllowed = allowed;
      if (!allowed) {
        catAudio.setPurrIntensity(0);
      }
    }
    isAnimeSprite2DBreed() {
      var _a;
      return this.catBreed === "dafeiyu" || Boolean((_a = this.animeChibi) == null ? void 0 : _a.isActive());
    }
    activeAnimeRenderer() {
      var _a;
      return ((_a = this.animeChibi) == null ? void 0 : _a.isActive()) ? this.animeChibi : this.dafeiyu;
    }
    isFoundationRgbKeyboard() {
      var _a;
      return ((_a = this.activePeripheralTheme) == null ? void 0 : _a.keyboard) === "foundation_rgb";
    }
    isMilkTeaRgbMouse() {
      var _a;
      return ((_a = this.activePeripheralTheme) == null ? void 0 : _a.mouse) === "milktea_rgb";
    }
    syncPrivacyLabel() {
      if (this.privacyMode || this.privacyClose > 0.01) {
        this.wakeAction();
      }
    }
    setPrivacyMode(active) {
      this.wakeAction();
      this.privacyMode = active;
      this.dafeiyu.onPrivacyModeChanged(active);
      this.animeChibi.onPrivacyModeChanged(active);
      if (active) {
        this.dizzyUntil = -1e4;
        this.dizzyAmount = 0;
        this.tailYowlStartAt = -1e4;
        this.tailYowlAmount = 0;
        this.tailYowlWidth = 1;
        this.resetScruffShakeDetector();
        this.heldKeys.clear();
        this.catTail.heldVks.clear();
        this.catTailHeldAt.clear();
        this.catTail.active = false;
        this.bubbles.length = 0;
        for (const anim of this.keyAnims.values()) {
          anim.pressed = false;
          anim.pressAmount = 0;
        }
      }
    }
    setThinkingMode(active) {
      const changed = this.agentThinking !== active;
      this.agentThinking = active;
      const now = performance.now();
      if (active) {
        this.lastInputAt = now;
        this.asleep = false;
        this.idleAct = null;
        this.yawnDoneThisIdle = false;
        this.dozeDoneThisIdle = false;
        if (changed) {
          this.nextThinkFxAt = now + 450;
        }
        this.wakeAction(now);
      } else if (changed) {
        this.wakeAction(now);
      }
    }
    onPrivacyTyping() {
      this.privacyTypingAt = performance.now();
      this.wakeAction(this.privacyTypingAt);
      const peekCalm = 1 - Math.max(0, Math.min(1, this.peekAmount));
      if (this.isAnimeSprite2DBreed()) {
        if (peekCalm > 0.2) this.activeAnimeRenderer().onPrivacyTyping();
      } else if (peekCalm > 0.2) {
        this.squashSpring.kick(0.65 * peekCalm);
      }
    }
    setRenderScale(scale) {
      this.renderScale = Math.max(0.2, Math.min(2, scale));
      this.wakeAction();
    }
    setChromaKeyBg(hex) {
      const next = typeof hex === "string" && hex.trim() ? hex.trim() : null;
      if (this.chromaKeyBg === next) return;
      this.chromaKeyBg = next;
      this.kbCacheKey = "";
      this.wakeAction();
    }
    /**
     * Captures a transparent PNG snapshot of the current 2D cat/character, worn 2D accessories,
     * and keyboard/peripheral in a single synchronous render, then restores live state immediately.
     */
    capturePoseDataUrl(pose = "exhausted") {
      const prevBg = this.chromaKeyBg;
      const prevAsleep = this.asleep;
      const prevSleepAmount = this.sleepAmount;
      const prevPetEnergy = this.petEnergy;
      let dataUrl = "";
      try {
        this.chromaKeyBg = null;
        if (pose === "exhausted" || pose === "sleep") {
          this.asleep = true;
          this.sleepAmount = 1;
        } else if (pose === "happy") {
          this.asleep = false;
          this.sleepAmount = 0;
          this.petEnergy = Math.max(this.petEnergy, 0.9);
        }
        this.render();
        const w = this.canvas.width;
        const h = this.canvas.height;
        const scratch = document.createElement("canvas");
        scratch.width = w;
        scratch.height = h;
        const sctx = scratch.getContext("2d");
        if (sctx && w > 0 && h > 0) {
          sctx.drawImage(this.canvas, 0, 0);
          const imgData = sctx.getImageData(0, 0, w, h).data;
          let minX = w;
          let minY = h;
          let maxX = 0;
          let maxY = 0;
          for (let y = 0; y < h; y += 2) {
            const row2 = y * w * 4;
            for (let x = 0; x < w; x += 2) {
              if (imgData[row2 + x * 4 + 3] > 28) {
                if (x < minX) minX = x;
                if (x > maxX) maxX = x;
                if (y < minY) minY = y;
                if (y > maxY) maxY = y;
              }
            }
          }
          if (maxX > minX + 12 && maxY > minY + 12) {
            const pad = 6;
            const cx = Math.max(0, minX - pad);
            const cy = Math.max(0, minY - pad);
            const cw = Math.min(w - cx, maxX - minX + pad * 2);
            const ch = Math.min(h - cy, maxY - minY + pad * 2);
            const cropped = document.createElement("canvas");
            cropped.width = cw;
            cropped.height = ch;
            const cctx = cropped.getContext("2d");
            if (cctx) {
              cctx.drawImage(scratch, cx, cy, cw, ch, 0, 0, cw, ch);
              dataUrl = cropped.toDataURL("image/png");
            }
          }
          if (!dataUrl) {
            dataUrl = scratch.toDataURL("image/png");
          }
        } else {
          dataUrl = this.canvas.toDataURL("image/png");
        }
      } finally {
        this.chromaKeyBg = prevBg;
        this.asleep = prevAsleep;
        this.sleepAmount = prevSleepAmount;
        this.petEnergy = prevPetEnergy;
        this.render();
      }
      return dataUrl;
    }
    // ---- Interactive "喂猫条" (Churu Cat Treat) Public API & 2D Engine ----
    startTreatMode(flavor) {
      if (this.isAnimeSprite2DBreed()) return;
      if (flavor) {
        this.treatFlavor = flavor;
      }
      const now = performance.now();
      this.wakeAction(now);
      this.lastInputAt = now;
      this.asleep = false;
      this.isCross = false;
      this.annoy = 0;
      this.idleAct = null;
      this.petEnergy = 0;
      this.chinScratchEnergy = 0;
      this.boopUntil = -1e4;
      this.petStrokeCount = 0;
      this.petStrokeTravel = 0;
      this.treatActive = true;
      this.treatAmount = 1;
      this.treatPhase = "tracking";
      this.treatNearTime = 0;
      this.treatSwatUntil = -1e4;
      this.treatAfterglowUntil = -1e4;
      this.treatLastLickCycle = Math.floor(this.treatLickPhase / (Math.PI * 2));
      this.treatNextHeartAt = now + 260;
      const mouth = this.getTreatMouth2D();
      this.treatGoalX = mouth.x + 88;
      this.treatGoalY = mouth.y - 12;
      if (this.treatPopScale < 0.05) {
        this.treatTipX = this.treatGoalX;
        this.treatTipY = this.treatGoalY;
      }
      this.emitTreatStatus(true);
    }
    stopTreatMode() {
      const wasActive = this.treatActive || this.treatPhase !== "idle" || this.treatAutoDemo;
      this.treatActive = false;
      this.treatAutoDemo = false;
      this.treatSqueezing = false;
      this.treatHasPointer = false;
      this.treatPhase = "idle";
      this.treatNearTime = 0;
      this.treatSwatUntil = -1e4;
      this.treatAfterglowUntil = -1e4;
      if (wasActive) {
        this.wakeAction();
        this.emitTreatStatus(true);
      }
    }
    setTreatFlavor(flavor) {
      this.treatFlavor = flavor;
      this.wakeAction();
      this.emitTreatStatus(true);
    }
    setTreatPointer(clientX, clientY, squeezing) {
      this.treatPointerClientX = clientX;
      this.treatPointerClientY = clientY;
      this.treatHasPointer = true;
      this.treatSqueezing = Boolean(squeezing);
      if (this.treatActive) {
        this.lastInputAt = performance.now();
        this.wakeAction();
      }
    }
    setTreatAutoDemo(enabled) {
      const next = Boolean(enabled);
      this.treatAutoDemo = next;
      this.treatAutoStartMs = performance.now();
      if (next && (!this.treatActive || this.treatPhase === "idle" || this.treatPhase === "afterglow")) {
        this.startTreatMode(this.treatFlavor);
      }
      this.wakeAction();
      this.emitTreatStatus(true);
    }
    getTreatStatus() {
      return {
        active: this.treatActive,
        phase: this.treatPhase,
        amount: Math.max(0, Math.min(1, this.treatAmount)),
        flavor: this.treatFlavor,
        fedCount: this.treatFedCount,
        autoDemo: this.treatAutoDemo
      };
    }
    emitTreatStatus(force = false) {
      if (!this.onTreatUpdate) return;
      const nowMs = performance.now();
      if (!force && nowMs - this.treatLastEmitMs < 65) return;
      this.treatLastEmitMs = nowMs;
      this.onTreatUpdate(this.getTreatStatus());
    }
    getTreatMouth2D() {
      if (this.isAnimeSprite2DBreed()) {
        return { x: this.catCenterX, y: this.catTopY + this.catHeight * 0.44 };
      }
      const headPt = this.spinePoint(0.24, Math.sin(this.breathPhase));
      return {
        x: headPt.x + this.faceTurnX * 0.72,
        y: headPt.y + 19
      };
    }
    updateTreatState2D(dt, now) {
      const rate = (k) => 1 - Math.exp(-k * dt);
      if (!this.treatActive) {
        this.treatPopScale += (0 - this.treatPopScale) * rate(14);
        if (this.treatPopScale < 5e-3) this.treatPopScale = 0;
        this.treatLickAmt += (0 - this.treatLickAmt) * rate(14);
        this.treatBlissAmt += (0 - this.treatBlissAmt) * rate(9);
        this.treatImpatientAmt += (0 - this.treatImpatientAmt) * rate(12);
        return;
      }
      if (this.privacyMode || this.peekEdge !== "none") {
        this.stopTreatMode();
        return;
      }
      this.lastInputAt = now;
      const mouth = this.getTreatMouth2D();
      let squeezingNow = this.treatSqueezing;
      if (this.treatAutoDemo) {
        const autoSec = (now - this.treatAutoStartMs) / 1e3;
        if (this.treatPhase === "afterglow") {
          squeezingNow = false;
        } else if (autoSec < 0.85) {
          const u = autoSec / 0.85;
          this.treatGoalX = mouth.x + 92 + Math.sin(u * Math.PI * 2) * 18;
          this.treatGoalY = mouth.y - 12 + Math.cos(u * Math.PI * 2) * 14;
          squeezingNow = false;
        } else if (autoSec < 1.25) {
          const u = Math.max(0, Math.min(1, (autoSec - 0.85) / 0.4));
          const su = u * u * (3 - 2 * u);
          this.treatGoalX = mouth.x + 92 * (1 - su) + 4 * su;
          this.treatGoalY = mouth.y + 2 * (1 - su) + 4 * su;
          squeezingNow = false;
        } else {
          this.treatGoalX = mouth.x + 3 + Math.sin(this.treatLickPhase * 0.25) * 3;
          this.treatGoalY = mouth.y + 4;
          squeezingNow = true;
        }
      } else if (this.treatHasPointer) {
        const rect = this.canvas.getBoundingClientRect();
        if (rect.width > 4 && rect.height > 4) {
          const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
          if (uniformScale > 1e-3) {
            const pxCanvas = (this.treatPointerClientX - rect.left) / rect.width * this.canvas.width;
            const pyCanvas = (this.treatPointerClientY - rect.top) / rect.height * this.canvas.height;
            const lx = (pxCanvas - offsetX) / uniformScale;
            const ly = (pyCanvas - offsetY) / uniformScale;
            this.treatGoalX = Math.max(24, Math.min(this.logicalW - 24, lx));
            this.treatGoalY = Math.max(24, Math.min(this.logicalH - 54, ly));
          }
        }
      }
      const prevPhase = this.treatPhase;
      const dist = Math.hypot(this.treatGoalX - mouth.x, this.treatGoalY - mouth.y);
      const nearMouth = dist < 82;
      if (this.treatPhase === "afterglow") {
        if (now >= this.treatAfterglowUntil) {
          if (this.treatAutoDemo) {
            this.treatAmount = 1;
            this.treatPhase = "tracking";
            this.treatAutoStartMs = now;
            this.treatNearTime = 0;
          } else {
            this.stopTreatMode();
            return;
          }
        }
      } else if (nearMouth && squeezingNow && this.treatAmount > 1e-3) {
        this.treatPhase = "licking";
        this.treatNearTime = 0;
        this.treatSwatUntil = -1e4;
        this.treatGoalX = this.treatGoalX * 0.42 + (mouth.x + 4) * 0.58;
        this.treatGoalY = this.treatGoalY * 0.42 + (mouth.y + 6) * 0.58;
        this.treatAmount = Math.max(0, this.treatAmount - dt * 0.235);
        this.treatLickPhase = (this.treatLickPhase + dt * 15.8) % (Math.PI * 200);
        const lickCycle = Math.floor(this.treatLickPhase / (Math.PI * 2));
        if (lickCycle !== this.treatLastLickCycle) {
          this.treatLastLickCycle = lickCycle;
          catAudio.playTreatLick();
          this.squashSpring.kick(0.35);
        }
        if (now >= this.treatNextHeartAt) {
          this.treatNextHeartAt = now + 360 + Math.random() * 200;
          const side = Math.random() < 0.5 ? -1 : 1;
          this.fxParticles.push({
            kind: "heart",
            x: mouth.x + side * (36 + Math.random() * 14),
            y: mouth.y - 16 + Math.random() * 10,
            vx: side * 10,
            vy: -36 - Math.random() * 12,
            size: 13 + Math.random() * 3,
            createdAt: now,
            lifetime: 1350
          });
        }
        if (this.treatAmount <= 1e-3) {
          this.treatAmount = 0;
          this.treatPhase = "afterglow";
          this.treatAfterglowUntil = now + 2550;
          this.treatFedCount += 1;
          catAudio.playTreatFinish();
          this.squashSpring.kick(-0.85);
          for (const side of [-1, 0, 1]) {
            this.fxParticles.push({
              kind: side === 0 ? "sparkle" : "heart",
              x: mouth.x + side * 38,
              y: mouth.y - 24 - (side === 0 ? 14 : 0),
              vx: side * 24,
              vy: -44,
              size: side === 0 ? 13 : 14,
              createdAt: now,
              lifetime: 1450
            });
          }
          this.emitTreatStatus(true);
        }
      } else if (nearMouth) {
        this.treatNearTime += dt;
        if (this.treatNearTime > 3 && now > this.treatSwatUntil + 1400) {
          this.treatSwatUntil = now + 950;
          this.treatSwatSide = this.treatGoalX < mouth.x ? -1 : 1;
          this.treatNearTime = 1.2;
          catAudio.playTreatSwat();
          this.squashSpring.kick(0.55);
          this.fxParticles.push({
            kind: "sparkle",
            x: this.treatTipX,
            y: this.treatTipY - 12,
            vx: this.treatSwatSide * 18,
            vy: -22,
            size: 11,
            createdAt: now,
            lifetime: 550
          });
        }
        this.treatPhase = now < this.treatSwatUntil ? "impatient" : "approach";
      } else {
        this.treatNearTime = Math.max(0, this.treatNearTime - dt * 1.4);
        this.treatPhase = now < this.treatSwatUntil ? "impatient" : "tracking";
      }
      if (this.treatPhase === "afterglow") {
        this.treatLickPhase = (this.treatLickPhase + dt * 7.8) % (Math.PI * 200);
      } else if (this.treatPhase !== "licking") {
        this.treatPawBouncePhase = (this.treatPawBouncePhase + dt * (this.treatPhase === "approach" ? 9.5 : 6.4)) % (Math.PI * 2);
        this.treatSniffPhase = (this.treatSniffPhase + dt * 13) % (Math.PI * 2);
      }
      const isLicking = this.treatPhase === "licking";
      const isAfterglow = this.treatPhase === "afterglow";
      const isImpatient = this.treatPhase === "impatient";
      this.treatLickAmt += ((isLicking ? 1 : 0) - this.treatLickAmt) * rate(isLicking ? 18 : 12);
      this.treatBlissAmt += ((isLicking || isAfterglow ? 1 : 0) - this.treatBlissAmt) * rate(12);
      this.treatImpatientAmt += ((isImpatient ? 1 : 0) - this.treatImpatientAmt) * rate(16);
      const wantPop = isAfterglow ? 0 : 1;
      this.treatPopScale += (wantPop - this.treatPopScale) * rate(wantPop ? 18 : 14);
      const follow = rate(isLicking ? 24 : 20);
      this.treatTipX += (this.treatGoalX - this.treatTipX) * follow;
      this.treatTipY += (this.treatGoalY - this.treatTipY) * follow;
      if (isImpatient) {
        const swatWave = Math.sin(Math.max(0, Math.min(1, (this.treatSwatUntil - now) / 950)) * Math.PI);
        this.treatTipX += this.treatSwatSide * swatWave * 4.5;
      }
      if (prevPhase !== this.treatPhase || isLicking) {
        this.emitTreatStatus(prevPhase !== this.treatPhase);
      }
    }
    drawTreatStick2D(ctx) {
      if (this.treatPopScale <= 0.01) return;
      const spec = TREAT_FLAVORS[this.treatFlavor];
      const mouth = this.getTreatMouth2D();
      const onLeft = this.treatTipX < mouth.x - 20;
      const angle = onLeft ? Math.PI - 0.56 : 0.56;
      const rem = Math.max(0.08, Math.min(1, this.treatAmount));
      const bodyLen = 28 + rem * 68;
      const isLicking = this.treatPhase === "licking";
      const lickBite = isLicking ? 0.5 + 0.5 * Math.sin(this.treatLickPhase) : 0;
      ctx.save();
      ctx.translate(this.treatTipX, this.treatTipY);
      ctx.scale(this.treatPopScale, this.treatPopScale);
      ctx.rotate(angle);
      if (this.treatAmount > 0.01) {
        const ps = isLicking ? 1.02 + 0.2 * (1 - lickBite) : this.treatSqueezing ? 1.14 : 0.86;
        ctx.save();
        ctx.scale(ps, ps);
        ctx.fillStyle = spec.pureeColor;
        ctx.strokeStyle = "#8d6d4f";
        ctx.lineWidth = 1.25;
        ctx.beginPath();
        ctx.ellipse(-1.5, 0.4, 7.8, 5.4, -0.06, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = spec.pureeSpeck;
        ctx.globalAlpha = 0.42;
        ctx.beginPath();
        ctx.arc(-3.5, 1.6, 1.1, 0, Math.PI * 2);
        ctx.arc(0.8, -1.2, 0.9, 0, Math.PI * 2);
        ctx.arc(-0.8, 2.2, 0.8, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = 0.85;
        ctx.fillStyle = spec.pureeHighlight;
        ctx.beginPath();
        ctx.ellipse(-3.6, -1.8, 2.8, 1.4, -0.25, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      ctx.fillStyle = this.cachedLinearGradient("treat:foil", 4, -9, 4, 9, [
        [0, "#eef2f6"],
        [0.5, "#cfd6df"],
        [1, "#adb6c2"]
      ]);
      ctx.strokeStyle = "#5b6472";
      ctx.lineWidth = 1.35;
      ctx.beginPath();
      ctx.moveTo(4, -4.8);
      ctx.lineTo(13, -9.2);
      ctx.lineTo(13, 9.2);
      ctx.lineTo(4, 4.8);
      ctx.closePath();
      ctx.fill();
      ctx.stroke();
      const tracePouch = () => {
        ctx.beginPath();
        ctx.moveTo(13, -10.2);
        ctx.lineTo(13 + bodyLen, -12);
        ctx.lineTo(13 + bodyLen, 12);
        ctx.lineTo(13, 10.2);
        ctx.closePath();
      };
      ctx.save();
      tracePouch();
      ctx.clip();
      ctx.fillStyle = spec.pouchBase;
      ctx.fillRect(12, -14, bodyLen + 4, 28);
      ctx.fillStyle = spec.tubePrimary;
      ctx.fillRect(12, -13, 8, 26);
      const splitX = 13 + bodyLen * 0.46;
      ctx.fillStyle = this.cachedLinearGradient(
        `treat:flavor:${spec.tubeLight}|${spec.tubePrimary}|${spec.tubeDark}`,
        0,
        -12,
        0,
        12,
        [
          [0, spec.tubeLight],
          [0.36, spec.tubePrimary],
          [1, spec.tubeDark]
        ]
      );
      ctx.fillRect(splitX, -14, bodyLen, 28);
      ctx.fillStyle = spec.stripeColor;
      ctx.fillRect(splitX - 2.2, -14, 2.6, 28);
      ctx.fillRect(19.5, -14, 1.8, 28);
      if (bodyLen > 42) {
        const pillCx = (21 + splitX - 2) * 0.5;
        ctx.fillStyle = spec.tubePrimary;
        this.roundRect(ctx, pillCx - 11, -5.2, 22, 10.4, 5);
        ctx.fill();
        ctx.fillStyle = "#fffaf2";
        ctx.font = '700 6.4px "PingFang SC", "Microsoft YaHei", sans-serif';
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(spec.shortName.slice(0, 2), pillCx, 0.3);
      }
      ctx.fillStyle = "rgba(255, 255, 255, 0.34)";
      ctx.fillRect(13, -7.8, bodyLen, 3);
      ctx.fillStyle = "rgba(0, 0, 0, 0.10)";
      ctx.fillRect(13, 6.2, bodyLen, 5.8);
      ctx.restore();
      tracePouch();
      ctx.strokeStyle = "#3d3938";
      ctx.lineWidth = 1.45;
      ctx.stroke();
      const rollW = 7.5 + (1 - rem) * 5.2;
      ctx.fillStyle = this.cachedLinearGradient("treat:crimp", 0, -13, 0, 13, [
        [0, "#e8ecf2"],
        [0.5, "#cbd2dc"],
        [1, "#9fa8b6"]
      ]);
      ctx.strokeStyle = "#4f5765";
      ctx.lineWidth = 1.35;
      this.roundRect(ctx, 12.5 + bodyLen, -13.2, rollW, 26.4, 3.2);
      ctx.fill();
      ctx.stroke();
      ctx.strokeStyle = "rgba(72, 80, 94, 0.35)";
      ctx.lineWidth = 0.9;
      for (let gy = -9; gy <= 9; gy += 3.6) {
        ctx.beginPath();
        ctx.moveTo(14 + bodyLen, gy);
        ctx.lineTo(11 + bodyLen + rollW, gy);
        ctx.stroke();
      }
      ctx.restore();
    }
    getLogicalSize() {
      return { w: this.logicalW, h: this.logicalH };
    }
    setTailKeyConfig(mode, keyIds) {
      const valid = mode === "custom" || mode === "edge" || mode === "off" ? mode : "smart";
      this.tailKeyMode = valid;
      this.tailKeyIdSet = new Set(
        (Array.isArray(keyIds) ? keyIds : []).map((id) => String(id).trim().toLowerCase()).filter(Boolean)
      );
      if (this.tailKeyMode === "off") {
        this.catTail.active = false;
        this.catTail.heldVks.clear();
        this.catTailHeldAt.clear();
      }
      this.wakeAction();
    }
    setTailPickerActive(active, selection) {
      this.tailPickerActive = Boolean(active);
      this.tailPickerSelection = this.tailPickerActive ? selection != null ? selection : null : null;
      if (!this.tailPickerActive) {
        this.tailPickerHoverId = null;
      }
      this.wakeAction();
    }
    setTailPickerHover(specId) {
      if (this.tailPickerHoverId !== specId) {
        this.tailPickerHoverId = specId;
        this.wakeAction();
      }
    }
    getTailTargetPoint(spec) {
      var _a;
      if (spec.id === "space") {
        const isCatFacing = this.keyboardOrientation === "cat";
        const spaceU = isCatFacing ? spec.uStart + spec.uWidth * 0.24 : spec.uStart + spec.uWidth * 0.76;
        const rY = (_a = spec.rowY) != null ? _a : spec.row;
        return this.clampToKeyboardSurface(this.projectKeyboardPoint(spaceU, rY + 0.5));
      }
      return this.clampToKeyboardSurface(this.getKeyWorldCenter(spec));
    }
    previewTailTap(specId) {
      const layout = getKeyboardLayout(this.keyboardLayout);
      const spec = layout.keys.find((k) => k.id === specId);
      if (!spec) return;
      const now = performance.now();
      this.wakeCat(now);
      const anim = this.keyAnims.get(spec.id);
      if (anim) {
        anim.pressAmount = 1;
        anim.lastHitAt = now;
      }
      const targetPt = this.getTailTargetPoint(spec);
      if (this.isAnimeSprite2DBreed()) {
        this.activeAnimeRenderer().triggerTailPreview(targetPt, this.buildDaFeiYuLayout());
        return;
      }
      if (!this.catTail.active && this.catTail.reach < 0.08) {
        const hipRight = this.spinePoint(0.84, 0);
        this.catTail.tipX = hipRight.x + 126;
        this.catTail.tipY = hipRight.y - 37;
      }
      this.catTail.active = true;
      this.catTail.targetX = targetPt.x;
      this.catTail.targetY = targetPt.y;
      this.catTail.tapAt = now;
      this.catTail.patAt = now;
      this.catTail.releaseAt = now + 220;
      this.catTail.impactSquash = 1;
      this.kbBounce = Math.min(1, this.kbBounce + 0.35);
      this.squashSpring.kick(0.9);
    }
    getViewportTransform() {
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      if (this.embedded) {
        const baseFit = Math.min(cw * 0.86 / this.logicalW, ch * 0.86 / this.logicalH);
        const effectiveMul = this.renderScale <= 1 ? this.renderScale : 1 + (this.renderScale - 1) * 0.3;
        const uniformScale = baseFit * effectiveMul;
        const drawW = this.logicalW * uniformScale;
        const drawH = this.logicalH * uniformScale;
        return {
          offsetX: (cw - drawW) * 0.5,
          offsetY: (ch - drawH) * 0.52,
          uniformScale
        };
      }
      const parent = this.canvas.parentElement;
      const stageCssW = Math.max(
        1,
        (parent == null ? void 0 : parent.clientWidth) || this.canvas.clientWidth || window.innerWidth
      );
      return computeDesktop2DViewportTransform({
        canvasWidth: cw,
        canvasHeight: ch,
        stageCssWidth: stageCssW,
        logicalWidth: this.logicalW,
        logicalHeight: this.logicalH,
        renderScale: this.renderScale
      });
    }
    getKeyboardClientBounds() {
      const rect = this.canvas.getBoundingClientRect();
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const scaleX = rect.width / this.canvas.width;
      const scaleY = rect.height / this.canvas.height;
      const sin = Math.abs(Math.sin(this.kbTiltRad));
      const cos = Math.abs(Math.cos(this.kbTiltRad));
      const halfWidth = this.kbWidth * KEYBOARD_HIT_HALF_WIDTH_RATIO;
      const halfHeight = this.kbHeight * KEYBOARD_HIT_HALF_HEIGHT_RATIO;
      const boundX = (halfWidth * cos + halfHeight * sin) * uniformScale;
      const boundY = (halfWidth * sin + halfHeight * cos) * uniformScale;
      const centerX = offsetX + this.kbCenterX * uniformScale;
      const centerY = offsetY + this.kbCenterY * uniformScale;
      return new DOMRect(
        rect.left + (centerX - boundX) * scaleX,
        rect.top + (centerY - boundY) * scaleY,
        2 * boundX * scaleX,
        2 * boundY * scaleY
      );
    }
    hitTestKeyAtClientPoint(clientX, clientY) {
      var _a, _b;
      if (!this.tailPickerActive && (this.privacyMode || this.gamepadActive || this.peekAmount > 0.35 || this.isDragging)) {
        return null;
      }
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return null;
      const scaleX = this.canvas.width / rect.width;
      const scaleY = this.canvas.height / rect.height;
      const canvasX = (clientX - rect.left) * scaleX;
      const canvasY = (clientY - rect.top) * scaleY;
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      if (uniformScale <= 1e-3) return null;
      const lx = (canvasX - offsetX) / uniformScale;
      const ly = (canvasY - offsetY) / uniformScale;
      const dx = lx - this.kbCenterX;
      const dy = ly - (this.kbCenterY + this.kbBounce * 1.1 + this.deskHopY);
      const cos = Math.cos(-this.kbTiltRad);
      const sin = Math.sin(-this.kbTiltRad);
      const kx = dx * cos - dy * sin;
      const ky = dx * sin + dy * cos;
      const padX = 7;
      const padY = 6;
      const innerW = this.kbWidth - padX * 2;
      const innerH = this.kbHeight - padY * 2;
      if (Math.abs(kx) > this.kbWidth * KEYBOARD_HIT_HALF_WIDTH_RATIO || Math.abs(ky) > this.kbHeight * KEYBOARD_HIT_HALF_HEIGHT_RATIO) {
        return null;
      }
      const layout = getKeyboardLayout(this.keyboardLayout);
      const isCatFacing = this.keyboardOrientation === "cat";
      const isCompactWide = this.keyboardLayout === "108" || this.keyboardLayout === "98";
      const rowH = innerH / layout.totalRows;
      const unitW = innerW / layout.totalUnits;
      const gap = isCompactWide ? 0.85 : 0.9;
      const hitPad = 0.75;
      for (const key of layout.keys) {
        const rY = (_a = key.rowY) != null ? _a : key.row;
        const rSpan = (_b = key.rowSpan) != null ? _b : 1;
        const screenRowTop = isCatFacing ? layout.totalRows - (rY + rSpan) : rY;
        const screenUStart = isCatFacing ? layout.totalUnits - (key.uStart + key.uWidth) : key.uStart;
        const rowCenterFrac = (screenRowTop + rSpan * 0.5) / layout.totalRows;
        const depthScale = 0.94 + rowCenterFrac * 0.09;
        const rawX = -innerW / 2 + screenUStart * unitW + gap * 0.5;
        const rawW = key.uWidth * unitW - gap;
        const x = rawX * depthScale;
        const w = rawW * depthScale;
        const y = -innerH / 2 + screenRowTop * rowH + gap * 0.5;
        const h = rSpan * rowH - gap - 0.8;
        if (kx >= x - hitPad && kx <= x + w + hitPad && ky >= y - hitPad && ky <= y + h + hitPad) {
          return key;
        }
      }
      return null;
    }
    clientToLogical(clientX, clientY) {
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return null;
      const scaleX = this.canvas.width / rect.width;
      const scaleY = this.canvas.height / rect.height;
      const canvasX = (clientX - rect.left) * scaleX;
      const canvasY = (clientY - rect.top) * scaleY;
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      if (uniformScale <= 1e-3) return null;
      const rawX = (canvasX - offsetX) / uniformScale;
      const rawY = (canvasY - offsetY) / uniformScale;
      if (this.peekAmount > 0.01) {
        const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
        const dx = rawX - (pivotX + tx);
        const dy = rawY - (pivotY + ty);
        const cos = Math.cos(-rot);
        const sin = Math.sin(-rot);
        return {
          x: pivotX + dx * cos - dy * sin,
          y: pivotY + dx * sin + dy * cos
        };
      }
      return { x: rawX, y: rawY };
    }
    setPeekEdge(edge) {
      const next = edge === "left" || edge === "right" ? edge : "none";
      const hadPreview = this.peekPreviewEdge !== "none";
      this.peekPreviewEdge = "none";
      if (next !== this.peekEdge) {
        this.peekEdge = next;
        if (next !== "none") {
          this.peekVisualEdge = next;
          this.isCross = false;
          this.annoy = 0;
          this.idleAct = null;
          this.asleep = false;
          this.peekSpring.kick(1.4);
        } else {
          this.squashSpring.kick(2.6);
          catAudio.playSoftLand();
        }
        this.wakeAction();
      } else if (hadPreview) {
        this.wakeAction();
      }
    }
    /** Live drag preview: cat preemptively tucks desk & peeks its head while still dragged at a screen edge (Option 2, no neon bar!). */
    setPeekPreview(edge) {
      const next = edge === "left" || edge === "right" ? edge : "none";
      if (next !== this.peekPreviewEdge) {
        this.peekPreviewEdge = next;
        if (next !== "none") {
          this.peekVisualEdge = next;
          this.earPerkSpring.kick(1.6);
        }
        this.wakeAction();
      }
    }
    getPeekEdge() {
      return this.peekEdge;
    }
    getDafeiyuPivotX() {
      return this.keyboardLayout === "108" ? 268 : this.keyboardLayout === "98" ? 232 : 192;
    }
    computePeekTransform2D() {
      const p = Math.max(0, Math.min(1, this.peekAmount));
      const isDafeiyu = this.isAnimeSprite2DBreed();
      const headY = this.catTopY + 0.24 * this.catHeight;
      const pivotX = isDafeiyu ? this.getDafeiyuPivotX() : this.catCenterX;
      const pivotY = isDafeiyu ? 176 : headY;
      if (p <= 1e-3) {
        return { tx: 0, ty: 0, rot: 0, pivotX, pivotY };
      }
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const s = Math.max(1e-3, uniformScale);
      const leftEdge = -offsetX / s;
      const rightEdge = (this.canvas.width - offsetX) / s;
      const topEdge = -offsetY / s;
      const bottomEdge = (this.canvas.height - offsetY) / s;
      const midY = (topEdge + bottomEdge) * 0.5;
      const extraPop = this.peekHover * 14;
      const edgeInset = isDafeiyu ? 64 : 44;
      const tiltRad = isDafeiyu ? 1.18 : 1.28;
      let goalTx = 0;
      let goalTy = 0;
      let goalRot = 0;
      if (this.peekVisualEdge === "left") {
        goalTx = leftEdge + edgeInset + extraPop - pivotX;
        goalTy = midY - pivotY;
        goalRot = tiltRad;
      } else {
        goalTx = rightEdge - edgeInset - extraPop - pivotX;
        goalTy = midY - pivotY;
        goalRot = -tiltRad;
      }
      return {
        tx: goalTx * p,
        ty: goalTy * p,
        rot: goalRot * p,
        pivotX,
        pivotY
      };
    }
    /** Transform a cat-local logical point into visible viewport CSS pixels (accounts for peek edge transform). */
    logicalToCssPoint(lx, ly) {
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return null;
      let vx = lx;
      let vy = ly;
      if (this.peekAmount > 0.01) {
        const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
        const dx = lx - pivotX;
        const dy = ly - pivotY;
        const cos = Math.cos(rot);
        const sin = Math.sin(rot);
        vx = pivotX + tx + dx * cos - dy * sin;
        vy = pivotY + ty + dx * sin + dy * cos;
      }
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const cx = offsetX + vx * uniformScale;
      const cy = offsetY + vy * uniformScale;
      return {
        x: cx / Math.max(1, this.canvas.width) * rect.width,
        y: cy / Math.max(1, this.canvas.height) * rect.height
      };
    }
    getCatHitZonesLogical() {
      if (this.isAnimeSprite2DBreed()) {
        const pivotX = this.getDafeiyuPivotX();
        return {
          nose: { x: pivotX, y: 204, rx: 18, ry: 15 },
          chin: { x: pivotX, y: 232, rx: 32, ry: 18 },
          head: { x: pivotX, y: 176, rx: 94, ry: 104 },
          body: { x: pivotX, y: 288, rx: 74, ry: 60 },
          tailPts: []
        };
      }
      const breath = Math.sin(this.breathPhase) * (1 + this.sleepAmount * 0.65);
      const headPt = this.spinePoint(0.24, breath);
      const wShift = this.faceTurnX * 0.72;
      const cos = Math.cos(this.headTilt);
      const sin = Math.sin(this.headTilt);
      const rotHead = (lx, ly) => ({
        x: headPt.x + lx * cos - ly * sin,
        y: headPt.y + lx * sin + ly * cos
      });
      const noseC = rotHead(wShift, 11);
      const chinC = rotHead(wShift * 0.75, 41);
      const headC = rotHead(0, -14);
      const torsoC = this.spinePoint(0.72, breath);
      return {
        nose: { x: noseC.x, y: noseC.y, rx: 34, ry: 28 },
        chin: { x: chinC.x, y: chinC.y, rx: 35, ry: 19 },
        head: { x: headC.x, y: headC.y, rx: 58, ry: 38 },
        body: { x: torsoC.x, y: torsoC.y, rx: 68, ry: 56 },
        tailPts: this.liveTailCurvePts
      };
    }
    hitTestCatZoneLogical(lx, ly) {
      var _a;
      if (this.isAnimeSprite2DBreed()) {
        if (this.peekAmount > 0.35) {
          const pivotX = this.getDafeiyuPivotX();
          const pivotY = 176;
          const dx = (lx - pivotX) / 94;
          const dy = (ly - pivotY) / 104;
          if (dx * dx + dy * dy <= 1) {
            return "head";
          }
        }
        return null;
      }
      const z = this.getCatHitZonesLogical();
      const inEllipse = (c) => {
        const dx = (lx - c.x) / c.rx;
        const dy = (ly - c.y) / c.ry;
        return dx * dx + dy * dy <= 1;
      };
      if (inEllipse(z.nose)) return "nose";
      if (!((_a = this.customSkin) == null ? void 0 : _a.tailHidden) && this.peekAmount < 0.55 && z.tailPts.length > 0) {
        const hitPts = (pts, rad) => {
          for (let i = 0; i < pts.length; i++) {
            const pt = pts[i];
            if (Math.hypot(lx - pt.x, ly - pt.y) <= rad) return true;
            if (i > 0) {
              const prev = pts[i - 1];
              const dx = pt.x - prev.x;
              const dy = pt.y - prev.y;
              const lenSq = dx * dx + dy * dy;
              const proj = lenSq > 1e-4 ? Math.max(0, Math.min(1, ((lx - prev.x) * dx + (ly - prev.y) * dy) / lenSq)) : 0;
              if (Math.hypot(lx - (prev.x + dx * proj), ly - (prev.y + dy * proj)) <= rad) return true;
            }
          }
          return false;
        };
        if (hitPts(z.tailPts, 36) || this.tailLastPokePts.length > 0 && performance.now() - this.tailLastPokeAt < 3e3 && hitPts(this.tailLastPokePts, 42)) {
          return "tail";
        }
      }
      if (inEllipse(z.chin)) return "chin";
      if (inEllipse(z.head)) return "head";
      if (inEllipse(z.body)) return "body";
      return null;
    }
    hitTestCatZoneAtClientPoint(clientX, clientY) {
      const pt = this.clientToLogical(clientX, clientY);
      if (!pt) return null;
      return this.hitTestCatZoneLogical(pt.x, pt.y);
    }
    setNameTag(config) {
      this.nameTag2d.setConfig(config);
      this.wakeAction();
    }
    getNameTagConfig() {
      return this.nameTag2d.getConfig();
    }
    hitTestNameTagAtClientPoint(clientX, clientY) {
      const pt = this.clientToLogical(clientX, clientY);
      if (!pt) return false;
      return this.nameTag2d.hitTestLogical(pt.x, pt.y);
    }
    isNightLampSuppressed2D() {
      return this.privacyMode || this.peekAmount > 0.14 || Boolean(this.fishing2dHook) || this.treatActive || this.gamepadActive || this.tabletActive || this.isAnimeSprite2DBreed();
    }
    hitTestNightLampAtClientPoint(clientX, clientY) {
      if (this.isNightLampSuppressed2D() || !this.nightLampDesired || !this.nightLampLitTarget || this.nightLampPresence < 0.35) {
        return false;
      }
      const pt = this.clientToLogical(clientX, clientY);
      if (!pt) return false;
      const baseX = Math.max(40, this.mouseBaseX - 2);
      const baseY = this.mouseBaseY + 52;
      return pt.x >= baseX - 30 && pt.x <= baseX + 32 && pt.y >= baseY - 108 && pt.y <= baseY + 8;
    }
    setNightLampHovered(hovered) {
      const next = Boolean(hovered) && this.nightLampDesired && this.nightLampLitTarget;
      if (next && !this.nightLampHovered) {
        this.lampChainSwingVel += 0.65;
        this.wakeAction();
      }
      this.nightLampHovered = next;
    }
    getNightLampTopClientPoint() {
      if (this.isNightLampSuppressed2D() || !this.nightLampDesired || !this.nightLampLitTarget || this.nightLampPresence < 0.35) {
        return null;
      }
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width < 4 || rect.height < 4) return null;
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const dpr = Math.max(1, this.canvas.width / rect.width);
      const baseX = Math.max(40, this.mouseBaseX - 2);
      const baseY = this.mouseBaseY + 52;
      const topX = baseX;
      const topY = baseY - 105;
      return {
        x: rect.left + (offsetX + topX * uniformScale) / dpr,
        y: rect.top + (offsetY + topY * uniformScale) / dpr
      };
    }
    getNightLampScreenBounds() {
      if (this.isNightLampSuppressed2D() || !this.nightLampDesired || !this.nightLampLitTarget || this.nightLampPresence < 0.35) {
        return null;
      }
      const rect = this.canvas.getBoundingClientRect();
      if (rect.width < 4 || rect.height < 4) return null;
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const dpr = Math.max(1, this.canvas.width / rect.width);
      const baseX = Math.max(40, this.mouseBaseX - 2);
      const baseY = this.mouseBaseY + 52;
      const toClientX = (lx) => rect.left + (offsetX + lx * uniformScale) / dpr;
      const toClientY = (ly) => rect.top + (offsetY + ly * uniformScale) / dpr;
      return {
        left: toClientX(baseX - 30),
        top: toClientY(baseY - 106),
        right: toClientX(baseX + 32),
        bottom: toClientY(baseY + 8)
      };
    }
    callCatByName() {
      if (this.privacyMode) return;
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.squashSpring.kick(2);
      this.earTwitchLeft = 1;
      this.earTwitchRight = 0.85;
      this.curiousUntil = now + 2800;
      this.nameTag2d.triggerGlint();
      this.nameTag2d.kick(1.15);
      const head = this.spinePoint(0.2, 0);
      for (const s of [-1, 1]) {
        this.fxParticles.push({
          kind: "heart",
          x: head.x + s * 42,
          y: head.y - 34,
          vx: s * 14,
          vy: -42,
          size: 13,
          createdAt: now,
          lifetime: 1050
        });
        this.fxParticles.push({
          kind: "sparkle",
          x: head.x - s * 54,
          y: head.y - 16,
          vx: -s * 8,
          vy: -24,
          size: 11,
          createdAt: now,
          lifetime: 780
        });
      }
      this.wakeAction();
    }
    onCatTapAtClientPoint(clientX, clientY) {
      if (this.treatActive) return null;
      const zone = this.hitTestCatZoneAtClientPoint(clientX, clientY);
      if (!zone || this.privacyMode) return zone;
      this.applyRemoteTap(zone);
      return zone;
    }
    applyRemoteTap(zone) {
      if (!zone || this.privacyMode || this.treatActive) return;
      if (zone === "tail") {
        this.triggerTailPokeDemo();
      } else if (zone === "nose" || zone === "head" || zone === "chin") {
        if (this.isAnimeSprite2DBreed()) {
          this.wakeCat(performance.now(), "gentle");
          this.petEnergy = Math.max(this.petEnergy, 0.72);
          this.squashSpring.kick(1.2);
          this.wakeAction();
        } else {
          this.triggerBoopDemo();
        }
      } else if (zone === "body") {
        this.wakeCat(performance.now(), "gentle");
        this.squashSpring.kick(1.8);
        if (Math.random() < 0.5) this.earTwitchLeft = 1;
        else this.earTwitchRight = 1;
        this.wakeAction();
      }
    }
    applyRemotePet(zone, _petX = 0) {
      if (this.privacyMode || this.treatActive) return;
      const now = performance.now();
      if (zone === "chin" && !this.isAnimeSprite2DBreed()) {
        this.chinScratchEnergy = Math.min(1.4, Math.max(this.chinScratchEnergy + 0.42, 0.92));
        this.nextHeartAt = Math.min(this.nextHeartAt, now + 140);
      } else {
        this.petEnergy = Math.min(1, Math.max(this.petEnergy + 0.34, 0.72));
        if (this.petEnergy > 0.55) {
          this.hadHeartyPet = true;
        }
      }
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.wakeAction(now);
    }
    setDragging(dragging, velX = 0) {
      const now = performance.now();
      const wasActive = this.isDragging || now < this.scruffDemoUntil;
      this.isDragging = Boolean(dragging);
      if (dragging) {
        this.scruffDemoUntil = -1e4;
        this.wakeCat(now, "gentle");
        this.wakeAt = -1e4;
        this.isCross = false;
        this.annoy = 0;
        this.idleAct = null;
        this.curiousUntil = -1e4;
        this.tailYowlStartAt = -1e4;
        this.tailYowlAmount = 0;
        this.tailYowlWidth = 1;
        this.scruffDragVelX = Math.max(-2.8, Math.min(2.8, velX));
        if (!wasActive) {
          this.resetScruffShakeDetector();
          this.scruffSpring.kick(2.6);
          this.scruffSwingSpring.kick((Math.random() < 0.5 ? -1 : 1) * 1.9);
        }
        this.wakeAction(now);
      } else {
        this.scruffDemoUntil = -1e4;
        this.scruffDragVelX = 0;
        this.resetScruffShakeDetector();
        if (wasActive && this.scruffAmount > 0.22) {
          this.onScruffLand(now);
        }
        this.wakeAction(now);
      }
    }
    updateDragVelocity(velX, velY = 0) {
      if (!this.isDragging) return;
      const clampedX = Math.max(-2.8, Math.min(2.8, velX));
      const clampedY = Math.max(-2.8, Math.min(2.8, velY));
      this.scruffDragVelX = this.scruffDragVelX * 0.4 + clampedX * 0.6;
      this.scruffSwingSpring.kick(-clampedX * 2.1);
      if (!this.isAnimeSprite2DBreed() && !this.privacyMode) {
        this.recordScruffShake(clampedX, clampedY, performance.now());
      }
      this.wakeAction();
    }
    resetScruffShakeDetector() {
      this.scruffShakeXDir = 0;
      this.scruffShakeXOpp = 0;
      this.scruffShakeXTimes = [];
      this.scruffShakeYDir = 0;
      this.scruffShakeYOpp = 0;
      this.scruffShakeYTimes = [];
      this.scruffShakeLastAt = -1e4;
    }
    recordScruffShake(velX, velY, now) {
      var _a;
      if (now - this.scruffShakeLastAt > 700) {
        this.scruffShakeXDir = 0;
        this.scruffShakeXOpp = 0;
        this.scruffShakeYDir = 0;
        this.scruffShakeYOpp = 0;
      }
      this.scruffShakeLastAt = now;
      const checkAxis = (vel, dir, opp, times) => {
        const mag = Math.abs(vel);
        if (mag < 0.08) return { dir, opp, times, triggered: false };
        const sign = vel > 0 ? 1 : -1;
        if (dir === 0) {
          const nextOpp2 = opp + mag;
          if (nextOpp2 >= 0.8) return { dir: sign, opp: 0, times, triggered: false };
          return { dir: 0, opp: nextOpp2, times, triggered: false };
        }
        if (sign === dir) {
          return { dir, opp: Math.max(0, opp - mag * 0.5), times, triggered: false };
        }
        const nextOpp = opp + mag;
        if (nextOpp >= 1.15) {
          const lastTs = times.length > 0 ? times[times.length - 1] : -1e4;
          const recent = times.filter((ts) => now - ts <= 2400);
          if (now - lastTs >= 90) {
            recent.push(now);
          }
          const triggered = recent.length >= 3;
          return {
            dir: sign,
            opp: 0,
            times: triggered ? recent.slice(-2) : recent,
            triggered
          };
        }
        return { dir, opp: nextOpp, times, triggered: false };
      };
      const rx = checkAxis(velX, this.scruffShakeXDir, this.scruffShakeXOpp, this.scruffShakeXTimes);
      this.scruffShakeXDir = rx.dir;
      this.scruffShakeXOpp = rx.opp;
      this.scruffShakeXTimes = rx.times;
      const ry = checkAxis(velY, this.scruffShakeYDir, this.scruffShakeYOpp, this.scruffShakeYTimes);
      this.scruffShakeYDir = ry.dir;
      this.scruffShakeYOpp = ry.opp;
      this.scruffShakeYTimes = ry.times;
      if (rx.triggered || ry.triggered) {
        this.triggerDizzyDemo(3800);
        (_a = this.onInteractionSync) == null ? void 0 : _a.call(this, { kind: "emotion", emotion: "dizzy", source: "desktop" });
      }
    }
    onScruffLand(now) {
      this.wakeAction(now);
      if (now < this.dizzyUntil) {
        this.dizzyUntil = Math.max(this.dizzyUntil, now + 2800);
      }
      this.squashSpring.kick(4.6);
      this.deskHopSpring.kick(-16);
      catAudio.playSoftLand();
      const basePt = this.spinePoint(1, 0);
      for (const s of [-1, 1]) {
        this.fxParticles.push({
          kind: "dust",
          x: basePt.x + s * 44,
          y: basePt.y - 2,
          vx: s * 42,
          vy: -16 - Math.random() * 10,
          size: 6.2,
          createdAt: now,
          lifetime: 440
        });
      }
    }
    getStateSummary() {
      var _a, _b, _c, _d, _e, _f, _g;
      const now = performance.now();
      const previewActive = this.peekPreviewEdge !== "none";
      const scruffActive = !previewActive && (this.isDragging || now < this.scruffDemoUntil || this.scruffAmount > 0.35);
      let mood = "\u5E73\u9759\u5F85\u673A \u{1F43E}";
      if (this.privacyMode) mood = "\u9690\u79C1\u9632\u5077\u7AA5 \u{1F648}";
      else if (previewActive) {
        mood = this.peekVisualEdge === "left" ? "\u677E\u624B\u8D34\u5DE6\u8FB9\u5077\u770B \u{1F440}" : "\u677E\u624B\u8D34\u53F3\u8FB9\u5077\u770B \u{1F440}";
      } else if (this.dizzyAmount > 0.15) mood = "\u88AB\u6643\u6655\u5566 \u{1F635}\u200D\u{1F4AB}";
      else if (scruffActive) mood = "\u88AB\u62CE\u8D77\u540E\u9888\u76AE \u{1FAF3}";
      else if (this.peekAmount > 0.45) {
        mood = this.peekVisualEdge === "left" ? "\u5DE6\u4FA7\u8D34\u8FB9\u5077\u770B \u{1F440}" : "\u53F3\u4FA7\u8D34\u8FB9\u5077\u770B \u{1F440}";
      } else if (this.boopAmount > 0.15) mood = "\u6233\u9F3B\u5934\u6597\u9E21\u773C \u{1F927}";
      else if (this.isCross) mood = "\u751F\u6C14\u98DE\u673A\u8033 \u{1F4A2}";
      else if (this.tailGlanceAmount > 0.25) mood = "\u88AB\u6233\u5C3E\u5DF4\u8B66\u60D5 \u26A1";
      else if (this.chinAmount > 0.25) mood = "\u6320\u4E0B\u5DF4\u8D85\u4EAB\u53D7 \u{1F49B}";
      else if (this.sleepAmount > 0.5) mood = "\u6253\u778C\u7761 Zzz";
      else if (((_a = this.idleAct) == null ? void 0 : _a.kind) === "doze") mood = "\u70B9\u5934\u9493\u9C7C\u72AF\u56F0 \u{1F635}\u200D\u{1F4AB}";
      else if (((_b = this.idleAct) == null ? void 0 : _b.kind) === "yawn") mood = "\u6253\u54C8\u6B20 \u{1F971}";
      else if (((_c = this.idleAct) == null ? void 0 : _c.kind) === "stretch") mood = "\u4F38\u5927\u61D2\u8170 \u{1F431}";
      else if (((_d = this.idleAct) == null ? void 0 : _d.kind) === "groom") mood = "\u8214\u722A\u6D17\u8138 \u{1F43E}";
      else if (((_e = this.idleAct) == null ? void 0 : _e.kind) === "knead") mood = "\u952E\u76D8\u8E29\u5976 \u{1F35E}";
      else if (now < this.curiousUntil) mood = "\u597D\u5947\u5927\u5706\u77B3 \u2728";
      else if (this.squintAmount > 0.35) mood = "\u6478\u5934\u547C\u565C\u4E2D \u{1F49B}";
      return { mood, activeIdle: (_g = (_f = this.idleAct) == null ? void 0 : _f.kind) != null ? _g : null, peekEdge: this.peekEdge };
    }
    shouldUseTailForKey(spec, targetPoint, activelyMousing, prevAnyKeyAt, now) {
      var _a;
      if (this.tailKeyMode === "off" || ((_a = this.customSkin) == null ? void 0 : _a.tailHidden)) return false;
      if (this.tailKeyMode === "custom") {
        return this.tailKeyIdSet.has(spec.id);
      }
      if (this.tailKeyMode === "edge") {
        if (EDGE_PROTECTED_WASD_IDS.has(spec.id)) return false;
        const edgeThresholdX = this.keyboardLayout === "108" ? this.kbCenterX + this.kbWidth * 0.22 : this.keyboardLayout === "98" ? this.kbCenterX + this.kbWidth * 0.26 : this.kbCenterX + this.kbWidth * 0.34;
        return targetPoint.x >= edgeThresholdX;
      }
      let leftHeld = 0;
      let rightHeld = 0;
      let rightBusy = false;
      if (this.isAnimeSprite2DBreed()) {
        const busy = this.activeAnimeRenderer().getHandBusyState(now);
        leftHeld = busy.leftHeld;
        rightHeld = busy.rightHeld;
        rightBusy = busy.rightBusy;
      } else {
        for (const h of this.heldKeys.values()) {
          if (h.side === "left") leftHeld += 1;
          else rightHeld += 1;
        }
        rightBusy = rightHeld > 0 || this.rightPaw.mode === "poke" && now - this.rightPaw.lastActiveAt < 135;
      }
      const thirdHandBusy = activelyMousing && rightBusy || leftHeld > 0 && rightHeld > 0 || leftHeld + rightHeld >= 2;
      if (thirdHandBusy) return true;
      if ((spec.id === "enter" || spec.id === "np_ent") && (this.typingEnergy > 0.24 || now - prevAnyKeyAt < 450 && (this.recentKeyTimes.length >= 2 || this.lastKeySynthetic))) {
        return true;
      }
      return false;
    }
    syncLayoutPositions() {
      const isBigFish = this.isAnimeSprite2DBreed();
      const isAnimeChibi = this.animeChibi.isActive();
      if (this.keyboardLayout === "108") {
        this.logicalW = 540;
        this.logicalH = 456;
        this.catCenterX = 278;
        this.catTopY = 66;
        this.catBaseY = 292;
        this.kbCenterX = 290;
        this.kbCenterY = 356;
        this.kbWidth = 398;
        this.kbHeight = 96;
        this.kbTiltRad = 2.4 * Math.PI / 180;
        this.mouseBaseX = isBigFish ? 54 : 46;
        this.mouseBaseY = isBigFish ? 332 : 342;
      } else if (this.keyboardLayout === "98") {
        this.logicalW = 480;
        this.logicalH = 450;
        this.catCenterX = 238;
        this.catTopY = 74;
        this.catBaseY = 300;
        this.kbCenterX = isBigFish ? 264 : 254;
        this.kbCenterY = 355;
        this.kbWidth = 342;
        this.kbHeight = 96;
        this.kbTiltRad = 2.8 * Math.PI / 180;
        this.mouseBaseX = isAnimeChibi ? 74 : isBigFish ? 62 : 50;
        this.mouseBaseY = isAnimeChibi ? 326 : isBigFish ? 328 : 338;
      } else {
        this.logicalW = 420;
        this.logicalH = 440;
        this.catCenterX = 196;
        this.catTopY = 82;
        this.catBaseY = 308;
        this.kbCenterX = isBigFish ? 234 : 214;
        this.kbCenterY = 353;
        this.kbWidth = 266;
        this.kbHeight = this.keyboardLayout === "macbook" ? 88 : 74;
        this.kbTiltRad = 3.4 * Math.PI / 180;
        this.mouseBaseX = isBigFish ? 72 : 54;
        this.mouseBaseY = isBigFish ? 322 : 334;
      }
      if (!this.mouseVisible && !this.tabletActive) {
        this.kbCenterX = this.logicalW * 0.5;
        this.catCenterX = isBigFish ? this.logicalW * 0.5 : this.logicalW * 0.5 - 6;
      } else if (this.pad.enabled && !this.tabletActive) {
        this.kbCenterX += 24;
        const x = this.padCenterX * this.deskWidthScale(this.padCenterY);
        const y = this.padCenterY;
        const c = Math.cos(this.kbTiltRad);
        const s = Math.sin(this.kbTiltRad);
        this.mouseBaseX = this.kbCenterX + c * x - s * y;
        this.mouseBaseY = this.kbCenterY + s * x + c * y;
      }
      this.peekTransform = this.computePeekTransform2D();
    }
    resolveAppearance(breedId, skin) {
      if (breedId === "dafeiyu") {
        return { breed: breedId, customSkin: null, species: "other" };
      }
      if (breedId === "naiwa") {
        return { breed: "black", customSkin: null, species: "cat" };
      }
      if ((breedId === "black" || breedId === "ragdoll") && (!skin || skin.builtin)) {
        return { breed: breedId, customSkin: null, species: "cat" };
      }
      if (skin) {
        const resolved = resolveCustomSkin(skin);
        return { breed: "black", customSkin: resolved, species: "cat" };
      }
      return { breed: "black", customSkin: null, species: "cat" };
    }
    setCatAppearance(breedId, skin) {
      var _a;
      if (breedId !== "dafeiyu" && this.catBreed === "dafeiyu") {
        this.dafeiyu.releaseSprites();
      }
      const resolved = this.resolveAppearance(breedId, skin);
      this.catBreed = resolved.breed;
      this.customSkin = resolved.customSkin;
      this.clearGradCache();
      if ((_a = this.customSkin) == null ? void 0 : _a.tailHidden) {
        this.catTail.active = false;
        this.catTail.heldVks.clear();
        this.tailLastPokePts = [];
        this.liveTailCurvePts = [];
      }
      if (resolved.species === "other") {
        catAudio.setPurrIntensity(0);
        if (this.treatActive) {
          this.stopTreatMode();
        }
      }
      this.syncLayoutPositions();
      this.wakeAction();
    }
    setPlazaSprite2D(spec) {
      var _a, _b, _c, _d, _e, _f, _g;
      const prevAnime = this.animeChibi.isActive();
      const prevKbTheme = (_b = (_a = this.activePeripheralTheme) == null ? void 0 : _a.keyboard) != null ? _b : "default";
      this.activePeripheralTheme = (_c = spec == null ? void 0 : spec.peripheralTheme) != null ? _c : null;
      const badgeUrl = ((_d = spec == null ? void 0 : spec.peripheralTheme) == null ? void 0 : _d.mouseBadgeDataUrl) || "";
      if (badgeUrl !== this.peripheralMouseBadgeUrl) {
        this.peripheralMouseBadgeUrl = badgeUrl;
        if (this.peripheralMouseBadgeImg) {
          this.peripheralMouseBadgeImg.src = "";
          this.peripheralMouseBadgeImg = null;
        }
        if (badgeUrl) {
          const img = new Image();
          img.decoding = "async";
          if (!badgeUrl.startsWith("data:")) {
            img.crossOrigin = "anonymous";
          }
          img.onload = () => this.wakeAction();
          img.src = badgeUrl;
          this.peripheralMouseBadgeImg = img;
        }
      }
      if ((_e = spec == null ? void 0 : spec.animeChibi) == null ? void 0 : _e.enabled) {
        this.plazaSprite2d.clear();
        this.animeChibi.setSpec(spec);
      } else {
        this.animeChibi.clear();
        this.plazaSprite2d.setSpec(spec);
      }
      if (spec) {
        catAudio.setPurrIntensity(0);
        if (this.treatActive) {
          this.stopTreatMode();
        }
      }
      if (prevAnime !== this.animeChibi.isActive()) {
        this.syncLayoutPositions();
      }
      if (prevKbTheme !== ((_g = (_f = this.activePeripheralTheme) == null ? void 0 : _f.keyboard) != null ? _g : "default")) {
        this.kbCacheKey = "";
      }
      this.wakeAction();
    }
    isPlazaSprite2DActive() {
      return this.plazaSprite2d.isActive() || this.animeChibi.isActive();
    }
    setHeadphones(active) {
      const next = Boolean(active);
      if (next !== this.headphonesOn) {
        this.headphonesOn = next;
        if (next) {
          this.headsetSpring.v += 2.2;
        }
        this.wakeAction();
      }
    }
    setTabletActive(active) {
      const next = Boolean(active);
      if (next !== this.tabletActive) {
        this.tabletActive = next;
        if (!next) {
          this.tabletStrokes.length = 0;
          this.tabletWasDrawing = false;
        }
        this.wakeAction();
      }
    }
    setMouseVisible(visible) {
      const next = Boolean(visible);
      if (this.mouseVisible === next) return;
      this.mouseVisible = next;
      if (!next) {
        this.mouseLeftDown = false;
        this.mouseRightDown = false;
        this.mouseMiddleDown = false;
        this.mouseLeftPress = 0;
        this.mouseRightPress = 0;
        this.mouseMiddlePress = 0;
        this.mouseScrollFlash = 0;
        this.lastMouseMoveAt = -1e4;
        this.lastMouseClickAt = -1e4;
        this.mouseBadges.length = 0;
        if (this.leftPaw.mode === "mouse") {
          this.leftPaw.mode = "idle";
        }
      }
      this.syncLayoutPositions();
      this.wakeAction();
    }
    setGamepadActive(active) {
      const next = Boolean(active);
      if (next !== this.gamepadActive) {
        this.gamepadActive = next;
        if (!next) {
          this.gpTarget = { lx: 0, ly: 0, rx: 0, ry: 0, lt: 0, rt: 0, buttons: 0 };
          this.gpInputLive = false;
          this.gpLastButtons = 0;
          this.gpLastLtActive = false;
          this.gpLastRtActive = false;
          this.gpBounce = 0;
          this.gpTapL = 0;
          this.gpTapR = 0;
          this.gpTailWasActive = false;
          if (this.catTail.heldVks.size === 0) {
            this.catTail.active = false;
          }
        } else {
          this.squashSpring.kick(1.2);
        }
        this.wakeAction();
      }
    }
    onGamepadState(state) {
      if (this.fishing2dHook) return;
      const lx = Math.max(-1, Math.min(1, Number(state.lx) || 0));
      const ly = Math.max(-1, Math.min(1, Number(state.ly) || 0));
      const rx = Math.max(-1, Math.min(1, Number(state.rx) || 0));
      const ry = Math.max(-1, Math.min(1, Number(state.ry) || 0));
      const lt = Math.max(0, Math.min(1, Number(state.lt) || 0));
      const rt = Math.max(0, Math.min(1, Number(state.rt) || 0));
      const buttons = (Number(state.buttons) || 0) & 65535;
      this.gpTarget = { active: state.active, lx, ly, rx, ry, lt, rt, buttons };
      const hasInput = buttons !== 0 || Math.abs(lx) >= 0.04 || Math.abs(ly) >= 0.04 || Math.abs(rx) >= 0.04 || Math.abs(ry) >= 0.04 || lt >= 0.04 || rt >= 0.04;
      this.gpInputLive = hasInput;
      const newlyPressed = buttons & ~this.gpLastButtons;
      const ltNow = lt > 0.18;
      const rtNow = rt > 0.18;
      const ltNew = ltNow && !this.gpLastLtActive;
      const rtNew = rtNow && !this.gpLastRtActive;
      this.gpLastButtons = buttons;
      this.gpLastLtActive = ltNow;
      this.gpLastRtActive = rtNow;
      if ((newlyPressed & (GAMEPAD_BTN.A | GAMEPAD_BTN.B | GAMEPAD_BTN.X | GAMEPAD_BTN.Y | GAMEPAD_BTN.RB)) !== 0 || rtNew) {
        this.gpTapL = 1;
        this.gpBounce = Math.min(1, this.gpBounce + 0.55);
        this.leftPaw.impactSquash = Math.max(this.leftPaw.impactSquash, 0.72);
      }
      if ((newlyPressed & (GAMEPAD_BTN.UP | GAMEPAD_BTN.DOWN | GAMEPAD_BTN.LEFT | GAMEPAD_BTN.RIGHT | GAMEPAD_BTN.LB)) !== 0 || ltNew) {
        this.gpTapR = 1;
        this.gpBounce = Math.min(1, this.gpBounce + 0.55);
        this.rightPaw.impactSquash = Math.max(this.rightPaw.impactSquash, 0.72);
      }
      if (hasInput) {
        const now = performance.now();
        this.gpLastInputAt = now;
        this.wakeCat(now, "gentle");
        if (newlyPressed !== 0 || ltNew || rtNew) {
          this.squashSpring.kick(0.75);
        }
        this.wakeAction(now);
      }
    }
    setKeyboardConfig(layout, orientation, white = false) {
      this.whiteKeyboard = white && layout === "macbook";
      const nextLayout = normalizeKeyboardLayout(layout);
      const nextOrientation = orientation === "viewer" ? "viewer" : "cat";
      const layoutChanged = this.keyboardLayout !== nextLayout;
      const orientationChanged = this.keyboardOrientation !== nextOrientation;
      this.keyboardLayout = nextLayout;
      this.keyboardOrientation = nextOrientation;
      if (orientationChanged) {
        this.mouseTargetOffsetX = -this.mouseTargetOffsetX;
        this.mouseTargetOffsetY = -this.mouseTargetOffsetY;
        this.tabletTargetPenX = -this.tabletTargetPenX;
        this.tabletTargetPenY = -this.tabletTargetPenY;
      }
      this.syncLayoutPositions();
      if (layoutChanged) {
        for (const anim of this.keyAnims.values()) {
          anim.pressed = false;
          anim.pressAmount = 0;
        }
        this.heldKeys.clear();
        this.catTail.heldVks.clear();
        this.catTailHeldAt.clear();
        this.leftPaw.pos = { x: this.catCenterX - 18, y: this.catBaseY };
        this.leftPaw.target = { x: this.catCenterX - 18, y: this.catBaseY };
        this.rightPaw.pos = { x: this.catCenterX + 18, y: this.catBaseY };
        this.rightPaw.target = { x: this.catCenterX + 18, y: this.catBaseY };
      }
      this.wakeAction();
    }
    buildDaFeiYuLayout() {
      var _a, _b, _c, _d;
      const mx = this.mouseBaseX + this.mouseOffsetX;
      const my = this.mouseBaseY + this.mouseOffsetY;
      const localBtnX = this.mouseLeftDown ? -6.5 : this.mouseRightDown ? 6.5 : 0;
      const localBtnY = -10.5;
      const ang = this.kbTiltRad + Math.PI;
      const c = Math.cos(ang);
      const s = Math.sin(ang);
      const padPoint = this.padWorldPoint();
      let cursorPt = null;
      if (this.hasPointerPosition) {
        const rawX = this.cursorRelX * this.logicalW;
        const rawY = this.cursorRelY * this.logicalH;
        if (this.peekAmount > 0.01) {
          const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
          const dx = rawX - (pivotX + tx);
          const dy = rawY - (pivotY + ty);
          const cos = Math.cos(-rot);
          const sin = Math.sin(-rot);
          cursorPt = {
            x: pivotX + dx * cos - dy * sin,
            y: pivotY + dx * sin + dy * cos
          };
        } else {
          cursorPt = { x: rawX, y: rawY };
        }
      }
      const gamepadLimbs = this.gamepadActive && !this.privacyMode && this.peekAmount < 0.22 ? this.computeGamepad2DLimbs() : null;
      const mouseAllowed = this.mouseVisible && !this.gamepadActive;
      return {
        logicalW: this.logicalW,
        kbCenterX: this.kbCenterX,
        kbCenterY: this.kbCenterY,
        kbWidth: this.kbWidth,
        kbHeight: this.kbHeight,
        kbTiltRad: this.kbTiltRad,
        mouseBtnX: this.pad.enabled && !this.tabletActive ? padPoint.x : mx + localBtnX * c - localBtnY * s,
        mouseBtnY: this.pad.enabled && !this.tabletActive ? padPoint.y : my + localBtnX * s + localBtnY * c,
        cursor: cursorPt,
        mouseNX: this.keyboardOrientation === "cat" ? 1 - this.lastMouseNX : this.lastMouseNX,
        mouseLeft: mouseAllowed ? this.mouseLeftDown : false,
        mouseRight: mouseAllowed ? this.mouseRightDown : false,
        mouseActiveAt: mouseAllowed ? this.lastMouseMoveAt : -1e4,
        mouseClickAt: mouseAllowed ? this.lastMouseClickAt : -1e4,
        petEnergy: this.petEnergy,
        privacyMode: this.privacyMode,
        privacyTypingAt: this.privacyTypingAt,
        is108: this.keyboardLayout === "108",
        keyboardLayout: this.keyboardLayout,
        keyboardOrientation: this.keyboardOrientation,
        peekAmount: Math.max(0, Math.min(1, this.peekAmount)),
        thinkingAmt: this.thinkAmt,
        thinkingPhase: this.thinkPhase,
        gamepadActive: this.gamepadActive,
        gamepadLeftHand: (_a = gamepadLimbs == null ? void 0 : gamepadLimbs.left) != null ? _a : null,
        gamepadRightHand: (_b = gamepadLimbs == null ? void 0 : gamepadLimbs.right) != null ? _b : null,
        gamepadTailTarget: (_c = gamepadLimbs == null ? void 0 : gamepadLimbs.tail) != null ? _c : null,
        gamepadTailKey: (_d = gamepadLimbs == null ? void 0 : gamepadLimbs.tailKey) != null ? _d : "",
        gamepadStickX: this.gpSmLx,
        gamepadStickY: this.gpSmLy,
        gamepadInputLive: this.gpInputLive,
        gamepadLastInputAt: this.gpLastInputAt
      };
    }
    setFpsCap(cap) {
      const next = cap === 30 ? 30 : cap === 60 ? 60 : cap === 999 ? 999 : 0;
      if (this.fpsCap === next) return;
      this.fpsCap = next;
      if (this.idleFrameTimer !== null && this.pacingTier === "action") {
        window.clearTimeout(this.idleFrameTimer);
        this.idleFrameTimer = null;
        if (this.running && !this.displaySleeping) {
          this.rafId = requestAnimationFrame(this.renderFrame);
        }
      }
    }
    setEyeGazeMode(mode) {
      this.eyeGazeMode = mode === "window" ? "window" : "screen";
    }
    setScreenGazeAnchor(anchor) {
      var _a, _b;
      const next = anchor ? {
        x: Math.max(0, Math.min(1, Number.isFinite(anchor.x) ? anchor.x : 0.5)),
        y: Math.max(0, Math.min(1, Number.isFinite(anchor.y) ? anchor.y : 0.5))
      } : null;
      if (((_a = this.screenGazeAnchor) == null ? void 0 : _a.x) === (next == null ? void 0 : next.x) && ((_b = this.screenGazeAnchor) == null ? void 0 : _b.y) === (next == null ? void 0 : next.y)) {
        return;
      }
      this.screenGazeAnchor = next;
      const now = performance.now();
      this.lastCursorEyeAt = now;
      if (!this.asleep || this.sleepAmount <= 0.92) {
        this.wakeAmbient(now);
      }
    }
    resize() {
      const maxDpr = this.isMacDesktop ? 1.5 : 2;
      const dpr = Math.min(maxDpr, Math.max(window.devicePixelRatio || 1, 1));
      const parent = this.canvas.parentElement;
      const cssW = Math.max(
        1,
        this.embedded ? this.canvas.clientWidth || 420 : (parent == null ? void 0 : parent.clientWidth) || this.canvas.clientWidth || window.innerWidth
      );
      this.lastStageCssW = cssW;
      const cssH = Math.max(
        1,
        this.embedded ? this.canvas.clientHeight || 440 : (parent == null ? void 0 : parent.clientHeight) || this.canvas.clientHeight || window.innerHeight
      );
      const nextW = Math.round(cssW * dpr);
      const nextH = Math.round(cssH * dpr);
      if (this.canvas.width !== nextW || this.canvas.height !== nextH) {
        this.canvas.width = nextW;
        this.canvas.height = nextH;
        this.clearGradCache();
      }
      this.wakeAction();
    }
    start() {
      this.running = true;
      this.hibernated = false;
      if (this.displaySleeping) return;
      if (this.rafId !== null || this.idleFrameTimer !== null) return;
      const now = performance.now();
      this.lastTime = now;
      this.lastActionAt = now;
      this.lastAmbientAt = now;
      this.deepSleepSinceMs = 0;
      this.lastRenderMs = 0;
      this.lastRenderPerfMs = 0;
      this.directRafPrevMs = 0;
      this.pacingTier = "action";
      this.rafId = requestAnimationFrame(this.renderFrame);
    }
    stop() {
      this.running = false;
      this.hibernated = false;
      if (this.rafId !== null) cancelAnimationFrame(this.rafId);
      if (this.idleFrameTimer !== null) window.clearTimeout(this.idleFrameTimer);
      this.rafId = null;
      this.idleFrameTimer = null;
      this.pacingTier = "action";
      this.deepSleepSinceMs = 0;
      this.directRafPrevMs = 0;
      this.lastRenderMs = 0;
      this.lastRenderPerfMs = 0;
    }
    setDisplaySleeping(sleeping) {
      const next = Boolean(sleeping);
      if (this.displaySleeping === next) return;
      this.displaySleeping = next;
      if (next) {
        if (this.rafId !== null) cancelAnimationFrame(this.rafId);
        if (this.idleFrameTimer !== null) window.clearTimeout(this.idleFrameTimer);
        this.rafId = null;
        this.idleFrameTimer = null;
        this.directRafPrevMs = 0;
        this.releaseOffscreenCaches();
      } else if (this.running && this.rafId === null && this.idleFrameTimer === null) {
        this.hibernated = false;
        this.lastTime = performance.now();
        this.lastRenderMs = 0;
        this.lastRenderPerfMs = 0;
        this.directRafPrevMs = 0;
        this.rafId = requestAnimationFrame(this.renderFrame);
      }
    }
    clearGradCache() {
      if (this.gradCache.size > 0) {
        this.gradCache.clear();
      }
    }
    releaseOffscreenCaches() {
      if (this.kbCacheCanvas) {
        this.kbCacheCanvas.width = 0;
        this.kbCacheCanvas.height = 0;
        this.kbCacheCanvas = null;
        this.kbCacheKey = "";
      }
      this.clearGradCache();
    }
    cachedLinearGradient(key, x0, y0, x1, y1, stops) {
      const cached = this.gradCache.get(key);
      if (cached) return cached;
      if (this.gradCache.size >= _KuroCatEngine.MAX_GRAD_CACHE_ENTRIES) {
        this.gradCache.clear();
      }
      const g = this.ctx.createLinearGradient(x0, y0, x1, y1);
      for (let i = 0; i < stops.length; i++) {
        g.addColorStop(stops[i][0], stops[i][1]);
      }
      this.gradCache.set(key, g);
      return g;
    }
    cachedRadialGradient(key, x0, y0, r0, x1, y1, r1, stops) {
      const cached = this.gradCache.get(key);
      if (cached) return cached;
      if (this.gradCache.size >= _KuroCatEngine.MAX_GRAD_CACHE_ENTRIES) {
        this.gradCache.clear();
      }
      const g = this.ctx.createRadialGradient(x0, y0, r0, x1, y1, r1);
      for (let i = 0; i < stops.length; i++) {
        g.addColorStop(stops[i][0], stops[i][1]);
      }
      this.gradCache.set(key, g);
      return g;
    }
    /** Fill the already-constructed current path with a cached unit linear gradient mapped from (x0,y0) to (x1,y1). */
    fillPathWithLinearGradient(ctx, x0, y0, x1, y1, key, stops) {
      const dx = x1 - x0;
      const dy = y1 - y0;
      const len = Math.hypot(dx, dy);
      if (len < 1e-3) {
        ctx.fillStyle = stops[stops.length - 1][1];
        ctx.fill();
        return;
      }
      const grad = this.cachedLinearGradient(key, 0, 0, 1, 0, stops);
      ctx.save();
      ctx.translate(x0, y0);
      ctx.rotate(Math.atan2(dy, dx));
      ctx.scale(len, len);
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.restore();
    }
    /** Stroke the already-constructed current path with a rigid-transformed, length-bucketed cached linear gradient (preserves exact lineWidth). */
    strokePathWithLinearGradient(ctx, x0, y0, x1, y1, keyPrefix, stops, bucketPx = 12) {
      const dx = x1 - x0;
      const dy = y1 - y0;
      const len = Math.hypot(dx, dy);
      if (len < 1e-3) {
        ctx.strokeStyle = stops[stops.length - 1][1];
        ctx.stroke();
        return;
      }
      const qLen = Math.max(bucketPx, Math.round(len / bucketPx) * bucketPx);
      const grad = this.cachedLinearGradient(`${keyPrefix}:${qLen}`, 0, 0, qLen, 0, stops);
      ctx.save();
      ctx.translate(x0, y0);
      ctx.rotate(Math.atan2(dy, dx));
      ctx.strokeStyle = grad;
      ctx.stroke();
      ctx.restore();
    }
    releaseCachedResources() {
      this.dafeiyu.releaseSprites();
      this.animeChibi.releaseSprites();
      this.releaseOffscreenCaches();
      this.canvas.width = 0;
      this.canvas.height = 0;
    }
    setGameActive(active) {
      const next = Boolean(active);
      if (this.gameActive === next) return;
      this.gameActive = next;
      if (!next && this.idleFrameTimer !== null && this.pacingTier === "action") {
        window.clearTimeout(this.idleFrameTimer);
        this.idleFrameTimer = null;
        this.rafId = requestAnimationFrame(this.renderFrame);
      }
    }
    setCompanionHabits(habits) {
      this.habitChinAnticipate = Boolean(habits.chinAnticipate);
      this.habitTailGuard = Boolean(habits.tailGuard);
      if (!this.habitChinAnticipate) this.chinHoverSince = -1e4;
      this.wakeAmbient();
    }
    setNightLampActive(active, animate = true) {
      const next = Boolean(active);
      if (next === this.nightLampDesired && this.lampPullMode === "none") return;
      this.nightLampDesired = next;
      const canAnimate = animate && !this.privacyMode && this.peekAmount < 0.14 && !this.treatActive && !this.fishing2dHook && this.scruffAmount < 0.12 && !this.gamepadActive && !this.tabletActive && !this.isAnimeSprite2DBreed();
      if (next) {
        if (canAnimate) {
          if (this.asleep) {
            this.asleep = false;
            this.lastInputAt = performance.now();
          }
          this.idleAct = null;
          this.lampPullMode = "on";
          this.lampPullElapsed = 0;
          this.lampPullClicked = false;
          this.lampPullDrop = 0;
          this.nightLampLitTarget = false;
        } else {
          this.lampPullMode = "none";
          this.lampPullElapsed = 0;
          this.lampPullClicked = true;
          this.lampPullDrop = 0;
          this.nightLampLitTarget = true;
        }
      } else if (canAnimate && this.nightLampPresence * this.nightLampLitAmount > 0.2) {
        if (this.asleep) {
          this.asleep = false;
          this.lastInputAt = performance.now();
        }
        this.idleAct = null;
        this.lampPullMode = "off";
        this.lampPullElapsed = 0;
        this.lampPullClicked = false;
        this.nightLampLitTarget = true;
      } else {
        this.lampPullMode = "none";
        this.lampPullElapsed = 0;
        this.lampPullClicked = false;
        this.lampPullDrop = 0;
        this.nightLampLitTarget = false;
      }
      this.wakeAction();
    }
    getNightLampHandle2D() {
      const baseX = Math.max(40, this.mouseBaseX - 2);
      const baseY = this.mouseBaseY + 52;
      const scale = 0.72;
      const anchorX = baseX + 18 * scale;
      const anchorY = baseY - 86 * scale;
      const chainLen = (34 + this.lampPullDrop * 20) * scale;
      const swing = this.lampChainSwing + this.lampPullDrop * 0.14;
      return {
        x: anchorX + Math.sin(swing) * chainLen,
        y: anchorY + Math.cos(swing) * chainLen + 4 * scale
      };
    }
    setCrownVisible(visible, variant = "gold") {
      const next = Boolean(visible);
      const nextVariant = variant === "diamond" ? "diamond" : "gold";
      if (next && this.santaHatVisible) {
        this.santaHatVisible = false;
      }
      if (next !== this.crownVisible || next && nextVariant !== this.crownVariant) {
        this.crownVisible = next;
        if (next) this.crownVariant = nextVariant;
        this.wakeAction();
      }
    }
    setSantaHatVisible(visible) {
      const next = Boolean(visible);
      if (next && this.crownVisible) {
        this.crownVisible = false;
      }
      if (next !== this.santaHatVisible) {
        this.santaHatVisible = next;
        this.wakeAction();
      }
    }
    setChristmasScarfVisible(visible) {
      const next = Boolean(visible);
      if (next !== this.christmasScarfVisible) {
        this.christmasScarfVisible = next;
        this.wakeAction();
      }
    }
    isFishing2DSceneActive() {
      return Boolean(this.fishing2dHook && !this.treatActive);
    }
    setFishing2DHook(hook) {
      this.fishing2dHook = hook;
      this.fishing2dPose = null;
      if (hook) {
        this.petEnergy = 0;
        this.squintAmount = 0;
        this.chinScratchEnergy = 0;
        this.chinAmount = 0;
        this.treatBlissAmt = 0;
        this.isCross = false;
        this.crossAmount = 0;
        this.curiousAmount = 0;
        this.idleAct = null;
        this.asleep = false;
        this.sleepAmount = 0;
        this.heldKeys.clear();
        this.recentKeyTimes.length = 0;
        this.lastAnyKeyAt = -1e4;
        this.lastRealKeyAt = -1e4;
        this.lastKeySynthetic = false;
        this.lastMouseMoveAt = -1e4;
        this.mouseLeftDown = false;
        this.mouseRightDown = false;
        this.mouseMiddleDown = false;
        this.bubbles = [];
        this.mouseBadges = [];
        this.typingEnergy = 0;
        this.typingHunch = 0;
        this.typingSway = 0;
        this.typingSwayVel = 0;
        this.strikeRock = 0;
        this.strikeRockVel = 0;
        this.bodyBob = 0;
        this.kbBounce = 0;
        this.spineLean = 0;
        this.leftPaw.mode = "idle";
        this.rightPaw.mode = "idle";
        this.resetPetStrokes();
        this.catTail.active = false;
        this.catTail.reach = 0;
        this.catTail.patAt = -1e4;
        this.catTail.tapAt = -1e4;
        this.catTail.heldVks.clear();
        this.catTailHeldAt.clear();
        this.lastActionAt = performance.now();
      }
      this.wakeAction();
    }
    getLogicalViewportTransform() {
      const t2 = this.getViewportTransform();
      const dpr = this.canvas.clientWidth > 0 ? this.canvas.width / this.canvas.clientWidth : 1;
      return __spreadProps(__spreadValues({}, t2), { dpr });
    }
    computePacingTier(now) {
      var _a, _b;
      const wakeElapsed = now - this.wakeAt;
      const peekTransitioning = this.peekPreviewEdge !== "none" ? Math.abs(this.peekAmount - 0.9) > 0.02 || Math.abs(this.peekSpring.v) > 0.02 : this.peekAmount > 0.01 && this.peekAmount < 0.99 || Math.abs(this.peekSpring.v) > 0.02;
      const pawAnimating = this.leftPaw.idleWeight > 0.01 && this.leftPaw.idleWeight < 0.99 || this.rightPaw.idleWeight > 0.01 && this.rightPaw.idleWeight < 0.99 || this.leftPaw.curlWeight > 0.01 && this.leftPaw.curlWeight < 0.99 || this.rightPaw.curlWeight > 0.01 && this.rightPaw.curlWeight < 0.99 || this.leftPaw.smears.length > 0 || this.rightPaw.smears.length > 0 || Math.hypot(this.leftPaw.pos.x - this.leftPaw.target.x, this.leftPaw.pos.y - this.leftPaw.target.y) > 1.5 || Math.hypot(this.rightPaw.pos.x - this.rightPaw.target.x, this.rightPaw.pos.y - this.rightPaw.target.y) > 1.5;
      const is2dCat = !this.isAnimeSprite2DBreed();
      const dafeiyuAnimating = this.isAnimeSprite2DBreed() && Boolean((_b = (_a = this.activeAnimeRenderer()).isAnimating) == null ? void 0 : _b.call(_a));
      const catBodySettling = is2dCat && !this.asleep && this.peekAmount < 0.05 && this.idleAct === null && (Math.abs(this.spineLeanSpring.v) > 0.04 || Math.abs(this.headTiltSpring.v) > 0.04);
      const mouseAge = (this.mouseVisible || this.tabletActive && is2dCat) && this.lastMouseMoveAt > 0 ? now - this.lastMouseMoveAt : -1;
      const mouseReturnWarmup = mouseAge >= 0 && (this.isAnimeSprite2DBreed() ? mouseAge >= 820 && mouseAge <= 980 : mouseAge >= 2120 && mouseAge <= 2280);
      const lampSuppressed2D = this.isNightLampSuppressed2D();
      const lampPresentWanted2D = !lampSuppressed2D && (this.nightLampDesired || this.lampPullMode === "off" && this.lampPullElapsed < 0.84);
      const lampPTarget2D = lampPresentWanted2D ? 1 : 0;
      const lampLTarget2D = lampPresentWanted2D && this.nightLampLitTarget ? 1 : 0;
      const hasActiveAction = now - this.lastActionAt < ACTION_RENDER_AFTER_MS || pawAnimating || dafeiyuAnimating || catBodySettling || mouseReturnWarmup || this.heldKeys.size > 0 || this.catTail.heldVks.size > 0 || this.catTail.reach > 0.02 || this.mouseLeftDown || this.mouseRightDown || this.mouseMiddleDown || this.tabletStrokes.length > 0 || this.gamepadActive && (this.gpInputLive || now - this.gpLastInputAt < 1200) || this.bubbles.length > 0 || this.mouseBadges.length > 0 || this.petEnergy > 0.12 || this.isCross || this.crossAmount > 0.03 || now < this.curiousUntil || this.curiousAmount > 0.02 || this.isDragging || now < this.scruffDemoUntil || this.scruffAmount > 0.02 || this.dizzyAmount > 0.02 || this.boopAmount > 0.02 || this.chinAmount > 0.02 || this.tailRecoil > 0.02 || this.tailGlanceAmount > 0.02 || this.tailYowlAmount > 0.02 || this.treatActive || Boolean(this.fishing2dHook) || this.treatPopScale > 0.01 || this.treatBlissAmt > 0.01 || peekTransitioning || this.sleepAmount > 0.02 && this.sleepAmount < 0.98 || this.privacyClose > 0.01 && this.privacyClose < 0.99 || this.privacyMode && now - this.privacyTypingAt < 450 || wakeElapsed >= 0 && wakeElapsed < 650 || Math.abs(this.deskHopY) > 0.15 || Math.abs(this.headsetSpring.v) > 0.02 || Math.abs(this.headsetSpring.x - (this.headphonesOn ? 1 : 0)) > 0.01 || this.thinkAmt > 0.02 || this.agentThinking || this.waveAmount > 0.02 || this.cheerAmount > 0.02 || this.lampPullMode !== "none" || Math.abs(this.nightLampPresence - lampPTarget2D) > 0.01 || Math.abs(this.nightLampLitAmount - lampLTarget2D) > 0.01 || Math.abs(this.lampChainSwing) > 8e-3 || now < this.companionPurrUntil || this.fxParticles.some((fx) => fx.kind !== "z");
      if (hasActiveAction) return "action";
      if (this.sleepAmount > 0.95) return "sleep";
      const hasAmbientMotion = now - this.lastAmbientAt < AMBIENT_RENDER_AFTER_MS || this.idleAct !== null || this.thinkAmt > 0.02 || this.yawnAmount > 0.02 || this.stretchAmount > 0.02 || this.groomAmount > 0.02 || this.kneadAmount > 0.02 || Math.abs(this.dozeNod) > 0.02 || this.peekHover > 0.01 && this.peekHover < 0.99 || Math.abs(this.peekHoverSpring.v) > 0.02 || this.isAnimeSprite2DBreed() && this.peekAmount > 0.01 && this.peekAmount < 0.99 || this.isBlinking || Math.abs(this.eyeXSpring.v) > 0.02 || Math.abs(this.eyeYSpring.v) > 0.02 || Math.abs(this.faceTurnSpring.v) > 0.05;
      if (hasAmbientMotion) return "ambient";
      return "idle";
    }
    getAmbientFrameMs() {
      return this.isMacDesktop && !this.cursorOverCat ? MAC_AMBIENT_FRAME_MS : AMBIENT_FRAME_MS;
    }
    getIdleFrameMs() {
      return this.isMacDesktop ? MAC_IDLE_FRAME_MS : IDLE_FRAME_MS;
    }
    getDeepSleepZeroFpsAfterMs() {
      return this.isMacDesktop ? MAC_DEEP_SLEEP_ZERO_FPS_AFTER_MS : DEEP_SLEEP_ZERO_FPS_AFTER_MS;
    }
    getTargetIntervalMs(tier, eco30, now = performance.now()) {
      switch (tier) {
        case "action":
          return eco30 ? 33.33 : 16.67;
        case "ambient":
          return this.getAmbientFrameMs();
        case "idle":
          return this.getIdleFrameMs();
        case "sleep": {
          const sleepDur = this.deepSleepSinceMs > 0 ? Math.max(0, now - this.deepSleepSinceMs) : 0;
          const hibernateAfter = this.isMacDesktop ? MAC_DEEP_SLEEP_HIBERNATE_AFTER_MS : DEEP_SLEEP_HIBERNATE_AFTER_MS;
          if (sleepDur >= hibernateAfter) return DEEP_SLEEP_HIBERNATE_FRAME_MS;
          if (sleepDur >= DEEP_SLEEP_ECO_AFTER_MS) return DEEP_SLEEP_ECO_FRAME_MS;
          return DEEP_SLEEP_FRAME_MS;
        }
      }
    }
    scheduleNextFrame(tier, sleepMs) {
      this.rafId = null;
      this.pacingTier = tier;
      if (!this.running || this.displaySleeping) return;
      if (this.idleFrameTimer !== null) {
        window.clearTimeout(this.idleFrameTimer);
      }
      this.idleFrameTimer = window.setTimeout(() => {
        this.idleFrameTimer = null;
        if (!this.running || this.displaySleeping) return;
        this.rafId = requestAnimationFrame(this.renderFrame);
      }, sleepMs);
    }
    wakeAction(now = performance.now()) {
      this.lastActionAt = Math.max(this.lastActionAt, now);
      this.lastAmbientAt = Math.max(this.lastAmbientAt, now);
      this.deepSleepSinceMs = 0;
      if (this.hibernated) {
        this.hibernated = false;
        if (this.running && !this.displaySleeping && this.rafId === null && this.idleFrameTimer === null) {
          this.lastTime = now;
          this.lastRenderMs = 0;
          this.lastRenderPerfMs = 0;
          this.directRafPrevMs = 0;
          this.pacingTier = "action";
          this.rafId = requestAnimationFrame(this.renderFrame);
        }
        return;
      }
      if (this.idleFrameTimer === null || this.pacingTier === "action") return;
      window.clearTimeout(this.idleFrameTimer);
      this.idleFrameTimer = null;
      this.pacingTier = "action";
      if (this.running && !this.displaySleeping) {
        this.rafId = requestAnimationFrame(this.renderFrame);
      }
    }
    wakeAmbient(now = performance.now()) {
      this.lastAmbientAt = Math.max(this.lastAmbientAt, now);
      this.deepSleepSinceMs = 0;
      if (this.hibernated) {
        this.hibernated = false;
        if (this.running && !this.displaySleeping && this.rafId === null && this.idleFrameTimer === null) {
          this.lastTime = now;
          this.lastRenderMs = 0;
          this.lastRenderPerfMs = 0;
          this.directRafPrevMs = 0;
          this.pacingTier = "ambient";
          this.rafId = requestAnimationFrame(this.renderFrame);
        }
        return;
      }
      if (this.idleFrameTimer === null || this.pacingTier === "action" || this.pacingTier === "ambient") {
        return;
      }
      if (now - this.lastRenderPerfMs < this.getAmbientFrameMs() - 6) return;
      window.clearTimeout(this.idleFrameTimer);
      this.idleFrameTimer = null;
      this.pacingTier = "ambient";
      if (this.running && !this.displaySleeping) {
        this.rafId = requestAnimationFrame(this.renderFrame);
      }
    }
    pokeAnnoy(amount, now) {
      if (this.isAnimeSprite2DBreed() || this.privacyMode) return;
      if (this.isCross || now < this.crossCooldownUntil) return;
      this.annoy = Math.max(0, Math.min(1, this.annoy + amount));
      this.lastPokeAt = now;
    }
    wakeCat(now = performance.now(), mode = "gentle", highActivity = true) {
      const wasAsleep = this.asleep;
      const recentlyWoken = wasAsleep || this.sleepAmount >= 0.45 || now - this.wakeAt < 1200;
      if (highActivity || recentlyWoken) {
        this.wakeAction(now);
      } else {
        this.wakeAmbient(now);
      }
      if (wasAsleep) {
        this.wakeAt = now;
      }
      this.asleep = false;
      this.lastInputAt = now;
      this.idleAct = null;
      this.scruffDemoUntil = -1e4;
      this.yawnDoneThisIdle = false;
      this.dozeDoneThisIdle = false;
      this.nextIdleActAt = now + 4200 + Math.random() * 4200;
      if (mode === "abrupt" && recentlyWoken && !this.isAnimeSprite2DBreed() && !this.privacyMode && this.petEnergy < 0.15 && !this.isCross) {
        this.isCross = true;
        this.crossSince = now;
        this.crossHuffDir = this.cursorRelX >= 0.5 ? -1 : 1;
        this.thumpPhase = 0;
        this.curiousUntil = -1e4;
        this.annoy = Math.max(this.annoy, 0.44);
        this.lastPokeAt = now - 1200;
        this.wakeAt = -1e4;
      }
    }
    recordPointerSpeed(nx, ny, now) {
      if (this.isAnimeSprite2DBreed() || this.privacyMode) return;
      const gapMs = now - this.lastPointerSampleAt;
      if (this.lastPointerSampleX !== null && this.lastPointerSampleY !== null && gapMs > 0 && gapMs <= 140) {
        const dist = Math.hypot(nx - this.lastPointerSampleX, ny - this.lastPointerSampleY);
        if (dist > 15e-4 && dist < 0.45) {
          this.pointerSamples.push({ t: now, dist });
        }
      }
      this.lastPointerSampleX = nx;
      this.lastPointerSampleY = ny;
      this.lastPointerSampleAt = now;
    }
    /** Dedicated pointer-speed feed (e.g., full-window CSS-pixel/1440 space on web preview) for laser-pointer Curious mode. */
    onPointerSpeedSample(sx, sy) {
      const now = performance.now();
      this.recordPointerSpeed(sx, sy, now);
    }
    /** Interactive demo trigger: immediately shows laser-pointer curious big round pupils & perked ears! */
    triggerCuriousDemo(durationMs = 3500) {
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.curiousUntil = now + durationMs;
      this.curiousSpring.kick(2.4);
      this.earPerkSpring.kick(2.2);
    }
    /** Interactive demo trigger: immediately shows airplane ears + 3-beat grumpy tail desk-thump! */
    triggerCrossDemo() {
      const now = performance.now();
      if (this.isAnimeSprite2DBreed()) {
        this.wakeCat(now, "gentle");
        this.petEnergy = 0;
        this.squashSpring.kick(-1.5);
        this.activeAnimeRenderer().onPrivacyTyping();
        this.wakeAction(now);
        return;
      }
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.curiousUntil = -1e4;
      this.idleAct = null;
      this.boopUntil = -1e4;
      this.boopAmount = 0;
      this.boopCrossEye = 0;
      this.dizzyUntil = -1e4;
      this.dizzyAmount = 0;
      this.petEnergy = 0;
      this.squintAmount = 0;
      this.chinScratchEnergy = 0;
      this.chinAmount = 0;
      this.resetPetStrokes();
      this.crossCooldownUntil = -1e4;
      this.annoy = 1;
      this.lastPokeAt = now;
      this.isCross = true;
      this.crossSince = now;
      this.crossHuffDir = this.cursorRelX >= 0.5 ? -1 : 1;
      this.thumpPhase = 0;
      this.crossSpring.kick(2.6);
      this.earPerkSpring.kick(-1.8);
      this.wakeAction(now);
    }
    /** Interactive demo trigger: immediately curls into sleepy loaf with floating Zzz! */
    triggerSleepDemo() {
      const now = performance.now();
      this.wakeAction(now);
      this.isCross = false;
      this.annoy = 0;
      this.curiousUntil = -1e4;
      this.idleAct = null;
      this.asleep = true;
      this.lastInputAt = now - 9e4;
      this.nextZAt = now + 400;
    }
    /** AI Companion trigger: cozy happy squint + soft blush celebration (without requiring cursor hover). */
    triggerHappyDemo(durationMs = 2600) {
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.curiousUntil = -1e4;
      this.petEnergy = Math.max(this.petEnergy, Math.min(3.5, 0.8 + durationMs / 1e3));
    }
    /** AI Companion trigger: gently wakes up the cat from sleep and clears transient expressions. */
    triggerWakeDemo() {
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.curiousUntil = -1e4;
      this.idleAct = null;
      this.boopUntil = -1e4;
      this.boopAmount = 0;
      this.boopCrossEye = 0;
      this.dizzyUntil = -1e4;
      this.dizzyAmount = 0;
      this.petEnergy = 0;
      this.squintAmount = 0;
      this.chinScratchEnergy = 0;
      this.chinAmount = 0;
      this.tailYowlStartAt = -1e4;
      this.tailYowlAmount = 0;
      this.tailYowlWidth = 1;
      this.wakeAction(now);
    }
    /** AI Companion trigger: playful single tail pat on Enter/Space. */
    triggerTailPatDemo() {
      if (this.privacyMode || this.isAnimeSprite2DBreed()) return;
      const vk = 13;
      this.onKeyDown(vk, false);
      window.setTimeout(() => this.onKeyUp(vk), 170);
    }
    startIdleVignette(kind, dur, side = Math.random() < 0.5 ? -1 : 1) {
      if (this.privacyMode || this.isAnimeSprite2DBreed()) return;
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.curiousUntil = -1e4;
      this.boopUntil = -1e4;
      this.chinScratchEnergy = 0;
      this.dozeJoltFired = false;
      this.groomSparkleSpawned = false;
      this.kneadPhase = 0;
      this.idleAct = { kind, t0: now, dur, side };
      this.nextIdleActAt = now + dur + 3600 + Math.random() * 4e3;
      this.wakeAction(now);
    }
    /** Interactive demo trigger: pre-sleep nodding off ("点头钓鱼") with sudden wake-up jolt! */
    triggerDozeDemo() {
      this.startIdleVignette("doze", 3500);
    }
    /** Interactive demo trigger: big cozy feline yawn ("打哈欠") with round pink mouth & tongue! */
    triggerYawnDemo() {
      this.startIdleVignette("yawn", 2500);
    }
    /** Interactive demo trigger: big satisfying keyboard stretch ("伸懒腰")! */
    triggerStretchDemo() {
      this.startIdleVignette("stretch", 2700);
    }
    /** Interactive demo trigger: lick paw + wipe face & press ear ("舔爪洗脸")! */
    triggerGroomDemo() {
      this.startIdleVignette("groom", 3400);
    }
    /** Interactive demo trigger: rhythmic alternating paw kneading ("键盘踩奶")! */
    triggerKneadDemo() {
      this.startIdleVignette("knead", 4e3);
    }
    /** Friendly raised-paw wave ("举爪挥挥手") for reunions & greetings! */
    triggerWaveDemo() {
      this.wavePhase = 0;
      this.celebrateFxSpawned = false;
      this.startIdleVignette("wave", 2350, 1);
    }
    /** Joyful two-paw raised cheer ("双爪举高高欢呼") for records & big anniversaries! */
    triggerCheerDemo() {
      this.cheerPhase = 0;
      this.celebrateFxSpawned = false;
      this.startIdleVignette("cheer", 2400, 1);
    }
    /** Affectionate feline slow-blink ("猫咪慢眨眼飞吻") with a gentle heart! */
    triggerSlowBlinkDemo() {
      if (this.privacyMode || this.isAnimeSprite2DBreed()) return;
      this.startIdleVignette("slowBlink", 1700, 1);
      const now = performance.now();
      const headPt = this.spinePoint(0.24, 0);
      this.fxParticles.push({
        kind: "heart",
        x: headPt.x + 30,
        y: headPt.y - 18,
        vx: 6,
        vy: -22,
        size: 11,
        createdAt: now,
        lifetime: 1050
      });
    }
    /** Soft companion purr arbitrated inside the 2D RAF loop so it is never silenced on the next frame. */
    triggerSoftPurr(durMs = 1800) {
      if (!this.purrAllowed || this.privacyMode || this.isAnimeSprite2DBreed()) return;
      const now = performance.now();
      this.companionPurrUntil = Math.max(this.companionPurrUntil, now + Math.max(400, durMs));
      this.wakeAction(now);
    }
    /** Interactive demo trigger: lifted by the scruff with dangling swinging paws + bouncy landing! */
    triggerScruffDemo(durationMs = 2600) {
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.idleAct = null;
      this.curiousUntil = -1e4;
      this.scruffDemoUntil = now + durationMs;
      this.scruffSpring.kick(2.8);
      this.scruffSwingSpring.kick(4.2);
      this.wakeAction(now);
    }
    /** Interactive dizzy trigger: spinning spiral eyes + orbiting golden stars + wobbly head! */
    triggerDizzyDemo(durationMs = 3800) {
      if (this.isAnimeSprite2DBreed() || this.privacyMode) return;
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.idleAct = null;
      this.curiousUntil = -1e4;
      this.boopUntil = -1e4;
      this.boopAmount = 0;
      this.boopCrossEye = 0;
      this.petEnergy = 0;
      this.squintAmount = 0;
      this.chinScratchEnergy = 0;
      this.chinAmount = 0;
      this.yawnAmount = 0;
      this.tailYowlStartAt = -1e4;
      this.tailYowlAmount = 0;
      this.tailYowlWidth = 1;
      this.stretchAmount = 0;
      this.groomAmount = 0;
      this.kneadAmount = 0;
      this.resetPetStrokes();
      this.dizzyUntil = Math.max(this.dizzyUntil, now + durationMs);
      this.headTiltSpring.kick((Math.random() < 0.5 ? -1 : 1) * 1.45);
      this.earTwitchLeft = 1;
      this.earTwitchRight = 1;
      if (now - this.lastDizzySfxAt > 2400) {
        this.lastDizzySfxAt = now;
        catAudio.playDizzy();
      }
      this.wakeAction(now);
    }
    /** Interactive demo trigger: nose boop -> adorable cross-eyed stare + tiny kitten sneeze! */
    triggerBoopDemo() {
      if (this.privacyMode) return;
      if (this.isAnimeSprite2DBreed()) {
        this.triggerHappyDemo(1200);
        this.squashSpring.kick(-1.3);
        return;
      }
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.idleAct = null;
      this.curiousUntil = -1e4;
      this.petEnergy = 0;
      this.squintAmount = 0;
      this.chinScratchEnergy = 0;
      this.chinAmount = 0;
      this.dizzyUntil = -1e4;
      this.dizzyAmount = 0;
      this.yawnAmount = 0;
      this.tailYowlStartAt = -1e4;
      this.tailYowlAmount = 0;
      this.tailYowlWidth = 1;
      this.stretchAmount = 0;
      this.groomAmount = 0;
      this.kneadAmount = 0;
      this.resetPetStrokes();
      this.boopStartAt = now;
      this.boopUntil = now + 1650;
      this.boopSneezeFired = false;
      this.squashSpring.kick(-1.5);
      this.headTiltSpring.kick((Math.random() < 0.5 ? -1 : 1) * 1.15);
      this.earTwitchLeft = 1;
      this.earTwitchRight = 1;
      catAudio.playBoopSneeze();
      this.wakeAction(now);
    }
    /** Interactive demo trigger: blissful chin scratch with lifted chin, hearts & warm deeper purr! */
    triggerChinScratchDemo(durationMs = 2800) {
      if (this.privacyMode) return;
      if (this.isAnimeSprite2DBreed()) {
        this.triggerHappyDemo(durationMs);
        return;
      }
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.isCross = false;
      this.annoy = 0;
      this.idleAct = null;
      this.curiousUntil = -1e4;
      this.chinScratchEnergy = Math.max(this.chinScratchEnergy, Math.min(3.5, 0.9 + durationMs / 1100));
      this.nextHeartAt = Math.min(this.nextHeartAt, now + 80);
      this.wakeAction(now);
    }
    /** Interactive demo trigger: poke tail -> instant recoil tuck + suspicious side-eye (3x within 6s = grumpy!) */
    triggerTailPokeDemo() {
      var _a;
      if (this.isAnimeSprite2DBreed() || this.privacyMode) return;
      const now = performance.now();
      this.wakeCat(now, "gentle");
      this.wakeAt = -1e4;
      this.idleAct = null;
      this.curiousUntil = -1e4;
      this.tailPokeTimes = this.tailPokeTimes.filter((t2) => now - t2 < 6e3);
      if (this.tailPokeTimes.length === 0 || this.tailRecoilSpring.x < 0.25) {
        this.tailLastPokePts = this.liveTailCurvePts.map((p) => ({ x: p.x, y: p.y }));
      }
      this.tailLastPokeAt = now;
      this.tailPokeTimes.push(now);
      this.tailRecoilSpring.kick(5.2);
      this.tailGlanceUntil = now + 1550;
      this.earTwitchRight = 1;
      this.squashSpring.kick(-0.9);
      const tip = (_a = this.liveTailCurvePts[this.liveTailCurvePts.length - 1]) != null ? _a : {
        x: this.catCenterX + 110,
        y: this.catBaseY - 40
      };
      this.fxParticles.push({
        kind: "sparkle",
        x: tip.x,
        y: tip.y - 8,
        vx: 14,
        vy: -26,
        size: 10,
        createdAt: now,
        lifetime: 420
      });
      if (this.tailPokeTimes.length >= 3) {
        this.tailPokeTimes = [];
        this.tailYowlStartAt = now;
        catAudio.playTailFlick(true, () => {
          const ts = performance.now();
          this.tailYowlStartAt = ts;
          this.wakeAction(ts);
        });
        this.triggerCrossDemo();
      } else {
        catAudio.playTailFlick(false);
      }
      this.wakeAction(now);
    }
    // ---- Flexible spine coordinate system (exact match to measured 0.3s -> 2.2s shear!) ----
    spinePoint(t2, breath) {
      const u = Math.max(0, Math.min(1, 1 - t2));
      const shearCurve = u * u * (3 - 2 * u);
      const leanAmp = this.keyboardLayout === "108" ? 76 : this.keyboardLayout === "98" ? 62 : 46;
      const scruffSwingX = this.scruffAmount * this.scruffSwing * 30 * Math.pow(Math.max(0, t2 - 0.14), 1.3);
      const peekCalm = 1 - Math.max(0, Math.min(1, this.peekAmount));
      const leanX = (this.spineLean * leanAmp + this.typingSway * 25 + this.strikeRock * 10) * shearCurve * peekCalm + scruffSwingX;
      const swayDipY = Math.abs(this.typingSway) * 4 * shearCurve;
      const sleepSinkY = this.sleepAmount * 16.5 * shearCurve;
      const squashDipY = this.squashSpring.x * 6.5 * shearCurve;
      const dozeDropY = this.dozeNod * 15.5 * shearCurve;
      const yawnLiftY = -(this.yawnAmount * 6.5 + this.tailYowlAmount * 3.8) * shearCurve;
      const chinLiftY = -this.chinAmount * 7.5 * shearCurve;
      const stretchCurveY = this.stretchAmount * (-9.5 * shearCurve + 8.5 * Math.sin(t2 * Math.PI));
      const scruffLiftY = Math.min(1, this.scruffAmount) * (-14 + (t2 - 0.18) * 16);
      const hunchY = (this.typingHunch * 13 + this.bodyBob * 3.2 + breath) * shearCurve + swayDipY + sleepSinkY + squashDipY + dozeDropY + yawnLiftY + chinLiftY + stretchCurveY + scruffLiftY;
      const leanDropY = Math.abs(this.spineLean) * 6 * shearCurve;
      return {
        x: this.catCenterX + leanX,
        y: this.catTopY + t2 * this.catHeight + hunchY + leanDropY
      };
    }
    getLiveShoulder(paw, breath) {
      const sp = this.spinePoint(paw.shoulderNormY, breath);
      return {
        x: sp.x + paw.shoulderHalfX,
        y: sp.y
      };
    }
    getLiveCurledPawPos(paw, breath) {
      const sp = this.spinePoint(0.84, breath);
      const bob = Math.sin(this.elapsed * 12 + (paw.side === "left" ? 0 : Math.PI)) * (1.5 + this.typingEnergy * 2);
      const xOff = paw.side === "left" ? -24 : 24;
      return {
        x: sp.x + xOff,
        y: sp.y + bob
      };
    }
    // ---- Input event handlers ----
    getSmallStageAtten() {
      if (!this.canvas || !Number.isFinite(this.renderScale)) return 1;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      const cssW = Math.max(1, this.lastStageCssW || 420);
      let drawCssW;
      if (cw <= 0 || ch <= 0) {
        drawCssW = Math.min(cssW, this.logicalW * this.renderScale);
      } else {
        const dpr = cw / cssW;
        if (this.embedded) {
          const baseFit = Math.min(cw * 0.86 / this.logicalW, ch * 0.86 / this.logicalH);
          const effectiveMul = this.renderScale <= 1 ? this.renderScale : 1 + (this.renderScale - 1) * 0.3;
          drawCssW = this.logicalW * baseFit * effectiveMul / Math.max(1e-3, dpr);
        } else {
          const fitScale = Math.min(cw / this.logicalW, ch / this.logicalH);
          const uniformScale = Math.min(fitScale, this.renderScale * dpr);
          drawCssW = this.logicalW * uniformScale / Math.max(1e-3, dpr);
        }
      }
      if (drawCssW >= 220) return 1;
      const u = Math.max(0, Math.min(1, (drawCssW - 150) / (220 - 150)));
      return 0.35 + 0.65 * u;
    }
    onKeyDown(vk, repeat = false, fromDirectClick = false, synthetic = false) {
      var _a;
      if (this.fishing2dHook) return;
      if (this.privacyMode) {
        if (!repeat && !synthetic) this.onPrivacyTyping();
        return;
      }
      const now = performance.now();
      const spec = resolveKeyByVk(vk, this.keyboardLayout);
      if (!spec) return;
      if (fromDirectClick && !repeat) {
        this.lastMouseMoveAt = -1e4;
        this.mouseLeftDown = false;
      }
      this.wakeCat(now, repeat || synthetic ? "gentle" : "abrupt");
      const anim = this.keyAnims.get(spec.id);
      if (anim) {
        anim.pressed = true;
        anim.pressAmount = 1;
        anim.lastHitAt = now;
      }
      if (repeat) {
        this.lastAnyKeyAt = now;
        const held = this.heldKeys.get(vk);
        if (held) held.at = now;
        if (this.catTail.heldVks.has(vk)) {
          this.catTailHeldAt.set(vk, now);
        }
        return;
      }
      const prevAnyKeyAt = this.lastAnyKeyAt;
      this.lastAnyKeyAt = now;
      this.lastKeySynthetic = synthetic;
      if (!synthetic) {
        this.lastRealKeyAt = now;
        this.recentKeyTimes.push(now);
        if (this.recentKeyTimes.length > 26) this.recentKeyTimes.shift();
        let burstCount = 0;
        for (let i = this.recentKeyTimes.length - 1; i >= 0; i--) {
          if (now - this.recentKeyTimes[i] <= 180) burstCount++;
          else break;
        }
        if (burstCount >= 4) {
          this.pokeAnnoy(0.32, now);
        }
      }
      const impulseScale = (synthetic ? 0.42 : 1) * this.getSmallStageAtten();
      this.bodyBob = Math.min(1.15, this.bodyBob + 0.65 * impulseScale);
      this.kbBounce = Math.min(1, this.kbBounce + 0.45 * impulseScale);
      this.squashSpring.kick(1.85 * impulseScale);
      const activelyMousing = this.mouseLeftDown || this.mouseRightDown || now - this.lastMouseMoveAt < 320;
      const rawKeyPt = this.getKeyWorldCenter(spec);
      this.nameTag2d.onTypingImpulse(rawKeyPt.x < this.kbCenterX ? -1 : 1);
      const useTail = this.shouldUseTailForKey(spec, rawKeyPt, activelyMousing, prevAnyKeyAt, now);
      if (this.isAnimeSprite2DBreed()) {
        const dafeiyuLayout = this.buildDaFeiYuLayout();
        const dafeiyuMouseBusy = dafeiyuLayout.mouseLeft || dafeiyuLayout.mouseRight || now - dafeiyuLayout.mouseActiveAt < 900;
        const dafeiyuUseTail = useTail || this.shouldUseTailForKey(spec, rawKeyPt, dafeiyuMouseBusy, prevAnyKeyAt, now);
        const pt = dafeiyuUseTail ? this.getTailTargetPoint(spec) : rawKeyPt;
        this.activeAnimeRenderer().onKeyDown(vk, pt, dafeiyuLayout, repeat, dafeiyuUseTail);
        if (this.showKeyBubbles) {
          const label = formatBubbleForVk(vk, spec, this.keyboardLayout);
          if (label) {
            this.spawnBubble(label, spec.id === "space", pt.x, now);
          }
        }
        return;
      }
      if (Math.random() < 0.16) {
        if (Math.random() < 0.5) this.earTwitchLeft = 1;
        else this.earTwitchRight = 1;
      }
      const layout = getKeyboardLayout(this.keyboardLayout);
      const isCatFacing = this.keyboardOrientation === "cat";
      const keyColCenter = spec.uStart + spec.uWidth * 0.5;
      const screenKeyCol = isCatFacing ? layout.totalUnits - keyColCenter : keyColCenter;
      const midCol = layout.totalUnits * 0.5;
      const keyBias = Math.max(-1, Math.min(1, (screenKeyCol - midCol) / (layout.totalUnits * 0.34)));
      this.lastKeyBias = keyBias;
      this.typingGroovePhase += 1.22 * (synthetic ? 0.55 : 1);
      let targetPoint = rawKeyPt;
      let chosen;
      if (useTail) {
        const clampedTailPt = this.getTailTargetPoint(spec);
        if (!this.catTail.active && this.catTail.reach < 0.08) {
          const hipRight = this.spinePoint(0.84, 0);
          this.catTail.tipX = hipRight.x + 126;
          this.catTail.tipY = hipRight.y - 37;
        }
        this.catTail.active = true;
        this.catTail.heldVks.add(vk);
        this.catTailHeldAt.set(vk, now);
        this.catTail.targetX = clampedTailPt.x;
        this.catTail.targetY = clampedTailPt.y;
        const sinceLastPat = now - this.catTail.patAt;
        this.catTail.patAt = now;
        if (sinceLastPat >= TAIL_PAT_WINDUP_GAP_MS) this.catTail.tapAt = now;
        this.catTail.impactSquash = 1;
        const tailSideSign = clampedTailPt.x >= this.catCenterX ? 1 : -1;
        this.strikeRockVel += tailSideSign * (0.95 + this.typingEnergy * 0.65) * impulseScale;
        this.squashSpring.kick(0.95 * impulseScale);
        this.headTiltSpring.kick(tailSideSign * 0.32 * impulseScale);
        if (!activelyMousing) {
          this.typingSwayVel += (keyBias * 1.15 + Math.cos(this.typingGroovePhase) * 0.75) * (0.85 + this.typingEnergy * 0.35) * impulseScale;
        }
        if (this.showKeyBubbles) {
          const label = formatBubbleForVk(vk, spec, this.keyboardLayout);
          if (label) {
            this.spawnBubble(label, spec.id === "space", clampedTailPt.x, now);
          }
        }
        return;
      }
      const splitCol = this.keyboardLayout === "108" ? isCatFacing ? 12.2 : 8.4 : this.keyboardLayout === "98" ? isCatFacing ? 10.6 : 8 : 7.5;
      if (spec.id === "space") {
        if (activelyMousing) {
          chosen = this.rightPaw;
        } else {
          this.lastSpacePaw = this.lastSpacePaw === "left" ? "right" : "left";
          chosen = this.lastSpacePaw === "left" ? this.leftPaw : this.rightPaw;
        }
        const spaceU = isCatFacing ? chosen.side === "left" ? spec.uStart + spec.uWidth * 0.68 : spec.uStart + spec.uWidth * 0.32 : chosen.side === "left" ? spec.uStart + spec.uWidth * 0.32 : spec.uStart + spec.uWidth * 0.68;
        const rY = (_a = spec.rowY) != null ? _a : spec.row;
        targetPoint = this.projectKeyboardPoint(spaceU, rY + 0.5);
      } else if (activelyMousing) {
        chosen = this.rightPaw;
      } else if (screenKeyCol < splitCol) {
        chosen = this.leftPaw;
      } else {
        chosen = this.rightPaw;
      }
      const sideSign = chosen.side === "left" ? -1 : 1;
      this.strikeRockVel += sideSign * (1.75 + this.typingEnergy * 1.25) * impulseScale;
      this.headTiltSpring.kick(sideSign * 0.42 * impulseScale);
      if (!activelyMousing) {
        this.typingSwayVel += (keyBias * 2.1 + Math.cos(this.typingGroovePhase) * 1.65) * (0.9 + this.typingEnergy * 0.45) * impulseScale;
      }
      const prevShoulder = this.getLiveShoulder(chosen, 0);
      if (chosen.mode === "poke" && Math.hypot(targetPoint.x - chosen.pos.x, targetPoint.y - chosen.pos.y) > 22) {
        chosen.smears.push({
          sx: prevShoulder.x,
          sy: prevShoulder.y,
          px: chosen.pos.x,
          py: chosen.pos.y,
          alpha: 0.28
        });
        if (chosen.smears.length > 3) chosen.smears.shift();
      }
      if (chosen.mode === "curled" || chosen.mode === "idle") {
        const startPt = this.getLiveCurledPawPos(chosen, 0);
        chosen.pos = { x: startPt.x, y: startPt.y };
        chosen.vel = { x: 0, y: 0 };
      }
      const clampedTarget = this.clampToKeyboardSurface(targetPoint);
      chosen.mode = "poke";
      chosen.target = clampedTarget;
      chosen.pokeTime = 0;
      chosen.impactSquash = 0.85;
      chosen.lastActiveAt = now;
      this.heldKeys.set(vk, {
        side: chosen.side,
        specId: spec.id,
        x: clampedTarget.x,
        y: clampedTarget.y,
        at: now
      });
      const other = chosen.side === "left" ? this.rightPaw : this.leftPaw;
      if (other.mode === "idle" && !activelyMousing) {
        other.mode = "curled";
        other.lastActiveAt = now;
      }
      if (this.showKeyBubbles) {
        const label = formatBubbleForVk(vk, spec, this.keyboardLayout);
        if (label) {
          this.spawnBubble(label, spec.id === "space", targetPoint.x, now);
        }
      }
    }
    onKeyUp(vk) {
      if (this.fishing2dHook) return;
      this.dafeiyu.onKeyUp(vk);
      this.animeChibi.onKeyUp(vk);
      this.heldKeys.delete(vk);
      if (this.catTail.heldVks.has(vk)) {
        this.catTail.heldVks.delete(vk);
        this.catTailHeldAt.delete(vk);
        if (this.catTail.heldVks.size === 0) {
          this.catTail.releaseAt = performance.now();
        }
      }
      if (this.privacyMode) return;
      const spec = resolveKeyByVk(vk, this.keyboardLayout);
      if (!spec) return;
      this.wakeAction();
      let stillHeldSameSpec = false;
      for (const h of this.heldKeys.values()) {
        if (h.specId === spec.id) {
          stillHeldSameSpec = true;
          break;
        }
      }
      if (!stillHeldSameSpec) {
        const anim = this.keyAnims.get(spec.id);
        if (anim) anim.pressed = false;
      }
    }
    onGlobalMouseMove(nx, ny) {
      if (this.fishing2dHook) return;
      const now = performance.now();
      const moveDelta = Math.hypot(nx - this.lastMouseNX, ny - this.lastMouseNY);
      if (!this.embedded) {
        this.hasGlobalScreenCursor = true;
      }
      const jitterThreshold = this.asleep || this.sleepAmount > 0.35 ? 6e-3 : 28e-4;
      if (moveDelta < jitterThreshold) {
        return;
      }
      this.lastMouseNX = nx;
      this.lastMouseNY = ny;
      this.lastCursorEyeAt = now;
      if (!this.mouseVisible && !this.tabletActive) {
        if (!(this.asleep && this.sleepAmount > 0.92)) {
          this.wakeAmbient(now);
        }
        return;
      }
      const typingNow = now - this.lastAnyKeyAt < 500 || this.heldKeys.size > 0;
      if (typingNow && moveDelta < 0.015) {
        return;
      }
      this.wakeCat(now, "abrupt", false);
      if (!this.embedded) {
        this.recordPointerSpeed(nx, ny, now);
      }
      if (this.pad.enabled && !this.tabletActive) {
        this.pad.onPointerMove(nx, ny, now);
      }
      const dir = this.keyboardOrientation === "cat" ? -1 : 1;
      this.mouseTargetOffsetX = (nx - 0.5) * (this.isAnimeSprite2DBreed() ? 14 : 20) * dir;
      this.mouseTargetOffsetY = (ny - 0.5) * (this.isAnimeSprite2DBreed() ? 11 : 18) * dir;
      this.tabletTargetPenX = (Math.max(0, Math.min(1, nx)) - 0.5) * 2 * dir;
      this.tabletTargetPenY = (Math.max(0, Math.min(1, ny)) - 0.5) * 2 * dir;
      this.lastMouseMoveAt = now;
      this.leftPaw.mode = "mouse";
      this.leftPaw.lastActiveAt = now;
    }
    getMouseButtonColors() {
      const primary = this.customSkin ? this.customSkin.accentColor : this.catBreed === "dafeiyu" ? "#5cc8ff" : this.catBreed === "ragdoll" ? "#7ac7ff" : "#d4f044";
      const scroll = this.customSkin ? this.customSkin.accentSideColor : this.catBreed === "dafeiyu" ? "#2563eb" : this.catBreed === "ragdoll" ? "#4690d8" : "#92ba12";
      const isWarmAccent = /^#(f[a-f0-9][89a-c]|ff[789a-c]|e[89a-f][789a])/i.test(primary);
      const rightColor = isWarmAccent ? "#58c7ff" : "#ff7b3b";
      return { left: primary, right: rightColor, middle: scroll };
    }
    spawnMouseBadge(button, now) {
      if (this.pad.enabled && !this.tabletActive) return;
      if (!this.showKeyBubbles) return;
      const colors = this.getMouseButtonColors();
      const label = button === "left" ? "LMB" : button === "right" ? "RMB" : "MMB";
      const color = button === "left" ? colors.left : button === "right" ? colors.right : colors.middle;
      const mx = this.mouseBaseX + this.mouseOffsetX;
      const my = this.mouseBaseY + this.mouseOffsetY;
      const sideShift = button === "left" ? 10 : button === "right" ? -10 : 0;
      if (this.mouseBadges.length >= 2) {
        this.mouseBadges.shift();
      }
      this.mouseBadges.push({
        id: this.nextBubbleId++,
        label,
        color,
        x: Math.max(24, mx + sideShift),
        y: my - 30,
        createdAt: now,
        lifetime: 560
      });
    }
    onMouseDown(button, point) {
      if (this.fishing2dHook) return;
      if (!this.mouseVisible && !this.tabletActive) return;
      if (this.pad.enabled && !this.tabletActive) this.pad.press(point);
      const now = performance.now();
      this.wakeCat(now, "abrupt");
      this.squashSpring.kick(1.2);
      if (button === "left") {
        this.mouseLeftDown = true;
        this.mouseDownAt.left = now;
        this.mouseLeftPress = 1;
        this.spawnMouseBadge("left", now);
      } else if (button === "right") {
        this.mouseRightDown = true;
        this.mouseDownAt.right = now;
        this.mouseRightPress = 1;
        this.spawnMouseBadge("right", now);
      } else if (button === "middle") {
        this.mouseMiddleDown = true;
        this.mouseDownAt.middle = now;
        this.mouseMiddlePress = 1;
        this.spawnMouseBadge("middle", now);
      }
      this.lastMouseMoveAt = now;
      this.lastMouseClickAt = now;
      this.dafeiyu.resetLeftHandForMouse();
      this.dafeiyu.onMouseAction(now);
      this.animeChibi.resetLeftHandForMouse();
      this.animeChibi.onMouseAction(now);
      this.leftPaw.mode = "mouse";
      this.leftPaw.impactSquash = 0.72;
      this.leftPaw.lastActiveAt = now;
    }
    onMouseUp(button) {
      if (this.fishing2dHook) return;
      if (!this.mouseVisible && !this.tabletActive) return;
      this.wakeAction();
      if (button === "left") {
        this.mouseLeftDown = false;
        this.mouseDownAt.left = 0;
      } else if (button === "right") {
        this.mouseRightDown = false;
        this.mouseDownAt.right = 0;
      } else if (button === "middle") {
        this.mouseMiddleDown = false;
        this.mouseDownAt.middle = 0;
      }
    }
    onMouseWheel(delta = 0) {
      if (this.fishing2dHook) return;
      if (!this.mouseVisible && !this.tabletActive) return;
      const now = performance.now();
      if (this.pad.enabled && !this.tabletActive && delta !== 0) {
        this.pad.onScroll(delta, now);
      }
      if (delta !== 0) {
        this.foundationKnobAngle = (this.foundationKnobAngle + Math.sign(delta) * 0.48) % (Math.PI * 2);
      }
      this.wakeCat(now, "abrupt");
      this.mouseScrollFlash = 1;
      this.lastMouseMoveAt = now;
      this.lastMouseClickAt = now;
      this.dafeiyu.resetLeftHandForMouse();
      this.dafeiyu.onMouseAction(now);
      this.animeChibi.resetLeftHandForMouse();
      this.animeChibi.onMouseAction(now);
      this.leftPaw.mode = "mouse";
      this.leftPaw.lastActiveAt = now;
    }
    resetPetStrokes() {
      this.lastPetCursorX = null;
      this.lastPetCursorY = null;
      this.petAnchorX = null;
      this.petAnchorY = null;
      this.petStrokeDirX = 0;
      this.petStrokeDirY = 0;
      this.petStrokeTravel = 0;
      this.petReverseTravel = 0;
      this.petStrokeCount = 0;
    }
    isCursorNearDafeiyuPeekHead(relX, relY) {
      if (!this.isAnimeSprite2DBreed() || this.peekAmount <= 0.35) return false;
      const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
      if (this.embedded) {
        const lx2 = relX * this.logicalW;
        const ly2 = relY * this.logicalH;
        if (this.hitTestCatZoneLogical(lx2, ly2) !== "head") return false;
        const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
        const s = Math.max(1e-3, uniformScale);
        const leftEdge = -offsetX / s;
        const rightEdge = (this.canvas.width - offsetX) / s;
        const topEdge = -offsetY / s;
        const bottomEdge = (this.canvas.height - offsetY) / s;
        const dx2 = lx2 - pivotX;
        const dy2 = ly2 - pivotY;
        const cos2 = Math.cos(rot);
        const sin2 = Math.sin(rot);
        const vx = pivotX + tx + dx2 * cos2 - dy2 * sin2;
        const vy = pivotY + ty + dx2 * sin2 + dy2 * cos2;
        return vx >= leftEdge && vx <= rightEdge && vy >= topEdge && vy <= bottomEdge;
      }
      if (relX < 0 || relX > 1 || relY < 0 || relY > 1) return false;
      const rawX = relX * this.logicalW;
      const rawY = relY * this.logicalH;
      const dx = rawX - (pivotX + tx);
      const dy = rawY - (pivotY + ty);
      const cos = Math.cos(-rot);
      const sin = Math.sin(-rot);
      const lx = pivotX + dx * cos - dy * sin;
      const ly = pivotY + dx * sin + dy * cos;
      return this.hitTestCatZoneLogical(lx, ly) === "head";
    }
    onWindowCursor(relX, relY, overCat, input = "pointer") {
      var _a, _b;
      if (this.fishing2dHook) return;
      const now = performance.now();
      const cursorDelta = Math.hypot(relX - this.cursorRelX, relY - this.cursorRelY);
      const hasPointerPosition = input === "pointer";
      const effectiveOverCat = overCat || hasPointerPosition && this.isCursorNearDafeiyuPeekHead(relX, relY);
      if (relX !== this.cursorRelX || relY !== this.cursorRelY || effectiveOverCat !== this.cursorOverCat || hasPointerPosition !== this.hasPointerPosition) {
        if (!(this.asleep && this.sleepAmount > 0.92 && !effectiveOverCat)) {
          this.wakeAmbient(now);
        }
        if (cursorDelta > 15e-4) {
          this.lastCursorEyeAt = now;
        }
      }
      this.hasPointerPosition = hasPointerPosition;
      this.cursorRelX = relX;
      this.cursorRelY = relY;
      this.cursorOverCat = effectiveOverCat;
      if (effectiveOverCat && !this.treatActive && !this.mouseLeftDown && !this.mouseRightDown && now >= this.boopUntil) {
        const now2 = performance.now();
        const px = relX * this.logicalW;
        const py = relY * this.logicalH;
        if (this.lastPetCursorX !== null && this.lastPetCursorY !== null) {
          const dx = px - this.lastPetCursorX;
          const dy = py - this.lastPetCursorY;
          const dist = Math.hypot(dx, dy);
          if (dist > 1.5 && dist < 80) {
            this.lastPetMoveAt = now2;
            const MIN_STROKE_PX = 14;
            const REQUIRED_STROKES = 2;
            if (this.petAnchorX === null || this.petAnchorY === null) {
              this.petAnchorX = this.lastPetCursorX;
              this.petAnchorY = this.lastPetCursorY;
            }
            if (this.petStrokeDirX === 0 && this.petStrokeDirY === 0) {
              const vx = px - this.petAnchorX;
              const vy = py - this.petAnchorY;
              const segLen = Math.hypot(vx, vy);
              if (segLen >= MIN_STROKE_PX) {
                this.petStrokeDirX = vx / segLen;
                this.petStrokeDirY = vy / segLen;
                this.petStrokeTravel = segLen;
                this.petReverseTravel = 0;
              }
            } else {
              const ux = dx / dist;
              const uy = dy / dist;
              const dot = ux * this.petStrokeDirX + uy * this.petStrokeDirY;
              if (dot >= 0.35) {
                this.petStrokeTravel += dist;
                this.petReverseTravel = Math.max(0, this.petReverseTravel - dist * 0.5);
              } else {
                this.petReverseTravel += dist;
                if (this.petStrokeTravel >= MIN_STROKE_PX && this.petReverseTravel >= MIN_STROKE_PX) {
                  this.petStrokeCount += 1;
                  this.petStrokeDirX = ux;
                  this.petStrokeDirY = uy;
                  this.petStrokeTravel = this.petReverseTravel;
                  this.petReverseTravel = 0;
                  this.petAnchorX = this.lastPetCursorX;
                  this.petAnchorY = this.lastPetCursorY;
                }
              }
            }
            if (this.petStrokeCount >= REQUIRED_STROKES) {
              const zone = this.hitTestCatZoneLogical(px, py);
              if (zone === "chin") {
                this.chinScratchEnergy = Math.min(1.4, this.chinScratchEnergy + dist * 0.018);
                this.nextHeartAt = Math.min(this.nextHeartAt, now2 + 180);
                (_a = this.onInteractionSync) == null ? void 0 : _a.call(this, { kind: "pet", zone: "chin" });
              } else {
                this.petEnergy = Math.min(1, this.petEnergy + dist * 0.015);
                if (this.petEnergy > 0.55) {
                  this.hadHeartyPet = true;
                }
                (_b = this.onInteractionSync) == null ? void 0 : _b.call(this, { kind: "pet", zone: "head" });
              }
              this.wakeCat(now2, "gentle");
              this.wakeAt = -1e4;
              this.isCross = false;
              this.annoy = 0;
            }
          }
        } else {
          this.petAnchorX = px;
          this.petAnchorY = py;
        }
        this.lastPetCursorX = px;
        this.lastPetCursorY = py;
      } else {
        this.resetPetStrokes();
      }
    }
    // ---- Keyboard projection ----
    projectKeyboardPoint(uCol, rowPos) {
      const layout = getKeyboardLayout(this.keyboardLayout);
      const isCatFacing = this.keyboardOrientation === "cat";
      const screenU = isCatFacing ? layout.totalUnits - uCol : uCol;
      const screenRow = isCatFacing ? layout.totalRows - rowPos : rowPos;
      const padX = 7;
      const padY = 6;
      const innerW = this.kbWidth - padX * 2;
      const innerH = this.kbHeight - padY * 2;
      const localX = -innerW / 2 + screenU / layout.totalUnits * innerW;
      const localY = -innerH / 2 + screenRow / layout.totalRows * innerH;
      const depthFactor = 0.94 + screenRow / layout.totalRows * 0.09;
      const px = localX * depthFactor;
      const py = localY;
      const cos = Math.cos(this.kbTiltRad);
      const sin = Math.sin(this.kbTiltRad);
      return {
        x: this.kbCenterX + px * cos - py * sin,
        y: this.kbCenterY + px * sin + py * cos
      };
    }
    getKeyWorldCenter(spec) {
      var _a, _b;
      const layout = getKeyboardLayout(this.keyboardLayout);
      const isCatFacing = this.keyboardOrientation === "cat";
      const uClamped = Math.max(0.65, Math.min(layout.totalUnits - 0.65, spec.uStart + spec.uWidth * 0.5));
      const rY = (_a = spec.rowY) != null ? _a : spec.row;
      const rSpan = (_b = spec.rowSpan) != null ? _b : 1;
      let rowPos = rY + rSpan * 0.5;
      if (isCatFacing && rY <= 0.1) {
        rowPos = rY + 0.68;
      } else if (!isCatFacing && rY + rSpan >= layout.totalRows - 0.1) {
        rowPos = rY + rSpan - (rSpan < 1 ? rSpan / 2 : 0.68);
      }
      return this.projectKeyboardPoint(uClamped, rowPos);
    }
    clampToKeyboardSurface(pt) {
      const dx = pt.x - this.kbCenterX;
      const dy = pt.y - this.kbCenterY;
      const cos = Math.cos(-this.kbTiltRad);
      const sin = Math.sin(-this.kbTiltRad);
      const lx = dx * cos - dy * sin;
      const ly = dx * sin + dy * cos;
      const maxX = this.kbWidth * 0.5 - 15;
      const minY = -this.kbHeight * 0.5 + 8;
      const maxY = this.kbHeight * 0.5 - 14;
      const cx = Math.max(-maxX, Math.min(maxX, lx));
      const cy = Math.max(minY, Math.min(maxY, ly));
      const rcos = Math.cos(this.kbTiltRad);
      const rsin = Math.sin(this.kbTiltRad);
      return {
        x: this.kbCenterX + cx * rcos - cy * rsin,
        y: this.kbCenterY + cx * rsin + cy * rcos
      };
    }
    spawnBubble(label, isSpace, keyX, now) {
      if (this.bubbles.length >= 6) {
        this.bubbles.shift();
      }
      const minX = this.keyboardLayout === "108" ? 145 : this.keyboardLayout === "98" ? 136 : 125;
      const maxX = this.logicalW - 105;
      const baseX = Math.max(minX, Math.min(maxX, keyX * 0.45 + this.kbCenterX * 0.55));
      const staggerY = 258 + (this.nextBubbleId % 3 - 1) * 10 + (Math.random() - 0.5) * 6;
      this.bubbles.push({
        id: this.nextBubbleId++,
        label,
        isSpace,
        x: baseX,
        targetX: baseX,
        y: 292,
        targetY: staggerY,
        rot: (Math.random() - 0.5) * 4.5 * Math.PI / 180,
        createdAt: now,
        lifetime: 940
      });
      this.layoutBubbles();
    }
    layoutBubbles() {
      const count = this.bubbles.length;
      if (count === 0) return;
      const widths = this.bubbles.map((b) => b.isSpace ? 40 : Math.max(25, b.label.length * 7.5 + 14));
      const gap = 3.5;
      const totalW = widths.reduce((a, b) => a + b, 0) + gap * (count - 1);
      const anchor = this.kbCenterX + 12;
      const leftBound = this.keyboardLayout === "108" ? 140 : this.keyboardLayout === "98" ? 133 : 126;
      const rightBound = this.logicalW - 82;
      let cursor = Math.max(leftBound, Math.min(rightBound - totalW, anchor - totalW * 0.5));
      for (let i = 0; i < count; i++) {
        const w = widths[i];
        this.bubbles[i].targetX = cursor + w * 0.5;
        cursor += w + gap;
      }
    }
    // ---- Simulation update ----
    update(dt, now) {
      var _a, _b, _c, _d, _e, _f, _g, _h;
      this.elapsed += dt;
      if (this.santaHatVisible) {
        this.santaHatPhase = (this.santaHatPhase + dt * 2.2) % (Math.PI * 2);
      }
      if (this.christmasScarfVisible) {
        this.christmasScarfPhase = (this.christmasScarfPhase + dt * (2 + Math.min(1, this.typingHunch) * 2.2)) % (Math.PI * 2);
      }
      const MOUSE_STUCK_FALLBACK_MS = 1e4;
      const lastMouseActivity = Math.max(this.lastMouseMoveAt, this.lastMouseClickAt);
      if (this.mouseLeftDown && now - Math.max(lastMouseActivity, this.mouseDownAt.left) > MOUSE_STUCK_FALLBACK_MS) {
        this.mouseLeftDown = false;
        this.mouseDownAt.left = 0;
      }
      if (this.mouseRightDown && now - Math.max(lastMouseActivity, this.mouseDownAt.right) > MOUSE_STUCK_FALLBACK_MS) {
        this.mouseRightDown = false;
        this.mouseDownAt.right = 0;
      }
      if (this.mouseMiddleDown && now - Math.max(lastMouseActivity, this.mouseDownAt.middle) > MOUSE_STUCK_FALLBACK_MS) {
        this.mouseMiddleDown = false;
        this.mouseDownAt.middle = 0;
      }
      const KEY_HOLD_STALE_MS = 15e3;
      for (const [vk, held] of this.heldKeys) {
        if (now - held.at > KEY_HOLD_STALE_MS) {
          this.heldKeys.delete(vk);
          const anim = this.keyAnims.get(held.specId);
          if (anim) anim.pressed = false;
        }
      }
      for (const [vk, heldAt] of this.catTailHeldAt) {
        if (now - heldAt > KEY_HOLD_STALE_MS) {
          this.catTailHeldAt.delete(vk);
          this.catTail.heldVks.delete(vk);
          if (this.catTail.heldVks.size === 0) {
            this.catTail.releaseAt = now;
          }
        }
      }
      if (this.petStrokeCount > 0 && now - this.lastPetMoveAt > 2200) {
        this.resetPetStrokes();
      }
      const mLerp = 1 - Math.exp(-28 * dt);
      const prevMouseX = this.mouseOffsetX;
      this.mouseOffsetX += (this.mouseTargetOffsetX - this.mouseOffsetX) * mLerp;
      this.mouseOffsetY += (this.mouseTargetOffsetY - this.mouseOffsetY) * mLerp;
      if (this.mouseStyle === "critter" && !this.pad.enabled) {
        const mvx = dt > 5e-4 ? (this.mouseOffsetX - prevMouseX) / dt : 0;
        const tailFreq = 2 + Math.min(3.4, Math.abs(mvx) * 0.025);
        this.critterTailPhase = (this.critterTailPhase + dt * tailFreq) % (Math.PI * 2);
        const tForce = -mvx * 0.065 - this.critterTailLag * 18 - this.critterTailVel * 5.6;
        this.critterTailVel += tForce * dt;
        this.critterTailLag = Math.max(-7, Math.min(7, this.critterTailLag + this.critterTailVel * dt));
      }
      if (!this.mouseLeftDown && this.mouseLeftPress > 0) {
        this.mouseLeftPress = Math.max(0, this.mouseLeftPress - dt * 5.8);
      }
      if (!this.mouseRightDown && this.mouseRightPress > 0) {
        this.mouseRightPress = Math.max(0, this.mouseRightPress - dt * 5.8);
      }
      if (!this.mouseMiddleDown && this.mouseMiddlePress > 0) {
        this.mouseMiddlePress = Math.max(0, this.mouseMiddlePress - dt * 5.8);
      }
      this.mouseScrollFlash = Math.max(0, this.mouseScrollFlash - dt * 4.5);
      this.mouseBadges = this.mouseBadges.filter((b) => now - b.createdAt < b.lifetime);
      if (this.isFoundationRgbKeyboard() || this.isMilkTeaRgbMouse()) {
        this.foundationRgbPhase = (this.foundationRgbPhase + dt * 0.85) % (Math.PI * 2);
      }
      while (this.recentKeyTimes.length > 0 && now - this.recentKeyTimes[0] > 950) {
        this.recentKeyTimes.shift();
      }
      const fishing2dLocked = Boolean(this.fishing2dHook && !this.privacyMode && !this.treatActive);
      if (fishing2dLocked) {
        this.recentKeyTimes.length = 0;
        this.heldKeys.clear();
        this.catTail.active = false;
        this.catTail.reach = 0;
        this.catTail.heldVks.clear();
        this.catTailHeldAt.clear();
        this.bubbles.length = 0;
        this.mouseBadges.length = 0;
        this.leftPaw.mode = "idle";
        this.rightPaw.mode = "idle";
      }
      const targetTypingEnergy = fishing2dLocked ? 0 : Math.min(1, this.recentKeyTimes.length / 7);
      this.typingEnergy += (targetTypingEnergy - this.typingEnergy) * (1 - Math.exp(-9 * dt));
      const isTypingRecently = !fishing2dLocked && (now - this.lastAnyKeyAt < 650 || this.heldKeys.size > 0 || this.catTail.heldVks.size > 0);
      const isCatMode = !this.isAnimeSprite2DBreed();
      const previewWanted = this.peekPreviewEdge !== "none";
      const scruffWanted = isCatMode && !this.privacyMode && !previewWanted && (this.isDragging || now < this.scruffDemoUntil);
      const peekWanted = previewWanted || this.peekEdge !== "none" && !scruffWanted;
      const peekGoal = previewWanted ? 0.9 : peekWanted ? 1 : 0;
      this.peekAmount = Math.max(0, Math.min(1.06, this.peekSpring.step(peekGoal, dt)));
      const peekClamped = Math.min(1, this.peekAmount);
      const peekHoverWanted = peekWanted && !this.privacyMode && this.cursorOverCat || previewWanted ? 1 : 0;
      this.peekHover = Math.max(0, Math.min(1, this.peekHoverSpring.step(peekHoverWanted, dt)));
      this.peekTransform = this.computePeekTransform2D();
      const wasScruffDemo = !this.isDragging && this.scruffDemoUntil > 0 && now >= this.scruffDemoUntil;
      if (wasScruffDemo) {
        this.scruffDemoUntil = -1e4;
        if (this.scruffAmount > 0.25) {
          this.onScruffLand(now);
        }
      }
      this.scruffAmount = Math.max(0, Math.min(1.12, this.scruffSpring.step(scruffWanted ? 1 : 0, dt)));
      const scruffClamped = Math.min(1, this.scruffAmount);
      const scruffTargetSwing = scruffWanted ? Math.max(-2, Math.min(2, -this.scruffDragVelX * 1.05 + Math.sin(this.elapsed * 3.9) * (now < this.scruffDemoUntil ? 1.05 : 0.44))) : 0;
      this.scruffSwing = Math.max(-2.2, Math.min(2.2, this.scruffSwingSpring.step(scruffTargetSwing, dt)));
      this.scruffDragVelX *= Math.exp(-5.5 * dt);
      const dizzyActive = isCatMode && !this.privacyMode && now < this.dizzyUntil;
      this.dizzyAmount += ((dizzyActive ? 1 : 0) - this.dizzyAmount) * (1 - Math.exp(-(dizzyActive ? 14 : 5.5) * dt));
      if (this.dizzyAmount < 4e-3 && !dizzyActive) this.dizzyAmount = 0;
      if (this.dizzyAmount > 4e-3) {
        this.dizzyPhase = (this.dizzyPhase + dt * (7.2 + this.dizzyAmount * 3.6 + Math.abs(this.scruffSwing) * 2.1)) % (Math.PI * 2);
        this.dizzyWobblePhase = (this.dizzyWobblePhase + dt * 4.4) % (Math.PI * 2);
        this.dizzyStarPhase = (this.dizzyStarPhase + dt * 3.4) % (Math.PI * 2);
      }
      const boopActive = isCatMode && !this.privacyMode && !scruffWanted && now < this.boopUntil;
      const boopElapsed = boopActive ? (now - this.boopStartAt) / 1e3 : -1;
      const targetBoop = boopActive ? 1 : 0;
      this.boopAmount += (targetBoop - this.boopAmount) * (1 - Math.exp(-(boopActive ? 18 : 8) * dt));
      if (this.boopAmount < 4e-3 && !boopActive) this.boopAmount = 0;
      this.boopCrossEye = boopActive && boopElapsed >= 0 && boopElapsed < 1.62 ? Math.sin(Math.min(1, boopElapsed / 0.08) * (Math.PI * 0.5)) * (1 - Math.max(0, (boopElapsed - 1.18) / 0.44)) : 0;
      if (boopActive && boopElapsed >= 0.42 && !this.boopSneezeFired) {
        this.boopSneezeFired = true;
        this.squashSpring.kick(2.6);
        const headPt = this.spinePoint(0.24, 0);
        for (const s of [-1, 0, 1]) {
          this.fxParticles.push({
            kind: "sneeze",
            x: headPt.x + this.faceTurnX * 0.7 + s * 7,
            y: headPt.y + 14,
            vx: s * 46 + (Math.random() - 0.5) * 14,
            vy: 12 + Math.random() * 14,
            size: 7.5 - Math.abs(s) * 1.4,
            createdAt: now,
            lifetime: 380
          });
        }
      }
      this.boopShake = boopActive && boopElapsed >= 0.42 && boopElapsed < 0.84 ? Math.sin((boopElapsed - 0.42) * 44) * 0.2 * (1 - (boopElapsed - 0.42) / 0.42) : 0;
      this.chinScratchEnergy = Math.max(
        0,
        this.chinScratchEnergy - dt * (this.cursorOverCat ? 0.2 : 0.95)
      );
      const chinActive = isCatMode && !this.privacyMode && !this.isCross && !scruffWanted && this.chinScratchEnergy > 0.22;
      const hoveringChinZone = this.habitChinAnticipate && isCatMode && !this.privacyMode && !this.isCross && !scruffWanted && !this.treatActive && this.cursorOverCat && this.cursorRelY >= 0.44 && this.cursorRelY <= 0.62 && this.cursorRelX >= 0.36 && this.cursorRelX <= 0.64;
      if (hoveringChinZone) {
        if (this.chinHoverSince < 0) this.chinHoverSince = now;
      } else {
        this.chinHoverSince = -1e4;
      }
      const chinAnticipateNow = hoveringChinZone && now - this.chinHoverSince >= 320;
      const chinTarget = chinActive ? 1 : chinAnticipateNow ? 0.56 : 0;
      this.chinAmount += (chinTarget - this.chinAmount) * (1 - Math.exp(-(chinActive ? 10 : 6.5) * dt));
      if (this.chinAmount < 4e-3 && chinTarget === 0) this.chinAmount = 0;
      if (chinActive && this.chinAmount > 0.42 && now >= this.nextHeartAt) {
        this.nextHeartAt = now + 440 + Math.random() * 240;
        const headPt = this.spinePoint(0.24, 0);
        const side = Math.random() < 0.5 ? -1 : 1;
        this.fxParticles.push({
          kind: "heart",
          x: headPt.x + side * (36 + Math.random() * 14),
          y: headPt.y + 4 + Math.random() * 10,
          vx: side * 8,
          vy: -32 - Math.random() * 12,
          size: 12 + Math.random() * 3,
          createdAt: now,
          lifetime: 1450
        });
      }
      const hoveringTailZone = this.habitTailGuard && isCatMode && !this.privacyMode && !this.isCross && !scruffWanted && !this.treatActive && this.peekAmount < 0.35 && this.cursorRelX >= 0.66 && this.cursorRelX <= 0.99 && this.cursorRelY >= 0.36 && this.cursorRelY <= 0.88 && now - this.lastCursorEyeAt < 2200;
      this.tailGuardAmount += ((hoveringTailZone ? 1 : 0) - this.tailGuardAmount) * (1 - Math.exp(-8.5 * dt));
      if (this.tailGuardAmount < 4e-3 && !hoveringTailZone) this.tailGuardAmount = 0;
      const rawTailRecoil = Math.max(0, Math.min(1.2, this.tailRecoilSpring.step(0, dt)));
      this.tailRecoil = Math.max(rawTailRecoil, this.tailGuardAmount * 0.58);
      const tailGlanceNow = isCatMode && !this.privacyMode && !this.isCross && !scruffWanted && (now < this.tailGlanceUntil || this.tailGuardAmount > 0.35);
      this.tailGlanceAmount += ((tailGlanceNow ? 1 : 0) - this.tailGlanceAmount) * (1 - Math.exp(-12 * dt));
      if (this.tailGlanceAmount < 4e-3 && !tailGlanceNow) this.tailGlanceAmount = 0;
      const tailYowlSample = isCatMode && !this.privacyMode && !scruffWanted && !boopActive && !dizzyActive ? sampleTailYowlMouth((now - this.tailYowlStartAt) / 1e3) : { open: 0, width: 1 };
      this.tailYowlAmount += (tailYowlSample.open - this.tailYowlAmount) * (1 - Math.exp(-38 * dt));
      if (this.tailYowlAmount < 4e-3 && tailYowlSample.open <= 0) this.tailYowlAmount = 0;
      this.tailYowlWidth += (tailYowlSample.width - this.tailYowlWidth) * (1 - Math.exp(-28 * dt));
      this.updateTreatState2D(dt, now);
      const sleepAfterMs = this.embedded ? 2e4 : 28e3;
      const idleMs = now - this.lastInputAt;
      const blockingSleep = this.agentThinking || scruffWanted || dizzyActive || peekWanted || boopActive || chinActive || this.treatActive || this.petEnergy >= 0.15 || this.pad.enabled && this.pad.points.length > 0 || this.idleAct !== null && ["doze", "yawn", "stretch", "groom", "knead"].includes(this.idleAct.kind);
      if (isCatMode && !this.privacyMode && !this.asleep && !blockingSleep && idleMs > sleepAfterMs) {
        this.asleep = true;
        this.isCross = false;
        this.idleAct = null;
        this.nextZAt = now + 900;
      }
      const wantSleep = isCatMode && this.asleep && !this.agentThinking && !this.privacyMode && !scruffWanted ? 1 : 0;
      this.sleepAmount += (wantSleep - this.sleepAmount) * (1 - Math.exp(-(wantSleep ? 1.5 : 6.5) * dt));
      if (this.sleepAmount < 2e-3 && !wantSleep) this.sleepAmount = 0;
      const breathFreq = 2.1 - this.sleepAmount * 0.95;
      this.breathPhase = (this.breathPhase + dt * breathFreq) % (Math.PI * 2);
      const tailDriftFreq = 0.9 + this.typingEnergy * 1.4 + (this.treatActive ? 2.1 : 0);
      this.tailDriftPhase = (this.tailDriftPhase + dt * tailDriftFreq) % (Math.PI * 2);
      const lampSuppressed2D = this.isNightLampSuppressed2D();
      this.lampLookWeight = 0;
      this.lampPawWeight = 0;
      let lampPullDown2D = 0;
      const smoothstep2D = (a, b, x) => {
        const u = Math.max(0, Math.min(1, (x - a) / (b - a)));
        return u * u * (3 - 2 * u);
      };
      if (lampSuppressed2D) {
        if (this.lampPullMode !== "none") {
          this.lampPullMode = "none";
          this.lampPullElapsed = 0;
          this.lampPullDrop = 0;
          this.nightLampLitTarget = this.nightLampDesired;
        }
      } else if (this.lampPullMode === "on") {
        this.lampPullElapsed += dt;
        const e = this.lampPullElapsed;
        this.lampLookWeight = smoothstep2D(0, 0.18, e) * (1 - smoothstep2D(1.12, 1.38, e));
        this.lampPawWeight = smoothstep2D(0.16, 0.44, e) * (1 - smoothstep2D(0.84, 1.08, e));
        if (e >= 0.5 && e < 0.78) {
          lampPullDown2D = smoothstep2D(0.5, 0.75, e);
        } else if (e >= 0.78 && e < 0.94) {
          lampPullDown2D = 1 - smoothstep2D(0.78, 0.94, e);
        }
        if (!this.lampPullClicked && e >= 0.75) {
          this.lampPullClicked = true;
          this.nightLampLitTarget = true;
          this.lampChainSwingVel += 2.6;
          this.lampShadeNodVel -= 0.48;
          catAudio.playLampPullClick(true);
          (_a = this.onNightLampReady) == null ? void 0 : _a.call(this);
        }
        if (e >= 1.38) {
          this.lampPullMode = "none";
          this.lampPullElapsed = 0;
          lampPullDown2D = 0;
        }
      } else if (this.lampPullMode === "off") {
        if (this.isDragging || this.scruffAmount > 0.15) {
          this.lampPullMode = "none";
          this.lampPullElapsed = 0;
          this.lampPullDrop = 0;
          this.nightLampLitTarget = false;
        } else {
          this.lampPullElapsed += dt;
          const e = this.lampPullElapsed;
          this.lampLookWeight = smoothstep2D(0, 0.14, e) * (1 - smoothstep2D(0.76, 1.04, e));
          this.lampPawWeight = smoothstep2D(0.06, 0.34, e) * (1 - smoothstep2D(0.62, 0.84, e));
          if (e >= 0.32 && e < 0.58) {
            lampPullDown2D = smoothstep2D(0.32, 0.56, e);
          } else if (e >= 0.58 && e < 0.72) {
            lampPullDown2D = 1 - smoothstep2D(0.58, 0.72, e);
          }
          if (!this.lampPullClicked && e >= 0.56) {
            this.lampPullClicked = true;
            this.nightLampLitTarget = false;
            this.lampChainSwingVel -= 2.4;
            this.lampShadeNodVel += 0.42;
            catAudio.playLampPullClick(false);
          }
          if (e >= 1.18) {
            this.lampPullMode = "none";
            this.lampPullElapsed = 0;
            lampPullDown2D = 0;
          }
        }
      }
      this.lampPullDrop = lampPullDown2D;
      const lampPresentWanted = !lampSuppressed2D && (this.nightLampDesired || this.lampPullMode === "off" && this.lampPullElapsed < 0.84);
      const pTarget2D = lampPresentWanted ? 1 : 0;
      const lTarget2D = lampPresentWanted && this.nightLampLitTarget ? 1 : 0;
      this.nightLampPresence += (pTarget2D - this.nightLampPresence) * (1 - Math.exp(-(pTarget2D ? 9.5 : 8.5) * dt));
      if (this.nightLampPresence < 4e-3 && pTarget2D === 0) this.nightLampPresence = 0;
      this.nightLampLitAmount += (lTarget2D - this.nightLampLitAmount) * (1 - Math.exp(-(lTarget2D ? 14 : 10.5) * dt));
      if (this.nightLampLitAmount < 4e-3 && lTarget2D === 0) this.nightLampLitAmount = 0;
      const cSpring = -32 * this.lampChainSwing - 4.4 * this.lampChainSwingVel;
      this.lampChainSwingVel += cSpring * dt;
      this.lampChainSwing = Math.max(-0.35, Math.min(0.35, this.lampChainSwing + this.lampChainSwingVel * dt));
      const sSpring = -42 * this.lampShadeNod - 6.2 * this.lampShadeNodVel;
      this.lampShadeNodVel += sSpring * dt;
      this.lampShadeNod = Math.max(-0.1, Math.min(0.1, this.lampShadeNod + this.lampShadeNodVel * dt));
      if (this.nightLampPresence > 5e-3) {
        this.nightLampPhase = (this.nightLampPhase + dt * 1.32) % (Math.PI * 2);
      }
      const lampInteractable2D = !lampSuppressed2D && this.nightLampDesired && this.nightLampLitTarget && this.nightLampPresence >= 0.35;
      if (lampInteractable2D !== this.lastNightLampInteractable2D) {
        this.lastNightLampInteractable2D = lampInteractable2D;
        (_b = this.onNightLampReady) == null ? void 0 : _b.call(this);
      }
      while (this.pointerSamples.length > 0 && now - this.pointerSamples[0].t > 220) {
        this.pointerSamples.shift();
      }
      const pointerSpeed = this.pointerSamples.reduce((acc, s) => acc + s.dist, 0) / 0.22;
      const canTriggerCurious = isCatMode && !this.asleep && !this.privacyMode && !this.isCross && !scruffWanted && !boopActive && !chinActive && now - this.lastAnyKeyAt > 900;
      if (canTriggerCurious && this.pointerSamples.length >= 4 && pointerSpeed > 0.92) {
        this.curiousUntil = Math.max(this.curiousUntil, now + 2200);
      }
      const curiousNow = isCatMode && !this.asleep && !this.privacyMode && !this.isCross && !scruffWanted && !boopActive && (now < this.curiousUntil || this.treatActive && (this.treatPhase === "tracking" || this.treatPhase === "approach"));
      this.curiousAmount = Math.max(0, Math.min(1.2, this.curiousSpring.step(curiousNow ? 1 : 0, dt)));
      const curiousClamped = Math.min(1, this.curiousAmount);
      if (isCatMode && !this.privacyMode && !this.asleep && !scruffWanted) {
        if (this.isCross) {
          this.annoy = Math.max(0, this.annoy - 0.18 * dt);
          const crossAge = now - this.crossSince;
          if (crossAge >= 4500 || crossAge > 3200 && this.annoy < 0.26) {
            this.isCross = false;
            this.annoy = 0;
            this.crossCooldownUntil = now + 8e3;
          }
        } else if (now < this.crossCooldownUntil) {
          this.annoy = 0;
        } else {
          const cps = this.recentKeyTimes.length / 0.95;
          if (cps > 8.5) {
            this.pokeAnnoy((cps - 8.5) * 0.055 * dt, now);
          }
          if (now - this.lastPokeAt > 2200) {
            this.annoy = Math.max(0, this.annoy - 0.15 * dt);
          }
          if (this.annoy >= 0.62) {
            this.isCross = true;
            this.crossSince = now;
            this.crossHuffDir = this.cursorRelX >= 0.5 ? -1 : 1;
            this.thumpPhase = 0;
            this.curiousUntil = -1e4;
            this.idleAct = null;
          }
        }
      } else {
        this.isCross = false;
        this.annoy = Math.max(0, this.annoy - 0.35 * dt);
      }
      const crossTarget = this.isCross ? 1 : 0;
      this.crossAmount = Math.max(0, Math.min(1, this.crossSpring.step(crossTarget, dt)));
      if (this.hadHeartyPet && this.petEnergy < 0.14 && this.petEndedAt < now - 8e3) {
        this.petEndedAt = now;
      }
      const mouseHolding = this.mouseLeftDown || this.mouseRightDown || this.mouseMiddleDown || this.pad.enabled && this.pad.points.length > 0 || now - this.lastMouseMoveAt < (this.isAnimeSprite2DBreed() ? 900 : 2200);
      const gamepadHolding = this.gamepadActive && !this.privacyMode && !this.asleep && this.peekAmount < 0.22;
      const wantThink = this.agentThinking && !this.privacyMode && !this.treatActive && !this.isCross && !scruffWanted && !dizzyActive && !boopActive && !chinActive && this.petEnergy < 0.15 && this.peekAmount < 0.05 && !peekWanted && !isTypingRecently && !gamepadHolding && !fishing2dLocked;
      this.thinkWanted = wantThink;
      this.thinkAmt += ((wantThink ? 1 : 0) - this.thinkAmt) * (1 - Math.exp(-(wantThink ? 5.5 : 8.5) * dt));
      if (this.thinkAmt < 2e-3 && !wantThink) this.thinkAmt = 0;
      if (this.thinkAmt > 5e-3) {
        this.thinkPhase = (this.thinkPhase + dt * 1.45) % (Math.PI * 2);
      }
      if (this.agentThinking) {
        this.idleAct = null;
      }
      if (this.idleAct && now > this.idleAct.t0 + this.idleAct.dur) {
        this.idleAct = null;
      }
      if (isCatMode && !this.agentThinking && !this.idleAct && !this.asleep && !this.privacyMode && !scruffWanted && !peekWanted && !boopActive && !chinActive && !this.treatActive && this.petEnergy < 0.15 && !this.isCross && !curiousNow) {
        const hour = (/* @__PURE__ */ new Date()).getHours();
        const isLateNight = hour >= 23 || hour < 5;
        const dozeStartMs = this.embedded ? 13500 : isLateNight ? 16e3 : 20500;
        const yawnStartMs = this.embedded ? 1e4 : isLateNight ? 11500 : 14500;
        if (this.hadHeartyPet && now - this.petEndedAt > 1200 && now - this.petEndedAt < 6e3) {
          this.hadHeartyPet = false;
          this.idleAct = { kind: "knead", t0: now, dur: 3800, side: 1 };
          this.kneadPhase = 0;
          this.nextIdleActAt = now + 5600;
          this.wakeAmbient(now);
        } else if (!this.dozeDoneThisIdle && idleMs > dozeStartMs && idleMs < sleepAfterMs - 1500) {
          this.dozeDoneThisIdle = true;
          this.dozeJoltFired = false;
          this.idleAct = { kind: "doze", t0: now, dur: 3500, side: Math.random() < 0.5 ? -1 : 1 };
          this.nextIdleActAt = now + 4800;
          this.wakeAmbient(now);
        } else if (!this.yawnDoneThisIdle && idleMs > yawnStartMs && idleMs < dozeStartMs) {
          this.yawnDoneThisIdle = true;
          this.idleAct = { kind: "yawn", t0: now, dur: 2500, side: Math.random() < 0.5 ? -1 : 1 };
          this.nextIdleActAt = now + 4200;
          this.wakeAmbient(now);
        } else if (now >= this.nextIdleActAt && idleMs > 2600) {
          const pool = idleMs > 7500 ? ["tilt", "ear", "slowBlink", "look", "tail", "groom", "groom", "stretch", "knead", "yawn"] : ["tilt", "tilt", "ear", "slowBlink", "look", "tail"];
          const kind = pool[Math.floor(Math.random() * pool.length)];
          const durMap = {
            tilt: 1900,
            ear: 460,
            slowBlink: 1450,
            look: 2100,
            tail: 1100,
            doze: 3500,
            yawn: 2500,
            stretch: 2700,
            groom: 3400,
            knead: 3800,
            wave: 2350,
            cheer: 2400
          };
          this.dozeJoltFired = false;
          this.groomSparkleSpawned = false;
          this.kneadPhase = 0;
          this.idleAct = {
            kind,
            t0: now,
            dur: durMap[kind],
            side: Math.random() < 0.5 ? -1 : 1
          };
          this.nextIdleActAt = now + durMap[kind] + 3200 + Math.random() * 4400;
          this.wakeAmbient(now);
        }
      }
      const act = this.idleAct;
      const actU = act ? Math.max(0, Math.min(1, (now - act.t0) / act.dur)) : 0;
      const smoothstep = (a, b, x) => {
        const t2 = Math.max(0, Math.min(1, (x - a) / (b - a)));
        return t2 * t2 * (3 - 2 * t2);
      };
      const actEnv = act ? smoothstep(0, 0.25, actU) * (1 - smoothstep(0.7, 1, actU)) : 0;
      let targetDozeLid = 0;
      let targetDozeNod = 0;
      let targetYawn = 0;
      let targetStretch = 0;
      let targetGroom = 0;
      let targetGroomLick = 0;
      let targetEarPressL = 0;
      let targetEarPressR = 0;
      let targetKnead = 0;
      let groomHeadBob = 0;
      let groomHeadTilt = 0;
      let dozeTilt = 0;
      if (act && act.kind === "doze") {
        if (actU < 0.54) {
          const p = actU / 0.54;
          const dipWave = p < 0.42 ? Math.sin(p / 0.42 * Math.PI) * 0.45 : smoothstep(0.38, 1, p);
          targetDozeLid = Math.min(0.86, 0.25 + dipWave * 0.65);
          targetDozeNod = dipWave;
          dozeTilt = act.side * 0.14 * dipWave;
        } else {
          if (!this.dozeJoltFired) {
            this.dozeJoltFired = true;
            this.squashSpring.kick(-2.2);
            this.headTiltSpring.kick(-act.side * 1.6);
            this.earPerkSpring.kick(2.6);
            this.earTwitchLeft = 1;
            this.earTwitchRight = 1;
          }
          const post = (actU - 0.54) / 0.46;
          targetDozeLid = post > 0.72 ? Math.sin((post - 0.72) / 0.28 * Math.PI) * 0.75 : 0;
          targetDozeNod = -0.18 * (1 - smoothstep(0, 0.35, post));
          dozeTilt = -act.side * 0.12 * Math.sin(Math.min(1, post / 0.55) * Math.PI);
        }
      } else if (act && act.kind === "yawn") {
        targetYawn = smoothstep(0.06, 0.34, actU) * (1 - smoothstep(0.68, 0.94, actU));
        if (actU > 0.82 && actU < 0.96) {
          dozeTilt = Math.sin((actU - 0.82) * 58) * 0.08 * (1 - (actU - 0.82) / 0.14);
        }
      } else if (act && act.kind === "stretch") {
        targetStretch = smoothstep(0.06, 0.28, actU) * (1 - smoothstep(0.74, 0.96, actU));
      } else if (act && act.kind === "groom") {
        targetGroom = smoothstep(0, 0.14, actU) * (1 - smoothstep(0.86, 1, actU));
        if (actU >= 0.12 && actU < 0.44) {
          const lp = (actU - 0.12) / 0.32 * 2;
          const beat = Math.sin(lp % 1 * Math.PI);
          targetGroomLick = beat;
          groomHeadBob = beat * 0.45;
          groomHeadTilt = act.side * 0.13;
        } else if (actU >= 0.44 && actU < 0.84) {
          const wp = (actU - 0.44) / 0.4 * 2;
          const frac = wp % 1;
          const earContact = Math.sin(smoothstep(0.18, 0.78, frac) * Math.PI);
          if (act.side < 0) targetEarPressL = earContact;
          else targetEarPressR = earContact;
          groomHeadTilt = act.side * (-0.1 + Math.sin(frac * Math.PI) * 0.18);
        } else if (actU >= 0.84 && !this.groomSparkleSpawned) {
          this.groomSparkleSpawned = true;
          const headPt = this.spinePoint(0.24, 0);
          for (const k of [0, 1]) {
            this.fxParticles.push({
              kind: "sparkle",
              x: headPt.x + act.side * (34 + k * 14),
              y: headPt.y - 10 + k * 16,
              vx: act.side * (10 + k * 6),
              vy: -18 - k * 8,
              size: 10 - k * 2,
              createdAt: now,
              lifetime: 640
            });
          }
        }
      } else if (act && act.kind === "knead") {
        targetKnead = smoothstep(0, 0.14, actU) * (1 - smoothstep(0.84, 1, actU));
        this.kneadPhase = (this.kneadPhase + dt * 4.4) % (Math.PI * 2);
      } else if (act && act.kind === "wave") {
        this.wavePhase = (this.wavePhase + dt * 9.2) % (Math.PI * 2);
        if (actU >= 0.24 && !this.celebrateFxSpawned) {
          this.celebrateFxSpawned = true;
          const headPt = this.spinePoint(0.24, 0);
          for (const k of [0, 1]) {
            this.fxParticles.push({
              kind: "sparkle",
              x: headPt.x + 42 + k * 14,
              y: headPt.y - 12 - k * 12,
              vx: 8 + k * 5,
              vy: -20 - k * 6,
              size: 10 - k * 2,
              createdAt: now,
              lifetime: 800
            });
          }
        }
      } else if (act && act.kind === "cheer") {
        this.cheerPhase = (this.cheerPhase + dt * 8.4) % (Math.PI * 2);
        if (actU >= 0.18 && !this.celebrateFxSpawned) {
          this.celebrateFxSpawned = true;
          const headPt = this.spinePoint(0.24, 0);
          for (const s of [-1, 1]) {
            this.fxParticles.push({
              kind: "sparkle",
              x: headPt.x + s * 38,
              y: headPt.y - 26,
              vx: s * 12,
              vy: -26,
              size: 11,
              createdAt: now,
              lifetime: 900
            });
          }
          this.fxParticles.push({
            kind: "heart",
            x: headPt.x,
            y: headPt.y - 34,
            vx: 0,
            vy: -24,
            size: 12,
            createdAt: now,
            lifetime: 1050
          });
        }
      }
      const targetWave2D = act && act.kind === "wave" ? smoothstep(0, 0.16, actU) * (1 - smoothstep(0.82, 1, actU)) : 0;
      const targetCheer2D = act && act.kind === "cheer" ? smoothstep(0, 0.14, actU) * (1 - smoothstep(0.82, 1, actU)) : 0;
      const vigLerp = 1 - Math.exp(-12 * dt);
      this.dozeLidClose += (targetDozeLid - this.dozeLidClose) * vigLerp;
      this.dozeNod += (targetDozeNod - this.dozeNod) * (1 - Math.exp(-9 * dt));
      this.yawnAmount += (targetYawn - this.yawnAmount) * vigLerp;
      this.stretchAmount += (targetStretch - this.stretchAmount) * (1 - Math.exp(-8 * dt));
      this.groomAmount += (targetGroom - this.groomAmount) * vigLerp;
      this.groomLickAmount += (targetGroomLick - this.groomLickAmount) * (1 - Math.exp(-18 * dt));
      this.groomEarPressLeft += (targetEarPressL - this.groomEarPressLeft) * (1 - Math.exp(-16 * dt));
      this.groomEarPressRight += (targetEarPressR - this.groomEarPressRight) * (1 - Math.exp(-16 * dt));
      this.kneadAmount += (targetKnead - this.kneadAmount) * (1 - Math.exp(-9 * dt));
      this.waveAmount += (targetWave2D - this.waveAmount) * vigLerp;
      this.cheerAmount += (targetCheer2D - this.cheerAmount) * vigLerp;
      const peekCalm = 1 - peekClamped;
      const targetHunch = scruffClamped > 0.1 || peekWanted ? 0 : isTypingRecently ? 0.45 + this.typingEnergy * 0.55 : curiousClamped * 0.28 + groomHeadBob * 0.52 + this.kneadAmount * 0.24;
      this.typingHunch = Math.max(0, Math.min(1.2, this.hunchSpring.step(targetHunch * peekCalm, dt)));
      this.squashSpring.step(
        (this.sleepAmount * 0.35 - curiousClamped * 0.25 - this.yawnAmount * 0.3 - this.stretchAmount * 0.38 - scruffClamped * 0.28) * peekCalm,
        dt
      );
      const eulerSteps = dt > 0.05 ? Math.min(16, Math.ceil(dt / 0.04)) : 1;
      const eulerDt = dt / eulerSteps;
      for (let s = 0; s < eulerSteps; s++) {
        const rockAcc = -this.strikeRock * 140 - this.strikeRockVel * 14;
        this.strikeRockVel += rockAcc * eulerDt;
        this.strikeRock = Math.max(-1, Math.min(1, this.strikeRock + this.strikeRockVel * eulerDt));
      }
      this.bodyBob = Math.max(0, this.bodyBob - dt * 11.5);
      this.kbBounce = Math.max(0, this.kbBounce - dt * 15);
      const pureTypingActive = !peekWanted && isTypingRecently && this.leftPaw.mode !== "mouse";
      if (pureTypingActive) {
        this.typingGroovePhase += dt * (4.8 + this.typingEnergy * 5.2);
      }
      const syntheticTyping = this.lastKeySynthetic && now - this.lastRealKeyAt > 650;
      const typingMotionAtten = (syntheticTyping ? 0.42 : 1) * this.getSmallStageAtten();
      const grooveWave = Math.sin(this.typingGroovePhase) * (0.58 + this.typingEnergy * 0.44);
      const kneadSway = this.kneadAmount > 0.05 ? Math.sin(this.kneadPhase) * 0.22 * this.kneadAmount : 0;
      const targetTypingSway = peekWanted ? 0 : pureTypingActive ? Math.max(-1.1, Math.min(1.1, grooveWave * 0.72 + this.lastKeyBias * 0.55)) * typingMotionAtten : this.leftPaw.mode === "mouse" && isTypingRecently ? Math.sin(this.typingGroovePhase) * 0.16 * typingMotionAtten : kneadSway;
      for (let s = 0; s < eulerSteps; s++) {
        const swayAcc = (targetTypingSway * peekCalm - this.typingSway) * 118 - this.typingSwayVel * 12.5;
        this.typingSwayVel += swayAcc * eulerDt;
        this.typingSway = Math.max(-1.2, Math.min(1.2, this.typingSway + this.typingSwayVel * eulerDt));
      }
      let targetLean = 0;
      if (!peekWanted && this.leftPaw.mode === "mouse") {
        const mouseSweepBias = this.mouseOffsetX / 18 * 0.22;
        targetLean = this.rightPaw.mode === "poke" ? -0.52 + mouseSweepBias : -0.96 + mouseSweepBias;
      } else if (!peekWanted && this.catTail.reach > 0.05) {
        const tailDir = Math.max(-1, Math.min(1, (this.catTail.tipX - this.catCenterX) / (this.kbWidth * 0.5)));
        targetLean = tailDir * 0.14 * this.catTail.reach;
      }
      this.spineLean = this.spineLeanSpring.step(targetLean * peekCalm, dt);
      const eyeRefRelX = this.catCenterX / this.logicalW;
      const eyeRefRelY = (this.catTopY + 0.24 * this.catHeight) / this.logicalH;
      const localDx = this.cursorRelX - eyeRefRelX;
      const localDy = this.cursorRelY - eyeRefRelY;
      const localGx = Math.tanh(localDx * 2.15);
      const localGy = Math.tanh(localDy * 2.05);
      let gx = localGx;
      let gy = localGy;
      if (this.eyeGazeMode === "screen" && this.hasGlobalScreenCursor && !this.embedded) {
        if (this.screenGazeAnchor) {
          const anchored = computeAnchoredScreenGaze(
            this.lastMouseNX,
            this.lastMouseNY,
            this.screenGazeAnchor
          );
          gx = anchored.gx;
          gy = anchored.gyDown;
        } else {
          const screenDx = Math.max(-1, Math.min(1, (this.lastMouseNX - 0.5) * 2));
          const screenDy = Math.max(-1, Math.min(1, (this.lastMouseNY - 0.5) * 2));
          const screenGx = Math.tanh(screenDx * 1.15);
          const screenGy = Math.tanh(screenDy * (screenDy < 0 ? 0.85 : 1.05));
          const localDist = Math.hypot(localDx, localDy);
          const localBlend = this.cursorOverCat ? 1 : 1 - smoothstep(0.38, 0.82, localDist);
          gx = screenGx * (1 - localBlend) + localGx * localBlend;
          gy = screenGy * (1 - localBlend) + localGy * localBlend;
        }
      }
      const wakeElapsed = (now - this.wakeAt) / 1e3;
      const wakeShake = wakeElapsed >= 0 && wakeElapsed < 0.55 ? Math.sin(wakeElapsed * 36) * 0.18 * (1 - wakeElapsed / 0.55) : 0;
      const fidgetTilt = act && act.kind === "tilt" ? act.side * 0.19 * actEnv : 0;
      const curiousCock = curiousClamped * 0.16 * gx;
      const sleepTilt = this.sleepAmount * 0.08;
      const chinSway = this.chinAmount > 0.05 ? Math.sin(this.elapsed * 3.4) * 0.1 * this.chinAmount : 0;
      const scruffTilt = -scruffClamped * this.scruffSwing * 0.16;
      const dizzyPost = this.dizzyAmount * (1 - scruffClamped * 0.55);
      const dizzySway = dizzyPost > 0.01 ? Math.sin(this.dizzyWobblePhase) * 0.21 * dizzyPost : 0;
      const dizzyRemMs = this.dizzyUntil - now;
      const dizzyRecoveryShake = !scruffWanted && this.dizzyAmount > 0.12 && dizzyRemMs > 0 && dizzyRemMs < 420 ? Math.sin((1 - dizzyRemMs / 420) * Math.PI * 6) * 0.24 * (dizzyRemMs / 420) : 0;
      const treatTilt = this.treatActive && this.treatPhase === "licking" ? Math.sin(this.treatLickPhase * 0.5) * 0.1 : this.treatActive && this.treatPhase === "afterglow" ? Math.sin(this.treatLickPhase * 0.45) * 0.12 : this.treatActive ? Math.tanh((this.treatTipX - this.catCenterX) / 110) * 0.14 : 0;
      const thinkTilt = this.thinkAmt > 5e-3 ? (0.11 + Math.sin(this.thinkPhase) * 0.03) * this.thinkAmt : 0;
      const desiredHeadTilt = this.typingSway * 0.18 + this.typingHunch * (this.strikeRock * 0.065 - 0.02) + this.spineLean * 0.085 + fidgetTilt + curiousCock + sleepTilt + dozeTilt + groomHeadTilt + chinSway + scruffTilt + dizzySway + treatTilt + thinkTilt;
      this.headTilt = this.headTiltSpring.step(desiredHeadTilt, dt) + wakeShake + this.boopShake + dizzyRecoveryShake;
      this.petEnergy = Math.max(0, this.petEnergy - dt * (this.cursorOverCat ? 0.22 : 1.15));
      this.lastDt = dt;
      const lampCozySquint2D = this.lampPullMode === "on" && this.lampPullElapsed >= 0.78 && this.lampPullElapsed <= 1.28;
      const wantSquint = (this.petEnergy > 0.3 || this.chinAmount > 0.25 || this.kneadAmount > 0.3 || this.waveAmount > 0.25 || this.cheerAmount > 0.25 || lampCozySquint2D) && !this.isCross && !scruffWanted && !boopActive && !dizzyActive ? 1 : 0;
      this.squintAmount += (wantSquint - this.squintAmount) * (1 - Math.exp(-12 * dt));
      const wantPrivacy = this.privacyMode ? 1 : 0;
      this.privacyClose += (wantPrivacy - this.privacyClose) * (1 - Math.exp(-14 * dt));
      if (this.purrAllowed && !this.isAnimeSprite2DBreed() && !this.privacyMode && !scruffWanted && !dizzyActive) {
        if (this.treatPhase === "licking") {
          catAudio.setPurrIntensity(0.76, "normal");
        } else if (this.chinAmount > 0.25) {
          catAudio.setPurrIntensity(this.chinAmount, "chin");
        } else if (this.petEnergy > 0.3 && this.squintAmount > 0.25) {
          catAudio.setPurrIntensity(this.squintAmount, "normal");
        } else if (this.kneadAmount > 0.25) {
          catAudio.setPurrIntensity(this.kneadAmount * 0.72, "knead");
        } else if (now < this.companionPurrUntil) {
          catAudio.setPurrIntensity(0.42, "chin");
        } else {
          catAudio.setPurrIntensity(0);
        }
      } else {
        catAudio.setPurrIntensity(0);
      }
      const earTarget = isCatMode ? 0.12 * this.typingEnergy * (1 - this.crossAmount) + 0.16 * curiousClamped + 0.08 * this.thinkAmt + 0.14 * peekClamped * (0.4 + 0.6 * this.peekHover) * (1 - this.privacyClose) + (this.treatActive && (this.treatPhase === "tracking" || this.treatPhase === "approach") ? 0.16 : 0) - 0.2 * this.treatBlissAmt - 0.34 * this.treatImpatientAmt - 0.18 * this.squintAmount - 0.58 * this.crossAmount - 0.22 * scruffClamped - 0.28 * this.dizzyAmount - 0.26 * this.yawnAmount - 0.22 * this.stretchAmount - 0.12 * this.sleepAmount : 0;
      this.earPerkSpring.step(earTarget, dt);
      if (this.gamepadActive) {
        this.gpClock += dt;
        const stickFollow = 1 - Math.exp(-30 * dt);
        this.gpSmLx += (this.gpTarget.lx - this.gpSmLx) * stickFollow;
        this.gpSmLy += (this.gpTarget.ly - this.gpSmLy) * stickFollow;
        this.gpSmRx += (this.gpTarget.rx - this.gpSmRx) * stickFollow;
        this.gpSmRy += (this.gpTarget.ry - this.gpSmRy) * stickFollow;
        this.gpSmLt += (this.gpTarget.lt - this.gpSmLt) * stickFollow;
        this.gpSmRt += (this.gpTarget.rt - this.gpSmRt) * stickFollow;
        const btnDown = 1 - Math.exp(-48 * dt);
        const btnUp = 1 - Math.exp(-20 * dt);
        let anyBtn = 0;
        for (let i = 0; i < 12; i++) {
          const down = (this.gpTarget.buttons & 1 << i) !== 0 ? 1 : 0;
          const cur = this.gpBtnAnim[i];
          const next = cur + (down - cur) * (down ? btnDown : btnUp);
          this.gpBtnAnim[i] = !down && next < 2e-3 ? 0 : next;
          if (this.gpBtnAnim[i] > anyBtn) anyBtn = this.gpBtnAnim[i];
        }
        this.gpBounce = Math.max(0, this.gpBounce - dt * 5.4);
        this.gpTapL = Math.max(0, this.gpTapL - dt * 9);
        this.gpTapR = Math.max(0, this.gpTapR - dt * 9);
      }
      if (this.isAnimeSprite2DBreed()) {
        const anime = this.activeAnimeRenderer();
        if (this.fishing2dHook && !this.treatActive) {
          this.lastActionAt = now;
          this.asleep = false;
          this.sleepAmount = 0;
          const pose = (_e = (_d = (_c = this.fishing2dHook).step) == null ? void 0 : _d.call(_c, dt)) != null ? _e : null;
          this.fishing2dPose = this.privacyMode ? null : pose;
          anime.stepFishing(dt, now, this.fishing2dPose);
        } else {
          this.fishing2dPose = null;
          anime.update(dt, now, this.buildDaFeiYuLayout());
        }
      } else {
        if (this.gamepadActive && !this.privacyMode && !this.asleep && this.peekAmount < 0.22) {
          const limbs = this.computeGamepad2DLimbs();
          if (limbs.tail) {
            if (!this.catTail.active && this.catTail.reach < 0.08) {
              const hipRight = this.spinePoint(0.84, 0);
              this.catTail.tipX = hipRight.x + 126;
              this.catTail.tipY = hipRight.y - 37;
            }
            const switched = !this.gpTailWasActive || limbs.tailKey !== this.gpTailLastTargetKey;
            this.catTail.active = true;
            this.catTail.targetX = limbs.tail.x;
            this.catTail.targetY = limbs.tail.y;
            this.catTail.patAt = now;
            this.catTail.releaseAt = now + 80;
            if (switched) {
              this.catTail.tapAt = now;
              this.catTail.impactSquash = 1;
            }
            this.gpTailWasActive = true;
            this.gpTailLastTargetKey = limbs.tailKey;
          } else if (this.gpTailWasActive) {
            this.gpTailWasActive = false;
            this.gpTailLastTargetKey = "";
            if (this.catTail.heldVks.size === 0) {
              this.catTail.releaseAt = now;
            }
          }
        } else if (this.gpTailWasActive) {
          this.gpTailWasActive = false;
          this.gpTailLastTargetKey = "";
        }
        if (this.privacyMode || this.asleep || fishing2dLocked) {
          this.catTail.active = false;
          this.catTail.reach = fishing2dLocked ? 0 : this.catTail.reach;
          this.catTail.heldVks.clear();
        }
        const tailAge = Math.max(0, now - this.catTail.tapAt);
        const sinceLastPat = now - this.catTail.patAt;
        const tailPressing = this.catTail.active && (this.catTail.heldVks.size > 0 || this.gpTailWasActive || sinceLastPat < 155);
        const sinceTailRelease = this.catTail.heldVks.size > 0 || this.gpTailWasActive ? 0 : Math.max(0, now - Math.max(this.catTail.patAt + (this.gamepadActive ? 60 : 155), this.catTail.releaseAt));
        const releaseHoldMs = this.gamepadActive ? 130 : 460;
        if (this.catTail.active && !tailPressing && sinceTailRelease > releaseHoldMs) {
          this.catTail.active = false;
        }
        const targetReach = this.catTail.active ? 1 : 0;
        const reachRate = this.catTail.active ? 28 : 9.5;
        this.catTail.reach += (targetReach - this.catTail.reach) * (1 - Math.exp(-reachRate * dt));
        if (this.catTail.reach < 2e-3 && !this.catTail.active) this.catTail.reach = 0;
        let targetHover = 0;
        if (this.catTail.active) {
          if (tailAge < 75) {
            targetHover = Math.sin(tailAge / 75 * Math.PI) * 24;
          } else if (tailPressing) {
            targetHover = 0;
          } else {
            targetHover = 13 + Math.sin(now * 0.012) * 2.2;
          }
        }
        const hoverRate = tailAge < 75 ? 45 : tailPressing ? 52 : 16;
        this.catTail.hover += (targetHover - this.catTail.hover) * (1 - Math.exp(-hoverRate * dt));
        const tipFollow = 1 - Math.exp(-34 * dt);
        this.catTail.tipX += (this.catTail.targetX - this.catTail.tipX) * tipFollow;
        this.catTail.tipY += (this.catTail.targetY - this.catTail.tipY) * tipFollow;
        this.catTail.impactSquash = Math.max(0, this.catTail.impactSquash - dt * 6.5);
        const tailStartX = this.spinePoint(0.84, 0).x + 56;
        const tipRel = tailStartX - 10 - this.catTail.tipX;
        const targetCrossLeft = Math.max(0, Math.min(1, tipRel / (this.kbWidth * 0.65)));
        this.tailCrossLeft += (targetCrossLeft - this.tailCrossLeft) * (1 - Math.exp(-TAIL_CROSS_BLEND_RATE * dt));
        let targetThumpLift = 0;
        let targetThumpLash = 0;
        if (this.crossAmount > 0.08 && this.catTail.reach < 0.25) {
          const prevPhase = this.thumpPhase;
          this.thumpPhase += dt * 2.55;
          const beat = Math.floor(this.thumpPhase);
          const u = this.thumpPhase - beat;
          const restingBeat = beat % 4 === 3;
          if (!restingBeat) {
            targetThumpLift = u < 0.58 ? smoothstep(0, 0.58, u) : u < 0.72 ? 1 - ((u - 0.58) / 0.14) ** 2 : 0;
          }
          targetThumpLash = Math.sin(this.thumpPhase * Math.PI * 0.5);
          const slamAt = beat + 0.72;
          if (!restingBeat && this.isCross && prevPhase < slamAt && this.thumpPhase >= slamAt) {
            this.onTailDeskSlam(now);
          }
        }
        this.thumpLift += (targetThumpLift - this.thumpLift) * (1 - Math.exp(-38 * dt));
        this.thumpLash += (targetThumpLash - this.thumpLash) * (1 - Math.exp(-18 * dt));
      }
      this.deskHopY = this.deskHopSpring.step(0, dt);
      this.headsetSpring.step(this.headphonesOn ? 1 : 0, dt);
      if (this.tabletActive && isCatMode) {
        const penFollow = 1 - Math.exp(-18 * dt);
        this.tabletPenX += (this.tabletTargetPenX - this.tabletPenX) * penFollow;
        this.tabletPenY += (this.tabletTargetPenY - this.tabletPenY) * penFollow;
        const drawingNow = this.mouseLeftDown && this.leftPaw.mode === "mouse" && !this.privacyMode;
        if (drawingNow) {
          const u = Math.max(0.05, Math.min(0.95, 0.5 + this.tabletPenX * 0.39));
          const v = Math.max(0.05, Math.min(0.95, 0.5 + this.tabletPenY * 0.37));
          const prev = this.tabletStrokes.length > 0 ? this.tabletStrokes[this.tabletStrokes.length - 1] : null;
          if (!prev || !this.tabletWasDrawing || Math.hypot(u - prev.u, v - prev.v) >= 0.014) {
            this.tabletStrokes.push({ u, v, at: now, breakLine: !this.tabletWasDrawing });
            if (this.tabletStrokes.length > 72) {
              this.tabletStrokes.shift();
            }
          }
        }
        this.tabletWasDrawing = drawingNow;
        while (this.tabletStrokes.length > 0 && now - this.tabletStrokes[0].at > 1380) {
          this.tabletStrokes.shift();
        }
      }
      const sleepDurMs = this.deepSleepSinceMs > 0 ? Math.max(0, now - this.deepSleepSinceMs) : 0;
      const approachingZeroFps = !this.embedded && sleepDurMs >= this.getDeepSleepZeroFpsAfterMs() - 3e3;
      if (isCatMode && this.sleepAmount > 0.68 && !approachingZeroFps && now >= this.nextZAt) {
        this.nextZAt = now + 1350;
        const headPt = this.spinePoint(0.18, 0);
        this.fxParticles.push({
          kind: "z",
          x: headPt.x + 42,
          y: headPt.y - 18,
          vx: 9,
          vy: -24,
          size: 13,
          createdAt: now,
          lifetime: 2400
        });
      }
      if (this.thinkAmt > 0.65 && this.peekAmount < 0.1 && !fishing2dLocked && now >= this.nextThinkFxAt) {
        this.nextThinkFxAt = now + 1250;
        let fxX;
        let fxY;
        if (this.isAnimeSprite2DBreed()) {
          fxX = this.getDafeiyuPivotX() + 62;
          fxY = 114;
        } else {
          const headPt = this.spinePoint(0.18, 0);
          fxX = headPt.x + 48;
          fxY = headPt.y - 14;
        }
        this.fxParticles.push({
          kind: "think",
          x: fxX,
          y: fxY,
          vx: 6,
          vy: -19,
          size: 16,
          createdAt: now,
          lifetime: 1950
        });
      }
      for (let i = this.fxParticles.length - 1; i >= 0; i--) {
        const fx = this.fxParticles[i];
        if (now - fx.createdAt >= fx.lifetime) {
          this.fxParticles.splice(i, 1);
          continue;
        }
        fx.x += fx.vx * dt;
        fx.y += fx.vy * dt;
        if (fx.kind === "dust") {
          fx.vx *= Math.exp(-2.2 * dt);
          fx.vy *= Math.exp(-1.5 * dt);
        }
      }
      this.earTwitchLeft = Math.max(0, this.earTwitchLeft - dt * 8);
      this.earTwitchRight = Math.max(0, this.earTwitchRight - dt * 8);
      if (curiousNow && this.elapsed >= this.nextBlinkAt - 0.2) {
        this.nextBlinkAt = this.elapsed + 0.6;
      }
      if (!this.isBlinking && this.elapsed >= this.nextBlinkAt) {
        this.isBlinking = true;
        this.blinkProgress = 0;
      }
      if (this.isBlinking) {
        this.blinkProgress += dt * 12;
        if (this.blinkProgress >= 2) {
          this.isBlinking = false;
          this.blinkProgress = 0;
          this.nextBlinkAt = this.elapsed + 2.8 + Math.random() * 3.6;
        }
      }
      const cursorRecentlyMoved = now - this.lastCursorEyeAt < 2400 || now - this.lastMouseMoveAt < 2400;
      const pureTypingGlance = cursorRecentlyMoved || curiousNow ? 0 : this.typingHunch;
      let targetGazeX = gx * (1 - pureTypingGlance * 0.45) + pureTypingGlance * Math.max(-1, Math.min(1, this.typingSway * 0.55 + this.lastKeyBias * 0.32));
      let targetGazeY = gy * (1 - pureTypingGlance * 0.45) + pureTypingGlance * 0.72;
      if (act && act.kind === "look") {
        targetGazeX = targetGazeX * (1 - actEnv) + act.side * 0.85 * actEnv;
        targetGazeY = targetGazeY * (1 - actEnv) - 0.22 * actEnv;
      }
      if (act && act.kind === "doze" && actU >= 0.54) {
        const post = (actU - 0.54) / 0.46;
        const glance = Math.sin(Math.min(1, post / 0.65) * Math.PI * 2) * 0.72;
        targetGazeX = glance;
        targetGazeY = -0.14;
      }
      if (this.tailGlanceAmount > 0.05) {
        targetGazeX = targetGazeX * (1 - this.tailGlanceAmount * 0.85) + 0.92 * this.tailGlanceAmount * 0.85;
        targetGazeY = targetGazeY * (1 - this.tailGlanceAmount * 0.6) + 0.35 * this.tailGlanceAmount * 0.6;
      }
      if (this.crossAmount > 0.05) {
        const huffX = this.crossHuffDir * 0.72 * this.crossAmount;
        targetGazeX = targetGazeX * (1 - this.crossAmount * 0.62) + huffX * 0.62;
      }
      if (this.treatActive && this.treatPhase !== "idle") {
        const mouth = this.getTreatMouth2D();
        targetGazeX = Math.tanh((this.treatTipX - mouth.x) / 76);
        targetGazeY = Math.tanh((this.treatTipY - (mouth.y - 18)) / 74);
      }
      if (this.thinkAmt > 5e-3) {
        const w = this.thinkAmt * 0.82;
        const thinkGx = -0.42 + Math.sin(this.thinkPhase * 0.5) * 0.2;
        const thinkGy = -0.44;
        targetGazeX = targetGazeX * (1 - w) + thinkGx * w;
        targetGazeY = targetGazeY * (1 - w) + thinkGy * w;
      }
      this.eyeLookX = Math.max(-1.05, Math.min(1.05, this.eyeXSpring.step(targetGazeX, dt)));
      this.eyeLookY = Math.max(-1.05, Math.min(1.05, this.eyeYSpring.step(targetGazeY, dt)));
      const huffFace = this.crossAmount * this.crossHuffDir * 7.5;
      const lookFace = act && act.kind === "look" ? act.side * 5.5 * actEnv : 0;
      const tailGlanceFace = this.tailGlanceAmount * 7;
      const thinkFace = (-3.8 + Math.sin(this.thinkPhase * 0.5) * 2.2) * this.thinkAmt;
      const treatFace = this.treatActive && this.treatPhase !== "idle" ? this.treatPhase === "afterglow" ? Math.sin(this.treatLickPhase * 0.5) * 4.5 : Math.tanh((this.treatTipX - this.catCenterX) / 88) * 10.5 : 0;
      const targetFaceTurn = this.privacyMode ? 0 : this.treatActive && this.treatPhase !== "idle" ? treatFace : this.lampLookWeight > 0.05 ? -9.2 * this.lampLookWeight : gx * (5.2 + curiousClamped * 3.8) * (1 - this.crossAmount * 0.75) * (1 - this.tailGlanceAmount * 0.7) * (1 - this.thinkAmt * 0.75) + huffFace + lookFace + tailGlanceFace + thinkFace + this.spineLean * 8 + this.typingSway * 8.5 + pureTypingGlance * 1.5;
      this.faceTurnX = this.faceTurnSpring.step(targetFaceTurn, dt);
      for (const anim of this.keyAnims.values()) {
        if (!anim.pressed && anim.pressAmount > 0) {
          anim.pressAmount = Math.max(0, anim.pressAmount - dt * 5);
        }
      }
      this.updatePaw(this.leftPaw, dt, now);
      this.updatePaw(this.rightPaw, dt, now);
      if (this.isAnimeSprite2DBreed()) {
      } else if (this.fishing2dHook && !this.treatActive) {
        const pose = (_h = (_g = (_f = this.fishing2dHook).step) == null ? void 0 : _g.call(_f, dt)) != null ? _h : null;
        if (this.privacyMode) {
          this.fishing2dPose = null;
        } else {
          this.lastActionAt = now;
          this.asleep = false;
          this.sleepAmount = 0;
          this.fishing2dPose = pose;
          if (pose) {
            if (typeof pose.headTilt === "number") {
              this.headTilt = pose.headTilt;
            }
            if (typeof pose.eyeLookX === "number") {
              this.eyeLookX = pose.eyeLookX;
            }
            if (typeof pose.eyeLookY === "number") {
              this.eyeLookY = pose.eyeLookY;
            }
            if (typeof pose.faceTurnX === "number") {
              this.faceTurnX = pose.faceTurnX;
            }
            const blissGoal = pose.happy ? 1 : 0;
            this.treatBlissAmt += (blissGoal - this.treatBlissAmt) * (1 - Math.exp(-14 * dt));
            if (typeof pose.curious === "number") {
              this.curiousAmount += (pose.curious - this.curiousAmount) * (1 - Math.exp(-12 * dt));
            }
            if (typeof pose.cross === "number") {
              this.crossAmount += (pose.cross - this.crossAmount) * (1 - Math.exp(-12 * dt));
            }
            if (typeof pose.tailBoost === "number" && pose.tailBoost > 0) {
              this.tailDriftPhase = (this.tailDriftPhase + dt * pose.tailBoost) % (Math.PI * 200);
            }
          }
        }
      } else {
        this.fishing2dPose = null;
      }
      const beforeLen = this.bubbles.length;
      this.bubbles = this.bubbles.filter((b) => now - b.createdAt < b.lifetime);
      if (this.bubbles.length !== beforeLen) {
        this.layoutBubbles();
      }
      for (const b of this.bubbles) {
        const age = (now - b.createdAt) / b.lifetime;
        b.x += (b.targetX - b.x) * (1 - Math.exp(-18 * dt));
        const desiredY = b.targetY - age * 10;
        b.y += (desiredY - b.y) * (1 - Math.exp(-16 * dt));
      }
    }
    latestHeldKeyFor(side) {
      let best = null;
      for (const entry of this.heldKeys.values()) {
        if (entry.side === side && (!best || entry.at >= best.at)) {
          best = entry;
        }
      }
      return best;
    }
    updatePaw(paw, dt, now) {
      const liveMouseX = this.mouseBaseX + this.mouseOffsetX;
      const liveMouseY = this.mouseBaseY + this.mouseOffsetY;
      const heldKey = this.latestHeldKeyFor(paw.side);
      const sideSign = paw.side === "left" ? -1 : 1;
      const act = this.idleAct;
      const actU = act ? Math.max(0, Math.min(1, (now - act.t0) / act.dur)) : 0;
      if (this.privacyClose > 0.05 && !this.isAnimeSprite2DBreed() && this.peekAmount < 0.25) {
        paw.mode = "privacy";
        const breathNow = Math.sin(this.breathPhase);
        const headPt = this.spinePoint(0.24, breathNow);
        const wShift = this.faceTurnX * 0.72;
        const cos = Math.cos(this.headTilt);
        const sin = Math.sin(this.headTilt);
        const spacing = this.customSkin ? this.customSkin.contour.eyeSpacing : 1;
        const eyeOffY = this.customSkin ? this.customSkin.contour.eyeOffsetY * 11 : 0;
        const shyPulse = Math.max(0, 1 - (now - this.privacyTypingAt) / 260);
        const shyBob = Math.sin(shyPulse * Math.PI) * 3.2;
        const lx = wShift + sideSign * (22.5 * spacing - shyBob * 0.35);
        const ly = -1 + eyeOffY + 1.5 - shyBob;
        paw.target = {
          x: headPt.x + lx * cos - ly * sin,
          y: headPt.y + lx * sin + ly * cos
        };
      } else if (this.scruffAmount > 0.14 && !this.privacyMode) {
        paw.mode = "scruff";
        const chestSp = this.spinePoint(0.72, 0);
        const clampedSwing = Math.max(-1.6, Math.min(1.6, this.scruffSwing));
        const dangleSway = clampedSwing * 7.5 + Math.sin(this.elapsed * 5.2 + sideSign * 0.7) * 2.5;
        paw.target = {
          x: chestSp.x + sideSign * 22 + dangleSway,
          y: chestSp.y + 8 + Math.abs(clampedSwing) * 2
        };
      } else if (this.treatActive && !this.isAnimeSprite2DBreed() && this.peekAmount < 0.22 && (this.treatPhase === "licking" || this.treatPhase === "impatient" || this.treatPhase === "approach" || this.treatPhase === "tracking")) {
        paw.mode = "treat";
        const mouth = this.getTreatMouth2D();
        if (this.treatPhase === "licking") {
          const onLeft = this.treatTipX < mouth.x - 20;
          const angle = onLeft ? Math.PI - 0.56 : 0.56;
          const gripX = this.treatTipX + Math.cos(angle) * 28;
          const gripY = this.treatTipY + Math.sin(angle) * 28;
          const pulse = Math.sin(this.treatLickPhase + (paw.side === "left" ? 0 : Math.PI)) * 2.4;
          paw.target = {
            x: gripX + sideSign * 19,
            y: gripY + 4 + pulse
          };
        } else if (this.treatPhase === "impatient" && (this.treatSwatSide < 0 && paw.side === "left" || this.treatSwatSide > 0 && paw.side === "right")) {
          const swatU = Math.max(0, Math.min(1, 1 - (this.treatSwatUntil - now) / 950));
          const swing = Math.sin(swatU * Math.PI * 2) * (1 - swatU * 0.35);
          paw.target = {
            x: this.catCenterX + sideSign * 30 + (this.treatTipX - (this.catCenterX + sideSign * 30)) * Math.max(0, swing),
            y: this.catBaseY - 12 + (this.treatTipY - (this.catBaseY - 12)) * Math.abs(swing)
          };
        } else {
          const phase = this.treatPawBouncePhase + (paw.side === "left" ? 0 : Math.PI);
          const hop = Math.max(0, Math.sin(phase));
          const rimY = this.kbCenterY - this.kbHeight * 0.38;
          paw.target = {
            x: this.catCenterX + sideSign * 28,
            y: rimY - 6 - hop * (this.treatPhase === "approach" ? 16 : 9)
          };
        }
      } else if (this.peekAmount > 0.22) {
        paw.mode = "peek";
        const baseSp = this.spinePoint(1, 0);
        paw.target = { x: baseSp.x + sideSign * 19, y: baseSp.y };
        paw.idleWeight = 1;
      } else if (act && act.kind === "groom" && (act.side < 0 && paw.side === "left" || act.side > 0 && paw.side === "right") && this.groomAmount > 0.08 && !heldKey) {
        paw.mode = "groom";
        const headPt = this.spinePoint(0.24, 0);
        const mouthX = headPt.x + this.faceTurnX * 0.55 + sideSign * 14;
        const mouthY = headPt.y + 20;
        if (actU < 0.44) {
          const lickBeat = actU > 0.12 ? Math.sin((actU - 0.12) / 0.32 * 2 % 1 * Math.PI) : 0;
          paw.target = {
            x: mouthX,
            y: mouthY - lickBeat * 5.5
          };
        } else {
          const wp = Math.min(1.999, (actU - 0.44) / 0.4 * 2);
          const frac = wp % 1;
          if (frac < 0.35) {
            const u = frac / 0.35;
            paw.target = {
              x: mouthX + sideSign * 26 * u,
              y: mouthY - 52 * u
            };
          } else {
            const u = (frac - 0.35) / 0.65;
            paw.target = {
              x: headPt.x + sideSign * (42 - u * 16),
              y: headPt.y - 34 + u * 50
            };
          }
        }
      } else if (this.gamepadActive && !this.isAnimeSprite2DBreed() && !this.privacyMode && !this.asleep) {
        paw.mode = "gamepad";
        const limbs = this.computeGamepad2DLimbs();
        paw.target = paw.side === "left" ? limbs.left : limbs.right;
      } else if (paw.side === "right" && !this.isAnimeSprite2DBreed() && this.thinkWanted && this.thinkAmt > 0.08 && !heldKey) {
        paw.mode = "think";
        const breathNow = Math.sin(this.breathPhase);
        const headPt = this.spinePoint(0.24, breathNow);
        const bob = Math.sin(this.thinkPhase * 2) * 2.2;
        const lx = 24 + this.faceTurnX * 0.45;
        const ly = 22 + bob;
        const cos = Math.cos(this.headTilt);
        const sin = Math.sin(this.headTilt);
        paw.target = {
          x: headPt.x + lx * cos - ly * sin,
          y: headPt.y + lx * sin + ly * cos
        };
      } else if (this.stretchAmount > 0.1 && !heldKey && paw.mode !== "mouse") {
        paw.mode = "stretch";
        const kbTopY = this.kbCenterY - this.kbHeight * 0.28;
        const reach = this.stretchAmount;
        paw.target = {
          x: this.catCenterX + sideSign * (24 + reach * 34),
          y: this.catBaseY + reach * (kbTopY - this.catBaseY + 12)
        };
      } else if (paw.side === "right" && this.waveAmount > 0.08 && !heldKey && paw.mode !== "mouse") {
        paw.mode = "wave";
        const headPt = this.spinePoint(0.24, 0);
        paw.target = {
          x: headPt.x + 48 + Math.sin(this.wavePhase) * 14,
          y: headPt.y + 4 + Math.cos(this.wavePhase) * 6
        };
      } else if (this.cheerAmount > 0.08 && !heldKey && paw.mode !== "mouse") {
        paw.mode = "cheer";
        const headPt = this.spinePoint(0.24, 0);
        const hop = Math.abs(Math.sin(this.cheerPhase + (paw.side === "left" ? 0 : 0.45)));
        paw.target = {
          x: headPt.x + sideSign * 52 + Math.sin(this.cheerPhase) * 6,
          y: headPt.y + 8 - hop * 15
        };
      } else if (this.kneadAmount > 0.1 && !heldKey && paw.mode !== "mouse") {
        paw.mode = "knead";
        const phase = this.kneadPhase + (paw.side === "left" ? 0 : Math.PI);
        const lift = Math.max(0, Math.sin(phase));
        const press = Math.max(0, -Math.sin(phase));
        const rimY = this.kbCenterY - this.kbHeight * 0.36;
        paw.target = {
          x: this.catCenterX + sideSign * 28,
          y: rimY - lift * 13 + press * 3.5
        };
        if (press > 0.72) {
          paw.impactSquash = Math.max(paw.impactSquash, press * 0.55);
        }
      } else if (paw.side === "left" && this.lampPawWeight > 0.05 && !heldKey && !this.isAnimeSprite2DBreed()) {
        paw.mode = "lamp_pull";
        const handle = this.getNightLampHandle2D();
        const approachOff = (1 - this.lampPawWeight) * 16;
        paw.target = {
          x: handle.x + 4 + approachOff,
          y: handle.y - 2 + (1 - this.lampPawWeight) * 8
        };
      } else if (paw.mode === "privacy" || paw.mode === "scruff" || paw.mode === "peek" || paw.mode === "groom" || paw.mode === "gamepad" || paw.mode === "stretch" || paw.mode === "knead" || paw.mode === "treat" || paw.mode === "think" || paw.mode === "lamp_pull" || paw.mode === "wave" || paw.mode === "cheer") {
        paw.mode = heldKey ? "poke" : "idle";
      }
      if (paw.mode === "mouse") {
        if (this.tabletActive && !this.isAnimeSprite2DBreed()) {
          const tm = this.getTablet2DMetrics();
          paw.target = {
            x: tm.nibX + 8.5,
            y: tm.nibY - 12.5 + this.mouseLeftPress * 3.2
          };
        } else {
          const lrBias = this.mouseLeftPress - this.mouseRightPress;
          const anyClickPress = Math.max(this.mouseLeftPress, this.mouseRightPress, this.mouseMiddlePress);
          paw.target = this.pad.enabled ? this.padWorldPoint() : {
            x: liveMouseX + 1.2 + lrBias * 6.4,
            y: liveMouseY - 11.5 + anyClickPress * 3.6
          };
        }
        const stillHolding = this.mouseLeftDown || this.mouseRightDown || this.mouseMiddleDown || this.pad.enabled && this.pad.points.length > 0 || now - this.lastMouseMoveAt < 2200;
        if (!stillHolding) {
          paw.mode = heldKey ? "poke" : "idle";
        }
      } else if (paw.mode !== "privacy" && paw.mode !== "scruff" && paw.mode !== "peek" && paw.mode !== "groom" && paw.mode !== "gamepad" && paw.mode !== "stretch" && paw.mode !== "knead" && paw.mode !== "treat" && paw.mode !== "think" && paw.mode !== "lamp_pull" && paw.mode !== "wave" && paw.mode !== "cheer") {
        if (heldKey) {
          paw.mode = "poke";
          paw.target = { x: heldKey.x, y: heldKey.y };
          paw.pokeTime = Math.min(paw.pokeTime + dt, 0.1);
          paw.lastActiveAt = now;
        } else if (paw.mode === "poke") {
          paw.pokeTime += dt;
          if (paw.pokeTime > 0.13) {
            if (paw.side === "left" && (this.mouseLeftDown || this.mouseRightDown || now - this.lastMouseMoveAt < 450)) {
              paw.mode = "mouse";
            } else if (now - this.lastAnyKeyAt < 650 || this.heldKeys.size > 0) {
              paw.mode = "curled";
            } else {
              paw.mode = "idle";
            }
          }
        } else if (paw.mode === "curled") {
          if (now - this.lastAnyKeyAt > 680 && this.heldKeys.size === 0) {
            paw.mode = "idle";
          }
        }
        if (paw.mode === "curled") {
          paw.target = this.getLiveCurledPawPos(paw, 0);
        } else if (paw.mode === "idle") {
          const baseSp = this.spinePoint(1, 0);
          paw.target = { x: baseSp.x + (paw.side === "left" ? -19 : 19), y: baseSp.y };
        }
      }
      const followRate = paw.mode === "poke" ? 42 : paw.mode === "gamepad" ? 38 : paw.mode === "mouse" ? 32 : paw.mode === "curled" ? 30 : paw.mode === "privacy" ? 28 : paw.mode === "groom" || paw.mode === "knead" || paw.mode === "scruff" || paw.mode === "think" ? 22 : 26;
      const follow = 1 - Math.exp(-followRate * dt);
      paw.pos.x += (paw.target.x - paw.pos.x) * follow;
      paw.pos.y += (paw.target.y - paw.pos.y) * follow;
      paw.vel.x = 0;
      paw.vel.y = 0;
      const distToTarget = Math.hypot(paw.target.x - paw.pos.x, paw.target.y - paw.pos.y);
      const wantIdle = paw.mode === "idle" && (paw.idleWeight > 0.25 || distToTarget < 14) ? 1 : 0;
      const wantCurl = paw.mode === "curled" && (paw.curlWeight > 0.25 || distToTarget < 18) ? 1 : 0;
      const settleRate = 1 - Math.exp(-32 * dt);
      if (paw.mode !== "idle") {
        paw.idleWeight = 0;
      } else {
        paw.idleWeight += (wantIdle - paw.idleWeight) * settleRate;
      }
      if (paw.mode !== "curled") {
        paw.curlWeight = 0;
      } else {
        paw.curlWeight += (wantCurl - paw.curlWeight) * settleRate;
      }
      if (paw.idleWeight > 0.992) paw.idleWeight = 1;
      else if (paw.idleWeight < 8e-3) paw.idleWeight = 0;
      if (paw.curlWeight > 0.992) paw.curlWeight = 1;
      else if (paw.curlWeight < 8e-3) paw.curlWeight = 0;
      if (paw.mode === "poke") {
        const clamped = this.clampToKeyboardSurface(paw.pos);
        if (clamped.y < paw.pos.y || Math.abs(clamped.x - paw.pos.x) > 0.01) {
          paw.pos.x = clamped.x;
          paw.pos.y = Math.min(paw.pos.y, clamped.y);
        }
      }
      paw.impactSquash = Math.max(0, paw.impactSquash - dt * 7.5);
      const smearDecay = paw.mode === "idle" || paw.mode === "curled" ? 14 : 3.8;
      for (const s of paw.smears) {
        s.alpha -= dt * smearDecay;
      }
      paw.smears = paw.smears.filter((s) => s.alpha > 0.02);
    }
    // ---- High-fidelity true-scale rendering ----
    render() {
      var _a, _b, _c, _d, _e, _f, _g, _h, _i, _j;
      const ctx = this.ctx;
      const cw = this.canvas.width;
      const ch = this.canvas.height;
      if (this.chromaKeyBg) {
        ctx.fillStyle = this.chromaKeyBg;
        ctx.fillRect(0, 0, cw, ch);
      } else {
        ctx.clearRect(0, 0, cw, ch);
      }
      ctx.save();
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      ctx.translate(offsetX, offsetY);
      ctx.scale(uniformScale, uniformScale);
      const breath = Math.sin(this.breathPhase) * (1 + this.sleepAmount * 0.65);
      const purrShift = this.squintAmount > 0.4 ? Math.sin(this.elapsed * 22) * 0.45 * this.squintAmount : 0;
      if (this.isAnimeSprite2DBreed()) {
        const anime = this.activeAnimeRenderer();
        const isAnimeChibi = this.animeChibi.isActive();
        const now = performance.now();
        const layout = this.buildDaFeiYuLayout();
        const peekP2 = Math.max(0, Math.min(1, this.peekAmount));
        const dafeiyuFishingScene = Boolean(this.fishing2dHook && !this.treatActive);
        if (dafeiyuFishingScene && this.fishing2dHook) {
          const pierFootY = this.catBaseY + ((_a = this.fishing2dHook.catOffsetY) != null ? _a : -42);
          const m = anime.computeFishingMetrics(
            now,
            layout,
            this.fishing2dPose,
            this.catCenterX,
            pierFootY
          );
          const dfRc = {
            ctx,
            logicalW: this.logicalW,
            logicalH: this.logicalH,
            isDaFeiYu: true,
            isAnimeChibi,
            catCenterX: this.catCenterX,
            catBaseY: pierFootY,
            catShiftY: 0,
            headX: m.headX,
            headY: m.headY,
            crownX: m.crownX,
            crownY: m.crownY,
            headTilt: m.headTilt,
            faceTurnX: 0,
            leftShoulder: m.leftShoulder,
            rightShoulder: m.rightShoulder,
            breath,
            dt: this.lastDt,
            drawArm: (side, sx, sy, px, py, squash = 0) => {
              anime.drawFishingArm(ctx, side, sx, sy, px, py, squash);
            },
            drawFishingHandOverlay: isAnimeChibi ? (side, px, py) => {
              this.animeChibi.drawFishingGripHand(ctx, side, px, py);
            } : void 0
          };
          this.fishing2dHook.drawBackground(dfRc);
          anime.renderFishingBody(
            ctx,
            now,
            layout,
            this.fishing2dPose,
            this.catCenterX,
            pierFootY
          );
          if (!this.privacyMode) {
            (_c = (_b = this.fishing2dHook).drawHeadOverlay) == null ? void 0 : _c.call(_b, dfRc);
            this.fishing2dHook.drawForeground(dfRc);
          }
          ctx.restore();
          return;
        }
        ctx.save();
        if (peekP2 > 4e-3) {
          const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
          ctx.translate(pivotX + tx, pivotY + ty);
          ctx.rotate(rot);
          ctx.translate(-pivotX, -pivotY);
        }
        anime.renderBody(ctx, now, layout, peekP2);
        if (this.crownVisible && !this.privacyMode && !this.treatActive && peekP2 < 0.35) {
          const anchor = anime.getDesktopCrownAnchor(now, layout);
          drawGoldenCrown2D(ctx, anchor.x, anchor.y - 8, anchor.tilt, this.elapsed * 2.2, 0.92, this.crownVariant);
        } else if (this.santaHatVisible && !this.privacyMode && !this.treatActive && peekP2 < 0.35) {
          const anchor = anime.getDesktopCrownAnchor(now, layout);
          drawSantaHat2D(ctx, anchor.x, anchor.y - 14, anchor.tilt, this.santaHatPhase, 0.94);
        }
        ctx.restore();
        if (peekP2 < 0.78) {
          if (this.gamepadActive) {
            this.drawGamepad2D(ctx, peekP2);
          } else {
            ctx.save();
            if (peekP2 > 0.01) {
              ctx.globalAlpha = Math.max(0, 1 - peekP2 * 1.35);
              ctx.translate(0, peekP2 * 54);
            }
            if (this.mouseVisible) {
              this.drawMiniMouse(ctx);
            }
            this.drawKeyboard(ctx);
            if (this.mouseVisible) {
              this.drawPadClick(ctx);
            }
            ctx.restore();
          }
        }
        if (peekP2 < 0.35) {
          ctx.save();
          if (peekP2 > 4e-3) {
            const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
            ctx.translate(pivotX + tx, pivotY + ty);
            ctx.rotate(rot);
            ctx.translate(-pivotX, -pivotY);
          }
          if (peekP2 > 0.01) {
            ctx.globalAlpha = Math.max(0, 1 - peekP2 * 3);
          }
          anime.renderForeground(ctx, this.lastDt, now, layout);
          if (this.treatPopScale > 0.01) {
            this.drawTreatStick2D(ctx);
          }
          this.drawThinkFxParticles(ctx, now);
          ctx.restore();
        }
        if (peekP2 > 0.22) {
          const s = Math.max(1e-3, uniformScale);
          const leftEdge = -offsetX / s;
          const rightEdge = (cw - offsetX) / s;
          const topEdge = -offsetY / s;
          const bottomEdge = (ch - offsetY) / s;
          const midY = (topEdge + bottomEdge) * 0.5;
          const isLeft = this.peekVisualEdge === "left";
          const edgeX = isLeft ? leftEdge : rightEdge;
          anime.renderEdgePeekHands(ctx, edgeX, midY, isLeft, peekP2, now);
        }
        if (this.showKeyBubbles && !this.privacyMode && !this.gamepadActive && peekP2 < 0.4) {
          this.drawKeyBubbles(ctx);
          this.drawMouseBadges(ctx);
        }
        ctx.restore();
        return;
      }
      if (this.plazaSprite2d.isActive()) {
        const now = performance.now();
        const peekP2 = Math.max(0, Math.min(1, this.peekAmount));
        let leftTapTarget = 0;
        let rightTapTarget = 0;
        for (const h of this.heldKeys.values()) {
          if (h.side === "left") leftTapTarget = 1;
          else rightTapTarget = 1;
        }
        const spriteMouseActive = !this.privacyMode && this.sleepAmount < 0.45 && !this.gamepadActive && this.mouseVisible && (this.mouseLeftDown || this.mouseRightDown || now - this.lastMouseMoveAt < 1050 || now - this.lastMouseClickAt < 900);
        const spriteMouseTarget = this.mouseVisible && !this.gamepadActive ? {
          x: this.mouseBaseX + this.mouseOffsetX,
          y: this.mouseBaseY + this.deskHopY + this.mouseOffsetY
        } : null;
        const spriteMouseHome = this.mouseVisible && !this.gamepadActive ? { x: this.mouseBaseX, y: this.mouseBaseY + this.deskHopY } : null;
        if (!spriteMouseActive && (this.leftPaw.mode === "poke" && now - this.leftPaw.lastActiveAt < 130 || this.leftPaw.impactSquash > 0.15)) {
          leftTapTarget = Math.max(leftTapTarget, 0.94);
        }
        if (this.rightPaw.mode === "poke" && now - this.rightPaw.lastActiveAt < 130 || this.rightPaw.impactSquash > 0.15) {
          rightTapTarget = Math.max(rightTapTarget, 0.94);
        }
        if (this.gamepadActive) {
          leftTapTarget = Math.max(leftTapTarget, Math.min(1, this.gpTapL));
          rightTapTarget = Math.max(rightTapTarget, Math.min(1, this.gpTapR));
        }
        const leftOffsetX = Math.max(-22, Math.min(22, (this.leftPaw.pos.x - (this.catCenterX - 24)) * 0.14));
        const rightOffsetX = Math.max(-22, Math.min(22, (this.rightPaw.pos.x - (this.catCenterX + 24)) * 0.14));
        const spriteState = {
          dt: this.lastDt,
          catCenterX: this.catCenterX,
          catTopY: this.catTopY,
          catBaseY: this.catBaseY,
          catHeight: this.catHeight,
          kbCenterY: this.kbCenterY,
          kbHeight: this.kbHeight,
          lookX: this.eyeLookX,
          lookY: this.eyeLookY,
          leftTapTarget,
          rightTapTarget,
          leftOffsetX,
          rightOffsetX,
          squash: this.squashSpring.x,
          headTilt: this.headTilt,
          purrShift,
          scruffAmount: this.scruffAmount,
          scruffSwing: this.scruffSwing,
          petEnergy: this.petEnergy,
          boopAmount: this.boopAmount,
          sleepAmount: this.sleepAmount,
          blinkProgress: this.blinkProgress,
          privacyMode: this.privacyMode,
          mouseActive: spriteMouseActive,
          mouseLeftDown: this.mouseLeftDown,
          mouseRightDown: this.mouseRightDown,
          mouseTarget: spriteMouseTarget,
          mouseHome: spriteMouseHome,
          thinkAmt: this.thinkAmt,
          thinkPhase: this.thinkPhase
        };
        ctx.save();
        if (peekP2 > 4e-3) {
          const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
          ctx.translate(pivotX + tx, pivotY + ty);
          ctx.rotate(rot);
          ctx.translate(-pivotX, -pivotY);
        }
        this.plazaSprite2d.renderBody(ctx, spriteState);
        if (this.crownVisible && !this.privacyMode && !this.treatActive && peekP2 < 0.35) {
          const anchor = this.plazaSprite2d.getCrownAnchor();
          drawGoldenCrown2D(ctx, anchor.x, anchor.y - 6, anchor.tilt, this.elapsed * 2.2, 0.9, this.crownVariant);
        } else if (this.santaHatVisible && !this.privacyMode && !this.treatActive && peekP2 < 0.35) {
          const anchor = this.plazaSprite2d.getCrownAnchor();
          drawSantaHat2D(ctx, anchor.x, anchor.y - 12, anchor.tilt, this.santaHatPhase, 0.92);
        }
        ctx.restore();
        if (peekP2 < 0.78 && this.plazaSprite2d.shouldShowKeyboard()) {
          if (this.gamepadActive) {
            this.drawGamepad2D(ctx, peekP2);
          } else {
            ctx.save();
            if (peekP2 > 0.01) {
              ctx.globalAlpha = Math.max(0, 1 - peekP2 * 1.35);
              ctx.translate(0, peekP2 * 54);
            }
            if (this.tabletActive) {
              this.drawDrawingTablet(ctx);
            } else if (this.mouseVisible) {
              this.drawMiniMouse(ctx);
            }
            this.drawKeyboard(ctx);
            if (!this.tabletActive && this.mouseVisible) this.drawPadClick(ctx);
            ctx.restore();
          }
        }
        if (peekP2 < 0.35) {
          ctx.save();
          if (peekP2 > 4e-3) {
            const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
            ctx.translate(pivotX + tx, pivotY + ty);
            ctx.rotate(rot);
            ctx.translate(-pivotX, -pivotY);
          }
          if (peekP2 > 0.01) {
            ctx.globalAlpha = Math.max(0, 1 - peekP2 * 3);
          }
          this.plazaSprite2d.renderPaws(ctx, spriteState);
          this.drawThinkFxParticles(ctx, now);
          ctx.restore();
        }
        if (this.showKeyBubbles && !this.privacyMode && !this.gamepadActive && peekP2 < 0.4) {
          this.drawKeyBubbles(ctx);
          this.drawMouseBadges(ctx);
        }
        ctx.restore();
        return;
      }
      const peekP = Math.max(0, Math.min(1, this.peekAmount));
      const fishing2dScene = Boolean(this.fishing2dHook && !this.treatActive);
      const fishing2dActive = Boolean(fishing2dScene && !this.privacyMode);
      let fishingRc = null;
      if (fishing2dScene && this.fishing2dHook) {
        const catShiftY = ((_d = this.fishing2dHook.catOffsetY) != null ? _d : 0) + ((_f = (_e = this.fishing2dPose) == null ? void 0 : _e.hopY) != null ? _f : 0);
        const headCenter = this.spinePoint(0.24, breath);
        const crownRelY = this.spinePoint(0.11, breath).y - headCenter.y;
        const hcx = headCenter.x + purrShift;
        const hcy = headCenter.y;
        const crownPt = {
          x: hcx - crownRelY * Math.sin(this.headTilt),
          y: hcy + crownRelY * Math.cos(this.headTilt)
        };
        const lSh = this.getLiveShoulder(this.leftPaw, breath);
        const rSh = this.getLiveShoulder(this.rightPaw, breath);
        fishingRc = {
          ctx,
          logicalW: this.logicalW,
          logicalH: this.logicalH,
          isDaFeiYu: false,
          catCenterX: this.catCenterX,
          catBaseY: this.catBaseY,
          catShiftY,
          headX: hcx,
          headY: hcy,
          crownX: crownPt.x,
          crownY: crownPt.y,
          headTilt: this.headTilt,
          faceTurnX: this.faceTurnX,
          leftShoulder: lSh,
          rightShoulder: rSh,
          breath,
          dt: this.lastDt,
          drawArm: (side, sx, sy, px, py, squash = 0) => {
            var _a2;
            if ((_a2 = this.onDrawCustomFishingArm) == null ? void 0 : _a2.call(this, ctx, side, sx, sy, px, py, squash)) {
              return;
            }
            this.drawPlumpCatArm(ctx, side, sx, sy, px, py, squash, true);
          }
        };
        this.fishing2dHook.drawBackground(fishingRc);
      } else if (peekP < 0.78) {
        if (this.gamepadActive) {
          this.drawGamepad2D(ctx, peekP);
        } else {
          ctx.save();
          if (peekP > 0.01) {
            ctx.globalAlpha = Math.max(0, 1 - peekP * 1.35);
            ctx.translate(0, peekP * 54);
          }
          if (this.tabletActive) {
            this.drawDrawingTablet(ctx);
          } else if (this.mouseVisible) {
            this.drawMiniMouse(ctx);
          }
          this.drawKeyboard(ctx);
          if (!this.tabletActive && this.mouseVisible) this.drawPadClick(ctx);
          ctx.restore();
        }
      }
      ctx.save();
      if (fishingRc && fishingRc.catShiftY !== 0) {
        ctx.translate(0, fishingRc.catShiftY);
      }
      if (peekP > 4e-3 && !fishingRc) {
        const { tx, ty, rot, pivotX, pivotY } = this.peekTransform;
        ctx.translate(pivotX + tx, pivotY + ty);
        ctx.rotate(rot);
        ctx.translate(-pivotX, -pivotY);
      }
      if (peekP < 0.55) {
        ctx.save();
        if (peekP > 0.02 && !fishingRc) ctx.globalAlpha = Math.max(0, 1 - peekP * 1.9);
        this.drawTail(ctx);
        ctx.restore();
      }
      if (this.nightLampPresence > 8e-3 && peekP < 0.25 && !fishing2dScene) {
        this.drawNightLamp2D(ctx, peekP);
      }
      this.drawCatBody(ctx, breath, purrShift);
      const drawCollarNameTag = () => {
        var _a2, _b2, _c2, _d2;
        if (this.christmasScarfVisible && !this.privacyMode && !this.treatActive && peekP < 0.35) {
          const neckPt2 = this.spinePoint(0.38, breath);
          const chub2 = (_b2 = (_a2 = this.customSkin) == null ? void 0 : _a2.contour.bodyChubbiness) != null ? _b2 : 1;
          drawChristmasScarf2D(ctx, {
            x: neckPt2.x + purrShift,
            y: neckPt2.y,
            neckHalfW: 52 * chub2,
            headTilt: this.headTilt,
            phase: this.christmasScarfPhase,
            swayOffset: this.scruffSwing * this.scruffAmount * 0.65,
            style: "nordic",
            charm: "holly",
            coverage: "neck"
          });
          return;
        }
        if (!this.nameTag2d.isCollarActive()) return;
        const neckPt = this.spinePoint(0.38, breath);
        this.nameTag2d.step(this.lastDt, neckPt.x + purrShift, this.scruffSwing, this.scruffAmount);
        const chub = (_d2 = (_c2 = this.customSkin) == null ? void 0 : _c2.contour.bodyChubbiness) != null ? _d2 : 1;
        this.nameTag2d.drawCollarTag(ctx, neckPt.x + purrShift, neckPt.y, 52 * chub, this.headTilt);
      };
      const pawsCoverCollar = fishing2dActive || this.privacyMode && peekP < 0.25 || this.leftPaw.mode === "privacy" || this.rightPaw.mode === "privacy" || this.leftPaw.mode === "groom" || this.rightPaw.mode === "groom" || this.rightPaw.mode === "think" || this.treatPopScale > 0.01;
      if (fishing2dActive && fishingRc && this.fishing2dHook) {
        (_g = this.onRenderFishingCatOverlay) == null ? void 0 : _g.call(this, ctx, true);
        if (pawsCoverCollar) {
          drawCollarNameTag();
        }
        (_i = (_h = this.fishing2dHook).drawHeadOverlay) == null ? void 0 : _i.call(_h, fishingRc);
        this.fishing2dHook.drawForeground(fishingRc);
      } else {
        if (pawsCoverCollar) {
          drawCollarNameTag();
        }
        if (!fishingRc && !this.gamepadActive && this.tabletActive && peekP < 0.78) {
          this.drawTabletStylus(ctx, peekP);
        }
        if (!fishingRc && this.treatPopScale > 0.01 && peekP < 0.35) {
          this.drawTreatStick2D(ctx);
        }
        this.drawPaw(ctx, this.leftPaw, breath);
        this.drawPaw(ctx, this.rightPaw, breath);
        if (fishingRc) {
          (_j = this.onRenderFishingCatOverlay) == null ? void 0 : _j.call(this, ctx, false);
        }
      }
      if (!pawsCoverCollar) {
        drawCollarNameTag();
      }
      if (!fishingRc) {
        if (this.crownVisible && !this.privacyMode && !this.treatActive && peekP < 0.35) {
          const headCenter = this.spinePoint(0.24, breath);
          const crownRelY = this.spinePoint(0.11, breath).y - headCenter.y;
          const hcx = headCenter.x + purrShift;
          const hcy = headCenter.y;
          const cx = hcx - crownRelY * Math.sin(this.headTilt);
          const cy = hcy + crownRelY * Math.cos(this.headTilt);
          drawGoldenCrown2D(ctx, cx, cy - 10, this.headTilt, this.elapsed * 2.2, 0.95, this.crownVariant);
        } else if (this.santaHatVisible && !this.privacyMode && !this.treatActive && peekP < 0.35) {
          const headCenter = this.spinePoint(0.24, breath);
          const crownRelY = this.spinePoint(0.11, breath).y - headCenter.y;
          const hcx = headCenter.x + purrShift;
          const hcy = headCenter.y;
          const cx = hcx - crownRelY * Math.sin(this.headTilt);
          const cy = hcy + crownRelY * Math.cos(this.headTilt);
          drawSantaHat2D(ctx, cx, cy - 8, this.headTilt, this.santaHatPhase, 1.02);
        }
        this.drawCatAliveFx(ctx, performance.now(), breath);
      }
      ctx.restore();
      if (peekP > 0.22 && !fishingRc) {
        this.drawScreenEdgePeekPaws(ctx, peekP);
      }
      if (this.showKeyBubbles && !this.privacyMode && !this.gamepadActive && !fishingRc && peekP < 0.4) {
        this.drawKeyBubbles(ctx);
        this.drawMouseBadges(ctx);
      }
      ctx.restore();
    }
    onTailDeskSlam(now) {
      this.lastSlamAt = now;
      const hipRight = this.spinePoint(0.84, 0);
      const slamX = Math.min(this.logicalW - 22, hipRight.x + 132);
      const slamY = hipRight.y + 30;
      this.fxParticles.push({
        kind: "bang",
        x: slamX,
        y: slamY - 4,
        vx: 0,
        vy: -8,
        size: 16,
        createdAt: now,
        lifetime: 240
      });
      for (const s of [-1, 0, 1]) {
        this.fxParticles.push({
          kind: "dust",
          x: slamX + s * 6,
          y: slamY,
          vx: s * 36 + (Math.random() - 0.5) * 14,
          vy: -24 - Math.random() * 18,
          size: 6.5 + Math.random() * 2.5,
          createdAt: now,
          lifetime: 460
        });
      }
      this.deskHopSpring.kick(-38);
      this.squashSpring.kick(2.4);
    }
    drawCatAliveFx(ctx, now, breath) {
      if (this.crossAmount > 0.12 && !this.privacyMode) {
        const headPt = this.spinePoint(0.18, breath);
        const slamPulse = 1 + 0.24 * Math.max(0, 1 - (now - this.lastSlamAt) / 250);
        const sc = this.crossAmount * slamPulse;
        ctx.save();
        ctx.translate(headPt.x - 57 + this.faceTurnX * 0.4, headPt.y - 34);
        ctx.rotate(-0.14);
        ctx.scale(sc, sc);
        ctx.globalAlpha = Math.min(1, this.crossAmount * 1.1);
        ctx.lineCap = "round";
        const drawVein = (color, width) => {
          ctx.strokeStyle = color;
          ctx.lineWidth = width;
          const r = 5.2;
          const off = 6;
          ctx.beginPath();
          ctx.arc(-off, -off, r, 0.05 * Math.PI, 0.45 * Math.PI);
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(off, -off, r, 0.55 * Math.PI, 0.95 * Math.PI);
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(off, off, r, 1.05 * Math.PI, 1.45 * Math.PI);
          ctx.stroke();
          ctx.beginPath();
          ctx.arc(-off, off, r, 1.55 * Math.PI, 1.95 * Math.PI);
          ctx.stroke();
        };
        drawVein("#fbfaf3", 5.2);
        drawVein("#e2483d", 2.6);
        ctx.restore();
      }
      if (this.dizzyAmount > 0.08 && !this.privacyMode && !this.isAnimeSprite2DBreed()) {
        const headPt = this.spinePoint(0.14, breath);
        const cx = headPt.x + this.faceTurnX * 0.35;
        const cy = headPt.y - 30;
        const fade = Math.min(1, this.dizzyAmount * 1.15);
        ctx.save();
        ctx.globalAlpha = fade * 0.42;
        ctx.strokeStyle = "#ffe566";
        ctx.lineWidth = 1.4;
        ctx.setLineDash([4, 5]);
        ctx.beginPath();
        ctx.ellipse(cx, cy, 42, 11.5, this.headTilt * 0.45, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
        for (let i = 0; i < 3; i++) {
          const ang = this.dizzyStarPhase + i * Math.PI * 2 / 3;
          const depth = 0.5 + 0.5 * Math.sin(ang);
          const sx = cx + Math.cos(ang) * 42;
          const sy = cy + Math.sin(ang) * 11.5;
          const rOuter = (6.4 + depth * 2.6) * (0.65 + 0.35 * fade);
          const rInner = rOuter * 0.44;
          ctx.save();
          ctx.translate(sx, sy);
          ctx.rotate(this.dizzyStarPhase * 1.3 + i);
          ctx.globalAlpha = fade * (0.58 + 0.42 * depth);
          ctx.beginPath();
          for (let k = 0; k < 10; k++) {
            const a = k / 10 * Math.PI * 2 - Math.PI / 2;
            const rad = k % 2 === 0 ? rOuter : rInner;
            const px = Math.cos(a) * rad;
            const py = Math.sin(a) * rad;
            if (k === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          }
          ctx.closePath();
          ctx.fillStyle = "#ffe14d";
          ctx.strokeStyle = "#251d14";
          ctx.lineWidth = 1.6;
          ctx.lineJoin = "round";
          ctx.fill();
          ctx.stroke();
          ctx.restore();
        }
        ctx.restore();
      }
      for (const fx of this.fxParticles) {
        const age = now - fx.createdAt;
        const u = Math.max(0, Math.min(1, age / fx.lifetime));
        ctx.save();
        if (fx.kind === "bang") {
          const s = fx.size * (0.55 + 0.65 * Math.min(1, u / 0.35));
          const alpha = u < 0.45 ? 1 : Math.max(0, 1 - (u - 0.45) / 0.55);
          ctx.globalAlpha = alpha;
          ctx.translate(fx.x, fx.y);
          ctx.beginPath();
          for (let i = 0; i < 16; i++) {
            const a = i / 16 * Math.PI * 2;
            const rad = i % 2 === 0 ? s : s * 0.46;
            if (i === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
            else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
          }
          ctx.closePath();
          ctx.fillStyle = "#fbfaf3";
          ctx.strokeStyle = "#1d1d1b";
          ctx.lineWidth = 2;
          ctx.fill();
          ctx.stroke();
        } else if (fx.kind === "dust") {
          const r = fx.size * (0.65 + 0.85 * u);
          ctx.globalAlpha = 0.85 * (1 - u);
          ctx.fillStyle = "#f4f1e6";
          ctx.strokeStyle = "#b9b4a4";
          ctx.lineWidth = 1.4;
          ctx.beginPath();
          ctx.arc(fx.x, fx.y, r, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        } else if (fx.kind === "z") {
          const swayX = Math.sin(age * 28e-4) * 6.5;
          const sc = 0.72 + u * 0.55;
          const alpha = Math.min(1, u / 0.16) * Math.max(0, Math.min(1, (1 - u) / 0.25));
          ctx.globalAlpha = alpha;
          ctx.translate(fx.x + swayX, fx.y);
          ctx.scale(sc, sc);
          ctx.font = '800 18px "Comic Sans MS", "Segoe UI", system-ui, sans-serif';
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.lineJoin = "round";
          ctx.lineWidth = 4.2;
          ctx.strokeStyle = "#1d1d1b";
          ctx.strokeText("Z", 0, 0);
          ctx.fillStyle = "#fbfaf3";
          ctx.fillText("Z", 0, 0);
        } else if (fx.kind === "heart") {
          const swayX = Math.sin(age * 55e-4) * 5;
          const pop = Math.min(1, u / 0.18);
          const sc = (0.65 + 0.45 * pop) * (1 - u * 0.15);
          const alpha = pop * Math.max(0, Math.min(1, (1 - u) / 0.3));
          ctx.globalAlpha = alpha;
          ctx.translate(fx.x + swayX, fx.y);
          ctx.scale(sc, sc);
          const r = fx.size * 0.55;
          ctx.beginPath();
          ctx.moveTo(0, r * 0.9);
          ctx.bezierCurveTo(-r * 1.45, -r * 0.1, -r * 1.1, -r * 1.35, 0, -r * 0.45);
          ctx.bezierCurveTo(r * 1.1, -r * 1.35, r * 1.45, -r * 0.1, 0, r * 0.9);
          ctx.closePath();
          ctx.fillStyle = "#ffcb52";
          ctx.strokeStyle = "#241f1c";
          ctx.lineWidth = 1.9;
          ctx.lineJoin = "round";
          ctx.fill();
          ctx.stroke();
        } else if (fx.kind === "sparkle") {
          const pop = Math.sin(u * Math.PI);
          const s = fx.size * (0.4 + 0.75 * pop);
          ctx.globalAlpha = Math.max(0, pop);
          ctx.translate(fx.x, fx.y);
          ctx.rotate(u * 0.75);
          ctx.beginPath();
          for (let i = 0; i < 8; i++) {
            const a = i / 8 * Math.PI * 2;
            const rad = i % 2 === 0 ? s : s * 0.28;
            if (i === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
            else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
          }
          ctx.closePath();
          ctx.fillStyle = "#fff5b8";
          ctx.strokeStyle = "#332e22";
          ctx.lineWidth = 1.35;
          ctx.fill();
          ctx.stroke();
        } else if (fx.kind === "sneeze") {
          const sc = 0.55 + u * 0.8;
          ctx.globalAlpha = Math.max(0, (1 - u) * 0.92);
          ctx.translate(fx.x, fx.y);
          ctx.scale(sc, sc);
          ctx.strokeStyle = "#fbfaf3";
          ctx.lineWidth = 3.2;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.arc(0, 0, fx.size * 0.55, 0, Math.PI * 2);
          ctx.stroke();
          ctx.fillStyle = "#e7f5ff";
          ctx.fill();
        } else if (fx.kind === "think") {
          this.renderThinkBubbleCluster(ctx, fx, age, u);
        }
        ctx.restore();
      }
    }
    drawThinkFxParticles(ctx, now) {
      for (const fx of this.fxParticles) {
        if (fx.kind !== "think") continue;
        const age = now - fx.createdAt;
        const u = Math.max(0, Math.min(1, age / fx.lifetime));
        ctx.save();
        this.renderThinkBubbleCluster(ctx, fx, age, u);
        ctx.restore();
      }
    }
    renderThinkBubbleCluster(ctx, fx, age, u) {
      const swayX = Math.sin(age * 26e-4) * 4.5;
      const pop = Math.min(1, u / 0.22);
      const sc = (0.68 + 0.36 * pop + u * 0.14) * (fx.size / 16);
      const alpha = Math.min(1, u / 0.18) * Math.max(0, Math.min(1, (1 - u) / 0.32));
      ctx.globalAlpha *= alpha;
      ctx.translate(fx.x + swayX, fx.y);
      ctx.scale(sc, sc);
      const dots = [
        [-8.5, 7.5, 2.7],
        [-1.8, 0.8, 4.2],
        [7.2, -7.2, 6.2]
      ];
      for (const [cx, cy, r] of dots) {
        const grad = ctx.createRadialGradient(cx - r * 0.3, cy - r * 0.3, r * 0.12, cx, cy, r);
        grad.addColorStop(0, "#ffffff");
        grad.addColorStop(0.55, "#f6f2ff");
        grad.addColorStop(1, "#dcd3fc");
        ctx.beginPath();
        ctx.arc(cx, cy, r, 0, Math.PI * 2);
        ctx.fillStyle = grad;
        ctx.fill();
        ctx.lineWidth = 1.65;
        ctx.strokeStyle = "#242038";
        ctx.stroke();
        ctx.beginPath();
        ctx.arc(cx - r * 0.28, cy - r * 0.28, Math.max(0.75, r * 0.22), 0, Math.PI * 2);
        ctx.fillStyle = "rgba(255, 255, 255, 0.92)";
        ctx.fill();
      }
    }
    drawTail(ctx) {
      var _a;
      if ((_a = this.customSkin) == null ? void 0 : _a.tailHidden) {
        this.liveTailCurvePts = [];
        return;
      }
      const now = performance.now();
      const act = this.idleAct;
      const actU = act ? Math.max(0, Math.min(1, (now - act.t0) / act.dur)) : 0;
      const tailFlick = act && act.kind === "tail" ? Math.sin(actU * Math.PI * 2) * 7.5 : 0;
      const curiousTwitch = this.curiousAmount > 0.05 ? Math.sin(this.elapsed * 14.5) * 4.2 * Math.min(1, this.curiousAmount) : 0;
      const swayAmp = (1.4 + this.typingEnergy * 2.2) * (1 - this.sleepAmount * 0.85);
      const gentleDrift = Math.sin(this.tailDriftPhase) * swayAmp;
      const hipRight = this.spinePoint(0.84, 0);
      const isBuiltinRagdoll = !this.customSkin && this.catBreed === "ragdoll";
      const isPlumeTail = this.customSkin ? this.customSkin.tailStyle === "plume" : isBuiltinRagdoll;
      const startX = hipRight.x + (isBuiltinRagdoll ? 48 : isPlumeTail ? 52 : 56);
      const startY = hipRight.y + (isBuiltinRagdoll ? 10 : isPlumeTail ? 4 : -2) + this.sleepAmount * 14;
      let restCp1X = startX + (isBuiltinRagdoll ? 38 : isPlumeTail ? 30 : 34);
      let restCp1Y = startY + (isBuiltinRagdoll ? -4 : isPlumeTail ? 14 : 4) + gentleDrift * 0.25;
      let restCp2X = startX + (isBuiltinRagdoll ? 70 : isPlumeTail ? 62 : 38);
      let restCp2Y = startY + (isBuiltinRagdoll ? 6 : isPlumeTail ? 10 : -34) + gentleDrift * 0.45;
      let restEndX = startX + (isBuiltinRagdoll ? 52 : isPlumeTail ? 74 : 70) + gentleDrift * 0.35 + tailFlick * 0.4;
      let restEndY = startY + (isBuiltinRagdoll ? 28 : isPlumeTail ? -22 : -35) + gentleDrift + tailFlick + curiousTwitch;
      if (this.sleepAmount > 0.01) {
        const sl = this.sleepAmount;
        const slCp1X = startX + 42;
        const slCp1Y = startY + 14;
        const slCp2X = startX + 54;
        const slCp2Y = startY + 28;
        const slEndX = startX + 26;
        const slEndY = startY + 26;
        restCp1X += (slCp1X - restCp1X) * sl;
        restCp1Y += (slCp1Y - restCp1Y) * sl;
        restCp2X += (slCp2X - restCp2X) * sl;
        restCp2Y += (slCp2Y - restCp2Y) * sl;
        restEndX += (slEndX - restEndX) * sl;
        restEndY += (slEndY - restEndY) * sl;
      }
      if (this.stretchAmount > 0.01) {
        const st = this.stretchAmount;
        const quiver = Math.sin(this.elapsed * 20) * 3.2 * st;
        restCp1X += (startX + 24 - restCp1X) * st;
        restCp1Y += (startY - 26 - restCp1Y) * st;
        restCp2X += (startX + 44 - restCp2X) * st;
        restCp2Y += (startY - 76 - restCp2Y) * st;
        restEndX += (startX + 26 + quiver - restEndX) * st;
        restEndY += (startY - 82 - restEndY) * st;
      }
      if (this.scruffAmount > 0.01) {
        const sc = Math.min(1, this.scruffAmount);
        const sw = this.scruffSwing * 36;
        restCp1X += (startX + 22 + sw * 0.4 - restCp1X) * sc;
        restCp1Y += (startY + 20 - restCp1Y) * sc;
        restCp2X += (startX + 28 + sw * 0.8 - restCp2X) * sc;
        restCp2Y += (startY + 42 - restCp2Y) * sc;
        restEndX += (startX + 18 + sw - restEndX) * sc;
        restEndY += (startY + 52 - restEndY) * sc;
      }
      if (this.tailRecoil > 0.01) {
        const tr = Math.min(1, this.tailRecoil);
        restCp1X += (startX + 14 - restCp1X) * tr;
        restCp1Y += (startY + 12 - restCp1Y) * tr;
        restCp2X += (startX + 18 - restCp2X) * tr;
        restCp2Y += (startY + 22 - restCp2Y) * tr;
        restEndX += (startX - 4 - restEndX) * tr;
        restEndY += (startY + 18 - restEndY) * tr;
      }
      const r = Math.max(0, Math.min(1, this.catTail.reach));
      const smoothR = r * r * (3 - 2 * r);
      const thumpBlend = this.crossAmount * (1 - smoothR);
      if (thumpBlend > 0.01) {
        const lift = this.thumpLift;
        const lash = this.thumpLash;
        const maxEdge = this.logicalW - 18;
        const thCp1X = Math.min(maxEdge, startX + 36);
        const thCp1Y = startY + 14 - lift * 16;
        const thCp2X = Math.min(maxEdge, startX + 64 - lift * 10);
        const thCp2Y = startY + 24 - lift * 52;
        const thEndX = Math.min(maxEdge, startX + 78 - lift * 16 + lash * 6);
        const thEndY = startY + 30 - lift * 76;
        restCp1X += (thCp1X - restCp1X) * thumpBlend;
        restCp1Y += (thCp1Y - restCp1Y) * thumpBlend;
        restCp2X += (thCp2X - restCp2X) * thumpBlend;
        restCp2Y += (thCp2Y - restCp2Y) * thumpBlend;
        restEndX += (thEndX - restEndX) * thumpBlend;
        restEndY += (thEndY - restEndY) * thumpBlend;
      }
      const patEndX = this.catTail.tipX;
      const patEndY = this.catTail.tipY - this.catTail.hover - 2;
      const maxEdgeX = this.logicalW - 14;
      const crossLeft = this.tailCrossLeft;
      const isGpFrontTrigger = this.gamepadActive && patEndY > this.kbCenterY + 18;
      const isGpFaceDpad = this.gamepadActive && !isGpFrontTrigger;
      const nearCp1X = Math.min(maxEdgeX, Math.max(startX + (isGpFaceDpad ? 56 : 44), patEndX + 32));
      const nearCp1Y = isGpFaceDpad ? startY + 26 : startY - 12 - this.catTail.hover * 0.35;
      const nearCp2X = Math.min(maxEdgeX, Math.max(startX + (isGpFaceDpad ? 62 : 54), patEndX + 44));
      const nearCp2Y = isGpFaceDpad ? patEndY + 26 : Math.min(startY + 24, (startY + patEndY) * 0.5 - 30 - this.catTail.hover * 0.55);
      const farCp1X = Math.min(maxEdgeX, startX + 56);
      const farCp1Y = startY + 36 - this.catTail.hover * 0.25;
      const farCp2X = (startX + patEndX) * 0.5 + 24;
      const farCp2Y = isGpFrontTrigger ? Math.max(patEndY + 16, this.kbCenterY + 42) : Math.max(this.kbCenterY - this.kbHeight * 0.34, patEndY - 22 - this.catTail.hover * 0.45);
      const patCp1X = nearCp1X + (farCp1X - nearCp1X) * crossLeft;
      const patCp1Y = nearCp1Y + (farCp1Y - nearCp1Y) * crossLeft;
      const patCp2X = nearCp2X + (farCp2X - nearCp2X) * crossLeft;
      const patCp2Y = nearCp2Y + (farCp2Y - nearCp2Y) * crossLeft;
      const cp1X = restCp1X + (patCp1X - restCp1X) * smoothR;
      const cp1Y = restCp1Y + (patCp1Y - restCp1Y) * smoothR;
      const cp2X = restCp2X + (patCp2X - restCp2X) * smoothR;
      const cp2Y = restCp2Y + (patCp2Y - restCp2Y) * smoothR;
      const endX = restEndX + (patEndX - restEndX) * smoothR;
      const endY = restEndY + (patEndY - restEndY) * smoothR;
      const tipAngle = Math.atan2(endY - cp2Y, endX - cp2X);
      const tipSquash = this.catTail.impactSquash * smoothR;
      this.liveTailCurvePts = [];
      for (const u of [0.22, 0.36, 0.5, 0.64, 0.78, 0.9, 1]) {
        const m = 1 - u;
        this.liveTailCurvePts.push({
          x: m * m * m * startX + 3 * m * m * u * cp1X + 3 * m * u * u * cp2X + u * u * u * endX,
          y: m * m * m * startY + 3 * m * m * u * cp1Y + 3 * m * u * u * cp2Y + u * u * u * endY
        });
      }
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      if (smoothR > 0.35) {
        const prox = Math.max(0, 1 - this.catTail.hover / 28);
        const shadowA = smoothR * prox * 0.34;
        if (shadowA > 0.02) {
          ctx.fillStyle = `rgba(18, 22, 32, ${shadowA.toFixed(3)})`;
          ctx.beginPath();
          ctx.ellipse(
            this.catTail.tipX,
            this.catTail.tipY + 3.5,
            12.5 + tipSquash * 3.5,
            6.2 + tipSquash * 1.4,
            0,
            0,
            Math.PI * 2
          );
          ctx.fill();
        }
      }
      if (this.customSkin) {
        const s = this.customSkin;
        if (s.tailStyle === "plume") {
          this.drawPlumeTail2D(
            ctx,
            startX,
            startY,
            cp1X,
            cp1Y,
            cp2X,
            cp2Y,
            endX,
            endY,
            s.tailColor,
            s.tailTipColor,
            s.outlineColor,
            tipSquash,
            s.tailStripes ? s.tailTipColor || s.stripeColor : null,
            s.tailGradient ? s.furColor : null,
            s.tailCalicoBands ? { dark: s.calicoPatchColor || "#3c3634", orange: s.maskColor || "#ea9446" } : null
          );
          ctx.restore();
          return;
        }
        const tailW = s.tailFluffy ? 20 : 16;
        if (s.outlineColor) {
          if (!this.chromaKeyBg && !this.isMacDesktop) {
            ctx.shadowColor = "rgba(30, 32, 40, 0.22)";
            ctx.shadowBlur = 0;
            ctx.shadowOffsetY = 1.5;
          }
          ctx.strokeStyle = s.outlineColor;
          ctx.lineWidth = tailW + 3.4;
          ctx.beginPath();
          ctx.moveTo(startX, startY);
          ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
          ctx.stroke();
          if (!this.isMacDesktop) {
            ctx.shadowBlur = 0;
            ctx.shadowOffsetY = 0;
          }
        } else if (!this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(18, 17, 18, 0.42)";
          ctx.shadowBlur = 0;
        }
        const calicoDarkBand = s.calicoPatchColor || "#3c3634";
        const calicoOrangeBand = s.maskColor || "#ea9446";
        const tabbyRingColor = s.tailTipColor || s.stripeColor || s.tailColor;
        const tailGrad = ctx.createLinearGradient(startX, startY, endX, endY);
        if (s.tailCalicoBands) {
          tailGrad.addColorStop(0, calicoDarkBand);
          tailGrad.addColorStop(0.18, calicoDarkBand);
          tailGrad.addColorStop(0.22, calicoOrangeBand);
          tailGrad.addColorStop(0.5, calicoOrangeBand);
          tailGrad.addColorStop(0.54, calicoDarkBand);
          tailGrad.addColorStop(1, calicoDarkBand);
        } else if (s.tailStripes) {
          tailGrad.addColorStop(0, s.tailColor);
          tailGrad.addColorStop(0.86, s.tailColor);
          tailGrad.addColorStop(0.91, tabbyRingColor);
          tailGrad.addColorStop(1, tabbyRingColor);
        } else if (s.tailGradient) {
          if (s.tailColor.toLowerCase() === s.tailTipColor.toLowerCase()) {
            tailGrad.addColorStop(0, s.furColor);
            tailGrad.addColorStop(0.36, s.tailColor);
            tailGrad.addColorStop(1, s.tailTipColor);
          } else {
            tailGrad.addColorStop(0, s.tailColor);
            tailGrad.addColorStop(0.18, s.tailColor);
            tailGrad.addColorStop(0.86, s.tailTipColor);
            tailGrad.addColorStop(1, s.tailTipColor);
          }
        } else if (s.tailColor.toLowerCase() !== s.tailTipColor.toLowerCase()) {
          tailGrad.addColorStop(0, s.tailColor);
          tailGrad.addColorStop(0.72, s.tailColor);
          tailGrad.addColorStop(0.88, s.tailTipColor);
          tailGrad.addColorStop(1, s.tailTipColor);
        } else {
          tailGrad.addColorStop(0, s.tailColor);
          tailGrad.addColorStop(1, s.tailColor);
        }
        ctx.strokeStyle = tailGrad;
        ctx.lineWidth = tailW;
        ctx.beginPath();
        ctx.moveTo(startX, startY);
        ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
        ctx.stroke();
        const resolvedTipCapColor = s.tailCalicoBands ? calicoDarkBand : s.tailStripes ? tabbyRingColor : s.tailTipColor;
        if (s.tailFluffy) {
          ctx.fillStyle = resolvedTipCapColor;
          ctx.beginPath();
          ctx.ellipse(
            endX + Math.cos(tipAngle) * 1.2,
            endY + Math.sin(tipAngle) * 1.2,
            11.8 * (1 + tipSquash * 0.14),
            10.2 * (1 - tipSquash * 0.1),
            tipAngle,
            0,
            Math.PI * 2
          );
          ctx.fill();
        } else if (tipSquash > 0.05) {
          ctx.fillStyle = resolvedTipCapColor;
          ctx.beginPath();
          ctx.ellipse(
            endX,
            endY,
            tailW * 0.54 * (1 + tipSquash * 0.16),
            tailW * 0.5 * (1 - tipSquash * 0.12),
            tipAngle,
            0,
            Math.PI * 2
          );
          ctx.fill();
        }
        if (s.tailStripes && tabbyRingColor) {
          ctx.strokeStyle = tabbyRingColor;
          ctx.lineWidth = 3.2;
          if (!this.isMacDesktop) {
            ctx.shadowBlur = 0;
          }
          for (const t2 of [0.24, 0.44, 0.64, 0.82]) {
            const mt = 1 - t2;
            const bx = mt * mt * mt * startX + 3 * mt * mt * t2 * cp1X + 3 * mt * t2 * t2 * cp2X + t2 * t2 * t2 * endX;
            const by = mt * mt * mt * startY + 3 * mt * mt * t2 * cp1Y + 3 * mt * t2 * t2 * cp2Y + t2 * t2 * t2 * endY;
            const tx = 3 * mt * mt * (cp1X - startX) + 6 * mt * t2 * (cp2X - cp1X) + 3 * t2 * t2 * (endX - cp2X);
            const ty = 3 * mt * mt * (cp1Y - startY) + 6 * mt * t2 * (cp2Y - cp1Y) + 3 * t2 * t2 * (endY - cp2Y);
            const tLen = Math.max(1, Math.hypot(tx, ty));
            const nx = -ty / tLen * (tailW * 0.42);
            const ny = tx / tLen * (tailW * 0.42);
            ctx.beginPath();
            ctx.moveTo(bx - nx, by - ny);
            ctx.lineTo(bx + nx, by + ny);
            ctx.stroke();
          }
        }
        ctx.restore();
        return;
      }
      if (this.catBreed === "ragdoll") {
        this.drawPlumeTail2D(
          ctx,
          startX,
          startY,
          cp1X,
          cp1Y,
          cp2X,
          cp2Y,
          endX,
          endY,
          "#948276",
          "#8c7b6f",
          null,
          tipSquash,
          null
        );
      } else {
        ctx.strokeStyle = "#141314";
        ctx.lineWidth = 16;
        ctx.beginPath();
        ctx.moveTo(startX, startY);
        ctx.bezierCurveTo(cp1X, cp1Y, cp2X, cp2Y, endX, endY);
        ctx.stroke();
        if (tipSquash > 0.05) {
          ctx.fillStyle = "#141314";
          ctx.beginPath();
          ctx.ellipse(
            endX,
            endY,
            8.8 * (1 + tipSquash * 0.16),
            8 * (1 - tipSquash * 0.12),
            tipAngle,
            0,
            Math.PI * 2
          );
          ctx.fill();
        }
      }
      ctx.restore();
    }
    drawPlumeTail2D(ctx, startX, startY, cp1X, cp1Y, cp2X, cp2Y, endX, endY, tailColor, tailTipColor, outlineColor, tipSquash, tabbyColor, rootColor = null, calicoBands = null) {
      const smooth01 = (e0, e1, x) => {
        const tt = Math.max(0, Math.min(1, (x - e0) / (e1 - e0)));
        return tt * tt * (3 - 2 * tt);
      };
      const steps = 20;
      const upperPts = [];
      const lowerPts = [];
      const centers = [];
      const normals = [];
      const radii = [];
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        const m = 1 - u;
        const bx = m * m * m * startX + 3 * m * m * u * cp1X + 3 * m * u * u * cp2X + u * u * u * endX;
        const by = m * m * m * startY + 3 * m * m * u * cp1Y + 3 * m * u * u * cp2Y + u * u * u * endY;
        const tx = 3 * m * m * (cp1X - startX) + 6 * m * u * (cp2X - cp1X) + 3 * u * u * (endX - cp2X);
        const ty = 3 * m * m * (cp1Y - startY) + 6 * m * u * (cp2Y - cp1Y) + 3 * u * u * (endY - cp2Y);
        const len = Math.max(1e-3, Math.hypot(tx, ty));
        const nx = -ty / len;
        const ny = tx / len;
        const swell = smooth01(0, 0.58, u);
        const tipRound = 1 - 0.14 * smooth01(0.78, 1, u);
        const wave = 1 + 0.03 * Math.sin(u * Math.PI * 6) * smooth01(0.25, 0.55, u);
        const rad = (8 + (16.4 - 8) * swell) * tipRound * wave * (1 + (u > 0.72 ? tipSquash * 0.12 : 0));
        centers.push({ x: bx, y: by });
        normals.push({ x: nx, y: ny });
        radii.push(rad);
        upperPts.push({ x: bx + nx * rad, y: by + ny * rad });
        lowerPts.push({ x: bx - nx * rad, y: by - ny * rad });
      }
      const lastC = centers[steps];
      const prevC = centers[steps - 1];
      const tipAng = Math.atan2(lastC.y - prevC.y, lastC.x - prevC.x);
      const tipRad = radii[steps];
      const tracePlumePath = () => {
        ctx.beginPath();
        ctx.moveTo(upperPts[0].x, upperPts[0].y);
        for (let i = 1; i <= steps; i++) {
          ctx.lineTo(upperPts[i].x, upperPts[i].y);
        }
        const capSteps = 8;
        for (let k = 1; k < capSteps; k++) {
          const a = tipAng + Math.PI * 0.5 - k / capSteps * Math.PI;
          ctx.lineTo(lastC.x + Math.cos(a) * tipRad * 1.06, lastC.y + Math.sin(a) * tipRad * 1.06);
        }
        for (let i = steps; i >= 0; i--) {
          ctx.lineTo(lowerPts[i].x, lowerPts[i].y);
        }
        ctx.closePath();
      };
      const tailGrad = ctx.createLinearGradient(startX, startY, endX, endY);
      if (calicoBands) {
        tailGrad.addColorStop(0, calicoBands.dark);
        tailGrad.addColorStop(0.18, calicoBands.dark);
        tailGrad.addColorStop(0.22, calicoBands.orange);
        tailGrad.addColorStop(0.5, calicoBands.orange);
        tailGrad.addColorStop(0.54, calicoBands.dark);
        tailGrad.addColorStop(1, calicoBands.dark);
      } else if (tabbyColor) {
        tailGrad.addColorStop(0, tailColor);
        tailGrad.addColorStop(0.86, tailColor);
        tailGrad.addColorStop(0.91, tabbyColor);
        tailGrad.addColorStop(1, tabbyColor);
      } else if (rootColor) {
        if (tailColor.toLowerCase() === tailTipColor.toLowerCase()) {
          tailGrad.addColorStop(0, rootColor);
          tailGrad.addColorStop(0.36, tailColor);
          tailGrad.addColorStop(1, tailTipColor);
        } else {
          tailGrad.addColorStop(0, tailColor);
          tailGrad.addColorStop(0.18, tailColor);
          tailGrad.addColorStop(0.86, tailTipColor);
          tailGrad.addColorStop(1, tailTipColor);
        }
      } else if (tailColor.toLowerCase() !== tailTipColor.toLowerCase()) {
        tailGrad.addColorStop(0, tailColor);
        tailGrad.addColorStop(0.72, tailColor);
        tailGrad.addColorStop(0.88, tailTipColor);
        tailGrad.addColorStop(1, tailTipColor);
      } else {
        tailGrad.addColorStop(0, tailColor);
        tailGrad.addColorStop(1, tailColor);
      }
      tracePlumePath();
      ctx.fillStyle = tailGrad;
      ctx.fill();
      ctx.save();
      ctx.clip();
      if (outlineColor) {
        ctx.strokeStyle = "rgba(248, 242, 234, 0.24)";
        ctx.lineWidth = 4.2;
        ctx.beginPath();
        for (let i = 1; i <= steps; i++) {
          const px = centers[i].x - normals[i].x * radii[i] * 0.42;
          const py = centers[i].y - normals[i].y * radii[i] * 0.42;
          if (i === 1) ctx.moveTo(px, py);
          else ctx.lineTo(px, py);
        }
        ctx.stroke();
      }
      if (tabbyColor) {
        ctx.strokeStyle = tabbyColor;
        ctx.lineWidth = 3.4;
        for (const idx of [5, 9, 13, 16]) {
          const c = centers[idx];
          const n = normals[idx];
          const rr = radii[idx] * 0.96;
          ctx.beginPath();
          ctx.moveTo(c.x - n.x * rr, c.y - n.y * rr);
          ctx.lineTo(c.x + n.x * rr, c.y + n.y * rr);
          ctx.stroke();
        }
      }
      ctx.restore();
      if (outlineColor) {
        tracePlumePath();
        ctx.strokeStyle = outlineColor;
        ctx.lineWidth = 1.9;
        ctx.lineJoin = "round";
        ctx.stroke();
      }
    }
    traceYuumiBodyPath2D(ctx, leftPts, rightPts, crownPt, basePt, hcx, hcy, purrShift, neckSp, hwScale, chubby, jawSq, isOval) {
      const crownCos = Math.cos(this.headTilt);
      const crownSin = Math.sin(this.headTilt);
      const shoulderInset = 14 * (1 - jawSq * 0.35);
      const shoulderLift = 6 * (1 - jawSq * 0.3) + (isOval ? 3 : 0);
      const crownArch = -2 + jawSq * 1.4 - (isOval ? 4 : 0);
      const hPt = (lx, ly) => ({
        x: hcx + lx * crownCos - ly * crownSin,
        y: hcy + lx * crownSin + ly * crownCos
      });
      const nAng = this.headTilt * 0.22;
      const nCos = Math.cos(nAng);
      const nSin = Math.sin(nAng);
      const jAng = this.headTilt * 0.58;
      const jCos = Math.cos(jAng);
      const jSin = Math.sin(jAng);
      const nx0 = neckSp.x + purrShift;
      const ny0 = neckSp.y;
      const nPt = (lx, ly) => ({
        x: nx0 + lx * nCos - ly * nSin,
        y: ny0 + lx * nSin + ly * nCos
      });
      const jPt = (lx, ly) => ({
        x: nx0 + lx * jCos - ly * jSin,
        y: ny0 + lx * jSin + ly * jCos
      });
      const nw = 0.5 * chubby + 0.5 * hwScale;
      ctx.beginPath();
      ctx.moveTo(
        leftPts[0].x + shoulderInset * crownCos + shoulderLift * crownSin,
        leftPts[0].y + shoulderInset * crownSin - shoulderLift * crownCos
      );
      ctx.quadraticCurveTo(
        crownPt.x,
        crownPt.y + crownArch,
        rightPts[0].x - shoulderInset * crownCos + shoulderLift * crownSin,
        rightPts[0].y - shoulderInset * crownSin - shoulderLift * crownCos
      );
      ctx.lineTo(rightPts[0].x, rightPts[0].y);
      ctx.quadraticCurveTo(
        rightPts[0].x,
        rightPts[0].y,
        (rightPts[0].x + rightPts[1].x) * 0.5,
        (rightPts[0].y + rightPts[1].y) * 0.5
      );
      ctx.lineTo(rightPts[1].x, rightPts[1].y);
      const rC1Cp = hPt(64 * hwScale, -1);
      const rC1Tip = hPt(70 * hwScale, 5.5);
      const rC1ValCp = hPt(66 * hwScale, 9);
      const rC1Val = hPt(61 * hwScale, 11);
      const rC2Cp = hPt(68 * hwScale, 13.8);
      const rC2Tip = hPt(67 * hwScale, 17.5);
      const rNeckInCp = hPt(59 * hwScale, 21.5);
      const rNeckJn = jPt(53 * nw, -6.5);
      const rNF1OutCp = nPt(57.5 * nw, 1.5);
      const rNF1Tip = nPt(69 * nw, 6.2);
      const rNF1ValCp = nPt(63.5 * nw, 9.6);
      const rNF1Val = nPt(58.5 * nw, 11.8);
      const rNF2OutCp = nPt(65 * nw, 14);
      const rNF2Tip = nPt(64.5 * nw, 17.2);
      const rNF2InCp = nPt(58.5 * nw, 20.8);
      const rTorsoJoin = {
        x: (rightPts[4].x + rightPts[5].x) * 0.5,
        y: (rightPts[4].y + rightPts[5].y) * 0.5
      };
      ctx.quadraticCurveTo(rC1Cp.x, rC1Cp.y, rC1Tip.x, rC1Tip.y);
      ctx.quadraticCurveTo(rC1ValCp.x, rC1ValCp.y, rC1Val.x, rC1Val.y);
      ctx.quadraticCurveTo(rC2Cp.x, rC2Cp.y, rC2Tip.x, rC2Tip.y);
      ctx.quadraticCurveTo(rNeckInCp.x, rNeckInCp.y, rNeckJn.x, rNeckJn.y);
      ctx.quadraticCurveTo(rNF1OutCp.x, rNF1OutCp.y, rNF1Tip.x, rNF1Tip.y);
      ctx.quadraticCurveTo(rNF1ValCp.x, rNF1ValCp.y, rNF1Val.x, rNF1Val.y);
      ctx.quadraticCurveTo(rNF2OutCp.x, rNF2OutCp.y, rNF2Tip.x, rNF2Tip.y);
      ctx.quadraticCurveTo(rNF2InCp.x, rNF2InCp.y, rTorsoJoin.x, rTorsoJoin.y);
      for (let i = 5; i < rightPts.length - 1; i++) {
        const p0 = rightPts[i];
        const p1 = rightPts[i + 1];
        ctx.quadraticCurveTo(p0.x, p0.y, (p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5);
      }
      ctx.lineTo(rightPts[rightPts.length - 1].x, rightPts[rightPts.length - 1].y);
      ctx.quadraticCurveTo(
        basePt.x + purrShift,
        basePt.y + 6,
        leftPts[leftPts.length - 1].x,
        leftPts[leftPts.length - 1].y
      );
      for (let i = leftPts.length - 1; i >= 5; i--) {
        const p0 = leftPts[i];
        const p1 = leftPts[i - 1];
        ctx.quadraticCurveTo(p0.x, p0.y, (p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5);
      }
      const lNF2InCp = nPt(-58.5 * nw, 20.8);
      const lNF2Tip = nPt(-64.5 * nw, 17.2);
      const lNF2OutCp = nPt(-65 * nw, 14);
      const lNF1Val = nPt(-58.5 * nw, 11.8);
      const lNF1ValCp = nPt(-63.5 * nw, 9.6);
      const lNF1Tip = nPt(-69 * nw, 6.2);
      const lNF1OutCp = nPt(-57.5 * nw, 1.5);
      const lNeckJn = jPt(-53 * nw, -6.5);
      const lNeckInCp = hPt(-59 * hwScale, 21.5);
      const lC2Tip = hPt(-67 * hwScale, 17.5);
      const lC2Cp = hPt(-68 * hwScale, 13.8);
      const lC1Val = hPt(-61 * hwScale, 11);
      const lC1ValCp = hPt(-66 * hwScale, 9);
      const lC1Tip = hPt(-70 * hwScale, 5.5);
      const lC1Cp = hPt(-64 * hwScale, -1);
      ctx.quadraticCurveTo(lNF2InCp.x, lNF2InCp.y, lNF2Tip.x, lNF2Tip.y);
      ctx.quadraticCurveTo(lNF2OutCp.x, lNF2OutCp.y, lNF1Val.x, lNF1Val.y);
      ctx.quadraticCurveTo(lNF1ValCp.x, lNF1ValCp.y, lNF1Tip.x, lNF1Tip.y);
      ctx.quadraticCurveTo(lNF1OutCp.x, lNF1OutCp.y, lNeckJn.x, lNeckJn.y);
      ctx.quadraticCurveTo(lNeckInCp.x, lNeckInCp.y, lC2Tip.x, lC2Tip.y);
      ctx.quadraticCurveTo(lC2Cp.x, lC2Cp.y, lC1Val.x, lC1Val.y);
      ctx.quadraticCurveTo(lC1ValCp.x, lC1ValCp.y, lC1Tip.x, lC1Tip.y);
      ctx.quadraticCurveTo(lC1Cp.x, lC1Cp.y, leftPts[1].x, leftPts[1].y);
      ctx.quadraticCurveTo(
        leftPts[1].x,
        leftPts[1].y,
        (leftPts[1].x + leftPts[0].x) * 0.5,
        (leftPts[1].y + leftPts[0].y) * 0.5
      );
      ctx.lineTo(leftPts[0].x, leftPts[0].y);
      ctx.closePath();
    }
    drawYuumiChinShadow2D(ctx, hcx, hcy, hwScale, isDark) {
      ctx.save();
      ctx.translate(hcx, hcy);
      ctx.rotate(this.headTilt);
      const chinTurnX = Math.max(-7, Math.min(7, this.faceTurnX * 0.42));
      ctx.beginPath();
      ctx.moveTo(chinTurnX - 42 * hwScale, 28.5);
      ctx.quadraticCurveTo(chinTurnX, 42.5, chinTurnX + 42 * hwScale, 28.5);
      ctx.quadraticCurveTo(chinTurnX, 36.8, chinTurnX - 42 * hwScale, 28.5);
      ctx.closePath();
      ctx.fillStyle = isDark ? "rgba(255, 255, 255, 0.08)" : "rgba(168, 154, 140, 0.22)";
      ctx.fill();
      ctx.restore();
    }
    evalYuumiEyelinerNormY(ox) {
      if (ox <= 0.92) {
        return {
          y: 0.78 + 0.18 * ox - 0.68 * ox * ox,
          slope: 0.18 - 1.36 * ox
        };
      }
      const wt = Math.max(0, Math.min(1, (ox - 0.92) / 0.38));
      const wt2 = wt * wt;
      const wt3 = wt2 * wt;
      const y = (2 * wt3 - 3 * wt2 + 1) * 0.3701 + (wt3 - 2 * wt2 + wt) * -0.4071 + (-2 * wt3 + 3 * wt2) * 0.25 + (wt3 - wt2) * 0.05;
      const dyDwt = (6 * wt2 - 6 * wt) * 0.3701 + (3 * wt2 - 4 * wt + 1) * -0.4071 + (-6 * wt2 + 6 * wt) * 0.25 + (3 * wt2 - 2 * wt) * 0.05;
      return { y, slope: dyDwt / 0.38 };
    }
    applyYuumiEyelinerClip2D(ctx, rx, openRy, side) {
      const samples = 22;
      ctx.beginPath();
      for (let i = 0; i <= samples; i++) {
        const ox = -1.06 + i / samples * 2.12;
        const arch = 0.78 + 0.18 * ox - 0.68 * ox * ox;
        const px = side * ox * rx;
        const py = -arch * openRy;
        if (i === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.lineTo(side * 1.06 * rx, openRy + 5);
      ctx.lineTo(side * -1.06 * rx, openRy + 5);
      ctx.closePath();
      ctx.clip();
    }
    strokeYuumiEyeliner2D(ctx, rx, openRy, side, lashCol) {
      const smooth01 = (e0, e1, x) => {
        const tt = Math.max(0, Math.min(1, (x - e0) / (e1 - e0)));
        return tt * tt * (3 - 2 * tt);
      };
      const steps = 28;
      const topPts = [];
      const botPts = [];
      for (let i = 0; i <= steps; i++) {
        const ox = -1 + i / steps * 2.3;
        const wt = Math.max(0, Math.min(1, (ox - 0.92) / 0.38));
        const { y: curveY, slope } = this.evalYuumiEyelinerNormY(ox);
        const centerY = curveY + 0.025 * (1 - 0.65 * wt);
        const halfW = ox <= 0.92 ? 0.028 + (0.088 - 0.028) * smooth01(-1, 0.45, ox) : 0.088 + (0.012 - 0.088) * Math.pow(wt, 0.85);
        const cx = side * ox * rx;
        const cy = -centerY * openRy;
        const dtx = side * rx;
        const dty = -slope * openRy;
        const tLen = Math.max(1e-3, Math.hypot(dtx, dty));
        let nx = -dty / tLen;
        let ny = dtx / tLen;
        if (ny > 0) {
          nx = -nx;
          ny = -ny;
        }
        const thickPx = halfW * openRy;
        topPts.push({ x: cx + nx * thickPx, y: cy + ny * thickPx });
        botPts.push({ x: cx - nx * thickPx, y: cy - ny * thickPx });
      }
      ctx.save();
      ctx.fillStyle = lashCol;
      ctx.beginPath();
      ctx.moveTo(topPts[0].x, topPts[0].y);
      for (let i = 1; i <= steps; i++) ctx.lineTo(topPts[i].x, topPts[i].y);
      for (let i = steps; i >= 0; i--) ctx.lineTo(botPts[i].x, botPts[i].y);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
    }
    drawNightLamp2D(ctx, peekP) {
      const pres = this.nightLampPresence * Math.max(0, 1 - peekP * 4.5);
      if (pres <= 5e-3) return;
      const breathe = 0.96 + 0.04 * Math.sin(this.nightLampPhase);
      const glow = Math.min(1.05, pres * this.nightLampLitAmount * breathe);
      const baseX = Math.max(40, this.mouseBaseX - 2);
      const baseY = this.mouseBaseY + 52;
      const popScale = (0.86 + 0.14 * pres) * 0.72;
      const popRise = (1 - pres) * 5;
      ctx.save();
      ctx.globalAlpha = Math.min(1, pres * 1.15);
      ctx.translate(baseX, baseY + popRise);
      ctx.scale(popScale, popScale);
      if (glow > 0.01) {
        const poolGrad = ctx.createRadialGradient(26, 2, 4, 26, 2, 112);
        poolGrad.addColorStop(0, `rgba(255, 204, 118, ${(0.28 * glow).toFixed(3)})`);
        poolGrad.addColorStop(0.45, `rgba(255, 174, 78, ${(0.12 * glow).toFixed(3)})`);
        poolGrad.addColorStop(1, "rgba(255, 150, 56, 0)");
        ctx.save();
        ctx.scale(1.18, 0.42);
        ctx.fillStyle = poolGrad;
        ctx.beginPath();
        ctx.arc(22, 4, 108, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
        const haloGrad = ctx.createRadialGradient(0, -108, 6, 0, -108, 92);
        haloGrad.addColorStop(0, `rgba(255, 232, 176, ${(0.42 * glow).toFixed(3)})`);
        haloGrad.addColorStop(0.48, `rgba(255, 188, 94, ${(0.18 * glow).toFixed(3)})`);
        haloGrad.addColorStop(1, "rgba(255, 150, 52, 0)");
        ctx.fillStyle = haloGrad;
        ctx.beginPath();
        ctx.arc(0, -108, 92, 0, Math.PI * 2);
        ctx.fill();
      }
      const shGrad = ctx.createRadialGradient(0, 2, 2, 0, 2, 30);
      shGrad.addColorStop(0, "rgba(10, 8, 6, 0.42)");
      shGrad.addColorStop(1, "rgba(10, 8, 6, 0)");
      ctx.save();
      ctx.scale(1, 0.36);
      ctx.fillStyle = shGrad;
      ctx.beginPath();
      ctx.arc(0, 4, 30, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      const baseGrad = ctx.createLinearGradient(-22, 0, 22, 0);
      baseGrad.addColorStop(0, "#2b1d15");
      baseGrad.addColorStop(0.38, "#553a28");
      baseGrad.addColorStop(1, "#221610");
      ctx.fillStyle = baseGrad;
      ctx.beginPath();
      ctx.moveTo(-24, 0);
      ctx.quadraticCurveTo(-24, -6, -18, -8);
      ctx.lineTo(-14, -15);
      ctx.lineTo(14, -15);
      ctx.lineTo(18, -8);
      ctx.quadraticCurveTo(24, -6, 24, 0);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = glow > 0.1 ? "#ecc26c" : "#b8904a";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(-17, -8.5);
      ctx.lineTo(17, -8.5);
      ctx.stroke();
      const brassGrad = ctx.createLinearGradient(-9, 0, 9, 0);
      brassGrad.addColorStop(0, "#6e4e20");
      brassGrad.addColorStop(0.35, glow > 0.1 ? "#f4cf7a" : "#d2a858");
      brassGrad.addColorStop(0.75, "#9d7434");
      brassGrad.addColorStop(1, "#583e18");
      ctx.fillStyle = brassGrad;
      ctx.beginPath();
      ctx.moveTo(-7, -15);
      ctx.bezierCurveTo(-4, -24, -10, -34, -9, -46);
      ctx.bezierCurveTo(-8, -56, -4, -60, -3.5, -86);
      ctx.lineTo(3.5, -86);
      ctx.bezierCurveTo(4, -60, 8, -56, 9, -46);
      ctx.bezierCurveTo(10, -34, 4, -24, 7, -15);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = glow > 0.1 ? "#f6d482" : "#c99f50";
      ctx.beginPath();
      ctx.ellipse(0, -58, 6.2, 2.5, 0, 0, Math.PI * 2);
      ctx.fill();
      const chainLen = 34 + this.lampPullDrop * 20;
      const swing = this.lampChainSwing + this.lampPullDrop * 0.14;
      ctx.save();
      ctx.translate(20, -86);
      ctx.rotate(-swing);
      ctx.strokeStyle = glow > 0.1 ? "#f2cc74" : "#be964c";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(0, chainLen);
      ctx.stroke();
      ctx.fillStyle = glow > 0.1 ? "#fae096" : "#cfa65a";
      for (let i = 1; i <= 5; i++) {
        ctx.beginPath();
        ctx.arc(0, chainLen * i / 6, 1.55, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.beginPath();
      ctx.ellipse(0, chainLen + 5, 3.6, 5.2, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.save();
      ctx.translate(0, -86);
      ctx.rotate(this.lampShadeNod + this.lampPullDrop * 0.045);
      if (glow > 0.01) {
        const coneGrad = ctx.createLinearGradient(0, 0, 0, 82);
        coneGrad.addColorStop(0, `rgba(255, 214, 130, ${(0.24 * glow).toFixed(3)})`);
        coneGrad.addColorStop(0.65, `rgba(255, 186, 88, ${(0.08 * glow).toFixed(3)})`);
        coneGrad.addColorStop(1, "rgba(255, 170, 68, 0)");
        ctx.fillStyle = coneGrad;
        ctx.beginPath();
        ctx.moveTo(-32, 0);
        ctx.lineTo(32, 0);
        ctx.lineTo(58, 82);
        ctx.lineTo(-58, 82);
        ctx.closePath();
        ctx.fill();
      }
      const shadeGrad = ctx.createLinearGradient(0, -48, 0, 2);
      if (glow > 0.05) {
        shadeGrad.addColorStop(0, `rgb(${Math.round(188 + 50 * glow)}, ${Math.round(150 + 38 * glow)}, ${Math.round(115 - 20 * glow)})`);
        shadeGrad.addColorStop(0.55, `rgb(${Math.round(210 + 45 * glow)}, ${Math.round(185 + 52 * glow)}, ${Math.round(148 + 18 * glow)})`);
        shadeGrad.addColorStop(1, `rgb(${Math.round(205 + 50 * glow)}, ${Math.round(182 + 46 * glow)}, ${Math.round(140 + 20 * glow)})`);
      } else {
        shadeGrad.addColorStop(0, "#afa391");
        shadeGrad.addColorStop(0.55, "#ccc1ae");
        shadeGrad.addColorStop(1, "#beb29e");
      }
      ctx.fillStyle = shadeGrad;
      ctx.beginPath();
      ctx.moveTo(-17, -46);
      ctx.lineTo(17, -46);
      ctx.quadraticCurveTo(28, -22, 34, 0);
      ctx.quadraticCurveTo(0, 4, -34, 0);
      ctx.quadraticCurveTo(-28, -22, -17, -46);
      ctx.closePath();
      ctx.fill();
      ctx.strokeStyle = glow > 0.1 ? "rgba(182, 108, 34, 0.24)" : "rgba(92, 80, 66, 0.22)";
      ctx.lineWidth = 1.1;
      for (let i = -3; i <= 3; i++) {
        const f = i / 4;
        ctx.beginPath();
        ctx.moveTo(f * 16, -45);
        ctx.lineTo(f * 32, 1);
        ctx.stroke();
      }
      ctx.strokeStyle = glow > 0.1 ? "#f3cb74" : "#b88f46";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(-34, 0);
      ctx.quadraticCurveTo(0, 4, 34, 0);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-17, -46);
      ctx.lineTo(17, -46);
      ctx.stroke();
      ctx.fillStyle = glow > 0.1 ? "#f4ce78" : "#c0964a";
      ctx.beginPath();
      ctx.moveTo(-4, -46);
      ctx.lineTo(4, -46);
      ctx.lineTo(2.4, -54);
      ctx.lineTo(0, -60);
      ctx.lineTo(-2.4, -54);
      ctx.closePath();
      ctx.fill();
      ctx.restore();
      ctx.restore();
    }
    drawCatBody(ctx, breath, purrShift) {
      if (this.customSkin) {
        this.drawCustomCatBody(ctx, this.customSkin, breath, purrShift);
        return;
      }
      const isRagdoll = this.catBreed === "ragdoll";
      const catBlack = "#141314";
      const inkOutline = "#5d5148";
      const leftPts = [];
      const rightPts = [];
      const scruffSlim = Math.min(1, this.scruffAmount) * 0.14;
      const bellySwell = 1 + this.sleepAmount * 0.085 - scruffSlim;
      const headCenter = this.spinePoint(0.24, breath);
      const hcx = headCenter.x + purrShift;
      const hcy = headCenter.y;
      for (const slice of BODY_SLICES) {
        const sp = this.spinePoint(slice.t, breath);
        let mult = slice.t > 0.45 ? bellySwell : 1;
        if (isRagdoll) {
          const yuumiHw = 1.01;
          if (slice.t <= 0.14) mult = yuumiHw * 0.98;
          else if (slice.t <= 0.24) mult = yuumiHw * 1.03;
          else if (slice.t <= 0.33) mult = yuumiHw * 1.08;
          else if (slice.t <= 0.4) mult = yuumiHw * 1.02;
          else if (slice.t <= 0.5) mult *= 1.05;
        }
        const hw = slice.hw * mult;
        if (slice.t <= 0.38) {
          const tiltW = slice.t <= 0.3 ? 1 : (0.42 - slice.t) / 0.12;
          const ang = this.headTilt * tiltW;
          const cosA = Math.cos(ang);
          const sinA = Math.sin(ang);
          const relY = sp.y - hcy;
          const lx0 = sp.x + purrShift - hw - hcx;
          const rx0 = sp.x + purrShift + hw - hcx;
          leftPts.push({
            x: hcx + lx0 * cosA - relY * sinA,
            y: hcy + lx0 * sinA + relY * cosA
          });
          rightPts.push({
            x: hcx + rx0 * cosA - relY * sinA,
            y: hcy + rx0 * sinA + relY * cosA
          });
        } else {
          leftPts.push({ x: sp.x + purrShift - hw, y: sp.y });
          rightPts.push({ x: sp.x + purrShift + hw, y: sp.y });
        }
      }
      const crownRelY = this.spinePoint(0.11, breath).y - hcy;
      const crownPt = {
        x: hcx - crownRelY * Math.sin(this.headTilt),
        y: hcy + crownRelY * Math.cos(this.headTilt)
      };
      const basePt = this.spinePoint(1, breath);
      ctx.save();
      if (isRagdoll && !this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = "rgba(26, 30, 40, 0.24)";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 2;
      }
      ctx.fillStyle = isRagdoll ? "#f6f0e8" : catBlack;
      ctx.strokeStyle = inkOutline;
      ctx.lineWidth = 1.9;
      const scruffFootDrop = Math.min(1, this.scruffAmount) * 12;
      const scruffFootSway = Math.min(1, this.scruffAmount) * this.scruffSwing * 14;
      const scruffFootRot = Math.min(1, this.scruffAmount) * this.scruffSwing * 0.24;
      const scruffFootScaleX = 1 - Math.min(1, this.scruffAmount) * 0.14;
      const scruffFootScaleY = 1 + Math.min(1, this.scruffAmount) * 0.24;
      for (const [fx, fy, rx, ry] of [
        [basePt.x - 42 + scruffFootSway, basePt.y - 3 + scruffFootDrop, 15.5 * scruffFootScaleX, 11.8 * scruffFootScaleY],
        [basePt.x + 34 + scruffFootSway, basePt.y - 1 + scruffFootDrop, 15.5 * scruffFootScaleX, 11.8 * scruffFootScaleY]
      ]) {
        ctx.beginPath();
        ctx.ellipse(fx, fy, rx, ry, scruffFootRot, 0, Math.PI * 2);
        ctx.fill();
        if (isRagdoll) {
          ctx.save();
          if (!this.isMacDesktop) {
            ctx.shadowBlur = 0;
            ctx.shadowOffsetY = 0;
          }
          ctx.translate(fx, fy);
          ctx.rotate(scruffFootRot);
          ctx.strokeStyle = "#a39285";
          ctx.lineWidth = 1.55;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-4.2, 0.5);
          ctx.quadraticCurveTo(-5, 5.2, -3.6, 8.8);
          ctx.moveTo(3.8, 0.5);
          ctx.quadraticCurveTo(4.6, 5.2, 3.2, 8.8);
          ctx.stroke();
          ctx.restore();
        }
      }
      const nowEar = performance.now();
      const earAct = this.idleAct;
      const earActU = earAct && earAct.kind === "ear" ? Math.max(0, Math.min(1, (nowEar - earAct.t0) / earAct.dur)) : 0;
      const lFlick = earAct && earAct.kind === "ear" && earAct.side === -1 ? Math.sin(earActU * Math.PI * 3) * 0.24 * (1 - earActU) : 0;
      const rFlick = earAct && earAct.kind === "ear" && earAct.side === 1 ? Math.sin(earActU * Math.PI * 3) * 0.24 * (1 - earActU) : 0;
      const lTwitch = Math.sin(this.earTwitchLeft * Math.PI) * 0.12 + lFlick + this.groomEarPressLeft * 0.44;
      const rTwitch = Math.sin(this.earTwitchRight * Math.PI) * 0.12 + rFlick + this.groomEarPressRight * 0.44;
      const earPerk = this.earPerkSpring.x;
      const airplaneDrop = Math.max(0, -earPerk) * 11;
      const airplaneSpread = Math.max(0, -earPerk) * 6;
      const neckSpBody = this.spinePoint(0.4, breath);
      const traceBodyPath = () => {
        if (isRagdoll) {
          this.traceYuumiBodyPath2D(
            ctx,
            leftPts,
            rightPts,
            crownPt,
            basePt,
            hcx,
            hcy,
            purrShift,
            neckSpBody,
            1.01,
            1,
            0,
            false
          );
          return;
        }
        ctx.beginPath();
        const crownCos = Math.cos(this.headTilt);
        const crownSin = Math.sin(this.headTilt);
        ctx.moveTo(leftPts[0].x + 14 * crownCos + 6 * crownSin, leftPts[0].y + 14 * crownSin - 6 * crownCos);
        ctx.quadraticCurveTo(crownPt.x, crownPt.y - 2, rightPts[0].x - 14 * crownCos + 6 * crownSin, rightPts[0].y - 14 * crownSin - 6 * crownCos);
        ctx.lineTo(rightPts[0].x, rightPts[0].y);
        for (let i = 0; i < rightPts.length - 1; i++) {
          const p0 = rightPts[i];
          const p1 = rightPts[i + 1];
          const mx = (p0.x + p1.x) * 0.5;
          const my = (p0.y + p1.y) * 0.5;
          ctx.quadraticCurveTo(p0.x, p0.y, mx, my);
        }
        const lastR = rightPts[rightPts.length - 1];
        ctx.lineTo(lastR.x, lastR.y);
        const lastL = leftPts[leftPts.length - 1];
        ctx.quadraticCurveTo(basePt.x + purrShift, basePt.y + 6, lastL.x, lastL.y);
        for (let i = leftPts.length - 1; i > 0; i--) {
          const p0 = leftPts[i];
          const p1 = leftPts[i - 1];
          const mx = (p0.x + p1.x) * 0.5;
          const my = (p0.y + p1.y) * 0.5;
          ctx.quadraticCurveTo(p0.x, p0.y, mx, my);
        }
        ctx.lineTo(leftPts[0].x, leftPts[0].y);
        ctx.closePath();
      };
      traceBodyPath();
      if (isRagdoll) {
        const furGrad = ctx.createLinearGradient(hcx, hcy - 40, basePt.x, basePt.y);
        furGrad.addColorStop(0, "#f8f3ec");
        furGrad.addColorStop(0.65, "#f5efe6");
        furGrad.addColorStop(1, "#f2eae0");
        ctx.fillStyle = furGrad;
        ctx.fill();
        ctx.save();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 0;
        }
        ctx.clip();
        ctx.save();
        ctx.translate(hcx, hcy);
        ctx.rotate(this.headTilt);
        const maskShift = this.faceTurnX * 0.72;
        ctx.fillStyle = "#9a897d";
        ctx.beginPath();
        ctx.moveTo(maskShift - 44, -14);
        ctx.bezierCurveTo(maskShift - 40, -30, maskShift - 18, -32, maskShift, -32);
        ctx.bezierCurveTo(maskShift + 18, -32, maskShift + 40, -30, maskShift + 44, -14);
        ctx.bezierCurveTo(maskShift + 52, 0, maskShift + 46, 15, maskShift + 30, 16);
        ctx.quadraticCurveTo(maskShift + 17, 16, maskShift + 12, 3);
        ctx.quadraticCurveTo(maskShift + 7, -11, maskShift, -11);
        ctx.quadraticCurveTo(maskShift - 7, -11, maskShift - 12, 3);
        ctx.quadraticCurveTo(maskShift - 17, 16, maskShift - 30, 16);
        ctx.bezierCurveTo(maskShift - 46, 15, maskShift - 52, 0, maskShift - 44, -14);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
        ctx.restore();
        this.drawYuumiChinShadow2D(ctx, hcx, hcy, 1.01, false);
      } else {
        ctx.fillStyle = catBlack;
        ctx.fill();
      }
      ctx.save();
      ctx.translate(hcx, hcy);
      ctx.rotate(this.headTilt);
      const drawOneEar = (sideSign, twitch) => {
        ctx.save();
        ctx.translate(sideSign * (33 + airplaneSpread) + this.faceTurnX * 0.18, -28 + airplaneDrop);
        ctx.rotate(sideSign * (0.08 - earPerk + twitch));
        if (isRagdoll) {
          const ragEarGrad = ctx.createLinearGradient(sideSign * 4, -26, sideSign * -6, 16.5);
          ragEarGrad.addColorStop(0, "#968579");
          ragEarGrad.addColorStop(0.58, "#968579");
          ragEarGrad.addColorStop(0.78, "rgba(150, 133, 121, 0.50)");
          ragEarGrad.addColorStop(0.95, "rgba(150, 133, 121, 0.0)");
          ctx.fillStyle = ragEarGrad;
          ctx.beginPath();
          ctx.moveTo(sideSign * 20, 20);
          ctx.bezierCurveTo(sideSign * 20, -9, sideSign * 13, -27, sideSign * 2.5, -26);
          ctx.bezierCurveTo(sideSign * -9, -23, sideSign * -17, -7, sideSign * -21, 10);
          ctx.closePath();
          ctx.fill();
          const innerGrad = ctx.createLinearGradient(sideSign * 1.5, -14, sideSign * -2, 10.5);
          innerGrad.addColorStop(0, "#f4c0c7");
          innerGrad.addColorStop(0.62, "#f4c0c7");
          innerGrad.addColorStop(0.84, "rgba(244, 192, 199, 0.45)");
          innerGrad.addColorStop(1, "rgba(244, 192, 199, 0.0)");
          ctx.fillStyle = innerGrad;
          ctx.beginPath();
          ctx.moveTo(sideSign * 11, 10.5);
          ctx.bezierCurveTo(sideSign * 10.5, -2.5, sideSign * 7, -14, sideSign * 1.5, -13);
          ctx.bezierCurveTo(sideSign * -4.5, -11.5, sideSign * -9, -1, sideSign * -10.5, 9);
          ctx.closePath();
          ctx.fill();
        } else {
          ctx.fillStyle = catBlack;
          ctx.beginPath();
          ctx.moveTo(sideSign * 19, 20);
          ctx.bezierCurveTo(sideSign * 19, -8, sideSign * 12, -23, sideSign * 3, -21);
          ctx.bezierCurveTo(sideSign * -8, -18, sideSign * -16, -6, sideSign * -21, 8);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();
      };
      this.drawHeadphonesBack(ctx);
      drawOneEar(-1, lTwitch);
      drawOneEar(1, rTwitch);
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      const wShift = this.faceTurnX * 0.72;
      const blushBoost = Math.max(this.squintAmount, this.chinAmount * 1.15, this.kneadAmount * 0.85, this.treatBlissAmt * 1.25);
      if (isRagdoll) {
        if (blushBoost > 0.12) {
          ctx.fillStyle = `rgba(244, 146, 166, ${(0.44 * Math.min(1.25, blushBoost)).toFixed(3)})`;
          ctx.beginPath();
          ctx.ellipse(wShift - 30, 13, 8.5, 4.6, -0.08, 0, Math.PI * 2);
          ctx.ellipse(wShift + 30, 13, 8.5, 4.6, 0.08, 0, Math.PI * 2);
          ctx.fill();
        }
        const mouthOpen = Math.max(this.yawnAmount, this.tailYowlAmount);
        const treatSniffY = this.treatPhase === "approach" ? Math.sin(this.treatSniffPhase) * 1.1 : this.treatPhase === "licking" ? Math.sin(this.treatLickPhase) * 0.8 : 0;
        const noseWiggleY = -1.4 * this.boopCrossEye - 1.3 * Math.max(this.yawnAmount, this.tailYowlAmount * 0.85) + treatSniffY;
        ctx.fillStyle = "#ec6e80";
        ctx.beginPath();
        ctx.moveTo(wShift - 4.4, 11.2 + noseWiggleY);
        ctx.quadraticCurveTo(wShift, 10 + noseWiggleY, wShift + 4.4, 11.2 + noseWiggleY);
        ctx.quadraticCurveTo(wShift + 3.4, 15.6 + noseWiggleY, wShift, 16.2 + noseWiggleY);
        ctx.quadraticCurveTo(wShift - 3.4, 15.6 + noseWiggleY, wShift - 4.4, 11.2 + noseWiggleY);
        ctx.closePath();
        ctx.fill();
        if (mouthOpen < 0.12) {
          ctx.save();
          ctx.globalAlpha = 1 - mouthOpen / 0.12;
          ctx.strokeStyle = "#2b272a";
          ctx.lineWidth = 1.95;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(wShift - 6.2, 18.2);
          ctx.quadraticCurveTo(wShift - 3.1, 21.8, wShift, 17.8);
          ctx.quadraticCurveTo(wShift + 3.1, 21.8, wShift + 6.2, 18.2);
          ctx.stroke();
          ctx.restore();
        }
      } else if (this.chinAmount > 0.2 || this.privacyClose > 0.22 || this.treatBlissAmt > 0.16) {
        const blushAmt = Math.max(this.chinAmount, this.privacyClose * 0.95, this.treatBlissAmt * 1.25);
        const blushY = this.privacyClose > 0.22 ? 17.5 : 14;
        ctx.fillStyle = `rgba(255, 168, 186, ${(0.34 * blushAmt).toFixed(3)})`;
        ctx.beginPath();
        ctx.ellipse(wShift - 30, blushY, 7.8, 4.2, -0.08, 0, Math.PI * 2);
        ctx.ellipse(wShift + 30, blushY, 7.8, 4.2, 0.08, 0, Math.PI * 2);
        ctx.fill();
      }
      this.drawYawnOrLickMouth(ctx, wShift, isRagdoll ? "#473c34" : "#582937");
      ctx.strokeStyle = isRagdoll ? "#2e2a2c" : "rgba(205, 208, 214, 0.54)";
      ctx.lineWidth = isRagdoll ? 1.85 : 1.05;
      ctx.lineCap = "round";
      const leftLen = Math.max(8, (isRagdoll ? 13 : 12) - this.faceTurnX * 0.55);
      const rightLen = Math.max(8, (isRagdoll ? 13 : 12) + this.faceTurnX * 0.55);
      const whiskerCount = isRagdoll ? 2 : 3;
      for (let i = 0; i < whiskerCount; i++) {
        const wy = isRagdoll ? 16.5 + i * 6.2 : 16 + i * 5;
        const slant = isRagdoll ? i === 0 ? -1.4 : 2.2 : 2 + i * 1.1;
        const wxOff = isRagdoll ? 36 : 34;
        ctx.beginPath();
        ctx.moveTo(-wxOff + wShift, wy);
        ctx.lineTo(-wxOff + wShift - leftLen, wy + slant);
        ctx.stroke();
        ctx.beginPath();
        ctx.moveTo(wxOff + wShift, wy);
        ctx.lineTo(wxOff + wShift + rightLen, wy + slant);
        ctx.stroke();
      }
      this.drawEyes(ctx, wShift, -1);
      this.drawHeadphonesFront(ctx);
      ctx.restore();
      ctx.restore();
    }
    getHeadphoneLedColors() {
      const rgbMix = 0.5 + 0.5 * Math.sin(this.elapsed * 2.3 + this.typingEnergy * 2);
      const pulse = 0.88 + 0.12 * Math.sin(this.elapsed * 5.2) + this.typingEnergy * 0.14;
      const t2 = rgbMix * 0.58;
      const r = Math.min(255, Math.round((212 * (1 - t2) + 61 * t2) * pulse));
      const g = Math.min(255, Math.round((245 * (1 - t2) + 242 * t2) * pulse));
      const b = Math.min(255, Math.round((61 * (1 - t2) + 232 * t2) * pulse));
      return {
        ring: `rgb(${r}, ${g}, ${b})`,
        glow: `rgba(${r}, ${g}, ${b}, 0.58)`,
        mic: `rgba(82, 247, 212, ${(0.82 + 0.18 * Math.sin(this.elapsed * 3.8)).toFixed(2)})`
      };
    }
    /** Pass 1 (behind ears): sleek arched padded gaming headband + titanium sliders! */
    drawHeadphonesBack(ctx) {
      const hs = Math.max(0, Math.min(1.18, this.headsetSpring.x));
      if (hs <= 0.015) return;
      const settled = Math.min(1, hs);
      const dropY = -(1 - settled) * 38;
      const sc = 0.86 + 0.14 * settled + Math.max(0, hs - 1) * 0.12;
      ctx.save();
      ctx.globalAlpha = Math.min(1, settled * 1.45);
      ctx.translate(0, dropY);
      ctx.scale(sc, sc);
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      const traceArch = (inset = 0) => {
        ctx.beginPath();
        ctx.moveTo(-64 + inset * 0.7, 4);
        ctx.bezierCurveTo(-66 + inset * 0.7, -34 + inset, -34, -56 + inset, 0, -56 + inset);
        ctx.bezierCurveTo(34, -56 + inset, 66 - inset * 0.7, -34 + inset, 64 - inset * 0.7, 4);
      };
      traceArch(0);
      ctx.strokeStyle = "#6f7e99";
      ctx.lineWidth = 12.2;
      ctx.stroke();
      traceArch(0);
      ctx.strokeStyle = "#242a36";
      ctx.lineWidth = 10;
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-26, -54.2);
      ctx.quadraticCurveTo(0, -58.5, 26, -54.2);
      ctx.strokeStyle = "rgba(216, 228, 248, 0.36)";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(-28, -48.5);
      ctx.quadraticCurveTo(0, -52.5, 28, -48.5);
      ctx.strokeStyle = "#3b4454";
      ctx.lineWidth = 5.4;
      ctx.stroke();
      for (const s of [-1, 1]) {
        ctx.beginPath();
        ctx.moveTo(s * 62.5, -14);
        ctx.lineTo(s * 64, 2);
        ctx.strokeStyle = "#a2afc4";
        ctx.lineWidth = 6.2;
        ctx.stroke();
      }
      ctx.restore();
    }
    /** Pass 2 (in front of cheeks): plush over-ear cups, glowing LED rings & curved boom mic! */
    drawHeadphonesFront(ctx) {
      const hs = Math.max(0, Math.min(1.18, this.headsetSpring.x));
      if (hs <= 0.015) return;
      const settled = Math.min(1, hs);
      const dropY = -(1 - settled) * 38;
      const sc = 0.86 + 0.14 * settled + Math.max(0, hs - 1) * 0.12;
      const led = this.getHeadphoneLedColors();
      const turnShift = this.faceTurnX * 0.25;
      ctx.save();
      ctx.globalAlpha = Math.min(1, settled * 1.45);
      ctx.translate(0, dropY);
      ctx.scale(sc, sc);
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      for (const s of [-1, 1]) {
        ctx.save();
        ctx.translate(s * 60 + turnShift * 0.5, 5);
        ctx.rotate(s * 0.09);
        ctx.fillStyle = "#384050";
        ctx.strokeStyle = "#1b1f29";
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.ellipse(-s * 3.5, 0, 10.5, 19.5, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = this.cachedLinearGradient("headphone:cup", -10, -18, 10, 18, [
          [0, "#363e4f"],
          [0.55, "#242934"],
          [1, "#191d26"]
        ]);
        ctx.strokeStyle = "#8fa0bd";
        ctx.lineWidth = 1.6;
        ctx.beginPath();
        ctx.ellipse(s * 4.2, 0, 10.2, 18.2, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.stroke();
        ctx.save();
        if (!this.isMacDesktop) {
          ctx.shadowColor = led.glow;
          ctx.shadowBlur = 0;
        }
        ctx.strokeStyle = led.ring;
        ctx.lineWidth = 2.4;
        ctx.beginPath();
        ctx.ellipse(s * 6, 0, 5.4, 11.4, 0, 0, Math.PI * 2);
        ctx.stroke();
        ctx.fillStyle = led.ring;
        ctx.beginPath();
        ctx.ellipse(s * 6.4, 0, 1.9, 2.8, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
        ctx.restore();
      }
      const mx0 = -60 + turnShift * 0.5;
      const mxTip = -22 + this.faceTurnX * 0.55;
      ctx.save();
      ctx.lineCap = "round";
      ctx.strokeStyle = "#5c6980";
      ctx.lineWidth = 4.6;
      ctx.beginPath();
      ctx.moveTo(mx0, 14);
      ctx.quadraticCurveTo(mx0 + 6, 29, mxTip, 23);
      ctx.stroke();
      ctx.strokeStyle = "#1f242f";
      ctx.lineWidth = 2.8;
      ctx.beginPath();
      ctx.moveTo(mx0, 14);
      ctx.quadraticCurveTo(mx0 + 6, 29, mxTip, 23);
      ctx.stroke();
      ctx.fillStyle = "#a2afc4";
      ctx.beginPath();
      ctx.arc(mx0, 14, 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#333b4a";
      ctx.strokeStyle = "#73829c";
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.ellipse(mxTip + 2.5, 22.4, 5.6, 3.8, -0.22, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = led.mic;
      if (!this.isMacDesktop) {
        ctx.shadowColor = led.mic;
        ctx.shadowBlur = 0;
      }
      ctx.beginPath();
      ctx.arc(mxTip + 6.2, 21.5, 1.7, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.restore();
    }
    /** Expressive kitten yawn or angry "老吴~" feline "ω"-lipped yowl mouth (both with soft pink tongue & proper cat muzzle!). */
    drawYawnOrLickMouth(ctx, cx, rimColor) {
      const mouthOpen = Math.max(this.yawnAmount, this.tailYowlAmount);
      if (mouthOpen > 0.04) {
        const y = Math.min(1, mouthOpen);
        const isYowl = this.tailYowlAmount > this.yawnAmount;
        ctx.save();
        if (isYowl) {
          const topY2 = 16.8;
          const w2 = (4.4 + y * 5) * this.tailYowlWidth;
          const h2 = 2 + y * 10.6;
          ctx.beginPath();
          ctx.moveTo(cx, topY2 + 1.3);
          ctx.quadraticCurveTo(cx + w2 * 0.52, topY2 - 0.9, cx + w2, topY2 + 1.8);
          ctx.bezierCurveTo(cx + w2 * 1.06, topY2 + h2 * 0.56, cx + w2 * 0.68, topY2 + h2, cx, topY2 + h2);
          ctx.bezierCurveTo(cx - w2 * 0.68, topY2 + h2, cx - w2 * 1.06, topY2 + h2 * 0.56, cx - w2, topY2 + 1.8);
          ctx.quadraticCurveTo(cx - w2 * 0.52, topY2 - 0.9, cx, topY2 + 1.3);
          ctx.closePath();
          ctx.fillStyle = "#632234";
          ctx.fill();
          ctx.save();
          ctx.clip();
          ctx.fillStyle = "#ff8fa8";
          ctx.beginPath();
          ctx.ellipse(cx, topY2 + h2 * 0.86, w2 * 0.72, h2 * 0.42, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = "rgba(165, 52, 82, 0.34)";
          ctx.lineWidth = 0.85;
          ctx.beginPath();
          ctx.moveTo(cx, topY2 + h2 * 0.58);
          ctx.lineTo(cx, topY2 + h2 * 0.95);
          ctx.stroke();
          ctx.restore();
          ctx.strokeStyle = rimColor;
          ctx.lineWidth = 1.25;
          ctx.lineJoin = "round";
          ctx.stroke();
          ctx.restore();
          return;
        }
        const topY = 17.2;
        const w = 4.2 + y * 5.2;
        const h = 2 + y * 11.4;
        ctx.beginPath();
        ctx.moveTo(cx, topY + 1.4);
        ctx.quadraticCurveTo(cx + w * 0.52, topY - 1.1, cx + w, topY + 2);
        ctx.bezierCurveTo(cx + w * 1.12, topY + h * 0.58, cx + w * 0.72, topY + h, cx, topY + h);
        ctx.bezierCurveTo(cx - w * 0.72, topY + h, cx - w * 1.12, topY + h * 0.58, cx - w, topY + 2);
        ctx.quadraticCurveTo(cx - w * 0.52, topY - 1.1, cx, topY + 1.4);
        ctx.closePath();
        ctx.fillStyle = "#6d2c3e";
        ctx.fill();
        ctx.save();
        ctx.clip();
        ctx.fillStyle = "#ff9bb3";
        ctx.beginPath();
        ctx.ellipse(cx, topY + h * 0.88, w * 0.78, h * 0.44, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "rgba(180, 62, 92, 0.35)";
        ctx.lineWidth = 0.9;
        ctx.beginPath();
        ctx.moveTo(cx, topY + h * 0.58);
        ctx.lineTo(cx, topY + h * 0.96);
        ctx.stroke();
        ctx.restore();
        ctx.strokeStyle = rimColor;
        ctx.lineWidth = 1.3;
        ctx.lineJoin = "round";
        ctx.stroke();
        ctx.restore();
        return;
      }
      const treatTongueLick = this.treatPhase === "licking" ? 0.5 + 0.5 * Math.sin(this.treatLickPhase) : 0;
      const treatLipSweep = this.treatPhase === "afterglow" ? Math.max(0, Math.sin(this.treatLickPhase)) * 0.72 : 0;
      const treatTongueAmt = Math.max(treatTongueLick * this.treatLickAmt, treatLipSweep);
      if (this.groomLickAmount > 0.08 || treatTongueAmt > 0.08) {
        const useTreat = treatTongueAmt >= this.groomLickAmount;
        const l = Math.min(1, useTreat ? treatTongueAmt : this.groomLickAmount);
        const sweepX = useTreat && this.treatPhase === "afterglow" ? Math.sin(this.treatLickPhase * 0.5) * 4.2 : 0;
        ctx.save();
        ctx.fillStyle = "#ff9bb3";
        ctx.strokeStyle = "#6c2a3a";
        ctx.lineWidth = 1.05;
        ctx.beginPath();
        ctx.ellipse(
          cx + sweepX,
          (useTreat ? 19.8 : 19.4) + l * (useTreat ? 4.2 : 2.6),
          (useTreat ? 4.4 : 3.6) * l + 1.1,
          (useTreat ? 5.2 : 4.2) * l + 1,
          sweepX * 0.04,
          0,
          Math.PI * 2
        );
        ctx.fill();
        ctx.stroke();
        ctx.restore();
      }
    }
    /** Draws a crisp spinning Archimedean spiral inside the clipped 2D eye ellipse (蚊香眼 🌀). */
    drawDizzySpiralEye(ctx, rx, openRy, side, strokeColor, dizzyAmt) {
      const turns = 2.25;
      const maxTheta = turns * Math.PI * 2;
      const steps = 44;
      const maxR = 0.86;
      ctx.save();
      ctx.globalAlpha = Math.max(0, Math.min(1, dizzyAmt));
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = Math.max(1.85, Math.min(rx, openRy) * 0.165);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.beginPath();
      for (let i = 0; i <= steps; i++) {
        const u = i / steps;
        const theta = u * maxTheta;
        const angle = side * theta - side * this.dizzyPhase;
        const rad = u * maxR;
        const x = Math.cos(angle) * rad * rx;
        const y = Math.sin(angle) * rad * openRy;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
      const gx = Math.cos(this.dizzyPhase * 0.45 * side) * rx * 0.34;
      const gy = Math.sin(this.dizzyPhase * 0.45 * side) * openRy * 0.34;
      ctx.fillStyle = "rgba(255, 255, 255, 0.56)";
      ctx.beginPath();
      ctx.arc(gx, gy, Math.max(1.5, Math.min(rx, openRy) * 0.14), 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
    drawEyes(ctx, cx, eyeY) {
      const isRagdoll = this.catBreed === "ragdoll";
      const nowEye = performance.now();
      const slowBlinkVal = this.idleAct && this.idleAct.kind === "slowBlink" ? 0.92 * Math.sin(Math.max(0, Math.min(1, (nowEye - this.idleAct.t0) / this.idleAct.dur)) * Math.PI) : 0;
      const blinkVal = Math.max(this.isBlinking ? 1 - Math.abs(this.blinkProgress - 1) : 0, slowBlinkVal);
      const yawnClose = Math.min(1, this.yawnAmount * 1.45);
      const stretchClose = Math.min(1, this.stretchAmount * 1.25);
      const groomClose = Math.min(0.85, this.groomAmount * 0.95);
      const closedness = Math.max(
        blinkVal,
        this.squintAmount * 0.85,
        this.privacyClose,
        this.sleepAmount,
        this.dozeLidClose,
        yawnClose,
        stretchClose,
        groomClose
      );
      const curious = Math.min(1, this.curiousAmount);
      const scruff = Math.min(1, this.scruffAmount);
      const cross = this.crossAmount;
      const eyeXs = isRagdoll ? [cx - 24.5, cx + 24.5] : [cx - 23, cx + 23];
      const rx = (isRagdoll ? 17 : 14.8 + this.typingHunch * 1) * (1 + curious * 0.06 + scruff * 0.09);
      const ry = (isRagdoll ? 17.4 : 13.4 - this.typingHunch * 0.5) * (1 + curious * 0.09 + scruff * 0.13);
      for (let idx = 0; idx < 2; idx++) {
        const ex = eyeXs[idx];
        ctx.save();
        ctx.translate(ex, eyeY);
        if (this.privacyClose > 0.45 || this.sleepAmount > 0.52) {
          ctx.strokeStyle = isRagdoll ? "#212533" : "#d4f044";
          ctx.lineWidth = 2.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-13.5, -0.5);
          ctx.quadraticCurveTo(0, 5.2, 13.5, -0.5);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        const forceOpen = this.boopCrossEye > 0.05 || this.dizzyAmount > 0.05;
        if (!forceOpen && (yawnClose > 0.48 || stretchClose > 0.52)) {
          ctx.strokeStyle = isRagdoll ? "#212533" : "#d4f044";
          ctx.lineWidth = 3;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-12.5, 2);
          ctx.quadraticCurveTo(0, -5.2, 12.5, 2);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        if (!forceOpen && (this.treatBlissAmt > 0.36 || this.chinAmount > 0.36 && blinkVal < 0.3)) {
          ctx.strokeStyle = isRagdoll ? "#212533" : "#d4f044";
          ctx.lineWidth = 2.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-13, 2.6);
          ctx.quadraticCurveTo(0, -4.4, 13, 2.6);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        if (!forceOpen && (this.squintAmount > 0.38 || groomClose > 0.48) && blinkVal < 0.3) {
          if (isRagdoll) {
            ctx.strokeStyle = "rgba(174, 224, 255, 0.72)";
            ctx.lineWidth = 4.4;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(-12.5, 0.2);
            ctx.quadraticCurveTo(0, 2.2, 12.5, 1.8);
            ctx.stroke();
            ctx.strokeStyle = "#212533";
            ctx.lineWidth = 2.7;
            ctx.beginPath();
            ctx.moveTo(-13.5, -0.5);
            ctx.quadraticCurveTo(0, 1.4, 13.5, 1.2);
            ctx.stroke();
          } else {
            ctx.strokeStyle = "#d4f044";
            ctx.lineWidth = 2.9;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(-13.5, -0.5);
            ctx.quadraticCurveTo(0, 1.4, 13.5, 1.2);
            ctx.stroke();
          }
          ctx.restore();
          continue;
        }
        const closednessEff = this.dizzyAmount > 0.05 ? 0 : closedness;
        const openRy = Math.max(1.2, ry * (1 - closednessEff));
        const curiousTilt = (idx === 0 ? -0.1 : 0.1) * (0.25 + this.typingHunch * 0.75) * (1 - scruff * 0.8);
        ctx.rotate(curiousTilt);
        const suspLid = Math.max(this.tailGlanceAmount * 0.45, this.treatImpatientAmt * 0.62);
        const hasGrumpyLid = this.dizzyAmount < 0.2 && (cross > 0.04 || suspLid > 0.04);
        const lidEff = Math.max(cross, suspLid);
        const innerDrop = -openRy + openRy * 0.9 * lidEff;
        const outerDrop = -openRy + openRy * 0.56 * lidEff;
        const leftDrop = idx === 0 ? outerDrop : innerDrop;
        const rightDrop = idx === 0 ? innerDrop : outerDrop;
        const eyeSide = idx === 0 ? -1 : 1;
        const useRagdollEyeliner = isRagdoll && this.dizzyAmount < 0.5 && openRy > 2.6 && !hasGrumpyLid;
        ctx.save();
        if (useRagdollEyeliner) {
          this.applyYuumiEyelinerClip2D(ctx, rx, openRy, eyeSide);
        }
        if (hasGrumpyLid) {
          ctx.beginPath();
          ctx.moveTo(-rx - 4, leftDrop);
          ctx.lineTo(rx + 4, rightDrop);
          ctx.lineTo(rx + 4, openRy + 4);
          ctx.lineTo(-rx - 4, openRy + 4);
          ctx.closePath();
          ctx.clip();
        }
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, openRy, 0, 0, Math.PI * 2);
        if (isRagdoll) {
          const irisGrad = ctx.createLinearGradient(0, -openRy, 0, openRy);
          irisGrad.addColorStop(0, "#3693f6");
          irisGrad.addColorStop(0.55, "#46a0fa");
          irisGrad.addColorStop(1, "#59b0ff");
          ctx.fillStyle = irisGrad;
          ctx.fill();
        } else {
          ctx.fillStyle = "#d4f044";
          ctx.fill();
        }
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, openRy, 0, 0, Math.PI * 2);
        ctx.clip();
        if (openRy > 3.2) {
          const normalAlpha = 1 - this.dizzyAmount;
          if (normalAlpha > 0.02) {
            ctx.save();
            if (normalAlpha < 0.99) ctx.globalAlpha *= normalAlpha;
            const boopShrink = 1 - this.boopCrossEye * 0.26;
            let pupilRx;
            let pupilRy;
            if (isRagdoll) {
              const rP = (12.2 + curious * 1.2 + scruff * 1 + this.typingEnergy * 0.35) * (1 - cross * 0.16) * boopShrink;
              const maxR = Math.max(2.6, Math.min(rx - 1.2, openRy - 1));
              const rCircle = Math.min(maxR, rP);
              pupilRx = rCircle;
              pupilRy = rCircle;
            } else {
              pupilRx = Math.min(
                rx - 2.4,
                (6.2 + curious * 4.2 + scruff * 3.4 + this.typingEnergy * 0.8) * (1 - cross * 0.34) * boopShrink
              );
              pupilRy = Math.min(
                openRy - 1.4,
                (8.8 + curious * 1.9 + scruff * 2.2) * (1 - cross * 0.08) * boopShrink
              );
            }
            const maxTravelX = Math.max(isRagdoll ? 1.8 : 2.6, rx - pupilRx - 1);
            const maxTravelY = Math.max(isRagdoll ? 1.2 : 2.2, openRy - pupilRy - 0.6);
            const crossEyeDir = idx === 0 ? 1 : -1;
            const gazeXEff = this.eyeLookX * (1 - this.boopCrossEye) + crossEyeDir * 1 * this.boopCrossEye;
            const gazeYEff = this.eyeLookY * (1 - this.boopCrossEye) + 0.48 * this.boopCrossEye;
            const px = Math.max(-maxTravelX, Math.min(maxTravelX, gazeXEff * maxTravelX));
            const py = Math.max(-maxTravelY, Math.min(maxTravelY, gazeYEff * maxTravelY));
            ctx.fillStyle = isRagdoll ? "#101624" : "#0e0e10";
            ctx.beginPath();
            ctx.ellipse(px, py, pupilRx, pupilRy, 0, 0, Math.PI * 2);
            ctx.fill();
            const sparkleBoost = Math.max(curious, scruff * 0.75, this.boopCrossEye * 0.65);
            if (isRagdoll || sparkleBoost > 0.25) {
              const ca = isRagdoll ? 0.94 : Math.min(0.92, sparkleBoost * 0.95);
              ctx.fillStyle = `rgba(255, 255, 255, ${ca.toFixed(2)})`;
              ctx.beginPath();
              ctx.arc(
                px - (isRagdoll ? 3.2 : 3.6) - sparkleBoost * 0.8,
                py - (isRagdoll ? 4.2 : 4) - sparkleBoost * 0.5,
                (isRagdoll ? 2.75 : 2.5) + sparkleBoost * 0.7,
                0,
                Math.PI * 2
              );
              ctx.fill();
              if (!isRagdoll) {
                ctx.fillStyle = `rgba(255, 255, 255, ${(ca * 0.76).toFixed(2)})`;
                ctx.beginPath();
                ctx.arc(px + 3.2, py + 3.2, 1.2 + sparkleBoost * 0.4, 0, Math.PI * 2);
                ctx.fill();
              }
            }
            ctx.restore();
          }
          if (this.dizzyAmount > 0.02) {
            this.drawDizzySpiralEye(ctx, rx, openRy, idx === 0 ? -1 : 1, isRagdoll ? "#101624" : "#0e0e10", this.dizzyAmount);
          }
        }
        ctx.restore();
        ctx.restore();
        if (useRagdollEyeliner) {
          this.strokeYuumiEyeliner2D(ctx, rx, openRy, eyeSide, "#1c202a");
        }
        if (hasGrumpyLid && isRagdoll && openRy > 2.2) {
          ctx.save();
          ctx.beginPath();
          ctx.ellipse(0, 0, rx + 0.9, openRy + 0.9, 0, 0, Math.PI * 2);
          ctx.clip();
          ctx.strokeStyle = "rgba(34, 39, 54, 0.88)";
          ctx.lineWidth = 1.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-rx - 2, leftDrop);
          ctx.lineTo(rx + 2, rightDrop);
          ctx.stroke();
          ctx.restore();
        }
        ctx.restore();
      }
    }
    getTablet2DMetrics() {
      const cx = this.keyboardLayout === "108" ? 48 : this.keyboardLayout === "98" ? 46 : 48;
      const cy = this.mouseBaseY + this.deskHopY * 1.35 + 4;
      const w = 68;
      const h = 50;
      const tilt = -0.055;
      const padLeft = -16;
      const padTop = -19;
      const padW = 46;
      const padH = 38;
      const localNibX = padLeft + padW * 0.5 + this.tabletPenX * (padW * 0.39);
      const localNibY = padTop + padH * 0.5 + this.tabletPenY * (padH * 0.37);
      const c = Math.cos(tilt);
      const s = Math.sin(tilt);
      return {
        cx,
        cy,
        w,
        h,
        tilt,
        padLeft,
        padTop,
        padW,
        padH,
        nibX: cx + localNibX * c - localNibY * s,
        nibY: cy + localNibX * s + localNibY * c
      };
    }
    drawDrawingTablet(ctx) {
      const tm = this.getTablet2DMetrics();
      const colors = this.getMouseButtonColors();
      const now = performance.now();
      const lPress = this.mouseLeftPress;
      const rPress = this.mouseRightPress;
      ctx.save();
      ctx.translate(tm.cx, tm.cy);
      ctx.rotate(tm.tilt);
      ctx.fillStyle = "rgba(0, 0, 0, 0.28)";
      this.roundRect(ctx, -tm.w * 0.5 + 1.5, -tm.h * 0.5 + 3.2, tm.w, tm.h, 7);
      ctx.fill();
      ctx.fillStyle = this.cachedLinearGradient(`tablet:body:${tm.h}`, 0, -tm.h * 0.5, 0, tm.h * 0.5, [
        [0, "#2c303b"],
        [1, "#1e212a"]
      ]);
      this.roundRect(ctx, -tm.w * 0.5, -tm.h * 0.5, tm.w, tm.h, 6.5);
      ctx.fill();
      const ledOn = Math.max(lPress, rPress * 0.6) > 0.1;
      ctx.fillStyle = ledOn ? colors.left : "#535b6e";
      this.roundRect(ctx, -tm.w * 0.5 + 4.5, -tm.h * 0.5 + 5, 8.5, 2.6, 1.3);
      ctx.fill();
      for (let i = 0; i < 4; i++) {
        const ky = -13.5 + i * 8.6;
        ctx.fillStyle = "#484f60";
        this.roundRect(ctx, -tm.w * 0.5 + 4.5, ky, 8.5, 6.2, 1.8);
        ctx.fill();
        ctx.strokeStyle = "rgba(18, 20, 26, 0.72)";
        ctx.lineWidth = 0.85;
        ctx.stroke();
      }
      ctx.fillStyle = "#363c4b";
      this.roundRect(ctx, tm.padLeft, tm.padTop, tm.padW, tm.padH, 3.6);
      ctx.fill();
      ctx.save();
      this.roundRect(ctx, tm.padLeft, tm.padTop, tm.padW, tm.padH, 3.6);
      ctx.clip();
      ctx.strokeStyle = "rgba(218, 226, 245, 0.36)";
      ctx.lineWidth = 1.1;
      ctx.lineCap = "round";
      const inset = 3.2;
      const tick = 4.2;
      const x0 = tm.padLeft + inset;
      const y0 = tm.padTop + inset;
      const x1 = tm.padLeft + tm.padW - inset;
      const y1 = tm.padTop + tm.padH - inset;
      for (const [cx, cy, sx, sy] of [
        [x0, y0, 1, 1],
        [x1, y0, -1, 1],
        [x0, y1, 1, -1],
        [x1, y1, -1, -1]
      ]) {
        ctx.beginPath();
        ctx.moveTo(cx + sx * tick, cy);
        ctx.lineTo(cx, cy);
        ctx.lineTo(cx, cy + sy * tick);
        ctx.stroke();
      }
      if (this.tabletStrokes.length > 1) {
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        for (let i = 1; i < this.tabletStrokes.length; i++) {
          const p0 = this.tabletStrokes[i - 1];
          const p1 = this.tabletStrokes[i];
          if (p1.breakLine) continue;
          const alpha = Math.max(0, 1 - (now - p1.at) / 1350);
          if (alpha <= 0.01) continue;
          const sx0 = tm.padLeft + p0.u * tm.padW;
          const sy0 = tm.padTop + p0.v * tm.padH;
          const sx1 = tm.padLeft + p1.u * tm.padW;
          const sy1 = tm.padTop + p1.v * tm.padH;
          ctx.globalAlpha = alpha * 0.38;
          ctx.strokeStyle = colors.left;
          ctx.lineWidth = 3.8;
          ctx.beginPath();
          ctx.moveTo(sx0, sy0);
          ctx.lineTo(sx1, sy1);
          ctx.stroke();
          ctx.globalAlpha = alpha * 0.96;
          ctx.strokeStyle = colors.left;
          ctx.lineWidth = 1.85;
          ctx.beginPath();
          ctx.moveTo(sx0, sy0);
          ctx.lineTo(sx1, sy1);
          ctx.stroke();
        }
        ctx.globalAlpha = 1;
      }
      ctx.restore();
      ctx.strokeStyle = "#15171d";
      ctx.lineWidth = 1.55;
      this.roundRect(ctx, -tm.w * 0.5, -tm.h * 0.5, tm.w, tm.h, 6.5);
      ctx.stroke();
      ctx.restore();
    }
    getGamepad2DAnchor() {
      const baseScale = 1.12;
      const sq = this.gpBounce * 0.048;
      const isDaFeiYu = this.catBreed === "dafeiyu" && !this.animeChibi.isActive();
      const cx = isDaFeiYu ? this.getDafeiyuPivotX() : this.catCenterX;
      const yLift = isDaFeiYu ? 18 : 8;
      return {
        cx,
        cy: this.kbCenterY - yLift + this.deskHopY * 0.45 + sq * 4.5,
        scaleX: baseScale * (1 + sq * 0.32),
        scaleY: baseScale * (1 - sq * 0.65)
      };
    }
    /**
     * Plan A 2D 3-limb coordination solver (1:1 parity with 3D `gamepadLimbTargets`):
     * - Screen-RIGHT paw (`right`, cat's LEFT hand): Left Stick cap / D-Pad arms / LB·LT
     * - Screen-LEFT paw (`left`, cat's RIGHT hand): exact ABXY button(s) / Right Stick cap / RB·RT
     * - Signature 2D Cat Tail (`tail`, 3rd hand!): whips onto LT/LB, RT/RB, D-Pad (when Left Stick busy),
     *   Right Stick (when ABXY busy), or START/BACK!
     */
    computeGamepad2DLimbs() {
      const a = this.getGamepad2DAnchor();
      const toScreen = (px, py) => ({
        x: a.cx - px * a.scaleX,
        y: a.cy - py * a.scaleY
      });
      const btns = this.gpTarget.buttons;
      const lsActive = Math.hypot(this.gpSmLx, this.gpSmLy) > 0.05;
      const rsActive = Math.hypot(this.gpSmRx, this.gpSmRy) > 0.05;
      const dpadBits = btns & (GAMEPAD_BTN.UP | GAMEPAD_BTN.DOWN | GAMEPAD_BTN.LEFT | GAMEPAD_BTN.RIGHT);
      const dpadActive = dpadBits !== 0;
      const abxyBits = btns & (GAMEPAD_BTN.A | GAMEPAD_BTN.B | GAMEPAD_BTN.X | GAMEPAD_BTN.Y);
      const abxyActive = abxyBits !== 0;
      const lbActive = (btns & GAMEPAD_BTN.LB) !== 0;
      const rbActive = (btns & GAMEPAD_BTN.RB) !== 0;
      const ltActive = this.gpSmLt > 0.08;
      const rtActive = this.gpSmRt > 0.08;
      const menuBits = btns & (GAMEPAD_BTN.START | GAMEPAD_BTN.BACK);
      const dpadPt = () => {
        let dx = 0;
        let dy = 0;
        let n = 0;
        if (btns & GAMEPAD_BTN.UP) {
          dy -= 7.2;
          n++;
        }
        if (btns & GAMEPAD_BTN.DOWN) {
          dy += 7.2;
          n++;
        }
        if (btns & GAMEPAD_BTN.LEFT) {
          dx -= 7.2;
          n++;
        }
        if (btns & GAMEPAD_BTN.RIGHT) {
          dx += 7.2;
          n++;
        }
        if (n > 0) {
          dx /= n;
          dy /= n;
        }
        return toScreen(-19 + dx, 13 + dy);
      };
      const abxyPt = () => {
        let dx = 0;
        let dy = 0;
        let n = 0;
        if (btns & GAMEPAD_BTN.A) {
          dy += 10.5;
          n++;
        }
        if (btns & GAMEPAD_BTN.B) {
          dx += 10.5;
          n++;
        }
        if (btns & GAMEPAD_BTN.X) {
          dx -= 10.5;
          n++;
        }
        if (btns & GAMEPAD_BTN.Y) {
          dy -= 10.5;
          n++;
        }
        if (n > 0) {
          dx /= n;
          dy /= n;
        }
        return toScreen(37 + dx, -5 + dy);
      };
      const lsPt = () => toScreen(-37 + this.gpSmLx * 6.8, -5 - this.gpSmLy * 6.8);
      const rsPt = () => toScreen(19 + this.gpSmRx * 6.8, 13 - this.gpSmRy * 6.8);
      let right;
      let rightBusyOnFace = false;
      if (lsActive) {
        right = lsPt();
        rightBusyOnFace = true;
      } else if (dpadActive) {
        const p = dpadPt();
        right = { x: p.x, y: p.y - Math.sin(this.gpTapR * Math.PI) * 7.5 };
        rightBusyOnFace = true;
      } else if (lbActive || ltActive) {
        const aimLt = ltActive && !lbActive;
        const p = toScreen(-38, aimLt ? -40.5 : -34.5);
        right = { x: p.x, y: p.y - Math.sin(this.gpTapR * Math.PI) * 5.5 };
      } else {
        right = toScreen(-44, 14);
      }
      let left;
      let leftBusyOnFace = false;
      if (abxyActive) {
        const p = abxyPt();
        left = { x: p.x, y: p.y - Math.sin(this.gpTapL * Math.PI) * 8.5 };
        leftBusyOnFace = true;
      } else if (rsActive) {
        left = rsPt();
        leftBusyOnFace = true;
      } else if (rbActive || rtActive) {
        const aimRt = rtActive && !rbActive;
        const p = toScreen(38, aimRt ? -40.5 : -34.5);
        left = { x: p.x, y: p.y - Math.sin(this.gpTapL * Math.PI) * 5.5 };
      } else {
        left = toScreen(44, 14);
      }
      let tail = null;
      let tailKey = "";
      if ((ltActive || lbActive) && (rightBusyOnFace || leftBusyOnFace)) {
        tail = toScreen(-38, ltActive ? -40.5 : -34.5);
        tailKey = ltActive ? "LT" : "LB";
      } else if ((rtActive || rbActive) && leftBusyOnFace) {
        tail = toScreen(38, rtActive ? -40.5 : -34.5);
        tailKey = rtActive ? "RT" : "RB";
      } else if (dpadActive && lsActive) {
        tail = dpadPt();
        tailKey = `DPAD_${dpadBits}`;
      } else if (rsActive && abxyActive) {
        tail = rsPt();
        tailKey = "RS";
      } else if (menuBits !== 0) {
        const isStart = (menuBits & GAMEPAD_BTN.START) !== 0;
        tail = toScreen(isStart ? 14 : -14, -11);
        tailKey = isStart ? "START" : "BACK";
      }
      return { left, right, tail, tailKey };
    }
    traceGamepad2DPath(ctx, sx, sy) {
      ctx.beginPath();
      ctx.moveTo(0, -34 * sy);
      ctx.bezierCurveTo(18 * sx, -34 * sy, 31 * sx, -38 * sy, 46 * sx, -35 * sy);
      ctx.bezierCurveTo(60 * sx, -31 * sy, 68 * sx, -16 * sy, 71 * sx, 5 * sy);
      ctx.bezierCurveTo(75 * sx, 25 * sy, 73 * sx, 46 * sy, 59 * sx, 50 * sy);
      ctx.bezierCurveTo(47 * sx, 54 * sy, 39 * sx, 44 * sy, 33 * sx, 29 * sy);
      ctx.bezierCurveTo(27 * sx, 19 * sy, 16 * sx, 18 * sy, 0, 18 * sy);
      ctx.bezierCurveTo(-16 * sx, 18 * sy, -27 * sx, 19 * sy, -33 * sx, 29 * sy);
      ctx.bezierCurveTo(-39 * sx, 44 * sy, -47 * sx, 54 * sy, -59 * sx, 50 * sy);
      ctx.bezierCurveTo(-73 * sx, 46 * sy, -75 * sx, 25 * sy, -71 * sx, 5 * sy);
      ctx.bezierCurveTo(-68 * sx, -16 * sy, -60 * sx, -31 * sy, -46 * sx, -35 * sy);
      ctx.bezierCurveTo(-31 * sx, -38 * sy, -18 * sx, -34 * sy, 0, -34 * sy);
      ctx.closePath();
    }
    drawGamepad2D(ctx, peekP) {
      const anchor = this.getGamepad2DAnchor();
      const colors = this.getMouseButtonColors();
      const accent = colors.left;
      const triggerCol = colors.right;
      ctx.save();
      if (peekP > 0.01) {
        ctx.globalAlpha = Math.max(0, 1 - peekP * 1.35);
        ctx.translate(0, peekP * 54);
      }
      if (!this.chromaKeyBg) {
        ctx.fillStyle = "rgba(0, 0, 0, 0.24)";
        ctx.beginPath();
        ctx.ellipse(anchor.cx, anchor.cy + 44 * anchor.scaleY, 82 * anchor.scaleX, 13 * anchor.scaleY, 0, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.translate(anchor.cx, anchor.cy);
      ctx.scale(anchor.scaleX, anchor.scaleY);
      ctx.rotate(Math.PI);
      const bumperActiveCol = "#22d3ee";
      const triggerActiveCol = "#ff6b2b";
      const drawTrigger = (side, amt) => {
        const active = amt > 0.08;
        ctx.save();
        ctx.translate(side * 38, -41.5 + amt * 4);
        ctx.rotate(side * 0.14);
        ctx.fillStyle = active ? triggerActiveCol : "#202634";
        this.roundRect(ctx, -11.5, -6, 23, 12, 5.2);
        ctx.fill();
        ctx.strokeStyle = active ? "#ffedd5" : "#13161e";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.restore();
      };
      drawTrigger(-1, this.gpSmLt);
      drawTrigger(1, this.gpSmRt);
      const drawBumper = (side, amt) => {
        const active = amt > 0.08;
        ctx.save();
        ctx.translate(side * 38, -35.2 + amt * 3);
        ctx.rotate(side * 0.14);
        ctx.fillStyle = active ? bumperActiveCol : "#343c4e";
        this.roundRect(ctx, -16.5, -5.2, 33, 10.4, 4.8);
        ctx.fill();
        ctx.strokeStyle = active ? "#e0f2fe" : "#141720";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.restore();
      };
      drawBumper(-1, this.gpBtnAnim[4]);
      drawBumper(1, this.gpBtnAnim[5]);
      ctx.fillStyle = "#141822";
      this.roundRect(ctx, -6, -37.2, 12, 3.6, 1.5);
      ctx.fill();
      void triggerCol;
      ctx.save();
      ctx.translate(0, -4.5);
      this.traceGamepad2DPath(ctx, 1, 1);
      ctx.fillStyle = "#232834";
      ctx.fill();
      ctx.strokeStyle = "#13161e";
      ctx.lineWidth = 2;
      ctx.stroke();
      ctx.restore();
      this.traceGamepad2DPath(ctx, 0.965, 0.955);
      ctx.fillStyle = this.cachedLinearGradient("gamepad:face", 0, 48, 0, -36, [
        [0, "#faf9f4"],
        [0.55, "#f2f0e8"],
        [1, "#dedbd0"]
      ]);
      ctx.fill();
      ctx.strokeStyle = "#181c26";
      ctx.lineWidth = 1.85;
      ctx.stroke();
      for (const s of [-1, 1]) {
        ctx.save();
        ctx.translate(s * 57, 23);
        ctx.rotate(s * -0.22);
        ctx.fillStyle = "#2d3240";
        this.roundRect(ctx, -6.5, -15, 13, 30, 6);
        ctx.fill();
        ctx.restore();
      }
      const anyBtn = Math.max(...this.gpBtnAnim);
      ctx.fillStyle = "#252a36";
      ctx.beginPath();
      ctx.arc(0, -11, 6.2, 0, Math.PI * 2);
      ctx.fill();
      const ledGlow = 0.72 + 0.16 * Math.sin(this.gpClock * 3.4) + anyBtn * 0.25;
      ctx.save();
      ctx.globalAlpha = Math.min(1, ledGlow);
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(0, -11, 4.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      const drawMiniBtn = (x, amt) => {
        ctx.fillStyle = amt > 0.08 ? accent : "#343a4b";
        this.roundRect(ctx, x - 4.5, -13 + amt * 1.2, 9, 4.2, 2);
        ctx.fill();
      };
      drawMiniBtn(-14, this.gpBtnAnim[11]);
      drawMiniBtn(14, this.gpBtnAnim[10]);
      const drawStick = (cx, cy, sx, sy) => {
        const mag = Math.min(1, Math.hypot(sx, sy));
        ctx.fillStyle = "#1c202a";
        ctx.beginPath();
        ctx.arc(cx, cy, 13.5, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#9aa4b8";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        const kx = cx + sx * 6.8;
        const ky = cy - sy * 6.8;
        ctx.fillStyle = "rgba(0,0,0,0.34)";
        ctx.beginPath();
        ctx.arc(kx + 1, ky + 2, 10.2, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = "#2c3240";
        ctx.beginPath();
        ctx.arc(kx, ky, 10, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = mag > 0.12 ? accent : "#5a647a";
        ctx.lineWidth = mag > 0.12 ? 2.1 : 1.5;
        ctx.stroke();
        ctx.fillStyle = "#202531";
        ctx.beginPath();
        ctx.arc(kx, ky, 6.2, 0, Math.PI * 2);
        ctx.fill();
      };
      drawStick(-37, -5, this.gpSmLx, this.gpSmLy);
      drawStick(19, 13, this.gpSmRx, this.gpSmRy);
      const dpx = -19;
      const dpy = 13;
      ctx.fillStyle = "#d8d5cb";
      ctx.beginPath();
      ctx.arc(dpx, dpy, 12.8, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#262b38";
      this.roundRect(ctx, dpx - 4.2, dpy - 11.2, 8.4, 22.4, 2.4);
      ctx.fill();
      this.roundRect(ctx, dpx - 11.2, dpy - 4.2, 22.4, 8.4, 2.4);
      ctx.fill();
      const drawDpadGlow = (x, y, w, h, amt) => {
        if (amt <= 0.05) return;
        ctx.save();
        ctx.globalAlpha = Math.min(1, amt * 0.95);
        ctx.fillStyle = accent;
        this.roundRect(ctx, x, y, w, h, 2);
        ctx.fill();
        ctx.restore();
      };
      drawDpadGlow(dpx - 3.6, dpy - 10.6, 7.2, 7.2, this.gpBtnAnim[6]);
      drawDpadGlow(dpx - 3.6, dpy + 3.4, 7.2, 7.2, this.gpBtnAnim[7]);
      drawDpadGlow(dpx - 10.6, dpy - 3.6, 7.2, 7.2, this.gpBtnAnim[8]);
      drawDpadGlow(dpx + 3.4, dpy - 3.6, 7.2, 7.2, this.gpBtnAnim[9]);
      const abx = 37;
      const aby = -5;
      const abxy = [
        { idx: 0, ch: "A", dx: 0, dy: 10.5, bg: "#22c55e", fg: "#ffffff" },
        { idx: 1, ch: "B", dx: 10.5, dy: 0, bg: "#ef4444", fg: "#ffffff" },
        { idx: 2, ch: "X", dx: -10.5, dy: 0, bg: "#3b82f6", fg: "#ffffff" },
        { idx: 3, ch: "Y", dx: 0, dy: -10.5, bg: "#facc15", fg: "#1e222d" }
      ];
      for (const b of abxy) {
        const amt = this.gpBtnAnim[b.idx];
        const bx = abx + b.dx;
        const by = aby + b.dy + amt * 1.4;
        if (amt > 0.08) {
          ctx.save();
          ctx.globalAlpha = amt * 0.55;
          ctx.fillStyle = b.bg;
          ctx.beginPath();
          ctx.arc(bx, by, 7.8, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
        ctx.fillStyle = "#242936";
        ctx.beginPath();
        ctx.arc(bx, by + 0.8, 5.4, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = b.bg;
        ctx.beginPath();
        ctx.arc(bx, by, 4.9, 0, Math.PI * 2);
        ctx.fill();
        ctx.font = '900 6.8px "Segoe UI", system-ui, sans-serif';
        ctx.fillStyle = b.fg;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(b.ch, bx, by + 0.4);
      }
      const drawShoulderCallout = (x, y, label, isTrigger, amt) => {
        if (amt <= 0.08) return;
        const pop = Math.min(1, (amt - 0.08) / 0.25);
        ctx.save();
        ctx.translate(x, y - pop * 3.5);
        ctx.rotate(Math.PI);
        const sc = 0.85 + 0.18 * pop;
        ctx.scale(sc, sc);
        ctx.globalAlpha = pop;
        const pw = isTrigger ? 26 : 24;
        const ph = isTrigger ? 14 : 12.5;
        ctx.fillStyle = isTrigger ? "#7c2d12" : "#0c4a6e";
        this.roundRect(ctx, -pw / 2 - 1.4, -ph / 2 - 1.4, pw + 2.8, ph + 2.8, 6.2);
        ctx.fill();
        ctx.fillStyle = isTrigger ? "#ff6b2b" : "#22d3ee";
        this.roundRect(ctx, -pw / 2, -ph / 2, pw, ph, 5.2);
        ctx.fill();
        ctx.strokeStyle = isTrigger ? "#ffedd5" : "#e0f2fe";
        ctx.lineWidth = 1;
        ctx.stroke();
        ctx.font = '900 7.8px "Segoe UI", system-ui, sans-serif';
        ctx.fillStyle = isTrigger ? "#ffffff" : "#082f49";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(label, 0, isTrigger ? -1.4 : 0.4);
        if (isTrigger) {
          const bw = pw - 6;
          ctx.fillStyle = "rgba(67, 20, 7, 0.72)";
          this.roundRect(ctx, -bw / 2, 3.2, bw, 2.2, 1.1);
          ctx.fill();
          ctx.fillStyle = "#fef08a";
          this.roundRect(ctx, -bw / 2, 3.2, Math.max(2.2, bw * Math.min(1, amt)), 2.2, 1.1);
          ctx.fill();
        }
        ctx.restore();
      };
      const leftBoth = this.gpBtnAnim[4] > 0.08 && this.gpSmLt > 0.08;
      const rightBoth = this.gpBtnAnim[5] > 0.08 && this.gpSmRt > 0.08;
      drawShoulderCallout(-38, leftBoth ? -45 : -53, "LB", false, this.gpBtnAnim[4]);
      drawShoulderCallout(-38, leftBoth ? -60.5 : -55, "LT", true, this.gpSmLt);
      drawShoulderCallout(38, rightBoth ? -45 : -53, "RB", false, this.gpBtnAnim[5]);
      drawShoulderCallout(38, rightBoth ? -60.5 : -55, "RT", true, this.gpSmRt);
      ctx.restore();
    }
    drawTabletStylus(ctx, peekP) {
      const tm = this.getTablet2DMetrics();
      const colors = this.getMouseButtonColors();
      const holding = this.leftPaw.mode === "mouse";
      const press = this.mouseLeftPress;
      const hoverLift = holding ? (1 - press) * 3 : 0;
      ctx.save();
      if (peekP > 0.01) {
        ctx.globalAlpha = Math.max(0, 1 - peekP * 1.35);
        ctx.translate(0, peekP * 54);
      }
      if (holding) {
        ctx.translate(tm.nibX, tm.nibY - hoverLift);
        ctx.rotate(-0.44 - press * 0.08);
      } else {
        ctx.translate(tm.cx + 4, tm.cy + 8);
        ctx.rotate(-1.26);
      }
      ctx.fillStyle = `rgba(0, 0, 0, ${(0.18 + press * 0.16).toFixed(2)})`;
      ctx.beginPath();
      ctx.ellipse(2, 1.5 + hoverLift * 0.5, 4.2, 1.8, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#f2f4f8";
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(-1.3, -3.5);
      ctx.lineTo(1.3, -3.5);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = "#171920";
      ctx.beginPath();
      ctx.moveTo(-1.3, -3.5);
      ctx.lineTo(-3.1, -10.5);
      ctx.lineTo(3.1, -10.5);
      ctx.lineTo(1.3, -3.5);
      ctx.closePath();
      ctx.fill();
      ctx.fillStyle = colors.left;
      ctx.fillRect(-3.2, -12.8, 6.4, 2.4);
      ctx.fillStyle = "#565e73";
      this.roundRect(ctx, -3.3, -41.5, 6.6, 29, 3.1);
      ctx.fill();
      ctx.fillStyle = "rgba(216, 226, 245, 0.34)";
      this.roundRect(ctx, -2, -39.5, 1.5, 25, 0.75);
      ctx.fill();
      ctx.fillStyle = "#252a36";
      ctx.fillRect(-3.3, -23, 6.6, 10.2);
      ctx.fillStyle = "#9aa4bc";
      this.roundRect(ctx, 1.4, -21.5, 1.7, 5.4, 0.85);
      ctx.fill();
      ctx.strokeStyle = "#13151b";
      ctx.lineWidth = 1.15;
      ctx.beginPath();
      ctx.moveTo(0, 0);
      ctx.lineTo(-3.3, -10.5);
      ctx.lineTo(-3.3, -38.5);
      ctx.arc(0, -38.5, 3.3, Math.PI, 0);
      ctx.lineTo(3.3, -10.5);
      ctx.closePath();
      ctx.stroke();
      ctx.restore();
    }
    drawPadClick(ctx) {
      const mark = this.pad.clickMark();
      if (!mark || this.privacyMode) return;
      const p = this.padWorldPoint(mark.point);
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(this.kbTiltRad);
      const flatten = this.padDepth / (this.padWidth * PAD_DEPTH_RATIO);
      ctx.transform(1, 0, this.padShear * flatten, flatten, 0, 0);
      ctx.globalAlpha *= mark.opacity;
      drawClickMark(ctx, 6.8 * mark.scale);
      ctx.restore();
    }
    drawMiniMouse(ctx) {
      if (this.pad.enabled) {
        const down = this.pad.pressed || this.mouseLeftDown || this.mouseRightDown;
        ctx.save();
        ctx.translate(this.mouseBaseX, this.mouseBaseY + this.deskHopY);
        ctx.rotate(this.kbTiltRad);
        const w = this.padWidth;
        const d = this.padDepth;
        const glassY = -d / 2 + 0.4 + this.padTravel;
        ctx.save();
        ctx.transform(1, 0, this.padShear, 1, 0, 0);
        const outline = (inset, drop, radius) => {
          const half = w / 2 - inset;
          const y0 = -d / 2 + inset;
          const y1 = d / 2 - inset;
          this.trapezoidPath(
            ctx,
            half * this.deskWidthScale(this.padCenterY + y0),
            half * this.deskWidthScale(this.padCenterY + y1),
            y0 + drop,
            y1 + drop,
            radius
          );
        };
        ctx.fillStyle = "rgba(37,43,51,.18)";
        outline(0, 2.8, 6.3);
        ctx.fill();
        ctx.fillStyle = this.cachedLinearGradient(
          `pad:metal:${w}:${Math.round(d * 10)}`,
          -w / 2,
          0,
          w / 2,
          d / 2,
          [
            [0, "#c6cbd0"],
            [0.55, "#b2b7bc"],
            [1, "#939aa1"]
          ]
        );
        outline(0, 0, 6.3);
        ctx.fill();
        outline(0.8, this.padTravel - 0.4, 5.7);
        this.fillPathWithLinearGradient(
          ctx,
          0,
          glassY,
          w * 0.22,
          d / 2,
          down ? "pad:glass:1" : "pad:glass:0",
          [
            [0, "#fdfdfc"],
            [1, down ? "#dfe3e5" : "#e9ecee"]
          ]
        );
        ctx.restore();
        ctx.fillStyle = "#167486";
        for (const touch of this.pad.points) {
          const p = this.padOffset(touch);
          ctx.beginPath();
          ctx.ellipse(p.x, p.y, 2.85, 2.85 * d / (w * PAD_DEPTH_RATIO), 0, 0, Math.PI * 2);
          ctx.fill();
        }
        ctx.restore();
        return;
      }
      const mx = this.mouseBaseX + this.mouseOffsetX;
      const my = this.mouseBaseY + this.mouseOffsetY + this.deskHopY * 1.35;
      if (this.isMilkTeaRgbMouse()) {
        this.drawMilkTeaRgbMouse(ctx, mx, my);
        return;
      }
      if (this.mouseStyle === "critter") {
        this.drawCritterMiniMouse(ctx, mx, my);
        return;
      }
      const rx = 18.5;
      const ry = 23;
      const lPress = this.mouseLeftPress;
      const rPress = this.mouseRightPress;
      const mPress = Math.max(this.mouseMiddlePress, this.mouseScrollFlash);
      const colors = this.getMouseButtonColors();
      ctx.save();
      ctx.translate(mx, my);
      ctx.rotate(-0.06);
      ctx.save();
      if (!this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = "rgba(0, 0, 0, 0.28)";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 3.5;
      }
      ctx.fillStyle = "#c8cac4";
      ctx.beginPath();
      ctx.ellipse(0, 1.8, rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.fillStyle = this.cachedLinearGradient("mouse:palm", 0, -ry, 0, 2, [
        [0, "#ecece7"],
        [1, "#f4f4f0"]
      ]);
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.save();
      ctx.beginPath();
      ctx.ellipse(0, 0, rx - 0.5, ry - 0.5, 0, 0, Math.PI * 2);
      ctx.clip();
      const traceSeam = () => {
        ctx.moveTo(-rx - 2, -0.8);
        ctx.quadraticCurveTo(0, 1.8, rx + 2, -0.8);
      };
      ctx.beginPath();
      ctx.moveTo(0, 0.5);
      ctx.quadraticCurveTo(rx * 0.52, 0.4, rx + 2, -0.8);
      ctx.lineTo(rx + 2, ry + 2);
      ctx.lineTo(0, ry + 2);
      ctx.closePath();
      ctx.fillStyle = lPress > 0.08 ? colors.left : "#fafaf7";
      ctx.fill();
      if (lPress > 0.08) {
        ctx.fillStyle = `rgba(18, 22, 28, ${(0.18 * lPress).toFixed(3)})`;
        ctx.fillRect(0, -1, rx + 2, 3.8);
        ctx.fillRect(0, -1, 2.2, ry + 2);
      }
      ctx.beginPath();
      ctx.moveTo(-rx - 2, -0.8);
      ctx.quadraticCurveTo(-rx * 0.52, 0.4, 0, 0.5);
      ctx.lineTo(0, ry + 2);
      ctx.lineTo(-rx - 2, ry + 2);
      ctx.closePath();
      ctx.fillStyle = rPress > 0.08 ? colors.right : "#fafaf7";
      ctx.fill();
      if (rPress > 0.08) {
        ctx.fillStyle = `rgba(18, 22, 28, ${(0.18 * rPress).toFixed(3)})`;
        ctx.fillRect(-rx - 2, -1, rx + 2, 3.8);
        ctx.fillRect(-2.2, -1, 2.2, ry + 2);
      }
      ctx.strokeStyle = "rgba(42, 45, 52, 0.56)";
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      traceSeam();
      ctx.stroke();
      ctx.strokeStyle = "rgba(42, 45, 52, 0.66)";
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      ctx.moveTo(0, 0.6);
      ctx.lineTo(0, ry + 1);
      ctx.stroke();
      ctx.fillStyle = "#2d2f36";
      this.roundRect(ctx, -2.5, 4.2, 5, 9.4, 2.5);
      ctx.fill();
      ctx.fillStyle = mPress > 0.12 ? colors.middle : "#6b6f78";
      this.roundRect(ctx, -1.7, 5 + this.mouseMiddlePress * 0.8, 3.4, 7.6, 1.7);
      ctx.fill();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.45)";
      ctx.lineWidth = 0.8;
      ctx.beginPath();
      ctx.moveTo(-1, 8.8 + this.mouseMiddlePress * 0.8);
      ctx.lineTo(1, 8.8 + this.mouseMiddlePress * 0.8);
      ctx.stroke();
      ctx.font = '800 7.6px "Segoe UI", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = lPress > 0.12 ? "#14161a" : "rgba(72, 76, 86, 0.56)";
      ctx.fillText("L", 7.4, 14 + lPress * 0.9);
      ctx.fillStyle = rPress > 0.12 ? "#ffffff" : "rgba(72, 76, 86, 0.56)";
      ctx.fillText("R", -7.4, 14 + rPress * 0.9);
      ctx.restore();
      ctx.strokeStyle = "#2b2d34";
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }
    drawMilkTeaRgbMouse(ctx, mx, my) {
      const rx = 19.6;
      const ry = 24.8;
      const lPress = this.mouseLeftPress;
      const rPress = this.mouseRightPress;
      const mPress = Math.max(this.mouseMiddlePress, this.mouseScrollFlash);
      const anyAct = Math.max(lPress, rPress, mPress);
      ctx.save();
      ctx.translate(mx, my);
      ctx.rotate(-0.06);
      ctx.save();
      if (!this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = "rgba(72, 52, 36, 0.28)";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 3.2;
      }
      ctx.fillStyle = "rgba(214, 196, 172, 0.88)";
      this.roundRect(ctx, -rx, -ry + 1.8, rx * 2, ry * 2, rx * 0.88);
      ctx.fill();
      ctx.restore();
      const shellGrad = ctx.createLinearGradient(-rx, -ry, rx, ry);
      shellGrad.addColorStop(0, "rgba(247, 237, 223, 0.94)");
      shellGrad.addColorStop(0.5, "rgba(239, 224, 203, 0.92)");
      shellGrad.addColorStop(1, "rgba(229, 211, 187, 0.95)");
      ctx.fillStyle = shellGrad;
      this.roundRect(ctx, -rx, -ry, rx * 2, ry * 2, rx * 0.88);
      ctx.fill();
      ctx.fillStyle = "rgba(252, 245, 236, 0.65)";
      this.roundRect(ctx, -rx + 2.3, -ry + 2.3, (rx - 2.3) * 2, (ry - 2.3) * 2, (rx - 2.3) * 0.84);
      ctx.fill();
      const ringCx = 0;
      const ringCy = -8.6;
      const outerR = 12.6;
      const innerR = 6.9;
      const haloGrad = ctx.createRadialGradient(ringCx, ringCy, innerR * 0.8, ringCx, ringCy, outerR + 3.2);
      haloGrad.addColorStop(0, `rgba(255, 198, 226, ${(0.28 + anyAct * 0.16).toFixed(2)})`);
      haloGrad.addColorStop(0.65, `rgba(146, 222, 255, ${(0.22 + anyAct * 0.14).toFixed(2)})`);
      haloGrad.addColorStop(1, "rgba(255, 220, 190, 0)");
      ctx.fillStyle = haloGrad;
      ctx.beginPath();
      ctx.arc(ringCx, ringCy, outerR + 3.2, 0, Math.PI * 2);
      ctx.fill();
      const segCount = 16;
      const stepAng = Math.PI * 2 / segCount;
      const rotBase = this.foundationRgbPhase * 0.7;
      for (let i = 0; i < segCount; i++) {
        const a0 = rotBase + i * stepAng + 0.04;
        const a1 = rotBase + (i + 1) * stepAng - 0.04;
        const hue = (i / segCount * 360 + this.foundationRgbPhase * 55) % 360;
        ctx.fillStyle = `hsla(${hue.toFixed(1)}, 94%, ${anyAct > 0.1 ? 74 : 70}%, 0.94)`;
        ctx.beginPath();
        ctx.arc(ringCx, ringCy, outerR, a0, a1);
        ctx.arc(ringCx, ringCy, innerR, a1, a0, true);
        ctx.closePath();
        ctx.fill();
        ctx.strokeStyle = "rgba(255, 255, 255, 0.55)";
        ctx.lineWidth = 0.55;
        ctx.stroke();
      }
      ctx.fillStyle = "#f5ead9";
      ctx.strokeStyle = "#d4be9f";
      ctx.lineWidth = 1.05;
      ctx.beginPath();
      ctx.arc(ringCx, ringCy, innerR, 0, Math.PI * 2);
      ctx.fill();
      ctx.stroke();
      const badgeImg = this.animeChibi.getMouseBadgeImage() || this.peripheralMouseBadgeImg;
      if (badgeImg && badgeImg.complete && badgeImg.naturalWidth > 0) {
        ctx.save();
        ctx.beginPath();
        ctx.arc(ringCx, ringCy, innerR - 0.8, 0, Math.PI * 2);
        ctx.clip();
        ctx.drawImage(
          badgeImg,
          ringCx - (innerR - 0.6),
          ringCy - (innerR - 0.6),
          (innerR - 0.6) * 2,
          (innerR - 0.6) * 2
        );
        ctx.restore();
      } else {
        ctx.fillStyle = "#d69eb3";
        ctx.beginPath();
        ctx.ellipse(ringCx, ringCy + 1.4, 2.5, 1.9, 0, 0, Math.PI * 2);
        ctx.fill();
        for (const [tx, ty] of [[-2.4, -1.2], [0, -2.1], [2.4, -1.2]]) {
          ctx.beginPath();
          ctx.arc(ringCx + tx, ringCy + ty, 1.05, 0, Math.PI * 2);
          ctx.fill();
        }
      }
      const drawSplitCap = (isLeft, press) => {
        const bx = isLeft ? 3.5 : -15.4;
        const by = 4.6 + press * 1.15;
        const bw = 11.9;
        const bh = 17.6;
        ctx.save();
        ctx.fillStyle = press > 0.1 ? "#e298b2" : "#d5c4ae";
        this.roundRect(ctx, bx, by + 1.2, bw, bh, 5.4);
        ctx.fill();
        const capGrad = ctx.createLinearGradient(bx, by, bx, by + bh);
        if (press > 0.1) {
          capGrad.addColorStop(0, "#ffd8e6");
          capGrad.addColorStop(1, "#ffb8d1");
        } else {
          capGrad.addColorStop(0, "#fffcf7");
          capGrad.addColorStop(1, "#f4eadc");
        }
        ctx.fillStyle = capGrad;
        ctx.strokeStyle = press > 0.1 ? "#d17b9c" : "#cbb79e";
        ctx.lineWidth = 0.85;
        this.roundRect(ctx, bx, by, bw, bh, 5.4);
        ctx.fill();
        ctx.stroke();
        ctx.strokeStyle = "rgba(202, 182, 158, 0.34)";
        ctx.lineWidth = 0.5;
        ctx.beginPath();
        for (let gy = by + 4.2; gy <= by + bh - 4.2; gy += 3.2) {
          ctx.moveTo(bx + 2.5, gy);
          ctx.lineTo(bx + bw - 2.5, gy);
        }
        ctx.stroke();
        ctx.font = '700 6.2px "Segoe UI", system-ui, sans-serif';
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = press > 0.1 ? "#7a2b48" : "rgba(138, 114, 92, 0.55)";
        ctx.fillText(isLeft ? "L" : "R", bx + bw * 0.5, by + bh * 0.64);
        ctx.restore();
      };
      drawSplitCap(true, lPress);
      drawSplitCap(false, rPress);
      ctx.fillStyle = "#ddd0be";
      this.roundRect(ctx, -2.5, 9.6, 5, 9.4, 2.4);
      ctx.fill();
      const wheelGrad = ctx.createLinearGradient(-2, 10, 2, 18);
      wheelGrad.addColorStop(0, mPress > 0.12 ? "#ff9ec2" : "#fcf7ef");
      wheelGrad.addColorStop(1, mPress > 0.12 ? "#e06e9a" : "#e4d5c0");
      ctx.fillStyle = wheelGrad;
      ctx.strokeStyle = "#b9a286";
      ctx.lineWidth = 0.7;
      this.roundRect(ctx, -1.9, 10.2 + this.mouseMiddlePress * 0.7, 3.8, 8.2, 1.8);
      ctx.fill();
      ctx.stroke();
      ctx.strokeStyle = "rgba(155, 134, 112, 0.55)";
      ctx.lineWidth = 0.6;
      for (let wy = 11.8; wy <= 16.8; wy += 1.6) {
        ctx.beginPath();
        ctx.moveTo(-1.3, wy + this.mouseMiddlePress * 0.7);
        ctx.lineTo(1.3, wy + this.mouseMiddlePress * 0.7);
        ctx.stroke();
      }
      const dpiGrad = ctx.createLinearGradient(-2.6, 3.4, 2.6, 8.6);
      dpiGrad.addColorStop(0, "#9e5870");
      dpiGrad.addColorStop(0.35, "#f8d5e1");
      dpiGrad.addColorStop(0.62, "#d1849e");
      dpiGrad.addColorStop(1, "#8d4c63");
      ctx.fillStyle = dpiGrad;
      ctx.strokeStyle = "rgba(116, 62, 82, 0.72)";
      ctx.lineWidth = 0.75;
      this.roundRect(ctx, -2.3, 3.3, 4.6, 5.6, 2.1);
      ctx.fill();
      ctx.stroke();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.72)";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.arc(-2.5, -2, rx - 3, Math.PI * 1.1, Math.PI * 1.56);
      ctx.stroke();
      ctx.strokeStyle = "rgba(196, 174, 148, 0.92)";
      ctx.lineWidth = 1.35;
      this.roundRect(ctx, -rx, -ry, rx * 2, ry * 2, rx * 0.88);
      ctx.stroke();
      ctx.restore();
    }
    drawCritterMiniMouse(ctx, mx, my) {
      const rx = 18.8;
      const ry = 23.8;
      const lPress = this.mouseLeftPress;
      const rPress = this.mouseRightPress;
      const mPress = Math.max(this.mouseMiddlePress, this.mouseScrollFlash);
      const anyPress = Math.max(lPress, rPress);
      const colors = this.getMouseButtonColors();
      const traceBody = (w, h) => {
        ctx.beginPath();
        ctx.moveTo(0, -h);
        ctx.bezierCurveTo(w * 0.92, -h, w * 1.1, -h * 0.24, w * 0.92, h * 0.28);
        ctx.bezierCurveTo(w * 0.72, h * 0.8, w * 0.28, h * 1.03, 0, h * 1.03);
        ctx.bezierCurveTo(-w * 0.28, h * 1.03, -w * 0.72, h * 0.8, -w * 0.92, h * 0.28);
        ctx.bezierCurveTo(-w * 1.1, -h * 0.24, -w * 0.92, -h, 0, -h);
        ctx.closePath();
      };
      ctx.save();
      ctx.translate(mx, my + anyPress * 0.9);
      ctx.rotate(-0.06);
      const sway = Math.sin(this.critterTailPhase) * 2.2 + this.critterTailLag * 0.85;
      const t0x = -rx * 0.08;
      const t0y = -ry * 0.96;
      const c1x = -rx * 0.68 + sway * 0.3;
      const c1y = -ry * 1.38;
      const c2x = -rx * 1.24 + sway * 0.68;
      const c2y = -ry * 0.82;
      const t3x = -rx * 1.04 + sway * 0.9;
      const t3y = -ry * 0.42 + Math.cos(this.critterTailPhase) * 1.3;
      ctx.save();
      ctx.lineCap = "round";
      ctx.strokeStyle = "#292c34";
      ctx.lineWidth = 4.4;
      ctx.beginPath();
      ctx.moveTo(t0x, t0y);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, t3x, t3y);
      ctx.stroke();
      ctx.strokeStyle = "#e8aebc";
      ctx.lineWidth = 2.4;
      ctx.beginPath();
      ctx.moveTo(t0x, t0y);
      ctx.bezierCurveTo(c1x, c1y, c2x, c2y, t3x, t3y);
      ctx.stroke();
      ctx.restore();
      ctx.save();
      if (!this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = "rgba(0, 0, 0, 0.28)";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 3.2;
      }
      ctx.fillStyle = "#7e8494";
      ctx.save();
      ctx.translate(0, 1.7);
      traceBody(rx, ry);
      ctx.fill();
      ctx.restore();
      ctx.restore();
      ctx.fillStyle = this.cachedLinearGradient("critter-mouse:body", 0, -ry, 0, ry, [
        [0, "#c8ccd6"],
        [0.55, "#bcc0cb"],
        [1, "#aeb3c0"]
      ]);
      traceBody(rx, ry);
      ctx.fill();
      ctx.save();
      traceBody(rx - 0.5, ry - 0.5);
      ctx.clip();
      const traceSeam = () => {
        ctx.moveTo(-rx - 2, -0.6);
        ctx.quadraticCurveTo(0, 2, rx + 2, -0.6);
      };
      if (lPress > 0.08) {
        ctx.beginPath();
        ctx.moveTo(0, 0.7);
        ctx.quadraticCurveTo(rx * 0.52, 0.5, rx + 2, -0.6);
        ctx.lineTo(rx + 2, ry + 2);
        ctx.lineTo(0, ry + 2);
        ctx.closePath();
        ctx.fillStyle = colors.left;
        ctx.globalAlpha = 0.72 * lPress;
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      if (rPress > 0.08) {
        ctx.beginPath();
        ctx.moveTo(-rx - 2, -0.6);
        ctx.quadraticCurveTo(-rx * 0.52, 0.5, 0, 0.7);
        ctx.lineTo(0, ry + 2);
        ctx.lineTo(-rx - 2, ry + 2);
        ctx.closePath();
        ctx.fillStyle = colors.right;
        ctx.globalAlpha = 0.72 * rPress;
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      ctx.strokeStyle = "rgba(42, 46, 56, 0.44)";
      ctx.lineWidth = 1.15;
      ctx.beginPath();
      traceSeam();
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(0, 0.8);
      ctx.lineTo(0, ry * 0.76);
      ctx.stroke();
      ctx.fillStyle = "#2d3038";
      this.roundRect(ctx, -2.5, 4.4, 5, 9.2, 2.5);
      ctx.fill();
      ctx.fillStyle = mPress > 0.12 ? colors.middle : "#787e8d";
      this.roundRect(ctx, -1.7, 5.2 + this.mouseMiddlePress * 0.7, 3.4, 7.4, 1.7);
      ctx.fill();
      ctx.strokeStyle = "rgba(255, 255, 255, 0.45)";
      ctx.lineWidth = 0.75;
      ctx.beginPath();
      ctx.moveTo(-1, 8.9 + this.mouseMiddlePress * 0.7);
      ctx.lineTo(1, 8.9 + this.mouseMiddlePress * 0.7);
      ctx.stroke();
      ctx.font = '800 7.4px "Segoe UI", system-ui, sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = lPress > 0.16 ? "#14161a" : "rgba(54, 58, 68, 0.48)";
      ctx.fillText("L", 7, 12.6 + lPress * 0.8);
      ctx.fillStyle = rPress > 0.16 ? "#ffffff" : "rgba(54, 58, 68, 0.48)";
      ctx.fillText("R", -7, 12.6 + rPress * 0.8);
      ctx.fillStyle = "#ee99ad";
      ctx.beginPath();
      ctx.ellipse(0, ry * 0.88, 2.5, 1.8, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      ctx.strokeStyle = "#292c34";
      ctx.lineWidth = 1.5;
      traceBody(rx, ry);
      ctx.stroke();
      const drawEar = (sideSign, pressAmt) => {
        ctx.save();
        ctx.translate(sideSign * rx * 0.8, -ry * 0.08 + pressAmt * 1.4);
        ctx.rotate(sideSign * (0.42 + pressAmt * 0.14));
        ctx.fillStyle = "#c2c6d0";
        ctx.beginPath();
        ctx.ellipse(0, 0, 7.6, 6.7, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = "#292c34";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.fillStyle = "#ebb5c2";
        ctx.beginPath();
        ctx.ellipse(0, 0.4, 4.4, 3.8, 0, 0, Math.PI * 2);
        ctx.fill();
        if (pressAmt > 0.1) {
          ctx.strokeStyle = sideSign > 0 ? colors.left : colors.right;
          ctx.lineWidth = 1.3;
          ctx.beginPath();
          ctx.ellipse(0, 0, 8.1, 7.2, 0, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
      };
      drawEar(-1, rPress);
      drawEar(1, lPress);
      ctx.restore();
    }
    drawKeyboard(ctx) {
      var _a, _b;
      const layout = getKeyboardLayout(this.keyboardLayout);
      const isCatFacing = this.keyboardOrientation === "cat";
      const mac = layout.id === "macbook";
      const isFoundationRgb = this.isFoundationRgbKeyboard() && !mac;
      const finish = macbookFinishes[this.whiteKeyboard ? "white" : "black"];
      const isDenseLayout = this.keyboardLayout === "108" || this.keyboardLayout === "98";
      const padX = 7;
      const padY = 6;
      const innerW = this.kbWidth - padX * 2;
      const innerH = this.kbHeight - padY * 2;
      ctx.save();
      ctx.translate(this.kbCenterX, this.kbCenterY + this.kbBounce * 1.1 + this.deskHopY);
      ctx.rotate(this.kbTiltRad);
      const topHalfW = this.kbWidth * this.deskWidthScale(-this.kbHeight / 2) / 2;
      const botHalfW = this.kbWidth * this.deskWidthScale(this.kbHeight / 2) / 2;
      const halfH = this.kbHeight / 2;
      const rowH = innerH / layout.totalRows;
      const unitW = innerW / layout.totalUnits;
      const gap = isDenseLayout ? 0.85 : 0.9;
      const drawSingleKey = (targetCtx, key, press, isTailSelected, isTailHovered, pickerAccentTop2, pickerAccentSide2) => {
        var _a2, _b2;
        const rY = (_a2 = key.rowY) != null ? _a2 : key.row;
        const rSpan = (_b2 = key.rowSpan) != null ? _b2 : 1;
        const screenRowTop = isCatFacing ? layout.totalRows - (rY + rSpan) : rY;
        const screenUStart = isCatFacing ? layout.totalUnits - (key.uStart + key.uWidth) : key.uStart;
        const rowCenterFrac = (screenRowTop + rSpan * 0.5) / layout.totalRows;
        const depthScale = 0.94 + rowCenterFrac * 0.09;
        const rawX = -innerW / 2 + screenUStart * unitW + gap * 0.5;
        const rawW = key.uWidth * unitW - gap;
        const x = rawX * depthScale;
        const w = rawW * depthScale;
        const y = -innerH / 2 + screenRowTop * rowH + gap * 0.5 + press * 2;
        const h = rSpan * rowH - gap - 0.8;
        if (isFoundationRgb) {
          if (this.keyboardLayout === "98" && (key.id === "ins" || key.id === "del" || key.id === "pgup" || key.id === "pgdn")) {
            return;
          }
          const hue = ((key.uStart + key.uWidth * 0.5) / layout.totalUnits * 260 + 95 + this.foundationRgbPhase * 32) % 360;
          let fTopColor;
          let fSideColor;
          if (press > 0.14) {
            fTopColor = `hsl(${hue.toFixed(0)}, 92%, 86%)`;
            fSideColor = `hsl(${hue.toFixed(0)}, 75%, 68%)`;
          } else if (isTailSelected) {
            fTopColor = "#ff9ec2";
            fSideColor = "#d66e98";
          } else {
            fTopColor = "#fdf9f2";
            fSideColor = "#e6d7c3";
          }
          if (press > 0.08) {
            targetCtx.save();
            targetCtx.fillStyle = `hsla(${hue.toFixed(0)}, 95%, 72%, ${(0.55 * press).toFixed(2)})`;
            this.roundRect(targetCtx, x - 1.1, y - 0.9, w + 2.2, h + 2.4, 2.8);
            targetCtx.fill();
            targetCtx.restore();
          }
          targetCtx.fillStyle = fSideColor;
          this.roundRect(targetCtx, x, y + 1.35, w, h, 2.4);
          targetCtx.fill();
          targetCtx.fillStyle = fTopColor;
          this.roundRect(targetCtx, x, y, w, h - 0.85, 2.4);
          targetCtx.fill();
          targetCtx.strokeStyle = press > 0.14 ? "rgba(255,255,255,0.85)" : "rgba(255, 252, 246, 0.90)";
          targetCtx.lineWidth = 0.55;
          this.roundRect(targetCtx, x + 0.35, y + 0.3, w - 0.7, h - 1.45, 2);
          targetCtx.stroke();
          const legend2 = key.id === "space" ? isTailSelected ? "\u2423" : "" : key.id === "esc" ? "Esc" : key.label;
          if (legend2) {
            const isWideWord = legend2.length >= 3;
            const fontSize = isDenseLayout ? isWideWord ? 4.9 : legend2.length === 2 ? 5.7 : 7 : isWideWord ? 5.5 : legend2.length === 2 ? 6.3 : 7.6;
            targetCtx.save();
            targetCtx.translate(x + w * 0.5, y + (h - 0.85) * 0.5);
            if (isCatFacing) {
              targetCtx.rotate(Math.PI);
            }
            targetCtx.font = `700 ${fontSize}px "Segoe UI", system-ui, sans-serif`;
            targetCtx.fillStyle = press > 0.14 || isTailSelected ? "#5a2c3e" : "#7b6554";
            targetCtx.textAlign = "center";
            targetCtx.textBaseline = "middle";
            targetCtx.fillText(legend2, 0, 0);
            targetCtx.restore();
          }
          return;
        }
        let topColor = mac ? finish.top : "#f8f8f5";
        let sideColor = mac ? finish.side : "#d0d2cc";
        if (press > 0.14) {
          topColor = this.customSkin ? this.customSkin.accentColor : this.catBreed === "dafeiyu" ? "#5cc8ff" : this.catBreed === "ragdoll" ? "#7ac7ff" : "#d2f244";
          sideColor = this.customSkin ? this.customSkin.accentSideColor : this.catBreed === "dafeiyu" ? "#2563eb" : this.catBreed === "ragdoll" ? "#4690d8" : "#8cb014";
        } else if (isTailSelected) {
          topColor = pickerAccentTop2;
          sideColor = pickerAccentSide2;
        } else if (key.accent === "orange") {
          topColor = "#f4a524";
          sideColor = "#c27a10";
        } else if (key.accent === "mod") {
          topColor = "#efefeb";
          sideColor = "#c7c9c3";
        }
        if (press > 0.01) {
          targetCtx.fillStyle = mac ? finish.plate : "#d4d6d1";
          targetCtx.fillRect(x - 0.4, -innerH / 2 + screenRowTop * rowH + gap * 0.5 - 0.4, w + 0.8, h + 3.8);
        }
        targetCtx.fillStyle = sideColor;
        this.roundRect(targetCtx, x, y + 1.4, w, h, 1.8);
        targetCtx.fill();
        targetCtx.fillStyle = topColor;
        this.roundRect(targetCtx, x, y, w, h - 0.9, 1.8);
        targetCtx.fill();
        if (isTailHovered) {
          targetCtx.save();
          targetCtx.strokeStyle = isTailSelected ? "#111214" : pickerAccentTop2;
          targetCtx.lineWidth = 1.65;
          this.roundRect(targetCtx, x - 0.3, y - 0.3, w + 0.6, h - 0.3, 2);
          targetCtx.stroke();
          targetCtx.restore();
        } else if (isTailSelected) {
          targetCtx.save();
          targetCtx.strokeStyle = "rgba(17, 18, 20, 0.55)";
          targetCtx.lineWidth = 0.85;
          this.roundRect(targetCtx, x + 0.25, y + 0.25, w - 0.5, h - 1.4, 1.6);
          targetCtx.stroke();
          targetCtx.restore();
        }
        if (mac) {
          targetCtx.save();
          targetCtx.translate(x + w / 2, y + (h - 0.9) / 2);
          paintMacBookLegend(
            targetCtx,
            key,
            w,
            h - 0.9,
            isCatFacing,
            press > 0.14 || isTailSelected ? "#111214" : finish.ink
          );
          targetCtx.restore();
          return;
        }
        const legend = key.id === "space" ? isTailSelected ? "\u2423" : "" : key.id === "esc" ? "Esc" : key.label;
        if (legend) {
          const isWideWord = legend.length >= 3;
          const fontSize = isDenseLayout ? isWideWord ? 5 : legend.length === 2 ? 5.8 : 7.2 : isWideWord ? 5.6 : legend.length === 2 ? 6.4 : 7.8;
          targetCtx.save();
          targetCtx.translate(x + w * 0.5, y + (h - 0.9) * 0.5);
          if (isCatFacing) {
            targetCtx.rotate(Math.PI);
          }
          targetCtx.font = `700 ${fontSize}px "Segoe UI", system-ui, sans-serif`;
          targetCtx.fillStyle = press > 0.14 || isTailSelected ? "#111214" : key.accent === "orange" ? "#ffffff" : "#2c2f36";
          targetCtx.textAlign = "center";
          targetCtx.textBaseline = "middle";
          targetCtx.fillText(legend, 0, 0);
          targetCtx.restore();
        }
      };
      const pickerAccentTop = isFoundationRgb ? "#ff9ec2" : this.catBreed === "dafeiyu" ? "#5cc8ff" : this.catBreed === "ragdoll" ? "#7ac7ff" : "#c8f538";
      const pickerAccentSide = isFoundationRgb ? "#d86e96" : this.catBreed === "dafeiyu" ? "#2563eb" : this.catBreed === "ragdoll" ? "#4690d8" : "#8cb014";
      if (isFoundationRgb) {
        ctx.save();
        if (!this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(82, 58, 38, 0.30)";
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 4.5;
        }
        ctx.fillStyle = "#c8b499";
        this.trapezoidPath(ctx, topHalfW, botHalfW, -halfH + 3.2, halfH + 5.2, 8.2);
        ctx.fill();
        ctx.restore();
        const shellGrad = ctx.createLinearGradient(0, -halfH, 0, halfH);
        shellGrad.addColorStop(0, "#f5ead8");
        shellGrad.addColorStop(0.55, "#eee0ca");
        shellGrad.addColorStop(1, "#e3d0b5");
        ctx.fillStyle = shellGrad;
        ctx.strokeStyle = this.tailPickerActive ? pickerAccentTop : "#d4bfa2";
        ctx.lineWidth = this.tailPickerActive ? 2 : 1.25;
        this.trapezoidPath(ctx, topHalfW, botHalfW, -halfH, halfH, 8.2);
        ctx.fill();
        ctx.stroke();
        ctx.strokeStyle = "rgba(255, 252, 246, 0.72)";
        ctx.lineWidth = 1;
        this.trapezoidPath(ctx, topHalfW - 1.2, botHalfW - 1.2, -halfH + 0.9, halfH - 0.9, 7.4);
        ctx.stroke();
        const shift = Math.sin(this.foundationRgbPhase) * 0.06;
        const rgbPlate = ctx.createLinearGradient(-botHalfW + 8, 0, botHalfW - 8, 0);
        rgbPlate.addColorStop(0, "#a4f56b");
        rgbPlate.addColorStop(Math.max(0.12, Math.min(0.32, 0.22 + shift)), "#ffc668");
        rgbPlate.addColorStop(Math.max(0.38, Math.min(0.62, 0.5 + shift)), "#ff82c4");
        rgbPlate.addColorStop(Math.max(0.66, Math.min(0.84, 0.76 + shift)), "#ba8aff");
        rgbPlate.addColorStop(1, "#72c8ff");
        ctx.fillStyle = rgbPlate;
        this.trapezoidPath(ctx, topHalfW - 4.6, botHalfW - 4.6, -halfH + 3.8, halfH - 3.8, 4.6);
        ctx.fill();
        ctx.fillStyle = "rgba(255, 248, 240, 0.28)";
        this.trapezoidPath(ctx, topHalfW - 4.6, botHalfW - 4.6, -halfH + 3.8, halfH - 3.8, 4.6);
        ctx.fill();
        const selectedTailKeys = (_a = this.tailPickerSelection) != null ? _a : this.tailKeyIdSet;
        for (const key of layout.keys) {
          const anim = this.keyAnims.get(key.id);
          const press = anim ? anim.pressAmount : 0;
          const isTailSelected = this.tailPickerActive && selectedTailKeys.has(key.id);
          const isTailHovered = this.tailPickerActive && this.tailPickerHoverId === key.id;
          drawSingleKey(ctx, key, press, isTailSelected, isTailHovered, pickerAccentTop, pickerAccentSide);
        }
        if (this.keyboardLayout === "98") {
          const rY = 0;
          const screenRowTop = isCatFacing ? layout.totalRows - 1 : rY;
          const rowCenterFrac = (screenRowTop + 0.5) / layout.totalRows;
          const depthScale = 0.94 + rowCenterFrac * 0.09;
          const oledUStart = isCatFacing ? layout.totalUnits - (15.5 + 2.72) : 15.5;
          const knobUStart = isCatFacing ? layout.totalUnits - (18.42 + 1.08) : 18.42;
          const ox = (-innerW / 2 + oledUStart * unitW + 0.6) * depthScale;
          const ow = (2.72 * unitW - 1.2) * depthScale;
          const oy = -innerH / 2 + screenRowTop * rowH + 0.4;
          const oh = rowH - 1.4;
          ctx.save();
          ctx.fillStyle = "#d3bea2";
          this.roundRect(ctx, ox - 0.8, oy - 0.5, ow + 1.6, oh + 1.4, 3.6);
          ctx.fill();
          const oledGrad = ctx.createLinearGradient(ox, oy, ox, oy + oh);
          oledGrad.addColorStop(0, "#181c26");
          oledGrad.addColorStop(1, "#0c0e14");
          ctx.fillStyle = oledGrad;
          this.roundRect(ctx, ox, oy, ow, oh, 3);
          ctx.fill();
          ctx.save();
          ctx.translate(ox + ow * 0.5, oy + oh * 0.5);
          if (isCatFacing) ctx.rotate(Math.PI);
          const pulse = 0.72 + 0.28 * Math.sin(this.foundationRgbPhase * 2.2);
          ctx.font = '700 4.6px "Segoe UI", system-ui, sans-serif';
          ctx.fillStyle = `rgba(220, 242, 255, ${pulse.toFixed(2)})`;
          ctx.textAlign = "left";
          ctx.textBaseline = "middle";
          ctx.fillText("Win", -ow * 0.42, -oh * 0.16);
          ctx.fillStyle = "#8ef5c4";
          ctx.fillText("100%", -ow * 0.42, oh * 0.22);
          const bx = ow * 0.14;
          const by = -oh * 0.2;
          const bw = Math.max(8, ow * 0.24);
          const bh = Math.max(4.2, oh * 0.4);
          ctx.strokeStyle = "rgba(214, 238, 255, 0.88)";
          ctx.lineWidth = 0.7;
          this.roundRect(ctx, bx, by, bw, bh, 1);
          ctx.stroke();
          ctx.fillStyle = "#7bf0b8";
          ctx.fillRect(bx + 1.1, by + 1, bw - 2.4, bh - 2);
          ctx.restore();
          ctx.restore();
          const kx = (-innerW / 2 + (knobUStart + 0.54) * unitW) * depthScale;
          const ky = oy + oh * 0.5;
          const kr = Math.min(oh * 0.54, unitW * 0.54 * depthScale);
          ctx.save();
          ctx.translate(kx, ky);
          ctx.fillStyle = "rgba(92, 68, 46, 0.34)";
          ctx.beginPath();
          ctx.arc(0, 1.1, kr + 0.4, 0, Math.PI * 2);
          ctx.fill();
          const rimGrad = ctx.createLinearGradient(-kr, -kr, kr, kr);
          rimGrad.addColorStop(0, "#fffaf2");
          rimGrad.addColorStop(0.5, "#d5bfa2");
          rimGrad.addColorStop(1, "#9f8769");
          ctx.fillStyle = rimGrad;
          ctx.beginPath();
          ctx.arc(0, 0, kr, 0, Math.PI * 2);
          ctx.fill();
          const capGrad = ctx.createRadialGradient(-kr * 0.25, -kr * 0.25, 0.5, 0, 0, kr * 0.82);
          capGrad.addColorStop(0, "#fffdf9");
          capGrad.addColorStop(1, "#efe2cf");
          ctx.fillStyle = capGrad;
          ctx.beginPath();
          ctx.arc(0, 0, kr * 0.8, 0, Math.PI * 2);
          ctx.fill();
          ctx.rotate(this.foundationKnobAngle);
          ctx.fillStyle = "#b49a7a";
          ctx.beginPath();
          ctx.arc(0, -kr * 0.48, 1.05, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
      } else {
        ctx.save();
        if (!this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(0, 0, 0, 0.34)";
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 5;
        }
        ctx.fillStyle = "#191a1e";
        this.trapezoidPath(ctx, topHalfW, botHalfW, -halfH + 3.5, halfH + 5.5, 6.5);
        ctx.fill();
        ctx.restore();
        ctx.fillStyle = mac ? finish.shell : "#24262c";
        ctx.strokeStyle = pickerAccentTop;
        ctx.lineWidth = 2;
        this.trapezoidPath(ctx, topHalfW, botHalfW, -halfH, halfH, 6.5);
        ctx.fill();
        ctx.stroke();
        ctx.fillStyle = mac ? finish.plate : "#d4d6d1";
        this.trapezoidPath(ctx, topHalfW - 5, botHalfW - 5, -halfH + 4, halfH - 4, 3.5);
        ctx.fill();
        const selectedTailKeys = (_b = this.tailPickerSelection) != null ? _b : this.tailKeyIdSet;
        for (const key of layout.keys) {
          const anim = this.keyAnims.get(key.id);
          const press = anim ? anim.pressAmount : 0;
          const isTailSelected = this.tailPickerActive && selectedTailKeys.has(key.id);
          const isTailHovered = this.tailPickerHoverId === key.id;
          drawSingleKey(ctx, key, press, isTailSelected, isTailHovered, pickerAccentTop, pickerAccentSide);
        }
      }
      if (this.privacyClose > 0.08) {
        ctx.save();
        ctx.globalAlpha = this.privacyClose;
        ctx.fillStyle = "rgba(15, 20, 32, 0.74)";
        this.trapezoidPath(ctx, topHalfW - 2, botHalfW - 2, -halfH + 1.5, halfH - 1.5, 5.5);
        ctx.fill();
        ctx.strokeStyle = "rgba(244, 114, 182, 0.45)";
        ctx.lineWidth = 1.4;
        ctx.stroke();
        ctx.font = '700 11.5px "Segoe UI", "PingFang SC", "Microsoft YaHei", "Yu Gothic UI", "Malgun Gothic", "Noto Sans", sans-serif';
        ctx.fillStyle = "#fbcfe8";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const dots = performance.now() - this.privacyTypingAt < 350 ? " \u2022 \u2022 \u2022" : "";
        const label = t(
          this.catBreed === "dafeiyu" ? "privacy.keys_hidden_dafeiyu" : "privacy.keys_hidden"
        );
        ctx.fillText(label + dots, 0, 0, Math.max(80, topHalfW * 1.88));
        ctx.restore();
      }
      ctx.restore();
    }
    /**
     * True-scale plush velvety cat arm & chubby rounded paw ball (1:1 match to reference photo & 8.3s / 13.2s / 31.0s!)
     */
    drawPlumpCatArm(ctx, side, sx, sy, px, py, squash, withCrease, isSmear = false) {
      const dx = px - sx;
      const dy = py - sy;
      const len = Math.max(1, Math.hypot(dx, dy));
      const ux = dx / len;
      const uy = dy / len;
      const nx = -uy;
      const ny = ux;
      const wristDist = Math.max(6, len - 8);
      const wx = sx + ux * wristDist;
      const wy = sy + uy * wristDist;
      const rShoulder = 15;
      const rWrist = 10.6;
      const pawRx = 14.8 * (1 + squash * 0.14);
      const pawRy = 12 * (1 - squash * 0.12);
      if (this.customSkin) {
        this.drawCustomPlumpArm(ctx, this.customSkin, side, sx, sy, px, py, squash, withCrease, isSmear);
        return;
      }
      const isRagdoll = this.catBreed === "ragdoll";
      ctx.save();
      const bowSide = side === "left" ? -1 : 1;
      const bowAmp = Math.min(7.5, len * 0.052);
      const midX = (sx + wx) * 0.5 + bowSide * bowAmp * Math.abs(uy);
      const midY = (sy + wy) * 0.5 + bowAmp * 0.45 * Math.abs(ux);
      if (isRagdoll) {
        const traceArmPath = () => {
          ctx.beginPath();
          ctx.moveTo(sx + nx * rShoulder, sy + ny * rShoulder);
          ctx.quadraticCurveTo(
            midX + nx * (rShoulder * 0.86),
            midY + ny * (rShoulder * 0.86),
            wx + nx * rWrist,
            wy + ny * rWrist
          );
          ctx.lineTo(wx - nx * rWrist, wy - ny * rWrist);
          ctx.quadraticCurveTo(
            midX - nx * (rShoulder * 0.86),
            midY - ny * (rShoulder * 0.86),
            sx - nx * rShoulder,
            sy - ny * rShoulder
          );
          ctx.closePath();
        };
        traceArmPath();
        this.fillPathWithLinearGradient(
          ctx,
          sx,
          sy,
          px,
          py,
          isSmear ? "ragdoll:arm:smear" : "ragdoll:arm:solid",
          isSmear ? [
            [0, "rgba(249, 246, 239, 0.0)"],
            [0.45, "rgba(249, 246, 239, 0.0)"],
            [0.75, "rgba(249, 246, 239, 0.58)"],
            [1, "rgba(252, 250, 244, 0.85)"]
          ] : [
            [0, "rgba(226, 219, 208, 0.0)"],
            [0.11, "rgba(232, 226, 216, 1.0)"],
            [0.32, "#f5f1e8"],
            [0.62, "#f9f6ef"],
            [1, "#fcfaf4"]
          ]
        );
        if (!isSmear && side === "right" && len > 26) {
          ctx.save();
          traceArmPath();
          ctx.clip();
          const spotX = sx + ux * (len * 0.64) + nx * 2;
          const spotY = sy + uy * (len * 0.64) + ny * 2;
          const armAngle = Math.atan2(dy, dx);
          ctx.fillStyle = "rgba(134, 118, 102, 0.84)";
          if (!this.isMacDesktop) {
            ctx.shadowColor = "rgba(134, 118, 102, 0.45)";
            ctx.shadowBlur = 0;
          }
          ctx.beginPath();
          ctx.ellipse(spotX, spotY, Math.min(13.5, len * 0.16), 8.2, armAngle, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
        ctx.save();
        if (!isSmear && !this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(46, 38, 30, 0.22)";
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 1.5;
        }
        ctx.fillStyle = "#fcfaf4";
        ctx.beginPath();
        ctx.ellipse(px, py, pawRx, pawRy, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
        if (!isSmear) {
          ctx.lineWidth = 1.65;
          ctx.lineCap = "round";
          const startFrac = withCrease ? 0.22 : 0.18;
          for (const sgn of [-1, 1]) {
            const p0x = sx + nx * sgn * rShoulder;
            const p0y = sy + ny * sgn * rShoulder;
            const p1x = midX + nx * sgn * (rShoulder * 0.86);
            const p1y = midY + ny * sgn * (rShoulder * 0.86);
            const p2x = wx + nx * sgn * rWrist;
            const p2y = wy + ny * sgn * rWrist;
            const q0x = p0x + (p1x - p0x) * startFrac;
            const q0y = p0y + (p1y - p0y) * startFrac;
            const q1x = p1x + (p2x - p1x) * startFrac;
            const q1y = p1y + (p2y - p1y) * startFrac;
            const esx = q0x + (q1x - q0x) * startFrac;
            const esy = q0y + (q1y - q0y) * startFrac;
            ctx.beginPath();
            ctx.moveTo(esx, esy);
            ctx.quadraticCurveTo(q1x, q1y, p2x, p2y);
            this.strokePathWithLinearGradient(
              ctx,
              esx,
              esy,
              p2x,
              p2y,
              "ragdoll:armEdge",
              [
                [0, "rgba(93, 81, 72, 0.0)"],
                [0.28, "rgba(93, 81, 72, 0.74)"],
                [1, "rgba(93, 81, 72, 0.90)"]
              ],
              12
            );
          }
          const pawAng = Math.atan2(dy, dx);
          ctx.strokeStyle = "rgba(93, 81, 72, 0.92)";
          ctx.beginPath();
          ctx.ellipse(px, py, pawRx, pawRy, 0, pawAng - Math.PI * 0.62, pawAng + Math.PI * 0.62);
          ctx.stroke();
        }
        ctx.restore();
        return;
      }
      ctx.beginPath();
      ctx.moveTo(sx + nx * rShoulder, sy + ny * rShoulder);
      ctx.quadraticCurveTo(
        midX + nx * (rShoulder * 0.86),
        midY + ny * (rShoulder * 0.86),
        wx + nx * rWrist,
        wy + ny * rWrist
      );
      ctx.lineTo(wx - nx * rWrist, wy - ny * rWrist);
      ctx.quadraticCurveTo(
        midX - nx * (rShoulder * 0.86),
        midY - ny * (rShoulder * 0.86),
        sx - nx * rShoulder,
        sy - ny * rShoulder
      );
      ctx.closePath();
      if (isSmear) {
        this.fillPathWithLinearGradient(ctx, sx, sy, px, py, "black:armSmear", [
          [0, "rgba(20, 19, 20, 0.0)"],
          [0.4, "rgba(20, 19, 20, 0.0)"],
          [0.72, "rgba(20, 19, 20, 0.65)"],
          [1, "rgba(20, 19, 20, 1.0)"]
        ]);
      } else {
        ctx.fillStyle = "#141314";
        ctx.fill();
      }
      if (!isSmear) {
        ctx.beginPath();
        ctx.arc(sx, sy, rShoulder, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.fillStyle = "#141314";
      ctx.beginPath();
      ctx.ellipse(px, py, pawRx, pawRy, 0, 0, Math.PI * 2);
      ctx.fill();
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
      }
      if (!isSmear && withCrease && len > 28) {
        const startFrac = 0.18;
        const endFrac = 0.72;
        ctx.lineWidth = 1.3;
        ctx.lineCap = "round";
        for (const sgn of [-1, 1]) {
          const csx = sx + ux * (len * startFrac) + nx * sgn * (rShoulder * 0.86);
          const csy = sy + uy * (len * startFrac) + ny * sgn * (rShoulder * 0.86);
          const cex = sx + ux * (len * endFrac) + nx * sgn * (rWrist * 1.02);
          const cey = sy + uy * (len * endFrac) + ny * sgn * (rWrist * 1.02);
          ctx.beginPath();
          ctx.moveTo(csx, csy);
          ctx.lineTo(cex, cey);
          this.strokePathWithLinearGradient(
            ctx,
            csx,
            csy,
            cex,
            cey,
            "black:armCrease",
            [
              [0, "rgba(216, 218, 222, 0.0)"],
              [0.22, "rgba(216, 218, 222, 0.65)"],
              [0.84, "rgba(216, 218, 222, 0.56)"],
              [1, "rgba(216, 218, 222, 0.0)"]
            ],
            12
          );
        }
      }
      ctx.restore();
    }
    /**
     * Real 2-segment articulated bent kitten arm (shoulder -> elbow -> curled plump paw on chest!)
     * Matches original video 8.3s (left paw), 10.6s (both paws), 23.2s, 26.2s!
     */
    drawBentCurledArm(ctx, paw, breath, alpha) {
      const sh = this.getLiveShoulder(paw, breath);
      const cp = this.getLiveCurledPawPos(paw, breath);
      const sign = paw.side === "left" ? -1 : 1;
      const elbowX = sh.x + sign * 8;
      const elbowY = cp.y + 8;
      if (this.customSkin) {
        this.drawCustomBentArm(ctx, this.customSkin, paw, breath, alpha);
        return;
      }
      const isRagdoll = this.catBreed === "ragdoll";
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = isRagdoll ? "#f6f2ea" : "#141314";
      ctx.lineWidth = 20;
      ctx.beginPath();
      ctx.moveTo(sh.x, sh.y);
      ctx.quadraticCurveTo(elbowX, elbowY, cp.x, cp.y);
      ctx.stroke();
      if (isRagdoll && paw.side === "right") {
        ctx.save();
        ctx.fillStyle = "rgba(134, 118, 102, 0.78)";
        ctx.beginPath();
        ctx.ellipse((elbowX + cp.x) * 0.5 + 2, (elbowY + cp.y) * 0.5 + 1, 7.5, 5.2, -0.35, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      ctx.fillStyle = isRagdoll ? "#fcfaf4" : "#141314";
      ctx.beginPath();
      ctx.ellipse(cp.x, cp.y, 12.5, 11, sign * 0.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.lineWidth = isRagdoll ? 1.65 : 1.4;
      ctx.beginPath();
      ctx.moveTo(elbowX + sign * 8, elbowY - 16);
      ctx.quadraticCurveTo(elbowX + sign * 4, elbowY + 12, cp.x + sign * 2, cp.y + 10);
      ctx.quadraticCurveTo(cp.x - sign * 11, cp.y + 8, cp.x - sign * 12, cp.y - 4);
      this.strokePathWithLinearGradient(
        ctx,
        elbowX,
        elbowY - 12,
        cp.x,
        cp.y + 12,
        isRagdoll ? "ragdoll:bentOutline" : "black:bentOutline",
        isRagdoll ? [
          [0, "rgba(93, 81, 72, 0.0)"],
          [0.28, "rgba(93, 81, 72, 0.68)"],
          [0.86, "rgba(93, 81, 72, 0.78)"],
          [1, "rgba(93, 81, 72, 0.35)"]
        ] : [
          [0, "rgba(214, 216, 220, 0.0)"],
          [0.3, "rgba(214, 216, 220, 0.65)"],
          [0.85, "rgba(220, 222, 226, 0.72)"],
          [1, "rgba(220, 222, 226, 0.25)"]
        ],
        8
      );
      ctx.restore();
    }
    drawPaw(ctx, paw, breath) {
      if (paw.idleWeight > 0.05) {
        ctx.save();
        ctx.globalAlpha = paw.idleWeight;
        if (paw.side === "right" && this.leftPaw.mode === "mouse") {
          const sh = this.getLiveShoulder(paw, breath);
          const baseSp = this.spinePoint(1, breath);
          this.drawPlumpCatArm(ctx, "right", sh.x, sh.y + 4, baseSp.x + 30, baseSp.y - 2, 0, true);
        } else {
          const topSp = this.spinePoint(0.66, breath);
          const midSp = this.spinePoint(0.84, breath);
          const botSp = this.spinePoint(1, breath);
          const sign = paw.side === "left" ? -1 : 1;
          const outerTopX = topSp.x + sign * 41;
          const outerBotX = botSp.x + sign * 35;
          const innerTopX = topSp.x + sign * 6.5;
          const innerBotX = botSp.x + sign * 9.5;
          if (this.customSkin) {
            this.drawCustomIdleLegDetails(ctx, this.customSkin, paw, topSp, midSp, botSp, sign, outerTopX, outerBotX, innerTopX, innerBotX);
          } else {
            const isRagdoll = this.catBreed === "ragdoll";
            if (isRagdoll && paw.side === "right") {
              ctx.save();
              ctx.fillStyle = "#968579";
              ctx.beginPath();
              ctx.ellipse(midSp.x + 21, midSp.y + 12, 9.5, 13.5, 0.22, 0, Math.PI * 2);
              ctx.fill();
              ctx.restore();
            }
            ctx.lineWidth = isRagdoll ? 1.55 : 1.4;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(outerTopX, topSp.y);
            ctx.quadraticCurveTo(midSp.x + sign * 41, midSp.y, outerBotX, botSp.y - 1);
            ctx.moveTo(innerTopX, topSp.y + 10);
            ctx.lineTo(innerBotX, botSp.y - 1);
            this.strokePathWithLinearGradient(
              ctx,
              topSp.x,
              topSp.y,
              botSp.x,
              botSp.y,
              isRagdoll ? "ragdoll:idleLeg" : "black:idleLeg",
              isRagdoll ? [
                [0, "rgba(154, 137, 125, 0.0)"],
                [0.18, "rgba(154, 137, 125, 0.72)"],
                [0.92, "rgba(154, 137, 125, 0.76)"],
                [1, "rgba(154, 137, 125, 0.32)"]
              ] : [
                [0, "rgba(210, 212, 216, 0.0)"],
                [0.18, "rgba(210, 212, 216, 0.64)"],
                [0.92, "rgba(210, 212, 216, 0.62)"],
                [1, "rgba(210, 212, 216, 0.25)"]
              ],
              8
            );
          }
        }
        ctx.restore();
      }
      if (paw.curlWeight > 0.05) {
        this.drawBentCurledArm(ctx, paw, breath, paw.curlWeight);
      }
      const activeArmWeight = Math.max(0, 1 - paw.idleWeight - paw.curlWeight);
      if (activeArmWeight > 0.05) {
        const sh = this.getLiveShoulder(paw, breath);
        const px = paw.pos.x;
        const mouseClickDrop = paw.mode === "mouse" ? Math.max(this.mouseLeftPress, this.mouseRightPress, this.mouseMiddlePress) * 1.8 : 0;
        const py = paw.pos.y + mouseClickDrop;
        ctx.save();
        ctx.globalAlpha = Math.min(1, activeArmWeight * 1.2);
        if (paw.mode !== "idle" && paw.mode !== "curled") {
          for (const sm of paw.smears) {
            ctx.save();
            const smearMult = this.customSkin || this.catBreed === "ragdoll" ? 0.58 : 1;
            ctx.globalAlpha = Math.max(0, sm.alpha * activeArmWeight * smearMult);
            this.drawPlumpCatArm(ctx, paw.side, sm.sx, sm.sy, sm.px, sm.py, 0, false, true);
            ctx.restore();
          }
        }
        if (paw.mode !== "peek") {
          this.drawPlumpCatArm(
            ctx,
            paw.side,
            sh.x,
            sh.y,
            px,
            py,
            paw.mode === "privacy" ? 0.24 : paw.impactSquash,
            paw.mode !== "mouse",
            false
          );
          if (paw.mode === "privacy") {
            this.drawPrivacyPawCap(ctx, paw, px, py);
          } else if (paw.mode === "think") {
            ctx.save();
            ctx.translate(px, py);
            ctx.scale(0.84, 0.84);
            this.drawPrivacyPawCap(ctx, paw, 0, 0);
            ctx.restore();
          }
        }
        ctx.restore();
      }
    }
    /** Crisp plush paw dome + cute curved toe-clefts when covering eyes in Privacy Mode (high contrast on both Black & Light coats!). */
    drawPrivacyPawCap(ctx, paw, px, py) {
      var _a;
      const sign = paw.side === "left" ? -1 : 1;
      const isRagdoll = this.catBreed === "ragdoll";
      const fill = this.customSkin ? this.customSkin.pawColor : isRagdoll ? "#fcfaf4" : "#141314";
      const isDarkPaw = !isRagdoll && (!this.customSkin || fill.startsWith("#") && fill.length === 7 && parseInt(fill.slice(1, 3), 16) * 0.299 + parseInt(fill.slice(3, 5), 16) * 0.587 + parseInt(fill.slice(5, 7), 16) * 0.114 < 115);
      const contourCol = isDarkPaw ? ((_a = this.customSkin) == null ? void 0 : _a.armCreaseColor) || "rgba(218, 222, 232, 0.58)" : this.customSkin ? this.customSkin.pawOutlineColor || this.customSkin.outlineColor || "rgba(80, 68, 60, 0.72)" : "rgba(93, 81, 72, 0.78)";
      ctx.save();
      ctx.translate(px, py);
      ctx.rotate(-sign * 0.18);
      const rx = 18.2;
      const ry = 15.2;
      ctx.fillStyle = isDarkPaw && !this.customSkin ? "#1c1c21" : fill;
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.strokeStyle = contourCol;
      ctx.lineWidth = isDarkPaw ? 1.65 : 1.65;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.ellipse(0, 0, rx, ry, 0, -Math.PI * 1.02, Math.PI * 0.02);
      ctx.stroke();
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.moveTo(-5.2, -ry + 1.2);
      ctx.lineTo(-4.2, -ry + 6.4);
      ctx.moveTo(5.2, -ry + 1.2);
      ctx.lineTo(4.2, -ry + 6.4);
      ctx.stroke();
      ctx.restore();
    }
    /** Renders two chubby 2D paws wrapped flush around the vertical screen border above & below the peeking cat head! */
    drawScreenEdgePeekPaws(ctx, peekP) {
      var _a, _b;
      const { offsetX, offsetY, uniformScale } = this.getViewportTransform();
      const s = Math.max(1e-3, uniformScale);
      const leftEdge = -offsetX / s;
      const rightEdge = (this.canvas.width - offsetX) / s;
      const topEdge = -offsetY / s;
      const bottomEdge = (this.canvas.height - offsetY) / s;
      const midY = (topEdge + bottomEdge) * 0.5;
      const isLeft = this.peekVisualEdge === "left";
      const dir = isLeft ? 1 : -1;
      const edgeX = isLeft ? leftEdge : rightEdge;
      const alpha = Math.max(0, Math.min(1, (peekP - 0.22) / 0.38));
      const slide = (1 - Math.min(1, peekP)) * 22;
      const isRagdoll = this.catBreed === "ragdoll";
      const fill = this.customSkin ? this.customSkin.pawColor : isRagdoll ? "#f9f6ef" : "#08080a";
      const isDarkPaw = !isRagdoll && (!this.customSkin || fill.startsWith("#") && fill.length === 7 && parseInt(fill.slice(1, 3), 16) * 0.299 + parseInt(fill.slice(3, 5), 16) * 0.587 + parseInt(fill.slice(5, 7), 16) * 0.114 < 115);
      const stroke = isDarkPaw ? ((_a = this.customSkin) == null ? void 0 : _a.armCreaseColor) || "rgba(215, 218, 226, 0.36)" : this.customSkin ? this.customSkin.pawOutlineColor || this.customSkin.outlineColor || "rgba(72, 62, 56, 0.55)" : "rgba(93, 81, 72, 0.65)";
      const toeInk = isDarkPaw ? ((_b = this.customSkin) == null ? void 0 : _b.armCreaseColor) || "rgba(220, 224, 232, 0.38)" : this.customSkin ? this.customSkin.pawOutlineColor || this.customSkin.outlineColor || "rgba(92, 80, 70, 0.50)" : "rgba(110, 96, 86, 0.50)";
      ctx.save();
      ctx.globalAlpha = alpha;
      for (const side of [-1, 1]) {
        const bob = Math.sin(this.elapsed * 2.4 + (side < 0 ? 0 : Math.PI)) * 1.1;
        const py = midY + (side < 0 ? -53 : 63) + bob;
        const anchorX = edgeX - dir * slide;
        ctx.save();
        ctx.translate(anchorX, py);
        ctx.scale(dir, 1);
        ctx.fillStyle = fill;
        ctx.strokeStyle = stroke;
        ctx.lineWidth = 1.65;
        ctx.beginPath();
        ctx.moveTo(-18, -11.5);
        ctx.lineTo(5.5, -11.5);
        ctx.bezierCurveTo(14.5, -11.5, 17.5, -5.5, 17.5, 0);
        ctx.bezierCurveTo(17.5, 5.5, 14.5, 11.5, 5.5, 11.5);
        ctx.lineTo(-18, 11.5);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();
        ctx.strokeStyle = toeInk;
        ctx.lineWidth = 1.3;
        ctx.lineCap = "round";
        ctx.beginPath();
        ctx.moveTo(15.6, -4.2);
        ctx.lineTo(10.6, -3.5);
        ctx.moveTo(15.6, 4.2);
        ctx.lineTo(10.6, 3.5);
        ctx.stroke();
        ctx.restore();
      }
      ctx.restore();
    }
    drawKeyBubbles(ctx) {
      const now = performance.now();
      for (const b of this.bubbles) {
        const age = now - b.createdAt;
        const t2 = Math.min(1, age / b.lifetime);
        let scale = 1;
        if (t2 < 0.11) {
          const p = t2 / 0.11;
          scale = 0.62 + Math.sin(p * Math.PI * 0.65) * 0.44;
        } else if (t2 > 0.76) {
          scale = 1 - (t2 - 0.76) / 0.24 * 0.1;
        }
        const alpha = t2 < 0.72 ? 1 : Math.max(0, 1 - (t2 - 0.72) / 0.28);
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.translate(b.x, b.y);
        ctx.rotate(b.rot);
        ctx.scale(scale, scale);
        ctx.font = '700 12px "Segoe UI", system-ui, sans-serif';
        const textW = ctx.measureText(b.label).width;
        const boxW = b.isSpace ? 40 : Math.max(24, textW + 13);
        const boxH = 24;
        const bx = -boxW / 2;
        const by = -boxH / 2;
        if (!this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(0, 0, 0, 0.22)";
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 2;
        }
        ctx.fillStyle = "#c8cac6";
        this.roundRect(ctx, bx, by + 2.2, boxW, boxH, 5.5);
        ctx.fill();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
        }
        ctx.fillStyle = "#ffffff";
        ctx.strokeStyle = "rgba(38, 40, 46, 0.42)";
        ctx.lineWidth = 1.05;
        this.roundRect(ctx, bx, by, boxW, boxH - 1.3, 5.5);
        ctx.fill();
        ctx.stroke();
        if (b.isSpace) {
          ctx.strokeStyle = "#222429";
          ctx.lineWidth = 1.55;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.beginPath();
          ctx.moveTo(-9, -1);
          ctx.lineTo(-9, 2);
          ctx.lineTo(9, 2);
          ctx.lineTo(9, -1);
          ctx.stroke();
        } else {
          ctx.fillStyle = "#1e2025";
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.fillText(b.label, 0, -0.5);
        }
        ctx.restore();
      }
    }
    drawMouseBadges(ctx) {
      const now = performance.now();
      for (let i = 0; i < this.mouseBadges.length; i++) {
        const b = this.mouseBadges[i];
        const t2 = Math.min(1, (now - b.createdAt) / b.lifetime);
        let scale = 1;
        if (t2 < 0.14) {
          scale = 0.65 + Math.sin(t2 / 0.14 * Math.PI * 0.65) * 0.42;
        } else if (t2 > 0.72) {
          scale = 1 - (t2 - 0.72) / 0.28 * 0.12;
        }
        const alpha = t2 < 0.68 ? 1 : Math.max(0, 1 - (t2 - 0.68) / 0.32);
        const liftY = t2 * 14 + (this.mouseBadges.length - 1 - i) * 18;
        ctx.save();
        ctx.globalAlpha = alpha;
        ctx.translate(b.x, b.y - liftY);
        ctx.scale(scale, scale);
        const boxW = 34;
        const boxH = 19;
        const bx = -boxW / 2;
        const by = -boxH / 2;
        if (!this.chromaKeyBg && !this.isMacDesktop) {
          ctx.shadowColor = "rgba(0, 0, 0, 0.24)";
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 1.5;
        }
        ctx.fillStyle = "#22242a";
        this.roundRect(ctx, bx, by + 1.6, boxW, boxH, 5);
        ctx.fill();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
        }
        ctx.fillStyle = b.color;
        ctx.strokeStyle = "rgba(20, 22, 28, 0.45)";
        ctx.lineWidth = 1;
        this.roundRect(ctx, bx, by, boxW, boxH - 1, 5);
        ctx.fill();
        ctx.stroke();
        ctx.font = '800 9.5px "Segoe UI", system-ui, sans-serif';
        ctx.fillStyle = b.label === "RMB" && b.color === "#ff7b3b" ? "#ffffff" : "#14161a";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(b.label, 0, -0.3);
        ctx.restore();
      }
    }
    drawCustomCatBody(ctx, s, breath, purrShift) {
      var _a, _b;
      const leftPts = [];
      const rightPts = [];
      const scruffSlim = Math.min(1, this.scruffAmount) * 0.14;
      const bellySwell = 1 + this.sleepAmount * 0.085 - scruffSlim;
      const headCenter = this.spinePoint(0.24, breath);
      const hcx = headCenter.x + purrShift;
      const hcy = headCenter.y;
      const contour = s.contour;
      const hwScale = contour.headWidth;
      const jawSq = contour.jawSquareness;
      const chubby = contour.bodyChubbiness;
      const isFox = contour.faceShape === "fox";
      const isOval = contour.faceShape === "oval";
      const isYuumi = contour.faceShape === "yuumi";
      for (const slice of BODY_SLICES) {
        const sp = this.spinePoint(slice.t, breath);
        let mult = 1;
        if (slice.t <= 0.14) {
          mult = hwScale * (1 + jawSq * 0.08) * (isYuumi ? 0.98 : isOval ? 0.94 : 1);
        } else if (slice.t <= 0.24) {
          mult = hwScale * (1 + jawSq * 0.1) * (isYuumi ? 1.03 : isOval ? 0.96 : 1);
        } else if (slice.t <= 0.33) {
          mult = hwScale * (1 + jawSq * 0.11) * (isYuumi ? 1.08 : isFox ? 0.88 : 1);
        } else if (slice.t <= 0.4) {
          mult = (hwScale * 0.48 + chubby * 0.52) * (1 + jawSq * 0.08) * (isYuumi ? 1.02 : isFox ? 0.9 : 1);
        } else {
          mult = chubby * (slice.t > 0.45 ? bellySwell : 1) * (isYuumi && slice.t <= 0.5 ? 1.05 : 1);
        }
        const hw = slice.hw * mult;
        if (slice.t <= 0.38) {
          const tiltW = slice.t <= 0.3 ? 1 : (0.42 - slice.t) / 0.12;
          const ang = this.headTilt * tiltW;
          const cosA = Math.cos(ang);
          const sinA = Math.sin(ang);
          const relY = sp.y - hcy;
          const lx0 = sp.x + purrShift - hw - hcx;
          const rx0 = sp.x + purrShift + hw - hcx;
          leftPts.push({ x: hcx + lx0 * cosA - relY * sinA, y: hcy + lx0 * sinA + relY * cosA });
          rightPts.push({ x: hcx + rx0 * cosA - relY * sinA, y: hcy + rx0 * sinA + relY * cosA });
        } else {
          leftPts.push({ x: sp.x + purrShift - hw, y: sp.y });
          rightPts.push({ x: sp.x + purrShift + hw, y: sp.y });
        }
      }
      const crownRelY = this.spinePoint(0.11, breath).y - hcy - jawSq * 1.5 - (isOval ? 6 : 0);
      const crownPt = {
        x: hcx - crownRelY * Math.sin(this.headTilt),
        y: hcy + crownRelY * Math.cos(this.headTilt)
      };
      const basePt = this.spinePoint(1, breath);
      ctx.save();
      if (!this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = s.isDarkBase ? "rgba(18, 17, 18, 0.42)" : "rgba(30, 32, 42, 0.22)";
        ctx.shadowBlur = 0;
        if (!s.isDarkBase) ctx.shadowOffsetY = 2;
      }
      ctx.fillStyle = s.pawColor;
      ctx.strokeStyle = s.pawOutlineColor || s.outlineColor || "transparent";
      ctx.lineWidth = 1.85;
      const scruffFootDrop = Math.min(1, this.scruffAmount) * 12;
      const scruffFootSway = Math.min(1, this.scruffAmount) * this.scruffSwing * 14;
      const scruffFootRot = Math.min(1, this.scruffAmount) * this.scruffSwing * 0.24;
      const scruffFootScaleX = 1 - Math.min(1, this.scruffAmount) * 0.14;
      const scruffFootScaleY = 1 + Math.min(1, this.scruffAmount) * 0.24;
      for (const [fx, fy, rx, ry] of [
        [basePt.x - 42 + scruffFootSway, basePt.y - 3 + scruffFootDrop, 14.5 * scruffFootScaleX, 11.5 * scruffFootScaleY],
        [basePt.x + 32 + scruffFootSway, basePt.y - 1 + scruffFootDrop, 15 * scruffFootScaleX, 11.5 * scruffFootScaleY]
      ]) {
        ctx.beginPath();
        ctx.ellipse(fx, fy, rx, ry, scruffFootRot, 0, Math.PI * 2);
        ctx.fill();
        if (s.pawOutlineColor || s.outlineColor) {
          ctx.save();
          if (!this.isMacDesktop) {
            ctx.shadowBlur = 0;
            ctx.shadowOffsetY = 0;
          }
          ctx.stroke();
          ctx.restore();
        }
      }
      const neckSpCustom = this.spinePoint(0.4, breath);
      const traceBodyPath = () => {
        if (isYuumi) {
          this.traceYuumiBodyPath2D(
            ctx,
            leftPts,
            rightPts,
            crownPt,
            basePt,
            hcx,
            hcy,
            purrShift,
            neckSpCustom,
            hwScale,
            chubby,
            jawSq,
            isOval
          );
          return;
        }
        ctx.beginPath();
        const crownCos = Math.cos(this.headTilt);
        const crownSin = Math.sin(this.headTilt);
        const shoulderInset = 14 * (1 - jawSq * 0.35);
        const shoulderLift = 6 * (1 - jawSq * 0.3) + (isOval ? 3 : 0);
        const crownArch = -2 + jawSq * 1.4 - (isOval ? 4 : 0);
        ctx.moveTo(
          leftPts[0].x + shoulderInset * crownCos + shoulderLift * crownSin,
          leftPts[0].y + shoulderInset * crownSin - shoulderLift * crownCos
        );
        ctx.quadraticCurveTo(
          crownPt.x,
          crownPt.y + crownArch,
          rightPts[0].x - shoulderInset * crownCos + shoulderLift * crownSin,
          rightPts[0].y - shoulderInset * crownSin - shoulderLift * crownCos
        );
        ctx.lineTo(rightPts[0].x, rightPts[0].y);
        for (let i = 0; i < rightPts.length - 1; i++) {
          const p0 = rightPts[i];
          const p1 = rightPts[i + 1];
          if (jawSq > 0.35 && i <= 2) {
            const k = 0.5 + jawSq * 0.36;
            ctx.quadraticCurveTo(p0.x, p0.y, p0.x + (p1.x - p0.x) * k, p0.y + (p1.y - p0.y) * k);
          } else {
            ctx.quadraticCurveTo(p0.x, p0.y, (p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5);
          }
        }
        ctx.lineTo(rightPts[rightPts.length - 1].x, rightPts[rightPts.length - 1].y);
        ctx.quadraticCurveTo(basePt.x + purrShift, basePt.y + 6, leftPts[leftPts.length - 1].x, leftPts[leftPts.length - 1].y);
        for (let i = leftPts.length - 1; i > 0; i--) {
          const p0 = leftPts[i];
          const p1 = leftPts[i - 1];
          if (jawSq > 0.35 && i <= 3) {
            const k = 0.5 + jawSq * 0.36;
            ctx.quadraticCurveTo(p0.x, p0.y, p0.x + (p1.x - p0.x) * k, p0.y + (p1.y - p0.y) * k);
          } else {
            ctx.quadraticCurveTo(p0.x, p0.y, (p0.x + p1.x) * 0.5, (p0.y + p1.y) * 0.5);
          }
        }
        ctx.lineTo(leftPts[0].x, leftPts[0].y);
        ctx.closePath();
      };
      traceBodyPath();
      const furGrad = ctx.createRadialGradient(hcx, hcy + 65, 18, basePt.x, basePt.y - 60, 150);
      furGrad.addColorStop(0, s.furColor);
      furGrad.addColorStop(1, s.pattern === "bicolor" ? s.furColor : s.furSecondaryColor);
      ctx.fillStyle = furGrad;
      ctx.fill();
      ctx.save();
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      traceBodyPath();
      ctx.clip();
      const upperTorso = this.spinePoint(0.5, breath);
      const lowerTorso = this.spinePoint(0.92, breath);
      const torsoTilt = Math.atan2(upperTorso.x - lowerTorso.x, Math.max(1, lowerTorso.y - upperTorso.y));
      const midTorso = this.spinePoint(0.7, breath);
      const bibSp = this.spinePoint(0.74, breath);
      if (s.flankColor && s.pattern !== "bicolor") {
        for (const sgn of [-1, 1]) {
          ctx.save();
          ctx.globalAlpha = 0.62;
          ctx.fillStyle = s.flankColor;
          if (!this.isMacDesktop) {
            ctx.shadowColor = s.flankColor;
            ctx.shadowBlur = 0;
          }
          ctx.beginPath();
          ctx.ellipse(
            midTorso.x + purrShift + sgn * 62,
            midTorso.y + (isYuumi ? -4 : 6),
            isYuumi ? 60 : 48,
            isYuumi ? 98 : 82,
            sgn * -0.14 + torsoTilt,
            0,
            Math.PI * 2
          );
          ctx.fill();
          ctx.restore();
        }
      }
      if (s.bellyBibColor && s.pattern !== "bicolor") {
        ctx.fillStyle = s.bellyBibColor;
        ctx.beginPath();
        ctx.ellipse(bibSp.x + purrShift, bibSp.y, 36, 62, torsoTilt, 0, Math.PI * 2);
        ctx.fill();
      }
      if (s.pattern === "tabby" && s.stripeColor) {
        ctx.save();
        ctx.translate(midTorso.x + purrShift, midTorso.y);
        ctx.rotate(torsoTilt);
        ctx.strokeStyle = s.stripeColor;
        ctx.lineCap = "round";
        ctx.lineWidth = 4.6;
        ctx.globalAlpha = 0.65;
        for (const sgn of [-1, 1]) {
          for (let i = 0; i < 4; i++) {
            const ty = -26 + i * 20;
            ctx.beginPath();
            ctx.moveTo(sgn * 74, ty);
            ctx.quadraticCurveTo(sgn * 56, ty + 3, sgn * 42, ty + 7);
            ctx.stroke();
          }
        }
        ctx.restore();
      }
      if (s.pattern === "calico") {
        const orangePatch = s.maskColor || "#ea9446";
        const darkPatch = s.calicoPatchColor || "#3c3634";
        ctx.save();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
          ctx.shadowColor = orangePatch;
        }
        ctx.fillStyle = orangePatch;
        ctx.beginPath();
        ctx.ellipse(midTorso.x + purrShift - 54, midTorso.y + 10, 38, 52, -0.2 + torsoTilt, 0, Math.PI * 2);
        ctx.fill();
        if (!this.isMacDesktop) {
          ctx.shadowColor = darkPatch;
        }
        ctx.fillStyle = darkPatch;
        ctx.beginPath();
        ctx.ellipse(midTorso.x + purrShift + 56, midTorso.y - 4, 36, 56, 0.18 + torsoTilt, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      for (const spot of s.spots) {
        if (spot.part !== "body") continue;
        const rx = Math.max(2, spot.rx);
        const ry = Math.max(2, spot.ry);
        const xf = computeBodySpotTransform({
          spotX: spot.x,
          spotY: spot.y,
          spotRy: ry,
          catHeight: this.catHeight,
          purrShift,
          bellySwell,
          sampleSpine: (t2) => this.spinePoint(t2, breath)
        });
        ctx.save();
        ctx.translate(xf.cx, xf.cy);
        ctx.transform(xf.scaleX, 0, xf.shearX, xf.scaleY, 0, 0);
        ctx.globalAlpha = (_a = spot.opacity) != null ? _a : 0.85;
        ctx.fillStyle = spot.color;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, ry, spot.rotation || 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      ctx.save();
      ctx.translate(hcx, hcy);
      ctx.rotate(this.headTilt);
      const maskShift = this.faceTurnX * 0.72;
      if (s.pattern === "bicolor" && s.maskColor) {
        ctx.save();
        ctx.fillStyle = s.maskColor;
        ctx.beginPath();
        ctx.moveTo(maskShift - 44, -14);
        ctx.bezierCurveTo(maskShift - 40, -30, maskShift - 18, -32, maskShift, -32);
        ctx.bezierCurveTo(maskShift + 18, -32, maskShift + 40, -30, maskShift + 44, -14);
        ctx.bezierCurveTo(maskShift + 52, 0, maskShift + 46, 15, maskShift + 30, 16);
        ctx.quadraticCurveTo(maskShift + 17, 16, maskShift + 12, 3);
        ctx.quadraticCurveTo(maskShift + 7, -11, maskShift, -11);
        ctx.quadraticCurveTo(maskShift - 7, -11, maskShift - 12, 3);
        ctx.quadraticCurveTo(maskShift - 17, 16, maskShift - 30, 16);
        ctx.bezierCurveTo(maskShift - 46, 15, maskShift - 52, 0, maskShift - 44, -14);
        ctx.closePath();
        ctx.fill();
        ctx.restore();
      } else if (s.pattern === "tuxedo" && s.bellyBibColor) {
        ctx.fillStyle = s.bellyBibColor;
        ctx.beginPath();
        ctx.ellipse(maskShift, 22, 26, 15, 0, 0, Math.PI * 2);
        ctx.fill();
      } else if (s.pattern === "siamese" && s.maskColor) {
        ctx.save();
        ctx.fillStyle = s.maskColor;
        if (!this.isMacDesktop) {
          ctx.shadowColor = s.maskColor;
          ctx.shadowBlur = 0;
        }
        ctx.beginPath();
        ctx.ellipse(maskShift, 3, 42, 27, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else if (s.pattern === "calico") {
        const orangePatch = s.maskColor || "#ea9446";
        const darkPatch = s.calicoPatchColor || "#3c3634";
        ctx.save();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
          ctx.shadowColor = orangePatch;
        }
        ctx.fillStyle = orangePatch;
        ctx.beginPath();
        ctx.ellipse(-34 + maskShift * 0.4, -18, 34, 28, -0.25, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = darkPatch;
        if (!this.isMacDesktop) {
          ctx.shadowColor = darkPatch;
        }
        ctx.beginPath();
        ctx.ellipse(36 + maskShift * 0.4, -16, 32, 26, 0.25, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else if (s.pattern === "tabby" && s.stripeColor) {
        ctx.strokeStyle = s.stripeColor;
        ctx.lineWidth = 3.2;
        ctx.lineCap = "round";
        ctx.lineJoin = "round";
        ctx.globalAlpha = 0.78;
        ctx.beginPath();
        ctx.moveTo(maskShift - 11, -30);
        ctx.lineTo(maskShift - 8, -19);
        ctx.moveTo(maskShift, -32);
        ctx.lineTo(maskShift, -18);
        ctx.moveTo(maskShift + 11, -30);
        ctx.lineTo(maskShift + 8, -19);
        ctx.stroke();
        ctx.lineWidth = 2.8;
        for (const sgn of [-1, 1]) {
          ctx.beginPath();
          ctx.moveTo(sgn * 58, 6);
          ctx.lineTo(sgn * 42, 9);
          ctx.moveTo(sgn * 56, 14);
          ctx.lineTo(sgn * 41, 16);
          ctx.stroke();
        }
        ctx.globalAlpha = 1;
      }
      for (const spot of s.spots) {
        if (spot.part !== "head") continue;
        ctx.save();
        ctx.globalAlpha = (_b = spot.opacity) != null ? _b : 0.85;
        ctx.fillStyle = spot.color;
        ctx.beginPath();
        ctx.ellipse(
          maskShift + spot.x * 52,
          spot.y * 36,
          Math.max(2, spot.rx),
          Math.max(2, spot.ry),
          spot.rotation || 0,
          0,
          Math.PI * 2
        );
        ctx.fill();
        ctx.restore();
      }
      ctx.restore();
      ctx.restore();
      const nowEar = performance.now();
      const earAct = this.idleAct;
      const earActU = earAct && earAct.kind === "ear" ? Math.max(0, Math.min(1, (nowEar - earAct.t0) / earAct.dur)) : 0;
      const lFlick = earAct && earAct.kind === "ear" && earAct.side === -1 ? Math.sin(earActU * Math.PI * 3) * 0.24 * (1 - earActU) : 0;
      const rFlick = earAct && earAct.kind === "ear" && earAct.side === 1 ? Math.sin(earActU * Math.PI * 3) * 0.24 * (1 - earActU) : 0;
      const lTwitch = Math.sin(this.earTwitchLeft * Math.PI) * 0.12 + lFlick + this.groomEarPressLeft * 0.44;
      const rTwitch = Math.sin(this.earTwitchRight * Math.PI) * 0.12 + rFlick + this.groomEarPressRight * 0.44;
      const earPerk = this.earPerkSpring.x;
      const airplaneDrop = Math.max(0, -earPerk) * 11;
      const airplaneSpread = Math.max(0, -earPerk) * 6;
      const earShape = contour.earShape;
      const earScale = contour.earScale;
      const earMountX = (33 * (0.45 + 0.55 * hwScale) + jawSq * 5 + (earShape === "floppy" ? 6.5 : earShape === "folded" ? 3.5 : 0)) * contour.earSpacing;
      const earMountY = -28 - jawSq * 2.5 - (isOval ? 3.5 : 0) + (earShape === "floppy" ? 11.5 : earShape === "folded" ? 5.5 : 0);
      const baseEarRot = earShape === "wide" ? 0.28 : earShape === "folded" ? 0.34 : earShape === "floppy" ? 0.14 : 0.08;
      const softenBase = earShape !== "none" && earShape !== "folded" && earShape !== "floppy";
      const appendEarSubpath = (sideSign, strokeOnly = false) => {
        if (earShape === "round") {
          const r = 17.5;
          ctx.moveTo(sideSign * 1 + Math.cos(Math.PI * 0.92) * r, -2 + Math.sin(Math.PI * 0.92) * r);
          ctx.arc(sideSign * 1, -2, r, Math.PI * 0.92, Math.PI * 2.08);
          if (!strokeOnly) ctx.closePath();
        } else if (earShape === "tall") {
          ctx.moveTo(sideSign * 16, 18);
          ctx.bezierCurveTo(sideSign * 18, -12, sideSign * 11, -38, sideSign * 2, -37);
          ctx.bezierCurveTo(sideSign * -8, -34, sideSign * -15, -14, sideSign * -17, 10);
          if (!strokeOnly) ctx.closePath();
        } else if (earShape === "small") {
          ctx.moveTo(sideSign * 14, 12);
          ctx.bezierCurveTo(sideSign * 14, -4, sideSign * 9, -15, sideSign * 2, -14);
          ctx.bezierCurveTo(sideSign * -6, -13, sideSign * -12, -3, sideSign * -14, 8);
          if (!strokeOnly) ctx.closePath();
        } else if (earShape === "wide") {
          ctx.moveTo(sideSign * 24, 20);
          ctx.bezierCurveTo(sideSign * 28, -8, sideSign * 20, -28, sideSign * 7, -27);
          ctx.bezierCurveTo(sideSign * -8, -23, sideSign * -18, -8, sideSign * -22, 10);
          if (!strokeOnly) ctx.closePath();
        } else if (earShape === "folded") {
          ctx.moveTo(sideSign * -18, 4);
          ctx.bezierCurveTo(sideSign * -13, -11, sideSign * -2, -16, sideSign * 14, -7);
          ctx.bezierCurveTo(sideSign * 21, -2, sideSign * 22, 9, sideSign * 13, 19);
          ctx.bezierCurveTo(sideSign * 7, 23, sideSign * 0, 18, sideSign * -6, 11);
          ctx.quadraticCurveTo(sideSign * -12, 7, sideSign * -18, 4);
          if (!strokeOnly) ctx.closePath();
        } else if (earShape === "floppy") {
          ctx.moveTo(sideSign * -10, -4);
          ctx.bezierCurveTo(sideSign * 2, -12, sideSign * 16, -6, sideSign * 20, 10);
          ctx.bezierCurveTo(sideSign * 25, 29, sideSign * 18, 46, sideSign * 7, 45);
          ctx.bezierCurveTo(sideSign * -5, 44, sideSign * -12, 26, sideSign * -11, 8);
          if (!strokeOnly) ctx.closePath();
        } else {
          ctx.moveTo(sideSign * 19, strokeOnly ? 17 : 20);
          ctx.bezierCurveTo(sideSign * 19, -8, sideSign * 12, -23, sideSign * 3, -21);
          ctx.bezierCurveTo(sideSign * -8, -18, sideSign * -16, -6, sideSign * (strokeOnly ? -19 : -21), strokeOnly ? 5 : 8);
          if (!strokeOnly) ctx.closePath();
        }
      };
      if (s.outlineColor) {
        ctx.save();
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
        if (softenBase) {
          ctx.beginPath();
          ctx.rect(-320, -320, 1280, 1280);
          for (const [sideSign, twitch] of [
            [-1, lTwitch],
            [1, rTwitch]
          ]) {
            ctx.save();
            ctx.translate(hcx, hcy);
            ctx.rotate(this.headTilt);
            ctx.translate(sideSign * (earMountX + airplaneSpread) + this.faceTurnX * 0.18, earMountY + airplaneDrop);
            ctx.rotate(sideSign * (baseEarRot + contour.earTilt - earPerk + twitch));
            ctx.scale(earScale, earScale);
            appendEarSubpath(sideSign, false);
            ctx.restore();
          }
          ctx.clip("evenodd");
        }
        traceBodyPath();
        ctx.strokeStyle = s.outlineColor;
        ctx.lineWidth = 1.8;
        ctx.lineJoin = "round";
        ctx.stroke();
        ctx.restore();
      }
      if (isYuumi) {
        this.drawYuumiChinShadow2D(ctx, hcx, hcy, hwScale, s.isDarkBase);
      }
      ctx.save();
      ctx.translate(hcx, hcy);
      ctx.rotate(this.headTilt);
      const drawCustomEar = (sideSign, twitch) => {
        ctx.save();
        ctx.translate(sideSign * (earMountX + airplaneSpread) + this.faceTurnX * 0.18, earMountY + airplaneDrop);
        ctx.rotate(sideSign * (baseEarRot + contour.earTilt - earPerk + twitch));
        ctx.scale(earScale, earScale);
        const earPath = (strokeOnly = false) => {
          ctx.beginPath();
          appendEarSubpath(sideSign, strokeOnly);
        };
        const baseEarCol = s.pattern === "calico" ? sideSign === -1 ? s.maskColor || s.earOuterColor : s.calicoPatchColor || s.earOuterColor : s.earOuterColor;
        const earTopY = earShape === "tall" ? -37 : earShape === "wide" ? -27 : earShape === "round" ? -19.5 : earShape === "small" ? -14 : earShape === "floppy" ? -10 : -23;
        const earBotY = earShape === "floppy" ? 46 : earShape === "round" ? 3.5 : earShape === "small" ? 11.5 : 17.5;
        const earGrad = ctx.createLinearGradient(
          softenBase ? sideSign * 4 : 0,
          earTopY,
          softenBase ? sideSign * -6 : 0,
          earBotY
        );
        earGrad.addColorStop(0, s.earTipColor || baseEarCol);
        if (softenBase) {
          earGrad.addColorStop(0.58, baseEarCol);
          earGrad.addColorStop(0.78, colorWithAlpha(baseEarCol, 0.5));
          earGrad.addColorStop(0.95, colorWithAlpha(baseEarCol, 0));
        } else {
          earGrad.addColorStop(1, baseEarCol);
        }
        ctx.fillStyle = earGrad;
        earPath(false);
        ctx.fill();
        if (!this.isMacDesktop) {
          ctx.shadowBlur = 0;
          ctx.shadowOffsetY = 0;
        }
        if (s.outlineColor) {
          ctx.strokeStyle = s.outlineColor;
          ctx.lineWidth = 1.85 / Math.max(0.7, earScale);
          ctx.lineCap = "round";
          earPath(true);
          ctx.stroke();
        }
        if (earShape === "folded") {
          ctx.strokeStyle = s.outlineColor || "rgba(0, 0, 0, 0.28)";
          ctx.lineWidth = 1.45 / Math.max(0.7, earScale);
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(sideSign * -11, -3);
          ctx.quadraticCurveTo(sideSign * 2, -6, sideSign * 15, 2);
          ctx.stroke();
        } else if (s.earInnerColor) {
          if (softenBase) {
            const innerTopY = earShape === "tall" ? -24 : earShape === "round" ? -12 : earShape === "small" ? -9 : -13;
            const innerBotY = earShape === "round" ? 2.5 : earShape === "small" ? 6.5 : 10.5;
            const innerGrad = ctx.createLinearGradient(sideSign * 1.5, innerTopY, sideSign * -1.5, innerBotY);
            innerGrad.addColorStop(0, s.earInnerColor);
            innerGrad.addColorStop(0.64, s.earInnerColor);
            innerGrad.addColorStop(0.86, colorWithAlpha(s.earInnerColor, 0.45));
            innerGrad.addColorStop(1, colorWithAlpha(s.earInnerColor, 0));
            ctx.fillStyle = innerGrad;
          } else {
            ctx.fillStyle = s.earInnerColor;
          }
          ctx.beginPath();
          if (earShape === "round") {
            ctx.arc(sideSign * 1, -2, 10.4, Math.PI * 0.94, Math.PI * 2.06);
          } else if (earShape === "tall") {
            ctx.moveTo(sideSign * 9, 9);
            ctx.bezierCurveTo(sideSign * 10, -8, sideSign * 6, -24, sideSign * 1.5, -23);
            ctx.bezierCurveTo(sideSign * -4, -20, sideSign * -8, -6, sideSign * -9, 7);
          } else if (earShape === "small") {
            ctx.moveTo(sideSign * 8, 6);
            ctx.bezierCurveTo(sideSign * 8, -2, sideSign * 5, -9, sideSign * 1, -8);
            ctx.bezierCurveTo(sideSign * -3, -7, sideSign * -7, -1, sideSign * -7, 5);
          } else if (earShape === "floppy") {
            ctx.ellipse(sideSign * 4, 22, 6.2, 13.5, sideSign * -0.1, 0, Math.PI * 2);
          } else {
            ctx.moveTo(sideSign * 11, 10);
            ctx.bezierCurveTo(sideSign * 11, -3, sideSign * 7, -13, sideSign * 2, -11);
            ctx.bezierCurveTo(sideSign * -4, -9, sideSign * -9, -1, sideSign * -10, 8);
          }
          ctx.closePath();
          ctx.fill();
        }
        if (s.earTuftColor && earShape !== "folded" && earShape !== "floppy") {
          ctx.strokeStyle = s.earTuftColor;
          ctx.lineWidth = 1.5;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(sideSign * -6, 6);
          ctx.quadraticCurveTo(sideSign * -1, 3, sideSign * 5, 6);
          ctx.moveTo(sideSign * -3, 10);
          ctx.quadraticCurveTo(sideSign * 2, 7.5, sideSign * 7, 10);
          ctx.stroke();
        }
        ctx.restore();
      };
      this.drawHeadphonesBack(ctx);
      if (earShape !== "none") {
        drawCustomEar(-1, lTwitch);
        drawCustomEar(1, rTwitch);
      }
      if (!this.isMacDesktop) {
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 0;
      }
      const wShift = this.faceTurnX * 0.72;
      const blushFloor = contour.blushAlways ? 0.62 : 0;
      const customBlushAmt = Math.max(
        blushFloor,
        this.squintAmount,
        this.chinAmount * 1.15,
        this.kneadAmount * 0.85,
        this.treatBlissAmt * 1.25
      );
      const blushX = 30 * (0.55 + 0.45 * contour.eyeSpacing);
      const blushY = 13 + contour.eyeOffsetY * 6;
      const bScale = contour.blushScale;
      if (s.blushColor && customBlushAmt > 0.12) {
        ctx.save();
        ctx.globalAlpha = 0.42 * Math.min(1.25, customBlushAmt);
        ctx.fillStyle = s.blushColor;
        ctx.beginPath();
        ctx.ellipse(wShift - blushX, blushY, 8.5 * bScale, 4.6 * bScale, -0.08, 0, Math.PI * 2);
        ctx.ellipse(wShift + blushX, blushY, 8.5 * bScale, 4.6 * bScale, 0.08, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else if (this.chinAmount > 0.2 || this.treatBlissAmt > 0.16 || contour.blushAlways) {
        ctx.save();
        ctx.globalAlpha = Math.max(contour.blushAlways ? 0.28 : 0, 0.24 * this.chinAmount, 0.34 * this.treatBlissAmt);
        ctx.fillStyle = "#ffa8ba";
        ctx.beginPath();
        ctx.ellipse(wShift - blushX, blushY + 1, 7.5 * bScale, 4 * bScale, -0.08, 0, Math.PI * 2);
        ctx.ellipse(wShift + blushX, blushY + 1, 7.5 * bScale, 4 * bScale, 0.08, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      const customMouthOpen = Math.max(this.yawnAmount, this.tailYowlAmount);
      const customNoseWiggleY = -1.4 * this.boopCrossEye - 1.3 * Math.max(this.yawnAmount, this.tailYowlAmount * 0.85);
      const noseBaseY = 11.4 + contour.noseOffsetY * 7 + customNoseWiggleY;
      const nScale = contour.noseScale;
      if (s.noseColor && contour.noseShape !== "none") {
        ctx.save();
        ctx.translate(wShift, noseBaseY);
        ctx.scale(nScale, nScale);
        ctx.fillStyle = s.noseColor;
        ctx.beginPath();
        if (contour.noseShape === "round") {
          ctx.ellipse(0, 0, 4.3, 3.3, 0, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = "rgba(255,255,255,0.32)";
          ctx.beginPath();
          ctx.ellipse(-1.2, -1, 1.3, 0.8, -0.2, 0, Math.PI * 2);
          ctx.fill();
        } else if (contour.noseShape === "wide") {
          ctx.moveTo(-6.2, -1.8);
          ctx.quadraticCurveTo(0, -3.2, 6.2, -1.8);
          ctx.quadraticCurveTo(5.2, 2.8, 0, 3.4);
          ctx.quadraticCurveTo(-5.2, 2.8, -6.2, -1.8);
          ctx.closePath();
          ctx.fill();
        } else if (contour.noseShape === "small") {
          ctx.ellipse(0, 0, 2.6, 2, 0, 0, Math.PI * 2);
          ctx.fill();
        } else {
          ctx.moveTo(-4.1, -1.8);
          ctx.quadraticCurveTo(0, -2.9, 4.1, -1.8);
          ctx.quadraticCurveTo(3.2, 2.4, 0, 2.9);
          ctx.quadraticCurveTo(-3.2, 2.4, -4.1, -1.8);
          ctx.closePath();
          ctx.fill();
        }
        ctx.restore();
      }
      const mouthBaseY = 16.6 + contour.mouthOffsetY * 7;
      const mScale = contour.mouthScale;
      if (s.mouthColor && contour.mouthShape !== "none" && customMouthOpen < 0.12) {
        ctx.save();
        ctx.globalAlpha = 1 - customMouthOpen / 0.12;
        ctx.translate(wShift, mouthBaseY);
        ctx.scale(mScale, mScale);
        ctx.strokeStyle = s.mouthColor;
        ctx.lineWidth = 1.35 / Math.max(0.75, Math.sqrt(mScale));
        ctx.lineCap = "round";
        if (contour.mouthShape === "smile") {
          ctx.beginPath();
          ctx.moveTo(-6.2, -0.5);
          ctx.quadraticCurveTo(0, 4.6, 6.2, -0.5);
          ctx.stroke();
        } else if (contour.mouthShape === "flat") {
          ctx.beginPath();
          ctx.moveTo(-5.8, 0.6);
          ctx.quadraticCurveTo(0, 0.2, 5.8, 0.6);
          ctx.stroke();
        } else {
          if (contour.mouthShape === "blep") {
            ctx.fillStyle = "#f489a0";
            ctx.beginPath();
            ctx.moveTo(-2.7, 0.6);
            ctx.bezierCurveTo(-3, 5.6, 3, 5.6, 2.7, 0.6);
            ctx.closePath();
            ctx.fill();
            ctx.strokeStyle = "#d4667e";
            ctx.lineWidth = 0.9;
            ctx.stroke();
            ctx.strokeStyle = s.mouthColor;
            ctx.lineWidth = 1.35 / Math.max(0.75, Math.sqrt(mScale));
          }
          ctx.beginPath();
          ctx.moveTo(-5.8, 0);
          ctx.quadraticCurveTo(-2.9, 3, 0, -0.2);
          ctx.quadraticCurveTo(2.9, 3, 5.8, 0);
          ctx.stroke();
        }
        ctx.restore();
      }
      this.drawYawnOrLickMouth(ctx, wShift, s.mouthColor || s.outlineColor || "#3a232b");
      if (contour.whiskerLength > 0.01) {
        const whiskerAnchorX = 34 * (0.55 + 0.45 * hwScale);
        ctx.strokeStyle = s.whiskerColor;
        ctx.lineWidth = 1.1;
        ctx.lineCap = "round";
        const leftLen = Math.max(8, 12 - this.faceTurnX * 0.55) * contour.whiskerLength;
        const rightLen = Math.max(8, 12 + this.faceTurnX * 0.55) * contour.whiskerLength;
        for (let i = 0; i < 3; i++) {
          const wy = 16 + i * 5;
          const slant = (2 + i * 1.1) * Math.min(1.25, contour.whiskerLength);
          ctx.beginPath();
          ctx.moveTo(-whiskerAnchorX + wShift, wy);
          ctx.lineTo(-whiskerAnchorX + wShift - leftLen, wy + slant);
          ctx.stroke();
          ctx.beginPath();
          ctx.moveTo(whiskerAnchorX + wShift, wy);
          ctx.lineTo(whiskerAnchorX + wShift + rightLen, wy + slant);
          ctx.stroke();
        }
      }
      this.drawCustomEyes(ctx, s, wShift, -1 + contour.eyeOffsetY * 11);
      this.drawHeadphonesFront(ctx);
      ctx.restore();
      ctx.restore();
    }
    drawCustomEyes(ctx, s, cx, eyeY) {
      var _a;
      const nowEye = performance.now();
      const slowBlinkVal = this.idleAct && this.idleAct.kind === "slowBlink" ? 0.92 * Math.sin(Math.max(0, Math.min(1, (nowEye - this.idleAct.t0) / this.idleAct.dur)) * Math.PI) : 0;
      const blinkVal = Math.max(this.isBlinking ? 1 - Math.abs(this.blinkProgress - 1) : 0, slowBlinkVal);
      const yawnClose = Math.min(1, this.yawnAmount * 1.45);
      const stretchClose = Math.min(1, this.stretchAmount * 1.25);
      const groomClose = Math.min(0.85, this.groomAmount * 0.95);
      const closedness = Math.max(
        blinkVal,
        this.squintAmount * 0.85,
        this.privacyClose,
        this.sleepAmount,
        this.dozeLidClose,
        yawnClose,
        stretchClose,
        groomClose
      );
      const curious = Math.min(1, this.curiousAmount);
      const scruff = Math.min(1, this.scruffAmount);
      const cross = this.crossAmount;
      const contour = s.contour;
      const eScale = contour.eyeScale;
      const eAspect = contour.eyeAspect;
      const eyeXs = [cx - 23 * contour.eyeSpacing, cx + 23 * contour.eyeSpacing];
      const rx = (14.8 * eScale + this.typingHunch * 1) * (1 + curious * 0.06 + scruff * 0.09);
      const ry = (13.4 * eScale * eAspect - this.typingHunch * 0.5) * (1 + curious * 0.09 + scruff * 0.13);
      for (let idx = 0; idx < 2; idx++) {
        const side = idx === 0 ? -1 : 1;
        ctx.save();
        ctx.translate(eyeXs[idx], eyeY);
        if (this.privacyClose > 0.45 || this.sleepAmount > 0.52) {
          ctx.strokeStyle = s.squintColor;
          ctx.lineWidth = 2.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-13.5 * eScale, -0.5);
          ctx.quadraticCurveTo(0, 5.2 * eScale, 13.5 * eScale, -0.5);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        const forceOpen = this.boopCrossEye > 0.05 || this.dizzyAmount > 0.05;
        if (!forceOpen && (yawnClose > 0.48 || stretchClose > 0.52 || this.treatBlissAmt > 0.36 || this.chinAmount > 0.36 && blinkVal < 0.3)) {
          ctx.strokeStyle = s.squintColor;
          ctx.lineWidth = 2.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-12.5 * eScale, 2.2);
          ctx.quadraticCurveTo(0, -4.8 * eScale, 12.5 * eScale, 2.2);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        if (!forceOpen && (this.squintAmount > 0.38 || groomClose > 0.48) && blinkVal < 0.3) {
          if (s.squintGlowColor) {
            ctx.strokeStyle = s.squintGlowColor;
            ctx.lineWidth = 4.4;
            ctx.lineCap = "round";
            ctx.beginPath();
            ctx.moveTo(-12.5 * eScale, 0.2);
            ctx.quadraticCurveTo(0, 2.2 * eScale, 12.5 * eScale, 1.8);
            ctx.stroke();
          }
          ctx.strokeStyle = s.squintColor;
          ctx.lineWidth = 2.8;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-13.5 * eScale, -0.5);
          ctx.quadraticCurveTo(0, 1.4 * eScale, 13.5 * eScale, 1.2);
          ctx.stroke();
          ctx.restore();
          continue;
        }
        const closednessEff = this.dizzyAmount > 0.05 ? 0 : closedness;
        const openRy = Math.max(1.2, ry * (1 - closednessEff));
        const curiousTilt = (idx === 0 ? -0.1 : 0.1) * (0.25 + this.typingHunch * 0.75) * (1 - scruff * 0.8);
        ctx.rotate(curiousTilt - side * contour.eyeTilt);
        const restSquint = this.dizzyAmount > 0.2 ? 0 : contour.eyeSquint;
        const lidEff = this.dizzyAmount > 0.2 ? 0 : Math.max(cross, this.tailGlanceAmount * 0.45, this.treatImpatientAmt * 0.62);
        const hasLid = lidEff > 0.04 || restSquint > 0.02;
        const restDrop = -openRy + openRy * 1.12 * restSquint;
        const innerDrop = Math.max(restDrop, -openRy + openRy * 0.9 * lidEff);
        const outerDrop = Math.max(restDrop, -openRy + openRy * 0.56 * lidEff);
        const leftDrop = idx === 0 ? outerDrop : innerDrop;
        const rightDrop = idx === 0 ? innerDrop : outerDrop;
        const useCustomEyeliner = Boolean(s.eyeEyeliner) && this.dizzyAmount < 0.5 && openRy > 2.6 && !hasLid;
        ctx.save();
        if (useCustomEyeliner) {
          this.applyYuumiEyelinerClip2D(ctx, rx, openRy, side);
        }
        if (hasLid) {
          ctx.beginPath();
          ctx.moveTo(-rx - 4, leftDrop);
          ctx.lineTo(rx + 4, rightDrop);
          ctx.lineTo(rx + 4, openRy + 4);
          ctx.lineTo(-rx - 4, openRy + 4);
          ctx.closePath();
          ctx.clip();
        }
        const eyeTopCol = idx === 1 ? s.rightEyeColorTop : s.eyeColorTop;
        const eyeBotCol = idx === 1 ? s.rightEyeColorBottom : s.eyeColorBottom;
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, openRy, 0, 0, Math.PI * 2);
        if (eyeTopCol === eyeBotCol) {
          ctx.fillStyle = eyeTopCol;
          ctx.fill();
        } else {
          ctx.save();
          ctx.scale(1, openRy);
          ctx.fillStyle = this.cachedLinearGradient(
            `custom:iris:${eyeTopCol}|${eyeBotCol}`,
            0,
            -1,
            0,
            1,
            [
              [0, eyeTopCol],
              [1, eyeBotCol]
            ]
          );
          ctx.fill();
          ctx.restore();
        }
        ctx.save();
        ctx.beginPath();
        ctx.ellipse(0, 0, rx, openRy, 0, 0, Math.PI * 2);
        ctx.clip();
        if (openRy > 3.2) {
          const normalAlpha = 1 - this.dizzyAmount;
          if (normalAlpha > 0.02) {
            ctx.save();
            if (normalAlpha < 0.99) ctx.globalAlpha *= normalAlpha;
            const boopShrink = 1 - this.boopCrossEye * 0.26;
            const pMul = contour.pupilScale * eScale;
            const pShape = contour.pupilShape;
            let pupilRx;
            let pupilRy;
            if (pShape === "round") {
              const rP = (10.6 + curious * 1.1 + scruff * 1 + this.typingEnergy * 0.35) * pMul * (1 - cross * 0.16) * boopShrink;
              const maxR = Math.max(2.6, Math.min(rx - 1, openRy - 0.8));
              const rCircle = Math.min(maxR, rP);
              pupilRx = rCircle;
              pupilRy = rCircle;
            } else if (pShape === "slit") {
              pupilRx = Math.min(
                rx - 2.4,
                (2.8 + curious * 4.6 + scruff * 3.8 + this.typingEnergy * 0.4) * pMul * (1 - cross * 0.35) * boopShrink
              );
              pupilRy = Math.min(
                openRy - 1,
                (9.8 + curious * 1.4 + scruff * 1.6) * pMul * eAspect * boopShrink
              );
            } else if (pShape === "dot") {
              const rDot = (4 + curious * 1.8 + scruff * 1.6) * pMul * boopShrink;
              pupilRx = Math.min(rx - 2.4, rDot);
              pupilRy = Math.min(openRy - 1.4, rDot);
            } else {
              pupilRx = Math.min(
                rx - 2.4,
                (6.2 + curious * 4.2 + scruff * 3.4 + this.typingEnergy * 0.8) * pMul * (1 - cross * 0.34) * boopShrink
              );
              pupilRy = Math.min(
                openRy - 1.4,
                (8.8 + curious * 1.9 + scruff * 2.2) * pMul * eAspect * (1 - cross * 0.08) * boopShrink
              );
            }
            const maxTravelX = Math.max(pShape === "round" ? 1.4 : 2, rx - pupilRx - (pShape === "round" ? 0.9 : 1));
            const maxTravelY = Math.max(pShape === "round" ? 0.8 : 1.8, openRy - pupilRy - (pShape === "round" ? 0.5 : 0.6));
            const crossEyeDir = idx === 0 ? 1 : -1;
            const gazeXEff = this.eyeLookX * (1 - this.boopCrossEye) + crossEyeDir * 1 * this.boopCrossEye;
            const gazeYEff = this.eyeLookY * (1 - this.boopCrossEye) + 0.48 * this.boopCrossEye;
            const px = Math.max(-maxTravelX, Math.min(maxTravelX, gazeXEff * maxTravelX));
            const py = Math.max(-maxTravelY, Math.min(maxTravelY, gazeYEff * maxTravelY));
            ctx.fillStyle = s.pupilColor;
            ctx.beginPath();
            if (pShape === "slit") {
              ctx.moveTo(px, py - pupilRy);
              ctx.quadraticCurveTo(px + pupilRx * 1.35, py, px, py + pupilRy);
              ctx.quadraticCurveTo(px - pupilRx * 1.35, py, px, py - pupilRy);
              ctx.closePath();
            } else {
              ctx.ellipse(px, py, pupilRx, pupilRy, 0, 0, Math.PI * 2);
            }
            ctx.fill();
            const sparkleBoost = Math.max(curious, scruff * 0.75, this.boopCrossEye * 0.65);
            const catchStyle = (_a = s.eyeCatchlightStyle) != null ? _a : s.eyeCatchlight ? "double" : "none";
            if (catchStyle !== "none" || sparkleBoost > 0.25) {
              const ca = catchStyle !== "none" ? 0.94 : Math.min(0.92, sparkleBoost * 0.95);
              if (catchStyle === "star") {
                const sr = Math.min(6 * eScale, Math.max(4.5 * eScale, Math.min(pupilRx, pupilRy) * 0.7)) * (1 + sparkleBoost * 0.12);
                ctx.fillStyle = `rgba(255, 255, 255, ${ca.toFixed(2)})`;
                ctx.beginPath();
                for (let k = 0; k < 8; k++) {
                  const ang = k / 8 * Math.PI * 2 - Math.PI / 2;
                  const rad = k % 2 === 0 ? sr : sr * 0.3;
                  const sx = px + Math.cos(ang) * rad;
                  const sy = py + Math.sin(ang) * rad;
                  if (k === 0) ctx.moveTo(sx, sy);
                  else ctx.lineTo(sx, sy);
                }
                ctx.closePath();
                ctx.fill();
                ctx.fillStyle = `rgba(255, 255, 255, ${(ca * 0.92).toFixed(2)})`;
                ctx.beginPath();
                ctx.arc(
                  px - (4.7 + sparkleBoost * 0.4) * eScale,
                  py - (4.6 + sparkleBoost * 0.3) * eScale,
                  (1.45 + sparkleBoost * 0.3) * Math.max(0.7, eScale),
                  0,
                  Math.PI * 2
                );
                ctx.fill();
                ctx.fillStyle = `rgba(255, 255, 255, ${(ca * 0.76).toFixed(2)})`;
                ctx.beginPath();
                ctx.arc(
                  px + 4.1 * eScale,
                  py + 4 * eScale,
                  (0.95 + sparkleBoost * 0.25) * Math.max(0.7, eScale),
                  0,
                  Math.PI * 2
                );
                ctx.fill();
              } else {
                const isSingle = catchStyle === "single";
                ctx.fillStyle = `rgba(255, 255, 255, ${ca.toFixed(2)})`;
                ctx.beginPath();
                ctx.arc(
                  px - ((isSingle ? 2.8 : 3.6) + sparkleBoost * 0.8) * eScale,
                  py - ((isSingle ? 3.4 : 4) + sparkleBoost * 0.5) * eScale,
                  ((isSingle ? 2.15 : 2.5) + sparkleBoost * 0.7) * Math.max(0.7, eScale),
                  0,
                  Math.PI * 2
                );
                ctx.fill();
                if (!isSingle) {
                  ctx.fillStyle = `rgba(255, 255, 255, ${(ca * 0.76).toFixed(2)})`;
                  ctx.beginPath();
                  ctx.arc(px + 3.2 * eScale, py + 3.2 * eScale, (1.2 + sparkleBoost * 0.4) * Math.max(0.7, eScale), 0, Math.PI * 2);
                  ctx.fill();
                }
              }
            }
            ctx.restore();
          }
          if (this.dizzyAmount > 0.02) {
            this.drawDizzySpiralEye(ctx, rx, openRy, side, s.pupilColor, this.dizzyAmount);
          }
        }
        ctx.restore();
        if (s.eyeRimColor && openRy > 2.2) {
          ctx.strokeStyle = s.eyeRimColor;
          ctx.lineWidth = 1.25;
          ctx.beginPath();
          ctx.ellipse(0, 0, rx, openRy, 0, 0, Math.PI * 2);
          ctx.stroke();
        }
        ctx.restore();
        if (useCustomEyeliner) {
          const lashCol = s.isDarkBase ? "#0b0c10" : s.squintColor || "#212533";
          this.strokeYuumiEyeliner2D(ctx, rx, openRy, side, lashCol);
        }
        if (hasLid && openRy > 2.2) {
          ctx.save();
          ctx.beginPath();
          ctx.ellipse(0, 0, rx + 0.9, openRy + 0.9, 0, 0, Math.PI * 2);
          ctx.clip();
          ctx.strokeStyle = s.eyeRimColor || s.outlineColor || "#262426";
          ctx.lineWidth = 1.9;
          ctx.lineCap = "round";
          ctx.beginPath();
          ctx.moveTo(-rx - 2, leftDrop);
          ctx.lineTo(rx + 2, rightDrop);
          ctx.stroke();
          ctx.restore();
        }
        ctx.restore();
        if (contour.eyebrowStyle !== "none") {
          ctx.save();
          const browY = eyeY - ry - 5.5;
          ctx.translate(eyeXs[idx], browY);
          ctx.fillStyle = s.eyebrowColor;
          ctx.strokeStyle = s.eyebrowColor;
          ctx.lineCap = "round";
          if (contour.eyebrowStyle === "thick") {
            ctx.beginPath();
            ctx.ellipse(side * -1.5, 0, 5.4 * eScale, 3.3 * eScale, side * -0.18, 0, Math.PI * 2);
            ctx.fill();
          } else if (contour.eyebrowStyle === "angry") {
            ctx.lineWidth = 2.6;
            ctx.beginPath();
            ctx.moveTo(side * -9.5 * eScale, 2.8);
            ctx.lineTo(side * 9.5 * eScale, -3);
            ctx.stroke();
          } else if (contour.eyebrowStyle === "worried") {
            ctx.lineWidth = 2.3;
            ctx.beginPath();
            ctx.moveTo(side * -9 * eScale, -2.6);
            ctx.quadraticCurveTo(0, -1, side * 9.5 * eScale, 2.8);
            ctx.stroke();
          } else {
            ctx.lineWidth = 2;
            ctx.beginPath();
            ctx.moveTo(side * -9.5 * eScale, 1.2);
            ctx.quadraticCurveTo(0, -3.4, side * 9.5 * eScale, 1.4);
            ctx.stroke();
          }
          ctx.restore();
        }
      }
    }
    drawCustomPlumpArm(ctx, s, side, sx, sy, px, py, squash, withCrease, isSmear = false) {
      var _a;
      if (s.isDarkBase && s.bellyBibColor) {
        sx += side === "left" ? -5 : 5;
      }
      const dx = px - sx;
      const dy = py - sy;
      const len = Math.max(1, Math.hypot(dx, dy));
      const ux = dx / len;
      const uy = dy / len;
      const nx = -uy;
      const ny = ux;
      const wristDist = Math.max(6, len - 8);
      const wx = sx + ux * wristDist;
      const wy = sy + uy * wristDist;
      const rShoulder = s.isDarkBase && s.bellyBibColor ? 13.8 : 15.2;
      const rWrist = 10.8;
      const pawRx = 14.8 * (1 + squash * 0.14);
      const pawRy = 12 * (1 - squash * 0.12);
      const bowSide = side === "left" ? -1 : 1;
      const bowAmp = Math.min(7.5, len * 0.052);
      const midX = (sx + wx) * 0.5 + bowSide * bowAmp * Math.abs(uy);
      const midY = (sy + wy) * 0.5 + bowAmp * 0.45 * Math.abs(ux);
      ctx.save();
      const traceArmPath = () => {
        ctx.beginPath();
        ctx.moveTo(sx + nx * rShoulder, sy + ny * rShoulder);
        ctx.quadraticCurveTo(
          midX + nx * (rShoulder * 0.86),
          midY + ny * (rShoulder * 0.86),
          wx + nx * rWrist,
          wy + ny * rWrist
        );
        ctx.lineTo(wx - nx * rWrist, wy - ny * rWrist);
        ctx.quadraticCurveTo(
          midX - nx * (rShoulder * 0.86),
          midY - ny * (rShoulder * 0.86),
          sx - nx * rShoulder,
          sy - ny * rShoulder
        );
        ctx.closePath();
      };
      const calicoPatchTone = s.pattern === "calico" ? side === "left" ? s.maskColor || "#ea9446" : s.calicoPatchColor || "#3c3634" : null;
      const flankTone = calicoPatchTone ? calicoPatchTone : s.flankColor && s.pattern !== "bicolor" ? blendHex(s.furSecondaryColor, s.flankColor, 0.45) : s.furColor;
      const contrastingArm = s.armColor.toLowerCase() !== s.furColor.toLowerCase();
      let armKey;
      let armStops;
      if (isSmear) {
        armKey = `custom:arm:smear:${s.armColor}|${s.pawColor}`;
        armStops = [
          [0, colorWithAlpha(s.armColor, 0)],
          [0.45, colorWithAlpha(s.armColor, 0)],
          [0.75, colorWithAlpha(s.armColor, 0.56)],
          [1, colorWithAlpha(s.pawColor, 0.84)]
        ];
      } else if (calicoPatchTone) {
        armKey = `custom:arm:calico:${calicoPatchTone}|${s.armColor}`;
        armStops = [
          [0, colorWithAlpha(calicoPatchTone, 0)],
          [0.09, colorWithAlpha(calicoPatchTone, 1)],
          [0.28, colorWithAlpha(calicoPatchTone, 1)],
          [0.46, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.armColor, 1)]
        ];
      } else if (contrastingArm) {
        const midMocha = blendHex(flankTone, s.armColor, 0.55);
        armKey = `custom:arm:cp:${flankTone}|${s.armColor}|${s.pawColor}`;
        armStops = [
          [0, colorWithAlpha(flankTone, 0)],
          [0.11, colorWithAlpha(flankTone, 1)],
          [0.24, colorWithAlpha(flankTone, 1)],
          [0.56, colorWithAlpha(midMocha, 1)],
          [0.84, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.pawColor, 1)]
        ];
      } else if (s.isDarkBase) {
        armKey = `custom:arm:dark:${s.armColor}`;
        armStops = [
          [0, colorWithAlpha(s.armColor, 0)],
          [0.04, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.armColor, 1)]
        ];
      } else {
        armKey = `custom:arm:light:${s.armColor}`;
        armStops = [
          [0, colorWithAlpha(s.armColor, 0)],
          [0.1, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.armColor, 1)]
        ];
      }
      traceArmPath();
      this.fillPathWithLinearGradient(ctx, sx, sy, px, py, armKey, armStops);
      const armPart = side === "left" ? "leftArm" : "rightArm";
      const armSpots = isSmear ? [] : s.spots.filter((sp) => sp.part === armPart);
      if (!isSmear && side === "right" && armSpots.length === 0 && s.pattern === "bicolor" && s.maskColor && len > 26) {
        ctx.save();
        traceArmPath();
        ctx.clip();
        const spotX = sx + ux * (len * 0.64) + nx * 2;
        const spotY = sy + uy * (len * 0.64) + ny * 2;
        const armAngle = Math.atan2(dy, dx);
        ctx.fillStyle = colorWithAlpha(s.maskColor, 0.88);
        ctx.beginPath();
        ctx.ellipse(spotX, spotY, Math.min(13.5, len * 0.16), 8.2, armAngle, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else if (armSpots.length > 0 && len > 24) {
        const armAng = Math.atan2(dy, dx);
        ctx.save();
        traceArmPath();
        ctx.clip();
        for (const sp of armSpots) {
          const frac = Math.max(0.1, Math.min(0.9, sp.x));
          ctx.fillStyle = colorWithAlpha(sp.color, (_a = sp.opacity) != null ? _a : 0.85);
          ctx.beginPath();
          ctx.ellipse(
            sx + ux * (len * frac) + nx * sp.y,
            sy + uy * (len * frac) + ny * sp.y,
            Math.max(2, sp.rx),
            Math.max(2, sp.ry),
            armAng + (sp.rotation || 0),
            0,
            Math.PI * 2
          );
          ctx.fill();
        }
        ctx.restore();
      }
      ctx.save();
      if (!isSmear && !s.isDarkBase && !this.chromaKeyBg && !this.isMacDesktop) {
        ctx.shadowColor = "rgba(36, 32, 30, 0.22)";
        ctx.shadowBlur = 0;
        ctx.shadowOffsetY = 1.5;
      }
      ctx.fillStyle = s.pawColor;
      ctx.beginPath();
      ctx.ellipse(px, py, pawRx, pawRy, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
      const edgeColor = s.pawOutlineColor || s.outlineColor;
      if (!isSmear && edgeColor) {
        ctx.lineWidth = 1.65;
        ctx.lineCap = "round";
        const startFrac = withCrease ? 0.22 : 0.16;
        const edgeStops = [
          [0, colorWithAlpha(edgeColor, 0)],
          [0.28, colorWithAlpha(edgeColor, 0.74)],
          [1, colorWithAlpha(edgeColor, 0.9)]
        ];
        for (const sgn of [-1, 1]) {
          const p0x = sx + nx * sgn * rShoulder;
          const p0y = sy + ny * sgn * rShoulder;
          const p1x = midX + nx * sgn * (rShoulder * 0.86);
          const p1y = midY + ny * sgn * (rShoulder * 0.86);
          const p2x = wx + nx * sgn * rWrist;
          const p2y = wy + ny * sgn * rWrist;
          const q0x = p0x + (p1x - p0x) * startFrac;
          const q0y = p0y + (p1y - p0y) * startFrac;
          const q1x = p1x + (p2x - p1x) * startFrac;
          const q1y = p1y + (p2y - p1y) * startFrac;
          const esx = q0x + (q1x - q0x) * startFrac;
          const esy = q0y + (q1y - q0y) * startFrac;
          ctx.beginPath();
          ctx.moveTo(esx, esy);
          ctx.quadraticCurveTo(q1x, q1y, p2x, p2y);
          this.strokePathWithLinearGradient(
            ctx,
            esx,
            esy,
            p2x,
            p2y,
            `custom:armEdge:${edgeColor}`,
            edgeStops,
            12
          );
        }
        const pawAng = Math.atan2(dy, dx);
        ctx.strokeStyle = colorWithAlpha(edgeColor, 0.92);
        ctx.beginPath();
        ctx.ellipse(px, py, pawRx, pawRy, 0, pawAng - Math.PI * 0.62, pawAng + Math.PI * 0.62);
        ctx.stroke();
      } else if (!isSmear && s.armCreaseColor && withCrease && len > 28) {
        const creaseStops = [
          [0, colorWithAlpha(s.armCreaseColor, 0)],
          [0.26, colorWithAlpha(s.armCreaseColor, 0.85)],
          [0.84, colorWithAlpha(s.armCreaseColor, 0.72)],
          [1, colorWithAlpha(s.armCreaseColor, 0)]
        ];
        ctx.lineWidth = 1.3;
        ctx.lineCap = "round";
        for (const sgn of [-1, 1]) {
          const csx = sx + ux * (len * 0.2) + nx * sgn * (rShoulder * 0.86);
          const csy = sy + uy * (len * 0.2) + ny * sgn * (rShoulder * 0.86);
          const cex = sx + ux * (len * 0.78) + nx * sgn * (rWrist * 1.02);
          const cey = sy + uy * (len * 0.78) + ny * sgn * (rWrist * 1.02);
          ctx.beginPath();
          ctx.moveTo(csx, csy);
          ctx.lineTo(cex, cey);
          this.strokePathWithLinearGradient(
            ctx,
            csx,
            csy,
            cex,
            cey,
            `custom:armCrease:${s.armCreaseColor}`,
            creaseStops,
            12
          );
        }
      }
      ctx.restore();
    }
    drawCustomBentArm(ctx, s, paw, breath, alpha) {
      var _a;
      const sh = this.getLiveShoulder(paw, breath);
      const cp = this.getLiveCurledPawPos(paw, breath);
      const sign = paw.side === "left" ? -1 : 1;
      const elbowX = sh.x + sign * 8;
      const elbowY = cp.y + 8;
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      const calicoPatchTone = s.pattern === "calico" ? paw.side === "left" ? s.maskColor || "#ea9446" : s.calicoPatchColor || "#3c3634" : null;
      const flankTone = calicoPatchTone ? calicoPatchTone : s.flankColor && s.pattern !== "bicolor" ? blendHex(s.furSecondaryColor, s.flankColor, 0.45) : s.furColor;
      const contrastingArm = s.armColor.toLowerCase() !== s.furColor.toLowerCase();
      let bentKey;
      let bentStops;
      if (calicoPatchTone) {
        bentKey = `custom:bent:calico:${calicoPatchTone}|${s.armColor}`;
        bentStops = [
          [0, colorWithAlpha(calicoPatchTone, 0)],
          [0.16, colorWithAlpha(calicoPatchTone, 1)],
          [0.45, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.armColor, 1)]
        ];
      } else if (contrastingArm) {
        const midMocha = blendHex(flankTone, s.armColor, 0.55);
        bentKey = `custom:bent:cp:${flankTone}|${s.armColor}|${s.pawColor}`;
        bentStops = [
          [0, colorWithAlpha(flankTone, 0)],
          [0.18, colorWithAlpha(flankTone, 1)],
          [0.56, colorWithAlpha(midMocha, 1)],
          [0.86, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.pawColor, 1)]
        ];
      } else {
        bentKey = `custom:bent:solid:${s.armColor}`;
        bentStops = [
          [0, colorWithAlpha(s.armColor, 0)],
          [0.16, colorWithAlpha(s.armColor, 1)],
          [1, colorWithAlpha(s.armColor, 1)]
        ];
      }
      ctx.lineWidth = 21;
      ctx.beginPath();
      ctx.moveTo(sh.x, sh.y);
      ctx.quadraticCurveTo(elbowX, elbowY, cp.x, cp.y);
      this.strokePathWithLinearGradient(ctx, sh.x, sh.y, cp.x, cp.y, bentKey, bentStops, 8);
      const armPart = paw.side === "left" ? "leftArm" : "rightArm";
      for (const sp of s.spots) {
        if (sp.part !== armPart) continue;
        ctx.save();
        ctx.fillStyle = colorWithAlpha(sp.color, (_a = sp.opacity) != null ? _a : 0.82);
        ctx.beginPath();
        ctx.ellipse((elbowX + cp.x) * 0.5, (elbowY + cp.y) * 0.5, Math.min(8, sp.rx), Math.min(6, sp.ry), -0.3 * sign, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      ctx.fillStyle = s.pawColor;
      ctx.beginPath();
      ctx.ellipse(cp.x, cp.y, 12.8, 11.2, sign * 0.2, 0, Math.PI * 2);
      ctx.fill();
      const outlineCol = s.pawOutlineColor || s.legLineColor;
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      ctx.moveTo(elbowX + sign * 8, elbowY - 16);
      ctx.quadraticCurveTo(elbowX + sign * 4, elbowY + 12, cp.x + sign * 2, cp.y + 10);
      ctx.quadraticCurveTo(cp.x - sign * 11, cp.y + 8, cp.x - sign * 12, cp.y - 4);
      this.strokePathWithLinearGradient(
        ctx,
        elbowX,
        elbowY - 12,
        cp.x,
        cp.y + 12,
        `custom:bentOutline:${outlineCol}`,
        [
          [0, colorWithAlpha(outlineCol, 0)],
          [0.28, colorWithAlpha(outlineCol, 0.68)],
          [0.86, colorWithAlpha(outlineCol, 0.78)],
          [1, colorWithAlpha(outlineCol, 0.35)]
        ],
        8
      );
      ctx.restore();
    }
    drawCustomIdleLegDetails(ctx, s, paw, topSp, midSp, botSp, sign, outerTopX, outerBotX, innerTopX, innerBotX) {
      var _a;
      const armPart = paw.side === "left" ? "leftArm" : "rightArm";
      for (const sp of s.spots) {
        if (sp.part !== armPart) continue;
        ctx.save();
        ctx.globalAlpha = (_a = sp.opacity) != null ? _a : 0.82;
        ctx.fillStyle = sp.color;
        ctx.beginPath();
        ctx.ellipse(midSp.x + sign * 21, midSp.y + (sp.x - 0.5) * 28, Math.max(3, sp.rx * 0.8), Math.max(3, sp.ry * 1.1), 0.2 * sign, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      if (s.pawColor !== s.furColor) {
        ctx.save();
        ctx.fillStyle = s.pawColor;
        ctx.beginPath();
        ctx.ellipse(botSp.x + sign * 22, botSp.y - 4, 13.5, 9.5, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
      ctx.strokeStyle = s.legLineColor;
      ctx.lineWidth = 1.5;
      ctx.lineCap = "round";
      ctx.beginPath();
      ctx.moveTo(outerTopX, topSp.y);
      ctx.quadraticCurveTo(midSp.x + sign * 41, midSp.y, outerBotX, botSp.y - 1);
      ctx.stroke();
      ctx.beginPath();
      ctx.moveTo(innerTopX, topSp.y + 10);
      ctx.lineTo(innerBotX, botSp.y - 1);
      ctx.stroke();
    }
    roundRect(ctx, x, y, w, h, r) {
      const rad = Math.min(r, w / 2, h / 2);
      ctx.beginPath();
      ctx.moveTo(x + rad, y);
      ctx.arcTo(x + w, y, x + w, y + h, rad);
      ctx.arcTo(x + w, y + h, x, y + h, rad);
      ctx.arcTo(x, y + h, x, y, rad);
      ctx.arcTo(x, y, x + w, y, rad);
      ctx.closePath();
    }
    trapezoidPath(ctx, topHalfW, botHalfW, topY, botY, r) {
      ctx.beginPath();
      ctx.moveTo(-topHalfW + r, topY);
      ctx.lineTo(topHalfW - r, topY);
      ctx.quadraticCurveTo(topHalfW, topY, topHalfW + 1, topY + r);
      ctx.lineTo(botHalfW, botY - r);
      ctx.quadraticCurveTo(botHalfW, botY, botHalfW - r, botY);
      ctx.lineTo(-botHalfW + r, botY);
      ctx.quadraticCurveTo(-botHalfW, botY, -botHalfW, botY - r);
      ctx.lineTo(-topHalfW - 1, topY + r);
      ctx.quadraticCurveTo(-topHalfW, topY, -topHalfW + r, topY);
      ctx.closePath();
    }
  };
  __publicField(_KuroCatEngine, "MAX_GRAD_CACHE_ENTRIES", 64);
  var KuroCatEngine = _KuroCatEngine;

  // <stdin>
  returnClass(KuroCatEngine);
})();
