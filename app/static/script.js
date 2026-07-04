// WebSocket connection
const socket = io();

// Configuration defaults from localStorage
const CONFIG_KEY = 'bambu_printer_config';
let printerConfig = JSON.parse(localStorage.getItem(CONFIG_KEY)) || {
    host: '',
    access_code: '',
    serial: ''
};
let isScanning = false;
let pendingCommand = null;
let pollingTimer = null;
let isPrinterConnected = false;

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    loadPrinterConfig();
    setupWebSocket();
    loadCommandCatalog();
    scheduleStatusPolling(1000);
});

// WebSocket events
socket.on('connect', () => {
    log('已连接到监控服务器', 'success');
    updateConnectionStatus(true);
});

socket.on('disconnect', () => {
    log('已断开连接', 'warning');
    updateConnectionStatus(false);
});

socket.on('printer_status', (data) => {
    updatePrinterStatus(data);
    scheduleStatusPolling(5000);
});

socket.on('connect_response', (data) => {
    log(data.data, 'info');
});

// Load printer configuration
function loadPrinterConfig() {
    document.getElementById('printer-host').value = printerConfig.host;
    document.getElementById('printer-access-code').value = printerConfig.access_code;
    document.getElementById('printer-serial').value = printerConfig.serial;
}

// Save printer configuration
function savePrinterConfig() {
    const host = document.getElementById('printer-host').value;
    const access_code = document.getElementById('printer-access-code').value;
    const serial = document.getElementById('printer-serial').value;

    if (!host || !access_code) {
        alert('请输入打印机 IP 地址和访问码');
        return;
    }

    printerConfig = { host, access_code, serial };
    localStorage.setItem(CONFIG_KEY, JSON.stringify(printerConfig));

    fetch('/api/config', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify(printerConfig)
    })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                log('打印机配置已保存', 'success');
                fetchStatus();
            } else {
                log('配置失败: ' + data.error, 'error');
            }
        })
        .catch(error => {
            log('配置错误: ' + error, 'error');
        });
}

// Scan local network for printers
function scanPrinters() {
    if (isScanning) {
        return;
    }

    const scanBtn = document.getElementById('scan-btn');
    const scanStatus = document.getElementById('scan-status');
    const scanResults = document.getElementById('scan-results');

    isScanning = true;
    scanBtn.disabled = true;
    scanBtn.textContent = '扫描中...';
    scanStatus.textContent = '正在扫描当前网段，请稍候...';
    scanResults.innerHTML = '';
    log('开始扫描局域网打印机', 'info');

    fetch('/api/printer/scan')
        .then(response => response.json())
        .then(data => {
            if (!data.success) {
                scanStatus.textContent = '扫描失败，请稍后重试。';
                log('扫描失败: ' + (data.error || '未知错误'), 'error');
                return;
            }

            const printers = data.printers || [];
            const subnet = data.subnet || '当前网段';
            const localIp = data.local_ip || 'unknown';

            scanStatus.textContent = `扫描完成：网段 ${subnet}，本机 ${localIp}，发现 ${printers.length} 台候选设备。`;
            renderScanResults(printers);
            log(`扫描完成，发现 ${printers.length} 台候选设备`, 'success');
        })
        .catch(error => {
            scanStatus.textContent = '扫描接口请求失败，请检查服务是否运行。';
            log('扫描请求失败: ' + error, 'error');
        })
        .finally(() => {
            isScanning = false;
            scanBtn.disabled = false;
            scanBtn.textContent = '自动扫描局域网打印机';
        });
}

function renderScanResults(printers) {
    const scanResults = document.getElementById('scan-results');

    if (!printers.length) {
        scanResults.innerHTML = '<p class="scan-empty">未发现候选设备。请确认打印机与电脑在同一局域网。</p>';
        return;
    }

    const cards = printers.map((item, index) => {
        const serial = item.serial || '';
        const serialText = serial || '未读取到';
        const safeSerial = serial.replace(/'/g, "\\'");
        const hint = item.requires_access_code ? '需要访问码连接' : '可尝试直接连接';

        return `
            <div class="scan-item">
                <div class="scan-item-main">
                    <p class="scan-item-title">候选设备 ${index + 1} - ${item.model || '未知型号'}</p>
                    <p>IP: ${item.ip}</p>
                    <p>序列号: ${serialText}</p>
                    <p class="scan-item-hint">${hint}</p>
                </div>
                <button class="btn btn-primary scan-select-btn" onclick="selectScannedPrinter('${item.ip}', '${safeSerial}')">使用此设备</button>
            </div>
        `;
    }).join('');

    scanResults.innerHTML = cards;
}

function selectScannedPrinter(ip, serial) {
    document.getElementById('printer-host').value = ip;
    if (serial) {
        document.getElementById('printer-serial').value = serial;
    }
    log(`已填入打印机地址: ${ip}`, 'success');
}

function scheduleStatusPolling(delayMs) {
    if (pollingTimer) {
        clearTimeout(pollingTimer);
    }
    pollingTimer = setTimeout(() => {
        fetchStatus();
    }, delayMs);
}

// Fetch printer status
function fetchStatus() {
    fetch('/api/status')
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            updatePrinterStatus(data);
            const nextDelay = isPrinterConnected ? 5000 : 20000;
            scheduleStatusPolling(nextDelay);
        })
        .catch(error => {
            console.error('获取状态失败:', error);
            log('获取打印机状态失败', 'error');
            isPrinterConnected = false;
            updateConnectionStatus(false);
            scheduleStatusPolling(20000);
        });
}

