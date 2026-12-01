# AI Agent 电路板设计

> 课程大作业：用一句自然语言描述需求，由 AI Agent 自动产出 **BOM（物料清单）→ 引脚级网表 JSON → KiCad 8 可直接打开的原理图（.kicad_sch）**，并支持交互式修订与 ERC 电气规则校验。

## 1. 项目简介
本项目实现一个「自然语言 → 电路板原理图」的 AI Agent 流水线：

1. **需求解析**：把"帮我设计一块 Arduino 最小系统板"这类句子，转成结构化 BOM。
2. **网表生成**：基于 BOM 与电路知识，生成引脚级连接关系（netlist JSON），带自纠错校验循环。
3. **原理图生成**：把网表自动绘制成 KiCad 8 原理图（`.kicad_sch`），并内嵌符号库、可被 KiCad 直接打开。
4. **ERC 校验**：通过 `kicad-cli sch erc` 做电气规则检查，形成"生成—检查—修订"闭环。
5. **交互修订**：用自然语言指令（如"把电容换成 100nF"）迭代修改设计。

## 2. 环境要求
- Python 3.11+
- KiCad 8（本仓库用 8.0.9 验证；安装后程序会**自动探测**符号库与 kicad-cli，无需手动配路径）
- 一个 OpenAI 兼容的 LLM API（可选：不配密钥可用 `--mock` 离线模式跑通全流程）

> **KiCad 路径自动探测**：程序会按「config.toml → 环境变量 → PATH → 各平台默认安装目录」的顺序自动找到 KiCad 8 的符号库和 `kicad-cli`，Windows / macOS / Linux 均适用。如果你的 KiCad 装在非标准位置，只需任选一种方式告诉程序：
> - 命令行加 `--symbols-dir "你的路径/share/kicad/symbols"`；或
> - 设置环境变量 `KICAD_SYMBOL_DIR`（符号库目录）和/或 `KICAD_INSTALL_DIR`（安装根目录）；或
> - 在 `config/config.toml` 的 `[kicad] install_dir` 里填安装根目录（TOML 路径用正斜杠 `/`）。

## 3. 安装步骤
```bash
git clone https://github.com/Xin4813/ai_agent_pcb.git
cd ai_agent_pcb
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r requirements.txt
```

**只想离线跑通（无需密钥、无需 config.toml）**：直接跳到第 4 节执行 `--mock` 命令即可，最快 1 分钟看到原理图。

**想用真实 LLM**：复制配置模板并填入 API Key（`config.toml` 已被 .gitignore 忽略，不会提交）：
```bash
cp config/config.example.toml config/config.toml   # 然后填入你的 API Key
```

