/**
 * StockVista Analysis Platform — runtime backend configuration.
 *
 * Local development / same-origin deployments:
 *   Leave SV_BACKEND_URL empty. The app uses same-origin /v1 and ws(s)://...:8000.
 *
 * Vercel frontend + Render backend:
 *   The deployed Render service is only used on vercel.app hostnames.
 *
 * Keep this file committed; it contains no secrets.
 */
window.SV_BACKEND_URL = /(^|\.)vercel\.app$/i.test(window.location.hostname)
    ? 'https://stockvista-api.onrender.com'
    : '';