// Update printer status display
function updatePrinterStatus(data) {
    isPrinterConnected = Boolean(data.connected);

    if (data.error) {
        log('打印机错误: ' + data.error, 'error');
        updateConnectionStatus(false);
        return;
    }

    // Update device info
    if (data.device) {
        document.getElementById('device-model').textContent = data.device.model || '-';
        document.getElementById('device-serial').textContent = data.device.serial || '-';
        document.getElementById('device-firmware').textContent = data.device.firmware || '-';
    }

    // Update printer status
    if (data.status) {
        document.getElementById('printer-status').textContent = formatStatus(data.status);
    }

    updateMetrics(data.metrics || {});
    updateRawStatus(data.raw || {});

    // Update print job info
    if (data.print_job) {
        updatePrintJobInfo(data.print_job);
    } else {
        document.getElementById('job-info').innerHTML = '<p>暂无打印任务</p>';
    }

    updateConnectionStatus(data.connected);
    log('状态已更新: ' + data.status, 'info');
}

function updateMetrics(metrics) {
    document.getElementById('metric-nozzle-temp').textContent = formatTemp(metrics.nozzle_temp);
    document.getElementById('metric-nozzle-target').textContent = formatTemp(metrics.nozzle_temp_target);
    document.getElementById('metric-bed-temp').textContent = formatTemp(metrics.bed_temp);
    document.getElementById('metric-bed-target').textContent = formatTemp(metrics.bed_temp_target);
    document.getElementById('metric-chamber-temp').textContent = formatTemp(metrics.chamber_temp);
    document.getElementById('metric-speed-level').textContent = safeText(metrics.speed_level);
    document.getElementById('metric-wifi-signal').textContent = safeText(metrics.wifi_signal);

    const layerNum = metrics.layer_num;
    const totalLayers = metrics.total_layers;
    if (layerNum !== undefined && layerNum !== null && totalLayers !== undefined && totalLayers !== null) {
        document.getElementById('metric-layers').textContent = `${layerNum}/${totalLayers}`;
    } else {
        document.getElementById('metric-layers').textContent = '-';
    }
}

function updateRawStatus(raw) {
    const rawStatus = document.getElementById('raw-status');
    rawStatus.textContent = JSON.stringify(raw, null, 2);
}

// Update print job information
function updatePrintJobInfo(job) {
    let html = '<div class="job-details">';
    
    if (job.progress) {
        const progress = Math.round(job.progress * 100);
        html += `<div class="progress-item">
                    <span class="label">进度</span>
                    <div class="progress-bar">
                        <div class="progress-fill" style="width: ${progress}%"></div>
                    </div>
                    <span class="value">${progress}%</span>
                 </div>`;
    }

    if (job.file) {
        html += `<p><strong>文件:</strong> ${job.file}</p>`;
    }

    if (job.time_remaining) {
        html += `<p><strong>剩余时间:</strong> ${formatTime(job.time_remaining)}</p>`;
    }

    html += '</div>';
    document.getElementById('job-info').innerHTML = html;
}

// Control functions
function pausePrint() {
    previewCommand('control', 'pause', '暂停打印');
}

function resumePrint() {
    previewCommand('control', 'resume', '继续打印');
}

function cancelPrint() {
    previewCommand('control', 'cancel', '取消打印');
}

function controlPrinter(endpoint, action) {
    fetch(endpoint, {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        }
    })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                log(`打印机${action}成功`, 'success');
                setTimeout(fetchStatus, 1000);
            } else {
                log(`${action}失败`, 'error');
            }
        })
        .catch(error => {
            log(`${action}错误: ${error}`, 'error');
        });
}

