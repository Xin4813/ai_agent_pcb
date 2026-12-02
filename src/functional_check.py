"""生成后功能性自检（低误报）——ERC / 视觉 / safety 之外的最后一道关。

设计目标：让网页每次生成都能自己回答「这次电路功能上对吗」，不再靠用户
逐张截图、人工发现新问题。只报「物理上一定错」的硬不变量，刻意过滤
芯片 NC/Modem/USB ID 等正常不接的脚，避免像早期 audit_functional 那样
报一堆误报反而失去意义。

返回结构化结果：{"ok": bool, "issues": [str], "checked": int}
"""
from __future__ import annotations
import re
from .safety import _pins, _GND_RE, _regulator_output

_SUPPLY_RE = re.compile(r"^(vcc|vdd|vbus|\+?\d+(?:\.\d+)?v|3v3|5v|vin)", re.I)
_VOLTAGE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*v", re.I)
_ICL7660_RE = re.compile(r"icl7660", re.I)


def _net_voltage(netname: str, net_pins: dict, by_ref: dict, symbol_lib=None) -> float | None:
    """从网名或网内稳压器型号推断该网的标称电压（V）。推断不出返回 None。"""
    m = _VOLTAGE_RE.search(netname or "")
    if m:
        return float(m.group(1))
    if symbol_lib:
        for ref, _pin in net_pins.get(netname, ()):
            it = by_ref.get(ref, {})
            if "regulator" not in str(it.get("symbol", "")).lower():
                continue
            m = _VOLTAGE_RE.search(str(it.get("value", "")))
            if m:
                return float(m.group(1))
    return None


def _check_icl7660_lv(items: list, by_ref: dict, pin_net: dict, net_pins: dict,
                      symbol_lib=None) -> tuple[list[str], int]:
    """ICL7660 数据手册硬规则：LV 脚接法取决于 V+ 电压。

    V+ ≥ 5V 时 LV 必须悬空；接到 VOUT 会旁路内部稳压器、造成工作点漂移甚至闩锁。
    V+ ≤ 3.5V 时 LV 必须接 GND；悬空则低压模式失效。
    ERC 只看电气规则、视觉只看几何，都查不出这类「连上了但芯片不能正常工作」。
    """
    issues: list[str] = []
    checked = 0
    for it in items:
        ident = " ".join(str(it.get(k, "")) for k in ("value", "name", "symbol"))
        if not _ICL7660_RE.search(ident):
            continue
        checked += 1
        ref = it.get("ref", "")
        names: dict = {}
        if symbol_lib:
            try:
                names = symbol_lib.pin_names(it.get("symbol", ""))
            except Exception:
                names = {}
        lv = [str(n) for n, nm in names.items() if str(nm).strip().upper() == "LV"] or ["6"]
        vp = [str(n) for n, nm in names.items()
              if str(nm).strip().upper() in ("V+", "VCC", "VDD")] or ["8"]
        vplus_net = pin_net.get((ref, vp[0]))
        lv_net = pin_net.get((ref, lv[0]))
        if not vplus_net:
            continue                      # V+ 本身没接，由电源脚悬空规则负责
        volt = _net_voltage(vplus_net, net_pins, by_ref, symbol_lib)
        if volt is None or lv_net is None:
            continue                      # 电压不可判定，或 LV 已正确悬空
        if volt >= 4.5:
            issues.append(
                f"{ref}（ICL7660）供电 {vplus_net}={volt:g}V，数据手册要求 LV({lv[0]}) 悬空，"
                f"当前却接到 {lv_net}（会旁路内部稳压器）")
        elif volt <= 3.5 and not _GND_RE.search(lv_net):
            issues.append(
                f"{ref}（ICL7660）供电 {vplus_net}={volt:g}V 为低压模式，"
                f"LV({lv[0]}) 必须接 GND，当前接到 {lv_net}")
    return issues, checked


# 这些脚悬空是正常的，不算功能性错误。
_NORMAL_FLOAT = re.compile(
    r"^(nc|id|suspend|wake|cts|rts|dtr|dsr|dcd|ri|test|reserved|"
    r"n\.c\.?|not\s*connected)", re.I)


def _check_active_high_reset_button(items: list, by_ref: dict, pin_net: dict,
                                    net_pins: dict, symbol_lib=None) -> tuple[list[str], int]:
    """高有效复位（8051 RST）的按键若接到 GND，按下不会复位。

    低有效 NRST（STM32）按键接 GND 是对的；这里只认「RST 网上同时有
    电容→电源、电阻→GND」这个高有效上电复位特征，避免把 STM32 误判。
    """
    issues: list[str] = []
    checked = 0
    for it in items:
        sym = str(it.get("symbol", "")).lower()
        if not ("mcu_" in sym or "rf_module" in sym or "stm32f1" in sym):
            continue
        names: dict = {}
        if symbol_lib:
            try:
                names = symbol_lib.pin_names(it.get("symbol", ""))
            except Exception:
                names = {}
        rst = [str(n) for n, nm in names.items()
               if re.sub(r"[~{}]", "", str(nm)).strip().upper() in ("RST", "RESET")]
        if not rst:
            continue
        net = pin_net.get((it["ref"], rst[0]))
        if not net:
            continue
        cap_to_supply = False
        res_to_gnd = False
        bad_switch: list[tuple[str, str, str]] = []
        for ref, num in net_pins.get(net, set()):
            part = by_ref.get(ref, {})
            ps = str(part.get("symbol", "")).lower()
            other = "2" if num == "1" else "1"
            other_net = pin_net.get((ref, other), "") or ""
            if ps.startswith("device:c") and (
                    _SUPPLY_RE.match(other_net) or _VOLTAGE_RE.search(other_net)):
                cap_to_supply = True
            if ps.startswith("device:r") and _GND_RE.search(other_net):
                res_to_gnd = True
            if (ps.startswith("switch:") and "push" in ps
                    and _GND_RE.search(other_net)):
                bad_switch.append((ref, other, other_net))
        if not (cap_to_supply and res_to_gnd):
            continue
        checked += 1
        for ref, _other, other_net in bad_switch:
            issues.append(
                f"{ref} 是高有效复位按键却接在 RST({net})↔{other_net}，"
                f"按下只会拉低 RST，无法复位；应接 RST↔VCC（与复位电容并联）")
    return issues, checked


def _is_normal_float_pin(pin_name: str) -> bool:
    s = str(pin_name).strip()
    # KiCad 反转信号写成 ~{DSR} / ~RI，先剥掉 ~ 与花括号再判定
    s = s.strip("~").strip("{}").strip()
    if s.upper().startswith("PIN_"):
        return True          # 连接器通用脚名（如 USB ID=Pin_4），允许不接
    return bool(_NORMAL_FLOAT.search(s))


