"""
Flask application for Bambu Lab Printer Monitor
"""

import os
from flask import Flask, render_template, jsonify, request
from flask_socketio import SocketIO, emit
import threading
import time
from config import config
from printer_monitor import BambuPrinterMonitor

app = Flask(__name__, template_folder='app/templates', static_folder='app/static')
app.config.from_object(config[os.getenv('FLASK_ENV', 'development')])

socketio = SocketIO(app, cors_allowed_origins="*")

# Global printer monitor instance
printer = None
monitoring_thread = None
monitoring_active = False

def get_preview_printer():
    """Return printer instance for command preview even when not connected."""
    global printer
    if printer:
        return printer

    host = app.config.get('PRINTER_HOST', '')
    access_code = app.config.get('PRINTER_ACCESS_CODE', '')
    serial = app.config.get('PRINTER_SERIAL', '')
    if not host:
        host = '0.0.0.0'
    return BambuPrinterMonitor(host, access_code, serial)

def initialize_printer():
    """Initialize printer connection"""
    global printer
    
    host = app.config.get('PRINTER_HOST', '')
    access_code = app.config.get('PRINTER_ACCESS_CODE', '')
    serial = app.config.get('PRINTER_SERIAL', '')
    
    if not host or not access_code:
        return False

    if printer:
        try:
            printer.disconnect()
        except Exception:
            pass
    
    printer = BambuPrinterMonitor(host, access_code, serial)
    return printer.test_connection()

def monitor_printer_status():
    """Background thread to monitor printer status"""
    global monitoring_active, printer
    
    while monitoring_active:
        if printer:
            try:
                status = printer.get_formatted_status()
                socketio.emit('printer_status', status)
            except Exception as e:
                print(f"Monitor error: {e}")
        
        time.sleep(5)  # Update every 5 seconds

@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('index.html')

@app.route('/api/status')
def api_status():
    """Get current printer status"""
    if not printer:
        return jsonify({
            'connected': False,
            'status': 'offline',
            'error': 'Printer not connected',
            'device': {
                'serial': app.config.get('PRINTER_SERIAL', 'N/A'),
                'model': 'N/A',
                'firmware': 'N/A',
            },
            'print_job': None,
            'metrics': {},
            'raw': {},
        })
    
    status = printer.get_formatted_status()
    if status.get('error'):
        status.setdefault('connected', False)
        status.setdefault('status', 'offline')
    return jsonify(status)

@app.route('/api/printer/pause', methods=['POST'])
def api_pause():
    """Pause print"""
    if not printer:
        return jsonify({'error': 'Printer not connected'}), 503

    payload = printer.build_control_command_payload('pause')
    success = printer.pause_print()
    return jsonify({'success': success, 'payload': payload, 'error': printer.last_error if not success else ''})

@app.route('/api/printer/resume', methods=['POST'])
def api_resume():
    """Resume print"""
    if not printer:
        return jsonify({'error': 'Printer not connected'}), 503
    payload = printer.build_control_command_payload('resume')
    success = printer.resume_print()
    return jsonify({'success': success, 'payload': payload, 'error': printer.last_error if not success else ''})

@app.route('/api/printer/cancel', methods=['POST'])
def api_cancel():
    """Cancel print"""
    if not printer:
        return jsonify({'error': 'Printer not connected'}), 503
    payload = printer.build_control_command_payload('cancel')
    success = printer.cancel_print()
    return jsonify({'success': success, 'payload': payload, 'error': printer.last_error if not success else ''})

@app.route('/api/config', methods=['GET', 'POST'])
def api_config():
    """Get or update printer configuration"""
    if request.method == 'GET':
        return jsonify({
            'host': app.config.get('PRINTER_HOST', ''),
            'serial': app.config.get('PRINTER_SERIAL', ''),
        })

    data = request.get_json(silent=True) or {}
    app.config['PRINTER_HOST'] = data.get('host', '')
    app.config['PRINTER_ACCESS_CODE'] = data.get('access_code', '')
    app.config['PRINTER_SERIAL'] = data.get('serial', '')

    if initialize_printer():
        start_monitoring()
        return jsonify({'success': True, 'message': 'Printer configured successfully'})

    error_msg = 'Failed to connect to printer'
    if printer and getattr(printer, 'last_error', ''):
        error_msg = printer.last_error

    return jsonify({'success': False, 'error': error_msg}), 400

@app.route('/api/printer/scan', methods=['GET'])
def api_scan_printers():
    """Scan local network for potential printer devices"""
    try:
        result = BambuPrinterMonitor.scan_local_printers()
        return jsonify({'success': True, **result})
    except Exception as e:
        return jsonify({'success': False, 'error': f'Scan failed: {e}'}), 500

