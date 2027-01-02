import logging
import os
import threading
import time
from dotenv import load_dotenv
from typing import Dict, Any, Optional, Set
from datetime import datetime
import requests
import hashlib
import urllib.parse

load_dotenv()

class FyersOrderService:
    """
    Service for placing orders in Fyers trading platform using REST API v3.
    Handles order placement, execution, and tracking for options and futures.
    
    Official Docs: https://myapi.fyers.in/docsv3
    """
    
    def __init__(self, app_id: Optional[str] = None, access_token: Optional[str] = None, secret_key: Optional[str] = None,
                 proxies: Optional[Dict[str, str]] = None):
        """
        Initialize FyersOrderService with Fyers credentials.
        
        Args:
            app_id: Fyers App ID (format: XXXXXXXXX-100)
            access_token: Access token (format: appid:accesstoken or just the token part)
            secret_key: Fyers Secret Key (required for OAuth token generation)
        
        How to get credentials:
            1. Create APP at: https://myapi.fyers.in/dashboard/
            2. Get APP_ID and SECRET_KEY
            3. Generate access_token via OAuth flow or direct login
        """
        self.app_id = app_id or os.getenv("FYERS_APP_ID")
        self.secret_key = secret_key or os.getenv("FYERS_SECRET_KEY")
        
        # Get redirect URI - use app's callback endpoint
        self.redirect_uri = os.getenv("FYERS_REDIRECT_URI") or "http://localhost:5000/auth/login/fyers/callback"
        
        # Handle access token format
        if access_token:
            # If format is "appid:token", use as-is
            if ":" in access_token:
                self.access_token = access_token
            # If just token, prepend app_id
            else:
                self.access_token = f"{self.app_id}:{access_token}"
        else:
            token_from_env = os.getenv("FYERS_ACCESS_TOKEN", "")
            if token_from_env:
                if ":" in token_from_env:
                    self.access_token = token_from_env
                else:
                    self.access_token = f"{self.app_id}:{token_from_env}"
            else:
                self.access_token = None
        
        self.base_url = "https://api-t1.fyers.in/api/v3"
        self.last_error = None
        
        # Orders (place / modify / cancel) leave through these; reads and logins go direct. Fyers checks
        # the static IP on order requests only.
        self.order_proxies = proxies or None

        logging.info("[FyersOrderService] Initialized with Fyers credentials")
        logging.debug(f"[FyersOrderService] Redirect URI: {self.redirect_uri}")
        
        # Order type mappings for Fyers
        self.ORDER_TYPE_LIMIT = 1
        self.ORDER_TYPE_MARKET = 2
        self.ORDER_TYPE_STOP_LOSS_MARKET = 3      # SL-M: a trigger only
        self.ORDER_TYPE_STOP_LOSS = 4             # SL-L: a trigger and a limit
        
        # Transaction type (side) mappings (Fyers API v3: 1 = Buy, -1 = Sell)
        self.SIDE_BUY = 1
        self.SIDE_SELL = -1
        
        # Product type mappings for Fyers
        self.PRODUCT_INTRADAY = 'INTRADAY'
        self.PRODUCT_CNC = 'CNC'  # Cash and Carry (Delivery)
        self.PRODUCT_MARGIN = 'MARGIN'  # Margin (F&O)
        self.PRODUCT_CO = 'CO'  # Cover Order
        self.PRODUCT_BO = 'BO'  # Bracket Order
        
        # Validity
        self.VALIDITY_DAY = 'DAY'
        self.VALIDITY_IOC = 'IOC'
    
    # Ids Fyers has already given us: an order found in the book after a lost answer must not be one of these.
    _known_ids: Set[str] = set()
    _known_lock = threading.Lock()

    @classmethod
    def for_broker(cls, username: str, instance: int, session_data: Optional[Dict[str, Any]] = None) -> Optional['FyersOrderService']:
        """The service that may place orders at one broker slot, or None when it has no login.

        Since 1 April 2026 a Fyers app ending in -100 reads data only; orders need the "Algo Trading App" (-200).
        With ``BROKER_<i>_ORDER_APP_ID`` set, orders use that app and its own daily token and the slot's ordinary
        app goes on serving candles. It never falls back to the data app: Fyers would refuse the order.
        Static IP: ``BROKER_<i>_STATIC_IP_KEY|SECRET|HOST`` when the slot has its own, else the shared one."""
        from trading_app.app.utils.user_env import UserEnvManager

        def var(name):
            return (UserEnvManager.get_user_var(username, f'BROKER_{instance}_{name}') or '').strip()

        if var('ORDER_APP_ID'):
            app_id, token = var('ORDER_APP_ID'), var('ORDER_ACCESS_TOKEN')
        else:
            app_id = var('APP_ID')
            token = (session_data or {}).get(f'fyers_{instance}_access_token') or var('ACCESS_TOKEN')
        if not token or not app_id:
            return None
        own = bool(var('STATIC_IP_KEY'))

        def ip(name):
            return var(name) if own else os.getenv(name, '').strip()

        key, secret, host = ip('STATIC_IP_KEY'), ip('STATIC_IP_SECRET'), ip('STATIC_IP_HOST')
        if own and not host:
            host = os.getenv('STATIC_IP_HOST', '').strip()
        url = f'http://{key}:{secret}@{host}' if key and secret and host else ''
        return cls(app_id=app_id, access_token=token, proxies={'http': url, 'https': url} if url else None)

    def _send_order(self, method: str, payload: Dict[str, Any]) -> requests.Response:
        """One order request. Fyers takes POST / PATCH / DELETE at /orders/sync; /orders is the order book (GET)."""
        return requests.request(method, f"{self.base_url}/orders/sync",
                                headers={"Authorization": self.access_token, "Content-Type": "application/json"},
                                json=payload, proxies=self.order_proxies, timeout=30)

    def _order_id(self, data: Dict[str, Any]) -> Optional[str]:
        nested = data.get('data')
        oid = data.get('id') or (nested.get('id') if isinstance(nested, dict) else None)
        if not oid:
            return None
        with self._known_lock:
            self._known_ids.add(str(oid))
        return str(oid)

    def _sent_anyway(self, payload: Dict[str, Any], sent: datetime) -> Optional[str]:
        """The answer to a placement was lost: look for the order in the book, so it is neither sent twice nor forgotten."""
        for attempt in range(3):
            if attempt:
                time.sleep(1)
            for o in (self.get_orderbook().get('orders') or []):
                oid = str(o.get('id') or '')
                try:
                    at = datetime.strptime(str(o.get('orderDateTime')), '%d-%b-%Y %H:%M:%S')
                    same = (o.get('symbol') == payload['symbol'] and int(o.get('side') or 0) == payload['side']
                            and int(o.get('qty') or 0) == int(payload['qty']) and (at - sent).total_seconds() >= -5)
                except (TypeError, ValueError):
                    continue
                with self._known_lock:
                    if oid and same and oid not in self._known_ids:
                        self._known_ids.add(oid)
                        return oid
        return None

    def settle(self, order_id: Any, secs: float = 4.0) -> tuple:
        """(status, average price, filled quantity) once Fyers has finished with an order: FILLED, REJECTED or
        CANCELLED; PENDING when it still rests after ``secs``; UNKNOWN when the book never showed it. Fyers
        accepts an order first and may reject it a moment later (funds, for one)."""
        end, last = time.time() + secs, ('UNKNOWN', None, 0)
        while True:
            for o in (self.get_orderbook().get('orders') or []):
                if str(o.get('id')) == str(order_id):
                    try:
                        code, filled = int(o.get('status') or 0), int(o.get('filledQty') or 0)
                    except (TypeError, ValueError):
                        break
                    last = ({1: 'CANCELLED', 2: 'FILLED', 5: 'REJECTED'}.get(code, 'PENDING'),
                            float(o.get('tradedPrice') or 0) or None, filled)
                    self.last_error = o.get('message') or None
                    if last[0] != 'PENDING':
                        return last
            if time.time() >= end:
                return last
            time.sleep(0.4)

    def _parse_response(self, response: requests.Response, method_name: str = "API") -> Dict[str, Any]:
        """
        Safely parse JSON response from Fyers API.
        
        Args:
            response: requests.Response object
            method_name: Name of the calling method (for logging)
            
        Returns:
            Dict with parsed data or error dict
        """
        import json
        try:
            text = response.text.strip()
            decoder = json.JSONDecoder()

            # Fast path: clean JSON body
            try:
                data, end_idx = decoder.raw_decode(text)
                if end_idx < len(text):
                    logging.debug(f"[{method_name}] Ignoring trailing response data after index {end_idx}")
                return data if isinstance(data, dict) else {'s': 'ok', 'data': data}
            except json.JSONDecodeError:
                # Recover if API prepends noise and then a valid JSON object/array
                for idx, ch in enumerate(text):
                    if ch not in '{[':
                        continue
                    try:
                        data, end_idx = decoder.raw_decode(text[idx:])
                        if idx > 0 or end_idx < len(text[idx:]):
                            logging.debug(f"[{method_name}] Recovered JSON from noisy response (offset={idx})")
                        return data if isinstance(data, dict) else {'s': 'ok', 'data': data}
                    except json.JSONDecodeError:
                        continue
                raise
        except (ValueError, json.JSONDecodeError) as json_err:
            logging.error(f"[{method_name}] Failed to parse JSON response: {json_err}")
            logging.error(f"[{method_name}] Response status: {response.status_code}")
            logging.error(f"[{method_name}] Response headers: {dict(response.headers)}")
            logging.error(f"[{method_name}] Raw response: {response.text[:500]}")
            
            # Return a structured error response
            return {
                's': 'error',
                'message': f'Invalid JSON response from Fyers: {str(json_err)}',
                'error': str(json_err),
                'status_code': response.status_code,
                'raw_response': response.text[:200],
                'parse_error': True
            }

    def generate_auth_code_url(self, state: str = "security_state_token") -> str:
        """
        Generate authorization URL for OAuth flow.
        User needs to open this URL in browser and login to get auth_code.
        
        Fyers OAuth 2.0 Flow:
        1. User clicks "Login with Fyers"
        2. Opens this auth URL in new window
        3. User logs in and grants permission
        4. Fyers redirects to our callback URL with auth code
        5. We exchange code for access token
        
        Returns:
            str: Authorization URL
        """
        try:
            if not self.app_id:
                logging.error("[generate_auth_code_url] APP_ID is missing")
                self.last_error = "APP_ID not configured"
                return ""
            
            # OAuth 2.0 parameters per Fyers API v3 spec
            response_type = "code"
            
            # Construct auth URL - Fyers OAuth 2.0 endpoint
            # Reference: https://myapi.fyers.in/docsv3 -> Authentication section
            auth_url = (
                f"https://api-t1.fyers.in/api/v3/generate-authcode?"
                f"client_id={urllib.parse.quote(self.app_id)}&"
                f"redirect_uri={urllib.parse.quote(self.redirect_uri)}&"
                f"response_type={response_type}&"
                f"state={state}"
            )
            
            logging.info(f"[generate_auth_code_url] Generated auth URL for {self.app_id}")
            logging.debug(f"[generate_auth_code_url] Redirect URI: {self.redirect_uri}")
            
            return auth_url
            
        except Exception as e:
            logging.error(f"[generate_auth_code_url] Error: {e}")
            self.last_error = f"Failed to generate auth URL: {str(e)}"
            return ""
    
    def generate_access_token(self, auth_code: str, save: bool = True) -> bool:
        """
        Generate access token from authorization code.
        
        Per Fyers API v3 spec: https://myapi.fyers.in/docsv3
        
        Args:
            auth_code: Authorization code from OAuth callback
            
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not self.app_id or not self.secret_key:
                self.last_error = "APP_ID or SECRET_KEY is missing from environment"
                logging.error(f"[generate_access_token] {self.last_error}")
                return False
            
            if not auth_code:
                self.last_error = "Authorization code is missing"
                logging.error(f"[generate_access_token] {self.last_error}")
                return False
            
            logging.info("[generate_access_token] Generating access token from auth code...")
            
            # Per Fyers API v3 docs: POST to /validate-authcode with appIdHash
            url = "https://api-t1.fyers.in/api/v3/validate-authcode"
            
            # Create appIdHash: SHA256(APP_ID:SECRET_KEY)
            app_id_hash = hashlib.sha256(f"{self.app_id}:{self.secret_key}".encode()).hexdigest()
            
            payload = {
                "grant_type": "authorization_code",
                "appIdHash": app_id_hash,
                "code": auth_code
            }
            
            logging.debug(f"[generate_access_token] Request to {url}")
            logging.debug(f"[generate_access_token] Payload keys: {list(payload.keys())}")
            
            response = requests.post(url, json=payload, timeout=30)
            
            logging.info(f"[generate_access_token] Response status: {response.status_code}")
            
            data = self._parse_response(response, "generate_access_token")
            logging.debug(f"[generate_access_token] Response: {data}")
            
            # Fyers API returns status in 's' field: 'ok' or 'error'
            if response.status_code == 200 and data.get('s') == 'ok':
                access_token = data.get('access_token')
                
                if access_token:
                    # Store in format: APP_ID:token
                    self.access_token = f"{self.app_id}:{access_token}"
                    logging.info("[generate_access_token] ✅ Access token generated successfully!")
                    logging.debug(f"[generate_access_token] Token format: {self.app_id}:***")
                    
                    if save:
                        self._save_token(access_token)
                    return True
                else:
                    self.last_error = "No access token in response from Fyers"
                    logging.error(f"[generate_access_token] {self.last_error}")
                    return False
            else:
                # Extract error message from response
                error_msg = data.get('message') or data.get('error') or 'Unknown error'
                
                # Handle specific Fyers error codes
                error_code = data.get('error_code')
                if error_code:
                    error_msg = f"(Code: {error_code}) {error_msg}"
                
                self.last_error = f"Token generation failed: {error_msg}"
                logging.error(f"[generate_access_token] {self.last_error}")
                logging.error(f"[generate_access_token] Full response: {data}")
                return False
                
        except requests.exceptions.Timeout:
            self.last_error = "Token generation request timed out (30s)"
            logging.error(f"[generate_access_token] {self.last_error}")
            return False
        except requests.exceptions.RequestException as e:
            self.last_error = f"Network error during token generation: {str(e)}"
            logging.error(f"[generate_access_token] {self.last_error}")
            return False
        except Exception as e:
            self.last_error = f"Unexpected error: {str(e)}"
            logging.error(f"[generate_access_token] {self.last_error}")
            import traceback
            logging.error(f"[generate_access_token] Traceback: {traceback.format_exc()}")
            return False
    
    def verify_token(self) -> bool:
        """
        Verify access token by fetching user profile.
        Tests that the token is valid and has proper permissions.
        
        Returns:
            bool: True if token is valid, False otherwise
        """
        try:
            if not self.access_token:
                self.last_error = "Access token is missing"
                logging.error(f"[verify_token] {self.last_error}")
                return False
            
            logging.info("[verify_token] Verifying Fyers access token...")
            
            # API endpoint to get user profile - validates token
            url = f"{self.base_url}/profile"
            headers = {
                "Authorization": self.access_token,
                "Content-Type": "application/json"
            }
            
            logging.debug(f"[verify_token] Request to {url}")
            
            response = requests.get(url, headers=headers, timeout=30)
            
            logging.info(f"[verify_token] Response status: {response.status_code}")
            
            data = self._parse_response(response, "verify_token")
            logging.debug(f"[verify_token] Response: {data}")
            
            # Fyers returns status in 's' field: 'ok' or 'error'
            if response.status_code == 200 and data.get('s') == 'ok':
                profile_data = data.get('data', {})
                client_id = profile_data.get('fy_id')
                name = profile_data.get('name')
                email = profile_data.get('email_id')
                account_type = profile_data.get('account_type')
                
                logging.info("[verify_token] ✅ Token verified successfully!")
                logging.info(f"[verify_token] Client ID: {client_id}")
                logging.info(f"[verify_token] Name: {name}")
                logging.info(f"[verify_token] Email: {email}")
                logging.info(f"[verify_token] Account Type: {account_type}")
                
                return True
            else:
                error_msg = data.get('message') or data.get('error') or 'Unknown error'
                error_code = data.get('error_code')
                
                if error_code:
                    error_msg = f"(Code: {error_code}) {error_msg}"
                
                self.last_error = f"Token verification failed: {error_msg}"
                logging.error(f"[verify_token] {self.last_error}")
                
                # Common error codes
                if error_code == 401:
                    self.last_error = "Unauthorized: Token may have expired or is invalid"
                elif error_code == 403:
                    self.last_error = "Forbidden: Token doesn't have required permissions"
                
                return False
                
        except requests.exceptions.Timeout:
            self.last_error = "Token verification timed out (30s)"
            logging.error(f"[verify_token] {self.last_error}")
            return False
        except requests.exceptions.RequestException as e:
            self.last_error = f"Network error during verification: {str(e)}"
            logging.error(f"[verify_token] {self.last_error}")
            return False
        except Exception as e:
            self.last_error = f"Verification error: {str(e)}"
            logging.error(f"[verify_token] {self.last_error}")
            return False
            logging.error(f"[verify_token] {self.last_error}")
            import traceback
            logging.error(f"[verify_token] Traceback: {traceback.format_exc()}")
            return False
    
    def place_order(self, symbol: str, side: int, quantity: int,
                   order_type: int = 2, product_type: str = 'INTRADAY',
                   limit_price: float = 0, stop_price: float = 0,
                   validity: str = 'DAY', disclosed_qty: int = 0,
                   offline_order: bool = False, stop_loss: float = 0,
                   take_profit: float = 0) -> Dict[str, Any]:
        """
        Place an order on Fyers platform.
        
        Args:
            symbol: Trading symbol (e.g., "NSE:SBIN-EQ", "NSE:NIFTY24JAN21000CE")
            side: 1 for BUY, -1 for SELL
            quantity: Number of shares/lots
            order_type: 1=LIMIT, 2=MARKET, 3=SL-M (trigger only), 4=SL (trigger and limit)
            product_type: 'INTRADAY', 'CNC', 'MARGIN', 'CO', 'BO'
            limit_price: Price for LIMIT orders
            stop_price: Trigger price for STOP_LOSS orders
            validity: 'DAY' or 'IOC'
            disclosed_qty: Disclosed quantity
            offline_order: True for after-market orders
            stop_loss: Stop loss price (for CO/BO)
            take_profit: Take profit price (for BO)
            
        Returns:
            Dict with order details and success status
        """
        try:
            if not self.access_token:
                logging.error("[place_order] Not authenticated. Call verify_token() first.")
                return {
                    'success': False,
                    'error': 'Not authenticated - missing access_token'
                }
            
            order_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            # Use REST API directly (more reliable than SDK for authentication)
            logging.info(f"[place_order] Using REST API to place order for symbol: {symbol}")
            
            payload = {
                "symbol": symbol,
                "qty": quantity,
                "type": order_type,
                "side": side,
                "productType": product_type,
                "limitPrice": limit_price,
                "stopPrice": stop_price,
                "validity": validity,
                "disclosedQty": disclosed_qty,
                "offlineOrder": offline_order,
                "stopLoss": stop_loss,
                "takeProfit": take_profit
            }
            
            sent = datetime.now()
            try:
                response = self._send_order('POST', payload)
            except (requests.exceptions.ProxyError, requests.exceptions.ConnectTimeout):
                raise                                          # never reached Fyers
            except requests.exceptions.RequestException as e:
                found = self._sent_anyway(payload, sent)
                if not found:
                    raise
                logging.warning(f"[place_order] the answer was lost ({type(e).__name__}) but order {found} is at Fyers")
                return {'success': True, 'order_id': found, 'symbol': symbol, 'price': limit_price, 'quantity': quantity,
                        'side': 'BUY' if side == 1 else 'SELL', 'order_type': order_type, 'product_type': product_type,
                        'timestamp': order_time, 'platform': 'FYERS'}

            logging.info(f"[place_order] REST Response status: {response.status_code}")
            data = self._parse_response(response, "place_order")
            
            logging.info(f"[place_order] REST Parsed response: {data}")
            
            order_id = self._order_id(data) if response.status_code == 200 and data.get('s') == 'ok' else None
            if order_id:
                
                logging.info(f"✅ {order_time} Fyers Order placed successfully. Order ID: {order_id} | "
                           f"Symbol: {symbol} @ ₹{limit_price} | Qty: {quantity}")
                
                return {
                    'success': True,
                    'order_id': order_id,
                    'symbol': symbol,
                    'price': limit_price,
                    'quantity': quantity,
                    'side': 'BUY' if side == 1 else 'SELL',
                    'order_type': order_type,
                    'product_type': product_type,
                    'timestamp': order_time,
                    'platform': 'FYERS'
                }
            else:
                error_msg = data.get('message') or data.get('error') or 'Unknown error'
                logging.error(f"❌ {order_time} Order placement failed: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg,
                    'symbol': symbol,
                    'status_code': response.status_code,
                    'response': data
                }
                
        except Exception as e:
            logging.error(f"❌ Exception placing order for {symbol}: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'symbol': symbol,
                'exception': type(e).__name__
            }

    def modify_order(self, order_id: str, order_type: Optional[int] = None,
                    limit_price: Optional[float] = None, quantity: Optional[int] = None,
                    stop_price: Optional[float] = None) -> Dict[str, Any]:
        """
        Modify a pending order.

        Args:
            order_id: Order ID to modify
            order_type: New order type (optional)
            limit_price: New limit price (optional)
            quantity: New quantity (optional)
            stop_price: New trigger price — moves a resting SL order's stop
                (order_type 3 = SL-M, 4 = SL with limit_price)

        Returns:
            Dict with modification status
        """
        try:
            if not self.access_token:
                logging.error("[modify_order] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated - missing access_token'
                }
            
            payload: Dict[str, Any] = {"id": order_id}
            
            if order_type is not None:
                payload["type"] = order_type
            if limit_price is not None:
                payload["limitPrice"] = limit_price
            if quantity is not None:
                payload["qty"] = quantity
            if stop_price is not None:
                payload["stopPrice"] = stop_price

            logging.info(f"[modify_order] Modifying order {order_id}: {payload}")
            
            response = self._send_order('PATCH', payload)
            data = self._parse_response(response, "modify_order")
            
            logging.info(f"[modify_order] Response ({response.status_code}): {data}")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                logging.info(f"✅ Order {order_id} modified successfully")
                return {
                    'success': True,
                    'order_id': order_id,
                    'response': data
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Order modification failed: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg,
                    'order_id': order_id,
                    'response': data
                }
                
        except Exception as e:
            logging.error(f"❌ Exception modifying order {order_id}: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'order_id': order_id
            }
    
    def cancel_order(self, order_id: str) -> Dict[str, Any]:
        """
        Cancel a pending order.
        
        Args:
            order_id: Order ID to cancel
            
        Returns:
            Dict with cancellation status
        """
        try:
            if not self.access_token:
                logging.error("[cancel_order] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated - missing access_token'
                }
            
            payload = {"id": order_id}
            
            logging.info(f"[cancel_order] Cancelling order {order_id}")
            
            response = self._send_order('DELETE', payload)
            data = self._parse_response(response, "cancel_order")
            
            logging.info(f"[cancel_order] Response ({response.status_code}): {data}")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                logging.info(f"✅ Order {order_id} cancelled successfully")
                return {
                    'success': True,
                    'order_id': order_id,
                    'response': data
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Order cancellation failed: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg,
                    'order_id': order_id
                }
                
        except Exception as e:
            logging.error(f"❌ Exception cancelling order {order_id}: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e),
                'order_id': order_id
            }
    
    @staticmethod
    def _tick(price: float) -> float:
        return round(round(float(price) / 0.05) * 0.05, 2)

    def _stop_limit_price(self, trigger: float, side: int) -> float:
        """The limit of a stop that had to be sent as SL: wide (STOP_LIMIT_PCT), so that a fast move still fills it."""
        return max(0.05, self._tick(trigger * (1 + self.STOP_LIMIT_PCT / 100.0 * (1 if side == self.SIDE_BUY else -1))))

    STOP_LIMIT_PCT = 10

    def place_stoploss_order(self, symbol: str, trigger_price: float,
                            quantity: int, product_type: str = 'INTRADAY', transaction_type: str = 'SELL') -> Dict[str, Any]:
        """Rest one stop at Fyers: an SL-M (type 3) and, should Fyers refuse that type on this contract, at once or
        just after accepting it, an SL (type 4) whose limit is STOP_LIMIT_PCT past the trigger."""
        side = self.SIDE_BUY if str(transaction_type).upper() in ('BUY', 'B', '1') else self.SIDE_SELL
        trigger = self._tick(trigger_price)
        logging.info(f"[place_stoploss_order] Placing SL order: {transaction_type} {symbol} @ {trigger:.2f}, Qty: {quantity}")
        res: Dict[str, Any] = {}
        for kind in (self.ORDER_TYPE_STOP_LOSS_MARKET, self.ORDER_TYPE_STOP_LOSS):
            limit = 0.0 if kind == self.ORDER_TYPE_STOP_LOSS_MARKET else self._stop_limit_price(trigger, side)
            res = self.place_order(symbol=symbol, side=side, quantity=int(quantity), order_type=kind,
                                   product_type=product_type, limit_price=limit, stop_price=trigger)
            if res.get('success'):
                if self.settle(res['order_id'], secs=1.0)[0] not in ('REJECTED', 'CANCELLED'):
                    return {'success': True, 'order_id': res['order_id'], 'symbol': symbol, 'trigger_price': trigger,
                            'quantity': quantity, 'order_type': 'STOPLOSS'}
                res = {'success': False, 'error': self.last_error or 'Fyers rejected the stop', 'symbol': symbol}
            elif 'status_code' not in res:
                break                                      # no answer from Fyers: it may be there, never a second one
            logging.warning(f"[place_stoploss_order] type {kind} refused for {symbol}: {res.get('error')}")
        return {'success': False, 'error': res.get('error') or 'Order placement failed', 'symbol': symbol}

    def modify_stoploss_order(self, order_id: str, new_trigger_price: float,
                             quantity: Optional[int] = None, limit_price: Optional[float] = None) -> Dict[str, Any]:
        """Move a resting stop. Its type is read from the book first: an SL needs its limit moved along with the
        trigger, and an SL-M takes none. ``limit_price`` names the limit of a stop-limit order."""
        row: Dict[str, Any] = next((o for o in (self.get_orderbook().get('orders') or []) if str(o.get('id')) == str(order_id)), {})
        trigger = self._tick(new_trigger_price)
        kind = self.ORDER_TYPE_STOP_LOSS if limit_price is not None or row.get('type') == self.ORDER_TYPE_STOP_LOSS \
            else self.ORDER_TYPE_STOP_LOSS_MARKET
        limit = None
        if kind == self.ORDER_TYPE_STOP_LOSS:
            limit = float(limit_price) if limit_price is not None \
                else self._stop_limit_price(trigger, int(row.get('side') or self.SIDE_SELL))
        res = self.modify_order(order_id=order_id, order_type=kind, limit_price=limit, quantity=quantity, stop_price=trigger)
        if res.get('success'):
            res['new_trigger_price'] = trigger
        return res

    def get_orderbook(self) -> Dict[str, Any]:
        """
        Get all orders for the day.
        
        Returns:
            Dict with list of orders
        """
        try:
            if not self.access_token:
                logging.error("[get_orderbook] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated'
                }
            
            url = f"{self.base_url}/orders"
            headers = {
                "Authorization": self.access_token
            }
            
            response = requests.get(url, headers=headers, timeout=30)
            data = self._parse_response(response, "get_orderbook")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                orders = data.get('orderBook', [])
                logging.info(f"✅ Retrieved {len(orders)} orders")
                return {
                    'success': True,
                    'orders': orders
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Failed to retrieve orders: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg
                }
                
        except Exception as e:
            logging.error(f"❌ Exception getting orderbook: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_positions(self) -> Dict[str, Any]:
        """
        Get all positions for the day.
        
        Returns:
            Dict with list of positions
        """
        try:
            if not self.access_token:
                logging.error("[get_positions] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated'
                }
            
            url = f"{self.base_url}/positions"
            headers = {
                "Authorization": self.access_token
            }
            
            response = requests.get(url, headers=headers, timeout=30)
            data = self._parse_response(response, "get_positions")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                positions = data.get('netPositions', [])
                logging.info(f"✅ Retrieved positions")
                return {
                    'success': True,
                    'positions': positions
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Failed to retrieve positions: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg
                }
                
        except Exception as e:
            logging.error(f"❌ Exception getting positions: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_holdings(self) -> Dict[str, Any]:
        """
        Get all holdings.
        
        Returns:
            Dict with list of holdings
        """
        try:
            if not self.access_token:
                logging.error("[get_holdings] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated'
                }
            
            url = f"{self.base_url}/holdings"
            headers = {
                "Authorization": self.access_token
            }
            
            response = requests.get(url, headers=headers, timeout=30)
            data = self._parse_response(response, "get_holdings")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                holdings = data.get('holdings', [])
                logging.info(f"✅ Retrieved holdings")
                return {
                    'success': True,
                    'holdings': holdings
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Failed to retrieve holdings: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg
                }
                
        except Exception as e:
            logging.error(f"❌ Exception getting holdings: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_funds(self) -> Dict[str, Any]:
        """
        Get fund limits.
        
        Returns:
            Dict with fund information
        """
        try:
            if not self.access_token:
                logging.error("[get_funds] Not authenticated.")
                return {
                    'success': False,
                    'error': 'Not authenticated'
                }
            
            url = f"{self.base_url}/funds"
            headers = {
                "Authorization": self.access_token
            }
            
            response = requests.get(url, headers=headers, timeout=30)
            data = self._parse_response(response, "get_funds")
            
            if response.status_code == 200 and data.get('s') == 'ok':
                funds = data.get('fund_limit', [])
                logging.info(f"✅ Retrieved fund limits")
                return {
                    'success': True,
                    'funds': funds
                }
            else:
                error_msg = data.get('message') or 'Unknown error'
                logging.error(f"❌ Failed to retrieve funds: {error_msg}")
                return {
                    'success': False,
                    'error': error_msg
                }
                
        except Exception as e:
            logging.error(f"❌ Exception getting funds: {e}", exc_info=True)
            return {
                'success': False,
                'error': str(e)
            }
    
    def get_lot_size(self, symbol: str) -> int:
        """
        Get the lot size (quantity multiplier) for a symbol.
        
        Args:
            symbol: Underlying symbol (NIFTY, BANKNIFTY, etc.)
            
        Returns:
            Lot size (default: 1 if not found)
        """
        from trading_app.service.fno_contracts import index_lots, lot_sizes
        try:
            return index_lots().get(symbol) or lot_sizes().get(symbol) or 1
        except Exception as e:
            logging.error(f"Error getting lot size for {symbol}: {e}")
            return 1

    def get_option_symbol(self, symbol: str, strike: int, option_type: str) -> str:
        """
        Get the trading symbol for an option on Fyers.
        
        Fyers uses format: NSE:NIFTY24JAN25650CE
        
        Args:
            symbol: Underlying symbol (NIFTY, BANKNIFTY, etc.)
            strike: Strike price
            option_type: 'CE' or 'PE'
            
        Returns:
            Trading symbol or empty string if not found
        """
        try:
            # Fyers format: NSE:NIFTY24JAN25650CE
            # For now, use current month - in real implementation you'd fetch from API
            from datetime import datetime
            
            # Get current month and year
            now = datetime.now()
            month = now.strftime('%b').upper()
            year = now.strftime('%y')
            
            trading_symbol = f"NSE:{symbol}{year}{month}{strike}{option_type}"
            logging.info(f"✓ Option symbol: {trading_symbol}")
            return trading_symbol
            
        except Exception as e:
            logging.error(f"Error getting option symbol: {e}")
            return ""
    
    def verify_credentials(self) -> bool:
        """
        Verify that access token is available.
        
        Returns:
            True if credentials are valid, False otherwise
        """
        return bool(self.access_token)
    
    def _save_token(self, access_token: str):
        """Save access token to .env file (async/non-blocking)"""
        try:
            import threading
            
            def _async_save():
                try:
                    env_path = os.path.join(os.path.dirname(__file__), '../../../.env')
                    
                    if not os.path.exists(env_path):
                        logging.warning(f"[_save_token] .env file not found: {env_path}")
                        return
                    
                    with open(env_path, 'r') as f:
                        content = f.read()
                    
                    if 'FYERS_ACCESS_TOKEN=' in content:
                        lines = content.split('\n')
                        for i, line in enumerate(lines):
                            if line.startswith('FYERS_ACCESS_TOKEN='):
                                lines[i] = f'FYERS_ACCESS_TOKEN={access_token}'
                                break
                        content = '\n'.join(lines)
                    else:
                        content += f'\nFYERS_ACCESS_TOKEN={access_token}'
                    
                    with open(env_path, 'w') as f:
                        f.write(content)
                    
                    logging.info("[_save_token] ✓ Access token saved to .env")
                except Exception as e:
                    logging.warning(f"[_save_token] Failed to save: {e}")
            
            save_thread = threading.Thread(target=_async_save, daemon=True)
            save_thread.start()
            
        except Exception as e:
            logging.warning(f"[_save_token] Failed to start save thread: {e}")