def _is_usb_dp_pullup_text(text: str) -> bool:
    """网名/BOM 描述是否明确表达「USB D+ 上拉」。"""
    s = str(text or "")
    if not re.search(r"pull|上拉", s, re.I):
        return False
    return bool(re.search(
        r"usb[_+\s-]*d\+|usb_dp|(?:^|[_ ])dp(?:[_ ]|$)|(?:^|[_ ])ud\+", s, re.I))


def _check_connector_function(items: list, by_ref: dict, pin_net: dict,
                              net_pins: dict, symbol_lib=None) -> tuple[list[str], int]:
    """连接器层面的两类硬错误（ERC / 视觉 / 安全都查不出）：

    1) USB 连接器接了 D± 却漏接 GND 脚——USB 无回流地，转串口完全不可用；
    2) 网名含 SWDIO/SWCLK 却只挂 MCU 一个脚、没有引到任何排针——调试器无处接。
    判据只看网名语义 / 引脚语义与连接关系，不绑定位号。
    """
    issues: list[str] = []
    checked = 0
    # 1) USB 口 GND
    for it in items:
        sym = str(it.get("symbol", "")).lower()
        if not re.search(r"conn_01x0[45]|usb_micro|usb_type", sym):
            continue
        ref = it.get("ref", "")
        names = [pin_net.get((ref, str(n)), "") for n in range(1, 6)]
        if not any(re.search(r"usb_d[+-]|(^|_)d[+-]$", n, re.I) for n in names):
            continue
        checked += 1
        # GND 引脚号：优先符号引脚名，回退 Micro-B 的 5 脚
        gnd_pin = None
        if symbol_lib:
            try:
                for num, nm in symbol_lib.pin_names(it.get("symbol", "")).items():
                    if re.search(r"gnd|ground|vss", str(nm), re.I):
                        gnd_pin = str(num)
                        break
            except Exception:
                pass
        if gnd_pin is None:
            try:
                nums = [int(n) for n in symbol_lib.pin_names(it.get("symbol", ""))]
                gnd_pin = str(max(nums)) if nums else "5"
            except Exception:
                gnd_pin = "5"
        gnd_net = pin_net.get((ref, gnd_pin))
        if gnd_net is None:
            issues.append(f"USB 连接器 {ref} 的 GND 脚 {gnd_pin} 悬空——"
                          f"USB 无回流地，转串口/供电回路不成立")
        elif not _GND_RE.search(gnd_net):
            issues.append(f"USB 连接器 {ref} 的 GND 脚 {gnd_pin} 接在 {gnd_net} 而非 GND")
        # Micro-B 脚序确定时，ID(Pin_4) 只能悬空或接 GND（OTG 主机模式）。
        # 接到 DTR/RTS/SWDIO 等信号线会让 ID 被误驱动，ERC/视觉都不报。
        if gnd_pin == "5" and names[4] and _GND_RE.search(names[4]):
            id_net = names[3]
            if id_net and not _GND_RE.search(id_net):
                issues.append(f"USB Micro-B {ref} 的 ID 脚 4 接在 {id_net}；"
                              f"设备模式应悬空（或 OTG 主机模式接 GND）")
        # VBUS 必须接到稳压输入/5V 网。LLM 常把它留在只有一脚的 USB_VCC
        # 或误接到 SWDIO/R232 等信号网；ERC/视觉/安全全绿但插 USB 取不到电。
        vbus_pin = None
        if symbol_lib:
            try:
                for num, nm in symbol_lib.pin_names(it.get("symbol", "")).items():
                    if re.search(r"vbus|^vcc$|^5v$|vb|电源", str(nm), re.I):
                        vbus_pin = str(num)
                        break
            except Exception:
                pass
        if vbus_pin is None:
            vbus_pin = "1"
        vn = pin_net.get((ref, vbus_pin))
        if vn is None:
            issues.append(f"USB 连接器 {ref} 的 VBUS 脚 {vbus_pin} 悬空——"
                          f"插 USB 取不到电")
        else:
            supply_net = bool(_SUPPLY_RE.match(vn))
            if not supply_net:
                for reg in items:
                    if "regulator" not in str(reg.get("symbol", "")).lower():
                        continue
                    if pin_net.get((reg["ref"], "3")) == vn or \
                       pin_net.get((reg["ref"], "1")) == vn:
                        supply_net = True
                        break
            if not supply_net:
                issues.append(f"USB 连接器 {ref} 的 VBUS 脚 {vbus_pin} 接在 {vn} "
                              f"而非稳压输入/5V 网——插 USB 取不到电或倒灌信号线")
    # 1a2) USB-UART 桥内置 D+ 上拉，不能再把「USB_DP_PULLUP」电阻挂到 MCU GPIO。
    #     形态：3V3 ─R─ USB_DP_PULLUP ─ MCU 空闲 GPIO（典型 PA11/PA12）。
    #     它不是 D+ 上拉，只会永久拉高 GPIO；ERC/视觉/安全均视为合法。
    uarts = [it for it in items if re.search(
        r"ch34|cp210|ft232|pl2303|usb[-\s]?uart|usb转串口",
        " ".join(str(it.get(k, "")) for k in ("value", "name", "symbol", "desc")), re.I)]
    usb_refs = {it["ref"] for it in items
                if "conn_01x05" in str(it.get("symbol", "")).lower()
                or "usb" in str(it.get("symbol", "")).lower()}
    if uarts:
        for netname, pins in net_pins.items():
            if not _is_usb_dp_pullup_text(netname):
                continue
            if len(pins) != 2:
                continue
            if any(ref in usb_refs for ref, _ in pins):
                continue
            res = [(ref, num) for ref, num in pins
                   if str(by_ref.get(ref, {}).get("symbol", "")).lower().startswith("device:r")]
            if len(res) != 1:
                continue
            r, rn = res[0]
            active = [(ref, num) for ref, num in pins if (ref, num) != (r, rn)]
            if len(active) != 1:
                continue
            on = pin_net.get((r, "2" if rn == "1" else "1"))
            if on and _SUPPLY_RE.match(on):
                ar, an = active[0]
                issues.append(
                    f"{netname} 把 {on} 经 {r} 上拉到 {ar}:{an}；该网不含 USB D+/UART UD+，"
                    f"只会把空闲 GPIO 永久拉高（USB-UART 桥已内置 D+ 上拉）")
                checked += 1
    # 1b) ICSP 2×3 编程口：信号脚已接出、VCC/GND 却完全悬空。
    #     连接器针脚悬空本身合法，ERC/视觉/安全都不报，但编程器插上后
    #     无供电和回流地，烧录完全不可用。判据不绑定位号：6 针排针 +
    #     至少两脚网名符合标准 ICSP 映射（1=MISO、3=SCK、4=MOSI、5=RESET）。
    sig_re = re.compile(r"miso|mosi|(^|_)sck|reset|nrst|复位", re.I)
    std = {"1": r"miso", "3": r"(^|_)sck", "4": r"mosi", "5": r"reset|nrst"}
    for it in items:
        sym = str(it.get("symbol", "")).lower()
        if not ("conn_01x06" in sym or "conn_02x03" in sym):
            continue
        ref = it.get("ref", "")
        attached = {}
        for n in net_pins:
            for r, pin in net_pins[n]:
                if r == ref:
                    attached[pin] = n
        sig = {pn: nn for pn, nn in attached.items() if sig_re.search(nn)}
        matched = sum(1 for pn, pat in std.items()
                      if pn in sig and re.search(pat, sig[pn], re.I))
        if matched < 2:
            continue
        checked += 1
        for pn, label, pat in (("2", "VCC", r"vcc|vdd|\+?5v"),
                               ("6", "GND", r"gnd|vss|地")):
            nn = pin_net.get((ref, pn))
            if nn is None:
                issues.append(f"ICSP 编程排针 {ref} 的 {pn} 脚({label})悬空——"
                              f"编程器无供电/回流地，无法烧录")
            elif not re.search(pat, nn, re.I):
                issues.append(f"ICSP 编程排针 {ref} 的 {pn} 脚({label})接在 {nn} 而非 {label}")
    # 2) SWD 信号未引出
    swd_nets = {
        "SWDIO": [n for n in net_pins if re.search(r"swdio|swdat|jtms", n, re.I)],
        "SWCLK": [n for n in net_pins if re.search(r"swclk|swck|jtc", n, re.I)],
    }
    for label, nets in swd_nets.items():
        for n in nets:
            members = net_pins.get(n, set())
            checked += 1
            if len(members) <= 1:
                issues.append(f"{n}（{label}）只挂在 {sorted(members)} 一个脚上、"
                              f"未引出到调试排针——调试器无法连接")
    # 3) 声明 5V 的电源输入接口若挂在 3.3V 稳压输出网，外部 5V 会直接灌进
    #    3.3V 域烧芯片。ERC 只看引脚类型、视觉只看几何，四检全绿也会漏。
    #    判据只看 BOM 声明电压 + 稳压器 VO/VI 实际接线，与网名/位号无关。
    try:
        from .circuit_fix import (_declared_voltage, _net_rail_voltage,
                                  _v33_rail_nets)

        class _Ops:
            def name(self, pin):
                r, _, n = pin.partition(":")
                return pin_net.get((r, n))

        ops = _Ops()
        v33_nets = _v33_rail_nets(ops, items, symbol_lib)
        for it in items:
            sym = str(it.get("symbol", "")).lower()
            if not ("connector:" in sym or "conn_01x" in sym):
                continue
            declared = _declared_voltage(it)
            if declared is None or declared < 4.5:
                continue
            ref = it.get("ref", "")
            for (r, num), net in sorted(pin_net.items()):
                if r != ref or not net or _GND_RE.search(net):
                    continue
                if net not in v33_nets and _net_rail_voltage(
                        ops, items, symbol_lib, net) != 3.3:
                    continue
                checked += 1
                issues.append(
                    f"{ref} 标注 {declared:g}V 电源输入，{r}:{num} 却接在 3.3V 网 {net}"
                    f"——外部 {declared:g}V 会绕过稳压器直接灌入 3.3V 芯片")
    except Exception:
        pass

    # 2b) 更隐蔽：网名都没生成，MCU 的 SWD 脚完全不在网表里。
    #     按符号引脚名语义定位；已接出（pin_net 有值）的不报。
    if symbol_lib:
        for it in items:
            if "mcu" not in str(it.get("symbol", "")).lower() and \
               not re.search(r"stm32|atmega|esp32|mcu", str(it.get("value", "")), re.I):
                continue
            try:
                names = (symbol_lib.pin_names_with_alts(it.get("symbol", ""))
                         if hasattr(symbol_lib, "pin_names_with_alts")
                         else symbol_lib.pin_names(it.get("symbol", "")))
            except Exception:
                continue
            ref = it.get("ref", "")
            for pat, label in ((r"swdio|swdat|jtms", "SWDIO"),
                               (r"swclk|swck|jtc", "SWCLK")):
                for num, nm in names.items():
                    if not re.search(pat, str(nm), re.I):
                        continue
                    checked += 1
                    if (ref, str(num)) not in pin_net:
                        issues.append(f"MCU {ref} 的调试脚 {num}({nm}，{label}) "
                                      f"完全悬空、未引出 SWD 排针——程序无法烧录/调试")
                    break
    return issues, checked


