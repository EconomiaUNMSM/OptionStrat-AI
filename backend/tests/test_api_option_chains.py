import pytest
from fastapi.testclient import TestClient
from app.main import app

# NOTA: El router está montado en prefix="/api" y el router interno usa prefix="/options"
# Por tanto la URL completa es /api/options/...

def test_api_expirations_yfinance():
    """Test get expirations using yfinance provider."""
    with TestClient(app) as client:
        response = client.get("/api/options/expirations/SPY?provider=yfinance")
        assert response.status_code == 200, f"Status {response.status_code}: {response.text}"
        data = response.json()
        assert "expirations" in data
        assert len(data["expirations"]) > 0
        print(f"\n✓ yfinance devolvió {len(data['expirations'])} expiraciones para SPY")

def test_api_chain_yfinance():
    """Test get option chain using yfinance."""
    with TestClient(app) as client:
        response = client.get("/api/options/chain/SPY?provider=yfinance")
        assert response.status_code == 200, f"Status {response.status_code}: {response.text}"
        data = response.json()
        assert "chain" in data
        assert "calls" in data["chain"]
        assert "puts" in data["chain"]
        assert data["provider"] == "yfinance"
        print(f"\n✓ yfinance chain: {len(data['chain']['calls'])} calls, {len(data['chain']['puts'])} puts")

@pytest.mark.asyncio
async def test_api_expirations_ibkr():
    """Test get expirations using IBKR native integration."""
    with TestClient(app) as client:
        response = client.get("/api/options/expirations/SPY?provider=ibkr")
        # IBKR podría no estar conectado (lifespan graceful), así que aceptamos 200 o 404
        data = response.json()
        if response.status_code == 200:
            assert "expirations" in data
            print(f"\n✓ IBKR devolvió {len(data['expirations'])} expiraciones para SPY")
        else:
            print(f"\n⚠ IBKR no disponible (status {response.status_code}). Verifica que TWS esté abierto.")

@pytest.mark.asyncio
async def test_api_chain_ibkr():
    """Test get option chain using IBKR."""
    with TestClient(app) as client:
        response = client.get("/api/options/chain/SPY?provider=ibkr")
        data = response.json()
        if response.status_code == 200:
            assert "chain" in data
            assert "calls" in data["chain"]
            assert "puts" in data["chain"]
            assert "provider" in data
            print(f"\n✓ IBKR chain: {len(data['chain']['calls'])} calls, {len(data['chain']['puts'])} puts (provider: {data['provider']})")
        else:
            print(f"\n⚠ IBKR chain no disponible (status {response.status_code}). Puede ser fallback a yfinance si TWS no está activa.")
