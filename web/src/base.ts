/**
 * Where the app lives: "/" when it runs on its own host, "/shop/" beside StudioHub.
 * The server writes it into the page (window.SHOP_WEB_BASE). Screens work with app paths like
 * "/products/prd_1"; these helpers turn them into real addresses and back.
 */

declare global {
  interface Window {
    SHOP_WEB_BASE?: string;
  }
}

const raw = typeof window !== 'undefined' && window.SHOP_WEB_BASE && !window.SHOP_WEB_BASE.includes('%') ? window.SHOP_WEB_BASE : '/';
export const BASE = raw.endsWith('/') ? raw : `${raw}/`;

/** "/products" → "/shop/products". */
export function toUrl(appPath: string): string {
  return BASE + appPath.replace(/^\//, '');
}

/** "/shop/products" → "/products". */
export function fromUrl(pathname: string): string {
  if (pathname.startsWith(BASE)) return '/' + pathname.slice(BASE.length);
  if (pathname === BASE.replace(/\/$/, '')) return '/';
  return pathname;
}

/** The API's address, e.g. "/shop/api/v1". */
export const API_ROOT = `${BASE}api/v1`;