def _check_regulator_output_caps(items: list, by_ref: dict, pin_net: dict,
                                 net_pins: dict, symbol_lib=None) -> tuple[list, int]:
    """检查“输出滤波电容”是否误接在稳压器输入端（四检全绿的语义错误）。"""
    issues: list[str] = []
    checked = 0
    if not symbol_lib:
        return issues, checked
    cap_pat = re.compile(r"输出滤波|输出电容|output filter|output decoupl", re.I)

    def norm(name) -> str:
        return re.sub(r"[~{}]", "", str(name)).replace("_", "").strip().upper()

    for reg in items:
        if _regulator_output(reg) is None:
            continue
        try:
            pmap = symbol_lib.pin_names(reg.get("symbol", ""))
        except Exception:
            continue
        vo = next((str(num) for num, name in pmap.items()
                   if norm(name) in ("VO", "VOUT")), None)
        vi = next((str(num) for num, name in pmap.items()
                   if norm(name) in ("VI", "VIN")), None)
        rg = next((str(num) for num, name in pmap.items()
                   if norm(name) in ("GND", "VSS")), None)
        if not vo or not vi or not rg:
            continue
        vo_net = pin_net.get((reg["ref"], vo))
        vi_net = pin_net.get((reg["ref"], vi))
        gnd = pin_net.get((reg["ref"], rg))
        if not vo_net or not vi_net or not gnd or vo_net == vi_net:
            continue
        checked += 1
        for cap in items:
            if not str(cap.get("symbol", "")).lower().startswith("device:c"):
                continue
            if not cap_pat.search(f"{cap.get('name', '')} {cap.get('desc', '')}"):
                continue
            for pin, other in (("1", "2"), ("2", "1")):
                if pin_net.get((cap["ref"], pin)) != vi_net:
                    continue
                if pin_net.get((cap["ref"], other)) != gnd:
                    continue
                issues.append(
                    f"{cap['ref']} 标注为输出滤波电容却接在 {reg['ref']} 输入端 "
                    f"{vi_net}，输出端 {vo_net} 无滤波电容——LDO 易振荡/纹波过大")
                break
    return issues, checked


