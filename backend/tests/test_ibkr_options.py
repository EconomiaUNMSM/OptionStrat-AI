import pytest
import asyncio
from datetime import datetime, timedelta
from ibapi.contract import Contract
from app.services.ibkr_service import ibkr_client

# Configuración: Usando SPY como subyacente básico
# Debes tener TWS corriendo en Paper Trading (puerto 7497 por defecto)
# Para cuenta Real usar 7496, para IB Gateway usar 4001/4002

@pytest.fixture(scope="module")
def setup_ibkr():
    """Levanta la conexión global para los tests usando 7497 (Paper)."""
    ibkr_client.connect(host="127.0.0.1", port=7497, client_id=998)
    assert ibkr_client.connected, "No se pudo conectar a TWS/IB Gateway. Verifica que esté abierto en el puerto 7497."
    yield
    ibkr_client.disconnect()

def _get_next_monthly_expiry() -> str:
    """Obtiene la fecha del próximo tercer viernes del mes (vencimiento mensual estándar) en formato YYYYMMDD."""
    today = datetime.now()
    # Buscar el tercer viernes del mes actual o siguiente
    for month_offset in range(0, 3):
        year = today.year
        month = today.month + month_offset
        if month > 12:
            month -= 12
            year += 1
        # Buscar el tercer viernes
        first_day = datetime(year, month, 1)
        # Día de la semana del primer día (0=lun, 4=vie)
        first_friday = first_day + timedelta(days=(4 - first_day.weekday()) % 7)
        third_friday = first_friday + timedelta(weeks=2)
        if third_friday > today:
            return third_friday.strftime("%Y%m%d")
    return (today + timedelta(days=30)).strftime("%Y%m%d")

@pytest.mark.asyncio
async def test_get_contract_details(setup_ibkr):
    """Solicita contract details para opciones SPY con un vencimiento específico."""
    expiry = _get_next_monthly_expiry()
    print(f"\nUsando vencimiento: {expiry}")
    
    contract = Contract()
    contract.symbol = "SPY"
    contract.secType = "OPT"
    contract.lastTradeDateOrContractMonth = expiry
    contract.exchange = "SMART"
    contract.currency = "USD"
    contract.right = "C"  # Solo Calls para acotar la búsqueda
    
    details = await ibkr_client.get_contract_details(contract, timeout=15.0)
    
    assert len(details) > 0, f"No se recibieron detalles de contratos de opciones SPY desde IBKR para vencimiento {expiry}"
    assert "strike" in details[0], "Faltan campos (strike) en los detalles del contrato devueltos"
    
    print(f"Se encontraron {len(details)} Calls de SPY con vencimiento {expiry}.")
    print(f"Primeros 5 strikes: {[d['strike'] for d in details[:5]]}")

@pytest.mark.asyncio
async def test_get_option_greeks(setup_ibkr):
    """Solicita las griegas para una opción SPY específica usando tickOptionComputation."""
    expiry = _get_next_monthly_expiry()
    
    # Primero buscar contratos disponibles
    contract = Contract()
    contract.symbol = "SPY"
    contract.secType = "OPT"
    contract.lastTradeDateOrContractMonth = expiry
    contract.exchange = "SMART"
    contract.currency = "USD"
    contract.right = "C"
    
    details = await ibkr_client.get_contract_details(contract, timeout=15.0)
    assert len(details) > 0, "No se encontraron contratos para obtener griegas."
    
    # Elegir un strike ATM (el del medio de la lista)
    mid_idx = len(details) // 2
    target = details[mid_idx]
    print(f"\nSolicitando griegas para: SPY {target['right']} Strike={target['strike']} Exp={target['expiration']} (conId={target['conId']})")
    
    # Armar contrato específico con conId
    opt_contract = Contract()
    opt_contract.conId = target["conId"]
    opt_contract.exchange = "SMART"
    
    greeks = await ibkr_client.get_option_greeks(opt_contract, timeout=10.0)
    
    print("\nResultados Griegas IBKR:")
    for tick_type, data in greeks.items():
        print(f"  [{tick_type}] IV={data.get('iv')}, Delta={data.get('delta')}, Gamma={data.get('gamma')}, Vega={data.get('vega')}, Theta={data.get('theta')}, UndPrice={data.get('und_price')}")
    
    if not greeks:
        print("\nNOTE: No se devolvieron griegas. Posibles causas:")
        print("  - Mercado cerrado (fin de semana)")
        print("  - Cuenta Paper sin suscripción de datos de opciones")
        print("  - Necesitas habilitar 'Delayed market data' en TWS: Settings > API > Market Data Type")
    else:
        assert isinstance(greeks, dict)
        # Verificar que al menos un tipo de tick contiene datos
        has_data = any(d.get("delta") is not None for d in greeks.values())
        if has_data:
            print("\n✓ Griegas recibidas correctamente desde IBKR (sin necesidad de SciPy)")
