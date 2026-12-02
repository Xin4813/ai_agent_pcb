"""换名验证：新增规则在真实数据改位号后仍按结构工作（幂等、无假提示）。"""
import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.circuit_fix import fix_topology
from src.kicad_writer import _cluster_crystal_caps
from src.symbol_lib import SymbolLib
from src.safety import check_electrical

lib = SymbolLib(r"C:/Users/Gray/AppData/Local/Programs/KiCad/8.0/share/kicad/symbols")
d = ROOT / "examples/output/web_sessions/1e980b1d"
if (d / "bom.json").exists() and (d / "netlist.json").exists():
    bom = json.loads((d / "bom.json").read_text(encoding="utf-8"))
    nl = json.loads((d / "netlist.json").read_text(encoding="utf-8"))

    # 所有位号换名 + 网名换名，验证规则不依赖具体命名
    refs = {it["ref"]: f"{it['ref'][0]}9{it['ref'][1:]}" for it in bom["items"]}
    # LED2_GND -> LED9_GND, LED_A_LED2 -> LED_A_LED9 等
    netmap = {}
    for net in nl["nets"]:
        if "led2" in net["name"].lower():
            netmap[net["name"]] = net["name"].lower().replace("led2", "led9")
        elif "j1" in net["name"].lower():
            netmap[net["name"]] = net["name"].replace("J1", "J9")

    b2, n2 = copy.deepcopy(bom), copy.deepcopy(nl)
    for it in b2["items"]:
        it["ref"] = refs.get(it["ref"], it["ref"])
    for net in n2["nets"]:
        net["pins"] = [f"{refs.get(p.split(':')[0], p.split(':')[0])}:{p.split(':')[1]}"
                       if ":" in p else p for p in net["pins"]]
        net["name"] = netmap.get(net["name"], net["name"])

    fixes = fix_topology(b2, n2, lib)
    warnings = check_electrical(b2, n2, lib)
    print("换名后幂等 fixes:", fixes)
    print("换名后安全告警:", len(warnings))
    assert not fixes, "换名后不应再产生修复（原会话已修好）"
    assert not warnings, "换名后不应有安全告警"

    # 验证关键结构在换名后仍成立：GPIO→R→LED 与 UART GND
    def netof(p):
        return next((x["name"] for x in n2["nets"] if p in x["pins"]), None)

    new_u = refs["U1"]
    assert netof(f"{new_u}:2") == netof(refs["R3"] + ":1"), "GPIO 未接到 LED 限流电阻"
    assert netof(refs["J1"] + ":1") == "GND", "UART GND 未接地"
    print("换名验证通过：规则按结构工作，不依赖具体位号/网名")
else:
    print("跳过历史会话换名验证：1e980b1d 不在当前输出目录")

# VI/VO/VBUS 同网旁路：合成一个不含历史会话文件的最小电路，验证规则按
# 引脚语义拆出独立输入网，不依赖 +3V3_2 这类网名或 U1/U2/J1 位号。
from src.functional_check import check_functional  # noqa: E402

b3 = {"items": [
    {"ref": "X1", "name": "主控", "value": "ESP32-WROOM-32",
     "symbol": "RF_Module:ESP32-WROOM-32", "qty": 1},
    {"ref": "X2", "name": "稳压器", "value": "AMS1117-3.3",
     "symbol": "Regulator_Linear:AMS1117-3.3", "qty": 1},
    {"ref": "P1", "name": "USB 接口", "value": "Micro USB",
     "symbol": "Connector:Conn_01x05_Pin", "qty": 1},
    {"ref": "D1", "name": "去耦电容", "value": "0.1uF",
     "symbol": "Device:C", "qty": 1},
]}
n3 = {"nets": [
    {"name": "MIXED_RAIL", "pins": ["X1:2", "X2:2", "X2:3", "P1:1", "D1:1"]},
    {"name": "RETURN",
     "pins": ["X1:1", "X1:15", "X1:38", "X1:39", "X2:1", "P1:5", "D1:2"]},
]}
assert not check_functional(b3, n3, lib)["ok"], "合成电路修复前应报 VI/VO 同网"
fixes3 = fix_topology(b3, n3, lib)
assert any("拆出输入网" in x for x in fixes3), fixes3