@app.route('/api/printer/commands', methods=['GET'])
def api_printer_commands():
    """Get status command catalog and high-risk control command previews"""
    preview_printer = get_preview_printer()

    status_commands = []
    for cmd_id, meta in preview_printer.status_command_catalog().items():
        status_commands.append({
            'id': cmd_id,
            'type': 'status',
            'title': meta.get('title', cmd_id),
            'description': meta.get('description', ''),
            'risk': meta.get('risk', 'low'),
            'payload': preview_printer.build_status_command_payload(cmd_id),
        })

    control_preview = []
    for cmd_id, title in [('resume', '继续打印'), ('pause', '暂停打印'), ('cancel', '取消打印')]:
        control_preview.append({
            'id': cmd_id,
            'type': 'control',
            'title': title,
            'description': '高风险：影响当前打印任务，默认不建议测试',
            'risk': 'high',
            'payload': preview_printer.build_control_command_payload(cmd_id),
        })

    return jsonify({'success': True, 'status_commands': status_commands, 'control_commands': control_preview})

@app.route('/api/printer/commands/full', methods=['GET'])
def api_printer_commands_full():
    """Return full MQTT command catalog (syntax/template level)."""
    preview_printer = get_preview_printer()
    catalog = preview_printer.full_command_catalog()
    commands = []
    for cmd_id in sorted(catalog.keys()):
        meta = catalog[cmd_id]
        commands.append({
            'id': cmd_id,
            'title': meta.get('title', cmd_id),
            'risk': meta.get('risk', 'low'),
            'module': meta.get('module', ''),
            'command': meta.get('command', ''),
            'payload': preview_printer.build_command_payload(cmd_id, sequence_id='preview'),
        })
    return jsonify({'success': True, 'commands': commands, 'total': len(commands)})

@app.route('/api/printer/commands/validate', methods=['GET'])
def api_printer_commands_validate():
    """Validate all MQTT command templates locally without publish/connect."""
    preview_printer = get_preview_printer()
    report = preview_printer.validate_full_command_catalog()
    return jsonify({'success': True, **report})

@app.route('/api/printer/command/preview', methods=['POST'])
def api_command_preview():
    """Preview command payload before sending"""
    preview_printer = get_preview_printer()

    data = request.get_json(silent=True) or {}
    cmd_type = data.get('type', 'status')
    cmd_id = data.get('id', '')

    if cmd_type == 'status':
        payload = preview_printer.build_status_command_payload(cmd_id)
        if not payload:
            return jsonify({'success': False, 'error': f'Unknown status command: {cmd_id}'}), 400
        return jsonify({'success': True, 'payload': payload, 'risk': 'low'})

    if cmd_type == 'control':
        payload = preview_printer.build_control_command_payload(cmd_id)
        return jsonify({'success': True, 'payload': payload, 'risk': 'high'})

    return jsonify({'success': False, 'error': 'Unknown command type'}), 400

@app.route('/api/printer/command/execute', methods=['POST'])
def api_command_execute():
    """Execute command after explicit confirmation"""
    global printer
    if not printer:
        if not initialize_printer():
            return jsonify({'success': False, 'error': 'Printer not connected'}), 503

    active_printer = printer
    if not active_printer:
        return jsonify({'success': False, 'error': 'Printer not connected'}), 503

    data = request.get_json(silent=True) or {}
    cmd_type = data.get('type', 'status')
    cmd_id = data.get('id', '')
    confirmed = bool(data.get('confirmed', False))

    if not confirmed:
        return jsonify({'success': False, 'error': 'Command not confirmed'}), 400

    if cmd_type == 'status':
        result = active_printer.send_status_command(cmd_id)
        return jsonify(result)

    if cmd_type == 'control':
        success = active_printer.control_printer(cmd_id)
        return jsonify({
            'success': success,
            'payload': active_printer.build_control_command_payload(cmd_id),
            'error': '' if success else active_printer.last_error,
        })

    return jsonify({'success': False, 'error': 'Unknown command type'}), 400

@socketio.on('connect')
def handle_connect():
    """Handle WebSocket connection"""
    emit('connect_response', {'data': 'Connected to monitoring server'})
    if printer:
        status = printer.get_formatted_status()
        emit('printer_status', status)

@socketio.on('disconnect')
def handle_disconnect():
    """Handle WebSocket disconnection"""
    print('Client disconnected')

def start_monitoring():
    """Start background monitoring thread"""
    global monitoring_thread, monitoring_active
    
    if not monitoring_active:
        monitoring_active = True
        monitoring_thread = threading.Thread(target=monitor_printer_status, daemon=True)
        monitoring_thread.start()

def stop_monitoring():
    """Stop background monitoring thread"""
    global monitoring_active
    monitoring_active = False

if __name__ == '__main__':
    # Try to initialize printer on startup
    if initialize_printer():
        start_monitoring()
        print("Printer connected successfully")
    else:
        print("Printer not found. Please configure in settings.")
    
    socketio.run(app, host='0.0.0.0', port=5000, debug=True)