## 4. 运行命令
```bash
# 离线模式（无需密钥，用内置 Arduino 最小系统板知识库，推荐先跑通）
python -m src.cli "帮我设计一块 Arduino 最小系统板" --mock --out examples/output

# 真实 LLM 模式（需先在 config.toml 填好密钥）
python -m src.cli "帮我设计一块 Arduino 最小系统板" --out examples/output

# 交互修订：生成后输入指令，如 "把电容换成 100nF"，输入 exit 退出
python -m src.cli "帮我设计一块 Arduino 最小系统板" --mock -i
```
> Windows 下若用 PowerShell 换用反引号 `` ` `` 续行（或直接写在一行）；上面命令已是最简形式，直接复制即可运行。KiCad 符号库会自动探测，不需要 `--symbols-dir`。

网页版（可视化交互 + 自动生成 ERC/视觉/安全/功能四检报告）：
```bash
python web/server.py            # 然后浏览器打开 http://127.0.0.1:8000
```

> **非离线模式报「未安装 openai 库」**：说明启动网页的 Python 与执行 `pip install -r requirements.txt` 的 Python 不是同一个。请在**同一个解释器**下执行 `python -m pip install -r requirements.txt`，再用该解释器启动 `python web/server.py`；或勾选「离线模式」绕过 LLM。

> **修改代码或知识库模板后必须重启网页服务**：`web/server.py` 是常驻进程，Python 模块与内置模板在启动时一次性载入内存；之后只改文件、提交或 push，运行中的网站仍会用旧逻辑/旧模板生成原理图。重启后再用 `python tests/audit_full.py` 做一次五维回归，确认 ERC / 布局 / 安全 / 功能 / 拓扑修复均为 0。

> **排错与通用修复速查**（细节见 `docs/设计报告.docx` 末尾汇总表，不再逐次展开长文）：
>
> | 场景 | 已固化处理 |
> | --- | --- |
> | 后端异常 | 完整堆栈写入 `server_error.log`，前端显示最后一个项目内代码帧 |
> | UART / CH340G | TX/RX 整对补连并交叉；`TXD0/RXD0` 这类带编号的 MCU 脚名也按串口语义识别（不再被网名带偏）；3.3V 供电时 V3 经 0Ω 并 VCC；BOM 封装/文案同步；USB 口 D± 直连 MCU 串口且无转串口芯片时补 CH340G，D±→UD±、TXD/RXD 交叉回 MCU；4 针 Type-C/Type-B（Conn_01x04_Pin）也识别为 USB 口，D± 自短接或误挂 MCU USB 脚时拆开重接 UD± 并摘掉误接 MCU 脚；排针标称 2×N 但符号实际 1×N 时按符号改为 1×N |
> | BOOT0 / USB 细节 | BOOT0 只挂 MCU 与排针而无下拉时补 10kΩ 到 GND；Micro-B 的 ID(Pin_4) 误接 DTR/RTS/SWDIO 时悬空（接地是 OTG 主机模式，保留）；USB 符号脚数盖不住网表脚号时升级为 5 脚 Micro-B；USB VBUS 悬空、落在只有一脚的孤立网或误接 SWDIO/R232 等信号网时，按稳压器 VI/桥片 VCC 语义补到真实 5V 输入网；4 针 USB-B 的 GND 按符号末脚（Pin_4）判定，不再套 Micro-B 的 5 脚；CH340G 的 XI/XO 被 5V 电阻偏置时断开 5V 侧，V3 电容跨接 5V 与 3.3V 时把 5V 侧改接 GND；名为 USB_DP_PULLUP 却把电源上拉到 MCU 空闲 GPIO（网内无 USB D+/UART UD+）时删除该假上拉电阻及幽灵网——CH340G 等桥片内置 D+ 上拉 |
> | 电源域 | 悬空电源脚并 3.3V；5V 输入口不落在 3.3V 输出网；稳压器 VI 补输入；BOM 明确标注“输出滤波/输出电容”的电容若接在稳压器输入端（输出端无滤波、LDO 易振荡，ERC/视觉/安全全绿）自动迁到 VO 网；2P 电源排针两脚同接电源网（无地回流、ERC 查不出）时自动把 2 脚改接 GND；多针扩展排针（≥3 脚）全脚并到同一电源网（整排无 IO 无地、外接短电源）时重布为 1 脚电源 / 2 脚 GND / 其余逐脚引出空闲 GPIO |
> | LED / 按键 / 无源件 | 限流电阻挪到阳极且保持 GPIO 驱动；GPIO 被上拉电阻拉到电源导致常亮时删上拉电阻；孤立网断头电阻改接 3.3V（用户灯再转 GPIO）；其余单脚孤立电阻删除；低有效 NRST 按键单脚归 GND；高有效 RST（8051，网上有电容→VCC、电阻→GND）按键必须并到电容两端接 VCC，接 GND 时按下不会复位，功能自检新增该项；8051 的 P0/P0.x/ADx 是开漏口，已接出到排针而网上无电源上拉时补 10kΩ 到 VCC（ERC/网表/视觉全绿也无法输出高电平），已有排阻/上拉则不重复添加 |
> | 晶振 / SWD / USB / ICSP / IO | 短路晶振拆网去重；负载电容公共端网名含 GND 但没并进主地（如 C7_GND）时按成员判定并入 GND；SWD 整对引出；USB GND 归位（4 针口按末脚判 GND）；2×3 ICSP 信号脚已接而 2 脚 VCC / 6 脚 GND 悬空时补接主电源与地（ERC 0 但编程器无供电/回流地，功能自检新增该项）；整组 IO 补排针 |
> | 排版 | 标签沿同网导线滑动避让、避开异网邻线；异网中段十字交叉拆先布线重布（不降则回滚，并清除本次新增收口点，避免导线与 stub 落点不一致导致引脚未连接）；长两脚网同轴无阻挡时改实线直连，不同轴一对一信号先 L 型再 A*，排针留通道；ICSP+数据+AREF 这类混合排针（跨度>3 脚距且映射折返≥2，或小排针≤6 脚且信号脚号内部有空档）保留两端同名标签，**禁止再回退成实线折线**；含晶振多端长网各端标签，避免绕芯片回环；排针对齐把非总线元件属性文字（擦边容差 1 格）和连接器朝芯片一侧的 STUB reach（对符号本体零容差）分开避让，冲突自动换列并留备用列；标签沿整条 stub 找安全落点，导线随之内收，不穿相邻芯片；属性文字上下双向避让并避开固定引脚 stub，避免贴行或被穿字；直连路径选中即独占边/拐点防并线；兜底标签 stub 必画 |
> | 网页结果区 | 「已自动修正 N 处」默认收起，点徽章或标题展开明细，不再一长串铺开 |
>
> **验证口径**：改动后先 `python tests/audit_full.py` 跑全量历史会话，再重启网页服务用同一提示词连续生成多次，逐次确认 `ok=true`、ERC=0、功能问题 0、视觉错误 0；交付前用 `kicad-cli sch export netlist` 逐脚核对关键网络。

## 5. ERC 电气规则校验
生成原理图后，可用 KiCad 命令行做校验（`src/kicad_writer.py` 已把符号库内嵌进 `.kicad_sch`，因此 `kicad-cli` 能独立解析）：
```bash
# 把 <生成的原理图> 换成 examples/output/schematic/ 下实际的 .kicad_sch 文件
kicad-cli sch erc "examples/output/schematic/<生成的原理图>.kicad_sch" ^
    --output "examples/output/schematic/erc.txt"