def _cap_uF(value) -> float | None:
    """从 BOM 数值里解析微法容量；nF/pF 不算 LDO 输入储能电容。"""
    s = str(value or "").replace("μ", "u").replace("µ", "u").lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*u\s*f", s)
    if not m:
        m = re.search(r"(\d+(?:\.\d+)?)\s*u(?![a-z])", s)
    return float(m.group(1)) if m else None


def _check_regulator_input_caps(items: list, by_ref: dict, pin_net: dict,
                                net_pins: dict, symbol_lib=None) -> tuple[list, int]:
    """稳压器 VI/VIN 无 ≥1µF 对地输入电容：ERC/视觉/原功能自检都看不出。"""
    issues: list[str] = []
    checked = 0
    if not symbol_lib:
        return issues, checked

    def norm(name) -> str:
        return re.sub(r"[~{}]", "", str(name)).replace("_", "").strip().upper()

    for it in items:
        if _regulator_output(it) is None:
            continue
        try:
            pmap = symbol_lib.pin_names(it.get("symbol", ""))
        except Exception:
            continue
        vi = next((str(num) for num, name in pmap.items()
                   if norm(name) in ("VI", "VIN")), None)
        rg = next((str(num) for num, name in pmap.items()
                   if norm(name) in ("GND", "VSS")), None)
        if not vi or not rg:
            continue
        vi_net = pin_net.get((it["ref"], vi))
        gnd = pin_net.get((it["ref"], rg))
        if not vi_net or not gnd or vi_net == gnd:
            continue
        checked += 1
        ok = False
        for cap in items:
            sym = str(cap.get("symbol", "")).lower()
            if not (sym.startswith("device:c") or "cap" in sym
                    or "电容" in str(cap.get("name", ""))):
                continue
            if (_cap_uF(cap.get("value", "")) or 0) < 1.0:
                continue
            for pin, other in (("1", "2"), ("2", "1")):
                if (pin_net.get((cap["ref"], pin)) == vi_net
                        and pin_net.get((cap["ref"], other)) == gnd):
                    ok = True
                    break
            if ok:
                break
        if not ok:
            issues.append(
                f"稳压器 {it['ref']} 的 VI 网 {vi_net} 无 ≥1µF 对地输入电容"
                f"——AMS1117 等 LDO 长线输入易自激、上电纹波过大")
    return issues, checked


def _check_8051_p0_pullups(items: list, by_ref: dict, pin_net: dict,
                           net_pins: dict, symbol_lib=None) -> tuple[list, int]:
    """8051 P0 开漏口作 GPIO 引出时必须有外部上拉（ERC/网表均看不出）。"""
    issues: list[str] = []
    checked = 0
    if not symbol_lib:
        return issues, checked

    def norm(name) -> str:
        return re.sub(r"[~{}]", "", str(name)).replace("_", "").strip().upper()

    for it in items:
        try:
            pmap = symbol_lib.pin_names(it.get("symbol", ""))
        except Exception:
            continue
        if not pmap:
            continue
        p0_pins = [(str(num), norm(name)) for num, name in pmap.items()
                   if re.match(r"^P0\.\d+(?:/AD\d+)?$", norm(name))]
        if not p0_pins:
            continue
        vcc_pins = [str(num) for num, name in pmap.items()
                    if norm(name) in ("VCC", "VDD", "V_{CC}")]
        vcc = pin_net.get((it.get("ref", ""), vcc_pins[0])) if vcc_pins else None
        if not vcc and vcc_pins:
            vcc = next((n for n in net_pins
                        if _SUPPLY_RE.match(n) and not _GND_RE.search(n)), None)
        if not vcc or _GND_RE.search(vcc):
            continue

        checked += 1
        seen: set[str] = set()
        for num, nm in p0_pins:
            net = pin_net.get((it.get("ref", ""), num))
            if (not net or net in seen or _GND_RE.search(net)
                    or _SUPPLY_RE.match(net)):
                continue
            seen.add(net)
            has_pullup = False
            for r, n in net_pins.get(net, ()):
                rit = by_ref.get(r, {})
                if not str(rit.get("symbol", "")).lower().startswith("device:r"):
                    continue
                other = "2" if str(n) == "1" else "1"
                on = pin_net.get((r, other))
                if on and not _GND_RE.search(on) and (
                        on == vcc or _SUPPLY_RE.match(on)):
                    has_pullup = True
                    break
            if not has_pullup:
                issues.append(
                    f"{it['ref']} 的 {num}({nm}) 已在 {net} 上接出，但无上拉到 {vcc}"
                    f"——8051 P0 为开漏，作 GPIO 时无法可靠输出/读回高电平")
    return issues, checked


def _check_uart_usb_net_names(items: list, by_ref: dict, pin_net: dict,
                              net_pins: dict, symbol_lib=None) -> tuple[list[str], int]:
    """串口 TXD/RXD 网被误标成 USB_D± 时报错（网名语义颠倒，四检全绿）。"""
    if symbol_lib is None:
        return [], 0
    issues: list[str] = []
    usb_refs = {it["ref"] for it in items
                if "connector" in str(it.get("symbol", "")).lower()
                and re.search(r"usb", str(it.get("symbol", "")), re.I)}
    uarts = [it for it in items
             if re.search(r"ch34|cp210|ft232|pl2303|usb[-\s]?uart|usb转串口",
                          " ".join(str(it.get(k, "")) for k in
                                   ("value", "name", "symbol", "desc")), re.I)]
    if not uarts:
        return [], 0
    def norm(name) -> str:
        return re.sub(r"[~{}]", "", str(name)).replace("_", "").strip().upper()

    def pin_nums(pmap: dict, *wanted: str) -> set[str]:
        out = set()
        for num, nm in pmap.items():
            if norm(nm) in wanted:
                out.add(str(num))
        return out

    pmap_by_ref: dict[str, dict] = {}
    for it in uarts:
        try:
            pmap_by_ref[it["ref"]] = symbol_lib.pin_names(it["symbol"])
        except Exception:
            return [], 0
    checked = 0
    for name, pins in net_pins.items():
        if not re.search(r"usb[_+\s-]*d[+-]|(?:^|[_ ])d[+-](?:_2)?$", name, re.I):
            continue
        checked += 1
        if any(r in usb_refs for r, _n in pins):
            continue
        if any((ref, p) in pins for ref, pmap in pmap_by_ref.items()
               for p in pin_nums(pmap, "UD+", "UD-", "D+", "D-")):
            continue
        for ref, pmap in pmap_by_ref.items():
            got = None
            for role, key in (("TXD", "TXD"), ("RXD", "RXD")):
                nums = pin_nums(pmap, key)
                if nums and any((ref, p) in pins for p in nums):
                    got = role
                    break
            if got:
                issues.append(f"串口网 {name} 内含 {ref} 的 {got} 信号，"
                              f"却被标成 USB 差分线网名（应为 UART_{got}，"
                              f"标准 USB_D± 留给真正的 USB 口）")
    return issues, checked


