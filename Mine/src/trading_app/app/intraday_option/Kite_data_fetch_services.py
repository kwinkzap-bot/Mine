"""Kite Data Fetch Services for Intraday Option Trading"""
from datetime import datetime
from typing import Dict, List, Any, Optional
import logging
import json
import os
import time
import threading

logger = logging.getLogger(__name__)


class KiteDataFetchService:
    """Service to fetch real-time option data from Kite API"""

    def __init__(self, kite_instance):
        """
        Initialize Kite Data Fetch Service
        
        Args:
            kite_instance: KiteConnect instance for API calls
        """
        self.kite = kite_instance
        self.cache = {}
        self.cache_duration = 5  # Cache for 5 seconds
        self.instruments_cache = {}  # Cache for instruments list
        self.instruments_cache_expiry = 0  # Timestamp when cache expires (1 hour)
        # Disk cache for NFO instruments
        self._nfo_cache_file = os.path.join(os.path.dirname(__file__), '..', '..', '.cache', 'nfo_instruments.json')
        os.makedirs(os.path.dirname(self._nfo_cache_file), exist_ok=True)
        # Rate limiting
        self._rate_lock = threading.Lock()
        self._last_request_ts = 0.0

    def _load_nfo_from_disk_cache(self) -> Optional[List[Dict[str, Any]]]:
        """Load NFO instruments from disk cache if available and recent (24h)."""
        try:
            if os.path.exists(self._nfo_cache_file):
                stat = os.stat(self._nfo_cache_file)
                age = time.time() - stat.st_mtime
                # Cache is valid if less than 24 hours old
                if age < 86400:
                    with open(self._nfo_cache_file, 'r') as f:
                        data = json.load(f)
                    # Convert expiry strings back to datetime objects
                    for inst in data:
                        if 'expiry' in inst and isinstance(inst['expiry'], str):
                            try:
                                inst['expiry'] = datetime.strptime(inst['expiry'], '%Y-%m-%d')
                            except:
                                pass  # Keep as string if conversion fails
                    logger.info(f"✓ Loaded NFO instruments from disk cache ({age/3600:.1f}h old, {len(data)} records)")
                    return data
        except Exception as e:
            logger.warning(f"Error loading disk cache: {e}")
        return None

    def _save_nfo_to_disk_cache(self, instruments: List[Dict[str, Any]]) -> None:
        """Save NFO instruments to disk cache."""
        try:
            # Convert datetime objects to strings for JSON serialization
            serializable_instruments = []
            for inst in instruments:
                inst_copy = inst.copy()
                if 'expiry' in inst_copy and inst_copy['expiry']:
                    expiry = inst_copy['expiry']
                    if hasattr(expiry, 'isoformat'):
                        inst_copy['expiry'] = expiry.isoformat()
                    elif hasattr(expiry, 'strftime'):
                        inst_copy['expiry'] = expiry.strftime('%Y-%m-%d')
                serializable_instruments.append(inst_copy)
            
            with open(self._nfo_cache_file, 'w') as f:
                json.dump(serializable_instruments, f)
            logger.info(f"✓ Saved {len(serializable_instruments)} NFO instruments to disk cache")
        except Exception as e:
            logger.warning(f"Error saving to disk cache: {e}")

    def _respect_rate_limit(self, min_gap_seconds: float = 0.25):
        """Ensure a minimum gap between outbound Kite API requests to avoid rate limiting."""
        with self._rate_lock:
            now = time.time()
            elapsed = now - self._last_request_ts
            if elapsed < min_gap_seconds:
                time.sleep(min_gap_seconds - elapsed)
            self._last_request_ts = time.time()

    def _load_or_fetch_nfo_instruments(self) -> List[Dict[str, Any]]:
        """Load NFO instruments from cache (disk or memory) or fetch from Kite API."""
        # Try disk cache first (24h validity)
        instruments = self._load_nfo_from_disk_cache()
        if instruments:
            return instruments

        # Try memory cache (1h validity)
        now = time.time()
        if 'NFO' in self.instruments_cache and now < self.instruments_cache_expiry:
            logger.info(f"✓ Using memory-cached NFO instruments ({len(self.instruments_cache['NFO'])} records)")
            return self.instruments_cache['NFO']

        # Fetch from Kite API
        logger.info("Fetching NFO instruments from Kite API (5-10s)...")
        fetch_start = time.time()
        instruments = self.kite.instruments("NFO")
        fetch_time = time.time() - fetch_start
        logger.info(f"✓ Fetched NFO from API in {fetch_time:.1f}s ({len(instruments)} records)")

        # Save to both caches
        self.instruments_cache['NFO'] = instruments
        self.instruments_cache_expiry = now + 3600  # 1 hour validity
        self._save_nfo_to_disk_cache(instruments)

        return instruments
