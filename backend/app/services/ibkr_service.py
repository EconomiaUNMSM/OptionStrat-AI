import threading
import time
import asyncio
import logging
from typing import Dict, List, Optional, Any

from ibapi.client import EClient
from ibapi.wrapper import EWrapper
from ibapi.contract import Contract
from ibapi.ticktype import TickTypeEnum

logger = logging.getLogger(__name__)

# Reducir el ruido de ibapi internals (INFO level logea CADA tick/request)
logging.getLogger("ibapi.wrapper").setLevel(logging.WARNING)
logging.getLogger("ibapi.client").setLevel(logging.WARNING)

class IBApiWrapper(EWrapper, EClient):
    def __init__(self):
        EClient.__init__(self, self)
        
        # Almacenamiento de datos asíncronos
        self.contract_details: Dict[int, List[Dict[str, Any]]] = {}
        self.historical_data: Dict[int, List[Dict[str, Any]]] = {}
        self.option_greeks: Dict[int, Dict[str, Any]] = {}
        self.opt_params: Dict[int, List[Dict[str, Any]]] = {}
        self.tick_data: Dict[int, Dict[str, Any]] = {}  # bid/ask/volume/OI de tickPrice/tickSize
        
        # Eventos para desbloquear funciones de espera
        self.events: Dict[int, asyncio.Event] = {}
        self._loops: Dict[int, asyncio.AbstractEventLoop] = {}
        
        # Conexión Global
        self.next_req_id = 1
        self.connected_event = threading.Event()
        self._error_resolved_ids: set = set()  # reqIds ya cerrados por error callback
        self._needs_delayed_fallback = False  # Flag: necesita cambiar a datos diferidos
        self._error_codes_seen: set = set()  # códigos de error recibidos en batch actual
        
    def get_req_id(self) -> int:
        req_id = self.next_req_id
        self.next_req_id += 1
        return req_id

    def setup_event(self, req_id: int):
        """Crea un asyncio.Event y guarda referencia al loop actual (que corre en el hilo async)."""
        self.events[req_id] = asyncio.Event()
        try:
            self._loops[req_id] = asyncio.get_running_loop()
        except RuntimeError:
            self._loops[req_id] = None
        
    def resolve_event(self, req_id: int):
        """Resuelve el evento desde el hilo de IBAPI usando la referencia al loop almacenada."""
        if req_id in self.events:
            event = self.events[req_id]
            loop = self._loops.get(req_id)
            if loop is not None and loop.is_running():
                loop.call_soon_threadsafe(event.set)
            else:
                # Fallback directo (mismo hilo)
                event.set()

    # --- Callbacks de Conexión ---
    def nextValidId(self, orderId: int):
        super().nextValidId(orderId)
        self.next_req_id = orderId
        self.connected_event.set()
        logger.info(f"IBKR Conectado. Próximo Order ID: {orderId}")

    def error(self, reqId, errorCode: int, errorString: str, advancedOrderRejectJson=""):
        try:
            super().error(reqId, errorCode, errorString, advancedOrderRejectJson)
        except TypeError:
            try:
                super().error(reqId, errorCode, errorString)
            except Exception:
                pass
                
        if reqId > -1:
            # Silenciar Error 300 (cancel de stream ya cerrado) para reducir ruido
            if errorCode == 300:
                return
            # Solo logear una vez por código de error para evitar spam en logs
            if errorCode not in self._error_codes_seen:
                logger.warning(f"IBKR Error. ReqId: {reqId}, Code: {errorCode}, Msg: {errorString[:120]}")
                self._error_codes_seen.add(errorCode)
            # Códigos que indican "no hay datos disponibles con el tipo actual"
            # 354 = "Not subscribed" (necesita delayed)
            # 10197 = "No market data during competing live sessions" (mercado cerrado)
            # 10168/10090 = Data farm connection issues
            if errorCode in [200, 162, 354, 10090, 10168, 10197]:
                self._error_resolved_ids.add(reqId)
                if errorCode in [354, 10197]:
                    self._needs_delayed_fallback = True
                self.resolve_event(reqId)

    # --- Callbacks de Historical Data ---
    def historicalData(self, reqId: int, bar):
        if reqId not in self.historical_data:
            self.historical_data[reqId] = []
        self.historical_data[reqId].append({
            "date": bar.date,
            "open": bar.open,
            "high": bar.high,
            "low": bar.low,
            "close": bar.close,
            "volume": bar.volume
        })

    def historicalDataEnd(self, reqId: int, start: str, end: str):
        self.resolve_event(reqId)

    # --- Callbacks de Contract Details ---
    def contractDetails(self, reqId: int, contractDetails):
        if reqId not in self.contract_details:
            self.contract_details[reqId] = []
        
        self.contract_details[reqId].append({
            "conId": contractDetails.contract.conId,
            "symbol": contractDetails.contract.symbol,
            "secType": contractDetails.contract.secType,
            "exchange": contractDetails.contract.exchange,
            "currency": contractDetails.contract.currency,
            "right": contractDetails.contract.right,
            "strike": contractDetails.contract.strike,
            "multiplier": contractDetails.contract.multiplier,
            "expiration": contractDetails.contract.lastTradeDateOrContractMonth
        })

    def contractDetailsEnd(self, reqId: int):
        count = len(self.contract_details.get(reqId, []))
        logger.info(f"contractDetailsEnd reqId={reqId}. Total contratos recibidos: {count}")
        self.resolve_event(reqId)

    # --- Callbacks de Sec Def Opt Params ---
    def securityDefinitionOptionParameter(self, reqId: int, exchange: str, underlyingConId: int, tradingClass: str, multiplier: str, expirations: set, strikes: set):
        if reqId not in self.opt_params:
            self.opt_params[reqId] = []
        self.opt_params[reqId].append({
            "exchange": exchange,
            "underlyingConId": underlyingConId,
            "tradingClass": tradingClass,
            "multiplier": multiplier,
            "expirations": expirations,
            "strikes": strikes
        })

    def securityDefinitionOptionParameterEnd(self, reqId: int):
        self.resolve_event(reqId)

    def tickSnapshotEnd(self, reqId: int):
        super().tickSnapshotEnd(reqId)
        self.resolve_event(reqId)

    # --- Callbacks de Market Data: Precios (Bid/Ask/Last) ---
    def tickPrice(self, reqId: int, tickType: int, price: float, attrib):
        """Captura precios de bid/ask/last (live y delayed)."""
        # No llamar super() para evitar log noise de ibapi
        if reqId not in self.tick_data:
            self.tick_data[reqId] = {}
        
        # Live: 1=bid, 2=ask, 4=last, 9=close
        # Delayed: 66=bid, 67=ask, 68=last, 75=close
        price_map = {
            1: "bid_price", 2: "ask_price", 4: "last_price", 9: "close_price",
            66: "bid_price", 67: "ask_price", 68: "last_price", 75: "close_price",
        }
        name = price_map.get(tickType)
        if name and price is not None and price > 0:
            self.tick_data[reqId][name] = price

    # --- Callbacks de Market Data: Tamaños (Volume, OI) ---
    def tickSize(self, reqId: int, tickType: int, size: int):
        """Captura volumen y open interest (live y delayed)."""
        if reqId not in self.tick_data:
            self.tick_data[reqId] = {}
        
        # Live: 8=volume, 27=callOI, 28=putOI, 29=callVolume, 30=putVolume
        # Delayed: 74=volume, 86=delayedCallOI(?), 87=delayedPutOI(?)
        size_map = {
            8: "volume", 74: "volume",
            27: "callOI", 28: "putOI",
            29: "callVolume", 30: "putVolume",
            # Delayed OI (puede no estar disponible en todos los mercados)
            86: "callOI", 87: "putOI",
        }
        name = size_map.get(tickType)
        if name and size is not None and size >= 0:
            self.tick_data[reqId][name] = size

    # --- Callbacks de Market Data (Tick Griegas) ---
    def tickOptionComputation(self, reqId: int, tickType: int, tickAttrib: int,
                              impliedVol: float, delta: float, optPrice: float, pvDividend: float,
                              gamma: float, vega: float, theta: float, undPrice: float):
        # No llamar super() para evitar log noise
        
        if reqId not in self.option_greeks:
            self.option_greeks[reqId] = {}
        
        # Live: 10=Bid, 11=Ask, 12=Last, 13=Model
        # Delayed: 80=Bid, 81=Ask, 82=Last, 83=Model
        type_map = {
            10: "bid", 11: "ask", 12: "last", 13: "model",
            80: "bid", 81: "ask", 82: "last", 83: "model",
        }
        
        str_type = type_map.get(tickType)
        if str_type is None:
            return
            
        def safe_val(v):
            return v if v is not None and v < 1e10 else None
            
        self.option_greeks[reqId][str_type] = {
            "iv": safe_val(impliedVol),
            "delta": safe_val(delta),
            "gamma": safe_val(gamma),
            "vega": safe_val(vega),
            "theta": safe_val(theta),
            "opt_price": safe_val(optPrice),
            "und_price": safe_val(undPrice)
        }
        
        # Resolver evento cuando tenemos datos suficientes
        # Model (13/83) = mejor fuente, tiene todas las griegas
        if str_type == "model":
            self.resolve_event(reqId)
        # Ask (11/81) con IV = segunda mejor fuente para delayed data
        elif str_type == "ask" and safe_val(impliedVol) is not None:
            # Solo resolver si no tenemos model aún
            if "model" not in self.option_greeks.get(reqId, {}):
                self.resolve_event(reqId)