def net3(pin):
    return next((net["name"] for net in n3["nets"] if pin in net["pins"]), None)

assert net3("X2:3") != net3("X2:2"), "VI/VO 仍同网，稳压器仍被旁路"
assert net3("P1:1") == net3("X2:3"), "USB VBUS 未回到稳压器输入"
assert net3("X1:2") == net3("X2:2"), "主控 VDD 未留在 3.3V 输出网"
assert check_functional(b3, n3, lib)["ok"], "修复后仍有功能错误"
assert not fix_topology(b3, n3, lib), "VI/VO 拆分规则不幂等"
print("VI/VO 同网旁路验证通过：按引脚语义拆网，按网名/位号无关")

# LED 镜像形态：限流电阻与 LED 并联在 GPIO 上，且 GPIO 被上拉到电源。
# 用 X9/L9/R7/R9 和任意网名验证规则按结构工作，不依赖 cb9232bd 的位号/网名。
b4 = {"items": [
    {"ref": "X9", "name": "主控", "value": "ESP32-WROOM-32",
     "symbol": "RF_Module:ESP32-WROOM-32", "qty": 1},
    {"ref": "L9", "name": "LED", "value": "blue",
     "symbol": "Device:LED", "qty": 1},
    {"ref": "R7", "name": "LED限流电阻", "value": "330",
     "symbol": "Device:R", "qty": 1},
    {"ref": "R9", "name": "GPIO上拉电阻", "value": "10k",
     "symbol": "Device:R", "qty": 1},
]}
n4 = {"nets": [
    {"name": "+3V3_TEST", "pins": ["X9:2", "R9:1"]},
    {"name": "RETURN_GND_TEST",
     "pins": ["X9:1", "X9:15", "X9:38", "X9:39"]},
    {"name": "GPIO_X", "pins": ["X9:24", "R9:2", "R7:2", "L9:1"]},
    {"name": "ANODE_X", "pins": ["R7:1", "L9:2"]},
]}
assert any("上拉到" in x for x in check_functional(b4, n4, lib)["issues"]), \
    "合成镜像电路修复前应报 GPIO 被上拉"
fixes4 = fix_topology(b4, n4, lib)
assert any("上拉电阻 R9" in x and "阴极" in x for x in fixes4), fixes4

def net4(pin):
    return next((net["name"] for net in n4["nets"] if pin in net["pins"]), None)

assert all("R9" not in pin for net in n4["nets"] for pin in net["pins"]), \
    "上拉电阻未从所有网络中摘除"
assert net4("L9:1") == "RETURN_GND_TEST", "LED 阴极未改接 GND"
assert net4("R7:2") == "GPIO_X" and net4("R7:1") == net4("L9:2"), \
    "GPIO→限流电阻→LED→GND 串联回路未建立"
assert check_functional(b4, n4, lib)["ok"], "镜像 LED 修复后仍有功能错误"
assert not fix_topology(b4, n4, lib), "镜像 LED 修复规则不幂等"
print("镜像 LED 上拉常亮验证通过：删上拉并改阴极接地，按网名/位号无关")

