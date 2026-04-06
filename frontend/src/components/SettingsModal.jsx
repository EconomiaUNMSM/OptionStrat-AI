import React from 'react';
import { useStrategyStore } from '../store/strategyStore';

export default function SettingsModal({ onClose }) {
  const { provider, setProvider, llmLanguage, setLlmLanguage } = useStrategyStore();

  return (
    <div style={{
      position: 'fixed', top: 0, left: 0, right: 0, bottom: 0,
      background: 'rgba(10, 10, 10, 0.75)', backdropFilter: 'blur(5px)',
      display: 'flex', justifyContent: 'center', alignItems: 'center', zIndex: 9999
    }}>
      <div className="glass-panel" style={{
        width: '90%', maxWidth: '400px', background: 'rgba(20, 20, 20, 0.95)',
        border: '1px solid rgba(100, 255, 218, 0.2)', borderRadius: '12px',
        padding: '24px', position: 'relative', boxShadow: '0 8px 32px rgba(0,0,0,0.5)'
      }}>
        <button
          onClick={onClose}
          style={{
            position: 'absolute', top: '15px', right: '15px',
            background: 'transparent', border: 'none', color: '#FFF',
            fontSize: '1.2rem', cursor: 'pointer', opacity: 0.7
          }}
        >
          ✖
        </button>

        <h2 style={{ margin: '0 0 20px 0', fontSize: '1.4rem', color: 'var(--text-primary)', borderBottom: '1px solid rgba(255,255,255,0.1)', paddingBottom: '10px' }}>
          ⚙️ Configuración Global
        </h2>

        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          
          {/* Data Provider Selector */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <label style={{ fontSize: '0.9rem', color: 'var(--text-muted)', fontWeight: 600 }}>Proveedor de Datos Opciones</label>
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              style={{
                width: '100%', padding: '10px', borderRadius: '6px',
                background: 'rgba(255,255,255,0.05)', border: '1px solid var(--border-glass)',
                color: '#FFF', outline: 'none', fontFamily: 'var(--font-mono)'
              }}
            >
              <option value="yfinance">Yahoo Finance (Retrasado)</option>
              <option value="ibkr">Interactive Brokers (TWS / Tiempo Real)</option>
            </select>
            <span style={{ fontSize: '0.75rem', color: '#64FFDA', opacity: 0.8 }}>
              {provider === 'ibkr' ? 'Asegúrate de que TWS esté abierto en el puerto 7496 o 7497.' : 'Requiere conexión a internet normal. Puede haber lag.'}
            </span>
          </div>

          {/* AI Language Selector */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
            <label style={{ fontSize: '0.9rem', color: 'var(--text-muted)', fontWeight: 600 }}>Idioma de Análisis de IA</label>
            <select
              value={llmLanguage}
              onChange={(e) => setLlmLanguage(e.target.value)}
              style={{
                width: '100%', padding: '10px', borderRadius: '6px',
                background: 'rgba(255,255,255,0.05)', border: '1px solid var(--border-glass)',
                color: '#FFF', outline: 'none', fontFamily: 'var(--font-mono)'
              }}
            >
              <option value="es">Español (ES)</option>
              <option value="en">English (EN)</option>
              <option value="pt">Português (PT)</option>
              <option value="zh">中文 (ZH)</option>
            </select>
          </div>

        </div>

        <div style={{ marginTop: '30px', textAlign: 'right' }}>
          <button
            onClick={onClose}
            style={{
              background: 'linear-gradient(90deg, #00E676 0%, #64FFDA 100%)', border: 'none',
              color: '#000', padding: '10px 20px', borderRadius: '6px', cursor: 'pointer',
              fontFamily: 'var(--font-mono)', fontWeight: 'bold'
            }}
          >
            Guardar y Cerrar
          </button>
        </div>
      </div>
    </div>
  );
}