class IBKRService:
    CACHE_TTL = 300  # 5 minutos de caché para option chains

    def __init__(self):
        self.api = IBApiWrapper()
        self.thread = None
        self.connected = False
        self.host = "127.0.0.1"
        self.port = 7497 
        self.client_id = 999
        self._chain_cache: Dict[str, tuple] = {}  # key -> (result_dict, timestamp)

    def connect(self, host: str = "127.0.0.1", port: int = 7497, client_id: int = 999):
        if not self.connected:
            self.host = host
            self.port = port
            self.client_id = client_id
            
            logger.info(f"Intentando conectar a IBKR en {self.host}:{self.port} con ID {self.client_id}")
            self.api.connect(self.host, self.port, self.client_id)
            
            self.thread = threading.Thread(target=self.api.run, daemon=True)
            self.thread.start()
            
            # Esperar a que se conecte
            is_connected = self.api.connected_event.wait(timeout=5.0)
            if is_connected:
                self.connected = True
                logger.info("IBKRService conectado con éxito al servidor global.")
                # Esperar a que los centros de datos de IBKR se inicialicen (mensajes 2104/2106/2158)
                time.sleep(2)
                # Establecer Delayed Frozen como tipo por defecto para evitar errores 354
                self.api.reqMarketDataType(4)
                logger.info("Warmup completado. IBKRService listo (Market Data Type: Delayed Frozen).")
            else:
                logger.warning(f"No se pudo conectar a IBKR en {self.host}:{self.port} (Timeout 5s). Verifica si TWS/IB Gateway está abierto.")

    def disconnect(self):
        if self.connected:
            self.api.disconnect()
            self.connected = False
            logger.info("IBKRService desconectado.")
            
    async def get_contract_details(self, contract: Contract, timeout: float = 10.0) -> List[Dict]:
        """Obtiene detalles de un contrato desde IBKR de manera asíncrona."""
        if not self.connected: return []
        req_id = self.api.get_req_id()
        self.api.setup_event(req_id)
        
        self.api.contract_details[req_id] = []
        
        self.api.reqContractDetails(req_id, contract)
        
        try:
            await asyncio.wait_for(self.api.events[req_id].wait(), timeout=timeout)
            return self.api.contract_details.get(req_id, [])
        except asyncio.TimeoutError:
            logger.error(f"Timeout pidiendo contract details para reqId {req_id}")
            return []
        finally:
            if req_id in self.api.events:
                del self.api.events[req_id]

    async def get_option_greeks(self, opt_contract: Contract, timeout: float = 5.0) -> Dict:
        """
        Pide Griegas + Precios + Volume/OI para un contrato de opción via streaming.
        Retorna dict con claves: 'model', 'bid', 'ask', 'last', '_tick_data'
        """
        if not self.connected: return {}
        req_id = self.api.get_req_id()
        self.api.setup_event(req_id)
        self.api.option_greeks[req_id] = {}
        self.api.tick_data[req_id] = {}  # Inicializar tick data para precios/volume/OI
        
        # Generic ticks: 100=Option Volume, 101=Option OI, 106=Option IV/Greeks
        self.api.reqMktData(req_id, opt_contract, "100,101,106", False, False, [])
        
        try:
            await asyncio.wait_for(self.api.events[req_id].wait(), timeout=timeout)
            
            # Solo cancelar si NO fue cerrado por un error de IBKR (ej: 10197 mercado cerrado)
            if req_id not in self.api._error_resolved_ids:
                self.api.cancelMktData(req_id)
            
            result = self.api.option_greeks.get(req_id, {})
            result["_tick_data"] = self.api.tick_data.get(req_id, {})
            return result
        except asyncio.TimeoutError:
            if req_id not in self.api._error_resolved_ids:
                self.api.cancelMktData(req_id)
            # Aún así retornar los datos parciales que hayan llegado
            result = self.api.option_greeks.get(req_id, {})
            result["_tick_data"] = self.api.tick_data.get(req_id, {})
            return result
        finally:
            self.api._error_resolved_ids.discard(req_id)
            if req_id in self.api.events:
                del self.api.events[req_id]
            # Cleanup
            self.api.tick_data.pop(req_id, None)
            self.api.option_greeks.pop(req_id, None)

    async def get_expirations(self, symbol: str, sec_type: str = "STK", exchange: str = "SMART", currency: str = "USD", timeout: float = 10.0) -> List[str]:
        """Obtiene las expiraciones para un subyacente usando reqSecDefOptParams."""
        if not self.connected: return []
        
        # 1. Obtener conId del subyacente
        contract = Contract()
        contract.symbol = symbol
        contract.secType = sec_type
        contract.exchange = exchange
        contract.currency = currency

        details = await self.get_contract_details(contract, timeout=timeout)
        if not details:
            logger.error(f"No se pudo encontrar el subyacente {symbol} para expiraciones.")
            return []
        
        underlying_conid = details[0]["conId"]

        # 2. Solicitar params de opciones
        req_id = self.api.get_req_id()
        self.api.setup_event(req_id)
        self.api.opt_params[req_id] = []

        self.api.reqSecDefOptParams(req_id, symbol, "", "STK", underlying_conid)

        try:
            await asyncio.wait_for(self.api.events[req_id].wait(), timeout=timeout)
            params = self.api.opt_params.get(req_id, [])
            
            expirations_set = set()
            for p in params:
                # Normalmente se filtra por SMART o intercambio nativo para el activo
                if p["exchange"] == "SMART":
                    expirations_set.update(p["expirations"])
                    
            if not expirations_set and params:
                # Si no hay SMART, usar el primero
                expirations_set.update(params[0]["expirations"])

            # Formatear a YYYY-MM-DD
            formatted = []
            for exp in sorted(list(expirations_set)):
                if len(exp) == 8:
                    formatted.append(f"{exp[:4]}-{exp[4:6]}-{exp[6:]}")
            return formatted

        except asyncio.TimeoutError:
            logger.warning(f"Timeout pidiendo SecDefOptParams para reqId {req_id}")
            return []
        finally:
            if req_id in self.api.events:
                del self.api.events[req_id]

    async def _fetch_greeks_batch(self, details: List[Dict], batch_size: int = 50) -> List[tuple]:
        """Ejecuta reqMktData en lotes para una lista de contract details."""
        
        async def fetch_greek_for_detail(detail):
            opt_contract = Contract()
            opt_contract.conId = detail["conId"]
            opt_contract.exchange = "SMART"
            
            greeks_res = await self.get_option_greeks(opt_contract, timeout=4.0)
            
            # Extraer tick_data antes de procesarlo
            tick_info = greeks_res.pop("_tick_data", {})
            
            # Combinar datos: model como base, ask/last como override si tienen precio
            best_res = greeks_res.get("model", {})
            if "ask" in greeks_res and greeks_res["ask"].get("iv") is not None:
                # Ask con griegas = mejor fuente para Delayed Frozen
                if not best_res.get("iv"):
                    best_res.update(greeks_res["ask"])
            if "last" in greeks_res and greeks_res["last"].get("opt_price"):
                best_res.update(greeks_res["last"])

            strike = detail["strike"]
            right_str = "call" if detail["right"] == "C" else "put"
            
            # Precios: prioridad greek opt_price > tick_data prices
            bid_greek = greeks_res.get("bid", {}).get("opt_price", 0.0) or 0.0
            ask_greek = greeks_res.get("ask", {}).get("opt_price", 0.0) or 0.0
            
            # Fallback a tickPrice delayed (tipos 66/67) si no hay precios en greek
            bid_price = bid_greek or tick_info.get("bid_price", 0.0) or 0.0
            ask_price = ask_greek or tick_info.get("ask_price", 0.0) or 0.0
            last_price = best_res.get("opt_price", 0.0) or tick_info.get("last_price", 0.0) or 0.0
            
            # Volume y OI desde tickSize
            oi_key = "callOI" if right_str == "call" else "putOI"
            volume = tick_info.get("volume", 0) or tick_info.get("callVolume" if right_str == "call" else "putVolume", 0) or 0
            open_interest = tick_info.get(oi_key, 0) or 0
            
            info = {
                "contractSymbol": detail["symbol"] + detail["expiration"] + detail["right"] + str(strike),
                "strike": strike,
                "expirationDate": f"{detail['expiration'][:4]}-{detail['expiration'][4:6]}-{detail['expiration'][6:]}",
                "impliedVolatility": best_res.get("iv", 0.0) or 0.0,
                "lastPrice": last_price,
                "bid": bid_price,
                "ask": ask_price,
                "mid": 0.0,
                "type": right_str,
                "delta": best_res.get("delta", 0.0) or 0.0,
                "gamma": best_res.get("gamma", 0.0) or 0.0,
                "theta": best_res.get("theta", 0.0) or 0.0,
                "vega": best_res.get("vega", 0.0) or 0.0,
                "undPrice": best_res.get("und_price", 0.0) or 0.0,
                "volume": volume,
                "openInterest": open_interest,
            }
            
            if info["bid"] and info["ask"]:
                info["mid"] = round((info["bid"] + info["ask"]) / 2, 4)
            else:
                info["mid"] = info["lastPrice"]
                
            return info, right_str

        results = []
        for i in range(0, len(details), batch_size):
            batch = details[i:i+batch_size]
            tasks = [fetch_greek_for_detail(d) for d in batch]
            res = await asyncio.gather(*tasks)
            results.extend(res)
            
        return results

    async def get_option_chain(self, symbol: str, expiration: str, timeout: float = 20.0) -> Dict[str, List[Dict]]:
        """
        Descarga toda la cadena de opciones (Calls y Puts) para una expiración
        y obtiene sus precios y griegas en batch.
        
        Estrategia de Market Data Type (en orden de prioridad):
          1. Tipo 4 (Delayed Frozen) - Funciona sin suscripción y fuera de horario
          2. Tipo 3 (Delayed) - Datos diferidos si están disponibles
          3. Tipo 1 (Live) - Solo si tienes suscripción activa
        
        Incluye caché in-memory con TTL de 5 minutos.
        expiration debe ser formato YYYYMMDD o YYYY-MM-DD.
        """
        if not self.connected: return {"calls": [], "puts": []}
        
        exp_str = expiration.replace("-", "")
        
        # ── Cache check ──
        cache_key = f"{symbol}_{exp_str}"
        if cache_key in self._chain_cache:
            cached_data, cached_time = self._chain_cache[cache_key]
            age = time.time() - cached_time
            if age < self.CACHE_TTL:
                logger.info(f"Cache HIT para {cache_key} (edad: {age:.0f}s)")
                return cached_data

        contract = Contract()
        contract.symbol = symbol
        contract.secType = "OPT"
        contract.lastTradeDateOrContractMonth = exp_str
        contract.exchange = "SMART"
        contract.currency = "USD"
        
        # 1. Traer todos los contratos de la fecha (reqContractDetails, siempre funciona 24/7)
        details = await self.get_contract_details(contract, timeout=45.0)
        if not details:
            logger.warning(f"No se encontraron contratos para {symbol} exp={exp_str}")
            return {"calls": [], "puts": []}
        
        logger.info(f"reqContractDetails OK: {len(details)} contratos para {symbol} exp={exp_str}")
            
        # 2. Filtro de Strikes: ±30% del spot (balance entre cobertura y velocidad)
        #    ±50% era demasiado amplio (~130 contratos), ±30% reduce a ~80
        try:
            import yfinance as yf
            spot = yf.Ticker(symbol).history(period="1d")['Close'].iloc[-1]
            details = [d for d in details if (spot * 0.70) <= d["strike"] <= (spot * 1.30)]
            logger.info(f"Post-filtro strikes (±30%): {len(details)} contratos (spot={spot:.2f})")
        except Exception:
            pass

        # 3. Intentar con Delayed Frozen PRIMERO (tipo 4) - funciona sin suscripción
        #    Esto evita los errores 354 ("not subscribed") y 10197 ("mercado cerrado")
        results = await self._try_fetch_with_data_type(details, data_type=4, label="Delayed Frozen")
        
        # 4. Si no hubo datos con tipo 4, intentar con Delayed (tipo 3)
        if not self._has_meaningful_data(results):
            logger.info(f"Delayed Frozen sin datos para {symbol}. Intentando Delayed (tipo 3)...")
            results = await self._try_fetch_with_data_type(details, data_type=3, label="Delayed")
        
        # 5. Último intento: Live (tipo 1) - solo si tienes suscripción
        if not self._has_meaningful_data(results):
            logger.info(f"Delayed sin datos para {symbol}. Intentando Live (tipo 1)...")
            results = await self._try_fetch_with_data_type(details, data_type=1, label="Live")

        # 6. Restaurar a Delayed Frozen como default para futuras peticiones
        self.api.reqMarketDataType(4)

        # 7. Clasificar resultados en calls/puts
        calls = []
        puts = []
        for info, right_str in results:
            if right_str == "call":
                calls.append(info)
            else:
                puts.append(info)
                
        calls = sorted(calls, key=lambda x: x["strike"])
        puts = sorted(puts, key=lambda x: x["strike"])
        
        data_count = sum(1 for c in calls + puts if c.get("bid", 0) > 0 or c.get("ask", 0) > 0 or c.get("lastPrice", 0) > 0)
        logger.info(f"Option chain {symbol}/{exp_str}: {len(calls)} calls, {len(puts)} puts, {data_count} con precios")
        
        result = {"calls": calls, "puts": puts}
        
        # ── Guardar en caché solo si hay datos significativos ──
        if data_count > 0:
            self._chain_cache[cache_key] = (result, time.time())
            logger.info(f"Cache STORED para {cache_key} (TTL: {self.CACHE_TTL}s)")
        
        return result

    async def _try_fetch_with_data_type(self, details: List[Dict], data_type: int, label: str) -> List[tuple]:
        """Intenta obtener griegas con un Market Data Type específico."""
        self.api._needs_delayed_fallback = False
        self.api._error_codes_seen.clear()
        self.api.reqMarketDataType(data_type)
        logger.info(f"Solicitando market data tipo {data_type} ({label}) para {len(details)} contratos...")
        
        results = await self._fetch_greeks_batch(details, batch_size=50)
        
        if self.api._needs_delayed_fallback:
            logger.info(f"Market data tipo {data_type} ({label}) requiere fallback (errores: {self.api._error_codes_seen})")
        
        return results
    
    def _has_meaningful_data(self, results: List[tuple]) -> bool:
        """Verifica si al menos algunos contratos tienen datos de precios."""
        if not results:
            return False
        return any(
            info.get("bid", 0) > 0 or info.get("ask", 0) > 0 or info.get("lastPrice", 0) > 0
            for info, _ in results
        )
    
    def invalidate_cache(self, symbol: str = None, expiration: str = None):
        """Invalida caché para un símbolo/expiración específico o todo."""
        if symbol is None:
            self._chain_cache.clear()
            logger.info("Cache completo invalidado.")
        else:
            key = f"{symbol}_{expiration.replace('-', '') if expiration else ''}"
            removed = []
            for k in list(self._chain_cache.keys()):
                if k.startswith(symbol) and (expiration is None or k == key):
                    del self._chain_cache[k]
                    removed.append(k)
            if removed:
                logger.info(f"Cache invalidado para: {removed}")

ibkr_client = IBKRService()