# VDD 网经串联电阻挂到稳压输出轨：网名任意（SUPPLY_RAIL / CORE_VDD_TEST），
# 位号全部换掉，验证按引脚语义识别并删电阻并轨，不误伤电源指示灯。
b5 = {"items": [
    {"ref": "Q1", "name": "主控", "value": "ESP32-WROOM-32",
     "symbol": "RF_Module:ESP32-WROOM-32", "qty": 1},
    {"ref": "Q2", "name": "稳压器", "value": "AMS1117-3.3",
     "symbol": "Regulator_Linear:AMS1117-3.3", "qty": 1},
    {"ref": "P1", "name": "USB 接口", "value": "Micro USB",
     "symbol": "Connector:Conn_01x05_Pin", "qty": 1},
    {"ref": "S1", "name": "EN 上拉", "value": "10k",
     "symbol": "Device:R", "qty": 1},
    {"ref": "S4", "name": "IO0 上拉", "value": "10k",
     "symbol": "Device:R", "qty": 1},
    {"ref": "S2", "name": "串联电阻", "value": "1k",
     "symbol": "Device:R", "qty": 1},
    {"ref": "S3", "name": "LED 限流", "value": "1k",
     "symbol": "Device:R", "qty": 1},
    {"ref": "E1", "name": "LED", "value": "red",
     "symbol": "Device:LED", "qty": 1},
]}
n5 = {"nets": [
    {"name": "SUPPLY_RAIL", "pins": ["Q2:2", "S2:2", "S3:1"]},
    {"name": "CORE_VDD_TEST", "pins": ["Q1:2", "S1:1", "S4:1", "S2:1"]},
    {"name": "USB_VBUS", "pins": ["P1:1", "Q2:3"]},
    {"name": "GND", "pins": ["Q1:1", "Q1:15", "Q1:38", "Q1:39", "Q2:1",
                             "P1:5", "E1:1"]},
    {"name": "EN_TEST", "pins": ["Q1:3", "S1:2"]},
    {"name": "IO0_TEST", "pins": ["Q1:25", "S4:2"]},
    {"name": "LED_A_TEST", "pins": ["S3:2", "E1:2"]},
]}
assert any("串联到稳压输出" in x for x in check_functional(b5, n5, lib)["issues"]), \
    "合成电路修复前应报 VDD 经电阻串联供电"
fixes5 = fix_topology(b5, n5, lib)
assert any("串联电阻 S2" in x for x in fixes5), fixes5

def net5(pin):
    return next((net["name"] for net in n5["nets"] if pin in net["pins"]), None)

assert all("S2" not in pin for net in n5["nets"] for pin in net["pins"]), \
    "串联电阻未从所有网络中摘除"
assert net5("Q1:2") == net5("Q2:2") == net5("S1:1") == net5("S4:1"), \
    "VDD/上拉未并入稳压输出轨"
assert net5("E1:2") == net5("S3:2"), "电源指示灯回路被破坏"
assert check_functional(b5, n5, lib)["ok"], "串联电阻修复后仍有功能错误"
assert not fix_topology(b5, n5, lib), "串联电阻修复规则不幂等"
print("VDD 串联电阻供电验证通过：按引脚语义并轨删电阻，按网名/位号无关")

