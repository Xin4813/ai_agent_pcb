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
>
> **生成是异步任务，页面会显示进度**：提交后立即返回 `job_id`，前端每 2 秒轮询 `/api/job?id=...` 直到完成。真实 LLM + ERC/功能闭环常需 2–10 分钟，页面显示"已用时 N 秒"，**请勿关闭页面**；早期版本后端 600s 硬超时会误报"处理超时"，但后台其实仍在跑并真的产出了原理图（假失败），现已改为异步轮询，不再按固定时长切断。程序化同步调用可带 `"sync": true`（最长等待 30 分钟）。

> **排错与通用修复速查**（细节见 `docs/设计报告.docx` 附录 A 分类索引，不再逐次展开长文）：
>
> | 场景 | 已固化处理 |
> | --- | --- |
> | 后端异常 | 完整堆栈写入 `server_error.log`，前端显示最后一个项目内代码帧 |
> | UART / CH340G | 按引脚语义识别 TX/RX（含 `TXD0/RXD0`），整对补连并交叉；被误标成 `USB_D±` 的 UART 网改名 `UART_TXD/RXD`，标准名还给 USB 差分网；USB D± 直连 MCU 时补 CH340G；4 针口按符号识别；V3 电平匹配、晶振偏置、假 D+ 上拉按电气语义修正；桥片 VCC 只在孤立网/排针（网名像 `USB_VBUS` 但网内无电源）时并回 USB VBUS/LDO 输入，误接 GND 时只救 VCC、不搬 GND 上的地脚 |
> | BOOT0 / USB 细节 | BOOT0 无下拉补 10kΩ→GND；Micro-B ID 悬空；USB 符号脚数不足升级 5 脚；VBUS 按稳压器 VI / 桥片 VCC 语义补真 5V；GND 按符号实际末脚判定；CH340G XI/XO/V3 误偏置断开并改接 GND |
> | 电源域 | 悬空电源脚并 3.3V；VI 补输入（候选输入网若是 3.3V 稳压输出网则拒绝）；若 VI/VO/VBUS 已同网把稳压器旁路，按引脚语义拆出独立 `*_VIN`（VBUS↔VI），3.3V 负载留在原网；芯片 VDD 网只靠电阻串到稳压输出轨时，删该串联电阻并把 VDD/上拉整网并入输出轨（网名 VCC/VOUT 不作判据）；BOM 标注「输出滤波」的电容误接输入端时迁到 VO；VI 网无 ≥1µF 对地储能电容时补 10µF（AMS1117 等 LDO 建议值，避免长线输入自激/上电浪涌）；2P 排针两脚同接电源时 2 脚改 GND；多针排针整排并电源时重布为电源/GND/逐脚 GPIO |
> | LED / 按键 / 无源件 | 限流电阻挪到阳极且保持 GPIO 驱动；GPIO 被错误上拉导致灯常亮时删上拉，镜像并联形态同时把阴极改接 GND，统一恢复 GPIO→电阻→LED→GND；孤立断头电阻改接或删除；LED 与限流电阻并联成孤立环（两极都无驱动）时改接为电源→电阻→LED→GND 串联；低有效 NRST 按键归 GND；高有效 RST（8051）按键并电容两端接 VCC；8051 P0 开漏口已接出无上拉时补 10kΩ→VCC |
> | 晶振 / SWD / USB / ICSP / IO | 短路晶振拆网去重；负载电容假地按成员判定并入 GND；SWD 整对引出；USB GND 归位；2×3 ICSP 的 VCC/GND 悬空时补接并加功能自检；整组 IO 补排针 |
> | 排版 | 标签沿同网滑动避让异网邻线；异网中段交叉拆线重布（无改善回滚）；长两脚网同轴直连、异轴 L 型/A*；混合排针保留同名标签不回退实线折线；晶振多端长网各端标签；晶振负载电容被挤远时与同尺寸电源/地去耦电容对调位置（纯坐标互换，不改网表、位号、纸张）；属性文字与 STUB 双向避让、直连路径独占边/拐点；兜底标签 stub 必画 |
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

> **关于"DRC 检查闭环"（进阶挑战）的口径**：作业要求的是"让 Agent 自动运行设计规则检查 → 读错误报告 → 改设计 → 再检查，直到通过"。本项目交付物是**原理图**（`.kicad_sch`），尚未进入 PCB 布线阶段；KiCad 在原理图阶段对应的自动规则检查就是 **ERC（Electrical Rules Check，电气规则检查）**。因此本项目的"DRC 检查闭环"以原理图层面的 ERC 自动检查闭环实现：`kicad-cli sch erc` 出报告 → 读取违规项 → 通用规则修复（电源标志 / No-Connect / 拓扑语义）→ 重新生成 → 再跑 ERC，迭代收敛至 0 违规。闭环机制与作业要求完全一致，只是检查载体为原理图 ERC 而非 PCB DRC；答辩时按此口径陈述，不把 ERC 说成已做 PCB DRC。真正的 PCB 设计规则检查（布线后 DRC）属于未开展的展望项。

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

## 7. AI 使用声明与出处
- **使用模型**：真实 LLM 模式使用 OpenAI 兼容接口，课程提供的模型为 `SDU-AI/DeepSeek-V4-Flash`（见 `config/config.toml`；该文件已 gitignore，仓库只提交 `config.example.toml` 模板，其中地址为占位示例）。离线 `--mock` 模式不调用模型，用内置知识库。
- AI 辅助范围：本项目的代码骨架、KiCad S-expression 解析/生成逻辑、ERC 内嵌符号、检查脚本与文档排版由 AI 辅助生成，并在本地逐项调试验证；电路方案、板卡选型与核心设计决策由作者把关，关键实现均可口头解释。
- 离线知识库（Arduino 最小系统板 BOM/网表）为内置示例数据，真实 LLM 模式下由模型根据自然语言需求生成。
- **代码出处**：本仓库（https://github.com/Xin4813/ai_agent_pcb.git）为作者原创实现，**未直接复制任何开源仓库或往届成果**。项目按课程作业提供的技术路线（自然语言 → BOM → 网表 JSON → KiCad 原理图 → 检查闭环）独立搭建；KiCad 8 开源符号库为 KiCad 项目官方资源，随原理图内嵌以便独立打开。
