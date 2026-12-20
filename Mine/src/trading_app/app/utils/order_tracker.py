import json
import os
import logging
import threading
from typing import List

logger = logging.getLogger(__name__)
_lock = threading.RLock()        # accounts of one entry order together since 2026-12-16: read, change and write as one

class BotOrderTracker:
    """Tracks symbols traded by the application to distinguish from manual trades.
    Tracking is user-wide to ensure consistent exits across multiple accounts.
    """
    
    _STORAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'bot_orders.json')
    
    @staticmethod
    def _load_data():
        if not os.path.exists(BotOrderTracker._STORAGE_FILE):
            return {}
        try:
            with open(BotOrderTracker._STORAGE_FILE, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.error(f"[BotOrderTracker] Load error: {e}")
            return {}

    @staticmethod
    def _save_data(data):
        try:
            with open(BotOrderTracker._STORAGE_FILE, 'w') as f:
                json.dump(data, f, indent=4)
        except Exception as e:
            logger.error(f"[BotOrderTracker] Save error: {e}")

    @staticmethod
    def add_symbol(username: str, symbol: str):
        """Register a symbol as being traded by the bot (User-wide)."""
        with _lock:
            data = BotOrderTracker._load_data()
            key = username
            if key not in data:
                data[key] = []
        
            if symbol not in data[key]:
                data[key].append(symbol)
                BotOrderTracker._save_data(data)
                logger.info(f"[BotOrderTracker] Added {symbol} for user {key}")

    @staticmethod
    def get_symbols(username: str) -> List[str]:
        """Get all symbols traded by the bot for this user."""
        data = BotOrderTracker._load_data()
        key = username
        return data.get(key, [])
