import requests, json, os

# Desactivar proxy para conexiones locales
os.environ.pop("HTTP_PROXY", None)
os.environ.pop("HTTPS_PROXY", None)
os.environ.pop("http_proxy", None)
os.environ.pop("https_proxy", None)

session = requests.Session()
session.trust_env = False  # Ignorar proxies del sistema

try:
    r = session.get("http://127.0.0.1:8000/api/options/chain/AAPL", 
                      params={"expiration": "2026-04-17", "provider": "yfinance"}, 
                      timeout=30)
    d = r.json()
    print(f"STATUS: {r.status_code}")
    print(f"SPOT: {d.get('spot_price')}")
    print(f"PROVIDER: {d.get('provider')}")
    print(f"EXPIRATION: {d.get('expiration')}")
    
    calls = d.get("chain", {}).get("calls", [])
    puts = d.get("chain", {}).get("puts", [])
    print(f"\nTOTAL CALLS: {len(calls)}")
    print(f"TOTAL PUTS: {len(puts)}")
    
    print("\n--- FIRST 3 CALLS ---")
    for c in calls[:3]:
        print(f"  strike={c.get('strike')} bid={c.get('bid')} ask={c.get('ask')} last={c.get('lastPrice')} mid={c.get('mid')} vol={c.get('volume')} oi={c.get('openInterest')} iv={c.get('impliedVolatility')}")
    
    print("\n--- FIRST 3 PUTS ---")
    for p in puts[:3]:
        print(f"  strike={p.get('strike')} bid={p.get('bid')} ask={p.get('ask')} last={p.get('lastPrice')} mid={p.get('mid')} vol={p.get('volume')} oi={p.get('openInterest')} iv={p.get('impliedVolatility')}")
        
    # Check a call near ATM
    spot = d.get("spot_price", 0)
    atm_calls = [c for c in calls if abs(c["strike"] - spot) < 5]
    if atm_calls:
        print(f"\n--- ATM CALL (closest to ${spot}) ---")
        print(json.dumps(atm_calls[0], indent=2))
except Exception as e:
    print(f"ERROR: {e}")
