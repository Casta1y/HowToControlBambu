# Bambu Lab Printer Monitor - Quick Start Guide

当前项目通过本地网络 MQTT（8883/TLS）访问打印机，使用访问码鉴权。

本指南用于“演示如何与拓竹打印机通信”的最小可复现流程。

## 快速启动步骤

### 0. 前置条件
- 打印机开启 LAN/本地模式
- 打印机和电脑在同一网段
- 已获取访问码

### 1. 安装依赖
```bash
pip install -r requirements.txt
```

### 2. 终端运行应用
```bash
python app.py
```

### 3. 打开浏览器
访问: http://localhost:5000

### 4. 配置打印机
- 输入打印机 IP 地址（例: 192.168.1.100）
- 输入打印机访问码
- 建议填写序列号（提升命令路由稳定性）
- 点击"保存配置"

### 5. 先做安全演示
- 在“状态命令中心”执行状态类命令（低风险）
- 暂不执行暂停/继续/取消等高风险命令
- 点击命令后先检查预览 payload，再确认下发

### 6. （可选）离线校验命令模板
该操作不会连接打印机，也不会实际下发命令：

```bash
python -c "from printer_monitor import BambuPrinterMonitor; m=BambuPrinterMonitor('0.0.0.0','dummy',''); r=m.validate_full_command_catalog(); print('total=',r['total'],'valid=',r['valid'],'invalid=',r['invalid'])"
```

## 常用命令

```bash
# 激活虚拟环境（如果未激活）
.\.venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt

# 离线校验所有命令模板（不下发）
python -c "from printer_monitor import BambuPrinterMonitor; m=BambuPrinterMonitor('0.0.0.0','dummy',''); r=m.validate_full_command_catalog(); print('total=',r['total'],'valid=',r['valid'],'invalid=',r['invalid'])"

# 运行应用
python app.py

# 生成新的 .env 文件
copy .env.example .env
```

## 常用 API（演示排障用）

```text
GET  /api/status
GET  /api/printer/commands
POST /api/printer/command/preview
POST /api/printer/command/execute
GET  /api/printer/commands/full
GET  /api/printer/commands/validate
```

## 获取打印机信息

### 找到打印机 IP
在 Windows 命令行中执行：
```bash
ping bambulab-XXXXX.local
```
其中 XXXXX 是打印机序列号

### 获取访问码
1. 打开拓竹官方 App
2. 进入打印机设置
3. 查找"本地访问"或"API 访问码"
4. 复制访问码到 Web UI

## 浏览器访问

打开浏览器，访问 http://localhost:5000 查看控制面板

### 功能说明
- 🔴 红色指示灯：未连接
- 🟢 绿色指示灯：已连接
- 📊 状态面板：显示设备信息
- 🎮 控制按钮：暂停/继续/取消
- 📋 日志面板：实时事件记录

## 故障排除

### 如果虚拟环境激活失败
在 `cmd` 中使用：
```bat
.venv\Scripts\activate.bat
```

在 PowerShell 中使用：
```powershell
.\.venv\Scripts\Activate.ps1
```

### 如果 WebSocket 连接失败
确保防火墙允许 localhost:5000

### 如果打印机显示离线
1. 检查打印机 IP 是否正确
2. 重新保存配置
3. 检查网络连接
4. 确认 LAN 模式处于开启状态

### 如果你不想让高风险命令影响打印
- 只使用状态命令中心中的低风险命令
- 发送前先在弹窗中检查 payload 内容
- 优先使用 /api/printer/commands/validate 做离线校验