function loadCommandCatalog() {
    fetch('/api/printer/commands')
        .then(response => response.json())
        .then(data => {
            const container = document.getElementById('status-command-list');
            if (!data.success) {
                container.innerHTML = `<p class="scan-empty">${data.error || '命令列表加载失败'}</p>`;
                return;
            }

            const commands = data.status_commands || [];
            if (!commands.length) {
                container.innerHTML = '<p class="scan-empty">暂无状态命令</p>';
                return;
            }

            container.innerHTML = commands.map(cmd => `
                <div class="command-item">
                    <div class="scan-item-main">
                        <p class="scan-item-title">${cmd.title}</p>
                        <p>${cmd.description}</p>
                        <p class="scan-item-hint">风险等级: ${cmd.risk}</p>
                    </div>
                    <button class="btn btn-info scan-select-btn" onclick="previewCommand('${cmd.type}', '${cmd.id}', '${cmd.title}')">查看并执行</button>
                </div>
            `).join('');
        })
        .catch(error => {
            document.getElementById('status-command-list').innerHTML = '<p class="scan-empty">命令列表加载失败</p>';
            log('加载命令目录失败: ' + error, 'error');
        });
}

function previewCommand(type, id, title) {
    fetch('/api/printer/command/preview', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({ type, id })
    })
        .then(response => response.json())
        .then(data => {
            if (!data.success) {
                log('命令预览失败: ' + (data.error || '未知错误'), 'error');
                return;
            }

            pendingCommand = { type, id, title, payload: data.payload, risk: data.risk || 'low' };

            document.getElementById('modal-title').textContent = `命令预览 - ${title}`;
            document.getElementById('modal-desc').textContent = pendingCommand.risk === 'high'
                ? '高风险命令：会影响当前打印任务，请确认后再下发。'
                : '状态类命令：用于请求设备状态信息。';
            document.getElementById('modal-payload').textContent = JSON.stringify(data.payload, null, 2);
            document.getElementById('command-modal').classList.remove('hidden');
        })
        .catch(error => {
            log('命令预览请求失败: ' + error, 'error');
        });
}

function confirmSendCommand() {
    if (!pendingCommand) {
        return;
    }

    fetch('/api/printer/command/execute', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/json'
        },
        body: JSON.stringify({
            type: pendingCommand.type,
            id: pendingCommand.id,
            confirmed: true
        })
    })
        .then(response => response.json())
        .then(data => {
            if (data.success) {
                log(`命令已发送: ${pendingCommand.title}`, 'success');
                setTimeout(fetchStatus, 1200);
            } else {
                log(`命令发送失败: ${data.error || '未知错误'}`, 'error');
            }
        })
        .catch(error => {
            log('命令下发异常: ' + error, 'error');
        })
        .finally(() => {
            closeCommandModal();
        });
}

function closeCommandModal() {
    pendingCommand = null;
    document.getElementById('command-modal').classList.add('hidden');
}

// Update connection status indicator
function updateConnectionStatus(connected) {
    const badge = document.getElementById('connection-status');
    if (connected) {
        badge.textContent = '✓ 已连接';
        badge.className = 'status-badge connected';
    } else {
        badge.textContent = '✗ 未连接';
        badge.className = 'status-badge disconnected';
    }
}

// Logging function
function log(message, type = 'info') {
    const logContainer = document.getElementById('log-container');
    const entry = document.createElement('p');
    const timestamp = new Date().toLocaleTimeString('zh-CN');
    
    entry.className = `log-entry ${type}`;
    entry.textContent = `[${timestamp}] ${message}`;
    
    logContainer.appendChild(entry);
    logContainer.scrollTop = logContainer.scrollHeight;
    
    // Keep only last 100 entries
    while (logContainer.children.length > 100) {
        logContainer.removeChild(logContainer.firstChild);
    }
}

// Setup WebSocket connection
function setupWebSocket() {
    socket.on('error', (error) => {
        log('WebSocket 错误: ' + error, 'error');
    });
}

// Utility functions
function formatStatus(status) {
    const statusMap = {
        'idle': '待机',
        'printing': '打印中',
        'paused': '已暂停',
        'error': '错误',
        'offline': '离线'
    };
    return statusMap[status] || status;
}

function formatTime(seconds) {
    const hours = Math.floor(seconds / 3600);
    const minutes = Math.floor((seconds % 3600) / 60);
    const secs = seconds % 60;
    
    if (hours > 0) {
        return `${hours}小时 ${minutes}分钟`;
    } else if (minutes > 0) {
        return `${minutes}分钟 ${secs}秒`;
    } else {
        return `${secs}秒`;
    }
}

function formatTemp(value) {
    if (value === undefined || value === null || value === '') {
        return '-';
    }
    return `${value}°C`;
}

function safeText(value) {
    if (value === undefined || value === null || value === '') {
        return '-';
    }
    return String(value);
}