def _check_uart_bridge_supply(items: list, by_ref: dict, pin_net: dict,
                              net_pins: dict, symbol_lib=None) -> tuple[list[str], int]:
    """USB-UART 桥片 VCC 必须接到真实电源，不能只挂在排针/孤立网。

    网名 `USB_VBUS` 本身不代表有电：若网内只有桥片 VCC 和一个排针脚，
    插 USB 也取不到电。按引脚语义核对网内成员，避免依赖 U3/J2 位号。
    """
    issues: list[str] = []
    checked = 0
    try:
        from .circuit_fix import (_p, _looks_uart_symbol, _is_usb_connector,
                                  _is_mcu_item)
    except Exception:
        return issues, checked
    for it in items:
        if not _looks_uart_symbol(it, symbol_lib):
            continue
        vcc_pins = _p(it, symbol_lib, "VCC")
        if not vcc_pins:
            continue
        num = next(iter(vcc_pins))
        ref = it.get("ref", "")
        net = pin_net.get((ref, num))
        checked += 1
        if not net:
            issues.append(f"{ref} 的 VCC({ref}:{num}) 供电脚悬空——USB 转串口芯片不取电")
            continue
        has_source = False
        for member_ref, member_num in net_pins.get(net, ()):
            member = by_ref.get(member_ref, {})
            sym = str(member.get("symbol", "")).lower()
            label = " ".join(str(member.get(k, "")) for k in ("value", "name", "desc"))
            if "regulator" in sym and any(
                    member_num in _p(member, symbol_lib, n)
                    for n in ("VI", "VIN", "VO", "VOUT")):
                has_source = True
                break
            if _is_mcu_item(member) and any(
                    member_num in _p(member, symbol_lib, n)
                    for n in ("VDD", "VDDA", "VBAT")):
                has_source = True
                break
            if _is_usb_connector(member, symbol_lib):
                nm = ""
                if symbol_lib:
                    try:
                        nm = str(symbol_lib.pin_names(member["symbol"]).get(
                            int(member_num), ""))
                    except Exception:
                        pass
                if re.search(r"vbus|^vcc$|^5v$", nm, re.I) or re.search(
                        r"vbus|5v", net, re.I):
                    has_source = True
                    break
            if ("connector" in sym or "conn_01x" in sym) and re.search(
                    r"5v|vbus|电源输入|power in", label, re.I):
                has_source = True
                break
        if not has_source:
            issues.append(
                f"{ref} 的 VCC({ref}:{num}) 接在 {net}，但网内只有用电脚/排针、"
                f"没有稳压器或 USB VBUS 等电源来源——USB 转串口芯片不取电")
    return issues, checked


