import os
from dotenv import load_dotenv

load_dotenv()

class Config:
    """Base configuration"""
    SECRET_KEY = os.getenv('SECRET_KEY', 'dev-secret-key-change-in-production')
    DEBUG = False
    TESTING = False
    
    # Printer configuration
    PRINTER_HOST = os.getenv('PRINTER_HOST', '')
    PRINTER_ACCESS_CODE = os.getenv('PRINTER_ACCESS_CODE', '')
    PRINTER_SERIAL = os.getenv('PRINTER_SERIAL', '')
    
    # Flask-SocketIO configuration
    SOCKETIO_MESSAGE_QUEUE = None
    
class DevelopmentConfig(Config):
    """Development configuration"""
    DEBUG = True

class ProductionConfig(Config):
    """Production configuration"""
    DEBUG = False

class TestingConfig(Config):
    """Testing configuration"""
    TESTING = True
    DEBUG = True

config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'testing': TestingConfig,
    'default': DevelopmentConfig
}