```
> 更省事的方式：直接用网页版 `python web/server.py`，每次生成会自动跑 ERC + 视觉 + 安全 + 功能四检，并在结果区显示徽章，无需手敲命令。

> 最小系统板只连接 VCC/GND/RESET/XTAL1/XTAL2/LED 等必要网络，其余 GPIO 故意留空。系统会自动为悬空引脚补 No-Connect 标志、为电源网络补驱动，因此最终 ERC 为 0 违规；把历史基线 63 条收敛到 0，正是"检查闭环"要展示的内容。若发现某个端口组（如 STM32 的 PB0–PB15）整组一个都没接、而同芯片其它端口已引出，系统会自动新增同针数排针并逐脚引出，无需人工截图指出。

ERC 只查电气，查不出"文字压线""导线穿过符号""旗标叠在一起"这类**排版重叠**。这部分由独立的布局自检负责（`src/visual_check.py`），与 ERC 互补：
```bash
# 一键扫描所有原理图的排版重叠，有重叠时退出码为 1
python tests/check_overlaps.py --all
# 只扫指定文件
python tests/check_overlaps.py "examples/output/schematic/LM1117稳压电源模块.kicad_sch"
```
检测范围：文字互压、导线穿文字/符号本体/PWR_FLAG 菱形、旗标互压、标题栏侵入、导线十字交叉。网页前端每次生成后会自动跑这项检查，在结果区显示"布局"徽章，点开可看详情——排版问题无需再靠人工截图发现。

## 6. 目录结构
- `src/`        Agent 全部代码（config / llm_client / knowledge / validator / symbol_lib / bom_generator / netlist_generator / kicad_writer / visual_check / agent / cli）
- `docs/`       设计报告与架构说明（`architecture.md`）
- `examples/`   生成的 BOM / 网表 / 原理图样例与 ERC 报告
- `config/`     `config.example.toml`（模板，已提交）与 `config.toml`（真实配置，已忽略）
- `tests/`      测试
- `assets/`     符号库等素材

## 7. AI 使用声明
- 本项目的代码骨架、KiCad S-expression 解析/生成逻辑、ERC 内嵌符号等关键实现，由 AI 辅助生成并在本地调试验证。
- 离线知识库（Arduino 最小系统板 BOM/网表）为内置示例数据，真实 LLM 模式下由模型根据自然语言需求生成。