def check_functional(bom: dict, netlist: dict, symbol_lib=None) -> dict:
    """检查真正的功能性硬错误，返回结构化结果。"""
    issues: list[str] = []
    checked = 0
    items = bom.get("items", [])
    nets = netlist.get("nets", [])
    if not items or not nets:
        return {"ok": True, "issues": [], "checked": 0}

    by_ref = {it.get("ref", ""): it for it in items}
    pin_net: dict[tuple[str, str], str] = {}
    net_pins: dict[str, set[tuple[str, str]]] = {}
    for net in nets:
        name = net.get("name", "")
        members: set[tuple[str, str]] = set()
        for p in net.get("pins", []):
            if ":" in p:
                r, _, n = p.partition(":")
                members.add((r, n))
                pin_net[(r, n)] = name
        net_pins[name] = members

    # 1) 同一引脚出现在两个网络（ERC 会报，但闭环修订后可能引入）
    seen: dict[tuple[str, str], str] = {}
    for net in nets:
        for p in net.get("pins", []):
            if ":" not in p:
                continue
            r, _, n = p.partition(":")
            key = (r, n)
            if key in seen and seen[key] != net["name"]:
                issues.append(f"{p} 同时出现在 {seen[key]} 与 {net['name']}")
            seen[key] = net["name"]

    # 2) 无源器件（R/C/LED/晶振/电感/轻触按键）每个脚都必须接网——但排除 NC 脚。
    #    连接器不算：排针/USB 的针脚按设计本就可悬空（如 USB ID、闲置 GPIO）。
    for it in items:
        sym = it.get("symbol", "").lower()
        # 精确前缀，避免 Interface_USB:CH340G / Regulator_Linear 被 ":c"/":l" 误匹配
        if not sym.startswith(("device:r", "device:c", "device:led",
                               "device:crystal", "device:l", "switch:sw_push")):
            continue
        if symbol_lib:
            try:
                pmap = symbol_lib.pin_names(it.get("symbol", ""))
            except Exception:
                pmap = {}
        else:
            pmap = {}
        nums = [str(n) for n in pmap.keys()] if pmap else ["1", "2"]
        for n in nums:
            nm = str(pmap.get(int(n), pmap.get(n, ""))) if pmap else ""
            if _is_normal_float_pin(nm):
                continue
            if (it["ref"], n) not in pin_net:
                issues.append(f"{it['ref']}（{it.get('value','')}）的 {n}({nm or '脚'}) 悬空")
                continue
            # 引脚虽在某个网里，但该网只有它自己一个成员——这是一根没有
            # 连接到任何其它器件的线头（如断头限流电阻接在孤立 "LED" 网）。
            # ERC/视觉都看不出：引脚"已连接"，但电路里它不起作用。
            lone = net_pins.get(pin_net[(it["ref"], n)], set())
            if len(lone) == 1:
                issues.append(
                    f"{it['ref']}（{it.get('value','')}）的 {n} 脚接在孤立网 "
                    f"{pin_net[(it['ref'], n)]}（仅此一脚，未连任何器件）")
        checked += 1

    # 3) 有源芯片的电源/地脚必须接网（排除 NC 脚与明确标注不接的脚）
    for it in items:
        sym = it.get("symbol", "").lower()
        if not any(k in sym for k in ("mcu_", "regulator", "interface", "rf_module")):
            continue
        if symbol_lib:
            try:
                names = symbol_lib.pin_names(it.get("symbol", ""))
            except Exception:
                names = {}
        else:
            names = {}
        for num, nm in names.items():
            nm_u = str(nm).upper()
            if nm_u in ("VCC", "VDD", "GND", "VSS", "VI", "VIN", "VBUS"):
                if (it["ref"], str(num)) not in pin_net:
                    issues.append(f"{it['ref']} 的 {nm_u}({num}) 供电脚悬空")
        checked += 1

    # 4) 稳压器输入/输出不能同网
    for it in items:
        if "regulator" not in it.get("symbol", "").lower() or not symbol_lib:
            continue
        try:
            names = symbol_lib.pin_names(it.get("symbol", ""))
        except Exception:
            names = {}
        vi = [str(n) for n, nm in names.items() if str(nm) in ("VI", "VIN")]
        vo = [str(n) for n, nm in names.items() if str(nm) in ("VO", "VOUT")]
        if vi and vo:
            ni = {pin_net.get((it["ref"], p)) for p in vi}
            no = {pin_net.get((it["ref"], p)) for p in vo}
            if ni & no and None not in ni | no:
                issues.append(f"稳压器 {it['ref']} 输入/输出脚同网 {ni & no}，被短接")
        checked += 1

    # 4b) 数据手册级硬规则：ICL7660 的 LV 脚接法随 V+ 电压变化。
    #     5V 供电时必须悬空，接到 VOUT 不为 ERC/视觉/safety 所见，却会让芯片失效。
    lv_issues, lv_checked = _check_icl7660_lv(items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(lv_issues)
    checked += lv_checked

    # 4c) 8051 这类高有效 RST：按键接 GND 时按下去不会复位，ERC/网表都查不出。
    rst_issues, rst_checked = _check_active_high_reset_button(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(rst_issues)
    checked += rst_checked

    # 4d) 8051 P0 开漏：已引出到排针却无上拉时，网表/ERC/视觉全绿也无法输出高。
    p0_issues, p0_checked = _check_8051_p0_pullups(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(p0_issues)
    checked += p0_checked

    # 4e) 输出滤波电容误接稳压器输入端：LDO 输出端无滤波会振荡，四检全绿。
    cap_issues, cap_checked = _check_regulator_output_caps(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(cap_issues)
    checked += cap_checked

    # 4e-2) LDO 的 VI 对地无 ≥1µF 输入储能电容：接线全对也会自激/浪涌差。
    in_issues, in_checked = _check_regulator_input_caps(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(in_issues)
    checked += in_checked

    # 4f) USB-UART 桥片 VCC 只在孤立网/排针上：网名像电源但网内无电源来源。
    bridge_issues, bridge_checked = _check_uart_bridge_supply(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(bridge_issues)
    checked += bridge_checked

    # 4g) 3.3V 芯片 VDD 网只靠电阻连到稳压输出轨：供电被串联电阻切断。
    #     LLM 会画成 VO─VOUT─R(1k)─VCC─U1:VDD，同时 EN/IO0 上拉也挂在 VCC。
    #     ERC/视觉/safety 全绿，但主控经 1k 取电无法工作；网名 VCC/VOUT 都不
    #     说明拓扑，按引脚语义判断：VDD 网不含电源来源脚、只经电阻到 VO 网。
    rail = None
    rail_refs: set[str] = set()
    for it in items:
        if "regulator" not in it.get("symbol", "").lower():
            continue
        rail_refs.add(it["ref"])
        for p in _pins(it, symbol_lib, ("VO", "VOUT")).get("VO", []) or \
                 _pins(it, symbol_lib, ("VO", "VOUT")).get("VOUT", []):
            nn = pin_net.get((it["ref"], str(p)))
            if nn:
                rail = nn
                break
        if rail:
            break
    if rail:
        def _sem(r: str, n: str) -> str:
            it = by_ref.get(r, {})
            if not it.get("symbol") or not symbol_lib:
                return ""
            try:
                return str(symbol_lib.pin_names(it["symbol"]).get(int(n), "")).upper()
            except Exception:
                return ""

        def _is_res_ref(r: str) -> bool:
            return by_ref.get(r, {}).get("symbol", "").lower().startswith("device:r")

        def _source_pin(r: str, n: str) -> bool:
            if r in rail_refs:
                return True
            sym = by_ref.get(r, {}).get("symbol", "").lower()
            if "connector:" in sym or "conn_01x" in sym:
                return True
            return _sem(r, n) in ("VDD", "VCC", "VBAT", "VDDA", "VO", "VOUT", "VBUS")

        for it in items:
            need = None
            from .safety import _chip_vcc as _cv
            need = _cv(it)
            if need is None or need > 3.6:
                continue
            for p in _pins(it, symbol_lib, ("VDD", "VBAT", "VDDA")).get("VDD", []) + \
                     _pins(it, symbol_lib, ("VDD", "VBAT", "VDDA")).get("VBAT", []) + \
                     _pins(it, symbol_lib, ("VDD", "VBAT", "VDDA")).get("VDDA", []):
                pin = f"{it['ref']}:{p}"
                sn = pin_net.get((it["ref"], str(p)))
                if not sn or sn == rail:
                    continue
                mem = net_pins.get(sn, set())
                if len(mem) < 2 or any(_source_pin(r, n) for r, n in mem if (r, n) != (it["ref"], str(p))):
                    continue
                bridged = False
                for r, n in mem:
                    if not _is_res_ref(r):
                        continue
                    other = "2" if n == "1" else "1"
                    if pin_net.get((r, other)) == rail:
                        bridged = True
                        break
                if bridged:
                    issues.append(
                        f"{pin}（VDD）原在 {sn}，仅经电阻串联到稳压输出 {rail}，"
                        f"供电压降会使芯片失效；应删除串联电阻并把供电脚并入 {rail}")
                    checked += 1
                    break

    # 4f) 串口 TXD/RXD 网被误标成 USB_D±（网名颠倒，四检全绿但严重误导读图）
    nn_issues, nn_checked = _check_uart_usb_net_names(
        items, by_ref, pin_net, net_pins, symbol_lib)
    issues.extend(nn_issues)
    checked += nn_checked

    # 5) LED 阴阳极不能同网（短路）
    leds: list[dict] = []
    for it in items:
        if "led" not in it.get("symbol", "").lower():
            continue
        a = _pins(it, symbol_lib, ("A",)).get("A", ["2"])
        k = _pins(it, symbol_lib, ("K",)).get("K", ["1"])
        an = pin_net.get((it["ref"], a[0])) if a else None
        kn = pin_net.get((it["ref"], k[0])) if k else None
        if an and kn and an == kn:
            issues.append(f"LED {it['ref']} 阳极/阴极同网 {an}，被短路")
        leds.append((it, a, k, an, kn))
        checked += 1

    # 6) LED 回路必须有驱动源：从阳极沿串联电阻 BFS，必须能到达电源网
    #    （VCC/3V3/5V…）或有源芯片 GPIO 网；若只能走到 GND 或死胡同，
    #    则整条 LED 支路两端都落在 GND，灯永远不会亮。
    #    ERC 只看连接规则、视觉只看几何、safety 只看电压极性，四检全绿也
    #    查不出这种「接了线但不工作」的死回路——这是 functional 独有的盲区。
    def is_res(ref: str) -> bool:
        return by_ref.get(ref, {}).get("symbol", "").lower().startswith("device:r")

    def pin_semantic(ref: str, num: str) -> str:
        """引脚语义名（GND/VSS/PC13/VCC…），无符号库时返回空串。"""
        if not symbol_lib:
            return ""
        it = by_ref.get(ref, {})
        if not it.get("symbol"):
            return ""
        try:
            names = symbol_lib.pin_names(it["symbol"])
            return str(names.get(int(num), names.get(num, ""))).upper()
        except Exception:
            return ""

    def is_true_gnd(netname: str) -> bool:
        """真地网：网内成员含器件的 GND/VSS 脚。

        不能只看网名——LLM 常把 GPIO 驱动网命名成 LED2_GND，
        但其成员 U1:2 其实是 PC13，是真 GPIO，不是地。
        """
        for r, num in net_pins.get(netname, ()):
            sem = pin_semantic(r, num)
            if sem in ("GND", "VSS", "VSSA", "AGND"):
                return True
        # 无符号库时退化为网名判断（兜底）
        return bool(symbol_lib is None and _GND_RE.search(netname))

    def driven(netname: str) -> bool:
        """该网是否本身就是驱动源：电源网，或含非无源器件脚(GPIO/连接器/芯片)。

        真地网是电流汇、不是驱动源——GND 网里必然挂着 MCU 的地脚，若把它
        算作驱动，任何「LED 阳极经电阻回到 GND」的死回路都会被误判为正常。
        """
        if is_true_gnd(netname):
            return False
        if _SUPPLY_RE.match(netname):
            return True
        for r, _n in net_pins.get(netname, ()):
            sym = by_ref.get(r, {}).get("symbol", "").lower()
            if sym and not sym.startswith(("device:r", "device:c", "device:l",
                                           "device:led", "device:crystal")):
                # 有源器件的脚：若恰好是 GND/VSS 脚则不算，否则是驱动(GPIO/电源脚)
                if pin_semantic(r, _n) in ("GND", "VSS", "VSSA", "AGND"):
                    continue
                return True
        return False

    # 6a) 「用户指示灯」必须受 GPIO 控制，不能经限流电阻常亮在电源。
    #     常亮在 VCC 时 BFS 会误判为「有驱动源」，需单独查阳极串联电阻的
    #     另一端是否落在纯电源网；只针对 BOM 明确写「用户指示灯」的器件，
    #     不误伤真正的电源指示灯。
    for it, a, k, an, kn in leds:
        desc = f"{it.get('name','')} {it.get('desc','')}".lower()
        if "用户" not in desc and "user" not in desc:
            continue
        if not an:
            continue
        for r, num in net_pins.get(an, ()):
            if not is_res(r):
                continue
            other = "2" if num == "1" else "1"
            on = pin_net.get((r, other))
            if on and (_SUPPLY_RE.match(on) or _GND_RE.search(on)):
                issues.append(
                    f"用户指示灯 {it['ref']} 经 {r} 常亮在 {on}——不受 MCU 控制，"
                    f"应把 {r} 该端接到对应 GPIO")
                checked += 1

    # 6a2) 「GPIO 被上拉电阻拉到电源」导致 LED 常亮、程序关不断。
    #      形态：LED 阳极→限流电阻→GPIO 网，但该 GPIO 网同时经另一颗电阻上拉到
    #      电源。电流绕开 GPIO 常通，ERC/safety 都看不到（上拉电阻本身合法）。
    for it, a, k, an, kn in leds:
        if not an:
            continue
        a_res = [(r, num) for r, num in net_pins.get(an, ()) if is_res(r)]
        if len(a_res) != 1 or len(net_pins.get(an, ())) != 2:
            continue
        r, num = a_res[0]
        other = "2" if num == "1" else "1"
        gpio_net = pin_net.get((r, other))
        if not gpio_net or _SUPPLY_RE.match(gpio_net) or _GND_RE.search(gpio_net):
            continue
        gm = net_pins.get(gpio_net, ())
        # GPIO 网须含非无源器件脚（确认是真 GPIO，不是纯电阻串）
        active = any(
            (lambda s: s and not s.startswith(("device:r", "device:c", "device:l",
                                                "device:led", "device:crystal")))(
                by_ref.get(rr, {}).get("symbol", "").lower())
            for rr, _ in gm)
        if not active:
            continue
        # 稳压输出轨（网名 VOUT/3V3 等）不是 GPIO 网：网内必然含稳压器 VO 脚。
        # LLM 把电源指示灯经限流电阻接到该轨是正常接法，不能因轨上另有电阻
        # 就误报成「GPIO 被上拉、LED 常亮」。真正的供电错误由 4g) 负责。
        if any(pin_semantic(rr, nn) in ("VO", "VOUT") for rr, nn in gm):
            continue
        for rr, rn in gm:
            if not is_res(rr) or (rr, rn) == (r, other):
                continue
            oo = "2" if rn == "1" else "1"
            on = pin_net.get((rr, oo))
            if on and _SUPPLY_RE.match(on):
                issues.append(
                    f"LED {it['ref']} 阳极经 {r} 回 GPIO 网 {gpio_net}，"
                    f"但该网被 {rr} 上拉到 {on}——LED 常亮、GPIO 关不断；"
                    f"应删除上拉电阻 {rr}")
                checked += 1
                break

    # 6b) 网表功能覆盖：ERC 看不出、但功能上一定错的漏接。
    #     - 单脚网络（ICSP 只写排针端、AREF 悬空）
    #     - 芯片整组 IO 全未接（如 Arduino 的 A0-A5/PC0-PC5 整组丢失），
    #       而同芯片其它端口已引出。这是「五维全绿却少一路信号」的盲区。
    #     复用 netlist_generator 的同一套规则，保证生成回灌与交付自检口径一致。
    try:
        from .netlist_generator import io_coverage_issues
        for msg in io_coverage_issues(bom, netlist, symbol_lib):
            issues.append(msg)
            checked += 1
    except Exception:
        pass

    # 6c) 连接器功能硬错误：USB 口漏 GND、SWD 信号未引出排针
    try:
        ci, cc = _check_connector_function(items, by_ref, pin_net, net_pins, symbol_lib)
        for msg in ci:
            issues.append(msg)
            checked += cc
    except Exception:
        pass

    for it, a, k, an, kn in leds:
        if not an or not kn:
            continue
        # 沿电阻从阳极出发做 BFS；真地网是汇点，走到它即停止，不再往下传播
        seen = {an}
        stack = [an]
        reached = False
        while stack:
            cur = stack.pop()
            if driven(cur):
                reached = True
                break
            if is_true_gnd(cur):
                continue
            for r, num in net_pins.get(cur, ()):
                if not is_res(r):
                    continue
                other = "2" if num == "1" else "1"
                on = pin_net.get((r, other))
                if on and on not in seen:
                    seen.add(on)
                    stack.append(on)
        if not reached:
            issues.append(
                f"LED {it['ref']} 的阳极({an})经限流电阻只能回到 GND/悬空，"
                f"走不到电源或 GPIO 驱动源——回路无驱动，灯不会亮")
        checked += 1

    # 6d) 晶振负载电容：主晶振两脚网若无 pF 电容到真 GND，8MHz 起不来。
    #     公共端浮空网（OSC_CAP=[C5:2,C6:2] 无 GND 成员）同样报出。
    try:
        from .circuit_fix import _gnd_net, _has_load_cap, _Nets
        _ops = _Nets(netlist)
        _gnd = _gnd_net(_ops)
        if _gnd:
            for xt in items:
                if "crystal" not in str(xt.get("symbol", "")).lower():
                    continue
                for p in ("1", "2"):
                    xn = pin_net.get((xt["ref"], p))
                    if xn and not _has_load_cap(_ops, items, xn, _gnd):
                        issues.append(
                            f"晶振 {xt['ref']} 的 {p} 脚网 {xn} 无 pF 负载电容接 GND——"
                            f"振荡回路不完整，芯片可能不起振")
                        checked += 1
            # 浮空公共端：只有 pF 电容脚、无 GND/电源成员的网
            for name, members in net_pins.items():
                if len(members) < 2 or _GND_RE.search(name) or _SUPPLY_RE.match(name):
                    continue
                refs = {r for r, _ in members}
                its = [by_ref.get(r, {}) for r in refs]
                if all("c" in str(i.get("symbol", "")).lower().split(":")[-1]
                       and "pf" in str(i.get("value", "")).lower() for i in its):
                    issues.append(
                        f"网 {name} 只含 {len(members)} 个 pF 电容脚、无真正接地——"
                        f"负载电容浮空，晶振回路不成立")
                    checked += 1
    except Exception:
        pass

    # 6e) 串口 TX/RX 直连：UART 的 TXD 接 MCU 的 TX、RXD 接 RX，收发都不通。
    try:
        from .circuit_fix import _looks_uart_symbol, _is_mcu_item, _p, _mcu_uart_role
        for uart in items:
            if not _looks_uart_symbol(uart, symbol_lib):
                continue
            tx = _p(uart, symbol_lib, "TXD") or _p(uart, symbol_lib, "TX")
            rx = _p(uart, symbol_lib, "RXD") or _p(uart, symbol_lib, "RX")
            if not tx or not rx:
                continue
            tn = pin_net.get((uart["ref"], next(iter(tx))))
            rn = pin_net.get((uart["ref"], next(iter(rx))))
            if not tn or not rn or tn == rn:
                continue
            def _role(n):
                for r, num in net_pins.get(n, ()):
                    mcu = by_ref.get(r)
                    if not mcu or not _is_mcu_item(mcu):
                        continue
                    nm = ""
                    if symbol_lib:
                        try:
                            nm = str(symbol_lib.pin_names(mcu["symbol"]).get(int(num), ""))
                        except (ValueError, TypeError):
                            pass
                    role = _mcu_uart_role(nm, n)
                    if role:
                        return role
                return None
            if _role(tn) == "TX" and _role(rn) == "RX":
                issues.append(
                    f"{uart['ref']} 的 TXD 接 MCU 发送网 {tn}、RXD 接接收网 {rn}"
                    f"（收发直连）——串口对调后才能通信")
                checked += 1
    except Exception:
        pass

    # 6f) UART 的 TXD/RXD 整对漏接：LLM 常把 TXD/RXD 完全丢在网表外，
    #     MCU 侧 TX/RX 各自成为单脚网名；ERC/视觉/safety 全绿，
    #     但 USB 转串口一条线都不通。修复规则会补连，这里只做只读自检。
    try:
        from .circuit_fix import _looks_uart_symbol, _p
        for uart in items:
            if not _looks_uart_symbol(uart, symbol_lib):
                continue
            for u_role, pins in (("TXD", _p(uart, symbol_lib, "TXD")
                                  or _p(uart, symbol_lib, "TX")),
                                 ("RXD", _p(uart, symbol_lib, "RXD")
                                  or _p(uart, symbol_lib, "RX"))):
                if not pins:
                    continue
                num = next(iter(pins))
                net = pin_net.get((uart["ref"], num))
                if net and len(net_pins.get(net, ())) > 1:
                    continue                     # 已真正接到 MCU/其它脚
                m_role = "RX" if u_role == "TXD" else "TX"
                issues.append(
                    f"{uart['ref']} 的 {u_role}({uart['ref']}:{num}) "
                    f"{'悬空' if not net else '只在单脚网 ' + net}，"
                    f"未接到 MCU 的 USART_{m_role} 脚——USB 转串口不通")
                checked += 1
    except Exception:
        pass

    # 6g) BOM 自洽：封装针脚数少于符号引脚数（典型：CH340G 仍写 4 针排针）。
    #     这是采购/打板层面的硬错误，原理图与 ERC 都看不出来。
    try:
        from .circuit_fix import _footprint_mismatch
        for ref, fp, fp_pins, sym_pins in _footprint_mismatch(items, symbol_lib):
            issues.append(
                f"{ref} 的 BOM 封装 {fp} 仅 {fp_pins} 脚，但符号有 {sym_pins} 脚——"
                f"按此清单采购/打板会拿到错误器件")
            checked += 1
    except Exception:
        pass

    return {"ok": not issues, "issues": issues, "checked": checked}