# 晶振负载电容散落：纯坐标对调，不依赖网名/位号，且不改变网表与坐标集合。
# 位号刻意用非常规名字，网名也避开 XTAL/GND/VCC 等常见词。
b6 = {"items": (
    [{"ref": "ZZ9", "name": "晶振", "value": "12MHz",
      "symbol": "Device:Crystal", "qty": 1}]
    + [{"ref": f"RR{i}", "name": "上拉", "value": "10k",
        "symbol": "Device:R", "qty": 1} for i in range(4)]
    + [{"ref": "CC7", "name": "晶振负载", "value": "22pF",
        "symbol": "Device:C", "qty": 1},
       {"ref": "CC8", "name": "去耦", "value": "0.1uF",
        "symbol": "Device:C", "qty": 1},
       {"ref": "UU9", "name": "驱动", "value": "CH340G",
        "symbol": "Interface_USB:CH340G", "qty": 1}
])}
n6 = {"nets": [
    {"name": "LOOP_A", "pins": [f"RR{i}:1" for i in range(4)]
     + ["CC8:1", "UU9:1"]},
    {"name": "LOOP_B", "pins": [f"RR{i}:2" for i in range(4)]
     + ["CC8:2", "UU9:2"]},
    {"name": "ODD_NET_NAME", "pins": ["ZZ9:1", "CC7:1", "UU9:3"]},
    {"name": "OTHER_ODD", "pins": ["ZZ9:2", "UU9:4"]},
]}
pos6 = {"ZZ9": (200.0, 150.0), "CC7": (30.0, 150.0), "CC8": (210.0, 120.0)}
pos6.update({f"RR{i}": (60.0 + 8 * i, 60.0) for i in range(4)})
pos6["UU9"] = (150.0, 80.0)
n6_before = json.dumps(n6, sort_keys=True)
new6 = _cluster_crystal_caps(b6["items"], lib, n6, pos6, "A4")
assert json.dumps(n6, sort_keys=True) == n6_before, "布局规则不应改动网表"
assert new6["ZZ9"] == pos6["ZZ9"], "晶振本体不应移动"
def _dist6(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
assert _dist6(new6["CC7"], new6["ZZ9"]) < _dist6(pos6["CC7"], pos6["ZZ9"]), \
    "散落的晶振负载电容应被收回晶振附近"
assert len(set(new6.values())) == len(pos6), "元件位置不得重合"
assert new6["UU9"] == pos6["UU9"], "非晶振网元件不应移动"
print("晶振电容就近布局验证通过：纯坐标修正，按网名/位号无关")

# USB-UART 桥片 VCC 只挂排针/孤立网：网名任意（NO_SOURCE_RAIL），位号全换。
# 修复前功能自检应抓到「无电源来源」，修复后桥片 VCC 与 USB VBUS/LDO 输入并轨。
b7 = {"items": [
    {"ref": "X8", "name": "主控", "value": "ESP32-WROOM-32",
     "symbol": "RF_Module:ESP32-WROOM-32", "qty": 1},
    {"ref": "Q7", "name": "稳压器", "value": "AMS1117-3.3",
     "symbol": "Regulator_Linear:AMS1117-3.3", "qty": 1},
    {"ref": "P7", "name": "USB", "value": "Micro USB",
     "symbol": "Connector:Conn_01x05_Pin", "qty": 1},
    {"ref": "T7", "name": "桥片", "value": "CH340G",
     "symbol": "Interface_USB:CH340G", "qty": 1},
    {"ref": "K7", "name": "扩展排针", "value": "1x20",
     "symbol": "Connector:Conn_01x20_Pin", "qty": 1},
    {"ref": "D7", "name": "输入电容", "value": "10uF",
     "symbol": "Device:C", "qty": 1},
]}
n7 = {"nets": [
    {"name": "RAW_SOURCE", "pins": ["P7:1", "Q7:3", "D7:1"]},
    {"name": "LOGIC_3V", "pins": ["Q7:2", "X8:2"]},
    {"name": "NET_GND", "pins": ["P7:5", "Q7:1", "T7:1", "X8:1",
                                 "X8:15", "X8:38", "X8:39", "D7:2"]},
    {"name": "NO_SOURCE_RAIL", "pins": ["T7:16", "K7:4"]},
    {"name": "USB_DATA_P", "pins": ["P7:3", "T7:5"]},
    {"name": "USB_DATA_M", "pins": ["P7:2", "T7:6"]},
    {"name": "UART_TO_MCU_T", "pins": ["T7:2", "X8:34"]},
    {"name": "UART_TO_MCU_R", "pins": ["T7:3", "X8:35"]},
    {"name": "BRIDGE_XI", "pins": ["T7:7"]},
    {"name": "BRIDGE_XO", "pins": ["T7:8"]},
    {"name": "BRIDGE_V3", "pins": ["T7:4"]},
]}
assert any("没有稳压器或 USB VBUS" in x
           for x in check_functional(b7, n7, lib)["issues"]), \
    "合成桥片电路修复前应报 VCC 无电源来源"
fixes7 = fix_topology(b7, n7, lib)
assert any("T7:16" in x and "真实供电网 RAW_SOURCE" in x for x in fixes7), fixes7

def net7(pin):
    return next((net["name"] for net in n7["nets"] if pin in net["pins"]), None)

assert net7("T7:16") == net7("P7:1") == net7("Q7:3"), \
    "桥片 VCC 未接到 USB VBUS/LDO 输入网"
assert net7("K7:4") == net7("P7:1"), "孤立网上的排针脚未随桥片 VCC 并回电源"
assert check_functional(b7, n7, lib)["ok"], "桥片供电修复后仍有功能错误"
assert not fix_topology(b7, n7, lib), "桥片供电修复规则不幂等"
print("USB-UART 桥片供电验证通过：按引脚语义找真实电源，网名/位号无关")

# 桥片 VCC 误接 GND 时，只能救桥片自身 VCC；GND 上的电容/连接器地脚不能跟着并到 5V。
b8, n8 = copy.deepcopy(b7), copy.deepcopy(n7)
for net in n8["nets"]:
    if "T7:16" in net["pins"]:
        net["pins"].remove("T7:16")
for net in n8["nets"]:
    if net["name"] == "NET_GND":
        net["pins"].append("T7:16")
fixes8 = fix_topology(b8, n8, lib)
assert any("T7:16" in x and "真实供电网 RAW_SOURCE" in x for x in fixes8), fixes8
def net8(pin):
    return next((net["name"] for net in n8["nets"] if pin in net["pins"]), None)


assert net8("T7:16") == net8("P7:1"), "桥片 VCC 未从 GND 救回电源"
assert net8("P7:5") == net8("D7:2") == "NET_GND", "GND 上的地脚被误并到电源"
assert check_functional(b8, n8, lib)["ok"], "GND 纠偏后仍有功能错误"
print("桥片 VCC 误接 GND 验证通过：只救 VCC，不搬 GND 网络")

# LDO 的 VI 对地无输入储能电容：网名、位号、BOM 文案全避开常见词。
# 修复前功能自检必须报出；修复后补 ≥1µF 电容且幂等。
b9 = {"items": [
    {"ref": "ZQ", "name": "电源调剂", "value": "AMS1117-3.3",
     "symbol": "Regulator_Linear:AMS1117-3.3", "qty": 1},
    {"ref": "MP", "name": "入口", "value": "5V",
     "symbol": "Connector:Conn_01x02_Pin", "qty": 1},
]}
n9 = {"nets": [
    {"name": "ODD_IN", "pins": ["MP:1", "ZQ:3"]},
    {"name": "ODD_EARTH", "pins": ["MP:2", "ZQ:1"]},
    {"name": "ODD_OUT", "pins": ["ZQ:2"]},
]}
assert any("VI 网 ODD_IN 无 ≥1µF" in x
           for x in check_functional(b9, n9, lib)["issues"]), \
    "合成 LDO 修复前应报 VI 无输入电容"
fixes9 = fix_topology(b9, n9, lib)
assert any("新增 C1（10uF）" in x and "ZQ" in x for x in fixes9), fixes9

def net9(pin):
    return next((net["name"] for net in n9["nets"] if pin in net["pins"]), None)

assert net9("C1:1") == "ODD_IN" and net9("C1:2") == "ODD_EARTH", \
    "输入电容未跨接在 VI 与 GND 之间"
assert check_functional(b9, n9, lib)["ok"], "输入电容修复后仍有功能错误"
assert not fix_topology(b9, n9, lib), "输入电容修复规则不幂等"

# 0.1µF / pF 不算输入储能；已有 10µF（含 µ 字符）则不重复补。
b10, n10 = copy.deepcopy(b9), copy.deepcopy(n9)
b10["items"][0]["ref"] = "QQ"
b10["items"][1]["ref"] = "NP"
for net in n10["nets"]:
    net["pins"] = [p.replace("ZQ", "QQ").replace("MP", "NP")
                   .replace("C1", "CC9") for p in net["pins"]]
b10["items"].append({"ref": "CC9", "name": "小电容", "value": "0.1uF",
                     "symbol": "Device:C", "qty": 1})
assert any("无 ≥1µF" in x for x in check_functional(b10, n10, lib)["issues"]), \
    "0.1µF 不应被当成 LDO 输入储能电容"
fixes10 = fix_topology(b10, n10, lib)
assert any("新增 C" in x for x in fixes10), fixes10
assert check_functional(b10, n10, lib)["ok"], "补 10µF 后仍有功能错误"

b11, n11 = copy.deepcopy(b10), copy.deepcopy(n10)
for it in b11["items"]:
    if it["ref"] == "CC9":
        it["value"] = "10µF"
assert not fix_topology(b11, n11, lib), "已有 10µF 输入电容时不应重复补"
assert check_functional(b11, n11, lib)["ok"], "已有 10µF 却被功能自检误报"
print("LDO 输入电容验证通过：按 VI/GND 引脚语义补 10µF，网名/位号/文案无关")
